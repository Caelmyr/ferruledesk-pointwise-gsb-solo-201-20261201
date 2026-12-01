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
5. For a before/after pair, **Paired tape line profile** fixes one measurement tape along a drawn physical line. The strip across the line is split into cross-line tracks, and each station adopts the centremost window of six adjacent tracks whose bilinear samples keep at least 98% effective original weight in both photos. Stations without such a window stay empty. A new band number records every place the adopted cross-line group changes, so a re-measurement interval only receives end-to-end brightness-change numbers when every station in it used the identical group and both originals remain verifiable; otherwise the report names the first blank or band-change station.
6. Save a **Receiving evidence check** before recording a local receiving disposition. A finding with enough supported image evidence can be marked verified. The receiving log records the operator and the evidence revision.

## Measurement scope

The workbench provides ring geometry, a measured rim-circle fit, opposed diameters, radial and clock-face profiles, sector illumination, original coverage and gap provenance. Surface checks measure optical particle and scratch candidates, glare, physical line profiles, paired same-tape before/after line profiles, rim interruptions, and polishing texture. Camera tools include clipped codes, focus, exposure, a slanted target, reticle scale and neutral reference measurements. The repeat tools register two views, report shared support, compare measured luminance or color, and replay the original particle sites after cleaning.

The renderer retains the selected detector frame and distinguishes stage data from original file bytes. Photographs may be single-frame PNG, TIFF, JPEG or WebP with a supported 8-bit color or grayscale encoding. Uploads accept an 18 MiB photo and an optional 6 MiB monochrome support mask. The detector is limited to 1,024 pixels per side and 750,000 pixels. Each survey permits 36 captures and 96 saved findings. The separate ZIP import limit and result export limits are shown at the relevant intake controls when exceeded.

Physical calibration uses a scalar scale and detector pixel-center coordinates. The circular guides and user-selected coverage parameters describe the local inspection. The optical detector candidates, synthetic material and review log support visual inspection. Certification, optical insertion-loss measurement, and automatic multi-capture acceptance are outside the normal product scope.

## Backend count

```sh
python3 scripts/count_backend.py --project-root . --source-root ferruledesk
```

The Python source uses the existing repository's generic workbench mechanisms for validated intake, immutable observations, spatial sampling and report exchange. Ferrule geometry, native camera receipts, reticle calibration, optical surface measurements, wipe comparison and receiving workflow are implemented for this workbench.
