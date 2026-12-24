"""The calibration of a catchment on its measured runoff and sediment (:mod:`axqua.hydrology.calibration`, step 9 of workflow IV). No simulation program and no HydroBayesCal run: the model is the made-up catchment of the soil survey tests."""

from __future__ import annotations

import json
import math
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
import survey_case

from axqua.config import RunoffRecord, load_config
from axqua.core.errors import ConfigError
from axqua.hydrology import calibration

CAS = """/ made up
TITLE : 'field'
RESULTS FILE : r2d-hydrology.slf
VARIABLES FOR GRAPHIC PRINTOUTS :
'U,V,S,B,H,M,N,O,R,Z,MAXZ,TMXZ,MAXV,TMXV,T*'
DURATION : 7200.0
TIME STEP : 0.25
GRAPHIC PRINTOUT PERIOD : 1200
LISTING PRINTOUT PERIOD : 240
COUPLING WITH : 'GAIA'
GAIA STEERING FILE : gaia.cas
"""


def _triangle(times, start=600.0, peak=1800.0, end=4200.0, top=0.05):
    """A hydrograph that rises to *top* at *peak* and falls to zero at *end*."""
    t = np.asarray(times, dtype=float)
    return np.interp(t, [start, peak, end], [0.0, top, 0.0])


@pytest.fixture
def catchment(tmp_path):
    import geopandas as gpd
    from shapely.geometry import LineString

    from axqua.solvers.telemac import greenampt

    case = survey_case.write_catchment(tmp_path)
    x0, y0 = survey_case.X0, survey_case.Y0
    gpd.GeoDataFrame({"Type (inflow/outflow)": ["outflow", "outflow"], "name": ["east edge", "west outlet"]},
                     geometry=[LineString([(x0 + 155, y0), (x0 + 300, y0)]), LineString([(x0, y0), (x0 + 150, y0)])],
                     crs="EPSG:25832").to_file(tmp_path / "geo" / "lb.gpkg", driver="GPKG")
    cfg = load_config(case)
    (Path(cfg.model_dir) / cfg.hydrology_cas_file).write_text(CAS)
    greenampt.write_runoff_routine(cfg)
    times = np.arange(0.0, 6001.0, 60.0)
    table = tmp_path / "geo" / "runoff.csv"
    table.write_text("time,discharge l/s\n" + "\n".join(f"{t:g},{1000 * q:.6f}" for t, q in zip(times, _triangle(times))) + "\n")
    cfg.hydrology.runoff_records = [RunoffRecord(line="West outlet", values=table, units="l/s", error=0.05)]
    return cfg


# --------------------------------------------------------------------------- #
# the measured runoff
# --------------------------------------------------------------------------- #


def test_a_dated_hydrograph_is_put_on_the_clock_of_the_rain(tmp_path):
    table = tmp_path / "gauge.csv"
    table.write_text("Datum;Abfluss [m3/s]\n2024-06-02 14:00;0,0\n2024-06-02 14:10;-999\n2024-06-02 14:20;0,25\n2024-06-02 14:30;0,1\n")
    record = RunoffRecord(line="a", values=table, clock_offset=-1.0)             # a gauge in CET, rain in UTC
    t, q = calibration.read_hydrograph(record, pd.Timestamp("2024-06-02 12:30"))
    assert t.tolist() == [1800.0, 3000.0, 3600.0] and q.tolist() == [0.0, 0.25, 0.1]
    with pytest.raises(ValueError, match="the rain series has none"):
        calibration.read_hydrograph(record, None)


@pytest.mark.parametrize("change, message", [
    ({"line": ""}, "names no outflow line"), ({"values": None}, "either a table of the discharge"),
    ({"volume": 3.0}, "either a table of the discharge"), ({"units": "cfs"}, "m3/s or l/s"),
    ({"error": 0.0}, "error is a share"), ({"sediment_yield": 0.0}, "calibrates nothing"),
    ({"sediment_yield": 2.0, "concentrations": "there"}, "either the sediment yield or the concentrations")])
def test_what_is_wrong_with_a_record_is_said(tmp_path, change, message):
    (tmp_path / "q.csv").write_text("t,q\n0,1\n")
    settings = {"line": "a", "values": tmp_path / "q.csv", **change}
    if settings.get("concentrations"):
        settings["concentrations"] = tmp_path / "q.csv"
    assert message in "; ".join(RunoffRecord(**settings).problems())


