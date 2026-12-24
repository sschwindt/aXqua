"""An OpenFOAM model of a part of the reach: where the water of the 2D result crosses its outline, with which discharge and at which level, and the builds that use it. No OpenFOAM is needed."""

from __future__ import annotations

from types import SimpleNamespace

import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import LineString, MultiPolygon, Point, box

from axqua.core import errors, selafin
from axqua.solvers.openfoam import part, report
from axqua.solvers.openfoam.hotstart import State2D, load_hotstart

SLOPE = 0.002


def channel(angle=0.0, *, width=10.0, depth=1.0, speed=0.8, origin=(690000.0, 5340000.0), across=None, spacing=0.5):
    """A straight channel of 120 m through *origin*, turned by *angle* degrees, with dry ground beside it. *across* gives the speed for a distance from the axis. The edges of the water lie between two nodes, so its width is exact within half a node distance."""
    s, t = (a.ravel() for a in np.meshgrid(np.arange(-60, 60.1, spacing), np.arange(-20, 20.1, spacing) + spacing / 2))
    e = np.array([np.cos(np.radians(angle)), np.sin(np.radians(angle))])
    x, y = origin[0] + s * e[0] - t * e[1], origin[1] + s * e[1] + t * e[0]
    wet = np.abs(t) < width / 2
    v = np.where(wet, speed if across is None else across(t), 0.0)
    h = np.where(wet, depth, 0.0)
    bed = np.where(wet, 100.0 - SLOPE * s, 103.0)
    return State2D(x=x, y=y, triangles=np.zeros((0, 3), int), depth=h, surface=bed + h, bottom=bed, u=v * e[0], v=v * e[1])


@pytest.mark.parametrize("angle", [0.0, 33.0, 118.0])
def test_the_discharge_and_the_level_come_from_the_2d_result(angle):
    """A round outline of 20 m crosses the channel obliquely at its edges: what enters is what leaves, whatever the direction."""
    found = part.crossings(channel(angle), Point(690000, 5340000).buffer(20.0, quad_segs=64))
    assert sorted(c.kind for c in found) == ["inflow", "outflow"]
    inflow, outflow = sorted(found, key=lambda c: c.kind)
    assert inflow.discharge == pytest.approx(8.0, rel=0.02) and outflow.discharge == pytest.approx(inflow.discharge, rel=0.01)
    assert inflow.level - outflow.level == pytest.approx(SLOPE * 2 * 19.7, abs=0.004)
    assert outflow.level == pytest.approx(101.0 - SLOPE * 19.7, abs=0.003)
    assert inflow.width == pytest.approx(10.0, rel=0.08)
    e = np.array([np.cos(np.radians(angle)), np.sin(np.radians(angle))])
    middle = np.array(inflow.line.interpolate(0.5, normalized=True).coords[0]) - (690000, 5340000)
    assert middle @ e == pytest.approx(-20.0, abs=0.2)


def test_two_channels_are_two_lines_and_a_trickle_is_none():
    """Where a gravel bar divides the flow, each branch gets its own line; a thread of water with less than a hundredth of the discharge stays a wall."""
    state = channel(width=12.0, across=lambda t: np.where(np.abs(t) > 1.0, 0.8, 0.0))
    bar = np.abs(state.y - 5340000) < 1.0
    state.depth[bar], state.surface[bar] = 0.0, 101.5
    found = part.crossings(state, box(689980, 5339985, 690020, 5340015))
    assert [c.kind for c in found].count("inflow") == 2 and [c.kind for c in found].count("outflow") == 2
    assert sum(c.discharge for c in found if c.kind == "inflow") == pytest.approx(8.0, rel=0.06)
    trickle = state.y - 5340000 > 1.0
    state.u[trickle] *= 0.005
    found = part.crossings(state, box(689980, 5339985, 690020, 5340015))
    assert len(found) == 2


