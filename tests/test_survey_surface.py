"""The way from the velocity at the water surface to the velocity the model is compared with, on the channel of ``survey_case``."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest
import survey_case

from axqua.config import load_config
from axqua.survey import surface
from axqua.survey.field import SurveyError, load_field

X0, Y0 = survey_case.X0, survey_case.Y0
Z0 = 0.004


@pytest.fixture(scope="module")
def case(tmp_path_factory) -> Path:
    return survey_case.write_case(tmp_path_factory.mktemp("surface"))


@pytest.fixture(scope="module")
def flow(case):
    return load_field(load_config(case))


def at(z: float, depth: float, top: float, z0: float = Z0) -> float:
    """A velocity of the logarithmic profile that has *top* at the surface."""
    return top * math.log(z / z0) / math.log(depth / z0)


def write_pxv(path: Path, flow, *, factor: float = 1.0, turn: float = 0.0, crs: str | None = "EPSG:25832", rows=range(80, 260)) -> Path:
    """A field as pXv writes it (``pxv.export.datasets.write_gpkg``): a vector every half meter, the surface velocity 1.2 times the velocity of the model."""
    import geopandas as gpd

    x, y = (a.ravel() for a in np.meshgrid(X0 + 0.5 * np.arange(*(rows.start, rows.stop)), Y0 + 20.0 + 0.5 * np.arange(40)))
    _, u, v, _ = flow.sample(x, y)
    top, angle = 1.2 * factor * np.hypot(u, v), math.radians(turn)
    data = {"u": top * math.cos(angle), "v": top * math.sin(angle), "magnitude": top, "direction": 90.0, "n_samples": 20, "source": "ptv"}
    frame = gpd.GeoDataFrame(data, geometry=gpd.points_from_xy(x, y), crs=crs)
    frame.loc[frame.index[:7], "source"] = "interpolated"
    frame.to_file(path, layer="velocity", driver="GPKG")
    return path


def write_verticals(path: Path, flow, *, n: int = 6, shares=(0.2, 0.8), logarithmic: bool = True) -> Path:
    """Verticals as the FlowTracker layers have them: the depth of a reading counts from the water surface."""
    import geopandas as gpd

    rows, places = [], []
    for i in range(n):
        x, y = X0 + 40.0 + 6.0 * i, Y0 + 24.0 + 2.0 * i
        depth, u, _, _ = (float(a[0]) for a in flow.sample([x], [y]))
        for share in shares:
            speed = at(share * depth, depth, 1.2 * u) if logarithmic else 1.2 * u * (1.3 - share)
            rows.append({"Point_name": f"ft{i}", "Meas_Depth_m": (1 - share) * depth, "Total_Depth_m": depth, "v_x_m_s": speed, "v_y_m_s": 0.0})
            places.append((x, y))
    gpd.GeoDataFrame(rows, geometry=gpd.points_from_xy(*zip(*places)), crs="EPSG:25832").to_file(path, driver="GPKG")
    return path


def test_the_ratio_is_the_logarithmic_law():
    assert float(surface.ratio(1.0, Z0)) == pytest.approx(at(0.6, 1.0, 1.0)) and 0.85 < float(surface.ratio(1.0, Z0)) < 0.95
    assert np.isnan(surface.ratio(0.1, Z0))                                    # a bed as rough as the water is deep has no such profile
    assert float(surface.ratio(2.0, Z0)) > float(surface.ratio(0.5, Z0))


def test_profiles_are_read_from_the_readings_of_a_vertical(tmp_path, flow):
    from axqua.ground_truth import read_points

    found = surface.measured_profiles(read_points(write_verticals(tmp_path / "ft.gpkg", flow), 25832))
    assert len(found) == 6 and all(p["logarithmic"] and p["heights"] == 2 for p in found)
    assert [p["z0"] for p in found] == pytest.approx([Z0] * 6, rel=1e-6)
    p = found[0]
    assert p["at_height"] / p["at_surface"] == pytest.approx(float(surface.ratio(p["depth"], Z0)))
    three = surface.measured_profiles(read_points(write_verticals(tmp_path / "three.gpkg", flow, shares=(0.2, 0.6, 0.8)), 25832))
    assert three[0]["r2"] == pytest.approx(1.0)
    upside_down = surface.measured_profiles(read_points(write_verticals(tmp_path / "wrong.gpkg", flow, logarithmic=False), 25832))
    assert not any(p["logarithmic"] for p in upside_down)                      # a velocity that falls with the height is no logarithmic profile
    assert surface.measured_profiles(None) == []


def test_a_field_with_measured_profiles_becomes_points_at_0_6_h(tmp_path, case, flow):
    import geopandas as gpd

    cfg = load_config(case)
    answer = surface.surface_points(cfg, write_pxv(tmp_path / "station-01.gpkg", flow), verticals=[write_verticals(tmp_path / "ft.gpkg", flow)], points=12)
    s = answer["summary"]
    assert answer["notice"] == surface.NOTICE and answer["warnings"] == []
    assert s["z0_measured"] and s["z0"] == pytest.approx(Z0, rel=1e-3) and s["profiles"] == s["logarithmic"] == 6 and s["left_out_interpolated"] == 7
    assert s["agreement"]["verticals"] == 6 and s["agreement"]["ratio"] == pytest.approx(1.0, abs=0.02)
    layer = gpd.read_file(answer["files"]["points"])
    assert 1 <= len(layer) == s["points"] <= 12 and layer.crs.to_epsg() == 25832
    for _, row in layer.iterrows():
        depth, u, _, _ = (float(a[0]) for a in flow.sample([row.geometry.x], [row.geometry.y]))
        assert row["u_surface"] == pytest.approx(1.2 * u, rel=0.05) and row["u"] == pytest.approx(row["u_surface"] * at(0.6 * depth, depth, 1.0), rel=0.01)
        assert 0.04 * row["u"] < row["u_err"] < 0.15 * row["u"]                 # the scale of the video is in the error
    apart = np.array([(g.x, g.y) for g in layer.geometry])
    distance = np.hypot(*(apart[:, None] - apart[None]).transpose(2, 0, 1)) + 1e9 * np.eye(len(apart))
    assert distance.min() >= s["spacing"]                                       # thousands of vectors are not thousands of measurements
    assert json.loads(Path(answer["files"]["report"]).read_text())["summary"]["points"] == len(layer) and Path(answer["files"]["figure"]).stat().st_size > 10_000


def test_the_depth_of_the_model_never_becomes_a_measured_depth(tmp_path, case, flow):
    from axqua.ground_truth import read_points

    cfg = load_config(case)
    answer = surface.surface_points(cfg, write_pxv(tmp_path / "a.gpkg", flow), points=6)
    table = read_points(Path(answer["files"]["points"]), 25832)
    assert "h" not in table.columns and "model_depth" in table.columns


def test_without_a_measured_profile_the_result_says_that_it_rests_on_an_assumption(tmp_path, case, flow):
    import geopandas as gpd

    cfg = load_config(case)
    answer = surface.surface_points(cfg, write_pxv(tmp_path / "b.gpkg", flow), points=12)
    s = answer["summary"]
    errors = gpd.read_file(answer["files"]["points"])["u_err"]
    assert errors.notna().all() and errors.gt(0).all()                          # also where the roughness length is uncertain up to the limit of the law
    assert not s["z0_measured"] and s["z0_factor"] == surface.ASSUMED_FACTOR
    assert s["z0"] in (pytest.approx(0.2 / 30.0), pytest.approx(0.5 / 30.0))      # ks / 30 of the roughness zones of the case
    assert any("was never measured" in w and "before the model is calibrated" in w for w in answer["warnings"])
    assert any("nothing shows whether the two surveys agree" in w for w in answer["warnings"])
    measured = surface.surface_points(cfg, write_pxv(tmp_path / "b.gpkg", flow), verticals=[write_verticals(tmp_path / "ft.gpkg", flow)], points=12)["summary"]
    assert s["relative_error"] > 1.3 * measured["relative_error"]


def test_a_profile_that_is_not_logarithmic_a_wrong_scale_and_wrong_axes_are_named(tmp_path, case, flow):
    cfg = load_config(case)
    wrong = surface.surface_points(cfg, write_pxv(tmp_path / "c.gpkg", flow), verticals=[write_verticals(tmp_path / "no.gpkg", flow, logarithmic=False)])
    assert any("0 of 6 measured profiles are logarithmic" in w and "Do not calibrate" in w for w in wrong["warnings"])
    good = write_verticals(tmp_path / "ft.gpkg", flow)
    scaled = surface.surface_points(cfg, write_pxv(tmp_path / "d.gpkg", flow, factor=1.4), verticals=[good])
    assert any("1.40 times the velocities measured in the water at 6 verticals" in w and "scale of the video" in w for w in scaled["warnings"])
    turned = surface.surface_points(cfg, write_pxv(tmp_path / "e.gpkg", flow, turn=90.0), verticals=[good])
    assert any("90 degrees away from the modeled flow" in w for w in turned["warnings"])
    few = surface.surface_points(cfg, write_pxv(tmp_path / "f.gpkg", flow), verticals=[write_verticals(tmp_path / "two.gpkg", flow, n=2)])
    assert any("rests on 2 logarithmic profiles only" in w for w in few["warnings"])


def test_files_that_cannot_be_used_are_refused_with_a_remedy(tmp_path, case, flow):
    import geopandas as gpd

    cfg = load_config(case)
    with pytest.raises(SurveyError, match="no coordinate system"):
        surface.read_field(write_pxv(tmp_path / "nocrs.gpkg", flow, crs=None), 25832)
    with pytest.raises(SurveyError, match="do not exist"):
        surface.read_field(tmp_path / "missing.gpkg", 25832)
    bare = tmp_path / "bare.gpkg"
    gpd.GeoDataFrame({"name": ["a"]}, geometry=gpd.points_from_xy([X0], [Y0]), crs="EPSG:25832").to_file(bare, driver="GPKG")
    with pytest.raises(SurveyError, match="no velocity components"):
        surface.read_field(bare, 25832)
    far = gpd.read_file(write_pxv(tmp_path / "far.gpkg", flow))
    far["geometry"] = far.geometry.translate(5000.0, 0.0)
    far.to_file(tmp_path / "away.gpkg", driver="GPKG")
    with pytest.raises(SurveyError, match="none of the"):
        surface.surface_points(cfg, tmp_path / "away.gpkg")


def test_surface_points_are_calibration_points_of_the_velocity_and_not_of_the_depth(tmp_path, case, flow, caplog):
    """The point layer works as a measurement file; a calibration that also has the water depth as a target leaves its points out and says so."""
    from dataclasses import replace

    from axqua.bayescal import build_velocity_csv
    from axqua.config import GroundTruthSource

    cfg = load_config(case)
    answer = surface.surface_points(cfg, write_pxv(tmp_path / "g.gpkg", flow), verticals=[write_verticals(tmp_path / "ft.gpkg", flow)], points=8)
    n = answer["summary"]["points"]
    drone = GroundTruthSource(category="hydraulics", kind="points", positions=Path(answer["files"]["points"]))
    probe = replace(drone, positions=tmp_path / "ft.gpkg")
    cfg.ground_truth.sources = [drone]
    cfg.calibration.calibration_quantities = ["SCALAR VELOCITY"]
    _, table = build_velocity_csv(cfg)
    assert len(table) == n and table["SCALAR VELOCITY_ERROR"].gt(0).all() and table["WATER DEPTH_DATA"].isna().all()
    cfg.ground_truth.sources = [drone, probe]
    assert len(build_velocity_csv(cfg)[1]) == n + 6
    cfg.calibration.calibration_quantities = ["SCALAR VELOCITY", "WATER DEPTH"]
    with caplog.at_level("WARNING"):
        table = build_velocity_csv(cfg)[1]
    assert len(table) == 6 and f"{n} of {n + 6} measurement points are not used: WATER DEPTH was not measured there" in caplog.text
    # the layer of converted points is no measurement in the water: it gives no profile
    cfg.ground_truth.sources = [drone]
    assert not len(surface.read_verticals(cfg))
