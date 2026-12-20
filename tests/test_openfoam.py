"""The OpenFOAM free-surface extension (:mod:`axqua.solvers.openfoam`).

Pure-python: no OpenFOAM, no solver, no geodata. The mesh under test is a small
hand-built lattice, which is enough to pin down the things that would otherwise only
fail once ``checkMesh`` or ``interFoam`` had been launched on a million cells:

* the ``polyMesh`` **addressing contract** - internal faces first in upper-triangular
  order, ``owner < neighbour`` on every one, every face oriented owner-to-neighbour,
  every cell closed. Getting any of these wrong produces a mesh OpenFOAM refuses to
  read, and the failure message points at the file rather than at the bug;
* the **sigma distribution**, in particular that pinning the bed layer never eats the
  column and always lands exactly on 1 at the top - the mesh is conformal only
  because neighboring columns share their vertex levels exactly;
* the **geometric measures**, against closed-form answers on a uniform box, since the
  whole point of computing them here is to agree with ``checkMesh``;
* the **dictionary and field keywords**, which are the OpenFOAM 9 spellings verified
  against that install's source and tutorials, and are easy to break silently.

Run via: mamba run -n axqua-env pytest tests/test_openfoam.py
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from axqua.solvers.openfoam import mesh as ofmesh
from axqua.solvers.openfoam import report as ofreport
from axqua.solvers.openfoam import polymesh
from axqua.solvers.openfoam.quality import (
    aspect_ratios, cell_geometry, face_geometry, non_orthogonality, skewness,
)


# --------------------------------------------------------------------------- #
# fixtures: a small structured lattice, built the way build_mesh builds one
# --------------------------------------------------------------------------- #


def _plan_grid(nx: int, ny: int, dx: float = 1.0, *, holes=()) -> ofmesh.PlanGrid:
    keep = np.ones((ny, nx), dtype=bool)
    for j, i in holes:
        keep[j, i] = False
    col_id = np.full((ny, nx), -1, dtype=np.int64)
    col_id[keep] = np.arange(int(keep.sum()))
    used = np.zeros((ny + 1, nx + 1), dtype=bool)
    for dj in (0, 1):
        for di in (0, 1):
            used[dj:dj + ny, di:di + nx] |= keep
    vert_id = np.full((ny + 1, nx + 1), -1, dtype=np.int64)
    vert_id[used] = np.arange(int(used.sum()))
    cj, ci = np.nonzero(keep)
    vj, vi = np.nonzero(used)
    return ofmesh.PlanGrid(
        dx=dx, angle=0.0, origin=np.zeros(2), nx=nx, ny=ny,
        col_id=col_id, vert_id=vert_id,
        cell_xy=np.stack([(ci + 0.5) * dx, (cj + 0.5) * dx], axis=1),
        vert_xy=np.stack([vi * dx, vj * dx], axis=1),
    )


def _box(nx=3, ny=3, nz=2, dx=1.0, height=1.0, tilt=0.0):
    """A lattice extruded between a (optionally tilted) bed and a parallel lid."""
    grid = _plan_grid(nx, ny, dx)
    bed = tilt * grid.vert_xy[:, 0]
    lid = bed + height
    (points, internal, bed_face, top_face, sides, z, centres, column,
     layer) = ofmesh.extrude(grid, bed, lid, nz)
    boundary = [
        ("bed", "wall", bed_face[1], bed_face[0]),
        ("banks", "wall", sides["owner"], sides["quads"]),
        ("atmosphere", "patch", top_face[1], top_face[0]),
    ]
    mesh = polymesh.assemble(points, internal, boundary, centres)
    return grid, mesh, centres, z


# --------------------------------------------------------------------------- #
# polyMesh addressing contract
# --------------------------------------------------------------------------- #


def test_polymesh_is_structurally_valid():
    _, mesh, _, _ = _box()
    assert polymesh.validate(mesh) == []


def test_upper_triangular_ordering_and_owner_less_than_neighbour():
    _, mesh, _, _ = _box(4, 3, 3)
    ni = mesh.n_internal_faces
    owner = mesh.owner[:ni]
    assert (owner < mesh.neighbour).all()
    # ascending owner, and ascending neighbor within one owner
    key = owner.astype(np.int64) * (mesh.n_cells + 1) + mesh.neighbour
    assert (np.diff(key) > 0).all()


def test_every_face_points_from_owner_to_neighbour():
    _, mesh, centres, _ = _box(3, 3, 3)
    ni = mesh.n_internal_faces
    normals = mesh.face_normals()
    d = centres[mesh.neighbour] - centres[mesh.owner[:ni]]
    assert (np.einsum("ij,ij->i", normals[:ni], d) > 0).all()
    # boundary normals point out of the owner cell
    out = mesh.face_centres()[ni:] - centres[mesh.owner[ni:]]
    assert (np.einsum("ij,ij->i", normals[ni:], out) > 0).all()


def test_cell_and_face_counts_match_the_lattice():
    nx, ny, nz = 4, 3, 5
    grid, mesh, _, _ = _box(nx, ny, nz)
    assert mesh.n_cells == nx * ny * nz
    # internal: (nx-1)*ny + nx*(ny-1) column pairs x nz, plus nx*ny*(nz-1) horizontal
    expected_internal = ((nx - 1) * ny + nx * (ny - 1)) * nz + nx * ny * (nz - 1)
    assert mesh.n_internal_faces == expected_internal
    assert mesh.patch("bed").n_faces == nx * ny
    assert mesh.patch("atmosphere").n_faces == nx * ny
    assert mesh.patch("banks").n_faces == 2 * (nx + ny) * nz
    assert mesh.n_points == (nx + 1) * (ny + 1) * (nz + 1)


def test_a_hole_in_the_lattice_becomes_wall_faces_not_a_gap():
    """A missing column must close the mesh, not leave it open."""
    grid = _plan_grid(3, 3, holes=[(1, 1)])
    bed = np.zeros(grid.n_vertices)
    (points, internal, bed_face, top_face, sides, _, centres, _,
     _) = ofmesh.extrude(grid, bed, bed + 1.0, 2)
    mesh = polymesh.assemble(
        points, internal,
        [("bed", "wall", bed_face[1], bed_face[0]),
         ("banks", "wall", sides["owner"], sides["quads"]),
         ("atmosphere", "patch", top_face[1], top_face[0])],
        centres)
    assert polymesh.validate(mesh) == []       # the closure check catches an open cell
    assert mesh.n_cells == 8 * 2
    # the hole contributes 4 extra wall faces per layer on top of the outer ring
    assert mesh.patch("banks").n_faces == (2 * (3 + 3) + 4) * 2


def test_written_polymesh_round_trips_the_file_layout(tmp_path):
    _, mesh, _, _ = _box(2, 2, 2)
    out = polymesh.write_polymesh(mesh, tmp_path)
    for name in ("points", "faces", "owner", "neighbour", "boundary"):
        assert (out / name).is_file()
    faces = (out / "faces").read_text()
    assert f"{mesh.n_faces}\n(\n" in faces
    assert faces.count("4(") == mesh.n_faces          # every face is a quad
    boundary = (out / "boundary").read_text()
    assert "nFaces          4;" in boundary            # the 2x2 bed
    assert "type            wall;" in boundary
    # patch face ranges must be contiguous and cover the boundary exactly
    total = sum(p.n_faces for p in mesh.patches)
    assert mesh.patches[0].start_face == mesh.n_internal_faces
    assert total + mesh.n_internal_faces == mesh.n_faces


# --------------------------------------------------------------------------- #
# vertical distribution
# --------------------------------------------------------------------------- #


def test_sigma_levels_uniform():
    s = ofmesh.sigma_levels(np.array([1.0, 2.0]), 4)
    assert s.shape == (2, 5)
    np.testing.assert_allclose(s[0], [0, 0.25, 0.5, 0.75, 1.0])
    assert (s[:, -1] == 1.0).all()


def test_sigma_levels_expansion_grows_upwards():
    s = ofmesh.sigma_levels(np.array([1.0]), 4, expansion=4.0)
    thickness = np.diff(s[0])
    assert (np.diff(thickness) > 0).all()               # each layer thicker than the last
    assert thickness[-1] / thickness[0] == pytest.approx(4.0, rel=1e-6)
    assert s[0, -1] == 1.0


def test_bed_layer_is_pinned_in_absolute_thickness():
    height = np.array([2.0, 4.0])
    s = ofmesh.sigma_levels(height, 5, bed_layer=0.4)
    first = s[:, 1] * height
    np.testing.assert_allclose(first, [0.4, 0.4])
    assert (s[:, -1] == 1.0).all()


def test_bed_layer_cannot_eat_the_column():
    """A bed layer thicker than the column is capped at half of it, not clipped to 1."""
    height = np.array([0.2])
    s = ofmesh.sigma_levels(height, 4, bed_layer=5.0)
    assert s[0, 1] * height[0] == pytest.approx(0.1)    # half the column
    assert s[0, -1] == 1.0
    assert (np.diff(s[0]) > 0).all()                    # still strictly increasing


def test_levels_are_shared_between_neighbouring_columns():
    """Conformality: the extrusion must reuse vertex levels, not recompute per cell."""
    grid = _plan_grid(2, 1)
    bed = np.array([0.0, 0.0, 0.0, 1.0, 1.0, 1.0])      # one corner raised
    (points, _, _, _, _, z, _, _, _) = ofmesh.extrude(grid, bed, bed + 1.0, 3)
    # the shared vertex column between the two cells has exactly one set of levels
    shared = grid.vert_id[0, 1]
    assert z[shared].shape == (4,)
    # and every point of that vertex appears once in the point list
    xy = points[shared * 4:(shared + 1) * 4, :2]
    assert np.allclose(xy, xy[0])


# --------------------------------------------------------------------------- #
# geometric measures (must agree with checkMesh's definitions)
# --------------------------------------------------------------------------- #


def test_uniform_box_geometry_is_exact():
    _, mesh, _, _ = _box(3, 3, 2, dx=2.0, height=1.0)
    fc, fn = face_geometry(mesh)
    cc, vol = cell_geometry(mesh, fc, fn)
    # 2 x 2 x 0.5 cells
    np.testing.assert_allclose(vol, 2.0, rtol=1e-12)
    nonortho, mean = non_orthogonality(mesh, fn, cc)
    assert nonortho.max() == pytest.approx(0.0, abs=1e-9)     # a Cartesian box
    assert mean == pytest.approx(0.0, abs=1e-9)
    assert skewness(mesh, fc, fn, cc).max() == pytest.approx(0.0, abs=1e-9)


def test_aspect_ratio_uses_the_component_form():
    """A flat cell must report OpenFOAM's component ratio, not the milder hydraulic one."""
    _, mesh, _, _ = _box(3, 3, 1, dx=1.0, height=0.1)
    fc, fn = face_geometry(mesh)
    cc, vol = cell_geometry(mesh, fc, fn)
    ar = aspect_ratios(mesh, fn, vol)
    # 1 x 1 x 0.1 cell: sum|Sf| is 0.2 in x and y, 2.0 in z -> 10
    assert ar.max() == pytest.approx(10.0, rel=1e-9)


def test_tilted_bed_makes_the_mesh_non_orthogonal():
    _, mesh, _, _ = _box(4, 2, 3, tilt=0.5)
    fc, fn = face_geometry(mesh)
    cc, _ = cell_geometry(mesh, fc, fn)
    nonortho, _ = non_orthogonality(mesh, fn, cc)
    assert nonortho.max() > 5.0          # the bed slope shows up
    assert nonortho.max() < 70.0         # but a 1:2 slope is nowhere near severe


# --------------------------------------------------------------------------- #
# dictionaries and fields (OpenFOAM 9 spellings)
# --------------------------------------------------------------------------- #


class _Cfg:
    """Enough of a Config for the dictionary writers."""

    def __init__(self, **kw):
        from axqua.config import Hydrodynamics, OpenFoam

        self.openfoam = OpenFoam(**kw)
        self.hydrodynamics = Hydrodynamics()
        self.wet_depth = 0.01        # Config.wet_depth of a river case


def test_fvsolution_carries_the_settings_that_tame_the_air_phase():
    from axqua.solvers.openfoam.dicts import fv_solution, stages

    cfg = _Cfg()
    run = [s for s in stages(cfg) if s.name == "run"][0]
    text = fv_solution(cfg, run)
    # semi-implicit MULES is what decouples dt from the interface Courant number
    assert "MULESCorr       yes;" in text
    assert "nAlphaSubCycles 1;" in text
    assert "momentumPredictor no;" in text
    # a terrain-following mesh needs the non-orthogonal correctors
    assert "nNonOrthogonalCorrectors 2;" in text
    assert "solver          GAMG;" in text        # p_rgh on a large mesh


def test_fvoptions_caps_the_velocity():
    from axqua.solvers.openfoam.dicts import fv_options

    text = fv_options(_Cfg(), 4.5)
    assert "type            limitVelocity;" in text
    assert "max             4.5;" in text
    assert "selectionMode   all;" in text


def test_stage_schemes_differ_in_compression_not_in_kind():
    """Stage 1 must still compress the interface, only less.

    ESI carries the strength as ``cAlpha`` in fvSolution rather than as a trailing
    number on the scheme, so the halving has to be asserted there; the scheme itself
    is the same ``Gauss vanLeer`` in both stages, which is the "not in kind" half of
    the name.
    """
    from axqua.solvers.openfoam.dicts import fv_schemes, fv_solution, stages

    cfg = _Cfg()
    spinup, run = stages(cfg)
    for stage in (spinup, run):
        assert "div(phi,alpha)  Gauss vanLeer;" in fv_schemes(cfg, stage)
        assert "div(phirb,alpha) Gauss linear;" in fv_schemes(cfg, stage)
        assert "Gauss interfaceCompression" not in fv_schemes(cfg, stage)
    assert "cAlpha          0.5;" in fv_solution(cfg, spinup)
    assert "cAlpha          1;" in fv_solution(cfg, run)
    assert spinup.max_courant < run.max_courant
    for stage in (spinup, run):
        assert "wallDist" in fv_schemes(cfg, stage)     # kOmegaSST needs it


