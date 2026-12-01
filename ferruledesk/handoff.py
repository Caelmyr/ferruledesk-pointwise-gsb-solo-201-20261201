"""Cross-station reset orders built from saved two-photo registration reports.

A handoff order walks review points from a start original photo to a destination
original photo along directed registration edges. Each edge keeps the stored
registration matrix untouched: the matrix maps second-photo coordinates onto
the reference photo, so forward traversal applies its inverse, while the actual
reset walks the original matrix backwards. Every hop is checked against the
real 5x5 detector windows and the calibration rectangle recorded for that
registration in its reference photo.
"""

from itertools import combinations
from math import floor, hypot

import numpy as np

from .colour import rgb_luma
from .spatial import apply_transform
from .store import hash_data, json_text
from .values import InputError, mapping, point, rounded, sequence, text_value, value_range

WINDOW_RADIUS = 2
WINDOW_SIZE = 2 * WINDOW_RADIUS + 1
CONFLICT_LIMIT_PX = 0.25
MAX_EDGES = 10
MAX_POINTS = 64
MAX_ROUTE_HOPS = 8
MAX_ROUTES = 200
SCHEMA = "ferruledesk-handoff-v1"

# Segment failure reasons, kept stable because the saved order and reset
# records are replayed verbatim when an order is reopened.
OUTSIDE_FRAME = "window_outside_frame"
OUTSIDE_RECTANGLE = "reference_window_outside_calibration_rectangle"
MISSING_PIXELS = "window_missing_real_pixels"
TARGET_DRIFT = "actual_target_drifts_beyond_tolerance"


def nearest_pixel(x, y):
    return floor(float(x) + 0.5), floor(float(y) + 0.5)


def window_extents(x, y):
    col, row = nearest_pixel(x, y)
    return col, row, (col - WINDOW_RADIUS, col + WINDOW_RADIUS, row - WINDOW_RADIUS, row + WINDOW_RADIUS)


def _window_check(frame, x, y, rectangle=None):
    col, row, (x0, x1, y0, y1) = window_extents(x, y)
    height, width = frame.shape
    inside = x0 >= 0 and x1 < width and y0 >= 0 and y0 >= 0 and y1 < height
    reasons = []
    if not inside:
        reasons.append(OUTSIDE_FRAME)
    in_rect = True
    if rectangle is not None:
        in_rect = (x0 >= rectangle["x0"] and x1 <= rectangle["x1"]
                   and y0 >= rectangle["y0"] and y1 <= rectangle["y1"])
        if not in_rect:
            reasons.append(OUTSIDE_RECTANGLE)
    supported = bool(inside and frame.valid[y0:y1 + 1, x0:x1 + 1].all())
    if inside and not supported:
        reasons.append(MISSING_PIXELS)
    return {
        "center": [col, row], "columns": [x0, x1], "rows": [y0, y1],
        "inside_frame": inside, "inside_rectangle": in_rect, "fully_supported": supported,
        "holds": not reasons, "reasons": reasons,
    }


def _rectangle(corners, frame):
    points = [point(item, "Calibration rectangle corner") for item in
              sequence(corners, "Calibration rectangle corners", 2, 2)]
    height, width = frame.shape
    for x, y in points:
        if not (-0.5 <= x <= width - 0.5 and -0.5 <= y <= height - 0.5):
            raise InputError("Calibration rectangle corners must lie inside the reference photo.")
    x0, x1 = sorted((floor(min(points[0][0], points[1][0]) + 0.5),
                     floor(max(points[0][0], points[1][0]) + 0.5)))
    y0, y1 = sorted((floor(min(points[0][1], points[1][1]) + 0.5),
                     floor(max(points[0][1], points[1][1]) + 0.5)))
    if x1 - x0 < WINDOW_SIZE or y1 - y0 < WINDOW_SIZE:
        raise InputError("The calibration rectangle must cover at least one 5x5 reading window.")
    return {"corners": [[rounded(x, 3), rounded(y, 3)] for x, y in points],
            "x0": x0, "x1": x1, "y0": y0, "y1": y1}


