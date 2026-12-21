"""One reader for a case's geodata layers.

Before this module, every part of axqua that needed a layer opened it itself:
fourteen modules each doing their own ``gpd.read_file`` plus a CRS reprojection, with
no caching. ``_read_mesh_zones`` alone was called from five places in a single build,
re-reading the same GeoPackage every time, and two modules reached into another
module's private ``_channel_union`` because there was nowhere shared to put it. This
is that shared place.

What is cached, and what deliberately is not
--------------------------------------------
Only the **raw layer** is cached - the expensive part, the disk read and the
reprojection. Everything derived from it is recomputed per call, because derived
values depend on configuration that legitimately changes during a session: the
mesh-convergence study rebuilds the same case at a ladder of ``mesh.size_scale``
values, and caching the *scaled* zone edge lengths would hand every level after the
first the sizes of the level before it. That is a silent wrong-answer bug rather than
a crash, so the split is enforced by construction: :meth:`Dataset.mesh_zones` derives
its columns fresh each time from a cached frame.

Layer sources
-------------
A layer may be given as a path (the normal case) or handed over **already loaded**
via :meth:`Dataset.set_layer`. The second form exists because a QGIS plugin has the
layers open in the project already, and forcing it to write temporary GeoPackages so
axqua can read them back would be absurd.
"""

from __future__ import annotations

import logging
import math
import numbers
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

log = logging.getLogger("axqua")

# overlap priority: a point inside several zones takes the finest intent
ZONE_PRIORITY = {"refinement": 0, "channel": 1, "floodplain": 2, "other": 3}


# --------------------------------------------------------------------------- #
# small parsing helpers, shared by every layer reader
# --------------------------------------------------------------------------- #


def match_field(gdf, name: str) -> str | None:
    """Case-insensitive column lookup (so 'Zone Name'/'zone name' both match)."""
    return next((c for c in gdf.columns if str(c).lower() == name.lower()), None)


