"""The land cover of a catchment as roughness zones (:mod:`axqua.hydrology.landcover`).

Made-up rasters and a made-up answer of the Overpass API: no test reaches the internet.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from axqua.hydrology import landcover

X0, Y0 = 700000.0, 5300000.0


def _worldcover():
    """A window of 20 x 10 cells of 10 m: cropland in the west, tree cover in the east, a pond of 2 x 2 cells."""
    from rasterio.transform import from_origin

    data = np.full((10, 20), 40, dtype="uint8")
    data[:, 10:] = 10
    data[4:6, 4:6] = 80
    return landcover.worldcover_polygons(data, from_origin(X0, Y0 + 100.0, 10.0, 10.0), "EPSG:25832", 25832)


def _lonlat(x, y):
    from pyproj import Transformer

    to = Transformer.from_crs("EPSG:25832", "EPSG:4326", always_xy=True)
    lon, lat = to.transform(x, y)
    return {"lon": lon, "lat": lat}


def _way(points, **tags):
    return {"type": "way", "tags": tags, "geometry": [_lonlat(x, y) for x, y in points]}


def _square(x, y, size):
    return [(x, y), (x + size, y), (x + size, y + size), (x, y + size), (x, y)]


def _overpass():
    pond = {"type": "relation", "tags": {"natural": "water", "type": "multipolygon"}, "members": [
        {"type": "way", "role": "outer", "geometry": [_lonlat(*p) for p in _square(X0 + 150, Y0 + 60, 30)]},
        {"type": "way", "role": "inner", "geometry": [_lonlat(*p) for p in _square(X0 + 160, Y0 + 70, 10)]},
    ]}
    return [
        _way(_square(X0 + 20, Y0 + 20, 10), building="yes"),
        _way(_square(X0 + 60, Y0 + 60, 10), building="no"),                       # not a building
        _way([(X0, Y0 + 50), (X0 + 200, Y0 + 50)], highway="residential"),          # paved, 6 m
        _way([(X0 + 100, Y0), (X0 + 100, Y0 + 100)], highway="track"),             # unpaved, 3 m
        _way([(X0 + 50, Y0), (X0 + 50, Y0 + 40)], highway="track", tracktype="grade1"),  # paved
        _way([(X0 + 120, Y0), (X0 + 120, Y0 + 40)], highway="tertiary", width="12 m"),
        _way([(X0 + 140, Y0), (X0 + 140, Y0 + 40)], highway="footway"),           # not a road of the map
        pond,
    ]


def test_worldcover_gives_one_polygon_per_class_with_its_area():
    frame = _worldcover()
    areas = dict(zip(frame["class"], frame.geometry.area))
    assert set(areas) == {"cropland", "tree-cover", "water"}
    assert areas["cropland"] == pytest.approx(100 * 100 - 400)
    assert areas["tree-cover"] == pytest.approx(100 * 100)
    assert areas["water"] == pytest.approx(400)


def test_openstreetmap_gives_buildings_roads_tracks_and_water():
    frame = landcover.osm_features(_overpass(), 25832)
    areas = dict(zip(frame["class"], frame.geometry.area))
    assert set(areas) == {"building", "road", "track", "osm-water"}
    assert areas["building"] == pytest.approx(100, rel=1e-3)
    assert areas["osm-water"] == pytest.approx(900 - 100, rel=1e-3)        # with its island
    # residential 200 m x 6 m, the paved track 40 m x 3 m, the tertiary road 40 m x 12 m (its own width)
    assert areas["road"] == pytest.approx(1200 + 120 + 480, rel=1e-3)
    assert areas["track"] == pytest.approx(100 * 3, rel=1e-3)
    query = landcover.overpass_query((11.0, 48.0, 11.1, 48.05))
    assert "(48.000000,11.000000,48.050000,11.100000)" in query and "out geom" in query


def test_the_layers_take_the_ground_in_their_order_and_fill_the_catchment():
    from shapely.geometry import box

    roi = box(X0, Y0, X0 + 200, Y0 + 100)
    zones = landcover.combine([landcover.osm_features(_overpass(), 25832), _worldcover()], roi)
    assert zones.geometry.area.sum() == pytest.approx(roi.area, rel=1e-6)    # nothing twice, nothing left
    by_class = dict(zip(zones["class"], zones.geometry))
    assert by_class["building"].area == pytest.approx(100, rel=1e-3)          # the building over the cropland
    assert not by_class["cropland"].intersects(by_class["building"].buffer(-0.1))
    assert by_class["road"].intersection(by_class["track"]).area < 1e-6       # the road takes the crossing
    assert by_class["track"].area == pytest.approx(300 - 3 * 6, rel=1e-3)
    assert list(zones["Zone ID"]) == [landcover.CLASSES[k].zone for k in zones["class"]]


def test_the_table_has_the_n_of_tr55_and_is_read_as_a_roughness_table(tmp_path):
    from shapely.geometry import box

    from axqua.core.geodata import read_roughness_zones

    roi = box(X0, Y0, X0 + 200, Y0 + 100)
    zones = landcover.combine([landcover.osm_features(_overpass(), 25832), _worldcover()], roi)
    rows = landcover.table_rows(zones, roi.area)
    path = landcover.write_table(tmp_path / landcover.TABLE, rows)
    table = read_roughness_zones(path)
    crop = table[40]
    assert crop.ks == 0.06 and crop.ks_min == 0.03 and crop.ks_max == 0.12
    assert crop.calibrate is True                                             # 39 % of the catchment
    assert table[201].calibrate is False                                      # a building: no infiltration, small
    by_class = {row["class"]: row for row in rows}
    assert by_class["tree-cover"]["roughness"] == 0.4
    assert by_class["osm-water"]["roughness"] == 0.03 and by_class["osm-water"]["infiltration"] == "no"
    assert by_class["road"]["infiltration"] == "no" and by_class["track"]["infiltration"] == "yes"


def test_a_class_takes_another_cover_or_number_and_the_sealed_layer_follows(tmp_path):
    import geopandas as gpd
    from shapely.geometry import box

    roi = box(X0, Y0, X0 + 200, Y0 + 100)
    zones = landcover.combine([landcover.osm_features(_overpass(), 25832), _worldcover()], roi)
    zones.to_file(tmp_path / landcover.ZONES)
    path = landcover.write_table(tmp_path / landcover.TABLE, landcover.table_rows(zones, roi.area))
    rows = landcover.edit(path, {"cropland": "cultivated-residue", "10": 0.6,
                                 "track": {"infiltration": "no"}})
    by_class = {row["class"]: row for row in landcover.read_table(path)}
    assert float(by_class["cropland"]["roughness"]) == 0.17 and by_class["cropland"]["cover"] == "cultivated-residue"
    assert float(by_class["tree-cover"]["roughness"]) == 0.6 and by_class["tree-cover"]["cover"] == "user"
    assert float(by_class["tree-cover"]["roughness_max"]) == 1.2
    sealed = gpd.read_file(landcover.write_sealed(tmp_path / landcover.ZONES, rows, tmp_path / landcover.SEALED))
    assert set(sealed["class"]) == {"building", "road", "track", "osm-water", "water"}
    with pytest.raises(landcover.LandCoverError, match="no class"):
        landcover.edit(path, {"vineyard": "fallow"})
    with pytest.raises(landcover.LandCoverError, match="no cover"):
        landcover.edit(path, {"cropland": "maize"})
    with pytest.raises(landcover.LandCoverError, match="between"):
        landcover.edit(path, {"cropland": 5.0})


def test_the_command_lists_the_covers_and_gives_one_cover_to_a_field(capsys):
    from axqua.hydrologycli import run_hydrology

    assert run_hydrology(["landcover", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert {c["cover"] for c in data["covers"]} == set(landcover.COVERS)
    assert run_hydrology(["landcover", "--cover", "fallow", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert data["settings"] == {"friction.default_law": 4, "friction.default_coefficient": 0.05}


def test_a_land_cover_is_fetched_into_the_case_without_a_network(tmp_path, monkeypatch, capsys):
    """The downloads replaced: what the command writes and the settings it answers with."""
    from axqua.config import load_config
    from axqua.hydrologycli import run_hydrology
    from axqua.solvers.telemac.hydrology import manning_outlet
    from test_hydrology import _catchment

    case = _catchment(tmp_path)
    monkeypatch.setattr(landcover, "_worldcover", lambda cfg: [_worldcover().set_geometry(
        _worldcover().geometry.translate(-10, -50))])
    monkeypatch.setattr(landcover, "_openstreetmap", lambda cfg: landcover.osm_features(_overpass(), 25832))
    assert run_hydrology(["fetch", str(case), "landcover", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert data["settings"]["friction.roughness_law"] == 4
    assert data["settings"]["geodata.roughness_table"] == "user-sources/hydrology/land-cover-roughness.csv"
    assert sum(data["shares"].values()) == pytest.approx(1.0, abs=1e-3)
    # entered in the case, the outlet section takes Manning's n
    text = case.read_text().replace("hydrology:\n", "friction:\n  roughness_law: 4\nhydrology:\n")
    text = text.replace("geodata:\n", "geodata:\n  roughness_zones: user-sources/hydrology/land-cover.gpkg\n"
                                     "  roughness_table: user-sources/hydrology/land-cover-roughness.csv\n")
    case.write_text(text)
    assert manning_outlet(load_config(case)) is True
    assert run_hydrology(["landcover", str(case), "--set", '{"cropland": "fallow"}', "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert {row["class"]: float(row["roughness"]) for row in data["rows"]}["cropland"] == 0.05
    assert Path(tmp_path / "user-sources" / "hydrology" / landcover.SEALED).is_file()


@pytest.mark.parametrize("first", ['{"elements": [], "remark": "runtime error: Query timed out in \"query\" at line 1 after 181 seconds."}', "no json"])
def test_an_answer_that_ran_out_of_time_is_no_answer(monkeypatch, first):
    """Overpass sends it with HTTP 200 and the elements found until then: the next server is asked."""
    from axqua.hydrology import fetch

    monkeypatch.setattr(fetch, "catchment_bounds_lonlat", lambda cfg: (13.0, 48.0, 13.1, 48.1))
    cfg = type("Case", (), {"crs_epsg": 25832})()
    asked = []

    def post(server, data):
        asked.append(server)
        return (first if len(asked) == 1 else json.dumps({"elements": _overpass()})).encode()

    monkeypatch.setattr(landcover, "_post", post)
    assert len(landcover._openstreetmap(cfg)) > 0 and asked == list(landcover.OVERPASS[:2])
    monkeypatch.setattr(landcover, "_post", lambda server, data: first.encode())
    with pytest.raises(OSError, match="overpass"):
        landcover._openstreetmap(cfg)


def test_the_download_says_where_the_map_has_no_class(tmp_path, monkeypatch, capsys):
    """A tile of WorldCover that could not be read leaves a part of the catchment without a class."""
    from axqua.hydrologycli import run_hydrology
    from test_hydrology import _catchment

    case = _catchment(tmp_path)
    monkeypatch.setattr(landcover, "_worldcover", lambda cfg: [_worldcover().set_geometry(_worldcover().geometry.translate(40, -50))])
    monkeypatch.setattr(landcover, "_openstreetmap", lambda cfg: landcover.osm_features(_overpass(), 25832))
    assert run_hydrology(["fetch", str(case), "landcover", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert len(data["notes"]) == 1 and "ESA WorldCover could not be read for" in data["notes"][0]
    assert "OpenStreetMap" in Path(data["zones"] + ".json").read_text()                 # which was read all the same


def test_a_case_with_a_roughness_table_of_its_own_still_gets_the_covers(tmp_path, capsys):
    from axqua.hydrologycli import run_hydrology
    from test_hydrology import _catchment

    case = _catchment(tmp_path)
    table = tmp_path / "ks.csv"
    table.write_text("zone_id,ks\n1,0.05\n")
    case.write_text(case.read_text().replace("geodata:\n", "geodata:\n  roughness_table: ks.csv\n", 1))
    assert run_hydrology(["landcover", str(case), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert {c["cover"] for c in data["covers"]} == set(landcover.COVERS) and data["rows"] == [] and "ks.csv" in data["notes"][0]
    assert run_hydrology(["landcover", str(case), "--file", str(table), "--json"]) != 0
