"""The land cover of a catchment as roughness zones, with the surfaces where no water infiltrates.

No single map has both what grows and what is built, so two are laid on each other:

* **ESA WorldCover** 10 m 2021 v200 (CC BY 4.0) covers the whole earth with 11 classes and an overall accuracy of 76.7 %. Its class "built-up" lumps roofs, roads and yards together, and a road narrower than its cells is not in it.
* **OpenStreetMap** (ODbL) has the buildings, the roads, the railways and the water as its contributors drew them: complete in much of Europe, patchy elsewhere. It is laid on top of WorldCover.

Each class gets the Manning n of a cover of TR-55 Table 3-1 (USDA 1986; a composite of the values compiled by Engman 1986, for sheet flow about 3 cm deep), open water that of a clean, straight natural stream (Chow 1959, Table 5-6). Which cover a class gets is aXqua's choice and the user's to confirm or change: :func:`edit` takes another cover or a number per class. The range for the calibration is a factor of :data:`N_RANGE` around the value, an assumption, because TR-55 gives no range.

A field needs no map: its roughness is that of its tillage and residue, one cover of :data:`COVERS` for the whole field (:func:`field_settings`). A representative grain size, which sets the roughness of a riverbed, says little there: on fine soil the flow is slowed by the crop ridges, the residue and the plants, as TR-55 notes for its values.

The downloads are :func:`fetch_land_cover`; everything after them works on plain data (:func:`worldcover_polygons`, :func:`osm_features`, :func:`combine`), so it is tested without a network.
"""

from __future__ import annotations

import csv
import json
import logging
import re
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

import numpy as np

log = logging.getLogger("axqua")

TR55 = "USDA SCS (1986) TR-55, Table 3-1"
CHOW = "Chow (1959), Table 5-6"
WORLDCOVER = "ESA WorldCover"
OSM = "OpenStreetMap"
#: Overpass servers, asked in this order until one answers (the first is often at capacity).
OVERPASS = ("https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter")
OVERPASS_TIMEOUT = 200
#: Factors around the n of a class that bound its range for the calibration (an assumption: TR-55 gives no range).
N_RANGE = (0.5, 2.0)
#: A class covering at least this share of the catchment is calibrated by default; the user changes it in the table.
CALIBRATED_SHARE = 0.10
TABLE = "land-cover-roughness.csv"
ZONES = "land-cover.gpkg"
SEALED = "land-cover-sealed.gpkg"


@dataclass(frozen=True)
class Cover:
    """A surface of a table of roughness values: Manning n and where it comes from."""

    key: str
    name: str
    n: float
    source: str


#: The covers a class can take: the rows of TR-55 Table 3-1, and open water.
COVERS = {c.key: c for c in (
    Cover("smooth", "Smooth surfaces (concrete, asphalt, gravel or bare soil)", 0.011, TR55),
    Cover("fallow", "Fallow (no residue)", 0.05, TR55),
    Cover("cultivated", "Cultivated soil, residue cover up to 20 %", 0.06, TR55),
    Cover("cultivated-residue", "Cultivated soil, residue cover above 20 %", 0.17, TR55),
    Cover("short-grass", "Short grass prairie", 0.15, TR55),
    Cover("dense-grass", "Dense grasses", 0.24, TR55),
    Cover("bermudagrass", "Bermudagrass", 0.41, TR55),
    Cover("range", "Range (natural)", 0.13, TR55),
    Cover("woods-light", "Woods, light underbrush", 0.40, TR55),
    Cover("woods-dense", "Woods, dense underbrush", 0.80, TR55),
    Cover("water", "Open water (natural stream, clean and straight)", 0.030, CHOW),
)}


@dataclass(frozen=True)
class LandClass:
    """A class of the land cover map: its zone number, its cover by default and whether water infiltrates there."""

    key: str
    zone: int
    name: str
    cover: str
    infiltration: bool
    source: str


