"""Paired before/after line profile measured along one fixed transverse tape.

Two registered observations of the same surface share a physical sampling line.
The strip across the line is split into parallel cross-line tracks (one per
transverse detector column). A station keeps a reading only when a group of
adjacent tracks is backed by the required bilinear interpolation weight in
both original photos, so a later workstation can reproduce the exact same tape
instead of silently moving sideways onto different tracks.
"""

import numpy as np

from .colour import luminance_from_frame
from .ferrule import profile_positions
from .registration import fit_registration
from .spatial import apply_transform, sample
from .values import InputError, integer, rounded, value_range


def _station_intervals(payload, station_count):
    if payload is None:
        return []
    if not isinstance(payload, (list, tuple)):
        raise InputError("Re-measurement intervals must be a list of station pairs.")
    intervals = []
    for entry in payload:
        if not isinstance(entry, (list, tuple)) or len(entry) != 2:
            raise InputError("Each re-measurement interval needs two station numbers.")
        start = integer(entry[0], "Re-measurement start station", 1, station_count)
        end = integer(entry[1], "Re-measurement end station", 1, station_count)
        if start > end:
            raise InputError("A re-measurement interval must start before it ends.")
        intervals.append((start, end))
    if len(intervals) > 12:
        raise InputError("Save at most twelve re-measurement intervals.")
    return intervals


def _choose_window(measured_track, station, track_count, tracks_used):
    """Pick the fully supported adjacent-track window nearest the strip centre."""
    strip_centre = (track_count - 1) / 2.0
    best_start = None
    best_distance = None
    for start in range(track_count - tracks_used + 1):
        if not measured_track[station, start:start + tracks_used].all():
            continue
        window_centre = start + (tracks_used - 1) / 2.0
        distance = abs(window_centre - strip_centre)
        if best_distance is None or distance < best_distance:
            best_distance = distance
            best_start = start
    return best_start


def _stamp_plane(shape, coords, rows, center, before_values, after_values):
    height, width = shape
    totals = np.zeros(shape, dtype=float)
    counts = np.zeros(shape, dtype=np.int32)
    gaps = np.zeros(shape, dtype=bool)
    for station, row in enumerate(rows):
        cx, cy = np.rint(center[station]).astype(int)
        if not row["measured"]:
            if 0 <= cx < width and 0 <= cy < height:
                gaps[cy, cx] = True
            continue
        for track in range(row["track_first"] - 1, row["track_last"]):
            x, y = np.rint(coords[station, track]).astype(int)
            if 0 <= x < width and 0 <= y < height:
                totals[y, x] += float(after_values[station, track] - before_values[station, track])
                counts[y, x] += 1
    supported = counts > 0
    main = np.full(shape, np.nan, dtype=float)
    main[supported] = totals[supported] / counts[supported]
    return main, supported, gaps & ~supported


def _interval_check(scope, start, end):
    entry = {
        "start_station": start,
        "end_station": end,
        "stations": end - start + 1,
        "usable": False,
        "band": None,
        "track_first": None,
        "track_last": None,
        "start_brightness_change": None,
        "end_brightness_change": None,
        "end_to_end_change_difference": None,
        "first_blank_station": None,
        "first_band_change_station": None,
        "reason": None,
    }
    blank = next((row["index"] for row in scope if not row["measured"]), None)
    if blank is not None:
        entry["first_blank_station"] = blank
        entry["reason"] = (
            f"Station {blank} has no adjacent cross-line window with the required "
            "original weight in both photos, so the interval reading stays empty."
        )
        return entry
    change = next(
        (
            scope[pos]["index"]
            for pos in range(1, len(scope))
            if (scope[pos]["track_first"], scope[pos]["track_last"])
            != (scope[pos - 1]["track_first"], scope[pos - 1]["track_last"])
        ),
        None,
    )
    if change is not None:
        entry["first_band_change_station"] = change
        entry["reason"] = (
            f"Station {change} adopts a different cross-line group; the same measurement "
            "tape ends there and the interval cannot be quoted as one band."
        )
        return entry
    first, last = scope[0], scope[-1]
    entry.update(
        usable=True,
        band=first["band"],
        track_first=first["track_first"],
        track_last=first["track_last"],
        start_brightness_change=first["brightness_change"],
        end_brightness_change=last["brightness_change"],
        end_to_end_change_difference=rounded(
            last["brightness_change"] - first["brightness_change"], 6
        ),
        reason="Every station uses the same cross-line group and both original photos remain verifiable.",
    )
    return entry


