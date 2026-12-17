"""A first value of the roughness ks of a riverbed, from one grain size.

The first model of a reach needs one roughness value before anything has been measured. :func:`estimate` computes it from a representative grain size in millimeters, and adds the resistance of bedforms where the model does not resolve them; :func:`apply` enters it in a case, for all roughness zones alike. The value is a start: the calibration replaces it.

**Grain roughness.** Gravel and coarser: ks = 6.1 D50 = 2.8 D84 = 2.4 D90 (López and Barragán 2008, from natural gravel-bed rivers, so the small forms between the grains are included). They give no factor for the mean diameter. Their three factors describe a lognormal grain size distribution with D84/D50 = 2.2, in which the mean diameter is 1.36 D50, so ks = 4.5 dm. Sand: ks = 2.5 D50 (Engelund and Hansen 1967) or 3 D90 (van Rijn 1982).

**Ripples and dunes** in sand: the predictor of van Rijn (2007), as TELEMAC's module GAIA computes it (``ride_vr.f``).

**Steps, riffles, or forms of a known size**: ks = 1.1 H (1 - exp(-25 H/L)) on top of the grain roughness, for forms of the height H and the spacing L (van Rijn 1982). He derived it for dunes. For step-pool channels it was compared with friction factors measured at high flow in five reaches of the Rio Cordon (Comiti et al. 2007; USDA RMRS-GTR-323): these correspond to ks = 3.1 to 4.2 D84, and the estimate for steps of the height D84 is 3.9 D84.

A form that the terrain model shows and the mesh resolves deflects the flow in the model already. Adding its resistance to ks would count it twice, so forms longer than ten cells add nothing (``resolved``).
"""

from __future__ import annotations

import csv
import math
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path

from axqua.core.errors import ConfigError

SAND_LIMIT = 2.0                     # [mm] gravel above
SILT_LIMIT = 0.063                   # [mm] silt and clay below
#: The grain sizes a user can give: ``key -> (name, factor for gravel, factor for sand, size / D50 in sand)``.
SIZES = {
    "dm": ("mean diameter dm", 4.5, 2.5, 1.0),
    "d50": ("D50", 6.1, 2.5, 1.0),
    "d84": ("D84", 2.8, 3.0, 1.7),
    "d90": ("D90", 2.4, 3.0, 2.0),
}
#: The states of the bed: ``key -> (name, for sand, for gravel)``.
BEDS = {
    "plane": ("plane bed", True, True),
    "ripples": ("ripples", True, False),
    "dunes": ("dunes", True, False),
    "riffle-pool": ("riffles and pools", False, True),
    "step-pool": ("steps and pools", False, True),
}
CELLS_PER_FORM = 10                  # a form this many cells long is resolved by the mesh
#: The range of ks around the estimate, as factors. Symmetric, because the nominal value of a zone is the middle of its range.
RANGE = (0.3, 1.7)
#: The mobility parameter at which the dunes of van Rijn (2007) are roughest; used where no velocity is known.
ROUGHEST_DUNES = 115.0


class RoughnessError(ConfigError):
    """A grain size or a bed the estimate cannot work with, or a case it cannot be entered in."""


@dataclass
class Estimate:
    """The roughness of a bed and how it was obtained. Lengths in meters."""

    ks: float
    ks_min: float
    ks_max: float
    grain: float                     # the share of the grains
    forms: float                     # what the bedforms add
    bed: str
    steps: list[str] = field(default_factory=list)      # the calculation, one line per term
    notes: list[str] = field(default_factory=list)      # what to know before using it

    def as_dict(self) -> dict:
        return asdict(self)


def _round(value: float) -> float:
    """Two significant digits: more would pretend an accuracy the estimate does not have."""
    return float(f"{value:.2g}")


def _length(value: float) -> str:
    return f"{value:.2g} m" if value >= 0.01 else f"{value * 1000:.2g} mm"


def _positive(name: str, value: float | None) -> float | None:
    if value is None:
        return None
    value = float(value)
    if not math.isfinite(value) or value <= 0.0:
        raise RoughnessError(f"{name} must be larger than zero", subject=name)
    return value


def form_roughness(height: float, length: float) -> float:
    """The ks [m] of bedforms of the *height* and spacing *length* [m] (van Rijn 1982)."""
    return 1.1 * height * (1.0 - math.exp(-25.0 * height / length))


def sand_forms(d50: float, mobility: float, depth: float | None) -> tuple[float, float]:
    """``(ripples, dunes)``: the ks [m] of the ripples, and of mega-ripples and dunes together, in sand of the size *d50* [m] (van Rijn 2007).

    *mobility* is U²/((s - 1) g d50). Without a *depth* there is no value for the dunes.
    """
    coarse = 1.0 if d50 <= 0.0005 else (0.0005 / d50) ** 1.5
    ripples = coarse * d50 * (85.0 - 65.0 * math.tanh(0.015 * (mobility - 150.0)))
    if depth is None:
        return ripples, 0.0
    fine = min(d50 / (1.5 * 0.000062), 1.0)
    if mobility > 550.0:
        mega = 0.02 if fine == 1.0 else 200.0 * d50
    else:
        mega = 0.00002 * fine * depth * (1.0 - math.exp(-0.05 * mobility)) * (550.0 - mobility)
    dunes = 0.0 if mobility > 600.0 else min(0.00008 * fine * depth * (1.0 - math.exp(-0.02 * mobility)) * (600.0 - mobility), 1.0)
    return ripples, math.hypot(mega, dunes)


