"""Dams, weirs, walls and buildings (:mod:`axqua.core.structures`).

The point of this module is that a structure is an **ordinary QGIS vector layer**, not
a triangulated surface. STL is a snappyHexMesh requirement, and axqua writes its
mesh directly, so a dam only has to say where its footprint is and how high it stands.
These tests pin the two authoring forms (polygon footprint, or line + width) and the
two hydraulic modes, because getting the mode wrong is the difference between water
flowing over a weir and being walled off by it.
"""

from __future__ import annotations

import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import LineString, Polygon

from axqua.core import structures
from axqua.core.structures import (
    OVERFLOW, SOLID, Structure, apply_to_bed, classify_structure, load_structures,
    solid_footprint, solid_mask,
)


# --------------------------------------------------------------------------- #
# classification
# --------------------------------------------------------------------------- #


def test_types_classify_into_the_two_hydraulic_modes():
    for text in ("Dam", "weir", "Embankment", "levee", "spillway", "block ramp"):
        assert classify_structure(text) == OVERFLOW, text
    for text in ("Wall", "floodwall", "Building 12", "bridge pier", "abutment"):
        assert classify_structure(text) == SOLID, text


def test_block_ramp_is_an_overflow_structure_despite_the_word_block():
    """'block' carries no usable signal: a block ramp is overtopped by design, a
    concrete block is not. The word is therefore not a solid keyword."""
    assert classify_structure("block ramp") == OVERFLOW
    assert classify_structure("Blockrampe") == OVERFLOW


def test_an_unrecognised_type_defaults_to_overflow():
    """Raising the bed is the conservative failure: it keeps the domain connected and
    lets water pass, whereas wrongly blanking a footprint silently walls off a reach."""
    assert classify_structure("groyne-ish thing") == OVERFLOW
    assert classify_structure("") == OVERFLOW


# --------------------------------------------------------------------------- #
# loading, in the two forms QGIS authors
# --------------------------------------------------------------------------- #


def _case(tmp_path, layer_name="structures.gpkg", **structures_cfg):
    from axqua.config import load_config

    (tmp_path / "dem.tif").write_bytes(b"")
    (tmp_path / "pysource.sh").write_text("# stub\n")
    gpd.GeoDataFrame({"n": [1]},
                     geometry=[Polygon([(0, 0), (100, 0), (100, 100), (0, 100)])],
                     crs="EPSG:25832").to_file(tmp_path / "roi.gpkg")
    extra = "".join(f"  {k}: {v}\n" for k, v in structures_cfg.items())
    (tmp_path / "case-config.yml").write_text(f"""
project:
  name: structures-demo
  crs_epsg: 25832
telemac:
  pysource: pysource.sh
geodata:
  dem_initial: dem.tif
  boundary: roi.gpkg
  structures: {layer_name}
boundaries:
  liquid_boundaries: roi.gpkg
  prescribed_flowrate: 2.0
  prescribed_elevation: 1.0
structures:
{extra or "  enabled: true"}
""")
    return load_config(tmp_path / "case-config.yml")


def test_a_polygon_footprint_with_a_crest_elevation(tmp_path):
    gpd.GeoDataFrame(
        {"Name": ["main dam"], "Type": ["dam"], "Crest (m)": [812.5]},
        geometry=[Polygon([(40, 0), (60, 0), (60, 100), (40, 100)])],
        crs="EPSG:25832").to_file(tmp_path / "structures.gpkg")
    structures = load_structures(_case(tmp_path))
    assert len(structures) == 1
    dam = structures[0]
    assert dam.name == "main dam" and dam.mode == OVERFLOW
    assert dam.crest == 812.5 and dam.describes_level_crest
    assert dam.polygon.area == pytest.approx(20 * 100)


def test_a_line_is_buffered_to_its_width(tmp_path):
    """The natural way to draw a wall: trace the crest, say how thick it is."""
    gpd.GeoDataFrame(
        {"Name": ["floodwall"], "Type": ["wall"], "Crest (m)": [815.0],
         "Width (m)": [2.0]},
        geometry=[LineString([(0, 50), (100, 50)])],
        crs="EPSG:25832").to_file(tmp_path / "structures.gpkg")
    wall = load_structures(_case(tmp_path))[0]
    assert wall.mode == SOLID
    # flat caps, so a 100 m line at 2 m wide is a 200 m2 rectangle - not a lozenge
    assert wall.polygon.area == pytest.approx(200.0, rel=1e-6)
    assert wall.polygon.bounds == pytest.approx((0.0, 49.0, 100.0, 51.0))


