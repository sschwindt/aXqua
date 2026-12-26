"""The evaluations of a case (axqua eco), the series of discharges and the restoration variants."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from axqua import ecocli
from axqua.config import load_config
from axqua.core.errors import ConfigError
from axqua.ecohydraulics import evaluation, measures
from axqua.solvers.telemac import discharge_series
from test_ecohydraulics import _flow
from test_validation import built  # noqa: F401 - the fixture of a built case

gpd = pytest.importorskip("geopandas")
shapely = pytest.importorskip("shapely")

# ------------------------------------------------------- the series of discharges


@pytest.fixture
def series(built, monkeypatch):  # noqa: F811
    """A built case whose runs are a stand-in: TELEMAC's result is a file, its balance the next of a list."""
    from axqua import bayescal

    built.model_path(built.cas_file).write_text(built.model_path(built.cas_file).read_text() + "PREVIOUS COMPUTATION FILE : initial-conditions.slf\nINITIAL TIME SET TO ZERO : YES\n")
    for name in (built.results_slf, built.geometry_slf):
        built.model_path(name).write_bytes(b"case")
    monkeypatch.setattr(bayescal, "_steady_result", lambda cfg: None)
    monkeypatch.setattr(bayescal, "calibration_hotstart_duration", lambda cfg, q=None: 1000.0)
    monkeypatch.setattr(discharge_series, "outflow_level", lambda cfg, q: (100.0 + q / 10, "shifted"))
    balances: dict[str, list] = {}
    monkeypatch.setattr(discharge_series, "_balance", lambda cfg, cas: (balances.get(cas) or [0.0]).pop(0))
    runs = []

    def launch(cas, duration):
        text = built.model_path(cas).read_text()
        start = next(line.split(":")[1].strip() for line in text.splitlines() if line.startswith("PREVIOUS COMPUTATION FILE"))
        result = next(line.split(":")[1].strip() for line in text.splitlines() if line.startswith("RESULTS FILE"))
        runs.append((cas, built.model_path(start).read_bytes().decode(), next(line for line in text.splitlines() if line.startswith("PRESCRIBED ELEVATIONS"))))
        built.model_path(result).write_bytes(cas.encode())

    return built, launch, runs, balances


def test_every_discharge_starts_from_the_nearest_result(series):
    cfg, launch, runs, _ = series
    cfg.ecohydraulics.discharges = [10.0, 5.0, 2.4, 1.0]
    done = discharge_series.run_series(cfg, launch)
    assert [r.discharge for r in done] == [1.0, 2.4, 5.0, 10.0] and all(r.steady for r in done)
    assert [cas for cas, *_ in runs] == ["flow-5.cas", "flow-1.cas", "flow-10.cas"]          # the discharge of the case is the steady run itself
    assert [start for _, start, _ in runs] == ["case", "case", "flow-5.cas"]
    assert "100.5000" in runs[0][2] and done[2].notes[0] == "shifted"
    assert done[1].result == cfg.results_slf
    assert not list(Path(cfg.model_dir).glob("*-start.slf"))


def test_a_run_is_continued_until_it_is_steady_and_not_repeated(series):
    cfg, launch, runs, balances = series
    balances["flow-5.cas"] = [0.2, 0.05, 0.0]
    balances["flow-1.cas"] = [-0.3] * 9
    one, five = discharge_series.run_series(cfg, launch, discharges=[5.0, 1.0])
    assert five.steady and five.passes == 3 and [s for c, s, _ in runs if c == "flow-5.cas"] == ["case", "flow-5.cas", "flow-5.cas"]
    assert not one.steady and one.passes == discharge_series.MAX_PASSES and "drained at a rate of 30.00 %" in one.notes[-1]
    runs.clear()
    balances["flow-1.cas"] = [0.0]
    discharge_series.run_series(cfg, launch, discharges=[5.0, 1.0])
    assert [cas for cas, *_ in runs] == ["flow-1.cas"]                 # only what was not steady
    cfg.model_path(cfg.geometry_slf).write_bytes(b"another mesh")
    assert discharge_series.finished(cfg) == []


