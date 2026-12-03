"""Several parameter sets of the water temperature in one run: the routine, the files TELEMAC
reads, the listing it writes and what HydroBayesCal restarts from. No solver is involved; that a
set of an ensemble equals its single run was measured with TELEMAC v9.1.1 on 2026-12-01 (channel,
serial and 4 processes, and Isar, 8 processes: 5e-6 K, the digits of the listing)."""

from __future__ import annotations

import json
import re

import numpy as np
import pandas as pd
import pytest

from axqua.config import Heat
from axqua.core import errors
from axqua.solvers.telemac import heat, heat_calibration as hc, heat_ensemble as he, unsteady

from test_heat import _heat_case
from test_unsteady import _cfg

SETS = [{"wind_factor": 1.0}, {"wind_factor": 0.5, "bed_diffusivity": 3e-6},
        {"bed_diffusivity": 1e-7}]


def _routine(members, **kw):
    return heat.routine_text(albedo=0.06, emissivity=0.97, wind_factor=1.0, min_depth=0.05,
                             bed=(0.1, 1600.0, 1673.0, 5e-7), shaded=True,
                             statistics_from=3600.0, members=members, loggers=[7, 1234567],
                             end=72000.0, **kw)


def test_the_routine_of_many_sets_fits_its_columns():
    text = _routine([(1.0 + 0.01 * m, 1e-7) for m in range(he.MOST_SETS)])
    assert max(map(len, text.splitlines())) <= heat.FIXED_FORM_LIMIT
    assert f"HMP_NM = {he.MOST_SETS}" in text and "HMP_NL = 2" in text
    # loops and blocks are closed
    code = [line for line in text.splitlines() if not line.startswith("!")]
    starts = sum(bool(re.match(r"\s*DO\b", line)) for line in code)
    assert starts == sum("ENDDO" in line for line in code)
    assert (sum(bool(re.search(r"\bIF\(.*\bTHEN\s*$", line)) for line in code)
            == sum("ENDIF" in line for line in code))


def test_every_tracer_has_a_source_and_a_bed_of_its_own():
    text = _routine([(1.0, 5e-7), (0.5, 3e-6)])
    assert "TEXP%ADR(HMP_M)" in text and "TEXP%ADR(IND_T)" not in text
    assert "HMP_B0(HMP_I,HMP_M)" in text and "HMP_WFM(2)=" in text and "HMP_ALM(2)=" in text
    # withdrawn water takes its heat with it, in every set
    assert "PLUIE%R(HMP_I)*TN%ADR(HMP_M)" in text


def test_the_routine_of_one_set_has_nothing_of_it():
    text = heat.routine_text(albedo=0.06, emissivity=0.97, wind_factor=1.0, min_depth=0.05,
                             bed=None, shaded=False, statistics_from=3600.0)
    assert "HMP_NM" not in text and "HMP_M)" not in text and "TEXP%ADR(IND_T)" in text


def test_an_ensemble_run_is_built_from_the_steady_result(tmp_path):
    cfg = _heat_case(tmp_path)
    cfg.heat.statistics_from = 1.0
    cfg.heat.bed_diffusivity = 5e-7
    setup = he.build(cfg, he.Ensemble(SETS, [3, 4]))
    text = setup.cas.read_text()
    assert setup.cas.name == he.CAS and f"RESULTS FILE : {he.RESULTS}" in text
    for line in ("NUMBER OF TRACERS : 3", "MAXIMUM NUMBER OF TRACERS : 20",
                 "SCHEME FOR ADVECTION OF TRACERS : 14;14;14",
                 "INITIAL VALUES OF TRACERS : 12.0000;12.0000;12.0000"):
        assert line in text
    # WAQTEL takes the tracer of this name for its own, so set 1 is tracer 1
    names = re.findall(r"'(TEMPERATURE.{21})'", text)
    assert [n[:16].strip() for n in names] == ["TEMPERATURE", "TEMPERATURE 2", "TEMPERATURE 3"]
    assert all(len(line) <= 72 for line in text.splitlines() if not line.startswith("/"))
    header = cfg.model_path(cfg.liquid_boundaries_file).read_text().splitlines()[1].split()
    tracers = [c for c in header if c.startswith("TR(")]
    assert sorted(int(c[:-1].split(",")[1]) for c in tracers) == [1, 2, 3]
    rows = np.loadtxt(cfg.model_path(cfg.liquid_boundaries_file), skiprows=3)
    assert rows.shape[1] == len(header) and (rows[:, -1] == rows[:, -2]).all()
    routine = heat.routine_path(cfg).read_text()
    # the numbers of TELEMAC start at 1; what a set does not name is the case's
    assert "HMP_OI(1)=4" in routine and "HMP_OI(2)=5" in routine
    assert he.Ensemble(SETS).members(cfg) == [(1.0, 5e-7), (0.5, 3e-6), (1.0, 1e-7)]
    # a run of the case afterward is the ordinary one again
    unsteady.build_unsteady_case(cfg)
    assert "HMP_NM" not in heat.routine_path(cfg).read_text()
    assert "TR(1,2)" not in cfg.model_path(cfg.liquid_boundaries_file).read_text()


