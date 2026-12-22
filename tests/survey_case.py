"""A small built case with a steady result, for the tests of the survey planner.

The reach is a straight channel of 200 m by 60 m on a mesh of 2 m: a parabolic cross section that is dry at both banks, 0.9 m deep in the middle and 1.6 m deep in a pool between x = 140 m and x = 170 m, which cannot be waded. The water flows in the direction of x, the faster the deeper. The inflow is the line x = 0, the outflow the line x = 200 m, and roughness zone 1 is the upstream half, zone 2 the downstream half. No simulation program is needed: the geometry and the result are written with the SELAFIN writers of aXqua.
"""

from __future__ import annotations

from pathlib import Path

import json

import numpy as np

X0, Y0, WIDTH, HEIGHT, STEP = 700000.0, 5340000.0, 200.0, 60.0, 2.0
#: A point on the left bank beside the middle of the reach, one at its downstream end.
ACCESS = (X0 + 60.0, Y0 + 1.0)
LEAVE = (X0 + 160.0, Y0 + 1.0)


def channel():
    """``x, y, ikle (1-based), depth, u, bed`` of the channel."""
    xs, ys = np.arange(0.0, WIDTH + STEP / 2, STEP), np.arange(0.0, HEIGHT + STEP / 2, STEP)
    gx, gy = np.meshgrid(xs, ys)
    x, y = gx.ravel(), gy.ravel()
    nx, ny = len(xs), len(ys)
    ikle = []
    for j in range(ny - 1):
        for i in range(nx - 1):
            a, b, c, d = j * nx + i, j * nx + i + 1, (j + 1) * nx + i + 1, (j + 1) * nx + i
            ikle += [[a + 1, b + 1, c + 1], [a + 1, c + 1, d + 1]]
    deepest = np.where((x >= 140.0) & (x <= 170.0), 1.6, 0.9)
    depth = np.maximum(deepest * (1.0 - ((y - HEIGHT / 2) / 27.0) ** 2), 0.0)
    u = 1.2 * (depth / 0.9) ** (2.0 / 3.0)
    return X0 + x, Y0 + y, np.array(ikle), depth, u, 400.0 - depth


def write_case(folder: Path, *, calibration: bool = True, result: bool = True, zones: bool = True) -> Path:
    """Write the case file, its zone layer and the built model with its result. Returns the case file."""
    import geopandas as gpd
    from shapely.geometry import Polygon

    from axqua.core import selafin

    folder = Path(folder)
    geo = folder / "geo"
    geo.mkdir(parents=True, exist_ok=True)
    xm = X0 + WIDTH / 2
    left = Polygon([(X0, Y0), (xm, Y0), (xm, Y0 + HEIGHT), (X0, Y0 + HEIGHT)])
    right = Polygon([(xm, Y0), (X0 + WIDTH, Y0), (X0 + WIDTH, Y0 + HEIGHT), (xm, Y0 + HEIGHT)])
    gpd.GeoDataFrame({"Zone ID": [1, 2]}, geometry=[left, right], crs="EPSG:25832").to_file(geo / "roughness-zones.gpkg", driver="GPKG")
    (geo / "roughness-table.csv").write_text("zone_id,ks\n1,0.2\n2,0.5\n")
    case = folder / "survey-test.yml"
    text = f"""
project:
  name: survey-test
  crs_epsg: 25832
telemac:
  pysource: {geo / "roughness-table.csv"}
geodata:
  dem_initial: geo/dem.tif
  boundary: geo/boundary.shp
"""
    if zones:
        text += "  roughness_zones: geo/roughness-zones.gpkg\n  roughness_table: geo/roughness-table.csv\n"
    text += "boundaries:\n  liquid_boundaries: geo/lb.shp\n"
    if calibration:
        text += """calibration:
  parameters:
    - {name: zone1, min: 0.02, max: 0.30}
    - {name: zone2, min: 0.05, max: 0.60}
    - {name: VELOCITY DIFFUSIVITY, min: 0.000001, max: 0.01}
"""
    case.write_text(text)

    from axqua.config import load_config

    cfg = load_config(case)
    model = Path(cfg.model_dir)
    model.mkdir(parents=True, exist_ok=True)
    x, y, ikle, depth, u, bed = channel()
    selafin.write_geometry(model / cfg.geometry_slf, x, y, ikle, np.zeros(x.size, dtype=int), bottom=bed)
    nx = int(round(WIDTH / STEP)) + 1
    ny = x.size // nx
    rows = [f"4 5 5  0 0 0 0  2  0 0 0  {j * nx + 1}  {j + 1}  # inflow" for j in range(ny)]
    rows += [f"5 4 4  0 0 0 0  2  0 0 0  {j * nx + nx}  {len(rows) + j + 1}  # outflow" for j in range(ny)]
    (model / cfg.boundary_cli).write_text("\n".join(rows) + "\n")
    if result:
        selafin.write_initial_state(model / cfg.results_slf, x, y, ikle, np.zeros(x.size, dtype=int), depth, velocity_u=u, velocity_v=np.zeros(x.size), bottom=bed)
    return case