def test_the_records_of_a_case_file_are_read_with_their_paths(tmp_path):
    case = survey_case.write_catchment(tmp_path)
    (tmp_path / "geo" / "q.csv").write_text("t,q\n0,1\n")
    case.write_text(case.read_text().replace("hydrology:\n", "hydrology:\n  runoff_records:\n  - {line: west outlet, values: geo/q.csv, units: l/s}\n  - {line: east edge, volume: 3.5}\n", 1))
    first, second = load_config(case).hydrology.runoff_records
    assert first.values == tmp_path / "geo" / "q.csv" and first.units == "l/s" and first.problems() == []
    assert second.volume == 3.5 and second.problems() == []
    case.write_text(case.read_text().replace("units: l/s", "unit: l/s"))
    with pytest.raises(ValueError, match="unknown config keys"):
        load_config(case)


# --------------------------------------------------------------------------- #
# the targets
# --------------------------------------------------------------------------- #


def test_a_station_is_a_node_in_the_middle_of_its_line_as_the_result_stores_it(catchment):
    there = calibration.stations(catchment)
    assert set(there) == {"east edge", "west outlet"}
    west, east = there["west outlet"], there["east edge"]
    assert (west.boundary, east.boundary) == (1, 2)                       # TELEMAC counts from the south-west corner
    assert abs(west.x - survey_case.X0 - 75.0) <= 2 * survey_case.FIELD_STEP and west.y == np.float32(survey_case.Y0)
    assert west.x == float(np.float32(west.x))


def test_the_hydrograph_is_compared_at_printouts_of_the_runs(catchment):
    goal = calibration.targets(catchment, duration=7200.0)
    table = goal.table
    assert goal.quantity == "OUTFLOW" and goal.interval % 60.0 == 0.0
    assert len(table) <= calibration.READINGS + 3 and (table["time"] % goal.interval == 0.0).all()
    assert table["time"].min() <= 660.0 and table["time"].max() >= 4080.0  # the event, not the dry hours around it
    assert table["OUTFLOW_DATA"].to_numpy() == pytest.approx(_triangle(table["time"]), abs=1e-6)     # in m3/s
    top = table.loc[table["OUTFLOW_DATA"].idxmax()]
    assert top["OUTFLOW_ERROR"] == pytest.approx(math.hypot(0.05 * top["OUTFLOW_DATA"], 0.02 * 0.05))
    assert table["OUTFLOW_ERROR"].min() >= 0.02 * 0.05                     # also where nothing flows
    assert list(table.columns[:4]) == ["id", "x", "y", "z"]                # HydroBayesCal reads them by place


def test_a_run_that_ends_early_uses_the_readings_it_has(catchment):
    goal = calibration.targets(catchment, duration=3000.0)
    assert goal.table["time"].max() <= 3000.0 and "ends 1" in goal.notes[0]
    with pytest.raises(ConfigError, match="outside the time of the simulation"):
        calibration.targets(catchment, duration=300.0)


def test_one_volume_makes_all_records_volumes(catchment):
    catchment.hydrology.runoff_records.append(RunoffRecord(line="east edge", volume=12.0, error=0.2))
    goal = calibration.targets(catchment, duration=7200.0)
    assert goal.quantity == "OUTFLOW VOLUME" and goal.interval is None
    rows = goal.table.set_index("line")
    assert rows.loc["west outlet", "OUTFLOW VOLUME_DATA"] == pytest.approx(0.5 * 0.05 * 3600.0, rel=1e-3)
    assert rows.loc["east edge", "OUTFLOW VOLUME_ERROR"] == pytest.approx(2.4)


@pytest.mark.parametrize("records, message", [
    ([], "names no measured runoff"),
    ([RunoffRecord(line="south gate", volume=1.0)], "no outflow line is called"),
    ([RunoffRecord(line="east edge", volume=1.0), RunoffRecord(line="East Edge", volume=2.0)], "the same outflow line")])
def test_records_that_fit_no_line_are_refused(catchment, records, message):
    catchment.hydrology.runoff_records = records
    with pytest.raises(ConfigError, match=message):
        calibration.targets(catchment, duration=7200.0)


# --------------------------------------------------------------------------- #
# the parameters
# --------------------------------------------------------------------------- #


def _soil(cfg, text: str) -> None:
    Path(cfg.hydrology.soil_table).write_text(text)


