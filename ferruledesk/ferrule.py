"""Scale-aware geometry and point measurements on a ferrule microscope frame."""

from dataclasses import dataclass
from functools import cached_property

import numpy as np

from .colour import luminance_from_frame
from .spatial import image_points, sample
from .values import InputError, integer, point, rounded, sequence, value_range


ZONE_NAMES = ("Core", "Cladding", "Contact ring", "Ferrule")
ZONE_LIMIT = 4


@dataclass(frozen=True)
class Face:
    """One operator-defined circle set, expressed in the original detector grid."""

    shape: tuple
    center: tuple
    radii_um: tuple
    pitch_um: float

    @classmethod
    def read(cls, frame, options):
        height, width = frame.shape
        pitch = frame.metadata.mm_per_pixel * 1000
        center = point(options.get("center", [(width - 1) / 2, (height - 1) / 2]), "End-face center")
        if not 0 <= center[0] < width or not 0 <= center[1] < height:
            raise InputError("The end-face center must be on the original image.")
        reference = min(height, width) * pitch / 2
        defaults = [reference * ratio for ratio in (.14, .53, .77, .94)]
        selected = sequence(options.get("radii_um", defaults), "Four inspection radii (µm)", ZONE_LIMIT, ZONE_LIMIT)
        radii = tuple(value_range(value, "Inspection radius (µm)", pitch, min(height, width) * pitch)
                      for value in selected)
        if any(right - left < pitch for left, right in zip((0, *radii), radii)):
            raise InputError("Enter four increasing radii at least one detector pixel apart.")
        return cls(frame.shape, tuple(center), radii, pitch)

    @cached_property
    def radius(self):
        rows, columns = np.ogrid[:self.shape[0], :self.shape[1]]
        return np.hypot(columns - self.center[0], rows - self.center[1]) * self.pitch_um

    @cached_property
    def azimuth(self):
        rows, columns = np.ogrid[:self.shape[0], :self.shape[1]]
        return (np.degrees(np.arctan2(self.center[1] - rows, columns - self.center[0])) + 360) % 360

    @cached_property
    def zone_index(self):
        return np.where(self.radius <= self.radii_um[-1],
                        np.searchsorted(self.radii_um, self.radius, side="left") + 1, 0)

    @cached_property
    def expected_counts(self):
        # Include integer detector locations outside the frame, so cropped zones
        # cannot appear fully inspected just because all remaining pixels are valid.
        radius_px = self.radii_um[-1] / self.pitch_um
        cx, cy = self.center
        x0, y0 = int(np.floor(cx - radius_px)), int(np.floor(cy - radius_px))
        x1, y1 = int(np.ceil(cx + radius_px)), int(np.ceil(cy + radius_px))
        rows, columns = np.ogrid[y0:y1 + 1, x0:x1 + 1]
        distances = np.hypot(columns - cx, rows - cy) * self.pitch_um
        cumulative = [int(np.count_nonzero(distances <= radius)) for radius in self.radii_um]
        return np.diff([0, *cumulative]).tolist()

    @property
    def domain(self):
        return self.zone_index > 0

    def bounds(self):
        radius = self.radii_um[-1] / self.pitch_um
        cx, cy = self.center
        return [
            max(0, int(np.floor(cx - radius))),
            max(0, int(np.floor(cy - radius))),
            min(self.shape[1], int(np.ceil(cx + radius)) + 1),
            min(self.shape[0], int(np.ceil(cy + radius)) + 1),
        ]

    def geometry(self):
        return {
            "center_px": list(self.center),
            "radii_um": list(self.radii_um),
            "pitch_um": self.pitch_um,
            "bounds_xyxy": self.bounds(),
            "zone_names": list(ZONE_NAMES),
            "pixel_coordinates": "Original detector centers. x points right, y points down.",
        }

    def rows(self, support):
        rows = []
        for index, (name, count, inner, outer) in enumerate(
            zip(ZONE_NAMES, self.expected_counts, (0, *self.radii_um), self.radii_um), start=1
        ):
            zone = self.zone_index == index
            selected = int(zone.sum())
            measured = int((zone & support).sum())
            rows.append({
                "zone": name,
                "inner_um": rounded(inner, 4),
                "outer_um": rounded(outer, 4),
                "expected_pixels": count,
                "visible_pixels": selected,
                "measured_pixels": measured,
                "source_gaps": selected - measured,
                "outside_frame": count - selected,
                "coverage": fraction(measured, count),
                "measured_area_um2": rounded(measured * self.pitch_um**2, 3),
            })
        return rows