def test_the_compression_of_the_surface_is_a_setting_of_the_case():
    """Twice the usual compression halved the smearing of the surface on the Isar
    example; the spin-up keeps half of whatever the production stage uses."""
    from axqua.config import OpenFoam
    from axqua.solvers.openfoam.dicts import fv_solution, stages

    cfg = _Cfg(interface_compression=2.0)
    spinup, run = stages(cfg)
    assert "cAlpha          1;" in fv_solution(cfg, spinup)
    assert "cAlpha          2;" in fv_solution(cfg, run)
    (single,) = stages(cfg, single=True)
    assert single.c_alpha == 2.0
    with pytest.raises(ValueError, match="interface_compression"):
        OpenFoam(interface_compression=-1.0).validate()


def test_time_step_estimate_is_calibrated_against_measured_runs():
    """The estimate must reproduce what interFoam settles on.

    Measured on the Isar example after the outflow was corrected, with a water speed
    of 0.80 m/s (95th percentile): at 1 m cells and 14 layers (thinnest layer 0.031 m)
    0.026 s at Courant 0.9 and 0.051 s with 3 for the flow; at 2 m cells and 8 layers
    (0.057 m) 0.060 s and 0.100 s. Until then the estimate assumed air at the velocity
    limit, which was the defect of the outflow, and gave 0.0034 s for the first."""
    from axqua.solvers.openfoam.case import estimate_time_step

    class _M:
        column_uv = np.array([[0.8, 0.0]])

    for dx, layer, one, split in ((1.0, 0.031, 0.026, 0.051), (2.0, 0.057, 0.060, 0.100)):
        mesh = _M()
        mesh.min_layer_height = layer
        dt = estimate_time_step(mesh, _Cfg(cell_size=dx), 4.0, courant=0.9)
        assert dt == pytest.approx(one, rel=0.15)
        dt = estimate_time_step(mesh, _Cfg(cell_size=dx, max_flow_courant=3.0), 4.0,
                                courant=0.9)
        assert dt == pytest.approx(split, rel=0.15)


def test_the_cost_says_which_limit_sets_the_time_step():
    from axqua.solvers.openfoam.case import cost_lines

    class _Grid:
        cell_xy = np.array([[0.0, 0.0], [300.0, 400.0]])

    class _M:
        grid = _Grid()
        min_layer_height = 0.031
        n_cells = 1000

    text = " ".join(cost_lines(_M(), _state(speed=0.8), _Cfg(cell_size=1.0), 4.0))
    assert "the air next to the water" in text and "Courant 0.9 (" in text
    text = " ".join(cost_lines(_M(), _state(speed=0.8),
                               _Cfg(cell_size=1.0, max_flow_courant=3.0), 4.0))
    assert "the water surface" in text
    assert "Courant 0.9 at the water surface and 3 in the air" in text


def test_reach_flush_time_warns_when_the_run_is_too_short():
    """A free-surface run cannot be steady before the domain has been flushed once."""
    from axqua.solvers.openfoam.case import cost_lines

    class _Grid:
        cell_xy = np.array([[0.0, 0.0], [300.0, 400.0]])   # 500 m diagonal

    class _M:
        grid = _Grid()
        min_layer_height = 0.05
        n_cells = 1000

    class _State:
        def velocity_scale(self):
            return 1.0

    cfg = _Cfg(end_time=100.0)                       # 100 s against a 500 s flush
    text = " ".join(cost_lines(_M(), _State(), cfg, 4.5))
    assert "reach flush" in text
    assert "cannot reach a steady state" in text


def test_control_dict_monitors_water_discharge_not_total_flux():
    from axqua.solvers.openfoam.dicts import control_dict, stages

    cfg = _Cfg()
    text = control_dict(cfg, stages(cfg)[1], patches=["inlet-1", "outlet-1"])
    assert "weightField     alpha.water;" in text     # water only, not water+air
    # sampled in simulated time, not per step: an adaptive dt would otherwise give a
    # history that is dense where the run is stiff and sparse where it is not
    assert "writeControl    runTime;" in text
    assert "writeInterval   1;" in text               # write_interval 10 / 10
    assert "fields          (phi);" in text
    assert "name            inlet-1;" in text
    assert "name            outlet-1;" in text
    assert "maxAlphaCo      0.9;" in text


def test_the_air_can_have_a_courant_limit_of_its_own_in_the_production_stage():
    """maxCo is the limit of every cell, and in a two-phase run the cells that reach it
    first are air crossing thin layers. With a larger limit for the flow the water
    surface keeps its own, and the stage that settles it keeps one number for both."""
    from axqua.solvers.openfoam.dicts import control_dict, stages

    cfg = _Cfg(max_flow_courant=3.0)
    spinup, run = stages(cfg)
    text = control_dict(cfg, run, patches=["inlet-1", "outlet-1"])
    assert "maxCo           3;" in text
    assert "maxAlphaCo      0.9;" in text
    text = control_dict(cfg, spinup, patches=["inlet-1", "outlet-1"])
    assert "maxCo           0.3;" in text
    assert "maxAlphaCo      0.3;" in text
    # left out, there is one number for both, as before
    cfg = _Cfg()
    text = control_dict(cfg, stages(cfg)[1], patches=["inlet-1", "outlet-1"])
    assert "maxCo           0.9;" in text
    # under a rigid lid there is no air whose limit could be raised
    cfg = _Cfg(mode="rigid-lid", max_flow_courant=3.0)
    text = control_dict(cfg, stages(cfg)[0], patches=["inlet-1", "outlet-1"])
    assert "maxCo           0.9;" in text


def test_the_number_of_pressure_solutions_is_a_setting_of_the_case():
    """18 pressure solutions per time step with the defaults, which is most of what a
    step costs. On a mesh without badly skewed faces fewer give the same result."""
    from axqua.config import OpenFoam
    from axqua.solvers.openfoam.dicts import fv_solution, stages

    cfg = _Cfg()
    text = fv_solution(cfg, stages(cfg)[1])
    assert "nCorrectors     3;" in text and "nNonOrthogonalCorrectors 2;" in text
    cfg = _Cfg(pressure_correctors=2, non_orthogonal_correctors=1)
    for stage in stages(cfg):
        text = fv_solution(cfg, stage)
        assert "nCorrectors     2;" in text and "nNonOrthogonalCorrectors 1;" in text
    with pytest.raises(ValueError, match="pressure_correctors"):
        OpenFoam(pressure_correctors=0).validate()
    with pytest.raises(ValueError, match="non_orthogonal_correctors"):
        OpenFoam(non_orthogonal_correctors=-1).validate()


def test_every_stage_ends_on_a_saved_result():
    """The solver saves at whole write intervals counted from the start of its run,
    and not at its end. A first stage that does not end on one hands nothing to the
    second, which then starts from the beginning without a word; a second stage,
    which starts where the first one ended, loses its last seconds."""
    from axqua.solvers.openfoam.dicts import control_dict, stage_write_interval, stages

    def ends_on_a_result(cfg):
        of = cfg.openfoam
        start = 0.0
        for stage in stages(cfg):
            interval = stage_write_interval(of, stage)
            steps = (stage.end_time - start) / interval
            assert steps == pytest.approx(round(steps), abs=1e-9) and round(steps) >= 1
            if stage.end_time - start >= 2 * of.write_interval:
                # a stage of several intervals keeps about the configured one
                assert interval == pytest.approx(of.write_interval, rel=0.25)
            start = stage.end_time

    cfg = _Cfg(spinup_time=2.0, end_time=1500.0, write_interval=50.0)
    spinup, run = stages(cfg)
    assert stage_write_interval(cfg.openfoam, spinup) == pytest.approx(2.0)
    assert stage_write_interval(cfg.openfoam, run) == pytest.approx(1498.0 / 30)
    assert "writeInterval   2;" in control_dict(cfg, spinup, patches=["inlet-1"])
    assert "writeInterval   49.93333333;" in control_dict(cfg, run, patches=["inlet-1"])
    # the defaults ended on a write time already and stay as they are
    cfg = _Cfg()
    for stage in stages(cfg):
        assert stage_write_interval(cfg.openfoam, stage) == pytest.approx(10.0)
    ends_on_a_result(cfg)
    # an end between two write times moves the interval, not the end
    for kwargs in ({"spinup_time": 30.0, "end_time": 120.0, "write_interval": 50.0},
                   {"spinup_time": 2.0, "end_time": 3000.0, "write_interval": 100.0},
                   {"spinup_time": 7.0, "end_time": 300.0, "write_interval": 10.0}):
        ends_on_a_result(_Cfg(**kwargs))
    # one stage only, under a rigid lid, counts from zero
    cfg = _Cfg(mode="rigid-lid", end_time=120.0, write_interval=50.0)
    assert stage_write_interval(cfg.openfoam, stages(cfg)[0]) == pytest.approx(60.0)


def test_a_flow_courant_limit_below_that_of_the_surface_is_refused():
    from axqua.config import OpenFoam

    with pytest.raises(ValueError, match="max_flow_courant"):
        OpenFoam(max_flow_courant=0.5).validate()
    OpenFoam(max_flow_courant=3.0).validate()


def test_stage_activation_swaps_the_system_dicts(tmp_path):
    from axqua.solvers.openfoam.dicts import STAGED_FILES, activate

    system = tmp_path / "system"
    for stage in ("stage1-spinup", "stage2-run"):
        (system / stage).mkdir(parents=True)
        for name in STAGED_FILES:
            (system / stage / name).write_text(stage)
    activate(tmp_path, "run")
    assert (system / "controlDict").read_text() == "stage2-run"
    activate(tmp_path, "spinup")
    assert (system / "fvSolution").read_text() == "stage1-spinup"


def test_activate_regenerates_from_the_config_it_is_given(tmp_path):
    """Changing end_time and re-running must actually change the run, not just the
    message about it - the staged dicts are rewritten from the live config."""
    from axqua.solvers.openfoam.dicts import activate, write_dicts

    class _Mesh:
        inlet_patches = ["inlet-1"]
        outlet_patches = ["outlet-1"]

    cfg = _Cfg(end_time=300.0)
    write_dicts(_Mesh(), cfg, tmp_path, velocity_cap=4.0)
    # the build leaves stage 1 active, so the case is runnable straight away
    assert "endTime         30;" in (tmp_path / "system" / "controlDict").read_text()
    stored = tmp_path / "system" / "stage2-run" / "controlDict"
    assert "endTime         300;" in stored.read_text()

    cfg.openfoam.end_time = 42.0
    activate(tmp_path, "run", cfg)
    active = (tmp_path / "system" / "controlDict").read_text()
    assert "endTime         42;" in active
    # and without a cfg the stored set is used as-is
    activate(tmp_path, "spinup")
    assert "endTime         30;" in (tmp_path / "system" / "controlDict").read_text()


def test_read_patch_names_round_trips_the_boundary_file(tmp_path):
    _, mesh, _, _ = _box(2, 2, 2)
    polymesh.write_polymesh(mesh, tmp_path)
    assert polymesh.read_patch_names(tmp_path) == [p.name for p in mesh.patches]


def test_field_rendering_uses_the_verified_boundary_types():
    from axqua.solvers.openfoam.fields import render_field, scalar_list

    text = render_field("volScalarField", "alpha.water", "[0 0 0 0 0 0 0]",
                        scalar_list(np.array([0.0, 1.0])),
                        {"inlet-1": {"type": "variableHeightFlowRate",
                                     "lowerBound": "0", "upperBound": "1"}})
    assert "class       volScalarField;" in text
    assert "object      alpha.water;" in text
    assert "nonuniform List<scalar>\n2\n(" in text
    assert "type            variableHeightFlowRate;" in text


def test_alpha_is_the_submerged_fraction_of_each_cell():
    """The VOF seed must be a one-cell-sharp interface at the 2D free surface."""
    from axqua.solvers.openfoam.fields import initial_alpha

    grid = _plan_grid(1, 1)
    bed = np.zeros(grid.n_vertices)
    (_, _, _, _, _, z, centres, column, layer) = ofmesh.extrude(grid, bed, bed + 4.0, 4)

    class _M:
        pass

    m = _M()
    m.grid, m.z, m.n_cells, m.removed = grid, z, 4, None
    m.cell_column, m.cell_layer = column, layer
    m.column_wse = np.array([2.5])          # halfway through the third 1 m layer
    m.cell_bounds = ofmesh.OpenFoamMesh.cell_bounds.fget(m)
    alpha = initial_alpha(m)
    np.testing.assert_allclose(alpha, [1.0, 1.0, 0.5, 0.0])


def test_a_column_that_is_dry_in_the_2d_result_starts_dry():
    """The free surface of a dry 2D node is its own bed, and the terrain under the
    column may lie below it. Without the depth that is water on dry ground: 583 m3 on
    the Isar example, a sixth of the water of the reach."""
    from axqua.solvers.openfoam.fields import initial_alpha

    grid = _plan_grid(2, 1)
    bed = np.zeros(grid.n_vertices)
    (_, _, _, _, _, z, centres, column, layer) = ofmesh.extrude(grid, bed, bed + 4.0, 4)

    class _M:
        pass

    m = _M()
    m.grid, m.z, m.n_cells, m.removed = grid, z, 8, None
    m.cell_column, m.cell_layer = column, layer
    m.column_wse = np.array([2.5, 2.5])     # the dry node stands 2.5 m above this ground
    m.column_depth = np.array([2.5, 0.0])
    m.cell_bounds = ofmesh.OpenFoamMesh.cell_bounds.fget(m)
    alpha = initial_alpha(m)
    np.testing.assert_allclose(np.sort(alpha[column == 0]), [0.0, 0.5, 1.0, 1.0])
    np.testing.assert_allclose(alpha[column == 1], 0.0)
    # a film thinner than the wet depth is dry here as everywhere else
    m.column_depth = np.array([2.5, 0.005])
    assert initial_alpha(m, wet_depth=0.01)[column == 1].max() == 0.0
    assert initial_alpha(m, wet_depth=0.001)[column == 1].max() == 1.0


