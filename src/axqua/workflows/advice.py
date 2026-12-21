"""Whether the chosen workflow suits the size of the model.

The rule is the user's (design of 2026-12-11): where a stretch is longer than 10 km, or more than ten times as long as wide, the bridge and culvert routine of TELEMAC is the better choice than a model of the whole stretch in OpenFOAM. For a lake, the comparison is with the largest lake computed as a whole with OpenFOAM in the sources found (:data:`COMPUTED_LAKE`). The size is that of the model outline. A ribbon of the length L and the width W has the area L W and the perimeter 2 (L + W), and both stay nearly the same when it winds like a river, so L and W follow from the outline without a centerline.

Reading the outline loads the geodata libraries, so it happens when a workflow is opened and not at every look at its steps.
"""

from __future__ import annotations

import logging
import math
from pathlib import Path

log = logging.getLogger("axqua")

#: Longer than this [m], or longer than this many widths, a stretch is one for TELEMAC.
LONG_STRETCH = 10_000.0
LONG_RATIO = 10.0
#: The largest lake computed as a whole with OpenFOAM in the sources found [m2]: Lake Binaba, 31 ha, over four days (Abbasi et al. 2016, doi 10.3390/w8030084).
COMPUTED_LAKE = 310_000.0


def length_and_width(area: float, perimeter: float) -> tuple[float, float]:
    """Length and width of the ribbon with this *area* and *perimeter*; those of a square where the shape is too compact for one."""
    quarter = perimeter / 4.0
    root = quarter ** 2 - area
    if root <= 0:
        return math.sqrt(area), math.sqrt(area)
    length = quarter + math.sqrt(root)
    return length, area / length


def model_size(cfg) -> tuple[float, float] | None:
    """Length and width [m] of the model outline, or None where there is none that can be read."""
    outline = cfg.geodata.boundary
    if not outline or not Path(outline).is_file():
        return None
    try:
        from axqua.core.geodata import dataset

        shape = dataset(cfg).roi_polygon()
        return length_and_width(float(shape.area), float(getattr(shape, "exterior", shape).length))
    except Exception as exc:  # noqa: BLE001 - advice must never keep a workflow from opening
        log.debug("the model outline gives no advice: %s", exc)
        return None


def _meters(value: float) -> str:
    return f"{value / 1000:.1f} km" if value >= 1000 else f"{value:.0f} m"


def _level_start(cfg) -> bool:
    return getattr(getattr(cfg, "initialization", None), "water_level", None) is not None


def advise(cfg, key: str) -> str:
    """What the size of the model says about the workflow *key*; empty where it fits.

    For a reservoir, the size of the lake against the largest one OpenFOAM is known to have computed as a whole (:data:`COMPUTED_LAKE`); for a river that starts with a level water surface, that workflow III exists.
    """
    if key == "river" and _level_start(cfg):
        return ("The case starts with a level water surface, as a lake or a reservoir does. If its water cannot be waded, workflow III plans the survey from a boat and simulates layers of different temperature and turbid inflows in 3D.")
    if key == "reservoir":
        size = model_size(cfg)
        if size is None or size[0] * size[1] <= 3 * COMPUTED_LAKE:
            return ""
        area = size[0] * size[1]
        return (f"The model area is about {area / 1e6:.1f} km2, {area / COMPUTED_LAKE:.0f} times the largest lake computed as a whole with OpenFOAM in the sources aXqua knows (31 ha over four days). "
                "Simulate the layers of this lake with TELEMAC-3D, and use OpenFOAM only around an intake or a spillway (goal *The flow at an intake or a spillway with OpenFOAM*).")
    if key not in ("river", "structures"):
        return ""
    has_structures = bool(cfg.geodata.structures) and Path(cfg.geodata.structures).is_file()
    if key == "river" and not has_structures:
        return ""
    size = model_size(cfg)
    if size is None:
        return ""
    length, width = size
    long = length > LONG_STRETCH or length > LONG_RATIO * width
    measured = f"The model area is about {_meters(length)} long and {_meters(width)} wide."
    if key == "structures" and long:
        return (f"{measured} For a stretch longer than 10 km, or more than ten times as long as wide, workflow I is usually the better choice: the bridges, culverts and weirs of TELEMAC need a small part of the computing time. "
                "If the flow at the structure itself is the question, stay here and limit the OpenFOAM model to a short part around the structure (step *Choose the OpenFOAM model*).")
    if key == "river" and not long:
        return (f"{measured} It contains structures. If the flow at a structure itself is the question, for example below a bridge deck or in a fishway, workflow II resolves it in three dimensions.")
    return ""


__all__ = ["COMPUTED_LAKE", "LONG_RATIO", "LONG_STRETCH", "advise", "length_and_width", "model_size"]