def estimate(grain_mm: float, size: str = "dm", bed: str = "auto", *, depth: float | None = None, velocity: float | None = None, width: float | None = None,
             form_height: float | None = None, form_length: float | None = None, edge: float | None = None, resolved: bool | None = None) -> Estimate:
    """The roughness of a bed with the grain size *grain_mm* [mm], of which *size* says what it is (:data:`SIZES`).

    *bed* is one of :data:`BEDS`, or ``auto``: a plane bed for gravel, and for sand dunes where the water *depth* [m] is known and ripples where it is not. *velocity* [m/s] refines the estimate for sand. *form_height* and *form_length* [m] replace the usual height and spacing of steps and riffles, whose spacing otherwise follows from the channel *width* [m]. *edge* is the edge length of the channel cells [m], which decides whether the model resolves the forms, unless *resolved* says so.
    """
    grain_mm = _positive("grain_size", grain_mm)
    if grain_mm is None:
        raise RoughnessError("the estimate needs a grain size in millimeters", subject="grain_size")
    depth, velocity, width = _positive("depth", depth), _positive("velocity", velocity), _positive("width", width)
    form_height, form_length, edge = _positive("form_height", form_height), _positive("form_length", form_length), _positive("edge", edge)
    if size not in SIZES:
        raise RoughnessError(f"there is no grain size {size!r}", subject="size", remedy="Known are: " + ", ".join(SIZES))
    name, gravel_factor, sand_factor, to_d50 = SIZES[size]
    sand = grain_mm < SAND_LIMIT
    if bed == "auto":
        bed = "plane" if not sand else "dunes" if depth is not None else "ripples"
    if bed not in BEDS:
        raise RoughnessError(f"there is no bed {bed!r}", subject="bed", remedy="Known are: " + ", ".join(BEDS))
    if not BEDS[bed][1 if sand else 2]:
        fitting = ", ".join(key for key, entry in BEDS.items() if entry[1 if sand else 2])
        raise RoughnessError(f"a bed with {BEDS[bed][0]} does not form in {'sand' if sand else 'gravel'} of {grain_mm:g} mm", subject="bed", remedy=f"Choose one of: {fitting}.")

    grain_size = grain_mm / 1000.0
    factor = sand_factor if sand else gravel_factor
    grain = factor * grain_size
    steps = [f"{'sand' if sand else 'gravel'}: ks = {factor:g} x {name} = {factor:g} x {grain_mm:g} mm = {_length(grain)}"]
    notes: list[str] = []
    if grain_mm < SILT_LIMIT:
        notes.append("This is silt or clay. Such a bed is cohesive, and its roughness depends on plants, clods and tracks and not on the grains.")
    if bed in ("ripples", "dunes"):
        total = _sand_bed(bed, grain_size / to_d50, grain, depth, velocity, steps, notes)
    else:
        total = grain + _coarse_forms(bed, grain / SIZES["d84"][1], depth, width, form_height, form_length, edge, resolved, steps, notes)
    if depth is not None and total > depth:
        notes.append(f"The roughness is larger than the water depth of {depth:g} m. The friction law describes a flow much deeper than its roughness, so one ks holds only near one discharge: calibrate it at the discharge that matters.")
    ks = _round(total)
    return Estimate(ks, _round(RANGE[0] * ks), _round(RANGE[1] * ks), grain, total - grain, bed, steps, notes)


def _sand_bed(bed: str, d50: float, grain: float, depth, velocity, steps, notes) -> float:
    if bed == "dunes" and depth is None:
        raise RoughnessError("the roughness of dunes depends on the water depth", subject="depth", remedy="Enter the mean water depth, or choose ripples.")
    mobility = ROUGHEST_DUNES if velocity is None else velocity ** 2 / (1.65 * 9.81 * d50)
    ripples, dunes = sand_forms(d50, mobility, depth if bed == "dunes" else None)
    steps.append(f"ripples: ks = {_length(ripples)} (van Rijn 2007)")
    if bed == "dunes":
        steps.append(f"dunes in {depth:g} m deep water: ks = {_length(dunes)} (van Rijn 2007)")
        if velocity is None:
            notes.append("No flow velocity is given, so the dunes are assumed as rough as they can get at this depth.")
    if mobility > 600.0:
        notes.append("At this velocity, the flow washes the dunes out, and the bed is nearly plane.")
    return max(math.hypot(ripples, dunes), grain)


