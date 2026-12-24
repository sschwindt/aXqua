"""Dams, weirs, walls and buildings - authored in QGIS, meshed by either solver.

Why there is no STL here
------------------------
The usual reason a river CFD workflow needs an STL is ``snappyHexMesh``: it meshes a
background block and *snaps* it onto a triangulated surface, so every solid object has
to arrive as triangles. axqua does not use snappyHexMesh (see
:mod:`axqua.solvers.openfoam.polymesh` for why), and writes ``constant/polyMesh``
directly. That removes the requirement entirely: a structure only has to tell the
mesher **where its footprint is** and **how high it stands**, and both are ordinary
vector attributes.

So a structure layer is a plain GeoPackage or shapefile that QGIS authors natively -
digitize the footprint, type in a crest level - with no CAD step, no triangulation,
and no format QGIS cannot round-trip.

Geometry
--------
* **Polygons** are the footprint directly (a building, a dam body, a pier).
* **Lines** are buffered by their width attribute to give a footprint. This is the
  natural way to draw a wall or a dam crest: you trace the crest and say how thick it
  is, rather than digitizing two parallel sides by hand.

Two modes, and the choice is hydraulic
--------------------------------------
``overflow`` (dam, weir, embankment, levee)
    The bed is **raised to the crest**. Water passes over the structure when the level
    exceeds it, and the mesh is unchanged in plan - the structure is simply terrain
    that was not in the DEM. This is what a dam or weir *is* to a depth-averaged or
    free-surface model, and it works identically in both solvers.

``solid`` (wall, floodwall, building, pier)
    The footprint is **removed from the domain**, so its sides become no-slip walls
    running from bed to lid. Use it for anything that is never overtopped: it is both
    cheaper (no cells inside the obstacle) and more correct (a genuine vertical face,
    rather than a very steep bed with a sliver of cells on top).

Height: two ways, meaning two different things
----------------------------------------------
* a **crest elevation** (m a.s.l.) gives a *level* crest - a dam, a weir, a floodwall;
* a **height** (m above the local ground) gives a crest that *follows the terrain* -
  an embankment or levee of constant build height.

Both are common; neither is a good default for the other, so the field you fill in is
what decides.

Bridges and culverts
--------------------
A bridge is drawn in the same layer with three kinds of features, told apart by the text
in the type field:

* **abutment** - the lateral confinement where the bridge cuts into the terrain, with the
  elevation of its top (``Z high (m)``);
* **deck** (ceiling, slab, culvert roof) - the whole plan extent of the superstructure,
  with the elevation of its underside (``Z low (m)``) and of its top (``Z high (m)``).
  Below the underside the water flows freely; from there on the opening is under
  pressure, and above the top the water also flows over the deck. Its mode is
  :data:`CEILING`: it neither raises the bed nor leaves the domain;
* **pier** - a column in the flow, with its shape (``Shape``) for the drag coefficient.

A culvert narrower than the mesh can resolve is drawn as a **line** from its inlet to its
outlet, with its clear width or diameter (``Width (m)``) and, for a rectangular section, its
clear height (``Height (m)``). Its mode is :data:`PIPE`.

What a solver makes of them is the solver's business:
:mod:`axqua.solvers.telemac.bridges` turns a deck and a pier into a head loss of the
depth-averaged momentum equation.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np

log = logging.getLogger("axqua")

SOLID = "solid"
OVERFLOW = "overflow"
#: A horizontal structure above the water: a bridge deck, the roof of a culvert.
CEILING = "ceiling"
#: A culvert drawn as a line from its inlet to its outlet: narrower than the mesh, so it joins two places and touches nothing between them.
PIPE = "pipe"

#: The parts of a bridge (:attr:`Structure.kind`); every other structure has none.
DECK = "deck"
PIER = "pier"
ABUTMENT = "abutment"

# The parts of a bridge by the words in the type text. Piers and abutments are asked
# first, since "bridge pier" and "bridge abutment" name the bridge too; then the other
# structures, since a "sheet pile wall" is a wall and a "lateral weir" a weir; and only
# then the words that a pier and an abutment share with them.
_PIER_WORDS = ("pier", "pillar", "column")
_ABUTMENT_WORDS = ("abutment",)
_LOOSE_PIER_WORDS = ("pile",)
_LOOSE_ABUTMENT_WORDS = ("lateral", "confinement")
_PIPE_WORDS = ("culvert", "pipe", "tube", "siphon")
_DECK_WORDS = ("deck", "ceiling", "bridge", "culvert", "slab", "roof", "soffit",
               "superstructure")

#: Drag coefficients of bridge piers by their shape in plan (Lindsey 1938, as tabulated in
#: the HEC-RAS Hydraulic Reference Manual). The first entry with a word in the shape text
#: counts.
PIER_DRAG = (
    (("square", "rectang", "blunt"), 2.00),
    (("ellip", "streamlin"), 0.60),
    (("triang", "sharp"), 1.39),
    (("semi", "round nose", "rounded", "elongated"), 1.33),
    (("circ", "round", "cylind"), 1.20),
)

# Substrings that classify a structure when no explicit mode column is present.
# "block" is deliberately absent: a *block ramp* is an overflow structure while a
# *concrete block* is solid, so the word carries no usable signal on its own.
_SOLID_WORDS = ("wall", "building", "pier", "abutment", "sheet pile", "sheetpile", "sheet-pile")
_OVERFLOW_WORDS = ("dam", "weir", "embankment", "levee", "dyke", "dike", "sill",
                   "ramp", "spillway", "groyne", "groin")


def classify_structure(text: str) -> str:
    """Map a structure's type text to ``solid`` or ``overflow``.

    Same substring convention as the mesh zones (:func:`axqua.core.geodata.
    classify_zone`), so a user who has learned one has learned the other. Anything
    unrecognized is ``overflow``: raising the bed is the conservative failure, since
    it keeps the domain connected and lets water pass, whereas wrongly blanking a
    footprint would silently wall off part of the reach.
    """
    lowered = str(text).lower()
    if bridge_part(text) == DECK:
        return CEILING
    if any(word in lowered for word in _SOLID_WORDS):
        return SOLID
    if any(word in lowered for word in _OVERFLOW_WORDS):
        return OVERFLOW
    return OVERFLOW


def bridge_part(text: str) -> str:
    """The part of a bridge that a type text names (:data:`DECK`, :data:`PIER`, :data:`ABUTMENT`), else ``""``.

    A dam, a weir or a wall is never a part of a bridge, even where the text mentions one
    ("weir below the bridge").
    """
    lowered = str(text).lower()
    if any(word in lowered for word in _PIER_WORDS):
        return PIER
    if any(word in lowered for word in _ABUTMENT_WORDS):
        return ABUTMENT
    if any(word in lowered for word in _OVERFLOW_WORDS + ("wall", "building", "sheet pile", "sheetpile", "sheet-pile")):
        return ""
    if any(word in lowered for word in _LOOSE_PIER_WORDS):
        return PIER
    if any(word in lowered for word in _LOOSE_ABUTMENT_WORDS):
        return ABUTMENT
    return DECK if any(word in lowered for word in _DECK_WORDS) else ""


def pier_drag(shape: str, polygon=None) -> float:
    """The drag coefficient of a pier by the words in *shape*, else by its outline: a compact one counts as circular, an elongated one as rounded at both ends."""
    lowered = str(shape or "").lower()
    for words, value in PIER_DRAG:
        if any(word in lowered for word in words):
            return value
    if polygon is None or polygon.length <= 0:
        return 1.20
    roundness = 4.0 * np.pi * polygon.area / polygon.length ** 2
    return 1.20 if roundness > 0.75 else 1.33


@dataclass
class Structure:
    """One dam, weir, wall, building or part of a bridge, ready to apply to a mesh."""

    name: str
    mode: str                      # SOLID | OVERFLOW | CEILING | PIPE
    polygon: object                # shapely Polygon/MultiPolygon footprint
    crest: float | None = None     # level crest [m a.s.l.]
    height: float | None = None    # or: constant height above local ground [m]
    #: The line the footprint was buffered from, when there was one. It is the
    #: structure's medial axis, and `blanking_rule: area` needs it: any path from one
    #: side of a wall to the other must cross it, so blanking the elements it passes
    #: through is what keeps the tighter rule sound on a wall thinner than an element.
    spine: object | None = None
    #: The part of a bridge (DECK, PIER, ABUTMENT), or "" for any other structure.
    kind: str = ""
    z_low: float | None = None     # underside of a deck [m a.s.l.]
    z_high: float | None = None    # top of a deck, an abutment or a pier [m a.s.l.]
    #: Discharge coefficient of a deck or an abutment, drag coefficient of a pier; None
    #: takes the value of the case (``structures.deck_coefficient`` and the others).
    coefficient: float | None = None
    shape: str = ""                # shape of a pier in plan
    width: float | None = None     # width of a pier across the flow [m], where given
    #: Whether the layer names the mode itself (the ``Mode`` column).
    mode_given: bool = False

    @property
    def describes_level_crest(self) -> bool:
        return self.crest is not None

    @property
    def is_drag(self) -> bool:
        """A pier that a depth-averaged model represents by its drag: every pier without a mode of its own. The elements a pier touches are much wider than the pier on most meshes, and raising them would block far more of the river than the pier does."""
        return self.kind == PIER and not self.mode_given

    def summary(self) -> str:
        if self.mode == PIPE:
            section = (f"diameter {self.width:g} m" if self.height is None
                       else f"{self.width:g} m wide and {self.height:g} m high")
            return f"{self.name}: culvert, {section}, {self.spine.length:,.1f} m long"
        if self.mode == CEILING:
            top = "" if self.z_high is None else f", top {self.z_high:.3f} m a.s.l."
            return (f"{self.name}: deck, underside {self.z_low:.3f} m a.s.l.{top}, "
                    f"{self.polygon.area:,.0f} m2")
        if self.kind == PIER and self.crest is None and self.height is None:
            return f"{self.name}: pier, {self.polygon.area:,.1f} m2 footprint"
        how = (f"crest {self.crest:.3f} m a.s.l." if self.describes_level_crest
               else f"{self.height:g} m above ground")
        return (f"{self.name}: {self.mode}, {how}, "
                f"{self.polygon.area:,.0f} m2 footprint")


def _first_field(gdf, *candidates: str) -> str | None:
    """Case-insensitive lookup of the first present column among *candidates*."""
    lowered = {str(c).lower(): c for c in gdf.columns}
    for candidate in candidates:
        if candidate and candidate.lower() in lowered:
            return lowered[candidate.lower()]
    return None


def _plain(name) -> str:
    """A column name without case, blanks, signs and unit, so that ``z-low``, ``Z low (m)`` and ``z_low`` are one name."""
    text = str(name).lower().split("(")[0].split("[")[0]
    return "".join(ch for ch in text if ch.isalnum())


def _z_field(gdf, *candidates: str) -> str | None:
    """The first column whose plain name (:func:`_plain`) is one of *candidates*."""
    plain = {_plain(c): c for c in gdf.columns}
    for candidate in candidates:
        if candidate and _plain(candidate) in plain:
            return plain[_plain(candidate)]
    return None


def load_structures(cfg) -> list[Structure]:
    """Read ``geodata.structures`` into :class:`Structure` objects.

    Lines are buffered to their width (``width_field``, else
    ``structures.default_width``) with flat ends, so a wall drawn as a single line
    becomes a rectangle of the right thickness rather than a lozenge with rounded
    caps that would over-block the channel at each end.
    """
    from axqua.core.geodata import dataset
    from axqua.core.geodata import parse_decimal

    sc = cfg.structures
    if not sc.enabled or cfg.geodata.structures is None:
        return []

    gdf = dataset(cfg).structures()
    type_field = _first_field(gdf, sc.type_field, "type", "structure", "class")
    mode_field = _first_field(gdf, sc.mode_field, "mode")
    crest_field = _first_field(gdf, sc.crest_field, "crest", "crest_m", "z")
    height_field = _first_field(gdf, sc.height_field, "height", "height_m")
    width_field = _first_field(gdf, sc.width_field, "width", "thickness")
    name_field = _first_field(gdf, sc.name_field, "name", "id")
    low_field = _z_field(gdf, sc.z_low_field, "z low", "soffit", "underside")
    high_field = _z_field(gdf, sc.z_high_field, "z high")
    coefficient_field = _z_field(gdf, sc.coefficient_field, "coefficient")
    shape_field = _z_field(gdf, sc.shape_field, "shape")

    lines = gdf.geometry.geom_type.isin(("LineString", "MultiLineString"))
    if crest_field is None and height_field is None and high_field is None \
            and low_field is None and not (type_field and all(
                _is_pipe(t) for t in gdf.loc[lines, type_field]) and lines.all()):
        raise ValueError(
            f"structures layer {Path(cfg.geodata.structures).name!r} has neither a "
            f"crest field ({sc.crest_field!r}) nor a height field "
            f"({sc.height_field!r}); one is needed to know how high the structure "
            "stands. Add a crest elevation (m a.s.l.) for a level crest, or a height "
            "(m above ground) for an embankment that follows the terrain. The parts of "
            f"a bridge have {sc.z_low_field!r} and {sc.z_high_field!r} instead.")

    def number(row, field):
        return parse_decimal(row[field]) if field else None

    out: list[Structure] = []
    for index, row in gdf.iterrows():
        geom = row.geometry
        if geom is None or geom.is_empty:
            continue
        spine = None
        named = str(row[name_field] or "").strip() if name_field else ""
        name = named if named.lower() not in ("", "nan", "none") else f"structure-{index}"
        text = str(row[type_field]) if type_field else ""
        given = str(row[mode_field]).strip().lower() if mode_field else ""
        if geom.geom_type in ("LineString", "MultiLineString") and (
                given == PIPE or (given not in (SOLID, OVERFLOW, CEILING) and _is_pipe(text))):
            out.append(_pipe(name, geom, number(row, width_field), number(row, height_field),
                             number(row, low_field), number(row, coefficient_field), sc))
            continue
        if geom.geom_type in ("LineString", "MultiLineString"):
            width = (parse_decimal(row[width_field]) if width_field else None)
            width = width if (width and width > 0) else sc.default_width
            spine = geom
            geom = geom.buffer(width / 2.0, cap_style=2, join_style=2)  # flat, mitred
        elif geom.geom_type not in ("Polygon", "MultiPolygon"):
            log.warning("structure %s: unsupported geometry %s; skipped",
                        index, geom.geom_type)
            continue

        mode = None
        if mode_field:
            mode = str(row[mode_field]).strip().lower() or None
            if mode not in (SOLID, OVERFLOW, CEILING):
                mode = None
        mode_given = mode is not None
        kind = bridge_part(text) if mode != CEILING else DECK
        if mode is None:
            mode = classify_structure(text) if type_field else OVERFLOW
        elif mode != CEILING and kind == DECK:
            kind = ""                        # a "bridge" that the layer makes a ridge

        crest, height = number(row, crest_field), number(row, height_field)
        z_low, z_high = number(row, low_field), number(row, high_field)
        coefficient = number(row, coefficient_field)
        if coefficient is not None and not coefficient > 0:
            raise ValueError(f"structure {name!r}: the coefficient must be above 0, "
                             f"got {coefficient:g}")
        if mode == CEILING:
            if z_low is None:
                raise ValueError(
                    f"structure {name!r} is a bridge deck or the roof of a culvert "
                    f"({text!r}) without the elevation of its underside. Enter it in "
                    f"{sc.z_low_field!r} (m a.s.l.), and the elevation of the top in "
                    f"{sc.z_high_field!r} where water can flow over it.")
            z_high = crest if z_high is None else z_high
            if z_high is not None and z_high <= z_low:
                raise ValueError(
                    f"structure {name!r}: the top of the deck ({z_high:g} m) must be "
                    f"above its underside ({z_low:g} m)")
            crest = height = None
        elif crest is None and height is None and z_high is None and kind != PIER:
            log.warning("structure %s has neither crest nor height; skipped", index)
            continue
        elif crest is None and height is None:
            crest = z_high

        out.append(Structure(
            name=name, mode=mode, polygon=geom, crest=crest, height=height, spine=spine,
            kind=kind, z_low=z_low, z_high=z_high, coefficient=coefficient,
            shape=str(row[shape_field] or "") if shape_field else "",
            width=number(row, width_field) if kind == PIER and spine is None else None,
            mode_given=mode_given))

    for structure in out:
        log.info("  %s", structure.summary())
    return out


#: The layers of the GeoPackage that :func:`write_layers` creates, and its usual place
#: beside the case file.
AREAS, LINES = "structures", "structure_lines"
TEMPLATE = "user-sources/geodata/structure.gpkg"
#: What the plugin offers in the column of the type. Any other text is read as before.
AREA_TYPES = ("abutment", "bridge deck", "pier", "building", "wall", "weir", "dam",
              "embankment", "block ramp")
LINE_TYPES = ("culvert", "wall", "weir", "dam", "embankment")


def _list_layers(path) -> list[str]:
    path = Path(path)
    if path.suffix.lower() != ".gpkg" or not path.is_file():
        return []
    import pyogrio

    return [str(name) for name, _ in pyogrio.list_layers(path)]


def read_layers(path):
    """Both layers of a GeoPackage of :func:`write_layers` in one table, or None for any other file (whose first layer counts)."""
    if not {AREAS, LINES} <= set(_list_layers(path)):
        return None
    import geopandas as gpd
    import pandas as pd

    parts = [gpd.read_file(path, layer=name) for name in (AREAS, LINES)]
    filled = [part for part in parts if len(part)]
    if len(filled) < 2:                        # the columns of an empty layer say nothing
        return filled[0] if filled else parts[0]
    return gpd.GeoDataFrame(pd.concat(filled, ignore_index=True), crs=filled[0].crs)


def write_layers(path, epsg, sc) -> list[str]:
    """Create the GeoPackage *path* with an empty layer for the polygons and one for the lines, with the columns that *sc* (``cfg.structures``) names. Returns the layers that were created; an existing layer is never changed."""
    import geopandas as gpd
    import pandas as pd

    path = Path(path)
    if path.suffix.lower() != ".gpkg":
        raise ValueError(f"{path.name} is not a GeoPackage, the only format that holds polygons and "
                         "lines in one file. Choose a file name that ends with .gpkg.")
    have = _list_layers(path)
    if have and not {AREAS, LINES} & set(have):
        raise ValueError(f"{path.name} has layers of its own ({', '.join(have)}), and aXqua reads the "
                         f"first one. Name the layer with the polygons {AREAS!r} to draw lines beside "
                         "it, or choose another file name.")
    texts = {AREAS: (sc.name_field, sc.type_field, sc.shape_field), LINES: (sc.name_field, sc.type_field)}
    numbers = {
        AREAS: (sc.crest_field, sc.height_field, sc.z_low_field, sc.z_high_field, sc.coefficient_field),
        LINES: (sc.width_field, sc.crest_field, sc.height_field, sc.z_low_field, sc.coefficient_field)}
    created = []
    path.parent.mkdir(parents=True, exist_ok=True)
    crs = f"EPSG:{int(epsg)}" if epsg else None
    for name, kind in ((AREAS, "Polygon"), (LINES, "LineString")):
        if name in have:
            continue
        columns = {c: pd.Series([], dtype="str") for c in texts[name]}
        columns.update({c: pd.Series([], dtype="float64") for c in numbers[name]})
        gpd.GeoDataFrame(columns, geometry=gpd.GeoSeries([], crs=crs), crs=crs).to_file(
            path, layer=name, driver="GPKG", geometry_type=kind)
        created.append(name)
    return created


def _is_pipe(text) -> bool:
    """Whether the type text of a line names a culvert. "Bridge" or "deck" beside it means the deck, drawn as a line with its width."""
    lowered = str(text).lower()
    return (any(word in lowered for word in _PIPE_WORDS)
            and not any(word in lowered for word in ("bridge", "deck", "wall", "weir", "dam")))


def _pipe(name, line, width, height, z_low, coefficient, sc) -> Structure:
    """A culvert drawn as a line from its inlet to its outlet."""
    if line.geom_type == "MultiLineString":
        from shapely.ops import linemerge

        line = linemerge(line)
        if line.geom_type != "LineString":
            raise ValueError(f"culvert {name!r} consists of several lines. Draw one line from "
                             "its inlet to its outlet, and one feature for each culvert.")
    if width is None or not width > 0:
        raise ValueError(f"culvert {name!r} needs its clear width, or its diameter if it is a "
                         f"pipe, in {sc.width_field!r} (m)")
    if height is not None and not height > 0:
        height = None
    if coefficient is not None and not 0.3 <= coefficient <= 1.0:
        raise ValueError(f"culvert {name!r}: the discharge coefficient must be between 0.3 "
                         f"and 1, got {coefficient:g}")
    return Structure(name=name, mode=PIPE, kind=PIPE, polygon=line.buffer(width / 2, cap_style=2),
                     spine=line, width=width, height=height, z_low=z_low, coefficient=coefficient)


def _inside(polygon, xy: np.ndarray) -> np.ndarray:
    """Boolean mask of the points inside *polygon* (vectorized)."""
    import shapely

    if xy.size == 0:
        return np.zeros(0, dtype=bool)
    return shapely.contains_xy(polygon, xy[:, 0], xy[:, 1])


#: Candidate elements per `shapely.polygons` call in :func:`_crossed`. 100k costs
#: ~60 MiB of transient GEOS geometry - small enough to be invisible, large enough
#: that the per-chunk overhead does not show up in the runtime.
_CROSSED_CHUNK = 100_000


#: Voronoi edges closer to the boundary than this fraction of the footprint's own
#: half-width are rasterisation noise, not structure. A CAD footprint comes out of
#: `wall_footprints` as a stair-stepped outline, and every step throws a Voronoi spur
#: that reaches almost to the boundary; keeping them would blank exactly what `touch`
#: blanks and the tighter rule would buy nothing. Measured on munich-vsf's real
#: footprints: unpruned 188 m of skeleton on a 61 m wall, 116 m at this threshold.
_SPUR_CLEARANCE = 0.5


def _voronoi_skeleton(polygon):
    """``(pruned, full)`` skeletons of *polygon*, or ``(None, None)``.

    The medial axis of a polygon is a subset of the Voronoi diagram of its boundary,
    so the Voronoi edges that fall inside are a superset of it - and a superset is
    what soundness wants, since any path across the shape must cross the true axis and
    therefore crosses the superset too.

    Two are returned because they do different jobs. **full** is that superset,
    unpruned, and it is what the seal is VERIFIED against - it depends on no threshold,
    so the check cannot be tuned into passing. **pruned** drops the spurs a rasterised
    outline throws at every stair step, and is what is actually blanked, because an
    unpruned skeleton reaches the boundary and blanks everything `touch` would.
    """
    import shapely

    parts = (list(polygon.geoms) if polygon.geom_type == "MultiPolygon"
             else [polygon])
    full, pruned = [], []
    for part in parts:
        rings = [part.exterior, *part.interiors]
        try:
            pts = np.concatenate([np.asarray(r.coords)[:-1, :2] for r in rings])
        except ValueError:
            continue
        if len(pts) < 4:
            continue
        edges = shapely.intersection(
            shapely.voronoi_polygons(shapely.multipoints(pts), only_edges=True), part)
        if edges.is_empty:
            continue
        full.append(edges)
        pieces = [g for g in (edges.geoms if hasattr(edges, "geoms") else [edges])
                  if g.geom_type == "LineString" and g.length > 0]
        if not pieces:
            continue
        half_width = part.area / part.length if part.length else 0.0
        mids = shapely.points([g.interpolate(0.5, normalized=True).coords[0]
                               for g in pieces])
        clear = shapely.distance(mids, part.exterior)
        keep = clear >= _SPUR_CLEARANCE * half_width
        if keep.any():
            pruned.append(shapely.union_all([g for g, k in zip(pieces, keep) if k]))
    if not full:
        return None, None
    return (shapely.union_all(pruned) if pruned else None), shapely.union_all(full)


def medial_axis(structure):
    """``(blank_along, verify_against)`` - the curve any path across *structure* crosses.

    Three sources, in order:

    * the **line it was buffered from**, when there was one. Exact, and the usual case:
      a wall is normally drawn as a line with a thickness.
    * a **Voronoi skeleton** of the footprint. This is what a CAD-derived footprint
      needs, and it is why the previous rotated-rectangle shortcut was useless here -
      it is guarded by a rectangularity test that correctly refuses an 11.87 m2
      L-shaped snake, and 19 of munich-vsf's 20 structures are exactly that, so the
      tighter rule silently never fired.
    * the **long axis of the minimum rotated rectangle**, kept for a genuinely
      rectangular footprint, where it is exact and free.

    ``(None, None)`` when none applies, which is the caller's signal to fall back to
    the conservative rule rather than guess an axis and silently unseal a wall.
    """
    import shapely

    if structure.spine is not None:
        return structure.spine, structure.spine

    polygon = structure.polygon
    rect = polygon.minimum_rotated_rectangle
    if rect.area > 0 and polygon.area >= 0.9 * rect.area:
        corners = np.asarray(rect.exterior.coords)[:4]
        sides = sorted(((corners[i], corners[(i + 1) % 4]) for i in range(4)),
                       key=lambda ab: float(np.hypot(*(ab[1] - ab[0]))))
        (a1, b1), (a2, b2) = sides[2], sides[3]
        axis = shapely.linestrings([(a1 + b2) / 2.0, (b1 + a2) / 2.0])
        return axis, axis

    pruned, full = _voronoi_skeleton(polygon)
    if full is None:
        return None, None
    return (pruned if pruned is not None else full), full


def _one(structure, xy, triangles, min_area, report) -> np.ndarray:
    """Blank one structure, recording when the tighter rule could not be applied."""
    if triangles is None:
        return _inside(structure.polygon, xy)
    spine = verify = None
    if min_area > 0.0:
        spine, verify = medial_axis(structure)
        report["asked"] += 1
        if spine is None:
            report["no_axis"] += 1
            report["names"].append(structure.name)
    return _crossed(structure.polygon, xy, triangles, min_area=min_area,
                    spine=spine, verify=verify, name=structure.name)


def _new_report() -> dict:
    return {"asked": 0, "no_axis": 0, "names": []}


def _log_report(report: dict) -> None:
    """Say out loud when `blanking_rule: area` did not actually apply.

    Choosing `area` and silently getting `touch` is worse than not offering it: it
    costs a build and a measurement to discover that nothing changed, and the only way
    to find out was to read the source. One line per build, with a count.
    """
    if report["no_axis"]:
        shown = ", ".join(report["names"][:4])
        more = "" if report["no_axis"] <= 4 else f", +{report['no_axis'] - 4} more"
        log.warning("blanking_rule 'area': %d of %d structures have no usable medial "
                    "axis and fall back to 'touch' (%s%s)",
                    report["no_axis"], report["asked"], shown, more)
    elif report["asked"]:
        log.info("blanking_rule 'area' applied to all %d structures", report["asked"])


def _seal_fails(polygon, xy, triangles, keep, candidates, verify) -> bool:
    """Whether the tighter rule left a way across *polygon* on this mesh.

    Run per structure, per build, and it is what makes the rule safe without trusting
    the skeleton: try it, check it, and fall back to `touch` for this structure if it
    did not hold. Two clauses, because there are two ways across and the obvious check
    only sees one of them:

    * **one element cut in two.** The wall passes clean through an open element, so
      water enters one side and leaves the other. Caught by `element - wall` having
      more than one piece.
    * **two elements chained.** The wall is thinner than an element pair, so each of
      two neighbours straddles one face and neither is individually cut. Caught by the
      segment joining their centroids crossing the skeleton. This needs the candidate
      band widened by a ring - the elements on the far side of a sub-cell wall are not
      themselves touched by it, and checking only the touched ones misses the chain
      entirely, which is the bug this docstring exists to stop coming back.

    The check uses the UNPRUNED skeleton, a superset of the true medial axis, so a
    pruning threshold cannot be tuned into passing it.
    """
    import shapely

    open_cells = candidates[~keep]
    if not open_cells.size:
        return False
    cells = shapely.polygons(xy[triangles[open_cells]])
    rest = shapely.difference(cells, polygon)
    if bool((shapely.get_num_geometries(rest) > 1).any()):
        return True

    # widen by a ring: a sub-cell wall's opposite neighbors are not candidates
    touched_nodes = np.unique(triangles[candidates])
    near = np.isin(triangles, touched_nodes).any(axis=1)
    ring = np.flatnonzero(near)
    blocked = np.zeros(len(triangles), bool)
    blocked[candidates[keep]] = True
    usable = ring[~blocked[ring]]
    if usable.size < 2:
        return False
    edges: dict[tuple[int, int], list[int]] = {}
    for e in usable:
        a, b, c = triangles[e]
        for u, v in ((a, b), (b, c), (c, a)):
            edges.setdefault((u, v) if u < v else (v, u), []).append(int(e))
    pairs = [v for v in edges.values() if len(v) == 2]
    if not pairs:
        return False
    centres = xy[triangles].mean(axis=1)
    links = shapely.linestrings([[centres[i], centres[j]] for i, j in pairs])
    crossing = np.asarray(shapely.intersects(verify, links))
    if not crossing.any():
        return False
    # Crossing the skeleton is necessary but not sufficient, and treating it as
    # sufficient rejected the rule on 7 of munich-vsf's 9 structures for nothing.
    # The unpruned skeleton keeps a spur at every rasterisation step, and a link
    # between two open cells near a wall FACE clips one without going anywhere near
    # the other side. A real crossing traverses the wall, so it spends about a
    # thickness inside the footprint; measured on stahlbeton-1, 4 links of 275,032
    # were flagged and the deepest spent 0.023 m inside a 0.053 m wall.
    half_width = polygon.area / polygon.length if polygon.length else 0.0
    if half_width <= 0.0:
        return True
    depth = shapely.length(shapely.intersection(polygon, links[crossing]))
    return bool((depth >= half_width).any())


def _crossed(polygon, xy: np.ndarray, triangles: np.ndarray,
             *, min_area: float = 0.0, spine=None, verify=None,
             name: str = "structure") -> np.ndarray:
    """Nodes of every element the *polygon* crosses, not merely nodes inside it.

    A node test alone cannot represent a wall thinner than an element. On the Munich
    fishway the walls are 0.30 m and the sheet-steel baffles a few millimeters, on a
    mesh whose edges are 0.05 m: raising only the nodes that fall inside such a
    footprint left **295 one-node spikes** - a raised node with every neighbour low,
    which no water is stopped by and which the propagation step diverges on - and
    punched two 1.5 m holes clean through a wall where a node happened to miss it.

    Raising every node of every element the footprint crosses is the fix, and it is
    the right criterion rather than a safety margin: flow in a P1 element passes
    *through the element*, so an element is only blocked when all three of its nodes
    stand on the wall. It also makes the raised band continuous by construction, and
    it costs at most one element of width on each side.

    This is the same rule the OpenFOAM mesher already applies in plan, where a column
    is blanked when the solid intersects its cell square rather than its center.
    """
    import shapely

    inside = _inside(polygon, xy)
    tri_xy = xy[triangles]                                   # (NELEM, 3, 2)
    # cheap bbox filter first: a shapely intersects over every element is wasteful
    # when a footprint covers a fraction of a percent of the mesh
    xmin, ymin, xmax, ymax = polygon.bounds
    near = ((tri_xy[:, :, 0].max(axis=1) >= xmin) & (tri_xy[:, :, 0].min(axis=1) <= xmax)
            & (tri_xy[:, :, 1].max(axis=1) >= ymin)
            & (tri_xy[:, :, 1].min(axis=1) <= ymax))
    mask = inside.copy()
    cand = np.flatnonzero(near)
    # In chunks, because `shapely.polygons` materializes one GEOS polygon per
    # candidate and that is where both the time and the memory of this function go.
    # The bbox filter does not help the case that matters: a wall drawn diagonally
    # across the reach has a bbox covering the whole domain, so every element is a
    # candidate. Measured on inn-KB15 (680k elements): 366 ms and **411 MiB** for the
    # unchunked construction, against 234 ms for the intersects itself. Chunking
    # leaves the result and the runtime alone and caps the allocation at the chunk,
    # so a mesh twice the size costs twice the time and the same memory.
    decided = np.zeros(cand.size, dtype=bool)      # per candidate, across chunks
    touched = np.zeros(cand.size, dtype=bool)
    for start in range(0, cand.size, _CROSSED_CHUNK):
        sl = slice(start, start + _CROSSED_CHUNK)
        part = cand[sl]
        cells = shapely.polygons(tri_xy[part])
        hit = shapely.intersects(polygon, cells)
        touched[sl] = hit
        if min_area > 0.0 and spine is not None and hit.any():
            # `structures.blanking_rule: area`: blank an element the footprint really
            # COVERS, or one the medial axis passes THROUGH. An element merely clipped
            # at a corner is neither, and leaving it open is what stops a narrow
            # opening losing half a cell on each side.
            #
            # The medial-axis clause is not decoration - the coverage test alone is
            # unsound and fails silently. A wall thinner than an element covers no
            # element by half, so nothing is blanked at all and the wall disappears:
            # a 0.20 m wall on a 1 m mesh blanks zero elements. Any path across a wall
            # must cross its medial axis, so blanking what the axis touches restores
            # the guarantee at every resolution.
            keep = np.flatnonzero(hit)
            covered = shapely.area(shapely.intersection(polygon, cells[keep]))
            enough = covered >= min_area * shapely.area(cells[keep])
            crossed = shapely.intersects(spine, cells[keep])
            # ...and any element the wall CUTS IN TWO, whatever its coverage. Water
            # would enter one piece and leave the other, so it is a crossing by
            # itself. The axis ought to catch these and mostly does, but a rasterised
            # outline makes the local clearance oscillate, which breaks the pruned
            # trunk into pieces and leaves gaps - measured on munich-vsf, 17 such
            # elements on stahlbeton-1 and 21 on stahlbeton-2, enough to revert six
            # of nine structures to `touch`. Testing for it directly is exact and
            # costs one difference per candidate.
            rest = shapely.difference(cells[keep], polygon)
            severed = shapely.get_num_geometries(rest) > 1
            hit[keep] = enough | crossed | severed
        decided[sl] = hit

    # ONE seal check per structure, over the whole candidate set. Doing it per chunk
    # checked partial data: an element blanked in another chunk reads as open here, so
    # a structure spanning a chunk boundary reported a leak that was an artifact of
    # where the boundary fell. It reverted 6 of munich-vsf's 9 structures that way.
    if min_area > 0.0 and spine is not None and decided.any():
        if _seal_fails(polygon, xy, triangles, decided, cand,
                       verify if verify is not None else spine):
            log.warning("  %s: blanking_rule 'area' would leave a path through this "
                        "structure on this mesh; using 'touch' for it", name)
            decided = touched
    mask[triangles[cand[decided]].ravel()] = True
    return mask


def solid_mask(structures: list[Structure], xy: np.ndarray, *,
               triangles: np.ndarray | None = None,
               min_area: float = 0.0) -> np.ndarray:
    """Points that fall inside a ``solid`` structure and must leave the domain.

    Pass *triangles* to use the element rule of :func:`_crossed`, which is what the
    bed raise uses. The two must agree: a node whose bed was lifted onto a crest but
    which still counts as open water is exactly the inconsistency that perches water
    on a wall or prescribes a discharge onto one.
    """
    mask = np.zeros(len(xy), dtype=bool)
    report = _new_report()
    for structure in structures:
        if structure.mode == SOLID:
            mask |= _one(structure, xy, triangles, min_area, report)
    _log_report(report)
    return mask


def covered_mask(structures: list[Structure], xy: np.ndarray, *,
                 triangles: np.ndarray | None = None,
                 min_area: float = 0.0) -> np.ndarray:
    """Points any structure covers, whatever its mode.

    Every structure raises the bed where it stands, so this is the set of nodes whose
    bed is a crest rather than the terrain - the nodes a uniform-depth initial seed
    must not wet. A bridge deck, a culvert drawn as a line and a pier represented by its
    drag raise nothing.
    """
    mask = np.zeros(len(xy), dtype=bool)
    report = _new_report()
    for structure in structures:
        if structure.mode in (CEILING, PIPE) or structure.is_drag:
            continue
        mask |= _one(structure, xy, triangles, min_area, report)
    _log_report(report)
    return mask


def blanking_area(cfg) -> float:
    """``structures.blanking_area`` when the ``area`` rule is chosen, else 0.

    One place, so the bed raise, the boundary classification and the dry-start plug
    cannot disagree about which elements a wall stands on - an inconsistency there
    perches water on a wall or prescribes a discharge onto one.
    """
    sc = getattr(cfg, "structures", None)
    if sc is None or getattr(sc, "blanking_rule", "touch") != "area":
        return 0.0
    return float(getattr(sc, "blanking_area", 0.5))


def apply_to_bed(structures: list[Structure], xy: np.ndarray,
                 bed: np.ndarray, *,
                 triangles: np.ndarray | None = None,
                 min_area: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
    """Raise *bed* to every ``overflow`` structure's crest.

    Returns ``(bed, touched)``. The bed is only ever raised, never lowered
    (``maximum``): a structure adds material to the terrain, and a crest digitized
    slightly below the surveyed ground should not carve a trench through it.

    Pass *triangles* - the ``(NELEM, 3)`` connectivity - to raise by element rather
    than by node, which is what a structure narrower than an element needs; see
    :func:`_crossed`. Without it the node test is used, and a thin wall leaks.
    """
    bed = np.array(bed, dtype=float, copy=True)
    touched = np.zeros(len(bed), dtype=bool)
    report = _new_report()
    for structure in structures:
        if structure.mode != OVERFLOW:
            continue
        inside = _one(structure, xy, triangles, min_area, report)
        if not inside.any():
            log.warning("structure %s covers no mesh point - is it inside the ROI, "
                        "and is the layer in the project CRS?", structure.name)
            continue
        if structure.describes_level_crest:
            crest = float(structure.crest)
        else:
            # a height is "above the local ground", so the crest follows the terrain
            crest = bed[inside] + float(structure.height)
        raised = np.maximum(bed[inside], crest)
        gain = float(np.max(raised - bed[inside])) if inside.any() else 0.0
        bed[inside] = raised
        touched |= inside
        log.info("  %s: raised %d points, up to +%.3f m", structure.name,
                 int(inside.sum()), gain)
    _log_report(report)
    return bed, touched


def solid_footprint(structures: list[Structure]):
    """Union of the ``solid`` footprints, or ``None`` when there are none."""
    solids = [s.polygon for s in structures if s.mode == SOLID]
    if not solids:
        return None
    from shapely.ops import unary_union

    return unary_union(solids)


def depth_averaged_solids(structures: list[Structure]) -> list[Structure]:
    """The structures without the parts of a bridge that a depth-averaged model does not treat as a solid: a pier acts by its drag, and an abutment whose top is known can be overtopped."""
    return [s for s in structures
            if not s.is_drag and not (s.kind == ABUTMENT and s.z_high is not None)]


def report(structures: list[Structure]) -> list[str]:
    """Printable summary for a build report."""
    if not structures:
        return []
    solid = sum(1 for s in structures if s.mode == SOLID)
    decks = sum(1 for s in structures if s.mode == CEILING)
    pipes = sum(1 for s in structures if s.mode == PIPE)
    overflow = len(structures) - solid - decks - pipes
    out = [f"structures: {len(structures)} ({overflow} overflow, {solid} solid"
           + (f", {decks} deck" if decks else "")
           + (f", {pipes} culvert" if pipes else "") + ")"]
    out += [f"    {s.summary()}" for s in structures]
    return out