def paired_line_profile(before, after, options):
    if abs(after.metadata.mm_per_pixel / before.metadata.mm_per_pixel - 1) > 0.005:
        raise InputError("Different magnifications require a landmark transform that supports scaling.")
    scale = before.metadata.mm_per_pixel * 1000
    pitch = value_range(options.get("sample_pitch_um", 0.8), "Profile sample pitch (µm)", scale / 4, 1000)
    width = value_range(options.get("width_um", 10.4), "Profile strip width (µm)", 0, scale * 41)
    required_support = value_range(options.get("minimum_support", 0.98), "Required original weight", 0.5, 1)
    center, coords, length_um = profile_positions(before, options.get("points"), pitch, width)
    station_count, track_count = coords.shape[:2]
    tracks_used = integer(options.get("tracks_per_station", 6), "Cross-lines per station", 2, track_count)
    intervals = _station_intervals(options.get("intervals"), station_count)

    matrix, registration = fit_registration(before, after, options)
    try:
        backward = np.linalg.inv(matrix)
    except np.linalg.LinAlgError as exc:
        raise InputError("The registration transform cannot be inverted.") from exc

    before_light, before_valid = luminance_from_frame(before)
    after_light, after_valid = luminance_from_frame(after)
    flat_points = coords.reshape(-1, 2)
    before_values, before_weights = sample(before_light, before_valid, flat_points, required_support)
    after_points = apply_transform(flat_points, backward)
    after_values, after_weights = sample(after_light, after_valid, after_points, required_support)
    grid_shape = (station_count, track_count)
    before_values = before_values.reshape(grid_shape)
    after_values = after_values.reshape(grid_shape)
    before_weights = before_weights.reshape(grid_shape)
    after_weights = after_weights.reshape(grid_shape)
    measured_track = np.isfinite(before_values) & np.isfinite(after_values)

    track_offsets_um = np.linspace(-width / 2.0, width / 2.0, track_count)
    rows = []
    bands = []
    active_band = 0
    previous_group = None
    for station in range(station_count):
        start = _choose_window(measured_track, station, track_count, tracks_used)
        location = center[station]
        row = {
            "index": station + 1,
            "distance_um": rounded(station * length_um / max(1, station_count - 1), 5),
            "x": rounded(location[0], 5),
            "y": rounded(location[1], 5),
            "measured": False,
            "band": None,
            "track_first": None,
            "track_last": None,
            "track_offsets_um": None,
            "tracks_adopted": tracks_used,
            "before_min_weight": None,
            "after_min_weight": None,
            "mean_before": None,
            "mean_after": None,
            "brightness_change": None,
        }
        if start is not None:
            group = tuple(range(start, start + tracks_used))
            if group != previous_group:
                active_band += 1
                bands.append({
                    "band": active_band,
                    "track_first": start + 1,
                    "track_last": start + tracks_used,
                    "offset_first_um": rounded(float(track_offsets_um[start]), 5),
                    "offset_last_um": rounded(float(track_offsets_um[start + tracks_used - 1]), 5),
                    "station_first": station + 1,
                    "station_last": station + 1,
                    "stations": 1,
                })
                previous_group = group
            else:
                bands[-1]["station_last"] = station + 1
                bands[-1]["stations"] += 1
            chosen_before = before_values[station, list(group)]
            chosen_after = after_values[station, list(group)]
            row.update(
                measured=True,
                band=active_band,
                track_first=start + 1,
                track_last=start + tracks_used,
                track_offsets_um=[rounded(float(track_offsets_um[index]), 5) for index in group],
                before_min_weight=rounded(float(before_weights[station, list(group)].min()), 5),
                after_min_weight=rounded(float(after_weights[station, list(group)].min()), 5),
                mean_before=rounded(float(chosen_before.mean()), 6),
                mean_after=rounded(float(chosen_after.mean()), 6),
                brightness_change=rounded(float((chosen_after - chosen_before).mean()), 6),
            )
        else:
            # An unsupported station breaks the same-tape continuity for its neighbours.
            previous_group = None
        rows.append(row)

    recheck = [_interval_check(rows[start - 1:end], start, end) for start, end in intervals]
    measured_stations = sum(row["measured"] for row in rows)
    main, supported, gaps = _stamp_plane(
        before.shape, coords, rows, center, before_values, after_values
    )
    report = {
        "title": "Paired tape line profile",
        "annotation": [center[0].tolist(), center[-1].tolist()],
        "matrix": matrix.tolist(),
        "fit_markers": registration.get("markers", []),
        "geometry": {
            "length_um": rounded(length_um, 5),
            "sample_pitch_um": rounded(pitch, 5),
            "strip_width_um": rounded(width, 5),
            "track_count": track_count,
            "tracks_adopted_per_station": tracks_used,
            "track_offsets_um": [rounded(float(value), 5) for value in track_offsets_um],
            "required_original_weight": required_support,
            "pixel_coordinates": "Original detector centres of the first photo. x points right, y points down.",
        },
        "statistics": {
            "stations": station_count,
            "measured_stations": measured_stations,
            "blank_stations": station_count - measured_stations,
            "band_runs": len(bands),
            "longest_band_stations": max((band["stations"] for band in bands), default=0),
            "recheck_intervals_usable": sum(item["usable"] for item in recheck),
            "recheck_intervals_requested": len(recheck),
        },
        "tape_bands": bands,
        "line_readings": rows,
        "recheck_intervals": recheck,
        "legend": (
            "Positive brightness change is lighter after cleaning. Each station adopts the centremost "
            "window of six adjacent cross-lines whose bilinear samples keep at least the required weight "
            "in both original photos; stations without such a window stay empty. A new band number means "
            "the cross-line group changed, so the same tape cannot be quoted across the break."
        ),
    }
    arrays = {"main": main, "support": supported, "selection": supported, "gaps": gaps}
    return report, arrays
