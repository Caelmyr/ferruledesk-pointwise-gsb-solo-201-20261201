"""Measured clock-face paths and the opposed-rim distances an operator can recheck."""

from dataclasses import dataclass

import numpy as np

from .colour import luminance_from_frame
from .ferrule import Face, ZONE_NAMES, fraction, robust_read
from .ring_landmarks import RadialSweep, mark_pixels
from .spatial import sample
from .values import InputError, integer, rounded, value_range


@dataclass(frozen=True)
class ClockGrid:
    angles_deg: np.ndarray
    radii_um: np.ndarray
    positions: np.ndarray

    @classmethod
    def build(cls, face, options):
        zone = integer(options.get("zone", 3), "Inspection zone", 1, len(ZONE_NAMES))
        lower, upper = (0, *face.radii_um)[zone - 1:zone + 1]
        from_angle = value_range(options.get("from_deg", 0), "Starting angle (degrees)", 0, 359.999)
        sweep = value_range(options.get("sweep_deg", 360), "Clockwise sweep (degrees)", 1, 360)
        across = integer(options.get("radial_samples", 7), "Samples across the ring", 2, 50)
        steps = integer(options.get("angle_samples", 72), "Samples along the sweep", 4, 480)
        inward = value_range(options.get("inset_um", 1), "Inset from ring edges (µm)", 0, (upper - lower) / 2)
        radii = np.linspace(lower + inward, upper - inward, across)
        angles = (from_angle + np.arange(steps) * sweep / steps) % 360
        trig = np.radians(angles)
        directions = np.column_stack([np.sin(trig), -np.cos(trig)])
        positions = np.asarray(face.center) + directions[:, None, :] * radii[None, :, None] / face.pitch_um
        return cls(angles, radii, positions)

    def measure(self, light, valid):
        values, _ = sample(light, valid, self.positions.reshape(-1, 2), min_support=.995)
        return values.reshape(self.positions.shape[:2])


def clock_track(frame, options):
    face = Face.read(frame, options)
    clock = ClockGrid.build(face, options)
    light, supported = luminance_from_frame(frame)
    intensity = clock.measure(light, supported)
    observed = np.isfinite(intensity)
    watched = mark_pixels(frame.shape, clock.positions[observed])
    missing = mark_pixels(frame.shape, clock.positions[~observed]) & ~watched
    rows = []
    for angle, readings, qualified in zip(clock.angles_deg, intensity, observed, strict=True):
        values = readings[qualified]
        stats = robust_read(values)
        rows.append({
            "clock_deg": rounded(angle, 5),
            "count": stats["count"],
            "minimum": rounded(np.min(values), 6) if len(values) else None,
            "median": stats["median"],
            "maximum": rounded(np.max(values), 6) if len(values) else None,
            "outer_read": rounded(readings[-1], 6),
            "inner_read": rounded(readings[0], 6),
            "actual_fraction": fraction(qualified.sum(), len(readings)),
        })
    usable = int(observed.sum())
    geometry = {
        **face.geometry(),
        "track_radii_um": [rounded(radius, 6) for radius in clock.radii_um],
        "angular_order": "Clockwise from the top of the original camera image.",
    }
    return {
        "title": "Clock-face ring sampling",
        "geometry": geometry,
        "statistics": {
            "angular_positions": len(rows),
            "complete_positions": sum(row["count"] == len(clock.radii_um) for row in rows),
            "blank_positions": sum(not row["count"] for row in rows),
            "available_points": usable,
            "requested_points": int(observed.size),
        },
        "clock_positions": rows,
        "legend": "Readings at unacquired positions remain empty. The overlay shows actual detector sites behind the clock positions.",
    }, {"main": np.where(watched, light, np.nan), "support": watched, "selection": watched, "gaps": missing}


def paired_edges(rays, xy):
    count = len(rays)
    half = count // 2
    lookup = dict(xy)
    return [(index, index + half, lookup.get(index), lookup.get(index + half)) for index in range(half)]


def line_angle(a, b):
    delta = b - a
    return float(np.degrees(np.arctan2(delta[0], -delta[1])) % 180)


