"""Layers of different temperature in a lake or a reservoir: the files of the unsteady TELEMAC-3D run and what is read from its result. No solver."""

from __future__ import annotations

import struct
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from axqua.config import Stratification, load_config
from axqua.core import errors, selafin
from axqua.core.capabilities import Capability
from axqua.heat import forcing, profile
from axqua.solvers.telemac import boundary, layers, layers_results, unsteady
from axqua.solvers.telemac.boundary import LiquidBoundary
from axqua.solvers.telemac.spec import SPEC

from test_discharge_outlet import _build, _dam
from test_heat import _heat_case


# --------------------------------------------------------------------------- #
# the wind
# --------------------------------------------------------------------------- #

def _weather(tmp_path, **columns):
    table = {"time": ["2025-07-01 00:00", "2025-07-01 01:00", "2025-07-01 02:00"], "air temperature": [20.0] * 3,
             "relative humidity": [60.0] * 3, "global radiation": [0.0] * 3, **columns}
    pd.DataFrame(table).to_csv(tmp_path / "w.csv", index=False)
    return forcing.read_weather(tmp_path / "w.csv")


def test_the_wind_blows_away_from_its_direction(tmp_path):
    weather = _weather(tmp_path, **{"wind speed": [5.0, 5.0, 0.0], "wind direction": [270, 0, 120]})
    wind = forcing.wind_components(weather, start=weather.seconds[0], duration=7200.0, step=3600.0)
    assert wind["time_s"].tolist() == [0.0, 3600.0, 7200.0]
    # from the west: to the east; from the north: to the south; a calm has no direction
    assert wind["wind_x"].tolist() == pytest.approx([5.0, 0.0, 0.0], abs=1e-9)
    assert wind["wind_y"].tolist() == pytest.approx([0.0, -5.0, 0.0], abs=1e-9)


def test_the_direction_is_not_averaged_across_north(tmp_path):
    weather = _weather(tmp_path, **{"wind speed": [4.0] * 3, "wind direction": [350, 10, 10]})
    wind = forcing.wind_components(weather, start=weather.seconds[0], duration=3600.0, step=1800.0)
    # halfway from 350 to 10 degrees the wind comes from the north, and not from the south
    assert wind["wind_y"].iloc[1] < -3.9 and abs(wind["wind_x"].iloc[1]) < 1e-9


def test_the_wind_is_that_at_10_m(tmp_path):
    weather = _weather(tmp_path, **{"wind speed": [3.0] * 3, "wind direction": [270] * 3})
    low = forcing.wind_components(weather, start=weather.seconds[0], duration=3600.0, height=2.0)
    assert low["wind_x"].iloc[0] > 3.5
    assert forcing.wind_components(_weather(tmp_path, **{"wind speed": [3.0] * 3}), start=0.0, duration=60.0) is None


# --------------------------------------------------------------------------- #
# the temperatures at the start
# --------------------------------------------------------------------------- #

def test_a_profile_is_read_by_its_columns(tmp_path):
    table = tmp_path / "chain.csv"
    table.write_text("Elevation [m a.s.l.],Temperature [deg C]\n106,20\n98,8\n102,17\n102,19\n")
    found = profile.read(table)
    assert found.elevation.tolist() == [98.0, 102.0, 106.0] and found.temperature.tolist() == [8.0, 18.0, 20.0]
    assert found.at([90.0, 100.0, 110.0]).tolist() == [8.0, 13.0, 20.0] and found.unstable == []
    table.write_text("Höhe (m);Wassertemperatur (°C)\n98;12,5\n106;9,0\n")
    found = profile.read(table)
    assert found.temperature.tolist() == [12.5, 9.0] and found.unstable == [98.0]


@pytest.mark.parametrize("text, word", [
    ("depth,temperature\n1,20\n", "needs a column elevation"),
    ("elevation,temperature\n,20\n", "has no row"),
    ("elevation,temperature\n100,290\n", "290 deg C"),
])
def test_a_profile_that_cannot_be_used_is_named(tmp_path, text, word):
    (tmp_path / "p.csv").write_text(text)
    with pytest.raises(ValueError, match=word):
        profile.read(tmp_path / "p.csv")


