"""Outflow lines that take a given discharge out of a lake or a reservoir: turbines, gates and bottom outlets. No solver."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from axqua import hydraulics
from axqua.config import load_config
from axqua.core import boundaries, errors, selafin
from axqua.solvers.telemac import pipeline, steering
from axqua.solvers.telemac.boundary import LiquidBoundary, discharge_takers

X, Y = 600000.0, 5300000.0


def _dam(root: Path, outlets, *, boundaries_extra="  outflow_condition: elevation\n  prescribed_elevation: 103.0\n", level="103.0", columns=("Target flow", "Outlet"), extra="") -> Path:
    """A basin of 200 m by 100 m whose bed falls from 101 m at the inflow to 99 m at the dam. *outlets* are ``(name, discharge, outlet, from, to)`` along the dam."""
    import geopandas as gpd
    import rasterio
    from rasterio.transform import from_origin
    from shapely.geometry import LineString, box

    data = root / "user-sources"
    data.mkdir(parents=True)
    column = 101.0 - 2.0 * (np.arange(0.0, 220.0, 5.0) + 2.5 - 10.0) / 200.0
    with rasterio.open(data / "dem.tif", "w", driver="GTiff", height=24, width=44, count=1, dtype="float32", crs="EPSG:25832", transform=from_origin(X - 10, Y + 110, 5, 5)) as dst:
        dst.write(np.tile(column, (24, 1)).astype("float32"), 1)
    gpd.GeoDataFrame(geometry=[box(X, Y, X + 200, Y + 100)], crs=25832).to_file(data / "outline.gpkg")
    layer = {"Type (inflow/outflow)": ["inflow"] + ["outflow"] * len(outlets), "Name": ["river"] + [o[0] for o in outlets],
             "Target flow": [20.0] + [o[1] for o in outlets], "Outlet": [None] + [o[2] for o in outlets]}
    layer = {k: v for k, v in layer.items() if k in ("Type (inflow/outflow)", "Name", *columns)}
    gpd.GeoDataFrame(layer, geometry=[LineString([(X, Y + 30), (X, Y + 70)])] + [LineString([(X + 200, Y + o[3]), (X + 200, Y + o[4])]) for o in outlets], crs=25832).to_file(data / "lines.gpkg")
    (root / "pysource.sh").write_text("#!/bin/sh\n")
    case = root / "dam.axq-case"
    case.write_text(f"""project: {{name: dam, crs_epsg: 25832, sim_dir: axqua-case}}
