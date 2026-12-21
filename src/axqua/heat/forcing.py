"""The weather that drives the heat exchange, and the forcing file of a run.

A weather table needs the air temperature, the humidity (relative, or the vapor pressure) and the global radiation; wind, air pressure and cloud cover are used where the table has them. aXqua turns it into what the generated routine reads (:data:`COLUMNS`): the radiation split into direct and diffuse, the longwave radiation of the sky, and the position of the sun, on one time axis in seconds from the start of the run. Where the returning water follows the river, the last column is its temperature (:func:`river_mean`).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from axqua.heat import fluxes

log = logging.getLogger("axqua")

#: Columns of the forcing file, in the order the generated routine reads them.
COLUMNS = ("time_s", "direct", "diffuse", "longwave", "t_air", "e_hpa", "wind2", "pressure",
           "t_deep", "sun_elevation", "sun_azimuth", "t_return")

#: What stands in the column ``t_deep`` of a run without a temperature below the bed layer, and in ``t_return`` of a run whose returning water has a constant temperature.
NO_DEEP = -999.0
NO_RETURN = NO_DEEP

#: Weather variables and the headers they are found by, compared without case, units and separators. The codes are those of MeteoSwiss (``tre200s0``), the DWD (``TT_10``) and Open-Meteo.
NAMES: dict[str, tuple[str, ...]] = {
    "t_air": ("airtemperature", "temperature", "temperature2m", "tair", "ta", "tre200s0", "tre200h0", "tt10", "tttu"),
    "humidity": ("relativehumidity", "relativehumidity2m", "humidity", "rh", "ure200s0", "ure200h0", "rf10", "rftu"),
    "e_hpa": ("vaporpressure", "vapourpressure", "ea", "pva200s0", "pva200h0"),
    "radiation": ("globalradiation", "shortwaveradiation", "solarradiation", "radiation", "gre000z0", "gre000h0", "gs10"),
    "wind": ("windspeed", "windspeed10m", "wind", "fkl010z0", "fkl010h0", "ff10", "ff"),
    "wind_from": ("winddirection", "winddirection10m", "winddir", "dkl010z0", "dkl010h0", "dd10", "dd"),
    "pressure": ("pressure", "surfacepressure", "airpressure", "prestas0", "prestah0", "pp10"),
    "cloud": ("cloudcover", "cloudiness", "nebulosity", "vn", "nto000d0"),
}

#: Headers of a time column.
TIME_NAMES = ("time", "timestamp", "timestamputc", "referencetimestamp", "datetime", "date", "datum", "messdatum", "zeit", "zeitstempel")

#: Radiation sums of the DWD in J/cm2 per 10 minutes, as W/m2.
_JOULE_PER_CM2_10MIN = 1.0e4 / 600.0


def normalise(header: str) -> str:
    """A header without case, unit (in brackets) and separators: ``Wind speed [m/s]`` -> ``windspeed``."""
    text = re.sub(r"[\[(].*?[\])]", "", str(header)).lower()
    return re.sub(r"[^a-z0-9]", "", text)


def read_table(path: str | Path) -> pd.DataFrame:
    """A CSV table with comma, semicolon or tab, decimal point or comma."""
    path = Path(path)
    with open(path, encoding="utf-8-sig", errors="replace") as fh:
        head = fh.readline()
    sep = max((";", "\t", ","), key=head.count)
    frame = pd.read_csv(path, sep=sep, encoding="utf-8-sig", skipinitialspace=True,
                        low_memory=False)
    for name in frame.columns:
        # text columns are of type object, and str from pandas 3 on
        if not pd.api.types.is_numeric_dtype(frame[name]) and sep != ",":
            as_number = pd.to_numeric(frame[name].astype(str).str.replace(",", ".", regex=False),
                                      errors="coerce")
            if as_number.notna().sum() >= 0.5 * frame[name].notna().sum() > 0:
                frame[name] = as_number
    return frame


def time_column(frame: pd.DataFrame) -> str | None:
    """The column that holds the time, or None."""
    for name in frame.columns:
        if normalise(name) in TIME_NAMES:
            return name
    return None


def parse_times(values: pd.Series, utc_offset: float = 0.0) -> pd.DatetimeIndex:
    """Dates as text (ISO, or day first with dots) or as integers (``YYYYMMDDHHMM``); NaT where none.

    The times are in the clock of the table, *utc_offset* hours ahead of UTC, from which the caller subtracts that offset. Stamps with a zone of their own (``2025-03-18T12:00+01:00``, ``11:00Z``, ``12:00 UTC+01:00``) are moved into that clock, so that their zone counts once and the offset is not subtracted a second time. A column is read in the format of its first stamp (the others are NaT), so whether it has a zone is asked of that one.
    """
    if pd.api.types.is_numeric_dtype(values):
        digits = values.map(lambda v: "" if pd.isna(v) else f"{int(v)}")
        width = int(digits.str.len().max() or 0)
        fmt = {8: "%Y%m%d", 10: "%Y%m%d%H", 12: "%Y%m%d%H%M", 14: "%Y%m%d%H%M%S"}.get(width)
        if fmt is None:
            raise ValueError("the time column holds numbers that are no dates")
        out = pd.to_datetime(digits, format=fmt, errors="coerce")
    else:
        text = values.astype(str).str.strip()
        first = next((t for t in text if t and t.lower() != "nan"), "")
        day_first = bool(re.match(r"\d{1,2}\.\d{1,2}\.\d{4}", first))
        out = pd.to_datetime(text, errors="coerce", dayfirst=day_first, utc=True)
        out = out.dt.tz_localize(None)
        if _has_zone(first, day_first):
            if re.search(r"GMT\s*[+-]\s*\d", first, re.IGNORECASE):
                log.warning("the time stamp %r is read with the sign of POSIX, GMT+1 as one "
                            "hour behind UTC; write the zone as +01:00", first)
            # read as UTC above; stamps without a zone are in the clock already
            out = out + pd.Timedelta(hours=float(utc_offset))
    return pd.DatetimeIndex(out)


def _has_zone(text: str, day_first: bool) -> bool:
    """Whether pandas reads a zone in this stamp."""
    if not text:
        return False
    try:
        stamp = pd.to_datetime(text, dayfirst=day_first)
    except (ValueError, TypeError, OverflowError):
        return False
    return getattr(stamp, "tzinfo", None) is not None


def warn_unread(path, column, keep) -> None:
    """Say how many rows are left out because their time could not be read."""
    lost = int(np.size(keep) - np.count_nonzero(keep))
    if lost:
        log.warning("%s: %d of %d rows are left out, their time in %r could not be read (a "
                    "column is read in the format of its first time stamp)", Path(path).name,
                    lost, np.size(keep), column)


@dataclass
class Weather:
    """Weather at points in time (UTC, seconds since 1970). Missing values are ``NaN``."""

    seconds: np.ndarray
    values: dict[str, np.ndarray]
    notes: list[str] = field(default_factory=list)

    def has(self, name: str) -> bool:
        return name in self.values and bool(np.isfinite(self.values[name]).any())


def read_weather(path: str | Path, *, utc_offset: float = 0.0) -> Weather:
    """Read a weather table. *utc_offset* is the offset of its clock from UTC in hours (1 for CET)."""
    path = Path(path)
    frame = read_table(path)
    tcol = time_column(frame)
    if tcol is None:
        raise ValueError(f"{path.name}: no time column ({', '.join(TIME_NAMES[:4])} ...)")
    times = parse_times(frame[tcol], utc_offset)
    keep = np.asarray(~times.isna())
    if keep.sum() < 2:
        raise ValueError(f"{path.name}: the column {tcol!r} holds fewer than two dates")
    warn_unread(path, tcol, keep)
    seconds = times[keep].values.astype("datetime64[s]").astype("int64").astype(float)
    seconds = seconds - 3600.0 * utc_offset
    if np.any(np.diff(seconds) <= 0):
        raise ValueError(f"{path.name}: the times do not increase")
    notes: list[str] = []
    values: dict[str, np.ndarray] = {}
    for variable, names in NAMES.items():
        for column in frame.columns:
            if column == tcol or normalise(column) not in names:
                continue
            data = pd.to_numeric(frame[column], errors="coerce").to_numpy(dtype=float)[keep]
            data = np.where(data <= -99.0, np.nan, data)        # -999: no value
            if variable == "radiation" and normalise(column) == "gs10":
                data = data * _JOULE_PER_CM2_10MIN
                notes.append(f"{column}: J/cm2 in 10 minutes read as W/m2")
            if variable == "cloud":
                data = np.where(data < 0, np.nan, data)
                top = np.nanmax(data) if np.isfinite(data).any() else 0.0
                data = data / (1.0 if top <= 1.0 else 8.0 if top <= 9.0 else 100.0)
            values[variable] = data
            break
    missing = [label for label, names in (
        ("the air temperature", ("t_air",)), ("the humidity or vapor pressure", ("humidity", "e_hpa")),
        ("the global radiation", ("radiation",))) if not any(n in values for n in names)]
    if missing:
        raise ValueError(f"{path.name}: no column for {' and '.join(missing)}. Columns found: "
                         f"{', '.join(str(c) for c in frame.columns)}")
    return Weather(seconds, values, notes)


def fill(seconds, values, grid) -> np.ndarray:
    """*values* at *grid*, linear between the readings that exist."""
    ok = np.isfinite(values)
    if not ok.any():
        raise ValueError("no reading in the weather series")
    return np.interp(grid, np.asarray(seconds)[ok], np.asarray(values)[ok])


def longest_gap(seconds, values, start, end) -> float:
    """The longest time [s] within start..end without a reading."""
    ok = np.isfinite(values) & (seconds >= start) & (seconds <= end)
    marks = np.concatenate([[start], np.asarray(seconds)[ok], [end]])
    return float(np.diff(marks).max())


def cloud_from_radiation(seconds, radiation, elevation) -> np.ndarray:
    """Cloud fraction from the measured global radiation: one minus its ratio to the clear sky of Haurwitz (1945), from a sun of at least 10 degrees and as a mean over three hours; nights are interpolated (Crawford and Duchon 1999)."""
    cosz = np.sin(np.radians(np.maximum(elevation, 0.0)))
    clear = np.where(cosz > 0, 1098.0 * cosz * np.exp(-0.057 / np.maximum(cosz, 1e-3)), 0.0)
    ratio = np.where((elevation >= 10.0) & (clear > 0), radiation / np.maximum(clear, 1.0), np.nan)
    step = float(np.median(np.diff(seconds)))
    n = max(int(round(3 * 3600 / step)), 1)
    smooth = pd.Series(ratio).rolling(n, center=True, min_periods=1).mean().to_numpy()
    smooth = np.where(np.isfinite(ratio), smooth, np.nan)
    if not np.isfinite(smooth).any():
        return np.full_like(np.asarray(seconds, dtype=float), 0.5)
    return np.clip(1.0 - fill(seconds, smooth, seconds), 0.0, 1.0)


def build(weather: Weather, *, start: float, duration: float, lat: float, lon: float,
          wind_height: float = 10.0, t_deep: float | None = None, step: float = 600.0
          ) -> pd.DataFrame:
    """The forcing of a run that begins at *start* (seconds since 1970 UTC) and lasts *duration* seconds."""
    end = start + duration
    first, last = weather.seconds[0], weather.seconds[-1]
    slack = 3600.0
    if first > start + slack or last < end - slack:
        def date(s):
            return pd.Timestamp(s, unit="s").strftime("%Y-%m-%d %H:%M")
        raise ValueError(f"the weather ({date(first)} to {date(last)} UTC) does not cover the "
                         f"run ({date(start)} to {date(end)} UTC)")
    n = max(int(np.ceil(duration / step)), 1)
    grid = start + np.linspace(0.0, duration, n + 1)
    elevation, azimuth = fluxes.sun_position(grid, lat, lon)
    for name in ("t_air", "humidity", "e_hpa", "radiation", "wind", "pressure"):
        if weather.has(name):
            gap = longest_gap(weather.seconds, weather.values[name], start, end)
            if gap > 3 * 3600.0:
                log.warning("  weather: %s has a gap of %.1f h, interpolated", name, gap / 3600.0)
    t_air = fill(weather.seconds, weather.values["t_air"], grid)
    if weather.has("e_hpa"):
        e_hpa = fill(weather.seconds, weather.values["e_hpa"], grid)
    else:
        rh = np.clip(fill(weather.seconds, weather.values["humidity"], grid), 0.0, 100.0)
        e_hpa = rh / 100.0 * fluxes.saturation_vapor_pressure(t_air)
    radiation = np.maximum(fill(weather.seconds, weather.values["radiation"], grid), 0.0)
    if weather.has("wind"):
        wind2 = fluxes.wind_at_2m(np.maximum(fill(weather.seconds, weather.values["wind"], grid), 0.0),
                                  wind_height)
    else:
        log.warning("  weather: no wind; 1 m/s at 2 m is assumed")
        wind2 = np.full(grid.size, 1.0)
    if weather.has("pressure"):
        pressure = fill(weather.seconds, weather.values["pressure"], grid)
    else:
        log.warning("  weather: no air pressure; 1013 hPa is assumed")
        pressure = np.full(grid.size, 1013.0)
    if weather.has("cloud"):
        cloud = np.clip(fill(weather.seconds, weather.values["cloud"], grid), 0.0, 1.0)
    else:
        cloud = cloud_from_radiation(grid, radiation, elevation)
    top = fluxes.extraterrestrial(grid, elevation)
    clearness = np.where(top > 0, radiation / np.maximum(top, 1.0), 0.0)
    share = np.where(elevation > 2.0, fluxes.diffuse_fraction(clearness), 1.0)
    return pd.DataFrame({
        "time_s": grid - start,
        "direct": radiation * (1.0 - share), "diffuse": radiation * share,
        "longwave": fluxes.longwave_down(t_air, e_hpa, cloud),
        "t_air": t_air, "e_hpa": e_hpa, "wind2": wind2, "pressure": pressure,
        "t_deep": np.full(grid.size, NO_DEEP if t_deep is None else float(t_deep)),
        "sun_elevation": elevation,
        "sun_azimuth": np.degrees(np.unwrap(np.radians(azimuth))),
        "t_return": np.full(grid.size, NO_RETURN),
    })[list(COLUMNS)]


def river_mean(seconds, temperature, grid, window: float) -> np.ndarray:
    """The temperature of water that returns from the bed when it follows the river: the mean of *temperature* (at *seconds*, linear in between) over the *window* seconds before every time of *grid*.

    Water that enters the gravel and returns to the surface hours or days later has the temperature the river had then, without most of its daily swing. On the Isar, a constant value calibrated in March (8.0 deg C) made the side arms 3 K too warm in February, while the mean inflow temperature of each situation (8.6 and 4.6 deg C) fitted both. Before a whole window has passed, the table does not reach back far enough, and the mean of its first window is taken; after its end, its last value holds.
    """
    s = np.asarray(seconds, dtype=float)
    v = np.asarray(temperature, dtype=float)
    t = np.asarray(grid, dtype=float)
    window = float(window)
    if window <= 0.0:
        raise ValueError(f"the window of the river mean must be longer than 0 s, got {window!r}")
    cumulated = np.concatenate([[0.0], np.cumsum(np.diff(s) * 0.5 * (v[1:] + v[:-1]))])

    def integral(at):
        inside = np.clip(at, s[0], s[-1])
        k = np.clip(np.searchsorted(s, inside, side="right") - 1, 0, s.size - 2)
        value = cumulated[k] + (inside - s[k]) * 0.5 * (v[k] + np.interp(inside, s, v))
        return value + np.maximum(at - s[-1], 0.0) * v[-1] - np.maximum(s[0] - at, 0.0) * v[0]

    early = t < s[0] + window
    low = np.where(early, s[0], t - window)
    high = np.where(early, min(s[0] + window, s[-1]), t)
    return (integral(high) - integral(low)) / (high - low)


#: Density of the air with which the wind acts on the water [kg/m3], that of TELEMAC.
AIR_DENSITY = 1.3


def wind_components(weather: Weather, *, start: float, duration: float, height: float = 10.0,
                    step: float = 600.0) -> pd.DataFrame | None:
    """The wind 10 m above the ground as what drives a current: ``time_s`` from the start of the run and the speeds ``wind_x`` (to the east) and ``wind_y`` (to the north) [m/s].

    The table gives the direction the wind blows *from*, in degrees clockwise from north, as weather services do. The components are interpolated and not the direction, which jumps at north. None for a table without the speed or the direction.
    """
    if not (weather.has("wind") and weather.has("wind_from")):
        return None
    speed = np.maximum(weather.values["wind"], 0.0) / fluxes.wind_at_2m(1.0, 10.0)
    speed = fluxes.wind_at_2m(speed, height)
    direction = np.radians(weather.values["wind_from"])
    # a calm has no direction (weather services leave it empty or write 0)
    direction = np.where(speed < 0.05, 0.0, direction)
    grid = np.linspace(0.0, duration, max(int(np.ceil(duration / step)), 1) + 1)
    return pd.DataFrame({
        "time_s": grid,
        "wind_x": fill(weather.seconds, -speed * np.sin(direction), start + grid),
        "wind_y": fill(weather.seconds, -speed * np.cos(direction), start + grid)})


def wind_stress(wind_x, wind_y) -> tuple[np.ndarray, np.ndarray]:
    """The force of the wind 10 m above the ground on the water surface, per area and divided by the density of the water [m2/s2]: the drag coefficient of Wu (1982), ``(0.8 + 0.065 W) / 1000`` and at most 0.0025, with the numbers of TELEMAC-3D (``COEFFICIENT OF WIND INFLUENCE FORMULA : 2``), so that both programs are driven by the same wind."""
    wind_x, wind_y = np.asarray(wind_x, dtype=float), np.asarray(wind_y, dtype=float)
    speed = np.hypot(wind_x, wind_y)
    drag = np.minimum(0.8 + 0.065 * speed, 2.5) * 1.0e-3 * AIR_DENSITY / 999.972
    return drag * speed * wind_x, drag * speed * wind_y


def write(frame: pd.DataFrame, path: str | Path) -> Path:
    """Write the forcing file the generated routine reads (two comment lines, the number of rows, the rows)."""
    path = Path(path)
    with open(path, "w", encoding="ascii") as fh:
        fh.write("# heat forcing generated by axqua\n")
        fh.write("# " + " ".join(COLUMNS) + "\n")
        fh.write(f"{len(frame)}\n")
        np.savetxt(fh, frame[list(COLUMNS)].to_numpy(dtype=float), fmt="%.6f")
    return path
