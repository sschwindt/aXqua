"""Bridges and culverts: the parts of a bridge in the structures layer, and their head loss in TELEMAC-2D."""

from __future__ import annotations

import re
from types import SimpleNamespace

import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import LineString, Point, box

from axqua.core import structures as st
from axqua.solvers.telemac import bridges, turbulence_fortran


def _layer(path, rows):
    names = sorted({k for r in rows for k in r if k != "geometry"})
    gpd.GeoDataFrame({n: [r.get(n) for r in rows] for n in names},
                     geometry=[r["geometry"] for r in rows], crs="EPSG:25832").to_file(path)


DECK = {"Name": "road", "Type": "bridge deck", "z-low": 102.0, "z-high": 102.8,
        "geometry": box(40, -1, 50, 21)}
LEFT = {"Name": "left", "Type": "Abutment", "z-high": 102.8, "geometry": box(40, -1, 50, 3)}
RIGHT = {"Name": "right", "Type": "lateral confinement", "z-high": 102.8, "geometry": box(40, 17, 50, 21)}
PIER = {"Name": "pier", "Type": "pier", "geometry": Point(45, 10).buffer(1.0)}


def _case(tmp_path, rows, extra=""):
    from axqua.config import load_config

    (tmp_path / "dem.tif").write_bytes(b"")
    (tmp_path / "pysource.sh").write_text("# stub\n")
    gpd.GeoDataFrame({"n": [1]}, geometry=[box(0, 0, 100, 20)], crs="EPSG:25832").to_file(tmp_path / "roi.gpkg")
    if rows:
        _layer(tmp_path / "structure.gpkg", rows)
    (tmp_path / "case-config.yml").write_text(f"""
project: {{name: bridge, crs_epsg: 25832}}
telemac: {{pysource: pysource.sh}}
geodata:
  dem_initial: dem.tif
  boundary: roi.gpkg
{'  structures: structure.gpkg' if rows else ''}
boundaries: {{liquid_boundaries: roi.gpkg, prescribed_flowrate: 60.0, prescribed_elevation: 102.0}}
{extra}
""")
    return load_config(tmp_path / "case-config.yml")


def _flume(cell=1.0, jitter=0.0):
    """A flat flume of 100 m by 20 m with its bed at 100 m a.s.l."""
    nx, ny = int(round(100 / cell)) + 1, int(round(20 / cell)) + 1
    x, y = (a.ravel() for a in np.meshgrid(np.linspace(0, 100, nx), np.linspace(0, 20, ny)))
    if jitter:
        inner = (x > 0) & (x < 100) & (y > 0) & (y < 20)
        rng = np.random.default_rng(1)
        x = x + inner * rng.uniform(-jitter, jitter, x.size) * cell
        y = y + inner * rng.uniform(-jitter, jitter, x.size) * cell
    i = (np.arange(ny - 1)[:, None] * nx + np.arange(nx - 1)).ravel()
    tri = np.vstack([np.c_[i, i + 1, i + nx + 1], np.c_[i, i + nx + 1, i + nx]])
    return SimpleNamespace(x=x, y=y, triangles=tri, bottom=np.full(x.size, 100.0))


# --------------------------------------------------------------------------- #
# the layer
# --------------------------------------------------------------------------- #


def test_the_parts_of_a_bridge_are_told_apart_by_the_type_text():
    for text, part in (("bridge deck", st.DECK), ("ceiling", st.DECK), ("Culvert", st.DECK), ("bridge", st.DECK),
                       ("bridge pier", st.PIER), ("Abutment", st.ABUTMENT), ("lateral confinement", st.ABUTMENT),
                       ("weir below the bridge", ""), ("dam", ""), ("wall", ""), ("", "")):
        assert st.bridge_part(text) == part, text
    assert st.classify_structure("bridge deck") == st.CEILING
    assert st.classify_structure("bridge pier") == st.SOLID, "a pier leaves the domain of a 3D mesh"


def test_a_bridge_is_read_with_the_columns_spelled_as_the_user_likes(tmp_path):
    deck, left, right, pier = st.load_structures(_case(tmp_path, [DECK, LEFT, RIGHT, PIER]))
    assert (deck.mode, deck.z_low, deck.z_high, deck.crest) == (st.CEILING, 102.0, 102.8, None)
    assert (left.kind, left.z_high, left.crest) == (st.ABUTMENT, 102.8, 102.8) and right.kind == st.ABUTMENT
    assert pier.is_drag and pier.crest is None
    assert "underside 102.000" in deck.summary() and "pier" in pier.summary()