def _coarse_forms(bed: str, d84: float, depth, width, height, length, edge, resolved, steps, notes) -> float:
    if bed == "plane" and height is None:
        return 0.0
    name = BEDS[bed][0] if bed != "plane" else "forms"
    if bed == "step-pool":
        height = height or d84
        length = length or 6.0 * height
    elif bed == "riffle-pool":
        length = length or (6.0 * width if width else None)
    if resolved is None:
        # riffles are ten and more meters long: without a length to judge by, they count as resolved and steps do not
        resolved = length >= CELLS_PER_FORM * edge if length and edge else bed == "riffle-pool"
    if resolved:
        steps.append(f"{name}: nothing added, the model resolves them")
        notes.append(f"The mesh resolves the {name}, provided that the terrain model shows them. Their resistance then results from the computed flow, and adding it to ks would count it twice.")
        return 0.0
    height = height or (depth if bed == "riffle-pool" else None)
    if height is None or length is None:
        raise RoughnessError(f"the resistance of the {name} depends on their height and spacing", subject="form_height" if height is None else "form_length",
                             remedy="Enter both" + (", or the water depth and the channel width." if bed == "riffle-pool" else "."))
    added = form_roughness(height, length)
    steps.append(f"{name}, {height:.2g} m high and {length:.2g} m apart: + {_length(added)} (van Rijn 1982)")
    if bed == "step-pool":
        notes.append("In step-pool channels, the resistance falls strongly with rising discharge. The estimate holds for high flow; at low flow, one ks describes such a channel poorly.")
    return added


# --------------------------------------------------------------------------- #
# entering the value in a case
# --------------------------------------------------------------------------- #


def zone_ids(cfg) -> list[int]:
    """The IDs of the roughness zones of a case, from the table and the polygons; empty for a case without zones."""
    if cfg.geodata.roughness_zones is None:
        return []
    from axqua.core import geodata

    ids: set[int] = set()
    table = cfg.geodata.roughness_table
    if table is not None and Path(table).is_file():
        ids |= set(geodata.read_roughness_zones(Path(table)))
    if Path(cfg.geodata.roughness_zones).is_file():
        zones = geodata.dataset(cfg).roughness_zones()
        column = next((c for c in zones.columns if str(c).lower() == cfg.mesh.roughness_zone_field.lower()), None)
        if column is None:
            raise RoughnessError(f"the layer {Path(cfg.geodata.roughness_zones).name} has no column {cfg.mesh.roughness_zone_field!r}", subject="geodata.roughness_zones")
        ids |= {int(value) for value in zones[column].dropna()}
    return sorted(ids)


def apply(cfg, case: Path, result: Estimate) -> dict:
    """Enter *result* in the case: the same range for every roughness zone, or one value for the whole bed of a case without zones.

    The roughness table and the case file from before are kept once, as ``<name>.bak``, and never replaced. Returns ``{zones, written, kept}``.
    """
    from axqua.casecli import _write
    from axqua.core.casecheck import read_raw

    if cfg.friction.zones:
        raise RoughnessError("the case sets its roughness with friction.zones", subject="friction.zones", remedy="Change the coefficients there, or remove the entry.")
    if cfg.surfaces.active:
        raise RoughnessError("the roughness of this case comes from its classes of surfaces", subject="surfaces", remedy="Enter the roughness in the table of the surface classes.")
    case = Path(case)
    raw = read_raw(case)
    ids = zone_ids(cfg)
    written, kept = [], []
    if ids:
        table = cfg.geodata.roughness_table
        target = Path(table) if table is not None else Path(cfg.geodata.roughness_zones).with_name("roughness-table.csv")
        flags = _flags(target)
        copy = target.with_name(target.name + ".bak")
        if target.is_file() and not copy.exists():
            shutil.copy2(target, copy)
            kept.append(str(copy))
        temporary = target.with_name(target.name + ".tmp")
        with temporary.open("w", newline="", encoding="utf-8") as handle:
            rows = csv.writer(handle, lineterminator="\n")
            rows.writerow(["zone_id", "ks_min", "ks_max", "calibration"])
            rows.writerows([zone, f"{result.ks_min:g}", f"{result.ks_max:g}", "yes" if flags.get(zone, True) else "no"] for zone in ids)
        temporary.replace(target)
        written.append(str(target))
        if table is not None and cfg.friction.roughness_law == 5:
            return {"zones": ids, "written": written, "kept": kept}
        if table is None:
            try:
                entry = target.relative_to(case.resolve().parent)
            except ValueError:
                entry = target
            raw.setdefault("geodata", {})["roughness_table"] = str(entry)
        raw.setdefault("friction", {})["roughness_law"] = 5
    else:
        raw["friction"] = {**(raw.get("friction") or {}), "default_law": 5, "default_coefficient": result.ks}
    backup = _write(case, raw)
    written.append(str(case))
    kept += [str(backup)] if backup else []
    return {"zones": ids, "written": written, "kept": kept}


def _flags(table: Path) -> dict[int, bool]:
    """Which zones of an existing table are calibrated: the estimate changes values, not this choice."""
    if not table.is_file():
        return {}
    from axqua.core.geodata import read_roughness_zones

    return {zone: record.calibrate is not False for zone, record in read_roughness_zones(table).items()}


__all__ = ["BEDS", "Estimate", "RoughnessError", "SIZES", "apply", "estimate", "form_roughness", "sand_forms", "zone_ids"]
