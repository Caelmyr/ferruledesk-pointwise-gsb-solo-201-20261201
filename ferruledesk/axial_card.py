"""Axial re-measurement card (轴向复量卡).

The workbench already scores focus field tiles with a per-pixel
``Laplacian magnitude / local 5×5 RMS contrast`` ratio and a detail-contrast
gate (see :func:`ferruledesk.quality.focus_score_planes`).  This module turns
a column of aligned, same-magnification originals with their actual Z values
(µm) into one saved axial card:

* regular check boxes are readable when any layer's box p60 focus score reaches
  the operator's score (the calibration proof tries 1.5);
* the legacy re-measurement station can open one **continuous** segment of at
  most five already-shot layers, so the card recommends the segment that keeps
  the most readable regular boxes and both key height-difference locations
  measurable;
* each key location accepts exactly one measured focal peak.  A peak is formed
  by three adjacent captured heights (before / middle / after) inside the
  segment, scored on one identical batch of pixel centres whose complete 5×5
  original neighbourhood is valid in all three photos and passes the existing
  detail gate.  Common centres below 55 % of the box mean no peak; on the
  common centres the same 60th-percentile score must put the middle layer at
  least 0.25 above both neighbours; several qualifying triplets mean the
  height is not unique and the location lacks evidence.

The final re-opening verification re-boxes the two locations on the adopted
segment's actual originals and only reports ``Z(second) - Z(first)`` when both
locations independently verify.
"""

from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
from scipy.ndimage import binary_erosion

from .quality import focus_score_planes
from .spatial import read_polygon
from .values import InputError, integer, rounded, sequence, text_value, value_range


CARD_OPERATION = "axial-card"
CARD_TITLE = "Axial re-measurement card · 轴向复量卡"
PROOF_SOURCE = "ferruledesk-axial-focus-proof-v1"
PROOF_LABEL = "Axial focus proof · height-separated texture blocks"

DEFAULT_PARAMS = {
    "regular_score": 1.5,
    "minimum_structure": 0.025,
    "score_percentile": 60,
    "peak_margin": 0.25,
    "minimum_common_fraction": 0.55,
    "max_segment_layers": 5,
    "min_detail_pixels": 6,
}

# Verdict codes shared by planning and final re-verification.
VERIFIED = "verified"
NON_UNIQUE = "peak_not_unique"
NO_COMMON_WINDOW = "no_common_window"
ENDPOINT_SHARPEST = "sharpest_at_segment_endpoint"
NO_PEAK = "no_qualified_peak"
INSUFFICIENT_LAYERS = "insufficient_layers"


@dataclass(frozen=True)
class CardBox:
    id: str
    label: str
    points: np.ndarray
    mask: np.ndarray
    count: int
    threshold: float | None
    row_slice: slice
    col_slice: slice
    crop_mask: np.ndarray

    def public(self):
        return {
            "id": self.id,
            "label": self.label,
            "points": [[float(x), float(y)] for x, y in self.points],
            "box_centers": self.count,
            "read_score": self.threshold,
        }


def _number_pair(item, label):
    pair = sequence(item, label, 2, 2)
    return [
        value_range(pair[0], f"{label} x", -100000, 100000),
        value_range(pair[1], f"{label} y", -100000, 100000),
    ]