def test_a_weak_eddy_at_the_bank_does_not_split_the_inflow():
    state = channel(across=lambda t: np.where(t > 4.0, -0.03, 0.8))
    assert len(part.crossings(state, box(689980, 5339985, 690020, 5340015))) == 2
    state = channel(across=lambda t: np.where(t > 2.0, -0.4, 0.8))
    found = part.crossings(state, box(689980, 5339985, 690020, 5340015))
    assert len(found) == 4 and part.Part(None, found, []).cuts_an_eddy


def test_the_starting_point_of_the_outline_may_lie_in_the_water():
    """The edge is a ring: a crossing on both sides of its first point is one."""
    corner = box(689980, 5340000, 690020, 5340015).union(box(689980, 5339985, 690020, 5340000))
    ring = np.array(corner.exterior.coords[:-1])
    start = int(np.argmin(np.hypot(*(ring - (689980, 5340000)).T)))
    from shapely.geometry import Polygon

    found = part.crossings(channel(), Polygon(np.roll(ring, -start, axis=0)))
    assert len(found) == 2 and found[0].width == pytest.approx(10.0, rel=0.08)


# -- the builds --------------------------------------------------------------------------


def reach(tmp_path, *, outline=box(10, -20, 30, 20), **openfoam):
    """A channel of 40 m whose bed falls by 2 per mille, as a case with a 2D result, and OpenFOAM for the part *outline*."""
    import rasterio
    from rasterio.transform import from_origin

    from axqua.config import load_config

    x, y = np.meshgrid(np.arange(-5, 45, 0.25) + 0.125, np.arange(15, -15, -0.25) - 0.125)
    with rasterio.open(tmp_path / "dem.tif", "w", driver="GTiff", height=x.shape[0], width=x.shape[1], count=1, dtype="float32", crs="EPSG:25832", transform=from_origin(-5, 15, 0.25, 0.25)) as dst:
        dst.write(np.where(np.abs(y) > 5, 103.0, 100.0 - SLOPE * x).astype("float32"), 1)
    (tmp_path / "pysource.sh").write_text("# stub\n")
    gpd.GeoDataFrame({"n": [1]}, geometry=[box(0, -10, 40, 10)], crs="EPSG:25832").to_file(tmp_path / "roi.gpkg")
    gpd.GeoDataFrame({"Type (inflow/outflow)": ["inflow", "outflow"], "Target flow": [8.0, None]}, geometry=[LineString([(0, -5), (0, 5)]), LineString([(40, -5), (40, 5)])], crs="EPSG:25832").to_file(tmp_path / "liquid.gpkg")
    gpd.GeoDataFrame({"n": list(range(len(getattr(outline, "geoms", [outline]))))}, geometry=list(getattr(outline, "geoms", [outline])), crs="EPSG:25832").to_file(tmp_path / "outline.gpkg")
    given = {"cell_size": 1.0, "n_layers": 8, "align_to_flow": "false", "headroom_mode": "fixed", "freeboard": 0.5, "auto_bed_layer": "false", "roi": "outline.gpkg", **openfoam}
    (tmp_path / "case-config.yml").write_text("project: {name: part, crs_epsg: 25832}\ntelemac: {pysource: pysource.sh}\n"
        "geodata: {dem_initial: dem.tif, boundary: roi.gpkg}\n"
        "boundaries: {liquid_boundaries: liquid.gpkg, prescribed_flowrate: 8.0, prescribed_elevation: 100.92}\n"
        "openfoam: {" + ", ".join(f"{k}: {v}" for k, v in given.items() if v is not None) + "}\n")
    cfg = load_config(tmp_path / "case-config.yml")
    state = channel(origin=(20.0, 0.0))
    state.bottom = state.bottom - SLOPE * 20.0 * (state.depth > 0)
    state.surface = state.bottom + state.depth
    return cfg, state


