"""The soil that the runoff can erode, zone by zone and node by node: the bed GAIA starts from.

The block ``morphodynamics`` describes one soil for the whole model: its sediment classes (grain size, density, cohesive or not), the share of each class, the thickness of the soil that can erode and the parameters of its cohesive part. GAIA reads them from its steering file, where a keyword of ``extra_keywords`` replaces the one aXqua writes and GAIA's default stands for one that is not written; :class:`Block` holds them as GAIA reads them (:func:`axqua.solvers.telemac.gaia_bed.block`). Where the soil differs from place to place, the soil table of the hydrology mode says so per soil zone (:class:`axqua.hydrology.soil.ZoneSediment`), in the same polygons that give the infiltration. The classes stay the same everywhere; what a zone changes is:

* **the share of each class** (grain size and cohesion): the columns ``fraction_1``, ``fraction_2``, ... in the order of ``morphodynamics.sediment_classes``; else the shares ``sand``, ``silt`` and ``clay`` of the row; else, in a table of several zones, those of its texture class (:data:`axqua.hydrology.sediment.TEXTURE_SHARES`); else the shares of the block. A table of one zone describes the soil of the block, whose shares the Sediment transport wizard may have set more precisely than the texture class says, so its texture class alone changes nothing. Silt and clay go to the cohesive classes and sand to the others, each split among its classes as the block splits it. This is the rule of the Sediment transport wizard for a loam: the fines erode as a cohesive class, the sand as a non-cohesive one;
* **the thickness of the soil that can erode** (``layer_thickness``, of each bed layer as in the block), 0 for a sealed zone whatever its row says, and under a sealed surface;
* **the cohesive soil**: its critical shear stress for erosion (``mud_erosion_shear``), the Partheniades constant (``partheniades``) and its dry density (``mud_concentration``), which is how compact it is and sets its porosity, 1 - dry density / grain density.

The porosity of the sand (GAIA's ``LAYERS NON COHESIVE BED POROSITY``) is one value per bed layer in GAIA and cannot differ between zones.

A case whose soil table gives no sediment column, with neither soil zones nor sealed surfaces, keeps the bed of the block; so does a case whose zones all come out as the block (:func:`matches`). Otherwise the build writes the bed of every node into a file GAIA starts from (:mod:`axqua.solvers.telemac.gaia_bed`).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np

log = logging.getLogger("axqua")

#: The cohesive parameters, as named in the block ``morphodynamics`` and in the soil table.
MUD_KEYS = ("mud_erosion_shear", "partheniades", "mud_concentration")


@dataclass(frozen=True)
class Block:
    """The bed of the block ``morphodynamics`` as GAIA reads it from its steering file: per class its kind (``CO``/``NCO``), density and share, per stratum (``NUMBER OF LAYERS FOR INITIAL STRATIFICATION``) the thickness and the cohesive parameters, per numerical layer the porosity of the sand, and the active layer thickness."""

    kinds: tuple[str, ...]
    densities: tuple[float, ...]
    fractions: tuple[float, ...]
    thickness: tuple[float, ...]
    mud_concentration: tuple[float, ...]
    mud_erosion_shear: tuple[float, ...]
    partheniades: tuple[float, ...]
    porosity: tuple[float, ...]
    active_layer: float

    @property
    def strata(self) -> int:
        return len(self.thickness)

    @property
    def active(self) -> bool:
        """GAIA adds an active layer above the strata with more than one class."""
        return len(self.kinds) > 1

    def uniform(self, key: str) -> float | None:
        """The value of *key* (``thickness`` or a cohesive parameter) where every stratum has the same, else None."""
        values = set(getattr(self, key))
        return values.pop() if len(values) == 1 else None


@dataclass(frozen=True)
class ZoneBed:
    """The soil one zone can lose: the share of each class, the thickness and the cohesive parameters; None is the block's."""

    zone_id: int
    fractions: tuple[float, ...]
    thickness: float | None
    mud_erosion_shear: float | None
    partheniades: float | None
    mud_concentration: float | None
    composition: str              # fractions | shares | texture | case
    notes: tuple[str, ...] = ()


@dataclass
class NodeBed:
    """The bed of every node: ``fractions`` is (classes, nodes); the thickness and the cohesive parameters are NaN where the node has those of the block."""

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


def shares_to_fractions(block: Block, shares: tuple[float, float, float]) -> tuple[tuple[float, ...], tuple[str, ...]]:
    """The share of each class of the block for a soil of *shares* (sand, silt, clay in %).

    Silt and clay go to the cohesive classes and sand to the non-cohesive ones, each part split among its classes as the block splits it (equally where the block gives those classes no share). A part the classes have no kind for goes to the other kind, with a note.
    """
    kinds = list(block.kinds)
    base = block.fractions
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