def parse_decimal(value) -> float | None:
    """Parse a numeric attribute robustly.

    A GeoPackage ``double`` field already comes back as a float, but a field authored
    in a German-locale GIS may arrive as the *string* ``"0,5"``. Accept both:
    floats/ints pass through; strings have their decimal comma normalized to a point
    before parsing. Returns ``None`` for blanks / NaN / unparseable values so the
    caller can fall back to a configured default.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, numbers.Real):
        number = float(value)
    else:
        text = str(value).strip().replace(",", ".")
        try:
            number = float(text) if text else None
        except ValueError:
            return None
    # NaN in any form (a float, a numpy float32, the text 'nan') is no value, nor is infinity
    return number if number is not None and math.isfinite(number) else None


def classify_zone(name: str) -> str:
    """Map a 'Zone Name' to a zone type by substring (case-insensitive)."""
    lowered = str(name).lower()
    if "channel" in lowered:
        return "channel"
    if "refinement" in lowered:        # local refinement zones (isotropic, fine)
        return "refinement"
    if "floodplain" in lowered:
        return "floodplain"
    return "other"


def fill_holes(geom):
    """Return *geom* with all interior rings removed (only the exterior kept).

    A mesh-zone author commonly carves holes into the channel polygon so a finer
    ``refinement`` zone can be nested inside (e.g. around a structure). Such a hole is
    enclosed by channel on every side, so it *is* channel - just meshed finer.
    Dropping the holes keeps those nested pockets part of the channel footprint so
    they are pre-wetted with the rest of the channel.
    """
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    if geom.geom_type == "Polygon":
        return Polygon(geom.exterior)
    if geom.geom_type == "MultiPolygon":
        return unary_union([Polygon(p.exterior) for p in geom.geoms])
    return geom


# --------------------------------------------------------------------------- #
# the dataset
# --------------------------------------------------------------------------- #


class Dataset:
    """A case's geodata layers, read once and reprojected to the project CRS."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.crs_epsg = int(cfg.crs_epsg)
        self._layers: dict[str, Any] = {}      # role -> GeoDataFrame
        self._derived: dict[str, Any] = {}     # cheap-but-not-free geometry results

    # ------------------------------------------------------------- layer I/O
    def set_layer(self, role: str, frame) -> None:
        """Supply a layer directly instead of reading it from disk.

        The seam a QGIS plugin needs: it already has the layers open, and should not
        have to round-trip them through temporary files. Also useful in tests.
        """
        self._layers[role] = self._to_crs(frame)
        self._derived.clear()

    def _to_crs(self, gdf):
        if gdf.crs is not None and gdf.crs.to_epsg() != self.crs_epsg:
            return gdf.to_crs(epsg=self.crs_epsg)
        return gdf

    def layer(self, role: str, path=None):
        """The raw layer for *role*, read at most once per :class:`Dataset`.

        Only this - the disk read and the reprojection - is cached. Anything derived
        from a layer is recomputed by its caller, because it may depend on config
        that changes between calls (see the module docstring).
        """
        if role in self._layers:
            return self._layers[role]
        if path is None:
            raise ValueError(f"no source configured for the {role!r} layer")
        import geopandas as gpd

        log.debug("reading %s layer: %s", role, path)
        self._layers[role] = self._to_crs(gpd.read_file(Path(path)))
        return self._layers[role]

    def has(self, role: str, path=None) -> bool:
        return role in self._layers or path is not None

    # ------------------------------------------------------------------- ROI
    def roi_polygon(self):
        """The region of interest as a shapely Polygon (polygonising lines if needed)."""
        if "roi" not in self._derived:
            from shapely.ops import polygonize, unary_union

            gdf = self.layer("roi", self.cfg.geodata.boundary)
            geoms = list(gdf.geometry.values)
            if set(gdf.geom_type) & {"LineString", "MultiLineString"}:
                polys = list(polygonize(unary_union(geoms)))
                if not polys:
                    raise ValueError("boundary lines do not close into a polygon")
                self._derived["roi"] = max(polys, key=lambda p: p.area)
            else:
                self._derived["roi"] = max(geoms, key=lambda p: p.area)
        return self._derived["roi"]

    # ----------------------------------------------------------- mesh zones
    def mesh_zones(self):
        """Mesh-zone polygons with the derived columns the meshers need.

        Adds, per polygon:

        * ``_zone_type`` - ``channel`` / ``floodplain`` / ``refinement`` / ``other``,
          from the ``Zone Name`` field (:func:`classify_zone`);
        * ``_edge_length`` - target max edge length [m] from the
          ``Max Edge Length (m)`` field (``mesh.zone_size_field``), falling back to
          the configured per-type default, then multiplied by ``mesh.size_scale``;
        * ``_prio`` - overlap priority, finest intent winning.

        **Recomputed on every call, never cached**: ``mesh.size_scale`` is varied by
        the convergence study between builds of the same case, and a cached
        ``_edge_length`` would give every level the previous level's sizes.
        """
        cfg = self.cfg
        gdf = self.layer("mesh_zones", cfg.geodata.mesh_zones)
        name_field = match_field(gdf, cfg.mesh.zone_name_field)
        if name_field is None:
            raise ValueError(
                f"mesh_zones {Path(cfg.geodata.mesh_zones).name!r} has no "
                f"'{cfg.mesh.zone_name_field}' column (has {list(gdf.columns)})"
            )
        size_field = match_field(gdf, cfg.mesh.zone_size_field)
        defaults = {"channel": cfg.mesh.channel_size,
                    "floodplain": cfg.mesh.floodplain_size,
                    "refinement": cfg.mesh.refinement_size,
                    "other": cfg.mesh.floodplain_size}

        ztypes = [classify_zone(v) for v in gdf[name_field]]
        scale = float(cfg.mesh.size_scale or 1.0)
        edge = []
        raws = gdf[size_field] if size_field else [None] * len(gdf)
        for ztype, raw in zip(ztypes, raws):
            value = parse_decimal(raw)
            edge.append((value if (value is not None and value > 0.0)
                         else defaults[ztype]) * scale)
        return gdf.assign(_zone_type=ztypes, _edge_length=edge,
                          _prio=[ZONE_PRIORITY[zt] for zt in ztypes])

    def channel_union(self):
        """Channel footprint: union of the ``*channel*`` mesh zones, holes filled.

        Cacheable despite deriving from :meth:`mesh_zones`, because it uses only
        ``_zone_type`` and the geometry - neither of which ``mesh.size_scale``
        touches.
        """
        if "channel_union" not in self._derived:
            from shapely.ops import unary_union

            zones = self.mesh_zones()
            channel = zones[zones["_zone_type"] == "channel"]
            if channel.empty:
                raise ValueError(
                    "no mesh zone named '*channel*' in "
                    f"{Path(self.cfg.geodata.mesh_zones).name!r}; "
                    f"found {sorted(zones['_zone_type'].unique())}"
                )
            self._derived["channel_union"] = fill_holes(
                unary_union(channel.geometry.values))
        return self._derived["channel_union"]

    # ------------------------------------------------------------ centerline
    def _centerlines(self):
        """The disjoint lines of the centerline layer, each merged."""
        from shapely.ops import linemerge, unary_union

        gdf = self.layer("centerline", self.cfg.geodata.channel_centerline)
        merged = unary_union(gdf.geometry.values)
        line = linemerge(merged) if merged.geom_type == "MultiLineString" else merged
        return list(getattr(line, "geoms", [line]))

    def centerline(self):
        """The channel centerline as a single merged LineString (longest part)."""
        if "centerline" not in self._derived:
            self._derived["centerline"] = max(self._centerlines(), key=lambda g: g.length)
        return self._derived["centerline"]

    def centerline_at(self, place):
        """The centerline of the branch at the geometry *place*, where the layer has several."""
        return min(self._centerlines(), key=lambda g: g.distance(place))

    def centerline_tangents(self, spacing: float):
        """Sample the centerline -> ``(points, unit tangents, KD-tree)``.

        Cached per *spacing*: the anisotropic mesher and the pre-wetting ask for
        different samplings of the same line, and each is a few thousand
        ``interpolate`` calls.
        """
        key = f"tangents:{float(spacing):.6g}"
        if key not in self._derived:
            from scipy.spatial import cKDTree

            line = self.centerline()
            count = max(2, int(line.length / spacing))
            distances = np.linspace(0.0, line.length, count)
            pts = np.array([[line.interpolate(d).x, line.interpolate(d).y]
                            for d in distances])
            tangents = np.gradient(pts, axis=0)
            tangents /= np.linalg.norm(tangents, axis=1, keepdims=True).clip(1e-9)
            self._derived[key] = (pts, tangents, cKDTree(pts))
        return self._derived[key]

    # ------------------------------------------------------------- roughness
    def roughness_zones(self):
        return self.layer("roughness_zones", self.cfg.geodata.roughness_zones)

    def roughness_table(self) -> dict[int, float]:
        """``{zone_id: roughness}`` from the zone-roughness CSV.

        The first column is the integer zone id, the second the roughness value (e.g.
        a Nikuradse k_s) that HydroBayesCal later adjusts. A header row is detected
        and skipped; further columns are ignored.
        """
        if "roughness_table" not in self._derived:
            self._derived["roughness_table"] = read_roughness_table(
                self.cfg.geodata.roughness_table)
        return self._derived["roughness_table"]

    # -------------------------------------------------------- other layers
    def lines(self, role: str, path):
        """Coordinate lists of every line in a layer (breaklines, and similar)."""
        gdf = self.layer(role, path)
        coords = []
        for geom in gdf.geometry.values:
            if geom.geom_type == "LineString":
                coords.append(list(geom.coords))
            elif geom.geom_type == "MultiLineString":
                coords.extend(list(part.coords) for part in geom.geoms)
        return coords

    def region_seeds(self):
        """``(xy, matid)`` of the region seed points, or ``(None, None)``."""
        if self.cfg.geodata.region_points is None:
            return None, None
        gdf = self.layer("region_points", self.cfg.geodata.region_points)
        matid_col = next(
            (c for c in gdf.columns if c.upper() in ("MATID", "FRIC_ID", "MAT_ID")),
            None)
        xy = np.array([[g.x, g.y] for g in gdf.geometry.values])
        matids = (gdf[matid_col].astype(int).to_numpy() if matid_col
                  else np.ones(len(gdf), dtype=int))
        return xy, matids

    def liquid_boundaries(self):
        """The inflow/outflow (and internal) boundary-line layer, with its discharge column as numbers (:func:`axqua.core.boundaries.numeric_flow_column`); ``layer("liquid_boundaries")`` is the layer as read.

        One of the most re-read layers in the codebase: the steering writer, the boundary classifier, the water-table fit and both meshers all want it, and each used to open it again. The converted copy depends on the layer alone and is kept with the other derived results, which :meth:`set_layer` clears.
        """
        from axqua.core.boundaries import numeric_flow_column

        if "liquid_boundaries" not in self._derived:
            self._derived["liquid_boundaries"] = numeric_flow_column(
                self.layer("liquid_boundaries", self.cfg.boundaries.liquid_boundaries))
        return self._derived["liquid_boundaries"]

    def structures(self):
        """The raw dam / weir / wall / building / bridge layer.

        A GeoPackage layer holds polygons or lines. Where the file has both layers of
        :func:`axqua.core.structures.write_layers`, they count as one.
        """
        path = self.cfg.geodata.structures
        if "structures" not in self._layers and path is not None:
            from axqua.core.structures import read_layers

            both = read_layers(path)
            if both is not None:
                self._layers["structures"] = self._to_crs(both)
        return self.layer("structures", path)

    def centerline_frame(self):
        """The raw centerline layer (callers that want the geometries, not tangents)."""
        return self.layer("centerline", self.cfg.geodata.channel_centerline)