def test_a_deck_needs_the_elevation_of_its_underside(tmp_path):
    with pytest.raises(ValueError, match="elevation of its underside"):
        st.load_structures(_case(tmp_path, [{**DECK, "z-low": None}]))
    with pytest.raises(ValueError, match="above its underside"):
        st.load_structures(_case(tmp_path, [{**DECK, "z-high": 101.0}]))


def test_a_deck_can_be_drawn_as_a_line_with_its_width(tmp_path):
    (deck,) = st.load_structures(_case(tmp_path, [{**DECK, "geometry": LineString([(45, -1), (45, 21)]), "Width (m)": 10.0}]))
    assert deck.polygon.area == pytest.approx(220.0)


def test_only_the_abutments_raise_the_bed(tmp_path):
    """The deck hangs above the bed, and a pier of 2 m must not block the whole width of the cells it touches."""
    from axqua.solvers.telemac.mesh import _burn_structures

    cfg, mesh = _case(tmp_path, [DECK, LEFT, RIGHT, PIER]), _flume()
    z = _burn_structures(cfg, mesh, mesh.bottom.copy())
    raised = z > 100.0
    assert raised.any() and set(np.unique(z[raised])) == {102.8}, "to the top, without the freeboard of a wall"
    assert not raised[(mesh.y > 4.5) & (mesh.y < 15.5)].any()
    covered = st.covered_mask(st.load_structures(cfg), np.c_[mesh.x, mesh.y], triangles=mesh.triangles)
    assert np.array_equal(covered, raised)


def test_a_pier_with_a_mode_of_its_own_stays_a_solid(tmp_path):
    (pier,) = st.load_structures(_case(tmp_path, [{**PIER, "Mode": "solid", "Crest (m)": 103.0}]))
    assert not pier.is_drag


def test_the_drag_of_a_pier_follows_its_shape():
    assert st.pier_drag("circular") == 1.20 and st.pier_drag("Square nose") == 2.00
    assert st.pier_drag("semi-circular ends") == 1.33
    assert st.pier_drag("", Point(0, 0).buffer(1.0)) == 1.20
    assert st.pier_drag("", box(0, 0, 8, 1)) == 1.33


# --------------------------------------------------------------------------- #
# the formula
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("ratio, peak", [(2, 0.42), (4, 0.28), (6, 0.20)])
def test_the_loss_matches_the_cfd_of_submerged_decks(ratio, peak):
    """Collecutt et al. (2022), table 2: peak loss coefficients on the velocity in the open area, at a tailwater of 1.6 deck thicknesses above the underside."""
    thickness = 1.2
    opening, depth = ratio * thickness, ratio * thickness + np.arange(0.1, 5.0, 0.1) * thickness
    in_water = np.minimum(depth - opening, thickness)
    on_open_area = bridges.deck_loss(depth, opening, thickness, 0.8) * ((depth - in_water) / depth) ** 2
    assert on_open_area.max() == pytest.approx(peak, rel=0.07)
    assert (depth[on_open_area.argmax()] - opening) / thickness == pytest.approx(1.6, abs=0.11)


def test_a_closed_low_opening_is_the_orifice_equation():
    depth, opening, c = 20.0, 1.0, 0.8
    k = float(bridges.deck_loss(depth, opening, 1000.0, c))
    # dH = K U2/2g = (1/C2) (V_opening)2/2g in the limit of a small opening
    assert k * (opening / depth) ** 2 == pytest.approx(1 / c ** 2, rel=0.06)


def test_a_deck_above_the_water_costs_nothing():
    assert float(bridges.deck_loss(1.99, 2.0, 0.8, 0.8)) == 0.0
    assert 0.0 < float(bridges.deck_loss(2.02, 2.0, 0.8, 0.8)) < 1e-3, "and it starts without a jump"


def test_the_crest_coefficient_reduces_the_discharge_of_a_weir():
    """Critical flow at the crest: the energy head is 3 U2/2g, plus the loss K U2/2g."""
    for c in (0.85, 0.95):
        k = bridges.crest_loss(c)
        assert (3.0 / (3.0 + k)) ** 1.5 == pytest.approx(c)
    assert bridges.crest_loss(1.0) == 0.0


