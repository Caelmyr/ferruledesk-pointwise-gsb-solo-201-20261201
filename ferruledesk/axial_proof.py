"""Deterministic coaxial focus-order calibration proof.

A single aligned column of same-magnification originals (9 layers at known Z
values in µm) is rendered with texture blocks at different physical heights.
Two dense key blocks peak at two Z positions that fit inside one continuous
five-layer segment; four regular boxes become readable at the operator score
of 1.5 within that same segment.  The generator is pure procedural pixels with
real PNG original bytes and support masks, so the whole axial-card workflow can
be exercised end to end without external captures.
"""

from datetime import datetime, timedelta, timezone
from io import BytesIO

import numpy as np
from PIL import Image

from .frame import Frame, Scene
from .values import rounded


PROOF_SOURCE = "ferruledesk-axial-focus-proof-v1"
PROOF_LABEL = "Axial focus proof · height-separated texture blocks"

PROOF_WIDTH = 640
PROOF_HEIGHT = 480
Z_STEPS_UM = 10
Z_VALUES_UM = [-40, -30, -20, -10, 0, 10, 20, 30, 40]
BLUR_COEFFICIENT_PX = 0.95
PITCH_MM = 0.001  # 1 µm per detector pixel for the proof


def png_bytes(values):
    stream = BytesIO()
    Image.fromarray(values).save(stream, format="PNG")
    return stream.getvalue()