def test_the_series_is_a_job():
    from axqua.jobs.model import KIND_META, JobKind, parse_kind

    meta = KIND_META[JobKind.DISCHARGE_SERIES]
    assert meta.solver == "telemac" and meta.verb == "study" and parse_kind("flows") is JobKind.DISCHARGE_SERIES


def test_a_series_without_discharges_says_where_to_enter_them(series):
    with pytest.raises(ConfigError, match="names no discharges"):
        discharge_series.run_series(series[0], series[1])


# ------------------------------------------------------------------ evaluations


def _river(level: float, speed: float):
    """A channel of 4 m beside a bar of 0.6 m with a hollow, and a fast section."""
    def depth(x, y):
        bed = np.where(y <= 4, 0.0, 0.6) - np.where((abs(x - 40) <= 4) & (abs(y - 8) <= 1.5), 0.5, 0.0)
        return np.maximum(level - bed, 0.0)
    flow = _flow(depth, lambda x, y: np.where((x >= 20) & (x <= 23), speed, 0.1))
    flow.hops = np.minimum(np.rint(flow.x / 0.5), np.rint((60 - flow.x) / 0.5)).astype(int)
    return flow


@pytest.fixture
def river(built, monkeypatch):  # noqa: F811
    flows = {2.0: _river(0.5, 0.9), 5.0: _river(0.7, 1.2), 10.0: _river(1.0, 1.9)}
    monkeypatch.setattr(evaluation, "series", lambda cfg: flows)
    monkeypatch.setattr(evaluation, "roughness", lambda cfg, flow: np.full(len(flow.x), 0.05))
    eco = built.ecohydraulics
    eco.species, eco.reference_regime, eco.present_regime, eco.stranding_depth = ["brown trout (Swiss ranges)"], [2.0, 5.0], [2.0, 10.0], 0.15
    return built


def test_the_habitat_is_written_as_table_map_and_figure(river):
    data = evaluation.evaluate_habitat(river)
    out = Path(river.postprocessing_dir) / "ecohydraulics"
    assert {"habitat.csv", "habitat.png", "habitat.json", "habitat-regimes.csv", "habitat-brown-trout-swiss-ranges-adult.slf"} <= {p.name for p in out.iterdir()}
    assert len(data["stages"]) == 3 and len(data["regimes"]) == 3 and data["discharges"] == [2.0, 5.0, 10.0]
    assert any("lower limit" in note for note in data["notes"])
    from axqua.core.selafin import SelafinFile

    assert "Q 5 M3/S" in [name.strip() for name in SelafinFile(out / "habitat-brown-trout-swiss-ranges-adult.slf").var_names]


def test_the_pools_are_a_layer_with_their_discharge(river):
    data = evaluation.evaluate_stranding(river)
    layer = gpd.read_file(Path(river.postprocessing_dir) / "ecohydraulics" / "stranding-pools.gpkg")
    assert sorted(layer["Discharge (m3/s)"]) == [2.0, 5.0] and layer.contains(shapely.Point(40.1, 8.1)).all()
    assert data["pools"]["worst"] == 5.0 and data["fall"] is None and "unsteady simulation" in data["notes"][-1]


def test_the_way_upstream_at_every_discharge(river):
    river.ecohydraulics.fish_length, river.ecohydraulics.fish_region = 0.25, "grayling region"
    data = evaluation.evaluate_passage(river)
    assert data["passable"]["mean flow"] == [2.0, 5.0] and "outflow to the inflow" in data["notes"][0]
    assert [r["within the limits of the grayling region"] for r in data["rows"] if r["fish swims in the"] == "mean flow"] == ["yes", "yes", "no"]
    layers = Path(river.postprocessing_dir) / "ecohydraulics" / "passage.gpkg"
    assert set(gpd.read_file(layers, layer="routes")["Discharge (m3/s)"]) == {2.0, 5.0, 10.0}
    json.loads((layers.with_name("passage.json")).read_text())          # no infinity in it


