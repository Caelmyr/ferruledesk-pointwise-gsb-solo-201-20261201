"""Traceable optical candidates measured at native sites and physical scale."""

from dataclasses import dataclass

import numpy as np
from scipy import ndimage

from .colour import luminance_from_frame
from .ferrule import Face, ZONE_NAMES, fraction, robust_read
from .values import InputError, integer, rounded, value_range


CONNECTIVITY = ndimage.generate_binary_structure(2, 2)


@dataclass(frozen=True)
class SurfaceView:
    face: Face
    light: np.ndarray
    observed: np.ndarray

    @classmethod
    def from_frame(cls, frame, options):
        face = Face.read(frame, options)
        light, valid = luminance_from_frame(frame)
        return cls(face, light, valid & face.domain)

    def local_baseline(self, diameter_um):
        width = max(3, int(round(diameter_um / self.face.pitch_um)) | 1)
        if width > 81:
            raise InputError("The background window exceeds 81 detector pixels at this scale.")
        support = ndimage.uniform_filter(self.observed.astype(float), size=width, mode="constant")
        filtered = ndimage.uniform_filter(
            np.where(self.observed, self.light, 0.), size=width, mode="constant"
        )
        usable = self.observed & (support >= .7)
        baseline = np.full(self.face.shape, np.nan)
        np.divide(filtered, support, out=baseline, where=usable)
        return baseline, usable


def zone_names_at(face, rows, columns):
    codes = sorted(set(face.zone_index[rows, columns]) - {0})
    return [ZONE_NAMES[index - 1] for index in codes]


def component_axes(rows, columns, pitch):
    if len(rows) < 2:
        return pitch, pitch, None
    points = np.stack([columns, rows], axis=1).astype(float)
    centered = points - points.mean(axis=0)
    _, vectors = np.linalg.eigh(centered.T @ centered)
    along = centered @ vectors
    width, length = np.ptp(along, axis=0) + 1
    direction = vectors[:, -1]
    angle = np.degrees(np.arctan2(-direction[1], direction[0])) % 180
    return float(length * pitch), float(width * pitch), rounded(angle, 2)


def component_rows(mask, measured, cue, face, minimum_pixels, minimum_length_um=0, shape_ratio=0):
    components, count = ndimage.label(mask, structure=CONNECTIVITY)
    ids, sizes, selected = [], [], np.zeros(face.shape, dtype=bool)
    slices = ndimage.find_objects(components)
    border = ndimage.binary_dilation(face.domain & ~measured, structure=CONNECTIVITY)
    for index, bounds in enumerate(slices, start=1):
        if bounds is None:
            continue
        row_idx, col_idx = np.nonzero(components[bounds] == index)
        if len(row_idx) < minimum_pixels:
            continue
        row_idx += bounds[0].start
        col_idx += bounds[1].start
        pitch = face.pitch_um
        candidate_length, candidate_width, angle = component_axes(row_idx, col_idx, pitch)
        if candidate_length < minimum_length_um or candidate_length / candidate_width < shape_ratio:
            continue
        selected[row_idx, col_idx] = True
        position = [rounded(col_idx.mean(), 3), rounded(row_idx.mean(), 3)]
        sizes.append(len(row_idx))
        ids.append({
            "component": index,
            "pixels": len(row_idx),
            "area_um2": rounded(len(row_idx) * pitch**2, 4),
            "length_um": rounded(candidate_length, 4),
            "width_um": rounded(candidate_width, 4),
            "angle_deg": angle,
            "center_px": position,
            "bounds_xyxy": [int(col_idx.min()), int(row_idx.min()), int(col_idx.max()) + 1, int(row_idx.max()) + 1],
            "zones": ", ".join(zone_names_at(face, row_idx, col_idx)),
            "partially_observed": bool(np.any(border[row_idx, col_idx])),
            "peak_departure": rounded(np.max(np.abs(cue[row_idx, col_idx])), 6),
        })
    ids.sort(key=lambda row: (-row["area_um2"], row["component"]))
    return ids, selected, sum(sizes), count


def aperture_statistics(face, support, selected):
    groups = []
    for i, name in enumerate(ZONE_NAMES, start=1):
        actual = support & (face.zone_index == i)
        total = int(actual.sum())
        candidate = int((actual & selected).sum())
        groups.append({
            "zone": name,
            "observed_pixels": total,
            "candidate_pixels": candidate,
            "candidate_area_um2": rounded(candidate * face.pitch_um**2, 4),
            "candidate_share_on_observed": fraction(candidate, total),
        })
    return groups


