#!/usr/bin/env python3
"""End-to-end F-24 cross-station reset-order practice.

Creates (or reuses) the synthetic F-24 inspection, saves the five translation
registration reports described in the exercise, opens a reset order from the
Arrival original to the After-cleaning original, saves the recommended adopted
set, replays an actual reset, and prints the full evidence ledger.

Run from the repository root with the project environment active:
    python3 scripts/handoff_practice.py [data_root]
"""

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
for candidate in ("/opt/pointwise-env/site-packages",):
    if Path(candidate).is_dir() and candidate not in sys.path:
        sys.path.append(candidate)

from ferruledesk.demo import TRAINING_SOURCE, survey_frames  # noqa: E402
from ferruledesk.handoff_web import preview_order, read_order, reset_point, save_order  # noqa: E402
from ferruledesk.store import WorkspaceStore  # noqa: E402

RECT_DIRECT = [[161, 131], [275, 250]]
RECT_GENERAL = [[100, 80], [330, 270]]
SHIFTS = [
    ("F-24 · Arrival", "F-24 · After cleaning", -3.01236, 1.96636, RECT_DIRECT),
    ("F-24 · Arrival", "F-24 · Oblique repeat A", -0.05131, -0.01342, RECT_GENERAL),
    ("F-24 · Oblique repeat A", "F-24 · After cleaning", -2.98401, 1.99393, RECT_GENERAL),
    ("F-24 · Arrival", "F-24 · Oblique repeat B", 0.03862, -0.34333, RECT_GENERAL),
    ("F-24 · Oblique repeat B", "F-24 · After cleaning", -3.10945, 1.95911, RECT_GENERAL),
]
POINTS = [(140, 170, False), (146, 188, False), (137, 155, False), (295, 171, False),
          (303, 173, False), (246, 195, True), (230, 163, False), (295, 109, False)]


def find_capture(store, workspace_id, name):
    return next(handle for handle in store.list_captures(workspace_id)
                if handle.measurement.name == name)


def save_registrations(store, workspace_id):
    ids = []
    for ref_name, second_name, shift_x, shift_y, rectangle in SHIFTS:
        ref = find_capture(store, workspace_id, ref_name)
        second = find_capture(store, workspace_id, second_name)
        frames = [store.load_frame(ref), store.load_frame(second)]
        params = {"model": "translation", "shift_x": shift_x, "shift_y": shift_y}
        from ferruledesk.registration import registration_report
        report, arrays = registration_report(frames[0], frames[1], params)
        result = store.create_result(workspace_id, "registration", [ref, second], params, report, arrays)
        ids.append({"result_id": result.id, "rectangle": rectangle,
                    "label": f"{ref_name} / {second_name}"})
    return ids


def order_payload(store, workspace_id, registrations):
    start = find_capture(store, workspace_id, "F-24 · Arrival")
    destination = find_capture(store, workspace_id, "F-24 · After cleaning")
    return {
        "start_capture_id": start.id, "destination_capture_id": destination.id,
        "registrations": [{"result_id": item["result_id"], "rectangle": item["rectangle"]}
                          for item in registrations],
        "points": [{"x": x, "y": y, "key": key} for x, y, key in POINTS],
    }


def print_ledger(report):
    print("\nAdopted registrations:", report["recommendation"]["adopted_edges"],
          "| handed:", report["recommendation"]["handed"],
          "| key points completed:", report["recommendation"]["key_completed"])
    print("\nPer-point ledger")
    print("-" * 96)
    for entry in report["point_results"]:
        routes = ", ".join(f"{r['route']} {r['edges']} -> {r['target_xy']}" if r["passes"]
                           else f"{r['route']} {r['edges']} STOP {r['stop_edge']} {r['reasons']}"
                           for r in entry["candidate_routes"])
        print(f"p{entry['point_index']} ({entry['x']},{entry['y']})"
              f"{' KEY' if entry['key'] else '':4} {entry['status']:24} {entry['reason']}")
        print("   ", routes)
    print("\nMissing evidence:")
    for item in report["missing_evidence"]:
        print(f"  p{item['point_index']} ({item['x']},{item['y']}): {item['status']} - {item['reason']}")
    print("\nConflicts (>0.25 original px between passable routes):")
    for item in report["conflict_ledger"]:
        for clash in item["conflicts"]:
            print(f"  p{item['point_index']} ({item['x']},{item['y']}): "
                  f"{clash['edges_a']} vs {clash['edges_b']} = {clash['distance_px']} px")


def main():
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("data-handoff-practice")
    store = WorkspaceStore(root)
    workspace = store.create_demo(TRAINING_SOURCE, "F-24 practice", "exercise", survey_frames())
    workspace_id = workspace["id"]
    registrations = save_registrations(store, workspace_id)

    payload = order_payload(store, workspace_id, registrations)
    preview = preview_order(store, workspace_id, payload)
    print_ledger(preview["report"])

    saved, status = save_order(store, workspace_id, payload)
    assert status == 201
    order_id = saved["id"]
    print("\nSaved reset order:", order_id)

    reopened = read_order(store, workspace_id, order_id)
    assert reopened["binding_check"]["holds"]
    print("Reopen binding check: all", len(reopened["binding_check"]["registrations"]),
          "registrations still reproduce their original captures and transforms.")

    # Actual reset for the key point: use the direct-route sub-pixel target plus
    # a small 0.1 px operator placement; both finalized routes must replay.
    key_entry = next(item for item in reopened["report"]["point_results"] if item["key"])
    target = key_entry["finalized_routes"][0]["target_xy"]
    check, status = reset_point(store, workspace_id, order_id, {
        "point_index": key_entry["point_index"], "actual_x": target[0] + 0.1,
        "actual_y": target[1] - 0.05, "inspector": "practice", "note": "key point replay",
    })
    assert status == 201
    print("\nActual reset of key point", (key_entry["x"], key_entry["y"]),
          "complete:", check["complete"], "| independent routes:", check["independent_routes"])
    for reported in check["reported"]:
        print(" ", reported)

    # A placement outside the 0.25 px gate must stop at the destination photo.
    drift, _ = reset_point(store, workspace_id, order_id, {
        "point_index": key_entry["point_index"], "actual_x": target[0] + 0.9,
        "actual_y": target[1], "inspector": "practice", "note": "deliberately off-target",
    })
    assert all(not item["complete"] for item in drift["route_checks"])
    print("Off-target reset correctly stopped:", drift["stopped"][0])

    # A point with no finalized route cannot be reset at the next station.
    blocked = next(item for item in reopened["report"]["point_results"]
                   if item["status"] != "handed_over")
    try:
        reset_point(store, workspace_id, order_id, {
            "point_index": blocked["point_index"], "actual_x": 1.0, "actual_y": 1.0,
            "inspector": "practice", "note": "",
        })
    except Exception as exc:  # noqa: BLE001 - exercise script reports the expected refusal
        print("Un-handed point correctly refused:", exc)

    print("\nPractice data root:", root.resolve())
    print(json.dumps({"order_id": order_id, "workspace_id": workspace_id}, indent=2))


if __name__ == "__main__":
    main()
