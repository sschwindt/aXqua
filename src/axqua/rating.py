"""Generate an outflow stage-discharge rating curve from normal-flow hydraulics.

For a steady simulation the downstream (outflow) boundary needs the water-surface
elevation at the simulated discharge. When no *measured* rating curve is
available, this module synthesizes one from a roughness coefficient and a
prismatic channel cross-section by inverting Manning's uniform- (normal-) flow
equation::

    Q = (1 / n) * A(h) * R(h) ** (2/3) * sqrt(S0)

for a trapezoidal section with bottom width ``b`` and side slope ``m``
(horizontal:vertical, ``m = 0`` is rectangular)::

    A(h) = (b + m * h) * h                      # flow area
    P(h) = b + 2 * h * sqrt(1 + m ** 2)         # wetted perimeter
    R(h) = A(h) / P(h)                           # hydraulic radius

``Q`` is strictly increasing in depth, so the normal depth ``h_n`` conveying a
given ``Q`` is found by bisection; the stage is ``WSE = bed_elevation + h_n``.

Roughness is given either as a Manning ``n`` or a Strickler ``Kst`` (``n = 1/Kst``).
The result is written as a ``Q,WSE,depth`` CSV that :func:`axqua.hydraulics.
read_stage_discharge` consumes as ``boundaries.stage_discharge``.
"""

from __future__ import annotations

import csv
import logging
import math
from pathlib import Path
from typing import Iterable

log = logging.getLogger("axqua")


def _resolve_n(manning: float | None, strickler: float | None) -> float:
    """Return Manning's n from exactly one of (manning, strickler=Kst=1/n)."""
    if (manning is None) == (strickler is None):
        raise ValueError("provide exactly one of manning (n) or strickler (Kst)")
    n = manning if manning is not None else 1.0 / float(strickler)
    if n <= 0:
        raise ValueError(f"roughness must be positive, got Manning n={n}")
    return n


def ks_from_friction(law: int, coefficient: float) -> float | None:
    """Nikuradse ks [m] equivalent to a TELEMAC friction law and its coefficient.

    Strickler (law 3, K = 1/n) and Manning (law 4, n) through the Strickler relation n = ks^(1/6) / 21.1, i.e. ks = (n / 0.0474)^6; Nikuradse (law 5) is ks itself. ``None`` for a law without such an equivalent (Chezy, Haaland, ...).
    """
    law, coefficient = int(law), float(coefficient)
    if law not in (3, 4, 5):
        return None
    if coefficient <= 0.0:
        raise ValueError(f"roughness must be positive, got {coefficient} for law {law}")
    if law == 5:
        return coefficient
    n = coefficient if law == 4 else 1.0 / coefficient
    return (n / 0.0474) ** 6


def n_from_friction(law: int, coefficient: float) -> float | None:
    """Manning n equivalent to a TELEMAC friction law and its coefficient.

    Manning (law 4) is n itself, Strickler (law 3) is 1/K, and Nikuradse (law 5) goes through the Strickler relation n = ks^(1/6) / 21.1, the inverse of :func:`ks_from_friction`. ``None`` for a law without such an equivalent.
    """
    law, coefficient = int(law), float(coefficient)
    if law not in (3, 4, 5):
        return None
    if coefficient <= 0.0:
        raise ValueError(f"roughness must be positive, got {coefficient} for law {law}")
    if law == 4:
        return coefficient
    if law == 3:
        return 1.0 / coefficient
    return 0.0474 * coefficient ** (1.0 / 6.0)


def _conveyance_q(h: float, n: float, slope: float,
                  bottom_width: float, side_slope: float) -> float:
    """Manning discharge for depth *h* in a trapezoidal section (0 if h<=0)."""
    if h <= 0.0:
        return 0.0
    area = (bottom_width + side_slope * h) * h
    perim = bottom_width + 2.0 * h * math.sqrt(1.0 + side_slope ** 2)
    radius = area / perim
    return (1.0 / n) * area * radius ** (2.0 / 3.0) * math.sqrt(slope)