def polygon_of_points(polygons, xs, ys):
    """Row of the polygon each point lies in (the first of several), else of the nearest one.

    Zones from a classified image have outlines of tens of thousands of vertices. A spatial
    join tests every point against the whole outline (236 s for 26,600 nodes of the Isar
    example), a prepared polygon finds the few edges beside the point.
    """
    import numpy as np
    import shapely

    xs, ys = np.asarray(xs, dtype=float), np.asarray(ys, dtype=float)
    shapes = np.asarray(polygons, dtype=object)
    usable = np.flatnonzero([g is not None and not g.is_empty for g in shapes])
    if not len(usable) and len(xs):
        raise ValueError("the layer has no polygon")
    rows = np.full(len(xs), -1, dtype=int)
    left = np.arange(len(xs))
    for row in usable:
        if not len(left):
            break
        shapely.prepare(shapes[row])
        inside = shapely.intersects_xy(shapes[row], xs[left], ys[left])
        rows[left[inside]] = row
        left = left[~inside]
    if len(left):
        found = shapely.STRtree(shapes[usable]).query_nearest(
            shapely.points(xs[left], ys[left]), all_matches=False)
        rows[left[found[0]]] = usable[found[1]]
    return rows


@dataclass(frozen=True)
class ZoneRoughness:
    """One row of the zone-roughness CSV.

    ``ks`` is the *nominal* roughness that seeds the friction ``.tbl`` and the
    geometry's ``BOTTOM FRICTION``; for a calibrated zone the calibrator
    overwrites it on every run, so it only has to be a sane starting point.
    ``ks_min`` / ``ks_max`` are the calibration prior bounds and ``calibrate``
    says whether the zone is a calibration parameter at all (``None`` = the table
    does not say, so the decision falls back to the config's parameter list).
    """
    zone_id: int
    ks: float
    ks_min: float | None = None
    ks_max: float | None = None
    calibrate: bool | None = None