# --------------------------------------------------------------------------- #
# on a mesh
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("cell, jitter", [(0.5, 0.0), (1.0, 0.3), (2.5, 0.3), (12.0, 0.0)])
def test_the_head_loss_across_the_deck_does_not_depend_on_the_mesh(tmp_path, cell, jitter):
    """The sum of rate x length over a streamline is 1, whatever the cells: also with cells wider than the deck."""
    cfg, mesh = _case(tmp_path, [{**DECK, "geometry": box(40, -1, 50, 21)}]), _flume(cell, jitter)
    table = bridges.node_losses(cfg, mesh)
    rate = np.zeros(mesh.x.size)
    rate[table.node] = [v[0] for v in table.values]
    xy, tri = np.c_[mesh.x, mesh.y], mesh.triangles
    total = [bridges._transect_integral(xy[tri, 1], xy[tri, 0], rate[tri], y) for y in np.linspace(0.6, 19.4, 40)]
    assert np.mean(total) == pytest.approx(1.0, abs=0.04)
    assert np.std(total) < 0.12


def test_the_flow_direction_comes_from_the_abutments(tmp_path):
    """A culvert is longer along the flow than across it, so its own outline would mislead."""
    rows = [{**DECK, "geometry": box(30, 7, 70, 13)}, {**LEFT, "geometry": box(30, -1, 70, 7)}, {**RIGHT, "geometry": box(30, 13, 70, 21)}]
    cfg = _case(tmp_path, rows)
    structures = st.load_structures(cfg)
    direction, source = bridges.flow_direction(cfg, structures[0], structures)
    assert abs(direction[0]) == pytest.approx(1.0) and "abutments" in source


def test_the_force_of_a_pier_does_not_depend_on_the_mesh(tmp_path):
    """Summed over the nodes, the drag is CD D h U2/2 times the correction for the local velocity."""
    cfg = _case(tmp_path, [DECK, PIER])
    for cell in (0.5, 1.0, 4.0):
        mesh = _flume(cell)
        table = bridges.node_losses(cfg, mesh)
        pier = [(n, v) for n, k, v in zip(table.node, table.kind, table.values) if k == bridges.PIER_ROW]
        areas = bridges._node_areas(mesh.x, mesh.y, mesh.triangles)
        width = sum(v[0] * areas[n] for n, v in pier)
        assert 1.2 * 2.0 * 0.99 <= width <= 1.2 * 2.0 * 1.5
        assert all(v[2] == 102.0 for _, v in pier), "the column ends at the underside of the deck"


def test_a_narrow_opening_asks_for_smaller_cells(tmp_path, caplog):
    cfg = _case(tmp_path, [{**DECK, "geometry": box(40, 7, 50, 13)}])
    with caplog.at_level("WARNING", logger="axqua"):
        bridges.node_losses(cfg, _flume(2.5))
    assert "refinement zone" in caplog.text


# --------------------------------------------------------------------------- #
# the routines and the steering file
# --------------------------------------------------------------------------- #


def _written(tmp_path, rows, **kwargs):
    from axqua.solvers.telemac.mesh import _burn_structures

    cfg, mesh = _case(tmp_path, rows, **kwargs), _flume()
    mesh.bottom = _burn_structures(cfg, mesh, mesh.bottom)
    folder = bridges.write_routines(cfg, mesh)
    return cfg, folder


def test_the_routines_are_fixed_form_fortran(tmp_path):
    cfg, folder = _written(tmp_path, [DECK, LEFT, RIGHT, PIER], extra="structures: {abutment_coefficient: 0.9}")
    turbulence_fortran.write_routines(cfg, 3)
    assert {p.name for p in folder.iterdir()} == {"axqua_bridges.f", "user_dragfo.f", "corvis.f"}
    for path in folder.iterdir():
        for line in path.read_text(encoding="ascii").splitlines():
            assert len(line) <= 72, (path.name, line)
    text = (folder / "axqua_bridges.f").read_text()
    count = int(re.search(r"NSTR = (\d+)", text).group(1))
    kinds = re.findall(r"DATA \(KINSTR.*?/\n(.*?)/", text, re.S)
    numbers = [int(k) for k in re.findall(r"\d", "".join(kinds).replace("&", ""))]
    assert len(numbers) == count and set(numbers) == {1, 2, 3}
    runs = max(len(list(g)) for g in re.findall(r"(?:\n     &[^\n]*)+", text))
    assert runs < 72 * 40, "few enough continuation lines for any compiler"