def _rectangle_points(value):
    """Normalise a rectangle spec to four clockwise pixel-centre corners."""
    if isinstance(value, Mapping):
        if all(key in value for key in ("x0", "y0", "x1", "y1")):
            x0 = value_range(value["x0"], "Box left", -100000, 100000)
            y0 = value_range(value["y0"], "Box top", -100000, 100000)
            x1 = value_range(value["x1"], "Box right", -100000, 100000)
            y1 = value_range(value["y1"], "Box bottom", -100000, 100000)
        elif "x" in value and "y" in value and any(key in value for key in ("w", "width")):
            x0 = value_range(value["x"], "Box left", -100000, 100000)
            y0 = value_range(value["y"], "Box top", -100000, 100000)
            width = value_range(value.get("w", value.get("width")), "Box width", 0.5, 100000)
            height = value_range(value.get("h", value.get("height")), "Box height", 0.5, 100000)
            x1, y1 = x0 + width, y0 + height
        else:
            raise InputError("A rectangle box needs x0/y0/x1/y1 or x/y/w/h.")
    else:
        bounds = sequence(value, "Rectangle bounds", 4, 4)
        x0 = value_range(bounds[0], "Box left", -100000, 100000)
        y0 = value_range(bounds[1], "Box top", -100000, 100000)
        x1 = value_range(bounds[2], "Box right", -100000, 100000)
        y1 = value_range(bounds[3], "Box bottom", -100000, 100000)
    if x1 <= x0 or y1 <= y0:
        raise InputError("A check box must have positive width and height.")
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def geometry_from_spec(spec):
    """Accept polygon point lists, ``points``/``polygon`` fields or rectangles."""
    if isinstance(spec, (list, tuple)):
        if len(spec) == 4 and all(
            isinstance(item, (int, float)) and not isinstance(item, bool) for item in spec
        ):
            return _rectangle_points(spec)
        return [_number_pair(item, "Box corner") for item in spec]
    if isinstance(spec, Mapping):
        for key in ("points", "polygon", "vertices", "corners"):
            if spec.get(key) is not None:
                return geometry_from_spec(spec[key])
        for key in ("rect", "rectangle", "box", "bounds"):
            if spec.get(key) is not None:
                return _rectangle_points(spec[key])
        if any(key in spec for key in ("x0", "x")):
            return _rectangle_points(spec)
    raise InputError("Each check box needs a rectangle or at least three polygon corners.")


def parse_box(spec, shape, kind, index):
    if not isinstance(spec, Mapping):
        spec = {"points": spec}
    raw_id = spec.get("id") or spec.get("name") or spec.get("label") or f"{kind}-{index + 1}"
    box_id = text_value(str(raw_id), "Check box identifier", 64)
    label = text_value(str(spec.get("label") or raw_id), "Check box label", 96)
    points = geometry_from_spec(spec)
    boundary, mask = read_polygon(points, shape)
    count = int(mask.sum())
    if count < 9:
        raise InputError(f"Check box {box_id} covers fewer than nine pixel centres; draw a larger box.")
    threshold = None
    if spec.get("score") is not None or spec.get("read_score") is not None or spec.get("threshold") is not None:
        threshold = value_range(
            spec.get("score", spec.get("read_score", spec.get("threshold"))),
            f"Score threshold for {box_id}", 0.01, 100,
        )
    rows, cols = np.where(mask)
    row_slice = slice(int(rows.min()), int(rows.max()) + 1)
    col_slice = slice(int(cols.min()), int(cols.max()) + 1)
    return CardBox(
        id=box_id, label=label, points=boundary, mask=mask, count=count, threshold=threshold,
        row_slice=row_slice, col_slice=col_slice, crop_mask=mask[row_slice, col_slice],
    )


def parse_box_list(raw, shape, kind, limit):
    if raw is None:
        return []
    items = sequence(raw, f"{kind} boxes", 0, limit)
    return [parse_box(item, shape, kind, index) for index, item in enumerate(items)]


def read_card_parameters(options):
    params = dict(DEFAULT_PARAMS)
    if isinstance(options, Mapping):
        for key in DEFAULT_PARAMS:
            if options.get(key) is not None:
                params[key] = options[key]
    params["regular_score"] = value_range(params["regular_score"], "Regular box score threshold", 0.01, 100)
    params["minimum_structure"] = value_range(
        params["minimum_structure"], "Minimum detail contrast", 0.002, 1
    )
    params["score_percentile"] = integer(params["score_percentile"], "Focus score percentile", 1, 99)
    params["peak_margin"] = value_range(params["peak_margin"], "Peak prominence margin", 0, 10)
    params["minimum_common_fraction"] = value_range(
        params["minimum_common_fraction"], "Minimum common-centre fraction", 0.05, 1
    )
    params["max_segment_layers"] = integer(params["max_segment_layers"], "Maximum segment layers", 2, 5)
    params["min_detail_pixels"] = integer(params["min_detail_pixels"], "Minimum detail pixels", 1, 100000)
    return params


