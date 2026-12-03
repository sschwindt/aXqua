"""Water temperature: the heat budget, the forcing, the shade, the hydrograph table with
columns per inflow line, and the files of a heat run. No solver is involved; the generated
routine was compared with ``heat.fluxes`` on a closed basin in TELEMAC v9.1.1, serial and
on four processors (src/axqua/heat/CLAUDE.md)."""

from __future__ import annotations

import calendar
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from axqua import boundary, hydraulics, steering, unsteady
from axqua.boundary import LiquidBoundary
from axqua.config import Heat, load_config
from axqua.heat import fluxes, forcing, shading
from axqua.solvers.telemac import heat as t2d_heat

from test_unsteady import _cfg, _write_case_fixtures


def _utc(*parts) -> float:
    return float(calendar.timegm((*parts, 0, 0, 0)[:6]))


# --- the physics ----------------------------------------------------------------------

def test_the_sun_stands_where_the_calendar_says():
    for day, noon in (((2019, 6, 21), 66.64), ((2019, 12, 21), 19.76), ((2020, 6, 21), 66.64)):
        t = _utc(*day, 9) + 60.0 * np.arange(360)
        elevation, azimuth = fluxes.sun_position(t, 46.8, 7.16)
        k = int(elevation.argmax())
        assert elevation[k] == pytest.approx(noon, abs=0.15)
        assert azimuth[k] == pytest.approx(180.0, abs=0.5)
    # solar noon at 7.16 E is 11:31 UTC minus the equation of time (-1.8 min in June)
    t = _utc(2019, 6, 21, 9) + 60.0 * np.arange(360)
    top = t[int(fluxes.sun_position(t, 46.8, 7.16)[0].argmax())]
    assert (top - _utc(2019, 6, 21, 11, 33)) == pytest.approx(0.0, abs=120.0)
    # morning in the east, evening in the west
    assert 45 < float(fluxes.sun_position(_utc(2019, 6, 21, 5), 46.8, 7.16)[1]) < 90
    assert 270 < float(fluxes.sun_position(_utc(2019, 6, 21, 18), 46.8, 7.16)[1]) < 315


def test_the_fluxes_have_their_known_values():
    assert float(fluxes.saturation_vapor_pressure(20.0)) == pytest.approx(23.39, abs=0.02)
    q = fluxes.surface_fluxes(15.0, direct=600.0, diffuse=100.0, longwave=330.0, t_air=15.0,
                              e_hpa=12.0, wind2=2.0, pressure=950.0)
    assert q["solar"] == pytest.approx(0.94 * 700.0)
    assert q["sensible"] == pytest.approx(0.0)
    # 10 hPa of deficit at 2 m/s evaporates 5.4 mm/day (Shuttleworth 1993)
    q = fluxes.surface_fluxes(15.0, direct=0.0, diffuse=0.0, longwave=330.0, t_air=15.0,
                              e_hpa=float(fluxes.saturation_vapor_pressure(15.0)) - 10.0,
                              wind2=2.0, pressure=950.0)
    assert -float(q["latent"]) * 86400 / 2.45e6 == pytest.approx(5.44, abs=0.02)
    # no direct sun in the shade, a share of the sky for the rest
    shaded = fluxes.surface_fluxes(15.0, direct=600.0, diffuse=100.0, longwave=330.0,
                                   t_air=15.0, e_hpa=12.0, wind2=2.0, pressure=950.0,
                                   lit=0.0, sky=0.5)
    assert shaded["solar"] == pytest.approx(0.94 * 50.0)


def test_a_node_and_its_bed_keep_their_energy():
    """What the water loses to the bed, the bed gains; a dry node does not change."""
    bed = (0.1, 1600.0, 1673.0, 5.0e-7)
    tw, tb = np.array([16.0, 16.0]), np.array([10.0, 10.0])
    depth = np.array([0.3, 0.0])
    tw1, tb1 = fluxes.step(tw, tb, depth, 60.0, surface=0.0, bed=bed)
    water = fluxes.RHO_W * fluxes.CP_W * 0.3 * (tw1[0] - tw[0])
    ground = bed[1] * bed[2] * bed[0] * (tb1[0] - tb[0])
    assert water + ground == pytest.approx(0.0, abs=1e-6) and tb1[0] > tb[0]
    assert tw1[1] == tw[1] and tb1[1] == tb[1]
    # a film heats like water of the minimum depth
    thin, _ = fluxes.step(np.array([10.0]), tb[:1], np.array([0.002]), 60.0, surface=500.0)
    deep, _ = fluxes.step(np.array([10.0]), tb[:1], np.array([0.05]), 60.0, surface=500.0)
    assert thin == pytest.approx(deep)


# --- the weather ----------------------------------------------------------------------

