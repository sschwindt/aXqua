"""The calibrated catchment under another storm: the validation of workflow IV.

A calibration fits a model to one storm. Whether its values hold is shown by a storm it has not seen (the user's rule of 2026-10-08: validation needs a second dataset from another situation, never a share of the first). Another storm over the same catchment is a **case of its own**: the same terrain, mesh settings, outlets and zones, the calibrated soil and roughness, and the rain, the initial water content and the measured runoff of that storm. :func:`new_storm` writes this case file from the calibrated one, so every tab and command works for it as for any case, and its hydrology run is compared with its measurements (:mod:`axqua.hydrology.comparison`).

The calibrated values go into tables beside the originals (:func:`calibrated_settings`): the soil table with the calibrated Ks, the roughness table with the calibrated Manning's n, and the critical shear stress of the calibration of the sediment as a setting. The initial water content is a state of the soil before the storm and no property of it, so the new case leaves it open.
"""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path

import numpy as np

log = logging.getLogger("axqua.hydrology.storms")

#: What the calibrated factors refer to, in the calibration folder: the Ks of every soil zone in the built model, one entry per calibration that was started. The soil table may hold the calibrated values since then.
BASE = "calibration-base.json"
SOIL_TABLE, ROUGHNESS_TABLE = "soil-calibrated.csv", "roughness-calibrated.csv"
#: The settings of a case that belong to its storm and are left out of the case of another one.
OF_THE_STORM = ("rainfall", "rainfall_start", "weather", "initial_water_content", "runoff_records")
#: The output folders that a case file may name itself. The case of another storm has its own, or it would write over the results of the calibrated one.
OUTPUT_FOLDERS = ("preprocessing_dir", "model_dir", "postprocessing_dir", "calibration_dir", "openfoam_dir")
#: Keywords of GAIA with a setting of their own.
GAIA_SETTINGS = {"LAYERS CRITICAL EROSION SHEAR STRESS OF THE MUD 1": "mud_erosion_shear",
                 "LAYERS PARTHENIADES CONSTANT 1": "partheniades", "LAYERS MUD CONCENTRATION 1": "mud_concentration"}


def _built_ks(cfg) -> dict[int, float]:
    """The Ks [mm/h] of every soil zone in the geometry of the built case, which the factors of a calibration multiply; empty without one."""
    from axqua.core import selafin

    path = Path(cfg.model_path(cfg.geometry_slf))
    if not path.is_file():
        return {}
    values = {name.strip().upper(): np.asarray(v, dtype=float) for name, v in selafin.read_slf(path, frame=0)["values"].items()}
    if "KS" not in values or "SOIL ZONE" not in values:
        return {}
    ids = np.rint(values["SOIL ZONE"]).astype(int)
    # a sealed surface inside a zone has Ks 0
    return {int(i): float(values["KS"][ids == i].max()) for i in np.unique(ids)}


def record_base(cfg, folder: Path) -> Path:
    """Add the Ks of the built case to :data:`BASE` when a calibration starts. The entries before it stay, because the newest result is that of an earlier calibration until this one has a result."""
    from axqua.hydrology import soil

    zones = {} if cfg.hydrology.infiltration == "none" else soil.case_zones(cfg)
    built = _built_ks(cfg)
    path = Path(folder) / BASE
    path.write_text(json.dumps([*_bases(path), {"started": time.time(), "ks_mm_h": {str(k): built.get(k, z.ks_mm_h) for k, z in zones.items()}}], indent=2) + "\n")
    return path


def _bases(path: Path) -> list[dict]:
    try:
        found = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return []
    return found if isinstance(found, list) else []


def base_of(cfg) -> dict[str, float]:
    """The Ks that the factors of the newest calibration refer to: that of the last calibration started before its result was written. Empty where nothing was recorded."""
    from axqua.validation import calibrated_parameters

    entries = _bases(Path(cfg.calibration_dir) / BASE)
    if not entries:
        return {}
    written = Path(calibrated_parameters(cfg, roots=(Path(cfg.calibration_dir),)).source).stat().st_mtime
    return ([e for e in entries if e["started"] <= written] or entries[:1])[-1]["ks_mm_h"]


def calibrated_values(cfg) -> dict[str, float]:
    """The calibrated values of the case, those of the runoff and, where it was calibrated, of the sediment, by the names of their parameters."""
    from axqua.core.errors import ConfigError
    from axqua.hydrology.calibration import SEDIMENT_FOLDER
    from axqua.validation import calibrated_parameters

    root = Path(cfg.calibration_dir)
    values, missing = {}, None
    for folder in (root, root / SEDIMENT_FOLDER):
        try:
            values.update(calibrated_parameters(cfg, roots=(folder,)).as_dict())
        except ConfigError as exc:
            missing = missing or exc
    if not values:
        raise missing
    return values


