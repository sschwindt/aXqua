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


def test_a_corrected_outflow_level_repeats_its_discharge_only(series):
    cfg, launch, runs, _ = series
    eco = cfg.ecohydraulics
    eco.discharges, eco.outflow_levels = [5.0, 10.0], [101.0, 102.0]
    done = discharge_series.run_series(cfg, launch)
    assert [r.level for r in done] == [101.0, 102.0] and all(r.given for r in done) and "101.0000" in runs[0][2]
    runs.clear()
    eco.outflow_levels = [103.0, 102.0]
    assert [r.discharge for r in discharge_series.finished(cfg)] == [10.0] and discharge_series.out_of_date(cfg) == [5.0]
    discharge_series.run_series(cfg, launch, discharges=[5.0])               # a job that names the discharge takes the level of the case too
    assert [cas for cas, *_ in runs] == ["flow-5.cas"] and "103.0000" in runs[0][2]
    eco.outflow_levels = []                                                  # without a level of the user, the derived one counts
    assert discharge_series.finished(cfg) == []


def test_the_steady_run_of_the_case_needs_its_level(series):
    cfg, launch, runs, _ = series
    own = float(cfg.boundaries.prescribed_elevation)
    cfg.ecohydraulics.discharges, cfg.ecohydraulics.outflow_levels = [2.4], [own + 0.5]
    assert discharge_series.run_series(cfg, launch)[0].result != cfg.results_slf and len(runs) == 1
    cfg.ecohydraulics.outflow_levels = [own]
    assert discharge_series.run_series(cfg, launch)[0].result == cfg.results_slf and len(runs) == 1


def test_a_changed_rating_curve_makes_the_series_out_of_date(series, tmp_path):
    cfg, launch, *_ = series
    discharge_series.run_series(cfg, launch, discharges=[5.0])
    cfg.boundaries.stage_discharge = tmp_path / "curve.csv"
    cfg.boundaries.stage_discharge.write_text("Q,WSE\n1,100\n")
    assert discharge_series.finished(cfg) == []


def test_a_run_that_fails_leaves_no_result(series):
    """TELEMAC writes its result even where a velocity leaves the limits."""
    cfg, launch, runs, balances = series
    balances["flow-5.cas"] = [0.3] * 9
    discharge_series.run_series(cfg, launch, discharges=[5.0, 1.0])

    def blow_up(cas, duration):
        launch(cas, duration)
        raise RuntimeError("LIMIT VALUES TRESPASSED")

    with pytest.raises(RuntimeError):
        discharge_series.run_series(cfg, blow_up, discharges=[5.0, 1.0])
    assert [run.discharge for run in discharge_series.finished(cfg)] == [1.0] and not cfg.model_path("r2d-flow-5.slf").exists()
    assert not list(Path(cfg.model_dir).glob("*-start.slf"))
    discharge_series.run_series(cfg, launch, discharges=[5.0])
    assert [run.discharge for run in discharge_series.finished(cfg)] == [1.0, 5.0]


def test_a_continued_run_keeps_its_calibrated_outflow_level(series, monkeypatch):
    """The routine raises the level from that of the rating over 600 s. A run that starts from a raised level must not begin at the old one."""
    from axqua.solvers.telemac import outflow_offset

    cfg, launch, runs, balances = series
    cfg.boundaries.outflow_condition = "elevation"
    monkeypatch.setattr(discharge_series, "_parameters", lambda cfg: {"f.OUTFLOW_OFFSET": 1.31})
    balances["flow-5.cas"], ramps = [0.2, 0.0], []

    def look(cas, duration):
        folder = next(line.split(":")[1].strip().strip("'") for line in cfg.model_path(cas).read_text().splitlines() if line.startswith("FORTRAN FILE"))
        text = (cfg.model_path(folder) / outflow_offset.FILE).read_text()
        assert "OUTFLOW_OFFSET = 1.31" in text
        ramps.append((cas, next(line.split("=")[1].strip() for line in text.splitlines() if line.strip().startswith("OUTFLOW_RAMP ="))))
        launch(cas, duration)

    discharge_series.run_series(cfg, look, discharges=[5.0, 10.0])
    assert ramps == [("flow-5.cas", "600D0"), ("flow-5.cas", "1.D-3"), ("flow-10.cas", "1.D-3")]