def zone_bed(block: Block, zone, *, textures: bool = True) -> ZoneBed:
    """The bed of one soil zone (a :class:`axqua.hydrology.soil.ZoneSoil`) under *block*; see the module docstring for the rules. *textures* False leaves the texture class out (a table of one zone)."""
    from axqua.hydrology.sediment import TEXTURE_SHARES

    s = zone.sediment
    n = len(block.kinds)
    notes: list[str] = []
    if s.fractions is not None:
        extra = [k + 1 for k, v in enumerate(s.fractions) if k >= n and v > 0]
        if extra:
            raise ValueError(f"soil zone {zone.zone_id}: fraction_{extra[-1]} is given but "
                             f"the case has {n} sediment class(es)")
        values = (list(s.fractions) + [0.0] * n)[:n]
        total = sum(values)
        if not total > 0:
            raise ValueError(f"soil zone {zone.zone_id}: its fractions of the "
                             f"{n} sediment class(es) add up to 0")
        fractions, composition = tuple(v / total for v in values), "fractions"
        if abs(total - 1.0) > 0.01:
            notes.append(f"its fractions add up to {total:g}, not 1, and were scaled to 1")
    elif s.shares is not None:
        fractions, found = shares_to_fractions(block, s.shares)
        notes += found
        composition = "shares"
    else:
        key = " ".join(zone.texture.lower().replace("_", " ").replace("-", " ").split())
        if textures and key in TEXTURE_SHARES:
            fractions, found = shares_to_fractions(block, TEXTURE_SHARES[key])
            notes += found
            composition = "texture"
        else:
            fractions, composition = tuple(block.fractions), "case"
    if zone.sealed:
        thickness = 0.0
        if s.layer_thickness:
            notes.append(f"it is sealed: its layer_thickness of {s.layer_thickness:g} m "
                         "is left out")
    else:
        thickness = s.layer_thickness
    return ZoneBed(zone.zone_id, fractions, thickness, composition=composition,
                   notes=tuple(notes), **{k: getattr(s, k) for k in MUD_KEYS})


def zoned(cfg) -> bool:
    """Whether the soil of the hydrology mode shapes the bed of GAIA: sediment transport is on and the case has sealed surfaces, soil zones of a soil table, or a sediment column in its soil table."""
    h = getattr(cfg, "hydrology", None)
    m = cfg.morphodynamics
    if not (getattr(cfg, "hydrology_mode", False) and m.enabled):
        return False
    if h.sealed_surfaces is not None:
        return True
    if h.soil_table is None:
        return False
    if h.soil_zones is not None:
        return True
    from axqua.hydrology import soil

    return any(z.sediment.given for z in soil.case_zones(cfg).values())


def _without_soil(cfg) -> bool:
    """A case without a soil (``infiltration: none`` with neither table nor texture): one zone of the block."""
    h = cfg.hydrology
    return h.soil_table is None and not h.soil_texture


def node_bed(cfg, x: np.ndarray, y: np.ndarray, block: Block) -> NodeBed | None:
    """The bed of every node from the soil zones under *block*, or None where the soil does not shape it (:func:`zoned`). Raises on sediment columns the build cannot use."""
    if not zoned(cfg):
        return None
    from axqua.hydrology import soil

    x, y = np.asarray(x), np.asarray(y)
    if _without_soil(cfg):
        zones = {1: soil.ZoneSoil(1, 0.0, 0.1, 0.4, 0.0)}
        ids, sealed = np.ones(x.size, dtype=int), soil.sealed_nodes(cfg, x, y)
    else:
        zones = soil.case_zones(cfg)
        problems = [f"soil zone {zid}: {'; '.join(z.sediment.problems())}"
                    for zid, z in zones.items() if z.sediment.problems()]
        if problems:
            raise ValueError(". ".join(problems))
        ids, sealed = soil.node_zones(cfg, x, y, zones)
    beds = {zid: zone_bed(block, z, textures=len(zones) > 1) for zid, z in zones.items()}
    order = sorted(beds)
    index = np.searchsorted(order, ids)
    table = [beds[zid] for zid in order]

    def column(get):
        return np.array([np.nan if get(b) is None else get(b) for b in table],
                        dtype=float)[index]

    fractions = np.array([b.fractions for b in table], dtype=float).T[:, index]
    thickness = column(lambda b: b.thickness)
    thickness[sealed] = 0.0
    return NodeBed(fractions=fractions, thickness=thickness,
                   mud_erosion_shear=column(lambda b: b.mud_erosion_shear),
                   partheniades=column(lambda b: b.partheniades),
                   mud_concentration=column(lambda b: b.mud_concentration),
                   zone=np.asarray(ids, dtype=int), sealed=np.asarray(sealed, dtype=bool),
                   zones={zid: beds[zid] for zid in sorted(set(int(i) for i in ids))})


def matches(block: Block, bed: NodeBed, *, tol: float = 1e-9) -> bool:
    """Whether every node has the bed of the block, so that GAIA's keywords alone describe it."""
    base = np.asarray(block.fractions)[:, None]
    if not np.allclose(bed.fractions, base, rtol=0.0, atol=tol):
        return False
    for key, values in (("thickness", bed.thickness),
                        *((k, getattr(bed, k)) for k in MUD_KEYS)):
        given = values[~np.isnan(values)]
        if not given.size:
            continue
        value = block.uniform(key)
        if value is None or not np.allclose(given, value, rtol=1e-12, atol=tol):
            return False
    return True


def describe(bed: NodeBed) -> list[str]:
    """One line per zone for the log: where its composition comes from, its thickness and its cohesive soil."""
    lines = []
    for zid, b in bed.zones.items():
        nodes = int((bed.zone == zid).sum())
        own = ", ".join(f"{k} {getattr(b, k):g}" for k in MUD_KEYS
                        if getattr(b, k) is not None)
        thickness = ("the thickness of the block" if b.thickness is None
                     else f"{b.thickness:g} m")
        lines.append(f"zone {zid} ({nodes} nodes, from {b.composition}): classes "
                     + "/".join(f"{v:.3g}" for v in b.fractions)
                     + f", {thickness}" + (f", {own}" if own else "")
                     + "".join(f"; {note}" for note in b.notes))
    if bed.sealed.any():
        lines.append(f"{int(bed.sealed.sum())} node(s) under sealed surfaces: no soil "
                     "that can erode")
    return lines
