"""Inspect a specified rim for interruptions without merging missing detector arcs."""

from dataclasses import dataclass

import numpy as np

from .colour import luminance_from_frame
from .ferrule import Face, ZONE_NAMES, fraction
from .ring_landmarks import mark_pixels
from .spatial import sample
from .values import InputError, integer, rounded, value_range


STATUSES = ("intact", "weak transition", "recessed edge", "unobserved")


@dataclass(frozen=True)
class Trace:
    angle_deg: float
    points: np.ndarray
    distance_px: np.ndarray
    samples: np.ndarray
    nominal_px: float

    def _band(self, inner):
        centers = self.distance_px
        if inner:
            return (centers < self.nominal_px - 1.5) & (centers >= self.nominal_px - 4.0)
        return (centers > self.nominal_px + 1.5) & (centers <= self.nominal_px + 4.0)

    def test(self, limit, recess_px, minimum_support):
        inner, outer = self._band(True), self._band(False)
        valid = np.isfinite(self.samples)
        expected = int(inner.sum() + outer.sum())
        usable = int((valid & (inner | outer)).sum())
        portion = usable / expected
        expected_inner = int(inner.sum())
        expected_outer = int(outer.sum())
        if portion < minimum_support or (valid & inner).sum() < expected_inner / 2 or (valid & outer).sum() < expected_outer / 2:
            return "unobserved", None, None, portion
        transition = float(np.median(self.samples[inner & valid]) - np.median(self.samples[outer & valid]))
        candidate = self.gradient_edge(transition)
        if abs(transition) < limit or candidate is None:
            return "weak transition", transition, candidate, portion
        if candidate < self.nominal_px - recess_px:
            return "recessed edge", transition, candidate, portion
        return "intact", transition, candidate, portion

    def gradient_edge(self, contrast):
        gradients = np.diff(self.samples)
        centers = (self.distance_px[:-1] + self.distance_px[1:]) / 2
        actual = np.isfinite(gradients) & (np.abs(centers - self.nominal_px) <= 4.5)
        if not actual.any():
            return None
        aligned = (-1 if contrast >= 0 else 1) * gradients
        usable = np.where(actual, aligned, -np.inf)
        best = int(np.argmax(usable))
        return float(centers[best]) if usable[best] > 0 else None

    def coordinate(self, radius_px):
        idx = int(np.argmin(np.abs(self.distance_px - radius_px)))
        return self.points[idx]


def trace_grid(frame, face, zone, count):
    light, support = luminance_from_frame(frame)
    selected = face.radii_um[zone - 1] / face.pitch_um
    distances = selected + np.linspace(-5, 5, 21)
    if np.any(distances <= 0):
        raise InputError("Rim-interruption tracking needs a radius above five detector pixels.")
    angles = np.arange(count) * 360 / count
    radians = np.deg2rad(angles)
    axes = np.stack([np.sin(radians), -np.cos(radians)], axis=1)
    positions = np.asarray(face.center) + axes[:, None, :] * distances[None, :, None]
    signals, _ = sample(light, support, positions.reshape(-1, 2), min_support=.995)
    signals = signals.reshape(positions.shape[:2])
    return [Trace(angle, coords, distances, values, selected)
            for angle, coords, values in zip(angles, positions, signals, strict=True)]


def _linear_spans(statuses):
    rows = []
    first = 0
    for index in range(1, len(statuses)):
        if statuses[index] != statuses[first]:
            rows.append((statuses[first], first, index))
            first = index
    rows.append((statuses[first], first, len(statuses)))
    return rows


def contiguous_arcs(labels, radius_um):
    linear = _linear_spans(labels)
    if len(linear) > 1 and linear[0][0] == linear[-1][0]:
        name, x0, x1 = linear.pop()
        first = linear.pop(0)
        linear.append((name, x0, x1 + first[2]))
    width = 360 / len(labels)
    result = []
    for kind, start, end in linear:
        span = (end - start) * width
        result.append({
            "status": kind,
            "from_clock_deg": rounded(start * width, 4),
            "to_clock_deg": rounded((end * width) % 360, 4),
            "span_deg": rounded(span, 4),
            "arc_um_at_nominal_radius": rounded(np.deg2rad(span) * radius_um, 4),
            "rays": end - start,
        })
    return result


def interruption_check(frame, options):
    face = Face.read(frame, options)
    zone = integer(options.get("zone", 2), "Ring to track", 1, len(ZONE_NAMES))
    count = integer(options.get("rays", 108), "Clockwise rays", 24, 360)
    limit = value_range(options.get("minimum_contrast", .045), "Minimum rim contrast", .002, .6)
    recess = value_range(options.get("recess_um", 1.3), "Minimum radial recess (µm)", .01, 12) / face.pitch_um
    required = value_range(options.get("minimum_support", .82), "Minimum two-sided support", .4, 1)
    radius_um = face.radii_um[zone - 1]
    traces = trace_grid(frame, face, zone, count)
    details, observed, flagged, missing = [], [], [], []
    for trace in traces:
        name, contrast, radius, used = trace.test(limit, recess, required)
        coordinate = trace.coordinate(radius if radius is not None else trace.nominal_px)
        details.append({
            "clock_deg": rounded(trace.angle_deg, 5),
            "status": name, "supported_fraction": rounded(used, 5),
            "light_transition": rounded(contrast, 6),
            "radius_um": rounded(radius * face.pitch_um, 5) if radius is not None else None,
            "detector_x": rounded(coordinate[0], 3), "detector_y": rounded(coordinate[1], 3),
        })
        if name == "unobserved":
            missing.append(coordinate)
            continue
        observed.append(coordinate)
        if name in ("weak transition", "recessed edge"):
            flagged.append(coordinate)
    labels = [row["status"] for row in details]
    arcs = contiguous_arcs(labels, radius_um)
    light, valid = luminance_from_frame(frame)
    observed_at = mark_pixels(frame.shape, observed) & valid
    uncertain = mark_pixels(frame.shape, missing)
    abnormal = mark_pixels(frame.shape, flagged) & valid
    return {
        "title": "Rim interruption survey",
        "geometry": face.geometry(),
        "statistics": {
            "ring": ZONE_NAMES[zone - 1],
            "rays": count,
            "observed_fraction": fraction(len(observed), count),
            "weak_transition_rays": labels.count("weak transition"),
            "recessed_rays": labels.count("recessed edge"),
            "unobserved_rays": labels.count("unobserved"),
        },
        "arcs": arcs,
        "ray_evidence": details,
        "legend": "A dark or weak rim and an unobserved arc are separate findings. Arc lengths use the chosen nominal radius.",
    }, {"main": np.where(valid, light, np.nan), "support": valid, "edge": observed_at,
        "gaps": uncertain, "unusual": abnormal}
