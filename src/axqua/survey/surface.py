"""The velocity at the water surface, turned into the velocity the model is compared with.

A drone video evaluated with pXv (PTV or PIV) and a drifting kayak see the velocity of the water **surface** and nothing below it. A calibration compares the model at 0.6 of the water depth above the riverbed (:data:`axqua.ground_truth.PROFILE_HEIGHT`). The logarithmic law of the wall connects the two::

    u(0.6 h) / u(h) = 1 + ln(0.6) / ln(h / z0)

so the conversion rests on the roughness length ``z0``, which no video contains. It is taken from verticals at which the velocity was measured at two heights or more (:func:`measured_profiles`); the same verticals show whether the logarithmic law holds in the reach at all, and whether the surface field agrees with a measurement in the water (:func:`check`). Without such verticals, ``z0`` is assumed from the bed roughness of the case (``ks / 30``), the error of every point takes in how much the ratio scatters between natural rivers (:data:`RATIO_SCATTER`), because the logarithmic shape itself is then an assumption, and the result says so.

The water depth comes from the model, because neither survey measures it. It only enters a logarithm, and it is stored as ``model_depth``: a column named ``h`` would be read as a *measured* water depth and become a calibration target.
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import replace
from pathlib import Path

import numpy as np

from axqua.survey.field import FlowField, SurveyError

log = logging.getLogger(__name__)

FOLDER = "surface-velocity"
#: Verticals with a logarithmic profile from which the roughness length of the reach is trusted.
MIN_PROFILES = 5
#: Share of the measured profiles that must be logarithmic.
MIN_LOG_SHARE = 0.5
#: Below this ratio of depth to roughness length the bed roughness is as large as the water is deep (ks = 30 z0) and the law does not apply.
MIN_SUBMERGENCE = 30.0
#: The factor the roughness length is uncertain by, where it is assumed, and the least where it is measured.
ASSUMED_FACTOR, LEAST_FACTOR = 10.0, 1.5
#: Relative standard deviation of the ratio between the velocity in the water and at the surface from one natural river to another, for a reach whose profile was never measured: 5 to 95 % of 3611 gaugings at 176 sites have a depth-averaged velocity of 0.7 to 0.9 times the surface velocity, 0.8 in the mean (Hauet, Morlot and Daubagnan 2018, doi:10.1051/e3sconf/20184006015).
RATIO_SCATTER = 0.1 / 1.645 / 0.8
#: Relative error of a surface velocity from the scale of the video: 2 m of flight height at 40 m.
SCALE_ERROR = 0.05
#: The converted velocity may differ from the measured one by this share before the result warns.
AGREEMENT = 0.15
#: A surface field that points more than this away from the modeled flow has its axes wrong [deg].
MAX_ANGLE = 45.0
SHALLOW = 0.05

NOTICE = "The survey measured the velocity at the water surface only. The velocity in the water column is computed from it with the logarithmic law, so it is as good as the velocity profiles that were measured in the water."


def ratio(depth, z0, height: float = 0.6):
    """``u(height * depth) / u(depth)`` of a logarithmic profile; NaN where the water is not deep enough for one."""
    depth, z0 = np.asarray(depth, dtype=float), np.asarray(z0, dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        out = 1.0 + math.log(height) / np.log(depth / z0)
        return np.where(depth / z0 >= MIN_SUBMERGENCE * (1.0 - 1e-9), out, np.nan)      # a ratio set to the limit itself is not lost to rounding


# --------------------------------------------------------------------------- #
# reading
# --------------------------------------------------------------------------- #


def read_field(path: Path, epsg: int) -> dict:
    """The surface velocities of a point layer: what pXv exports as GeoPackage, or any layer or table with the velocity components. Cells that pXv filled by interpolation are no measurements and are left out."""
    from axqua.ground_truth import read_points

    path = Path(path)
    if not path.is_file():
        raise SurveyError(f"the surface velocities {path} do not exist", remedy="Name the GeoPackage that pXv wrote (export.gpkg in its project file).")
    if path.suffix.lower() in (".gpkg", ".shp", ".geojson"):
        import pyogrio

        if not pyogrio.read_info(path).get("crs"):
            raise SurveyError(f"{path.name} has no coordinate system, so its velocities have no place on the river", remedy="Set geometry.epsg and the geometry mode camera, gcp or orthophoto in the project file of pXv, then run it again.")
    table = read_points(path, int(epsg))
    if not {"u", "v"} <= set(table.columns):
        raise SurveyError(f"{path.name} has no velocity components u and v (it has {', '.join(map(str, table.columns))})", remedy="Use the GeoPackage of pXv, or name the columns of the two velocity components u and v.")
    total = len(table)
    if "source" in table.columns:
        table = table[~table["source"].astype(str).str.lower().isin(["interpolated", "none"])]
    table = table[np.isfinite(table[["x", "y", "u", "v"]].astype(float)).all(axis=1)]
    samples = table["n_samples"].to_numpy(float) if "n_samples" in table.columns else np.ones(len(table))
    return {"name": path.stem, "x": table["x"].to_numpy(float), "y": table["y"].to_numpy(float), "u": table["u"].to_numpy(float), "v": table["v"].to_numpy(float),
            "samples": np.maximum(np.nan_to_num(samples, nan=1.0), 1.0), "left_out": total - len(table)}


def read_verticals(cfg, files=()):
    """Every velocity reading in the water: those of the measurement files of the case, with all heights of every vertical, and those of *files*. A point layer this module wrote is no measurement in the water and is skipped."""
    import pandas as pd

    from axqua.ground_truth import _compile_source, read_points

    tables = []
    for source in cfg.ground_truth.sources:
        if source.category != "hydraulics":
            continue
        try:
            tables.append(_compile_source(replace(source, profile="all"), cfg.crs_epsg))
        except Exception as exc:                     # noqa: BLE001 - a survey that cannot be read costs its profiles, not the conversion; the warning names it
            log.warning("the measurement file %s could not be read for its velocity profiles: %s", source.values or source.positions, exc)
    tables += [read_points(Path(path), cfg.crs_epsg) for path in files]
    tables = [t for t in tables if {"x", "y", "u", "v"} <= set(t.columns) and "u_surface" not in t.columns]
    return pd.concat(tables, ignore_index=True) if tables else pd.DataFrame(columns=["x", "y", "u", "v", "h"])


# --------------------------------------------------------------------------- #
# the velocity profiles
# --------------------------------------------------------------------------- #


def measured_profiles(readings) -> list[dict]:
    """One entry per vertical of *readings*: its place, depth and number of heights and, where it was measured at two or more, the logarithmic profile ``a ln z + b`` fitted to it. ``logarithmic`` says whether the velocity grows with the height and vanishes below the lowest reading, which is what the law asks for."""
    import pandas as pd

    from axqua.ground_truth import VERTICAL_TOLERANCE, relative_height

    if readings is None or not len(readings) or "h" not in readings.columns:
        return []
    table = readings.reset_index(drop=True)
    share, source = relative_height(table)
    known = not source.startswith("default")
    depth = pd.to_numeric(table["h"], errors="coerce").to_numpy(float)
    speed = np.hypot(table["u"].to_numpy(float), table["v"].to_numpy(float))
    z = share.to_numpy(float) * depth
    place = (np.round(table[["x", "y"]].to_numpy(float) / VERTICAL_TOLERANCE)).astype(np.int64)
    _, group = np.unique(place, axis=0, return_inverse=True)
    out = []
    for number in range(int(group.max()) + 1 if len(group) else 0):
        rows = np.flatnonzero((np.ravel(group) == number) & np.isfinite(speed) & (z > 0) & (depth > 0))
        if not len(rows):
            continue
        h = float(np.median(depth[rows]))
        entry = {"x": float(table["x"][rows[0]]), "y": float(table["y"][rows[0]]), "depth": h, "readings": len(rows), "heights": len(np.unique(np.round(z[rows] / h, 3))), "logarithmic": False,
                 "z0": None, "r2": None, "z_over_h": (z[rows] / h).tolist(), "speed": speed[rows].tolist()}
        if known and entry["heights"] >= 2:
            lnz = np.log(z[rows])
            (a, b), *_ = np.linalg.lstsq(np.column_stack([lnz, np.ones_like(lnz)]), speed[rows], rcond=None)
            entry["logarithmic"] = bool(a > 0 and -b / a < lnz.min())
            if entry["logarithmic"]:
                entry["z0"] = float(np.exp(-b / a))
                entry["at_surface"], entry["at_height"] = float(a * math.log(h) + b), float(a * math.log(0.6 * h) + b)
            spread = float(np.sum((speed[rows] - speed[rows].mean()) ** 2))
            if len(rows) >= 3 and spread > 0:
                entry["r2"] = float(1.0 - np.sum((speed[rows] - (a * lnz + b)) ** 2) / spread)
        out.append(entry)
    return out


def roughness_length(cfg, flow: FlowField, profiles: list[dict]) -> dict:
    """The roughness length of the reach: ``{"z0" (one per node of the mesh), "factor" it is uncertain by, "measured", "profiles", "logarithmic", "value"}``. The median of the measured profiles where there are any, else ``ks / 30`` of the roughness zones."""
    several = [p for p in profiles if p["heights"] >= 2]
    good = [p["z0"] for p in several if p["logarithmic"]]
    if good:
        logs = np.log(good)
        scatter = 1.4826 * float(np.median(np.abs(logs - np.median(logs))))
        factor = math.exp(scatter) if len(good) >= MIN_PROFILES else max(math.exp(scatter), 3.0)
        value = float(np.exp(np.median(logs)))
        return {"z0": np.full(len(flow.x), value), "value": value, "factor": float(np.clip(factor, LEAST_FACTOR, ASSUMED_FACTOR)), "measured": True, "profiles": len(several), "logarithmic": len(good)}
    ks = _case_ks(cfg, flow)
    return {"z0": ks / 30.0, "value": float(np.median(ks[flow.wet]) / 30.0) if flow.wet.any() else float(np.median(ks) / 30.0), "factor": ASSUMED_FACTOR, "measured": False, "profiles": len(several), "logarithmic": 0}


def _case_ks(cfg, flow: FlowField) -> np.ndarray:
    """The bed roughness ks of the case at every node [m]."""
    ks = np.full(len(flow.x), _as_ks(cfg.friction.default_law, cfg.friction.default_coefficient))
    if cfg.geodata.roughness_table is not None and flow.zone is not None:
        from axqua.core.geodata import read_roughness_zones

        for zone, record in read_roughness_zones(cfg.geodata.roughness_table).items():
            ks[flow.zone == int(zone)] = _as_ks(cfg.friction.roughness_law, record.ks)
    return np.maximum(ks, 1e-4)


def _as_ks(law: int, coefficient: float) -> float:
    """The equivalent sand roughness of a friction coefficient of TELEMAC [m]: Strickler (3) and Manning (4) after ``1 / n = 26 / ks^(1/6)``, Nikuradse (5) as it is."""
    value = float(coefficient)
    if int(law) == 5:
        return value
    if int(law) in (3, 4) and value > 0:
        return (26.0 * value if int(law) == 4 else 26.0 / value) ** 6
    return 0.05


# --------------------------------------------------------------------------- #
# the conversion
# --------------------------------------------------------------------------- #


def convert(field: dict, flow: FlowField, rough: dict, profiles: list[dict], *, points: int = 40, spacing: float = 0.0, scale_error: float = SCALE_ERROR) -> dict:
    """The *field* of surface velocities as at most *points* velocities at 0.6 of the depth above the riverbed: ``{"points", "warnings", "summary"}``.

    The cells of a video are averaged over one cell of the mesh, because the model knows no more, and thinned to points that lie *spacing* apart (0: five mesh cells, at least 5 m): a video has thousands of vectors that are not independent of each other, and as calibration points they would outweigh every other measurement. Water a vertical was measured in is left to the vertical. The error of a point adds the scatter of its cells, the error of the scale and the uncertainty of the roughness length.
    """
    from scipy.spatial import cKDTree

    from axqua.survey.placement import reachable_mask, spread

    warnings: list[str] = []
    cell = max(float(flow.edge_length), 1.0)
    gap = float(spacing) if spacing and spacing > 0 else max(5.0 * float(flow.edge_length), 5.0)
    key = np.floor(np.column_stack([field["x"], field["y"]]) / cell).astype(np.int64)
    _, group, count = np.unique(key, axis=0, return_inverse=True, return_counts=True)
    group, n = np.ravel(group), len(count)
    mean = lambda values: np.bincount(group, weights=values * field["samples"], minlength=n) / np.bincount(group, weights=field["samples"], minlength=n)  # noqa: E731
    x, y, us, vs = (mean(field[name]) for name in ("x", "y", "u", "v"))
    speed = np.hypot(us, vs)
    scatter = np.sqrt(np.maximum(mean((np.hypot(field["u"], field["v"]) - speed[group]) ** 2), 0.0))

    depth, mu, mv, inside = flow.sample(x, y)
    node = cKDTree(np.column_stack([flow.x, flow.y])).query(np.column_stack([x, y]))[1] if n else np.zeros(0, dtype=int)
    z0 = rough["z0"][node]
    factor = float(rough["factor"])
    r = ratio(depth, z0)
    with np.errstate(invalid="ignore"):
        least, most = ratio(depth, np.maximum(np.minimum(z0 * factor, depth / MIN_SUBMERGENCE), z0)), ratio(depth, z0 / factor)
    wet = inside & (depth > max(flow.wet_depth, SHALLOW))
    free = reachable_mask(flow, 0.0)[node] if n else np.zeros(0, dtype=bool)
    usable = wet & free & np.isfinite(r) & (speed > 0)
    out = {"cells": int(len(field["x"])), "averages": n, "outside": int((~wet).sum()), "near_boundary": int((wet & ~free).sum()), "too_shallow": int((wet & free & ~np.isfinite(r)).sum())}
    if n and not usable.any():
        raise SurveyError(f"none of the {out['cells']} surface velocities lies in water of the model that is deep enough and away from its inflow and outflow", remedy="Check the coordinate system and the place of the video, and that the model result has the discharge of the survey day.")

    moving = usable & (np.hypot(mu, mv) > 0.1)
    angle = None
    if moving.any():
        angle = float(np.median(np.degrees(np.arccos(np.clip((us * mu + vs * mv)[moving] / (speed * np.hypot(mu, mv))[moving], -1.0, 1.0)))))
        if angle > MAX_ANGLE:
            warnings.append(f"the surface velocities point {angle:.0f} degrees away from the modeled flow (median): check the orientation of the video (yaw, control points) before anything is calibrated with them")

    agreement = check(x[usable], y[usable], speed[usable], profiles, rough["value"], reach=1.5 * cell)
    candidates = np.flatnonzero(usable)
    if profiles and len(candidates):
        away = cKDTree([(p["x"], p["y"]) for p in profiles]).query(np.column_stack([x[candidates], y[candidates]]))[0]
        candidates = candidates[away >= gap]
    extent = max(float(np.ptp(x[usable])), float(np.ptp(y[usable])), 1.0)
    features = np.column_stack([x / extent, y / extent, 0.5 * speed / max(float(speed.max()), 1e-6), 0.5 * depth / max(float(depth.max()), 1e-6)])[candidates]
    picks = candidates[spread(features, int(points), xy=np.column_stack([x, y])[candidates], spacing=gap)] if len(candidates) else candidates
    rows = []
    for number, i in enumerate(sorted(picks, key=lambda i: (x[i], y[i])), start=1):
        band = 0.5 * abs(float(most[i] - least[i]))
        error = math.sqrt((float(r[i]) * float(scatter[i])) ** 2 + (float(r[i]) * scale_error * float(speed[i])) ** 2 + (band * float(speed[i])) ** 2 + (0.0 if rough["measured"] else float(r[i]) * RATIO_SCATTER * float(speed[i])) ** 2)
        rows.append({"ID": f"S{number:03d}", "x": float(x[i]), "y": float(y[i]), "u": float(us[i] * r[i]), "v": float(vs[i] * r[i]), "u_err": error, "v_err": error, "u_surface": float(us[i]), "v_surface": float(vs[i]),
                     "ratio": float(r[i]), "model_depth": float(depth[i]), "cells": int(count[i]), "survey": field["name"]})

    warnings += _profile_warnings(rough) + _agreement_warnings(agreement)
    if not rows:
        warnings.append("every surface velocity lies beside a measured vertical: the verticals are the better measurement, and no point is written")
    values = [row["ratio"] for row in rows]
    summary = {**out, "points": len(rows), "left_out_interpolated": field["left_out"], "spacing": gap, "ratio": [min(values), max(values)] if values else None, "angle": angle,
               "relative_error": float(np.median([row["u_err"] / max(math.hypot(row["u"], row["v"]), 1e-6) for row in rows])) if rows else None,
               "z0": rough["value"], "z0_factor": factor, "z0_measured": rough["measured"], "profiles": rough["profiles"], "logarithmic": rough["logarithmic"], "agreement": agreement}
    return {"points": rows, "warnings": warnings, "summary": summary}


def check(x, y, speed, profiles: list[dict], z0: float, *, reach: float) -> dict:
    """The converted surface velocity beside the verticals against the velocity measured there at 0.6 of the depth: ``{"verticals", "ratio" (median of converted over measured), "pairs"}``. This is what shows whether the surface field may stand for a measurement in the water."""
    from scipy.spatial import cKDTree

    pairs = []
    if len(x) and profiles:
        tree = cKDTree(np.column_stack([x, y]))
        for p in profiles:
            at = _at_height(p, z0)
            near = tree.query_ball_point([p["x"], p["y"]], reach)
            r = float(ratio(p["depth"], z0))
            if near and at and at > 0.02 and np.isfinite(r):
                pairs.append({"x": p["x"], "y": p["y"], "measured": at, "converted": float(np.median(speed[near])) * r})
    return {"verticals": len(pairs), "ratio": float(np.median([p["converted"] / p["measured"] for p in pairs])) if pairs else None, "reach": reach, "pairs": pairs}


def _at_height(profile: dict, z0: float) -> float | None:
    """The velocity of a vertical at 0.6 of its depth: off its own profile, else its reading nearest that height moved along the logarithmic law."""
    if profile["logarithmic"]:
        return float(profile["at_height"])
    i = int(np.argmin(np.abs(np.asarray(profile["z_over_h"]) - 0.6)))
    z = profile["z_over_h"][i] * profile["depth"]
    if z <= math.e * z0:
        return None
    return float(profile["speed"][i] * math.log(0.6 * profile["depth"] / z0) / math.log(z / z0)) if 0.6 * profile["depth"] > z0 else None


def _profile_warnings(rough: dict) -> list[str]:
    n, good = rough["profiles"], rough["logarithmic"]
    advice = f"Measure at least {MIN_PROFILES} verticals at two heights or more in the filmed water, for example at 0.2 and 0.8 of the depth"
    if not n:
        return [f"the velocity profile of this reach was never measured: the roughness length of {1000 * rough['value']:.1f} mm is an assumption from the bed roughness of the case, and the errors of the points include how much natural rivers differ. {advice}, before the model is calibrated with these points"]
    if good < MIN_LOG_SHARE * n:
        return [f"only {good} of {n} measured profiles are logarithmic: the velocity at the surface says little about the velocity below it in this reach (vegetation, wind, backwater or a bed as rough as the water is deep). Do not calibrate with these points; use the velocities measured in the water"]
    if good < MIN_PROFILES:
        return [f"the roughness length rests on {good} logarithmic profile{'s' if good != 1 else ''} only. {advice}"]
    return []


def _agreement_warnings(agreement: dict) -> list[str]:
    n, value = agreement["verticals"], agreement["ratio"]
    if not n:
        return ["no vertical was measured beside the surface velocities, so nothing shows whether the two surveys agree: measure some verticals inside the filmed water"]
    if abs(value - 1.0) > AGREEMENT:
        return [f"the converted surface velocities are {value:.2f} times the velocities measured in the water at {n} vertical{'s' if n > 1 else ''}: check the scale of the video (flight height above the water), and whether pXv tracked the riverbed instead of the surface, before the model is calibrated with them"]
    return []


# --------------------------------------------------------------------------- #
# the files
# --------------------------------------------------------------------------- #


def surface_points(cfg, path, *, verticals=(), result: str = "", points: int = 40, spacing: float = 0.0, scale_error: float = SCALE_ERROR) -> dict:
    """Convert the surface velocities in *path* for the case and write them as a point layer that the measurement files of the case can name. Returns what was written and found."""
    from axqua.survey.field import load_field
    from axqua.survey.planner import plain

    field = read_field(path, cfg.crs_epsg)
    if not len(field["x"]):
        raise SurveyError(f"{Path(path).name} has no measured surface velocity", remedy="Check the run of pXv: cells that were interpolated or rejected do not count.")
    flow = load_field(cfg, result)
    profiles = measured_profiles(read_verticals(cfg, verticals))
    rough = roughness_length(cfg, flow, profiles)
    found = convert(field, flow, rough, profiles, points=points, spacing=spacing, scale_error=scale_error)
    folder = Path(cfg.calibration_path(FOLDER))
    folder.mkdir(parents=True, exist_ok=True)
    files = {}
    if found["points"]:
        files["points"] = folder / f"{field['name']}-at-0.6h.gpkg"
        _write_points(files["points"], found["points"], cfg.crs_epsg)
    files["figure"] = folder / f"{field['name']}-check.png"
    draw_check(files["figure"], profiles, rough, found["summary"]["agreement"])
    files["report"] = folder / f"{field['name']}-at-0.6h.json"
    answer = plain({"notice": NOTICE, "files": files, "summary": found["summary"], "warnings": found["warnings"], "result": flow.source})
    files["report"].write_text(json.dumps(answer, indent=2), encoding="utf-8")
    return answer


def report_lines(answer: dict) -> list[str]:
    """What :func:`surface_points` found, in lines for a person. The plugin shows the same facts from the same keys."""
    s = answer["summary"]
    lines = [answer["notice"]]
    if answer["files"].get("points"):
        lines.append(f"{s['points']} points at 0.6 of the water depth from {s['cells']} surface velocities: {answer['files']['points']}")
        lines.append(f"velocity at 0.6 h = {s['ratio'][0]:.2f} to {s['ratio'][1]:.2f} times the velocity at the surface; typical error {100 * s['relative_error']:.0f} %")
    lines.append(f"roughness length {1000 * s['z0']:.1f} mm, " + (f"from {s['logarithmic']} logarithmic of {s['profiles']} measured profiles" if s["z0_measured"] else "assumed from the bed roughness of the case"))
    if s["agreement"]["verticals"]:
        lines.append(f"converted over measured velocity at {s['agreement']['verticals']} verticals: {s['agreement']['ratio']:.2f}")
    left = [f"{s[key]} {text}" for key, text in (("outside", "outside the water of the model"), ("near_boundary", "close to the inflow or the outflow"), ("too_shallow", "in water too shallow for the logarithmic law")) if s[key]]
    if left:
        lines.append("averages not used: " + ", ".join(left))
    lines.append(f"figure: {answer['files']['figure']}")
    return lines + [f"warning: {text}" for text in answer["warnings"]]


def _write_points(path: Path, rows: list[dict], epsg) -> None:
    import geopandas as gpd
    import pandas as pd

    table = pd.DataFrame(rows).round({name: 4 for name in ("u", "v", "u_err", "v_err", "u_surface", "v_surface", "ratio", "model_depth")})
    path.unlink(missing_ok=True)
    gpd.GeoDataFrame(table.drop(columns=["x", "y"]), geometry=gpd.points_from_xy(table["x"], table["y"]), crs=f"EPSG:{int(epsg)}").to_file(path, layer="surface_velocity", driver="GPKG")


def draw_check(path: Path, profiles: list[dict], rough: dict, agreement: dict) -> Path:
    """Two panels a person can judge the conversion by: the measured profiles with the logarithmic law of the reach, and the converted against the measured velocities."""
    import matplotlib

    matplotlib.use("Agg", force=False)
    from matplotlib import pyplot as plt

    from axqua.survey.output import INK, MUTED, WHO, _font

    with plt.rc_context({"font.family": _font(), "font.size": 9, "axes.spines.top": False, "axes.spines.right": False, "axes.edgecolor": MUTED, "text.color": INK, "axes.labelcolor": INK, "xtick.color": MUTED, "ytick.color": MUTED}):
        fig, (left, right) = plt.subplots(1, 2, figsize=(9.0, 4.2), constrained_layout=True)
        drawn = [p for p in profiles if p["logarithmic"]]
        for p in drawn:
            left.plot(np.asarray(p["speed"]) / p["at_surface"], p["z_over_h"], "o-", color=WHO[0], alpha=0.45, markersize=4, linewidth=0.8)
        depth = float(np.median([p["depth"] for p in drawn])) if drawn else 1.0
        z = np.linspace(0.02, 1.0, 200)
        with np.errstate(divide="ignore", invalid="ignore"):
            law = np.log(z * depth / rough["value"]) / np.log(depth / rough["value"])
        left.plot(np.where(law > 0, law, np.nan), z, color=INK, linewidth=2.0)
        left.axhline(0.6, color=MUTED, linewidth=0.8, linestyle=(0, (4, 3)))
        left.annotate("0.6 h", (0.02, 0.62), color=MUTED, fontsize=8)
        left.set(xlim=(0, 1.25), ylim=(0, 1.02), xlabel="Velocity / velocity at the surface", ylabel="Height above the riverbed / depth")
        left.set_title(f"{len(drawn)} measured profile{'s' if len(drawn) != 1 else ''} and the logarithmic law\n(roughness length {1000 * rough['value']:.1f} mm, {'measured' if rough['measured'] else 'assumed'})", fontsize=9, loc="left")
        pairs = agreement["pairs"]
        if pairs:
            measured, converted = [p["measured"] for p in pairs], [p["converted"] for p in pairs]
            top = 1.1 * max(*measured, *converted)
            right.fill_between([0, top], [0, top * (1 - AGREEMENT)], [0, top * (1 + AGREEMENT)], color=MUTED, alpha=0.18, linewidth=0)
            right.plot([0, top], [0, top], color=MUTED, linewidth=1.0)
            right.plot(measured, converted, "o", color=WHO[0], markersize=5)
            right.set(xlim=(0, top), ylim=(0, top), aspect="equal")
        else:
            right.text(0.5, 0.5, "No vertical was measured\nbeside the surface velocities", ha="center", va="center", transform=right.transAxes, color=MUTED)
        right.set(xlabel="Measured in the water at 0.6 h (m/s)", ylabel="Converted from the surface (m/s)")
        right.set_title(f"Surface velocity against {agreement['verticals']} vertical{'s' if agreement['verticals'] != 1 else ''}\n(band: {AGREEMENT:.0%} difference)", fontsize=9, loc="left")
        path.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(path, dpi=160)
        plt.close(fig)
    return path


__all__ = ["FOLDER", "MIN_PROFILES", "NOTICE", "check", "convert", "draw_check", "measured_profiles", "ratio", "read_field", "read_verticals", "report_lines", "roughness_length", "surface_points"]