def test_water_is_heaviest_at_4_degrees():
    assert profile.density(4.0) == pytest.approx(999.972) and profile.density(4.0) > profile.density([0.0, 10.0]).max()
    # cold water above water of 4 deg C stays where it is
    assert profile.Profile(np.array([98.0, 106.0]), np.array([4.0, 0.5])).unstable == []


# --------------------------------------------------------------------------- #
# the generated routines
# --------------------------------------------------------------------------- #

def test_the_generated_routines_fit_their_columns():
    texts = [layers.profile_text([98.0, 101.123456, 106.0], [8.0, 10.0, 20.0]),
             layers.intake_text({1: (99.0, 101.5), 3: (-boundary.OPEN_HEIGHT, 100.0)})]
    texts += [layers.source_text(albedo=0.06, emissivity=0.97, wind_factor=1.0, min_depth=0.05,
                                 light_share=0.5, extinction=0.7, shaded=shaded) for shaded in (False, True)]
    for text in texts:
        assert max(map(len, text.splitlines())) <= 72 and text.startswith("!     " + layers.GENERATED)
        assert text.count("\n      END\n") == 1 and text.endswith("      END\n")
    # HydroBayesCal replaces what stands left of the first '=': no PARAMETER
    assert "HMP_WF = 1D0" in texts[2] and "PARAMETER :: HMP_WF" not in texts[2]
    with pytest.raises(ValueError, match="increase"):
        layers.profile_text([100.0, 100.0], [8.0, 9.0])


def test_the_time_step_follows_the_fastest_signal():
    # two layers of 4 m with 8 and 20 deg C: sqrt(g' h/4) with a difference of 1.68 kg/m3
    assert layers.internal_wave_speed([8.0, 20.0], 8.0) == pytest.approx(0.181, abs=0.002)
    # between 0 and 8 deg C the densest water is at 4 deg C
    assert layers.internal_wave_speed([0.0, 8.0], 8.0) > 0.0 == layers.internal_wave_speed([9.0, 9.0], 8.0)
    assert layers.time_step(10.0, 0.5) == 12.0
    assert layers.time_step(10.0, 0.001) == layers.LONGEST_STEP


# --------------------------------------------------------------------------- #
# the run
# --------------------------------------------------------------------------- #

def _layered(tmp_path, *, wind=True, **settings):
    cfg = _heat_case(tmp_path)
    cfg.heat.enabled = False                     # the layers do not need the 2D simulation of the temperature
    if wind:
        weather = pd.read_csv(cfg.heat.weather)
        weather.assign(dkl010z0=270.0).to_csv(cfg.heat.weather, index=False)
    (tmp_path / "chain.csv").write_text("elevation,temperature\n0,8\n1,20\n")
    cfg.heat.start_profile = tmp_path / "chain.csv"
    cfg.stratification = Stratification(enabled=True, **settings)
    # the 3D run takes the boundary values of the steady 2D run
    cfg.model_path(cfg.cas_file).write_text("PRESCRIBED FLOWRATES : 40.;0.\nPRESCRIBED ELEVATIONS : 0.;1.\nVELOCITY PROFILES : 4;1\n")
    return cfg


def _cas(cfg) -> dict[str, str]:
    setup = unsteady.build_unsteady_3d_case(cfg, out_name="unsteady3d.cas")
    rows = [line for line in setup.cas.read_text().splitlines() if " : " in line and not line.startswith("/")]
    keys = [line.split(" : ")[0] for line in rows]
    assert len(set(keys)) == len(keys)                          # TELEMAC takes a keyword once
    assert max(map(len, rows)) <= 72
    return dict(line.split(" : ", 1) for line in rows)


