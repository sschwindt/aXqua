"""The temperature of a lake or a reservoir over its depth at the start of a simulation: a table of elevation and temperature, as a chain of loggers or a probe that is let down on a cable measures it."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from axqua.heat.forcing import normalise, read_table

log = logging.getLogger("axqua.layers")

#: Column names the table is read by, written as :func:`axqua.heat.forcing.normalise` writes a header.
ELEVATION = ("elevation", "z", "altitude", "height", "hoehe", "cote")
TEMPERATURE = ("temperature", "watertemperature", "temp", "t", "twater", "wassertemperatur")


@dataclass
class Profile:
    """Temperatures [deg C] at increasing elevations [m a.s.l.]."""

    elevation: np.ndarray
    temperature: np.ndarray

    def at(self, z) -> np.ndarray:
        """The temperature at the elevations *z*: linear between two entries, constant below the lowest and above the highest."""
        return np.interp(np.asarray(z, dtype=float), self.elevation, self.temperature)

    @property
    def unstable(self) -> list[float]:
        """The elevations above which the water is denser than right below (by more than the noise of a sensor, 0.02 kg/m3). Such water sinks as soon as the simulation starts."""
        heavy = density(self.temperature)
        return [float(z) for z, below, above in zip(self.elevation[:-1], heavy[:-1], heavy[1:]) if above - below > 0.02]


def density(temperature) -> np.ndarray:
    """Density of freshwater [kg/m3] at a temperature [deg C], as TELEMAC-3D's density law 1 has it: largest at 4 deg C."""
    return 999.972 * (1.0 - 7.0e-6 * (np.asarray(temperature, dtype=float) - 4.0) ** 2)


def _column(frame, names) -> str | None:
    by_name = {}
    for column in frame.columns:
        by_name.setdefault(normalise(str(column).lower().replace("ö", "oe")), column)
    return next((by_name[name] for name in names if name in by_name), None)


def of_case(cfg) -> Profile | None:
    """The temperatures over the depth at the start of a simulation in three dimensions, from ``heat.start_profile``. None where the case names no table."""
    from axqua.core import errors

    source = cfg.heat.start_profile
    if source is None:
        return None
    try:
        start = read(source)
    except ValueError as exc:
        raise errors.ConfigError(
            str(exc), subject="heat.start_profile",
            remedy="Name a table with the columns elevation (m above sea level) and temperature "
                   "(deg C), one row per sensor or reading.") from exc
    if start.unstable:
        log.warning("%s: the water above %s m is denser than the water below it. It sinks as soon "
                    "as the simulation starts", Path(source).name,
                    ", ".join(f"{z:g}" for z in start.unstable[:5]))
    return start


def read(path: str | Path) -> Profile:
    """Read the table. Several temperatures at one elevation are averaged. Raises ValueError with a sentence that names the problem."""
    import pandas as pd

    path = Path(path)
    frame = read_table(path)
    z, t = _column(frame, ELEVATION), _column(frame, TEMPERATURE)
    if z is None or t is None:
        raise ValueError(f"{path.name} needs a column elevation [m a.s.l.] and a column temperature [deg C]; "
                         f"it has {', '.join(map(str, frame.columns))}")
    values = pd.DataFrame({"z": pd.to_numeric(frame[z], errors="coerce"),
                           "t": pd.to_numeric(frame[t], errors="coerce")}).dropna()
    if values.empty:
        raise ValueError(f"{path.name} has no row with an elevation and a temperature")
    values = values.groupby("z", as_index=False)["t"].mean().sort_values("z")
    strange = values[(values["t"] < -1.0) | (values["t"] > 45.0)]
    if not strange.empty:
        raise ValueError(f"{path.name} has a water temperature of {strange['t'].iloc[0]:g} deg C at "
                         f"{strange['z'].iloc[0]:g} m; the temperatures are read in deg C")
    return Profile(values["z"].to_numpy(float), values["t"].to_numpy(float))