_TRUEY = {"true", "t", "yes", "y", "1"}
_FALSEY = {"false", "f", "no", "n", "0"}


def _as_bool(value) -> bool | None:
    """Parse a spreadsheet-ish boolean; ``None`` when blank or unrecognized."""
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    text = str(value).strip().lower()
    if text in _TRUEY:
        return True
    if text in _FALSEY:
        return False
    return None


def read_roughness_zones(path) -> dict[int, ZoneRoughness]:
    """Standalone reader for the zone-roughness CSV (no Dataset required).

    Two schemas are accepted, distinguished by the header:

    * **bounds** - ``zone_id, ks_min, ks_max[, calibration]``: the nominal ks is
      the midpoint of the prior, matching how a uniform prior's central value is
      chosen elsewhere. A zone whose bounds are equal is a fixed roughness.
    * **legacy** - ``zone_id, ks``: one value per zone, no bounds, no flag.

    The value is in the law ``friction.roughness_law``: a land cover table (:mod:`axqua.hydrology.landcover`) has Manning n in ``roughness`` and its bounds in ``roughness_min`` and ``roughness_max``.

    Header names are matched case-insensitively after stripping whitespace (the
    hand-edited CSVs have ``, ks_max`` with a leading space), and a headerless
    file falls back to positional columns.
    """
    import pandas as pd

    df = pd.read_csv(Path(path), skipinitialspace=True)
    df.columns = [str(c).strip().lower() for c in df.columns]

    def col(*names):
        return next((c for c in df.columns if c in names), None)

    id_col = col("zone_id", "zoneid", "id") or df.columns[0]
    # roughness_min/max: the bounds of a table in another law (a land cover table of Manning n)
    min_col, max_col = col("ks_min", "ksmin", "roughness_min"), col("ks_max", "ksmax", "roughness_max")
    ks_col = col("ks", "roughness", "value")
    cal_col = col("calibration", "calibrate", "calibrated")

    if min_col is None and max_col is None and ks_col is None:
        # headerless: re-read positionally (zone_id, ks[, ...])
        df = pd.read_csv(Path(path), header=None, skipinitialspace=True)
        id_col, ks_col = df.columns[0], df.columns[1]

    out: dict[int, ZoneRoughness] = {}
    for _, row in df.iterrows():
        zid = pd.to_numeric(row[id_col], errors="coerce")
        if pd.isna(zid):
            continue
        lo = pd.to_numeric(row[min_col], errors="coerce") if min_col else np.nan
        hi = pd.to_numeric(row[max_col], errors="coerce") if max_col else np.nan
        ks = pd.to_numeric(row[ks_col], errors="coerce") if ks_col else np.nan
        if np.isnan(ks):
            if np.isnan(lo) or np.isnan(hi):
                continue                          # no usable roughness on this row
            ks = 0.5 * (float(lo) + float(hi))    # nominal = midpoint of the prior
        out[int(zid)] = ZoneRoughness(
            zone_id=int(zid),
            ks=float(ks),
            ks_min=None if np.isnan(lo) else float(lo),
            ks_max=None if np.isnan(hi) else float(hi),
            calibrate=_as_bool(row[cal_col]) if cal_col else None,
        )
    return out


