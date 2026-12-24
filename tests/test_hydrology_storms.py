"""The runoff of a run beside the measurements, and the case of another storm (:mod:`axqua.hydrology.comparison`, :mod:`axqua.hydrology.storms`), the validation of workflow IV. No simulation program: the listing and the calibration are written here."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path

import numpy as np
import pytest
from test_hydrology_calibration import catchment  # noqa: F401 - the fixture
from test_hydrology_convergence import _listing

from axqua.config import RunoffRecord, load_config
from axqua.core.errors import ConfigError
from axqua.hydrology import calibration, comparison, storms


def test_the_efficiency_is_one_for_a_perfect_model_and_zero_for_the_mean():
    measured = np.array([0.0, 1.0, 3.0, 1.0])
    assert comparison.efficiency(measured, measured) == 1.0
    assert comparison.efficiency(measured, np.full(4, measured.mean())) == pytest.approx(0.0)
    assert comparison.efficiency(np.ones(4), measured) is None
    assert comparison._two(0.9973) == "0.997" and comparison._two(0.5) == "0.50"


def test_the_hydrographs_are_compared_over_their_common_time():
    t = np.arange(0.0, 3601.0, 60.0)
    q = np.interp(t, [600.0, 1500.0, 3000.0], [0.0, 0.044, 0.0])
    times = np.arange(300.0, 5001.0, 300.0)                                 # the gauge goes on after the run
    row = comparison.hydrograph_row(times, np.interp(times, [600.0, 1200.0, 3000.0], [0.0, 0.04, 0.0]), t, q, 0.1)
    assert row["readings"] == 12
    assert row["peak_difference"] == pytest.approx(0.1) and row["peak_delay_s"] == 300.0
    assert row["volume_difference"] == pytest.approx(0.1, abs=0.01)         # both triangles last 2400 s
    assert 0.7 < row["efficiency"] < 1.0 and 0.0 < row["within_error"] < 1.0


def test_a_run_is_compared_with_every_record_of_the_case(catchment, tmp_path):  # noqa: F811
    cfg = catchment
    listing = _listing(cfg.model_dir)                                       # 8 L/s at the west outlet, 2 at the east edge
    times = np.arange(60.0, 1260.0, 60.0)
    table = tmp_path / "geo" / "west.csv"
    table.write_text("time,q\n" + "\n".join(f"{t:g},{8.0 * (1 - abs(t - 600) / 600):.4f}" for t in times) + "\n")
    cfg.hydrology.runoff_records = [RunoffRecord(line="west outlet", values=table, units="l/s"), RunoffRecord(line="east edge", volume=1.0)]
    cfg.hydrology.calibrated_with = "field.axq-case"
    west, east = comparison.compare(cfg, listing, tmp_path / "out")
    assert west["efficiency"] == pytest.approx(1.0) and west["peak_difference"] == pytest.approx(0.0, abs=1e-6)
    assert east["simulated_volume_m3"] == pytest.approx(1.2, rel=0.01) and east["volume_difference"] == pytest.approx(0.2, abs=0.01)
    written = json.loads((tmp_path / "out" / "runoff-comparison.json").read_text())
    assert written["calibrated_with"] == "field.axq-case" and [r["line"] for r in written["lines"]] == ["west outlet", "east edge"]
    assert (tmp_path / "out" / "runoff-comparison.png").stat().st_size > 10_000
    assert "volume 1.2 for 1 m3 measured (+20 %)" in comparison.describe(east)
    cfg.hydrology.runoff_records = []
    assert comparison.compare(cfg, listing, tmp_path / "none") == [] and not (tmp_path / "none").exists()


@pytest.fixture
def calibrated(catchment, monkeypatch):  # noqa: F811
    """The catchment with a finished calibration of its runoff and of its sediment."""
    from types import SimpleNamespace

    from axqua import validation

    cfg = catchment
    Path(cfg.calibration_dir).mkdir(parents=True, exist_ok=True)
    storms.record_base(cfg, Path(cfg.calibration_dir))
    result = Path(cfg.calibration_dir) / "BAL_dictionary.pkl"
    result.write_bytes(b"")

    def found(cfg, roots=None):
        sediment = Path(roots[0]).name == calibration.SEDIMENT_FOLDER
        return SimpleNamespace(source=result, as_dict=lambda: {calibration.MUD_SHEAR: 0.8, "gaiaCLASSES SHIELDS PARAMETERS 2": 0.05} if sediment else
                               {"zone40": 0.0912, "f.HMP_LKS1": math.log10(2.0), "f.HMP_THI1": 0.27})

    monkeypatch.setattr(validation, "calibrated_parameters", found)
    return cfg


def test_the_calibrated_values_go_into_tables_of_their_own(calibrated, tmp_path):
    from axqua.core.geodata import read_roughness_zones
    from axqua.hydrology import soil

    cfg = calibrated
    before = Path(cfg.geodata.roughness_table).read_text(), Path(cfg.hydrology.soil_table).read_text()
    settings, said = storms.calibrated_settings(cfg, tmp_path / "out")
    zones = soil.read_soil_table(settings["hydrology.soil_table"])
    old = soil.case_zones(cfg)
    assert zones[1].ks_mm_h == pytest.approx(2.0 * old[1].ks_mm_h) and zones[1].theta_i == 0.27
    assert zones[2].ks_mm_h == pytest.approx(old[2].ks_mm_h)
    rough = read_roughness_zones(settings["geodata.roughness_table"])
    assert rough[40].ks == 0.0912 and rough[30].ks == 0.24
    assert settings["morphodynamics.mud_erosion_shear"] == 0.8
    assert any("by hand" in text for text in said)                          # a keyword without a setting
    assert (Path(cfg.geodata.roughness_table).read_text(), Path(cfg.hydrology.soil_table).read_text()) == before
    # with the calibrated table in the case, the factor still refers to the soil of the calibration
    cfg.hydrology.soil_table = settings["hydrology.soil_table"]
    again, _ = storms.calibrated_settings(cfg, tmp_path / "again")
    assert soil.read_soil_table(again["hydrology.soil_table"])[1].ks_mm_h == pytest.approx(zones[1].ks_mm_h)


def test_another_storm_is_a_case_with_the_calibrated_soil_and_an_open_rain(calibrated, tmp_path, monkeypatch, capsys):
    from axqua.core.casecheck import read_raw
    from axqua.hydrologycli import run_hydrology

    case = tmp_path / "field.axq-case"
    case.write_text(case.read_text().replace("hydrology:\n", "hydrology:\n  initial_water_content: 0.2\n  runoff_records:\n  - {line: west outlet, volume: 9}\n", 1))
    text = case.read_text()
    assert run_hydrology(["storm", str(case), "--name", "2 June 2024", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    data = data.get("data", data)
    target = Path(data["case"])
    assert target.name == "field-2-june-2024.axq-case" and data["to_enter"] == ["rain series", "initial water content", "measured runoff"]
    raw = read_raw(target)
    assert not {"rainfall", "runoff_records", "initial_water_content"} & set(raw["hydrology"])
    assert raw["hydrology"]["calibrated_with"] == "field.axq-case"
    assert raw["project"]["sim_dir"] == "axqua-case-2-june-2024" and raw["project"]["name"] == "field, 2 June 2024"
    assert raw["geodata"]["roughness_table"] == "user-sources/hydrology/calibrated-2-june-2024/roughness-calibrated.csv"
    assert raw["geodata"]["dem_initial"] == read_raw(case)["geodata"]["dem_initial"]         # the same terrain
    assert "theta_i" not in (tmp_path / raw["hydrology"]["soil_table"]).read_text().splitlines()[0]
    assert case.read_text() == text                                          # the calibrated case stays as it is
    with pytest.raises(ConfigError, match="exists already"):
        storms.new_storm(case, "2 June 2024")
    with pytest.raises(ConfigError, match="needs a name"):
        storms.new_storm(case, " ")
    # with its rain, the case loads and has the soil of the calibration
    target.write_text(target.read_text().replace("hydrology:\n", "hydrology:\n  rainfall: geo/rain.csv\n  initial_water_content: 0.3\n", 1))
    from axqua.hydrology import soil

    zones = soil.case_zones(load_config(target))
    assert zones[1].theta_i == 0.3 and zones[1].ks_mm_h == pytest.approx(2.0 * soil.case_zones(load_config(case))[1].ks_mm_h)


def test_without_a_calibration_there_is_no_case_for_another_storm(catchment, tmp_path):  # noqa: F811
    with pytest.raises(ConfigError, match="no finished calibration"):
        storms.new_storm(tmp_path / "field.axq-case", "second")
    assert not (tmp_path / "field-second.axq-case").exists()


def test_the_command_of_the_validation_shows_the_comparison(catchment, tmp_path):  # noqa: F811
    from axqua.validationcli import describe

    cfg = catchment
    assert describe(cfg)["hydrology_mode"] and describe(cfg)["runoff_comparison"] is None
    folder = Path(cfg.postprocessing_dir) / "hydrology"
    comparison.compare(cfg, _listing(cfg.model_dir), folder)
    data = describe(cfg)["runoff_comparison"]
    assert data["lines"][0]["line"] == "west outlet" and Path(data["figure"]).is_file()


def test_the_factor_refers_to_the_soil_that_its_calibration_was_run_with(calibrated, tmp_path):
    """A calibration that was started and has no result yet changes nothing: the newest result is still that of the one before."""
    from axqua.hydrology import soil

    cfg = calibrated
    first, _ = storms.calibrated_settings(cfg, tmp_path / "first")
    ks = soil.read_soil_table(first["hydrology.soil_table"])[1].ks_mm_h
    base, result = Path(cfg.calibration_dir) / storms.BASE, Path(cfg.calibration_dir) / "BAL_dictionary.pkl"
    # the calibrated table goes into the case, which is built with it, and the next calibration begins
    cfg.hydrology.soil_table = first["hydrology.soil_table"]
    storms.record_base(cfg, Path(cfg.calibration_dir))
    entries = json.loads(base.read_text())
    assert [e["ks_mm_h"]["1"] for e in entries] == [pytest.approx(ks / 2.0), pytest.approx(ks)]
    entries[1]["started"] = result.stat().st_mtime + 10.0
    base.write_text(json.dumps(entries))
    again, _ = storms.calibrated_settings(cfg, tmp_path / "again")
    assert soil.read_soil_table(again["hydrology.soil_table"])[1].ks_mm_h == pytest.approx(ks)
    # once it has a result, its factor refers to the new soil
    os.utime(result, (entries[1]["started"] + 10.0,) * 2)
    later, _ = storms.calibrated_settings(cfg, tmp_path / "later")
    assert soil.read_soil_table(later["hydrology.soil_table"])[1].ks_mm_h == pytest.approx(2.0 * ks)


def test_another_storm_writes_into_folders_of_its_own_and_needs_its_own_water_content(calibrated, tmp_path, monkeypatch):
    """The folders that the case template names, a calibration of the roughness alone, and a relative path."""
    from types import SimpleNamespace

    from axqua import validation
    from axqua.core.casecheck import read_raw
    from axqua.hydrology import soil

    case = tmp_path / "field.axq-case"
    folders = "".join(f"  {key}: axqua-case/{key}\n" for key in storms.OUTPUT_FOLDERS)
    case.write_text(case.read_text().replace("project:\n", "project:\n" + folders, 1))
    monkeypatch.setattr(validation, "calibrated_parameters", lambda cfg, roots=None: SimpleNamespace(source=case, as_dict=lambda: {"zone40": 0.0912}))
    before = load_config(case)
    assert "theta_i" in Path(before.hydrology.soil_table).read_text().splitlines()[0]
    monkeypatch.chdir(tmp_path)
    target = Path(storms.new_storm(Path("field.axq-case"), "june")["case"])
    raw = read_raw(target)
    assert raw["hydrology"]["soil_table"] == "user-sources/hydrology/calibrated-june/soil-calibrated.csv"
    target.write_text(target.read_text().replace("hydrology:\n", "hydrology:\n  rainfall: geo/rain.csv\n  initial_water_content: 0.33\n", 1))
    after = load_config(target)
    for key in storms.OUTPUT_FOLDERS:
        assert getattr(after, key) != getattr(before, key)
    assert after.model_dir == tmp_path / "axqua-case-june" / "simulation"
    old, new = soil.case_zones(before), soil.case_zones(after)
    assert {z.theta_i for z in new.values()} == {0.33} and {k: z.ks_mm_h for k, z in new.items()} == {k: z.ks_mm_h for k, z in old.items()}


def test_the_factor_refers_to_the_built_model_and_not_to_a_table_changed_since(catchment):  # noqa: F811
    from axqua.core import selafin

    cfg = catchment
    geometry = Path(cfg.model_path(cfg.geometry_slf))
    data = selafin.read_slf(geometry, frame=0)
    zone = np.where(np.arange(len(data["x"])) < 5, 1.0, 2.0)
    ks = np.where(zone == 1.0, 4.4, 10.9)
    ks[0] = 0.0                                                              # a node on a road
    selafin._write_selafin(geometry, data["x"], data["y"], np.asarray(data["ikle"]) + 1, np.zeros(len(data["x"]), int),
                           [("KS", "MM/H", ks), ("SOIL ZONE", "", zone)], title="built", date=(2026, 1, 1, 0, 0, 0), double_precision=True)
    assert storms._built_ks(cfg) == {1: pytest.approx(4.4), 2: pytest.approx(10.9)}
    Path(cfg.calibration_dir).mkdir(parents=True, exist_ok=True)
    entry, = json.loads(storms.record_base(cfg, Path(cfg.calibration_dir)).read_text())
    assert entry["ks_mm_h"]["1"] == pytest.approx(4.4)