def read_z_values(options, frames):
    raw = options.get("z_values") if isinstance(options, Mapping) else None
    if raw is None:
        raw = [frame.metadata.z_um for frame in frames]
    if isinstance(raw, np.ndarray):
        raw = raw.tolist()
    values = sequence(raw, "Layer Z values", len(frames), len(frames))
    return [value_range(value, f"Actual Z value for layer {index + 1}", -100000.0, 100000.0)
            for index, value in enumerate(values)]


def layer_brief(info):
    return {
        "index": info["index"],
        "capture_id": info.get("capture_id"),
        "name": info.get("name", ""),
        "captured_at": info.get("captured_at"),
        "z_um": rounded(info["z_um"], 6),
    }


def build_focus_data(frames, detail_min):
    """Existing focus score plane plus the 5×5 full-neighbourhood validity mask."""
    data = []
    for frame in frames:
        planes = focus_score_planes(frame, detail_min)
        valid5 = binary_erosion(
            frame.valid.astype(bool), structure=np.ones((5, 5), dtype=bool), border_value=0
        )
        data.append({
            "score": planes["score"],
            "informative": planes["informative"],
            "valid5": valid5,
        })
    return data


def regular_box_score(focus, box, params):
    """The existing focus-field box statistic: p60 of the per-pixel score."""
    detail = focus["informative"][box.row_slice, box.col_slice] & box.crop_mask
    seen = int(detail.sum())
    if seen < params["min_detail_pixels"]:
        return None, seen
    values = focus["score"][box.row_slice, box.col_slice][detail]
    return float(np.percentile(values, params["score_percentile"])), seen


def evaluate_triplet(focus_data, z_values, layer_info, box, indices, params, *, collect_mask=False):
    """Score one before/middle/after triplet on one identical centre batch."""
    before_i, middle_i, after_i = indices
    common = box.crop_mask.copy()
    for layer_i in (before_i, middle_i, after_i):
        common &= focus_data[layer_i]["valid5"][box.row_slice, box.col_slice]
        common &= focus_data[layer_i]["informative"][box.row_slice, box.col_slice]
    rows, cols = np.where(common)
    common_count = int(len(rows))
    fraction = common_count / box.count if box.count else 0.0
    layers = [layer_brief(layer_info[i]) for i in (before_i, middle_i, after_i)]
    result = {
        "indices": {"before": before_i, "middle": middle_i, "after": after_i},
        "layers": layers,
        "common_centers": common_count,
        "box_centers": box.count,
        "common_fraction": rounded(fraction, 4),
        "required_common_fraction": params["minimum_common_fraction"],
        "scores": None,
        "margins": None,
        "required_margin": params["peak_margin"],
        "is_peak": False,
        "status": NO_COMMON_WINDOW if fraction + 1e-12 < params["minimum_common_fraction"] else "prominence_insufficient",
        "peak_z_um": None,
    }
    if collect_mask:
        full_mask = np.zeros(box.mask.shape, dtype=bool)
        full_mask[box.row_slice, box.col_slice][common] = True
        result["common_mask"] = full_mask
    if result["status"] == NO_COMMON_WINDOW:
        return result
    scores = []
    for layer_i in (before_i, middle_i, after_i):
        values = focus_data[layer_i]["score"][box.row_slice, box.col_slice][common]
        scores.append(float(np.percentile(values, params["score_percentile"])))
    before_s, middle_s, after_s = scores
    margin_before = middle_s - before_s
    margin_after = middle_s - after_s
    result["scores"] = {
        "before": rounded(before_s, 4), "middle": rounded(middle_s, 4), "after": rounded(after_s, 4),
    }
    result["margins"] = {
        "middle_minus_before": rounded(margin_before, 4),
        "middle_minus_after": rounded(margin_after, 4),
    }
    is_peak = (
        margin_before >= params["peak_margin"] - 1e-12
        and margin_after >= params["peak_margin"] - 1e-12
    )
    result["is_peak"] = bool(is_peak)
    if is_peak:
        result["status"] = VERIFIED
        result["peak_z_um"] = rounded(z_values[middle_i], 6)
    return result