def read_roughness_table(path) -> dict[int, float]:
    """Standalone reader for the zone-roughness CSV -> ``{zone_id: nominal ks}``.

    The nominal value seeds the friction ``.tbl`` and the geometry's
    ``BOTTOM FRICTION``; see :func:`read_roughness_zones` for the full record
    (prior bounds + calibration flag).
    """
    return {zid: z.ks for zid, z in read_roughness_zones(Path(path)).items()}


def nominal_channel_size(cfg) -> float:
    """Effective (scaled) target channel edge length [m].

    The smallest channel-zone ``_edge_length`` from the mesh-zones gpkg when
    configured (per-zone ``Max Edge Length (m)`` values override the ``*_size``
    fallbacks, so ``channel_size`` alone can misstate the built resolution), else
    ``channel_size * size_scale``. Both already include ``mesh.size_scale``.
    """
    fallback = float(cfg.mesh.channel_size * cfg.mesh.size_scale)
    if cfg.geodata.mesh_zones is None:
        return fallback
    try:
        zones = dataset(cfg).mesh_zones()
        channel = zones[zones["_zone_type"] == "channel"]
        if channel.empty:
            return fallback
        return float(channel["_edge_length"].min())
    except Exception as exc:  # pragma: no cover - geodata unavailable
        log.debug("nominal_channel_size fell back to config sizes: %s", exc)
        return fallback


def dataset(cfg) -> Dataset:
    """The :class:`Dataset` for *cfg*, created once and kept on the config.

    Attached to the ``Config`` instance rather than held in a module-level cache so
    its lifetime is the config's: two configs in one process (the convergence study
    holds several) never share a cache, and nothing has to be invalidated by hand.
    """
    existing = cfg.__dict__.get("_geodata")
    if existing is None or existing.cfg is not cfg:
        existing = Dataset(cfg)
        cfg.__dict__["_geodata"] = existing
    return existing