def test_a_run_with_layers_is_written(tmp_path):
    cfg = _layered(tmp_path, levels=11, write_interval=1800.0)
    cas = _cas(cfg)
    assert cas["NUMBER OF HORIZONTAL LEVELS"] == "11" and cas["NON-HYDROSTATIC VERSION"] == "NO"
    # with less weight on the new time step, false currents of 1 m/s appear in water at rest
    assert cas["IMPLICITATION FOR DEPTH"] == cas["IMPLICITATION FOR VELOCITIES"] == "1.0"
    assert cas["DENSITY LAW"] == "1" and cas["DAMPING FUNCTION"] == "3" and cas["NUMBER OF TRACERS"] == "1"
    # without this keyword TELEMAC-3D lets water of 0 deg C in, whatever the liquid boundaries file has
    assert cas["PRESCRIBED TRACERS VALUES"] == "12.000;20.000"
    assert cas["VELOCITY VERTICAL PROFILES"] == "2;2" and "TA1" in cas["VARIABLES FOR 3D GRAPHIC PRINTOUTS"]
    step = float(cas["TIME STEP"])
    assert int(cas["GRAPHIC PRINTOUT PERIOD"]) == round(1800.0 / step)
    assert int(cas["NUMBER OF TIME STEPS"]) * step == pytest.approx(12 * 3600.0, rel=0.01)
    assert cas["FORTRAN FILE"].strip("'") == layers.FOLDER
    folder = cfg.model_path(layers.FOLDER)
    assert sorted(p.name for p in folder.iterdir()) == sorted([layers.PROFILE, layers.SOURCE])
    # the wind from the west drives the water to the east
    assert cas["WIND"] == "YES" and cas["ASCII ATMOSPHERIC DATA FILE"] == layers.WIND_FILE
    assert cfg.model_path(layers.WIND_FILE).read_text().splitlines()[3].split() == ["0.000", "2.0000", "0.0000"]
    # TELEMAC stops at a time after the last row, and the run takes whole time steps
    last = float(cfg.model_path(layers.WIND_FILE).read_text().splitlines()[-1].split()[0])
    assert last >= int(cas["NUMBER OF TIME STEPS"]) * step + step
    assert "TR(1,1)" in cfg.model_path(cfg.liquid_boundaries_file).read_text()
    # the case itself stays a case without a 2D simulation of the temperature
    assert not cfg.heat.enabled


def _turbid(tmp_path, **settings):
    cfg = _layered(tmp_path, **settings)
    cfg.boundaries.inflow.write_text("time,Q,T,SSC [g/l]\n2019-06-21 02:00,40,12,0\n2019-06-21 03:00,40,12,50\n"
                                     "2019-06-21 14:00,40,16,50\n")
    m = cfg.morphodynamics
    m.enabled, m.bedload, m.suspended_load = True, False, False
    m.sediment_classes = [{"diameter": 2e-5, "density": 2650, "type": "CO", "settling_velocity": 1e-4,
                           "deposition_shear": 0.1}]
    m.layer_thickness, m.mud_erosion_shear = 0.0, 1000.0
    return cfg


def test_turbid_water_flows_along_the_bed_of_a_lake(tmp_path):
    for name in ("clear", "turbid"):
        (tmp_path / name).mkdir()
    clear = _cas(_layered(tmp_path / "clear"))
    cfg = _turbid(tmp_path / "turbid")
    cfg._check_stratification()                  # layers and sediment go together
    cas = _cas(cfg)
    assert cas["COUPLING WITH"] == "'GAIA'" and cas["DENSITY LAW"] == "1"
    # the sediment is TELEMAC's second tracer, after the temperature, and the result shows both and the density
    printed = cas["VARIABLES FOR 3D GRAPHIC PRINTOUTS"].strip("'").split(",")
    assert {"TA1", "TA2", "RHO"} <= set(printed)
    liquid = cfg.model_path(cfg.liquid_boundaries_file).read_text().splitlines()
    assert liquid[1].split()[-1] == "TR(1,2)" and liquid[3].split()[-1] == "0.000000"
    gaia = dict(line.split(" : ", 1) for line in cfg.model_path(cfg.gaia_cas).read_text().splitlines()
                if " : " in line and not line.startswith("/"))
    # the lake starts clear: the turbid inflow is what the run is about
    assert gaia["INITIAL SUSPENDED SEDIMENTS CONCENTRATION VALUES"] == "0"
    assert gaia["CLASSES SETTLING VELOCITIES"] == "0.0001"
    assert gaia["CLASSES CRITICAL SHEAR STRESS FOR MUD DEPOSITION"] == "0.1"
    # the mass of the mud that settled, per bed area
    assert "1M1" in gaia["VARIABLES FOR GRAPHIC PRINTOUTS"].strip("'").split(",")
    # a turbidity current is faster than the waves between layers of 12 and 16 deg C
    assert float(cas["TIME STEP"]) < float(clear["TIME STEP"])
    # it makes its own turbulence at its upper edge: k-epsilon, where layers of temperature alone keep the mixing length
    assert (cas["HORIZONTAL TURBULENCE MODEL"], cas["VERTICAL TURBULENCE MODEL"]) == ("3", "3")
    assert "DAMPING FUNCTION" not in cas and "MIXING LENGTH MODEL" not in cas
    assert (clear["VERTICAL TURBULENCE MODEL"], clear["DAMPING FUNCTION"]) == ("2", "3")


