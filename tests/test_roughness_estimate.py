"""The first estimate of the bed roughness: its formulas, when a bedform counts, and what it writes into a case."""

from __future__ import annotations

import json
import math

import pytest
import yaml

from axqua import roughness
from axqua.config import load_config
from axqua.core.geodata import read_roughness_zones
from axqua.roughness import RoughnessError, estimate


@pytest.mark.parametrize(("size", "grain", "ks"), [("d50", 30, 0.183), ("d84", 64, 0.179), ("d90", 75, 0.180), ("dm", 40, 0.180)])
def test_gravel_follows_lopez_and_barragan(size, grain, ks):
    result = estimate(grain, size)
    assert result.grain == pytest.approx(ks, rel=0.01) and result.forms == 0.0 and result.bed == "plane"


def test_the_factor_of_the_mean_diameter_belongs_to_the_other_three():
    """dm is not in the paper. It follows from the grain size distribution its three factors describe."""
    sigma = math.log(6.1 / 2.8) / 0.99446                 # the standard normal deviate of 84 %
    assert 6.1 / math.exp(sigma ** 2 / 2) == pytest.approx(roughness.SIZES["dm"][1], rel=0.01)


def test_the_range_is_centered_on_the_estimate():
    """A zone starts with the middle of its range, so a range that is not centered would change the value that was shown."""
    result = estimate(32)
    assert (result.ks_min + result.ks_max) / 2 == pytest.approx(result.ks, rel=0.02)


def test_ripples_and_dunes_follow_van_rijn():
    """The limits of the published predictor: 150 d50 for ripples in slow water, 20 d50 in fast water, nothing left of the dunes above a mobility of 600."""
    d50 = 0.0003
    assert roughness.sand_forms(d50, 0.0, None)[0] == pytest.approx(150 * d50, rel=0.01)
    assert roughness.sand_forms(d50, 500.0, None)[0] == pytest.approx(20 * d50, rel=0.01)
    assert roughness.sand_forms(d50, 700.0, 5.0)[1] == pytest.approx(0.02)
    slow, fast = (roughness.sand_forms(d50, mobility, 2.0)[1] for mobility in (roughness.ROUGHEST_DUNES, 500.0))
    assert slow > fast > 0
    assert max(roughness.sand_forms(d50, float(m), 2.0)[1] for m in range(1, 600)) == pytest.approx(slow, rel=0.01)


@pytest.mark.parametrize("d84", [0.46, 0.33, 0.51, 0.48, 0.63])
def test_steps_agree_with_the_resistance_measured_in_the_rio_cordon(d84):
    """Five reaches at high flow: the measured friction factors correspond to 3.1 to 4.2 D84 (Comiti et al. 2007; USDA RMRS-GTR-323, Appendix A)."""
    result = estimate(d84 * 1000, "d84", "step-pool")
    assert 3.1 < (result.grain + result.forms) / d84 < 4.2
    assert any("low flow" in note for note in result.notes)


def test_a_form_the_mesh_resolves_adds_nothing():
    """A riffle spacing of 6 x 40 m is 240 cells of 1 m: the model has the riffles, and their resistance must not be counted twice."""
    fine = estimate(30, bed="riffle-pool", width=40, depth=1.0, edge=1.0)
    coarse = estimate(30, bed="riffle-pool", width=40, depth=1.0, edge=40.0)
    assert fine.forms == 0.0 and any("twice" in note for note in fine.notes)
    assert coarse.forms == pytest.approx(roughness.form_roughness(1.0, 240.0))
    assert estimate(30, bed="riffle-pool", width=40, depth=1.0, edge=1.0, resolved=False).forms == coarse.forms
    assert estimate(30, bed="riffle-pool").forms == 0.0                      # nothing known about their length
    assert estimate(400, "d84", "step-pool", edge=0.1).forms == 0.0          # steps of 2.4 m, 24 cells


@pytest.mark.parametrize(("arguments", "message"), [
    ({"grain_mm": 0}, "larger than zero"), ({"grain_mm": float("nan")}, "larger than zero"), ({"grain_mm": 30, "bed": "dunes"}, "does not form in gravel"),
    ({"grain_mm": 0.4, "bed": "step-pool"}, "does not form in sand"), ({"grain_mm": 0.4, "bed": "dunes"}, "depends on the water depth"),
    ({"grain_mm": 30, "size": "d16"}, "no grain size"), ({"grain_mm": 30, "bed": "riffle-pool", "resolved": False}, "height and spacing")])