telemac: {{pysource: pysource.sh}}
geodata: {{dem_initial: user-sources/dem.tif, boundary: user-sources/outline.gpkg}}
mesh: {{default_size: 10.0}}
friction: {{roughness_law: 5}}
boundaries:
  liquid_boundaries: user-sources/lines.gpkg
  prescribed_flowrate: 20
{boundaries_extra}initialization: {{water_level: {level}}}
{extra}""")
    return case


def _build(case: Path):
    cfg = load_config(case)
    pipeline.run(cfg, validate_env=False, log_to_file=False)
    model = Path(cfg.model_dir)
    saved = {b["index"]: b for b in json.loads((model / "liquid-boundaries.json").read_text())}
    return cfg, model, saved


def _values(text: str, key: str) -> list[float]:
    return [float(v) for v in text.split(key, 1)[1].split(":", 1)[1].split("\n")[0].split(";")]


ALL = "  outflow_condition: discharge\n"


def test_the_turbines_take_their_discharge_and_the_spillway_holds_the_level(tmp_path, caplog):
    with caplog.at_level("INFO", logger="axqua"):
        _, model, saved = _build(_dam(tmp_path, [("turbine", 12.0, "discharge", 5, 33), ("bottom outlet", -5.0, "Discharge", 35, 63), ("spillway", None, None, 70, 98)]))
    # side by side with the same code, the two outlets stay two boundaries
    assert sorted(b["name"] for b in saved.values()) == ["bottom outlet", "river", "spillway", "turbine"]
    cas = (model / "steady2d.cas").read_text()
    flow, level = (dict(zip((saved[i]["name"] for i in sorted(saved)), _values(cas, key))) for key in ("PRESCRIBED FLOWRATES", "PRESCRIBED ELEVATIONS"))
    assert flow == {"turbine": -12.0, "bottom outlet": -5.0, "spillway": 0.0, "river": 20.0}
    assert level == {"turbine": 0.0, "bottom outlet": 0.0, "spillway": 103.0, "river": 0.0}
    codes = [tuple(row.split()[:3]) for row in (model / "boundaries.cli").read_text().splitlines()]
    assert codes.count(("4", "5", "5")) == sum(b["n_nodes"] for b in saved.values() if b["name"] != "spillway")
    assert codes.count(("5", "4", "4")) == next(b["n_nodes"] for b in saved.values() if b["name"] == "spillway")
    assert "turbine takes 12.000 m3/s" in caplog.text and "the level is held by spillway" in caplog.text


def _through(mesh, values, x, width=100.0):
    """Discharge [m3/s] through a cross-section at *x*, from the nodes near it."""
    near = np.abs(mesh["x"] - X - x) < 12.0
    return float((values["VELOCITY U"] * values["WATER DEPTH"])[near].mean()) * width


def test_without_a_line_that_holds_the_level_the_outlets_release_the_inflow(tmp_path, caplog):
    with caplog.at_level("WARNING", logger="axqua"):
        _, model, _ = _build(_dam(tmp_path, [("turbine", None, None, 10, 40), ("gate", None, None, 60, 90)], boundaries_extra=ALL, columns=()))
    flows = _values((model / "steady2d.cas").read_text(), "PRESCRIBED FLOWRATES")
    assert sum(flows) == pytest.approx(0.0, abs=2e-4) and sorted(flows)[:2] == [pytest.approx(-10.0, rel=0.35)] * 2
    assert "does not become steady" not in caplog.text
    # the run starts with the flow from the river to the outlets
    start = selafin.read_slf(model / "initial-conditions.slf")
    assert _through(start, start["values"], 100.0) == pytest.approx(20.0, rel=0.1)


def test_a_release_above_the_inflow_lowers_the_lake(tmp_path, caplog):
    with caplog.at_level("WARNING", logger="axqua"):
        _build(_dam(tmp_path, [("turbine", 30.0, None, 30, 70)], boundaries_extra=ALL))
    # 10 m3/s over 2 ha are 1.8 m per hour
    assert "the water level falls by 1.8 m per hour at first" in caplog.text


@pytest.mark.parametrize("outlets, kwargs, subject, words", [
    ([("turbine", None, "discharge", 5, 45), ("spillway", None, None, 60, 95)], {}, "boundaries.liquid_boundaries", "no discharge for turbine"),
    ([("turbine", 5.0, "discharge", 5, 45), ("spillway", None, None, 60, 95)], {"level": "null"}, "initialization.water_level", "takes a discharge out of a model that starts dry"),
    ([("turbine", 5.0, None, 5, 45)], {"boundaries_extra": ALL, "level": "98.0"}, "boundaries.liquid_boundaries", "lies above the water level at the start"),
    ([("turbine", 5.0, None, 20, 48), ("gate", 5.0, None, 50, 52), ("bottom outlet", 5.0, None, 54, 82)], {"boundaries_extra": ALL}, "boundaries.liquid_boundaries", "no boundary node is left for gate"),
])
def test_an_outlet_that_cannot_work_is_refused(tmp_path, outlets, kwargs, subject, words):
    with pytest.raises(errors.ConfigError, match=words) as caught:
        _build(_dam(tmp_path, outlets, **kwargs))
    assert caught.value.subject == subject and caught.value.remedy


def test_the_level_at_the_start_is_required(tmp_path):
    with pytest.raises(ValueError, match="initialization.water_level is required by boundaries.outflow_condition: discharge"):
        load_config(_dam(tmp_path, [("turbine", 20.0, None, 30, 70)], boundaries_extra=ALL, level="null")).validate()


def test_a_discharge_on_an_outflow_line_alone_changes_nothing(tmp_path):
    """Layers have the discharge of the reach at the outflow line as a note; it must not turn the line into an outlet with a discharge."""
    _, model, saved = _build(_dam(tmp_path, [("outflow", 20.0, None, 30, 70)]))
    assert _values((model / "steady2d.cas").read_text(), "PRESCRIBED FLOWRATES")[next(i for i in saved if saved[i]["kind"] == "outflow") - 1] == 0.0
    assert all(b["discharge"] is None for b in saved.values() if b["kind"] == "outflow")


LINES = [LiquidBoundary(1, "outflow", 4, name="turbine", condition="discharge", discharge=12.0), LiquidBoundary(2, "outflow", 4, name="gate", condition="discharge"),
         LiquidBoundary(3, "outflow", 3, name="spillway"), LiquidBoundary(4, "inflow", 5, name="river", discharge=20.0)]


def _case(tmp_path):
    return load_config(_dam(tmp_path, [("turbine", 12.0, "discharge", 5, 45), ("spillway", None, None, 60, 95)]))


def _table(path: Path, header: str, *rows: str) -> Path:
    path.write_text("\n".join([header, *rows]) + "\n")
    return path


def test_the_operation_of_an_outlet_comes_from_the_hydrograph_table(tmp_path):
    cfg = _case(tmp_path)
    assert discharge_takers(cfg, LINES) == (1, 2)
    table = _table(tmp_path / "q.csv", "t,Q river,Q turbine", "0,20,12", "3600,30,-25", "7200,20,0")
    series = hydraulics.read_line_series(table, LINES, takers=(1, 2))
    assert series.outlets[1].tolist() == [12.0, 25.0, 0.0] and series.discharge.tolist() == [20.0, 30.0, 20.0]
    Path(cfg.model_dir).mkdir(parents=True, exist_ok=True)
    rows = steering.write_liquid_boundaries(cfg, LINES[:1] + LINES[2:], series, lambda q: 103.0).read_text().splitlines()
    assert rows[1].split() == ["T", "Q(1)", "SL(3)", "Q(4)"] and rows[2].split() == ["s", "m3/s", "m", "m3/s"]
    assert [float(v) for v in rows[4].split()] == [3600.0, -25.0, 103.0, 30.0]


def test_a_steady_river_with_a_varying_outlet_is_a_hydrograph(tmp_path):
    table = _table(tmp_path / "q.csv", "t,Q,Q turbine", "0,20,0", "3600,20,40", "7200,20,0")
    series = hydraulics.read_line_series(table, LINES, takers=(1, 2))
    assert series.varies and series.lines is None and series.outlets[1].max() == 40.0
    # a line that takes no discharge gets none from the table: its column is named as an error, and is not part of the inflow
    with pytest.raises(ValueError, match="Q spillway"):
        hydraulics.read_line_series(_table(tmp_path / "s.csv", "t,Q river,Q spillway", "0,20,1", "3600,30,2"), LINES[:3] + [LiquidBoundary(4, "inflow", 5, name="other")], takers=(1, 2))


def test_an_outlet_without_a_discharge_follows_the_inflow(tmp_path):
    cfg = _case(tmp_path)
    Path(cfg.model_dir).mkdir(parents=True, exist_ok=True)
    table = _table(tmp_path / "q.csv", "t,Q", "0,20", "3600,30")
    series = hydraulics.read_inflow(table, steady=False)
    rows = steering.write_liquid_boundaries(cfg, LINES[:2] + LINES[3:], series).read_text().splitlines()
    # the turbine keeps the constant value of the steering file, the gate takes what it leaves
    assert rows[1].split() == ["T", "Q(2)", "Q(4)"]
    assert [[float(v) for v in row.split()[1:]] for row in rows[3:]] == [[-8.0, 20.0], [-18.0, 30.0]]


def test_openfoam_says_that_it_cannot_take_a_discharge_yet(tmp_path):
    from axqua.solvers.openfoam import case as of_case

    cfg = _case(tmp_path)
    assert boundaries.discharge_outlets(cfg) == ["turbine"]
    with pytest.raises(errors.ConfigError, match=r"cannot take a given discharge out of the model yet \(turbine\)"):
        of_case.build_case(cfg, state=object())


def test_a_dry_outlet_is_not_called_an_inflow(tmp_path):
    from types import SimpleNamespace

    from axqua import workflow
    from axqua.solvers.telemac import boundary

    boundary.dump_liquid_boundaries(LINES, tmp_path / "lines.json")
    proc = SimpleNamespace()
    workflow._explain_dry_inflow(proc, SimpleNamespace(model_path=lambda name: tmp_path / name, liquid_boundaries_json="lines.json"), 1, 500.0)
    assert "the outflow line turbine (liquid boundary 1) had run dry, so that its discharge could not leave" in proc.stop_reason
    assert "more than the inflow lines bring" in proc.stop_remedy


def test_a_lake_that_empties_is_not_told_to_run_longer(tmp_path, caplog):
    from axqua.solvers.telemac import lake

    cfg, *_ = _build(_dam(tmp_path, [("turbine", 30.0, None, 30, 70)], boundaries_extra=ALL))
    reason = lake.changing_level(cfg)
    assert reason == "the inflow lines bring 20.000 m3/s and the outflow lines take 30.000 m3/s, so that the water level falls during the whole run"
    with caplog.at_level("INFO", logger="axqua"):
        assert lake.report(cfg) is None                              # before any result is read
    assert "does not reach a steady state" in caplog.text and "longer" not in caplog.text
    # the same discharge for both, or a line that holds the level, leave the judgment to the result
    assert lake.imbalance(cfg, LINES, 20.0) is None
    balanced = [LiquidBoundary(1, "outflow", 4, discharge=20.0), LINES[3]]
    assert lake.imbalance(cfg, balanced, 20.0) is None


def test_the_outlets_of_another_situation(tmp_path):
    """Where no line holds the level, the outlets release the inflow of the situation; beside a spillway, they keep their discharge."""
    from types import SimpleNamespace

    from axqua import validation

    flood = SimpleNamespace(name="flood", inflows={}, prescribed_flowrate=40.0, prescribed_elevation=None)
    text = "PRESCRIBED FLOWRATES : 0.;0.\nPRESCRIBED ELEVATIONS : 0.;0.\n"
    cfg, *_ = _build(_dam(tmp_path / "closed", [("turbine", 15.0, None, 10, 40), ("gate", 5.0, None, 60, 90)], boundaries_extra=ALL))
    _, total, notes, flow, _ = validation.with_boundaries_of(cfg, flood, text, tmp_path)
    assert total == 40.0 and sorted(float(v) for v in flow.split(";")) == [-30.0, -10.0, 40.0] and "release the inflow" in notes[0]
    cfg, *_ = _build(_dam(tmp_path / "spillway", [("turbine", 15.0, "discharge", 10, 40), ("spillway", None, None, 60, 90)]))
    flood.prescribed_elevation = 103.2
    _, _, notes, flow, level = validation.with_boundaries_of(cfg, flood, text, tmp_path)
    assert sorted(float(v) for v in flow.split(";")) == [-15.0, 0.0, 40.0] and "103.2" in level and "keep that of the case" in notes[0]