#: The classes, in the order they are laid on each other: the first takes the ground where two overlap. WorldCover's own codes are the zone numbers of its classes.
CLASSES = {c.key: c for c in (
    LandClass("osm-water", 205, "Water", "water", False, OSM),
    LandClass("building", 201, "Buildings", "smooth", False, OSM),
    LandClass("road", 202, "Paved roads", "smooth", False, OSM),
    LandClass("railway", 204, "Railways", "smooth", True, OSM),
    LandClass("track", 203, "Unpaved roads and tracks", "smooth", True, OSM),
    LandClass("tree-cover", 10, "Tree cover", "woods-light", True, WORLDCOVER),
    LandClass("shrubland", 20, "Shrubland", "range", True, WORLDCOVER),
    LandClass("grassland", 30, "Grassland", "dense-grass", True, WORLDCOVER),
    LandClass("cropland", 40, "Cropland", "cultivated", True, WORLDCOVER),
    LandClass("built-up", 50, "Built-up, not in OpenStreetMap", "smooth", False, WORLDCOVER),
    LandClass("bare", 60, "Bare or sparse vegetation", "smooth", True, WORLDCOVER),
    LandClass("snow-ice", 70, "Snow and ice", "smooth", True, WORLDCOVER),
    LandClass("water", 80, "Permanent water bodies", "water", False, WORLDCOVER),
    LandClass("wetland", 90, "Herbaceous wetland", "dense-grass", True, WORLDCOVER),
    LandClass("mangroves", 95, "Mangroves", "woods-dense", True, WORLDCOVER),
    LandClass("moss-lichen", 100, "Moss and lichen", "range", True, WORLDCOVER),
)}
WORLDCOVER_CODES = {c.zone: c.key for c in CLASSES.values() if c.source == WORLDCOVER}

#: Width [m] of a road or railway of OpenStreetMap where its way has no ``width`` (an assumption: the carriageway or the track bed of the class).
ROAD_WIDTHS = {
    "motorway": 25.0, "trunk": 20.0, "primary": 10.0, "secondary": 8.0, "tertiary": 7.0,
    "unclassified": 5.0, "residential": 6.0, "living_street": 5.0, "service": 4.0,
    "motorway_link": 6.0, "trunk_link": 6.0, "primary_link": 6.0, "secondary_link": 6.0,
    "tertiary_link": 6.0, "track": 3.0,
}
RAIL_WIDTHS = {"rail": 5.0, "light_rail": 4.0, "narrow_gauge": 4.0}
#: OpenStreetMap surfaces that are paved; a road without ``surface`` is paved except a track.
PAVED = {"asphalt", "concrete", "concrete:plates", "concrete:lanes", "paved", "paving_stones",
         "sett", "cobblestone", "unhewn_cobblestone", "metal", "chipseal"}
WATER_LANDUSE = {"reservoir", "basin"}


#: Why the values do not fit a river: they are for sheet flow.
SHEET_FLOW_NOTE = ("the n of the land cover are those of sheet flow about 3 cm deep (TR-55); a floodplain "
                   "under deeper water is smoother, so check them for a river case")


class LandCoverError(ValueError):
    """A land cover that cannot be made or changed."""


# --------------------------------------------------------------------------- #
# the two maps
# --------------------------------------------------------------------------- #

def worldcover_polygons(data: np.ndarray, transform, crs, epsg: int):
    """The classes of a window of WorldCover as polygons, one row per class, in the CRS of the case."""
    import geopandas as gpd
    from rasterio.features import shapes
    from shapely.geometry import shape
    from shapely.ops import unary_union

    data = np.asarray(data)
    rows = []
    for code in sorted(WORLDCOVER_CODES):
        mask = data == code
        if not mask.any():
            continue
        parts = [shape(geom) for geom, _ in shapes(mask.astype("uint8"), mask=mask, transform=transform)]
        rows.append({"class": WORLDCOVER_CODES[code], "geometry": unary_union(parts)})
    frame = gpd.GeoDataFrame(rows, columns=["class", "geometry"], geometry="geometry", crs=crs)
    return frame.to_crs(epsg=epsg) if crs is not None else frame.set_crs(epsg=epsg)


