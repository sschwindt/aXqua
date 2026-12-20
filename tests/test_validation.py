"""Validation of a calibrated model against measurements of another flow situation."""

from __future__ import annotations

import json
import pickle
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from axqua import validation
from axqua.config import (Calibration, GroundTruthSource, ValidationSituation,
                          config_to_dict, load_config)
from test_selafin_vtk import IKLE, X, Y, write_result

CAS = """/ built by a test
TITLE : 'reach steady'
GEOMETRY FILE : geometry.slf
RESULTS FILE : r2d.slf
DURATION : 3000.0
PRESCRIBED FLOWRATES : 0.8000;0.;1.6000
PRESCRIBED ELEVATIONS : 0.;100.0000;0.
FORTRAN FILE : 'user_fortran'
FRICTION DATA : YES
FRICTION DATA FILE : friction.tbl
VELOCITY DIFFUSIVITY : 1.E-6
"""

TABLE = """* Friction data file
* zone 4: gravel
4\tNIKU\t0.0500\tNULL
* zone 6: vegetation
6\tNIKU\t0.5000\tNULL
END
"""

LIQUIDS = [{"index": 1, "kind": "inflow", "n_nodes": 12, "discharge": 0.8},
           {"index": 2, "kind": "outflow", "n_nodes": 15, "discharge": None},
           {"index": 3, "kind": "inflow", "n_nodes": 15, "discharge": 1.6}]


@pytest.fixture
def built(fake_case):
    """A case as a build and a calibration leave it."""
    cfg = fake_case
    cfg.model_path(cfg.cas_file).write_text(CAS)
    cfg.model_path("friction.tbl").write_text(TABLE)
    cfg.model_path(cfg.liquid_boundaries_json).write_text(json.dumps(LIQUIDS))
    fortran = cfg.model_path("user_fortran")
    fortran.mkdir()
    (fortran / "user_rain.f").write_text("      SUBROUTINE USER_RAIN\n"
                                         "      KF = 1.0D-4\n      END\n")
    return cfg


def _calibrated(cfg, **extra) -> Path:
    folder = Path(cfg.calibration_dir) / validation.RESULTS / "calibration-data" / "V"
    folder.mkdir(parents=True, exist_ok=True)
    data = {"calibration_parameters": ["zone4", "zone6"],
            "joint_optimum": [np.array([0.2, 0.3]), np.array([0.04064, 0.1059])],
            "posterior": [np.zeros((5, 2)), np.full((5, 2), 0.07)], **extra}
    with open(folder / "BAL_dictionary.pkl", "wb") as handle:
        pickle.dump(data, handle)
    return folder / "BAL_dictionary.pkl"


# ------------------------------------------------------------------------ the config


def test_validation_data_is_another_situation_and_not_a_share_of_the_calibration_data(
        tmp_path):
    """Everything under ground_truth is calibration data. What validates the model is
    named apart, with the discharge it was measured at."""
    given = {"init_runs": 8, "validation": {
        "name": "September 2025", "inflows": {"1": 0.2, 3: 5.1}, "duration": 4000,
        "sources": [{"category": "hydraulics", "kind": "points",
                     "positions": "data/september.gpkg"}]}}
    calibration = Calibration.from_dict(given, tmp_path)
    (situation,) = calibration.validation                       # one, written plainly
    assert situation.inflows == {1: 0.2, 3: 5.1}
    assert situation.total_flowrate == pytest.approx(5.3)
    assert situation.sources[0].positions == tmp_path / "data" / "september.gpkg"
    assert ValidationSituation(prescribed_flowrate=4).total_flowrate == 4.0
    assert Calibration.from_dict({}).validation == []
    with pytest.raises(ValueError, match="unknown config keys"):
        Calibration.from_dict({"validation": [{"split": 0.3}]})   # there is no split


