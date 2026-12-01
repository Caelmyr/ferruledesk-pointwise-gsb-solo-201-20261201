"""Local single-exposure retake orders opened from a saved wipe comparison.

A retake order records the points that still need optical closure after an end
face has been wiped, the neighbouring background for each reading, and the
fixed texture references used to confirm the actual placement of the retake
frame.  Every reading is the median linear luminance of a 3x3 block of original
pixels centred on the marked point; the contrast of a pair is the background
median minus the point median.

Placement uncertainty is one common integer offset for every point on the same
retake sheet.  The vertical component is known while the horizontal component
may stay inside an integer range.  An acceptance can only close a point when
every alignment that remains possible after the fixed-reference check measures
the point and its background and reaches the same judgment.
"""

from dataclasses import dataclass

import numpy as np

from .colour import luminance_from_frame
from .values import InputError, integer, rounded, value_range

WINDOW_WIDTH = 18
WINDOW_HEIGHT = 20
BLOCK_RADIUS = 1
REFERENCE_TOLERANCE = 0.04
DARK_MARK_LIMIT = 0.08


@dataclass(frozen=True)
class MarkedPair:
    label: str
    point: tuple
    background: tuple
    kind: str

    def payload(self):
        return {"label": self.label, "point": list(self.point), "background": list(self.background), "kind": self.kind}


def _pair_list(payload, kind, minimum, maximum):
    if not isinstance(payload, list):
        raise InputError(f"The {kind} readings must be a list.")
    if not minimum <= len(payload) <= maximum:
        raise InputError(f"Provide {minimum} to {maximum} {kind} readings.")
    pairs = []
    labels = set()
    for index, item in enumerate(payload):
        if not isinstance(item, dict):
            raise InputError(f"Each {kind} reading must contain a point and a background.")
        label = str(item.get("label") or f"{kind[0].upper()}{index + 1}")[:24]
        if label in labels:
            raise InputError("Each reading label must be unique.")
        labels.add(label)
        point = _integer_point(item.get("point"), f"{label} point")
        background = _integer_point(item.get("background"), f"{label} background")
        if point == background:
            raise InputError(f"{label}: the point and its background must be different pixels.")
        pairs.append(MarkedPair(label, point, background, kind))
    return pairs


def _integer_point(value, label):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise InputError(f"{label} must be two integer pixel coordinates.")
    x = integer(value[0], f"{label} x", -10000, 10000)
    y = integer(value[1], f"{label} y", -10000, 10000)
    return x, y


def _block_bounds(center):
    x, y = center
    return x - BLOCK_RADIUS, x + BLOCK_RADIUS, y - BLOCK_RADIUS, y + BLOCK_RADIUS


def _block_span(pair):
    spans = [_block_bounds(pair.point), _block_bounds(pair.background)]
    return (
        min(item[0] for item in spans), max(item[1] for item in spans),
        min(item[2] for item in spans), max(item[3] for item in spans),
    )


def _read_block(light, valid, center):
    x0, x1, y0, y1 = _block_bounds(center)
    height, width = valid.shape
    if x0 < 0 or y0 < 0 or x1 >= width or y1 >= height:
        return None
    support = valid[y0 : y1 + 1, x0 : x1 + 1]
    if not support.all():
        return None
    values = light[y0 : y1 + 1, x0 : x1 + 1]
    if not np.isfinite(values).all():
        return None
    return float(np.median(values))


def pair_contrast(light, valid, pair):
    point_median = _read_block(light, valid, pair.point)
    background_median = _read_block(light, valid, pair.background)
    if point_median is None or background_median is None:
        return None
    return background_median - point_median


def _translation_of(matrix):
    matrix = np.asarray(matrix, dtype=float)
    if matrix.shape != (3, 3) or not np.isfinite(matrix).all():
        raise InputError("The saved wipe comparison does not record a usable translation matrix.")
    linear = matrix[:2, :2]
    if not np.allclose(linear, np.eye(2), atol=1e-9):
        raise InputError("The saved wipe comparison uses a non-translation transform; open a translation comparison.")
    return float(matrix[0, 2]), float(matrix[1, 2])


def _offset_pair(pair, offset_x, offset_y):
    return MarkedPair(
        pair.label,
        (pair.point[0] + offset_x, pair.point[1] + offset_y),
        (pair.background[0] + offset_x, pair.background[1] + offset_y),
        pair.kind,
    )