def test_a_build_takes_its_boundaries_from_the_2d_result(tmp_path):
    from axqua.solvers.openfoam.case import build_case

    cfg, state = reach(tmp_path)
    art = build_case(cfg, state=state)
    assert art.mesh.inlet_patches == ["inlet-1"] and art.mesh.outlet_patches == ["outlet-1"]
    assert art.mesh.inlet_discharge["inlet-1"] == pytest.approx(8.0, rel=0.02)
    x = art.mesh.grid.cell_xy[:, 0]
    assert x.min() > 10 and x.max() < 30                         # the part alone
    text = (cfg.openfoam_case_dir / "0" / "p_rgh").read_text()
    assert "outlet-1" in text and any("part of the reach" in note and "water level 100.940" in note for note in art.notes)
    lines = gpd.read_file(cfg.openfoam_case_dir / part.LINES_FILE)
    assert list(lines["Name"]) == ["inflow 1", "outflow 1"] and lines["Water level"][1] == pytest.approx(100.94, abs=0.003)
    assert cfg.openfoam.liquid_boundaries is None and cfg.openfoam.outlet_stage is None       # the case is as it was
    cfg.boundaries.prescribed_flowrate = 11.0                    # of the whole reach, of which the part gets 8
    assert report.discharge_of(cfg, cfg.openfoam_case_dir) == pytest.approx(8.0, rel=0.02)
    cfg.openfoam.roi = None
    part.with_own_boundaries(cfg, state, cfg.openfoam_case_dir, [])       # built as the whole reach again
    assert report.discharge_of(cfg, cfg.openfoam_case_dir) == 11.0


def test_the_model_is_the_water_with_the_largest_flow_and_not_the_largest_area(tmp_path):
    """Found on a real reach: a shallow side channel behind a gravel bar covered more area than the main channel, so the mesh was that of the side channel."""
    from axqua.solvers.openfoam.case import build_case

    cfg, state = reach(tmp_path, outline=box(10, -40, 30, 8), wet_margin=0.5)
    state.x, state.y = np.concatenate([state.x, state.x]), np.concatenate([state.y, state.y - 41.0])
    side = (state.y < -12.0) & (state.y > -38.0)                      # 26 m wide, 5 cm deep, with 0.13 m3/s
    for name, value in (("depth", 0.05), ("u", 0.1), ("v", 0.0), ("bottom", 101.0), ("surface", 101.05)):
        setattr(state, name, np.where(side, value, np.tile(getattr(state, name), 2) if name != "depth" else np.where(state.y > -12.0, np.tile(state.depth, 2), 0.0)))
    found = part.find(cfg, state)
    assert [round(c.discharge) for c in found.crossings] == [8, 8] and [c.discharge for c in found.left_out] == pytest.approx([0.13, 0.13], rel=0.05)
    art = build_case(cfg, state=state)
    assert art.mesh.grid.cell_xy[:, 1].min() > -8.0 and art.mesh.inlet_patches == ["inlet-1"]
    assert any("dry ground" in note for note in art.notes) and not art.mesh.lines_without_patch


def test_a_situation_at_another_discharge_is_not_scaled_twice(tmp_path):
    """The 2D result of a calibration situation has its discharge already, and a part may get a share of it only."""
    from axqua.solvers.openfoam.case import build_case

    cfg, state = reach(tmp_path)
    state.u *= 0.5
    cfg.situation_discharge = 20.0
    assert build_case(cfg, state=state).mesh is not None
    own = part.with_own_boundaries(cfg, state, tmp_path / "somewhere", [])
    assert own.situation_discharge is None and cfg.situation_discharge == 20.0
    assert gpd.read_file(tmp_path / "somewhere" / part.LINES_FILE)["Target flow"][0] == pytest.approx(4.0, rel=0.02)


def test_the_lines_of_the_case_serve_an_outline_that_ends_at_them(tmp_path):
    cfg, state = reach(tmp_path, outline=box(0, -8, 40, 8))
    assert part.with_own_boundaries(cfg, state, tmp_path, []) is cfg
    gpd.read_file(tmp_path / "liquid.gpkg").to_file(tmp_path / "own.gpkg")
    (tmp_path / "other").mkdir()
    cfg, state = reach(tmp_path / "other", liquid_boundaries=str(tmp_path / "own.gpkg"))
    assert part.with_own_boundaries(cfg, state, tmp_path, []) is cfg              # lines the user drew win