def test_a_case_with_validation_data_comes_back_from_a_dump(fake_case, tmp_path):
    from axqua.config import dump_config

    fake_case.calibration.validation = [ValidationSituation(
        name="flood", prescribed_flowrate=40.0, prescribed_elevation=101.2,
        sources=[GroundTruthSource(category="hydraulics", kind="points",
                                   positions=tmp_path / "flood.gpkg")])]
    dump_config(fake_case, tmp_path / "again.axq-case")
    again = load_config(tmp_path / "again.axq-case")
    (situation,) = again.calibration.validation
    assert (situation.name, situation.prescribed_flowrate,
            situation.prescribed_elevation) == ("flood", 40.0, 101.2)
    assert situation.sources[0].positions == tmp_path / "flood.gpkg"
    assert config_to_dict(again)["calibration"]["validation"][0]["name"] == "flood"


def test_a_situation_is_found_by_name_and_one_alone_needs_none(fake_case):
    from axqua.core.errors import ConfigError

    with pytest.raises(ConfigError, match="no validation data"):
        validation.situation_named(fake_case)
    fake_case.calibration.validation = [ValidationSituation(name="September 2025")]
    assert validation.situation_named(fake_case).name == "September 2025"
    assert validation.situation_named(fake_case, "september-2025").name == \
        "September 2025"
    fake_case.calibration.validation.append(ValidationSituation(name="flood"))
    with pytest.raises(ConfigError, match="several"):
        validation.situation_named(fake_case)
    with pytest.raises(ConfigError, match="It has: September 2025, flood"):
        validation.situation_named(fake_case, "spring")


# ------------------------------------------------------------------ calibrated values


def test_the_calibrated_values_are_the_joint_maximum_of_the_last_iteration(built):
    from axqua.core.errors import ConfigError

    with pytest.raises(ConfigError, match="no finished calibration"):
        validation.calibrated_parameters(built)
    source = _calibrated(built)
    found = validation.calibrated_parameters(built)
    assert found.as_dict() == {"zone4": 0.04064, "zone6": 0.1059}
    assert found.estimate == "joint posterior maximum" and found.source == source
    _calibrated(built, joint_optimum=[])            # an older HydroBayesCal
    older = validation.calibrated_parameters(built)
    assert older.estimate == "posterior mean"
    assert older.as_dict() == pytest.approx({"zone4": 0.07, "zone6": 0.07})


def test_the_calibrated_values_are_the_per_parameter_peaks_where_they_are_stored(built):
    """The user's decision of 2026-11-11: a roughness zone is reported by the peak of its
    own posterior (HydroBayesCal's marginal_optima), not by the joint maximum."""
    _calibrated(built, marginal_optima=[np.array([0.1, 0.1]), np.array([0.0283, 0.3256])])
    found = validation.calibrated_parameters(built)
    assert found.as_dict() == pytest.approx({"zone4": 0.0283, "zone6": 0.3256})
    assert found.estimate == "per-parameter posterior maximum"
    # peaks that are not finite leave the joint maximum
    _calibrated(built, marginal_optima=[np.array([np.nan, 0.1])] * 2)
    assert validation.calibrated_parameters(built).estimate == "joint posterior maximum"



def test_the_calibrated_value_is_the_tallest_bar_of_the_posterior_histogram(built):
    """The user's order of 2026-11-19: the calibrated value is the maximum of the
    histogram the report draws. Of two groups of samples the larger one counts; the
    median of bootstrap peaks, which HydroBayesCal stores, can fall between them."""
    rng = np.random.default_rng(5)
    zone4 = np.concatenate([rng.normal(0.08, 0.005, 40), rng.uniform(0.11, 0.16, 60)])
    zone6 = rng.normal(0.2, 0.01, 100)
    _calibrated(built, marginal_optima=[np.array([0.1, 0.1]), np.array([0.123, 0.2])],
                posterior=[np.zeros((5, 2)), np.column_stack([zone4, zone6])])
    found = validation.calibrated_parameters(built)
    assert found.estimate == "per-parameter posterior maximum"
    peak, counts, edges = validation.marginal_peak(zone4)
    top = int(np.argmax(counts))
    assert edges[top] <= found.as_dict()["zone4"] <= edges[top + 1]
    assert found.as_dict()["zone4"] == pytest.approx(peak)
    assert abs(found.as_dict()["zone4"] - 0.08) < 0.01      # the larger group
    assert validation.peak_bins(zone4) == validation.MIN_BINS  # 100 samples: 8 bars


