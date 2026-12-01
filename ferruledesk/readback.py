"""Reopen a stored finding at one source site and display the measurements it used."""

import numpy as np

from .ferrule import ZONE_NAMES
from .spatial import apply_transform
from .values import InputError, integer, rounded


def _at(plane, x, y):
    value = plane[y, x]
    if np.issubdtype(plane.dtype, np.bool_):
        return bool(value)
    if np.issubdtype(plane.dtype, np.integer):
        return int(value)
    return rounded(value, 7)


def _physical_read(frame, location):
    x, y = location
    scale = frame.metadata.mm_per_pixel * 1000
    nearest = [int(np.rint(x)), int(np.rint(y))]
    i, j = nearest
    inside = 0 <= i < frame.shape[1] and 0 <= j < frame.shape[0]
    observed = bool(inside and frame.valid[j, i])
    return {
        "projected_px": [rounded(x, 5), rounded(y, 5)],
        "nearest_original_px": nearest if inside else None,
        "physical_position_um": [rounded((x + .5) * scale, 5), rounded((y + .5) * scale, 5)],
        "inside_original_frame": inside,
        "source_supported": observed,
        "original_rgb": frame.rgb[j, i].tolist() if observed else None,
    }


def _source_site(frame, index, report, current):
    if index == 0:
        position = current
    else:
        matrix = report.get("matrix")
        if matrix is None:
            return None
        matrix = np.asarray(matrix, dtype=float)
        if matrix.shape != (3, 3) or not np.isfinite(matrix).all():
            raise InputError("The saved projection matrix does not describe detector coordinates.")
        try:
            position = apply_transform(np.asarray([current]), np.linalg.inv(matrix))[0]
        except np.linalg.LinAlgError as exc:
            raise InputError("The saved projection is not invertible.") from exc
    return _physical_read(frame, position)


def result_location(store, result, x_raw, y_raw):
    handles = store.verify_result_sources(result)
    arrays = store.load_result_arrays(result)
    measured = arrays["support"]
    height, width = measured.shape
    x = integer(x_raw, "Finding x", 0, width - 1)
    y = integer(y_raw, "Finding y", 0, height - 1)
    evidence = _at(arrays["main"], x, y) if measured[y, x] else None
    available = []
    for index, handle in enumerate(handles):
        frame = store.load_frame(handle)
        location = _source_site(frame, index, result.report, [x, y])
        available.append({
            "capture_id": handle.id,
            "name": handle.measurement.name,
            "role": handle.measurement.specimen_part,
            "site": location,
        })
    plane_values = {key: _at(plane, x, y) for key, plane in arrays.items() if key not in ("main", "support")}
    zone = None
    if (code := plane_values.get("zone_index")) and 0 < code <= len(ZONE_NAMES):
        zone = ZONE_NAMES[code - 1]
    return {
        "x": x, "y": y, "result_id": result.id, "result_fingerprint": result.fingerprint,
        "measured": bool(measured[y, x]), "value": evidence, "unit": result.report.get("unit"),
        "zone": zone, "planes": plane_values, "sources": available,
        "coordinates": "Secondary source information identifies the nearest original detector code; saved values may use interpolation.",
    }