def overpass_query(bounds) -> str:
    """The Overpass query for the buildings, roads, railways and water in a box (lon/lat)."""
    west, south, east, north = bounds
    box = f"({south:.6f},{west:.6f},{north:.6f},{east:.6f})"
    roads = "|".join(sorted(ROAD_WIDTHS))
    rails = "|".join(sorted(RAIL_WIDTHS))
    return (f"[out:json][timeout:180];("
            f'way["building"]{box};relation["building"]{box};'
            f'way["highway"~"^({roads})$"]{box};'
            f'way["railway"~"^({rails})$"]{box};'
            f'way["natural"="water"]{box};relation["natural"="water"]{box};'
            f'way["waterway"="riverbank"]{box};relation["waterway"="riverbank"]{box};'
            f'way["landuse"~"^({"|".join(sorted(WATER_LANDUSE))})$"]{box};'
            f");out geom;")


def _width(tags: dict, default: float) -> float:
    match = re.match(r"\s*([0-9]+(?:[.,][0-9]+)?)\s*(m)?\s*$", str(tags.get("width", "")))
    if match:
        value = float(match.group(1).replace(",", "."))
        if 0.5 <= value <= 100.0:
            return value
    return default


def _paved(tags: dict) -> bool:
    surface = str(tags.get("surface", "")).lower()
    if surface:
        return surface in PAVED
    if tags.get("highway") == "track":
        return tags.get("tracktype") == "grade1"
    return True


def _line(geometry) -> list[tuple[float, float]]:
    return [(float(p["lon"]), float(p["lat"])) for p in geometry or [] if p]


def _area(element: dict):
    """The polygon of a closed way or of a multipolygon relation, in lon/lat, or None."""
    from shapely.geometry import LineString, Polygon
    from shapely.ops import polygonize, unary_union

    if element.get("type") == "way":
        points = _line(element.get("geometry"))
        if len(points) >= 4 and points[0] == points[-1]:
            polygon = Polygon(points)
            return polygon if polygon.is_valid else polygon.buffer(0)
        return None
    outer, inner = [], []
    for member in element.get("members", []):
        points = _line(member.get("geometry"))
        if member.get("type") == "way" and len(points) >= 2:
            (inner if member.get("role") == "inner" else outer).append(LineString(points))
    if not outer:
        return None
    shell = unary_union(list(polygonize(unary_union(outer))))
    if inner:
        shell = shell.difference(unary_union(list(polygonize(unary_union(inner)))))
    return None if shell.is_empty else shell


def classify(tags: dict) -> str | None:
    """The class of an element of OpenStreetMap by its tags, or None."""
    if tags.get("building") and tags.get("building") != "no":
        return "building"
    if (tags.get("natural") == "water" or tags.get("waterway") == "riverbank"
            or tags.get("landuse") in WATER_LANDUSE):
        return "osm-water"
    if tags.get("highway") in ROAD_WIDTHS:
        return "road" if _paved(tags) else "track"
    if tags.get("railway") in RAIL_WIDTHS:
        return "railway"
    return None


def osm_features(elements: list[dict], epsg: int):
    """The buildings, roads, railways and water of an Overpass answer (``out geom``) as polygons in the CRS of the case, one row per class.

    Roads and railways are lines, widened by their ``width`` or else by :data:`ROAD_WIDTHS` and :data:`RAIL_WIDTHS`.
    """
    import geopandas as gpd
    from shapely.geometry import LineString
    from shapely.ops import unary_union

    areas, lines = [], []
    for element in elements:
        tags = element.get("tags") or {}
        kind = classify(tags)
        if kind is None:
            continue
        if kind in ("building", "osm-water"):
            polygon = _area(element)
            if polygon is not None:
                areas.append({"class": kind, "geometry": polygon})
            continue
        points = _line(element.get("geometry"))
        if len(points) < 2:
            continue
        widths = RAIL_WIDTHS if kind == "railway" else ROAD_WIDTHS
        key = tags.get("railway") if kind == "railway" else tags.get("highway")
        lines.append({"class": kind, "width": _width(tags, widths[key]), "geometry": LineString(points)})
    crs = f"EPSG:{epsg}"
    parts = []
    if areas:
        parts.append(gpd.GeoDataFrame(areas, geometry="geometry", crs="EPSG:4326").to_crs(crs))
    if lines:
        frame = gpd.GeoDataFrame(lines, geometry="geometry", crs="EPSG:4326").to_crs(crs)
        frame["geometry"] = [geom.buffer(width / 2.0, cap_style="flat") for geom, width in zip(frame.geometry, frame["width"])]
        parts.append(frame[["class", "geometry"]])
    rows = []
    for part in parts:
        for kind, group in part.groupby("class"):
            rows.append({"class": kind, "geometry": unary_union(list(group.geometry))})
    merged: dict = {}
    for row in rows:
        merged[row["class"]] = unary_union([merged[row["class"]], row["geometry"]]) if row["class"] in merged else row["geometry"]
    return gpd.GeoDataFrame([{"class": k, "geometry": g} for k, g in merged.items()],
                            columns=["class", "geometry"], geometry="geometry", crs=crs)


