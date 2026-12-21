"""The water temperature in three dimensions with OpenFOAM: the period, the heat that enters the cells, the files of the case and the evaluation of a run. No OpenFOAM is needed; what the solver makes of the files was checked against theory once (the notes in ``src/axqua/solvers/openfoam/CLAUDE.md``)."""

from __future__ import annotations

import re
from types import SimpleNamespace

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import LineString, Point, box

from axqua.core import errors, selafin
from axqua.core.capabilities import Capability
from axqua.heat import fluxes, shading
from axqua.solvers.openfoam import layout, planview, temperature
from axqua.solvers.openfoam.backend import BACKEND
from axqua.solvers.openfoam.fields import scalar_list
from axqua.solvers.openfoam.spec import SPEC
from axqua.solvers.telemac.spec import SPEC as TELEMAC
from test_openfoam_unsteady import _result, _table

X0, Y0 = 690000.0, 5340000.0
INFLOW = "time,Q main,Q side,T main,T side\n2025-07-01 10:00,3,1,10,14\n2025-07-01 11:00,3,1,12,14\n2025-07-01 12:00,3,1,14,14\n"


def _case(tmp_path, *, inflow=INFLOW, heat="", result=True, **openfoam):
    """A channel of 40 m by 10 m, 2 m deep (dry beyond y = 9 m), with two inflow lines on the left and one outflow on the right."""
    import rasterio
    from rasterio.transform import from_origin

    from axqua.config import load_config

    y = np.arange(15, -5, -0.25) - 0.125
    with rasterio.open(tmp_path / "dem.tif", "w", driver="GTiff", height=80, width=200, count=1, dtype="float32", crs="EPSG:25832", transform=from_origin(X0 - 5, Y0 + 15, 0.25, 0.25)) as dst:
        dst.write(np.repeat(np.where(y > 9, 103.0, 100.0)[:, None], 200, axis=1).astype("float32"), 1)
    (tmp_path / "pysource.sh").write_text("# stub\n")

    def line(x, low, high):
        return LineString([(X0 + x, Y0 + low), (X0 + x, Y0 + high)])

    gpd.GeoDataFrame({"n": [1]}, geometry=[box(X0, Y0, X0 + 40, Y0 + 10)], crs="EPSG:25832").to_file(tmp_path / "roi.gpkg")
    gpd.GeoDataFrame({"Type (inflow/outflow)": ["inflow", "outflow", "inflow"], "Target flow": [3.0, None, 1.0], "Name": ["main", "out", "side"]},
                     geometry=[line(0, 0, 6), line(40, 0, 10), line(0, 6, 10)], crs="EPSG:25832").to_file(tmp_path / "liquid.gpkg")
    (tmp_path / "inflow.csv").write_text(inflow)
    hours = pd.date_range("2025-07-01 00:00", periods=25, freq="h")
    pd.DataFrame({"time": hours, "air temperature": 22.0, "relative humidity": 55.0, "global radiation": 800 * np.clip(np.sin((hours.hour - 4) / 16 * np.pi), 0, 1),
                  "wind speed": 2.0, "air pressure": 960.0, "cloud": 0.3}).to_csv(tmp_path / "weather.csv", index=False)
    given = {"cell_size": 1.0, "n_layers": 8, "domain": "roi", "align_to_flow": "false", "auto_bed_layer": "false", "friction_ks": 0.01, "min_water_depth": 1.0, "temperature": "true", "temperature_write_interval": 1800, **openfoam}
    (tmp_path / "case-config.yml").write_text("project: {name: pool, crs_epsg: 25832}\ntelemac: {pysource: pysource.sh}\n"
        "geodata: {dem_initial: dem.tif, boundary: roi.gpkg}\n"
        "boundaries: {liquid_boundaries: liquid.gpkg, prescribed_flowrate: 4.0, inflow: inflow.csv, outflow_condition: elevation, prescribed_elevation: 102.0}\n"
        f"heat: {{weather: weather.csv{heat}}}\n"
        "openfoam: {" + ", ".join(f"{k}: {v}" for k, v in given.items()) + "}\n")
    cfg = load_config(tmp_path / "case-config.yml")
    if result:
        _result(cfg.model_path(cfg.results_slf), {0.0: 102.0}, origin=(X0, Y0))
    return cfg


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    cfg = _case(tmp_path_factory.mktemp("pool"))
    return cfg, temperature.build_case(cfg)


