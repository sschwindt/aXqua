"""Restoration measures: a changed riverbed as a case of its own, and what the change does for the fish.

A measure is a polygon in which the bed is raised or lowered (``Change (m)``) or brought to a level (``Level (m)``), for example a side channel, a gravel bank or a removed embankment. Around it the terrain runs out at a slope, so that no vertical step stays. The changed river is a **case of its own** (``axqua eco variant``) with the settings and the calibrated roughness of the original, because its flow is another one; it is built and simulated like every case, and ``axqua eco compare`` sets the two side by side.

Volumes of cut and fill, and the question whether placed gravel stays where it is, follow River Architect 2.10.0 (``volume_assessment.py``, ``lifespan.py``, BSD-3-Clause).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from axqua.core.errors import ConfigError

log = logging.getLogger("axqua")

CHANGE = ("change (m)", "change", "change_m")
LEVEL = ("level (m)", "level", "level_m")
GRAIN = ("grain size (mm)", "grain size", "grain_mm", "d50 (mm)", "d50")
SLOPE = ("slope 1:n", "slope (1:n)", "slope", "slope_1n")
NAME = ("name", "measure")
#: Where the layer gives no slope, the terrain beside a measure falls or rises by 1 m over this many meters.
DEFAULT_SLOPE = 3.0
#: Grains begin to move where the bed shear stress exceeds this multiple of their weight (Meyer-Peter and Müller 1948), as in River Architect.
CRITICAL_SHIELDS = 0.047
DENSITY_DIFFERENCE, GRAVITY = 1650.0, 9.81
#: Gravel counts as moving when it moves on this share of its area.
MOVING_SHARE = 0.10


@dataclass(frozen=True)
class Measure:
    """One polygon of the layer."""

    name: str
    shape: object
    change: float | None
    level: float | None
    slope: float
    grain: float | None


def _number(value) -> float | None:
    try:
        number = float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return None
    return number if np.isfinite(number) else None


def read_measures(path: Path, epsg: int) -> list[Measure]:
    """The polygons of the layer *path* in the reference system *epsg*."""
    import geopandas as gpd

    path = Path(path)
    if not path.is_file():
        raise ConfigError(f"there is no layer {path}", subject=str(path), remedy="Draw the measures as polygons with a column Change (m) or Level (m).")
    frame = gpd.read_file(path)
    if frame.crs is None:
        raise ConfigError(f"{path.name} has no coordinate reference system", subject=str(path), remedy="Set it in QGIS and save the layer again.")
    frame = frame.to_crs(int(epsg))
    found = {str(name).strip().lower(): name for name in frame.columns}

    def value(row, names):
        column = next((found[name] for name in names if name in found), None)
        return None if column is None else row[column]

    out = []
    for number, (_, row) in enumerate(frame.iterrows(), start=1):
        shape = row.geometry
        if shape is None or shape.is_empty:
            continue
        name = str(value(row, NAME) or "").strip() or f"measure {number}"
        if "Polygon" not in shape.geom_type:
            raise ConfigError(f"{name} in {path.name} is no polygon", subject=str(path))
        change, level = _number(value(row, CHANGE)), _number(value(row, LEVEL))
        if (change is None) == (level is None):
            raise ConfigError(f"{name} in {path.name} needs either a change or a level", subject=str(path), remedy="Fill in one of the columns Change (m), positive to raise the bed, and Level (m), the elevation of the new bed.")
        slope = _number(value(row, SLOPE))
        if slope is not None and slope < 0:
            raise ConfigError(f"the slope of {name} is negative", subject=str(path), remedy="Enter the n of 1:n, for example 3.")
        out.append(Measure(name, shape, change, level, DEFAULT_SLOPE if slope is None else slope, _number(value(row, GRAIN))))
    if not out:
        raise ConfigError(f"{path.name} contains no polygon", subject=str(path))
    return out


def apply_measures(dem: Path, measures: list[Measure], epsg: int, out: Path) -> list[dict]:
    """Write *dem* with the *measures* applied in their order as *out*. Returns the volumes of fill and excavation [m3] and the area [m2] of each."""
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_name(out.stem + ".part.tif")
    try:
        done = _change_terrain(dem, measures, epsg, part)
        part.replace(out)
    finally:
        part.unlink(missing_ok=True)                    # left only where a measure was refused
    return done


def _change_terrain(dem: Path, measures: list[Measure], epsg: int, part: Path) -> list[dict]:
    import rasterio
    import shapely
    from rasterio.features import rasterize
    from rasterio.warp import transform_geom
    from rasterio.windows import Window, from_bounds, intersection
    from scipy.ndimage import distance_transform_edt

    done = []
    with rasterio.open(dem) as source:                  # block by block: a terrain model can be larger than the memory
        if source.crs is None:
            raise ConfigError(f"{Path(dem).name} has no coordinate reference system", subject=str(dem))
        nodata = -9999.0 if source.nodata is None or not np.isfinite(source.nodata) else float(source.nodata)
        profile = {"driver": "GTiff", "width": source.width, "height": source.height, "count": 1, "dtype": "float32", "crs": source.crs, "transform": source.transform, "nodata": nodata, "tiled": True, "blockxsize": 512, "blockysize": 512, "compress": "deflate", "predictor": 3, "BIGTIFF": "IF_SAFER"}
        with rasterio.open(part, "w", **profile) as target:
            for _, block in target.block_windows(1):
                cells = source.read(1, window=block, masked=True).astype("float32").filled(np.nan)
                target.write(np.where(np.isfinite(cells), cells, nodata).astype("float32"), 1, window=block)
    whole = Window(0, 0, profile["width"], profile["height"])
    transform = profile["transform"]
    size = (abs(transform.a), abs(transform.e))

    def read(window) -> np.ndarray:
        with rasterio.open(part) as ground:
            return ground.read(1, window=window, masked=True).astype("float64").filled(np.nan)

    for measure in measures:
        shape = shapely.geometry.shape(transform_geom(f"EPSG:{int(epsg)}", profile["crs"], shapely.geometry.mapping(measure.shape)))
        # as far as the slope can reach: the height of the change times n; for a level until it meets the terrain, which can rise beside the measure
        left, bottom, right, top = shape.bounds
        reach = abs(measure.change) * measure.slope if measure.change is not None else 0.0
        while True:
            window = from_bounds(left - reach - size[0], bottom - reach - size[1], right + reach + size[0], top + reach + size[1], transform).round_offsets().round_lengths(op="ceil")
            try:
                window = intersection(window, whole)
            except rasterio.errors.WindowError:
                raise ConfigError(f"{measure.name} lies outside of the terrain model", subject=str(dem)) from None
            old = read(window)
            inside = rasterize([shape], out_shape=old.shape, transform=rasterio.windows.transform(window, transform), dtype="uint8").astype(bool)
            if not (inside & np.isfinite(old)).any():
                raise ConfigError(f"{measure.name} covers no cell of the terrain model", subject=str(dem), remedy="Draw it larger than a cell, inside of the terrain model.")
            distance = distance_transform_edt(~inside, sampling=size[::-1]) if measure.slope > 0 else np.where(inside, 0.0, np.inf)
            run_out = distance / measure.slope if measure.slope > 0 else distance
            if measure.level is None:
                new = old + np.sign(measure.change) * np.maximum(abs(measure.change) - run_out, 0.0)
                break
            new = np.clip(old, measure.level - run_out, measure.level + run_out)
            changed = np.abs(np.nan_to_num(new - old)) > 1e-6
            open_sides = ((window.row_off > 0, changed[0]), (window.row_off + window.height < whole.height, changed[-1]), (window.col_off > 0, changed[:, 0]), (window.col_off + window.width < whole.width, changed[:, -1]))
            if not any(more and side.any() for more, side in open_sides):
                break
            reach = 2.0 * reach + 10.0 * max(size)
        difference = np.nan_to_num(new - old) * size[0] * size[1]
        with rasterio.open(part, "r+") as ground:
            ground.write(np.where(np.isfinite(new), new, nodata).astype("float32"), 1, window=window)
        done.append({"name": measure.name, "area": float(inside.sum() * size[0] * size[1]), "fill": float(difference[difference > 0].sum()), "excavation": float(-difference[difference < 0].sum()), "grain": measure.grain})
    return done


def _calibrated_roughness(cfg, out: Path) -> tuple[Path | None, list[str]]:
    """The roughness table of the case with the calibrated values of its zones; None where nothing was calibrated. With a line per value, and one on what cannot be taken over."""
    import pandas as pd

    from axqua.solvers.telemac.discharge_series import _parameters

    values = _parameters(cfg)
    zones = {int(m[1]): v for name, v in values.items() if (m := re.fullmatch(r"zone(\d+)", name, flags=re.IGNORECASE))}
    other = [name for name in values if not re.fullmatch(r"zone\d+", name, flags=re.IGNORECASE)]
    said = [f"The calibrated value of {', '.join(other)} is not part of the variant; enter it in its settings if it matters."] if other else []
    if not zones or cfg.geodata.roughness_table is None:
        return None, said
    from axqua.core.geodata import read_roughness_zones

    table = read_roughness_zones(cfg.geodata.roughness_table)
    rows = [{"zone_id": zone, "ks": zones.get(zone, entry.ks)} for zone, entry in table.items()]
    out.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(out, index=False)
    return out, [f"Calibrated roughness of zone {zone}: {value:.3g}" for zone, value in sorted(zones.items())] + said


def new_variant(case: Path, name: str, layer: Path) -> dict:
    """Write the case of the river with the measures of *layer* beside the case file *case*."""
    import geopandas as gpd

    from axqua.casecli import _write
    from axqua.config import load_config
    from axqua.core.casecheck import read_raw
    from axqua.hydrology.storms import OUTPUT_FOLDERS, _slug

    case = Path(case).expanduser().resolve()
    tag = _slug(name)
    if not tag:
        raise ConfigError("the variant needs a name", subject="name", remedy="Name it after the measure, for example side-channel.")
    cfg = load_config(case)
    if getattr(cfg, "hydrology_mode", False):
        raise ConfigError("a catchment has no restoration variant", subject="hydrology.enabled", remedy="Use the model of a river.")
    if cfg.geodata.dem_initial is None:
        raise ConfigError("the case has no terrain model of its own that could be changed", subject="geodata.dem_initial", remedy="Change the drawing of the structure instead, and import it into a new case.")
    target = case.with_name(f"{case.name.split('.')[0]}-{tag}.axq-case")
    if target.exists():
        raise ConfigError(f"{target.name} exists already", subject=str(target), remedy="Open it, or choose another name for the variant.")
    measures = read_measures(layer, cfg.crs_epsg)
    folder = case.parent / "user-sources" / "restoration" / tag
    dem = folder / f"{Path(cfg.geodata.dem_initial).stem}-{tag}.tif"
    volumes = apply_measures(Path(cfg.geodata.dem_initial), measures, cfg.crs_epsg, dem)
    kept = folder / "measures.gpkg"
    kept.unlink(missing_ok=True)
    gpd.GeoDataFrame([{"Name": m.name, "Change (m)": m.change, "Level (m)": m.level, "Slope 1:n": m.slope, "Grain size (mm)": m.grain, "geometry": m.shape} for m in measures], crs=int(cfg.crs_epsg)).to_file(kept, layer="measures", driver="GPKG")

    settings: dict[str, Path | str] = {"geodata.dem_initial": dem, "ecohydraulics.variant_of": case.name}
    grains = [m for m in measures if m.grain]
    if grains:                                          # the new gravel is part of the habitat; the polygon read last counts
        frames = [{"Grain size (mm)": m.grain, "geometry": m.shape} for m in grains]
        zones = folder / "grain-zones.gpkg"
        zones.unlink(missing_ok=True)
        if cfg.ecohydraulics.grain_zones is not None:
            from axqua.ecohydraulics.evaluation import GRAIN_COLUMNS, _column, _layer

            before = _layer(cfg, cfg.ecohydraulics.grain_zones)
            column = _column(before, GRAIN_COLUMNS, cfg.ecohydraulics.grain_zones)
            frames = [{"Grain size (mm)": float(v), "geometry": g} for v, g in zip(before[column], before.geometry)] + frames
        gpd.GeoDataFrame(frames, crs=int(cfg.crs_epsg)).to_file(zones, layer="grain_zones", driver="GPKG")
        settings["ecohydraulics.grain_zones"] = zones
    table, said = _calibrated_roughness(cfg, folder / "roughness-table.csv")
    if table is not None:
        settings["geodata.roughness_table"] = table

    data = read_raw(case)
    project = data.setdefault("project", {})
    project["name"] = f"{cfg.name}, {name.strip()}"
    project["sim_dir"] = f"{project.get('sim_dir') or 'axqua-case'}-{tag}"
    for key in OUTPUT_FOLDERS:
        project.pop(key, None)
    for block in ("ground_truth", "calibration", "dem_of_difference"):      # measured in the river as it is
        data.pop(block, None)
    for key, value in settings.items():
        block, entry = key.split(".", 1)
        section = data.get(block) or {}
        section[entry] = value.relative_to(case.parent).as_posix() if isinstance(value, Path) else value
        data[block] = section
    _write(target, data)
    return {"case": str(target), "terrain": str(dem), "measures": volumes, "fill": sum(v["fill"] for v in volumes), "excavation": sum(v["excavation"] for v in volumes), "values": said}


def stable_grain(shear: np.ndarray) -> np.ndarray:
    """The largest grain [mm] that a bed shear stress [N/m2] sets in motion."""
    return 1000.0 * np.asarray(shear, dtype=float) / (CRITICAL_SHIELDS * DENSITY_DIFFERENCE * GRAVITY)


def _moving_gravel(cfg, flows, layer: Path) -> list[dict]:
    """For every measure with a grain size: from which simulated discharge on its gravel moves."""
    import shapely

    from axqua.ecohydraulics.evaluation import roughness
    from axqua.survey.sediment import bed_shear_stress, node_areas

    out = []
    first = next(iter(flows.values()))
    ks, area = roughness(cfg, first), node_areas(first)
    for measure in read_measures(layer, cfg.crs_epsg):
        if not measure.grain:
            continue
        inside = np.asarray(shapely.contains_xy(measure.shape, first.x, first.y))
        moving = None
        for q, flow in flows.items():
            wet = inside & flow.wet
            moved = wet & (stable_grain(bed_shear_stress(flow, ks)) > measure.grain)
            if inside.any() and area[moved].sum() > MOVING_SHARE * area[inside].sum():
                moving = q
                break
        out.append({"name": measure.name, "grain": measure.grain, "nodes": int(inside.sum()), "moves_from": moving, "highest": max(flows)})
    return out


def compare(cfg) -> dict:
    """The variant *cfg* against the river before (``ecohydraulics.variant_of``): the habitat and the pools at the discharges that both were simulated for."""
    from axqua.config import load_config
    from axqua.ecohydraulics import evaluation, figures, habitat, stranding

    eco = cfg.ecohydraulics
    if not eco.variant_of:
        raise ConfigError("the case is not the variant of another one", subject="ecohydraulics.variant_of", remedy="Open the case that axqua eco variant wrote.")
    original = Path(cfg.config_dir) / eco.variant_of
    if not original.is_file():
        raise ConfigError(f"the case before the measures, {eco.variant_of}, is not beside this one", subject="ecohydraulics.variant_of")
    before = load_config(original)
    # both rivers are judged by the same fish, limits and area
    for name in ("species", "fish_table", "combine", "threshold", "area", "stranding_depth", "fish", "fish_length", "fish_share", "passage_depth", "fish_region", "route_lines"):
        setattr(before.ecohydraulics, name, getattr(eco, name))
    flows = {"before": evaluation.series(before), "after": evaluation.series(cfg)}
    shared = [q for q in flows["after"] if any(abs(q - p) <= 0.001 * q for p in flows["before"])]
    if not shared:
        raise ConfigError("the two cases have no simulated discharge in common", subject="ecohydraulics.discharges", remedy="Run the series of discharges in both cases with the same discharges.")
    curves = {"before": evaluation.habitat_curves(before, flows["before"]), "after": evaluation.habitat_curves(cfg, flows["after"])}
    rows, stages = [], []
    for old, new in zip(curves["before"], curves["after"]):
        areas = {"before": old.at(np.array(shared)), "after": new.at(np.array(shared))}
        rows += [{"life stage": old.stage.key, "discharge [m3/s]": q, "suitable before [m2]": float(a), "suitable after [m2]": float(b), "change [m2]": float(b - a), "change [%]": -habitat.loss_of(float(a), float(b))} for q, a, b in zip(shared, areas["before"], areas["after"])]
        stages.append({"stage": old.stage.key, "before": list(map(float, areas["before"])), "after": list(map(float, areas["after"]))})
    pools = {}
    if len(shared) > 1:
        for name, there in flows.items():
            found = stranding.traps({q: next(f for p, f in there.items() if abs(p - q) <= 0.001 * q) for q in shared}, eco.stranding_depth, evaluation.inside_area(cfg, next(iter(there.values()))))
            pools[name] = {"discharges": list(map(float, found.discharge)), "cut_off": list(map(float, found.cut_off)), "largest": float(found.cut_off.max())}
    out = evaluation.folder(cfg)
    layer = Path(cfg.config_dir) / "user-sources" / "restoration" / Path(cfg.geodata.dem_initial).parent.name / "measures.gpkg"
    gravel = _moving_gravel(cfg, flows["after"], layer) if layer.is_file() else []
    notes = [f"{name} the measures: {note}" for name, there in (("Before", before), ("After", cfg)) for note in evaluation.left_out(there)]
    if gravel and before.ecohydraulics.grain_zones is None and any(c.stage.grain is not None for c in curves["after"]):
        notes.append("The original case has no grain sizes of the bed, so its spawning grounds are judged by depth and velocity alone, and the gain of the new gravel is not visible. Draw the grain sizes in the original case and write the variant again.")
    for g in gravel:
        if not g["nodes"]:
            notes.append(f"{g['name']}: no node of the mesh lies in it. Refine the mesh there, or its effect is not simulated.")
        elif g["moves_from"] is None:
            notes.append(f"{g['name']}: gravel of {g['grain']:g} mm stays in place up to {g['highest']:g} m3/s, the highest simulated discharge.")
        else:
            notes.append(f"{g['name']}: gravel of {g['grain']:g} mm begins to move at {g['moves_from']:g} m3/s.")
    files = [evaluation._table(out / "restoration.csv", rows), figures.comparison_figure(stages, shared, out / "restoration.png")]
    data = {"before": before.name, "after": cfg.name, "discharges": shared, "rows": rows, "pools": pools, "gravel": gravel, "notes": notes, "files": [str(f) for f in files]}
    evaluation._summary(out / "restoration.json", data)
    return data


__all__ = ["Measure", "apply_measures", "compare", "new_variant", "read_measures", "stable_grain"]