def _location_message(status, box, params, analysis):
    if status == VERIFIED:
        peak = analysis["peak"]
        middle = peak["layers"][1]
        return (
            f"唯一焦峰：峰中为第 {middle['index'] + 1} 层（Z={middle['z_um']:g} µm），"
            f"60 分位分数比峰前/峰后均高至少 {params['peak_margin']:g}。",
            f"Unique focal peak at layer {middle['index'] + 1} (Z={middle['z_um']:g} µm); "
            f"the p60 score exceeds both neighbours by at least {params['peak_margin']:g}.",
        )
    if status == NON_UNIQUE:
        count = len(analysis["qualified_peaks"])
        return (
            f"有 {count} 组相邻三层同时达到峰差 ≥{params['peak_margin']:g}，焦高不唯一，本框缺证。",
            f"{count} adjacent triplets qualify; the focal height is not unique, so this location lacks evidence.",
        )
    if status == NO_COMMON_WINDOW:
        worst = min((triplet["common_fraction"] or 0) for triplet in analysis["triplets"]) if analysis["triplets"] else 0
        return (
            f"三层同一批原始中心的完整 5×5 邻域在三照均有效且过细节门槛者最少仅占框内 {worst:.0%}，"
            f"低于 55% 门槛；三层原像没有公共窗，本框缺证。",
            f"Common 5×5-valid detail centres fall below the {params['minimum_common_fraction']:.0%} gate "
            f"(worst {worst:.0%}); the three layers share no usable window.",
        )
    if status == ENDPOINT_SHARPEST:
        sharp = analysis["sharpest_layer"]
        return (
            f"框内最锐的一张落在采用段端点（第 {sharp['index'] + 1} 层，Z={sharp['z_um']:g} µm），"
            "段内无法为它组成峰前/峰中/峰后相邻三层，本框缺证。",
            f"The sharpest layer is at the adopted segment endpoint (layer {sharp['index'] + 1}, "
            f"Z={sharp['z_um']:g} µm); no before/middle/after triplet can centre on it inside the segment.",
        )
    if status == INSUFFICIENT_LAYERS:
        return (
            "采用段不足 3 张，取不到窗口内相邻的三个已拍高度，本框缺证。",
            "The adopted segment has fewer than three layers; no adjacent triplet is available.",
        )
    return (
        f"公共中心上的 60 分位对焦分数没有一组满足峰中比两邻至少高 {params['peak_margin']:g}，本框无合格峰。",
        f"No triplet on the common centres shows a p60 middle score at least {params['peak_margin']:g} above both neighbours.",
    )


def analyze_key_box(box, segment_indices, focus_data, z_values, layer_info, params, role):
    """Evaluate every adjacent triplet contained in one adopted segment."""
    triplets = [
        evaluate_triplet(
            focus_data, z_values, layer_info, box,
            (segment_indices[t - 1], segment_indices[t], segment_indices[t + 1]), params,
        )
        for t in range(1, len(segment_indices) - 1)
    ]
    qualified = [triplet for triplet in triplets if triplet["is_peak"]]
    layer_scores = []
    for global_index in segment_indices:
        score, seen = regular_box_score(focus_data[global_index], box, params)
        layer_scores.append({
            "index": global_index,
            "z_um": rounded(z_values[global_index], 6),
            "score": score,
            "detail_pixels": seen,
            "name": layer_info[global_index].get("name", ""),
        })
    finite = [row for row in layer_scores if row["score"] is not None]
    sharpest_pos = max(range(len(layer_scores)), key=lambda pos: layer_scores[pos]["score"]
                       if layer_scores[pos]["score"] is not None else -np.inf) if finite else None
    sharpest = None
    if sharpest_pos is not None:
        row = layer_scores[sharpest_pos]
        sharpest = {
            "position_in_segment": sharpest_pos,
            "index": row["index"],
            "z_um": row["z_um"],
            "score": row["score"],
            "at_segment_endpoint": sharpest_pos in (0, len(segment_indices) - 1),
        }
    if len(qualified) == 1:
        status = VERIFIED
    elif len(qualified) > 1:
        status = NON_UNIQUE
    elif len(segment_indices) < 3:
        status = INSUFFICIENT_LAYERS
    elif triplets and all(triplet["status"] == NO_COMMON_WINDOW for triplet in triplets):
        status = NO_COMMON_WINDOW
    elif sharpest is not None and sharpest["at_segment_endpoint"]:
        status = ENDPOINT_SHARPEST
    else:
        status = NO_PEAK
    analysis = {
        "box": box.public(),
        "role": role,
        "segment_indices": list(segment_indices),
        "triplets": triplets,
        "qualified_peaks": qualified,
        "status": status,
        "reason_code": status,
        "sharpest_layer": sharpest,
        "peak": qualified[0] if status == VERIFIED else None,
        "focal_z_um": qualified[0]["peak_z_um"] if status == VERIFIED else None,
    }
    message_zh, message_en = _location_message(status, box, params, analysis)
    analysis["message_zh"] = message_zh
    analysis["message_en"] = message_en
    return analysis