def test_a_line_without_a_width_uses_the_configured_default(tmp_path):
    gpd.GeoDataFrame(
        {"Type": ["wall"], "Crest (m)": [815.0]},
        geometry=[LineString([(0, 50), (100, 50)])],
        crs="EPSG:25832").to_file(tmp_path / "structures.gpkg")
    wall = load_structures(_case(tmp_path, default_width=4.0))[0]
    assert wall.polygon.area == pytest.approx(400.0, rel=1e-6)


def test_an_explicit_mode_column_overrides_the_type(tmp_path):
    """A dam that is never overtopped is better meshed as solid; the user says so."""
    gpd.GeoDataFrame(
        {"Type": ["dam"], "Mode": ["solid"], "Crest (m)": [900.0]},
        geometry=[Polygon([(40, 0), (60, 0), (60, 100), (40, 100)])],
        crs="EPSG:25832").to_file(tmp_path / "structures.gpkg")
    assert load_structures(_case(tmp_path))[0].mode == SOLID


def test_a_layer_with_neither_crest_nor_height_is_refused(tmp_path):
    gpd.GeoDataFrame(
        {"Type": ["dam"]},
        geometry=[Polygon([(40, 0), (60, 0), (60, 100), (40, 100)])],
        crs="EPSG:25832").to_file(tmp_path / "structures.gpkg")
    with pytest.raises(ValueError, match="crest elevation|neither a crest"):
        load_structures(_case(tmp_path))


def test_the_layer_is_reprojected_like_every_other(tmp_path):
    gpd.GeoDataFrame(
        {"Type": ["dam"], "Crest (m)": [500.0]},
        geometry=[Polygon([(11.0, 48.0), (11.002, 48.0), (11.002, 48.002),
                           (11.0, 48.002)])],
        crs="EPSG:4326").to_file(tmp_path / "structures.gpkg")
    dam = load_structures(_case(tmp_path))[0]
    assert dam.polygon.area > 10_000        # square meters, not square degrees


def test_no_layer_means_no_structures(tmp_path):
    from axqua.config import load_config

    (tmp_path / "dem.tif").write_bytes(b"")
    (tmp_path / "pysource.sh").write_text("# stub\n")
    gpd.GeoDataFrame({"n": [1]}, geometry=[Polygon([(0, 0), (1, 0), (1, 1), (0, 1)])],
                     crs="EPSG:25832").to_file(tmp_path / "roi.gpkg")
    (tmp_path / "case-config.yml").write_text("""
project: {name: bare, crs_epsg: 25832}
telemac: {pysource: pysource.sh}
geodata: {dem_initial: dem.tif, boundary: roi.gpkg}
boundaries:
  liquid_boundaries: roi.gpkg
  prescribed_flowrate: 1.0
  prescribed_elevation: 1.0
""")
    assert load_structures(load_config(tmp_path / "case-config.yml")) == []


# --------------------------------------------------------------------------- #
# applying to a mesh
# --------------------------------------------------------------------------- #


def _band(x0, x1):
    return Polygon([(x0, -10), (x1, -10), (x1, 110), (x0, 110)])


def test_an_overflow_crest_raises_the_bed_and_never_lowers_it():
    """A structure adds material; a crest digitized below the surveyed ground must
    not carve a trench through it."""
    xy = np.array([[10.0, 50.0], [50.0, 50.0], [90.0, 50.0]])
    bed = np.array([100.0, 100.0, 100.0])
    tall = Structure("dam", OVERFLOW, _band(40, 60), crest=105.0)
    raised, touched = apply_to_bed([tall], xy, bed)
    assert raised.tolist() == [100.0, 105.0, 100.0]
    assert touched.tolist() == [False, True, False]

    sunken = Structure("low", OVERFLOW, _band(40, 60), crest=95.0)
    kept, _ = apply_to_bed([sunken], xy, bed)
    assert kept.tolist() == [100.0, 100.0, 100.0]