def _text(art, name):
    return (art.case_dir / name).read_text()


# --------------------------------------------------------------------------- physics

def test_the_density_is_that_of_water_and_its_slope_meets_both_ends():
    assert temperature.water_density([4.0, 10.0, 20.0]) == pytest.approx([1000.0, 999.70, 998.21], abs=0.04)
    reference, beta = temperature.expansion(10.0, 22.0)
    warm, cold = temperature.water_density([22.0, 10.0])
    assert reference == 16.0
    assert (cold - warm) / temperature.water_density(16.0) == pytest.approx(beta * 12.0)
    # between 1 and 7 degrees the density hardly changes; a line that makes warm water heavier would turn the layers round
    assert temperature.expansion(1.0, 5.0)[1] == 0.0


def test_the_light_of_a_column_is_absorbed_once():
    edges = np.array([0.0, 0.3, 1.0, 2.5])
    share = temperature.light_shares(edges[:-1], edges[1:], 0.8)
    assert (share * np.diff(edges)).sum() == pytest.approx(1 - np.exp(-0.8 * 2.5))


def test_the_heat_sources_of_every_column_add_up_to_one(built):
    _, art = built
    surface, mesh = art.surface, art.mesh
    low, high = mesh.cell_bounds
    for share in (surface.top_share, surface.light_share):
        assert np.bincount(surface.cell_column, share * (high - low)) == pytest.approx(1.0)
    assert (surface.top_share > 0).sum() == mesh.grid.n_columns
    assert (mesh.cell_layer[surface.bed_cell] == 0).all() and (surface.cell_column[surface.bed_cell] == np.arange(mesh.grid.n_columns)).all()


def test_the_shade_between_two_sectors_of_the_sun_is_interpolated():
    # a wall of 45 degrees to the south shades one point, the other sees the whole sky
    horizon = np.zeros((2, 36))
    horizon[0, 15:22] = 45.0 if shading.lit(np.full((1, 36), 45.0), 180.0, 30.0)[0] < 0.5 else np.tan(np.radians(45.0))
    azimuth, elevation, direct = np.array([90.0, 165.0, 180.0]), np.array([30.0, 30.0, 30.0]), np.array([300.0, 500.0, 500.0])
    shares, weights = temperature.sun_sectors(horizon, azimuth, elevation, direct)
    assert sum(weights.values()) == pytest.approx(np.ones(3))
    lit = sum(weights[s][:, None] * shares[s][None, :] for s in shares)
    assert lit[:, 1] == pytest.approx(1.0) and lit[0, 0] == pytest.approx(1.0) and lit[2, 0] < 0.1


# --------------------------------------------------------------------------- the period

def test_the_period_is_cut_out_of_the_table_and_has_a_clock_of_its_own(tmp_path):
    period, discharge = temperature.period_of(_case(tmp_path, temperature_start=1800, temperature_end=5400))
    assert period.times == [1800.0, 3600.0, 5400.0] and discharge == pytest.approx([4.0] * 3)
    assert period.temperatures["inlet-1"] == pytest.approx([11.0, 12.0, 13.0])
    assert period.temperatures["inlet-2"] == pytest.approx([14.0] * 3)
    assert pd.to_datetime(period.origin, unit="s") == pd.Timestamp("2025-07-01 10:00")
    period.spinup = 600.0
    assert period.solver_time(1800.0) == 600.0 and period.table_time(period.solver_time(3600.0)) == 3600.0


@pytest.mark.parametrize("change, message", [
    ({"inflow": "time,Q\n0,4\n3600,4\n"}, "no dates or no water temperatures|temperature"),
    ({"temperature_start": 100, "temperature_end": 9000}, "outside the inflow table"),
    ({"result": False}, "steady 2D result")])
def test_a_case_that_lacks_something_says_what(tmp_path, change, message):
    with pytest.raises(errors.ConfigError, match=message):
        temperature.build_case(_case(tmp_path, **change))


def test_the_weather_is_needed_also_where_the_2d_temperature_is_off(tmp_path):
    cfg = _case(tmp_path)
    cfg.heat.weather = None
    with pytest.raises(errors.ConfigError, match="weather"):
        temperature.build_case(cfg)