def _checker(size, cell, seed):
    y, x = np.indices((size, size), dtype=float)
    pattern = (((x // cell) + (y // cell)) % 2).astype(float)
    return pattern


def _dots(size, pitch, radius, seed):
    y, x = np.indices((size, size), dtype=float)
    pattern = np.zeros((size, size), dtype=float)
    rng = np.random.default_rng(seed)
    for cy in range(pitch // 2, size, pitch):
        for cx in range(pitch // 2, size, pitch):
            jitter_x = rng.uniform(-0.6, 0.6)
            jitter_y = rng.uniform(-0.6, 0.6)
            disk = ((x - (cx + jitter_x)) ** 2 + (y - (cy + jitter_y)) ** 2) <= radius**2
            pattern[disk] = 1.0
    return pattern


def _noise_texture(size, seed, coarse=1.0):
    rng = np.random.default_rng(seed)
    fine = rng.normal(0.5, 0.30, (size, size))
    if coarse != 1.0:
        from scipy.ndimage import gaussian_filter
        fine = gaussian_filter(fine, sigma=coarse)
    return np.clip(fine, 0.05, 0.98)


def _blocks():
    # id, label, centre x/y, half size, texture kind, texture params, focus z
    return [
        {"id": "R1", "label": "常规框 R1 · 细棋盘", "cx": 112, "cy": 108, "half": 52,
         "kind": "checker", "params": {"cell": 4}, "focus_z": -20, "score": 1.5},
        {"id": "R2", "label": "常规框 R2 · 宽棋盘", "cx": 320, "cy": 104, "half": 46,
         "kind": "checker", "params": {"cell": 5}, "focus_z": -10, "score": 1.5},
        {"id": "R3", "label": "常规框 R3 · 随机纹", "cx": 528, "cy": 108, "half": 52,
         "kind": "noise", "params": {"seed": 31, "coarse": 0.0}, "focus_z": 0, "score": 1.5},
        {"id": "R4", "label": "常规框 R4 · 密棋盘", "cx": 320, "cy": 372, "half": 44,
         "kind": "checker", "params": {"cell": 3}, "focus_z": 20, "score": 1.5},
        {"id": "K1", "label": "重点框 A · 高差一", "cx": 168, "cy": 372, "half": 64,
         "kind": "noise", "params": {"seed": 101, "coarse": 0.0}, "focus_z": -10, "score": 1.5,
         "role": "first"},
        {"id": "K2", "label": "重点框 B · 高差二", "cx": 472, "cy": 372, "half": 64,
         "kind": "checker", "params": {"cell": 4}, "focus_z": 10, "score": 1.5,
         "role": "second"},
    ]


def _texture(block, size):
    kind = block["kind"]
    params = block["params"]
    if kind == "checker":
        return _checker(size, params["cell"], params.get("seed", 0))
    if kind == "dots":
        return _dots(size, params["pitch"], params["radius"], params["seed"])
    if kind == "noise":
        return _noise_texture(size, params["seed"], params.get("coarse", 0.0))
    raise ValueError(f"Unknown proof texture {kind}")


def _camera_rgb(light, seed):
    # Fixed subtle camera grain, same amplitude on every layer but layer-seeded.
    rng = np.random.default_rng(seed)
    light = np.clip(light + rng.normal(0, 0.0025, light.shape), 0, 1)
    srgb = np.where(light <= 0.0031308, light * 12.92, 1.055 * light ** (1 / 2.4) - 0.055)
    rgb = np.stack([srgb, srgb * 0.997, srgb * 0.966], axis=-1)
    return np.asarray(np.rint(np.clip(rgb, 0, 1) * 255), dtype=np.uint8)


def render_layer(z_um, layer_index):
    from scipy.ndimage import gaussian_filter

    h, w = PROOF_HEIGHT, PROOF_WIDTH
    yy, xx = np.indices((h, w), dtype=float)
    light = np.full((h, w), 0.155, dtype=float)
    light += 0.018 * (xx / w) + 0.012 * (yy / h)
    # Faint universal polishing marks keep the substrate from being perfectly flat.
    light += 0.006 * np.sin(xx / 7.0 + yy / 17.0)
    for block in _blocks():
        size = 2 * block["half"]
        texture = _texture(block, size)
        defocus = abs(z_um - block["focus_z"]) / Z_STEPS_UM
        sigma = BLUR_COEFFICIENT_PX * defocus
        blurred = gaussian_filter(texture, sigma=sigma, mode="constant") if sigma > 1e-6 else texture
        y0 = block["cy"] - block["half"]
        x0 = block["cx"] - block["half"]
        # High-contrast embedding over the smooth substrate.
        light[y0:y0 + size, x0:x0 + size] = 0.14 + 0.82 * np.clip(blurred, 0, 1)
    rgb = _camera_rgb(light, seed=9000 + layer_index)
    valid = np.ones((h, w), dtype=bool)
    at = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc) + timedelta(minutes=layer_index * 3)
    meta = Scene.read({
        "name": f"AX-{layer_index + 1:02d} · Z={z_um:+.0f} µm",
        "captured_at": at.isoformat(),
        "instrument": "Coaxial focus proof rig",
        "orientation": "upright",
        "light_mode": "reflected",
        "specimen_kind": "optical-reference",
        "specimen_part": "calibration",
        "mm_per_pixel": PITCH_MM,
        "z_um": z_um,
        "notes": "Procedural coaxial focus-order proof with texture blocks at known heights.",
    }, synthetic=True)
    return Frame(rgb, valid, meta, png_bytes(rgb), png_bytes(valid.astype(np.uint8) * 255))


def survey_frames():
    return [render_layer(z, index) for index, z in enumerate(Z_VALUES_UM)]


def _box_points(block):
    half = block["half"]
    x0, y0 = block["cx"] - half, block["cy"] - half
    x1, y1 = block["cx"] + half, block["cy"] + half
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def proof_spec():
    """Canonical card request for the proof: z column, regular and key boxes."""
    blocks = _blocks()
    regular = [
        {"id": block["id"], "label": block["label"], "points": _box_points(block),
         "score": block["score"]}
        for block in blocks if block.get("role") is None
    ]
    keys = [
        {"id": block["id"], "label": block["label"], "points": _box_points(block)}
        for block in blocks if block.get("role") is not None
    ]
    k1 = next(b for b in blocks if b["id"] == "K1")
    k2 = next(b for b in blocks if b["id"] == "K2")
    first_index = Z_VALUES_UM.index(k1["focus_z"])
    second_index = Z_VALUES_UM.index(k2["focus_z"])
    # The unique five-layer window covering both triplets: indices first_index-1 .. second_index+1.
    seg_start = first_index - 1
    seg_end = second_index + 2  # exclusive
    return {
        "schema": "ferruledesk-axial-proof-v1",
        "title": PROOF_LABEL,
        "width": PROOF_WIDTH,
        "height": PROOF_HEIGHT,
        "z_values_um": list(Z_VALUES_UM),
        "regular_score": 1.5,
        "regular_boxes": regular,
        "key_boxes": keys,
        "parameters": {
            "regular_score": 1.5,
            "minimum_structure": 0.025,
            "score_percentile": 60,
            "peak_margin": 0.25,
            "minimum_common_fraction": 0.55,
            "max_segment_layers": 5,
        },
        "expected": {
            "segment_start_index": seg_start,
            "segment_end_index": seg_end,
            "segment_z_um": Z_VALUES_UM[seg_start:seg_end],
            "key_first": {"id": "K1", "peak_index": first_index, "peak_z_um": k1["focus_z"],
                          "triplet_indices": [first_index - 1, first_index, first_index + 1]},
            "key_second": {"id": "K2", "peak_index": second_index, "peak_z_um": k2["focus_z"],
                           "triplet_indices": [second_index - 1, second_index, second_index + 1]},
            "delta_second_minus_first_um": k2["focus_z"] - k1["focus_z"],
        },
    }


def spec_json():
    import json
    return json.dumps(proof_spec(), ensure_ascii=False, indent=2)


if __name__ == "__main__":
    print(spec_json())