def ring_diameters(frame, options):
    face = Face.read(frame, options)
    zone = integer(options.get("zone", 2), "Rim to check", 1, len(ZONE_NAMES))
    directions = integer(options.get("diameter_count", 12), "Opposed diameter directions", 4, 72)
    low_contrast = value_range(options.get("minimum_gradient", .018), "Minimum rim gradient", .001, .5)
    target = face.radii_um[zone - 1] * 2
    deviation = value_range(options.get("tolerance_um", 3), "Allowed diameter departure (µm)", 0, target)
    sweep = RadialSweep.read(frame, face, zone, {**options, "rays": directions * 2})
    rays, landmarks = sweep.evidence(low_contrast, 0)
    positions, outlying, usable, rows = [], [], [], []
    for left, right, a, b in paired_edges(rays, landmarks):
        measured = a is not None and b is not None
        row = {
            "direction_deg": rays[left]["angle_deg"],
            "a_observed": a is not None,
            "b_observed": b is not None,
            "diameter_um": None, "depart_um": None, "observed_axis_deg": None,
            "within_tolerance": None,
        }
        if measured:
            physical = float(np.linalg.norm(a - b) * face.pitch_um)
            midpoint = (a + b) / 2
            acceptable = abs(physical - target) <= deviation
            usable.append(physical)
            positions.extend([a, b])
            if not acceptable:
                outlying.extend([a, b])
            row.update(diameter_um=rounded(physical, 5), depart_um=rounded(physical - target, 5),
                       observed_axis_deg=rounded(line_angle(a, b), 4), within_tolerance=acceptable,
                       a_x=rounded(a[0], 4), a_y=rounded(a[1], 4), b_x=rounded(b[0], 4), b_y=rounded(b[1], 4),
                       midpoint_depart_px=rounded(np.linalg.norm(midpoint - np.asarray(face.center)), 5))
        rows.append(row)
    light, valid = luminance_from_frame(frame)
    marks = mark_pixels(frame.shape, positions) & valid
    failures = mark_pixels(frame.shape, outlying) & marks
    usable = np.asarray(usable)
    metrics = robust_read(usable)
    return {
        "title": "Opposed rim diameter readings",
        "geometry": face.geometry(),
        "statistics": {
            "nominal_diameter_um": rounded(target, 5),
            "opposed_pairs_requested": directions,
            "opposed_pairs_measured": metrics["count"],
            "measured_diameter_median_um": metrics["median"],
            "measured_diameter_span_um": rounded(np.ptp(usable), 5) if usable.size else None,
            "outside_tolerance_pairs": sum(row["within_tolerance"] is False for row in rows),
        },
        "diameters": rows,
        "legend": "A diameter requires measured landmarks on both sides. The method does not fill a missing rim from the opposite side.",
    }, {"main": np.where(face.domain & valid, light, np.nan), "support": face.domain & valid,
        "edge": marks, "unusual": failures}


def _checked_window(start, end, length):
    first = int(np.floor(start))
    last = int(np.ceil(end))
    return slice(max(first, 0), min(last, length))


def chord_intensity(frame, options):
    """Summarize lateral profiles using signed offsets from a physical circle center."""
    face = Face.read(frame, options)
    zone = integer(options.get("zone", 2), "Inspection zone", 1, len(ZONE_NAMES))
    radius = face.radii_um[zone - 1]
    magnitude = value_range(options.get("offset_um", 0), "Offset from center (µm)", -radius, radius)
    axis = integer(options.get("axis", 0), "Horizontal (0) or vertical (1)", 0, 1)
    thickness = value_range(options.get("strip_um", face.pitch_um * 3), "Reference strip width (µm)",
                            face.pitch_um, 80)
    if abs(magnitude) + thickness / 2 > radius:
        raise InputError("Keep both edges of the reference strip within the selected ring.")
    origin = np.asarray(face.center)
    shift = magnitude / face.pitch_um
    cross = thickness / (2 * face.pitch_um)
    sign = origin[1 - axis] + shift
    shape = frame.shape if axis == 0 else frame.shape[::-1]
    rows = _checked_window(sign - cross, sign + cross + 1, shape[0])
    if not rows.stop > rows.start:
        raise InputError("The requested strip is outside the original frame.")
    values, support = luminance_from_frame(frame)
    domain = (face.radius <= radius) & support
    data, visible = (values, domain) if axis == 0 else (values.T, domain.T)
    stripe = np.zeros(data.shape, dtype=bool)
    stripe[rows] = visible[rows]
    measurement = []
    for index in np.flatnonzero(stripe.any(axis=0)):
        block = stripe[:, index]
        samples = data[block, index]
        measurement.append({"detector_station": int(index),
                            "offset_um": rounded((index - origin[axis]) * face.pitch_um, 6),
                            **robust_read(samples)})
    watched = stripe if axis == 0 else stripe.T
    return {
        "title": "Offset chord reflectance",
        "geometry": face.geometry(),
        "statistics": {"offset_um": magnitude, "strip_um": thickness,
                       "stations_measured": len(measurement), "observed_sites": int(watched.sum())},
        "chord_stations": measurement,
        "legend": "Positions are measured relative to the stored circle center; unobserved columns or rows do not contribute.",
    }, {"main": np.where(watched, values, np.nan), "support": watched, "selection": watched}