@pytest.mark.parametrize("settings, message", [({"temperature_start": -5}, "cannot be negative"), ({"temperature_start": 50, "temperature_end": 20}, "later than"), ({"temperature_write_interval": 0}, "must be > 0"), ({"temperature_spinup": -1}, "cannot be negative")])
def test_impossible_settings_are_refused_when_the_case_is_read(tmp_path, settings, message):
    with pytest.raises(ValueError, match=message):
        _case(tmp_path, result=False, **settings).openfoam.validate()


# --------------------------------------------------------------------------- the case

def test_the_case_has_the_flow_of_the_2d_result_and_the_temperatures_of_the_table(built):
    cfg, art = built
    period = art.period
    assert art.case_dir.name == "openfoam-temperature" and temperature.is_built(art.case_dir)
    assert period.inflows == pytest.approx({"inlet-1": 3.0, "inlet-2": 1.0})
    assert sum(period.outflows.values()) == pytest.approx(4.0)
    # 9 m wide and 2 m deep, with the last meter on the foot of the bank: 700 m3, which 4 m3/s need 175 s to cross; results are saved every half hour
    assert period.volume == pytest.approx(700.0, rel=0.01) and period.spinup == 1800.0
    warm = _table(_text(art, "0/T"), "inlet-1", "uniformValue")
    assert warm[:, 0] == pytest.approx([1800, 5400, 9000]) and warm[:, 1] == pytest.approx([283.15, 285.15, 287.15])
    assert "volumetricFlowRate constant 3;" in re.sub(r"\s+", " ", _text(art, "0/U"))
    # no heat through the inflow against the flow, no wall at the water surface
    assert re.search(r"inlet-1\s*\{\s*type\s+fixedValue;\s*value\s+uniform 0;", _text(art, "0/alphat"))
    assert re.search(rf"{art.mesh.top_patch}\s*\{{\s*type\s+patch;", _text(art, "constant/polyMesh/boundary"))
    assert temperature.Period.load(art.case_dir) == period
    control = _text(art, "system/controlDict")
    assert "endTime         9000;" in control and "writeInterval   1800;" in control


def test_warm_water_above_cold_water_damps_the_turbulence(built):
    """The sign: OpenFOAM's own buoyancyTurbSource has the opposite one for an incompressible flow."""
    _, art = built
    options = _text(art, "constant/fvOptions")
    assert "type            buoyancyTurbSource" not in options
    expression = re.search(r'explicit \{ type exprField; expression "max\((.*), 0\)"', options).group(1)
    beta = float(re.search(r"beta\s+([\d.e-]+);", _text(art, "constant/transportProperties")).group(1))
    production = eval(expression.replace("gradT.z()", "gradient"), {"alphat": 1e-3, "gradient": 5.0})  # noqa: S307 - the expression of this test's own case
    assert beta > 0 and production == pytest.approx(-9.81 * beta * 1e-3 * 5.0)
    assert "gradT" in _text(art, "system/controlDict") and (art.case_dir / "0/gradT").is_file()


def _numbers(art, name):
    """The cell values of a scalar field in ``0/``."""
    text = _text(art, name)
    count, body = re.search(r"internalField\s+nonuniform List<scalar>\s*(\d+)\s*\(([^)]*)\)", text).groups()
    values = np.array(body.split(), dtype=float)
    assert values.size == int(count)
    return values


def test_the_wind_drives_the_uppermost_cells_of_deep_water(tmp_path):
    cfg = _case(tmp_path, heat=", wind_min_depth: 1.5")
    weather = pd.read_csv(tmp_path / "weather.csv")
    weather.assign(**{"wind speed": 8.0, "wind direction": 270.0}).to_csv(tmp_path / "weather.csv", index=False)
    art = temperature.build_case(cfg)
    options = re.sub(r"\s+", " ", _text(art, "constant/fvOptions"))
    x, y = (float(re.search(rf"wind{c} table \(\((\S+) (\S+)\)", options).group(2)) for c in "XY")
    at_10_m = 8.0 / fluxes.wind_at_2m(1.0, 10.0) * fluxes.wind_at_2m(1.0, float(cfg.heat.wind_height))
    assert x == pytest.approx(1.3 / 999.972 * (0.8 + 0.065 * at_10_m) * 1e-3 * at_10_m ** 2, rel=1e-3) and abs(y) < 1e-9
    assert "windTop" in _text(art, "system/controlDict")
    # the force on the surface enters every column once, and only where the water is deep enough
    share, column = _numbers(art, "0/windTop"), art.surface.cell_column
    z_lo, z_hi = art.mesh.cell_bounds
    total = np.bincount(column, share * (z_hi - z_lo))
    depth = np.bincount(column, z_hi - z_lo)
    assert total[depth > 1.5] == pytest.approx(1.0) and not total[depth <= 1.5].any() and (depth <= 1.5).any()


