"""The bed GAIA starts from, node by node: a previous sedimentological computation file.

GAIA of TELEMAC v9.1.1 takes the thickness and the composition of its bed layers from keywords, one value per layer for the whole model (``bed1_init_sediment.f``), and its only user routine for the bed (``USER_BED_INIT``) can set the thickness and the class shares per node but not the parameters of a cohesive soil, which GAIA sets from the keywords right after it. The one way TELEMAC itself offers to give every node its own bed is the file a run continues from: with ``PREVIOUS SEDIMENTOLOGICAL COMPUTATION FILE`` GAIA reads, for each node and bed layer, the thickness, the mass of each class, the dry density of the cohesive soil, its critical shear stress for erosion and its Partheniades constant (``gaia_init.F``, ``rescue_gaia.f``). This module writes that file from :class:`axqua.hydrology.bed.NodeBed`, so that the bed of each soil zone (:mod:`axqua.hydrology.bed`) is the one GAIA computes from.

The file holds what GAIA would build itself from the keywords, node by node: the masses follow GAIA's own rule (``bed1_init_sediment.f``), sand filling its pores up to the share of mud whose volume exceeds them, and with several classes the active layer is filled from the strata below as GAIA fills it at the start (``bed1_update_activelayer_hirano.f``, with ``ACTIVE LAYER THICKNESS``, 10,000 m by default, so the whole soil). With one class GAIA computes the masses itself from the thickness and the shares; with several it takes the masses, because from shares alone it would set mud and sand to one half each (``bed1_init_sediment.f`` sums the shares of each kind, which are 1 each). On the test catchment of aXqua (2026-12-04), a uniform soil written this way and the same soil given by the keywords gave the same results to the last digit, for a loam (a cohesive and a non-cohesive class, with erosion), a clay (one class) and a thin active layer above two strata; ``tests/test_gaia_bed.py`` pins the masses GAIA computed there.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np

log = logging.getLogger("axqua")

#: The file GAIA starts from, beside the geometry.
START_FILE = "gaia-start.slf"

#: GAIA's defaults (``lecdon_gaia.f`` and ``gaia.dico``): the porosity of each bed layer, the active layer thickness, and per stratum the dry density of the mud [kg/m3], its critical shear stress [N/m2] and the Partheniades constant [kg/m2/s].
DEFAULT_POROSITY = 0.4
DEFAULT_ACTIVE_LAYER = 10000.0
DEFAULT_CONCENTRATION = tuple(50.0 * k for k in range(1, 11))
DEFAULT_EROSION_SHEAR = (0.5, 1.0)
DEFAULT_PARTHENIADES = 1.0e-3


def _per_layer(m, keyword: str, count: int, default: float) -> list[float]:
    """A per-layer GAIA keyword of ``extra_keywords`` (``a;b;...``), completed with its last value as GAIA completes it; *default* where the case does not set it."""
    value = next((v for k, v in m.extra_keywords.items()
                  if str(k).strip().upper() == keyword), None)
    if value is None:
        return [default] * count
    items = value if isinstance(value, (list, tuple)) else str(value).split(";")
    numbers = [float(str(v).strip()) for v in items if str(v).strip()]
    numbers = numbers or [default]
    return (numbers + [numbers[-1]] * count)[:count]


def active_layer_thickness(m) -> float:
    """``ACTIVE LAYER THICKNESS`` of the case, GAIA's 10,000 m by default."""
    if m.active_layer_thickness is not None:
        return float(m.active_layer_thickness)
    return _per_layer(m, "ACTIVE LAYER THICKNESS", 1, DEFAULT_ACTIVE_LAYER)[0]


@dataclass
class Layers:
    """The bed of every node in GAIA's numerical layers: (layers, nodes) arrays, masses per class."""

    thickness: np.ndarray            # (L, N) m
    mass: np.ndarray                 # (C, L, N) kg/m2
    concentration: np.ndarray        # (L, N) kg/m3
    erosion_shear: np.ndarray        # (L, N) N/m2
    partheniades: np.ndarray         # (L, N) kg/m2/s
    porosity: list[float]            # per layer
    active: bool                     # layer 1 is the active layer


def _mud_value(values: np.ndarray, default: float) -> np.ndarray:
    return np.where(np.isnan(values), default, values)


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