def _meteoswiss(path: Path, start="2019-06-20", days=3) -> Path:
    t = pd.date_range(start, periods=days * 144 + 1, freq="10min")
    s = t.values.astype("datetime64[s]").astype("int64").astype(float)
    el, _ = fluxes.sun_position(s, 46.8, 7.16)
    frame = pd.DataFrame({
        "reference_timestamp": t.strftime("%d.%m.%Y %H:%M"),
        "tre200s0": 15.0, "ure200s0": 60.0, "prestas0": 945.0,
        "gre000z0": np.round(0.7 * fluxes.extraterrestrial(s, el), 1), "fkl010z0": 2.0})
    frame.to_csv(path, index=False)
    return path


def test_a_meteoswiss_table_becomes_the_forcing(tmp_path):
    weather = forcing.read_weather(_meteoswiss(tmp_path / "gra.csv"))
    assert weather.seconds[0] == _utc(2019, 6, 20)          # day first, UTC
    start = _utc(2019, 6, 21)
    frame = forcing.build(weather, start=start, duration=86400.0, lat=46.8, lon=7.16)
    assert list(frame.columns) == list(forcing.COLUMNS)
    assert frame["time_s"].iloc[0] == 0.0 and frame["time_s"].iloc[-1] == 86400.0
    total = frame["direct"] + frame["diffuse"]
    assert total.max() == pytest.approx(0.7 * 1361 * 0.968 * np.sin(np.radians(66.6)), rel=0.02)
    night = frame[frame["sun_elevation"] < -5]
    assert (night["direct"] == 0).all()
    assert frame["e_hpa"].iloc[0] == pytest.approx(0.6 * 17.04, abs=0.1)
    assert frame["wind2"].iloc[0] == pytest.approx(2.0 * 0.748, abs=0.01)
    assert (frame["t_deep"] == forcing.NO_DEEP).all()
    assert np.all(np.diff(frame["sun_azimuth"]) > 0)        # unwrapped
    path = forcing.write(frame, tmp_path / "f.txt")
    lines = path.read_text().splitlines()
    assert lines[2] == str(len(frame)) and len(lines[3].split()) == len(forcing.COLUMNS)


def test_a_dwd_table_and_a_clock_that_is_not_utc(tmp_path):
    path = tmp_path / "dwd.csv"
    path.write_text("STATIONS_ID;MESS_DATUM;TT_10;RF_10;GS_10;FF_10\n"
                    "1550;202503170000;1.0;80;0.0;1.5\n1550;202503170010;1.1;-999;3.0;1.5\n"
                    "1550;202503170020;1.2;82;6.0;1.5\n")
    weather = forcing.read_weather(path, utc_offset=1.0)
    assert weather.seconds[0] == _utc(2025, 3, 16, 23)
    assert weather.values["radiation"][2] == pytest.approx(100.0)      # 6 J/cm2 in 10 min
    assert np.isnan(weather.values["humidity"][1])
    assert weather.notes


def test_weather_that_misses_something_is_named(tmp_path):
    path = tmp_path / "w.csv"
    path.write_text("time,temperature\n2025-03-17 00:00,1\n2025-03-17 01:00,2\n")
    with pytest.raises(ValueError, match="humidity or vapor pressure and the global radiation"):
        forcing.read_weather(path)
    weather = forcing.read_weather(_meteoswiss(tmp_path / "gra.csv"))
    with pytest.raises(ValueError, match="does not cover the run"):
        forcing.build(weather, start=_utc(2019, 6, 25), duration=86400.0, lat=46.8, lon=7.16)


def test_clouds_come_from_the_radiation_where_no_cover_is_measured():
    t = _utc(2019, 6, 21) + 600.0 * np.arange(145)
    el, _ = fluxes.sun_position(t, 46.8, 7.16)
    cosz = np.sin(np.radians(np.maximum(el, 0)))
    clear = np.where(cosz > 0, 1098 * cosz * np.exp(-0.057 / np.maximum(cosz, 1e-3)), 0)
    assert forcing.cloud_from_radiation(t, clear, el).max() < 0.02
    assert forcing.cloud_from_radiation(t, 0.3 * clear, el).min() == pytest.approx(0.7, abs=0.02)


# --- the shade ------------------------------------------------------------------------

def test_a_wall_in_the_south_shades_the_south():
    """A wall 10 m high, 20 m south of the node: a horizon of 26.6 degrees there, none north."""
    z = np.zeros((101, 101))
    rows = 50 + 20                                # row 0 is in the north, cells of 1 m
    z[rows, :] = 10.0
    horizon = shading.horizons([50.0], [50.0], [0.0], z, 0.0, 100.0, (1.0, 1.0),
                               distance=45.0, sectors=36)
    assert horizon[0, 18] == pytest.approx(26.6, abs=1.5)      # azimuth 180
    assert horizon[0, 0] == 0.0 and horizon[0, 9] == 0.0 and horizon[0, 27] == 0.0
    sky = shading.sky_view(horizon)
    assert 0.8 < sky[0] < 1.0
    assert shading.sky_view(np.zeros((1, 36)))[0] == 1.0