def test_the_discharge_of_the_case_may_be_the_mean_of_its_inflow(series, tmp_path):
    from axqua import bayescal

    cfg, launch, runs, _ = series
    cfg.boundaries.prescribed_flowrate = None
    cfg.model_path(cfg.liquid_boundaries_json).write_text(json.dumps([{"index": 1, "kind": "inflow", "n_nodes": 12, "discharge": None}, {"index": 2, "kind": "outflow", "n_nodes": 15, "discharge": None}]))
    cfg.boundaries.inflow = tmp_path / "gauge.csv"
    cfg.boundaries.inflow.write_text("time_s,discharge\n0,2\n3600,4\n")
    assert bayescal.case_discharge(cfg) == 3.0
    assert [run.discharge for run in discharge_series.run_series(cfg, launch, discharges=[3.0, 6.0])] == [3.0, 6.0] and len(runs) == 1
    cfg.boundaries.inflow = None
    with pytest.raises(ConfigError, match="names no steady discharge"):
        discharge_series.run_series(cfg, launch, discharges=[6.0])


def test_wrong_entries_are_named_before_anything_runs(series, capsys):
    cfg, launch, runs, _ = series
    cfg.ecohydraulics.discharges, cfg.ecohydraulics.outflow_levels = [1.0, 2.0, 5.0], [100.0, 101.0]
    with pytest.raises(ConfigError, match="names 2 levels for 3 discharges") as caught:
        discharge_series.run_series(cfg, launch)
    assert caught.value.subject == "ecohydraulics.outflow_levels" and not runs
    case = Path(cfg.config_dir) / "case-config.yml"
    case.write_text(case.read_text() + "ecohydraulics:\n  fish: salmon\n", encoding="utf-8")
    assert ecocli.run_eco(["passage", str(case), "--json"]) != 0
    error = json.loads(capsys.readouterr().out)["error"]
    assert "brown trout, grayling" in error["message"] and error["subject"] == "ecohydraulics.fish"
    assert ecocli.run_eco(["info", str(case), "--json"]) == 0                # the window has to open, or nobody can mend it


def test_every_discharge_has_its_own_sediment_and_starts_on_the_built_bed(series):
    """TELEMAC with GAIA takes the bed of the file it continues from, and GAIA would write every run into the result of the case."""
    from axqua.core.selafin import read_slf, write_geometry, write_initial_state

    cfg = series[0]
    cfg.morphodynamics.enabled = True
    x, y, triangles = np.array([0.0, 1.0, 0.0]), np.array([0.0, 0.0, 1.0]), np.array([[0, 1, 2]])
    write_geometry(cfg.model_path(cfg.geometry_slf), x, y, triangles + 1, np.array([1, 2, 3]), np.array([10.0, 10.0, 11.5]))
    source = Path(cfg.model_dir) / cfg.results_slf
    write_initial_state(source, x, y, triangles + 1, np.array([1, 2, 3]), np.array([1.0, 0.5, 0.0]), velocity_u=np.array([0.3, 0.2, 0.0]), bottom=np.array([10.2, 9.9, 11.5]))
    cfg.model_path(cfg.cas_file).write_text(cfg.model_path(cfg.cas_file).read_text() + f"COUPLING WITH : 'GAIA'\nGAIA STEERING FILE : {cfg.gaia_cas}\n")
    cfg.model_path(cfg.gaia_cas).write_text("GEOMETRY FILE : geometry.slf\nRESULTS FILE : rgaia.slf\n")
    seen = {}

    def look(cas, duration):
        text = cfg.model_path(cas).read_text()
        start = next(line.split(":")[1].strip() for line in text.splitlines() if line.startswith("PREVIOUS COMPUTATION FILE"))
        seen["mesh"] = read_slf(Path(cfg.model_dir) / start)["ikle"].tolist()
        seen["start"] = read_slf(Path(cfg.model_dir) / start)["values"]
        cfg.model_path("r2d-flow-5.slf").write_bytes(b"result")

    discharge_series.run_series(cfg, look, discharges=[5.0])
    assert seen["mesh"] == triangles.tolist()
    assert seen["start"]["BOTTOM"] == pytest.approx([10.0, 10.0, 11.5]) and seen["start"]["WATER DEPTH"] == pytest.approx([1.2, 0.4, 0.0])       # the same water level
    assert "GAIA STEERING FILE : gaia-flow-5.cas" in cfg.model_path("flow-5.cas").read_text()
    assert "RESULTS FILE : rgaia-flow-5.slf" in cfg.model_path("gaia-flow-5.cas").read_text() and "rgaia.slf" in cfg.model_path(cfg.gaia_cas).read_text()