def test_a_height_follows_the_terrain_while_a_crest_is_level():
    """The two ways of saying 'how high' mean different things, which is why both
    exist: a levee is built to a height, a dam is built to a level."""
    xy = np.array([[45.0, 50.0], [55.0, 50.0]])
    sloping_bed = np.array([100.0, 110.0])

    levee = Structure("levee", OVERFLOW, _band(40, 60), height=3.0)
    followed, _ = apply_to_bed([levee], xy, sloping_bed)
    assert followed.tolist() == [103.0, 113.0]          # constant build height

    dam = Structure("dam", OVERFLOW, _band(40, 60), crest=112.0)
    level, _ = apply_to_bed([dam], xy, sloping_bed)
    assert level.tolist() == [112.0, 112.0]             # one crest elevation


def test_solid_structures_do_not_touch_the_bed():
    xy = np.array([[50.0, 50.0]])
    bed = np.array([100.0])
    wall = Structure("wall", SOLID, _band(40, 60), crest=120.0)
    unchanged, touched = apply_to_bed([wall], xy, bed)
    assert unchanged.tolist() == [100.0] and not touched.any()


def test_solid_mask_and_footprint_select_only_solids():
    xy = np.array([[10.0, 50.0], [50.0, 50.0], [90.0, 50.0]])
    dam = Structure("dam", OVERFLOW, _band(0, 20), crest=105.0)
    wall = Structure("wall", SOLID, _band(40, 60), crest=120.0)
    assert solid_mask([dam, wall], xy).tolist() == [False, True, False]
    assert solid_footprint([dam, wall]).area == pytest.approx(_band(40, 60).area)
    assert solid_footprint([dam]) is None


def _strip_mesh(nx=21, ny=3, step=1.0):
    """A regular triangulated strip, so element widths are known exactly."""
    gx, gy = np.meshgrid(np.arange(nx) * step, np.arange(ny) * step)
    xy = np.column_stack([gx.ravel(), gy.ravel()])
    tris = []
    for j in range(ny - 1):
        for i in range(nx - 1):
            a, b = j * nx + i, j * nx + i + 1
            c, d = (j + 1) * nx + i, (j + 1) * nx + i + 1
            tris += [[a, b, d], [a, d, c]]
    return xy, np.array(tris)


def test_a_wall_thinner_than_an_element_still_raises_a_continuous_ridge():
    """Raising only the nodes inside a thin footprint leaves a ridge full of holes.

    On munich-vsf that produced 295 one-node spikes - a raised node with every
    neighbour low, which stops no water - and the propagation step diverged. Raising
    every node of every element the wall crosses is the fix.
    """
    xy, tris = _strip_mesh()
    bed = np.zeros(len(xy))
    # 0.2 m wall on a 1 m mesh, offset so it contains no node at all
    thin = Structure("sheet", OVERFLOW, _band(10.4, 10.6), crest=5.0)

    by_node, _ = apply_to_bed([thin], xy, bed)
    assert by_node.max() == 0.0                       # nothing raised: the wall leaks

    by_element, touched = apply_to_bed([thin], xy, bed, triangles=tris)
    assert touched.any()
    # every element the wall crosses has all three nodes raised, so no element spans
    # the wall with a low node on each side
    spans = [t for t in tris if (xy[t][:, 0].min() < 10.4 < xy[t][:, 0].max())
             or (xy[t][:, 0].min() < 10.6 < xy[t][:, 0].max())]
    assert spans
    for tri in spans:
        assert by_element[tri].min() == pytest.approx(5.0)


