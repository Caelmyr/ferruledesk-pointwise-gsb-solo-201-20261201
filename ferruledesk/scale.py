"""Read original photo lengths and validate a stored survey scale."""

import numpy as np

from .colour import luminance_from_frame
from .spatial import along_line, image_points, polygon_area, read_polygon, sample
from .values import InputError, rounded, value_range


def polygon_scale(frame, params):
    polygon, selected=read_polygon(params.get("points"),frame.shape)
    determined=value_range(params.get("reference_area_mm2",10),"Known patch area (mm²)",.00001,5e7)
    minimum=value_range(params.get("minimum_coverage",.75),"Known-area support fraction",.05,1)
    count=int(selected.sum())
    if count < 4:
        raise InputError("Choose a known section patch containing at least four image pixel centres.")
    visible=frame.valid & selected
    theoretical=polygon_area(polygon)
    if theoretical<=0:
        raise InputError("The geometric area of this patch cannot be evaluated.")
    inferred=np.sqrt(determined/theoretical)
    stated=frame.metadata.mm_per_pixel
    measured=count*(stated)**2
    coverage=int(visible.sum())/count
    px,valid=luminance_from_frame(frame)
    return {
        "title":"Known-area calibration check","annotation":polygon.tolist(),
        "statistics":{
            "known_area_mm2":determined,"current_sampled_area_mm2":rounded(measured,6),
            "inferred_mm_per_pixel":rounded(inferred,6),"recorded_mm_per_pixel":stated,
            "measured_fraction":rounded(coverage,5),"grid_pixels":count,
        },
        "decision":{"usable":coverage>=minimum,"reason":"The reference area is supported." if coverage>=minimum else "The known area has insufficient measured coverage."},
    }, {"main":px,"support":valid,"selection":visible}


def distance_read(frame, params):
    points=image_points(params.get("points"),frame.shape,"Measured route points",2,27)
    unit=frame.metadata.mm_per_pixel
    spacing=value_range(params.get("spacing_mm",max(.002,unit)),"Check interval (mm)",.002,100)
    data,valid=luminance_from_frame(frame)
    trajectory=along_line(points,spacing/unit,frame.metadata.mm_per_pixel)
    values,samples=sample(data,valid,trajectory.pixels)
    valid_path=np.isfinite(values)
    length=float(trajectory.length)
    indices=trajectory.segment
    segments=[]
    for idx,length_px in enumerate(np.linalg.norm(np.diff(points,axis=0),axis=1)):
        focus=indices==idx
        count=int(focus.sum())
        kept=int((focus & valid_path).sum())
        segments.append({
            "segment":idx+1,"length_mm":rounded(length_px*unit,5),"stations":count,
            "observed":kept,"support_fraction":rounded(kept/count,5) if count else None,
        })
    return {
        "title":"Measured section distance",
        "annotation":points.tolist(),"statistics":{"distance_mm":rounded(length,5),"stations":len(values),"observed":int(valid_path.sum())},
        "segments":segments,"legend":"Sheet length comes from the stored source scale. Measurements with no detector support are displayed separately.",
    }, {"main":data,"support":valid}
