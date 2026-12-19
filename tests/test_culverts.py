"""Culverts narrower than the mesh: a line in the structures layer, TELEMAC's culvert file and the discharge law."""

from __future__ import annotations

import math

import numpy as np
import pytest
from shapely.geometry import LineString, box
from test_bridges import DECK, _case, _flume, _result

from axqua.core import structures as st
from axqua.solvers.telemac import culverts

PIPE = {"Name": "pipe", "Type": "culvert", "Width (m)": 1.2, "geometry": LineString([(38, 10), (52, 10)])}
BOX = {**PIPE, "Name": "box", "Height (m)": 1.0, "Width (m)": 1.5}
ROAD = {"Name": "road", "Type": "embankment", "Crest (m)": 103.0, "geometry": box(40, -1, 50, 21)}


def _culvert(**kwargs):
    given = dict(name="c", nodes=((0,), (1,)), inverts=(100.0, 100.0), width=1.5, height=1.0, length=14.0,
                 manning=0.013, coefficient=0.8, direction=0.0)
    return culverts.Culvert(**{**given, **kwargs})


def test_a_line_is_a_culvert_and_a_polygon_is_its_roof(tmp_path):
    pipe, box_, roof, deck = st.load_structures(_case(tmp_path, [
        PIPE, BOX, {**DECK, "Type": "culvert"}, {**DECK, "Type": "bridge deck", "geometry": PIPE["geometry"]}]))
    assert (pipe.mode, pipe.width, pipe.height) == (st.PIPE, 1.2, None) and "diameter 1.2 m" in pipe.summary()
    assert box_.mode == st.PIPE and box_.height == 1.0
    assert roof.mode == deck.mode == st.CEILING
    assert "2 culvert" in st.report([pipe, box_, roof])[0]


def test_a_layer_with_culverts_alone_needs_no_crest_column(tmp_path):
    (pipe,) = st.load_structures(_case(tmp_path, [PIPE]))
    assert pipe.mode == st.PIPE
    with pytest.raises(ValueError, match="clear width"):
        st.load_structures(_case(tmp_path, [{**PIPE, "Width (m)": None}, BOX]))


def test_a_culvert_raises_nothing_and_blocks_nothing(tmp_path):
    from axqua.solvers.telemac.mesh import _burn_structures

    cfg, mesh = _case(tmp_path, [PIPE]), _flume()
    assert np.array_equal(_burn_structures(cfg, mesh, mesh.bottom.copy()), mesh.bottom)
    assert not st.covered_mask(st.load_structures(cfg), np.c_[mesh.x, mesh.y], triangles=mesh.triangles).any()


def _with_road(tmp_path, rows, cell=1.0, **kwargs):
    from axqua.solvers.telemac.mesh import _burn_structures

    cfg, mesh = _case(tmp_path, rows, **kwargs), _flume(cell)
    mesh.bottom = _burn_structures(cfg, mesh, mesh.bottom)
    return cfg, mesh


def test_both_ends_are_open_ground_beside_the_embankment(tmp_path):
    """An end drawn at the foot of the embankment must not take a node on its crest."""
    for line in ([(38, 10), (52, 10)], [(39.6, 10), (50.4, 10)]):
        cfg, mesh = _with_road(tmp_path, [{**PIPE, "geometry": LineString(line)}, ROAD])
        (one,) = culverts.find(cfg, mesh)
        first, last = (np.array(group) for group in one.nodes)
        assert (mesh.x[first] < 40).all() and (mesh.x[last] > 50).all()
        assert len(first) == len(last) >= 4, "one node alone conveys too little"
        assert np.array_equal(np.argsort(mesh.y[first], kind="stable"), np.arange(len(first)))
        assert one.inverts == (100.0, 100.0) and one.direction == pytest.approx(0.0)


def test_an_end_far_from_open_ground_is_refused(tmp_path):
    cfg, mesh = _with_road(tmp_path, [{**PIPE, "geometry": LineString([(45, 10), (60, 10)])}, ROAD])
    with pytest.raises(ValueError, match="near the first point"):
        culverts.find(cfg, mesh)


def test_a_missing_embankment_is_warned_about(tmp_path, caplog):
    cfg, mesh = _with_road(tmp_path, [PIPE])
    with caplog.at_level("WARNING", logger="axqua"):
        culverts.find(cfg, mesh)
    assert "Draw the embankment" in caplog.text


def test_the_file_is_what_telemac_reads(tmp_path):
    cfg, mesh = _with_road(tmp_path, [PIPE, BOX, ROAD])
    path = culverts.write_file(cfg, mesh)
    title, numbers, names, *rows = path.read_text().splitlines()
    assert numbers.split() == ["0.2", str(len(rows))]
    widths = [float(row.split()[6]) for row in rows]
    assert sum(widths) == pytest.approx(math.pi * 1.2 / 4 + 1.5, abs=1e-3)
    for row in rows:
        values = dict(zip(names.split(), map(float, row.split()), strict=True))
        assert values["CE1"] + values["CS1"] == pytest.approx(1 / 0.8 ** 2, abs=1e-4)
        assert values["CIRC"] == 0 and values["AA"] == 0 and values["C56"] == 0
        assert mesh.x[int(values["I1"]) - 1] < 40 < 50 < mesh.x[int(values["I2"]) - 1]
    cfg.geodata.structures = None
    assert culverts.write_file(cfg, mesh) is None and not path.exists()