def test_the_level_at_another_discharge_follows_the_section_of_the_terrain(built, monkeypatch):  # noqa: F811
    from axqua import hydraulics, workflow

    asked = []
    monkeypatch.setattr(workflow, "synthesize_rating_if_missing", lambda cfg, q: asked.append(cfg.boundaries.rating_method) or cfg.boundaries.stage_discharge)
    monkeypatch.setattr(hydraulics, "resolve_outflow_wse", lambda cfg, q: q / 10)
    level, note = discharge_series.outflow_level(built, 5.0)
    assert set(asked) == {"section"} and level == pytest.approx(built.boundaries.prescribed_elevation + 0.26) and "+0.26 m" in note

    def no_section(cfg, q):
        if cfg.boundaries.rating_method == "section":
            raise ValueError("no Nikuradse ks")
    monkeypatch.setattr(workflow, "synthesize_rating_if_missing", no_section)
    assert discharge_series.outflow_level(built, 5.0)[0] == pytest.approx(level)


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
    def bed(x, y):
        return np.where(y <= 4, 0.0, 0.6) - np.where((abs(x - 40) <= 4) & (abs(y - 8) <= 1.5), 0.5, 0.0)
    flow = _flow(lambda x, y: np.maximum(level - bed(x, y), 0.0), lambda x, y: np.where((x >= 20) & (x <= 23), speed, 0.1))
    flow.bed = bed(flow.x, flow.y)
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

    assert (SelafinFile(out / "habitat-brown-trout-swiss-ranges-adult.slf").ikle == _river(0.5, 0.9).triangles).all()       # QGIS draws these triangles
    assert "Q 5 M3/S" in [name.strip() for name in SelafinFile(out / "habitat-brown-trout-swiss-ranges-adult.slf").var_names]


def test_a_regime_that_passes_a_dip_is_not_praised(built, monkeypatch):  # noqa: F811
    """The sample reach of River Architect: the habitat has a dip between two discharges, and a regime from one side of it to the other looks better than one that ends in it."""
    speeds = {2.0: lambda x, y: np.where(x < 30, 0.2, 1.5), 5.0: 1.5, 10.0: lambda x, y: np.where(x > 25, 0.2, 1.5)}
    monkeypatch.setattr(evaluation, "series", lambda cfg: {q: _flow(0.5, u) for q, u in speeds.items()})
    eco = built.ecohydraulics
    eco.species, eco.reference_regime, eco.present_regime = ["brown trout (Swiss ranges)/adult"], [2.0, 5.0], [2.0, 10.0]
    data = evaluation.evaluate_habitat(built)
    change = data["regimes"][0]
    assert change["present"] > 200 and change["between"] == 0.0 and change["between_at"] == 5.0 and change["lasting_present"] == 0.0
    assert any("too favorable here" in note and "0 m2 at 5 m3/s" in note for note in data["notes"])
    eco.present_regime = [2.0, 4.0]                                          # only one simulated discharge in between
    assert not any("too favorable" in note for note in evaluation.evaluate_habitat(built)["notes"])
    assert "same place" not in " ".join(ecocli._lines("habitat", evaluation.evaluate_habitat(built)))