def build_edges(store, workspace_id, entries):
    """Bind each chosen registration result to its two captures and rectangle."""
    entries = sequence(entries, "Registration entries", 1, MAX_EDGES)
    edges = []
    seen = set()
    for index, raw in enumerate(entries):
        item = mapping(raw, "Registration entry")
        result = store.find_result(item.get("result_id"))
        if result.workspace_id != workspace_id or result.operation != "registration":
            raise InputError("Choose a saved two-photo registration report from this inspection.")
        if result.id in seen:
            raise InputError("Each registration report can only be adopted once.")
        seen.add(result.id)
        if len(result.captures) != 2:
            raise InputError("A handoff registration must align exactly two original photos.")
        handles = [store.find_capture(capture_id, workspace_id) for capture_id in result.captures]
        ref_frame, second_frame = (store.load_frame(handle) for handle in handles)
        matrix = np.asarray(result.report.get("matrix"), dtype=float)
        if matrix.shape != (3, 3) or not np.isfinite(matrix).all():
            raise InputError("The saved registration matrix does not describe detector coordinates.")
        try:
            inverse = np.linalg.inv(matrix)
        except np.linalg.LinAlgError as exc:
            raise InputError("A saved registration transform is not invertible.") from exc
        rectangle = _rectangle(item.get("rectangle"), ref_frame)
        edges.append({
            "edge": f"e{index}", "result_id": result.id, "fingerprint": result.fingerprint,
            "reference_capture_id": handles[0].id, "second_capture_id": handles[1].id,
            "reference_name": handles[0].measurement.name, "second_name": handles[1].measurement.name,
            "matrix": matrix.tolist(), "inverse": inverse, "matrix_array": matrix,
            "rectangle": rectangle, "model": result.report.get("statistics", {}).get("model", "registration"),
            "ref_frame": ref_frame, "second_frame": second_frame,
        })
    return edges


def _node_frames(edges, start_id, destination_id):
    frames = {}
    for edge in edges:
        frames[edge["reference_capture_id"]] = edge["ref_frame"]
        frames[edge["second_capture_id"]] = edge["second_frame"]
    if start_id not in frames or destination_id not in frames:
        raise InputError("The start and destination originals must each appear in a chosen registration.")
    return frames


def enumerate_routes(edges, start_id, destination_id):
    """All simple directed paths from the start node to the destination node."""
    adjacency = {}
    for edge in edges:
        adjacency.setdefault(edge["reference_capture_id"], []).append(edge)
    routes, stack = [], [([], start_id, set((start_id,)))]
    while stack:
        path, node, visited = stack.pop()
        if node == destination_id and path:
            routes.append(path)
            continue
        if len(path) >= MAX_ROUTE_HOPS or len(routes) >= MAX_ROUTES:
            continue
        for edge in adjacency.get(node, ()):
            nxt = edge["second_capture_id"]
            if nxt in visited:  # a route never crosses the same photo twice
                continue
            stack.append((path + [edge], nxt, visited | {nxt}))
    return routes


def forward_walk(point, route):
    """Walk start -> destination; returns the trace and the sub-pixel target."""
    position = np.array(point, dtype=float)
    trace = []
    for edge in route:
        ref_frame, second_frame = edge["ref_frame"], edge["second_frame"]
        ref_window = _window_check(ref_frame, position[0], position[1], edge["rectangle"])
        second_xy = apply_transform(np.array([position]), edge["inverse"])[0]
        second_window = _window_check(second_frame, second_xy[0], second_xy[1])
        holds = ref_window["holds"] and second_window["holds"]
        trace.append({
            "edge": edge["edge"], "result_id": edge["result_id"],
            "reference_capture": edge["reference_name"], "second_capture": edge["second_name"],
            "reference_xy": [rounded(position[0], 5), rounded(position[1], 5)],
            "second_xy": [rounded(second_xy[0], 5), rounded(second_xy[1], 5)],
            "reference_window": ref_window, "second_window": second_window,
            "holds": holds, "reasons": sorted(set(ref_window["reasons"] + second_window["reasons"])),
        })
        position = second_xy
        if not holds:
            return trace, None
    return trace, position