def fraction(value, count):
    return rounded(value / count, 6) if count else None


def zone_geometry(frame, options):
    face = Face.read(frame, options)
    support = face.domain & frame.valid
    scale = face.pitch_um
    circles = []
    for name, radius in zip(ZONE_NAMES, face.radii_um, strict=True):
        circles.append({
            "zone": name,
            "radius_px": rounded(radius / scale, 5),
            "radius_um": rounded(radius, 5),
            "diameter_um": rounded(2 * radius, 5),
            "ideal_circle_area_um2": rounded(np.pi * radius**2, 3),
        })
    return {
        "title": "Core and cladding geometry",
        "geometry": face.geometry(),
        "statistics": {"center_x_px": face.center[0], "center_y_px": face.center[1],
                       "core_diameter_um": rounded(face.radii_um[0] * 2, 4),
                       "pitch_um": rounded(scale, 6)},
        "circles": circles,
        "legend": "Radii are operator-supplied or training defaults. Check measured support separately.",
    }, {
        "main": np.where(support, face.radius, np.nan),
        "support": support,
        "selection": face.zone_index == 1,
        "zone_index": face.zone_index.astype(np.int32),
    }


def zone_coverage(frame, options):
    face = Face.read(frame, options)
    required = value_range(options.get("minimum_coverage", .98), "Minimum zone coverage", 0.01, 1)
    rows = face.rows(frame.valid)
    for row in rows:
        row["meets_coverage"] = row["coverage"] is not None and row["coverage"] >= required
    gaps = face.domain & ~frame.valid
    support = face.domain & frame.valid
    return {
        "title": "Per-zone original coverage",
        "geometry": face.geometry(),
        "statistics": {"observed_pixels": int(support.sum()), "source_gaps": int(gaps.sum()),
                       "outside_frame": sum(row["outside_frame"] for row in rows),
                       "threshold": required, "zones_meeting_coverage": sum(row["meets_coverage"] for row in rows)},
        "zones": rows,
        "legend": "An unacquired region counts against its zone. Dark measured pixels still count as observed.",
    }, {"main": np.where(support, 1., np.nan), "support": support, "gaps": gaps,
        "zone_index": face.zone_index.astype(np.int32)}


def robust_read(values):
    if not values.size:
        return {"count": 0, "median": None, "p10": None, "p90": None}
    low, center, high = np.quantile(values, [.1, .5, .9])
    return {"count": int(values.size), "median": rounded(center, 6),
            "p10": rounded(low, 6), "p90": rounded(high, 6)}


def radial_profile(frame, options):
    face = Face.read(frame, options)
    pitch = value_range(options.get("bin_um", 5), "Radial sample width (µm)", face.pitch_um / 2,
                        face.radii_um[-1])
    bins = int(np.ceil(face.radii_um[-1] / pitch))
    if bins > 400:
        raise InputError("Use a larger radial sample width, or inspect a smaller area.")
    light, valid = luminance_from_frame(frame)
    support = valid & face.domain
    groups = np.minimum((face.radius / pitch).astype(int), bins - 1)
    rows = []
    for index in range(bins):
        disk = face.domain & (groups == index)
        present = disk & valid
        values = robust_read(light[present])
        rows.append({"inner_um": rounded(index * pitch, 4),
                     "outer_um": rounded(min((index + 1) * pitch, face.radii_um[-1]), 4),
                     "visible_pixels": int(disk.sum()), **values})
    return {
        "title": "Radial reflectance profile",
        "geometry": face.geometry(),
        "statistics": {"bins": bins, "bins_measured": sum(row["count"] > 0 for row in rows),
                       "observed_pixels": int(support.sum())},
        "radial_bins": rows,
        "legend": "Annular bins retain measured samples and leave empty intervals as gaps.",
    }, {"main": np.where(support, light, np.nan), "support": support, "radial_bin": groups}


