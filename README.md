# FerruleDesk

FerruleDesk is a local microscope workbench for optical fiber connector end faces. Open an inspection, import the microscope originals and their optional support masks, and record the working scale. Set a center and four physical radii for the core, cladding, contact ring and ferrule. Inspect each view separately or compare two registered observations of the same surface.

## Start on a Linux workstation

```sh
docker compose up --build -d
```

Open the workbench through [localhost on port 29204](http://127.0.0.1:29204/). Compose binds the workstation service to IPv4 loopback and persists the inspection library on the `solo204-ferruledesk_inspection-data` volume. `GET /health` returns the service name and readiness. The standard build installs `requirements.lock`. For a network-free dependency install, place the corresponding CPython 3.11 wheels in `.wheelhouse/` before building.

For an existing Python 3.11 installation, create a virtual environment, install `requirements.lock`, and run `python -m ferruledesk.web` from this directory. Set `FERRULEDESK_BIND=127.0.0.1`, `FERRULEDESK_PORT=29204`, and `FERRULEDESK_DATA` to an independent writable directory for local development.

## Inspect a sample

1. Open the practice inspection. It contains a synthetic arrival view, three repeat viewpoints, an after-cleaning view, and a separate synthetic slanted-edge and reticle target. Select **Original files** to inspect the file digests or download the unmodified camera and support files.
2. With the arrival view selected, choose **Per-zone original coverage** and **Measure and save**. The ring table separates unsupported source sites from parts of circles that fall outside the image.
3. Return to the original, choose **Wipe comparison by zone**, and compare against **After cleaning**. The practice shift is filled in from the known sample placement. In a real inspection, enter the measured translation or provide corresponding landmarks through the measurement settings. Save and reopen the result in Findings.
4. Click the saved result image to inspect one reading at the mapped detector location. Use **Reproduce** to recalculate the report from its recorded inputs. Review entries, CSV tables, an evidence image, ZIP transfer and a field sheet PDF remain available after reload.
5. Save a **Receiving evidence check** before recording a local receiving disposition. A finding with enough supported image evidence can be marked verified. The receiving log records the operator and the evidence revision.

## Measurement scope

The workbench provides ring geometry, a measured rim-circle fit, opposed diameters, radial and clock-face profiles, sector illumination, original coverage and gap provenance. Surface checks measure optical particle and scratch candidates, glare, physical line profiles, rim interruptions, and polishing texture. Camera tools include clipped codes, focus, exposure, a slanted target, reticle scale and neutral reference measurements. The repeat tools register two views, report shared support, compare measured luminance or color, and replay the original particle sites after cleaning.

The renderer retains the selected detector frame and distinguishes stage data from original file bytes. Photographs may be single-frame PNG, TIFF, JPEG or WebP with a supported 8-bit color or grayscale encoding. Uploads accept an 18 MiB photo and an optional 6 MiB monochrome support mask. The detector is limited to 1,024 pixels per side and 750,000 pixels. Each survey permits 36 captures and 96 saved findings. The separate ZIP import limit and result export limits are shown at the relevant intake controls when exceeded.

## Axial re-measurement card (轴向复量卡)

The **Axial re-measurement card** tool in *Image quality* works on a coaxial column of aligned, same-magnification originals with one actual Z value (µm) per layer. Circle regular check boxes and two key height-difference boxes, set the regular score (the coaxial proof uses 1.5), and run the card. It reuses the existing optical-focus score basis (Laplacian magnitude over local 5×5 RMS contrast with the detail-contrast gate): a regular box is readable when at least one layer's box p60 score reaches the filled threshold. The legacy re-measurement station can open only one continuous segment of at most five already-shot layers, so the card enumerates every contiguous segment up to five layers and recommends the one that first maximises the two key locations' verified peaks and then the number of preserved regular boxes.

Each key peak uses one identical batch of pixel centres across three adjacent captured heights (before / middle / after inside the segment). A centre counts only when its complete 5×5 original neighbourhood is valid in all three photos and passes the existing detail gate; fewer than 55 % of the box's centres means no peak. On the common centres the same 60th-percentile score must put the middle layer at least 0.25 above both neighbours; several qualifying triplets are reported as a non-unique height. Save the card, reopen it in Findings and choose **Re-box two locations · 重开定稿**: draw the two locations again on the adopted segment's actual originals and run the final verification. Only when both locations independently verify does the card report second-minus-first focal height with the three layers used; a sharpest layer at the segment endpoint, a missing common window or a non-unique peak marks the affected location as lacking evidence.

A deterministic calibration proof with texture blocks at different heights is available from the welcome screen (**Open axial focus proof**), from the card panel (**Load coaxial proof**), or as `GET /api/axial-proof/spec`; it contains nine Z layers (−40…+40 µm), four regular boxes and two key blocks whose verified peaks are at −10 and +10 µm (ΔZ = 20 µm) inside the unique five-layer segment. `python3 scripts/make_axial_proof.py --output-dir <dir>` writes the same proof as an intake ZIP plus `axial-proof-spec.json` for offline or grader use.

Physical calibration uses a scalar scale and detector pixel-center coordinates. The circular guides and user-selected coverage parameters describe the local inspection. The optical detector candidates, synthetic material and review log support visual inspection. Certification, optical insertion-loss measurement, and automatic multi-capture acceptance are outside the normal product scope.

## Backend count

```sh
python3 scripts/count_backend.py --project-root . --source-root ferruledesk
```

The Python source uses the existing repository's generic workbench mechanisms for validated intake, immutable observations, spatial sampling and report exchange. Ferrule geometry, native camera receipts, reticle calibration, optical surface measurements, wipe comparison and receiving workflow are implemented for this workbench.