def normal_depth(discharge: float, *, manning: float | None = None,
                 strickler: float | None = None, slope: float,
                 bottom_width: float, side_slope: float = 0.0,
                 tol: float = 1e-6) -> float:
    """Normal (uniform-flow) depth [m] conveying *discharge* [m3/s].

    Roughness via *manning* (n) or *strickler* (Kst). *slope* is the longitudinal
    bed slope S0 (m/m, > 0); *bottom_width* and *side_slope* (H:V) define the
    trapezoidal section. Solved by bisection on the (monotonic) Manning equation.
    """
    n = _resolve_n(manning, strickler)
    if slope <= 0.0:
        raise ValueError(f"bed slope must be positive, got {slope}")
    if bottom_width < 0.0:
        raise ValueError(f"bottom_width must be >= 0, got {bottom_width}")
    if discharge <= 0.0:
        return 0.0

    def q(h: float) -> float:
        return _conveyance_q(h, n, slope, bottom_width, side_slope)

    hi = 1.0
    for _ in range(80):                       # grow until the section conveys Q
        if q(hi) >= discharge:
            break
        hi *= 2.0
    else:
        raise ValueError(f"could not bracket a normal depth for Q={discharge}")
    lo = 0.0
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if q(mid) < discharge:
            lo = mid
        else:
            hi = mid
        if hi - lo < tol:
            break
    return 0.5 * (lo + hi)


def _discharges(value) -> list[float]:
    """One discharge or several, as a sorted list (numpy scalars included)."""
    try:
        values = list(value)
    except TypeError:                     # a number, also a numpy scalar or 0-d array
        values = [value]
    return sorted(float(q) for q in values)