def test_the_speed_of_turbid_water_counts_for_the_time_step():
    # 50 kg/m3 of quartz: g' = g C (1/rho - 1/rho_s) = 0.305 m/s2, sqrt(g' h/4) over 8 m
    excess = layers.sediment_excess(50.0, 2650.0)
    assert excess == pytest.approx(0.0311, abs=2e-4)
    assert layers.internal_wave_speed([12.0, 12.0], 8.0, sediment=excess) == pytest.approx(0.781, abs=0.003)
    assert layers.internal_wave_speed([8.0, 20.0], 8.0, sediment=0.0) == layers.internal_wave_speed([8.0, 20.0], 8.0)


def test_a_settling_velocity_that_cannot_be_is_named(tmp_path):
    cfg = _turbid(tmp_path)
    cfg.morphodynamics.sediment_classes[0]["settling_velocity"] = -1e-4
    with pytest.raises(ValueError, match="settling_velocity"):
        cfg.morphodynamics.validate()


def test_the_other_3d_runs_stay_as_they_were(tmp_path):
    cfg = _heat_case(tmp_path)
    cfg.heat.enabled = False
    cfg.boundaries.inflow.write_text("t,Q\n0,40\n1,70\n")
    cas = _cas(cfg)
    assert cas["IMPLICITATION FOR DEPTH"] == "0.55" and "NUMBER OF TRACERS" not in cas and "DAMPING FUNCTION" not in cas


def test_a_run_without_weather_or_wind(tmp_path, caplog):
    cfg = _layered(tmp_path, wind=False, time_step=7.0)
    with caplog.at_level("WARNING", logger="axqua"):
        cas = _cas(cfg)
    assert "WIND" not in cas and "no wind direction" in caplog.text and float(cas["TIME STEP"]) == 7.0
    cfg.heat.weather = None
    cas = _cas(cfg)
    assert "FORMATTED DATA FILE 1" not in cas and "exchanges no heat with the air" in caplog.text
    assert [p.name for p in cfg.model_path(layers.FOLDER).iterdir()] == [layers.PROFILE]


def test_an_outlet_takes_its_water_from_the_height_of_its_intake(tmp_path):
    cfg = _layered(tmp_path)
    boundary.dump_liquid_boundaries(
        [LiquidBoundary(1, "inflow", 2), LiquidBoundary(2, "outflow", 2, discharge=40.0, condition="discharge", name="turbine", intake=(0.2, 0.5))],
        cfg.model_path(cfg.liquid_boundaries_json))
    cfg.initialization.water_level = 1.0
    cas = _cas(cfg)
    assert cas["VELOCITY VERTICAL PROFILES"] == "2;0"
    text = (cfg.model_path(layers.FOLDER) / layers.INTAKE).read_text()
    assert "IF(I.EQ.2) THEN" in text and "HMP_B=0.2D0" in text and "HMP_T=0.5D0" in text


def test_routines_of_the_user_are_not_overwritten(tmp_path):
    cfg = _layered(tmp_path)
    folder = cfg.model_path(layers.FOLDER)
    folder.mkdir()
    (folder / "mine.f").write_text("      END\n")
    with pytest.raises(errors.ConfigError, match="is not aXqua's"):
        unsteady.build_unsteady_3d_case(cfg)
    (folder / "mine.f").unlink()
    own = cfg.model_path(cfg.user_fortran_dir)
    own.mkdir(exist_ok=True)
    (own / "SOURCE_TRAC.f").write_text("      SUBROUTINE SOURCE_TRAC\n      END\n")
    with pytest.raises(errors.ConfigError, match="needs itself"):
        layers.write_routines(cfg, {layers.SOURCE: ""}, cfg.user_fortran_dir)