def _public_edge(edge):
    return {key: edge[key] for key in (
        "edge", "result_id", "fingerprint", "reference_capture_id", "second_capture_id",
        "reference_name", "second_name", "matrix", "rectangle", "model")}


def candidate_ledger(edges, routes, points):
    ledger = []
    for index, (x, y, key_point) in enumerate(points):
        entries = []
        for route_index, route in enumerate(routes):
            trace, target = forward_walk((x, y), route)
            edge_ids = [edge["edge"] for edge in route]
            entry = {
                "route": f"p{index}-r{route_index}", "edges": edge_ids, "segments": trace,
                "passes": target is not None,
                "target_xy": [rounded(target[0], 5), rounded(target[1], 5)] if target is not None else None,
                "stop_edge": next((step["edge"] for step in trace if not step["holds"]), None),
                "reasons": next((step["reasons"] for step in trace if not step["holds"]), []),
            }
            entries.append(entry)
        passing = [entry for entry in entries if entry["passes"]]
        conflicts = []
        for a, b in combinations(passing, 2):
            distance = hypot(a["target_xy"][0] - b["target_xy"][0], a["target_xy"][1] - b["target_xy"][1])
            if distance > CONFLICT_LIMIT_PX:
                conflicts.append({"route_a": a["route"], "route_b": b["route"],
                                  "edges_a": a["edges"], "edges_b": b["edges"],
                                  "distance_px": rounded(distance, 5)})
        ledger.append({"point_index": index, "x": x, "y": y, "key": key_point,
                       "routes": entries, "conflicts": conflicts})
    return ledger


def _adopted_passable(ledger_entry, adopted):
    return [route for route in ledger_entry["routes"]
            if route["passes"] and all(edge in adopted for edge in route["edges"])]


def _independent(a_edges, b_edges):
    return not (set(a_edges) & set(b_edges))


def evaluate_subset(ledger, adopted):
    handed, key_completed = 0, 0
    statuses = []
    for entry in ledger:
        passable = _adopted_passable(entry, adopted)
        conflict_pairs = [c for c in entry["conflicts"]
                          if all(edge in adopted for edge in c["edges_a"] + c["edges_b"])]
        status, reason = "held_missing_evidence", "no adopted registration route passes every window check"
        if conflict_pairs:
            status, reason = "held_conflict", "two passable adopted routes differ by more than 0.25 original pixels"
        elif entry["key"]:
            pair = next(((a, b) for a, b in combinations(passable, 2)
                         if _independent(a["edges"], b["edges"])), None)
            if pair is not None:
                status, reason = "handed_over", "two independent adopted routes agree within 0.25 original pixels"
                key_completed += 1
        elif passable:
            status, reason = "handed_over", "one adopted route passes every window check"
        if status == "handed_over":
            handed += 1
        statuses.append({"point_index": entry["point_index"], "status": status, "reason": reason,
                         "passing_route_ids": [r["route"] for r in passable],
                         "conflicts": conflict_pairs})
    return {"handed": handed, "key_completed": key_completed, "statuses": statuses}