def _pair_contrast_at(frame, pair, offset_x, offset_y):
    light, valid = luminance_from_frame(frame)
    return pair_contrast(light, valid, _offset_pair(pair, offset_x, offset_y))


def _blocks_supported(valid, pair):
    for center in (pair.point, pair.background):
        x0, x1, y0, y1 = _block_bounds(center)
        height, width = valid.shape
        if x0 < 0 or y0 < 0 or x1 >= width or y1 >= height or not bool(valid[y0 : y1 + 1, x0 : x1 + 1].all()):
            return False
    return True

def _baseline_contrasts(arrival_frame, after_frame, shift_x, shift_y, pairs):
    # The after-cleaning content is displaced by (shift_x, shift_y): a feature
    # marked at arrival point p is read from the after frame at p + shift.
    baseline = {}
    for pair in pairs:
        arrival_contrast = _pair_contrast_at(arrival_frame, pair, 0, 0)
        after_contrast = _pair_contrast_at(after_frame, pair, shift_x, shift_y)
        if arrival_contrast is None or after_contrast is None:
            raise InputError(
                f"{pair.label}: the marked point and background need nine supported original pixels in both saved photos."
            )
        baseline[pair.label] = {
            "arrival": rounded(arrival_contrast, 6),
            "after_cleaning": rounded(after_contrast, 6),
        }
    return baseline


def recommend_window(pairs, offsets, frame_shape):
    """Choose an 18x20 arrival-grid origin around the marked 3x3 blocks.

    The same physical window lands at different detector coordinates when the
    horizontal offset is uncertain, so no fixed window can guarantee a block at
    every candidate placement.  Windows are ranked by the number of fixed
    references they capture first (only references can confirm the actual
    placement), then by the number of review points, then by how robustly the
    captured blocks survive across every possible offset.
    """
    height, width = frame_shape
    spans = [(pair, _block_span(pair)) for pair in pairs]
    candidate_origins = {(0, 0)}
    for _, (x0, x1, y0, y1) in spans:
        candidate_origins |= {
            (x0, y0), (x1 - WINDOW_WIDTH + 1, y0),
            (x0, y1 - WINDOW_HEIGHT + 1), (x1 - WINDOW_WIDTH + 1, y1 - WINDOW_HEIGHT + 1),
        }
    options = []
    for origin_x, origin_y in candidate_origins:
        origin_x, origin_y = int(origin_x), int(origin_y)
        if origin_x < 0 or origin_y < 0 or origin_x + WINDOW_WIDTH > width or origin_y + WINDOW_HEIGHT > height:
            continue
        covered, robustness = [], []
        for pair, (x0, x1, y0, y1) in spans:
            inside_offsets = [
                origin_x <= x0 + ox and x1 + ox <= origin_x + WINDOW_WIDTH - 1
                and origin_y <= y0 and y1 <= origin_y + WINDOW_HEIGHT - 1
                for ox, _ in offsets
            ]
            if any(inside_offsets):
                covered.append(pair)
                robustness.append(sum(inside_offsets))
        reference_count = sum(pair.kind == "reference" for pair in covered)
        review_count = sum(pair.kind == "review" for pair in covered)
        centroid_x = float(np.mean([(pair.point[0] + pair.background[0]) / 2 for pair, _ in spans]))
        centroid_y = float(np.mean([(pair.point[1] + pair.background[1]) / 2 for pair, _ in spans]))
        centre_x = origin_x + (WINDOW_WIDTH - 1) / 2
        centre_y = origin_y + (WINDOW_HEIGHT - 1) / 2
        options.append({
            "origin_x": origin_x, "origin_y": origin_y,
            "reference_count": reference_count, "review_count": review_count,
            "robustness": sum(robustness),
            "distance": (centre_x - centroid_x) ** 2 + (centre_y - centroid_y) ** 2,
            "covered_labels": [pair.label for pair in covered],
        })
    if not options:
        raise InputError("No 18x20 window can be placed inside the original detector frame.")
    options.sort(key=lambda item: (-item["reference_count"], -item["review_count"],
                                   -item["robustness"], item["distance"], item["origin_y"], item["origin_x"]))
    return options[0]