def test_an_inflow_without_a_temperature_is_named(tmp_path):
    cfg = _layered(tmp_path)
    cfg.boundaries.inflow.write_text("time,Q\n2019-06-21 02:00,40\n2019-06-21 14:00,50\n")
    with pytest.raises((errors.ConfigError, ValueError), match="temperature"):
        unsteady.build_unsteady_3d_case(cfg)


# --------------------------------------------------------------------------- #
# the settings
# --------------------------------------------------------------------------- #

def test_the_block_is_read_and_checked(tmp_path):
    case = _dam(tmp_path, [("turbine", 12.0, "discharge", 5, 45), ("spillway", None, None, 60, 95)],
                boundaries_extra="  outflow_condition: elevation\n  prescribed_elevation: 103.0\n  inflow: user-sources/q.csv\n",
                extra="heat: {start_profile: user-sources/chain.csv}\nstratification: {enabled: true, levels: 13}\n")
    (tmp_path / "user-sources" / "q.csv").write_text("t,Q,T\n0,20,12\n")
    with pytest.raises(FileNotFoundError, match="heat.start_profile"):
        load_config(case).validate()
    (tmp_path / "user-sources" / "chain.csv").write_text("elevation,temperature\n99,8\n103,20\n")
    cfg = load_config(case)
    cfg.validate()
    assert cfg.stratification.levels == 13 and cfg.heat.start_profile == tmp_path / "user-sources" / "chain.csv"
    spec = SPEC.capabilities[Capability.WATER_TEMPERATURE]
    assert spec.configured(cfg) and not spec.built(cfg)
    cfg.stratification.levels = 3
    with pytest.raises(ValueError, match="from 5 to 60"):
        cfg.validate()
    cfg.stratification.levels, cfg.boundaries.inflow = 13, None
    with pytest.raises(ValueError, match="boundaries.inflow is required by stratification"):
        cfg.validate()


def test_the_temperature_in_3d_needs_the_layers(tmp_path):
    from axqua.solvers.telemac.backend import BACKEND

    cfg = _heat_case(tmp_path)
    with pytest.raises(errors.ConfigError, match="needs the layers") as caught:
        BACKEND.run(cfg, Capability.UNSTEADY3D, mode_3d=True, run=False)
    assert caught.value.subject == "stratification.enabled"
    cfg = _layered(tmp_path)
    assert BACKEND.run(cfg, Capability.UNSTEADY3D, mode_3d=True, run=False) is None
    assert cfg.model_path("unsteady3d.cas").exists()


def _with_intakes(root: Path, bottom, top) -> Path:
    import geopandas as gpd

    case = _dam(root, [("turbine", 12.0, "discharge", 5, 45), ("spillway", None, None, 60, 95)])
    path = root / "user-sources" / "lines.gpkg"
    lines = gpd.read_file(path)
    lines["Intake bottom"], lines["Intake top"] = [None, *bottom], [None, *top]
    lines.to_file(path)
    return case


def test_the_height_of_an_intake_is_in_the_layer(tmp_path, caplog):
    with caplog.at_level("WARNING", logger="axqua"):
        cfg, model, saved = _build(_with_intakes(tmp_path, [99.5, 100.0], [101.0, None]))
    assert {b["name"]: b.get("intake") for b in saved.values()} == {"river": None, "turbine": [99.5, 101.0], "spillway": None}
    assert "spillway has the height of an intake, which is read only" in caplog.text
    loaded = {b.name: b for b in boundary.load_liquid_boundaries(cfg.model_path(cfg.liquid_boundaries_json))}
    assert loaded["turbine"].intake == (99.5, 101.0)