def test_tied_bars_that_touch_are_one_flat_top():
    # 15 samples from 0 to 0.8: eight bars of 0.1, of which 0.3-0.4 and 0.4-0.5 tie at 5
    column = np.array([0.0, 0.8, 0.15, 0.16, 0.65, 0.31, 0.33, 0.35, 0.37, 0.39,
                       0.42, 0.44, 0.46, 0.48, 0.49])
    peak, counts, edges = validation.marginal_peak(column)
    assert counts.tolist() == [1, 2, 0, 5, 5, 0, 1, 1]
    assert peak == pytest.approx(np.mean(column[5:]))      # the mean of both tied bars
    assert np.isnan(validation.marginal_peak(np.full(10, 0.1))[0])  # all equal: no peak


def test_a_calibration_that_stopped_early_still_has_calibrated_values(built):
    """HydroBayesCal sets aside one entry per iteration; those of the iterations that did
    not run stay None. The values come from the last iteration that ran."""
    _calibrated(built, joint_optimum=[np.array([0.2, 0.3]), np.array([0.04064, 0.1059]), None],
                posterior=[np.zeros((5, 2)), np.full((5, 2), 0.07), None])
    found = validation.calibrated_parameters(built)
    assert found.as_dict() == {"zone4": 0.04064, "zone6": 0.1059}
    assert found.estimate == "joint posterior maximum"


def test_a_zone_the_case_no_longer_calibrates_keeps_its_nominal_ks(built, tmp_path):
    """The user's decision of 2026-11-20 for a zone the measurements do not identify:
    flagged calibration = False after the calibration, it keeps its nominal ks (the middle
    of its range). The friction table of the built case holds the last run's value, so
    the validation has to write the nominal one."""
    table = tmp_path / "roughness-table.csv"
    table.write_text("zone_id,ks_min,ks_max,calibration\n4,0.05,0.5,False\n6,0.01,0.3,True\n")
    built.geodata.roughness_table = table
    _calibrated(built, joint_optimum=[np.array([0.2, 0.3]), np.array([0.04064, 0.1059])])
    found = validation.calibrated_parameters(built)
    assert found.as_dict() == pytest.approx({"zone4": 0.275, "zone6": 0.1059})
    assert found.held == {"zone4": pytest.approx(0.275)}
    situation = ValidationSituation(name="spring", inflows={1: 0.2, 3: 5.1},
                                    prescribed_elevation=100.4)
    setup = validation.build(built, situation, found.as_dict())
    text = setup.friction.read_text()
    assert "4\tNIKU\t0.275\tNULL" in text and "6\tNIKU\t0.1059\tNULL" in text
    # a zone the table still calibrates, or a table that does not say, keeps its value
    table.write_text("zone_id,ks_min,ks_max\n4,0.05,0.5\n6,0.01,0.3\n")
    assert validation.calibrated_parameters(built).held == {}


def test_a_joint_maximum_of_nan_is_never_applied(built):
    """With one surviving posterior sample HydroBayesCal writes NaN as the joint
    maximum (the example of 2026-10-15); a NaN in the friction table wrecks the run."""
    from axqua.core.errors import ConfigError

    _calibrated(built, joint_optimum=np.full((2, 2), np.nan),
                posterior=[np.zeros((5, 2)), np.array([[0.298, 0.064]])])
    found = validation.calibrated_parameters(built)
    assert found.as_dict() == pytest.approx({"zone4": 0.298, "zone6": 0.064})
    assert found.estimate.startswith("the only posterior sample")
    _calibrated(built, joint_optimum=np.full((2, 2), np.nan),
                posterior=[np.full((1, 2), np.nan)])
    with pytest.raises(ConfigError, match="no finite calibrated values"):
        validation.calibrated_parameters(built)