def test_a_surface_model_is_read_around_the_model(tmp_path):
    rasterio = pytest.importorskip("rasterio")
    from rasterio.transform import from_origin

    data = np.zeros((200, 200), dtype="float32")
    data[100, 100] = 25.0
    path = tmp_path / "dsm.tif"
    with rasterio.open(path, "w", driver="GTiff", width=200, height=200, count=1,
                       dtype="float32", crs="EPSG:25832", nodata=-9999.0,
                       transform=from_origin(1000.0, 2000.0, 0.5, 0.5)) as dst:
        dst.write(data, 1)
    z, x0, y0, (cx, cy) = shading.read_surface(
        path, (1040.0, 1940.0, 1060.0, 1960.0), crs_epsg=25832, distance=20.0, resolution=1.0)
    assert (cx, cy) == (1.0, 1.0) and z.max() == 25.0          # the highest value is kept
    row, col = np.unravel_index(z.argmax(), z.shape)
    assert x0 + col * cx == pytest.approx(1050.25, abs=0.8)
    assert y0 - row * cy == pytest.approx(1949.75, abs=0.8)
    with pytest.raises(ValueError, match="EPSG:25832"):
        shading.read_surface(path, (1040, 1940, 1060, 1960), crs_epsg=2056, distance=20.0,
                             resolution=1.0)


# --- the hydrograph table -------------------------------------------------------------

LINES = [LiquidBoundary(1, "inflow", 2, name="Rossens"), LiquidBoundary(2, "outflow", 2),
         LiquidBoundary(3, "inflow", 2, name="Hauterive")]


@pytest.mark.parametrize("column, key", [
    ("Q", ("q", "")), ("Q [m3/s]", ("q", "")), ("Q Hauterive", ("q", "hauterive")),
    ("Q_Hauterive (m3/s)", ("q", "hauterive")), ("T(3)", ("t", "3")),
    ("Temperature Rossens [degC]", ("t", "rossens")), ("time", None), ("comment", None)])
def test_what_a_column_of_the_table_is(column, key):
    assert hydraulics._line_key(column) == key


def test_every_inflow_line_has_a_hydrograph_of_its_own(tmp_path):
    path = tmp_path / "q.csv"
    path.write_text("time,Q Rossens,Q Hauterive,T Rossens,T Hauterive\n"
                    "2019-06-21 00:00,2.5,0,14,9\n2019-06-21 00:15,2.5,,14.5,9\n"
                    "2019-06-21 00:30,2.5,60,15,9.2\n")
    series = hydraulics.read_line_series(path, LINES, temperatures=True)
    assert list(series.lines[3]) == [0.0, 30.0, 60.0]           # the gap is interpolated
    assert list(series.discharge) == [2.5, 32.5, 62.5]
    assert series.temperatures[1][2] == 15.0 and series.times_s[2] == 1800.0
    assert series.origin == pd.Timestamp("2019-06-21 00:00")


def test_the_discharge_of_the_reach_is_the_sum_of_its_lines(tmp_path):
    """Where nothing names the steady discharge, the series gives it (workflow.resolve_discharge)."""
    path = tmp_path / "q.csv"
    path.write_text("time,Q Rossens,Q Hauterive,T\n2019-06-21 00:00,2.5,0,14\n"
                    "2019-06-21 00:30,2.5,60,15\n")
    assert list(hydraulics.read_inflow(path, steady=False).discharge) == [2.5, 62.5]


def test_a_table_without_columns_per_line_is_read_as_before(tmp_path):
    path = tmp_path / "q.csv"
    path.write_text("t,Q\n0,40\n1,70\n")
    assert hydraulics.read_line_series(path, LINES) is None
    assert list(hydraulics.read_inflow(path, steady=False).discharge) == [40, 70]


@pytest.mark.parametrize("header, row, word", [
    ("time,Q Rossens,T", "2.5,14", "no discharge column for Hauterive"),
    ("time,Q,T Rossens", "2.5,14", "no water temperature for Hauterive"),
    ("time,T", "14", "no discharge column"), ("when,Q,T", "2.5,14", "no time column")])
def test_a_line_without_its_column_is_named(tmp_path, header, row, word):
    path = tmp_path / "q.csv"
    path.write_text(f"{header}\n2019-06-21 00:00,{row}\n2019-06-21 00:15,{row}\n")
    with pytest.raises(ValueError, match=word):
        hydraulics.read_line_series(path, LINES, temperatures=True)