def test_a_calibrated_case_is_not_judged_by_its_uncalibrated_run(built, monkeypatch):  # noqa: F811
    from axqua import bayescal

    monkeypatch.setattr(bayescal, "case_discharge", lambda cfg: 2.4)
    monkeypatch.setattr(evaluation, "load_field", lambda cfg, name=None: name)
    built.model_path(built.results_slf).write_bytes(b"case")
    assert list(evaluation.series(built)) == [2.4] and evaluation.left_out(built) == []
    record = discharge_series.record_path(built)
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps({"signature": "of before", "runs": [{"discharge": 5.0, "result": built.results_slf}]}))
    assert list(evaluation.series(built)) == [2.4] and "Not evaluated: 5 m3/s" in evaluation.left_out(built)[0]
    monkeypatch.setattr(discharge_series, "_parameters", lambda cfg: {"zone1": 0.1})
    with pytest.raises(ConfigError, match="from before the last build, calibration"):
        evaluation.series(built)
    record.unlink()
    with pytest.raises(ConfigError, match="no discharge was simulated with the calibrated values"):
        evaluation.series(built)


def _event_result(cfg, flow, levels, bed) -> Path:
    """An unsteady result with one printout per minute."""
    from axqua.core import selafin

    path = Path(cfg.model_path(cfg.results_unsteady_slf))
    depth = lambda level: [("WATER DEPTH", "M", np.maximum(level - bed, 0.0))]  # noqa: E731
    selafin._write_selafin(path, flow.x, flow.y, flow.triangles + 1, np.ones(len(flow.x), dtype=int), depth(levels[0]), title="event", date=(2026, 1, 1, 0, 0, 0), double_precision=True)
    for i, level in enumerate(levels[1:], start=1):
        selafin.append_frame(path, 60.0 * i, depth(level))
    return path


def test_an_event_that_cannot_be_read_does_not_hold_back_the_pools(river):
    flow = evaluation.series(river)[2.0]
    levels, bed = np.linspace(1.0, 0.5, 21), np.where(flow.y <= 4, 0.0, 0.6)
    _event_result(river, flow, levels, bed)
    data = evaluation.evaluate_stranding(river)
    assert data["fall"]["rate"] == pytest.approx(2.5) and not any("outflow level" in note for note in data["notes"])
    liquid = Path(river.model_path(river.liquid_boundaries_file))
    liquid.write_text("# made\nT Q(1) SL(2)\ns m3/s m\n0 5 100.0\n900 45 100.0\n")
    assert "stayed at 100.00 m during the event" in evaluation.evaluate_stranding(river)["notes"][-1]
    liquid.write_text("# made\nT Q(1) SL(2)\ns m3/s m\n0 5 100.0\n900 45 100.9\n")
    assert not any("stayed at" in note for note in evaluation.evaluate_stranding(river)["notes"])
    _event_result(river, flow, levels[::-1], bed)
    data = evaluation.evaluate_stranding(river)
    assert data["pools"]["count"] == 2 and data["fall"] is None and "does not fall" in data["notes"][-1]
    with pytest.raises(ConfigError, match="does not fall"):                 # a result that is named has to be right
        evaluation.evaluate_stranding(river, result=river.results_unsteady_slf)


def test_the_ends_of_the_model_are_not_evaluated(river, tmp_path):
    """The user's rule: never evaluate the model close to its boundaries. A made-up river without a hollow had pools beside its inflow line only."""
    flow = evaluation.series(river)[2.0]
    assert evaluation.boundary_rows(flow) == 15                              # 60 rows from the middle to an end
    inside = evaluation.inside_area(river, flow)
    assert flow.x[inside].min() == 7.5 and flow.x[inside].max() == 52.5
    data = evaluation.evaluate_habitat(river)
    assert data["stages"][0]["wetted"][0] == pytest.approx(45.5 * 4.25 + 8.5 * 3.5, rel=0.01) and any("15 rows of mesh nodes" in note for note in data["notes"])
    assert any("15 rows of mesh nodes" in note for note in evaluation.evaluate_stranding(river)["notes"])
    river.ecohydraulics.area = tmp_path / "area.gpkg"
    gpd.GeoDataFrame(geometry=[shapely.box(0, 0, 20, 10)], crs=25832).to_file(river.ecohydraulics.area, driver="GPKG")
    inside = evaluation.inside_area(river, flow)
    assert flow.x[inside].min() == 7.5 and flow.x[inside].max() == 19.5
    gpd.GeoDataFrame(geometry=[shapely.box(0, 0, 5, 10)], crs=25832).to_file(river.ecohydraulics.area, driver="GPKG")
    with pytest.raises(ConfigError, match="within 15 mesh nodes of an inflow or outflow"):
        evaluation.inside_area(river, flow)
    flow.hops = None                                                         # a result without its boundaries
    assert evaluation.boundary_rows(flow) == 0