def test_without_a_wind_direction_nothing_drives_the_water(built):
    _, art = built
    assert "windOnTheWater" not in _text(art, "constant/fvOptions") and not (art.case_dir / "0/windTop").exists()
    assert "no wind direction" in " ".join(art.period.notes)


def test_the_run_starts_with_the_layers_of_the_water(tmp_path):
    (tmp_path / "chain.csv").write_text("elevation,temperature\n100,8\n101,10\n101.2,18\n102,20\n")
    cfg = _case(tmp_path, heat=", start_profile: chain.csv")
    art = temperature.build_case(cfg)
    z = 0.5 * sum(art.mesh.cell_bounds)
    assert _numbers(art, "0/T") - 273.15 == pytest.approx(np.interp(z, [100, 101, 101.2, 102], [8, 10, 18, 20]), abs=1e-3)
    # a spin-up would wash the layers away, so the run begins with them
    assert art.period.spinup == 0.0
    beta = float(re.search(r"beta\s+([\d.e-]+);", _text(art, "constant/transportProperties")).group(1))
    assert beta == pytest.approx(temperature.expansion(8.0, 20.0)[1], rel=1e-4)
    # layers of 8 to 20 deg C across two cells oscillate with N = sqrt(g beta dT / 2 dz); a step of 0.5 / N keeps them at rest
    heights = np.subtract(*art.mesh.cell_bounds[::-1])
    frequency = np.sqrt(9.81 * beta * 12.0 / (2.0 * np.quantile(heights, 0.05)))
    longest = float(re.search(r"maxDeltaT\s+([\d.e-]+);", _text(art, "system/controlDict")).group(1))
    assert longest == pytest.approx(0.5 / frequency, rel=1e-3) and longest < 60.0
    assert "time step at most" in " ".join(art.period.notes)


def test_even_one_temperature_keeps_the_step_short_enough_for_layers_that_form(built):
    _, art = built
    longest = float(re.search(r"maxDeltaT\s+([\d.e-]+);", _text(art, "system/controlDict")).group(1))
    heights = np.subtract(*art.mesh.cell_bounds[::-1])
    beta = art.period.expansion
    span = max(max(max(v) for v in art.period.temperatures.values()) - min(min(v) for v in art.period.temperatures.values()), temperature.LEAST_SPAN)
    assert longest <= 0.5 / np.sqrt(9.81 * beta * span / (2.0 * np.quantile(heights, 0.05))) * 1.001


def test_a_second_build_leaves_nothing_of_an_earlier_run(built):
    cfg, art = built
    (art.case_dir / "1800").mkdir()
    (art.case_dir / "1800" / "T").write_text("old")
    (art.case_dir / "notes-of-the-user.txt").write_text("keep")
    again = temperature.build_case(cfg)
    assert not (again.case_dir / "1800").exists() and (again.case_dir / "notes-of-the-user.txt").exists()


def test_the_notes_say_what_the_model_leaves_out(tmp_path):
    cfg = _case(tmp_path, inflow="time,Q,T\n2025-07-01 10:00,4,2\n2025-07-01 12:00,9,3\n", heat=", bed_exchange: true")
    notes = " ".join(temperature.build_case(cfg).period.notes)
    assert "the flow is steady at 4 m3/s" in notes and "4 to 9 m3/s" in notes
    assert "heaviest at 4 deg C" in notes and "not yet available" in notes


# --------------------------------------------------------------------------- the run