def test_an_outline_that_does_not_cross_the_flow_is_refused(tmp_path):
    cfg, state = reach(tmp_path, outline=box(10, 6, 30, 9))
    with pytest.raises(errors.GeodataError, match="does not flow through the outline"):
        part.with_own_boundaries(cfg, state, tmp_path, [])
    for name, outline, setting, text in (("parts", MultiPolygon([box(2, -8, 8, 8), box(20, -8, 30, 8)]), {}, "several parts"),
                                         ("rating", box(10, -20, 30, 20), {"outflow_boundary": "rating-curve"}, "another place")):
        (tmp_path / name).mkdir()
        cfg, state = reach(tmp_path / name, outline=outline, **setting)
        with pytest.raises(errors.AxquaError, match=text):
            part.with_own_boundaries(cfg, state, tmp_path, [])


def test_a_hydrograph_in_a_part_is_refused(tmp_path):
    from test_openfoam_unsteady import _case

    from axqua.solvers.openfoam import unsteady

    gpd.GeoDataFrame({"n": [1]}, geometry=[box(10, -5, 30, 15)], crs="EPSG:25832").to_file(tmp_path / "outline.gpkg")
    with pytest.raises(errors.ConfigError, match="not yet available"):
        unsteady.build_case(_case(tmp_path, roi="outline.gpkg"))


def test_what_does_not_balance_is_said(tmp_path, caplog):
    """An exchange with the ground or an unfinished 2D run: the part gets 10 % less water than it has to give off."""
    cfg, state = reach(tmp_path)
    state.u = np.where(state.x < 20.0, 0.9 * state.u, state.u)
    notes = []
    part.with_own_boundaries(cfg, state, tmp_path, notes)
    assert any("not steady there" in note for note in notes) and "not steady there" in caplog.text


def test_the_temperature_of_a_part_is_that_of_the_inflow_table():
    from axqua.solvers.openfoam.temperature import _temperatures_of_the_part

    period = SimpleNamespace(temperatures={"inlet-1": [12.0, 14.0], "inlet-2": [12.0, 14.0]}, inflows={"inlet-1": 2.0, "inlet-2": 1.0, "inlet-3": 0.2}, notes=[])
    assert set(_temperatures_of_the_part(period)) == {"inlet-1", "inlet-2", "inlet-3"} and period.notes
    period.temperatures["inlet-2"] = [8.0, 9.0]
    with pytest.raises(errors.ConfigError, match="different water temperatures"):
        _temperatures_of_the_part(period)


def test_the_state_has_the_coordinates_of_the_geometry_file(tmp_path):
    """TELEMAC rounds the coordinates of a result to 0.5 m at a UTM northing."""
    x, y = (a.ravel() for a in np.meshgrid(690000.1 + 0.3 * np.arange(5), 5340000.1 + 0.3 * np.arange(4)))
    corner = (np.arange(3)[:, None] * 5 + np.arange(4)).ravel()
    ikle = np.concatenate([np.column_stack([corner, corner + 1, corner + 5]), np.column_stack([corner + 1, corner + 6, corner + 5])]) + 1
    fields = [("WATER DEPTH", "M", np.ones(x.size)), ("FREE SURFACE", "M", np.full(x.size, 101.0)), ("BOTTOM", "M", np.full(x.size, 100.0))]
    for name, double in (("geometry.slf", True), ("r2d.slf", False)):
        selafin._write_selafin(tmp_path / name, x, y, ikle, np.zeros(x.size, int), fields, title="t", date=(2026, 1, 1, 0, 0, 0), double_precision=double)
    cfg = SimpleNamespace(geometry_slf="geometry.slf")
    assert np.allclose(load_hotstart(cfg, tmp_path / "r2d.slf").y, y, atol=1e-6)
    (tmp_path / "geometry.slf").unlink()
    assert np.abs(load_hotstart(cfg, tmp_path / "r2d.slf").y - y).max() > 0.1


# -- an outline around the structures --------------------------------------------------