def build_order(store, result, payload):
    if result.operation != "cleaning":
        raise InputError("Open a saved wipe comparison before creating a local retake order.")
    handles = store.verify_result_sources(result)
    arrival_handle, after_handle = handles
    review_pairs = _pair_list(payload.get("review_points"), "review point", 1, 12)
    reference_pairs = _pair_list(payload.get("references"), "fixed reference", 0, 12)
    all_labels = {pair.label for pair in review_pairs}
    if any(pair.label in all_labels for pair in reference_pairs):
        raise InputError("Reference labels must not reuse review point labels.")
    shift_x = value_range(payload.get("nominal_shift_x", 0), "Nominal horizontal displacement", -1000, 1000)
    shift_y = value_range(payload.get("nominal_shift_y", 0), "Nominal vertical displacement", -1000, 1000)
    if shift_x != int(shift_x) or shift_y != int(shift_y):
        raise InputError("The nominal displacement must be whole detector pixels.")
    shift_x, shift_y = int(shift_x), int(shift_y)
    matrix_shift = _translation_of(result.report.get("matrix"))
    if matrix_shift != (shift_x, shift_y):
        raise InputError(
            "The nominal displacement must match the saved wipe comparison translation "
            f"({matrix_shift[0]:g}, {matrix_shift[1]:g})."
        )
    horizontal_uncertainty = integer(payload.get("horizontal_uncertainty", 2), "Horizontal placement uncertainty", 0, 20)
    # The order window is planned against the known after-cleaning placement;
    # each repeat sheet reuses this uncertainty band around its own nominal.
    planning_offsets = [(shift_x + delta, shift_y)
                        for delta in range(-horizontal_uncertainty, horizontal_uncertainty + 1)]
    arrival_frame = store.load_frame(arrival_handle)
    after_frame = store.load_frame(after_handle)
    all_pairs = review_pairs + reference_pairs
    baseline = _baseline_contrasts(arrival_frame, after_frame, shift_x, shift_y, all_pairs)
    window = recommend_window(all_pairs, planning_offsets, arrival_frame.shape)
    covered = set(window["covered_labels"])
    scheduled = [pair.payload() for pair in all_pairs if pair.label in covered]
    outside = [pair.payload() for pair in all_pairs if pair.label not in covered]
    specification = {
        "schema": "ferruledesk-retake-order-v1",
        "source_result_id": result.id,
        "arrival_capture_id": arrival_handle.id,
        "after_capture_id": after_handle.id,
        "review_points": [pair.payload() for pair in review_pairs],
        "references": [pair.payload() for pair in reference_pairs],
        "cleaning_shift": {"x": shift_x, "y": shift_y},
        "horizontal_uncertainty_px": horizontal_uncertainty,
        "planning_offsets": [{"x": ox, "y": oy} for ox, oy in planning_offsets],
        "window": {
            "width_px": WINDOW_WIDTH, "height_px": WINDOW_HEIGHT,
            "origin_x": window["origin_x"], "origin_y": window["origin_y"],
            "coordinates": "arrival detector pixel grid",
            "covered_labels": window["covered_labels"],
        },
        "scheduled_readings": scheduled,
        "outside_window": outside,
        "baseline_contrasts": baseline,
        "thresholds": {"reference_match": REFERENCE_TOLERANCE, "dark_mark": DARK_MARK_LIMIT},
    }
    return specification


def _validate_window(record, frame_shape, nominal):
    height, width = frame_shape
    origin_x = integer(record.get("origin_x"), "Actual exposure window origin X", 0, width - 1)
    origin_y = integer(record.get("origin_y"), "Actual exposure window origin Y", 0, height - 1)
    window_width = integer(record.get("width_px", WINDOW_WIDTH), "Exposure window width", 1, width)
    window_height = integer(record.get("height_px", WINDOW_HEIGHT), "Exposure window height", 1, height)
    if window_width != WINDOW_WIDTH or window_height != WINDOW_HEIGHT:
        raise InputError(f"The local retake window must be {WINDOW_WIDTH} x {WINDOW_HEIGHT} original pixels.")
    if origin_x + window_width > width or origin_y + window_height > height:
        raise InputError("The actual exposure window extends beyond the repeat frame.")
    sx, sy = nominal
    planned = record.get("planned")
    if isinstance(planned, dict):
        expected_x = integer(planned["origin_x"], "Planned window origin X", 0, width - 1) + sx
        expected_y = integer(planned["origin_y"], "Planned window origin Y", 0, height - 1) + sy
        if (origin_x, origin_y) != (expected_x, expected_y):
            raise InputError(
                "The actual window must be the planned window moved by the same nominal displacement "
                f"({sx:+g}, {sy:+g}); expected origin ({expected_x}, {expected_y})."
            )
    return origin_x, origin_y, window_width, window_height