LFU = ("Quelle:;Bayerisches Landesamt für Umwelt, www.gkd.bayern.de\n"
       "Datenbankabfrage:;03.06.2024 10:00\nZeitbezug:;MEZ\nMessstellen-Name:;Oberaudorf\n"
       "Messstellen-Nr.:;18000403\nGewässer:;Inn\nOstwert:;4512345\nNordwert:;5279876\n"
       "Pegelnullpunktshöhe:;465,61 m NHN\n\n"
       "Datum;\"Mittelwert [m³/s]\";Prüfstatus\n"
       "\"2024-06-01 00:00\";312,0;Geprueft\n\"2024-06-01 01:00\";330,5;Geprueft\n")


def test_an_lfu_gauge_export_is_read_as_before(tmp_path):
    """Review of 2026-12-03: its metadata lines stopped the build of every case with one."""
    path = tmp_path / "oberaudorf.csv"
    path.write_text(LFU, encoding="utf-8")
    assert hydraulics.read_line_series(path, LINES) is None
    assert list(hydraulics.read_inflow(path, steady=False).discharge) == [312.0, 330.5]
    with pytest.raises(ValueError, match="LfU gauge export"):
        hydraulics.read_line_series(path, LINES, temperatures=True)


def test_a_discharge_column_that_names_no_line_is_of_the_reach(tmp_path):
    """Review of 2026-12-03: Q_Oberaudorf was read as the line oberaudorf, which no line is."""
    unnamed = [LiquidBoundary(1, "inflow", 2), LiquidBoundary(2, "outflow", 2)]
    path = tmp_path / "q.csv"
    path.write_text("time,Q_Oberaudorf\n2024-06-01 00:00,300\n2024-06-01 01:00,330\n")
    assert hydraulics.read_line_series(path, unnamed) is None
    assert list(hydraulics.read_inflow(path, steady=False).discharge) == [300.0, 330.0]
    path.write_text("time,Q_Oberaudorf,T_Oberaudorf\n2024-06-01 00:00,300,8\n"
                    "2024-06-01 01:00,330,9\n")
    series = hydraulics.read_line_series(path, unnamed, temperatures=True)
    assert list(series.discharge) == [300.0, 330.0] and series.lines is None
    assert list(series.temperatures[1]) == [8.0, 9.0]
    # two of them are not guessed at, with heat or without
    path.write_text("time,Q_A,Q_B,T\n2024-06-01 00:00,300,1,8\n2024-06-01 01:00,330,1,9\n")
    for temperatures in (True, False):
        with pytest.raises(ValueError, match="no discharge column.*'Q_A', 'Q_B' name no inflow"):
            hydraulics.read_line_series(path, unnamed, temperatures=temperatures)


@pytest.mark.parametrize("header, word", [
    ("time,Q,T Hauterve", "no water temperature for Rossens, Hauterive.*'T Hauterve'"),
    ("time,Q Hauterve,T", "no discharge column.*'Q Hauterve'")])
def test_a_misspelled_line_is_not_taken_for_the_reach(tmp_path, header, word):
    """Review of 2026-12-03: with named lines, the one column of a kind may be a misspelled name."""
    path = tmp_path / "q.csv"
    path.write_text(f"{header}\n2019-06-21 00:00,2.5,14\n2019-06-21 00:15,2.5,14\n")
    with pytest.raises(ValueError, match=word):
        hydraulics.read_line_series(path, LINES, temperatures=True)


def test_columns_of_lines_that_match_none_are_not_summed_in_silence(tmp_path):
    """Review of 2026-12-03: without heat, Q Main and Q Side were added up and split in fixed shares."""
    path = tmp_path / "q.csv"
    path.write_text("time,Q Main,Q Side\n2019-06-21 00:00,30,5\n2019-06-21 00:15,40,8\n")
    with pytest.raises(ValueError, match="no discharge column.*for Rossens, Hauterive.*"
                                         "'Q Main', 'Q Side' name no inflow line"):
        hydraulics.read_line_series(path, LINES)


def test_a_german_table_is_no_gauge_export(tmp_path):
    """Review of 2026-12-03: a table with Datum in its header is an LfU export only with the metadata of one."""
    path = tmp_path / "q.csv"
    path.write_text("Nr;Datum;Q Rossens;Q Hauterive;T\n1;21.06.2019 00:00;2,5;0;14\n"
                    "2;21.06.2019 00:30;2,5;60;15\n")
    series = hydraulics.read_line_series(path, LINES, temperatures=True)
    assert list(series.discharge) == [2.5, 62.5]


