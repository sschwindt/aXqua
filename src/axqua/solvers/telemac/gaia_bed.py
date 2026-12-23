"""The bed GAIA starts from, node by node: a previous sedimentological computation file.

GAIA of TELEMAC v9.1.1 takes the thickness and the composition of its bed layers from keywords, one value per layer for the whole model (``bed1_init_sediment.f``), and its only user routine for the bed (``USER_BED_INIT``) can set the thickness and the class shares per node but not the parameters of a cohesive soil, which GAIA sets from the keywords right after it. The one way TELEMAC itself offers to give every node its own bed is the file a run continues from: with ``PREVIOUS SEDIMENTOLOGICAL COMPUTATION FILE`` GAIA reads, for each node and bed layer, the thickness, the mass of each class, the dry density of the cohesive soil, its critical shear stress for erosion and its Partheniades constant (``gaia_init.F``, ``rescue_gaia.f``). This module writes that file from :class:`axqua.hydrology.bed.NodeBed`, so that the bed of each soil zone (:mod:`axqua.hydrology.bed`) is the one GAIA computes from.

The file holds what GAIA would build itself from the keywords, node by node. What a node has where its zone gives nothing is the block as GAIA reads it from the steering file aXqua writes (:func:`block`, from :func:`axqua.solvers.telemac.steering.gaia_cas_lines`): a keyword of ``morphodynamics.extra_keywords`` replaces the one written from the fields, and GAIA's default (``lecdon_gaia.f``, ``gaia.dico``) stands for one that is not written, such as 100 % of the first class without ``CLASSES INITIAL FRACTION``. A list shorter than the layers is completed as GAIA completes it. The masses follow GAIA's own rule (``bed1_init_sediment.f``), sand filling its pores up to the share of mud whose volume exceeds them, and with several classes the active layer is filled from the strata below as GAIA fills it at the start (``bed1_update_activelayer_hirano.f``, with ``ACTIVE LAYER THICKNESS``, 10,000 m by default, so the whole soil). With one class GAIA computes the masses itself from the thickness and the shares; with several it takes the masses, because from shares alone it would set mud and sand to one half each (``bed1_init_sediment.f`` sums the shares of each kind, which are 1 each). On the test catchment of aXqua (2026-12-04), a uniform soil written this way and the same soil given by the keywords gave the same results to the last digit, for a loam (a cohesive and a non-cohesive class, with erosion), a clay (one class) and a thin active layer above two strata; ``tests/test_gaia_bed.py`` pins the masses GAIA computed there.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from axqua.hydrology.bed import Block, NodeBed

log = logging.getLogger("axqua")

#: The file GAIA starts from, beside the geometry.
START_FILE = "gaia-start.slf"

#: GAIA's defaults (``lecdon_gaia.f`` and ``gaia.dico``): the porosity of each bed layer, the active layer thickness, the thickness of all strata together, and per stratum the dry density of the mud [kg/m3], its critical shear stress [N/m2] and the Partheniades constant [kg/m2/s]. The critical shear stress has defaults for two strata; a third one takes the last, as aXqua cannot know better.
DEFAULT_POROSITY = 0.4
DEFAULT_ACTIVE_LAYER = 10000.0
DEFAULT_THICKNESS = 100.0
DEFAULT_CONCENTRATION = tuple(50.0 * k for k in range(1, 11))
DEFAULT_EROSION_SHEAR = (0.5, 1.0)
DEFAULT_PARTHENIADES = 1.0e-3


def _values(text: str | None) -> list[str]:
    """The values of a keyword (``a;b;...``), quotes removed."""
    if not text:
        return []
    return [v.strip().strip("'\"").strip() for v in text.split(";") if v.strip()]


def _completed(given: list[float], count: int, default: list[float]) -> tuple[float, ...]:
    """*given* completed with its last value up to *count*, as GAIA completes a keyword given in part; *default* where nothing is given."""
    if not given:
        return tuple((list(default) + [default[-1]] * count)[:count])
    return tuple((given + [given[-1]] * count)[:count])


def _overlaid(given: list[float], count: int, default: tuple[float, ...]) -> tuple[float, ...]:
    """The defaults of the first *count* layers with *given* over the first ones, as GAIA reads ``LAYERS MUD CONCENTRATION`` and ``LAYERS CRITICAL EROSION SHEAR STRESS OF THE MUD``."""
    values = (list(default) + [default[-1]] * count)[:count]
    values[:len(given)] = given[:count]
    return tuple(values)


def block(cfg) -> Block:
    """The bed of the block as GAIA reads it from the steering file aXqua writes for *cfg*, ``extra_keywords`` and GAIA's defaults included."""
    from axqua.solvers.telemac import steering

    lines = steering.gaia_cas_lines(cfg)
    if lines is None:
        raise ValueError("the case transports no sediment")
    found = {name: value for name, _, _, value in steering.keyword_spans(lines)}

    def numbers(key):
        return [float(v) for v in _values(found.get(key))]

    kinds = tuple(v.upper() for v in _values(found.get("CLASSES TYPE OF SEDIMENT")))
    n = len(kinds)
    densities = _completed(numbers("CLASSES SEDIMENT DENSITY"), n, [2650.0])
    given = numbers("CLASSES INITIAL FRACTION")
    fractions = _completed(given, n, [1.0] + [0.0] * (n - 1)) if given else \
        tuple([1.0] + [0.0] * (n - 1))
    strata = int((numbers("NUMBER OF LAYERS FOR INITIAL STRATIFICATION") or [1])[0])
    layers = strata + 1 if n > 1 else strata
    thickness = _completed(numbers("LAYERS INITIAL THICKNESS"), strata,
                           [DEFAULT_THICKNESS / strata])
    return Block(
        kinds=kinds, densities=densities, fractions=fractions, thickness=thickness,
        mud_concentration=_overlaid(numbers("LAYERS MUD CONCENTRATION"), strata,
                                    DEFAULT_CONCENTRATION),
        mud_erosion_shear=_overlaid(
            numbers("LAYERS CRITICAL EROSION SHEAR STRESS OF THE MUD"), strata,
            DEFAULT_EROSION_SHEAR),
        partheniades=_completed(numbers("LAYERS PARTHENIADES CONSTANT"), strata,
                                [DEFAULT_PARTHENIADES]),
        porosity=_completed(numbers("LAYERS NON COHESIVE BED POROSITY"), layers,
                            [DEFAULT_POROSITY]),
        active_layer=(numbers("ACTIVE LAYER THICKNESS") or [DEFAULT_ACTIVE_LAYER])[0])