def analyze_regular_box(box, focus_data, z_values, layer_info, indices, params):
    threshold = box.threshold if box.threshold is not None else params["regular_score"]
    layers = []
    readable_indices = []
    for global_index in indices:
        score, seen = regular_box_score(focus_data[global_index], box, params)
        readable = score is not None and score >= threshold
        if readable:
            readable_indices.append(global_index)
        layers.append({
            "index": global_index,
            "capture_id": layer_info[global_index].get("capture_id"),
            "name": layer_info[global_index].get("name", ""),
            "z_um": rounded(z_values[global_index], 6),
            "score": score,
            "detail_pixels": seen,
            "readable": bool(readable),
        })
    return {
        "box": box.public(),
        "read_score": threshold,
        "readable": bool(readable_indices),
        "readable_layer_indices": readable_indices,
        "layers": layers,
    }


def _segment_candidate(start, length, count, regular_boxes, key_boxes, focus_data,
                       z_values, layer_info, params):
    end = start + length
    indices = list(range(start, end))
    regular = [
        analyze_regular_box(box, focus_data, z_values, layer_info, indices, params)
        for box in regular_boxes
    ]
    keys = [
        analyze_key_box(box, indices, focus_data, z_values, layer_info, params,
                        "first" if position == 0 else "second" if position == 1 else f"key-{position + 1}")
        for position, box in enumerate(key_boxes)
    ]
    key_measurable = sum(item["status"] == VERIFIED for item in keys)
    regular_preserved = sum(item["readable"] for item in regular)
    strength = 0.0
    for item in keys:
        if item["status"] == VERIFIED:
            margins = item["peak"]["margins"]
            strength += min(margins["middle_minus_before"], margins["middle_minus_after"])
            strength += 0.01 * item["peak"]["common_fraction"]
    return {
        "start_index": start,
        "end_index": end,
        "length": length,
        "indices": indices,
        "regular": regular,
        "keys": keys,
        "key_measurable": key_measurable,
        "regular_preserved": regular_preserved,
        "strength": round(float(strength), 6),
    }


def recommend_segment(frames, z_values, regular_boxes, key_boxes, focus_data, layer_info, params):
    total = len(frames)
    max_length = min(params["max_segment_layers"], total)
    candidates = []
    for start in range(total):
        for length in range(1, max_length + 1):
            if start + length > total:
                break
            candidates.append(_segment_candidate(
                start, length, total, regular_boxes, key_boxes, focus_data,
                z_values, layer_info, params,
            ))
    if not candidates:
        raise InputError("The axial column contains no layers.")
    best = max(
        candidates,
        key=lambda candidate: (
            candidate["key_measurable"], candidate["regular_preserved"], candidate["strength"],
            candidate["length"], -candidate["start_index"],
        ),
    )
    ranked = sorted(
        candidates,
        key=lambda candidate: (
            candidate["key_measurable"], candidate["regular_preserved"], candidate["strength"],
            candidate["length"], -candidate["start_index"],
        ),
        reverse=True,
    )
    return best, ranked


def _height_difference(first, second):
    if first["status"] != VERIFIED or second["status"] != VERIFIED:
        return {"available": False, "reason_code": "locations_not_both_verified"}
    z_first = first["focal_z_um"]
    z_second = second["focal_z_um"]
    return {
        "available": True,
        "first_z_um": z_first,
        "second_z_um": z_second,
        "delta_second_minus_first_um": rounded(z_second - z_first, 6),
        "first_triplet": first["peak"]["layers"],
        "second_triplet": second["peak"]["layers"],
    }


