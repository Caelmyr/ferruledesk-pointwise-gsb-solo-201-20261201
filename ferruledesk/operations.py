"""Workbench operation metadata, dispatch and numerical reproduction."""

from collections import OrderedDict
from dataclasses import dataclass

import numpy as np

from . import calibration, camera, clock_scan, colour, colour_change, cover, defects, edge_breaks, ferrule, optical_quality, paired_profile, quality, registration, render, repeat_visit, ring_landmarks, scale, texture, wipe_spots
from .store import hash_data, json_text
from .values import InputError, mapping, record_id, sequence


@dataclass(frozen=True)
class Operation:
    title: str
    group: str
    minimum: int
    maximum: int
    drawing: str
    handler: object
    defaults: dict
    layer: str | None
    unit: str

    def public(self):
        return {
            "title": self.title, "group": self.group, "minimum": self.minimum,
            "maximum": self.maximum, "drawing": self.drawing, "defaults": self.defaults,
            "layer": self.layer, "unit": self.unit,
        }


TOOLS = OrderedDict([
    ('rings', Operation('Core and cladding geometry', 'End face', 1, 1, 'none', ferrule.zone_geometry,
        {}, 'selection', 'µm')),
    ('rim-fit', Operation('Rim landmark circle check', 'End face', 1, 1, 'none', ring_landmarks.ring_fit,
        {'zone': 2, 'rays': 36, 'minimum_gradient': .022}, 'edge', 'µm')),
    ('coverage', Operation('Per-zone original coverage', 'End face', 1, 1, 'none', ferrule.zone_coverage,
        {'minimum_coverage': 0.98}, 'gaps', '% measured')),
    ('radial', Operation('Radial reflectance profile', 'End face', 1, 1, 'none', ferrule.radial_profile,
        {'bin_um': 5}, None, 'linear light')),
    ('clock-track', Operation('Clock-face ring sampling', 'End face', 1, 1, 'none', clock_scan.clock_track,
        {'angle_samples': 72, 'radial_samples': 7, 'zone': 3}, 'selection', 'linear light')),
    ('rim-diameters', Operation('Opposed rim diameter readings', 'End face', 1, 1, 'none', clock_scan.ring_diameters,
        {'diameter_count': 12, 'tolerance_um': 3}, 'edge', 'µm')),
    ('chord', Operation('Offset chord reflectance', 'End face', 1, 1, 'none', clock_scan.chord_intensity,
        {'zone': 2, 'offset_um': 0, 'axis': 0}, 'selection', 'linear light')),
    ('sectors', Operation('Annular illumination sectors', 'End face', 1, 1, 'none', ferrule.sector_balance,
        {'sectors': 12, 'maximum_departure': 0.05}, 'unusual', 'linear light')),
    ('particles', Operation('Contamination candidates', 'Surface', 1, 1, 'none', defects.particle_survey,
        {'window_um': 11, 'threshold': 0.055, 'minimum_area_um2': 3}, 'selection', 'µm²')),
    ('scratches', Operation('Linear scratch candidates', 'Surface', 1, 1, 'none', defects.scratch_survey,
        {'threshold': 0.045, 'minimum_length_um': 12}, 'edge', 'µm')),
    ('rim-interruptions', Operation('Rim interruption survey', 'Surface', 1, 1, 'none',
        edge_breaks.interruption_check, {'rays': 108, 'minimum_contrast': .045, 'recess_um': 1.3}, 'unusual', 'µm')),
    ('surface-halo', Operation('Bright debris and glare', 'Surface', 1, 1, 'none', defects.glare_survey,
        {'clip_level': 0.97, 'threshold': 0.16}, 'glint', 'linear light')),
    ('profile', Operation('Physical line profile', 'Surface', 1, 1, 'line', ferrule.line_profile,
        {'sample_pitch_um': 1, 'width_um': 3}, None, 'linear light')),
    ('gaps', Operation('Source gaps and measured margins', 'Surface', 1, 1, 'polygon', cover.survey_gap,
        {'reliable_margin_mm': 0.005}, 'gaps', 'mm')),
    ('support-reasons', Operation('Camera support provenance', 'Image quality', 1, 1, 'none', camera.reason_map,
        {}, 'gaps', 'detector sites')),
    ('camera-codes', Operation('Original camera channel headroom', 'Image quality', 1, 1, 'polygon', camera.boundary_read,
        {'low_code': 3, 'high_code': 252, 'code_count': 10}, 'clipping', 'camera code')),
    ('focus', Operation('Optical focus field', 'Image quality', 1, 1, 'polygon', quality.focus_grid,
        {'cell_px': 32, 'minimum_structure': 0.025}, 'uncertain', 'relative support')),
    ('edge-resolution', Operation('Slanted target resolution', 'Image quality', 1, 1, 'pair', optical_quality.inspect_edge,
        {'half_width_px': 6.5, 'minimum_contrast': 0.1}, 'selection', 'linear light')),
    ('tone', Operation('Camera exposure clipping', 'Image quality', 1, 1, 'none', render.histogram_review,
        {'palette': 'relief', 'low': 0.03, 'high': 0.97}, None, 'linear light')),
    ('flatness', Operation('Flat-field brightness drift', 'Image quality', 1, 1, 'polygon', quality.flatness_grid,
        {'cell_px': 24, 'maximum_deviation': 0.09}, 'uncertain', 'linear light')),
    ('patch', Operation('Reference color patch', 'Image quality', 1, 1, 'polygon', colour.patch_colour,
        {'maximum_chroma': 10.5}, 'unusual', 'L*')),
    ('neutral-reference', Operation('Microscope neutral reference check', 'Image quality', 1, 1, 'polygon',
        colour.neutral_balance, {'gain_limit': 1.55}, 'clipping', 'L*')),
    ('polish-spacing', Operation('Polishing pattern spacing', 'Surface', 1, 1, 'polygon',
        texture.ripple_spectrum, {'minimum_cycle_pixels': 4, 'maximum_cycle_pixels': 50}, 'selection', 'mm')),
    ('microtexture', Operation('End-face microtexture', 'Image quality', 1, 1, 'polygon', texture.surface_roughness,
        {'radius': 2.4, 'rough_limit': 0.04}, 'ripple', 'local light departure')),
    ('calibrate-scale', Operation('Reticle scale from known spans', 'Image quality', 1, 1, 'line', calibration.measure_scale,
        {'length_um': 100, 'minimum_support': .95, 'relative_tolerance': .025}, 'selection', 'µm')),
    ('reticle-ticks', Operation('Reticle tick repeatability', 'Image quality', 1, 1, 'line', calibration.reticle_ticks,
        {'minimum_tick_spacing_px': 6, 'minimum_prominence': .10}, 'selection', 'pixels')),
    ('exposure-field', Operation('Illumination falloff map', 'Image quality', 1, 1, 'polygon', colour.exposure_falloff,
        {'radius': 12, 'limit': .18}, 'shade', 'linear light')),
    ('surface-direction', Operation('Polishing texture direction', 'Surface', 1, 1, 'polygon', texture.surface_direction,
        {'confidence': .61, 'radius': 4.5}, 'ripple', 'degrees')),
    ('flat-field-symmetry', Operation('Opposite-side illuminator balance', 'Image quality', 1, 1, 'polygon', quality.symmetry_check,
        {'delta_light': .065}, 'uncertain', 'linear light')),
    ('known-area', Operation('Certified target area check', 'Image quality', 1, 1, 'polygon', scale.polygon_scale,
        {'reference_area_mm2': .035, 'minimum_coverage': .75}, 'selection', 'mm²')),
    ('distance', Operation('Physical scale check', 'Image quality', 1, 1, 'line', scale.distance_read,
        {'spacing_mm': 0.002}, None, 'mm')),
    ('registration', Operation('Repeat landmark alignment', 'Before and after', 2, 2, 'none', registration.registration_report,
        {'model': 'translation', 'shift_x': 0, 'shift_y': 0}, None, 'pixels')),
    ('overlay', Operation('Repeat overlay', 'Before and after', 2, 2, 'none', registration.overlay_payload,
        {'shift_x': 0, 'shift_y': 0, 'weight': 0.5}, None, 'linear light')),
    ('lab-pair', Operation('Matched color difference', 'Before and after', 2, 2, 'polygon', colour_change.matched_lab,
        {'model': 'translation', 'shift_x': 0, 'shift_y': 0, 'minimum_delta': 8}, 'unusual', 'ΔE Lab')),
    ('cleaning', Operation('Wipe comparison by zone', 'Before and after', 2, 2, 'none', repeat_visit.cleaning_comparison,
        {'model': 'translation', 'shift_x': 0, 'shift_y': 0, 'minimum_change': 0.065}, 'unusual', 'linear light')),
    ('wipe-particles', Operation('Particle sites after a wipe', 'Before and after', 2, 2, 'none',
        wipe_spots.wipe_particle_replay, {'minimum_common': .9, 'particle_contrast': .08}, 'uncertain', 'linear light')),
    ('pair-support', Operation('Matched pair support ledger', 'Before and after', 2, 2, 'none',
        wipe_spots.paired_support, {}, 'gaps', 'detector sites')),
    ('paired-profile', Operation('Paired tape line profile', 'Before and after', 2, 2, 'line',
        paired_profile.paired_line_profile,
        {'sample_pitch_um': 0.8, 'width_um': 10.4, 'tracks_per_station': 6, 'minimum_support': 0.98},
        'gaps', 'linear light')),
    ('receipt', Operation('Receiving evidence check', 'Before and after', 1, 1, 'none', repeat_visit.receiving_check,
        {'minimum_coverage': 0.98}, 'uncertain', 'observed evidence')),
])

