"""Physical reticle observations and supported calibration of a detector scale."""

from dataclasses import dataclass

import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.signal import find_peaks

from .colour import luminance_from_frame
from .spatial import image_points, sample
from .values import InputError, integer, mapping, rounded, sequence, value_range


@dataclass(frozen=True)
class Interval:
    label: str
    endpoints: np.ndarray
    length_um: float
    detector_px: float
    supported_fraction: float

    @property
    def pitch_um(self):
        return self.length_um / self.detector_px

    @property
    def angle_deg(self):
        dx, dy = self.endpoints[1] - self.endpoints[0]
        return float(np.degrees(np.arctan2(-dy, dx)) % 180)

    def public(self, used, proposed):
        return {
            "label": self.label,
            "x_start": rounded(self.endpoints[0, 0], 4),
            "y_start": rounded(self.endpoints[0, 1], 4),
            "x_end": rounded(self.endpoints[1, 0], 4),
            "y_end": rounded(self.endpoints[1, 1], 4),
            "distance_um": rounded(self.length_um, 5),
            "detector_span_px": rounded(self.detector_px, 5),
            "pitch_um": rounded(self.pitch_um, 7),
            "angle_deg": rounded(self.angle_deg, 4),
            "original_support": rounded(self.supported_fraction, 6),
            "relative_difference": rounded(self.pitch_um / proposed - 1, 7) if proposed else None,
            "used": bool(used),
        }


def line_points(ends, minimum_count=3, maximum=2000):
    delta = ends[1] - ends[0]
    pixels = float(np.linalg.norm(delta))
    if pixels < 4:
        raise InputError("Use endpoints at least four detector pixels apart.")
    count = max(minimum_count, int(np.ceil(pixels * 2)) + 1)
    if count > maximum:
        count = maximum
    return ends[0] + np.linspace(0, 1, count)[:, None] * delta, pixels


def interval_list(frame, options):
    _, valid = luminance_from_frame(frame)
    intervals = options.get("intervals")
    if intervals is None and options.get("points") is not None:
        intervals = [{"points": options["points"], "length_um": options.get("length_um", 100)}]
    required = sequence(intervals, "Known reticle intervals", 1, 12)
    rows = []
    for index, raw in enumerate(required, start=1):
        item = mapping(raw, "Known reticle interval")
        endpoints = image_points(item.get("points"), frame.shape, "Reticle endpoints", 2, 2)
        coordinates, detector_span = line_points(endpoints)
        length_um = value_range(item.get("length_um"), "Witness distance (µm)", 1, 100000)
        values, _ = sample(np.ones(frame.shape), valid, coordinates)
        support_fraction = float(np.isfinite(values).mean())
        tag = item.get("label", f"Interval {index}")
        if not isinstance(tag, str) or not tag.strip() or len(tag) > 70:
            raise InputError("Each reticle interval label must be one to seventy characters.")
        rows.append(Interval(tag.strip(), endpoints, length_um, detector_span, support_fraction))
    return rows


def calibration_pitch(frame, options):
    rows = interval_list(frame, options)
    support_minimum = value_range(options.get("minimum_support", .95), "Required original line support", .1, 1)
    tolerance = value_range(options.get("relative_tolerance", .025), "Pitch tolerance", .001, .3)
    minimum_count = integer(options.get("minimum_intervals", 1), "Required reticle intervals", 1, 12)
    legal = [interval.supported_fraction >= support_minimum for interval in rows]
    pitches = np.asarray([row.pitch_um for row, okay in zip(rows, legal, strict=True) if okay])
    preferred = float(np.median(pitches)) if pitches.size else None
    keep = [valid and abs(row.pitch_um / preferred - 1) <= tolerance
            for row, valid in zip(rows, legal, strict=True)] if preferred is not None else [False] * len(rows)
    stable = preferred is not None and all(keep[i] for i, valid in enumerate(legal) if valid)
    enough = sum(keep) >= minimum_count
    try_pitch = None
    if enough and stable:
        lengths = np.asarray([row.length_um for row, use in zip(rows, keep, strict=True) if use])
        pixel_lengths = np.asarray([row.detector_px for row, use in zip(rows, keep, strict=True) if use])
        try_pitch = float((pixel_lengths @ lengths) / (pixel_lengths @ pixel_lengths))
        if not .01 <= try_pitch <= 100:
            raise InputError("The inferred reticle pitch is outside the supported microscope scale.")
    return rows, keep, preferred, try_pitch