@pytest.mark.parametrize("bottom, top, word", [(101.0, 99.5, "from 101 to 99.5 m"), (95.0, 98.0, "the bed there lies at 99")])
def test_an_intake_below_the_bed_is_refused(tmp_path, bottom, top, word):
    with pytest.raises(errors.GeodataError, match=word):
        _build(_with_intakes(tmp_path, [bottom, None], [top, None]))


# --------------------------------------------------------------------------- #
# the result
# --------------------------------------------------------------------------- #

LISTING = """
ITERATION      100 TIME    0 D  1 H  0 MN   0.0000 S   (       3600.0000 S)
AXQUA HEAT 3D BUDGET   3.6000000E+03   1.0000000E+09  -2.0000000E+08  -3.0000000E+08   1.0000000E+07
  BOUNDARY FLUXES FOR WATER IN M3/S ( >0 : ENTERING )
FLUX BOUNDARY      1                          :    -20.00000
FLUX BOUNDARY      2                          :     20.00000
FLUX BOUNDARY      3                          :    -0.000000
  TRACER  1: TEMPERATURE     , UNIT : oC              * M3)
  BOUNDARY FLUXES FOR TRACER  1 IN oC              * M3/S) ( >0 : ENTERING )
FLUX BOUNDARY      1                          :    -300.0000
FLUX BOUNDARY      2                          :     240.0000
FLUX BOUNDARY      3                          :    -0.000000
"""


TURBID = """ITERATION        0 TIME    0 D  0 H  0 MN   0.0000 S   (          0.0000 S)
                    GAIA INITIAL MASS OF SEDIMENTS:
 TOTAL MASS OF CLASS  1 =    500.0000    ( KG )
""" + LISTING + """  TRACER  2: COH SEDIMENT1   , UNIT : g/l             * M3)
  BOUNDARY FLUXES FOR TRACER  2 IN g/l             * M3/S) ( >0 : ENTERING )
FLUX BOUNDARY      1                          :    -40.00000
FLUX BOUNDARY      2                          :     1000.000
FLUX BOUNDARY      3                          :   -0.2085324-208
                    GAIA MASS-BALANCE OF SEDIMENTS PER CLASS:
     SEDIMENT CLASS NUMBER                     =        1
     DEPOSITION FLUX                           =     41.47039      ( KG/S )
     TOTAL MASS                                =     212999.7      ( KG )
                    FINAL MASS-BALANCE OF SEDIMENTS:
                    GAIA MASS-BALANCE OF SEDIMENTS PER CLASS:
     SEDIMENT CLASS NUMBER                     =        1
     INITIAL MASS                              =     500.0000      ( KG )
     TOTAL MASS                                =     212999.7      ( KG )
"""


def test_the_water_at_an_outlet_has_the_temperature_of_its_flux(tmp_path):
    (tmp_path / "run.sortie").write_text(LISTING)
    found = layers_results.boundary_temperatures(tmp_path / "run.sortie")
    # a boundary without a flow has no temperature
    assert found.to_dict("list") == {"time_s": [3600.0] * 2, "boundary": [1, 2], "discharge": [-20.0, 20.0], "temperature": [15.0, 12.0]}
    budget = layers_results.read_budget(tmp_path / "run.sortie")
    assert budget["solar"].tolist() == [1e9] and budget["sensible"].tolist() == [1e7]


def test_the_turbid_water_at_an_outlet_is_told_from_its_temperature(tmp_path):
    (tmp_path / "run.sortie").write_text(TURBID)
    # the second tracer, GAIA's sediment, is not a temperature
    found = layers_results.boundary_temperatures(tmp_path / "run.sortie")
    assert found["temperature"].tolist() == [15.0, 12.0]
    turbid = layers_results.boundary_sediment(tmp_path / "run.sortie", tracer=2)
    assert turbid.to_dict("list") == {"time_s": [3600.0] * 2, "boundary": [1, 2], "discharge": [-20.0, 20.0],
                                      "concentration": [2.0, 50.0], "sediment": [-40.0, 1000.0]}
    in_bed = layers_results.read_bed_mass(tmp_path / "run.sortie")
    # the mud at the start, and the final balance that names the class a second time
    assert in_bed.to_dict("list") == {"time_s": [0.0, 3600.0], "in_bed": [500.0, 212999.7]}