@dataclass
class Layers:
    """The bed of every node in GAIA's numerical layers: (layers, nodes) arrays, masses per class."""

    thickness: np.ndarray            # (L, N) m
    mass: np.ndarray                 # (C, L, N) kg/m2
    concentration: np.ndarray        # (L, N) kg/m3
    erosion_shear: np.ndarray        # (L, N) N/m2
    partheniades: np.ndarray         # (L, N) kg/m2/s
    porosity: tuple[float, ...]      # per layer
    active: bool                     # layer 1 is the active layer


def _or_block(values: np.ndarray, value: float) -> np.ndarray:
    """The values of the nodes, the block's *value* where a node has none of its own."""
    return np.where(np.isnan(values), value, values)


def _thickness_from_mass(mass: np.ndarray, kinds: list[str], density: np.ndarray,
                         conc: np.ndarray, porosity: float) -> np.ndarray:
    """GAIA's thickness of a layer from its masses (``bed1_update.f``)."""
    sand = [k for k, t in enumerate(kinds) if t == "NCO"]
    mud = [k for k, t in enumerate(kinds) if t == "CO"]
    m_sand = mass[sand].sum(axis=0) if sand else np.zeros(mass.shape[1])
    m_mud = mass[mud].sum(axis=0) if mud else np.zeros(mass.shape[1])
    total = m_sand + m_mud
    if not sand:
        return total / conc
    with np.errstate(invalid="ignore", divide="ignore"):
        r = np.where(total > 0, m_mud / total, 1.0)
        ratio = np.where(m_sand[None, :] > 0, mass[sand] / m_sand[None, :], 1.0 / len(sand))
    rho = (ratio * density[sand][:, None]).sum(axis=0)
    term = r / conc - porosity * (1.0 - r) / (rho * (1.0 - porosity)) if mud else 0.0
    return total * ((1.0 - r) / (rho * (1.0 - porosity)) + np.maximum(0.0, term))