def test_an_event_without_the_calibrated_values_is_named(river, monkeypatch):
    flow = evaluation.series(river)[2.0]
    _event_result(river, flow, np.linspace(1.0, 0.5, 21), np.where(flow.y <= 4, 0.0, 0.6))
    steering = river.model_path(river.unsteady_cas_file)
    steering.write_text("TITLE : 'event'\n")
    said = lambda: " ".join(evaluation.evaluate_stranding(river)["notes"])  # noqa: E731
    assert "calibrated values" not in said()
    monkeypatch.setattr(discharge_series, "_parameters", lambda cfg: {"zone4": 0.28, "f.OUTFLOW_OFFSET": 0.5})
    assert "without the calibrated values" in said()
    steering.write_text("TITLE : 'event'\n/ calibrated value: zone4 = 0.28\n/ calibrated value: f.OUTFLOW_OFFSET = 0.5\n")
    assert "calibrated values" not in said()
    steering.write_text("TITLE : 'event'\n/ calibrated value: zone4 = 0.2\n/ calibrated value: f.OUTFLOW_OFFSET = 0.5\n")
    assert "with other calibrated values" in said()


def test_the_fish_near_the_bed_meets_the_calibrated_roughness(built, monkeypatch):  # noqa: F811
    from axqua.core.selafin import write_geometry

    flow = _flow(0.5, 1.0, nx=5, ny=3)
    zone = np.where(flow.x < 1.0, 4, 6)
    write_geometry(built.model_path(built.geometry_slf), flow.x, flow.y, flow.triangles + 1, np.zeros(len(zone), dtype=int), np.zeros(len(zone)), friction_id=zone)
    assert evaluation.roughness(built, flow) == pytest.approx(np.where(zone == 4, 0.05, 0.5))              # no BOTTOM FRICTION is needed: zones by MATID have none
    monkeypatch.setattr(discharge_series, "_parameters", lambda cfg: {"zone4": 0.3})
    assert evaluation.roughness(built, flow) == pytest.approx(np.where(zone == 4, 0.3, 0.5))
    table = built.model_path(built.friction_tbl)
    table.write_text(table.read_text().replace("6\tNIKU\t0.5000", "6\tMANN\t0.0300"))
    assert evaluation.roughness(built, flow)[zone == 6] == pytest.approx((0.03 / 0.0474) ** 6)
    table.write_text(table.read_text().replace("6\tMANN\t0.0300", "6\tCHEZ\t40.0"))
    assert evaluation.roughness(built, flow) is None


def test_without_a_roughness_height_only_the_mean_flow_is_judged(river, monkeypatch):
    monkeypatch.setattr(evaluation, "roughness", lambda cfg, flow: None)
    data = evaluation.evaluate_passage(river)
    assert set(data["passable"]) == {"mean flow"} and "no roughness height" in data["notes"][-1]


def test_the_area_limits_the_map_of_the_pools_too(river, tmp_path):
    from axqua.core.selafin import SelafinFile

    river.ecohydraulics.area = tmp_path / "area.gpkg"
    gpd.GeoDataFrame(geometry=[shapely.box(0, 0, 20, 10)], crs=25832).to_file(river.ecohydraulics.area, driver="GPKG")
    assert evaluation.evaluate_stranding(river)["pools"]["count"] == 0
    result = SelafinFile(Path(river.postprocessing_dir) / "ecohydraulics" / "stranding.slf")
    assert max(result.frame(0)["CUT OFF AT"]) == 0.0