def build_card_report(frames, options, layer_ids=None):
    """Run the full axial card plan and return ``(report, arrays)``."""
    if not frames:
        raise InputError("Choose at least one axial layer.")
    shape = frames[0].shape
    if any(frame.shape != shape for frame in frames):
        raise InputError("The axial column must use aligned originals with the same detector size.")
    params = read_card_parameters(options)
    z_values = read_z_values(options, frames)
    regular_specs = options.get("regular_boxes") or options.get("regular") or []
    key_specs = options.get("key_boxes") or options.get("keys") or options.get("key_locations") or []
    regular_boxes = parse_box_list(regular_specs, shape, "Regular", 24)
    key_boxes = parse_box_list(key_specs, shape, "Key", 2)
    if len(key_boxes) > 2:
        raise InputError("An axial card designates exactly two key height-difference boxes.")
    layer_info = [
        {
            "index": index,
            "z_um": z_values[index],
            "name": frame.metadata.name,
            "captured_at": frame.metadata.captured_at,
            "capture_id": (layer_ids[index] if layer_ids and index < len(layer_ids) else None),
        }
        for index, frame in enumerate(frames)
    ]
    focus_data = build_focus_data(frames, params["minimum_structure"])
    best, ranked = recommend_segment(
        frames, z_values, regular_boxes, key_boxes, focus_data, layer_info, params
    )
    start, end, length = best["start_index"], best["end_index"], best["length"]
    segment_info = layer_info[start:end]
    regular_reports = best["regular"]
    key_reports = best["keys"]
    # Full-column view of every qualifying key triplet (outside the segment too).
    full_key_peaks = []
    for position, box in enumerate(key_boxes):
        role = "first" if position == 0 else "second" if position == 1 else f"key-{position + 1}"
        all_triplets = [
            evaluate_triplet(
                focus_data, z_values, layer_info, box,
                (t - 1, t, t + 1), params,
            )
            for t in range(1, len(frames) - 1)
        ]
        peaks = [
            {
                "indices": triplet["indices"], "layers": triplet["layers"],
                "scores": triplet["scores"], "margins": triplet["margins"],
                "common_fraction": triplet["common_fraction"], "peak_z_um": triplet["peak_z_um"],
            }
            for triplet in all_triplets if triplet["is_peak"]
        ]
        full_key_peaks.append({"box_id": box.id, "role": role, "qualified_triplets": peaks})
    height = _height_difference(
        key_reports[0] if len(key_reports) > 0 else None,
        key_reports[1] if len(key_reports) > 1 else None,
    ) if len(key_reports) == 2 else {"available": False, "reason_code": "two_key_boxes_required"}

    warnings = []
    for item in key_reports:
        if item["status"] != VERIFIED:
            warnings.append({"code": item["reason_code"], "location": item["box"]["id"],
                            "message_zh": item["message_zh"], "message_en": item["message_en"]})
        elif item["status"] == NON_UNIQUE:
            warnings.append({"code": NON_UNIQUE, "location": item["box"]["id"],
                            "message_zh": item["message_zh"], "message_en": item["message_en"]})
    preserved_regular = [item["box"]["id"] for item in regular_reports if item["readable"]]
    missing_regular = [item["box"]["id"] for item in regular_reports if not item["readable"]]
    for box_id in missing_regular:
        warnings.append({
            "code": "regular_box_not_preserved", "location": box_id,
            "message_zh": f"常规框 {box_id} 在推荐段内没有任何一层达到分数 {params['regular_score']:g}。",
            "message_en": f"Regular box {box_id} has no layer in the recommended segment at or above score {params['regular_score']:g}.",
        })
    if height["available"]:
        warnings.append({
            "code": "plan_height_estimate_only", "location": "key-difference",
            "message_zh": "段内计划焦高差仅用于推荐；重开定稿时另框两处并分别核准后才报正式焦高差。",
            "message_en": "The in-segment plan difference guides the recommendation; the official difference requires the re-boxed final verification.",
        })

    report = {
        "title": CARD_TITLE,
        "card_kind": CARD_OPERATION,
        "legend": (
            "轴向复量卡：同一批原始像素中心、完整 5×5 原像邻域三照有效并过现有细节门槛；"
            "框内可用中心少于 55% 无峰；同一批中心上的 60 分位对焦分数，峰中比两邻至少高 0.25 才认峰；"
            "多组合格提示高度不唯一。推荐段为不超过 5 张的连续已拍层。"
            " / Axial card rules: common 5×5-valid detail centres, p60 focus score, middle "
            "≥0.25 above both neighbours; <55% common centres or multiple peaks mean missing/non-unique evidence."
        ),
        "parameters": {
            key: (rounded(params[key], 6) if isinstance(params[key], float) else params[key])
            for key in DEFAULT_PARAMS
        },
        "layers": [layer_brief(info) for info in layer_info],
        "statistics": {
            "layers_in_column": len(frames),
            "adopted_segment_start_index": start,
            "adopted_segment_end_index": end,
            "adopted_segment_layers": length,
            "regular_boxes_total": len(regular_boxes),
            "regular_readable_in_column": sum(item["readable"] for item in regular_reports),
            "regular_preserved_in_segment": len(preserved_regular),
            "key_locations_total": len(key_boxes),
            "key_locations_verified_in_segment": best["key_measurable"],
            "plan_height_difference_um": height.get("delta_second_minus_first_um"),
            "regular_score_threshold": params["regular_score"],
            "peak_margin_threshold": params["peak_margin"],
            "common_center_fraction_threshold": params["minimum_common_fraction"],
        },
        "recommendation": {
            "start_index": start,
            "end_index": end,
            "length": length,
            "layers": [layer_brief(info) for info in segment_info],
            "preserved_regular_boxes": preserved_regular,
            "missing_regular_boxes": missing_regular,
            "key_status": [
                {"box_id": item["box"]["id"], "role": item["role"], "status": item["status"],
                 "reason_code": item["reason_code"], "focal_z_um": item["focal_z_um"],
                 "message_zh": item["message_zh"], "message_en": item["message_en"]}
                for item in key_reports
            ],
            "plan_height_difference": height,
            "selection_rule": (
                "Maximise verified key locations first, then preserved regular boxes, "
                "then peak strength; ties prefer the longer segment and earlier start."
            ),
        },
        "regular_boxes": regular_reports,
        "key_boxes": key_reports,
        "full_column_key_peaks": full_key_peaks,
        "candidate_segments": [
            {
                "start_index": candidate["start_index"], "end_index": candidate["end_index"],
                "length": candidate["length"],
                "key_measurable": candidate["key_measurable"],
                "regular_preserved": candidate["regular_preserved"],
                "regular_total": len(regular_boxes),
                "strength": candidate["strength"],
                "selected": candidate is best,
            }
            for candidate in ranked[:15]
        ],
        "warnings": warnings,
        "decision": {
            "usable": True,
            "reason": (
                f"Recommended continuous {length}-layer segment (indices {start + 1}–{end} of {len(frames)}); "
                f"regular boxes preserved {len(preserved_regular)}/{len(regular_boxes)}; "
                f"key locations verifiable {best['key_measurable']}/{len(key_boxes)}. "
                "Re-open the saved card and re-box the two key locations for the official height difference."
            ),
        },
        "card_overlay": _overlay_payload(regular_boxes, key_boxes, key_reports),
    }

    arrays = _card_arrays(frames[0].shape, focus_data, best, regular_boxes, key_boxes, key_reports)
    return report, arrays