def known_operation(name):
    if not isinstance(name, str) or name not in TOOLS:
        raise InputError("Choose an available measurement operation.")
    return TOOLS[name]


def compute(store, workspace_id, operation, capture_ids, parameters):
    tool = known_operation(operation)
    frame_ids = [
        record_id(item, "capture")
        for item in sequence(capture_ids, "Selected captures", tool.minimum, tool.maximum)
    ]
    if len(set(frame_ids)) != len(frame_ids):
        raise InputError("Choose different captures for this comparison.")
    handles = [store.find_capture(key, workspace_id) for key in frame_ids]
    frames = [store.load_frame(handle) for handle in handles]
    options = dict(tool.defaults)
    options.update(mapping(parameters, "Measurement parameters"))
    if tool.maximum > 2:
        report, arrays = tool.handler(frames, options)
    else:
        report, arrays = tool.handler(*frames, options)
    if np.asarray(arrays["main"]).shape != frames[0].shape:
        raise RuntimeError("An operation returned a plane outside its reference coordinate grid.")
    report["unit"] = tool.unit
    report["default_layer"] = tool.layer
    source = [
        {"id": handle.id, "name": handle.measurement.name, "capture_time": handle.measurement.captured_at}
        for handle in handles
    ]
    report["captures"] = source
    return handles, options, report, arrays