def calibrated_settings(cfg, out: Path) -> tuple[dict, list[str]]:
    """Write the calibrated tables of the case into *out*. Returns the settings that use them (``{"hydrology.soil_table": path, ...}``) and a line per value."""
    import pandas as pd

    from axqua.hydrology import soil
    from axqua.solvers.telemac.greenampt import INITIAL_WATER, KS_FACTOR

    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    values = calibrated_values(cfg)
    settings: dict = {}
    said: list[str] = []
    factors = {int(m[1]): v for name, v in values.items() if (m := re.fullmatch(rf"f\.{KS_FACTOR}(\d+)", name))}
    thetas = {int(m[1]): v for name, v in values.items() if (m := re.fullmatch(rf"f\.{INITIAL_WATER}(\d+)", name))}
    if factors or thetas:
        zones = soil.case_zones(cfg)
        before = base_of(cfg)
        for ident, zone in zones.items():
            if ident in factors:
                ks = float(before.get(str(ident), zone.ks_mm_h))
                zone.ks_mm_h = ks * 10.0 ** factors[ident]
                said.append(f"soil zone {ident}: Ks {zone.ks_mm_h:.3g} mm/h (was {ks:.3g})")
            if ident in thetas:
                zone.theta_i = thetas[ident]
                said.append(f"soil zone {ident}: initial water content {zone.theta_i:.3g} before the storm of the calibration")
            zone.calibration = {}
        settings["hydrology.soil_table"] = soil.write_soil_table(out / SOIL_TABLE, zones)
    rough = {int(m[1]): v for name, v in values.items() if (m := re.fullmatch(r"zone(\d+)", name, re.IGNORECASE))}
    if rough and cfg.geodata.roughness_table is not None:
        table = pd.read_csv(cfg.geodata.roughness_table, skipinitialspace=True)
        names = {str(c).strip().lower(): c for c in table.columns}
        key = next((names[n] for n in ("zone_id", "zoneid", "id") if n in names), table.columns[0])
        column = next((names[n] for n in ("ks", "roughness", "value") if n in names), None)
        if column is None:
            column = "ks"
            table[column] = np.nan
        ids = pd.to_numeric(table[key], errors="coerce")
        table[column] = pd.to_numeric(table[column], errors="coerce")
        for ident, value in rough.items():
            table.loc[ids == ident, column] = float(f"{value:.4g}")
            said.append(f"roughness zone {ident}: {value:.3g}")
        path = out / ROUGHNESS_TABLE
        table.to_csv(path, index=False)
        settings["geodata.roughness_table"] = path
    for name, value in values.items():
        if name.lower().startswith("gaia"):
            keyword = name[4:].strip().upper()
            if keyword in GAIA_SETTINGS:
                settings[f"morphodynamics.{GAIA_SETTINGS[keyword]}"] = float(f"{value:.4g}")
                said.append(f"{GAIA_SETTINGS[keyword]}: {value:.3g}")
            else:
                said.append(f"{keyword.lower()}: {value:.4g}, to be entered by hand")
    return settings, said


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")


def new_storm(case: Path, name: str) -> dict:
    """Write the case file of another storm beside the calibrated case *case*: ``{"case", "settings", "values", "to_enter"}``."""
    import pandas as pd

    from axqua.casecli import _write
    from axqua.config import load_config
    from axqua.core.casecheck import read_raw
    from axqua.core.errors import ConfigError
    from axqua.hydrology import soil

    case = Path(case).expanduser().resolve()
    tag = _slug(name)
    if not tag:
        raise ConfigError("the storm needs a name", subject="name", remedy="Name it by its date, for example 2024-06-02.")
    cfg = load_config(case)
    if not cfg.hydrology_mode:
        raise ConfigError(f"{case.name} is no case in hydrology mode", subject="hydrology.enabled",
                          remedy="In a river, another discharge is entered in the box Validation with data of another flow situation.")
    target = case.with_name(f"{case.name.split('.')[0]}-{tag}.axq-case")
    if target.exists():
        raise ConfigError(f"{target.name} exists already", subject=str(target), remedy="Open it, or choose another name for the storm.")
    folder = Path(cfg.config_dir or case.parent) / "user-sources" / "hydrology"
    settings, said = calibrated_settings(cfg, folder / f"calibrated-{tag}")
    if "hydrology.soil_table" not in settings and cfg.hydrology.soil_table is not None:      # a calibration of the roughness alone
        settings["hydrology.soil_table"] = soil.write_soil_table(folder / f"calibrated-{tag}" / SOIL_TABLE, soil.case_zones(cfg))
    if "hydrology.soil_table" in settings:                # the water content is that of the other storm, and a value in the table would outrank it
        path = settings["hydrology.soil_table"]
        pd.read_csv(path).drop(columns=["theta_i", "theta_i_min", "theta_i_max"], errors="ignore").to_csv(path, index=False)
    data = read_raw(case)
    project = data.setdefault("project", {})
    project["name"] = f"{cfg.name}, {name.strip()}"
    project["sim_dir"] = f"{project.get('sim_dir') or 'axqua-case'}-{tag}"
    for key in OUTPUT_FOLDERS:
        project.pop(key, None)
    hydrology = data.setdefault("hydrology", {})
    for key in OF_THE_STORM:
        hydrology.pop(key, None)
    hydrology["calibrated_with"] = case.name
    for key, value in settings.items():
        block, entry = key.split(".", 1)
        section = data.setdefault(block, {}) or {}
        section[entry] = Path(value).relative_to(case.parent).as_posix() if isinstance(value, Path) and Path(value).is_relative_to(case.parent) else (str(value) if isinstance(value, Path) else value)
        data[block] = section
    if "hydrology.soil_table" in settings:
        data["hydrology"].pop("soil_texture", None)
    _write(target, data)
    needs = ["rain series", "initial water content", "measured runoff"]
    if hydrology.get("wind") or hydrology.get("evaporation") not in (None, "none"):
        needs.insert(1, "weather series")
    return {"case": str(target), "values": said, "to_enter": needs,
            "settings": {key: str(value) for key, value in settings.items()}}