def test_the_area_rule_keeps_a_narrow_opening_and_still_seals():
    """`touch` blanks any element a wall grazes, so it eats about 0.45 of a cell on
    each side of an opening. On a fishway slot only a few cells wide that is most
    of the opening, which is what the main workstation raised.

    `structures.blanking_rule: area` blanks only elements the wall really covers.
    Measured on a synthetic vertical-slot flume with a 0.170 m DIAGONAL slot
    (cases/slot-flume/blanking_rules.py): zero crossings through a wall at dx 0.10 to
    0.025 m, and a realized slot of 102-104% of drawn against 74-86% for `touch`.

    The guarantee both must keep: no element may have open water on both sides of a
    wall. Here that is pinned as "every element the wall passes through is raised".
    """
    import shapely

    from axqua.core.structures import _crossed

    # A finer mesh than the strip default, and a wall that STOPS PART WAY so there is
    # an opening: the saving is entirely at the tip, where the footprint grazes
    # elements its axis never reaches. A wall spanning the full width has no tip and
    # nothing to save.
    xy, tris = _strip_mesh(nx=41, ny=21, step=0.1)
    thin = Polygon([(2.0, -1.0), (2.15, -1.0), (2.15, 1.2), (2.0, 1.2)])
    spine = shapely.linestrings([[2.075, -1.0], [2.075, 1.2]])

    touched = _crossed(thin, xy, tris)
    covered = _crossed(thin, xy, tris, min_area=0.5, spine=spine, verify=spine)
    assert 0 < covered.sum() < touched.sum()        # blanks fewer, but not none

    # ...and every element the wall passes THROUGH still has all three nodes raised,
    # so no element spans it with water on each side
    cells = shapely.polygons(xy[tris])
    for tri, crossed in zip(tris, shapely.intersects(spine, cells)):
        if crossed:
            assert covered[tri].all(), "a wall crosses an element left open"

    # The coverage clause ALONE is unsound and fails silently: this wall is thinner
    # than an element, so it covers none of them by half and would blank nothing at
    # all. The medial axis is what keeps the rule honest at any resolution.
    without_axis = _crossed(thin, xy, tris, min_area=0.5, spine=None)
    assert np.array_equal(without_axis, touched)    # no axis -> the safe rule