def sector_balance(frame, options):
    face = Face.read(frame, options)
    choice = integer(options.get("zone", 3), "Zone number", 1, ZONE_LIMIT)
    sectors = integer(options.get("sectors", 12), "Sector count", 4, 72)
    departure = value_range(options.get("maximum_departure", .05), "Maximum sector departure", .001, 1)
    light, valid = luminance_from_frame(frame)
    domain = face.zone_index == choice
    support = valid & domain
    if not np.any(support):
        raise InputError("No original samples are available in this zone.")
    baseline = float(np.median(light[support]))
    labels = np.minimum((face.azimuth / (360 / sectors)).astype(int), sectors - 1)
    bias = np.full(frame.shape, np.nan)
    outliers = np.zeros(frame.shape, dtype=bool)
    rows = []
    for index in range(sectors):
        sector = domain & (labels == index)
        present = sector & valid
        values = robust_read(light[present])
        delta = None if values["median"] is None else values["median"] - baseline
        if delta is not None:
            bias[present] = delta
            outliers[present] = abs(delta) > departure
        rows.append({"angle_start_deg": rounded(index * 360 / sectors, 3),
                     "angle_end_deg": rounded((index + 1) * 360 / sectors, 3),
                     "visible_pixels": int(sector.sum()), **values,
                     "relative_light": rounded(delta, 6) if delta is not None else None})
    return {
        "title": "Annular illumination sectors",
        "geometry": face.geometry(),
        "statistics": {"zone": ZONE_NAMES[choice - 1], "sector_count": sectors,
                       "zone_median": rounded(baseline, 6), "outside_tolerance_pixels": int(outliers.sum())},
        "sectors": rows,
        "legend": "Angles increase counterclockwise from the positive horizontal axis in the original image.",
    }, {"main": bias, "support": support, "unusual": outliers, "gaps": domain & ~valid}


def profile_positions(frame, ends, pitch_um, width_um):
    start, stop = image_points(ends, frame.shape, "Line endpoints", 2, 2)
    delta = stop - start
    length = float(np.linalg.norm(delta))
    if length < 1:
        raise InputError("Choose different endpoints at least one pixel apart.")
    scale = 1000 * frame.metadata.mm_per_pixel
    count = max(2, int(np.ceil(length * scale / pitch_um)) + 1)
    if count > 2000:
        raise InputError("Use a larger profile sample width.")
    center = start + np.linspace(0., 1., count)[:, None] * delta
    perpendicular = np.array([-delta[1], delta[0]]) / length
    strips = max(1, int(np.ceil(width_um / scale)))
    if strips > 41:
        raise InputError("The profile support strip can span at most 41 detector pixels.")
    offsets = np.linspace(-width_um / (2 * scale), width_um / (2 * scale), strips) if strips > 1 else [0]
    points = center[:, None] + np.asarray(offsets)[None, :, None] * perpendicular
    return center, points, length * scale


def line_profile(frame, options):
    scale = frame.metadata.mm_per_pixel * 1000
    pitch = value_range(options.get("sample_pitch_um", 1), "Profile sample pitch (µm)", scale / 4, 1000)
    width = value_range(options.get("width_um", 3), "Profile strip width (µm)", 0, scale * 41)
    center, coords, length_um = profile_positions(frame, options.get("points"), pitch, width)
    light, valid = luminance_from_frame(frame)
    values, _ = sample(light, valid, coords.reshape(-1, 2))
    values = values.reshape(coords.shape[:2])
    accepted = np.isfinite(values)
    rows = []
    for i, (location, wanted, good) in enumerate(zip(center, values, accepted, strict=True)):
        statistics = robust_read(wanted[good])
        rows.append({"index": i + 1, "distance_um": rounded(i * length_um / (len(center) - 1), 5),
                     "x": rounded(location[0], 5), "y": rounded(location[1], 5),
                     "requested": len(good), **statistics})
    return {
        "title": "Physical line profile",
        "annotation": [center[0].tolist(), center[-1].tolist()],
        "statistics": {"length_um": rounded(length_um, 5), "samples": len(rows),
                       "supported_samples": sum(row["count"] > 0 for row in rows)},
        "line_readings": rows,
        "legend": "Unsupported crossings stay empty. Each station records the available samples across its width.",
    }, {"main": np.where(valid, light, np.nan), "support": valid}