def test_stamps_with_a_zone_of_their_own_are_not_shifted_twice(tmp_path):
    """Review of 2026-12-03: 12:00+01:00 with an offset of 1 h came out as 10:00 UTC."""
    # in the clock of the table, one hour ahead of UTC, from which the caller takes the hour
    for text in ("2025-03-18T12:00+01:00", "2025-03-18T12:00:00+0100", "2025-03-18 11:00Z",
                 "2025-03-18 11:00 UTC", "2025-03-18 12:00 UTC+01:00", "2025-03-18T12+01:00",
                 "2025-03-18 12:00", "18.03.2025 12:00"):
        assert list(forcing.parse_times(pd.Series([text]), 1.0)) == [
            pd.Timestamp("2025-03-18 12:00")], text
    assert list(forcing.parse_times(pd.Series(["2025-03-18T12:00+01:00"]), 0.0)) == [
        pd.Timestamp("2025-03-18 11:00")]
    # the clock changes within a table that carries its zones (CET to CEST)
    change = pd.Series(["2025-03-30T01:30+01:00", "2025-03-30T03:30+02:00"])
    assert list(forcing.parse_times(change, 1.0)) == [pd.Timestamp("2025-03-30 01:30"),
                                                       pd.Timestamp("2025-03-30 02:30")]
    path = tmp_path / "w.csv"
    path.write_text("time,temperature,humidity,radiation\n2025-03-18T12:00+01:00,5,80,100\n"
                    "2025-03-18T13:00+01:00,6,80,100\n")
    assert forcing.read_weather(path, utc_offset=1.0).seconds[0] == _utc(2025, 3, 18, 11)
    path.write_text("time,Q,T\n2025-03-18T12:00+01:00,40,8\n2025-03-18T13:00+01:00,40,9\n")
    series = hydraulics.read_line_series(path, LINES, temperatures=True, utc_offset=1.0)
    assert series.origin.timestamp() - 3600.0 == _utc(2025, 3, 18, 11)


def test_a_hydrograph_of_one_line_is_a_hydrograph(tmp_path):
    """Review of 2026-12-03: water shifted between two lines at a constant total wrote no unsteady case."""
    from axqua.solvers.telemac import pipeline

    shifted = hydraulics.Inflow(times_s=np.array([0.0, 3600.0]), discharge=np.array([40.0, 40.0]),
                                steady_value=40.0, lines={1: np.array([10.0, 30.0]),
                                                          3: np.array([30.0, 10.0])})
    assert pipeline._has_hydrograph(shifted)
    shifted.lines = {1: np.array([10.0, 10.0]), 3: np.array([30.0, 30.0])}
    assert not pipeline._has_hydrograph(shifted)
    assert not pipeline._has_hydrograph(hydraulics.Inflow(None, np.array([40.0]), 40.0))
    # and the unsteady run asks the same (review of 2026-12-03)
    cfg = _cfg(tmp_path)
    cfg.boundaries.inflow = tmp_path / "q.csv"
    cfg.boundaries.inflow.write_text("time,Q Rossens,Q Hauterive\n2019-06-21 00:00,10,30\n"
                                     "2019-06-21 01:00,10,30\n")
    with pytest.raises(ValueError, match="constant discharge"):
        unsteady.load_hydrograph(cfg, LINES)
    cfg.boundaries.inflow.write_text("time,Q Rossens,Q Hauterive\n2019-06-21 00:00,10,30\n"
                                     "2019-06-21 01:00,30,10\n")
    assert list(unsteady.load_hydrograph(cfg, LINES).lines[1]) == [10.0, 30.0]


def test_the_clock_of_the_hydrograph_is_a_setting_of_the_heat(tmp_path):
    """Review of 2026-12-03: heat.inflow_utc_offset moved the hydrograph of a run without heat."""
    cfg = _cfg(tmp_path)
    cfg.heat.inflow_utc_offset = 1.0                    # left in a case with heat off
    cfg.boundaries.inflow = tmp_path / "q.csv"
    cfg.boundaries.inflow.write_text("time,Q Rossens,Q Hauterive\n"
                                     "2019-06-21T12:00+01:00,10,30\n2019-06-21T13:00+01:00,30,10\n")
    assert unsteady.load_hydrograph(cfg, LINES).origin == pd.Timestamp("2019-06-21 11:00")


def test_rows_whose_time_is_not_read_are_named(tmp_path, caplog):
    """Review of 2026-12-03: a column is read in the format of its first stamp, the others were dropped in silence."""
    path = tmp_path / "q.csv"
    path.write_text("time,Q,T\n2025-03-18 12:00,40,8\n2025-03-18T13:00+01:00,40,9\n"
                    "2025-03-18 14:00,40,9\n")
    with caplog.at_level("WARNING", logger="axqua"):
        series = hydraulics.read_line_series(path, LINES, temperatures=True)
    assert list(series.times_s) == [0.0, 7200.0]
    assert "1 of 3 rows are left out" in caplog.text


