#!/usr/bin/env python3
"""Build the deterministic coaxial axial-focus proof as an intake ZIP + spec JSON.

Usage:
    python3 scripts/make_axial_proof.py --output-dir /tmp/axial-proof

The ZIP uses the FerruleDesk capture-batch manifest schema and contains the nine
aligned Z layers as PNGs (with their actual Z values in each manifest entry).
The accompanying axial-proof-spec.json is the canonical Axial re-measurement
card request (regular boxes, two key boxes, score 1.5, expected segment and
height difference of 20 µm).  The script only writes files under the given
output directory.
"""

import argparse
import json
import sys
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from ferruledesk.axial_proof import Z_VALUES_UM, proof_spec, survey_frames  # noqa: E402
from ferruledesk.demo import png_bytes  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    out = args.output_dir.resolve()
    out.mkdir(parents=True, exist_ok=True)
    planes = out / "planes"
    planes.mkdir(exist_ok=True)

    frames = survey_frames()
    spec = proof_spec()
    captures = []
    for index, (frame, z) in enumerate(zip(frames, Z_VALUES_UM, strict=True)):
        name = f"axial-layer-{index + 1:02d}-z{int(z)}.png"
        (planes / name).write_bytes(png_bytes(frame.rgb))
        captures.append({
            "metadata": {
                "name": frame.metadata.name,
                "captured_at": frame.metadata.captured_at,
                "instrument": frame.metadata.instrument,
                "orientation": "upright",
                "light_mode": "reflected",
                "specimen_kind": "optical-reference",
                "specimen_part": "calibration",
                "mm_per_pixel": frame.metadata.mm_per_pixel,
                "z_um": z,
                "notes": frame.metadata.notes,
            },
            "photo": f"planes/{name}",
        })
    manifest = {"schema": "ferruledesk-intake-v1", "label": spec["title"], "captures": captures}
    zip_path = out / "axial-focus-proof.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("captures.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        for entry in captures:
            archive.write(out / entry["photo"], entry["photo"])
    (out / "axial-proof-spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote {zip_path} ({len(captures)} layers) and {out / 'axial-proof-spec.json'}")
    print(f"Expected segment indices {spec['expected']['segment_start_index']}.."
          f"{spec['expected']['segment_end_index']} exclusive; "
          f"delta second-minus-first = {spec['expected']['delta_second_minus_first_um']} µm")


if __name__ == "__main__":
    main()
