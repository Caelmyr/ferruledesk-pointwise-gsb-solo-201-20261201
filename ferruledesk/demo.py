"""Deterministic connector microscope exercise with actual original pixels and masks."""

from datetime import datetime, timedelta, timezone
from io import BytesIO

import numpy as np
from PIL import Image

from .frame import Frame, Scene


TRAINING_SOURCE = "ferruledesk-f24-inspection-v2"
TRAINING_LABEL = "F-24 · Synthetic end-face inspection"
WIDTH = 440
HEIGHT = 344
CENTRE = (219.5, 171.5)
PITCH_MM = .0008
DEMO_RADII_UM = (20, 62, 90, 120)


def png_bytes(values):
    stream = BytesIO()
    Image.fromarray(values).save(stream, format="PNG")
    return stream.getvalue()


def grid(dx=0, dy=0):
    y, x = np.indices((HEIGHT, WIDTH), dtype=float)
    return x - CENTRE[0] - dx, y - CENTRE[1] - dy


def shadow(x, y, x0, y0, horizontal, vertical, strength):
    return strength * np.exp(-0.5 * (((x - x0) / horizontal)**2 + ((y - y0) / vertical)**2))


def outside_target(x, y):
    # Narrow contrasting arcs show each optical boundary without adding false texture to the core.
    radius = np.hypot(x, y)
    tone = np.full(x.shape, .115)
    for edge, next_value in ((153, .43), (112, .61), (77.5, .70), (25, .56)):
        inner = 1 / (1 + np.exp(np.clip((radius - edge) / 0.75, -40, 40)))
        previous = tone
        tone = previous * (1 - inner) + next_value * inner
    for edge, power in ((25., .08), (77.5, .12), (112., .06), (151., .09)):
        tone -= power * np.exp(-((radius - edge) / 1.25)**2)
    return tone


def linear_face(x, y, role, seed):
    rng = np.random.default_rng(seed)
    tone = outside_target(x, y)
    ferrule = np.hypot(x, y) < 151
    # Fine polishing marks follow detector coordinates and remain on all repeat views.
    pattern = .017 * np.sin(x / 6.5 + y / 13.5) + .009 * np.sin(x / 1.7 + y / 2.7)
    tone += ferrule * pattern
    tone += .057 * np.clip(-x / WIDTH + y / HEIGHT, -.6, .6)
    before = role == "arrival"
    for x0, y0, sx, sy, strength in ((-8, 8, 4, 2.6, .44), (45, -17, 5.1, 4.4, .35),
                                    (-42, 29, 6.4, 5.2, .28), (22, 94, 3.8, 3.3, .30)):
        if before or (x0, y0) == (-42, 29):
            tone -= shadow(x, y, x0, y0, sx, sy, strength)
    projection = x + 47
    scratch = (np.abs(projection + 0.4 * (y + 8)) < 1.25) & (np.abs(y + 8) < 20)
    tone[scratch] -= .31
    tone += shadow(x, y, 82, -67, 4.7, 7.7, .62)
    if role == "repeat":
        tone -= shadow(x, y, 29, 36, 3.3, 2.8, .22)
    tone += rng.normal(0, .005, x.shape)
    return np.clip(tone, 0, 1)


def camera_pixels(light):
    srgb = np.where(light <= .0031308, light * 12.92, 1.055 * light**(1 / 2.4) - .055)
    rgb = np.stack([srgb, srgb * .997, srgb * .966], axis=-1)
    return np.asarray(np.rint(np.clip(rgb, 0, 1) * 255), dtype=np.uint8)


def mask_for_view(x, y, role):
    valid = np.ones(x.shape, dtype=bool)
    if role == "arrival":
        valid[(x > 96) & (x < 108) & (y > 39) & (y < 110)] = False
    elif role == "after-cleaning":
        valid[(x > 8) & (x < 14) & (y > -15) & (y < 16)] = False
    elif role == "repeat":
        valid[(y > 64) & (y < 87) & (x > -118) & (x < -71)] = False
    elif role == "repeat-left":
        valid[(x < -60) & (y < 40)] = False
    elif role == "repeat-right":
        valid[(x > 60) & (y > -60)] = False
    return valid


def metadata(name, role, at, uncertainty):
    note = "Procedural training image. Optical cues and support show the exercise only."
    if uncertainty:
        note += " The support file records deliberate unacquired detector sites."
    return Scene.read({"name": name, "captured_at": at.isoformat(), "instrument": "Training microscope",
                       "orientation": "upright", "light_mode": "reflected", "specimen_kind": "ferrule",
                       "specimen_part": role, "mm_per_pixel": PITCH_MM, "notes": note}, synthetic=True)


def reticle_frame(at):
    y, x = np.indices((HEIGHT, WIDTH), dtype=float)
    distance = x - (113. + (y - 42.) * .275)
    light = .15 + .64 / (1 + np.exp(np.clip(-distance / .85, -60, 60)))
    tick_y = (y >= 232) & (y < 300)
    for x0 in (204, 229, 254, 279, 304, 329, 354, 379):
        tick = np.exp(-((x - x0) / 1.25)**2) * tick_y
        light -= .52 * tick
    light += np.random.default_rng(8714).normal(0, .0022, x.shape)
    rgb = camera_pixels(np.clip(light, 0, 1))
    valid = np.ones((HEIGHT, WIDTH), dtype=bool)
    valid[271:278, 323:336] = False
    meta = Scene.read({"name": "RT-25 · Synthetic calibration target", "captured_at": at.isoformat(),
                       "instrument": "Training microscope", "orientation": "upright", "light_mode": "reflected",
                       "specimen_kind": "scale-target", "specimen_part": "calibration",
                       "mm_per_pixel": PITCH_MM, "notes": "Synthetic slanted edge and 20 µm reticle intervals."},
                      synthetic=True)
    return Frame(rgb, valid, meta, png_bytes(rgb), png_bytes(valid.astype(np.uint8) * 255))


def survey_frames():
    at = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    views = [
        ("F-24 · Arrival", "arrival", 0, 0),
        ("F-24 · After cleaning", "after-cleaning", 3, -2),
        ("F-24 · Independent repeat", "repeat", -2, 2),
        ("F-24 · Oblique repeat A", "repeat-left", 0, 0),
        ("F-24 · Oblique repeat B", "repeat-right", 0, 0),
    ]
    frames = []
    for index, (name, source, dx, dy) in enumerate(views):
        x, y = grid(dx, dy)
        rgb = camera_pixels(linear_face(x, y, source, 8149 + index))
        valid = mask_for_view(x, y, source)
        role = source if source in ("arrival", "after-cleaning") else "repeat"
        mark = metadata(name, role, at + timedelta(minutes=index * 4), not valid.all())
        frames.append(Frame(rgb, valid, mark, png_bytes(rgb), png_bytes(valid.astype(np.uint8) * 255)))
    return [*frames, reticle_frame(at + timedelta(minutes=20))]