def with_pier(tmp_path, **openfoam):
    """The reach with a pier at x = 20 m, a centerline that is drawn against the flow, a longer one of a side branch, and its 2D result on disk."""
    from axqua.config import load_config

    cfg, state = reach(tmp_path, roi=None, **openfoam)
    gpd.GeoDataFrame({"Name": ["pier"], "Type": ["pier"], "Crest (m)": [float("nan")]}, geometry=[Point(20, 0).buffer(0.5)], crs="EPSG:25832").to_file(tmp_path / "structure.gpkg")
    gpd.GeoDataFrame({"n": [1, 2]}, geometry=[LineString([(40, 0), (0, 0)]), LineString([(-30, 12), (60, 12)])], crs="EPSG:25832").to_file(tmp_path / "axis.gpkg")
    path = tmp_path / "case-config.yml"
    path.write_text(path.read_text().replace("boundary: roi.gpkg", "boundary: roi.gpkg, structures: structure.gpkg, channel_centerline: axis.gpkg"))
    return load_config(path), state


def test_the_outline_around_the_structures(tmp_path):
    cfg, state = with_pier(tmp_path)
    own = part.around_structures(cfg, state, upstream=5.0, downstream=12.0)
    assert own.outline.bounds == pytest.approx((14.5, -10, 32.5, 10), abs=0.05) and (own.upstream, own.downstream) == (5.0, 12.0)
    assert [c.kind for c in own.crossings].count("inflow") == 1 and len(own.crossings) == 2
    own = part.around_structures(cfg, state)            # 20 water depths of 1 m, or 2 widths of 10 m
    assert own.upstream == own.downstream and 20.0 <= own.upstream <= 25.0 and own.outline.bounds == pytest.approx((0, -10, 40, 10), abs=0.6)
    with pytest.raises(errors.ConfigError, match="does not have yet"):
        part.around_structures(cfg, None)
    cfg.geodata.channel_centerline = None
    with pytest.raises(errors.ConfigError, match="channel centerline"):
        part.around_structures(cfg, state)


# -- the points at which a part is judged ---------------------------------------------


def test_the_mesh_study_of_a_part_compares_points_in_the_part(tmp_path, monkeypatch):
    """The points of the case belong to the whole reach: on the Isar trial case, none of the 40 lay in the part, and the study would have compared values at the edge of its mesh (2026-12-20)."""
    from axqua import convergence

    cfg, state = with_pier(tmp_path)
    cfg.openfoam.roi = tmp_path / "outline.gpkg"                  # x = 10 to 30 m
    monkeypatch.setattr(convergence, "measured_positions", lambda cfg: np.empty((0, 2)))
    points = part.study_points(cfg, state)                        # along the channel, not along the longer side branch
    assert len(points) >= 30 and np.allclose(points[:, 1], 0.0)
    assert points[:, 0].min() >= 15.0 and points[:, 0].max() <= 25.0      # a quarter of the part from its ends
    assert np.abs(points[:, 0] - 20.0).min() > 0.5                # none in the pier
    cfg.geodata.channel_centerline = None
    points = part.study_points(cfg, state)
    assert len(points) >= 3 and np.abs(points[:, 1]).max() < 5.0 and points[:, 0].min() > 10 and points[:, 0].max() < 30

    asked = []
    monkeypatch.setattr("axqua.solvers.openfoam.hotstart.load_hotstart", lambda cfg, path=None: asked.append(path) or state)
    from axqua.solvers.openfoam import convergence as study

    monkeypatch.setattr(study, "run_mesh_convergence", lambda cfg, **given: SimpleNamespace(levels=[], probes=given["probes"]))
    assert len(study.run_openfoam_mesh_convergence(cfg, seed="seed.slf").probes) >= 3 and asked == ["seed.slf"]
    cfg.openfoam.roi = None
    assert study.run_openfoam_mesh_convergence(cfg, seed="seed.slf").probes is None       # the whole reach has those of the case