def test_the_air_on_the_outlet_is_at_rest_like_the_air_under_the_open_top():
    """prghPressure turns the prescribed p into p_rgh = p + rho g (z - hRef) with the
    density that is at the face, and totalPressure 0 on the open top says p_rgh = 0 in
    the air. A profile that is zero above the stage leaves rho_air g (z - hRef)
    between the two boundaries: 8 kPa at 816 m a.s.l. with hRef at zero, and the air
    between them moves as fast as the velocity limit lets it."""
    from axqua.solvers.openfoam.fields import GRAVITY, outlet_pressure

    z = np.linspace(814.0, 817.0, 13)
    stage, rho_w, rho_a = 815.35, 998.2, 1.0
    rho = np.where(z <= stage, rho_w, rho_a)
    for reference in (stage, 0.0, 816.0):
        p = outlet_pressure(z, stage, water_density=rho_w, air_density=rho_a,
                            reference=reference)
        p_rgh = p + rho * GRAVITY * (z - reference)
        np.testing.assert_allclose(p_rgh[z > stage], 0.0, atol=1e-6)
        np.testing.assert_allclose(
            p_rgh[z <= stage], (rho_w - rho_a) * GRAVITY * (stage - reference),
            rtol=1e-12, atol=1e-6)
    # counted from the stage, the water below it carries the still-water pressure
    p = outlet_pressure(z, stage, water_density=rho_w, air_density=rho_a,
                        reference=stage)
    np.testing.assert_allclose(p[z <= stage], rho_w * GRAVITY * (stage - z[z <= stage]))
    # what the profile used to be, zero above the stage, against the open top
    old = rho_w * GRAVITY * np.maximum(stage - z, 0.0)
    assert (old + rho * GRAVITY * z)[z > stage].min() > 7900.0


def _two_phase_mesh(*, depth=0.5, freeboard=0.5):
    """A 4 x 2 lattice on a sloping bed with an inlet at x = 0 and an outlet at x = 4."""
    grid = _plan_grid(4, 2)
    bed = 100.0 - 0.01 * grid.vert_xy[:, 0]
    lid = bed + depth + freeboard
    (points, internal, bed_face, top_face, sides, z, centres, column,
     layer) = ofmesh.extrude(grid, bed, lid, 4)
    x = sides["midpoint"][:, 0]
    inlet, outlet = x < 1e-9, x > 4.0 - 1e-9
    rest = ~(inlet | outlet)
    boundary = [("bed", "wall", bed_face[1], bed_face[0])]
    for name, kind, sel in (("inlet-1", "patch", inlet), ("outlet-1", "patch", outlet),
                            ("banks", "wall", rest)):
        boundary.append((name, kind, sides["owner"][sel], sides["quads"][sel]))
    boundary.append(("atmosphere", "patch", top_face[1], top_face[0]))
    column_bed = 100.0 - 0.01 * grid.cell_xy[:, 0]
    return ofmesh.OpenFoamMesh(
        polymesh=polymesh.assemble(points, internal, boundary, centres), grid=grid,
        n_layers=4, z=z, bed=bed, lid=lid, cell_centres=centres, cell_column=column,
        cell_layer=layer, column_bed=column_bed, column_wse=column_bed + depth,
        column_depth=np.full(grid.n_columns, depth),
        column_uv=np.zeros((grid.n_columns, 2)),
        inlet_patches=["inlet-1"], outlet_patches=["outlet-1"])


def test_the_two_phase_case_counts_the_elevation_from_the_outlet_stage(tmp_path):
    """constant/hRef is the lowest outlet stage: p_rgh is then the piezometric head
    above the tailwater instead of 8 MPa on a mesh in meters above sea level, and the
    profile the outlet prescribes is p_rgh = 0 in the water and in the air."""
    from axqua.solvers.openfoam.fields import GRAVITY, write_fields

    m = _two_phase_mesh()
    stage = 100.42
    written = write_fields(m, _Cfg(), tmp_path, outflow_stage=stage,
                           discharges={"inlet-1": 1.0})
    reference = tmp_path / "constant" / "hRef"
    assert reference in written
    text = reference.read_text()
    assert "uniformDimensionedScalarField" in text
    assert f"value           {stage:.6f};" in text

    block = (tmp_path / "0" / "p_rgh").read_text()
    block = block[block.index("outlet-1"):]
    assert "prghPressure" in block[:120]
    p = np.array(block[block.index("(") + 1:block.index(")")].split(), dtype=float)
    z = m.polymesh.face_centres(m.polymesh.patch_face_ids("outlet-1"))[:, 2]
    assert (z > stage).any() and (z <= stage).any()
    rho = np.where(z <= stage, 998.2, 1.0)
    np.testing.assert_allclose(p + rho * GRAVITY * (z - stage), 0.0, atol=0.01)
    assert p[z > stage].max() < 0.0            # air at rest, not zero


def test_the_inlet_prescribes_the_mass_of_the_water(tmp_path):
    """One velocity for the whole patch, the mass flow over the mass that stands on
    it, so that the wet part carries the discharge whatever the surface is smeared
    over. The condition made for a floating level scales the velocity with alpha and
    lets in Q <alpha^2> / <alpha> of water: 90 % on the Isar example."""
    from axqua.solvers.openfoam.fields import write_fields

    write_fields(_two_phase_mesh(), _Cfg(), tmp_path, outflow_stage=100.42,
                 discharges={"inlet-1": 1.6})
    u = (tmp_path / "0" / "U").read_text()
    block = u[u.index("inlet-1"):u.index("outlet-1")]
    assert "type            flowRateInletVelocity;" in block
    assert f"massFlowRate    constant {1.6 * 998.2:.8g};" in block
    assert "rho             rho;" in block
    assert "variableHeightFlowRateInletVelocity" not in u
    # the level on the patch still floats
    a = (tmp_path / "0" / "alpha.water").read_text()
    inlet = a[a.index("inlet-1"):a.index("outlet-1")]
    assert "variableHeightFlowRate" in inlet
    # with 0 and 1 a streak of air below the surface is let in again for the whole run
    assert "lowerBound      0.1;" in inlet and "upperBound      0.9;" in inlet


def test_a_free_outfall_still_gets_a_level_inside_the_reach(tmp_path):
    """No outlet prescribes a pressure then, so the level only has to be near the
    water: the lowest point of the lid."""
    from axqua.solvers.openfoam.fields import write_fields

    m = _two_phase_mesh()
    write_fields(m, _Cfg(), tmp_path, outflow_stage=None, discharges={"inlet-1": 1.0})
    text = (tmp_path / "constant" / "hRef").read_text()
    assert f"value           {float(m.lid.min()):.6f};" in text


def test_a_rigid_lid_built_in_the_same_folder_removes_the_level(tmp_path):
    """The solver reads constant/hRef whenever it is there, and the pressure the rigid
    lid prescribes at its outlet counts from zero."""
    from axqua.solvers.openfoam.fields import write_fields, write_reference_level

    assert write_reference_level(tmp_path, 815.3).is_file()

    class _M:
        rigid_lid = True
        n_cells = 4
        top_patch = "lid"
        inlet_patches = ["inlet-1"]
        outlet_patches = ["outlet-1"]
        cell_centres = np.zeros((4, 3))
        cell_column = np.zeros(4, dtype=int)
        column_uv = np.zeros((1, 2))
        bed_ks = None

        class grid:
            cell_xy = np.zeros((1, 2))

    write_fields(_M(), _Cfg(mode="rigid-lid"), tmp_path, outflow_stage=0.715,
                 discharges={"inlet-1": 0.135})
    assert not (tmp_path / "constant" / "hRef").exists()


# --------------------------------------------------------------------------- #
# the result seen from above
# --------------------------------------------------------------------------- #


def _plan_columns(depth=0.5):
    from axqua.solvers.openfoam.planview import Columns

    mesh = _two_phase_mesh(depth=depth)
    return mesh, Columns.of(mesh)


def test_the_depth_of_a_column_is_the_water_of_its_cells():
    """Water fraction times thickness, summed over the column, and the velocity
    weighted with it: the seed read back is the depth and the velocity it was made
    from."""
    from axqua.solvers.openfoam.fields import initial_alpha
    from axqua.solvers.openfoam.planview import depth_average

    mesh, columns = _plan_columns(depth=0.5)
    alpha = initial_alpha(mesh)
    velocity = np.tile([0.8, -0.6, 0.3], (mesh.n_cells, 1)) * alpha[:, None]
    view = depth_average(columns, alpha, velocity, time="40")
    np.testing.assert_allclose(view.depth, 0.5, atol=1e-9)
    # the mixture of an interface cell moves with one velocity, so the mean of the
    # water is below the 1.0 m/s of the full cells only by what those cells hold
    assert np.all(view.speed <= 1.0 + 1e-9) and np.all(view.speed > 0.8)
    summary = view.summary()
    assert summary["wetted_area"] == pytest.approx(8.0)
    assert summary["volume"] == pytest.approx(4.0)
    assert summary["mean_depth"] == pytest.approx(0.5)
    assert summary["time"] == 40.0


def test_traces_of_water_in_the_air_do_not_make_a_column_wet():
    from axqua.solvers.openfoam.planview import depth_average

    mesh, columns = _plan_columns()
    alpha = np.full(mesh.n_cells, 1e-3)          # a thousandth everywhere: 1 mm
    velocity = np.tile([3.0, 0.0, 0.0], (mesh.n_cells, 1))
    view = depth_average(columns, alpha, velocity, wet_depth=0.01)
    assert view.depth.max() == 0.0 and view.speed.max() == 0.0


def test_a_field_is_read_whether_it_was_written_in_binary_or_as_text(tmp_path):
    from axqua.solvers.openfoam.planview import read_cells

    values = np.arange(12, dtype=float).reshape(4, 3) / 7.0
    head = ("FoamFile\n{\n    format      %s;\n    class       volVectorField;\n}\n"
            "dimensions [0 1 -1 0 0 0 0];\n\ninternalField   nonuniform List<vector> \n4\n(")
    (tmp_path / "binary").write_bytes(
        (head % "binary").encode() + values.astype("<f8").tobytes()
        + b")\n;\n\nboundaryField\n{\n}\n")
    rows = "\n".join("(%.17g %.17g %.17g)" % tuple(row) for row in values)
    (tmp_path / "text").write_text(
        (head % "ascii") + "\n" + rows + "\n)\n;\n\nboundaryField\n{\n"
        "    bed { type noSlip; value uniform (9 9 9); }\n}\n")
    np.testing.assert_allclose(read_cells(tmp_path / "binary", 4), values)
    np.testing.assert_allclose(read_cells(tmp_path / "text", 4), values)
    (tmp_path / "uniform").write_text("internalField   uniform 1;\n")
    np.testing.assert_allclose(read_cells(tmp_path / "uniform", 3), [1.0, 1.0, 1.0])
    from axqua.core.errors import SolverError

    with pytest.raises(SolverError, match="4 values for a mesh of 5 cells"):
        read_cells(tmp_path / "binary", 5)


def test_the_lattice_is_saved_with_the_case_and_read_back(tmp_path):
    from axqua.solvers.openfoam.planview import COLUMNS_FILE, Columns

    mesh, columns = _plan_columns()
    assert columns.save(tmp_path).name == COLUMNS_FILE
    back = Columns.load(tmp_path)
    assert back.n_cells == mesh.n_cells and back.n_columns == 8
    np.testing.assert_array_equal(back.cell_column, columns.cell_column)
    np.testing.assert_allclose(back.thickness, columns.thickness, rtol=1e-6)
    np.testing.assert_allclose(back.thickness.reshape(8, -1).sum(axis=1), 1.0, rtol=1e-6)
    from axqua.core.errors import ConfigError

    with pytest.raises(ConfigError, match="Build the OpenFOAM case again"):
        Columns.load(tmp_path / "elsewhere")


def test_the_plan_view_is_a_result_a_build_can_start_from(tmp_path):
    """One node per column with the variables of a TELEMAC result: QGIS draws it like
    one, and State2D reads it, so a coarse 3D model can seed a finer one."""
    from axqua.core.selafin import read_slf
    from axqua.solvers.openfoam.fields import initial_alpha
    from axqua.solvers.openfoam.hotstart import State2D
    from axqua.solvers.openfoam.planview import depth_average, write_slf

    mesh, columns = _plan_columns(depth=0.5)
    alpha = initial_alpha(mesh)
    velocity = np.tile([0.8, 0.0, 0.0], (mesh.n_cells, 1))
    path = write_slf(depth_average(columns, alpha, velocity, time="1500"),
                     tmp_path / "depth-averaged.slf")
    data = read_slf(path)
    assert {"WATER DEPTH", "FREE SURFACE", "BOTTOM", "VELOCITY U", "VELOCITY V",
            "SCALAR VELOCITY"} <= set(data["var_names"])
    assert data["x"].size == 8 and data["ikle"].shape == (6, 3)   # 3 squares of 4 x 2
    p = np.stack([data["x"], data["y"]], axis=1)[data["ikle"]]
    area = ((p[:, 1, 0] - p[:, 0, 0]) * (p[:, 2, 1] - p[:, 0, 1])
            - (p[:, 2, 0] - p[:, 0, 0]) * (p[:, 1, 1] - p[:, 0, 1]))
    assert np.all(area > 0)                                         # counter-clockwise
    state = State2D.from_slf(path)
    np.testing.assert_allclose(state.depth, 0.5, atol=1e-9)
    np.testing.assert_allclose(state.surface - state.bottom, 0.5, atol=1e-9)
    np.testing.assert_allclose(state.u, 0.8, atol=1e-9)
    assert state.velocity_scale() == pytest.approx(0.8)