def test_without_a_word_in_the_table_the_large_soils_get_a_factor_of_four(catchment, monkeypatch):
    found = calibration.soil_parameters(catchment)
    assert [p.name for p in found] == ["f.HMP_LKS1", "f.HMP_LKS2"]
    assert found[0].max == pytest.approx(math.log10(4.0), abs=1e-5) and found[0].min == -found[0].max
    monkeypatch.setattr(calibration, "zone_shares", lambda cfg: {1: 0.95, 2: 0.05})
    assert [p.name for p in calibration.soil_parameters(catchment)] == ["f.HMP_LKS1"]


def test_the_ranges_of_the_soil_table_are_used(catchment):
    _soil(catchment, "zone_id,texture,ks_mm_h,theta_i,ks_min,ks_max,theta_i_min,theta_i_max,calibration\n"
                     "1,silt loam,6.5,0.2,3.25,65,0.15,0.3,\n2,sandy loam,,0.15,,,,,no\n")
    ks, theta = calibration.soil_parameters(catchment)
    assert (ks.name, ks.min, ks.max) == ("f.HMP_LKS1", pytest.approx(math.log10(0.5), abs=1e-5), pytest.approx(1.0))
    assert (theta.name, theta.min, theta.max) == ("f.HMP_THI1", 0.15, 0.3)
    _soil(catchment, "zone_id,texture,theta_i,calibration\n1,silt loam,0.2,yes\n2,sealed,,yes\n")
    assert [p.name for p in calibration.soil_parameters(catchment)] == ["f.HMP_LKS1"]      # nothing infiltrates in the other
    _soil(catchment, "zone_id,texture,theta_i,ks_min,ks_max\n1,silt loam,0.2,8,4\n2,sandy loam,0.2,,\n")
    with pytest.raises(ConfigError, match="are no range"):
        calibration.soil_parameters(catchment)


def test_the_soil_table_keeps_its_ranges_when_it_is_written_again(catchment, tmp_path):
    from axqua.hydrology import soil

    _soil(catchment, "zone_id,texture,theta_i,ks_min,ks_max,calibration\n1,silt loam,0.2,2,20,yes\n2,sandy loam,0.15,,,no\n")
    zones = soil.case_zones(catchment)
    again = soil.read_soil_table(soil.write_soil_table(tmp_path / "again.csv", zones))
    assert {k: z.calibration for k, z in again.items()} == {1: {"ks_min": 2.0, "ks_max": 20.0, "calibrate": True}, 2: {"calibrate": False}}


def test_a_hydrograph_determines_three_parameters_and_a_volume_one(catchment):
    goal = calibration.targets(catchment, duration=7200.0)
    found = calibration.parameters(catchment, goal.quantity)
    assert [p.name for p in found] == ["zone10", "zone30", "zone40", "f.HMP_LKS1", "f.HMP_LKS2"]
    assert "Manning n" in found[0].comment
    with pytest.raises(ConfigError, match="1 hydrograph cannot determine 5 parameters.*at most 3"):
        calibration.check_sufficiency(found, goal)
    calibration.check_sufficiency(found[:3], goal)
    catchment.hydrology.runoff_records = [RunoffRecord(line="west outlet", volume=40.0)]
    goal = calibration.targets(catchment, duration=7200.0)
    found = calibration.parameters(catchment, goal.quantity)
    assert [p.name for p in found] == ["f.HMP_LKS1", "f.HMP_LKS2"]          # a volume says nothing about the roughness
    with pytest.raises(ConfigError, match="1 runoff volume cannot determine 2"):
        calibration.check_sufficiency(found, goal)


# --------------------------------------------------------------------------- #
# the runs
# --------------------------------------------------------------------------- #


def _one_soil(cfg):
    """Few enough parameters for one hydrograph."""
    _soil(cfg, "zone_id,texture,theta_i,ks_min,ks_max\n1,silt loam,0.2,2,20\n2,sandy loam,0.15,,\n")
    table = Path(cfg.geodata.roughness_table)
    table.write_text(table.read_text().replace("0.48,yes", "0.48,no").replace("0.8,yes", "0.8,no"))
    return cfg