def layers(b: Block, bed: NodeBed) -> Layers:
    """The numerical layers GAIA would build from the block *b* with the bed of every node."""
    kinds = list(b.kinds)
    density = np.asarray(b.densities, dtype=float)
    sand = [k for k, t in enumerate(kinds) if t == "NCO"]
    mud = [k for k, t in enumerate(kinds) if t == "CO"]
    nlay = b.strata + 1 if b.active else b.strata
    n = bed.npoin
    porosity = b.porosity

    f = np.asarray(bed.fractions, dtype=float)
    r = f[mud].sum(axis=0) if mud else np.zeros(n)
    ratio = np.zeros_like(f)
    with np.errstate(invalid="ignore", divide="ignore"):
        for group in (sand, mud):
            total = f[group].sum(axis=0)
            for k in group:
                ratio[k] = np.where(total > 0, f[k] / total, 1.0 / len(group))

    thick = np.zeros((nlay, n))
    mass = np.zeros((len(kinds), nlay, n))
    conc = np.zeros((nlay, n))
    shear = np.zeros((nlay, n))
    parth = np.zeros((nlay, n))
    for s in range(b.strata):
        lay = s + 1 if b.active else s              # numerical layer of stratum s
        c = _or_block(bed.mud_concentration, b.mud_concentration[s])
        conc[lay] = c
        shear[lay] = _or_block(bed.mud_erosion_shear, b.mud_erosion_shear[s])
        parth[lay] = _or_block(bed.partheniades, b.partheniades[s])
        e = _or_block(bed.thickness, b.thickness[s])
        thick[lay] = e
        n_l = porosity[lay]
        if not sand:
            total = e * c
        else:
            rho = (ratio[sand] * density[sand][:, None]).sum(axis=0)
            term = (r / c - n_l * (1.0 - r) / (rho * (1.0 - n_l))) if mud else 0.0
            total = e / ((1.0 - r) / (rho * (1.0 - n_l)) + np.maximum(0.0, term))
        for k in mud:
            mass[k, lay] = total * r * ratio[k]
        for k in sand:
            mass[k, lay] = total * (1.0 - r) * ratio[k]
    if b.active:
        # the active layer starts with the values of the first stratum
        conc[0], shear[0], parth[0] = conc[1], shear[1], parth[1]
        _fill_active_layer(b.active_layer, mass, thick, conc, porosity, mud)
        for lay in range(nlay):
            thick[lay] = _thickness_from_mass(mass[:, lay], kinds, density, conc[lay],
                                              porosity[lay])
    return Layers(thick, mass, conc, shear, parth, porosity, b.active)


def _fill_active_layer(thickness: float, mass, thick, conc, porosity, mud) -> None:
    """Move the soil of the strata into the empty active layer down to its *thickness*, as GAIA does at its start (``bed1_update_activelayer_hirano.f``): a whole layer while it fits, then the share that does; the dry density of the active layer is the mass-weighted one of the mud it receives."""
    need = np.full(thick.shape[1], float(thickness))
    mud_mass = np.zeros(thick.shape[1])
    mud_conc = conc[1].copy()
    for lay in range(1, thick.shape[0]):
        equivalent = thick[lay] * (1.0 - porosity[lay]) / (1.0 - porosity[0])
        with np.errstate(invalid="ignore", divide="ignore"):
            share = np.where(equivalent > 0, np.minimum(1.0, need / equivalent), 0.0)
        share = np.where(need > 0, share, 0.0)
        moved = mass[:, lay] * share[None, :]
        moved_mud = moved[mud].sum(axis=0) if mud else np.zeros_like(need)
        with np.errstate(invalid="ignore", divide="ignore"):
            mud_conc = np.where(mud_mass + moved_mud > 0,
                                (mud_conc * mud_mass + conc[lay] * moved_mud)
                                / (mud_mass + moved_mud), mud_conc)
        mud_mass = mud_mass + moved_mud
        mass[:, 0] += moved
        mass[:, lay] -= moved
        need = np.maximum(0.0, need - equivalent * share)
    conc[0] = mud_conc