#: A lake of 600 m by 300 m on a mesh of 5 m, for the survey of a boat.
LAKE_WIDTH, LAKE_HEIGHT, LAKE_STEP = 600.0, 300.0, 5.0
#: The slipway of the lake, on its southern shore.
SLIPWAY = (X0 + 300.0, Y0 - 5.0)


def lake_flow(*, jet: bool = True, island: bool = False):
    """A made-up lake as a :class:`axqua.survey.field.FlowField`: a bowl up to 10 m deep, an inflow channel 40 m wide and 1.5 m deep at x = 0, an outflow 50 m wide and 3 m deep at x = 600 m, and a throughflow of millimeters per second. *jet* adds the inflow that spreads into the lake (0.45 m/s at the line), *island* a dry island of 60 m in the middle. Roughness zone 1 is the western half, zone 2 the eastern half."""
    from scipy.spatial import cKDTree

    from axqua.survey.field import FlowField

    xs, ys = np.arange(0.0, LAKE_WIDTH + LAKE_STEP / 2, LAKE_STEP), np.arange(0.0, LAKE_HEIGHT + LAKE_STEP / 2, LAKE_STEP)
    gx, gy = np.meshgrid(xs, ys)
    x, y = gx.ravel(), gy.ravel()
    nx, ny = len(xs), len(ys)
    triangles = []
    for j in range(ny - 1):
        for i in range(nx - 1):
            a, b, c, d = j * nx + i, j * nx + i + 1, (j + 1) * nx + i + 1, (j + 1) * nx + i
            triangles += [[a, b, c], [a, c, d]]
    middle = LAKE_HEIGHT / 2
    bowl = 10.0 * np.clip(1.0 - ((x - LAKE_WIDTH / 2) / (LAKE_WIDTH / 2 - 20.0)) ** 2 - ((y - middle) / (middle - 20.0)) ** 2, 0.0, None)
    inlet = np.where((np.abs(y - middle) <= 20.0) & (x <= 120.0), 1.5, 0.0)
    outlet = np.where((np.abs(y - middle) <= 25.0) & (x >= 500.0), 3.0, 0.0)
    depth = np.maximum.reduce([bowl, inlet, outlet])
    if island:
        depth = np.where(np.hypot(x - LAKE_WIDTH / 2, y - middle) <= 30.0, 0.0, depth)
    wet = depth > 0.05
    u = np.where(wet, 2.5 / (LAKE_HEIGHT * np.maximum(depth, 0.5)), 0.0)                    # the throughflow: a few millimeters per second
    if jet:
        u = u + np.where(wet, 0.45 * np.exp(-x / 120.0) * np.exp(-((y - middle) / (20.0 + 0.4 * x)) ** 2) + 0.25 * np.exp(-(LAKE_WIDTH - x) / 50.0) * np.exp(-((y - middle) / 25.0) ** 2), 0.0)
    liquid = ((x == 0.0) & (np.abs(y - middle) <= 20.0)) | ((x == LAKE_WIDTH) & (np.abs(y - middle) <= 25.0))
    hops = np.rint(cKDTree(np.column_stack([x[liquid], y[liquid]])).query(np.column_stack([x, y]))[0] / LAKE_STEP).astype(int)
    return FlowField(x=X0 + x, y=Y0 + y, triangles=np.array(triangles), depth=depth, u=u, v=np.zeros_like(u), bed=500.0 - depth, hops=hops, zone=np.where(x < LAKE_WIDTH / 2, 1, 2), source="r2d.slf")