def generate_stage_discharge(out: str | Path, discharges: Iterable[float] | float,
                             *, manning: float | None = None,
                             strickler: float | None = None, slope: float,
                             bottom_width: float, side_slope: float = 0.0,
                             bed_elevation: float = 0.0) -> Path:
    """Write a normal-flow ``Q,WSE,depth`` rating CSV for *discharges* to *out*.

    For a steady run a single discharge (the simulated Q) is enough; pass several
    to tabulate a curve. ``WSE = bed_elevation + normal_depth(Q)``.
    """
    qs = _discharges(discharges)
    if not qs:
        raise ValueError("no discharges given")

    out = Path(out)
    rows = []
    for q in qs:
        h = normal_depth(q, manning=manning, strickler=strickler, slope=slope,
                         bottom_width=bottom_width, side_slope=side_slope)
        rows.append((q, bed_elevation + h, h))

    with open(out, "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["Q", "WSE", "depth"])
        for q, wse, h in rows:
            writer.writerow([f"{q:.4f}", f"{wse:.4f}", f"{h:.4f}"])
    n = manning if manning is not None else 1.0 / float(strickler)
    log.info("wrote normal-flow rating curve (%d point(s), Manning n=%.4f) -> %s",
             len(rows), n, out)
    return out


def synthesize_outflow_rating(cfg, discharge, *, side_slope: float = 0.0,
                              slope: float | None = None,
                              bed_elevation: float | None = None,
                              width: float | None = None,
                              manning: float | None = None,
                              strickler: float | None = None,
                              out=None) -> Path:
    """Derive an outflow stage-discharge curve from the case geodata + config.

    Unless given explicitly, the trapezoidal-channel parameters are taken from the
    geodata: *width* = total length of the outflow liquid-boundary line(s)
    (``boundaries.liquid_boundaries``, field tagged ``outflow``); *bed_elevation* =
    thalweg (minimum DEM elevation) sampled along that line; *slope* = reach bed
    slope from a linear fit of the DEM along ``geodata.channel_centerline``. The
    roughness defaults to the lateral-boundary friction in the config
    (``friction.boundary_law``/``boundary_coefficient``; Strickler or Manning).
    *discharge* is one discharge or several; writes a ``Q,WSE,depth`` CSV with one row per discharge to *out* (default ``boundaries.stage_discharge``).
    """
    import geopandas as gpd
    import numpy as np
    import rasterio
    from rasterio.warp import transform as warp_transform
    from shapely.ops import unary_union

    from axqua.boundary import _is_internal, _normalise_kind, _type_column

    if manning is None and strickler is None:        # roughness from the config
        law, coef = cfg.friction.boundary_law, cfg.friction.boundary_coefficient
        if law == 3:
            strickler = coef
        elif law == 4:
            manning = coef
        else:
            raise ValueError("pass manning/strickler: friction.boundary_law is "
                             f"{law} (not Strickler=3 or Manning=4)")

    # outflow boundary line(s) -> width + sampling geometry
    lb = gpd.read_file(cfg.boundaries.liquid_boundaries)
    if lb.crs and lb.crs.to_epsg() != cfg.crs_epsg:
        lb = lb.to_crs(epsg=cfg.crs_epsg)
    type_col = _type_column(lb)
    if type_col is None:
        raise ValueError(f"{Path(cfg.boundaries.liquid_boundaries).name}: no inflow/"
                         "outflow type column to find the outflow line")
    # only true outflow boundary lines size the section - internal 'int-*' source/
    # sink lines (e.g. 'int-outflow-lose') also contain 'out' and must be excluded,
    # or they inflate the outflow width and corrupt the normal-depth rating.
    outflow = lb[[(not _is_internal(v)) and _normalise_kind(v) == "outflow"
                  for v in lb[type_col]]]
    if outflow.empty:
        raise ValueError(f"no 'outflow' line in {Path(cfg.boundaries.liquid_boundaries).name}")
    outline = unary_union(outflow.geometry.values)
    if width is None:
        width = float(outflow.length.sum())

    with rasterio.open(cfg.geodata.dem_initial) as dem:
        def _sample(geom, n):
            d = np.linspace(0.0, geom.length, n)
            pts = [geom.interpolate(t) for t in d]
            xs, ys = warp_transform(f"EPSG:{cfg.crs_epsg}", dem.crs,
                                    [p.x for p in pts], [p.y for p in pts])
            v = np.array([s[0] for s in dem.sample(zip(xs, ys))], dtype=float)
            v = v[np.isfinite(v)]
            if dem.nodata is not None:
                v = v[v != dem.nodata]
            return v

        if bed_elevation is None:
            zo = _sample(outline, 200)
            if zo.size == 0:
                raise ValueError("outflow line samples no valid DEM elevations")
            bed_elevation = float(zo.min())             # thalweg
        if slope is None:
            if cfg.geodata.channel_centerline is None:
                raise ValueError("slope not given and no geodata.channel_centerline "
                                 "to derive the reach slope from")
            cl = gpd.read_file(cfg.geodata.channel_centerline)
            if cl.crs and cl.crs.to_epsg() != cfg.crs_epsg:
                cl = cl.to_crs(epsg=cfg.crs_epsg)
            merged = unary_union(cl.geometry.values)
            line = (merged if merged.geom_type == "LineString"
                    else max(merged.geoms, key=lambda g: g.length))
            zc = _sample(line, 400)
            s = np.linspace(0.0, line.length, zc.size)
            slope = abs(float(np.polyfit(s, zc, 1)[0]))

    out = Path(out) if out is not None else Path(cfg.boundaries.stage_discharge)
    rough = f"Strickler Kst={strickler}" if strickler is not None else f"Manning n={manning}"
    flows = _discharges(discharge)
    log.info("outflow rating from geodata: Q=%s m3/s, width=%.1f m (outflow line), "
             "bed=%.2f m (thalweg), slope=%.5f, banks %g:1, %s",
             ", ".join(f"{q:.2f}" for q in flows), width, bed_elevation, slope,
             side_slope, rough)
    return generate_stage_discharge(out, flows, manning=manning, strickler=strickler,
                                    slope=slope, bottom_width=width, side_slope=side_slope,
                                    bed_elevation=bed_elevation)


def _section_conveyance(station, bed, ks, slope, manning=False):
    """``Q(WSE)`` of a surveyed cross-section under the fully rough log law.

    Returns a callable; *station*/*bed*/*ks* must already be sorted by station.
    For a trial water level the wetted area and perimeter are integrated over the
    section and the discharge follows from Keulegan, ``C = 18 log10(12 R / ks)`` and
    ``Q = C A sqrt(R S)``. With *manning*, *ks* holds Manning's n and ``C = R^(1/6) / n``: the law of a land cover table for sheet flow, whose n of 0.06 to 0.8 has no meaningful Nikuradse equivalent (the Strickler relation gives ks of meters to kilometers).
    """
    import numpy as np

    def q_of(wse: float) -> float:
        h = np.maximum(wse - bed, 0.0)
        if not (h > 0).any():
            return 0.0
        ds = np.gradient(station)
        area = float((h * ds).sum())
        # wetted perimeter along the bed line, not the flat projection
        seg = np.hypot(np.diff(station), np.diff(bed))
        wet_seg = (h[:-1] > 0) | (h[1:] > 0)
        perim = float(seg[wet_seg].sum())
        if area <= 0 or perim <= 0:
            return 0.0
        radius = area / perim
        k = float(np.average(ks, weights=np.where(h > 0, 1.0, 0.0)))
        if manning:
            chezy = radius ** (1.0 / 6.0) / max(k, 1e-4)
        else:
            chezy = 18.0 * math.log10(max(12.0 * radius / max(k, 1e-4), 1.5))
        return chezy * area * math.sqrt(radius * slope)

    return q_of


def _sorted_section(station, bed, ks, slope):
    """Validate and station-sort a cross-section (shared by the stage helpers)."""
    import numpy as np

    station = np.asarray(station, dtype=float)
    bed = np.asarray(bed, dtype=float)
    ks = np.broadcast_to(np.asarray(ks, dtype=float), bed.shape)
    if station.size < 2:
        raise ValueError("a cross-section needs at least two stations")
    if slope <= 0:
        raise ValueError(f"a section stage needs a positive bed slope, got {slope}")
    order = np.argsort(station)
    return station[order], bed[order], ks[order]


def stage_for_discharge(discharge, *, station, bed, ks, slope, freeboard=10.0, manning=False):
    """Water level [m] at which a **surveyed cross-section** conveys *discharge*.

    Inverts the section conveyance (:func:`_section_conveyance`) by bisection between the section thalweg and its highest point plus *freeboard*, raised by *freeboard* at a time until the section conveys the discharge. This is the normal (uniform-flow) stage of the section: the level at which the friction slope equals the bed *slope*.

    Used both by :func:`section_rating` (one stage per requested discharge, written to
    a rating CSV) and by the pre-wet initial condition, which needs the normal stage of
    a whole sequence of cross-sections along the reach - see
    :func:`axqua.steering._normal_depth_prewet_surface`. With *manning*, *ks* holds Manning's n (:func:`_section_conveyance`).
    """
    station, bed, ks = _sorted_section(station, bed, ks, slope)
    q_of = _section_conveyance(station, bed, ks, slope, manning)
    lo, hi = float(bed.min()), float(bed.max()) + float(freeboard)
    # A small energy slope (calibration.outflow_slope) can need a level above that bracket; a fixed bracket returned its top for every smaller slope without a word (review of 2026-11-18). The routine of the outflow slope raises it the same way.
    for _ in range(100):
        if q_of(hi) >= discharge:
            break
        hi += float(freeboard)
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if q_of(mid) < discharge:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def section_rating(out, discharges, *, station, bed, ks, slope, log_label=""):
    """Stage-discharge curve from a **surveyed cross-section** rather than a trapezoid.

    ``station``/``bed`` are the along-section distance (m) and bed elevation (m) of
    the real section; ``ks`` is the Nikuradse roughness (m), a scalar or one value
    per station. Each requested discharge is turned into a stage by
    :func:`stage_for_discharge`.

    A trapezoidal idealisation of the same section (:func:`generate_stage_discharge`)
    puts the full width at the full depth, so it over-estimates the flow area at a
    given stage and returns a stage that is too **low**. On a V- or U-shaped natural
    section the error is large enough to force a supercritical drawdown at a
    prescribed-elevation outflow - the boundary pulls the level below the reach's
    own normal depth and the flow accelerates through the outlet to satisfy
    continuity. Integrating the real section removes that artifact.
    """
    station, bed, ks = _sorted_section(station, bed, ks, slope)

    qs = _discharges(discharges)
    rows = []
    lo0 = float(bed.min())
    for q in qs:
        wse = stage_for_discharge(q, station=station, bed=bed, ks=ks, slope=slope)
        rows.append((q, wse, wse - lo0))
        log.info("outflow rating %s: Q=%.3f m3/s -> WSE=%.4f m "
                 "(%.3f m over the section thalweg %.3f m)",
                 log_label, q, wse, wse - lo0, lo0)

    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["Q", "WSE", "depth"])
        for q, wse, h in rows:
            writer.writerow([f"{q:.4f}", f"{wse:.4f}", f"{h:.4f}"])
    return out