def test_the_routes_follow_the_lines_of_the_user(river, tmp_path):
    layer = tmp_path / "lines.gpkg"
    lines = gpd.GeoDataFrame({"Role": ["Start", "target"]}, geometry=[shapely.LineString([(50, 0), (50, 4)]), shapely.LineString([(30, 0), (30, 4)])], crs=25832)
    lines.to_file(layer, driver="GPKG")
    river.ecohydraulics.route_lines = layer
    data = evaluation.evaluate_passage(river)
    assert data["passable"]["mean flow"] == [2.0, 5.0, 10.0] and data["rows"][0]["length of the route [m]"] == pytest.approx(20.0)
    lines.assign(Role=["start", "somewhere"]).to_file(layer, driver="GPKG")
    with pytest.raises(ConfigError, match="no line with the role target"):
        evaluation.evaluate_passage(river)


def test_a_gauge_record_is_read_with_its_header(tmp_path):
    table = tmp_path / "gauge.csv"
    table.write_text("Quelle:;LfU\nDatum;Abfluss [m3/s];Status\n2024-05-01 00:00;43,3;Geprueft\n2024-05-02 00:00;40,1;Geprueft\n", encoding="utf-8-sig")
    dates, flow = evaluation.read_flow_record(table)
    assert list(flow) == [43.3, 40.1] and dates.iloc[1].day == 2
    table.write_text("date,discharge\n01.06.2024,4.5\n02.06.2024,\n", encoding="utf-8")
    assert list(evaluation.read_flow_record(table)[1]) == [4.5]


# ------------------------------------------------------------------ restoration


@pytest.fixture
def terrain(tmp_path):
    """A plain at 100 m, 100 m by 100 m in cells of 0.5 m."""
    rasterio = pytest.importorskip("rasterio")
    path = tmp_path / "dem.tif"
    with rasterio.open(path, "w", driver="GTiff", width=200, height=200, count=1, dtype="float32", crs="EPSG:25832", transform=rasterio.transform.from_origin(0, 100, 0.5, 0.5), nodata=-9999.0) as target:
        target.write(np.full((200, 200), 100.0, dtype="float32"), 1)
    return path


def _layer(path: Path, **columns) -> Path:
    gpd.GeoDataFrame({name: [value] for name, value in columns.items()}, geometry=[shapely.box(40, 40, 60, 60)], crs=25832).to_file(path, driver="GPKG")
    return path


def _read(path: Path) -> np.ndarray:
    import rasterio

    with rasterio.open(path) as source:
        return source.read(1)


def test_a_bank_of_gravel_runs_out_with_its_slope(terrain, tmp_path):
    """1 m of gravel on 20 m x 20 m with slopes of 1:2: 400 m3, the four slopes 80 m3, the corners pi/3 * 2^2 m3."""
    layer = _layer(tmp_path / "m.gpkg", **{"Change (m)": 1.0, "Slope 1:n": 2.0, "Name": "gravel bank"})
    done = measures.apply_measures(terrain, measures.read_measures(layer, 25832), 25832, tmp_path / "new.tif")
    new = _read(tmp_path / "new.tif")
    assert done[0]["name"] == "gravel bank" and done[0]["area"] == pytest.approx(400) and done[0]["excavation"] == 0
    assert done[0]["fill"] == pytest.approx(400 + 80 + np.pi / 3 * 4, rel=0.06)
    assert new[100, 100] == pytest.approx(101.0) and new[100, 121] == pytest.approx(100.5, abs=0.01) and new[100, 130] == pytest.approx(100.0)


def test_a_side_channel_is_dug_to_its_level(terrain, tmp_path):
    layer = _layer(tmp_path / "m.gpkg", **{"Level (m)": 98.0})
    done = measures.apply_measures(terrain, measures.read_measures(layer, 25832), 25832, tmp_path / "new.tif")
    new = _read(tmp_path / "new.tif")
    assert new.min() == pytest.approx(98.0) and done[0]["fill"] == 0.0 and done[0]["excavation"] > 800
    assert new[100, 125] == pytest.approx(99.0, abs=0.01)                  # 3 m beside it at 1:3
    assert _read(terrain).min() == 100.0                                    # the original stays