def test_a_tributary_is_not_the_way_upstream(river):
    """A side stream enters half way, below a ramp that no trout climbs."""
    flow = _flow(0.5, lambda x, y: np.where((x >= 20) & (x <= 23), 2.5, 0.3))
    inflow, outflow, side = flow.x == 0, flow.x == 60, (flow.y == 10) & (abs(flow.x - 35) <= 2)
    from scipy.sparse.csgraph import dijkstra

    flow.hops = dijkstra(flow.neighbors().astype(float), indices=np.flatnonzero(inflow | outflow | side), min_only=True, unweighted=True).astype(int)
    sections = [{"nodes": np.flatnonzero(side), "discharge": 0.2}, {"nodes": np.flatnonzero(outflow), "discharge": -3.2}, {"nodes": np.flatnonzero(inflow), "discharge": 3.0}]
    flow.open_sections = lambda: sections
    start, target, words = evaluation.ends(river, flow)
    assert flow.x[start].min() > 45 and flow.x[target].max() < 20
    assert "the outflow to the main one of the 2 inflows (94 % of the water)" in words and "m inside of it" in words


def test_a_result_with_rounded_coordinates_takes_those_of_the_geometry(tmp_path):
    from axqua.core.selafin import _write_selafin, write_geometry

    flow = _flow(0.5, 1.0, nx=21, ny=5, size=0.2)
    x, y, edge = flow.x + 600000.0, flow.y + 5400000.0, np.ones(len(flow.x), dtype=int)
    variables = [(name, unit, np.full(len(x), value)) for name, unit, value in (("VELOCITY U", "M/S", 1.0), ("VELOCITY V", "M/S", 0.0), ("WATER DEPTH", "M", 0.5))]
    path = _write_selafin(tmp_path / "r2d.slf", x, y, flow.triangles + 1, edge, variables, title="result", date=(2026, 1, 1, 0, 0, 0), double_precision=False)
    with pytest.raises(ConfigError, match="rounded to 0.5 m") as caught:
        evaluation.read_view(path)
    assert "Put the file geometry.slf" in caught.value.remedy
    write_geometry(tmp_path / "geometry.slf", x, y, flow.triangles, edge, np.zeros(len(x)))
    assert np.abs(evaluation.read_view(path).y - y).max() < 1e-6
    _write_selafin(path, x, y, flow.triangles + 1, edge, variables, title="result", date=(2026, 1, 1, 0, 0, 0), double_precision=True)
    (tmp_path / "geometry.slf").unlink()
    assert np.abs(evaluation.read_view(path).y - y).max() < 1e-6


def test_the_pools_are_a_layer_with_their_discharge(river):
    data = evaluation.evaluate_stranding(river)
    layer = gpd.read_file(Path(river.postprocessing_dir) / "ecohydraulics" / "stranding-pools.gpkg")
    assert sorted(layer["Discharge (m3/s)"]) == [2.0, 5.0] and layer.contains(shapely.Point(40.1, 8.1)).all()
    assert data["pools"]["worst"] == 5.0 and data["fall"] is None and "unsteady simulation" in data["notes"][-1]


def test_a_place_behind_fast_water_is_named_separately(river, monkeypatch, capsys):
    from test_ecohydraulics import _behind_a_jet

    flows = {5.0: _behind_a_jet(2.0, 0.05), 2.0: _behind_a_jet(0.1, 0.05, 0.4)}
    monkeypatch.setattr(evaluation, "series", lambda cfg: flows)
    data = evaluation.evaluate_stranding(river)
    row = data["pools"]["rows"][0]
    assert row["pools"] == 0 and row["of it behind fast water [m2]"] == row["area cut off [m2]"] > 250              # without the ends of the model
    assert "0 pool(s), 0 m2 cut off, and" in ecocli._lines("stranding", data)[0] and "faster than 0.58 m/s" in ecocli._lines("stranding", data)[0]
    layer = gpd.read_file(Path(river.postprocessing_dir) / "ecohydraulics" / "stranding-pools.gpkg")
    assert set(layer["Cut off by"]) == {"fast water"}
    river.ecohydraulics.stranding_speed = 0.0                                # the flow is not considered
    assert evaluation.evaluate_stranding(river)["pools"]["count"] == 0
    river.ecohydraulics.stranding_speed = -1.0
    with pytest.raises(ValueError, match="stranding_speed is a speed"):
        river.ecohydraulics.validate()