def _result(path, plan, frames, nplan: int) -> None:
    """A TELEMAC-3D result with ELEVATION Z and TEMPERATURE. The number of planes is in IPARAM(7), as the solver writes it."""
    def record(data: bytes) -> bytes:
        return struct.pack(">i", len(data)) + data + struct.pack(">i", len(data))

    n = plan["x"].size
    with open(path, "wb") as f:
        f.write(record(b"layers".ljust(72) + b"SERAFIN "))
        f.write(record(np.array([2, 0], ">i4").tobytes()))
        for name, unit in ((b"ELEVATION Z", b"M"), (b"TEMPERATURE", b"oC")):
            f.write(record(name.ljust(16) + unit.ljust(16)))
        f.write(record(np.array([1, 0, 0, 0, 0, 0, nplan, 0, 0, 0], ">i4").tobytes()))
        f.write(record(np.array([1, n * nplan, 6, 1], ">i4").tobytes()))
        f.write(record(np.arange(1, 7, dtype=">i4").tobytes()))
        f.write(record(np.zeros(n * nplan, ">i4").tobytes()))
        for values in (plan["x"], plan["y"]):
            f.write(record(np.tile(values, nplan).astype(">f4").tobytes()))
        for time, z, t in frames:
            f.write(record(np.array([time], ">f4").tobytes()))
            for values in (z, t):
                f.write(record(np.asarray(values).ravel().astype(">f4").tobytes()))


def test_the_layers_are_read_from_the_result(tmp_path):
    cfg = _layered(tmp_path)
    cfg.postprocessing_dir = tmp_path / "post"
    plan = selafin.read_slf(cfg.model_path(cfg.geometry_slf))
    depth = np.array([1.0, 2.0, 1.0, 2.5])                      # the last node is the deepest
    z = np.linspace(0.0, 1.0, 5)[:, None] * depth
    warm = np.where(z > 1.2, 20.0, 8.0)
    _result(cfg.model_path(cfg.results3d_unsteady_slf), plan, [(0.0, z, warm), (3600.0, z, np.full_like(z, 14.0))], 5)
    (Path(cfg.model_dir) / "unsteady3d.cas_2026-01-01-00h00min00s.sortie").write_text(LISTING)
    found = layers_results.evaluate(cfg, "unsteady3d.cas")
    table = pd.read_csv(found["folder"] / "layers.csv")
    assert table["surface"].tolist() == [20.0, 14.0] and table["bed"].tolist() == [8.0, 14.0]
    # between the planes at 0.625 and 1.25 m; mixed water has no boundary between layers
    assert table["boundary_elevation"].iloc[0] == pytest.approx(0.9375) and np.isnan(table["boundary_elevation"].iloc[1])
    assert table["mean"].iloc[1] == pytest.approx(14.0) and 8.0 < table["mean"].iloc[0] < 20.0
    assert pd.read_csv(found["folder"] / "outlets.csv")["boundary"].tolist() == ["inflow 1", "outflow 2"]
    assert found["figure"].stat().st_size > 10_000 and "bed 8.0 -> 14.0" in found["summary"]
    assert {p.name for p in found["folder"].iterdir()} == {"layers.csv", "profiles.csv", "outlets.csv", "heat-budget.csv", "layers.png"}


def test_an_outlet_with_a_discharge_is_no_inflow(tmp_path):
    """The turbine of a dam has the codes 4 5 5 of an inflow. Read as one, its water kept the temperature prescribed there."""
    cli = tmp_path / "boundaries.cli"
    row = "{}  0.000 0.000 0.000 0.000  2  0.000 0.000 0.000  {:>10}  {:>10}   # {}"
    cli.write_text("\n".join([row.format("4 5 5", 1, 1, "inflow"), row.format("2 2 2", 2, 2, ""),
                              row.format("4 5 5", 3, 3, "outflow"), row.format("5 4 4", 4, 4, "outflow")]) + "\n")
    rows = cli.read_text().splitlines()
    assert [boundary.row_kind(r) for r in rows] == ["inflow", "wall", "outflow", "outflow"]
    assert boundary.mend_tracer_codes(cli) == 3
    assert [r.split()[7] for r in cli.read_text().splitlines()] == ["5", "2", "4", "4"]
    # a file without remarks is read by its codes
    assert [boundary.row_kind(r.split("#")[0]) for r in rows] == ["inflow", "wall", "inflow", "outflow"]