def test_the_runs_are_the_hydrology_run_with_its_sediment_and_other_printouts(catchment):
    from axqua.calibration import emit_hbc_config
    from axqua.solvers.telemac.steering import read_cas_values

    c, goal, found, csv = calibration.prepare(_one_soil(catchment))
    assert [p.name for p in found] == ["zone40", "f.HMP_LKS1"]
    path = Path(c.model_path(calibration.CAS))
    values = read_cas_values(path, "RESULTS FILE", "GRAPHIC PRINTOUT PERIOD", "VARIABLES FOR GRAPHIC PRINTOUTS", "COUPLING WITH", "DURATION")
    assert values["RESULTS FILE"] == "r2d-hydrology-calibration.slf" and values["VARIABLES FOR GRAPHIC PRINTOUTS"] == "'H,O,R,Z'"
    assert float(values["GRAPHIC PRINTOUT PERIOD"]) * 0.25 == goal.interval
    assert values["COUPLING WITH"] == "'GAIA'"                            # the user, 2026-12-23: the sediment stays in
    assert (Path(c.model_dir) / c.hydrology_cas_file).read_text() == CAS
    text = emit_hbc_config(c, csv, parameters=found, measurement_share=0.0, point_time_column=calibration.TIME).read_text()
    space: dict = {}
    exec(compile(text.split("\nfrom hydroBayesCal")[0], "config", "exec"), space)  # noqa: S102 - written by aXqua
    assert space["hydrodynamic_simulation"]["control_file"] == calibration.CAS
    assert space["hydrodynamic_simulation"]["fortran_file"] == "runoff_greenampt.f"
    assert space["extraction"]["point_time_column"] == "time"
    assert space["calibration"]["calibration_quantities"] == ["OUTFLOW"] and space["calibration"]["measurement_error"] == 0.0
    assert "in ['OUTFLOW']" in text                                        # HydroBayesCal is told the name


def test_the_routine_with_the_tested_values_is_put_back(catchment):
    from axqua import bayescal

    cfg = catchment
    routine = Path(cfg.model_path(cfg.user_fortran_dir)) / calibration.ROUTINE
    built = routine.read_text()
    with bayescal.case_as_built(cfg):
        routine.write_text("changed by the last run")
    assert routine.read_text() == built
    # a killed calibration of the sediment leaves its copy in a folder of its own
    kept = Path(cfg.calibration_dir) / calibration.SEDIMENT_FOLDER / bayescal.AS_BUILT / cfg.user_fortran_dir / calibration.ROUTINE
    kept.parent.mkdir(parents=True)
    kept.write_text(built)
    routine.write_text("changed by the last run")
    assert bayescal.restore_as_built(cfg) and routine.read_text() == built
    assert not bayescal.restore_as_built(cfg)


def test_a_case_of_an_older_axqua_has_to_be_built_again(catchment):
    routine = Path(catchment.model_path(catchment.user_fortran_dir)) / calibration.ROUTINE
    routine.write_text("      END\n")
    with pytest.raises(ConfigError, match="older aXqua"):
        calibration.prepare(catchment)
    (Path(catchment.model_dir) / catchment.hydrology_cas_file).unlink()
    with pytest.raises(ConfigError, match="not built"):
        calibration.prepare(catchment)


# --------------------------------------------------------------------------- #
# the sediment
# --------------------------------------------------------------------------- #


def _with_sediment(cfg):
    m = cfg.morphodynamics
    m.enabled, m.mud_erosion_shear = True, 0.5
    m.sediment_classes = [{"diameter": 2e-5, "type": "CO"}]
    return cfg


def test_the_yield_is_the_discharge_times_the_concentration(catchment, tmp_path):
    record = catchment.hydrology.runoff_records[0]
    samples = tmp_path / "samples.csv"
    samples.write_text("time,concentration g/l\n600,4\n2000,4\n4200,4\n")
    record.concentrations = samples
    curve = calibration.read_hydrograph(record)
    mass, outside = calibration.sediment_yield(record, curve)
    assert mass == pytest.approx(4.0 * 90.0, rel=1e-3) and outside == pytest.approx(0.0, abs=1e-6)       # 90 m3 at 4 kg/m3
    samples.write_text("time,concentration g/l\n3600,4\n3700,4\n3800,4\n")
    assert calibration.sediment_yield(record, curve)[1] > calibration.UNSAMPLED
    _with_sediment(catchment)
    with pytest.raises(ConfigError, match="before the first or after the last sediment sample"):
        calibration.targets(catchment, duration=7200.0, sediment=True)


