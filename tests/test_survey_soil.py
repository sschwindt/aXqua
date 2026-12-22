"""The survey of the soil, the rain and the runoff of a catchment (``axqua.survey.soil``), on the made-up field of ``survey_case.write_catchment``.

No test reaches the internet: every plan is made offline, and ``conditions._get`` raises.
"""

from __future__ import annotations

import math
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
import survey_case

from axqua.survey import conditions, factsheet, field, planner, soil
from axqua.survey.field import SurveyError
from axqua.survey.settings import SurveySettings

X0, Y0 = survey_case.X0, survey_case.Y0


@pytest.fixture(autouse=True)
def no_internet(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a test reached for the internet")

    monkeypatch.setattr(conditions, "_get", refuse)


def load(case):
    from axqua.config import load_config

    return load_config(case)


@pytest.fixture(scope="module")
def catchment(tmp_path_factory):
    """``(cfg, flow)`` of the field with the volumes of its outflow lines."""
    cfg = load(survey_case.write_catchment(tmp_path_factory.mktemp("field")))
    return cfg, field.load_field(cfg)


@pytest.fixture(scope="module")
def plan(catchment):
    cfg, flow = catchment
    return soil.plan_soil(cfg, flow, settings(), survey_case.FARM)


def settings(**soil_settings) -> SurveySettings:
    return SurveySettings.from_dict({"kinds": ["soil"], "time": {"start": "08:00"}, "soil": soil_settings})


# --------------------------------------------------------------------------- #
# the numbers from the literature
# --------------------------------------------------------------------------- #


def test_the_spread_of_soil_moisture_grows_with_the_extent_as_famiglietti_found():
    assert soil.moisture_spread(2.5) == pytest.approx(0.036)
    assert soil.moisture_spread(50000.0) == pytest.approx(0.071)
    assert soil.moisture_spread(800.0) == pytest.approx(0.053)
    assert soil.moisture_spread(0.1) == pytest.approx(0.036) and soil.moisture_spread(1e6) == pytest.approx(0.071)    # held at the ends
    extents = np.geomspace(1.0, 1e5, 40)
    assert np.all(np.diff([soil.moisture_spread(e) for e in extents]) >= 0)


def test_a_sample_size_is_the_smallest_that_meets_its_own_t():
    from scipy.stats import t as student

    for spread, accuracy in ((0.047, 0.03), (0.053, 0.02), (0.684, math.log(2.0)), (0.05, 0.01)):
        n = soil.sample_size(spread, accuracy)
        assert (student.ppf(0.975, n - 1) * spread / accuracy) ** 2 <= n
        assert (student.ppf(0.975, n - 2) * spread / accuracy) ** 2 > n - 1


def test_the_tests_and_cores_follow_the_spread_of_ks_and_of_the_bulk_density():
    assert soil.ks_tests(2.0) == 7       # CV 77.3 % of Ks (Usowicz and Lipiec 2021): s(ln Ks) = 0.684
    assert soil.ks_tests(3.0) < soil.ks_tests(2.0)
    assert soil.soil_cores(0.05) == 6    # CV 8.9 % of 1.413 g/cm3: the porosity spreads by 0.047
    assert soil.soil_cores(0.03) > soil.soil_cores(0.05)
    assert soil.sample_size(0.047, 0.03) < soil.sample_size(0.047, 0.02)


def test_the_settings_of_the_soil_survey_are_checked():
    assert not SurveySettings().problems()
    assert any("one infiltration test at a time" in text for text in settings(rings=0).problems())
    assert any("larger than 1" in text for text in settings(ks_factor=1.0).problems())
    assert any("'auto', 'dem' or 'none'" in text for text in settings(erosion="lidar").problems())


# --------------------------------------------------------------------------- #
# the catchment
# --------------------------------------------------------------------------- #


def test_a_case_in_the_hydrology_mode_plans_on_its_hydrology_result(catchment):
    cfg, flow = catchment
    assert field.result_path(cfg).name == "r2d-hydrology.slf"
    assert flow.source.endswith("r2d-hydrology.slf")


def test_the_outflow_lines_are_numbered_as_telemac_numbers_them(catchment):
    cfg, flow = catchment
    lines = soil.outflow_lines(cfg, flow)
    assert [line["index"] for line in lines] == [1, 2]
    assert [line["kind"] for line in lines] == ["outflow", "outflow"]
    assert all(np.allclose(flow.y[line["nodes"]], Y0) for line in lines)
    assert flow.x[lines[0]["nodes"]].max() < X0 + 150.0 < X0 + 155.0 < flow.x[lines[1]["nodes"]].min()
    assert soil.outlet_volumes(cfg)[1]["volume"] == -80.0


def test_the_parts_are_soil_and_land_cover_without_sealed_ground_the_largest_first(plan):
    parts = plan["summary"]["parts"]
    assert [p["label"] for p in parts] == ["sandy loam, cropland", "silt loam, cropland", "sandy loam, grassland", "silt loam, grassland"]
    assert all(a["area"] >= b["area"] for a, b in zip(parts, parts[1:]))
    assert not any("building" in p["label"] for p in parts)
    assert any("tree cover" in text and "at most 4" in text for text in plan["warnings"])     # the fifth part is named, not dropped in silence


def test_every_part_gets_its_tests_cores_and_readings(plan):
    s = plan["summary"]
    for part in s["parts"]:
        assert part["tests"] == soil.ks_tests(2.0) and part["cores"] == soil.soil_cores(0.05)
        assert part["places"] >= max(part["tests"], part["cores"], 3)
    assert s["moisture"] == s["places"] >= s["moisture_needed"] == soil.sample_size(s["spread"], 0.03)


def test_places_keep_off_the_edge_and_off_sealed_ground(plan):
    places = [r for r in plan["points"] if r["what"] == "place"]
    for row in places:
        x, y = row["x"] - X0, row["y"] - Y0
        assert 10.0 <= x <= 290.0 and 10.0 <= y <= 190.0
        assert not (140.0 <= x <= 160.0 and 160.0 <= y <= 180.0)     # the building
        assert x > 30.0                                             # the trees are not surveyed
    xy = np.array([(r["x"], r["y"]) for r in places])
    gaps = np.hypot(*(xy[:, None, :] - xy[None, :, :]).transpose(2, 0, 1)) + np.eye(len(xy)) * 1e9
    assert gaps.min() >= 10.0                                       # twice the edge length of the mesh


def test_the_rain_gauge_stands_in_the_open(plan):
    gauges = [r for r in plan["points"] if r["what"] == soil.GAUGE]
    assert len(gauges) == 1
    x, y = gauges[0]["x"] - X0, gauges[0]["y"] - Y0
    assert x > 30.0 and not (140.0 <= x <= 160.0 and 160.0 <= y <= 180.0)


def test_runoff_stations_stand_at_the_outflow_lines_that_drain_enough(catchment, plan):
    cfg, flow = catchment
    stations = sorted((r for r in plan["points"] if r["what"] == soil.RUNOFF), key=lambda r: r["line"])
    assert [(r["line"], r["share"], r["outlet"]) for r in stations] == [(1, 0.8, "normal_depth"), (2, 0.2, "overfall")]
    assert all(r["y"] == pytest.approx(Y0) for r in stations)
    assert abs(stations[0]["x"] - (X0 + 75.0)) <= 10.0               # where the runoff of the model runs
    assert any("cannot be gauged as a whole" in text and "line 2" in text for text in plan["warnings"])
    only = soil.plan_soil(cfg, flow, settings(outlet_share=0.5), survey_case.FARM)
    assert [r["line"] for r in only["points"] if r["what"] == soil.RUNOFF] == [1]


def test_without_the_volumes_every_outflow_line_gets_a_station(tmp_path):
    cfg = load(survey_case.write_catchment(tmp_path, volumes=False))
    found = soil.plan_soil(cfg, field.load_field(cfg), settings(), survey_case.FARM)
    assert sorted(r["line"] for r in found["points"] if r["what"] == soil.RUNOFF) == [1, 2]
    assert any("boundary-volumes.csv" in text for text in found["warnings"])


def test_the_moisture_is_read_first_and_within_a_few_hours(plan):
    timeline = [r for r in plan["timeline"] if r["kind"] == "measure"]
    reading = [r["what"].startswith("Soil moisture") for r in timeline]
    assert reading == sorted(reading, reverse=True)                  # all readings before any other work
    assert plan["summary"]["moisture_hours"] <= soil.MOISTURE_HOURS
    assert not any("soil dries" in text for text in plan["warnings"])
    places = [r for r in plan["points"] if r["what"] == "place"]
    assert all(r["moisture_day"] == 1 and r["moisture_start"] for r in places)
    assert [r["label"] for r in places] == [f"P{k:02d}" for k in range(1, len(places) + 1)]


def test_the_timetable_names_stretches_of_the_round(plan):
    rows = factsheet.overview_rows("soil", plan)
    assert rows[0][2].startswith("Soil moisture at P01 to P")
    worked = [r for r in plan["timeline"] if r["kind"] == "measure" and not r["what"].startswith("Soil moisture") and r["what"].split()[-1].startswith("P")]
    labels = [r["what"].split()[-1] for r in worked]
    assert labels == sorted(labels)                                  # the soil work follows the labels


def test_parallel_rings_shorten_the_survey(catchment):
    cfg, flow = catchment
    one = soil.plan_soil(cfg, flow, settings(rings=1), survey_case.FARM)["summary"]
    three = soil.plan_soil(cfg, flow, settings(rings=3), survey_case.FARM)["summary"]
    assert three["working_minutes"] < one["working_minutes"]


def test_a_slowly_draining_soil_is_named(tmp_path, plan):
    assert not any("takes hours" in text for text in plan["warnings"])      # silt loam 6.5 and sandy loam 10.9 mm/h (Rawls 1983)
    case = survey_case.write_catchment(tmp_path)
    table = tmp_path / "geo" / "soil.csv"
    table.write_text(table.read_text().replace("silt loam", "clay"))
    cfg = load(case)
    found = soil.plan_soil(cfg, field.load_field(cfg), settings(), survey_case.FARM)
    assert any("'clay, cropland'" in text and "takes hours" in text for text in found["warnings"])


def test_without_an_access_point_places_are_chosen_and_nothing_is_walked(catchment):
    cfg, flow = catchment
    found = soil.plan_soil(cfg, flow, settings(), None)
    assert found["points"] and not found["paths"] and not found["timeline"]
    assert any("no access point" in text for text in found["warnings"])


def test_erosion_needs_control_points_on_ground_that_cannot_move(tmp_path):
    cfg = load(survey_case.write_catchment(tmp_path, sediment=True))
    found = soil.plan_soil(cfg, field.load_field(cfg), settings(), survey_case.FARM)
    s = found["summary"]
    assert s["erosion"] == "dem" and s["control_points"] == 6
    assert s["detectable"] == pytest.approx(1.96 * math.hypot(0.03, 0.03), abs=1e-3)
    checks = [r for r in found["points"] if r["what"] == soil.CONTROL]
    assert len(checks) == 6
    on_roof = [r for r in checks if 140.0 <= r["x"] - X0 <= 160.0 and 160.0 <= r["y"] - Y0 <= 180.0]
    assert on_roof and all(r["tasks"] == "control point on sealed ground" for r in on_roof)       # the only sealed ground is taken
    assert s["marks"] == 6 - len(on_roof) and any("set a mark" in text for text in found["warnings"])
    xy = np.array([(r["x"], r["y"]) for r in checks])
    gaps = np.hypot(*(xy[:, None, :] - xy[None, :, :]).transpose(2, 0, 1)) + np.eye(len(xy)) * 1e9
    assert gaps.min() >= 0.5 * s["extent"] / math.sqrt(6) - 1e-6                                     # spread over the catchment, not on one roof


def test_no_erosion_survey_unless_the_case_computes_sediment(plan):
    assert plan["summary"]["erosion"] == "none" and not any(r["what"] == soil.CONTROL for r in plan["points"])


def test_a_river_case_is_refused_and_named_in_the_plan(tmp_path):
    cfg = load(survey_case.write_case(tmp_path))
    with pytest.raises(SurveyError, match="hydrology mode"):
        soil.plan_soil(cfg, field.load_field(cfg), settings(), survey_case.ACCESS)


# --------------------------------------------------------------------------- #
# the plan folder
# --------------------------------------------------------------------------- #


def test_a_soil_plan_writes_its_layers_map_and_one_page_factsheet(tmp_path):
    import geopandas as gpd

    cfg = load(survey_case.write_catchment(tmp_path))
    survey_case.set_points(cfg, access=survey_case.FARM)
    result = planner.make_plan(cfg, settings(), online=False, case_name="field")
    files = result["files"]["soil"]
    for key in ("map", "map_pdf", "factsheet"):
        assert files[key] and Path(files[key]).is_file()
    assert result["layers"]["soil_points"] == len(result["plans"]["soil"]["points"])
    assert result["layers"]["soil_parts"] == 4
    gpkg = planner.gpkg_path(cfg)
    points = gpd.read_file(gpkg, layer="soil_points")
    assert {"label", "tasks", "part", "ks_mm_h", "runoff_share", "moisture_time"} <= set(points.columns)
    parts = gpd.read_file(gpkg, layer="soil_parts")
    assert parts.crs.to_epsg() == 25832 and parts.geometry.area.sum() == pytest.approx(sum(p["area"] for p in result["plans"]["soil"]["summary"]["parts"]), rel=0.02)
    assert not any("roughness zone" in text for text in result["notes"])    # the calibration parameters are not what a soil survey places by


def test_a_water_survey_of_a_hydrology_case_says_what_its_flow_field_is(tmp_path):
    cfg = load(survey_case.write_catchment(tmp_path))
    survey_case.set_points(cfg, access=survey_case.FARM)
    notes = planner._of_the_catchment(cfg, SurveySettings(kinds=["temperature"]))
    assert any("no steady flow" in text for text in notes) and any("Soil, rain and runoff" in text for text in notes)
    assert planner._of_the_catchment(cfg, SurveySettings(kinds=["soil"])) == []


@pytest.mark.skipif(shutil.which("soffice") is None or shutil.which("pdfinfo") is None, reason="needs LibreOffice and pdfinfo")
def test_the_factsheet_of_the_soil_survey_is_one_page(tmp_path):
    cfg = load(survey_case.write_catchment(tmp_path / "case"))
    survey_case.set_points(cfg, access=survey_case.FARM)
    sheet = planner.make_plan(cfg, settings(), online=False, case_name="field")["files"]["soil"]["factsheet"]
    env = {"HOME": str(tmp_path / "home"), "PATH": "/usr/bin:/bin"}
    done = subprocess.run(["soffice", "--headless", f"-env:UserInstallation=file://{tmp_path / 'profile'}", "--convert-to", "pdf", "--outdir", str(tmp_path), sheet], capture_output=True, text=True, timeout=300, env=env)
    assert done.returncode == 0, done.stderr
    info = subprocess.run(["pdfinfo", str(tmp_path / "survey-factsheet-soil.pdf")], capture_output=True, text=True).stdout
    assert next(line.split()[1] for line in info.splitlines() if line.startswith("Pages:")) == "1"


def test_the_command_plans_the_soil_and_names_it_in_its_text(tmp_path, capsys):
    from axqua.surveycli import _plan_lines, run_survey

    case = survey_case.write_catchment(tmp_path)
    survey_case.set_points(load(case), access=survey_case.FARM)
    assert run_survey(["plan", str(case), "--kinds", "soil", "--start", "08:00", "--offline"]) == 0
    out = capsys.readouterr().out
    assert "Soil, rain and runoff of a catchment: 28 places, 28 infiltration tests, 24 soil cores, 2 runoff stations" in out
    boat = {"folder": "/p", "files": {"boat": {"factsheet": "/p/f.odt", "map_pdf": "/p/m.pdf"}}, "plans": {"boat": {"summary": {"stations": 4, "transects": 2}}}, "skipped": {}, "notes": []}
    assert "4 stations, 2 transect sections" in _plan_lines(boat)[1]                 # the boat had no line and stopped the text output


def test_places_lie_at_the_centers_of_pieces_of_equal_area_not_at_the_edges():
    from axqua.survey.soil import coverage

    gx, gy = np.meshgrid(np.arange(0.5, 100), np.arange(0.5, 100))
    xy = np.column_stack([gx.ravel(), gy.ravel()])
    picks = coverage(xy, np.ones(len(xy)), 4)
    assert sorted(map(tuple, np.round(xy[picks] / 25).astype(int))) == [(1, 1), (1, 3), (3, 1), (3, 3)]   # the quadrant centers
    one = coverage(xy, np.ones(len(xy)), 1)
    assert np.allclose(xy[one[0]], [49.5, 49.5], atol=1.0)                            # a single place, the logger, at the center
    assert len(coverage(xy[:3], np.ones(3), 5)) == 3                                 # never more places than nodes