def test_a_measure_beside_the_terrain_is_refused_without_a_trace(terrain, tmp_path):
    layer = tmp_path / "m.gpkg"
    gpd.GeoDataFrame({"Change (m)": [1.0]}, geometry=[shapely.box(500, 500, 510, 510)], crs=25832).to_file(layer, driver="GPKG")
    with pytest.raises(ConfigError, match="lies outside of the terrain model"):
        measures.apply_measures(terrain, measures.read_measures(layer, 25832), 25832, tmp_path / "new" / "new.tif")
    assert not list((tmp_path / "new").iterdir())


@pytest.mark.parametrize("columns, message", [({"Name": "x"}, "either a change or a level"), ({"Change (m)": 1.0, "Level (m)": 99.0}, "either a change or a level"), ({"Change (m)": 1.0, "Slope 1:n": -1.0}, "slope of measure 1 is negative")])
def test_a_measure_without_a_clear_height_is_refused(tmp_path, columns, message):
    with pytest.raises(ConfigError, match=message):
        measures.read_measures(_layer(tmp_path / "m.gpkg", **columns), 25832)


def test_the_variant_is_a_case_of_its_own(built, terrain, tmp_path):  # noqa: F811
    case = Path(built.config_dir) / "case-config.yml"
    case.write_text(case.read_text() + "calibration:\n  prior_samples: 100\n", encoding="utf-8")
    layer = _layer(tmp_path / "m.gpkg", **{"Change (m)": 0.5, "Grain size (mm)": 32.0})
    data = measures.new_variant(case, "Gravel bank", layer)
    new = load_config(data["case"])
    assert Path(data["case"]).name == "case-config-gravel-bank.axq-case" and new.ecohydraulics.variant_of == "case-config.yml"
    assert Path(new.model_dir) != Path(built.model_dir) and Path(new.geodata.dem_initial).name == "dem-gravel-bank.tif"
    assert "calibration" not in new.declared_blocks and data["fill"] > 200
    assert evaluation.grain_sizes(new, _flow(0.5, 0.1, nx=201, ny=201))[201 * 100 + 100] == 32.0
    with pytest.raises(ConfigError, match="exists already"):
        measures.new_variant(case, "gravel bank", layer)


def test_the_grain_that_begins_to_move():
    """35.8 N/m2 move 47 mm: 0.047 * 1650 * 9.81 * d."""
    assert measures.stable_grain(np.array([0.047 * 1650 * 9.81 * 0.047]))[0] == pytest.approx(47.0)


# ------------------------------------------------------------------ the command


def test_the_command_knows_the_fish_without_a_case(capsys):
    assert ecocli.run_eco(["info", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert "brown trout/adult" in {s["key"] for s in data["stages"]} and data["regions"]["barbel region"]["min_depth"] == 0.35


def test_the_hydrograph_of_an_event_is_an_inflow_series(built, capsys):  # noqa: F811
    from axqua.hydraulics import read_inflow

    case = Path(built.config_dir) / "case-config.yml"
    assert ecocli.run_eco(["event", str(case), "--base", "5", "--peak", "45", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    series = read_inflow(Path(data["file"]), steady=False)
    assert max(series.discharge) == 45.0 and data["fall_rate"] == pytest.approx(40 / 15)
    assert ecocli.run_eco(["event", str(case), "--json"]) != 0
    assert "low and its high discharge" in json.loads(capsys.readouterr().out)["error"]["message"]


def test_the_form_offers_what_the_evaluation_knows():
    from axqua.core.schema_meta import CURATED
    from axqua.ecohydraulics.fish import FATIGUE, REGIONS, SWIMMERS
    from axqua.ecohydraulics.habitat import COMBINATIONS

    offered = {name: tuple(CURATED[f"ecohydraulics.{name}"]["choices"]) for name in ("fish", "fish_region", "combine", "fish_share")}
    assert offered == {"fish": tuple(SWIMMERS), "fish_region": ("", *REGIONS), "combine": COMBINATIONS, "fish_share": tuple(FATIGUE["pike"][1])}