def combine(layers, roi):
    """One polygon per class inside *roi*, the classes laid on each other in the order of :data:`CLASSES`: the first takes the ground where two overlap."""
    import geopandas as gpd
    from shapely.geometry import GeometryCollection
    from shapely.ops import unary_union

    crs = next((layer.crs for layer in layers if layer is not None and layer.crs is not None), None)
    by_class: dict = {}
    for layer in layers:
        if layer is None or layer.empty:
            continue
        for kind, geom in zip(layer["class"], layer.geometry):
            if kind in CLASSES and geom is not None and not geom.is_empty:
                by_class.setdefault(kind, []).append(geom)
    taken = GeometryCollection()
    rows = []
    for kind, land in CLASSES.items():
        if kind not in by_class:
            continue
        geom = unary_union(by_class[kind]).intersection(roi)
        if not taken.is_empty:
            geom = geom.difference(taken)
        geom = geom.buffer(0)
        if geom.is_empty or geom.area <= 0.0:
            continue
        taken = unary_union([taken, geom])
        rows.append({"Zone ID": land.zone, "class": kind, "name": land.name, "source": land.source,
                     "area_m2": float(geom.area), "geometry": geom})
    return gpd.GeoDataFrame(rows, columns=["Zone ID", "class", "name", "source", "area_m2", "geometry"],
                            geometry="geometry", crs=crs)


# --------------------------------------------------------------------------- #
# the table of roughness values
# --------------------------------------------------------------------------- #

def table_rows(zones, roi_area: float) -> list[dict]:
    """The rows of the roughness table: each class with the n of its cover by default."""
    rows = []
    for kind, area in zip(zones["class"], zones["area_m2"]):
        land = CLASSES[kind]
        cover = COVERS[land.cover]
        share = float(area) / roi_area if roi_area else 0.0
        rows.append(_row(land, cover.key, cover.n, share,
                         calibration=land.infiltration and share >= CALIBRATED_SHARE,
                         infiltration=land.infiltration))
    return rows


def _row(land: LandClass, cover: str, n: float, share: float, *, calibration: bool, infiltration: bool) -> dict:
    low, high = N_RANGE
    source = COVERS[cover].source if cover in COVERS else "the user"
    return {"zone_id": land.zone, "roughness": _round(n), "roughness_min": _round(low * n),
            "roughness_max": _round(high * n), "calibration": "yes" if calibration else "no",
            "class": land.key, "cover": cover, "infiltration": "yes" if infiltration else "no",
            "share": round(share, 4), "source": source}


def _round(value: float) -> float:
    return float(f"{value:.3g}")


COLUMNS = ("zone_id", "roughness", "roughness_min", "roughness_max", "calibration", "class",
           "cover", "infiltration", "share", "source")


def write_table(path: Path, rows: list[dict]) -> Path:
    path = Path(path)
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows({k: row.get(k, "") for k in COLUMNS} for row in rows)
    return path


def read_table(path: Path) -> list[dict]:
    """The rows of a land cover table; refuses a roughness table that is none."""
    with Path(path).open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    if not rows or "class" not in rows[0] or "cover" not in rows[0]:
        raise LandCoverError(f"{path} is no land cover table (it has no columns class and cover)")
    return rows