def test_an_inflow_table_with_one_row_says_what_is_missing(tmp_path):
    from axqua import hydraulics

    table = tmp_path / "inflow.csv"
    table.write_text("time,Q,T\n2025-07-10 00:00,20,12\n")
    with pytest.raises(ValueError, match="at least two"):
        hydraulics.read_line_series(table, [LiquidBoundary(1, "inflow", 5, name="tributary")], temperatures=True)


def test_the_layers_are_compared_with_the_thermistor_chains(tmp_path, caplog):
    cfg = _layered(tmp_path)
    cfg.postprocessing_dir = tmp_path / "post"
    plan = selafin.read_slf(cfg.model_path(cfg.geometry_slf))
    depth = np.array([1.0, 2.0, 1.0, 2.5])
    z = np.linspace(0.0, 1.0, 5)[:, None] * depth                # planes from the bed up: 0 to 2.5 m at the last node
    layered = np.where(z > 1.2, 20.0, 8.0)
    _result(cfg.model_path(cfg.results3d_unsteady_slf), plan, [(0.0, z, layered), (3600.0, z, layered), (7200.0, z, np.full_like(z, 14.0))], 5)
    x, y = plan["x"][-1], plan["y"][-1]
    pd.DataFrame({"id": ["C1", "far"], "x": [x, x + 1e5], "y": [y, y]}).to_csv(tmp_path / "chains.csv", index=False)
    # the clock of the inflow table is UTC+2 and starts at 02:00, so the run starts at midnight UTC
    times = ["2019-06-21 00:00", "2019-06-21 01:00", "2019-06-21 02:00"]
    readings = [("C1", 0.5, [8.5, 8.5, 14.0]), ("C1", 2.0, [19.0, 19.0, 14.5]), ("C1", None, [14.0] * 3), ("far", 1.0, [9.0] * 3)]
    rows = [(name, height, when, value) for name, height, values in readings for when, value in zip(times, values)]
    pd.DataFrame(rows, columns=["logger", "height above bed [m]", "time", "temperature"]).to_csv(tmp_path / "readings.csv", index=False)
    cfg.heat.observations, cfg.heat.observation_points = tmp_path / "readings.csv", tmp_path / "chains.csv"
    found = layers_results.compare_chains(cfg)
    table = found["scores"].set_index("id")
    assert list(table.index) == ["C1 0.5 m", "C1 2 m", "C1"] and table.loc["C1 0.5 m", "height"] == 0.5
    # model minus measured: 8, 8, 14 against 8.5, 8.5, 14 at 0.5 m; 20, 20, 14 against 19, 19, 14.5 at 2 m
    assert table.loc["C1 0.5 m", "bias"] == pytest.approx(-1 / 3) and table.loc["C1 2 m", "bias"] == pytest.approx(0.5)
    # without a height: the mean over the depth, 8 deg C below 1.2 m and 20 above, then mixed
    series = pd.read_csv(found["folder"] / "series.csv")
    mixed = series[series["id"] == "C1"]["temperature"].to_numpy()
    assert mixed[-1] == pytest.approx(14.0) and 8.0 < mixed[0] < 20.0
    assert any("far" in note for note in found["notes"]) and found["figure"].stat().st_size > 10_000
    assert "3 sensors" in found["summary"]


def test_a_height_below_the_bed_is_refused(tmp_path):
    from axqua.heat import observations

    (tmp_path / "r.csv").write_text("id,height,time,temperature\nC1,-1,2019-06-21 00:00,8\n")
    with pytest.raises(ValueError, match="below the bed"):
        observations.read_profiles(tmp_path / "r.csv")
    (tmp_path / "s.csv").write_text("id,time,temperature\nL1,2019-06-21 00:00,8\nL1,2019-06-21 00:00,10\n")
    assert observations.read_profiles(tmp_path / "s.csv")["temperature"].tolist() == [9.0]