def set_areas(cfg, *polygons) -> Path:
    """Write polygons (lists of ``(x, y)``) into the layer ``walkable_areas`` of the case."""
    import geopandas as gpd
    from shapely.geometry import Polygon

    from axqua.survey import output, planner

    path = planner.gpkg_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    frame = gpd.GeoDataFrame({"name": [f"area {n}" for n in range(1, len(polygons) + 1)]}, geometry=[Polygon(p) for p in polygons], crs=f"EPSG:{cfg.crs_epsg}")
    frame.to_file(path, layer=output.WALKABLE_LAYER, driver="GPKG")
    return path


def set_points(cfg, **roles) -> Path:
    """Write points into the layer ``access_points`` of the case: ``set_points(cfg, access=(x, y), leave=(x, y))``."""
    import geopandas as gpd
    from shapely.geometry import Point

    from axqua.survey import output, planner

    path = planner.gpkg_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    frame = gpd.GeoDataFrame({"role": list(roles), "name": [f"the {role}" for role in roles]}, geometry=[Point(*xy) for xy in roles.values()], crs=f"EPSG:{cfg.crs_epsg}")
    frame.to_file(path, layer=output.ACCESS_LAYER, driver="GPKG")
    return path


#: A field of 300 m by 200 m on a mesh of 5 m that falls to the south, for the survey of the soil of a catchment.
FIELD_WIDTH, FIELD_HEIGHT, FIELD_STEP = 300.0, 200.0, 5.0
#: The farm yard where the survey of the field starts, beside its southwest corner.
FARM = (X0 - 20.0, Y0 + 10.0)


