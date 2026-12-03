"""Calibration of the water temperature: the measured series, the nodes that stand for the
loggers, the fields the run writes and the files HydroBayesCal reads. No solver is involved."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from axqua import selafin
from axqua.config import Heat, _load_heat
from axqua.core import errors
from axqua.heat import observations
from axqua.solvers.telemac import heat, heat_calibration as hc

from test_unsteady import _cfg


# --------------------------------------------------------------------------- #
# measurements
# --------------------------------------------------------------------------- #

def test_two_sensors_of_a_logger_are_averaged_and_the_clock_is_shifted(tmp_path):
    path = tmp_path / "obs.csv"
    path.write_text("stone;position;datetime;temp_c\n"
                    "S1;top;18.03.2025 01:00;7,0\nS1;bottom;18.03.2025 01:00;8,0\n"
                    "S1;top;18.03.2025 02:00;9,0\n")
    table = observations.read_series(path, utc_offset=1.0)
    assert table["temperature"].tolist() == [7.5, 9.0]
    midnight = pd.Timestamp("2025-03-18").timestamp()
    assert table["seconds"].tolist() == [midnight, midnight + 3600.0]


def test_the_positions_come_from_a_table_or_a_layer(tmp_path):
    gpd = pytest.importorskip("geopandas")
    from shapely.geometry import Point

    path = tmp_path / "points.csv"
    path.write_text("id,x,y\nA,1.0,2.0\nB,3.0,4.0\n")
    assert observations.read_points(path)["x"].tolist() == [1.0, 3.0]
    layer = tmp_path / "points.gpkg"
    gpd.GeoDataFrame({"stone": ["A"]}, geometry=[Point(677000.0, 5268000.0)],
                     crs=25832).to_crs(4326).to_file(layer, driver="GPKG")
    back = observations.read_points(layer, 25832)
    assert back["x"][0] == pytest.approx(677000.0, abs=0.01)
    path.write_text("id,x,y\nA,1.0,2.0\nA,3.0,4.0\n")
    with pytest.raises(ValueError, match="more than one position for A"):
        observations.read_points(path)


def test_the_mean_is_the_one_of_the_interpolated_series():
    # three readings in the warm hour and one in each cold one: the plain mean is too high
    series = pd.DataFrame({"id": "A", "seconds": [0.0, 3600.0, 4200.0, 4800.0, 7200.0],
                           "temperature": [0.0, 10.0, 10.0, 10.0, 0.0]})
    row = observations.statistics(series, 0.0, 7200.0).iloc[0]
    assert row["mean"] == pytest.approx((5 * 3600 + 10 * 1200 + 5 * 2400) / 7200)
    assert (row["max"], row["min"], row["readings"]) == (10.0, 0.0, 5)


def test_a_logger_that_does_not_cover_the_window_is_left_out(caplog):
    t = np.arange(0.0, 36001.0, 600.0)
    short = t[t <= 18000.0]
    gap = t[(t <= 9000.0) | (t >= 18000.0)]
    series = pd.concat([pd.DataFrame({"id": name, "seconds": s, "temperature": 8.0})
                        for name, s in (("whole", t), ("short", short), ("gap", gap))])
    table = observations.statistics(series, 0.0, 36000.0)
    assert table["id"].tolist() == ["whole"]
    assert "short" in caplog.text and "gap" in caplog.text


# --------------------------------------------------------------------------- #
# settings
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("block, message", [
    ({"calibrate": {"albedo": [0.0, 0.1]}}, "unknown parameter 'albedo'"),
    ({"calibrate": {"wind_factor": [2.0, 1.0]}}, "smallest and the largest"),
    ({"calibrate": {"wind_factor": [-1.0, 1.0]}}, "cannot be negative"),
    ({"calibrate": {"bed_diffusivity": [1e-7, 1e-6]}}, "needs heat.bed_exchange"),
    ({"observation_error": 0.0}, "larger than 0"),
    ({"statistics_from": -1.0}, "hours after the start")])
def test_a_wrong_setting_is_refused(tmp_path, block, message):
    weather = tmp_path / "w.csv"
    weather.write_text("")
    h = _load_heat({"enabled": True, "weather": str(weather), **block}, tmp_path)
    with pytest.raises(ValueError, match=message):
        h.validate()


@pytest.mark.parametrize("remove, subject", [
    ("calibrate", "heat.calibrate"), ("statistics_from", "heat.statistics_from"),
    ("observations", "heat.observations"), ("observation_points", "heat.observation_points"),
    ("enabled", "heat.enabled")])
def test_what_is_missing_is_named(tmp_path, remove, subject):
    cfg = _cfg(tmp_path)
    cfg.heat = Heat(enabled=True, calibrate={"wind_factor": [0.5, 2.0]}, statistics_from=6.0,
                    observations=tmp_path / "o.csv", observation_points=tmp_path / "p.csv")
    hc.check(cfg)
    setattr(cfg.heat, remove, {"calibrate": {}, "enabled": False}.get(remove))
    with pytest.raises(errors.ConfigError) as info:
        hc.check(cfg)
    assert info.value.subject == subject


def test_the_groundwater_temperature_needs_the_fortran_exchange(tmp_path):
    cfg = _cfg(tmp_path)
    cfg.heat = Heat(enabled=True, calibrate={"groundwater_temperature": [4.0, 10.0]},
                    statistics_from=6.0, observations=tmp_path / "o.csv",
                    observation_points=tmp_path / "p.csv")
    with pytest.raises(errors.ConfigError, match="gain_lose"):
        hc.check(cfg)


# --------------------------------------------------------------------------- #
# the run
# --------------------------------------------------------------------------- #

def _routine(**kw):
    return heat.routine_text(albedo=0.06, emissivity=0.97, wind_factor=1.0, min_depth=0.05,
                             bed=(0.1, 1600.0, 1673.0, 5e-7), shaded=False, **kw)


def test_the_statistics_are_only_in_a_routine_that_takes_them():
    assert "HMP_NEW" not in _routine()
    text = _routine(statistics_from=21600.0)
    assert "AT-0.5D0*DT.GE.21600" in text
    for k in (2, 3, 4):
        assert f"PRIVE%ADR({k})%P%R(HMP_I)" in text
    # what HydroBayesCal replaces: one line that begins with the name
    for name in ("HMP_WF", "HMP_ALS"):
        hits = [line for line in text.splitlines()
                if line.split("=")[0].strip() == name and "=" in line]
        assert len(hits) == 1


def test_the_steering_file_names_the_statistics(tmp_path):
    cfg = _cfg(tmp_path)
    cfg.heat = Heat(enabled=True, statistics_from=6.0, bed_exchange=True)
    block = heat.steering_block(cfg, 10.0, False)
    assert "NUMBER OF PRIVATE ARRAYS : 4" in block
    names = block[block.index("NAMES OF PRIVATE VARIABLES :") + 1:][:4]
    assert all(len(name.strip("';")) == 32 for name in names)
    assert all(len(name) <= 15 for name in heat.STATISTICS)      # what HydroBayesCal reads
    assert [name.strip("';")[:16].strip() for name in names[1:]] == list(heat.STATISTICS)
    assert [name.endswith(";") for name in names] == [True, True, True, False]


def test_the_window_has_to_lie_in_the_run(tmp_path):
    cfg = _cfg(tmp_path)
    cfg.heat = Heat(enabled=True)
    assert heat.statistics_window(cfg, 3600.0) is None
    cfg.heat.statistics_from = 0.5
    assert heat.statistics_window(cfg, 3600.0) == 1800.0
    cfg.heat.statistics_from = 1.0
    with pytest.raises(errors.ConfigError, match="after the start"):
        heat.statistics_window(cfg, 3600.0)


# --------------------------------------------------------------------------- #
# targets
# --------------------------------------------------------------------------- #

def test_a_logger_is_compared_with_a_wet_node_that_has_wet_neighbors():
    nx, ny = (a.ravel() for a in np.meshgrid(np.arange(0.0, 10.0, 0.5), np.arange(0.0, 5.0, 0.5)))
    depth = np.where(nx >= 4.0, 0.3, 0.0)
    node, distance = hc.nodes_of([2.5, 8.0, 0.0], [2.0, 2.0, 2.0], nx, ny, depth)
    # 4.0 is wet and next to dry nodes; 4.5 is the first with wet ones 0.75 m around
    assert (nx[node[0]], distance[0]) == (4.5, 2.0)
    assert (nx[node[1]], distance[1]) == (8.0, 0.0)
    assert node[2] == -1                                # nothing within 3 m


def _measured(cfg, tmp_path):
    start = pd.Timestamp("2025-03-18").timestamp()
    t = pd.Timestamp("2025-03-18") + pd.to_timedelta(np.arange(0, 25), unit="h")
    frame = pd.concat([pd.DataFrame({
        "id": name, "time": t.strftime("%Y-%m-%d %H:%M"),
        "temperature": level + np.sin(np.arange(25) / 4.0)})
        for name, level in (("A", 8.0), ("B", 9.0), ("far", 9.0))])
    frame.to_csv(tmp_path / "obs.csv", index=False)
    pd.DataFrame({"id": ["A", "B", "far"], "x": [10.2, 20.0, 900.0], "y": [5.0, 5.0, 5.0]}
                 ).to_csv(tmp_path / "points.csv", index=False)
    cfg.heat = Heat(enabled=True, observations=tmp_path / "obs.csv", observation_error=0.4,
                    observation_points=tmp_path / "points.csv", statistics_from=6.0,
                    calibrate={"wind_factor": [0.5, 2.0]})
    return start


def test_the_targets_are_fields_of_the_result(tmp_path, monkeypatch, caplog):
    from axqua import bayescal

    cfg = _cfg(tmp_path)
    start = _measured(cfg, tmp_path)
    nx, ny = (a.ravel() for a in np.meshgrid(np.arange(0.0, 30.0, 1.0), np.arange(0.0, 11.0, 1.0)))
    ikle = np.array([[1, 2, 31]])
    ipobo = np.zeros(nx.size, int)
    selafin.write_geometry(cfg.model_path(cfg.geometry_slf), x=nx, y=ny, ikle=ikle, ipobo=ipobo,
                           bottom=np.zeros(nx.size))
    selafin.write_initial_state(cfg.model_path(cfg.results_slf), x=nx, y=ny, ikle=ikle,
                                ipobo=ipobo, depth=np.full(nx.size, 0.4), title="steady")
    points, loggers = hc.targets(cfg, start + 6 * 3600, start + 24 * 3600)
    assert loggers["id"].tolist() == ["A", "B"] and "far" in caplog.text
    assert points["x"].tolist() == [10.0, 20.0]          # the nodes, not the loggers
    for name in heat.STATISTICS:
        assert (points[f"{name}_ERROR"] == 0.4).all()
    assert (points["TEMP MAX_DATA"] > points["TEMP MEAN_DATA"]).all()
    assert (points["TEMP MIN_DATA"] < points["TEMP MEAN_DATA"]).all()
    # the rule of the hydraulic points: not next to an inflow or outflow
    monkeypatch.setattr(bayescal, "away_from_liquid_boundaries",
                        lambda cfg, x, y, labels=None: np.array([False, True]))
    assert hc.targets(cfg, start + 6 * 3600, start + 24 * 3600)[1]["id"].tolist() == ["B"]
    with pytest.raises(errors.ConfigError, match="no logger"):
        hc.targets(cfg, start - 1e6, start - 9e5)


def test_the_calibration_has_a_folder_and_a_steering_file_of_its_own(tmp_path):
    cfg = _cfg(tmp_path)
    cfg.heat = Heat(enabled=True, calibrate={"wind_factor": [0.5, 2.0],
                                             "groundwater_temperature": [4.0, 10.0]})
    cfg.calibration.calibration_quantities = ["SCALAR VELOCITY"]
    c = hc.case_of(cfg)
    assert c.calibration_dir == tmp_path / "heat"
    assert c.calibration.control_file == hc.CAS and c.calibration.results_base == hc.RESULTS
    assert c.calibration.calibration_quantities == list(heat.STATISTICS)
    # the case itself is not changed
    assert cfg.calibration.calibration_quantities == ["SCALAR VELOCITY"]
    assert cfg.calibration.control_file is None and cfg.calibration_dir == tmp_path
    assert [(p.name, p.min, p.max) for p in hc.parameters(c)] == [
        ("f.HMP_WF", 0.5, 2.0), ("VALUES OF TRACERS IN THE RAIN", 4.0, 10.0)]


def test_hydrobayescal_rewrites_the_heat_routine_for_its_parameters(tmp_path):
    from axqua import bayescal
    from axqua.calibration import fortran_file_of

    cfg = _cfg(tmp_path)
    cfg.heat = Heat(enabled=True)
    assert fortran_file_of(cfg, ["f.HMP_WF"]) == heat.ROUTINE
    assert fortran_file_of(cfg, ["VALUES OF TRACERS IN THE RAIN"]) is None
    kept = bayescal._rewritten_by_the_driver(hc.case_of(cfg))
    assert hc.CAS in kept and f"{cfg.user_fortran_dir}/{heat.ROUTINE}" in kept


def test_hydrobayescal_is_told_the_names_of_the_temperatures(tmp_path):
    from axqua.calibration import emit_hbc_config

    cfg = _cfg(tmp_path)
    cfg.heat = Heat(enabled=True, calibrate={"wind_factor": [0.5, 2.0]})
    c = hc.case_of(cfg)
    c.calibration_dir.mkdir()
    text = emit_hbc_config(c, None, parameters=hc.parameters(c)).read_text()
    assert "classification_tm_gaia_dict.update" in text and "TEMP MEAN" in text
    assert "'fortran_file': 'calcs2d_thermic.f'" in text
    # not in the calibration of the flow
    plain = emit_hbc_config(cfg, None, parameters=hc.parameters(c)).read_text()
    assert "classification_tm_gaia_dict" not in plain


def test_the_error_of_a_temperature_is_not_a_share_of_its_value(tmp_path):
    """HydroBayesCal adds 10 % of every measured value to its error by default; for 9 deg C that is 0.9 K, three times the error of a logger. The temperature calibration sets the share to 0, the calibration of the flow states the default."""
    import inspect

    from axqua.calibration import emit_hbc_config

    cfg = _cfg(tmp_path)
    cfg.heat = Heat(enabled=True, calibrate={"wind_factor": [0.5, 2.0]})
    c = hc.case_of(cfg)
    c.calibration_dir.mkdir()
    assert "'measurement_error': 0.1," in emit_hbc_config(cfg, None).read_text()
    assert "'measurement_error': 0.0," in emit_hbc_config(
        c, None, parameters=hc.parameters(c), measurement_share=0.0).read_text()
    assert "measurement_share=0.0" in inspect.getsource(hc.run)


def test_the_calibration_job_has_the_option(tmp_path, monkeypatch):
    from axqua.jobs.model import CalibrationOptions
    from axqua.solvers.telemac import backend

    assert CalibrationOptions().heat is False
    called = []
    monkeypatch.setattr(hc, "run", lambda cfg, **kw: called.append(kw) or 0)
    backend.TelemacBackend()._calibration(_cfg(tmp_path), heat=True, prepare_only=True)
    assert callable(called[0].pop("launch"))
    assert called == [{"prepare_only": True, "resume": False, "extend": False,
                       "design_only": False}]


# --------------------------------------------------------------------------- #
# the comparison with the loggers
# --------------------------------------------------------------------------- #

def test_the_scores_are_taken_at_the_times_of_the_readings():
    from axqua.heat import comparison

    simulated = pd.DataFrame({"id": "A", "seconds": [0.0, 3600.0, 7200.0],
                              "temperature": [10.0, 12.0, 14.0]})
    measured = pd.DataFrame({"id": ["A"] * 4 + ["B"] * 4, "seconds": [0.0, 1800, 5400, 7200] * 2,
                             "temperature": [9.5, 10.5, 12.5, 13.5] * 2})
    table = comparison.scores(simulated, measured, 0.0, 7200.0)
    assert table["id"].tolist() == ["A"]                       # B has no simulated series
    row = table.iloc[0]
    assert row["readings"] == 4 and row["bias"] == pytest.approx(0.5)
    assert row["mae"] == pytest.approx(0.5) and row["rmse"] == pytest.approx(0.5)
    # readings outside the window do not count
    assert comparison.scores(simulated, measured, 1000.0, 6000.0).empty
    assert "no logger" in comparison.summary(comparison.scores(simulated, measured, 1000., 6000.))


def test_the_reference_is_the_inflow_mixed_by_discharge():
    from axqua.heat import comparison

    t = {1: np.array([8.0, 9.0]), 3: np.array([6.0, 6.0])}
    q = {1: np.array([3.0, 0.0]), 3: np.array([1.0, 2.0])}
    table = comparison.reference([0.0, 900.0], t, q, ["A", "B"])
    assert table[table["id"] == "B"]["temperature"].tolist() == [7.5, 6.0]
    assert comparison.reference([0.0, 900.0], t, None, ["A"])["temperature"].tolist() == [7.0, 7.5]


def test_a_run_is_compared_with_the_loggers_of_the_case(tmp_path, monkeypatch):
    from axqua.solvers.telemac import heat_results

    from test_heat import _heat_case

    cfg = _heat_case(tmp_path)
    assert heat_results.compare(cfg) is None                   # the case names no loggers
    start = pd.Timestamp("2019-06-21 00:00").timestamp()       # 02:00 at UTC+2
    when = start + np.arange(0.0, 12 * 3600.0 + 1, 900.0)
    pd.DataFrame({"id": "A", "time": pd.to_datetime(when, unit="s").strftime("%Y-%m-%d %H:%M:%S"),
                  "temperature": 12.0 + (when - start) / 12 / 3600.0}).to_csv(
        tmp_path / "o.csv", index=False)
    cfg.heat.observations, cfg.heat.observation_points = tmp_path / "o.csv", tmp_path / "p.csv"
    monkeypatch.setattr(hc, "targets", lambda c, a, b: (
        None, pd.DataFrame({"id": ["A"], "node": [0]})))
    monkeypatch.setattr(heat_results, "series_at", lambda c, nodes, ids, s: pd.DataFrame(
        {"id": "A", "seconds": when, "temperature": 12.5 + (when - s) / 12 / 3600.0}))
    found = heat_results.compare(cfg)
    assert found["scores"]["bias"].tolist() == pytest.approx([0.5])
    assert "without a model" in found["summary"] and found["figure"].is_file()
    assert found["folder"] == cfg.postprocessing_dir / heat_results.FOLDER


def test_the_error_of_a_target_combines_the_loggers_and_the_model():
    assert hc.target_error(Heat(observation_error=0.3, model_error=0.4)) == pytest.approx(0.5)
    assert hc.target_error(Heat(observation_error=0.3)) == pytest.approx(0.3)
    with pytest.raises(ValueError, match="model_error"):
        Heat(model_error=-0.1, calibrate={"wind_factor": [0.5, 2.0]})._validate_calibration()
    with pytest.raises(ValueError, match="prior_samples"):
        Heat(prior_samples=10, calibrate={"wind_factor": [0.5, 2.0]})._validate_calibration()


def test_the_design_reports_the_model_error_its_best_set_needs():
    """The model error at which the best set misses the targets by exactly the combined error: rmse 0.5 K against loggers of 0.3 K gives 0.4 K."""
    measured = np.full((2, 3), 10.0)
    stats = np.stack([measured + 1.0, measured + 0.5, measured - 0.8])
    best, rmse, estimate = hc.model_error_estimate(stats, measured, 0.3)
    assert (best, rmse, estimate) == (1, pytest.approx(0.5), pytest.approx(0.4))
    assert hc.model_error_estimate(stats, measured, 0.6)[2] == 0.0


def test_the_temperature_calibration_samples_its_own_prior(tmp_path):
    from axqua.calibration import emit_hbc_config

    cfg = _cfg(tmp_path)
    cfg.heat = Heat(enabled=True, calibrate={"wind_factor": [0.5, 2.0]})
    c = hc.case_of(cfg)
    c.calibration_dir.mkdir()
    assert c.calibration.prior_samples == 50_000 and cfg.calibration.prior_samples == 5000
    assert "'prior_samples': 50000," in emit_hbc_config(c, None, parameters=hc.parameters(c)).read_text()


def test_the_series_at_the_loggers_reads_one_variable_per_frame(tmp_path, monkeypatch):
    """Review of 2026-12-03: read_slf read the whole result once per frame."""
    from pathlib import Path

    from axqua.solvers.telemac import heat_results
    from test_selafin_vtk import write_result

    cfg = _cfg(tmp_path)
    path = Path(cfg.model_path(cfg.results_unsteady_slf))
    path.parent.mkdir(parents=True, exist_ok=True)
    temperature = np.array([[5.0, 6.0, 7.0], [5.5, 6.5, 7.5], [6.0, 7.0, 8.0]])
    write_result(path, [0.0, 1.0, 0.0], [0.0, 0.0, 1.0], [[0, 1, 2]],
                 [("VELOCITY U", "M/S", np.zeros((3, 3))), ("TEMPERATURE", "oC", temperature)],
                 [0.0, 600.0, 1200.0])
    monkeypatch.setattr(selafin, "read_slf", lambda *a, **k: pytest.fail("read the whole file"))
    table = heat_results.series_at(cfg, [2, 0], ["S2", "S0"], 1000.0)
    assert table["id"].tolist() == ["S2", "S0"] * 3
    assert table["temperature"].tolist() == [7.0, 5.0, 7.5, 5.5, 8.0, 6.0]
    assert table["seconds"].tolist() == [1000.0, 1000.0, 1600.0, 1600.0, 2200.0, 2200.0]