def test_the_liquid_boundaries_file_holds_them(tmp_path):
    cfg = _cfg(tmp_path)
    path = tmp_path / "q.csv"
    path.write_text("time,Q Rossens,Q Hauterive,T\n2019-06-21 00:00,2.5,0,14\n"
                    "2019-06-21 00:30,2.5,60,15\n")
    series = hydraulics.read_line_series(path, LINES, temperatures=True)
    out = steering.write_liquid_boundaries(cfg, LINES, series, lambda q: 373.0 + q / 100)
    text = out.read_text().splitlines()
    assert text[1].split() == ["T", "Q(1)", "SL(2)", "Q(3)", "TR(1,1)", "TR(3,1)"]
    assert text[2].split() == ["s", "m3/s", "m", "m3/s", "degC", "degC"]
    # the level follows the total discharge, each line its own column
    assert [float(v) for v in text[4].split()] == [1800.0, 2.5, 373.625, 60.0, 15.0, 15.0]


def test_the_name_of_a_line_survives_the_build(tmp_path):
    path = boundary.dump_liquid_boundaries(LINES, tmp_path / "l.json")
    assert [lb.name for lb in boundary.load_liquid_boundaries(path)] == ["Rossens", None,
                                                                         "Hauterive"]


# --- the heat run ---------------------------------------------------------------------

def _heat_case(tmp_path):
    cfg = _cfg(tmp_path)
    _write_case_fixtures(cfg)
    cfg.heat = Heat(enabled=True, weather=_meteoswiss(tmp_path / "gra.csv"), bed_exchange=True)
    cfg.boundaries.inflow = tmp_path / "q.csv"
    cfg.boundaries.inflow.write_text("time,Q,T\n2019-06-21 02:00,40,12\n2019-06-21 14:00,40,16\n")
    cfg.heat.inflow_utc_offset = 2.0
    return cfg


def test_a_heat_run_is_built_from_the_steady_result(tmp_path):
    cfg = _heat_case(tmp_path)
    setup = unsteady.build_unsteady_case(cfg)          # a constant discharge is enough here
    text = setup.cas.read_text()
    for line in ("COUPLING WITH : 'WAQTEL'", "WATER QUALITY PROCESS : 11",
                 f"WAQTEL STEERING FILE : {cfg.waqtel_cas}",
                 f"FORMATTED DATA FILE 1 : {cfg.heat_forcing_file}",
                 "INITIAL VALUES OF TRACERS : 12.0000",
                 f"FORTRAN FILE : '{cfg.user_fortran_dir}'",
                 f"PREVIOUS COMPUTATION FILE : {cfg.results_slf}"):
        assert line in text
    assert text.count("FORTRAN FILE") == 1 and "T1" in text and "BED TEMPERATURE" in text
    # what PARTEL needs for a parallel run
    waqtel = cfg.model_path(cfg.waqtel_cas).read_text()
    assert f"GEOMETRY FILE : {cfg.geometry_slf}" in waqtel
    assert f"BOUNDARY CONDITIONS FILE : {cfg.boundary_cli}" in waqtel
    # the clock: 02:00 at UTC+2 is midnight UTC
    rows = cfg.model_path(cfg.heat_forcing_file).read_text().splitlines()
    assert float(rows[3].split()[9]) < 0                # the sun is below the horizon
    assert "TR(1,1)" in cfg.model_path(cfg.liquid_boundaries_file).read_text()
    # the routine goes when the case no longer asks for it
    assert t2d_heat.routine_path(cfg).exists()
    cfg.heat.enabled = False
    cfg.boundaries.inflow.write_text("t,Q\n0,40\n1,70\n")
    assert "WAQTEL" not in unsteady.build_unsteady_case(cfg).cas.read_text()
    assert not t2d_heat.routine_path(cfg).exists()


def test_a_weather_table_that_misses_the_run_is_named_as_such(tmp_path):
    """Review of 2026-12-03: the error named boundaries.inflow and sent the user to the hydrograph."""
    from axqua.core import errors

    cfg = _heat_case(tmp_path)
    cfg.heat.weather_utc_offset = 72.0          # the weather ends three days before the run
    with pytest.raises(errors.ConfigError) as caught:
        unsteady.build_unsteady_case(cfg)
    assert caught.value.subject == "heat.weather" and "does not cover" in caught.value.message


def test_the_generated_routine_fits_its_columns():
    for bed in (None, (0.1, 1600.0, 1673.0, 5.0e-7)):
        for shaded in (False, True):
            text = t2d_heat.routine_text(albedo=0.06, emissivity=0.97, wind_factor=1.0,
                                         min_depth=0.05, bed=bed, shaded=shaded, bed_start=9.5)
            assert max(map(len, text.splitlines())) <= 72
            assert "SUBROUTINE CALCS2D_THERMIC" in text
            # HydroBayesCal replaces what stands left of the first '=': no PARAMETER
            assert "      HMP_WF = 1D0" in text and "PARAMETER :: HMP_WF" not in text