def test_the_groundwater_is_a_value_per_set(tmp_path):
    from types import SimpleNamespace

    cfg = _cfg(tmp_path)
    cfg.heat = Heat(enabled=True, groundwater_temperature=8.0)
    sets = [{}, {"groundwater_temperature": 6.0}]
    assert he.Ensemble(sets).groundwater(cfg) is None        # nothing returns water
    cfg.gain_lose = SimpleNamespace(active=True, implementation="fortran")
    assert he.Ensemble(sets).groundwater(cfg) == [8.0, 6.0]
    block = heat.steering_block(cfg, 7.0, False, ensemble=he.Ensemble(sets))
    assert "VALUES OF TRACERS IN THE RAIN : 8.0000;6.0000" in block
    he.check(cfg, sets)
    cfg.gain_lose.implementation = "source_regions"
    with pytest.raises(errors.ConfigError, match="fortran"):
        he.check(cfg, sets)


def test_fixed_rate_sources_carry_the_groundwater_of_every_set(tmp_path):
    """Review of 2026-12-03: an ensemble run with source regions wrote no temperature at the sources."""
    cfg = _cfg(tmp_path)
    cfg.heat = Heat(enabled=True, groundwater_temperature=8.0)
    cfg.boundaries.internal_sources = True
    sets = [{}, {"groundwater_temperature": 6.0}]
    he.check(cfg, sets)
    assert he.Ensemble(sets).groundwater(cfg) == [8.0, 6.0]
    block = heat.steering_block(cfg, 7.0, False, n_sources=2, ensemble=he.Ensemble(sets))
    # all the tracers of source 1, then those of source 2
    assert "VALUES OF THE TRACERS AT THE SOURCES : 8.000;6.000;8.000;6.000" in block
    assert not any("RAIN" in line for line in block)


def test_every_set_takes_the_river_temperature_for_returning_water(tmp_path):
    from types import SimpleNamespace

    text = _routine([(1.0, 5e-7), (0.5, 3e-6)])
    assert "TRAIN(HMP_M)=HMP_V(12)" in text and "TRAIN(IND_T)" not in text
    cfg = _cfg(tmp_path)
    cfg.heat = Heat(enabled=True, groundwater_temperature=8.0, groundwater_from_river=True)
    cfg.gain_lose = SimpleNamespace(active=True, implementation="fortran")
    sets = [{"wind_factor": 1.0}, {"wind_factor": 2.0}]
    assert he.Ensemble(sets).groundwater(cfg) is None        # the constant is not used
    block = heat.steering_block(cfg, 7.0, False, ensemble=he.Ensemble(sets), returning=4.6)
    assert "VALUES OF TRACERS IN THE RAIN : 4.6000;4.6000" in block


@pytest.mark.parametrize("sets, word", [([], "1 to 64"), ([{}] * 65, "1 to 64"),
                                        ([{"albedo": 0.1}], "albedo")])
def test_what_one_run_cannot_carry_is_refused(tmp_path, sets, word):
    cfg = _cfg(tmp_path)
    with pytest.raises(errors.ConfigError, match=word):
        he.check(cfg, sets)
    weather = tmp_path / "w.csv"
    weather.write_text("")
    with pytest.raises(ValueError, match="sets_per_run"):
        Heat(enabled=True, weather=weather, sets_per_run=0).validate()