def compare_planes(expected, current):
    features = []
    for name in sorted(set(expected) | set(current)):
        a = expected.get(name)
        b = current.get(name)
        if a is None or b is None or a.shape != b.shape or a.dtype != b.dtype:
            features.append({"plane": name, "match": False, "reason": "Plane dimensions, data type or name changed."})
        elif np.array_equal(a, b, equal_nan=True):
            features.append({"plane": name, "match": True, "size": list(a.shape)})
        else:
            finite = np.isfinite(a) & np.isfinite(b)
            unequal_support = np.count_nonzero(np.isfinite(a) != np.isfinite(b))
            deviation = np.abs(a[finite].astype(float) - b[finite].astype(float))
            features.append(
                {
                    "plane": name, "match": False, "max_abs_change": float(deviation.max()) if len(deviation) else None,
                    "different_support": int(unequal_support), "size": list(a.shape),
                }
            )
    return features


def reproduce(store, result):
    store.verify_result_sources(result)
    expected = store.load_result_arrays(result)
    _, _, report, arrays = compute(store, result.workspace_id, result.operation, result.captures, result.params)
    normalized = {
        key: np.asarray(value, dtype=expected[key].dtype) if key in expected else value for key, value in arrays.items()
    }
    files = compare_planes(expected, normalized)
    same_report = json_text(report) == json_text(result.report)
    return {
        "match": same_report and all(plane["match"] for plane in files),
        "report_match": same_report,
        "current_report_hash": hash_data(json_text(report).encode()),
        "stored_report_hash": hash_data(json_text(result.report).encode()),
        "compared_planes": files,
    }
