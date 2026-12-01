"""Native rim landmarks and a bounded, reviewable ring-circle fit."""

from dataclasses import dataclass

import numpy as np

from .colour import luminance_from_frame
from .ferrule import Face, ZONE_NAMES
from .spatial import sample
from .values import InputError, integer, rounded, value_range


@dataclass(frozen=True)
class RadialSweep:
    origin: np.ndarray
    angles: np.ndarray
    offsets: np.ndarray
    coordinates: np.ndarray
    levels: np.ndarray

    @classmethod
    def read(cls, frame, face, zone, options):
        angles = integer(options.get("rays", 36), "Number of rim rays", 8, 144)
        reference_px = face.radii_um[zone - 1] / face.pitch_um
        default_half = min(9., reference_px / 4)
        half = value_range(options.get("search_half_px", default_half), "Search half-width (pixels)", 1, 40)
        if reference_px <= half + 1:
            raise InputError("Use a narrower search band around the selected ring.")
        distances = np.arange(reference_px - half, reference_px + half + .25, .5)
        radians = np.arange(angles) * (2 * np.pi / angles)
        directions = np.column_stack([np.cos(radians), -np.sin(radians)])
        origin = np.asarray(face.center)
        coords = origin + directions[:, None, :] * distances[None, :, None]
        primary, valid = luminance_from_frame(frame)
        sampled, _ = sample(primary, valid, coords.reshape(-1, 2))
        return cls(origin, radians, distances, coords, sampled.reshape(coords.shape[:2]))

    def evidence(self, minimum_contrast, required_sign):
        delta = np.diff(self.levels, axis=1)
        midpoint = (self.coordinates[:, :-1] + self.coordinates[:, 1:]) / 2.
        rows, positions = [], []
        for edge, coordinates, radians in zip(delta, midpoint, self.angles, strict=True):
            present = np.isfinite(edge)
            strength = np.abs(edge) if required_sign == 0 else edge * required_sign
            strength = np.where(present, strength, -np.inf)
            index = int(np.argmax(strength))
            record = {
                "angle_deg": rounded(np.degrees(radians), 3),
                "valid_gradients": int(present.sum()),
                "candidate_x": None, "candidate_y": None,
                "gradient": None, "radius_px": None,
                "observed": False,
            }
            if present[index] and strength[index] >= minimum_contrast:
                xy = coordinates[index]
                position = np.linalg.norm(xy - self.origin)
                record.update(candidate_x=rounded(xy[0], 5), candidate_y=rounded(xy[1], 5),
                              gradient=rounded(edge[index], 6), radius_px=rounded(position, 5), observed=True)
                positions.append((len(rows), xy))
            rows.append(record)
        return rows, positions


def least_squares_circle(points):
    origin = points.mean(axis=0)
    centered = points - origin
    rows = np.column_stack([2 * centered, np.ones(centered.shape[0])])
    target = np.einsum("ij,ij->i", centered, centered)
    coeff, _, rank, sigma = np.linalg.lstsq(rows, target, rcond=None)
    if rank < 3:
        return None
    center = coeff[:2] + origin
    radius_squared = coeff[-1] + coeff[0]**2 + coeff[1]**2
    if radius_squared <= 0:
        return None
    return center, float(np.sqrt(radius_squared)), float(sigma[0] / sigma[-1])


def largest_gap(angles):
    ordered = np.sort(np.asarray(angles))
    if not len(ordered):
        return 360.
    return float(np.max(np.diff(np.r_[ordered, ordered[0] + 360])))


def mark_pixels(shape, points):
    result = np.zeros(shape, dtype=bool)
    if len(points):
        rounded_xy = np.rint(np.asarray(points)).astype(int)
        x, y = rounded_xy.T
        actual = (x >= 0) & (x < shape[1]) & (y >= 0) & (y < shape[0])
        result[y[actual], x[actual]] = True
    return result


def ring_fit(frame, options):
    face = Face.read(frame, options)
    zone = integer(options.get("zone", 2), "Ring to observe", 1, len(ZONE_NAMES))
    minimum = value_range(options.get("minimum_gradient", .022), "Minimum rim gradient", .001, .5)
    deviation = value_range(options.get("maximum_residual_px", 3.0), "Maximum radial residual (pixels)", .1, 25)
    minimum_arc = value_range(options.get("minimum_arc_deg", 180.), "Minimum occupied arc", 40, 330)
    direction = integer(options.get("edge_direction", 0), "Edge direction", -1, 1)
    sweep = RadialSweep.read(frame, face, zone, options)
    rows, landmarks = sweep.evidence(minimum, direction)
    indexes = np.asarray([index for index, _ in landmarks], dtype=int)
    points = np.asarray([value for _, value in landmarks], dtype=float).reshape(-1, 2)
    angles = [rows[index]["angle_deg"] for index in indexes]
    observed_arc = 360 - largest_gap(angles)
    fit = least_squares_circle(points) if len(points) >= 4 and observed_arc >= minimum_arc else None
    residual = None
    recommendation = None
    condition = None
    if fit is not None:
        center, radius, condition = fit
        errors = np.linalg.norm(points - center, axis=1) - radius
        residual = float(np.sqrt(np.mean(errors**2)))
        for index, error in zip(indexes, errors, strict=True):
            rows[index]["residual_px"] = rounded(error, 5)
        if np.max(np.abs(errors)) <= deviation and 0 <= center[0] < frame.shape[1] and 0 <= center[1] < frame.shape[0]:
            recommendation = {"center_px": [rounded(value, 6) for value in center],
                              "radius_px": rounded(radius, 6), "radius_um": rounded(radius * face.pitch_um, 6)}
    light, valid = luminance_from_frame(frame)
    selected = mark_pixels(frame.shape, points) & valid
    bounds = face.bounds()
    yy, xx = np.ogrid[:frame.shape[0], :frame.shape[1]]
    display_domain = ((xx >= bounds[0]) & (xx < bounds[2]) & (yy >= bounds[1]) & (yy < bounds[3]))
    display_support = valid & (display_domain | selected)
    return {
        "title": "Rim landmark circle check",
        "geometry": face.geometry(),
        "statistics": {"ring": ZONE_NAMES[zone - 1], "rays": len(rows), "landmarks": len(points),
                       "occupied_arc_deg": rounded(observed_arc, 3), "fit_rms_px": rounded(residual, 5),
                       "condition": rounded(condition, 4)},
        "rim_landmarks": rows,
        "recommendation": recommendation,
        "decision": {"usable": recommendation is not None,
                     "reason": "The available edge segments support a circle." if recommendation else
                     "Visible edge segments did not support an unambiguous circle within the configured tolerance."},
        "legend": "Proposes one circular guide from measured edges. Never changes the original center or photo.",
    }, {"main": np.where(display_support, light, np.nan), "support": display_support,
        "edge": selected}