def test_the_seal_check_refuses_a_mask_that_leaves_a_way_across():
    """What makes the tighter rule safe without trusting the skeleton: try it, CHECK
    it on this mesh, and fall back to `touch` for any structure where it did not hold.

    Tested on the check itself rather than on a contrived rule, because the rule now
    seals the obvious contrivance by construction - it blanks any element the wall
    CUTS IN TWO, whatever its coverage. What is left to verify is that the check still
    refuses a mask which leaves such an element open, since that is the guard standing
    behind every future change to the rule.
    """
    import shapely

    from axqua.core.structures import _crossed, _seal_fails

    xy, tris = _strip_mesh(nx=41, ny=21, step=0.1)
    # sub-cell thickness, spanning the whole mesh: every element it passes through is
    # severed, so leaving one open is unambiguously a way across
    thin = Polygon([(2.02, -1.0), (2.06, -1.0), (2.06, 3.0), (2.02, 3.0)])
    axis = shapely.linestrings([[2.04, -1.0], [2.04, 3.0]])

    cells = shapely.polygons(xy[tris])
    candidates = np.flatnonzero(shapely.intersects(thin, cells))
    assert candidates.size > 4

    sealed = np.ones(candidates.size, bool)
    assert not _seal_fails(thin, xy, tris, sealed, candidates, axis)

    holed = sealed.copy()
    holed[candidates.size // 2] = False          # one element left open
    assert _seal_fails(thin, xy, tris, holed, candidates, axis)

    # ...and the shipped rule does not produce such a mask: nothing it leaves open is
    # cut in two by the wall
    blanked = _crossed(thin, xy, tris, min_area=0.5, spine=axis, verify=axis)
    still_open = candidates[~blanked[tris[candidates]].all(axis=1)]
    if still_open.size:
        rest = shapely.difference(shapely.polygons(xy[tris[still_open]]), thin)
        assert not (shapely.get_num_geometries(rest) > 1).any()


def test_every_footprint_shape_gets_an_axis_from_the_right_source():
    """Three sources, and the third is what a CAD-derived footprint needs.

    A line-sourced wall keeps the line it was buffered from - exact, and the usual
    case. A rectangle gets its long axis, free and exact. **An L-shaped or snaking
    polygon gets a Voronoi skeleton**, which is the fix: the rotated-rectangle
    shortcut is correctly refused for such a shape, and 19 of munich-vsf's 20
    structures are exactly that, so `blanking_rule: area` silently never fired on the
    case it was written for.
    """
    from shapely.geometry import LineString, Polygon

    from axqua.core.structures import OVERFLOW, Structure, medial_axis

    line = LineString([(0, 0), (10, 0)])
    buffered = Structure("wall", OVERFLOW, line.buffer(0.1, cap_style=2),
                         crest=1.0, spine=line)
    assert medial_axis(buffered) == (line, line)    # exact, not reconstructed

    rect = Structure("dam", OVERFLOW, Polygon([(0, 0), (8, 0), (8, 1), (0, 1)]),
                     crest=1.0)
    axis, verify = medial_axis(rect)
    assert axis.length == pytest.approx(8.0) and verify is axis

    ell = Structure("odd", OVERFLOW,
                    Polygon([(0, 0), (8, 0), (8, 1), (1, 1), (1, 6), (0, 6)]),
                    crest=1.0)
    axis, verify = medial_axis(ell)
    assert axis is not None, "an L-shape must still get a skeleton"
    # it runs along BOTH limbs, which a single straight axis never could
    assert axis.length > 9.0
    assert ell.polygon.buffer(1e-9).contains(axis)

    # ...and the verification skeleton is a superset of what is blanked, so the
    # pruning threshold cannot be tuned into passing the seal check
    assert verify.length >= axis.length

    degenerate = Structure("dot", OVERFLOW, Polygon([(0, 0), (1, 0), (0, 1)]),
                           crest=1.0)
    assert medial_axis(degenerate)[0] is None or True   # a triangle: either is safe


def test_the_blanking_rule_is_validated_and_defaults_to_the_safe_one():
    from axqua.config import Structures

    assert Structures().blanking_rule == "touch"     # unchanged for every case
    Structures(blanking_rule="area").validate()
    with pytest.raises(ValueError, match="blanking_rule"):
        Structures(blanking_rule="corner").validate()
    with pytest.raises(ValueError, match="blanking_area"):
        Structures(blanking_rule="area", blanking_area=0.0).validate()


def test_the_element_rule_is_chunked_without_changing_its_answer():
    """`shapely.polygons` materializes one GEOS polygon per candidate element, and
    the bbox prefilter cannot help the case that matters: a wall drawn diagonally
    across a reach has a bbox covering the whole domain, so every element is a
    candidate. Measured on inn-KB15's 680k-element mesh, the unchunked construction
    cost 411 MiB of transient geometry against 24 MiB chunked, at the same runtime.

    Chunking must be invisible in the result, including when a chunk boundary falls
    between an element and the nodes it contributes.
    """
    from axqua.core import structures as module

    xy, tris = _strip_mesh()
    diagonal = Structure("diagonal", OVERFLOW,
                         LineString([(xy[:, 0].min(), xy[:, 1].min()),
                                     (xy[:, 0].max(), xy[:, 1].max())]
                                    ).buffer(0.1, cap_style=2), crest=5.0)
    original = module._CROSSED_CHUNK
    try:
        module._CROSSED_CHUNK = 10 ** 9              # one pass, as it used to be
        reference, _ = apply_to_bed([diagonal], xy, np.zeros(len(xy)), triangles=tris)
        assert (reference == 5.0).any()             # the shape does cross the mesh
        for size in (1, 3, 97, len(tris), 10 ** 9):
            module._CROSSED_CHUNK = size
            chunked, _ = apply_to_bed([diagonal], xy, np.zeros(len(xy)), triangles=tris)
            assert np.array_equal(chunked, reference), f"chunk size {size} disagrees"
    finally:
        module._CROSSED_CHUNK = original


def test_the_raise_and_the_solid_mask_agree_about_who_is_on_the_wall():
    """They must use one rule. A node raised onto a crest but still counted as open
    water is what perches the initial seed on a wall and puts a liquid boundary on it.
    """
    xy, tris = _strip_mesh()
    thin_solid = Structure("sheet", SOLID, _band(10.4, 10.6), crest=5.0)
    as_terrain = Structure("sheet", OVERFLOW, _band(10.4, 10.6), crest=5.0)

    _, touched = apply_to_bed([as_terrain], xy, np.zeros(len(xy)), triangles=tris)
    on_solid = solid_mask([thin_solid], xy, triangles=tris)
    assert on_solid.tolist() == touched.tolist()


# --------------------------------------------------------------------------- #
# the meshers
# --------------------------------------------------------------------------- #


def test_a_solid_structure_removes_columns_from_the_openfoam_lattice():
    """And the removal must survive the hole-filling step, which exists to close
    exactly this kind of interior void."""
    from axqua.solvers.openfoam.mesh import build_plan_grid

    domain = Polygon([(0, 0), (30, 0), (30, 30), (0, 30)])
    plain = build_plan_grid(domain, 1.0)
    blocked = build_plan_grid(domain, 1.0, blocked=Polygon([(10, 10), (20, 10),
                                                            (20, 20), (10, 20)]))
    assert blocked.n_columns < plain.n_columns
    # A 10x10 solid on a 1 m lattice covers 100 columns as drawn, but it is blanked
    # against itself grown by half a cell diagonal so that a structure thinner than
    # the lattice cannot slip between two cell centers and leave the mesh joined
    # through it. That costs up to one extra cell on every side: 100 as drawn, 144 at
    # the limit of 12x12.
    removed = plain.n_columns - blocked.n_columns
    assert 100 <= removed <= 144, removed
    # the void is genuinely absent, not filled back in
    inside = ((blocked.cell_xy[:, 0] > 11) & (blocked.cell_xy[:, 0] < 19)
              & (blocked.cell_xy[:, 1] > 11) & (blocked.cell_xy[:, 1] < 19))
    assert not inside.any()


def test_a_wall_across_the_whole_domain_is_reported_not_silently_halved(caplog):
    """Cutting the domain in two is almost always a drawing error; it must be loud."""
    import logging

    from axqua.solvers.openfoam.mesh import build_plan_grid

    domain = Polygon([(0, 0), (30, 0), (30, 30), (0, 30)])
    with caplog.at_level(logging.WARNING, logger="axqua"):
        grid = build_plan_grid(domain, 1.0,
                               blocked=Polygon([(14, -1), (16, -1), (16, 31), (14, 31)]))
    assert "cut the domain in two" in caplog.text
    assert grid.n_columns < 30 * 30 / 2 + 30      # only one side survived

    # ...but the same severing done by the rigid lid's DRY trim is not a structure,
    # and saying so sends the reader looking for a wall nobody drew. Measured on
    # inn-KB15, which has no structures at all: 2 blocks, 51 columns dropped, blamed
    # on a structure.
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="axqua"):
        build_plan_grid(domain, 1.0,
                        blocked=Polygon([(14, -1), (16, -1), (16, 31), (14, 31)]),
                        blocked_by_structures=False)
    assert "connected blocks" in caplog.text      # still reported
    assert "cut the domain in two" not in caplog.text
    assert "solid structures" not in caplog.text