def _trace_mask(shape, line):
    yy = np.clip(np.rint(line[:, 1]).astype(int), 0, shape[0] - 1)
    xx = np.clip(np.rint(line[:, 0]).astype(int), 0, shape[1] - 1)
    path = np.zeros(shape, dtype=bool)
    path[yy, xx] = True
    return path


def measure_scale(frame, options):
    rows, keep, typical, proposed = calibration_pitch(frame, options)
    readback = [row.public(use, proposed or typical) for row, use in zip(rows, keep, strict=True)]
    markings = np.zeros(frame.shape, dtype=bool)
    for row in rows:
        points, _ = line_points(row.endpoints)
        markings |= _trace_mask(frame.shape, points)
    observed = frame.valid
    light, _ = luminance_from_frame(frame)
    return {
        "title": "Reticle scale from known spans",
        "annotation": rows[0].endpoints.tolist(),
        "statistics": {
            "entered_intervals": len(rows),
            "agreeing_intervals": sum(keep),
            "current_pitch_um": rounded(frame.metadata.mm_per_pixel * 1000, 7),
            "suggested_pitch_um": rounded(proposed, 7),
            "changed_fraction": rounded(proposed / (1000 * frame.metadata.mm_per_pixel) - 1, 7)
            if proposed is not None else None,
        },
        "intervals": readback,
        "decision": {"usable": proposed is not None,
                     "reason": "The supported spans agree on a pitch." if proposed else
                     "The available spans disagree or contain too few original sites."},
        "legend": "Calibrate with a known physical target. A proposed pitch can create a new capture record while retaining source files.",
    }, {"main": np.where(observed, light, np.nan), "support": observed, "selection": markings & observed,
        "gaps": markings & ~observed}


def _subsections(good):
    changes = np.flatnonzero(np.diff(np.r_[False, good, False]))
    return zip(changes[::2], changes[1::2], strict=True)


def reticle_ticks(frame, options):
    """Read visible dark ticks without estimating positions through detector gaps."""
    ends = image_points(options.get("points"), frame.shape, "Reticle reading line", 2, 2)
    points, length = line_points(ends)
    expected_gap = value_range(options.get("minimum_tick_spacing_px", 6), "Minimum tick separation (pixels)", 1, 250)
    minimum = value_range(options.get("minimum_prominence", .1), "Minimum tick contrast", .005, 1)
    light, support = luminance_from_frame(frame)
    values, _ = sample(light, support, points)
    measured = np.isfinite(values)
    intervals, locations = [], []
    scale = length / (len(points) - 1)
    path = _trace_mask(frame.shape, points)
    min_distance = int(np.ceil(expected_gap / scale))
    for start, stop in _subsections(measured):
        if (stop - start) * scale < expected_gap:
            continue
        local = values[start:stop]
        peaks, properties = find_peaks(-gaussian_filter1d(local, .85), distance=max(1, min_distance),
                                      prominence=minimum)
        for peak, prominence in zip(peaks, properties["prominences"], strict=True):
            index = start + peak
            x, y = points[index]
            locations.append({"x": rounded(x, 4), "y": rounded(y, 4), "distance_px": rounded(index * scale, 4),
                              "linear_light": rounded(values[index], 5), "prominence": rounded(prominence, 5)})
        intervals.extend(float((b - a) * scale) for a, b in zip(peaks, peaks[1:]))
    return {
        "title": "Reticle tick repeatability",
        "annotation": ends.tolist(),
        "statistics": {"reported_ticks": len(locations), "usable_adjacent_intervals": len(intervals),
                       "observed_line_samples": int(measured.sum()), "requested_line_samples": len(values),
                       "median_interval_px": rounded(np.median(intervals), 5) if intervals else None,
                       "spread_px": rounded(np.ptp(intervals), 5) if intervals else None},
        "ticks": locations,
        "legend": "Intervals are formed only between visible ticks in the same uninterrupted region.",
    }, {"main": np.where(support, light, np.nan), "support": support,
        "selection": path & support, "gaps": path & ~support}