def _yes(value) -> bool:
    return str(value).strip().lower() in ("yes", "true", "1", "y")


def edit(path: Path, changes: dict) -> list[dict]:
    """Give classes another cover or another n.

    *changes* maps a class (its key or zone number) to the key of a cover of :data:`COVERS`, to a number (Manning n), or to a dict with any of ``cover``, ``n``, ``calibration`` and ``infiltration``. The range for the calibration follows the new n.
    """
    rows = read_table(path)
    by_key = {row["class"]: row for row in rows}
    by_zone = {str(row["zone_id"]): row for row in rows}
    for name, change in changes.items():
        row = by_key.get(str(name)) or by_zone.get(str(name))
        if row is None:
            raise LandCoverError(f"the land cover has no class {name!r}; it has {', '.join(by_key)}")
        if not isinstance(change, dict):
            change = {"n": change} if isinstance(change, (int, float)) and not isinstance(change, bool) else {"cover": change}
        cover, n = row["cover"], float(row["roughness"])
        if "cover" in change:
            if change["cover"] not in COVERS:
                raise LandCoverError(f"no cover {change['cover']!r}; the covers are {', '.join(COVERS)}")
            cover, n = change["cover"], COVERS[change["cover"]].n
        if "n" in change:
            n = float(change["n"])
            if not 0.005 <= n <= 2.0:
                raise LandCoverError(f"Manning n {n} of {row['class']} is not between 0.005 and 2")
            if cover in COVERS and abs(n - COVERS[cover].n) > 1e-9:
                cover = "user"
        land = CLASSES[row["class"]]
        calibration = _yes(change["calibration"]) if "calibration" in change else _yes(row["calibration"])
        infiltration = _yes(change["infiltration"]) if "infiltration" in change else _yes(row["infiltration"])
        row.update(_row(land, cover, n, float(row.get("share") or 0.0), calibration=calibration, infiltration=infiltration))
    write_table(path, rows)
    return rows


def write_sealed(zones_path: Path, rows: list[dict], out: Path) -> Path:
    """The classes where no water infiltrates as one layer of polygons, for ``hydrology.sealed_surfaces``."""
    import geopandas as gpd

    zones = gpd.read_file(zones_path)
    closed = {int(row["zone_id"]) for row in rows if not _yes(row["infiltration"])}
    layer = zones[zones["Zone ID"].astype(int).isin(closed)][["Zone ID", "class", "geometry"]]
    layer.to_file(out)
    return Path(out)


def field_settings(cover: str) -> dict:
    """The case settings of one roughness for a whole field: its cover of :data:`COVERS` as Manning n."""
    if cover not in COVERS:
        raise LandCoverError(f"no cover {cover!r}; the covers are {', '.join(COVERS)}")
    return {"friction.default_law": 4, "friction.default_coefficient": COVERS[cover].n}


# --------------------------------------------------------------------------- #
# downloads
# --------------------------------------------------------------------------- #

def _worldcover(cfg):
    import rasterio
    from rasterio.windows import from_bounds

    from axqua.hydrology.fetch import WORLDCOVER as URL, catchment_bounds_lonlat, worldcover_tiles

    bounds = catchment_bounds_lonlat(cfg)
    pad = 0.001                                   # about 100 m, so the outline lies inside the cells read
    box = (bounds[0] - pad, bounds[1] - pad, bounds[2] + pad, bounds[3] + pad)
    layers = []
    for tile in worldcover_tiles(box):
        try:
            with rasterio.open("/vsicurl/" + URL.format(tile=tile)) as src:
                window = from_bounds(*box, transform=src.transform).round_offsets().round_lengths()
                data = src.read(1, window=window, boundless=True, fill_value=0)
                layers.append(worldcover_polygons(data, src.window_transform(window), src.crs, cfg.crs_epsg))
        except rasterio.errors.RasterioIOError as exc:
            log.warning("WorldCover tile %s unavailable: %s", tile, exc)
    return layers


