"""The mesh study of a case in the hydrology mode (step 8 of workflow IV): the hydrology run on every mesh, compared on the runoff through the outflow lines and the highest depth on the runoff paths. No simulation program: the levels are the made-up catchment of the soil survey tests with listings written here."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pytest
import survey_case

from axqua.config import load_config


def _with_lines(folder: Path) -> None:
    """The liquid-boundary layer of the catchment: the east edge first, so that a line is found by its place and not by its number."""
    import geopandas as gpd
    from shapely.geometry import LineString

    x0, y0 = survey_case.X0, survey_case.Y0
    gpd.GeoDataFrame({"Type (inflow/outflow)": ["outflow", "outflow"], "name": ["east edge", "west outlet"]},
                     geometry=[LineString([(x0 + 155, y0), (x0 + 300, y0)]), LineString([(x0, y0), (x0 + 150, y0)])],
                     crs="EPSG:25832").to_file(folder / "geo" / "lb.gpkg", driver="GPKG")


def _listing(folder: Path, scale: float = 1.0) -> Path:
    """A listing of the hydrology run with two boundaries in TELEMAC's numbering: 1 the west outlet, 2 the east edge (the walk starts at the south-west corner), a triangle hydrograph of 8 and 2 L/s at its peak."""
    times = np.arange(60.0, 1260.0, 60.0)
    blocks = "".join(f"""
                       BALANCE OF WATER VOLUME
     VOLUME IN THE DOMAIN :    1.000000     M3
     FLUX BOUNDARY    1:   {-0.008 * scale * (1 - abs(t - 600) / 600):.7E} M3/S  ( >0 : ENTERING  <0 : EXITING )
     FLUX BOUNDARY    2:   {-0.002 * scale * (1 - abs(t - 600) / 600):.7E} M3/S  ( >0 : ENTERING  <0 : EXITING )
     RELATIVE ERROR IN VOLUME AT T =        {t:.1f}     S :    0.000000
""" for t in times)
    path = Path(folder) / "hydrology2d.cas_2026-12-22-10h00min00s.sortie"
    path.write_text(" NUMBER OF LIQUID BOUNDARIES:           2\n" + blocks)
    return path


@pytest.fixture
def catchment(tmp_path):
    case = survey_case.write_catchment(tmp_path)
    _with_lines(tmp_path)
    cfg = load_config(case)
    _listing(cfg.model_dir)
    return cfg


def test_the_outflow_lines_are_those_of_the_layer_by_their_names(catchment):
    from axqua.hydrology.convergence import outflow_lines

    assert [line["label"] for line in outflow_lines(catchment)] == ["east edge", "west outlet"]


def test_each_boundary_of_a_mesh_counts_for_the_line_nearest_to_it(catchment):
    """TELEMAC numbers the west outlet 1 and the east edge 2; the layer lists them the other way round."""
    from axqua.hydrology.convergence import line_runoff, outflow_lines

    cfg = catchment
    listing = next(Path(cfg.model_dir).glob("*.sortie"))
    volumes, peaks = line_runoff(listing, cfg.model_path(cfg.boundary_cli), cfg.model_path(cfg.geometry_slf), outflow_lines(cfg))
    assert peaks == pytest.approx([0.002, 0.008])
    assert volumes == pytest.approx([0.002 * 600, 0.008 * 600], rel=0.06)    # triangles of 1200 s at the printouts of a minute
    assert volumes[1] / volumes[0] == pytest.approx(4.0)


def test_the_points_lie_on_the_runoff_paths_away_from_the_outflow_lines(catchment):
    from axqua.hydrology.convergence import N_POINTS, runoff_points

    points = runoff_points(catchment)
    assert len(points) == N_POINTS and len({tuple(p) for p in points}) == N_POINTS
    assert np.all(np.abs(points[:, 0] - survey_case.X0 - 75.0) <= 10.0)                   # the valley of the result
    assert np.all(points[:, 1] - survey_case.Y0 >= 15 * survey_case.FIELD_STEP - 1e-6)     # 15 nodes from the south edge


def test_without_a_hydrology_run_the_study_says_to_run_it(catchment):
    from axqua.core.errors import ConfigError
    from axqua.hydrology.convergence import runoff_points

    catchment.model_path(catchment.results_hydrology_slf).unlink()
    with pytest.raises(ConfigError) as err:
        runoff_points(catchment)
    assert "hydrology simulation" in err.value.remedy