def test_the_latest_time_is_the_last_folder_with_a_result(tmp_path):
    from axqua.solvers.openfoam.planview import latest_time

    assert latest_time(tmp_path) is None
    for name, with_result in (("0", True), ("50", True), ("100", True), ("1500", False),
                              ("constant", False)):
        (tmp_path / name).mkdir()
        if with_result:
            (tmp_path / name / "U").write_text("")
    assert latest_time(tmp_path) == "100"      # 1500 is still being written, 0 is the seed


def test_the_plan_view_is_listed_for_qgis_with_the_styles_of_a_2d_result(tmp_path):
    from axqua.solvers.openfoam.backend import OpenFoamBackend
    from axqua.solvers.openfoam.planview import RESULT_NAME

    case_dir = tmp_path / "openfoam"
    case_dir.mkdir()
    (case_dir / RESULT_NAME).write_bytes(b"")

    class _Cfg:
        openfoam_case_dir = case_dir

    class _Ctx:
        class spec:
            capability = None

            class meta:
                verb = "run"

        def __init__(self):
            self.records = []

        def record(self, name, path, **kwargs):
            self.records.append((name, Path(path).name, kwargs))

    ctx = _Ctx()
    OpenFoamBackend().export_qgis_results(_Cfg(), ctx)
    listed = {name: kwargs for name, file, kwargs in ctx.records if file == RESULT_NAME}
    assert listed["OpenFOAM result (depth-averaged)"] == {
        "kind": "mesh", "style": "water-depth", "variable": "WATER DEPTH"}
    assert listed["OpenFOAM result (depth-averaged) - velocity"]["variable"] == "SCALAR VELOCITY"
    assert ctx.records[0][1] == RESULT_NAME      # what QGIS draws comes first


def test_what_an_openfoam_case_offers_paraview_and_visit_is_set_by_the_case(tmp_path):
    from types import SimpleNamespace

    from axqua.exportcli import openfoam_cases
    from axqua.solvers.openfoam.backend import OpenFoamBackend, _wants_vtk

    case_dir = tmp_path / "openfoam"
    (case_dir / "system").mkdir(parents=True)
    (case_dir / "system" / "controlDict").write_text("")
    (case_dir / "case.foam").write_text("")
    (case_dir / "12.5").mkdir()

    def listed(outputs):
        cfg = SimpleNamespace(openfoam_case_dir=case_dir,
                              postproc=SimpleNamespace(openfoam_outputs=outputs))
        records = []
        ctx = SimpleNamespace(record=lambda name, path, **kw: records.append(
            (name, Path(path).name)), capability=None)
        OpenFoamBackend().export_qgis_results(cfg, ctx)
        return records

    assert ("OpenFOAM case (ParaView)", "case.foam") in listed(["paraview", "visit"])
    assert ("OpenFOAM case (VisIt)", "controlDict") in listed(["paraview", "visit"])
    assert ("OpenFOAM case (VisIt)", "controlDict") not in listed(["paraview"])
    # every box unchecked is a choice, not "the default"
    def programs(outputs):
        return [r for r in listed(outputs) if r[0].startswith("OpenFOAM case")]

    assert programs([]) == [] and len(programs(None)) == 2
    # vtk in the case asks for the conversion; an option of the job still decides
    vtk = SimpleNamespace(postproc=SimpleNamespace(openfoam_outputs=["vtk"]))
    job = SimpleNamespace(options=SimpleNamespace(to_vtk=None), spec=None)
    assert _wants_vtk(job, vtk) and not _wants_vtk(job, SimpleNamespace())
    assert not _wants_vtk(SimpleNamespace(options=SimpleNamespace(to_vtk=False)), vtk)
    cases = openfoam_cases(SimpleNamespace(openfoam_case_dir=case_dir,
                                           fine_sediment_case_dir=tmp_path / "none",
                                           openfoam_unsteady_case_dir=tmp_path / "none",
                                           openfoam_temperature_case_dir=tmp_path / "none"))
    assert cases == [{"label": "OpenFOAM free surface", "folder": str(case_dir),
                      "paraview": str(case_dir / "case.foam"),
                      "visit": str(case_dir / "system" / "controlDict"), "run": True}]


# --------------------------------------------------------------------------- #
# rigid lid: the air phase removed by construction
# --------------------------------------------------------------------------- #


def _rigid_mesh(*, dx=1.5, slope=0.08, min_layer=0.040):
    """A 4x4 lattice whose bed falls at a known slope, for the cost estimate."""

    class _Grid:
        pass

    grid = _Grid()
    grid.dx = dx
    grid.col_id = np.arange(16).reshape(4, 4)
    grid.cell_xy = np.array([[0.0, 0.0], [300.0, 400.0]])

    class _M:
        pass

    m = _M()
    m.grid = grid
    m.rigid_lid = True
    m.min_layer_height = min_layer
    m.n_cells = 16
    # bed falling along i at exactly `slope`
    m.column_bed = (np.arange(16) % 4) * dx * slope
    return m


def test_rigid_lid_has_no_spin_up_stage():
    """A spin-up exists to let an interface settle; a rigid lid has no interface."""
    from axqua.solvers.openfoam.dicts import stages

    assert [s.name for s in stages(_Cfg(mode="rigid-lid"))] == ["run"]
    assert [s.name for s in stages(_Cfg())] == ["spinup", "run"]


def test_rigid_lid_solves_alpha_explicitly():
    """alpha is identically 1, so the implicit MULES correction has nothing to
    correct - and measured four fifths of the run time on isar-2025."""
    from axqua.solvers.openfoam.dicts import fv_solution, stages

    cfg = _Cfg(mode="rigid-lid")
    text = fv_solution(cfg, stages(cfg)[0])
    assert "MULESCorr       no;" in text
    # the two-phase case must keep it: there dt depends on it
    vof = _Cfg()
    assert "MULESCorr       yes;" in fv_solution(vof, stages(vof)[1])


def test_rigid_lid_time_step_follows_the_terrain_slope():
    """Measured on isar-2025 (5x coarse, rigid lid): interFoam settled on 0.369 s at
    Courant 0.9. Carrying the two-phase model across - thinnest layer at the full
    water speed - predicted 0.019 s, nineteen times too pessimistic, because only
    the *vertical* component crosses a thin layer."""
    from axqua.solvers.openfoam.case import estimate_time_step, terrain_slope

    m = _rigid_mesh()
    assert terrain_slope(m) == pytest.approx(0.08, rel=0.05)
    cfg = _Cfg(mode="rigid-lid", cell_size=1.5)
    dt = estimate_time_step(m, cfg, 4.5, courant=0.9)
    assert dt == pytest.approx(0.37, rel=0.35)       # measured 0.369


def test_rigid_lid_cost_names_the_water_not_the_air():
    from axqua.solvers.openfoam.case import cost_lines

    class _State:
        def velocity_scale(self):
            return 0.94

    text = " ".join(cost_lines(_rigid_mesh(), _State(),
                               _Cfg(mode="rigid-lid", cell_size=1.5), 4.5))
    assert "there is no air phase" in text
    assert "bed slope" in text


# --- the lid itself: where the mesh stops, and therefore what the model can say ---
#
# These exercise the geometry decision rather than the dictionaries. Nothing else in
# the suite calls into the lid, and it is the whole difference between a surface that
# is solved and one that is prescribed.


def _sloping(nx=4, ny=3, dx=1.0, *, fall=0.10, depth=0.60):
    """``(grid, bed, wse)`` for a bed falling along x under a uniform depth."""
    grid = _plan_grid(nx, ny, dx)
    bed = grid.vert_xy[:, 0] * -fall
    return grid, bed, bed + depth


def test_the_rigid_lid_is_the_free_surface_itself():
    """Not a plane over the reach and not a freeboard above the water: the lid IS the
    2D surface, per vertex, which is what makes a non-horizontal surface available
    without meshing a single air cell."""
    grid, bed, wse = _sloping()
    notes: list[str] = []
    lid = ofmesh.resolve_lid(_Cfg(mode="rigid-lid", freeboard=0.5), grid, bed, wse,
                             0.5, notes=notes)
    np.testing.assert_allclose(lid, wse)
    assert lid.max() - lid.min() > 0.2          # it slopes, as the bed does
    assert any("free surface" in n for n in notes)


def test_a_two_phase_lid_keeps_its_freeboard_above_that_same_surface():
    """The two-phase lid still has to leave the surface room to move, so it cannot be
    the surface. `follow` is the compromise: above the water everywhere, but hugging
    it rather than spanning the whole fall of the reach as `flat` does."""
    grid, bed, wse = _sloping()
    flat = ofmesh.resolve_lid(_Cfg(lid="flat", freeboard=0.5), grid, bed, wse, 0.5)
    assert flat.min() == pytest.approx(flat.max())          # a plane, so all air
    following = ofmesh.resolve_lid(_Cfg(lid="follow", freeboard=0.5), grid, bed, wse,
                                   0.5)
    assert np.all(following > wse)                          # never touches the water
    assert np.ptp(following) > 0.1                          # and it slopes
    assert following.mean() < flat.mean()                   # for far less air


def test_the_rigid_lid_never_closes_onto_the_bed():
    """A dry column has no water column to mesh; the floor is what stops the cells
    collapsing into the slivers checkMesh rejects as folded."""
    grid, bed, wse = _sloping(depth=0.0)                    # surface on the bed
    lid = ofmesh.resolve_lid(_Cfg(mode="rigid-lid", min_water_depth=0.20), grid, bed,
                             wse, 0.0)
    np.testing.assert_allclose(lid, bed + 0.20)


def test_a_rigid_lid_without_a_2d_result_says_so(tmp_path):
    """It used to be a bare NameError from inside the lid block. There is no sensible
    fallback: a flat lid would be a horizontal surface, which is the thing the mode
    exists to avoid."""
    with pytest.raises(ValueError, match="rigid-lid needs a 2D result"):
        ofmesh.build_mesh(_Cfg(mode="rigid-lid"), state=None, dem=tmp_path / "no.tif")


# --- how many layers, and who decides -------------------------------------------


def test_rigid_lid_layers_are_cut_to_the_bed_roughness():
    """Layers carried over from a two-phase case span water plus freeboard; under a
    rigid lid they span the water alone, and 12 of them in a 0.20 m column would be
    thinner than the gravel."""
    ks = np.full(50, 0.08)
    notes: list[str] = []
    n = ofmesh.resolve_layers(_Cfg(mode="rigid-lid", n_layers=12,
                                   min_water_depth=0.20), ks, notes=notes)
    assert n == 2
    assert any("reduced to 2" in note for note in notes)


def test_auto_layers_false_keeps_the_count_and_records_what_it_costs():
    """munich-vsf: the cut is sized on the 0.20 m floor, but the median meshed column
    there is 0.77 m and the run exists to resolve a slot jet over it. Saying so is the
    case's call - but the shallow columns still pay, and the note has to say that."""
    ks = np.full(50, 0.08)
    notes: list[str] = []
    n = ofmesh.resolve_layers(
        _Cfg(mode="rigid-lid", n_layers=8, min_water_depth=0.20, auto_layers=False),
        ks, np.full(50, 0.77), notes=notes)
    assert n == 8
    text = " ".join(notes)
    assert "auto_layers: false" in text
    assert "0.096 m cells" in text              # 0.77 / 8, the typical column
    assert "0.025 m" in text                    # 0.20 / 8, the shallowest one


def test_the_two_phase_case_never_cuts_its_layers():
    """The reduction is about a water-only column. A VOF column is water plus air, so
    the same roughness must leave the count alone."""
    assert ofmesh.resolve_layers(_Cfg(n_layers=12, min_water_depth=0.20),
                                 np.full(50, 0.5)) == 12


def test_the_top_patch_is_a_lid_not_an_atmosphere():
    """A rigid lid is a boundary the flow cannot cross, so it is a wall patch that the
    slip condition keeps shear-free - not the inlet-outlet `atmosphere` of a VOF run,
    which would let water leave through the top."""
    assert ofmesh.OpenFoamMesh.top_patch.fget(_rigid_mesh()) == "lid"

    m = _rigid_mesh()
    m.rigid_lid = False
    assert ofmesh.OpenFoamMesh.top_patch.fget(m) == "atmosphere"


def test_the_rigid_lid_gets_slip_and_no_prescribed_stage(tmp_path):
    """Under a rigid lid the surface is already fixed by the geometry, so prescribing
    a stage at the outlet as well would over-determine it - and the lid must not put a
    boundary layer on the top of the water column."""
    from axqua.solvers.openfoam.fields import write_fields

    class _M:
        rigid_lid = True
        n_cells = 4
        top_patch = "lid"
        inlet_patches = ["inlet-1"]
        outlet_patches = ["outlet-1"]
        cell_centres = np.zeros((4, 3))
        cell_column = np.zeros(4, dtype=int)
        column_uv = np.zeros((1, 2))
        bed_ks = None

        class grid:
            cell_xy = np.zeros((1, 2))

    write_fields(_M(), _Cfg(mode="rigid-lid"), tmp_path, outflow_stage=0.715,
                 discharges={"inlet-1": 0.135})
    u = (tmp_path / "0" / "U").read_text()
    assert "lid" in u and "slip" in u
    assert "flowRateInletVelocity" in u          # fully wet inlet, no variableHeight
    p = (tmp_path / "0" / "p_rgh").read_text()
    assert "prghPressure" not in p               # the 0.715 m stage is NOT applied
    assert "uniform 1" in (tmp_path / "0" / "alpha.water").read_text()


# --- when a rigid lid does NOT apply, and a wall that does not block --------------
#
# Both of these cost munich-vsf a 61-hour run that finished, balanced its discharge to
# -0.000 % and reported a healthy Courant number throughout, while 3,719 of its cells
# sat pinned at the velocity cap. Neither is detectable from the solver's own output.


def test_a_stepped_surface_is_reported_as_unfit_for_a_rigid_lid():
    """A lid is a wall, so where the prescribed surface drops it becomes a sluice the
    flow must squeeze under. A 1 m step drives sqrt(2 g dz) = 4.4 m/s through a reach
    whose own water moves at 0.4 - and nothing downstream of the build says so."""
    grid = _plan_grid(20, 6, 0.03)
    bed = np.zeros(grid.vert_xy.shape[0])
    smooth = bed + 0.6
    med, p99 = ofmesh.lid_steps(grid, smooth, bed)
    assert p99 < 0.05                                   # a flat surface: no steps

    stepped = np.where(grid.vert_xy[:, 0] < 0.3, 1.6, 0.6)
    med, p99 = ofmesh.lid_steps(grid, stepped, bed)
    assert p99 > 0.5                                    # a 1 m step in a 0.6 m column


