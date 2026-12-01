#!/usr/bin/env python3
"""Exercise the paired tape line profile on the F-24 practice inspection."""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, "/opt/pointwise-env/site-packages")

import numpy as np

from ferruledesk.demo import survey_frames
from ferruledesk.operations import compute, reproduce, known_operation
from ferruledesk.paired_profile import paired_line_profile
from ferruledesk.spatial import sample
from ferruledesk.store import WorkspaceStore

POINTS = [[210, 186], [341, 213]]
PARAMS = {
    "sample_pitch_um": 0.8,
    "width_um": 10.4,
    "tracks_per_station": 6,
    "minimum_support": 0.98,
    "shift_x": -3,
    "shift_y": 2,
    "points": POINTS,
    "intervals": [[1, 109], [25, 135]],
}


def headline(text):
    print("\n" + "=" * 72 + "\n" + text + "\n" + "=" * 72)


def main():
    frames = survey_frames()
    arrival, after_cleaning = frames[0], frames[1]
    assert arrival.metadata.name == "F-24 · Arrival"
    assert after_cleaning.metadata.name == "F-24 · After cleaning"

    headline("Direct paired tape profile")
    report, arrays = paired_line_profile(arrival, after_cleaning, dict(PARAMS))
    print(json.dumps({k: v for k, v in report.items() if k != "line_readings"}, indent=2))
    rows = report["line_readings"]
    print(f"stations={len(rows)} measured={report['statistics']['measured_stations']} "
          f"blank={report['statistics']['blank_stations']} bands={report['statistics']['band_runs']}")
    print("first three rows:", json.dumps(rows[:3], indent=1))
    blanks = [row["index"] for row in rows if not row["measured"]]
    print("blank stations:", blanks)
    print("band boundaries:")
    for band in report["tape_bands"]:
        print(" ", band)

    headline("Hand checks")
    # Geometry: pitch 0.8 um, strip 10.4 um at 0.8 um/px -> 13 cross-line tracks.
    assert report["geometry"]["track_count"] == 13
    assert report["geometry"]["tracks_adopted_per_station"] == 6
    assert len(rows) == 135, len(rows)
    # Every adopted group really is six adjacent tracks and both weights clear 0.98.
    for row in rows:
        if row["measured"]:
            assert row["track_last"] - row["track_first"] == 5
            assert len(row["track_offsets_um"]) == 6
            assert row["before_min_weight"] >= 0.98 and row["after_min_weight"] >= 0.98
            assert row["band"] is not None
        else:
            assert row["brightness_change"] is None and row["band"] is None
    # Reading equals the mean of the pointwise differences on the adopted tracks.
    from ferruledesk.colour import luminance_from_frame
    from ferruledesk.registration import fit_registration
    from ferruledesk.spatial import apply_transform
    from ferruledesk.ferrule import profile_positions
    centre, coords, _ = profile_positions(arrival, POINTS, 0.8, 10.4)
    matrix, _ = fit_registration(arrival, after_cleaning, PARAMS)
    before_light, before_valid = luminance_from_frame(arrival)
    after_light, after_valid = luminance_from_frame(after_cleaning)
    flat = coords.reshape(-1, 2)
    bv, _ = sample(before_light, before_valid, flat, 0.98)
    av, _ = sample(after_light, after_valid, apply_transform(flat, np.linalg.inv(matrix)), 0.98)
    bv = bv.reshape(coords.shape[:2])
    av = av.reshape(coords.shape[:2])
    sample_row = next(row for row in rows if row["measured"])
    station = sample_row["index"] - 1
    tracks = list(range(sample_row["track_first"] - 1, sample_row["track_last"]))
    expected = float((av[station, tracks] - bv[station, tracks]).mean())
    assert abs(expected - sample_row["brightness_change"]) < 1e-6
    print("pointwise-difference mean recomputation matches:", sample_row["brightness_change"])

    # Blank stations must genuinely have no six-track window with both photos supported.
    for index in blanks:
        good = np.isfinite(bv[index - 1]) & np.isfinite(av[index - 1])
        has_window = any(good[s:s + 6].all() for s in range(13 - 6 + 1))
        assert not has_window
    print("all blank stations confirmed without any eligible six-track window")

    # Centre-most window rule: adopted window is the best supported window by distance.
    for row in rows:
        if not row["measured"]:
            continue
        station = row["index"] - 1
        good = np.isfinite(bv[station]) & np.isfinite(av[station])
        windows = [s for s in range(8) if good[s:s + 6].all()]
        centres = [s + 2.5 for s in windows]
        chosen = min(centres, key=lambda c: abs(c - 6.0))
        assert row["track_first"] == int(chosen - 2.5) + 1
    print("centremost-window selection verified on every measured station")

    headline("Store, save and reproduce")
    with tempfile.TemporaryDirectory() as tmp:
        store = WorkspaceStore(tmp)
        workspace = store.create_workspace("Tape check", "")
        handles = [store.add_capture(workspace["id"], frame) for frame in frames[:2]]
        ids = [handle.id for handle in handles]
        used_handles, options, live_report, live_arrays = compute(
            store, workspace["id"], "paired-profile", ids, PARAMS
        )
        assert known_operation("paired-profile").minimum == 2
        result = store.create_result(workspace["id"], "paired-profile", used_handles, options,
                                     live_report, live_arrays)
        status = reproduce(store, result)
        print(json.dumps({k: v for k, v in status.items() if k != "compared_planes"}, indent=2))
        assert status["match"] and status["report_match"]
        assert all(plane["match"] for plane in status["compared_planes"])
        reopened = store.find_result(result.id)
        assert reopened.report["line_readings"] == rows
        # Persisted planes keep the reference grid.
        stored = store.load_result_arrays(reopened)
        assert stored["main"].shape == arrival.shape and stored["support"].dtype == bool
        # Adjacent cross-lines can round onto the same detector pixel, so count unique sites.
        unique_sites = set()
        for station, row in enumerate(rows):
            if not row["measured"]:
                continue
            for track in range(row["track_first"] - 1, row["track_last"]):
                unique_sites.add(tuple(np.rint(coords[station, track]).astype(int)))
        assert int(stored["support"].sum()) == len(unique_sites)
        print("saved finding reopens and reproduces exactly; support pixels:",
              int(stored["support"].sum()))

    headline("Validation and interval behaviour")
    # Intervals that fail the same-tape rule must stay numeric-empty and name the break.
    for item in report["recheck_intervals"]:
        print(" ", item)
        if item["usable"]:
            assert item["end_to_end_change_difference"] is not None
        else:
            assert item["end_brightness_change"] is None
            assert item["first_blank_station"] or item["first_band_change_station"]
    bad = dict(PARAMS, intervals=[[5, 3]])
    try:
        paired_line_profile(arrival, after_cleaning, bad)
    except ValueError as exc:
        print("reversed interval rejected:", exc)
    else:
        raise AssertionError("reversed interval should be rejected")
    out_of_range = dict(PARAMS, intervals=[[1, 136]])
    try:
        paired_line_profile(arrival, after_cleaning, out_of_range)
    except ValueError as exc:
        print("out-of-range interval rejected:", exc)
    else:
        raise AssertionError("out-of-range interval should be rejected")
    # No intervals supplied -> empty list, stations still all present.
    no_intervals = {k: v for k, v in PARAMS.items() if k != "intervals"}
    plain, _ = paired_line_profile(arrival, after_cleaning, no_intervals)
    assert plain["recheck_intervals"] == [] and len(plain["line_readings"]) == 135
    print("interval-less run keeps", len(plain["line_readings"]), "stations and an empty recheck list")

    headline("Forced gaps: blanks stay empty and break the tape")
    # Knock out support under station 30's full strip in the arrival photo only.
    # Use a 3x3 neighbourhood so every bilinear sample there falls under the 0.98 weight.
    centre30, strip30, _ = profile_positions(arrival, POINTS, 0.8, 10.4)
    broken_valid = arrival.valid.copy()
    height, width = broken_valid.shape
    for x, y in strip30[29]:
        px, py = int(round(x)), int(round(y))
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                qx, qy = px + dx, py + dy
                if 0 <= qx < width and 0 <= qy < height:
                    broken_valid[qy, qx] = False
    gapped = type(arrival)(arrival.rgb, broken_valid, arrival.metadata,
                           arrival.original_photo, arrival.original_support)
    gapped_report, gapped_arrays = paired_line_profile(
        gapped, after_cleaning, dict(PARAMS, intervals=[[25, 40], [33, 40]])
    )
    gapped_rows = gapped_report["line_readings"]
    blank_span = [row["index"] for row in gapped_rows if not row["measured"]]
    assert 30 in blank_span and blank_span == list(range(min(blank_span), max(blank_span) + 1))
    target = gapped_rows[29]
    assert not target["measured"] and target["brightness_change"] is None and target["band"] is None
    assert gapped_report["statistics"]["blank_stations"] == len(blank_span)
    # Blank stations never carry values in the saved plane.
    assert not gapped_arrays["support"][int(round(centre30[29][1])), int(round(centre30[29][0]))]
    # A band resume after the blank must get a new band number rather than reuse the old one.
    before_gap = next(row for row in gapped_rows[: min(blank_span) - 1] if row["measured"])
    after_gap = next(row for row in gapped_rows[max(blank_span):] if row["measured"])
    assert after_gap["band"] != before_gap["band"]
    gap_check = next(item for item in gapped_report["recheck_intervals"] if item["start_station"] == 25)
    assert not gap_check["usable"] and gap_check["first_blank_station"] == min(blank_span)
    assert gap_check["end_brightness_change"] is None
    # An interval entirely past the blank can still be quoted when it keeps one group.
    later = next(item for item in gapped_report["recheck_intervals"] if item["start_station"] == 33)
    if later["usable"]:
        assert later["end_to_end_change_difference"] is not None
        scope = [row for row in gapped_rows[32:40] if row["measured"]]
        assert len({(r["track_first"], r["track_last"]) for r in scope}) == 1
    else:
        assert later["first_band_change_station"] is not None
    print("stations", min(blank_span), "-", max(blank_span),
          "forced blank; band numbers split at the gap and no values were fabricated")

    headline("One-group case: a fully usable interval is quoted numerically")
    # Remove every after-cleaning support hole so all stations share the centremost group.
    full_after = type(after_cleaning)(after_cleaning.rgb, np.ones_like(after_cleaning.valid),
                                      after_cleaning.metadata, after_cleaning.original_photo,
                                      after_cleaning.original_support)
    full_report, _ = paired_line_profile(
        arrival, full_after, dict(PARAMS, intervals=[[40, 60]])
    )
    scope = full_report["line_readings"][39:60]
    groups = {(row["track_first"], row["track_last"]) for row in scope}
    usable = full_report["recheck_intervals"][0]
    assert groups == {(4, 9)} and usable["usable"]
    assert abs(usable["end_to_end_change_difference"]
               - (scope[-1]["brightness_change"] - scope[0]["brightness_change"])) < 1e-6
    print("single-group interval 40-60 quoted:", usable["end_to_end_change_difference"],
          "on tracks", usable["track_first"], "-", usable["track_last"])

    print("\nALL CHECKS PASSED")


if __name__ == "__main__":
    main()
