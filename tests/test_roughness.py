"""Roughness-zone interpolation onto the mesh nodes.

Builds tiny synthetic roughness zones (two side-by-side polygons with integer
``Zone ID`` 1 and 2) plus a zone->ks CSV, then checks:

* :func:`axqua.mesh.read_roughness_table` parses the CSV (with and without a
  header row);
* :func:`axqua.mesh.interpolate_roughness` tags each node with its zone's ks;
* :func:`axqua.mesh.write_mesh` carries the per-node roughness into the
  geometry SELAFIN as the ``BOTTOM FRICTION`` variable.

Requires the ``axqua-env`` environment (geopandas). No TELEMAC needed.

Run directly:  mamba run -n axqua-env python tests/test_roughness.py
Or via pytest: mamba run -n axqua-env pytest tests/test_roughness.py
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest


def _write_fixtures(d: Path) -> Path:
    """Two zones split at x = x0 + w/2: left = zone 1 (ks 0.2), right = 2 (0.5)."""
    import geopandas as gpd
    from shapely.geometry import Polygon

    crs = "EPSG:25832"
    x0, y0, w, h = 700000.0, 5340000.0, 200.0, 60.0
    xm = x0 + w / 2
    geo = d / "geo"
    geo.mkdir(parents=True, exist_ok=True)

    left = Polygon([(x0, y0), (xm, y0), (xm, y0 + h), (x0, y0 + h)])
    right = Polygon([(xm, y0), (x0 + w, y0), (x0 + w, y0 + h), (xm, y0 + h)])
    gpd.GeoDataFrame(
        {"Zone ID": [1, 2]}, geometry=[left, right], crs=crs
    ).to_file(geo / "roughness-zones.gpkg", driver="GPKG")

    (geo / "roughness-table.csv").write_text("zone_id,ks\n1,0.2\n2,0.5\n")

    cfg_yaml = d / "rough-test.yml"
    cfg_yaml.write_text(f"""
project:
  name: rough-test
  crs_epsg: 25832
telemac:
  pysource: {geo / "roughness-table.csv"}   # not sourced in this test
geodata:
  dem_initial: geo/dem.tif                   # dummy (existence not checked here)
  boundary: geo/boundary.shp
  roughness_zones: geo/roughness-zones.gpkg
  roughness_table: geo/roughness-table.csv
boundaries:
  liquid_boundaries: geo/lb.shp