def test_a_lid_steeper_than_the_water_is_deep_refuses_to_build():
    """Agreed with the main workstation: a graded warning is right for a default, but a p99 above
    1.0 means the lid is not a lid, and silently producing a number is worse than
    stopping. Two munich-vsf runs finished, balanced to -0.000%, held Courant at 0.90
    for 61 hours, and were invalid - so building anyway costs days and refusing costs
    a rebuild.

    The override exists because 1.0 is still a heuristic and a deliberate comparison
    against the two-phase answer is a legitimate thing to want.
    """
    grid = _plan_grid(20, 6, 0.03)
    bed = np.zeros(grid.vert_xy.shape[0])
    stepped = np.where(grid.vert_xy[:, 0] < 0.3, 1.6, 0.6)
    _, p99 = ofmesh.lid_steps(grid, stepped, bed)
    assert p99 > ofreport.LID_STEP_SEVERE          # the fixture is in the refusal band

    # the two grades are one pair of numbers, not two copies that can drift
    assert ofreport.LID_STEP_WARN < ofreport.LID_STEP_SEVERE


def test_the_lid_step_verdict_reaches_the_finished_run(tmp_path):
    """The applicability question can only be asked of the INPUT: it is measured from
    the *prescribed* surface, so no amount of looking at the result recovers it.

    That is why it has to be recorded at build time and read back afterwards, the
    same role surface_freedom plays for the two-phase case. Two munich-vsf runs
    finished, balanced their discharge to -0.000% and were invalid, and in both the
    output carried no trace of the build-time warning.
    """
    import json

    from axqua.solvers.openfoam import report
    from axqua.solvers.openfoam.case import BUILD_RECORD

    class _Cfg:
        class openfoam:
            mode = "rigid-lid"

    def record(**kw):
        (tmp_path / BUILD_RECORD).write_text(json.dumps(
            {"mode": "rigid-lid", "rigid_lid": True, **kw}))
        return report.lid_applicability(_Cfg(), tmp_path)

    smooth = record(lid_step_median=0.01, lid_step_p99=0.04)
    assert smooth.recorded and not smooth.doubtful and not smooth.severe
    assert "fair approximation" in " ".join(smooth.lines(_Cfg()))

    doubtful = record(lid_step_median=0.1, lid_step_p99=0.7)
    assert doubtful.doubtful and not doubtful.severe
    text = " ".join(doubtful.lines(_Cfg()))
    assert "doubtful" in text and "velocity cap" in text

    # munich-vsf's own number: the surface steps further than the water is deep
    severe = record(lid_step_median=0.3, lid_step_p99=1.8)
    assert severe.severe
    assert "DOES NOT APPLY" in " ".join(severe.lines(_Cfg()))

    # a case built before the test existed must say so rather than imply it passed
    (tmp_path / BUILD_RECORD).unlink()
    unknown = report.lid_applicability(_Cfg(), tmp_path)
    assert not unknown.recorded
    assert "unknown" in " ".join(unknown.lines(_Cfg()))


def test_a_two_phase_run_is_not_asked_the_lid_question(tmp_path):
    """Under a solved free surface the question does not arise, and answering it
    anyway would be noise in every two-phase report."""
    from axqua.solvers.openfoam import report

    class _Cfg:
        class openfoam:
            mode = "vof"

    verdict = report.lid_applicability(_Cfg(), tmp_path)
    assert verdict.rigid_lid is False
    assert verdict.lines(_Cfg()) == []


def test_a_wall_thinner_than_a_cell_still_blocks():
    """A column is blanked on its CENTER, so a baffle thinner than the lattice - or
    one that passes between two centers - used to block nothing and the mesh joined
    both sides of it. The structure is there precisely because the two sides are at
    different levels, so the hole carries the whole head difference."""
    import shapely

    polygon = shapely.geometry.box(0, 0, 1.0, 0.3)
    # A vertical-slot baffle: a 5 mm wall on a 5 cm lattice, lying between two rows of
    # cell centers, leaving a slot along the far side. Partial, because a wall across
    # the whole channel is a different case the builder already warns about.
    wall = shapely.geometry.box(0.4975, -0.1, 0.5025, 0.15)

    open_grid = ofmesh.build_plan_grid(polygon, 0.05)
    sealed = ofmesh.build_plan_grid(polygon, 0.05, blocked=wall)
    assert sealed.n_columns < open_grid.n_columns, "the wall blocked nothing"

    # Nothing spans the wall: before the seal, every row passed straight through it
    # because no cell center fell inside 5 mm of solid.
    through = ((sealed.cell_xy[:, 0] > 0.4975) & (sealed.cell_xy[:, 0] < 0.5025)
               & (sealed.cell_xy[:, 1] < 0.15))
    assert not through.any(), "the wall still leaks"
    # and the slot is open, so the two pools are still one connected domain
    assert (sealed.cell_xy[:, 1] > 0.15).any()

    # BOUNDED GROWTH. A 5 mm wall crosses at most two columns per row (it straddles
    # one cell boundary), so sealing it must not cost more than that. The rule this
    # replaced dilated every solid by half a cell diagonal instead, which blanked a
    # band two cells wide whether or not anything was at risk of leaking.
    rows = len(set(np.round(open_grid.cell_xy[:, 1], 6))) * 0.15 / 0.3
    assert open_grid.n_columns - sealed.n_columns <= 2 * rows + 2


def test_sealing_a_structure_does_not_close_the_gap_beside_it():
    """The assertion munich-vsf needed and did not have.

    Sealing walls and keeping openings are the same question asked from two sides,
    and a rule can get the first right while destroying the second. Growing every
    solid by half a cell diagonal sealed the baffles of the fishway and narrowed
    the channel past them from 2.25 m to 0.09 m - three cells - so the reach could
    not drain and the run pressurised its upstream half to 20 m of head.
    """
    import shapely

    polygon = shapely.geometry.box(0, 0, 1.0, 1.0)
    # two baffles reaching in from opposite banks, leaving a 0.30 m slot between them
    left = shapely.geometry.box(0.49, -0.1, 0.51, 0.35)
    right = shapely.geometry.box(0.49, 0.65, 0.51, 1.1)
    grid = ofmesh.build_plan_grid(polygon, 0.05,
                                  blocked=shapely.union_all([left, right]))

    # the slot is 0.30 m wide as drawn; it must still be open, and by about that much
    at_wall = np.abs(grid.cell_xy[:, 0] - 0.50) < 0.05
    open_y = grid.cell_xy[at_wall, 1]
    assert open_y.size, "the baffles closed the channel completely"
    width = open_y.max() - open_y.min() + 0.05
    assert width == pytest.approx(0.30, abs=0.06), f"slot narrowed to {width:.2f} m"


def test_the_rigid_lid_outlet_is_referenced_to_the_water_surface(tmp_path):
    """p_rgh = p - rho*(g & C), so a hydrostatic column standing at z_s carries
    p_rgh = rho*g*z_s over the whole patch - a constant, but not zero. Writing zero
    puts the zero-pressure level at the mesh datum instead of at the water surface,
    which leaves every reported pressure offset by rho*g*z_s."""
    from axqua.solvers.openfoam.fields import write_fields

    class _M:
        rigid_lid = True
        n_cells = 4
        top_patch = "lid"
        inlet_patches = ["inlet-1"]
        outlet_patches = ["outlet-1"]
        cell_centres = np.zeros((4, 3))
        cell_column = np.zeros(4, dtype=int)
        column_uv = np.zeros((1, 2))
        bed_ks = None

        class grid:
            cell_xy = np.zeros((1, 2))

    write_fields(_M(), _Cfg(mode="rigid-lid"), tmp_path, outflow_stage=0.715,
                 discharges={"inlet-1": 0.135})
    p = (tmp_path / "0" / "p_rgh").read_text()
    expected = 998.2 * 9.81 * 0.715              # 7002 Pa, not 0
    assert f"{expected:.6g}" in p, p[p.index("outlet-1"):][:200]


def test_cell_size_factor_coarsens_relative_to_the_telemac_mesh(monkeypatch):
    """The point of the factor is that one number coarsens a test run without
    editing the resolution the TELEMAC case is meshed at."""
    from axqua.solvers.openfoam import mesh as m

    cfg = _Cfg(cell_size=0.5)
    cfg.mesh = None
    monkeypatch.setattr("axqua.core.geodata.nominal_channel_size",
                        lambda _cfg: 0.5)
    assert m.plan_spacing(cfg) == pytest.approx(0.5)
    cfg.openfoam.cell_size_factor = 5.0
    assert m.plan_spacing(cfg) == pytest.approx(2.5)


# --------------------------------------------------------------------------- #
# headroom: room to disagree with the 2D seed, and the check that it was enough
# --------------------------------------------------------------------------- #


class _State:
    """A State2D stand-in carrying only the two scales headroom is built from.

    The real methods are bound onto it, so this tests the shipped arithmetic rather
    than a copy of it - and does so without a 900 MB SELAFIN.
    """

    def __init__(self, speed=1.0, depth=0.5):
        from axqua.solvers.openfoam.hotstart import State2D

        self._speed, self._depth = speed, depth
        self.headroom = State2D.headroom.__get__(self)
        self.lateral_margin = State2D.lateral_margin.__get__(self)

    def velocity_scale(self, wet_depth=0.01):
        return self._speed

    def depth_scale(self, wet_depth=0.01):
        return self._depth


def _state(speed=1.0, depth=0.5):
    return _State(speed, depth)


def test_headroom_is_the_velocity_head_plus_a_depth_allowance():
    """The surface must be able to rise by what the flow could actually convert."""
    fast = _state(speed=3.0, depth=1.0)
    # 3^2/(2g) = 0.459 m of velocity head, + 0.25 x 1.0 m of depth allowance
    assert fast.headroom(0.0) == pytest.approx(0.459 + 0.25, rel=0.02)


def test_the_configured_freeboard_is_a_floor_not_a_ceiling():
    """No case may end up with LESS air than it asked for - the derivation can only
    give the surface more room, never take it away."""
    slow = _state(speed=0.5, depth=0.2)
    assert slow.headroom(0.0) < 0.5
    assert slow.headroom(0.5) == pytest.approx(0.5)


def test_lateral_margin_turns_a_surface_rise_into_plan_distance():
    """A surface free to rise is free to spread; on a 10% bank a rise of h moves the
    water line 10h, and a footprint trimmed to the 2D line would stop it with a wall."""
    s = _state(speed=3.0, depth=1.0)
    assert s.lateral_margin(0.0, bank_slope=0.1) == pytest.approx(
        s.headroom(0.0) * 10, rel=1e-6)
    assert s.lateral_margin(50.0, bank_slope=0.1) == pytest.approx(50.0)


def test_fixed_mode_and_rigid_lid_bypass_the_derivation():
    from axqua.solvers.openfoam.mesh import resolve_headroom, resolve_margin

    fast = _state(speed=3.0, depth=1.0)
    auto = _Cfg(freeboard=0.5, wet_margin=5.0)
    assert resolve_headroom(auto, fast) > 0.5          # derived
    assert resolve_margin(auto, fast) > 5.0

    fixed = _Cfg(freeboard=0.5, wet_margin=5.0, headroom_mode="fixed")
    assert resolve_headroom(fixed, fast) == pytest.approx(0.5)
    assert resolve_margin(fixed, fast) == pytest.approx(5.0)

    rigid = _Cfg(freeboard=0.5, mode="rigid-lid")
    assert resolve_headroom(rigid, fast) == pytest.approx(0.5)   # unused anyway
    assert resolve_headroom(auto, None) == pytest.approx(0.5)    # cold build


def test_surface_freedom_reads_the_monitors_and_names_the_knob(tmp_path):
    """A run that pressed against the lid is constrained by a MESH decision, and
    nothing else in the output would say so."""
    from axqua.solvers.openfoam.report import surface_freedom

    def monitor(name, values, area=1000.0, t0=100):
        d = tmp_path / "postProcessing" / name / "0"
        d.mkdir(parents=True)
        (d / "surfaceFieldValue.dat").write_text(
            f"# Region type : patch x\n# Area   : {area}\n"
            "# Time areaIntegrate(alpha.water)\n"
            + "".join(f"{t0 + i}\t{v}\n" for i, v in enumerate(values)))

    monitor("lidContact", [0.0, 0.0, 12.5, 4.0])
    monitor("wallContact", [0.0, 0.0, 0.0, 0.0])

    verdict = surface_freedom(_Cfg(), tmp_path)
    assert verdict.measured and not verdict.free
    assert verdict.lid_area == pytest.approx(12.5)      # the PEAK, not the last
    assert verdict.lid_fraction == pytest.approx(0.0125)
    text = " ".join(verdict.lines(_Cfg()))
    assert "freeboard" in text and "not physical" in text


def test_the_verdict_is_written_to_a_file_beside_the_csv(tmp_path):
    """Logging it is not enough - that is the failure this whole thread is about. A
    finished run has to carry its own verdict, so a reader who comes back to it a
    week later finds the lid warning next to the discharge plot."""
    import json

    from axqua.solvers.openfoam.case import BUILD_RECORD
    from axqua.solvers.openfoam.report import write_report

    for name, values in (("Q_inlet-1", [0.0, 0.135, 0.135]),
                         ("Q_outlet-1", [0.0, -0.130, -0.135])):
        d = tmp_path / "postProcessing" / name / "0"
        d.mkdir(parents=True)
        (d / "surfaceFieldValue.dat").write_text(
            "# Area   : 10\n# Time\tsum(phi)\n"
            + "".join(f"{i}\t{v}\n" for i, v in enumerate(values)))
    (tmp_path / BUILD_RECORD).write_text(json.dumps(
        {"mode": "rigid-lid", "rigid_lid": True,
         "lid_step_median": 0.3, "lid_step_p99": 1.8}))

    from axqua.config import Boundaries

    cfg = _Cfg(mode="rigid-lid")
    cfg.boundaries = Boundaries(prescribed_flowrate=0.135)
    history, written = write_report(cfg, tmp_path, out_dir=tmp_path)
    assert history.time.size == 3
    verdict = tmp_path / "run-verdict.txt"
    assert verdict in written
    text = verdict.read_text()
    assert "DOES NOT APPLY" in text            # the build-time finding, in the result
    assert "discharge balance" in text         # ...next to the run's own numbers