def test_the_budget_of_a_run_is_read_from_its_listing(tmp_path):
    listing = tmp_path / "run.sortie"
    listing.write_text("ITERATION 1\nAXQUA HEAT BUDGET  3600.0 1.0 -2.0 -3.0 4.0 5.0\n")
    budget = t2d_heat.read_budget(listing)
    assert list(budget.columns) == ["time_s", *t2d_heat.BUDGET_TERMS]
    assert budget["latent"].iloc[0] == -3.0


def test_the_inflow_nodes_of_a_heat_run_have_the_tracer_code(tmp_path, monkeypatch):
    cfg = _heat_case(tmp_path)
    mesh = type("M", (), {"boundary_nodes": np.array([0, 1, 2])})()
    monkeypatch.setattr(boundary, "classify_nodes",
                        lambda c, m: (["inflow", "outflow", "wall"], []))
    path, _ = boundary.write_cli(cfg, mesh)
    assert [row.split()[7] for row in path.read_text().splitlines()] == ["5", "4", "2"]
    cfg.heat.enabled = False
    path, _ = boundary.write_cli(cfg, mesh)
    assert [row.split()[7] for row in path.read_text().splitlines()] == ["2", "2", "2"]


@pytest.mark.parametrize("change, word", [
    (lambda c: setattr(c.heat, "weather", None), "heat.weather is needed"),
    (lambda c: setattr(c.heat, "albedo", 1.2), "heat.albedo"),
    (lambda c: setattr(c.heat, "bed_thickness", 0.0), "heat.bed_thickness"),
    (lambda c: setattr(c.hydrodynamics, "finite_volumes", True), "finite-element kernel"),
    (lambda c: setattr(c.morphodynamics, "enabled", True), "cannot be combined yet"),
    (lambda c: setattr(c.boundaries, "inflow", None), "boundaries.inflow is required by heat"),
    (lambda c: setattr(c.boundaries, "internal_sources", True), "groundwater_temperature"),
])
def test_what_a_heat_case_needs_is_named(tmp_path, change, word):
    cfg = _heat_case(tmp_path)
    cfg.heat.validate()
    cfg._check_heat()
    change(cfg)
    with pytest.raises(ValueError, match=word):
        cfg.heat.validate()
        cfg._check_heat()


def test_the_block_is_read_with_its_paths(tmp_path):
    (tmp_path / "w.csv").write_text("x")
    path = tmp_path / "c.axq-case"
    path.write_text("project: {name: c, crs_epsg: 2056}\n"
                    "geodata: {dem_initial: d.tif, boundary: r.gpkg}\n"
                    "heat: {enabled: true, weather: w.csv, bed_exchange: true}\n")
    cfg = load_config(path)
    assert cfg.heat.weather == tmp_path / "w.csv" and cfg.heat.bed[0] == 0.1
    assert load_config(path).heat.surface_model is None


def test_withdrawn_water_takes_its_heat_with_it(tmp_path):
    """TELEMAC treats negative rain as evaporation, which leaves the tracer behind: on the
    Isar example, half an hour of thin-film drying heated nodes to 1005 deg C."""
    text = t2d_heat.routine_text(albedo=0.06, emissivity=0.97, wind_factor=1.0, min_depth=0.05,
                                 bed=None, shaded=False)
    assert "IF(PLUIE%R(HMP_I).LT.0.D0)" in text
    assert "+PLUIE%R(HMP_I)*TN%ADR(IND_T)%P%R(HMP_I)/MAX(HMP_H,1.D-4)" in text
    # it undoes what this scheme does, so the steering file names the scheme
    cfg = _heat_case(tmp_path)
    assert "SCHEME FOR ADVECTION OF TRACERS : 14" in t2d_heat.steering_block(cfg, 8.0, False)


def test_returned_water_has_the_temperature_of_the_groundwater(tmp_path):
    cfg = _heat_case(tmp_path)
    cfg.heat.groundwater_temperature = 8.0
    cfg.gain_lose.enabled = True
    assert cfg.gain_lose.implementation == "fortran"
    assert "VALUES OF TRACERS IN THE RAIN : 8.0000" in t2d_heat.steering_block(cfg, 8.0, False)
    cfg.gain_lose.enabled = False
    block = t2d_heat.steering_block(cfg, 8.0, False, n_sources=2)
    assert "VALUES OF THE TRACERS AT THE SOURCES : 8.000;8.000" in block


def test_the_river_mean_looks_back_over_its_window():
    hours = np.arange(0.0, 73.0) * 3600.0
    ramp = hours / 3600.0                                   # 1 K per hour
    grid = np.array([0.0, 12.0, 24.0, 48.0, 80.0]) * 3600.0
    mean = forcing.river_mean(hours, ramp, grid, 24 * 3600.0)
    # before a whole window: the mean of the first one; then the middle of the window
    assert mean == pytest.approx([12.0, 12.0, 12.0, 36.0, 1600.0 / 24.0])  # 72 holds after the end
    assert forcing.river_mean(hours, np.full(hours.size, 4.6), grid, 6 * 3600.0) \
        == pytest.approx(np.full(grid.size, 4.6))
    # a table shorter than the window: its own mean
    assert forcing.river_mean(hours[:21], ramp[:21], [0.0, 3600.0], 24 * 3600.0) \
        == pytest.approx([10.0, 10.0])
    with pytest.raises(ValueError, match="longer than 0"):
        forcing.river_mean(hours, ramp, grid, 0.0)