def test_the_design_is_the_same_every_time_and_grows():
    ranges = {"wind_factor": [0.5, 2.0], "bed_diffusivity": [1e-7, 4e-6]}
    first, second = he.design(ranges, 32), he.design(ranges, 64)
    assert first == he.design(ranges, 32) and second[:32] == first
    wind = np.array([s["wind_factor"] for s in first])
    assert wind.min() >= 0.5 and wind.max() <= 2.0
    # one run in every 32nd of the range
    assert len(set(np.floor((wind - 0.5) / 1.5 * 32).astype(int))) == 32


def _listing(path, n_sets, n_nodes, value):
    lines = ["some line of TELEMAC"]
    for time in (3600.0, 7200.0):
        for k in range(n_nodes):
            lines.append(f"{heat.MARKER} SERIES{time - 60:12.3f}{k + 1:5d}"
                         + "".join(f" {value(m, k):10.5f}" for m in range(n_sets)))
        for m in range(n_sets):
            for k in range(n_nodes):
                v = value(m, k) + (0.0 if time > 4000 else 5.0)
                lines.append(f"{heat.MARKER} LOGGER{time:12.3f}{m + 1:5d}{k + 1:5d}"
                             f" {v:10.5f} {v + 1:10.5f} {v - 1:10.5f}")
    path.write_text("\n".join(lines) + "\n")


def test_the_last_statistics_of_the_listing_count(tmp_path):
    _listing(tmp_path / "l.sortie", 3, 2, lambda m, k: 10.0 + m + 0.1 * k)
    stats, series = he.read(tmp_path / "l.sortie", 3, 2)
    assert stats[2, 1].tolist() == pytest.approx([12.1, 13.1, 11.1])
    assert series.shape == (4, 5) and series["time"].tolist() == [3540.0, 3540.0, 7140.0, 7140.0]
    assert series[2][1] == pytest.approx(12.1)
    assert np.isnan(he.read(tmp_path / "l.sortie", 3, 3)[0][:, 2]).all()     # never wet


def test_a_finished_design_is_what_hydrobayescal_restarts_from(tmp_path):
    from axqua import bayescal

    cfg = _cfg(tmp_path)
    cfg.heat = Heat(enabled=True, calibrate={"wind_factor": [0.5, 2.0],
                                             "bed_diffusivity": [1e-7, 4e-6]})
    c = hc.case_of(cfg)
    sets = he.design(cfg.heat.calibrate, 4)
    stats = np.arange(24.0).reshape(4, 2, 3)
    restart = c.calibration_dir / bayescal.RESTART_OUTPUTS
    he.write_restart(restart, sets, {k: hc.NAMES[k] for k in cfg.heat.calibrate}, stats)
    outputs = json.loads(restart.read_text())
    assert list(outputs) == ["1", "2"] and len(outputs["1"]) == 4
    assert outputs["2"][3] == {"TEMP MEAN": 21.0, "TEMP MAX": 22.0, "TEMP MIN": 23.0}
    table = pd.read_csv(restart.with_name("initial-collocation-points.csv"))
    assert list(table.columns) == ["f.HMP_WF", "f.HMP_ALS"] and len(table) == 4
    # pandas 2 (Python 3.10) reads the last digit of a 17-digit float differently from pandas 3
    assert table["f.HMP_WF"].tolist() == pytest.approx([s["wind_factor"] for s in sets], rel=1e-14)
    assert bayescal.runs_saved(c, restart) == 4


def _ready(tmp_path, monkeypatch):
    """A case with two loggers, and a run that only writes its listing."""
    cfg = _heat_case(tmp_path)
    cfg.heat.statistics_from = 1.0
    cfg.heat.calibrate = {"wind_factor": [0.5, 2.0]}
    cfg.heat.observations, cfg.heat.observation_points = tmp_path / "o.csv", tmp_path / "p.csv"
    loggers = pd.DataFrame({"id": ["A", "B"], "node": [1, 2]})
    points = pd.DataFrame({"id": [1, 2], "x": [0.0, 1.0], "y": [0.0, 0.0], "z": 0.0})
    monkeypatch.setattr(hc, "targets", lambda c, a, b: (points, loggers))
    when = pd.Timestamp("2019-06-21") + pd.to_timedelta(np.arange(0, 7201, 600), unit="s")
    pd.concat([pd.DataFrame({"id": name, "time": when.strftime("%Y-%m-%d %H:%M:%S"),
                             "temperature": level}) for name, level in (("A", 12.0), ("B", 13.0))]
              ).to_csv(tmp_path / "o.csv", index=False)
    started = []

    def launch(c, cas, duration):
        n = int(re.search(r"NUMBER OF TRACERS : (\d+)",
                          c.model_path(cas).read_text()).group(1))
        started.append((cas, n))
        name = f"{cas}_2026-12-01-17h00min{len(started):02d}s.sortie"
        _listing(c.model_path(name), n, 2, lambda m, k: 10.0 + m + k)
    return cfg, launch, started