""")
    return cfg_yaml


def _toy_mesh(x0=700000.0, y0=5340000.0, w=200.0, h=60.0):
    """A 4-node, 2-triangle mesh straddling the zone split."""
    from axqua.mesh import Mesh

    xm = x0 + w / 2
    # nodes: two left of the split (zone 1), two right (zone 2)
    x = np.array([x0 + w * 0.25, x0 + w * 0.25, xm + w * 0.25, xm + w * 0.25])
    y = np.array([y0 + 10, y0 + h - 10, y0 + 10, y0 + h - 10])
    tris = np.array([[0, 1, 2], [1, 3, 2]])
    return Mesh(
        x=x, y=y, triangles=tris, bottom=np.zeros(4),
        ipobo=np.arange(1, 5), boundary_nodes=np.arange(4),
        element_matid=np.ones(2, dtype=int), node_matid=np.ones(4, dtype=int),
    )


def run_roughness_test(tmp: Path) -> None:
    from axqua.config import load_config
    from axqua.mesh import interpolate_roughness, read_roughness_table, write_mesh

    cfg_yaml = _write_fixtures(tmp)
    cfg = load_config(cfg_yaml)

    # 1) table parsing — header row detected and skipped
    table = read_roughness_table(cfg.geodata.roughness_table)
    assert table == {1: 0.2, 2: 0.5}, f"bad table: {table}"

    # ... and a header-less CSV parses the same
    headerless = tmp / "geo" / "rt-nohdr.csv"
    headerless.write_text("1,0.2\n2,0.5\n")
    assert read_roughness_table(headerless) == {1: 0.2, 2: 0.5}

    # 2) interpolation — left nodes -> zone 1 / ks 0.2, right -> zone 2 / ks 0.5
    mesh = interpolate_roughness(cfg, _toy_mesh())
    assert mesh.roughness is not None
    np.testing.assert_allclose(mesh.roughness, [0.2, 0.2, 0.5, 0.5])
    # FRIC_ID (node_matid) must carry the Zone ID, not stay all-1 (the bug)
    np.testing.assert_array_equal(mesh.node_matid, [1, 1, 2, 2])
    assert set(mesh.element_matid.tolist()) <= {1, 2}

    # 3) the geometry SELAFIN carries BOTTOM FRICTION + the FRIC_ID zones
    slf = write_mesh(mesh, tmp / "mesh.slf", title="rough-test")
    raw = Path(slf).read_bytes()
    assert b"BOTTOM FRICTION" in raw, "roughness not written as BOTTOM FRICTION"
    assert b"FRIC_ID" in raw, "friction zone id not written as FRIC_ID"

    print("ROUGHNESS TEST PASSED")
    print(f"  table: {table}")
    print(f"  per-node ks: {mesh.roughness.tolist()}  FRIC_ID: {mesh.node_matid.tolist()}")
    print(f"  geometry: {slf}")


def test_friction_tbl_from_roughness(tmp_path):
    """The friction .tbl is derived from the roughness table (NIKU + ks) when no
    explicit friction.zones are given, matching the geometry's FRIC_ID zones."""
    from axqua import steering
    from axqua.config import load_config

    cfg = load_config(_write_fixtures(tmp_path))
    cfg.ensure_dirs()
    tbl = Path(steering.write_friction_tbl(cfg)).read_text()
    assert "1\tNIKU\t0.2000\tNULL" in tbl, tbl
    assert "2\tNIKU\t0.5000\tNULL" in tbl, tbl
    assert tbl.strip().endswith("END")
    # the .cas globals reuse the first zone (NIKU law 5)
    assert steering._global_friction(cfg) == (5, 0.2)


def test_a_colebrook_white_zone_is_law_6_with_its_manning_column(tmp_path):
    """TELEMAC-2D numbers Colebrook-White 6 and reads a Manning value after its ks
    (friction_read.f); aXqua had it as 7, so a law-6 zone was written as MANN."""
    import pytest

    from axqua import steering
    from axqua.config import load_config

    cfg = load_config(_write_fixtures(tmp_path))
    cfg.ensure_dirs()
    cfg.friction.roughness_law = 6
    tbl = Path(steering.write_friction_tbl(cfg)).read_text()
    assert "1\tCOWH\t0.2000\t0.02\tNULL" in tbl, tbl
    cfg.friction.roughness_law = 7
    with pytest.raises(ValueError, match="no friction law 7"):
        steering.write_friction_tbl(cfg)


BOUNDS_CSV = """zone_id,ks_min, ks_max, calibration
1,0.01,0.3, True
2,0.5,0.5, False
3,0.05,0.5, True
"""


def test_read_roughness_zones_bounds_schema(tmp_path):
    """The ks_min/ks_max/calibration schema: nominal ks is the prior midpoint, and
    the header's stray whitespace (', ks_max') must not hide a column."""
    from axqua.core.geodata import read_roughness_table, read_roughness_zones

    path = tmp_path / "roughness-table.csv"
    path.write_text(BOUNDS_CSV)

    zones = read_roughness_zones(path)
    assert set(zones) == {1, 2, 3}
    assert (zones[1].ks_min, zones[1].ks_max) == (0.01, 0.3)
    assert zones[1].calibrate is True
    assert zones[2].calibrate is False
    # nominal = midpoint of the prior, NOT the first numeric column (ks_min)
    assert read_roughness_table(path) == {1: 0.155, 2: 0.5, 3: 0.275}


def test_read_roughness_zones_legacy_schema(tmp_path):
    """The legacy `zone_id,ks` table still parses, with no bounds and no flag."""
    from axqua.core.geodata import read_roughness_table, read_roughness_zones

    path = tmp_path / "legacy.csv"
    path.write_text("zone_id,ks\n1,0.2\n2,0.5\n")
    assert read_roughness_table(path) == {1: 0.2, 2: 0.5}
    assert read_roughness_zones(path)[1].calibrate is None
    # headerless positional form
    bare = tmp_path / "bare.csv"
    bare.write_text("1,0.2\n2,0.5\n")
    assert read_roughness_table(bare) == {1: 0.2, 2: 0.5}