# ------------------------------------------------------------------------ the run


def test_the_validation_run_is_the_calibrated_model_with_other_boundary_values(built):
    situation = ValidationSituation(name="September 2025", inflows={1: 0.2, 3: 5.1},
                                    prescribed_elevation=100.4)
    setup = validation.build(built, situation, {"zone4": 0.04064, "zone6": 0.1059})
    assert setup.cas.name == "validation-september-2025.cas"
    assert setup.results.name == "r2d-validation-september-2025.slf"
    assert (setup.flowrate, setup.flowrates, setup.elevations) == \
        (pytest.approx(5.3), "0.2000;0.;5.1000", "0.;100.4000;0.")

    before, after = CAS.splitlines(), setup.cas.read_text().splitlines()
    changed = {a.split(":")[0].strip() for a, b in zip(before, after) if a != b}
    # these lines and no others: a difference to the measurements cannot come from a
    # model that was built differently
    assert changed == {"TITLE", "RESULTS FILE", "PRESCRIBED FLOWRATES",
                       "PRESCRIBED ELEVATIONS", "FRICTION DATA FILE"}
    assert len(before) == len(after)
    table = setup.friction.read_text()
    assert setup.friction.name == "friction-validation-september-2025.tbl"
    assert "4\tNIKU\t0.04064\tNULL" in table and "6\tNIKU\t0.1059\tNULL" in table
    assert table.count("\n") == TABLE.count("\n")
    # the built case is what it was
    assert built.model_path(built.cas_file).read_text() == CAS
    assert built.model_path("friction.tbl").read_text() == TABLE


def test_the_validation_run_starts_where_the_calibration_runs_started(built, monkeypatch):
    """The user's question of 2026-11-12 (calibration video, cue 109): with
    calibration.hotstart, the calibration runs continue from the steady result, so the
    validation run does as well, for 1.2 residence times at its own discharge."""
    from axqua import bayescal

    built.model_path(built.cas_file).write_text(
        CAS + "PREVIOUS COMPUTATION FILE : initial-conditions.slf\n"
              "INITIAL TIME SET TO ZERO : YES\n")
    built.calibration.hotstart = True
    seen = {}
    monkeypatch.setattr(bayescal, "_steady_result", lambda cfg: None)

    def duration(cfg, steady_discharge=None):
        seen["q"] = cfg.boundaries.prescribed_flowrate
        return 3400.0

    monkeypatch.setattr(bayescal, "calibration_hotstart_duration", duration)
    situation = ValidationSituation(name="November 2025", prescribed_flowrate=4.8,
                                    prescribed_elevation=100.9)
    setup = validation.build(built, situation, {"zone4": 0.04064})
    text = setup.cas.read_text()
    assert seen["q"] == 4.8                       # residence time at its own discharge
    assert "PREVIOUS COMPUTATION FILE : r2d.slf" in text
    assert "DURATION : 3400.0" in text and validation.run_duration(setup) == 3400.0
    assert "RESULTS FILE : r2d-validation-november-2025.slf" in text   # never its seed
    assert "PRESCRIBED FLOWRATES : 1.6000;0.;3.2000" in text
    assert "FRICTION DATA FILE : friction-validation-november-2025.tbl" in text
    assert f"TITLE : '{built.name} validation november-2025'" in text
    # without the option it is the built case, as before
    built.calibration.hotstart = False
    plain = validation.build(built, situation, {}).cas.read_text()
    assert "PREVIOUS COMPUTATION FILE : initial-conditions.slf" in plain