class _Runtime:
    """Stands in for the installation: notes the commands and lets the run end with *code*."""

    def __init__(self, code=0):
        self.code, self.calls = code, []

    def check_mesh(self, case_dir):
        return True, [], ""

    def run_stage(self, case_dir, stage, **options):
        self.calls.append((stage, options))
        return SimpleNamespace(returncode=self.code)

    def reconstruct(self, case_dir):
        self.calls.append(("reconstruct", {}))


def test_the_run_covers_the_spin_up_and_the_period(built):
    cfg, _ = built
    runtime = _Runtime()
    temperature.run_case(cfg, runtime=runtime, n_processors=4)
    assert [name for name, _ in runtime.calls] == ["run", "reconstruct"]
    assert runtime.calls[0][1]["end_time"] == 9000.0 and runtime.calls[0][1]["n_processors"] == 4
    assert cfg.openfoam.solver != temperature.SOLVER             # the settings of the case stay
    with pytest.raises(errors.SolverError, match="ended with code 1"):
        temperature.run_case(cfg, runtime=_Runtime(1))


# --------------------------------------------------------------------------- the evaluation

def _pretend_run(cfg, art, *, outflow=11.0):
    """A result as the solver leaves it: warmer by 2 K at the surface than at the bed, and the monitors."""
    case, mesh = art.case_dir, art.mesh
    layers = 283.15 + 2.0 * mesh.cell_layer / mesh.cell_layer.max()
    for time in (1800, 3600, 5400, 7200, 9000):
        folder = case / str(time)
        folder.mkdir(exist_ok=True)
        (folder / "T").write_text(f"FoamFile {{ format ascii; class volScalarField; object T; }}\ninternalField {scalar_list(layers)};\n")
        (folder / "U").write_text(f"FoamFile {{ format ascii; class volVectorField; object U; }}\ninternalField nonuniform List<vector> {mesh.n_cells}\n(\n" + "(0.2 0 0)\n" * mesh.n_cells + ")\n;\n")
    clock = np.arange(0, 9001, 180)
    for name, value in (("T_outlet_1", outflow), ("T_surface", 12.0), ("T_water", 11.0)):
        folder = case / "postProcessing" / name / "0"
        folder.mkdir(parents=True, exist_ok=True)
        file = "volFieldValue.dat" if name == "T_water" else "surfaceFieldValue.dat"
        np.savetxt(folder / file, np.column_stack([clock, np.full(clock.size, value + fluxes.KELVIN)]), header="Time value")
    return layers


def test_the_result_is_a_file_for_qgis_with_the_layering(built):
    cfg, art = built
    temperature.build_case(cfg)
    _pretend_run(cfg, art)
    found = temperature.evaluate(cfg)
    assert {path.name for path in found.files} == set(temperature.PRODUCTS)
    result = selafin.SelafinFile(art.case_dir / temperature.RESULT_NAME)
    assert result.times == pytest.approx([0, 1800, 3600, 5400, 7200])          # the clock of the table, without the spin-up
    frame = result.frame(0)
    assert np.median(frame["TEMP LAYERING"]) == pytest.approx(2.0, abs=1e-3)
    assert np.median(frame["TEMPERATURE"]) == pytest.approx(11.0, abs=1e-3)
    assert np.median(frame["WATER DEPTH"]) == pytest.approx(2.0, abs=0.01)
    assert found.summary["layering"] == pytest.approx(2.0, abs=1e-3)
    assert found.summary["outflow_mean"] == pytest.approx(11.0)
    table = pd.read_csv(art.case_dir / temperature.SERIES_NAME)
    assert table["time_utc"].iloc[0] == "2025-07-01 10:00:00" and table["heat_flux_W_m2"].min() > 200
    # what entered, left and stayed: 4 m3/s that cool by the difference of in- and outflow, in 720 m3
    assert found.summary["heat_flow"] == pytest.approx((found.summary["inflow_mean"] - 11.0) * 7200 * 4 / art.period.volume, rel=1e-3)


def test_the_heat_flux_of_a_shaded_case_knows_the_shade(built):
    cfg, _ = built
    weather = pd.DataFrame({"time_s": [0.0, 3600.0], "direct": 600.0, "diffuse": 100.0, "longwave": 330.0, "t_air": 20.0, "e_hpa": 13.0, "wind2": 1.0, "pressure": 960.0})
    flux = [temperature.mean_flux(cfg, weather, 1800.0, np.full(4, 15.0), 1.0, lit) for lit in (1.0, np.array([1, 1, 0, 0]), 0.0)]
    assert flux[0] - flux[2] == pytest.approx(600 * (1 - cfg.heat.albedo)) and flux[1] == pytest.approx((flux[0] + flux[2]) / 2)