def test_calibration_parameters_from_roughness_table(tmp_path):
    """Zones flagged for calibration become `zone<N>` parameters over their own
    bounds; unflagged and degenerate ones do not, and non-zone config parameters
    survive the merge."""
    from axqua.calibration import merged_parameters
    from axqua.config import CalibrationParameter, load_config

    cfg = load_config(_write_fixtures(tmp_path))
    Path(cfg.geodata.roughness_table).write_text(BOUNDS_CSV)
    cfg.calibration.parameters = [
        CalibrationParameter(name="VELOCITY DIFFUSIVITY", min=0.001, max=0.05),
        # a stale hand-written zone1 must lose to the table's bounds
        CalibrationParameter(name="zone1", min=0.05, max=0.45),
    ]
    params = {p.name: (p.min, p.max) for p in merged_parameters(cfg)}
    assert params["zone1"] == (0.01, 0.3), "table bounds must win over the config"
    assert params["zone3"] == (0.05, 0.5)
    assert "zone2" not in params, "calibration=False zone must not be inferred"
    assert params["VELOCITY DIFFUSIVITY"] == (0.001, 0.05)


def test_bounds_without_calibration_column_calibrates_all(tmp_path):
    """Writing a genuine [ks_min, ks_max] range IS the declaration: with no
    `calibration` column every non-degenerate zone is calibrated, rather than
    silently none. The column exists to opt a zone OUT."""
    from axqua.calibration import roughness_zone_parameters
    from axqua.config import load_config

    cfg = load_config(_write_fixtures(tmp_path))
    Path(cfg.geodata.roughness_table).write_text(
        "zone_id,ks_min,ks_max\n1,0.01,0.3\n2,0.5,0.5\n")
    names = {p.name for p in roughness_zone_parameters(cfg)}
    assert names == {"zone1"}, "zone2's degenerate prior is a fixed value, not a range"


def test_roughness(tmp_path):
    run_roughness_test(tmp_path)


if __name__ == "__main__":
    import tempfile

    run_roughness_test(Path(tempfile.mkdtemp()))


def test_polygon_of_points_agrees_with_the_nearest_polygon_of_a_spatial_join():
    """Inside, on a shared edge, in an overlap (the first polygon) and outside (the nearest one)."""
    import geopandas as gpd
    from shapely.geometry import MultiPolygon, Point, box

    from axqua.core.geodata import polygon_of_points

    shapes = gpd.GeoSeries([box(0, 0, 10, 10), None, box(10, 0, 20, 10),
                            MultiPolygon([box(15, 0, 25, 10), box(0, 20, 10, 30)])], crs=25832)
    x = np.array([5.0, 10.0, 12.0, 17.0, 24.0, 5.0, -3.0, 28.0, 5.0])
    y = np.array([5.0, 5.0, 5.0, 5.0, 5.0, 25.0, 5.0, 5.0, 17.0])
    rows = polygon_of_points(shapes.values, x, y)
    np.testing.assert_array_equal(rows, [0, 0, 2, 2, 3, 3, 0, 3, 3])

    rng = np.random.default_rng(3)
    zones = gpd.GeoSeries([Point(px, py).buffer(6) for px, py in rng.uniform(0, 100, (12, 2))], crs=25832)
    px, py = rng.uniform(-10, 110, (2, 400))
    found = polygon_of_points(zones.values, px, py)
    distance = np.array([zones.distance(Point(a, b)).to_numpy() for a, b in zip(px, py)])
    np.testing.assert_allclose(distance[np.arange(400), found], distance.min(axis=1))
    assert polygon_of_points(zones.values, [], []).shape == (0,)


def test_polygon_of_points_needs_a_polygon():
    from axqua.core.geodata import polygon_of_points

    with pytest.raises(ValueError, match="no polygon"):
        polygon_of_points([None], [1.0], [1.0])