def test_the_finite_volumes_take_the_loss_through_the_friction(tmp_path):
    """A routine can exist only once, so the bridge shares CORVIS with k-epsilon, and other models get one for it."""
    cfg, folder = _written(tmp_path, [DECK])
    for model in (1, 3, 4):
        turbulence_fortran.write_routines(cfg, model)
        text = (folder / "corvis.f").read_text()
        assert "CALL AXQ_BRIDGES" in text
        assert text.index("CALL AXQ_BRIDGES") < text.index("IF(ITURB.NE.3) RETURN")
    assert not turbulence_fortran.three_d_routines(folder), "none of them belongs in TELEMAC-3D"


def test_a_case_without_a_bridge_has_none_of_it(tmp_path):
    cfg, folder = _written(tmp_path, [DECK])
    cfg.geodata.structures = None
    assert bridges.write_routines(cfg, _flume()) is None
    assert turbulence_fortran.write_routines(cfg, 1) is None
    assert not folder.exists() or not list(folder.iterdir())
    assert "AXQ_BRIDGES" not in turbulence_fortran.corvis_text(0.02, 1.0)


def test_a_routine_of_the_user_is_never_replaced(tmp_path):
    cfg = _case(tmp_path, [DECK])
    folder = cfg.model_path(cfg.user_fortran_dir)
    folder.mkdir(parents=True)
    (folder / "user_dragfo.f").write_text("      SUBROUTINE USER_DRAGFO\n")
    with pytest.raises(ValueError, match="not aXqua's"):
        bridges.write_routines(cfg, _flume())


@pytest.mark.parametrize("fv", [True, False])
def test_the_steering_file_names_the_routines(tmp_path, fv):
    from axqua.solvers.telemac import steering
    from axqua.solvers.telemac.boundary import LiquidBoundary

    cfg, _ = _written(tmp_path, [DECK])
    cfg.hydrodynamics.finite_volumes = fv
    cfg.model_path("").mkdir(parents=True, exist_ok=True)
    liquids = [LiquidBoundary(1, "inflow", 2), LiquidBoundary(2, "outflow", 2)]
    text = steering.write_cas(cfg, liquids, 60.0, 102.0, turbulence_model=1).read_text()
    assert text.count("FORTRAN FILE :") == 1
    assert ("VERTICAL STRUCTURES : YES" in text) is not fv, "the finite volumes stop with this keyword"


def test_a_3d_run_has_a_folder_of_its_own(tmp_path):
    """TELEMAC compiles every file of the folder, and the 2D routines use variables that TELEMAC-3D does not have."""
    cfg, folder = _written(tmp_path, [DECK, PIER])
    _result(cfg, _flume(), 102.5, 1.0)
    (folder / "sousa.f").write_text("      SUBROUTINE SOUSA\n")
    assert bridges.three_d_folder(cfg, cfg.model_dir) == bridges.FOLDER_3D
    target = cfg.model_path(bridges.FOLDER_3D)
    assert {p.name for p in target.iterdir()} == {"axqua_bridges.f", "user_source.f", "sousa.f"}
    for path in target.iterdir():
        text = path.read_text()
        assert "DECLARATIONS_TELEMAC2D" not in text and max(map(len, text.splitlines())) <= 72, path.name
    (folder / "user_source.f").write_text("      SUBROUTINE USER_SOURCE\n")
    with pytest.raises(ValueError, match="needs itself"):
        bridges.three_d_folder(cfg, cfg.model_dir)
    (folder / "user_source.f").unlink()
    cfg.geodata.structures = None
    assert bridges.three_d_folder(cfg, cfg.model_dir) == "user_fortran", "the user's own routine remains"
    assert not target.exists()


