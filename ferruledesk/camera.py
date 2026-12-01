"""Original file receipts and optical support provenance for a microscope capture."""

from hashlib import sha256
from io import BytesIO
from math import floor

import numpy as np
from PIL import Image

from .colour import luminance_from_frame
from .frame import _photo, _support
from .ferrule import Face, ZONE_NAMES
from .spatial import read_polygon
from .values import InputError, integer, rounded, value_range


RAW_FORMATS = {
    "PNG": ("image/png", "png"),
    "JPEG": ("image/jpeg", "jpg"),
    "TIFF": ("image/tiff", "tiff"),
    "WEBP": ("image/webp", "webp"),
}


def original_details(payload):
    with Image.open(BytesIO(payload)) as item:
        mime, suffix = RAW_FORMATS[item.format]
        return {
            "sha256": sha256(payload).hexdigest(),
            "bytes": len(payload),
            "format": item.format,
            "mode": item.mode,
            "raw_width": item.width,
            "raw_height": item.height,
            "exif_orientation": item.getexif().get(274),
            "mime": mime,
            "suffix": suffix,
        }


def capture_receipt(frame):
    camera = original_details(frame.original_photo) if frame.original_photo is not None else None
    mask = original_details(frame.original_support) if frame.original_support is not None else None
    return {
        "camera": camera,
        "supplied_support": mask,
        "detector_width": frame.shape[1],
        "detector_height": frame.shape[0],
        "observed_pixels": int(frame.valid.sum()),
        "unavailable_pixels": int(frame.valid.size - frame.valid.sum()),
        "scale_um_per_pixel": rounded(frame.metadata.mm_per_pixel * 1000, 7),
        "derived_png_includes_support": True,
    }


def independent_support(frame):
    if frame.original_photo is None:
        return frame.valid.copy(), np.ones(frame.shape, dtype=bool)
    _, opaque = _photo(frame.original_photo)
    if frame.original_support is None:
        return opaque, np.ones(frame.shape, dtype=bool)
    return opaque, _support(frame.original_support, frame.shape)


def grouped_support(rows, labels, groups):
    values = []
    for key in groups:
        zone = labels == key
        counts = {
            "observed": int((zone & rows["observed"]).sum()),
            "alpha_gap": int((zone & rows["alpha gap"]).sum()),
            "independent_mask_gap": int((zone & rows["mask gap"]).sum()),
            "both_gap": int((zone & rows["both gap"]).sum()),
        }
        values.append({"group": int(key), **counts})
    return values


def reason_map(frame, options):
    face = Face.read(frame, options)
    light, _ = luminance_from_frame(frame)
    opaque, supplied = independent_support(frame)
    scope = face.domain
    labels = {
        "observed": scope & opaque & supplied,
        "alpha gap": scope & ~opaque & supplied,
        "mask gap": scope & opaque & ~supplied,
        "both gap": scope & ~opaque & ~supplied,
    }
    codes = np.zeros(frame.shape, dtype=np.int32)
    for index, cells in enumerate(labels.values(), start=1):
        codes[cells] = index
    if not np.array_equal(labels["observed"], scope & frame.valid):
        raise RuntimeError("Original camera availability disagrees with the archived support.")
    rows = grouped_support(labels, face.zone_index, range(1, len(ZONE_NAMES) + 1))
    for name, row in zip(ZONE_NAMES, rows, strict=True):
        row["zone"] = name
    return {
        "title": "Camera support provenance",
        "geometry": face.geometry(),
        "statistics": {name.replace(" ", "_") + "_pixels": int(cells.sum()) for name, cells in labels.items()},
        "zones": rows,
        "legend": "Physical pixels can be lost because of source opacity, the independent support mask, or both.",
    }, {
        "main": np.where(labels["observed"], light, np.nan), "support": labels["observed"],
        "gaps": scope & ~labels["observed"], "support_reason": codes,
    }


def boundary_read(frame, options):
    """Check detector headroom in the outer fitted region, independent of coverage."""
    boundary, selected = read_polygon(options.get("points"), frame.shape)
    near_black = value_range(options.get("low_code", 3), "Near-black camera code", 0, 63)
    near_white = value_range(options.get("high_code", 252), "Near-white camera code", 192, 255)
    top_count = integer(options.get("code_count", 10), "Number of common reported codes", 2, 32)
    observed = selected & frame.valid
    if not np.any(observed):
        raise InputError("No camera codes are available inside the selected outline.")
    candidates = frame.rgb[observed]
    results, codes_summary = [], []
    for column, channel in enumerate(("Red", "Green", "Blue")):
        values = candidates[:, column]
        counts = np.bincount(values, minlength=256)
        common = np.argsort(-counts, kind="stable")[:top_count]
        middle = np.percentile(values, [1, 50, 99])
        results.append({"channel": channel, "samples": len(values), "low_samples": int((values <= near_black).sum()),
                        "high_samples": int((values >= near_white).sum()), "p01": rounded(middle[0], 3),
                        "median": rounded(middle[1], 3), "p99": rounded(middle[2], 3)})
        codes_summary.extend({"channel": channel, "code": int(code), "pixels": int(counts[code])}
                             for code in common if counts[code])
    levels = frame.rgb.max(axis=-1)
    too_bright = observed & (levels >= near_white)
    too_dark = observed & (levels <= near_black)
    return {
        "title": "Original camera channel headroom",
        "statistics": {"observed_pixels": int(observed.sum()), "high_cutoff": floor(near_white),
                       "low_cutoff": floor(near_black), "high_pixels_in_any_channel": int(too_bright.sum())},
        "annotation": boundary.tolist(),
        "channels": results,
        "frequent_codes": codes_summary,
        "legend": "Uses the source code values, not the current display contrast. Unobserved pixels do not count.",
    }, {"main": np.where(observed, levels, np.nan), "support": observed,
        "clipping": too_bright | too_dark, "gaps": selected & ~observed}