def test_the_sediment_is_calibrated_after_the_runoff_in_a_folder_of_its_own(catchment):
    cfg = _one_soil(catchment)
    with pytest.raises(ConfigError, match="no suspended sediment"):
        calibration.prepare(cfg, sediment=True)
    _with_sediment(cfg)
    with pytest.raises(ConfigError, match="names no measured sediment"):
        calibration.prepare(cfg, sediment=True)
    cfg.hydrology.runoff_records[0].sediment_yield = 55.0
    c, goal, found, csv = calibration.prepare(cfg, sediment=True)
    assert goal.quantity == "SEDIMENT YIELD" and goal.table["SEDIMENT YIELD_ERROR"].tolist() == [pytest.approx(11.0)]
    assert [(p.name, p.min, p.max) for p in found] == [(calibration.MUD_SHEAR, 0.125, 2.0)]
    assert csv.parent == Path(cfg.calibration_dir) / "sediment" and Path(c.model_dir) == Path(cfg.model_dir)
    # a keyword of GAIA in the parameter list belongs to this calibration and not to that of the runoff
    from axqua.config import CalibrationParameter

    cfg.calibration.parameters = [CalibrationParameter("gaiaLAYERS PARTHENIADES CONSTANT 1", 1e-4, 1e-2)]
    assert [p.name for p in calibration.parameters(cfg, calibration.SEDIMENT)] == ["gaiaLAYERS PARTHENIADES CONSTANT 1"]
    assert not any(p.name.startswith("gaia") for p in calibration.parameters(cfg, calibration.DISCHARGE))


def test_a_value_per_soil_zone_outranks_the_keyword(catchment):
    """GAIA takes the bed from the start file of the soil zones where the file has the variable, so a calibration of the keyword would run the same model every time."""
    from axqua.core import selafin

    cfg = _with_sediment(catchment)
    found = calibration.sediment_parameters(cfg)
    x, y = np.array([0.0, 1.0, 0.0]), np.array([0.0, 0.0, 1.0])

    def start(*names):
        selafin.write_geometry(cfg.model_path("gaia-start.slf"), x, y, np.array([[1, 2, 3]]), np.array([1, 2, 3]), np.zeros(3), extra=[(n, "", np.ones(3)) for n in names])

    start("LAYER1  THICKNES", "LAYER1  CONC")                              # zones that differ in their texture only
    calibration.check_keywords(cfg, found)
    start("LAYER1  THICKNES", "LAYER1  CONC", "LAYER1  TOCEMU")
    with pytest.raises(ConfigError, match="Remove the column mud_erosion_shear|per zone, which outranks"):
        calibration.check_keywords(cfg, found)


# --------------------------------------------------------------------------- #
# the job and the report
# --------------------------------------------------------------------------- #


def test_the_backend_runs_it_and_refuses_the_calibrations_of_a_river(catchment, monkeypatch):
    from axqua.core.capabilities import Capability
    from axqua.jobs.model import CalibrationOptions
    from axqua.solvers.telemac import spec
    from axqua.solvers.telemac.backend import BACKEND

    assert CalibrationOptions(sediment=True).sediment
    assert spec.SPEC.status(catchment).capability(Capability.CALIBRATION).configured
    seen = []
    monkeypatch.setattr(calibration, "run", lambda cfg, **kw: seen.append(kw) or 0)
    BACKEND.study(catchment, Capability.CALIBRATION, sediment=True, prepare_only=True)
    assert seen == [{"sediment": True, "prepare_only": True, "resume": False, "extend": False}]
    for option in ({"heat": True}, {"validate": True}, {"flows": [{}]}):
        with pytest.raises(ConfigError, match="not available in the hydrology mode"):
            BACKEND.study(catchment, Capability.CALIBRATION, **option)
    catchment.hydrology.enabled = False
    with pytest.raises(ConfigError, match="hydrology mode only"):
        BACKEND.study(catchment, Capability.CALIBRATION, sediment=True)


def test_the_report_names_the_soil_and_the_land_cover(catchment):
    from axqua import calibration_report as report

    zone = {"name": "zone40", "zone": 40, "law": 4, "cover": report._zone_names(catchment)[40]}
    assert report._labels(zone) == ("Zone 40 (cropland)", "Manning n (s/m$^{1/3}$)") and not report._length(zone)
    assert report._value_text(0.0467, report._length(zone), "zone40") == "0.0467"
    ks = {"name": "f.HMP_LKS1", "zone": None}
    assert report._labels(ks)[0] == "Soil zone 1: Ks" and report._value_text(math.log10(2.0), False, "f.HMP_LKS1") == "Ks x 2.00"
    assert report._labels({"name": calibration.MUD_SHEAR, "zone": None})[0] == "Critical shear stress of the mud"
    river = {"name": "zone4", "zone": 4, "law": 5}
    assert report._labels(river) == ("Zone 4", "ks (cm)") and report._value_text(0.05, report._length(river), "zone4") == "5.0 cm"