def test_the_sensitivity_takes_one_run(tmp_path, monkeypatch):
    cfg, launch, started = _ready(tmp_path, monkeypatch)
    table = hc.sensitivity(cfg, launch=launch)
    assert started == [(he.CAS, 3)]
    assert table["set"].tolist() == ["wind_factor=0.5", "wind_factor=2"]
    assert table["TEMP MEAN median"].tolist() == [1.0, 2.0]
    assert table["loggers above the error"].tolist() == [2, 2]
    folder = cfg.calibration_path("heat")
    for name in ("sensitivity.csv", "sensitivity-sets.csv", "sensitivity-series.csv",
                 "sensitivity-scores.csv"):
        assert (folder / name).is_file()
    # the series of every set against the readings (10 to 12 at A in the fake run), best first
    scores = pd.read_csv(folder / "sensitivity-scores.csv")
    assert scores["set"].tolist() == ["wind_factor=2", "wind_factor=0.5", "reference"]
    assert scores["bias"].tolist() == pytest.approx([0.0, -1.0, -2.0])
    # the files of the run are those of one set again
    assert "HMP_NM" not in heat.routine_path(cfg).read_text()


def test_the_initial_design_takes_as_many_runs_as_it_needs(tmp_path, monkeypatch):
    from axqua import bayescal, calibration

    cfg, launch, started = _ready(tmp_path, monkeypatch)
    cfg.heat.sets_per_run = 10
    seen = {}

    def passes(c, **kw):
        seen.update(kw, single="HMP_NM" not in heat.routine_path(c).read_text())
        return 1
    monkeypatch.setattr(bayescal, "_launch_in_passes", passes)
    monkeypatch.setattr(bayescal, "stage_driver", lambda folder, name: folder / name)
    assert hc.run(cfg, launch=launch) == 1
    n = calibration.recommended_initial_runs(1)
    assert [k for _, k in started] == [10, n - 10]
    # HydroBayesCal continues from it, with the routine of one set in place
    assert seen["resume"] is True and seen["single"]
    assert bayescal.runs_saved(hc.case_of(cfg), seen["restarts"]["calibration"]) == n
    # set by set, as before
    cfg.heat.sets_per_run = 1
    started.clear()
    hc.run(cfg, launch=launch)
    assert started == [] and seen["resume"] is False


def test_a_run_without_temperatures_is_an_error(tmp_path, monkeypatch):
    cfg, launch, _ = _ready(tmp_path, monkeypatch)
    with pytest.raises(errors.SolverError, match="no listing"):
        he.run(cfg, he.Ensemble(SETS, [1]), tmp_path / "out", "x", launch=lambda *a: None)
    with pytest.raises(errors.SolverError, match="no temperatures"):
        he.run(cfg, he.Ensemble(SETS, [1, 2, 3]), tmp_path / "out", "x", launch=launch)


def test_the_calibrated_values_go_into_the_run(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from axqua import validation
    from axqua.jobs.model import UnsteadyOptions
    from axqua.solvers.telemac import backend

    cfg = _heat_case(tmp_path)
    seen = {}

    def parameters(c, roots):
        seen["root"] = roots[0]
        return SimpleNamespace(as_dict=lambda: {"f.HMP_WF": 1.4, "f.HMP_ALS": 2e-6,
                                                "VALUES OF TRACERS IN THE RAIN": 7.0})
    monkeypatch.setattr(validation, "calibrated_parameters", parameters)
    assert UnsteadyOptions().calibrated_heat is False
    backend.TelemacBackend()._run_unsteady(cfg, run=False)
    assert "HMP_WF = 1.4" not in heat.routine_path(cfg).read_text()
    backend.TelemacBackend()._run_unsteady(cfg, run=False, calibrated_heat=True)
    assert "HMP_WF = 1.4" in heat.routine_path(cfg).read_text()
    assert seen["root"].name == hc.FOLDER
    assert (cfg.heat.bed_diffusivity, cfg.heat.groundwater_temperature) == (2e-6, 7.0)