def test_what_cannot_be_estimated_is_refused_with_a_reason(arguments, message):
    with pytest.raises(RoughnessError, match=message):
        estimate(**arguments)


def test_shallow_water_and_silt_are_pointed_out():
    assert any("larger than the water depth" in note for note in estimate(200, depth=0.3).notes)
    assert any("cohesive" in note for note in estimate(0.02).notes)


# -- in a case ------------------------------------------------------------------------


@pytest.fixture
def case(tmp_path):
    path = tmp_path / "reach.axq-case"
    path.write_text(yaml.safe_dump({"project": {"name": "reach", "crs_epsg": 25832, "sim_dir": "axqua-case"}, "telemac": {"solver": "telemac2d"}}))
    return path


def with_zones(case, table: str | None):
    import geopandas as gpd
    from shapely.geometry import box

    folder = case.parent / "geodata"
    folder.mkdir()
    gpd.GeoDataFrame({"Zone ID": [1, 4]}, geometry=[box(0, 0, 10, 10), box(10, 0, 20, 10)], crs="EPSG:25832").to_file(folder / "zones.gpkg")
    data = yaml.safe_load(case.read_text())
    data["geodata"] = {"roughness_zones": "geodata/zones.gpkg"}
    if table is not None:
        (folder / "table.csv").write_text(table)
        data["geodata"]["roughness_table"] = "geodata/table.csv"
    case.write_text(yaml.safe_dump(data))


def test_a_case_without_zones_gets_one_value_for_the_whole_bed(case):
    from axqua.solvers.telemac.steering import _global_friction

    answer = roughness.apply(load_config(case), case, estimate(32))
    assert answer["zones"] == [] and _global_friction(load_config(case)) == (5, 0.14)
    assert (case.parent / "reach.axq-case.bak").is_file()


def test_every_zone_gets_the_same_range_and_keeps_whether_it_is_calibrated(case):
    with_zones(case, "zone_id, ks_min, ks_max, calibration\n1,0.1,0.3,yes\n7,0.5,0.9,no\n")
    original = (case.parent / "geodata/table.csv").read_text()
    before = case.read_text()
    for grain in (32, 64):
        answer = roughness.apply(load_config(case), case, estimate(grain))
    zones = read_roughness_zones(case.parent / "geodata/table.csv")
    assert answer["zones"] == [1, 4, 7] == sorted(zones)
    assert [zone.ks for zone in zones.values()] == pytest.approx([0.29] * 3, rel=0.02)
    assert [zones[key].calibrate for key in (1, 4, 7)] == [True, True, False]
    assert (case.parent / "geodata/table.csv.bak").read_text() == original      # the first one, not the estimate in between
    assert case.read_text() == before                                           # the case names the table already


def test_zones_without_a_table_get_one(case):
    with_zones(case, None)
    roughness.apply(load_config(case), case, estimate(32))
    cfg = load_config(case)
    assert cfg.geodata.roughness_table == case.parent / "geodata/roughness-table.csv"
    assert sorted(read_roughness_zones(cfg.geodata.roughness_table)) == [1, 4] and cfg.friction.roughness_law == 5


def test_a_case_with_friction_zones_of_its_own_is_left_alone(case):
    data = yaml.safe_load(case.read_text())
    data["friction"] = {"zones": [{"matid": 1, "name": "bed"}]}
    case.write_text(yaml.safe_dump(data))
    with pytest.raises(RoughnessError, match="friction.zones"):
        roughness.apply(load_config(case), case, estimate(32))


def test_the_command_shows_and_enters_the_estimate(case, capsys):
    from axqua.cli import main

    assert main(["roughness", "--grain-size", "32", "--json"]) == 0
    answer = json.loads(capsys.readouterr().out)["data"]
    assert answer["ks"] == 0.14 and answer["applied"] is None
    assert main(["roughness", str(case), "--grain-size", "0.4", "--depth", "2", "--apply"]) == 0
    out = capsys.readouterr().out
    assert "dunes in 2 m deep water" in out and "entered for the whole bed" in out
    assert main(["roughness", "--grain-size", "32", "--apply", "--json"]) != 0
    assert json.loads(capsys.readouterr().out)["error"]["subject"] == "case"
    assert main(["workflow", "start", str(case), "--workflow", "river", "--json"]) == 0
    steps = {step["key"]: step["state"] for phase in json.loads(capsys.readouterr().out)["data"]["phases"] for step in phase["steps"]}
    assert steps["roughness"] == "done"