def test_a_total_discharge_keeps_the_split_of_the_calibrated_case(built):
    situation = ValidationSituation(name="high", prescribed_flowrate=4.8,
                                    prescribed_elevation=100.9, duration=5000)
    setup = validation.build(built, situation, {})
    assert setup.flowrates == "1.6000;0.;3.2000"                # 0.8 : 1.6 as before
    assert "DURATION : 5000.0" in setup.cas.read_text()
    assert setup.friction is None                               # nothing calibrated
    assert validation.boundaries_of(built)[0] == {"index": 1, "kind": "inflow",
                                                  "discharge": 0.8, "n_nodes": 12}


def test_constants_and_keywords_are_set_where_the_calibration_set_them(built):
    situation = ValidationSituation(name="v", prescribed_flowrate=2.4,
                                    prescribed_elevation=100.0)
    setup = validation.build(built, situation, {"f.KF": 3.5e-4,
                                                "VELOCITY DIFFUSIVITY": 0.02})
    text = setup.cas.read_text()
    assert "VELOCITY DIFFUSIVITY : 0.02" in text
    assert "FORTRAN FILE : 'user_fortran-validation-v'" in text
    copied = built.model_path("user_fortran-validation-v") / "user_rain.f"
    assert "      KF = 0.00035" in copied.read_text()
    assert "KF = 1.0D-4" in (built.model_path("user_fortran") / "user_rain.f").read_text()


@pytest.mark.parametrize("situation, parameters, message", [
    (ValidationSituation(name="v"), {}, "names no discharge"),
    (ValidationSituation(name="v", prescribed_flowrate=5.0), {},
     "prescribes the water level at the outflow"),
    (ValidationSituation(name="v", inflows={1: 0.2}, prescribed_elevation=100.0), {},
     "without a discharge: \\[3\\]"),
    (ValidationSituation(name="v", inflows={1: 1, 2: 1, 3: 1},
                         prescribed_elevation=100.0), {}, "not an inflow: \\[2\\]"),
    (ValidationSituation(name="v", prescribed_flowrate=5.0, prescribed_elevation=100.0),
     {"zone9": 0.1}, "no zone 9"),
    (ValidationSituation(name="v", prescribed_flowrate=5.0, prescribed_elevation=100.0),
     {"gaia.MPM": 8.0}, "sediment transport"),
])
def test_what_cannot_be_run_is_said_before_anything_is_started(built, situation,
                                                              parameters, message):
    from axqua.core.errors import ConfigError

    with pytest.raises(ConfigError, match=message):
        validation.build(built, situation, parameters)
    assert not list(Path(built.model_dir).glob("validation-*.cas"))


# ------------------------------------------------------------------- the comparison


def test_the_numbers_a_validation_is_judged_by():
    measured = np.array([1.0, 2.0, 3.0, 4.0, np.nan])
    modelled = np.array([0.9, 1.8, 3.3, 3.2, 1.0])
    numbers = validation.statistics(measured, modelled, np.array([0.1, 0.1, 0.1, 0.5, 1]))
    assert numbers["n"] == 4
    assert numbers["bias"] == pytest.approx(-0.2)             # the model is too slow
    assert numbers["relative_bias"] == pytest.approx(-0.08)
    assert numbers["mae"] == pytest.approx(0.35)
    assert numbers["rmse"] == pytest.approx(np.sqrt((0.01 + 0.04 + 0.09 + 0.64) / 4))
    assert numbers["within_error"] == pytest.approx(0.25)
    assert numbers["within_two_errors"] == pytest.approx(0.75)
    assert validation.statistics([np.nan], [1.0]) == {"n": 0}


