"""The soil that the runoff can erode, zone by zone and node by node: the bed GAIA starts from.

The block ``morphodynamics`` describes one soil for the whole model: its sediment classes (grain size, density, cohesive or not), the share of each class, the thickness of the soil that can erode and the parameters of its cohesive part. Where the soil differs from place to place, the soil table of the hydrology mode says so per soil zone (:class:`axqua.hydrology.soil.ZoneSediment`), in the same polygons that give the infiltration. The classes stay the same everywhere; what a zone changes is:

* **the share of each class** (grain size and cohesion): the columns ``fraction_1``, ``fraction_2``, ... in the order of ``morphodynamics.sediment_classes``; else the shares ``sand``, ``silt`` and ``clay`` of the row; else, in a table of several zones, those of its texture class (:data:`axqua.hydrology.sediment.TEXTURE_SHARES`); else the shares of the block. A table of one zone describes the soil of the block, whose shares the Sediment transport wizard may have set more precisely than the texture class says, so its texture class alone changes nothing. Silt and clay go to the cohesive classes and sand to the others, each split among its classes as the block splits it. This is the rule of the Sediment transport wizard for a loam: the fines erode as a cohesive class, the sand as a non-cohesive one;
* **the thickness of the soil that can erode** (``layer_thickness``), 0 for a sealed zone and under a sealed surface;
* **the cohesive soil**: its critical shear stress for erosion (``mud_erosion_shear``), the Partheniades constant (``partheniades``) and its dry density (``mud_concentration``), which is how compact it is and sets its porosity, 1 - dry density / grain density.

The porosity of the sand (GAIA's ``LAYERS NON COHESIVE BED POROSITY``) is one value per bed layer in GAIA and cannot differ between zones.

A case whose soil table gives no sediment column, with neither soil zones nor sealed surfaces, keeps the bed of the block; so does a case whose zones all come out as the block (:func:`matches_case`). Otherwise the build writes the bed of every node into a file GAIA starts from (:mod:`axqua.solvers.telemac.gaia_bed`).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np

log = logging.getLogger("axqua")

#: GAIA's thickness of the bed when ``LAYERS INITIAL THICKNESS`` is not given: 100 m over all layers (``lecdon_gaia.f``).
GAIA_THICKNESS = 100.0

#: The cohesive parameters, as named in the block ``morphodynamics`` and in the soil table.
MUD_KEYS = ("mud_erosion_shear", "partheniades", "mud_concentration")


@dataclass(frozen=True)
class ZoneBed:
    """The soil one zone can lose: the share of each class, the thickness and the cohesive parameters (None: the block's, else GAIA's default)."""

    zone_id: int
    fractions: tuple[float, ...]
    thickness: float
    mud_erosion_shear: float | None
    partheniades: float | None
    mud_concentration: float | None
    composition: str              # fractions | shares | texture | case
    notes: tuple[str, ...] = ()


@dataclass
class NodeBed:
    """The bed of every node: ``fractions`` is (classes, nodes); a cohesive parameter is NaN where neither the zone nor the block gives one."""

    fractions: np.ndarray
    thickness: np.ndarray
    mud_erosion_shear: np.ndarray
    partheniades: np.ndarray
    mud_concentration: np.ndarray
    zone: np.ndarray
    sealed: np.ndarray
    zones: dict[int, ZoneBed] = field(default_factory=dict)

    @property
    def npoin(self) -> int:
        return int(self.thickness.size)


def case_fractions(m) -> tuple[float, ...]:
    """The share of each class in the block, summing to 1 (equal shares where the block gives none)."""
    values = m.fractions()
    n = len(m.classes)
    if values is None:
        return tuple([1.0 / n] * n)
    total = float(sum(values))
    return tuple(float(v) / total for v in values)


def case_thickness(m) -> float:
    """The thickness of the soil that can erode in the block, of each bed layer."""
    if m.layer_thickness is not None:
        return float(m.layer_thickness)
    return GAIA_THICKNESS / max(1, int(m.bed_layers))


def shares_to_fractions(m, shares: tuple[float, float, float]) -> tuple[tuple[float, ...], tuple[str, ...]]:
    """The share of each class of the block for a soil of *shares* (sand, silt, clay in %).

    Silt and clay go to the cohesive classes and sand to the non-cohesive ones, each part split among its classes as the block splits it (equally where the block gives those classes no share). A part the classes have no kind for goes to the other kind, with a note.
    """
    classes = m.classes
    kinds = [m.class_type(c) for c in classes]
    base = case_fractions(m)
    sand, silt, clay = (float(v) for v in shares)
    total = sand + silt + clay
    parts = {"NCO": sand / total, "CO": (silt + clay) / total}
    notes = []
    for kind, other, what in (("CO", "NCO", "silt and clay"), ("NCO", "CO", "sand")):
        if parts[kind] > 0 and kind not in kinds:
            notes.append(f"its {100 * parts[kind]:.0f} % {what} count as "
                         f"{'cohesive' if other == 'CO' else 'non-cohesive'}: the "
                         f"sediment classes have no {'cohesive' if kind == 'CO' else 'non-cohesive'} class")
            parts[other] += parts[kind]
            parts[kind] = 0.0
    out = [0.0] * len(kinds)
    for kind in ("CO", "NCO"):
        members = [k for k, t in enumerate(kinds) if t == kind]
        weight = sum(base[k] for k in members)
        for k in members:
            share = base[k] / weight if weight > 0 else 1.0 / len(members)
            out[k] = parts[kind] * share
    return tuple(out), tuple(notes)


def zone_bed(m, zone, *, textures: bool = True) -> ZoneBed:
    """The bed of one soil zone (a :class:`axqua.hydrology.soil.ZoneSoil`) under the block *m*; see the module docstring for the rules. *textures* False leaves the texture class out (a table of one zone)."""
    from axqua.hydrology.sediment import TEXTURE_SHARES

    s = zone.sediment
    n = len(m.classes)
    notes: tuple[str, ...] = ()
    if s.fractions is not None:
        if len(s.fractions) > n:
            raise ValueError(f"soil zone {zone.zone_id}: fraction_{len(s.fractions)} is "
                             f"given but the case has {n} sediment class(es)")
        values = list(s.fractions) + [0.0] * (n - len(s.fractions))
        total = sum(values)
        fractions, composition = tuple(v / total for v in values), "fractions"
        if abs(total - 1.0) > 0.01:
            notes = (f"its fractions add up to {total:g}, not 1, and were scaled to 1",)
    elif s.shares is not None:
        fractions, notes = shares_to_fractions(m, s.shares)
        composition = "shares"
    else:
        key = " ".join(zone.texture.lower().replace("_", " ").replace("-", " ").split())
        if textures and key in TEXTURE_SHARES:
            fractions, notes = shares_to_fractions(m, TEXTURE_SHARES[key])
            composition = "texture"
        else:
            fractions, composition = case_fractions(m), "case"
    if s.layer_thickness is not None:
        thickness = float(s.layer_thickness)
    else:
        thickness = 0.0 if zone.sealed else case_thickness(m)
    mud = {key: (getattr(s, key) if getattr(s, key) is not None else getattr(m, key))
           for key in MUD_KEYS}
    return ZoneBed(zone.zone_id, fractions, thickness, composition=composition,
                   notes=notes, **{k: (None if v is None else float(v)) for k, v in mud.items()})


def zoned(cfg) -> bool:
    """Whether the soil of the hydrology mode shapes the bed of GAIA: sediment transport is on and the case has soil zones, sealed surfaces or a sediment column in its soil table."""
    h = getattr(cfg, "hydrology", None)
    m = cfg.morphodynamics
    if not (getattr(cfg, "hydrology_mode", False) and m.enabled):
        return False
    if h.soil_table is None and not h.soil_texture:
        return False
    if h.soil_zones is not None or h.sealed_surfaces is not None:
        return True
    if h.soil_table is None:
        return False
    from axqua.hydrology import soil

    return any(z.sediment.given for z in soil.case_zones(cfg).values())


def node_bed(cfg, x: np.ndarray, y: np.ndarray) -> NodeBed | None:
    """The bed of every node from the soil zones, or None where the soil does not shape it (:func:`zoned`)."""
    if not zoned(cfg):
        return None
    from axqua.hydrology import soil

    m = cfg.morphodynamics
    zones = soil.case_zones(cfg)
    ids, sealed = soil.node_zones(cfg, np.asarray(x), np.asarray(y), zones)
    beds = {zid: zone_bed(m, z, textures=len(zones) > 1) for zid, z in zones.items()}
    n = len(m.classes)
    order = {zid: k for k, zid in enumerate(sorted(beds))}
    index = np.array([order[int(i)] for i in ids], dtype=int)
    table = [beds[zid] for zid in sorted(beds)]

    def column(get):
        return np.array([np.nan if get(b) is None else get(b) for b in table],
                        dtype=float)[index]

    fractions = np.array([[b.fractions[k] for b in table] for k in range(n)],
                         dtype=float)[:, index]
    thickness = column(lambda b: b.thickness)
    thickness[sealed] = 0.0
    return NodeBed(fractions=fractions, thickness=thickness,
                   mud_erosion_shear=column(lambda b: b.mud_erosion_shear),
                   partheniades=column(lambda b: b.partheniades),
                   mud_concentration=column(lambda b: b.mud_concentration),
                   zone=np.asarray(ids, dtype=int), sealed=np.asarray(sealed, dtype=bool),
                   zones={zid: beds[zid] for zid in sorted(set(int(i) for i in ids))})


def matches_case(m, bed: NodeBed, *, tol: float = 1e-9) -> bool:
    """Whether every node has the bed of the block, so that GAIA's keywords alone describe it."""
    base = np.asarray(case_fractions(m))[:, None]
    if not np.allclose(bed.fractions, base, rtol=0.0, atol=tol):
        return False
    if not np.allclose(bed.thickness, case_thickness(m), rtol=0.0, atol=tol):
        return False
    for key in MUD_KEYS:
        value, values = getattr(m, key), getattr(bed, key)
        if value is None:
            if not np.all(np.isnan(values)):
                return False
        elif not np.allclose(values, float(value), rtol=1e-12, atol=0.0):
            return False
    return True


def describe(bed: NodeBed) -> list[str]:
    """One line per zone for the log: where its composition comes from, its thickness and its cohesive soil."""
    lines = []
    for zid, b in bed.zones.items():
        nodes = int((bed.zone == zid).sum())
        mud = ", ".join(f"{k} {getattr(b, k):g}" for k in MUD_KEYS
                        if getattr(b, k) is not None)
        lines.append(f"zone {zid} ({nodes} nodes, from {b.composition}): classes "
                     + "/".join(f"{v:.3g}" for v in b.fractions)
                     + f", {b.thickness:g} m" + (f", {mud}" if mud else "")
                     + "".join(f"; {note}" for note in b.notes))
    if bed.sealed.any():
        lines.append(f"{int(bed.sealed.sum())} node(s) under sealed surfaces: no soil "
                     "that can erode")
    return lines