@pytest.mark.parametrize("fv", [True, False])
def test_the_steering_files_name_the_culverts(tmp_path, fv):
    from axqua.solvers.telemac import steering
    from axqua.solvers.telemac.boundary import LiquidBoundary

    cfg, mesh = _with_road(tmp_path, [PIPE, ROAD])
    cfg.hydrodynamics.finite_volumes = fv
    liquids = [LiquidBoundary(1, "inflow", 2), LiquidBoundary(2, "outflow", 2)]
    cfg.model_path("").mkdir(parents=True, exist_ok=True)
    assert "CULVERT" not in steering.write_cas(cfg, liquids, 60.0, 102.0, turbulence_model=1).read_text()
    culverts.write_file(cfg, mesh)
    text = steering.write_cas(cfg, liquids, 60.0, 102.0, turbulence_model=1).read_text()
    assert "NUMBER OF CULVERTS : " in text and "OPTION FOR CULVERTS : 2" in text


def test_a_3d_case_names_the_culverts(tmp_path):
    """Also where the model was built before the culvert was drawn: the file is written again."""
    from axqua.solvers.telemac import threed

    cfg, mesh = _with_road(tmp_path, [BOX, ROAD])
    _result(cfg, mesh, 102.0, 0.5)
    threed.build_3d_cas(cfg, n_levels=5, out_name="run3d.cas")
    text = cfg.model_path("run3d.cas").read_text()
    assert "CULVERTS DATA FILE : culverts.txt" in text and "TYPE OF SOURCES : 2" in text
    assert culverts.is_generated(cfg.model_path(culverts.FILE))


def test_source_regions_need_another_kind_of_source(tmp_path):
    """TELEMAC computes all sources in one way: at the node (culverts) or spread over cells (regions)."""
    from test_source_regions import _regions

    from axqua.solvers.telemac import steering
    from axqua.solvers.telemac.boundary import LiquidBoundary

    cfg, mesh = _with_road(tmp_path, [PIPE, ROAD])
    cfg.hydrodynamics.finite_volumes = False
    culverts.write_file(cfg, mesh)
    liquids = [LiquidBoundary(1, "inflow", 2), LiquidBoundary(2, "outflow", 2)]
    with pytest.raises(ValueError, match="implementation: fortran"):
        steering.write_cas(cfg, liquids, 60.0, 102.0, turbulence_model=1, source_regions=_regions())


def test_the_discharge_does_not_jump():
    """From free surface flow to a full pipe, for a rising water level upstream and downstream."""
    one = _culvert()
    for levels in ([(100.0 + h, 100.0) for h in np.arange(0.01, 3.0, 0.005)],
                   [(102.0, 100.0 + h) for h in np.arange(0.0, 1.999, 0.005)],
                   [(101.2, 100.0 + h) for h in np.arange(0.0, 1.199, 0.005)]):
        q = np.array([culverts.discharge(one, *pair)[0] for pair in levels])
        assert np.abs(np.diff(q)).max() < 0.15, "m3/s between steps of 5 mm"
        assert (q >= 0).all()
    assert culverts.discharge(one, 99.9, 99.0) == (0.0, "dry")
    assert culverts.discharge(one, 101.0, 102.0)[0] == -culverts.discharge(one, 102.0, 101.0)[0]


def test_a_full_culvert_is_the_orifice_equation_with_friction():
    q, kind = culverts.discharge(_culvert(manning=1e-9), 103.0, 102.0)
    assert kind == "full, submerged outlet" and q == pytest.approx(0.8 * 1.5 * math.sqrt(2 * 9.81 * 1.0))
    # by hand: R = 1.5/5 = 0.3 m, friction 19.62 x 14 x 0.013^2 / 0.3^(4/3) = 0.2311
    rough, _ = culverts.discharge(_culvert(), 103.0, 102.0)
    assert rough == pytest.approx(1.5 * math.sqrt(19.62 / (1.5625 + 0.2311)), rel=1e-3)


def test_the_parts_of_a_culvert_convey_what_the_whole_one_does():
    whole = _culvert(manning=0.03)
    parts = _culvert(manning=0.03, nodes=(tuple(range(7)), tuple(range(7, 14))))
    width, manning = parts.strip()
    part = _culvert(width=width, manning=manning)
    for levels in ((103.0, 102.0), (102.0, 100.5), (100.8, 100.7), (100.8, 100.1)):
        assert 7 * culverts.discharge(part, *levels)[0] == pytest.approx(
            culverts.discharge(whole, *levels)[0], rel=0.05)


def test_the_rectangle_of_a_pipe_has_its_area_and_friction():
    width, height, manning = culverts.rectangle(1.2, 0.013)
    assert width * height == pytest.approx(math.pi * 0.36) and height == 1.2
    radius = width * height / (2 * (width + height))
    assert manning ** 2 / radius ** (4 / 3) == pytest.approx(0.013 ** 2 / 0.3 ** (4 / 3))


def test_a_run_reports_its_culverts(tmp_path):
    from axqua.workflow import report_bridges

    cfg, mesh = _with_road(tmp_path, [BOX, ROAD])
    _result(cfg, mesh, 102.0, 0.0)
    lines = report_bridges(cfg)
    assert "0.00 m3/s" in lines[1] and "submerged" in lines[1]
    path = cfg.model_path("") / culverts.REPORT
    assert path.read_text().count("\n") == 2
    cfg.geodata.structures = None
    assert report_bridges(cfg) == [] and not path.exists()
