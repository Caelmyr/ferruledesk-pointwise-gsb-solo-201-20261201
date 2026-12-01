"""Replay saved particle sites against one registered repeat microscope image."""

from itertools import product

import numpy as np
from scipy import ndimage

from .ferrule import ZONE_NAMES, fraction
from .repeat_visit import AlignedPair
from .values import InputError, rounded, value_range


def support_mean(light, measured, window):
    weights = ndimage.uniform_filter(measured.astype(float), size=window, mode="constant")
    sum_value = ndimage.uniform_filter(np.where(measured, light, 0.), size=window, mode="constant")
    eligible = measured & (weights >= .7)
    result = np.full(light.shape, np.nan)
    np.divide(sum_value, weights, out=result, where=eligible)
    return result, eligible


def _local_components(candidates, count, minimum_px):
    labels, _ = ndimage.label(candidates, structure=np.ones((3, 3), dtype=bool))
    sizes = np.bincount(labels.ravel())
    keep = np.flatnonzero(sizes >= minimum_px)
    keep = [int(index) for index in keep if index]
    keep.sort(key=lambda index: (-sizes[index], index))
    limited = keep[:count]
    return labels, limited, len(keep)


def candidate_grid(face, labels, inventory, post, second_available, threshold, clear_limit, minimum_common):
    names = ["unchanged", "cleared", "partial or shifted", "no common evidence"]
    masks = {key: np.zeros(face.shape, dtype=bool) for key in names}
    tested = []
    for token in inventory:
        sites = labels == token
        present = sites & second_available
        rows, cols = np.nonzero(sites)
        common = int(present.sum())
        remain = int((present & (post >= threshold)).sum())
        measured_fraction = common / len(rows)
        persistent_fraction = remain / common if common else None
        if measured_fraction < minimum_common:
            status = "no common evidence"
        elif persistent_fraction is not None and persistent_fraction <= clear_limit:
            status = "cleared"
        elif persistent_fraction is not None and persistent_fraction >= 1 - clear_limit:
            status = "unchanged"
        else:
            status = "partial or shifted"
        masks[status] |= sites
        zones = sorted(set(face.zone_index[sites]) - {0})
        tested.append({
            "component": token,
            "result": status,
            "original_candidate_pixels": len(rows),
            "original_candidate_area_um2": rounded(len(rows) * face.pitch_um**2, 5),
            "observed_after": common,
            "still_dark_pixels": remain,
            "repeat_coverage": rounded(measured_fraction, 6),
            "persistent_fraction": rounded(persistent_fraction, 6),
            "zones": ", ".join(ZONE_NAMES[i - 1] for i in zones),
            "center_x": rounded(cols.mean(), 4), "center_y": rounded(rows.mean(), 4),
        })
    return tested, masks


def wipe_particle_replay(before, after, options):
    pair = AlignedPair.read(before, after, options)
    width = value_range(options.get("background_um", 12), "Local background diameter (µm)", pair.face.pitch_um * 3, 250)
    threshold = value_range(options.get("particle_contrast", .08), "Original dark departure", .001, .8)
    minimum_area = value_range(options.get("minimum_area_um2", 5), "Smallest particle (µm²)", .01, 500)
    clear_limit = value_range(options.get("minor_fraction", .18), "Fraction considered minor", .005, .45)
    minimum_common = value_range(options.get("minimum_common", .90), "Required repeat coverage of one particle", .1, 1)
    size = int(round(width / pair.face.pitch_um)) | 1
    if size > 81:
        raise InputError("The comparison window cannot exceed 81 detector pixels.")
    base, has_first_bg = support_mean(pair.before_light, pair.before_support, size)
    next_base, has_second_bg = support_mean(pair.after_light, pair.after_support, size)
    first_dark = base - pair.before_light
    second_dark = next_base - pair.after_light
    candidates = has_first_bg & (first_dark >= threshold)
    limit = max(1, int(np.ceil(minimum_area / pair.face.pitch_um**2)))
    labels, inventory, full_count = _local_components(candidates, 100, limit)
    rows, masks = candidate_grid(pair.face, labels, inventory, second_dark, has_second_bg,
                                 threshold, clear_limit, minimum_common)
    delta_known = has_first_bg & has_second_bg
    summary = {key.replace(" ", "_"): sum(row["result"] == key for row in rows) for key in masks}
    summary["reported_particles"] = len(rows)
    summary["available_particles"] = full_count
    summary["common_background_pixels"] = int(delta_known.sum())
    return {
        "title": "Particle sites after a wipe",
        "geometry": pair.face.geometry(),
        "matrix": pair.matrix.tolist(),
        "fit_markers": pair.registration.get("markers", []),
        "statistics": summary,
        "particle_replay": rows,
        "legend": "The reported sites are optical candidates compared at their original coordinates in the chosen second image.",
    }, {
        "main": np.where(delta_known, first_dark - second_dark, np.nan),
        "support": delta_known,
        "selection": masks["cleared"],
        "unusual": masks["unchanged"],
        "uncertain": masks["partial or shifted"] | masks["no common evidence"],
        "gaps": pair.face.domain & ~delta_known,
    }


def paired_support(before, after, options):
    pair = AlignedPair.read(before, after, options)
    common = pair.common
    grids = {
        "both": common,
        "before only": pair.before_support & ~pair.after_support,
        "after only": pair.after_support & ~pair.before_support,
        "missing in both": pair.face.domain & ~pair.before_support & ~pair.after_support,
    }
    zone_codes = pair.face.zone_index
    rows = []
    for (index, label), (name, mask) in product(enumerate(ZONE_NAMES, start=1), grids.items()):
        zone = zone_codes == index
        count = int(np.count_nonzero(mask & zone))
        rows.append({
            "zone": label, "source_relation": name, "pixel_count": count,
            "share_in_detector": fraction(count, zone.sum()),
            "area_um2": rounded(count * pair.face.pitch_um**2, 4),
        })
    return {
        "title": "Matched pair support ledger",
        "geometry": pair.face.geometry(),
        "matrix": pair.matrix.tolist(),
        "statistics": {name.replace(" ", "_"): int(mask.sum()) for name, mask in grids.items()},
        "support_classes": rows,
        "legend": "Defines the joint detector support for these two views. Separate regions may not support a paired measurement.",
    }, {"main": np.where(common, pair.after_light, np.nan), "support": common,
        "selection": grids["after only"], "unusual": grids["before only"],
        "gaps": grids["missing in both"]}