def _post(url: str, data: bytes) -> bytes:
    import urllib.request

    from axqua.hydrology.fetch import USER_AGENT

    request = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=OVERPASS_TIMEOUT) as response:   # noqa: S310
        return response.read()


def _openstreetmap(cfg):
    from axqua.hydrology.fetch import catchment_bounds_lonlat

    data = urllib.parse.urlencode({"data": overpass_query(catchment_bounds_lonlat(cfg))}).encode()
    failures = []
    for server in OVERPASS:
        try:
            answer = json.loads(_post(server, data).decode("utf-8"))
            # a query that ran out of time or memory comes with HTTP 200 and the elements found until then
            if "error" in str(answer.get("remark") or "").lower():
                raise ValueError(answer["remark"])
        except (OSError, ValueError) as exc:
            failures.append(f"{urllib.parse.urlparse(server).netloc}: {exc}")
            continue
        return osm_features(answer.get("elements", []), cfg.crs_epsg)
    raise OSError("; ".join(failures))


#: The share of the catchment without WorldCover from which the download says so.
LEAST_UNCOVERED = 0.005


def uncovered_share(layers, roi) -> float:
    """The share of *roi* that no polygon of *layers* covers: a tile that could not be read, or ground without a class."""
    from shapely.ops import unary_union

    ground = unary_union([geom for layer in layers for geom in layer.geometry if geom is not None])
    return float(roi.difference(ground).area / roi.area) if roi.area else 0.0


def fetch_land_cover(cfg, out_dir, *, osm: bool = True) -> dict:
    """Download the land cover of the catchment and write the roughness zones, their table and the surfaces without infiltration.

    Returns the files, the share of each class and the case settings that point at the files (the roughness zones in Manning's law).
    """
    from axqua.hydrology.fetch import _provenance
    from axqua.solvers.telemac.mesh import roi_polygon

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    roi = roi_polygon(cfg)
    layers = _worldcover(cfg)
    if not layers:
        raise LandCoverError("no tile of ESA WorldCover could be read for the catchment; check the network")
    notes, buildings = [], False
    missing = uncovered_share(layers, roi)
    if missing > LEAST_UNCOVERED:
        notes.append(f"ESA WorldCover could not be read for {100 * missing:.0f} % of the catchment, which takes the class of the nearest zone there: download the land cover again, or draw the missing zones")
    if osm:
        try:
            layers.insert(0, _openstreetmap(cfg))
            buildings = True
        except (OSError, ValueError) as exc:
            notes.append(f"OpenStreetMap could not be read ({exc}): buildings and roads are WorldCover's built-up only")
    zones = combine(layers, roi)
    zones_path = out / ZONES
    zones.to_file(zones_path)
    rows = table_rows(zones, roi.area)
    table_path = write_table(out / TABLE, rows)
    sealed_path = write_sealed(zones_path, rows, out / SEALED)
    sources = [{"source": "ESA WorldCover 10 m 2021 v200", "url": "https://esa-worldcover.org",
                "license": "CC BY 4.0",
                "attribution": "ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover consortium."}]
    if buildings:
        sources.append({"source": "OpenStreetMap", "url": "https://www.openstreetmap.org/copyright",
                        "license": "ODbL 1.0", "attribution": "© OpenStreetMap contributors"})
    _provenance(zones_path, sources=sources, roughness=f"Manning n after {TR55} and {CHOW}",
                caution=("A class is a guess of the map, and the cover a class takes is aXqua's choice: "
                         "check both before a simulation."))
    shares = {row["class"]: row["share"] for row in rows}
    return {"zones": str(zones_path), "table": str(table_path), "sealed": str(sealed_path),
            "shares": shares, "notes": notes, "rows": rows}


def settings(zones: Path, table: Path, sealed: Path, rel) -> dict:
    """The case settings of a land cover: zones and table in Manning's law, and the surfaces without infiltration."""
    return {"geodata.roughness_zones": rel(zones), "geodata.roughness_table": rel(table),
            "mesh.roughness_zone_field": "Zone ID", "friction.roughness_law": 4,
            "hydrology.sealed_surfaces": rel(sealed)}