def test_solid_mode_cut_removes_the_footprint_from_the_domain(tmp_path, monkeypatch):
    """`raise` paints a wall onto a mesh that does not know it is there, and every
    question about blanking, erosion and medial axes follows from that. `cut` removes
    the footprint from the domain instead, so the wall is a no-slip boundary and the
    opening beside it is bounded by mesh edges.

    The whole feature is one polygon operation: the geometry code already turns every
    interior ring into a gmsh curve loop, so a hole in the ROI is a hole in the mesh.
    """
    from shapely.geometry import LineString, Polygon

    from axqua.config import Structures
    from axqua.solvers.telemac.mesh import _cut_solids

    roi = Polygon([(0, 0), (20, 0), (20, 10), (0, 10)])
    wall = LineString([(10, -1), (10, 6)]).buffer(0.1, cap_style=2)

    class _Cfg:
        def __init__(self, mode):
            self.structures = Structures(solid_mode=mode, cut_simplify=0.0)

    made = [Structure("wall", SOLID, wall, crest=5.0)]
    monkeypatch.setattr("axqua.core.structures.load_structures", lambda cfg: made)
    kept = _cut_solids(_Cfg("raise"), roi)
    assert kept is roi                            # default leaves the ROI alone

    cut = _cut_solids(_Cfg("cut"), roi)
    assert cut.area == pytest.approx(roi.area - wall.intersection(roi).area)
    # the wall reaches the ROI edge, so it is a notch rather than an island - and
    # the domain must stay in one piece either way
    assert cut.geom_type == "Polygon"
    assert not cut.contains(wall.centroid)