def test_the_speeds_of_young_trout_in_the_documentation():
    from axqua.ecohydraulics import fish

    text = (Path(__file__).parents[1] / "docs" / "usage" / "ecohydraulics.rst").read_text(encoding="utf-8")
    for length in (3, 5, 10, 15):
        swimmer = fish.Swimmer(fish.SWIMMERS["brown trout"][0], length / 100, 75)
        assert f"   * - {length} cm\n     - {swimmer.speed(10):.2f}\n     - {swimmer.speed(60):.2f}\n" in text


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


@pytest.mark.parametrize("text, expected", [
    ("2024-05-31;12,3\n2024-06-01;14,7\n", [12.3, 14.7]),                                   # no header: more commas than semicolons
    ("Pegel München, Isar, Abfluss, Tageswerte\n31.05.2024;12,3\n01.06.2024;1.214,7\n", [12.3, 1214.7]),
    ('"date","Q, daily"\n"2024-05-31","12,3"\n"2024-06-01","1,214.7"\n', [12.3, 1214.7]),
    ('date,Q\n2024-05-31 00:00:00,"1,214"\n', [1214.0]),
    ("2024-05-31\t12.3\n", [12.3])])
def test_the_columns_of_a_discharge_record_are_told_by_its_dates(tmp_path, text, expected):
    table = tmp_path / "gauge.csv"
    table.write_text(text, encoding="utf-8")
    dates, flow = evaluation.read_flow_record(table)
    assert list(flow) == expected and (dates.iloc[0].month, dates.iloc[0].day, dates.iloc[0].hour) == (5, 31, 0)


def test_a_single_value_is_a_list_of_one():
    from axqua.config import Ecohydraulics

    eco = Ecohydraulics(species="brown trout/adult", discharges=5, outflow_levels="101.2", reference_regime="2; 5")
    assert (eco.species, eco.discharges, eco.outflow_levels, eco.reference_regime) == (["brown trout/adult"], [5.0], [101.2], [2.0, 5.0])
    eco.validate()
    assert Ecohydraulics(discharges="2; 5; 7,5").discharges == [2.0, 5.0, 7.5] and Ecohydraulics(discharges="[2, 5, 7.5]").discharges == [2.0, 5.0, 7.5]       # as the window reads them
    with pytest.raises(ValueError, match="ecohydraulics.discharges is a list of numbers"):
        Ecohydraulics(discharges=["much"])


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


def test_a_level_leaves_no_wall_where_the_ground_beside_it_rises(tmp_path):
    """A terrace 10 m higher begins 2 m beside the measure: the slope of 1:3 runs into it until it is out."""
    rasterio = pytest.importorskip("rasterio")
    ground = np.full((200, 400), 100.0, dtype="float32")
    ground[:, 124:] = 110.0
    dem = tmp_path / "dem.tif"
    with rasterio.open(dem, "w", driver="GTiff", width=400, height=200, count=1, dtype="float32", crs="EPSG:25832", transform=rasterio.transform.from_origin(0, 100, 0.5, 0.5), nodata=-9999.0) as target:
        target.write(ground, 1)
    layer = _layer(tmp_path / "m.gpkg", **{"Level (m)": 99.5, "Slope 1:n": 3.0})
    measures.apply_measures(dem, measures.read_measures(layer, 25832), 25832, tmp_path / "new.tif")
    row = _read(tmp_path / "new.tif")[100]
    assert row[100] == pytest.approx(99.5) and row[130] == pytest.approx(99.5 + 5.5 / 3, abs=0.01) and row[-1] == 110.0
    assert np.abs(np.diff(row)).max() < 0.5                                 # the wall had 8.8 m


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