def test_the_model_is_read_on_the_mesh_of_the_geometry_and_only_inside_it(tmp_path):
    bed = np.zeros((1, 6))
    geometry = write_result(tmp_path / "geometry.slf", X, Y, IKLE,
                            [("BOTTOM", "M", bed)], [0.0], double=True)
    # the velocity grows linearly along x, the depth is 0.4 m and one corner is dry
    speed = (X - X[0])[None, :] * 0.4
    depth = np.array([[0.4, 0.4, 0.4, 0.0, 0.4, 0.4]])
    result = write_result(tmp_path / "r.slf", X, Y, IKLE, [
        ("SCALAR VELOCITY", "M/S", speed), ("WATER DEPTH", "M", depth)], [3000.0])
    points = pd.DataFrame({
        "id": [1, 2, 3, 4],
        "x": [X[0] + 0.5, X[0] + 2.0, X[3] + 0.001, X[0] - 30.0],
        "y": [Y[0] + 0.1, Y[0] + 0.1, Y[3] - 0.001, Y[0]],
        "SCALAR VELOCITY_DATA": [0.25, 0.80, 0.30, 0.90],
        "SCALAR VELOCITY_ERROR": [0.05, 0.0, 0.05, 0.05],
        "WATER DEPTH_DATA": [0.4, 0.5, 0.3, 0.6],
        "FREE SURFACE_DATA": [1.0, 1.0, 1.0, 1.0]})
    report = validation.compare(points, geometry, result, name="v")
    assert (report.n_points, report.n_outside, report.time) == (4, 1, 3000.0)
    table = report.table
    assert list(table["inside_model"]) == [True, True, True, False]
    # single precision would have put the nodes half a meter apart from where they are
    assert table["scalar_velocity_modelled"][0] == pytest.approx(0.2, abs=1e-6)
    assert table["scalar_velocity_modelled"][1] == pytest.approx(0.8, abs=1e-6)
    assert np.isnan(table["scalar_velocity_modelled"][3])     # no model out there
    velocity = report.summary["SCALAR VELOCITY"]
    assert velocity["n"] == 3 and velocity["bias"] < 0
    # the error of a measurement: its own, and a tenth of the value
    assert table["scalar_velocity_error"][0] == pytest.approx(np.hypot(0.05, 0.025))
    assert table["scalar_velocity_error"][1] == pytest.approx(0.08)
    assert list(table["dry_in_model"]) == [False, False, True, False]
    assert any("dry in the model" in note for note in report.notes)
    assert any("outside the model" in note for note in report.notes)
    assert any("no FREE SURFACE" in note for note in report.notes)
    assert json.loads(json.dumps(report.as_dict()))["n_outside"] == 1


@pytest.fixture
def rule_of_1_16(monkeypatch):
    """HydroBayesCal as from 1.16.0 on, whichever is installed: no share for a datum quantity."""
    import sys
    import types

    from axqua import hbc

    hysim = types.SimpleNamespace(is_interval_scale=lambda name: hbc._target_key(name) in {
        hbc._target_key(n) for n in hbc.INTERVAL_SCALE_TARGETS})
    monkeypatch.setitem(sys.modules, "hydroBayesCal", types.SimpleNamespace(hysim=hysim))
    monkeypatch.setitem(sys.modules, "hydroBayesCal.hysim", hysim)
    return hysim


def test_a_level_measured_from_a_datum_gets_no_share_of_its_value(tmp_path, rule_of_1_16):
    """HydroBayesCal 1.16.0: 10 % of a water level of 816 m would be an error of 82 m."""
    bed = np.zeros((1, 6))
    geometry = write_result(tmp_path / "geometry.slf", X, Y, IKLE,
                            [("BOTTOM", "M", bed)], [0.0], double=True)
    result = write_result(tmp_path / "r.slf", X, Y, IKLE, [
        ("FREE SURFACE", "M", np.full((1, 6), 816.4)), ("WATER DEPTH", "M", np.full((1, 6), 0.4))],
        [3000.0])
    points = pd.DataFrame({"id": [1], "x": [X[0] + 0.5], "y": [Y[0] + 0.1],
                           "FREE SURFACE_DATA": [816.5], "FREE SURFACE_ERROR": [0.03],
                           "WATER DEPTH_DATA": [0.5], "WATER DEPTH_ERROR": [0.0]})
    table = validation.compare(points, geometry, result, name="v").table
    assert table["free_surface_error"][0] == pytest.approx(0.03)        # the instrument's alone
    assert table["water_depth_error"][0] == pytest.approx(0.05)         # a tenth of the value