def test_the_river_temperature_is_weighted_by_discharge():
    inflow = hydraulics.Inflow(times_s=np.array([0.0, 3600.0]), discharge=np.array([3.0, 3.0]),
                               steady_value=3.0, lines={1: np.array([1.0, 2.0]),
                                                        3: np.array([2.0, 1.0])},
                               temperatures={1: np.array([4.0, 4.0]), 3: np.array([7.0, 7.0])})
    seconds, river = t2d_heat.river_temperature(inflow)
    assert seconds.tolist() == [0.0, 3600.0] and river == pytest.approx([6.0, 5.0])
    inflow.lines = None                                     # one discharge for the reach
    assert t2d_heat.river_temperature(inflow)[1] == pytest.approx([5.5, 5.5])


def test_returned_water_can_follow_the_river(tmp_path):
    cfg = _heat_case(tmp_path)
    cfg.heat.groundwater_from_river = True
    cfg.heat.groundwater_window = 6.0
    setup = unsteady.build_unsteady_case(cfg)
    rows = [r.split() for r in cfg.model_path(cfg.heat_forcing_file).read_text().splitlines()[3:]]
    returning = np.array([float(r[forcing.COLUMNS.index("t_return")]) for r in rows])
    # the inflow warms from 12 to 16 deg C in 12 h: the first 6 h have a mean of 13
    assert returning[0] == pytest.approx(13.0) and returning[-1] == pytest.approx(15.0)
    assert "VALUES OF TRACERS IN THE RAIN : 13.0000" in setup.cas.read_text()
    text = t2d_heat.routine_path(cfg).read_text()
    assert "IF(HMP_V(12).GT.-900.D0) THEN" in text and "TRAIN(IND_T)=HMP_V(12)" in text
    # a constant temperature leaves the column empty, and the routine leaves TRAIN alone
    cfg.heat.groundwater_from_river = False
    unsteady.build_unsteady_case(cfg)
    rows = cfg.model_path(cfg.heat_forcing_file).read_text().splitlines()[3:]
    assert {float(r.split()[-1]) for r in rows} == {forcing.NO_RETURN}


def test_returned_water_that_follows_the_river_needs_the_fortran_exchange(tmp_path):
    cfg = _heat_case(tmp_path)
    cfg.heat.groundwater_from_river = True
    with pytest.raises(ValueError, match="fortran implementation"):
        cfg._check_heat()
    cfg.gain_lose.enabled = True
    assert cfg.gain_lose.implementation == "fortran"
    cfg._check_heat()                                       # no constant temperature needed
    cfg.heat.calibrate = {"groundwater_temperature": [5.0, 11.0]}
    with pytest.raises(ValueError, match="cannot be varied"):
        cfg.heat.validate()
    cfg.heat.calibrate = {}
    cfg.heat.groundwater_window = 0.0
    with pytest.raises(ValueError, match="groundwater_window"):
        cfg.heat.validate()


def test_a_hydrograph_without_a_rating_gets_one_over_its_range(tmp_path, monkeypatch):
    """The rating the steady build synthesizes has one point, which would hold the level
    constant while the discharge varies."""
    from axqua import rating

    cfg = _cfg(tmp_path)
    cfg.boundaries.outflow_condition = "stage_discharge"
    cfg.boundaries.rating_method = "section"
    asked = {}

    def build(cfg, points, out):
        asked["points"] = points
        Path(out).write_text("Q,WSE\n" + "".join(f"{q},{370 + q / 10}\n" for q in points))
        return Path(out)

    monkeypatch.setattr(rating, "synthesize_outflow_rating_from_section", build)
    series = hydraulics.Inflow(times_s=np.arange(3.0), discharge=np.array([2.5, 40.0, 75.0]),
                               steady_value=39.0)
    unsteady._synthesize_rating(cfg, series)
    assert len(asked["points"]) == unsteady.RATING_POINTS
    assert asked["points"][0] == pytest.approx(2.5) and asked["points"][-1] == pytest.approx(75)
    level = hydraulics.outflow_wse_fn(cfg)
    assert level(2.5) < level(40.0) < level(75.0)
    # a rating of the case itself is not touched
    own = cfg.boundaries.stage_discharge
    unsteady._synthesize_rating(cfg, series)
    assert cfg.boundaries.stage_discharge == own