def recommend(ledger, edges):
    edge_ids = [edge["edge"] for edge in edges]
    ranking = []
    for width in range(1, len(edge_ids) + 1):
        for combo in combinations(edge_ids, width):
            outcome = evaluate_subset(ledger, set(combo))
            ranking.append((outcome["key_completed"], outcome["handed"], len(combo), combo, outcome))
    # Prefer key-point double evidence, then more handed points, then the smallest
    # adopted set so the order never carries a registration it cannot use.
    ranking.sort(key=lambda item: (-item[0], -item[1], item[2], item[3]))
    best = ranking[0]
    return {
        "adopted_edges": list(best[3]),
        "key_completed": best[0], "handed": best[1], "subsets_considered": len(ranking),
        "ranking": [{"adopted_edges": list(item[3]), "handed": item[4]["handed"],
                     "key_completed": item[4]["key_completed"]} for item in ranking[:5]],
    }, best[4]


def plan_order(store, workspace_id, payload):
    data = mapping(payload, "Handoff order request")
    start = store.find_capture(data.get("start_capture_id"), workspace_id)
    destination = store.find_capture(data.get("destination_capture_id"), workspace_id)
    if start.id == destination.id:
        raise InputError("Choose different start and destination originals.")
    raw_points = sequence(data.get("points"), "Review points", 1, MAX_POINTS)
    points = []
    for index, raw in enumerate(raw_points):
        item = mapping(raw, "Review point")
        x, y = point((item.get("x"), item.get("y")), f"Review point {index + 1}")
        points.append((rounded(x, 3), rounded(y, 3), bool(item.get("key", False))))
    edges = build_edges(store, workspace_id, data.get("registrations"))
    _node_frames(edges, start.id, destination.id)
    routes = enumerate_routes(edges, start.id, destination.id)
    if not routes:
        raise InputError("The chosen registrations do not connect the start original to the destination original.")
    ledger = candidate_ledger(edges, routes, points)
    if data.get("adopted_edges"):
        chosen = sequence(data.get("adopted_edges"), "Adopted registrations", 1, len(edges))
        valid = {edge["edge"] for edge in edges}
        if any(edge not in valid for edge in chosen):
            raise InputError("An adopted registration is not part of this order.")
        adopted = list(dict.fromkeys(chosen))
        outcome = evaluate_subset(ledger, set(adopted))
        recommendation = {"adopted_edges": adopted, "key_completed": outcome["key_completed"],
                          "handed": outcome["handed"], "subsets_considered": None, "ranking": []}
    else:
        recommendation, outcome = recommend(ledger, edges)
    return assemble(edges, start, destination, points, ledger, recommendation, outcome)


def assemble(edges, start, destination, points, ledger, recommendation, outcome):
    adopted = set(recommendation["adopted_edges"])
    point_reports, missing, conflict_ledger = [], [], []
    for entry, status in zip(ledger, outcome["statuses"], strict=True):
        finalized = [route for route in entry["routes"]
                     if route["passes"] and all(edge in adopted for edge in route["edges"])
                     and route["route"] in status["passing_route_ids"]]
        # Conflicting adopted routes are never finalized; keep their clash in the ledger.
        clash_ids = {pair["route_a"] for pair in status["conflicts"]} | \
                    {pair["route_b"] for pair in status["conflicts"]}
        finalized = [route for route in finalized if route["route"] not in clash_ids]
        if entry["conflicts"]:
            conflict_ledger.append({"point_index": entry["point_index"], "x": entry["x"], "y": entry["y"],
                                    "key": entry["key"], "conflicts": entry["conflicts"]})
        if status["status"] != "handed_over":
            missing.append({"point_index": entry["point_index"], "x": entry["x"], "y": entry["y"],
                            "key": entry["key"], "status": status["status"], "reason": status["reason"]})
        point_reports.append({
            "point_index": entry["point_index"], "x": entry["x"], "y": entry["y"], "key": entry["key"],
            "status": status["status"], "reason": status["reason"],
            "finalized_routes": [{key: route[key] for key in ("route", "edges", "target_xy", "segments")}
                                 for route in finalized],
            "candidate_routes": entry["routes"], "conflicts": entry["conflicts"],
            "target_xy": finalized[0]["target_xy"] if finalized else None,
        })
    report = {
        "title": "Cross-station reset order",
        "schema": SCHEMA, "tolerance_px": CONFLICT_LIMIT_PX, "window_px": WINDOW_SIZE,
        "start_capture": {"id": start.id, "name": start.measurement.name},
        "destination_capture": {"id": destination.id, "name": destination.measurement.name},
        "registrations": [_public_edge(edge) for edge in edges],
        "recommendation": recommendation,
        "points": [{"point_index": i, "x": x, "y": y, "key": key_point}
                   for i, (x, y, key_point) in enumerate(points)],
        "point_results": point_reports,
        "missing_evidence": missing, "conflict_ledger": conflict_ledger,
        "legend": ("Forward hops apply the inverse of each saved registration while its direction and "
                   "transform stay fixed. Every hop needs complete real 5x5 windows in both photos, and "
                   "the reference window must sit inside the recorded calibration rectangle."),
    }
    params = {
        "start_capture_id": start.id, "destination_capture_id": destination.id,
        "points": report["points"],
        "registrations": [{"result_id": edge["result_id"], "rectangle": edge["rectangle"]["corners"]}
                          for edge in edges],
        "adopted_edges": recommendation["adopted_edges"], "tolerance_px": CONFLICT_LIMIT_PX,
    }
    fingerprint = order_fingerprint(params, report)
    return report, params, fingerprint