def variable_names(nsand: int, nmud: int, nlay: int) -> dict[str, list[str]]:
    """GAIA's names of the bed variables (``nomvar_gaia.f``), 16 characters each: ``LAYER1  THICKNES``, ``LAY1 MAS SAND1``, ``LAY1 MASS MUD1``, ``LAY1 SAND RAT1``, ``LAY1 RAT MUD1``, ``LAYER1  CONC``, ``LAYER1  TOCEMU``, ``LAYER1  PARTHE``. Layer and class numbers are written in two characters, left-aligned, and trailing blanks dropped."""
    def lay(j):
        return f"{j:<2d}"

    return {
        "thickness": [f"LAYER{lay(j)} THICKNES" for j in range(1, nlay + 1)],
        "conc": [f"LAYER{lay(j)} CONC" for j in range(1, nlay + 1)],
        "toce": [f"LAYER{lay(j)} TOCEMU" for j in range(1, nlay + 1)],
        "parthe": [f"LAYER{lay(j)} PARTHE" for j in range(1, nlay + 1)],
        "sand_ratio": [f"LAY{lay(j)}SAND RAT{i}" for i in range(1, nsand + 1)
                       for j in range(1, nlay + 1)],
        "mud_ratio": [f"LAY{lay(j)}RAT MUD{i}" for i in range(1, nmud + 1)
                      for j in range(1, nlay + 1)],
        "sand_mass": [f"LAY{lay(j)}MAS SAND{i}" for i in range(1, nsand + 1)
                      for j in range(1, nlay + 1)],
        "mud_mass": [f"LAY{lay(j)}MASS MUD{i}" for i in range(1, nmud + 1)
                     for j in range(1, nlay + 1)],
    }


def start_variables(b: Block, bed: NodeBed, bottom: np.ndarray) -> list[tuple[str, str, np.ndarray]]:
    """The variables of the start file: ``BOTTOM`` (GAIA computes the rigid bed from it and the layers), and per layer the thickness, the masses (with several classes), the shares and, with a cohesive class, the dry density, and the critical shear stress and the Partheniades constant where a soil zone gives its own."""
    lay = layers(b, bed)
    kinds = list(b.kinds)
    sand = [k for k, t in enumerate(kinds) if t == "NCO"]
    mud = [k for k, t in enumerate(kinds) if t == "CO"]
    nlay = lay.thickness.shape[0]
    names = variable_names(len(sand), len(mud), nlay)
    out: list[tuple[str, str, np.ndarray]] = [("BOTTOM", "M", np.asarray(bottom, dtype=float))]
    out += [(name, "M", lay.thickness[j]) for j, name in enumerate(names["thickness"])]

    def ratios(group):
        total = lay.mass[group].sum(axis=0)
        with np.errstate(invalid="ignore", divide="ignore"):
            return [np.where(total > 0, lay.mass[k] / total, 1.0 / len(group)) for k in group]

    if sand:
        share = ratios(sand)
        out += [(names["sand_ratio"][i * nlay + j], "", share[i][j])
                for i in range(len(sand)) for j in range(nlay)]
    if mud:
        share = ratios(mud)
        out += [(names["mud_ratio"][i * nlay + j], "", share[i][j])
                for i in range(len(mud)) for j in range(nlay)]
    if len(kinds) > 1:
        out += [(names["sand_mass"][i * nlay + j], "KG/M2", lay.mass[k, j])
                for i, k in enumerate(sand) for j in range(nlay)]
        out += [(names["mud_mass"][i * nlay + j], "KG/M2", lay.mass[k, j])
                for i, k in enumerate(mud) for j in range(nlay)]
    if mud:
        out += [(names["conc"][j], "KG/L", lay.concentration[j]) for j in range(nlay)]
        # only where a zone gives its own: GAIA takes a variable the file lacks from its keyword (bed1_init_sediment.f), which a calibration can then vary
        if np.isfinite(bed.mud_erosion_shear).any():
            out += [(names["toce"][j], "N M-2", lay.erosion_shear[j]) for j in range(nlay)]
        if np.isfinite(bed.partheniades).any():
            out += [(names["parthe"][j], "KG M-2 S-1", lay.partheniades[j]) for j in range(nlay)]
    return out


def write_start_file(cfg, mesh, bed: NodeBed, b: Block) -> Path:
    """Write :data:`START_FILE` beside the geometry: the bed of every node for GAIA to start from, in double precision like the geometry."""
    from axqua.core import selafin

    path = cfg.model_path(START_FILE)
    variables = start_variables(b, bed, mesh.bottom)
    return selafin.write_geometry(path, x=mesh.x, y=mesh.y, ikle=mesh.triangles + 1,
                                  ipobo=mesh.ipobo, bottom=mesh.bottom, extra=variables[1:],
                                  title=f"{cfg.name} bed of GAIA by soil zone")
