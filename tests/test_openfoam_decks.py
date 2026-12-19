"""Bridge decks and culvert roofs in the OpenFOAM mesh: levels on the underside and the top, the cells between them taken out."""

from __future__ import annotations

import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import LineString, Point, box

from axqua.solvers.openfoam import decks, fields, quality
from axqua.solvers.openfoam import mesh as ofmesh
from axqua.solvers.openfoam.hotstart import State2D
from axqua.solvers.openfoam.polymesh import validate

# a flume of 40 m by 10 m with a bridge between x = 18 and 22 m; its bed lies at 100 m a.s.l. and rises to 103 m beyond y = 9 m
ROAD = {"Name": "road", "Type": "bridge deck", "z-low": 102.0, "z-high": 102.8, "geometry": box(18, -1, 22, 11)}
LEFT = {"Name": "left", "Type": "abutment", "z-high": 102.8, "geometry": box(18, -1, 22, 2)}
PIER = {"Name": "pier", "Type": "pier", "geometry": Point(20, 5.5).buffer(0.4)}


def _case(tmp_path, rows, *, bank=False, **openfoam):
    import rasterio
    from rasterio.transform import from_origin

    from axqua.config import load_config

    x, y = np.meshgrid(np.arange(-5, 45, 0.25) + 0.125, np.arange(15, -5, -0.25) - 0.125)
    z = np.full(x.shape, 100.0) + (np.clip((y - 8.0) / 1.0, 0, 1) * 3.0 if bank else 0.0)
    with rasterio.open(tmp_path / "dem.tif", "w", driver="GTiff", height=z.shape[0], width=z.shape[1], count=1, dtype="float32", crs="EPSG:25832", transform=from_origin(-5, 15, 0.25, 0.25)) as dst:
        dst.write(z.astype("float32"), 1)
    (tmp_path / "pysource.sh").write_text("# stub\n")
    gpd.GeoDataFrame({"n": [1]}, geometry=[box(0, 0, 40, 10)], crs="EPSG:25832").to_file(tmp_path / "roi.gpkg")
    gpd.GeoDataFrame({"Type (inflow/outflow)": ["inflow", "outflow"]}, geometry=[LineString([(0, 0), (0, 10)]), LineString([(40, 0), (40, 10)])], crs="EPSG:25832").to_file(tmp_path / "liquid.gpkg")
    names = sorted({k for r in rows for k in r if k != "geometry"})
    if rows:
        gpd.GeoDataFrame({n: [r.get(n) for r in rows] for n in names}, geometry=[r["geometry"] for r in rows], crs="EPSG:25832").to_file(tmp_path / "structure.gpkg")
    given = {"cell_size": 0.5, "n_layers": 14, "domain": "roi", "align_to_flow": "false", "headroom_mode": "fixed", "auto_bed_layer": "false", **openfoam}
    (tmp_path / "case-config.yml").write_text("project: {name: bridge, crs_epsg: 25832}\ntelemac: {pysource: pysource.sh}\n"
        f"geodata: {{dem_initial: dem.tif, boundary: roi.gpkg{', structures: structure.gpkg' if rows else ''}}}\n"
        "boundaries: {liquid_boundaries: liquid.gpkg, prescribed_flowrate: 20.0, prescribed_elevation: 101.5}\n"
        "openfoam: {" + ", ".join(f"{k}: {v}" for k, v in given.items()) + "}\n")
    return load_config(tmp_path / "case-config.yml")


def _water(level, velocity=1.0):
    x, y = (a.ravel() for a in np.meshgrid(np.arange(0, 40.1, 0.5), np.arange(0, 10.1, 0.5)))
    n = x.size
    return State2D(x=x, y=y, triangles=np.zeros((0, 3), dtype=int), depth=np.full(n, level - 100.0), surface=np.full(n, level), bottom=np.full(n, 100.0), u=np.full(n, velocity), v=np.zeros(n))


def _volumes(mesh):
    return quality.cell_geometry(mesh.polymesh, *quality.face_geometry(mesh.polymesh))[1]


def _below(mesh, x=20.0):
    """The cells of the columns at *x*."""
    return np.abs(mesh.cell_centres[:, 0] - x) < 0.3


def test_the_water_flows_under_and_over_a_flooded_deck(tmp_path):
    mesh = ofmesh.build_mesh(_case(tmp_path, [ROAD]), state=_water(103.2))
    assert not validate(mesh.polymesh)
    low, high = mesh.cell_bounds
    column = _below(mesh)
    # no cell is left between the underside and the top, and one level lies on each of them
    assert not ((mesh.cell_centres[:, 2] > 102.0) & (mesh.cell_centres[:, 2] < 102.8) & column).any()
    assert np.isclose(high[column & (low < 102)].max(), 102.0) and np.isclose(low[column & (low > 102)].min(), 102.8)
    assert mesh.lid.min() == pytest.approx(103.7)                              # 0.5 m of air above the water, which is more than above the deck
    walls = mesh.polymesh.patch_face_ids("structures")
    area = np.abs(mesh.polymesh.face_normals(walls))
    assert area[:, 2].sum() == pytest.approx(2 * 4 * 10, rel=1e-6)             # underside and top of 4 m by 10 m
    assert area[:, 0].sum() == pytest.approx(2 * 0.8 * 10, rel=0.02)           # and its two faces across the flow
    assert "structures" in mesh.wall_patches
    assert mesh.n_cells == mesh.grid.n_columns * mesh.n_layers - mesh.removed.sum() == mesh.cell_column.size == low.size
    # the volume that is missing is that of the deck
    assert _volumes(mesh).sum() == pytest.approx(40 * 10 * 3.7 - 4 * 10 * 0.8, rel=1e-6)
    assert any("water can flow over it" in note for note in mesh.notes)


