"""A survey plan from the case file to the folder a surveyor opens.

:func:`make_plan` reads the flow field of the steady run, the calibration parameters of the case and the points of the layer ``access_points``, plans every kind of survey the settings name, and writes the folder ``survey-plan`` of the calibration phase:

* ``survey-plan.gpkg`` with the layers QGIS shows (:data:`axqua.survey.output.LAYERS`),
* ``survey-map-<kind>.png`` and ``.pdf``, one map on an A4 sheet per kind of survey,
* ``survey-factsheet-<kind>.odt``, one page per kind of survey,
* ``survey-plan.json`` with every number of the plan, and ``survey-settings.json`` with the assumptions it rests on.

A kind of survey that cannot be planned (a kayak survey without a leave point, for example) does not stop the others: it is reported in ``skipped`` with its reason. Only when nothing can be planned does :func:`make_plan` raise.

The folder is nothing Clean Up offers: it holds no run, no listing and no result file.
"""

from __future__ import annotations

import datetime
import json
import logging
import os
import shutil
import tempfile
import time
from pathlib import Path

import numpy as np

from axqua.survey import conditions as conditions_module
from axqua.survey.field import FlowField, SurveyError, load_field, result_path
from axqua.survey.output import ACCESS_LAYER, CROSSING_LAYER, GPKG_NAME, LAYERS, ROLES, WALKABLE_LAYER, draw_map, ensure_user_layers, read_access, read_crossings, read_walkable, write_layers
from axqua.survey.placement import case_needs
from axqua.survey.pxv import write_projects
from axqua.survey.schedule import day_window, fmt_clock
from axqua.survey.settings import KIND_TITLES, KINDS, RULES, ParameterNeed, SurveySettings, plan_title
from axqua.survey.surface import MIN_PROFILES

log = logging.getLogger("axqua")

FOLDER = "survey-plan"
PLAN_JSON = "survey-plan.json"
SETTINGS_JSON = "survey-settings.json"
#: How the folder starts into which a plan is drawn before it takes the place of the plan before it.
DRAFT_PREFIX = ".draft-"
#: Keys of a plan that hold geometry or working data; ``survey-plan.gpkg`` keeps the geometry.
_HEAVY = ("coords", "polygon", "geometry", "grid")
#: What a plan must hold to be worth a map and a factsheet, by kind of survey.
#: The water this far beside the drift line of a kayak counts as surveyed [m].
BESIDE_A_KAYAK = 5.0
_CONTENT = {"ground": ("points",), "airborne": ("stations",), "kayak": ("tracks",), "boat": ("stations", "transects"), "temperature": ("points",), "sediment": ("points",), "soil": ("points",)}


def folder(cfg) -> Path:
    """The folder of the survey plan of the case."""
    return Path(cfg.calibration_path(FOLDER))


def gpkg_path(cfg) -> Path:
    return folder(cfg) / GPKG_NAME


def saved_settings(cfg) -> SurveySettings:
    """The settings of the last plan of the case, or the defaults."""
    path = folder(cfg) / SETTINGS_JSON
    try:
        return SurveySettings.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return SurveySettings()


def plain(value, *, heavy: bool = False):
    """*value* as JSON can hold it: numpy numbers and arrays as plain Python, and without the geometry of a plan unless *heavy*."""
    if isinstance(value, dict):
        return {str(k): plain(v, heavy=heavy) for k, v in value.items() if heavy or k not in _HEAVY}
    if isinstance(value, (list, tuple, set)):
        return [plain(v, heavy=heavy) for v in value]
    if isinstance(value, np.ndarray):
        return plain(value.tolist(), heavy=heavy)
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, (float, np.floating)):
        number = float(value)
        return number if number == number and abs(number) != float("inf") else None
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    if isinstance(value, Path):
        return str(value)
    return str(value)


def _needs_as_dicts(needs: list[ParameterNeed]) -> list[dict]:
    import dataclasses

    return [dataclasses.asdict(need) for need in needs]