def particle_survey(frame, options):
    image = SurfaceView.from_frame(frame, options)
    width = value_range(options.get("window_um", 11), "Background window (µm)", image.face.pitch_um * 3, 300)
    cutoff = value_range(options.get("threshold", .055), "Local dark departure", .001, 1)
    minimum_area = value_range(options.get("minimum_area_um2", 3), "Minimum particle area (µm²)", .001, 100000)
    baseline, measure = image.local_baseline(width)
    contrast = baseline - image.light
    minimum_pixels = max(1, int(np.ceil(minimum_area / image.face.pitch_um**2)))
    rows, selected, pixels, candidates = component_rows(
        measure & (contrast >= cutoff), measure, contrast, image.face, minimum_pixels
    )
    show = integer(options.get("max_records", 200), "Maximum listed candidates", 1, 500)
    return {
        "title": "Contamination candidates",
        "geometry": image.face.geometry(),
        "statistics": {
            "source_supported": int(image.observed.sum()), "measured_support": int(measure.sum()),
            "component_candidates": candidates, "reported_candidates": len(rows),
            "candidate_pixels": pixels, "listed_candidates": min(len(rows), show),
        },
        "particles": rows[:show],
        "zones": aperture_statistics(image.face, measure, selected),
        "legend": "Dark departures are optical candidates. A missing background leaves a site undecided.",
    }, {"main": contrast, "support": measure, "selection": selected, "gaps": image.face.domain & ~measure}


def directional_response(light, eligible):
    weight = ndimage.gaussian_filter(eligible.astype(float), .8, mode="constant")
    smooth = np.divide(
        ndimage.gaussian_filter(np.where(eligible, light, 0.), .8, mode="constant"),
        weight, out=np.zeros(light.shape, dtype=float), where=weight > 0.05
    )
    hxx = ndimage.gaussian_filter(smooth, 1.05, order=(0, 2), mode="nearest")
    hyy = ndimage.gaussian_filter(smooth, 1.05, order=(2, 0), mode="nearest")
    hxy = ndimage.gaussian_filter(smooth, 1.05, order=(1, 1), mode="nearest")
    total, spread = (hxx + hyy) / 2, np.hypot((hxx - hyy) / 2, hxy)
    along, across = total - spread, total + spread
    sharp_dark_line = np.maximum(across, 0.) * (1 - np.clip(np.abs(along) / (np.abs(across) + 1e-8), 0., 1.))
    return sharp_dark_line, weight


def scratch_survey(frame, options):
    image = SurfaceView.from_frame(frame, options)
    cutoff = value_range(options.get("threshold", .045), "Minimum directional response", .0005, 2)
    length = value_range(options.get("minimum_length_um", 12), "Minimum feature length (µm)", image.face.pitch_um, 1500)
    ratio = value_range(options.get("minimum_axis_ratio", 2.2), "Minimum length-to-width ratio", 1, 25)
    strength, weight = directional_response(image.light, image.observed)
    measured = image.observed & (weight >= .94)
    candidates = measured & (strength >= cutoff)
    rows, keep, pixels, _ = component_rows(candidates, measured, strength, image.face, 3, length, ratio)
    return {
        "title": "Linear scratch candidates",
        "geometry": image.face.geometry(),
        "statistics": {"supported_pixels": int(measured.sum()), "traces": len(rows),
                       "trace_pixels": pixels, "longest_um": max((r["length_um"] for r in rows), default=None)},
        "traces": rows[:200],
        "zones": aperture_statistics(image.face, measured, keep),
        "legend": "An elongated dark response is a candidate scratch. Ends at missing pixels remain unresolved.",
    }, {"main": np.where(measured, strength, np.nan), "support": measured,
        "edge": keep, "gaps": image.face.domain & ~measured}


def glare_survey(frame, options):
    image = SurfaceView.from_frame(frame, options)
    clip = value_range(options.get("clip_level", .97), "Clipped linear light", .5, 1)
    difference = value_range(options.get("threshold", .16), "Minimum local brightness excess", .001, 1)
    width = max(image.face.pitch_um * 3, min(16, image.face.pitch_um * 51))
    baseline, measured = image.local_baseline(width)
    cue = image.light - baseline
    light_patch = measured & (cue >= difference)
    clipped = image.observed & (image.light >= clip)
    rows, kept, pixels, _ = component_rows(light_patch | clipped, image.observed,
                                            np.where(measured, cue, image.light), image.face, 2)
    return {
        "title": "Bright debris and glare",
        "geometry": image.face.geometry(),
        "statistics": {"source_supported": int(image.observed.sum()), "clipped_pixels": int(clipped.sum()),
                       "bright_components": len(rows), "bright_pixels": pixels},
        "bright_regions": rows[:160],
        "zones": aperture_statistics(image.face, image.observed, kept),
        "legend": "Clipped highlights are kept distinct from bright but numerically measured particles.",
    }, {"main": np.where(image.observed, image.light, np.nan), "support": image.observed,
        "glint": kept, "clipping": clipped, "uncertain": image.observed & ~measured}