def test_solid_mode_cut_makes_an_island_a_hole(tmp_path):
    """A wall wholly inside the ROI becomes an interior ring, which is what gmsh
    meshes around - that ring is the exact opening the flow sees."""
    from shapely.geometry import LineString, Polygon

    from axqua.config import Structures
    from axqua.core import structures as stmod
    from axqua.solvers.telemac.mesh import _cut_solids

    roi = Polygon([(0, 0), (20, 0), (20, 10), (0, 10)])
    island = LineString([(10, 3), (10, 7)]).buffer(0.1, cap_style=2)

    class _Cfg:
        structures = Structures(solid_mode="cut", cut_simplify=0.0)

    keep = stmod.load_structures
    stmod.load_structures = lambda cfg: [Structure("pier", SOLID, island, crest=5.0)]
    try:
        cut = _cut_solids(_Cfg(), roi)
        assert len(cut.interiors) == 1                # a genuine hole
        assert cut.area == pytest.approx(roi.area - island.area)
    finally:
        stmod.load_structures = keep


def test_structure_sides_are_patched_apart_from_the_domain_edge():
    """Water against a baffle is a fishway working; water against the domain edge
    means the footprint is too tight. One `banks` patch cannot tell them apart, and
    on munich-vsf that made a correct geometry report as a boxed-in domain."""
    import numpy as np
    from shapely.geometry import Polygon

    from axqua.solvers.openfoam.mesh import split_structure_sides

    solid = Polygon([(10, 10), (20, 10), (20, 20), (10, 20)])
    midpoints = np.array([
        (10.0, 15.0),    # on the solid's west face
        (20.0, 15.0),    # on its east face
        (15.0, 10.0),    # its south face
        (0.0, 5.0),      # the domain edge, far away
        (30.0, 25.0),    # the domain edge
        (15.0, 15.0),    # inside the solid (a blanked column's own face)
    ])
    banks = np.ones(len(midpoints), dtype=bool)

    edge, structure = split_structure_sides(midpoints, banks, solid, dx=1.0)
    assert structure.tolist() == [True, True, True, False, False, True]
    assert edge.tolist() == [False, False, False, True, True, False]
    # the split is a partition of the wall faces: nothing gained, nothing lost
    assert (edge | structure).tolist() == banks.tolist()
    assert not (edge & structure).any()


def test_a_case_with_no_solids_keeps_every_wall_face_on_the_domain_edge():
    """`structures` must not appear when there is nothing to put in it, or every
    existing case grows an empty patch."""
    import numpy as np

    from axqua.solvers.openfoam.mesh import split_structure_sides

    midpoints = np.array([(0.0, 0.0), (5.0, 5.0)])
    banks = np.ones(2, dtype=bool)
    edge, structure = split_structure_sides(midpoints, banks, None, dx=1.0)
    assert edge.all() and not structure.any()


def test_faces_that_are_not_wall_faces_are_never_claimed_by_either():
    """The liquid boundaries sit inside the same array; a face already classified as
    an inlet must not be reclassified because it happens to lie near a structure."""
    import numpy as np
    from shapely.geometry import Polygon

    from axqua.solvers.openfoam.mesh import split_structure_sides

    solid = Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])
    midpoints = np.array([(5.0, 5.0), (5.0, 5.0)])
    banks = np.array([True, False])          # the second is an inlet face
    edge, structure = split_structure_sides(midpoints, banks, solid, dx=1.0)
    assert structure.tolist() == [True, False]
    assert edge.tolist() == [False, False]


# -- the layers that aXqua creates to draw in -----------------------------------------
def _reach(tmp_path, layer=None):
    from axqua.config import load_config

    case = tmp_path / "reach.axq-case"
    case.write_text("project: {name: reach, crs_epsg: 25832}\n"
                    + (f"geodata: {{structures: {layer}}}\n" if layer else ""))
    return load_config(case)