def info(cfg) -> dict:
    """What the wizard shows before anything is planned. Reads no flow field."""
    settings = saved_settings(cfg)
    needs = case_needs(cfg, settings)
    gpkg = gpkg_path(cfg)
    result = result_path(cfg, settings.result)
    data = settings.as_dict()
    data["parameters"] = _needs_as_dicts(needs)
    last = None
    try:
        stored = json.loads((folder(cfg) / PLAN_JSON).read_text(encoding="utf-8"))
        last = {"made": stored.get("made", ""), "kinds": list((stored.get("plans") or {}).keys()), "files": stored.get("files") or {}}
    except (OSError, ValueError):
        pass
    return plain({
        "settings": data,
        "parameters": data["parameters"],
        "kinds": [{"key": kind, "title": KIND_TITLES[kind]} for kind in KINDS],
        "rules": RULES,
        "roles": ROLES,
        "folder": folder(cfg),
        "gpkg": gpkg,
        "gpkg_exists": gpkg.is_file(),
        "access_layer": ACCESS_LAYER,
        "access": read_access(gpkg, cfg.crs_epsg),
        "walkable_layer": WALKABLE_LAYER,
        "walkable": _areas(read_walkable(gpkg, cfg.crs_epsg)),
        "crossings": read_crossings(gpkg, cfg.crs_epsg),
        "layers": {name: geometry for name, (geometry, _) in LAYERS.items()},
        "crs_epsg": cfg.crs_epsg,
        "has_zones": cfg.geodata.roughness_zones is not None,
        "built": Path(cfg.model_path(cfg.geometry_slf)).is_file(),
        "result": result,
        "result_exists": result.is_file(),
        "last_plan": last,
    })


def _areas(walkable: dict) -> dict:
    """What a plan says about the walkable areas: all of :func:`read_walkable` but the geometry."""
    return {"count": int(walkable["count"]), "area": round(float(walkable["area"]), 1), "notes": list(walkable["notes"])}


def init(cfg) -> dict:
    """Create ``survey-plan.gpkg`` with the empty layers of the user (``access_points``, ``walkable_areas``, ``crossings``) as far as the case lacks them."""
    gpkg = gpkg_path(cfg)
    try:
        created = ensure_user_layers(gpkg, cfg.crs_epsg)
    except Exception as exc:  # noqa: BLE001 - whatever the driver calls a folder it cannot write to
        raise SurveyError(f"{GPKG_NAME} could not be created in {gpkg.parent}: {exc}", subject=str(gpkg), remedy="Check that the folder of the case can be written to.") from exc
    return plain({"gpkg": gpkg, "layer": ACCESS_LAYER, "created": created, "roles": ROLES, "crs_epsg": cfg.crs_epsg, "access": read_access(gpkg, cfg.crs_epsg), "walkable_layer": WALKABLE_LAYER, "walkable": _areas(read_walkable(gpkg, cfg.crs_epsg)), "crossing_layer": CROSSING_LAYER, "crossings": read_crossings(gpkg, cfg.crs_epsg)})


def conditions(cfg, settings: SurveySettings, *, online: bool | None = None) -> dict:
    """Daylight, weather and network coverage at the reach for the day of *settings*."""
    _check(settings)
    flow = load_field(cfg, settings.result)
    return plain(conditions_module.look_up(cfg, flow, settings, online=online))


def _check(settings: SurveySettings) -> None:
    problems = settings.problems()
    if problems:
        raise SurveyError("the survey cannot be planned with these settings: " + "; ".join(problems), remedy="Correct the values in the Survey planner, then plan again.")


def ground_level(cfg, flow: FlowField, point) -> float | None:
    """The ground elevation at ``(x, y)``: the bed of the model inside the mesh, the terrain model of the case outside, None where neither knows."""
    if point is None:
        return None
    from matplotlib.tri import LinearTriInterpolator

    x, y = float(point[0]), float(point[1])
    value = LinearTriInterpolator(flow.triangulation, flow.bed)(x, y)
    if not np.ma.is_masked(value) and np.isfinite(float(value)):
        return float(value)
    dem_path = cfg.geodata.dem_initial
    if dem_path is None or not Path(dem_path).is_file():
        return None
    try:
        import rasterio
        from rasterio.warp import transform as warp_transform

        with rasterio.open(dem_path) as dem:
            xs, ys = ([x], [y]) if dem.crs is None or not cfg.crs_epsg else warp_transform(f"EPSG:{cfg.crs_epsg}", dem.crs, [x], [y])
            z = float(next(dem.sample([(xs[0], ys[0])]))[0])
            if not np.isfinite(z) or (dem.nodata is not None and z == dem.nodata):
                return None
            return z
    except Exception:  # noqa: BLE001 - a point outside the raster, or a raster that cannot be read: the level is unknown
        return None