def order_fingerprint(params, report):
    binding = {
        "schema": SCHEMA, "tolerance_px": report["tolerance_px"],
        "start": params["start_capture_id"], "destination": params["destination_capture_id"],
        "points": params["points"], "adopted": params["adopted_edges"],
        "registrations": [
            {"result_id": edge["result_id"], "fingerprint": edge["fingerprint"],
             "matrix": edge["matrix"], "rectangle": edge["rectangle"]["corners"],
             "reference": edge["reference_capture_id"], "second": edge["second_capture_id"]}
            for edge in report["registrations"]
        ],
    }
    return hash_data(json_text(binding).encode("utf-8"))


def verify_bindings(store, order):
    """Reopen check: every registration still exists, is unchanged and still binds its captures."""
    checks = []
    for edge in order.report["registrations"]:
        result = store.find_result(edge["result_id"])
        handles = store.verify_result_sources(result)
        matrix_ok = result.report.get("matrix") == edge["matrix"]
        fingerprint_ok = result.fingerprint == edge["fingerprint"]
        captures_ok = [handle.id for handle in handles] == [edge["reference_capture_id"], edge["second_capture_id"]]
        checks.append({"edge": edge["edge"], "result_id": edge["result_id"],
                       "fingerprint_ok": fingerprint_ok, "matrix_unchanged": matrix_ok,
                       "captures_ok": captures_ok,
                       "holds": fingerprint_ok and matrix_ok and captures_ok})
    return {"holds": all(item["holds"] for item in checks), "registrations": checks}