def test_the_force_in_3d_is_that_of_2d_for_any_layers():
    """The weights move the force to the height of the deck, and their sum stays the force of the depth-averaged model."""
    cf, low, top, weight = 0.4, 2.0, 2.8, bridges.DECK_WEIGHT
    for planes in (3, 6, 15):
        z = np.linspace(0.0, 3.0, planes)
        u = 1.2 * (0.1 + z) ** 0.2
        edges = np.r_[z[0], (z[1:] + z[:-1]) / 2, z[-1]]
        thick = np.diff(edges)
        share = np.clip(np.minimum(edges[1:], top) - np.maximum(edges[:-1], low), 0, None) / thick
        w = 1 + (weight - 1) * share
        mean = (u * thick).sum() / thick.sum()
        sink = 0.5 * cf * mean ** 2 / (w * u * thick).sum() * w
        assert (sink * u * thick).sum() == pytest.approx(0.5 * cf * mean ** 2)
    text = bridges.source_3d_text()
    assert "COEF = 0.5D0*CFB(I)*(SUMU/HTOT)**2/SUMW" in text


def _result(cfg, mesh, level, speed):
    """A result with one water level and one velocity, and the geometry it was computed on."""
    from axqua.core import selafin

    cfg.model_path("").mkdir(parents=True, exist_ok=True)
    n, ikle = mesh.x.size, mesh.triangles + 1
    depth = np.clip(level - mesh.bottom, 0.0, None)
    selafin.write_geometry(cfg.model_path("geometry.slf"), mesh.x, mesh.y, ikle, np.zeros(n, int), mesh.bottom)
    selafin.write_initial_state(cfg.model_path("r2d.slf"), mesh.x, mesh.y, ikle, np.zeros(n, int), depth,
                                velocity_u=np.where(depth > 0, speed, 0.0), velocity_v=np.zeros(n))


@pytest.mark.parametrize("level, clearance, over", [(101.5, 0.5, 0.0), (102.6, -0.6, 0.0), (103.2, -1.2, 0.4)])
def test_the_report_says_whether_the_water_touches_the_deck(tmp_path, level, clearance, over, caplog):
    cfg, mesh = _case(tmp_path, [DECK]), _flume()
    _result(cfg, mesh, level, 1.0)
    with caplog.at_level("WARNING", logger="axqua.bridges"):
        (state,) = bridges.report(cfg, cfg.model_path("r2d.slf"), cfg.model_path("geometry.slf"), out=cfg.model_dir)
    depth = level - 100.0
    assert state.clearance == pytest.approx(clearance, abs=1e-3) and state.overflow_depth == pytest.approx(over, abs=1e-3)
    assert state.discharge == pytest.approx(20.0 * depth, rel=0.05)
    expected = float(bridges.deck_loss(depth, 2.0, 0.8, 0.8)) / (2 * 9.81)
    assert state.head_loss == pytest.approx(expected, rel=0.06, abs=1e-6)
    assert ("under pressure" in caplog.text) is (clearance < 0)
    assert (cfg.model_path("") / bridges.REPORT).read_text().count("\n") == 2


def test_a_film_on_the_bank_is_no_overflow(tmp_path):
    """On the Inn, 7 cm of water on the bank beside a bridge read as water flowing over its deck."""
    from axqua.core import selafin

    cfg, mesh = _case(tmp_path, [DECK]), _flume()
    mesh.bottom = np.where(mesh.y > 15, 103.0, 100.0)
    _result(cfg, mesh, 102.3, 1.0)
    depth = np.where(mesh.y > 15, 0.07, 2.3)
    selafin.write_initial_state(cfg.model_path("r2d.slf"), mesh.x, mesh.y, mesh.triangles + 1, np.zeros(mesh.x.size, int),
                                depth, velocity_u=np.ones(mesh.x.size), velocity_v=np.zeros(mesh.x.size))
    (state,) = bridges.report(cfg, cfg.model_path("r2d.slf"), cfg.model_path("geometry.slf"))
    assert state.overflow_depth == 0.0 and state.level == pytest.approx(102.3, abs=1e-3)


def test_a_run_reports_its_bridges(tmp_path):
    from axqua.workflow import report_bridges

    cfg, mesh = _case(tmp_path, [DECK, PIER]), _flume()
    _result(cfg, mesh, 101.5, 1.0)
    lines = report_bridges(cfg)
    assert "free surface flow" in lines[1]
    cfg.geodata.structures = None
    assert report_bridges(cfg) == []


def test_the_coefficients_are_checked(tmp_path):
    with pytest.raises(ValueError, match="deck_coefficient"):
        _case(tmp_path, [DECK], extra="structures: {deck_coefficient: 1.4}").structures.validate()
    with pytest.raises(ValueError, match="between 0.3 and 1"):
        bridges.node_losses(_case(tmp_path, [{**DECK, "Coefficient": 2.0}]), _flume())