def write_catchment(folder: Path, *, volumes: bool = True, sediment: bool = False) -> Path:
    """Write a case in the hydrology mode with its built model and a hydrology result. Returns the case file.

    Two soil zones (silt loam in the west half, sandy loam in the east), a land cover table of the kind ``axqua hydrology fetch landcover`` writes (cropland, grassland in the north, a strip of trees along the west edge, a building of 20 m in the middle of the north half that is sealed), and two outflow lines on the south edge: the western half drains 80 % of the runoff through a normal-depth outlet, the eastern half 20 % over an overfall edge, with two wall nodes between them. The runoff of the result runs in a valley along x = 75 m.
    """
    import geopandas as gpd
    from shapely.geometry import box

    from axqua.core import selafin

    folder = Path(folder)
    geo = folder / "geo"
    geo.mkdir(parents=True, exist_ok=True)
    w, h = FIELD_WIDTH, FIELD_HEIGHT
    halves = [box(X0, Y0, X0 + w / 2, Y0 + h), box(X0 + w / 2, Y0, X0 + w, Y0 + h)]
    gpd.GeoDataFrame({"Zone ID": [1, 2]}, geometry=halves, crs="EPSG:25832").to_file(geo / "soil-zones.gpkg", driver="GPKG")
    (geo / "soil.csv").write_text("zone_id,texture,theta_i\n1,silt loam,0.2\n2,sandy loam,0.15\n")
    building = box(X0 + 140.0, Y0 + 160.0, X0 + 160.0, Y0 + 180.0)
    trees = box(X0, Y0, X0 + 30.0, Y0 + h)
    grass = box(X0 + 30.0, Y0 + 130.0, X0 + w, Y0 + h).difference(building)
    crop = box(X0 + 30.0, Y0, X0 + w, Y0 + 130.0)
    gpd.GeoDataFrame({"Zone ID": [40, 30, 10, 201]}, geometry=[crop, grass, trees, building], crs="EPSG:25832").to_file(geo / "land-cover.gpkg", driver="GPKG")
    gpd.GeoDataFrame(geometry=[building], crs="EPSG:25832").to_file(geo / "land-cover-sealed.gpkg", driver="GPKG")
    (geo / "land-cover-roughness.csv").write_text(
        "zone_id,roughness,roughness_min,roughness_max,calibration,class,cover,infiltration,share,source\n"
        "40,0.06,0.03,0.12,yes,cropland,cultivated,yes,0.55,ESA WorldCover\n"
        "30,0.24,0.12,0.48,yes,grassland,dense-grass,yes,0.33,ESA WorldCover\n"
        "10,0.4,0.2,0.8,yes,tree-cover,woods-light,yes,0.1,ESA WorldCover\n"
        "201,0.011,0.0055,0.022,no,building,smooth,no,0.007,OpenStreetMap\n")
    (geo / "rain.csv").write_text("time,rain\n0,30\n3600,0\n")
    case = folder / "field.axq-case"
    text = f"""
project:
  name: field
  crs_epsg: 25832
telemac:
  pysource: {geo / "soil.csv"}
geodata:
  dem_initial: geo/dem.tif
  boundary: geo/boundary.gpkg
  roughness_zones: geo/land-cover.gpkg
  roughness_table: geo/land-cover-roughness.csv
boundaries:
  liquid_boundaries: geo/lb.gpkg
friction:
  roughness_law: 4
hydrology:
  enabled: true
  rainfall: geo/rain.csv
  soil_table: geo/soil.csv
  soil_zones: geo/soil-zones.gpkg
  sealed_surfaces: geo/land-cover-sealed.gpkg
"""
    if sediment:
        text += "morphodynamics:\n  enabled: true\n"
    case.write_text(text)

    from axqua.config import load_config

    cfg = load_config(case)
    model = Path(cfg.model_dir)
    model.mkdir(parents=True, exist_ok=True)
    xs, ys = np.arange(0.0, w + FIELD_STEP / 2, FIELD_STEP), np.arange(0.0, h + FIELD_STEP / 2, FIELD_STEP)
    nx, ny = len(xs), len(ys)
    gx, gy = np.meshgrid(xs, ys)
    x, y = gx.ravel(), gy.ravel()
    ikle = []
    for j in range(ny - 1):
        for i in range(nx - 1):
            a, b, c, d = j * nx + i, j * nx + i + 1, (j + 1) * nx + i + 1, (j + 1) * nx + i
            ikle += [[a + 1, b + 1, c + 1], [a + 1, c + 1, d + 1]]
    bed = 400.0 + 0.03 * y + 0.002 * np.abs(x - 75.0)
    zone = np.where((x >= 140) & (x <= 160) & (y >= 160) & (y <= 180), 201, np.where(x <= 30, 10, np.where(y >= 130, 30, 40)))
    selafin.write_geometry(model / cfg.geometry_slf, X0 + x, Y0 + y, np.array(ikle), np.zeros(x.size, dtype=int), bed, friction_id=zone)
    node = lambda i, j: j * nx + i  # noqa: E731
    walk = [node(i, 0) for i in range(nx)] + [node(nx - 1, j) for j in range(1, ny)] + [node(i, ny - 1) for i in range(nx - 2, -1, -1)] + [node(0, j) for j in range(ny - 2, 0, -1)]
    rows = []
    for k, n in enumerate(walk, start=1):
        south = n < nx
        between = south and x[n] in (150.0, 155.0)
        rows.append(f"5 4 4  0 0 0 0  2  0 0 0  {n + 1}  {k}  # outflow" if south and not between else f"2 2 2  0 0 0 0  2  0 0 0  {n + 1}  {k}")
    (model / cfg.boundary_cli).write_text("\n".join(rows) + "\n")
    west, east = sum(1 for n in range(nx) if x[n] < 150.0), sum(1 for n in range(nx) if x[n] > 155.0)
    (model / cfg.liquid_boundaries_json).write_text(json.dumps([{"index": 1, "kind": "outflow", "n_nodes": west, "discharge": None, "condition": "normal_depth"}, {"index": 2, "kind": "outflow", "n_nodes": east, "discharge": None, "condition": "overfall"}]))
    depth = np.where(np.abs(x - 75.0) <= 10.0, 0.05, 0.002)
    selafin.write_initial_state(model / cfg.results_hydrology_slf, X0 + x, Y0 + y, np.array(ikle), np.zeros(x.size, dtype=int), depth, velocity_u=np.zeros(x.size), velocity_v=-0.2 * depth, bottom=bed)
    if volumes:
        out = Path(cfg.postprocessing_dir) / "hydrology"
        out.mkdir(parents=True, exist_ok=True)
        (out / "boundary-volumes.csv").write_text("boundary,kind,outlet,volume_m3\n1,outflow,normal_depth,-80.0\n2,outflow,overfall,-20.0\n")
    return case
