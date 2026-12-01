"""One-before/one-after optical comparison and single-capture receiving evidence."""

from dataclasses import dataclass

import numpy as np

from .colour import luminance_from_frame
from .ferrule import Face, ZONE_NAMES, fraction, robust_read
from .registration import fit_registration
from .spatial import warp
from .values import InputError, rounded, value_range


@dataclass(frozen=True)
class AlignedPair:
    face: Face
    before_light: np.ndarray
    after_light: np.ndarray
    before_support: np.ndarray
    after_support: np.ndarray
    matrix: np.ndarray
    registration: dict

    @classmethod
    def read(cls, before, after, options):
        face = Face.read(before, options)
        initial, valid_first = luminance_from_frame(before)
        repeat, valid_repeat = luminance_from_frame(after)
        same_scale = abs(after.metadata.mm_per_pixel / before.metadata.mm_per_pixel - 1) <= 0.005
        if not same_scale and options.get("model", "translation") in ("translation", "rigid"):
            raise InputError("Different magnifications require a landmark transform that supports scaling.")
        matrix, registration = fit_registration(before, after, options)
        limit = value_range(options.get("sampling_support", .995), "Required interpolation support", .9, 1)
        mapped, _ = warp(repeat, valid_repeat, matrix, before.shape, limit)
        return cls(face, initial, mapped, valid_first & face.domain,
                   np.isfinite(mapped) & face.domain, matrix, registration)

    @property
    def common(self):
        return self.before_support & self.after_support

    @property
    def delta(self):
        return np.where(self.common, self.after_light - self.before_light, np.nan)

    def zones(self, limit):
        rows = []
        delta = self.delta
        for index, name in enumerate(ZONE_NAMES, start=1):
            scope = self.face.zone_index == index
            pre = scope & self.before_support
            post = scope & self.after_support
            common = pre & post
            stats = robust_read(delta[common])
            rows.append({
                "zone": name,
                "observed_before": int(pre.sum()),
                "observed_after": int(post.sum()),
                "shared": int(common.sum()),
                "before_only": int((pre & ~post).sum()),
                "after_only": int((post & ~pre).sum()),
                "unknown_in_both": int((scope & ~pre & ~post).sum()),
                "shared_coverage": fraction(common.sum(), self.face.expected_counts[index - 1]),
                "brightened_pixels": int(np.count_nonzero(common & (delta >= limit))),
                "darkened_pixels": int(np.count_nonzero(common & (delta <= -limit))),
                "median_change": stats["median"],
                "p10_change": stats["p10"],
                "p90_change": stats["p90"],
            })
        return rows


def cleaning_comparison(before, after, options):
    pair = AlignedPair.read(before, after, options)
    limit = value_range(options.get("minimum_change", .065), "Minimum local light change", .001, 1)
    delta = pair.delta
    brighter = pair.common & (delta >= limit)
    darker = pair.common & (delta <= -limit)
    stats = robust_read(delta[pair.common])
    return {
        "title": "Wipe comparison by zone",
        "geometry": pair.face.geometry(),
        "matrix": pair.matrix.tolist(),
        "fit_markers": pair.registration.get("markers", []),
        "display": {"palette": "icefire", "low": -2 * limit, "high": 2 * limit},
        "statistics": {
            "observed_before": int(pair.before_support.sum()), "observed_after": int(pair.after_support.sum()),
            "shared_pixels": int(pair.common.sum()), "brightened_pixels": int(brighter.sum()),
            "darkened_pixels": int(darker.sum()), "median_change": stats["median"],
            "before_only": int((pair.before_support & ~pair.after_support).sum()),
            "after_only": int((pair.after_support & ~pair.before_support).sum()),
        },
        "zones": pair.zones(limit),
        "legend": "Positive change is lighter after the wipe. A look at the original photos is still required to identify the material.",
    }, {
        "main": delta,
        "support": pair.common,
        "warm": brighter,
        "cold": darker,
        "unusual": brighter | darker,
        "gaps": pair.face.domain & ~pair.common,
        "before": pair.before_light,
        "after": pair.after_light,
        "reference_support": pair.before_support,
        "moving_support": pair.after_support,
    }


def receiving_check(frame, options):
    if frame.metadata.specimen_kind != "ferrule":
        raise InputError("Choose an identified connector ferrule to create a receiving finding.")
    face = Face.read(frame, options)
    minimum = value_range(options.get("minimum_coverage", .98), "Minimum receiving coverage by zone", .01, 1)
    clip = value_range(options.get("clip_level", .97), "Clipping level", .5, 1)
    maximum_clip = value_range(options.get("maximum_clipping", .01), "Maximum clipped fraction by zone", 0, 1)
    light, present = luminance_from_frame(frame)
    valid = face.domain & present
    clipped = valid & (light >= clip)
    outcome = face.rows(valid)
    hold = face.domain & ~valid
    for index, row in enumerate(outcome, start=1):
        region = face.zone_index == index
        n_clipped = int(np.count_nonzero(region & clipped))
        clip_share = n_clipped / row["measured_pixels"] if row["measured_pixels"] else None
        coverage_ok = row["coverage"] is not None and row["coverage"] >= minimum
        clip_ok = clip_share is not None and clip_share <= maximum_clip
        row.update({
            "clipped_pixels": n_clipped,
            "clipped_fraction": rounded(clip_share, 6) if clip_share is not None else None,
            "coverage_ok": coverage_ok,
            "clipping_ok": clip_ok,
            "optical_evidence": "available" if coverage_ok and clip_ok else "needs another view",
        })
        if not (coverage_ok and clip_ok):
            hold |= region
    available = all(row["coverage_ok"] and row["clipping_ok"] for row in outcome)
    return {
        "title": "Receiving evidence check",
        "geometry": face.geometry(),
        "statistics": {"zones_available": sum(row["optical_evidence"] == "available" for row in outcome),
                       "observed_pixels": int(valid.sum()), "clipped_pixels": int(clipped.sum()),
                       "inspection_basis": "single capture"},
        "zones": outcome,
        "decision": {"usable": available, "reason": "Each selected zone has enough measured coverage and sufficiently little clipping." if available
                     else "At least one zone needs another supported view before optical assessment."},
        "legend": "Checks image evidence for a reviewer. Disposition of the physical connection remains a separate review action.",
    }, {"main": np.where(valid, light, np.nan), "support": valid, "uncertain": hold, "clipping": clipped}