def test_the_share_follows_the_installed_hydrobayescal(monkeypatch, rule_of_1_16):
    import sys
    import types

    from axqua import hbc

    # 1.16.0 and later: no share for a level, a bed or a temperature
    assert hbc.relative_share("FREE SURFACE", 0.1) == 0.0
    assert hbc.relative_share("water_temperature.", 0.1) == 0.0
    assert hbc.relative_share("SCALAR VELOCITY", 0.1) == 0.1
    # an older one gives every quantity the share, and a validation weighs as it did
    old = types.SimpleNamespace()
    monkeypatch.setitem(sys.modules, "hydroBayesCal", types.SimpleNamespace(hysim=old))
    monkeypatch.setitem(sys.modules, "hydroBayesCal.hysim", old)
    assert hbc.relative_share("FREE SURFACE", 0.1) == 0.1
    # none installed: the rule of 1.16.0
    monkeypatch.setitem(sys.modules, "hydroBayesCal", None)
    monkeypatch.delitem(sys.modules, "hydroBayesCal.hysim")
    assert hbc.relative_share("BED ELEVATION", 0.1) == 0.0


def test_the_list_of_datum_quantities_is_the_one_of_hydrobayescal():
    hysim = pytest.importorskip("hydroBayesCal.hysim")
    from axqua import hbc

    if not hasattr(hysim, "INTERVAL_SCALE_TARGETS"):
        pytest.skip("HydroBayesCal before 1.16.0")
    assert set(hbc.INTERVAL_SCALE_TARGETS) == set(hysim.INTERVAL_SCALE_TARGETS)


def test_points_of_variance_zero_are_named_before_hydrobayescal_refuses_them(tmp_path, caplog,
                                                                            rule_of_1_16):
    from axqua import hbc

    table = pd.DataFrame({"id": [1, 2, 3], "SCALAR VELOCITY_DATA": [0.0, 0.4, 0.0],
                          "SCALAR VELOCITY_ERROR": [0.0, 0.0, 0.01],
                          "FREE SURFACE_DATA": [816.0, 816.1, 816.2],
                          "FREE SURFACE_ERROR": [0.0, 0.02, 0.02]})
    found = hbc.zero_variance_points(table, ["SCALAR VELOCITY", "FREE SURFACE"], 0.1)
    # a velocity of 0 without an error, and a level without one (no share for a level)
    assert found == {"SCALAR VELOCITY": [1], "FREE SURFACE": [1]}
    assert hbc.zero_variance_points(table, ["SCALAR VELOCITY"], 0.1) == {"SCALAR VELOCITY": [1]}
    # an empty cell is no variance either
    blank = table.assign(**{"SCALAR VELOCITY_ERROR": [0.01, np.nan, 0.01],
                            "SCALAR VELOCITY_DATA": [0.2, 0.0, 0.3]})
    assert hbc.zero_variance_points(blank, ["SCALAR VELOCITY"], 0.1) == {"SCALAR VELOCITY": [2]}
    path = tmp_path / "points.csv"
    table.to_csv(path, index=False)
    with caplog.at_level("WARNING", logger="axqua"):
        hbc.warn_zero_variance(path, ["SCALAR VELOCITY", "FREE SURFACE"], 0.1)
        hbc.warn_zero_variance(path, ["SCALAR VELOCITY", "FREE SURFACE"], 0.1)  # a 2nd pass
    assert caplog.text.count("1 point(s) of SCALAR VELOCITY have an error of 0") == 1
    # the advice fits the quantity: a floor for a velocity, the instrument for a level
    assert "vel_err_floor" in caplog.text and "(FREE SURFACE_ERROR)" in caplog.text


# ------------------------------------------------------------------------- the job