def layers(m, bed) -> Layers:
    """The numerical layers GAIA would build from the block *m* with the bed of every node (:class:`axqua.hydrology.bed.NodeBed`)."""
    classes = m.classes
    kinds = [m.class_type(c) for c in classes]
    density = np.array([float(c.get("density", 2650)) for c in classes])
    sand = [k for k, t in enumerate(kinds) if t == "NCO"]
    mud = [k for k, t in enumerate(kinds) if t == "CO"]
    strata = max(1, int(m.bed_layers))
    active = len(classes) > 1
    nlay = strata + 1 if active else strata
    n = bed.npoin
    porosity = _per_layer(m, "LAYERS NON COHESIVE BED POROSITY", nlay, DEFAULT_POROSITY)

    f = np.asarray(bed.fractions, dtype=float)
    r = f[mud].sum(axis=0) if mud else np.zeros(n)
    with np.errstate(invalid="ignore", divide="ignore"):
        sand_total = f[sand].sum(axis=0) if sand else np.zeros(n)
        mud_total = r
        ratio = np.zeros_like(f)
        for group, total in ((sand, sand_total), (mud, mud_total)):
            for k in group:
                ratio[k] = np.where(total > 0, f[k] / total, 1.0 / len(group))

    thick = np.zeros((nlay, n))
    mass = np.zeros((len(classes), nlay, n))
    conc = np.zeros((nlay, n))
    shear = np.zeros((nlay, n))
    parth = np.zeros((nlay, n))
    for s in range(1, strata + 1):
        lay = s if active else s - 1        # 0-based numerical layer of stratum s
        c = _mud_value(bed.mud_concentration,
                       DEFAULT_CONCENTRATION[min(s, len(DEFAULT_CONCENTRATION)) - 1])
        conc[lay] = c
        shear[lay] = _mud_value(bed.mud_erosion_shear,
                                DEFAULT_EROSION_SHEAR[min(s, len(DEFAULT_EROSION_SHEAR)) - 1])
        parth[lay] = _mud_value(bed.partheniades, DEFAULT_PARTHENIADES)
        e = np.asarray(bed.thickness, dtype=float)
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
    if active:
        # the active layer starts with the values of the first stratum
        conc[0], shear[0], parth[0] = conc[1], shear[1], parth[1]
        _fill_active_layer(m, mass, thick, conc, porosity, mud)
        for lay in range(nlay):
            thick[lay] = _thickness_from_mass(mass[:, lay], kinds, density, conc[lay],
                                              porosity[lay])
    return Layers(thick, mass, conc, shear, parth, porosity, active)


def _fill_active_layer(m, mass, thick, conc, porosity, mud) -> None:
    """Move the soil of the strata into the empty active layer down to its thickness, as GAIA does at its start (``bed1_update_activelayer_hirano.f``): a whole layer while it fits, then the share that does; the dry density of the active layer is the mass-weighted one of the mud it receives."""
    need = np.full(thick.shape[1], active_layer_thickness(m))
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


def start_variables(m, bed, bottom: np.ndarray) -> list[tuple[str, str, np.ndarray]]:
    """The variables of the start file: ``BOTTOM`` (GAIA computes the rigid bed from it and the layers), and per layer the thickness, the masses (with several classes), the shares and, with a cohesive class, the dry density, the critical shear stress and the Partheniades constant."""
    lay = layers(m, bed)
    classes = m.classes
    kinds = [m.class_type(c) for c in classes]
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
    if len(classes) > 1:
        out += [(names["sand_mass"][i * nlay + j], "KG/M2", lay.mass[k, j])
                for i, k in enumerate(sand) for j in range(nlay)]
        out += [(names["mud_mass"][i * nlay + j], "KG/M2", lay.mass[k, j])
                for i, k in enumerate(mud) for j in range(nlay)]
    if mud:
        out += [(names["conc"][j], "KG/L", lay.concentration[j]) for j in range(nlay)]
        out += [(names["toce"][j], "N M-2", lay.erosion_shear[j]) for j in range(nlay)]
        out += [(names["parthe"][j], "KG M-2 S-1", lay.partheniades[j]) for j in range(nlay)]
    return out


def write_start_file(cfg, mesh, bed) -> Path:
    """Write :data:`START_FILE` beside the geometry: the bed of every node for GAIA to start from, in double precision like the geometry."""
    from axqua.core import selafin

    path = cfg.model_path(START_FILE)
    variables = start_variables(cfg.morphodynamics, bed, mesh.bottom)
    return selafin.write_geometry(path, x=mesh.x, y=mesh.y, ikle=mesh.triangles + 1,
                                  ipobo=mesh.ipobo, bottom=mesh.bottom, extra=variables[1:],
                                  title=f"{cfg.name} bed of GAIA by soil zone")