def _ways(access: dict, settings: SurveySettings) -> dict:
    """The other access points and the crossings, as the surveys that walk take them."""
    from axqua.survey.walk import KMH, Crossing

    lines = (access.get("crossings") or {}).get("lines") or []
    return {"more_access": access.get("more_access") or [], "crossings": [Crossing(line["start"], line["end"], line["length"] / (settings.ground.speed_land * KMH), line["name"]) for line in lines]}


def _plan_kind(kind: str, cfg, flow: FlowField, settings: SurveySettings, needs, access: dict, sun, walkable=None, surface=None, where=None) -> dict:
    if kind == "ground":
        from axqua.survey.ground import plan_ground

        return plan_ground(flow, settings, needs, access["access"], sun=sun, walkable=walkable, surveyed_surface=surface, **_ways(access, settings))
    if kind == "airborne":
        from axqua.survey.drone import plan_airborne

        takeoff = access["takeoff"] or access["access"]
        return plan_airborne(flow, settings, needs, takeoff, sun=sun, takeoff_level=ground_level(cfg, flow, takeoff))
    if kind == "kayak":
        from axqua.survey.kayak import plan_kayak

        return plan_kayak(flow, settings, needs, access["access"], access["leave"], sun=sun)
    if kind == "boat":
        from axqua.survey.boat import plan_boat

        return plan_boat(flow, settings, needs, access["access"], sun=sun, surveyed_surface=surface, still_water=still_water(cfg))
    if kind == "soil":
        from axqua.survey.soil import plan_soil

        return plan_soil(cfg, flow, settings, access["access"], sun=sun)
    if kind == "sediment":
        from axqua.survey.sediment import plan_sediment
        from axqua.survey.surface import case_ks

        if still_water(cfg):
            from axqua.survey.lakebed import plan_lake_sediment

            return plan_lake_sediment(flow, settings, access["access"], sun=sun, ks=case_ks(cfg, flow))
        return plan_sediment(flow, settings, access["access"], sun=sun, walkable=walkable, ks=case_ks(cfg, flow), **_ways(access, settings))
    if still_water(cfg):
        from axqua.survey.lake import plan_lake_temperature

        return plan_lake_temperature(flow, settings, access["access"], sun=sun)
    from axqua.survey.temperature import plan_temperature

    return plan_temperature(flow, settings, access["access"], sun=sun, walkable=walkable, where=where, porous=bool(cfg.gain_lose.enabled), **_ways(access, settings))


def _surveyed_surface(flow: FlowField, plans: dict):
    """The nodes whose velocity the drone or the kayaks of *plans* measure at the water surface, or None: the frames of the video, and the water beside the drift lines."""
    import shapely

    areas = [shapely.Polygon(station["polygon"]) for station in (plans.get("airborne") or {}).get("stations", [])]
    reach = max(BESIDE_A_KAYAK, flow.edge_length)
    areas += [shapely.LineString(track["coords"]).buffer(reach) for track in (plans.get("kayak") or {}).get("tracks", []) if len(track["coords"]) > 1]
    return shapely.contains_xy(shapely.unary_union(areas), flow.x, flow.y) & flow.wet if areas else None


def _needs_profiles(plans: dict, settings: SurveySettings) -> None:
    """Say with every survey of the water surface what it does not measure, where no wading survey and no boat with an ADCP of the same plan measures it."""
    if "ground" in plans and settings.ground.profile_verticals > 0:
        return
    if "boat" in plans and (plans["boat"].get("summary") or {}).get("profiles", 0) > 0:
        return
    text = (f"this survey measures the velocity at the water surface only, and nothing shows how the velocity changes toward the riverbed. Measure at least {MIN_PROFILES} verticals at two depths or more in the same water: "
            "plan a ground-based survey together with this one, or a boat with an ADCP where the water cannot be waded, which then places them. Without them the surface velocities must not be used to calibrate the model")
    for kind in ("airborne", "kayak"):
        if kind in plans:
            plans[kind].setdefault("warnings", []).insert(0, text)