def _overlay_payload(regular_boxes, key_boxes, key_reports):
    overlay = [
        {"id": box.id, "label": box.label, "points": box.points.tolist(), "role": "regular"}
        for box in regular_boxes
    ]
    for position, box in enumerate(key_boxes):
        status = key_reports[position]["status"] if position < len(key_reports) else NO_PEAK
        overlay.append({
            "id": box.id, "label": box.label, "points": box.points.tolist(),
            "role": "key_first" if position == 0 else "key_second" if position == 1 else "key",
            "status": status,
        })
    return overlay


def _card_arrays(shape, focus_data, best, regular_boxes, key_boxes, key_reports):
    start, end = best["start_index"], best["end_index"]
    sum_score = np.zeros(shape, dtype=np.float64)
    count = np.zeros(shape, dtype=np.int16)
    for index in range(start, end):
        score = focus_data[index]["score"]
        finite = np.isfinite(score)
        sum_score += np.where(finite, score, 0.0)
        count += finite.astype(np.int16)
    main = np.where(count > 0, sum_score / np.maximum(count, 1), np.nan).astype(np.float32)
    support = np.isfinite(main)
    selection = np.zeros(shape, dtype=bool)
    card_regular = np.zeros(shape, dtype=bool)
    card_key = np.zeros(shape, dtype=bool)
    card_peak = np.zeros(shape, dtype=bool)
    for box in regular_boxes:
        selection |= box.mask
        card_regular |= box.mask
    for position, box in enumerate(key_boxes):
        selection |= box.mask
        card_key |= box.mask
        if position < len(key_reports) and key_reports[position]["status"] == VERIFIED:
            peak = key_reports[position]["peak"]
            # Rebuild the accepted triplet's common-centre batch as an evidence plane.
            tri = peak["indices"]
            common = box.crop_mask.copy()
            for layer_i in (tri["before"], tri["middle"], tri["after"]):
                common &= focus_data[layer_i]["valid5"][box.row_slice, box.col_slice]
                common &= focus_data[layer_i]["informative"][box.row_slice, box.col_slice]
            card_peak[box.row_slice, box.col_slice][common] = True
    return {
        "main": main,
        "support": support,
        "selection": selection,
        "card_regular": card_regular,
        "card_key": card_key,
        "card_peak": card_peak,
    }