def _valid(z, dem):
    """Samples that have a real elevation.

    ``np.isfinite`` alone is not that test: rasterio returns the raster's nodata fill
    where nothing covers a cell, and a fill of -9999 passes ``isfinite``.
    """
    import numpy as np

    good = np.isfinite(z)
    nodata = getattr(dem, "nodata", None)
    if nodata is not None:
        good &= z != nodata
    return good


def _dem_points(cfg, dem, points):
    """Coordinates of *points* in the DEM's own frame.

    A case built from a CAD assembly runs in local coordinates: the DEM has no CRS even where ``crs_epsg`` names the grid the drawing is set out in, because the two have never been tied together (see `axqua georef`). Reprojecting into ``None`` raises, so when the DEM has no CRS the points are already in its frame and are sampled as they stand.
    """
    from rasterio.warp import transform as warp_transform

    if dem.crs is None or not cfg.crs_epsg:
        return [p.x for p in points], [p.y for p in points]
    return warp_transform(f"EPSG:{cfg.crs_epsg}", dem.crs,
                          [p.x for p in points], [p.y for p in points])


def _sample_dem(cfg, dem, points):
    import numpy as np

    xs, ys = _dem_points(cfg, dem, points)
    return np.array([s[0] for s in dem.sample(zip(xs, ys))], dtype=float)