def test_a_deck_above_the_water_is_left_out_and_the_build_says_how_far(tmp_path):
    mesh = ofmesh.build_mesh(_case(tmp_path, [ROAD]), state=_water(101.0))
    assert mesh.removed is None and "structures" not in [p.name for p in mesh.polymesh.patches]
    assert any("0.50 m above the top of the model" in note for note in mesh.notes)


def test_a_deck_that_the_model_does_not_overtop_closes_it_to_the_top(tmp_path):
    mesh = ofmesh.build_mesh(_case(tmp_path, [ROAD]), state=_water(101.9))         # the top of the model lies at 102.4 m
    assert not validate(mesh.polymesh)
    column = _below(mesh)
    assert mesh.cell_bounds[1][column].max() == pytest.approx(102.0)
    assert mesh.cell_bounds[1][~column].max() == pytest.approx(102.4)
    assert any("water cannot flow over it" in note for note in mesh.notes)


def test_under_a_rigid_lid_the_deck_presses_the_water_down(tmp_path):
    mesh = ofmesh.build_mesh(_case(tmp_path, [ROAD], mode="rigid-lid", auto_layers="false", n_layers=8), state=_water(102.3))
    assert not validate(mesh.polymesh)
    assert mesh.cell_bounds[1][_below(mesh)].max() == pytest.approx(102.0)
    assert mesh.cell_bounds[1].max() == pytest.approx(102.3)                       # the lid itself is never raised


def test_a_pier_and_an_abutment_end_at_the_deck(tmp_path):
    mesh = ofmesh.build_mesh(_case(tmp_path, [ROAD, LEFT, PIER]), state=_water(103.2))
    assert not validate(mesh.polymesh)
    x, y, z = mesh.cell_centres.T
    for place in ((np.abs(y - 1.0) < 0.3), (np.abs(y - 5.25) < 0.3)):               # in the abutment, at the pier
        here = (np.abs(x - 20.0) < 0.3) & place
        assert here.any() and (z[here] > 102.8).all()
    # the bed has no face below them, and its roughness has one value per face that is left
    ids = mesh.polymesh.patch_face_ids("bed")
    assert ids.size == mesh.bed_columns.size < mesh.grid.n_columns
    report = quality.assess(mesh)
    assert report.usable


def test_terrain_that_reaches_the_deck_closes_the_opening(tmp_path):
    mesh = ofmesh.build_mesh(_case(tmp_path, [ROAD], bank=True), state=_water(103.6))
    assert not validate(mesh.polymesh)
    x, y, z = mesh.cell_centres.T
    under = (np.abs(x - 20.0) < 0.3) & (z < 102.0)
    assert 8.0 < y[under].max() < 9.0                                               # the bank reaches the underside at y = 8.67 m
    assert _volumes(mesh).min() > 0


def test_a_footbridge_narrower_than_a_cell_has_no_gaps(tmp_path):
    thin = {**ROAD, "geometry": box(20.1, -1, 20.4, 11)}
    mesh = ofmesh.build_mesh(_case(tmp_path, [thin]), state=_water(103.2))
    assert mesh.removed.any(axis=1).sum() == 20


def test_the_water_starts_faster_in_the_opening(tmp_path):
    mesh = ofmesh.build_mesh(_case(tmp_path, [ROAD]), state=_water(102.4))
    alpha = fields.initial_alpha(mesh)
    u = fields.initial_velocity(mesh, alpha)[:, 0]
    low, high = mesh.cell_bounds
    discharge = np.bincount(mesh.cell_column, weights=u * (high - low), minlength=mesh.grid.n_columns)
    assert discharge == pytest.approx(np.full(mesh.grid.n_columns, 2.4), rel=1e-6)


def test_the_layers_are_shared_out_by_height():
    assert decks._share_layers((3.0, 1.2, 1.5), 14, (3, 1, 3)) == (7, 3, 4)
    assert decks._share_layers((10.0, 0.2, 0.1), 14, (3, 1, 3)) == (10, 1, 3)
    assert decks._share_layers((1.0, 0.4, 0.0), 4, (3, 1, 0)) == (3, 1, 0)
    assert sum(decks._share_layers((0.3, 5.0, 0.6), 7, (3, 1, 3))) == 7


def test_two_decks_side_by_side_both_get_their_levels(tmp_path):
    second = {**ROAD, "Name": "rail", "z-low": 101.4, "z-high": 102.6, "geometry": box(24, -1, 28, 11)}
    mesh = ofmesh.build_mesh(_case(tmp_path, [ROAD, second], n_layers=16), state=_water(103.2))
    assert not validate(mesh.polymesh)
    for x, under, over in ((20.0, 102.0, 102.8), (26.0, 101.4, 102.6)):
        low, high = (bound[_below(mesh, x)] for bound in mesh.cell_bounds)
        assert np.isclose(high[low < under].max(), under) and np.isclose(low[low > under].min(), over)