def test_the_variant_has_the_calibrated_values(built, terrain, tmp_path, monkeypatch):  # noqa: F811
    """Without the calibrated outflow level the variant would be a meter shallower at the outlet, whatever its measures do."""
    case = Path(built.config_dir) / "case-config.yml"
    layer = _layer(tmp_path / "m.gpkg", **{"Change (m)": 0.5})
    monkeypatch.setattr(discharge_series, "_parameters", lambda cfg: {"zone4": 0.28, "f.OUTFLOW_OFFSET": 1.31, "VELOCITY DIFFUSIVITY": 0.01})
    text = case.read_text()
    own = float(load_config(case).boundaries.prescribed_elevation)
    case.write_text(text + "ecohydraulics:\n  discharges: [2, 5]\n  outflow_levels: [100.0, 100.5]\nfriction:\n  zones: [{matid: 4, name: gravel, law: 5, coefficient: 0.05}, {matid: 6, name: trees, law: 5, coefficient: 0.5}]\n", encoding="utf-8")
    data = measures.new_variant(case, "fixed", layer)
    new = load_config(data["case"])
    assert new.boundaries.prescribed_elevation == pytest.approx(own + 1.31) and new.ecohydraulics.outflow_levels == pytest.approx([101.31, 101.81])
    assert [zone.coefficient for zone in new.friction.zones] == [0.28, 0.5]
    assert "calibrated outflow levels" in " ".join(data["values"]) and "VELOCITY DIFFUSIVITY is not part" in data["values"][-1]
    # a rating curve
    (case.parent / "curve.csv").write_text("Q,WSE\n1,100.0\n5,101.0\n")
    there = load_config(case)
    there.boundaries.outflow_condition, there.boundaries.stage_discharge = "stage_discharge", case.parent / "curve.csv"
    settings, zones, _ = measures._calibrated(there, tmp_path / "new")
    assert zones == {4: 0.28} and settings["boundaries.stage_discharge"].read_text() == "Q,WSE\n1,101.3100\n5,102.3100\n"
    # one that aXqua derives: it has the discharges of the case and reaches beyond the event
    from axqua import rating
    from axqua.hydraulics import read_rating_pairs

    monkeypatch.setattr(rating, "synthesize_outflow_rating", lambda cfg, points, *, out: out.write_text("Q,WSE\n" + "".join(f"{q},{100 + q / 10}\n" for q in points)))
    there.boundaries.stage_discharge, there.boundaries.inflow = None, case.parent / "event.csv"
    there.boundaries.inflow.write_text("time_s,discharge\n0,2\n900,45\n1800,2\n")
    q, level = read_rating_pairs(measures._calibrated(there, tmp_path / "new")[0]["boundaries.stage_discharge"])
    assert {2.0, 5.0} <= set(q) and q[-1] >= 45 and level == pytest.approx(101.31 + q / 10, abs=1e-3)


def test_the_comparison_takes_each_discharge_as_it_was_simulated(built, monkeypatch, tmp_path):  # noqa: F811
    """47.5 and 47.53 m3/s are the same discharge, and the habitat of the first is not read at the second, beyond the simulated range."""
    after = load_config(Path(built.config_dir) / "case-config.yml")
    after.ecohydraulics.variant_of, after.ecohydraulics.species = "case-config.yml", ["brown trout (Swiss ranges)/adult"]
    flows = {"before": {20.0: _flow(0.5, 0.2), 47.5: _flow(0.5, 0.2)}, "after": {20.0: _flow(0.5, 0.2), 47.53: _flow(0.5, lambda x, y: np.where(x < 30, 0.2, 2.5))}}
    monkeypatch.setattr(evaluation, "series", lambda cfg: flows["after" if cfg is after else "before"])
    monkeypatch.setattr(evaluation, "friction_zones", lambda cfg: {4: (5, 0.28 if cfg is after else 0.05)})
    monkeypatch.setattr(discharge_series, "_parameters", lambda cfg: {} if cfg is after else {"f.KF": 1e-3})
    data = measures.compare(after)
    assert data["discharges"] == [20.0, 47.53] and data["rows"][1]["change [%]"] == pytest.approx(-50, abs=2) and data["pools"]["before"]["discharges"] == [47.53, 20.0]
    assert "zone 4: 0.05 before, 0.28 after" in data["notes"][0] and "calibrated value of f.KF" in data["notes"][1]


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