def _level_folders(cfg, base: Path, scales) -> None:
    """Finished meshes of the ladder: the model of the case with a listing whose runoff grows by *scale*, and the level.json a run writes."""
    from axqua.convergence import _slug, ratio_levels
    from axqua.hydrology.convergence import study_inputs

    for (label, ch, fp), scale in zip(ratio_levels(cfg), scales):
        d = base / _slug(label)
        d.mkdir(parents=True)
        for name in (cfg.geometry_slf, cfg.boundary_cli, cfg.results_hydrology_slf):
            shutil.copy(cfg.model_path(name), d / name)
        _listing(d, scale)
        (d / "level.json").write_text(json.dumps({"label": label, "channel_size": ch, "floodplain_size": fp, "scale": ch / cfg.mesh.channel_size,
                                                  "cell_size": ch, "n_elem": 1, "n_nodes": 1, "runtime_s": 60.0 * ch, "storing": None, "duration": 1200.0, "inputs": study_inputs(cfg)}))


def test_the_study_compares_the_meshes_on_the_runoff_of_each_line_and_the_depths(catchment, tmp_path):
    """Four finished meshes are taken over (resume) and compared; the workbook has a sheet of the lines and one of the points, the README describes a catchment."""
    from axqua.convergence import write_study_report
    from axqua.hydrology import convergence

    base = tmp_path / "study"
    _level_folders(catchment, base, (1.20, 1.04, 1.01, 1.0))

    def never(*args, **kwargs):
        raise AssertionError("a finished mesh was run again")

    report = convergence.run_study(catchment, base_dir=base, simulate=never, ask=lambda *a, **k: True)
    assert report.quantities == ["RUNOFF VOLUME", "PEAK DISCHARGE", "HIGHEST DEPTH"]
    assert report.lines["RUNOFF VOLUME"] == ["east edge", "west outlet"]
    assert [x.qoi["PEAK DISCHARGE"][1] for x in report.levels] == pytest.approx([0.0096, 0.00832, 0.00808, 0.008])
    assert report.rel_change["HIGHEST DEPTH"] == pytest.approx([0.0, 0.0, 0.0])
    assert report.rel_change["RUNOFF VOLUME"][-1] == pytest.approx(0.01, rel=1e-6)
    assert report.converged and report.length_setting == "hydrology.drain_time"
    write_study_report(report, base, "mesh-convergence", None)
    import openpyxl

    sheets = openpyxl.load_workbook(base / "mesh-convergence.xlsx").sheetnames
    assert "values at the lines" in sheets and "values at the points" in sheets
    assert (base / "mesh-convergence.png").is_file()
    readme = convergence.write_readme(base, report).read_text()
    assert "rainfall-runoff" in readme and "east edge, west outlet" in readme


def test_the_backend_runs_the_study_of_a_catchment_instead_of_refusing_it(catchment, monkeypatch):
    from axqua.core.capabilities import Capability
    from axqua.hydrology import convergence
    from axqua.solvers.telemac.backend import TelemacBackend

    seen = {}

    def study(cfg, **kwargs):
        seen.update(kwargs)
        raise RuntimeError("stop here")

    monkeypatch.setattr(convergence, "run_study", study)
    with pytest.raises(RuntimeError, match="stop here"):
        TelemacBackend().study(catchment, Capability.MESH_CONVERGENCE, auto_extend=True)
    assert seen["auto_extend"] is True and seen["base_dir"].name == "mesh-convergence"


def _with_sediment(cfg):
    cfg.morphodynamics.enabled = True
    cfg.morphodynamics.suspended_load = True
    if not cfg.morphodynamics.sediment_classes:
        cfg.morphodynamics.sediment_classes = [{"diameter": 2e-5, "type": "CO"}]
    return cfg


def test_the_runs_of_the_study_keep_the_sediment(catchment, tmp_path, monkeypatch):
    """The user, 2026-12-23: do not exclude the sediment, the workflow has to show how to use it."""
    from axqua import pipeline
    from axqua.hydrology import convergence

    seen = {}

    def run(lc, **_):
        seen.update(sediment=lc.morphodynamics.enabled, scale=lc.mesh.size_scale)
        raise RuntimeError("no simulation program here")

    _with_sediment(catchment)
    monkeypatch.setattr(pipeline, "run", run)
    simulate = convergence.make_simulator(catchment, base_dir=tmp_path / "study", lines=[])
    size = catchment.mesh.channel_size
    with pytest.raises(RuntimeError, match="no simulation program"):
        simulate("coarser x1.30", 1.3 * size, 1.3 * size, np.zeros((1, 2)), convergence.QUANTITIES)
    assert seen == {"sediment": True, "scale": pytest.approx(1.3 * catchment.mesh.size_scale)}