def test_the_loggers_are_compared_at_the_bed(tmp_path):
    points = gpd.GeoDataFrame({"id": ["A", "far"]}, geometry=[Point(X0 + 20.2, Y0 + 4.1), Point(X0 + 900, Y0)], crs="EPSG:25832")
    points.to_file(tmp_path / "loggers.gpkg")
    times = pd.date_range("2025-07-01 09:00", periods=25, freq="10min")
    pd.concat([pd.DataFrame({"id": name, "time": times, "temperature": value}) for name, value in (("A", 10.5), ("far", 9.0))]).to_csv(tmp_path / "loggers.csv", index=False)
    cfg = _case(tmp_path, heat=", observations: loggers.csv, observation_points: loggers.gpkg")
    art = temperature.build_case(cfg)
    assert [item["id"] for item in art.period.loggers] == ["A"] and any("far" in note for note in art.period.notes)
    assert art.period.loggers[0]["probe"][2] == pytest.approx(100.0 + 2.0 / art.mesh.n_layers / 2, abs=0.01)
    _pretend_run(cfg, art)
    folder = art.case_dir / "postProcessing" / "loggers" / "0"
    folder.mkdir(parents=True)
    np.savetxt(folder / "T", np.column_stack([np.arange(0, 9001, 180), np.full(51, 283.15)]))
    found = temperature.evaluate(cfg)
    assert found.summary["loggers_rmse"] == pytest.approx(0.5, abs=1e-6)
    assert (cfg.postprocessing_dir / temperature.FOLDER / "comparison.png").is_file()


# --------------------------------------------------------------------------- registration

def test_the_jobs_the_marker_and_the_clean_up_know_the_temperature(built):
    from axqua import cleanup, exportcli
    from axqua.jobs import workspace
    from axqua.jobs.model import KIND_META, JobKind

    cfg, _ = built
    for kind, verb in ((JobKind.OPENFOAM_TEMPERATURE_BUILD, "build"), (JobKind.OPENFOAM_TEMPERATURE_RUN, "run")):
        assert KIND_META[kind].capability is Capability.WATER_TEMPERATURE and KIND_META[kind].verb == verb
        assert kind.value in workspace.QUEUED_WITH_THE_CASE
    entry = SPEC.capabilities[Capability.WATER_TEMPERATURE]
    assert entry.configured(cfg) and entry.built(cfg)
    assert not TELEMAC.capabilities[Capability.WATER_TEMPERATURE].configured(cfg)
    assert cleanup.TEMPERATURE_RECORD == temperature.RECORD
    assert set(temperature.PRODUCTS) <= set(layout.RUN_PRODUCTS)
    assert cfg.openfoam_temperature_case_dir.resolve() in cleanup.output_folders(cfg) or any(cfg.openfoam_temperature_case_dir.resolve().is_relative_to(f) for f in cleanup.output_folders(cfg))
    assert "OpenFOAM water temperature" in [row["label"] for row in exportcli.openfoam_cases(cfg)]


def test_the_backend_builds_evaluates_and_lists_the_temperature(tmp_path):
    cfg = _case(tmp_path)
    recorded = []
    ctx = SimpleNamespace(capability=Capability.WATER_TEMPERATURE, spec=SimpleNamespace(meta=SimpleNamespace(verb="run")), manifest=SimpleNamespace(summary={}),
                          record=lambda name, path, **kw: recorded.append((name, kw.get("variable"))), check_cancelled=lambda: None, progress=lambda **kw: None)
    art = BACKEND.build(cfg, Capability.WATER_TEMPERATURE, ctx=ctx)
    _pretend_run(cfg, art)
    BACKEND.postprocess(cfg, ctx)
    assert BACKEND.extract_objective(cfg, ctx) == pytest.approx(abs(ctx.manifest.summary["water_temperature"]["balance_error"]))
    BACKEND.export_qgis_results(cfg, ctx)
    assert "TEMP LAYERING" in [variable for _, variable in recorded]
    assert planview.latest_time(art.case_dir) is not None