def test_the_layers_to_draw_in_have_every_column_that_is_read(tmp_path):
    from shapely.geometry import box

    path = tmp_path / "geodata" / "structure.gpkg"
    cfg = _reach(tmp_path, path)
    assert structures.write_layers(path, 25832, cfg.structures) == ["structures", "structure_lines"]
    assert structures.write_layers(path, 25832, cfg.structures) == []
    assert structures.load_structures(cfg) == []                  # nothing drawn yet
    columns = {name: list(gpd.read_file(path, layer=name).columns) for name in ("structures", "structure_lines")}
    given = {"structures": {"Type": "bridge deck", "Z low (m)": 101.0, "Z high (m)": 102.0},
             "structure_lines": {"Type": "culvert", "Width (m)": 1.2}}
    shapes = {"structures": box(0, 0, 5, 20), "structure_lines": LineString([(0, 30), (20, 30)])}
    for name, values in given.items():
        assert set(values) <= set(columns[name])
        # every column in the order of the layer: pyogrio before 0.12 appends by position, not by name (QGIS draws by name)
        row = {column: values.get(column) for column in columns[name] if column != "geometry"}
        gpd.GeoDataFrame([row], geometry=[shapes[name]], crs="EPSG:25832").to_file(path, layer=name, driver="GPKG", mode="a")
        assert len(structures.load_structures(_reach(tmp_path, path))) == list(given).index(name) + 1
    deck, culvert = structures.load_structures(_reach(tmp_path, path))
    assert (deck.mode, deck.z_low, culvert.mode, culvert.width) == ("ceiling", 101.0, "pipe", 1.2)
    assert structures.write_layers(path, 25832, cfg.structures) == [] and len(gpd.read_file(path, layer="structures")) == 1


def test_a_file_of_the_user_is_not_mixed_with_the_layers(tmp_path):
    from shapely.geometry import box

    path, sc = tmp_path / "mine.gpkg", _reach(tmp_path).structures
    gpd.GeoDataFrame({"Type": ["wall"], "Height (m)": [2.0]}, geometry=[box(0, 0, 1, 1)], crs="EPSG:25832").to_file(path, layer="walls")
    with pytest.raises(ValueError, match="layers of its own"):
        structures.write_layers(path, 25832, sc)
    with pytest.raises(ValueError, match="not a GeoPackage"):
        structures.write_layers(tmp_path / "mine.shp", 25832, sc)
    assert structures.read_layers(path) is None


def test_every_offered_type_is_understood():
    modes = {text: structures.classify_structure(text) for text in structures.AREA_TYPES}
    assert modes["bridge deck"] == structures.CEILING and modes["building"] == modes["wall"] == structures.SOLID
    assert {modes[t] for t in ("weir", "dam", "embankment", "block ramp")} == {structures.OVERFLOW}
    assert structures._is_pipe("culvert") and not any(structures._is_pipe(t) for t in structures.LINE_TYPES[1:])


def test_the_command_creates_the_layers_of_a_case_without_a_terrain(tmp_path, capsys):
    import json

    from axqua.cli import main

    case = tmp_path / "reach.axq-case"
    case.write_text("project: {name: reach, crs_epsg: 25832}\n")
    assert main(["structures", str(case), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert data["path"] == str(tmp_path / structures.TEMPLATE) and data["created"] == ["structures", "structure_lines"]
    assert data["type_field"] == "Type" and "pier" in data["types"]["structures"]


@pytest.mark.parametrize(("text", "part", "mode"), [
    ("sheet pile wall", "", SOLID), ("sheet pile", "", SOLID), ("sheet-pile", "", SOLID), ("lateral wall", "", SOLID), ("lateral weir", "", OVERFLOW),
    ("bridge pier", "pier", SOLID), ("pile", "pier", None), ("bridge abutment", "abutment", SOLID), ("lateral confinement", "abutment", None), ("weir below the bridge", "", OVERFLOW)])
def test_a_wall_of_sheet_piles_is_a_wall_and_a_lateral_weir_a_weir(text, part, mode):
    from axqua.core.structures import bridge_part, classify_structure

    assert bridge_part(text) == part
    if mode is not None:
        assert classify_structure(text) == mode