def reverse_reset(store, order, payload):
    """Verify an actual sub-pixel reset coordinate by walking each finalized route backwards."""
    data = mapping(payload, "Reset verification")
    index = int(value_range(data.get("point_index"), "Point index", 0, MAX_POINTS - 1))
    point_entry = next((item for item in order.report["point_results"]
                        if item["point_index"] == index), None)
    if point_entry is None:
        raise InputError("The chosen point is not part of this order.")
    if point_entry["status"] != "handed_over" or not point_entry["finalized_routes"]:
        raise InputError("Only points handed over with finalized routes can be reset at the next station.")
    actual_x, actual_y = point((data.get("actual_x"), data.get("actual_y")), "Actual reset coordinate")
    actual = np.array([actual_x, actual_y], dtype=float)
    edges = {edge["edge"]: edge for edge in order.report["registrations"]}
    route_checks = []
    for route in point_entry["finalized_routes"]:
        drift = hypot(actual_x - route["target_xy"][0], actual_y - route["target_xy"][1])
        check = {"route": route["route"], "edges": route["edges"],
                 "target_xy": route["target_xy"], "drift_px": rounded(drift, 5),
                 "gate_passed": drift <= CONFLICT_LIMIT_PX, "segments": [], "complete": False}
        if not check["gate_passed"]:
            check["stopped_at"] = {"edge": route["edges"][-1], "photo": order.report["destination_capture"]["name"],
                                   "reason": TARGET_DRIFT}
            route_checks.append(check)
            continue
        position, complete, stopped = actual, True, None
        for edge_id in reversed(route["edges"]):
            edge = edges[edge_id]
            second_frame = store.load_frame(store.find_capture(edge["second_capture_id"], order.workspace_id))
            ref_frame = store.load_frame(store.find_capture(edge["reference_capture_id"], order.workspace_id))
            second_window = _window_check(second_frame, position[0], position[1])
            reference_xy = apply_transform(np.array([position]), np.asarray(edge["matrix"], dtype=float))[0]
            ref_window = _window_check(ref_frame, reference_xy[0], reference_xy[1], edge["rectangle"])
            segment = {"edge": edge_id, "second_capture": edge["second_name"],
                       "reference_capture": edge["reference_name"],
                       "second_xy": [rounded(position[0], 5), rounded(position[1], 5)],
                       "reference_xy": [rounded(reference_xy[0], 5), rounded(reference_xy[1], 5)],
                       "second_window": second_window, "reference_window": ref_window,
                       "holds": second_window["holds"] and ref_window["holds"]}
            check["segments"].append(segment)
            if not segment["holds"]:
                complete = False
                failed = second_window if not second_window["holds"] else ref_window
                stopped = {"edge": edge_id,
                           "photo": edge["second_name"] if not second_window["holds"] else edge["reference_name"],
                           "reason": failed["reasons"][0]}
                break
            position = reference_xy
        check["complete"] = complete
        if complete:
            start_frame = store.load_frame(store.find_capture(
                order.report["start_capture"]["id"], order.workspace_id))
            col, row = nearest_pixel(position[0], position[1])
            window = start_frame.rgb[row - WINDOW_RADIUS:row + WINDOW_RADIUS + 1,
                                     col - WINDOW_RADIUS:col + WINDOW_RADIUS + 1]
            median_luma = rounded(float(np.median(rgb_luma(window))), 7)
            check["recovered_start_xy"] = [rounded(position[0], 5), rounded(position[1], 5)]
            check["reported"] = {"start_capture": order.report["start_capture"]["name"],
                                 "original_xy": [rounded(position[0], 5), rounded(position[1], 5)],
                                 "nearest_original_px": [col, row],
                                 "median_linear_luminance": median_luma}
        else:
            check["stopped_at"] = stopped
        route_checks.append(check)
    complete_routes = [check for check in route_checks if check["complete"]]
    independent = any(_independent(a["edges"], b["edges"])
                      for a, b in combinations(complete_routes, 2))
    if point_entry["key"]:
        overall = len(complete_routes) >= 2 and independent
        completion_reason = ("two independent routes replay the actual reset completely"
                             if overall else "a key point needs two routes without a shared registration")
    else:
        overall = bool(complete_routes)
        completion_reason = "one route replays the actual reset completely" if overall else "no route replays completely"
    return {
        "schema": SCHEMA, "point_index": index, "x": point_entry["x"], "y": point_entry["y"],
        "key": point_entry["key"], "actual_xy": [rounded(actual_x, 5), rounded(actual_y, 5)],
        "inspector": text_value(data.get("inspector", ""), "Reset inspector", 50),
        "note": text_value(data.get("note", ""), "Reset note", 500, required=False),
        "route_checks": route_checks, "complete": overall, "independent_routes": independent,
        "completion_reason": completion_reason,
        "reported": [check["reported"] for check in route_checks if "reported" in check],
        "stopped": [check["stopped_at"] for check in route_checks if "stopped_at" in check],
    }