def outflow_lines(cfg):
    """The outflow lines of ``boundaries.liquid_boundaries``, as a GeoDataFrame."""
    import geopandas as gpd

    from axqua.boundary import _is_internal, _normalise_kind, _type_column

    lb = gpd.read_file(cfg.boundaries.liquid_boundaries)
    if lb.crs and lb.crs.to_epsg() != cfg.crs_epsg:
        lb = lb.to_crs(epsg=cfg.crs_epsg)
    type_col = _type_column(lb)
    outflow = lb[[(not _is_internal(v)) and _normalise_kind(v) == "outflow"
                  for v in lb[type_col]]]
    if outflow.empty:
        raise ValueError("no 'outflow' line in boundaries.liquid_boundaries")
    return outflow


def line_section(cfg, line, *, n_samples: int = 300, ks_fallback: float | None = None, manning: bool = False):
    """The cross-section along *line*: ``(station, bed, ks, points)``.

    Samples the bed straight out of ``geodata.dem_initial`` and picks up the Nikuradse ``ks`` of the roughness zone each sample falls in (``geodata.roughness_zones`` + ``roughness_table``, whose values are in the law ``friction.roughness_law``); without roughness zones every sample gets *ks_fallback*, or the ks of the lateral ``friction.boundary_*`` roughness when that is None too. With *manning* the roughness is returned as Manning's n instead, *ks_fallback* included. Samples the DEM has no value for are left out.
    """
    import geopandas as gpd
    import numpy as np
    import rasterio

    station = np.linspace(0.0, line.length, n_samples)
    pts = [line.interpolate(t) for t in station]
    with rasterio.open(cfg.geodata.dem_initial) as dem:
        bed = _sample_dem(cfg, dem, pts)
        good = _valid(bed, dem)
    station, bed, pts = station[good], bed[good], [p for p, g in zip(pts, good) if g]

    # roughness per sample from the roughness zones, else the fallback
    ks = None
    if cfg.geodata.roughness_zones is not None and cfg.geodata.roughness_table is not None:
        from axqua.core.geodata import read_roughness_table
        zones = gpd.read_file(cfg.geodata.roughness_zones)
        if zones.crs and zones.crs.to_epsg() != cfg.crs_epsg:
            zones = zones.to_crs(epsg=cfg.crs_epsg)
        # via the shared parser: the CSV's second column is not necessarily the
        # roughness (the bounds schema puts ks_min there)
        # in the law of the table: a table of Manning n read as ks gave a section of the roughness of meters
        convert = n_from_friction if manning else ks_from_friction
        law = int(cfg.friction.roughness_law)
        lookup = {zone: convert(law, value) for zone, value in read_roughness_table(cfg.geodata.roughness_table).items()}
        if any(value is None for value in lookup.values()):
            raise ValueError(f"friction.roughness_law {law} has no {'Manning n' if manning else 'Nikuradse ks'}; use a Strickler, Manning or Nikuradse law for the roughness zones")
        zid_col = next((c for c in zones.columns if c.lower().replace(" ", "_")
                        in ("zone_id", "zoneid", "id")), None)
        if zid_col is not None:
            vals = []
            for p in pts:
                hit = zones[zones.contains(p)]
                if hit.empty:
                    hit = zones.iloc[[zones.distance(p).idxmin()]]
                vals.append(lookup.get(int(hit.iloc[0][zid_col]), float("nan")))
            ks = np.array(vals, dtype=float)
            if not np.isfinite(ks).all():
                ks = np.where(np.isfinite(ks), ks, np.nanmean(ks))
    if ks is None and ks_fallback is not None:
        ks = np.full(bed.shape, float(ks_fallback))
    if ks is None:
        law, coef = cfg.friction.boundary_law, cfg.friction.boundary_coefficient
        value = (n_from_friction if manning else ks_from_friction)(law, coef)
        if value is None:
            raise ValueError(f"friction.boundary_law {law} has no Nikuradse ks; give "
                             "roughness zones or a Strickler/Manning/Nikuradse law")
        ks = np.full(bed.shape, value)
        log.info("no roughness zones for the outflow section: using %s=%.3f "
                 "from friction.boundary_*", "n" if manning else "ks [m]", float(ks[0]))
    return station, bed, ks, pts