def test_the_wall_tolerance_absorbs_the_inflow_and_outflow_corners(tmp_path):
    """The domain has to end somewhere, and at the inlet and outlet the channel runs
    into that edge - so a threshold of zero would report every healthy run as boxed
    in. Judged as a fraction, which also means the same thing on a side channel and
    on a full reach."""
    from axqua.solvers.openfoam.report import surface_freedom

    def monitor(name, peak, area):
        # after the spin-up: the verdict deliberately ignores samples inside it
        d = tmp_path / "postProcessing" / name / "0"
        d.mkdir(parents=True)
        (d / "surfaceFieldValue.dat").write_text(
            f"# Area   : {area}\n# Time\tvalue\n100\t0.0\n101\t{peak}\n")

    monitor("lidContact", 0.0, 4000.0)
    monitor("wallContact", 14.0, 1450.0)       # ~1% of the banks patch

    verdict = surface_freedom(_Cfg(), tmp_path)
    assert verdict.wall_area == pytest.approx(14.0)
    assert not verdict.hit_wall and verdict.free
    assert "free" in " ".join(verdict.lines(_Cfg()))


def test_surface_freedom_is_honest_about_the_rigid_lid(tmp_path):
    """There the surface never had freedom to lose, so 'free' would be a lie."""
    from axqua.solvers.openfoam.report import surface_freedom

    verdict = surface_freedom(_Cfg(mode="rigid-lid"), tmp_path)
    assert verdict.prescribed
    assert "prescribed" in " ".join(verdict.lines(_Cfg(mode="rigid-lid")))


def test_no_monitors_reports_nothing_rather_than_a_clean_bill(tmp_path):
    """An unrun case must not read as 'the surface was free'."""
    from axqua.solvers.openfoam.report import surface_freedom

    verdict = surface_freedom(_Cfg(), tmp_path)
    assert not verdict.measured
    assert verdict.lines(_Cfg()) == []


def test_the_monitors_are_written_for_vof_and_skipped_under_a_rigid_lid():
    from axqua.solvers.openfoam.dicts import control_dict, stages

    cfg = _Cfg()
    text = control_dict(cfg, stages(cfg)[1], patches=["inlet-1"],
                        boundary_patches=("atmosphere", "banks"))
    assert "lidContact" in text and "wallContact" in text
    assert "areaIntegrate" in text

    rigid = _Cfg(mode="rigid-lid")
    text = control_dict(rigid, stages(rigid)[0], patches=["inlet-1"],
                        boundary_patches=("lid", "banks"))
    assert "lidContact" not in text


# --------------------------------------------------------------------------- #
# the 3D seed: a velocity profile instead of one number per column
# --------------------------------------------------------------------------- #


def _write_3d_slf(path, *, nplan=3, npoin2=4):
    """A minimal 3D SERAFIN, written the way TELEMAC-3D actually writes one.

    In particular NPLAN goes in **IPARAM(7)** and the dims record's fourth slot is
    left at 1 - verified against a real r3d.slf (iparam[6] = 5, dims[3] = 1). The
    first version of this fixture set both, which hid the fact that the reader was
    looking in the wrong place and reported every real 3D result as 2D.
    """
    import struct

    def record(payload: bytes) -> bytes:
        return struct.pack(">i", len(payload)) + payload + struct.pack(">i",
                                                                      len(payload))

    names = ["ELEVATION Z", "VELOCITY U", "VELOCITY V"]
    npoin = npoin2 * nplan
    x = np.tile(np.arange(npoin2, dtype=float), nplan)
    y = np.zeros(npoin)
    # levels 0, 1, 2 m; velocity growing with height (a sheared column)
    z = np.repeat(np.arange(nplan, dtype=float), npoin2)
    u = np.repeat(np.arange(nplan, dtype=float) + 1.0, npoin2)   # 1, 2, 3 m/s
    v = np.zeros(npoin)

    with open(path, "wb") as f:
        f.write(record(f"{'test 3d':<72}".encode() + b"SERAFIND"))
        f.write(record(np.array([len(names), 0], dtype=">i4").tobytes()))
        for name in names:
            f.write(record(f"{name:<16}{'M':<16}".encode()))
        iparam = np.zeros(10, dtype=">i4")
        iparam[6] = nplan
        iparam[9] = 1                       # a DATE record follows
        f.write(record(iparam.tobytes()))
        f.write(record(np.array([1, 1, 1, 1, 1, 1], dtype=">i4").tobytes()))
        f.write(record(np.array([1, npoin, 6, 1], dtype=">i4").tobytes()))  # NOT nplan
        f.write(record(np.ones(6, dtype=">i4").tobytes()))
        f.write(record(np.zeros(npoin, dtype=">i4").tobytes()))
        f.write(record(x.astype(">f8").tobytes()))
        f.write(record(y.astype(">f8").tobytes()))
        f.write(record(np.array([0.0], dtype=">f8").tobytes()))
        for values in (z, u, v):
            f.write(record(values.astype(">f8").tobytes()))
    return path


def test_read_slf_unrolls_a_3d_result_onto_its_plan_nodes(tmp_path):
    """SERAFIN stores a 3D field plane by plane over the same 2D mesh; leaving it
    flat would make every consumer re-derive npoin2 from the dims record."""
    from axqua.core.selafin import read_slf

    data = read_slf(_write_3d_slf(tmp_path / "r3d.slf", nplan=3, npoin2=4))
    # from IPARAM(7), not the dims record - see _write_3d_slf
    assert data["nplan"] == 3
    assert data["x"].size == 4                       # cut back to the plan nodes
    assert data["values"]["VELOCITY U"].shape == (3, 4)
    assert data["values"]["VELOCITY U"][:, 0].tolist() == [1.0, 2.0, 3.0]


def test_a_2d_result_is_untouched_by_the_3d_path(tmp_path):
    """nplan == 1 must stay exactly as it was: flat values, no reshape."""
    from axqua.core.selafin import read_slf, write_geometry

    path = write_geometry(tmp_path / "geometry.slf",
                          x=np.array([0.0, 1.0, 0.0]), y=np.array([0.0, 0.0, 1.0]),
                          ikle=np.array([[1, 2, 3]]), ipobo=np.array([1, 2, 3]),
                          bottom=np.array([1.0, 1.0, 1.0]))
    data = read_slf(path)
    assert data["nplan"] == 1
    assert data["values"]["BOTTOM"].shape == (3,)


def test_the_3d_seed_carries_the_profile_and_a_true_depth_average(tmp_path):
    """The depth-average must integrate over the levels' actual elevations, not
    average the levels - sigma layers are equal only where the depth is."""
    from axqua.solvers.openfoam.hotstart import State2D

    state = State2D.from_slf(_write_3d_slf(tmp_path / "r3d.slf"))
    assert state.has_profile
    assert state.bottom[0] == pytest.approx(0.0)
    assert state.surface[0] == pytest.approx(2.0)
    assert state.depth[0] == pytest.approx(2.0)
    # u = 1, 2, 3 over z = 0, 1, 2 -> trapezoidal mean is exactly 2.0
    assert state.u[0] == pytest.approx(2.0)


def test_sample_profile_interpolates_in_z_and_holds_the_ends(tmp_path):
    """Below the bed and above the surface there is nothing to continue, and a
    linear extrapolation there would invent a jet."""
    from axqua.solvers.openfoam.hotstart import State2D

    state = State2D.from_slf(_write_3d_slf(tmp_path / "r3d.slf"))
    xy = np.array([[0.0, 0.0]] * 4)
    uv = state.sample_profile(xy, np.array([0.0, 0.5, 2.0, 9.0]))
    assert uv[:, 0] == pytest.approx([1.0, 1.5, 3.0, 3.0])   # last one is HELD


def test_a_2d_seed_still_answers_sample_profile(tmp_path):
    """So a caller never has to ask which kind of seed it was handed."""
    from axqua.solvers.openfoam.hotstart import State2D

    flat = State2D(x=np.array([0.0, 1.0]), y=np.array([0.0, 0.0]),
                   triangles=np.zeros((0, 3), dtype=int),
                   depth=np.array([1.0, 1.0]), surface=np.array([1.0, 1.0]),
                   bottom=np.array([0.0, 0.0]), u=np.array([2.0, 2.0]),
                   v=np.array([0.0, 0.0]))
    assert not flat.has_profile
    uv = flat.sample_profile(np.array([[0.0, 0.0], [0.0, 0.0]]),
                             np.array([0.1, 0.9]))
    assert uv[:, 0] == pytest.approx([2.0, 2.0])    # same at every elevation


def test_initial_velocity_varies_over_the_depth_with_a_3d_seed(tmp_path):
    """The whole point of pre_run.dimension: 3d. Verified against a real telemac3d
    result (inn-kb08, 5 sigma planes): the seed spans 0.074 m/s at the bed to
    0.390 m/s at the surface where a 2D seed gives a uniform 0.251 m/s."""
    from axqua.solvers.openfoam.fields import initial_velocity
    from axqua.solvers.openfoam.hotstart import State2D

    state = State2D.from_slf(_write_3d_slf(tmp_path / "r3d.slf"))   # u = 1, 2, 3
    n = 3
    z = np.array([0.0, 1.0, 2.0])

    class _Grid:
        cell_xy = np.array([[0.0, 0.0]])

    class _M:
        grid = _Grid()
        n_cells = n
        cell_column = np.zeros(n, dtype=int)
        cell_centres = np.column_stack([np.zeros(n), np.zeros(n), z])
        column_uv = np.array([[2.0, 0.0]])          # the depth-averaged value

    profiled = initial_velocity(_M(), np.ones(n), state)
    assert profiled[:, 0] == pytest.approx([1.0, 2.0, 3.0])

    state.u3d = state.v3d = state.z3d = None        # same seed, depth-averaged
    flat = initial_velocity(_M(), np.ones(n), state)
    assert flat[:, 0] == pytest.approx([2.0, 2.0, 2.0])


# --------------------------------------------------------------------------- #
# openfoam.roi: the 3D domain as a sub-model of the 2D reach
# --------------------------------------------------------------------------- #


def _roi_file(tmp_path, poly, name="roi-fishpass.gpkg"):
    gpd = pytest.importorskip("geopandas")
    path = tmp_path / name
    gpd.GeoDataFrame({"name": ["fishpass"]}, geometry=[poly]).to_file(path,
                                                                     driver="GPKG")
    return path


def test_openfoam_roi_overrides_the_case_boundary(tmp_path):
    """A 3D run is often worth having over a short stretch of a reach the 2D model
    covers in full - a structure, a fishway. Cropping through geodata.boundary would
    re-cut the 2D mesh the seed comes from, so the override is separate."""
    shapely = pytest.importorskip("shapely.geometry")

    crop = shapely.box(0.0, 40.0, 30.0, 70.0)
    path = _roi_file(tmp_path, crop)

    class _OF:
        roi = path

    class _Cfg:
        openfoam = _OF()

    polygon, label = ofmesh._openfoam_roi(_Cfg())
    assert polygon.bounds == pytest.approx((0.0, 40.0, 30.0, 70.0))
    assert "roi-fishpass.gpkg" in label


def test_without_the_override_the_case_boundary_is_used(monkeypatch):
    sentinel = object()
    monkeypatch.setattr(ofmesh, "dataset",
                        lambda cfg: type("D", (), {"roi_polygon": lambda s: sentinel})())

    class _OF:
        roi = None

    class _Cfg:
        openfoam = _OF()

    polygon, label = ofmesh._openfoam_roi(_Cfg())
    assert polygon is sentinel
    assert label == "the full ROI boundary"


def test_a_missing_sub_model_roi_says_so_rather_than_meshing_the_whole_reach(tmp_path):
    """Silently falling back would mesh the full reach - millions of cells and days of
    interFoam - for a typo in a path."""
    from axqua.core import errors

    class _OF:
        roi = tmp_path / "not-written-yet.gpkg"

    class _Cfg:
        openfoam = _OF()

    with pytest.raises(errors.GeodataError, match="does not exist") as caught:
        ofmesh._openfoam_roi(_Cfg())
    assert "Around structures" in caught.value.remedy


# --------------------------------------------------------------------------- #
# per-patch outlet stage (a sub-model crop has several open faces)
# --------------------------------------------------------------------------- #
def test_scalar_outlet_stage_broadcasts_to_every_patch():
    from axqua.solvers.openfoam.fields import outlet_stages

    assert outlet_stages(375.5, ["outlet-1", "outlet-2"]) == {
        "outlet-1": 375.5, "outlet-2": 375.5}


def test_no_outlet_stage_means_a_free_outfall():
    from axqua.solvers.openfoam.fields import outlet_stages

    assert outlet_stages(None, ["outlet-1"]) is None


def test_per_patch_outlet_stage_is_kept_distinct():
    """The KB15 crop's three open faces span 1.18 m of the parent's surface."""
    from axqua.solvers.openfoam.fields import outlet_stages

    got = outlet_stages({"outlet-1": 375.007, "outlet-2": 375.6, "outlet-3": 376.183},
                        ["outlet-1", "outlet-2", "outlet-3"])
    assert got["outlet-1"] == 375.007 and got["outlet-3"] == 376.183
    assert max(got.values()) - min(got.values()) == pytest.approx(1.176)