def still_water(cfg) -> bool:
    """Whether the case is a lake or a reservoir: it starts from a level water surface, or computes layers of different temperature."""
    return cfg.initialization.water_level is not None or bool(cfg.stratification.enabled)


def _of_the_water(cfg, settings: SurveySettings) -> list[str]:
    """What the kinds of survey chosen cannot do in a lake or a reservoir."""
    if not still_water(cfg):
        return []
    notes = []
    if "ground" in settings.kinds and "boat" not in settings.kinds:
        notes.append(f"the case is a lake or a reservoir, and only its margins can be waded: plan the survey '{KIND_TITLES['boat']}' for the rest")
    if "kayak" in settings.kinds:
        notes.append("in a lake or a reservoir a kayak drifts with the wind and not with the flow of the model: the drift lines say little about the calibration there")
    if "airborne" in settings.kinds:
        notes.append("the water surface of a lake or a reservoir moves with the wind more than with the throughflow: film on a calm day, note the wind, and measure the velocity profile from the boat with an ADCP")
    return notes


def _of_the_catchment(cfg, settings: SurveySettings) -> list[str]:
    """What the kinds of survey chosen mean for a case in the hydrology mode, whose result is a storm and not a steady flow."""
    if not getattr(cfg, "hydrology_mode", False):
        return []
    notes = []
    water = [KIND_TITLES[kind] for kind in settings.kinds if kind in KINDS and kind != "soil"]
    if water:
        notes.append(f"the case is in the hydrology mode: {', '.join(water)} {'are' if len(water) > 1 else 'is'} planned on the last printout of the hydrology run, which is no steady flow. Plan them on the steady result of a river case, or name another result")
    if "soil" not in settings.kinds:
        notes.append(f"the case is in the hydrology mode: plan the survey '{KIND_TITLES['soil']}', which measures what its Green-Ampt model needs and the runoff to compare it with")
    return notes


def _of_the_processes(cfg, settings: SurveySettings) -> list[str]:
    """What the processes the case computes need from the field and the chosen kinds of survey do not measure."""
    notes = []
    if cfg.heat.enabled and "temperature" not in settings.kinds:
        notes.append(f"the case computes the water temperature: plan the survey '{KIND_TITLES['temperature']}' as well, because the model needs the temperature of every inflow")
    # a catchment has no riverbed: its soil survey takes the samples
    if (cfg.morphodynamics.enabled or cfg.fine_sediment.enabled) and "sediment" not in settings.kinds and not getattr(cfg, "hydrology_mode", False):
        notes.append(f"the case computes sediment transport: plan the survey '{KIND_TITLES['sediment']}' as well, because the model needs the grain sizes of the whole riverbed")
    if cfg.fine_sediment.enabled and "sediment" in settings.kinds and settings.sediment.second_survey in ("points", "dem"):
        notes.append("the case computes fine sediment over a riverbed that stays in place: choose the fine sediment as the second survey of the sediment, because the model computes no change of the bed elevation")
    return notes


def _writable(path: Path) -> bool:
    """Whether the file *path* can be replaced: it does not exist, or it opens for writing (a file that another program holds open in Windows does not)."""
    try:
        with open(path, "r+b"):
            return True
    except FileNotFoundError:
        return True
    except OSError:
        return False