@pytest.mark.parametrize("sediment", [False, True])
def test_the_figure_shows_the_measured_and_the_simulated_values(catchment, tmp_path, sediment):
    cfg = catchment
    if sediment:
        _with_sediment(cfg).hydrology.runoff_records[0].sediment_yield = 55.0
    goal = calibration.targets(cfg, duration=7200.0, sediment=sediment)
    folder = tmp_path / "calibration"
    data = folder / "auto-saved-results-HydroBayesCal" / "calibration-data" / goal.quantity
    data.mkdir(parents=True)
    goal.table.to_csv(folder / calibration.POINTS, index=False)
    measured = goal.table.set_index("id")[f"{goal.quantity}_DATA"]
    (data / "extraction-data-detailed.json").write_text(json.dumps(
        {str(i): [{goal.quantity: factor * v} for factor in (0.5, 1.02, 1.6)] for i, v in measured.items()}))
    points, quantity, values = calibration.runs_at_points(folder)
    assert quantity == goal.quantity and values.shape == (3, len(points))
    assert calibration.best_run(points, quantity, values) == 1
    assert calibration.plot_runoff(folder, tmp_path / "runoff.png").stat().st_size > 10_000
    assert calibration.runs_at_points(folder) is not None


def test_a_stand_in_without_a_friction_block_still_gets_a_label():
    from axqua.calibration import roughness_name

    assert roughness_name(SimpleNamespace()) == "ks [m] (Nikuradse)"


def test_the_command_names_the_lines_and_what_was_measured_there(catchment, tmp_path, capsys):
    """What the tab *Measured runoff* of the data wizard shows."""
    from axqua.hydrologycli import run_hydrology

    case = tmp_path / "field.axq-case"
    case.write_text(case.read_text().replace("hydrology:\n", "hydrology:\n  runoff_records:\n  - {line: west outlet, values: geo/runoff.csv, units: l/s}\n", 1))
    assert run_hydrology(["lines", str(case), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    data = data.get("data", data)
    assert [line["name"] for line in data["lines"]] == ["east edge", "west outlet"]
    record, = data["runoff_records"]
    assert record["values"] == "geo/runoff.csv" and record["units"] == "l/s" and "volume" not in record


@pytest.mark.parametrize(("header", "units", "peak"), [("time,Q [l/s]", "l/s", 0.1), ("time,Q (m³/s)", "m3/s", 100.0), ("time,runoff", "l/s", 0.1),
                                                       ("time,Q [l/s]", "m3/s", None), ("time,Q [m3/s]", "l/s", None), ("time,Q [m3/h]", "m3/s", None), ("time,flow l/min", "l/s", None),
                                                       ("time,Q l s-1", "m3/s", None), ("time,Q l/s corrected", "m3/s", None), ("time,Abfluss Kanal/Süd", "m3/s", 100.0), ("time,Qm3/s", "m3/s", 100.0)])
def test_a_unit_in_the_header_has_to_be_that_of_the_record(tmp_path, header, units, peak):
    table = tmp_path / "gauge.csv"
    table.write_text(header + "\n0,1\n600,100\n1200,2\n")
    record = RunoffRecord(line="ditch", values=table, units=units)
    if peak is None:
        with pytest.raises(ValueError, match="and the record in"):
            calibration.read_hydrograph(record)
    else:
        assert calibration.read_hydrograph(record)[1].max() == pytest.approx(peak)


def test_a_concentration_in_mg_per_liter_is_converted(tmp_path):
    flow = (np.array([0.0, 600.0, 1200.0]), np.array([0.0, 0.1, 0.0]))
    masses = []
    for header, factor in (("time,SSC [g/l]", 1.0), ("time,SSC [mg/l]", 1000.0), ("time,concentration", 1.0)):
        table = tmp_path / "samples.csv"
        table.write_text(header + "".join(f"\n{t},{2.0 * factor:g}" for t in (0, 600, 1200)) + "\n")
        masses.append(calibration.sediment_yield(RunoffRecord(line="ditch", values=table, concentrations=table), flow)[0])
    assert masses == pytest.approx([120.0] * 3)


def test_a_run_without_values_is_never_the_best(tmp_path):
    points = pd.DataFrame({"OUTFLOW_DATA": [1.0, 2.0], "OUTFLOW_ERROR": [0.1, 0.1]})
    values = np.array([[np.nan, np.nan], [1.5, 2.5], [1.0, np.nan], [1.1, 2.1]])
    assert calibration.best_run(points, "OUTFLOW", values) == 3
    assert calibration.best_run(points, "OUTFLOW", values[[0, 2]]) is None