def reach_slope(cfg) -> float:
    """The bed slope of the reach that the section rating uses: a linear fit of the DEM along ``geodata.channel_centerline``."""
    import geopandas as gpd
    import numpy as np
    import rasterio
    from shapely.ops import unary_union

    with rasterio.open(cfg.geodata.dem_initial) as dem:
        cl = gpd.read_file(cfg.geodata.channel_centerline)
        if cl.crs and cl.crs.to_epsg() != cfg.crs_epsg:
            cl = cl.to_crs(epsg=cfg.crs_epsg)
        merged = unary_union(cl.geometry.values)
        cline = (merged if merged.geom_type == "LineString"
                 else max(merged.geoms, key=lambda g: g.length))
        sc = np.linspace(0.0, cline.length, 400)
        cp = [cline.interpolate(t) for t in sc]
        zc = _sample_dem(cfg, dem, cp)
        # nodata, not just NaN: rasterio hands back the raster's fill value, and
        # -9999 is perfectly finite. Fitting a slope through it is not a small
        # error - on munich-vsf, whose centerline crosses walls the bed rasters
        # leave empty, it returned 44.5 instead of 0.053, and a slope three orders
        # of magnitude too steep gives a normal depth of 29 mm at the outlet.
        good = _valid(zc, dem)
        if good.sum() < 2:
            raise ValueError(
                "geodata.channel_centerline samples no bed elevation in "
                f"{cfg.geodata.dem_initial.name}, so the reach slope cannot be "
                "inferred. Check that the centerline lies over the DEM's covered "
                "area; a script can also pass the slope to "
                "synthesize_outflow_rating_from_section(slope=...).")
        return abs(float(np.polyfit(sc[good], zc[good], 1)[0]))


def outflow_section(cfg, *, slope=None, n_samples: int = 300):
    """The outflow cross-section the section rating integrates: ``(station, bed, ks, slope)``, sorted by station.

    The bed along the ``outflow`` liquid-boundary line, the ks of the roughness zones (:func:`line_section`) and the reach slope (:func:`reach_slope`, unless *slope* is given).
    """
    from shapely.ops import unary_union

    outflow = outflow_lines(cfg)
    line = unary_union(outflow.geometry.values)
    if line.geom_type != "LineString":
        line = max(line.geoms, key=lambda g: g.length)
    if slope is None:
        slope = reach_slope(cfg)
    station, bed, ks, _pts = line_section(cfg, line, n_samples=n_samples)
    station, bed, ks = _sorted_section(station, bed, ks, slope)
    return station, bed, ks, float(slope)


def synthesize_outflow_rating_from_section(cfg, discharge, *, slope=None, out=None,
                                           n_samples: int = 300):
    """Outflow rating from the DEM cross-section along the outflow boundary line.

    Samples the bed along the ``outflow`` liquid-boundary line straight out of ``geodata.dem_initial``, picks up the Nikuradse ``ks`` of the roughness zone each sample falls in (``geodata.roughness_zones`` + ``roughness_table``; the lateral ``friction.boundary_*`` roughness otherwise), takes the reach slope from a linear fit of the DEM along ``geodata.channel_centerline``, and inverts the section conveyance with :func:`section_rating`.
    """
    import numpy as np

    station, bed, ks, slope = outflow_section(cfg, slope=slope, n_samples=n_samples)
    out = Path(out) if out is not None else Path(cfg.boundaries.stage_discharge)
    log.info("outflow section: %.2f m wide, bed %.3f..%.3f m, ks %.3f..%.3f m, "
             "reach slope %.5f", float(station.max()), float(bed.min()),
             float(bed.max()), float(np.min(ks)), float(np.max(ks)), slope)
    return section_rating(out, discharge, station=station, bed=bed, ks=ks, slope=slope,
                          log_label="(DEM cross-section)")