def test_a_case_with_sediment_compares_the_erosion_and_the_yield(catchment, tmp_path):
    from axqua.hydrology.convergence import WHOLE, run_study, sediment_quantities, sediment_totals, write_readme

    assert sediment_quantities(catchment) == []
    cfg = _with_sediment(catchment)
    assert sediment_quantities(cfg) == ["SOIL EROSION", "SEDIMENT YIELD"]
    level = tmp_path / "level" / "hydrology"
    level.mkdir(parents=True)
    with pytest.raises(ValueError, match="no sediment budget"):
        sediment_totals(level.parent, ["SEDIMENT YIELD"])
    (level / "sediment-budget.json").write_text(json.dumps({"suspended_eroded_kg": 405.4, "out_kg": 95.6}))
    assert {q: v.tolist() for q, v in sediment_totals(level.parent, sediment_quantities(cfg)).items()} == {
        "SOIL EROSION": [405.4], "SEDIMENT YIELD": [95.6]}

    from axqua.convergence import LevelResult

    def simulate(label, ch, fp, probes, quantities):
        assert quantities[-2:] == ["SOIL EROSION", "SEDIMENT YIELD"]
        cell = ch / cfg.mesh.channel_size
        qoi = {"RUNOFF VOLUME": np.array([1.0, 4.0]), "PEAK DISCHARGE": np.array([0.1, 0.4]),
               "HIGHEST DEPTH": np.full(len(probes), 0.1), "SOIL EROSION": np.array([400.0 + 40.0 * cell ** 2]),
               "SEDIMENT YIELD": np.array([90.0 + 30.0 * cell ** 2])}
        return LevelResult(label=label, cell_size=cell, n_elem=int(100 / cell ** 2), n_nodes=60, min_edge=cell, dt=None,
                           runtime_s=1.0, qoi=qoi, scale=cell)

    report = run_study(cfg, simulate=simulate, base_dir=tmp_path / "study")
    assert not report.converged                                 # the runoff has settled, the sediment yield has not
    assert report.lines["SEDIMENT YIELD"] == [WHOLE] and len(report.lines["RUNOFF VOLUME"]) == 2
    text = write_readme(tmp_path, report).read_text()
    assert "sediment yield [kg]" in text and "soil erosion [kg]" in text
    from openpyxl import load_workbook

    sheet = load_workbook(report.to_xlsx(tmp_path / "study.xlsx"))["values at the lines"]
    rows = {row[0].value: [cell.value for cell in row[1:]] for row in sheet.iter_rows(min_row=2)}
    assert list(rows) == ["east edge", "west outlet", WHOLE]
    assert rows[WHOLE][:10] == [None] * 10 and rows[WHOLE][-2] == pytest.approx(90.0 + 30.0 / 1.69 ** 2)


def test_lines_of_the_same_name_are_told_apart(catchment):
    import geopandas as gpd

    from axqua.config import RunoffRecord
    from axqua.core.errors import ConfigError
    from axqua.hydrology import calibration, convergence

    path = Path(catchment.boundaries.liquid_boundaries)
    layer = gpd.read_file(path)
    name = next(c for c in layer.columns if (layer[c] == "west outlet").any())
    layer.loc[layer[name].isin(["west outlet", "east edge"]), name] = ["Ditch", "ditch"]
    layer.to_file(path)
    labels = [line["label"] for line in convergence.outflow_lines(catchment)]
    assert sorted(labels, key=str.lower) == ["Ditch (1)", "ditch (2)"] and set(calibration.stations(catchment)) == set(labels)
    with pytest.raises(ConfigError, match="no outflow line is called 'ditch'"):
        calibration._station_of(RunoffRecord(line="ditch", volume=1.0), calibration.stations(catchment), labels)


def test_a_mesh_that_ran_another_storm_is_run_again(catchment, tmp_path):
    from axqua.convergence import _changed_inputs, _scan_completed, ratio_levels
    from axqua.hydrology import convergence

    base = tmp_path / "study"
    _level_folders(catchment, base, (1.2, 1.0, 1.0, 1.0))
    levels, result = ratio_levels(catchment), catchment.results_hydrology_slf
    before = convergence.study_inputs(catchment)

    def finished():
        return len(_scan_completed(catchment, base, levels, result_name=result, inputs=convergence.study_inputs(catchment)))

    assert finished() == 4
    catchment.hydrology.calibrated_with = "field.axq-case"                   # says where a value comes from
    assert finished() == 4
    rain = Path(catchment.hydrology.rainfall)
    text = rain.read_text()
    rain.write_text(text + "\n")
    assert _changed_inputs(before, convergence.study_inputs(catchment)) == "hydrology.rainfall" and finished() == 0
    rain.write_text(text)
    assert finished() == 4
    catchment.hydrology.initial_saturation = 0.77
    assert finished() == 0
    # a setting that only another version of aXqua has is no difference, a level without a record is
    assert _changed_inputs({"hydrology.of_the_future": "1", "hydrology.rainfall": before["hydrology.rainfall"]}, before) == ""
    assert _changed_inputs(None, before) == "not recorded"