def test_validation_is_a_job_of_the_calibration_capability():
    from axqua.core.capabilities import Capability
    from axqua.core.errors import ConfigError
    from axqua.jobs.model import KIND_META, JobKind, ValidationOptions, parse_kind

    meta = KIND_META[JobKind.VALIDATION]
    assert (meta.solver, meta.capability, meta.verb) == ("telemac",
                                                         Capability.CALIBRATION, "study")
    assert parse_kind("validation") is JobKind.VALIDATION is parse_kind("val")
    options = ValidationOptions.from_dict({"situation": "September 2025"})
    assert options.as_dict() == {"situation": "September 2025", "compare_only": False,
                                 "ncsize": None, "validate": True}
    with pytest.raises(ConfigError, match="unknown option"):
        ValidationOptions.from_dict({"split": 0.3})


def test_a_run_that_had_not_settled_says_so_in_the_record_the_plugin_reads(built, monkeypatch):
    """The note was added to the report after the record had been written, so the plugin
    showed the deviation of an unsettled run as a result (Isar trial, 2026-12-20)."""
    from types import SimpleNamespace

    from axqua.solvers.telemac import sortie
    from axqua.solvers.telemac.backend import TelemacBackend

    _calibrated(built)
    built.calibration.validation = [ValidationSituation(name="Sep", prescribed_flowrate=5.3,
                                                        prescribed_elevation=100.2)]
    monkeypatch.setattr(validation, "measurements", lambda cfg, situation: (None, None))
    monkeypatch.setattr(validation, "compare", lambda *a, **k: validation.ValidationReport(
        name="Sep", table=pd.DataFrame({"id": [1]}), summary={}))
    monkeypatch.setattr(TelemacBackend, "_launch", lambda self, cfg, **k: None)
    monkeypatch.setattr(sortie, "latest_sortie", lambda folder, cas: Path("listing"))
    time = np.arange(0.0, 601.0, 50.0)

    def note_of(outflow):
        monkeypatch.setattr(sortie, "read_sortie", lambda path: SimpleNamespace(
            time=time, gross_in=np.full(time.size, 5.3), gross_out=np.full(time.size, outflow)))
        report = TelemacBackend()._validation(built)
        record = Path(built.calibration_dir) / validation.FOLDER / "validation-sep.json"
        written = json.loads(record.read_text(encoding="utf-8"))
        assert written["notes"] == report.notes
        return " ".join(written["notes"])

    assert "had not reached a steady state" in note_of(2.65)
    assert "50.00 % of the inflow" in note_of(2.65)
    assert "steady state" not in note_of(5.3)


# ------------------------------------------------- measurement points and the model


def test_measurement_points_outside_the_model_are_left_out(fake_case, tmp_path):
    """A campaign includes the cross sections at which the inflow was gauged, upstream
    of the model. HydroBayesCal reads the nearest node of the model with no limit on the
    distance, so such a point would be compared with a node at the boundary."""
    import geopandas as gpd
    from shapely.geometry import Polygon

    from axqua import bayescal

    outline = tmp_path / "outline.gpkg"
    gpd.GeoDataFrame(geometry=[Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])],
                     crs="EPSG:25832").to_file(outline, driver="GPKG")
    fake_case.geodata.boundary = outline
    points = pd.DataFrame({"id": [1, 2, 3, 4], "x": [5.0, 50.0, 1.0, -3.0],
                           "y": [5.0, 5.0, 9.0, 5.0],
                           "SCALAR VELOCITY_DATA": [0.5, 0.9, 0.3, 0.7]})
    kept = bayescal._inside_the_model(fake_case, points)
    assert list(kept["SCALAR VELOCITY_DATA"]) == [0.5, 0.3]
    assert list(kept["id"]) == [1, 2]                    # numbered anew, without gaps
    assert len(points) == 4                              # the table given is untouched

    # without an outline that can be read, every point is kept rather than lost
    fake_case.geodata.boundary = tmp_path / "missing.gpkg"
    assert len(bayescal._inside_the_model(fake_case, points)) == 4