def axial_card_tool(frames, options):
    """Operations dispatch entry point for the multi-layer axial card."""
    return build_card_report(frames, options)


def verify_final(segment_frames, segment_z, box_specs, options, layer_info=None):
    """Re-verify two freshly re-boxed locations on the adopted segment originals."""
    params = read_card_parameters(options)
    shape = segment_frames[0].shape
    if any(frame.shape != shape for frame in segment_frames):
        raise InputError("The adopted segment originals must share one detector grid.")
    z_values = read_z_values({"z_values": segment_z}, segment_frames) if segment_z is not None else \
        read_z_values(options, segment_frames)
    if not isinstance(box_specs, (list, tuple)) or len(box_specs) != 2:
        raise InputError("Final verification needs exactly two re-circled key boxes.")
    boxes = [parse_box(box_specs[0], shape, "Final key", 0), parse_box(box_specs[1], shape, "Final key", 1)]
    if layer_info is None:
        layer_info = [
            {"index": i, "z_um": z_values[i], "name": frame.metadata.name,
             "captured_at": frame.metadata.captured_at, "capture_id": None}
            for i, frame in enumerate(segment_frames)
        ]
    focus_data = build_focus_data(segment_frames, params["minimum_structure"])
    indices = list(range(len(segment_frames)))
    first = analyze_key_box(boxes[0], indices, focus_data, z_values, layer_info, params, "first")
    second = analyze_key_box(boxes[1], indices, focus_data, z_values, layer_info, params, "second")
    both = first["status"] == VERIFIED and second["status"] == VERIFIED
    difference = _height_difference(first, second) if both else {
        "available": False,
        "reason_code": "both_locations_must_verify",
        "first_status": first["status"], "second_status": second["status"],
    }
    return {
        "card_kind": CARD_OPERATION,
        "verdict": "verified" if both else "missing_evidence",
        "reported_difference": bool(both),
        "height_difference_um": difference.get("delta_second_minus_first_um"),
        "first_z_um": difference.get("first_z_um"),
        "second_z_um": difference.get("second_z_um"),
        "difference": difference,
        "first": first,
        "second": second,
        "parameters": {
            key: (rounded(params[key], 6) if isinstance(params[key], float) else params[key])
            for key in DEFAULT_PARAMS
        },
        "legend": (
            "定稿核准：两处分别在采用段实际原照上重建同一批 5×5 公共中心与 60 分位焦峰；"
            "两处均唯一合格才报告第二处减第一处的实际焦高及所用三层。"
        ),
    }