def test_an_incomplete_outlet_mapping_is_refused():
    """Defaulting the omitted patch would reintroduce the exact bug this prevents."""
    from axqua.solvers.openfoam.fields import outlet_stages

    with pytest.raises(ValueError, match="no level"):
        outlet_stages({"outlet-1": 375.0}, ["outlet-1", "outlet-2"])


def test_outflow_description_reports_the_spread():
    """The spread is what says whether one scalar would have been acceptable."""
    from axqua.solvers.openfoam.case import _describe_outflow

    assert _describe_outflow(None) == "free outfall"
    assert "375.500" in _describe_outflow(375.5)
    shared = _describe_outflow({"a": 375.5, "b": 375.5})
    assert "every outlet" in shared
    spread = _describe_outflow({"a": 375.007, "b": 376.183})
    assert "spread 1.176 m" in spread


# --------------------------------------------------------------------------- #
# the three things that let a ruined run read as healthy on munich-vsf
# --------------------------------------------------------------------------- #

def test_the_lid_monitor_reports_flux_because_area_is_the_wrong_scale(tmp_path):
    """0.47% of the lid wet sounds like rounding; it was venting FIFTEEN TIMES the
    discharge. Area says how much of the lid is touched, flux says whether the result
    survives, and only the second is a verdict."""
    from axqua.solvers.openfoam.report import surface_freedom

    class _WithQ(_Cfg):
        class boundaries:
            prescribed_flowrate = 0.135

    def monitor(name, peak, area):
        d = tmp_path / "postProcessing" / name / "0"
        d.mkdir(parents=True)
        (d / "surfaceFieldValue.dat").write_text(
            f"# Area   : {area}\n# Time\tvalue\n100\t0.0\n101\t{peak}\n")

    # exactly what the 0.03 m run reported at t=90
    monitor("lidContact", 0.5605, 119.39)      # 0.47% of the lid: under the AREA bar
    monitor("wallContact", 0.0, 168.91)
    monitor("lidLeak", 1.6692, 119.39)         # ...while leaking 12x the discharge

    verdict = surface_freedom(_WithQ(), tmp_path)
    assert verdict.lid_leak == pytest.approx(1.6692)
    assert verdict.leak_fraction == pytest.approx(1.6692 / 0.135, rel=1e-6)
    assert verdict.hit_lid and not verdict.free
    text = " ".join(verdict.lines(_WithQ()))
    assert "LEFT through the lid" in text and "spurious circulation" in text


def test_a_lid_touched_without_leaking_is_not_a_leak_finding(tmp_path):
    """Negative samples are air drawn back IN, which is what an atmosphere patch is
    for; only the positive part is water lost. A run whose lid is merely brushed must
    not be condemned by the new check."""
    from axqua.solvers.openfoam.report import surface_freedom

    class _WithQ(_Cfg):
        class boundaries:
            prescribed_flowrate = 0.135

    def monitor(name, values, area):
        d = tmp_path / "postProcessing" / name / "0"
        d.mkdir(parents=True)
        (d / "surfaceFieldValue.dat").write_text(
            f"# Area   : {area}\n# Time\tvalue\n"
            + "".join(f"{100 + i}\t{v}\n" for i, v in enumerate(values)))

    monitor("lidContact", [0.0, 0.02], 119.39)        # 0.017%, under the area bar
    monitor("wallContact", [0.0, 0.0], 168.91)
    monitor("lidLeak", [-0.4, -0.2, 0.0005], 119.39)  # air in, then a trickle out

    verdict = surface_freedom(_WithQ(), tmp_path)
    assert verdict.lid_leak == pytest.approx(0.0005)
    assert not verdict.hit_lid and verdict.free


def _top_monitors(tmp_path, leak, *, contact=0.04):
    """The monitors of a run of 2.4 m3/s whose surface never reached the top."""
    for name, values, area in (("lidContact", [contact] * len(leak), 20892.0),
                               ("wallContact", [0.0] * len(leak), 5000.0),
                               ("lidLeak", leak, 20892.0)):
        d = tmp_path / "postProcessing" / name / "0"
        d.mkdir(parents=True)
        (d / "surfaceFieldValue.dat").write_text(
            f"# Area   : {area}\n# Time\tvalue\n"
            + "".join(f"{100 + 5 * i}\t{v}\n" for i, v in enumerate(values)))

    class _WithQ(_Cfg):
        class boundaries:
            prescribed_flowrate = 2.4

    return _WithQ()


def test_water_lost_as_traces_in_the_air_is_not_a_freeboard_finding(tmp_path):
    """The Isar example at 1 m lost water through the top for the whole run while
    its surface never came near it (0.04 m2 of 20,892 m2 of the top ever wet). The
    verdict blamed the freeboard and said "up to 0.0 m2"; the water left as traces
    of alpha in the air, which a higher lid does not address."""
    from axqua.solvers.openfoam.report import surface_freedom

    cfg = _top_monitors(tmp_path, [0.041, 0.035, 0.030, 0.030])
    verdict = surface_freedom(cfg, tmp_path)
    assert not verdict.touched_lid and verdict.leaking and not verdict.free
    assert verdict.lid_leak == pytest.approx(0.041)                # the peak
    assert verdict.leak_fraction == pytest.approx(0.030 / 2.4)     # the second half
    text = " ".join(verdict.lines(cfg))
    assert "THROUGH THE TOP" in text and "traces of water in the air" in text
    assert "freeboard" not in text and "CONSTRAINED" not in text


def test_a_loss_below_the_tolerance_is_reported_with_a_free_surface(tmp_path):
    """Judged on the mean, not on one sample: 0.8 % on average with single samples
    of 1.7 % is a free surface that loses 0.8 %, and the line says so."""
    from axqua.solvers.openfoam.report import surface_freedom

    cfg = _top_monitors(tmp_path, [0.041, 0.019, 0.019, 0.020])
    verdict = surface_freedom(cfg, tmp_path)
    assert verdict.free
    text = " ".join(verdict.lines(cfg))
    assert "free" in text and "0.81%" in text and "1.71%" in text


def test_the_balance_counts_the_water_that_leaves_through_the_top(tmp_path):
    """A run that loses water through the top is steady when the inflow equals the
    outflow plus that loss. Without it the balance of the Isar example could not
    close and the report asked for a longer run that would not have helped."""
    from axqua.solvers.openfoam.report import analyse

    n = 12
    for name, value in (("Q_inlet_1", -2.4), ("Q_outlet_1", 2.38), ("lidLeak", 0.02)):
        d = tmp_path / "postProcessing" / name / "0"
        d.mkdir(parents=True)
        (d / "surfaceFieldValue.dat").write_text(
            "# Area   : 10\n# Time\tvalue\n"
            + "".join(f"{100 + 5 * i}\t{value}\n" for i in range(n)))

    class _WithQ(_Cfg):
        class boundaries:
            prescribed_flowrate = 2.4

    history = analyse(_WithQ(), tmp_path)
    assert history.top is not None
    np.testing.assert_allclose(history.imbalance, 0.0, atol=1e-12)
    assert history.converged
    assert any("through top" in line for line in history.lines())


def test_an_old_run_without_the_leak_monitor_still_reads(tmp_path):
    """The monitor is new; results already on disk predate it. A missing folder is
    zero, not a crash and not a failure - the area check still stands alone."""
    from axqua.solvers.openfoam.report import surface_freedom

    d = tmp_path / "postProcessing" / "lidContact" / "0"
    d.mkdir(parents=True)
    (d / "surfaceFieldValue.dat").write_text(
        "# Area   : 119.39\n# Time\tvalue\n100\t0.0\n101\t0.5605\n")

    verdict = surface_freedom(_Cfg(), tmp_path)
    assert verdict.lid_leak == 0.0
    assert verdict.hit_lid          # 0.47% still trips the AREA bar on its own


def test_the_inlet_shortfall_is_reported_because_the_balance_cannot_see_it():
    """The flow-rate condition controls the MIXTURE flux, so the water delivered is
    short by the smearing of the inlet interface. Inflow and outflow are short by the
    same amount, so the balance closes and says nothing."""
    import numpy as np
    from axqua.solvers.openfoam.report import DischargeHistory

    t = np.arange(20.0)
    water_in = np.full(20, -0.1109)          # measured on munich-vsf at t=90
    history = DischargeHistory(
        time=t, per_patch={"inlet-1": water_in, "outlet-1": -water_in},
        inflow=water_in, outflow=-water_in, target=0.135)

    assert history.delivered == pytest.approx(0.1109 / 0.135, rel=1e-6)
    text = " ".join(history.lines())
    assert "DELIVERS ONLY 82.1%" in text
    # and the balance it hides behind is perfect
    assert abs(history.final_imbalance) < 1e-12


def test_a_sharp_inlet_delivers_what_it_was_asked_and_says_nothing():
    import numpy as np
    from axqua.solvers.openfoam.report import DischargeHistory

    t = np.arange(20.0)
    q = np.full(20, -0.135)
    history = DischargeHistory(time=t, per_patch={"inlet-1": q},
                               inflow=q, outflow=-q, target=0.135)
    assert history.delivered == pytest.approx(1.0)
    assert "DELIVERS ONLY" not in " ".join(history.lines())


def test_interisofoam_gets_isoadvector_instead_of_mules():
    """Geometric advection has no compression flux, so none of the MULES machinery
    applies - and the entries that do apply are different ones, not a subset."""
    from axqua.solvers.openfoam.dicts import fv_solution, stages

    cfg = _Cfg(mode="vof", solver="interIsoFoam")
    run = [s for s in stages(cfg) if s.name == "run"][0]
    text = fv_solution(cfg, run)

    assert "reconstructionScheme plicRDF;" in text      # the default, PLIC
    assert "MULESCorr" not in text
    assert "nAlphaCorr" not in text and "alphaApplyPrevCorr" not in text
    # ...but cAlpha must survive, unused: interfaceProperties reads it on
    # construction and the run aborts without it
    assert "cAlpha          1;" in text


def test_interfoam_is_untouched_by_the_isoadvector_branch():
    from axqua.solvers.openfoam.dicts import fv_solution, stages

    cfg = _Cfg(mode="vof")
    run = [s for s in stages(cfg) if s.name == "run"][0]
    text = fv_solution(cfg, run)
    assert "MULESCorr       yes;" in text
    assert "reconstructionScheme" not in text


def test_an_unknown_reconstruction_scheme_is_refused_not_passed_through():
    """OpenFOAM would abort at run time with a list of valid names; this fails at
    build time, before a job is queued."""
    import pytest as _pytest

    from axqua.solvers.openfoam.dicts import fv_solution, stages

    cfg = _Cfg(mode="vof", solver="interIsoFoam")
    cfg.openfoam.iso_reconstruction = "plic"      # near-miss for plicRDF
    run = [s for s in stages(cfg) if s.name == "run"][0]
    with _pytest.raises(ValueError, match="iso_reconstruction"):
        fv_solution(cfg, run)


def test_a_restarted_run_is_read_whole_not_just_its_first_leg(tmp_path):
    """A restart does not append: OpenFOAM opens `surfaceFieldValue_0.dat` beside
    the existing file. Every aXqua case is staged, so reading only the unsuffixed
    name reports the SPIN-UP and silently discards the run - which is exactly what
    happened on the dx45 pair, reporting 8 samples to t=8 on a run at t=23.8."""
    from axqua.solvers.openfoam.report import read_monitors

    d = tmp_path / "postProcessing" / "Q_inlet_1" / "0"
    d.mkdir(parents=True)
    (d / "surfaceFieldValue.dat").write_text(
        "# Time\tsum(phi)\n1\t-0.10\n2\t-0.11\n")
    (d / "surfaceFieldValue_0.dat").write_text(
        "# Time\tsum(phi)\n2\t-0.11\n3\t-0.13\n4\t-0.135\n")

    time, value = read_monitors(tmp_path)["inlet-1"]
    assert time.tolist() == [1.0, 2.0, 3.0, 4.0]        # both legs, t=2 not doubled
    assert value[-1] == pytest.approx(-0.135)


def test_the_verdict_waits_for_the_spinup_instead_of_reporting_it(tmp_path):
    """The spin-up fills a near-dry domain against a prescribed stage; it is violent
    by construction. Its peaks condemned both dx45 runs at 7.4 m3/s through the lid
    while the settled question was still open."""
    from axqua.solvers.openfoam.report import surface_freedom

    class _WithQ(_Cfg):
        class boundaries:
            prescribed_flowrate = 0.135

    cfg = _WithQ(mode="vof", spinup_time=8)

    def monitor(name, rows, area):
        d = tmp_path / "postProcessing" / name / "0"
        d.mkdir(parents=True)
        (d / "surfaceFieldValue.dat").write_text(
            f"# Area   : {area}\n# Time\tvalue\n"
            + "".join(f"{t}\t{v}\n" for t, v in rows))

    # a violent spin-up, and nothing past it yet
    monitor("lidContact", [(1, 0.0), (4, 9.9), (8, 8.0)], 119.39)
    monitor("wallContact", [(1, 0.0), (4, 90.0), (8, 80.0)], 168.91)
    monitor("lidLeak", [(1, 0.0), (4, 7.4), (8, 6.0)], 119.39)

    verdict = surface_freedom(cfg, tmp_path)
    assert not verdict.settled
    assert verdict.lid_leak == 0.0 and verdict.lid_area == 0.0
    text = " ".join(verdict.lines(cfg))
    assert "no verdict yet" in text
    # and crucially it must NOT read as an all-clear
    assert "free" not in text and "CONSTRAINED" not in text