def _pair_map(specification):
    pairs = {}
    for key, kind in (("review_points", "review"), ("references", "reference")):
        for item in specification.get(key, []):
            pair = MarkedPair(item["label"], tuple(item["point"]), tuple(item["background"]), kind)
            pairs[pair.label] = pair
    return pairs


def evaluate_acceptance(specification, repeat_frame, window_record, nominal):
    """Evaluate one actual exposure window against every possible placement.

    The repeat sheet carries its own nominal displacement relative to the
    arrival frame.  Its actual offset shares the known vertical component and
    may differ horizontally within the order's integer uncertainty band.
    """
    origin_x, origin_y, window_width, window_height = _validate_window(window_record, repeat_frame.shape, nominal)
    sx, sy = nominal
    uncertainty = integer(specification.get("horizontal_uncertainty_px", 2), "Horizontal placement uncertainty", 0, 20)
    candidate_offsets = [(sx + delta, sy) for delta in range(-uncertainty, uncertainty + 1)]
    pairs = _pair_map(specification)
    light, valid = luminance_from_frame(repeat_frame)
    baseline = specification.get("baseline_contrasts", {})
    candidates = []
    for ox, oy in candidate_offsets:
        detail = {"offset": {"x": ox, "y": oy}, "references": [], "points": [], "survives": None,
                  "elimination_reason": None}
        for label, pair in pairs.items():
            x0, x1, y0, y1 = _block_span(pair)
            mapped_x0, mapped_x1 = x0 + ox, x1 + ox
            mapped_y0, mapped_y1 = y0 + oy, y1 + oy
            inside = (
                origin_x <= mapped_x0 and mapped_x1 <= origin_x + window_width - 1
                and origin_y <= mapped_y0 and mapped_y1 <= origin_y + window_height - 1
            )
            if not inside:
                detail["references" if pair.kind == "reference" else "points"].append({
                    "label": label, "measured": False, "in_window": False, "supported": False,
                })
                continue
            offset_pair = _offset_pair(pair, ox, oy)
            contrast = pair_contrast(light, valid, offset_pair)
            supported = contrast is not None or _blocks_supported(valid, offset_pair)
            entry = {
                "label": label, "in_window": True, "measured": contrast is not None,
                "supported": supported,
                "contrast": rounded(contrast, 6) if contrast is not None else None,
            }
            if pair.kind == "reference":
                reference_after = baseline.get(label, {}).get("after_cleaning")
                entry["after_cleaning_contrast"] = reference_after
                if contrast is None or reference_after is None:
                    entry["matches"] = None
                else:
                    entry["difference"] = rounded(abs(contrast - reference_after), 6)
                    entry["matches"] = abs(contrast - reference_after) <= REFERENCE_TOLERANCE
                detail["references"].append(entry)
            else:
                if contrast is not None:
                    entry["dark_mark"] = contrast >= DARK_MARK_LIMIT
                    entry["judgment"] = "dark mark" if entry["dark_mark"] else "no dark mark"
                detail["points"].append(entry)
        checked = [entry for entry in detail["references"] if entry["in_window"] and entry["measured"]]
        if checked:
            mismatched = [entry["label"] for entry in checked if not entry["matches"]]
            detail["survives"] = not mismatched
            detail["elimination_reason"] = None if detail["survives"] else \
                "Fixed reference contrast outside the 0.04 match tolerance: " + ", ".join(mismatched) + "."
        else:
            # A placement with no aligned reference cannot be excluded by references.
            detail["survives"] = True
            detail["elimination_reason"] = "No fixed reference was captured for this placement, so it cannot be excluded."
        candidates.append(detail)

    surviving = [item for item in candidates if item["survives"]]
    point_results = []
    review_labels = [item["label"] for item in specification.get("review_points", [])]
    for label in review_labels:
        readings = []
        for candidate in surviving:
            entry = next((row for row in candidate["points"] if row["label"] == label), None)
            readings.append({"offset": candidate["offset"], **(entry or {"label": label, "in_window": False, "measured": False})})
        measured = [row for row in readings if row.get("measured")]
        judgments = {row.get("judgment") for row in measured}
        fully_measured = len(measured) == len(surviving) and len(surviving) > 0
        same_judgment = fully_measured and len(judgments) == 1
        settled = fully_measured and same_judgment
        point_results.append({
            "label": label,
            "settled": settled,
            "judgment": next(iter(judgments)) if same_judgment else None,
            "dark_mark": measured[0]["dark_mark"] if same_judgment else None,
            "readings": readings,
            "reason": None if settled else _unsettled_reason(readings, surviving, fully_measured, same_judgment),
        })
    unique_offset = surviving[0]["offset"] if len(surviving) == 1 else None
    handoff = _handoff(specification, point_results, unique_offset, surviving)
    all_settled = bool(point_results) and all(item["settled"] for item in point_results)
    reasons = [item["reason"] for item in point_results if not item["settled"]]
    eliminated = [{"offset": item["offset"], "reason": item["elimination_reason"]}
                  for item in candidates if not item["survives"]]
    summary = {
        "candidate_count": len(candidates),
        "surviving_offsets": [item["offset"] for item in surviving],
        "unique_placement": unique_offset is not None,
        "eliminated_placements": eliminated,
        "all_points_settled": all_settled,
        "unsettled_reasons": reasons,
        "closure": "closed" if all_settled else "open",
    }
    return {
        "schema": "ferruledesk-retake-acceptance-v1",
        "window": {
            "width_px": window_width, "height_px": window_height,
            "origin_x": origin_x, "origin_y": origin_y,
            "coordinates": "repeat frame original detector pixel grid",
            "nominal_shift": {"x": sx, "y": sy},
        },
        "placements": candidates,
        "points": point_results,
        "handoff": handoff,
        "summary": summary,
    }


