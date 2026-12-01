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

## Cross-station reset orders

The **Handoff** tab turns saved two-photo registration reports into a reset order that passes review points from one station's original photo (for example F-24 Arrival) to another's (After cleaning), optionally through intermediate photos. One order adopts a single shared set of registrations; their stored direction and transform are never altered. Because each saved matrix maps the second photo onto the reference photo, forward planning applies its inverse, while an actual reset replays the original matrix backwards.

Each hop rounds the position to its nearest original pixel and checks a real 5×5 window in both photos. The reference-side window must lie completely inside the calibration rectangle recorded for that registration in its reference photo, and both windows must contain complete real pixels (support-mask gaps fail the hop). Sub-pixel coordinates are retained when routes are compared, and a route never crosses the same photo twice. Any two passable adopted routes whose destination targets differ by more than 0.25 original pixels put the point on hold as a conflict; a key point is only handed over when two routes without any shared registration both hold. The workbench recommends the smallest adopted set that maximizes handed points while preserving key-point double evidence, and lists every missing-evidence and conflicting route.

At the next station, an operator enters the actual sub-pixel reset coordinate on the destination photo. It must land within 0.25 original pixels of each finalized route target, after which every route is walked backwards with the same 5×5 window checks. A complete route reports the recovered original-photo coordinate and the median linear luminance of its window; key points still require two independent complete routes. Stopped runs name the segment and reason (no real pixels, a single remaining route, or target drift). Orders and reset records persist with a fingerprint and per-registration binding checks, so reopening an order shows exactly which registrations handed over each point.

The end-to-end exercise is scripted (demo survey, the five F-24 translation registrations, ordering, and reset replay):

```sh
python3 scripts/handoff_practice.py data-handoff-practice
```

Physical calibration uses a scalar scale and detector pixel-center coordinates. The circular guides and user-selected coverage parameters describe the local inspection. The optical detector candidates, synthetic material and review log support visual inspection. Certification, optical insertion-loss measurement, and automatic multi-capture acceptance are outside the normal product scope.

## Backend count

```sh
python3 scripts/count_backend.py --project-root . --source-root ferruledesk
```

The Python source uses the existing repository's generic workbench mechanisms for validated intake, immutable observations, spatial sampling and report exchange. Ferrule geometry, native camera receipts, reticle calibration, optical surface measurements, wipe comparison and receiving workflow are implemented for this workbench.