def test_once_past_the_spinup_only_the_run_is_judged(tmp_path):
    """Same violent spin-up, now with a calm run after it: the verdict is the run's."""
    from axqua.solvers.openfoam.report import surface_freedom

    class _WithQ(_Cfg):
        class boundaries:
            prescribed_flowrate = 0.135

    cfg = _WithQ(mode="vof", spinup_time=8)

    def monitor(name, rows, area):
        d = tmp_path / "postProcessing" / name / "0"
        d.mkdir(parents=True)
        (d / "surfaceFieldValue.dat").write_text(
            f"# Area   : {area}\n# Time\tvalue\n"
            + "".join(f"{t}\t{v}\n" for t, v in rows[:2]))
        (d / "surfaceFieldValue_0.dat").write_text(
            f"# Area   : {area}\n# Time\tvalue\n"
            + "".join(f"{t}\t{v}\n" for t, v in rows[2:]))

    monitor("lidContact", [(1, 9.9), (8, 8.0), (10, 0.0), (20, 0.01)], 119.39)
    monitor("wallContact", [(1, 90.0), (8, 80.0), (10, 1.0), (20, 1.2)], 168.91)
    monitor("lidLeak", [(1, 7.4), (8, 6.0), (10, 0.0), (20, 0.0002)], 119.39)

    verdict = surface_freedom(cfg, tmp_path)
    assert verdict.settled
    assert verdict.lid_leak == pytest.approx(0.0002)   # the run's peak, not 7.4
    assert verdict.lid_area == pytest.approx(0.01)
    assert verdict.free


def test_the_discharge_monitors_use_weightedsum_not_sum():
    """ESI makes weighting a SEPARATE OPERATION: `typeWeighted` is a bitmask on the
    operationType enum and `opSum` is not in it, so `operation sum` ignores
    weightField and reports the MIXTURE flux. Foundation v9 applied the weight to
    plain sum, so the v9 -> v2406 move silently changed what every discharge monitor
    measured. Caught by an impossibility: the lid reported 7.69 m3/s of water leaving
    through 0.1 m2 of wetted area, which needs 77 m/s against a 6 m/s cap."""
    from axqua.solvers.openfoam.dicts import control_dict, stages

    cfg = _Cfg(mode="vof")
    run = [s for s in stages(cfg) if s.name == "run"][0]
    text = control_dict(cfg, run, patches=["inlet-1", "outlet-1"],
                        boundary_patches=("atmosphere", "banks"))

    # every monitor that carries a weightField must use the weighted operation
    for block in text.split("weightField     alpha.water;")[:-1]:
        assert block.rstrip().endswith("operation       weightedSum;"), block[-200:]
    assert "operation       sum;\n        weightField" not in text
    # all three of them: the two discharges and the lid leak
    assert text.count("operation       weightedSum;") == 3


def test_a_stepped_lid_is_refused_for_the_single_phase_surface(caplog):
    """waveSurfacePressure moves the surface along the FACE NORMAL and then reads only
    its vertical part, so a steep top face displaces water sideways instead of up.
    On munich-vsf (14 slots, so a stepped lid) that drained zeta from 0.33 m to
    -2.9 m in one second of simulated time."""
    import logging
    import types

    import numpy as np

    from axqua.solvers.openfoam import potential

    # two faces: one horizontal, one near-vertical
    pts = np.array([
        [0, 0, 1.0], [1, 0, 1.0], [1, 1, 1.0], [0, 1, 1.0],      # flat
        [2, 0, 1.0], [2, 0, 2.0], [2, 1, 2.0], [2, 1, 1.0],      # vertical
    ], dtype=float)
    faces = np.array([[0, 1, 2, 3], [4, 5, 6, 7]])
    pm = types.SimpleNamespace(
        points=pts, faces=faces,
        patch_face_ids=lambda name: np.array([0, 1]))
    mesh = types.SimpleNamespace(polymesh=pm)

    with caplog.at_level(logging.WARNING, logger="axqua"):
        steep, flattest = potential.check_lid_is_flat_enough(mesh)
    assert steep == pytest.approx(0.5)          # one of the two
    assert flattest == pytest.approx(0.0, abs=1e-12)
    assert "DOES NOT APPLY TO THIS LID" in caplog.text
    assert "mode: vof" in caplog.text


def test_a_flat_lid_passes_without_a_warning(caplog):
    import logging
    import types

    import numpy as np

    from axqua.solvers.openfoam import potential

    pts = np.array([[0, 0, 1.0], [1, 0, 1.0], [1, 1, 1.0], [0, 1, 1.0]], dtype=float)
    pm = types.SimpleNamespace(points=pts, faces=np.array([[0, 1, 2, 3]]),
                               patch_face_ids=lambda name: np.array([0]))
    with caplog.at_level(logging.WARNING, logger="axqua"):
        steep, flattest = potential.check_lid_is_flat_enough(
            types.SimpleNamespace(polymesh=pm))
    assert steep == 0.0 and flattest == pytest.approx(1.0)
    assert "DOES NOT APPLY" not in caplog.text


# --------------------------------------------------------------------------- #
# the outlet that let the air phase circulate
# --------------------------------------------------------------------------- #

def test_the_outlet_is_walled_above_the_tailwater():
    """An outlet spans bed to lid, so above the tailwater it is an open pressure
    boundary to AIR - and with the lid open too the air phase gets a free loop through
    the domain. On munich-vsf that loop grew 7.0 -> 9.7 m3/s and eventually reversed
    the outlet, which is how every leg lost its result at about t=40."""
    import numpy as np

    from axqua.solvers.openfoam.mesh import split_outlet_above_tailwater

    # six faces of one column, stacked from 0.1 to 1.1 m
    centres = np.zeros((6, 3))
    centres[:, 2] = [0.1, 0.3, 0.5, 0.7, 0.9, 1.1]
    owner = np.arange(6)

    keep, walled = split_outlet_above_tailwater(owner, centres, stage=0.5, margin=0.25)
    # open up to 0.75, walled above it
    assert keep.tolist() == [True, True, True, True, False, False]
    assert walled.tolist() == [False, False, False, False, True, True]
    assert not (keep & walled).any()          # a partition, nothing counted twice


def test_an_outlet_entirely_above_the_tailwater_is_left_open(caplog):
    """Sealing every face would close the only way out of the domain. That is a
    configuration error worth saying, not something to act on silently."""
    import logging

    import numpy as np

    from axqua.solvers.openfoam.mesh import split_outlet_above_tailwater

    centres = np.zeros((3, 3))
    centres[:, 2] = [2.0, 2.2, 2.4]
    with caplog.at_level(logging.WARNING, logger="axqua"):
        keep, walled = split_outlet_above_tailwater(
            np.arange(3), centres, stage=0.5, margin=0.25)
    assert keep.all() and not walled.any()
    assert "leaving it fully open" in caplog.text


def test_a_margin_that_leaves_a_slot_is_reported(caplog):
    """Walling at the tailwater itself turns the outlet into a weir; the margin exists
    to stop that, so too small a one has to be audible."""
    import logging

    import numpy as np

    from axqua.solvers.openfoam.mesh import split_outlet_above_tailwater

    centres = np.zeros((5, 3))
    centres[:, 2] = [0.50, 0.55, 0.60, 0.90, 1.20]
    with caplog.at_level(logging.WARNING, logger="axqua"):
        split_outlet_above_tailwater(np.arange(5), centres, stage=0.45, margin=0.20,
                                     cell_size=0.1)
    assert "under two cells" in caplog.text


def test_the_outlet_is_walled_at_the_level_the_build_resolved():
    """Under stage_discharge the tailwater comes from the rating curve, and a case of
    that kind has no prescribed_elevation: the Isar example was built without any
    wall on its outlet. The level of a sub-model's crop face still comes first."""
    from axqua.config import Boundaries, OpenFoam
    from axqua.solvers.openfoam.mesh import _tailwater_for

    class _Case:
        openfoam = OpenFoam()
        boundaries = Boundaries(outflow_condition="stage_discharge")

    assert _tailwater_for(_Case(), "outlet-1") is None
    assert _tailwater_for(_Case(), "outlet-1", 815.347) == pytest.approx(815.347)

    class _Crop(_Case):
        openfoam = OpenFoam(outlet_stage={"outlet-1": 0.715})

    assert _tailwater_for(_Crop(), "outlet-1", 815.347) == pytest.approx(0.715)

    class _Fixed(_Case):
        boundaries = Boundaries(outflow_condition="elevation", prescribed_elevation=0.613)

    assert _tailwater_for(_Fixed(), "outlet-1") == pytest.approx(0.613)


# --- the liquid lines on a lattice set by cell_size_factor ---------------------

ISAR_CASE = (Path(__file__).resolve().parents[1] / "cases" / "example-isar"
             / "example-isar.axq-case")


def _isar_with_factor(factor):
    from axqua.config import load_config

    cfg = load_config(ISAR_CASE)
    cfg.openfoam.cell_size_factor = factor
    return cfg


def _faces_beside(lines, offset):
    """Midpoints of lateral faces along each line, *offset* off it, as the edge of a
    lattice lies beside the line drawn to the edge of the domain."""
    import shapely

    out = []
    for line in lines:
        side = shapely.offset_curve(line, offset)
        out += [np.asarray(side.interpolate(f, normalized=True).coords[0])
                for f in np.linspace(0.2, 0.8, 5)]
    return np.array(out)


def test_the_liquid_lines_are_matched_on_the_lattice_the_factor_gives():
    """With cell_size_factor 4 the Isar example's lattice is 3.6 m, its faces lie up to
    1.8 m from a line, and the tolerance was 1.5 x openfoam.cell_size = 0.75 m: a
    student's build had both inlets by chance and no outlet (2026-12-10)."""
    from axqua.core.boundaries import liquid_line_details

    cfg = _isar_with_factor(4)
    dx = ofmesh.plan_spacing(cfg)
    assert dx == pytest.approx(3.6)
    assert ofmesh.liquid_line_tolerance(cfg, dx) == pytest.approx(5.4)
    lines = [entry["geom"] for entry in liquid_line_details(cfg)]
    faces = _faces_beside(lines, 0.4 * dx)

    labels, names, discharges = ofmesh.classify_sides(
        cfg, faces, ofmesh.liquid_line_tolerance(cfg, dx))
    assert sorted(names) == ["inlet-1", "inlet-2", "outlet-1"]
    assert discharges == {"inlet-1": 1.6, "inlet-2": 0.8, "outlet-1": 2.4}
    assert (labels != ofmesh.BANKS_PATCH).all()

    _, before, _ = ofmesh.classify_sides(cfg, faces, 1.5 * cfg.openfoam.cell_size)
    assert before == []                                   # what the build used

    cfg.openfoam.boundary_tolerance = 0.5                 # a tolerance named wins
    assert ofmesh.liquid_line_tolerance(cfg, dx) == 0.5


def test_a_line_whose_faces_a_nearer_line_takes_is_no_patch_and_is_named(monkeypatch,
                                                                         caplog):
    """Faces go to the nearest line. A line counted before a nearer one took its faces
    stayed in the list as a patch without a face; a line too far from the lattice
    was left out without a word, and its discharge with it (review, 2026-12-10)."""
    import shapely

    from axqua.core import boundaries

    near = shapely.LineString([(0.0, 0.0), (10.0, 0.0)])
    beside = shapely.LineString([(0.0, 1.0), (10.0, 1.0)])     # 1 m off, listed first
    monkeypatch.setattr(boundaries, "liquid_line_details", lambda cfg: [
        {"kind": "outflow", "discharge": None, "geom": beside},
        {"kind": "outflow", "discharge": None, "geom": near},
        {"kind": "inflow", "discharge": 2.0, "geom": shapely.LineString([(50, 0), (60, 0)])},
        {"kind": "inflow", "discharge": 0.5, "geom": shapely.LineString([(90, 9), (99, 9)])},
    ])
    faces = np.array([[x, -0.5] for x in (2.0, 5.0, 8.0)] + [[55.0, -0.5]])
    notes, unmatched = [], []
    with caplog.at_level("WARNING", logger="axqua"):
        labels, names, discharges = ofmesh.classify_sides(
            _isar_with_factor(None), faces, 3.0, notes=notes, unmatched=unmatched)
    assert names == ["outlet-2", "inlet-1"]
    assert list(labels) == ["outlet-2"] * 3 + ["inlet-1"]
    assert discharges == {"inlet-1": 2.0}
    assert unmatched == ["outlet-1", "inlet-2"]
    assert len(notes) == 2
    assert notes[1].startswith("no face of the lattice belongs to the inflow line "
                               "inlet-2 (0.5 m3/s): none lies within 3.00 m of it")
    assert "its water does not enter the model" in notes[1]
    assert "no water leaves the model there" in notes[0]
    assert [r.getMessage() for r in caplog.records if r.levelname == "WARNING"] == notes


def test_a_mesh_without_an_outlet_is_an_error_of_the_geodata_that_names_the_distance():
    """It was a ValueError, which the job of the student recorded as axqua.unexpected."""
    from types import SimpleNamespace

    from axqua.core import errors
    from axqua.solvers.openfoam import case as of_case

    mesh = SimpleNamespace(liquid_tolerance=0.75, grid=SimpleNamespace(dx=3.6))
    error = of_case._no_liquid_patch(mesh, "outflow")
    assert isinstance(error, errors.GeodataError)
    assert error.subject == "boundaries.liquid_boundaries"
    assert "no outlet patch" in error.message
    assert "within 0.75 m of the edge of the 3.60 m lattice" in error.message
    assert "openfoam.boundary_tolerance" in error.remedy
    assert errors.ErrorRecord.from_exception(error).code == "axqua.geodata"
    assert "no inlet patch" in of_case._no_liquid_patch(mesh, "inflow").message


def test_the_cell_count_estimate_uses_the_lattice_of_the_factor(monkeypatch):
    """``axqua openfoam --check`` counted the cells of openfoam.cell_size whatever the
    factor said."""
    import shapely

    from axqua.solvers.openfoam import case as of_case

    cfg = _isar_with_factor(4)
    cfg.openfoam.align_to_flow = False
    cfg.openfoam.n_layers = 1
    square = shapely.box(0.0, 0.0, 72.0, 72.0)
    monkeypatch.setattr(ofmesh, "_domain_polygon", lambda *a, **k: (square, None))
    expected = ofmesh.build_plan_grid(square, 3.6).n_columns
    assert of_case.estimate_cells(cfg) == expected
    assert expected < ofmesh.build_plan_grid(square, cfg.openfoam.cell_size).n_columns