def _unsettled_reason(readings, surviving, fully_measured, same_judgment):
    if not surviving:
        return "Every candidate placement was excluded; the retake sheet needs to be repeated."
    if not fully_measured:
        outside = [row["offset"] for row in readings if not row.get("in_window")]
        unsupported = [row["offset"] for row in readings if row.get("in_window") and not row.get("measured")]
        parts = []
        if outside:
            parts.append("outside the actual exposure window for placement(s) "
                         + ", ".join(f"({row['x']:+g},{row['y']:+g})" for row in outside))
        if unsupported:
            parts.append("missing supported original pixels for placement(s) "
                         + ", ".join(f"({row['x']:+g},{row['y']:+g})" for row in unsupported))
        return "The point or its background is " + "; ".join(parts) + "."
    if not same_judgment:
        return "The surviving placements do not agree on the dark-mark judgment."
    return "The point could not be closed from the captured evidence."


def _handoff(specification, point_results, unique_offset, surviving):
    review = {item["label"]: item for item in specification.get("review_points", [])}
    entries = []
    for result in point_results:
        if result["settled"]:
            continue
        source = review[result["label"]]
        point = source["point"]
        background = source["background"]
        if unique_offset is not None:
            ox, oy = unique_offset["x"], unique_offset["y"]
            entries.append({
                "label": result["label"],
                "locatable": True,
                "original_coordinates": {
                    "point": point, "background": background,
                    "coordinates": "arrival detector pixel grid",
                },
                "repeat_coordinates": {
                    "point": [point[0] + ox, point[1] + oy],
                    "background": [background[0] + ox, background[1] + oy],
                },
                "reason": result["reason"],
            })
        else:
            if not surviving:
                entries.append({
                    "label": result["label"],
                    "locatable": False,
                    "arrival_coordinates": {"point": point, "background": background},
                    "possible_offsets": [],
                    "reason": result["reason"],
                })
                continue
            point_x = [point[0] + item["offset"]["x"] for item in surviving]
            point_y = [point[1] + item["offset"]["y"] for item in surviving]
            background_x = [background[0] + item["offset"]["x"] for item in surviving]
            background_y = [background[1] + item["offset"]["y"] for item in surviving]
            entries.append({
                "label": result["label"],
                "locatable": False,
                "source_range": {
                    "point_x": [min(point_x), max(point_x)], "point_y": [min(point_y), max(point_y)],
                    "background_x": [min(background_x), max(background_x)],
                    "background_y": [min(background_y), max(background_y)],
                    "coordinates": "repeat frame detector pixel grid",
                },
                "arrival_coordinates": {"point": point, "background": background},
                "possible_offsets": [item["offset"] for item in surviving],
                "reason": result["reason"],
            })
    return entries


def order_public(order):
    return {
        "id": order["id"], "workspace_id": order["workspace_id"], "result_id": order["result_id"],
        "created_at": order["created_at"], "revision": order["revision"],
        "specification": order["specification"], "acceptances": order["acceptances"],
    }