def _remove(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        log.warning("%s of an earlier plan could not be removed (%s)", path.name, exc)


def make_plan(cfg, settings: SurveySettings, *, online: bool | None = None, case_name: str = "") -> dict:
    """Plan the survey of *settings* for the case and write its folder. Returns what was written, per kind of survey."""
    from axqua import __version__
    from axqua.survey.factsheet import write_factsheet

    _check(settings)
    flow = load_field(cfg, settings.result)
    needs = case_needs(cfg, settings)
    notes: list[str] = []
    if not any(need.use and need.points > 0 for need in needs):
        needs = list(needs) + [ParameterNeed(name="flow field", rule="everywhere", points=max(int(settings.points_per_parameter), 1))]
        notes.append("no calibration parameter is selected: the measurements are spread over the wetted model")
    notes += [f"{need.name}: {need.note}" for need in needs if need.note]
    if set(settings.kinds) <= {"soil"}:          # the soil survey places by the parts of the catchment, not by the calibration parameters
        notes = []
    notes += _of_the_processes(cfg, settings)
    notes += _of_the_water(cfg, settings)
    notes += _of_the_catchment(cfg, settings)

    out_dir = folder(cfg)
    gpkg = out_dir / GPKG_NAME
    init(cfg)
    access = read_access(gpkg, cfg.crs_epsg)
    notes += access["notes"]
    walkable = read_walkable(gpkg, cfg.crs_epsg)
    notes += walkable["notes"]
    access["crossings"] = read_crossings(gpkg, cfg.crs_epsg)
    notes += access["crossings"]["notes"]
    found = conditions_module.look_up(cfg, flow, settings, online=online)
    sun = conditions_module.sun_of(found)
    first = day_window(settings.time, sun, 0)
    if first.limit == "sunset" and first.end <= first.start:      # no kind of survey can be planned into a day without minutes
        raise SurveyError(f"the working day starts at {fmt_clock(first.start)}, and the sun sets at {fmt_clock(first.sunset)}{' on ' + first.date if first.date else ''}: no daylight is left to measure in", remedy="Start earlier, or plan without the end of the day at sunset (setting time.use_daylight; in the plugin, End before sunset when the day is known).")

    plans: dict[str, dict] = {}
    skipped: dict[str, dict] = {}
    for kind in ("airborne", "kayak", "ground", "boat", "temperature", "sediment", "soil"):      # the wading survey and the boat know which water the others see at its surface
        if kind not in settings.kinds:
            continue
        log.info("planning: %s", KIND_TITLES[kind])
        try:
            plan = _plan_kind(kind, cfg, flow, settings, needs, access, sun, walkable["geometry"], _surveyed_surface(flow, plans) if kind in ("ground", "boat") else None, found)
        except SurveyError as exc:
            skipped[kind] = {"title": KIND_TITLES[kind], "reason": exc.message, "remedy": exc.remedy or ""}
            continue
        if not any(plan.get(key) for key in _CONTENT[kind]):
            warnings = plan.get("warnings") or []
            skipped[kind] = {"title": KIND_TITLES[kind], "reason": "nothing could be placed" + (": " + "; ".join(warnings) if warnings else ""), "remedy": "Change the discharge of the steady run, the limits of the survey or the calibration parameters it serves."}
            continue
        plans[kind] = plan
    plans, skipped = ({kind: entries[kind] for kind in KINDS if kind in entries} for entries in (plans, skipped))
    _needs_profiles(plans, settings)
    if not plans:
        reasons = "; ".join(f"{entry['title']}: {entry['reason']}" for entry in skipped.values())
        remedy = next((entry["remedy"] for entry in skipped.values() if entry["remedy"]), None)
        raise SurveyError(f"no survey could be planned ({reasons})", remedy=remedy)

    made = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    name = str(case_name or "")
    context = {"settings": settings, "conditions": found, "case": name, "version": __version__, "made": made, "source": Path(flow.source).name, "time": flow.time, "gpkg": GPKG_NAME, "epsg": cfg.crs_epsg, "walkable": _areas(walkable), "wind_height": float(cfg.heat.wind_height)}
    files: dict[str, dict] = {}
    # The maps and the factsheets are drawn into a folder of their own first, and the layers are replaced only when all of them exist:
    # a plan that fails on the way leaves the plan before it as it was, with layers, maps and factsheets that belong together.
    try:
        for left in out_dir.glob(DRAFT_PREFIX + "*"):          # of a plan that was stopped on the way
            if left.is_dir() and time.time() - left.stat().st_mtime > 3600.0:
                shutil.rmtree(left, ignore_errors=True)
        draft = Path(tempfile.mkdtemp(prefix=DRAFT_PREFIX, dir=out_dir))
    except OSError as exc:
        raise SurveyError(f"the folder of the survey plan cannot be written to: {exc}", subject=str(out_dir), remedy="Check the access rights of the folder, then plan again.") from exc
    try:
        projects = write_projects(draft, plans["airborne"]["stations"], settings.airborne, cfg.crs_epsg, name) if "airborne" in plans else []
        names = {kind: (f"survey-map-{kind}.png", f"survey-map-{kind}.pdf", f"survey-factsheet-{kind}.odt") for kind in KINDS}
        for kind in KINDS:
            if kind not in plans:
                continue
            map_name, pdf_name, sheet_name = names[kind]
            try:
                draw_map(flow, kind, plans[kind], draft / map_name, access=access, walkable=walkable["geometry"], subtitle=", ".join(text for text in (name, found.get("date") or "") if text), epsg=cfg.crs_epsg)
                written = write_factsheet(draft / sheet_name, kind, plans[kind], dict(context, map=pdf_name))
            except OSError as exc:
                raise SurveyError(f"the map or the factsheet of the plan could not be written: {exc}", subject=str(out_dir), remedy="Check the free space and the access rights of the folder, then plan again.") from exc
            files[kind] = {"map": str(out_dir / map_name), "map_pdf": str(out_dir / pdf_name), "factsheet": str(out_dir / sheet_name), "factsheet_level": written["level"]}
            if not written["fits"]:
                notes.append(f"{plan_title(kind, plans[kind])}: the factsheet may run onto a second page; shorten the survey or plan fewer working days")
            elif written["level"] > 0:
                notes.append(f"{plan_title(kind, plans[kind])}: the factsheet leaves out detail to stay on one page; {PLAN_JSON} and the layers of {GPKG_NAME} hold all of it")
        locked = [target.name for kind in plans for target in (out_dir / n for n in names[kind]) if not _writable(target)]
        if locked:                                   # Windows: a factsheet that is open in a text program cannot be replaced
            raise SurveyError(f"{', '.join(locked)} of the earlier plan cannot be replaced: {'it is' if len(locked) == 1 else 'they are'} open in another program or write-protected", subject=str(out_dir), remedy="Close the factsheet and the map of the earlier plan in other programs, then plan again.")
        counts = write_layers(gpkg, cfg.crs_epsg, plans)
        try:
            for kind in plans:
                for n in names[kind]:
                    os.replace(draft / n, out_dir / n)
            for n in projects:
                os.replace(draft / n, out_dir / n)
        except OSError as exc:
            raise SurveyError(f"the map or the factsheet of the plan could not be written: {exc}", subject=str(out_dir), remedy="Close the factsheet and the map of the earlier plan in other programs, then plan again.") from exc
        for kind in KINDS:
            if kind not in plans:                    # nothing of an earlier plan stays beside a plan it does not belong to
                for n in names[kind]:
                    _remove(out_dir / n)
        for left in out_dir.glob("pxv-station-*.yaml"):
            if left.name not in projects:
                _remove(left)
    finally:
        shutil.rmtree(draft, ignore_errors=True)

    if projects:
        files["airborne"]["pxv"] = [str(out_dir / n) for n in projects]
    result = {
        "axqua": __version__,
        "made": made,
        "case": name,
        "folder": str(out_dir),
        "gpkg": str(gpkg),
        "layers": counts,
        "crs_epsg": cfg.crs_epsg,
        "result": flow.source,
        "result_time": flow.time,
        "settings": settings.as_dict(),
        "parameters": _needs_as_dicts(needs),
        "access": access,
        "walkable": _areas(walkable),
        "crossings": access["crossings"],
        "conditions": found,
        "plans": plans,
        "skipped": skipped,
        "files": files,
        "notes": notes,
    }
    result = plain(result)
    try:
        for target, content in ((out_dir / PLAN_JSON, result), (out_dir / SETTINGS_JSON, plain(settings.as_dict()))):
            part = target.with_name(target.name + ".part")
            part.write_text(json.dumps(content, indent=1), encoding="utf-8")
            os.replace(part, target)
    except OSError as exc:
        raise SurveyError(f"{PLAN_JSON} could not be written: {exc}", subject=str(out_dir), remedy="Check the free space and the access rights of the folder, then plan again.") from exc
    result["json"] = str(out_dir / PLAN_JSON)
    return result


__all__ = ["FOLDER", "PLAN_JSON", "SETTINGS_JSON", "conditions", "folder", "gpkg_path", "ground_level", "info", "init", "make_plan", "plain", "saved_settings", "still_water"]