def test_measurements_count_where_they_lie_in_the_part(tmp_path, monkeypatch, caplog):
    import pandas as pd

    from axqua import bayescal, convergence, openfoam_situations

    cfg, state = with_pier(tmp_path)
    cfg.openfoam.roi = tmp_path / "outline.gpkg"
    state._spacing = 0.2                                          # 15 node distances are 3 m
    xy = np.array([[5.0, 0.0], [12.0, 0.0], [14.0, 1.0], [18.0, -2.0], [26.0, 0.0], [29.0, 0.0], [20.0, 12.0]])          # the last one beyond the bank
    inside = [False, False, True, True, True, False, False]
    assert part.usable_points(cfg, state, xy).tolist() == inside
    assert part.usable_points(cfg, state, xy, distance=0.0).tolist() == [False, True, True, True, True, True, False]
    monkeypatch.setattr(convergence, "measured_positions", lambda cfg: xy)
    assert part.study_points(cfg, state).tolist() == xy[inside].tolist()

    monkeypatch.setattr(bayescal, "away_from_liquid_boundaries", lambda cfg, x, y: np.ones(len(x), bool))
    monkeypatch.setattr("axqua.solvers.openfoam.hotstart.load_hotstart", lambda cfg, path=None: state)
    table = pd.DataFrame(xy, columns=["x", "y"])
    with caplog.at_level("WARNING"):
        assert openfoam_situations.point_filter(cfg, table).tolist() == inside
    assert "3 of 6 measurement points are not used" in caplog.text     # the last one lies outside the whole reach
    cfg.openfoam.roi = None
    assert openfoam_situations.point_filter(cfg, table).tolist() == [True] * 6 + [False]


def test_the_command_writes_the_outline_and_shows_where_the_water_crosses_it(tmp_path, capsys):
    import json

    from axqua.cli import main

    cfg, state = with_pier(tmp_path)
    corner = np.arange(3)
    (cfg.model_dir).mkdir(parents=True)
    selafin._write_selafin(cfg.model_path(cfg.results_slf), state.x, state.y, corner[None, :] + 1, np.zeros(state.x.size, int),
                           [("VELOCITY U", "M/S", state.u), ("VELOCITY V", "M/S", state.v), ("WATER DEPTH", "M", state.depth), ("FREE SURFACE", "M", state.surface), ("BOTTOM", "M", state.bottom)],
                           title="steady", date=(2026, 1, 1, 0, 0, 0), double_precision=True)
    case = tmp_path / "case-config.yml"
    before = case.read_text()
    assert main(["part", str(case), "--upstream", "5", "--downstream", "12", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert gpd.read_file(data["path"]).area[0] == pytest.approx(360.0, rel=0.01) and data["cells"] > 0 and not data["eddy"] and not data["entered"]
    assert [c["kind"] for c in data["crossings"]].count("outflow") == 1 and case.read_text() == before
    case.write_text(before.replace("openfoam: {", f"openfoam: {{roi: {data['path']}, "))
    assert main(["part", str(case), "--show"]) == 0
    assert "outflow of 8" in capsys.readouterr().out.replace("7.9", "8")


def test_an_outline_that_was_changed_by_hand_is_kept(tmp_path):
    from axqua.core.errors import ConfigError
    from axqua.partcli import write_outline

    path = tmp_path / "geodata" / "outline.gpkg"
    square = box(690000.1234, 5340000.0, 690030.0, 5340020.0)
    assert write_outline(path, square, 25832) is None
    assert write_outline(path, square.buffer(5.0), 25832) is None                       # its own outline is drawn again
    by_hand = gpd.read_file(path)
    by_hand.geometry = [square.buffer(2.0)]
    by_hand.to_file(path, driver="GPKG", layer="outline")
    kept = write_outline(path, square, 25832)
    assert gpd.read_file(kept).area[0] == pytest.approx(square.buffer(2.0).area) and gpd.read_file(path).area[0] == pytest.approx(square.area)
    # a file with other layers stays as it is
    zones = tmp_path / "geodata.gpkg"
    gpd.GeoDataFrame({"Zone ID": [1]}, geometry=[square], crs=25832).to_file(zones, driver="GPKG", layer="mesh-zones")
    before = zones.read_bytes()
    with pytest.raises(ConfigError, match="mesh-zones"):
        write_outline(zones, square, 25832)
    assert zones.read_bytes() == before
