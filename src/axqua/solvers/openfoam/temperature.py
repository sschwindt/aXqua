"""Water temperature in three dimensions, with the layering of warm and cold water.

The solver is ``buoyantBoussinesqPimpleFoam``, which is part of every OpenFOAM installation. It computes the steady flow of the case below a fixed water surface (the lid of :mod:`~axqua.solvers.openfoam.rigidlid`) together with the temperature, and the temperature acts back on the flow: warm water is lighter than cold water, so it can flow above it, and a stable layering damps the turbulence.

* **Inflow**: the temperature of every inflow line over time, from the columns ``T`` of ``boundaries.inflow``; the discharge is the steady one of the case.
* **Water surface**: the heat exchange of :func:`axqua.heat.fluxes.surface_fluxes` with the weather of the block ``heat``, as a source in the uppermost cells. A source and no boundary condition, because it enters the energy budget exactly, whatever the turbulence at the lid is, and because it is stable for every time step.
* **Sunlight**: a part is absorbed at the surface and the rest over the depth, ``q (1 - b) exp(-k d)``. What reaches the bed heats the lowest cell.
* **Shade**: sky view and horizons of the columns as in the 2D simulation. The position of the sun is divided into sectors of 30 degrees, between which the lit share of a column is interpolated.

Nothing is compiled: the fields that do not change in time are read by the function object ``readFields``, and the source is an expression of ``scalarSemiImplicitSource``. The run starts with a spin-up at the weather and the temperatures of the beginning, so the clock of the solver differs from that of the table (:class:`Period`).
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from axqua.core import errors
from axqua.core.numeric import trapezoid
from axqua.heat import fluxes, forcing, profile, shading
from axqua.solvers.openfoam import part
from axqua.solvers.openfoam.fields import GRAVITY
from axqua.solvers.openfoam.layout import time_folders
from axqua.solvers.openfoam.rigidlid import lid_config, lid_mesh

log = logging.getLogger("axqua")

SOLVER = "buoyantBoussinesqPimpleFoam"
RECORD = "axqua-temperature.json"
SURFACE_FILE = "axqua-surface.npz"
RESULT_NAME = "water-temperature.slf"
SERIES_NAME = "water-temperature.csv"
FIGURE_NAME = "water-temperature.png"
PRODUCTS = (RESULT_NAME, SERIES_NAME, FIGURE_NAME)
#: The comparison with the loggers, below ``postprocessing``.
FOLDER = "water-temperature-openfoam"

#: Saved results of a period whose settings name no interval.
DEFAULT_RESULTS = 50
#: Largest Courant number. The time step of hours of river is worth more than the sharpest front, and the solver is implicit; two outer correctors keep flow and temperature together.
MAX_COURANT = 2.0
#: Largest time step times the buoyancy frequency of the layers. The solver takes the buoyancy of the last temperatures, so a longer step lets internal waves grow: in a closed pool at rest with a thermocline (buoyancy period 37 s) the water stayed at rest with steps of 2 s and was mixed over its whole depth within an hour when the step followed the Courant number alone (17 to 60 s).
BUOYANCY_STEP = 0.5
#: The surface of a lake warms by a few degrees within a day, also where the inflow and the start have one temperature.
LEAST_SPAN = 2.0
#: Cells left out of the thinnest when the step is chosen: they lie at the shallow margins.
THIN_SHARE = 0.05
#: Prandtl number of water and the turbulent one.
PRANDTL, PRANDTL_TURBULENT = 7.0, 0.85
#: Width of a sector of the sun's azimuth [deg] in which the shade is one field.
SUN_SECTOR = 30.0
#: Difference between the steady discharge and that of the table that is worth a note.
DISCHARGE_TOLERANCE = 0.1


# --------------------------------------------------------------------------- #
# density
# --------------------------------------------------------------------------- #

def water_density(t_c):
    """Density of fresh water [kg/m3] after McCutcheon et al. (1993); it is highest at 4 deg C."""
    t = np.asarray(t_c, dtype=float)
    return 1000.0 * (1.0 - (t + 288.9414) / (508929.2 * (t + 68.12963)) * (t - 3.9863) ** 2)


def expansion(low: float, high: float) -> tuple[float, float]:
    """``(reference temperature [deg C], thermal expansion [1/K])`` for water between two temperatures: the solver knows one straight line, and this one meets the density at both ends."""
    middle = 0.5 * (low + high)
    half = max(0.5 * (high - low), 0.5)
    change = float(water_density(middle + half) - water_density(middle - half))
    return middle, max(-change / (2.0 * half * float(water_density(middle))), 0.0)


# --------------------------------------------------------------------------- #
# the period
# --------------------------------------------------------------------------- #

@dataclass
class Period:
    """What is computed, in seconds of the inflow table (from its first row)."""

    start: float
    end: float
    origin: float                                            # first row of the table [s since 1970 UTC]
    spinup: float
    write_interval: float
    times: list[float]                                       # of the temperatures, in [start, end]
    temperatures: dict[str, list[float]]                     # per inlet patch [deg C]
    discharge: float = 0.0                                   # steady, of the reach [m3/s]
    inflows: dict[str, float] = field(default_factory=dict)  # per inlet patch [m3/s]
    outflows: dict[str, float] = field(default_factory=dict)
    volume: float = 0.0                                      # of the water in the model [m3]
    surface: float = 0.0                                     # water surface that exchanges heat [m2]
    reference: float = 0.0                                   # deg C
    expansion: float = 0.0                                   # 1/K
    max_step: float = 60.0                                   # longest time step [s], from the layers
    loggers: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def length(self) -> float:
        return self.end - self.start

    def solver_time(self, t):
        """Seconds of the table -> seconds of the OpenFOAM run."""
        return np.asarray(t, dtype=float) - self.start + self.spinup

    def table_time(self, t):
        """Seconds of the OpenFOAM run -> seconds of the table. The spin-up comes out before the period."""
        return np.asarray(t, dtype=float) - self.spinup + self.start

    def inflow_temperature(self) -> np.ndarray:
        """The temperature of all inflows together at :attr:`times`, weighted with their discharges."""
        values = np.array([self.temperatures[name] for name in self.inflows])
        weights = np.array([self.inflows[name] for name in self.inflows])
        return (weights[:, None] * values).sum(axis=0) / weights.sum()

    def save(self, case_dir: str | Path) -> Path:
        path = Path(case_dir) / RECORD
        path.write_text(json.dumps(asdict(self), indent=1) + "\n")
        return path

    @classmethod
    def load(cls, case_dir: str | Path) -> "Period":
        path = Path(case_dir) / RECORD
        if not path.is_file():
            raise errors.ConfigError(
                f"no OpenFOAM model of the water temperature at {case_dir}",
                subject="openfoam.temperature",
                remedy="Build the OpenFOAM model of the water temperature first.")
        return cls(**json.loads(path.read_text()))


def _check_settings(cfg) -> None:
    """The settings of the block ``heat`` this simulation uses, also where the 2D simulation of the temperature is off."""
    import copy

    heat = copy.copy(cfg.heat)
    heat.enabled = True
    try:
        heat.validate()
    except ValueError as exc:
        raise errors.ConfigError(str(exc), subject="heat",
                                 remedy="The water temperature needs the weather series of the "
                                        "page Water temperature (heat.weather).") from exc


def period_of(cfg) -> tuple[Period, np.ndarray]:
    """``(period, discharge of the table at its times)`` from the inflow table and the settings."""
    from axqua import hydraulics
    from axqua.solvers.openfoam.unsteady import _inflow_lines

    remedy = ("Name a table in boundaries.inflow with a column of dates, the discharge Q and the "
              "water temperature T of the inflow in deg C, or Q <name> and T <name> of every "
              "inflow line.")
    source = cfg.boundaries.inflow
    if source is None or not Path(source).is_file():
        raise errors.ConfigError("the water temperature needs a table of the inflow",
                                 subject="boundaries.inflow", remedy=remedy)
    offset = float(cfg.heat.inflow_utc_offset)
    try:
        table = hydraulics.read_line_series(Path(source), _inflow_lines(cfg), temperatures=True,
                                            utc_offset=offset)
    except ValueError as exc:
        raise errors.ConfigError(str(exc), subject="boundaries.inflow", remedy=remedy) from exc
    if table is None or table.temperatures is None or table.origin is None or table.times_s is None:
        raise errors.ConfigError(f"{Path(source).name} has no dates or no water temperatures",
                                 subject="boundaries.inflow", remedy=remedy)
    of = cfg.openfoam
    clock = np.asarray(table.times_s, dtype=float)
    clock = clock - clock[0]
    start = float(of.temperature_start or 0.0)
    end = float(clock[-1] if of.temperature_end is None else of.temperature_end)
    if start >= clock[-1] or end > clock[-1] + 1e-6:
        raise errors.ConfigError(
            f"the period from {start:g} to {end:g} s lies outside the inflow table, which ends at "
            f"{clock[-1]:g} s", subject="openfoam.temperature_start",
            remedy="Choose openfoam.temperature_start and temperature_end within the table. Both "
                   "count in seconds from its first row.")
    times = np.concatenate([[start], clock[(clock > start) & (clock < end)], [end]])

    def cut(values):
        return np.interp(times, clock, np.asarray(values, dtype=float))

    interval = of.temperature_write_interval or (end - start) / DEFAULT_RESULTS
    return Period(start=start, end=end, origin=table.origin.timestamp() - 3600.0 * offset,
                  spinup=0.0, write_interval=float(min(interval, end - start)),
                  times=times.tolist(),
                  temperatures={str(k): cut(v).tolist() for k, v in table.temperatures.items()},
                  ), cut(table.discharge)


# --------------------------------------------------------------------------- #
# heat in the cells
# --------------------------------------------------------------------------- #

@dataclass
class Surface:
    """Where the heat enters: the fields of the model that do not change in time, and the columns they belong to."""

    cell_column: np.ndarray
    top_cell: np.ndarray           # per column, the cell under the water surface, -1 below a roof
    bed_cell: np.ndarray           # per column
    top_share: np.ndarray          # per cell [1/m]
    light_share: np.ndarray        # per cell [1/m]
    sky: np.ndarray                # per column, sky view factor
    wind_share: np.ndarray | None = None   # per cell [1/m], None without wind
    sun: dict[int, np.ndarray] = field(default_factory=dict)   # sector -> lit share per column
    weights: dict[int, np.ndarray] = field(default_factory=dict)   # sector -> weight over the forcing

    def save(self, case_dir: Path) -> Path:
        path = Path(case_dir) / SURFACE_FILE
        np.savez_compressed(path, top_cell=self.top_cell, bed_cell=self.bed_cell, sky=self.sky,
                            sun=np.array(list(self.sun.values())),
                            weights=np.array(list(self.weights.values())))
        return path


def light_shares(top: np.ndarray, bottom: np.ndarray, extinction: float) -> np.ndarray:
    """Share of the light per meter of depth that cells absorb between the depths *top* and *bottom* below the surface [1/m]."""
    thickness = np.maximum(bottom - top, 1e-9)
    return (np.exp(-extinction * top) - np.exp(-extinction * bottom)) / thickness


def surface_of(of_mesh, cfg) -> Surface:
    """The cells that exchange heat with the air, and how the light is spread over the cells below them."""
    mesh = of_mesh.polymesh
    z_lo, z_hi = of_mesh.cell_bounds
    column, layer = np.asarray(of_mesh.cell_column), np.asarray(of_mesh.cell_layer)
    n_columns = of_mesh.grid.n_columns
    lid_cells = mesh.owner[mesh.patch_face_ids(of_mesh.top_patch)]
    top = np.full(n_columns, -1)
    top[column[lid_cells]] = lid_cells
    order = np.lexsort((layer, column))
    first = np.flatnonzero(np.r_[True, np.diff(column[order]) != 0])
    bed = np.full(n_columns, -1)
    bed[column[order[first]]] = order[first]

    number = np.full((n_columns, of_mesh.n_layers), -1)
    number[column, layer] = np.arange(of_mesh.n_cells)
    top_share, light = np.zeros(of_mesh.n_cells), np.zeros(of_mesh.n_cells)
    top_share[lid_cells] = 1.0 / (z_hi - z_lo)[lid_cells]
    k = float(cfg.heat.light_extinction)
    reached = number[:, -1] >= 0                        # columns whose light has come this far
    surface = np.where(reached, z_hi[number[:, -1]], 0.0)
    for level in range(of_mesh.n_layers - 1, -1, -1):
        cells = number[:, level]
        here = reached & (cells >= 0)
        c = cells[here]
        light[c] = light_shares(surface[here] - z_hi[c], surface[here] - z_lo[c], k)
        below = number[:, level - 1] >= 0 if level else np.zeros(n_columns, dtype=bool)
        last = here & ~below                            # the bed, or the top of a deck
        c = cells[last]
        light[c] += np.exp(-k * (surface[last] - z_lo[c])) / (z_hi - z_lo)[c]
        reached = here & below
    return Surface(cell_column=column, top_cell=top, bed_cell=bed, top_share=top_share,
                   light_share=light, sky=np.ones(n_columns))


def add_shade(surface: Surface, of_mesh, cfg, weather) -> None:
    """Sky view and lit shares of the columns from the surface model of the block ``heat``; a case without one has an open sky."""
    h = cfg.heat
    if h.surface_model is None:
        return
    xy = np.asarray(of_mesh.grid.cell_xy, dtype=float)
    z = np.full(of_mesh.grid.n_columns, np.nan)
    _, z_hi = of_mesh.cell_bounds
    open_ = surface.top_cell >= 0
    z[open_] = z_hi[surface.top_cell[open_]]
    z = np.where(np.isfinite(z), z, np.nanmax(z))
    bounds = (*xy.min(axis=0), *xy.max(axis=0))
    try:
        model, x0, y0, cell = shading.read_surface(
            h.surface_model, bounds, crs_epsg=cfg.crs_epsg, distance=float(h.shade_distance),
            resolution=float(h.shade_resolution))
    except ValueError as exc:
        raise errors.ConfigError(
            str(exc), subject="heat.surface_model",
            remedy=f"Check the raster named in heat.surface_model: EPSG:{cfg.crs_epsg} like the "
                   "case, and covering the model.") from exc
    horizon = shading.horizons(xy[:, 0], xy[:, 1], z, model, x0, y0, cell,
                               distance=float(h.shade_distance), sectors=int(h.shade_sectors))
    surface.sky = shading.sky_view(horizon)
    surface.sun, surface.weights = sun_sectors(
        horizon, weather["sun_azimuth"].to_numpy(), weather["sun_elevation"].to_numpy(),
        weather["direct"].to_numpy())
    log.info("  shade: sky view %.2f on average, %d sectors of the sun", surface.sky.mean(),
             len(surface.sun))


def sun_sectors(horizon, azimuth, elevation, direct) -> tuple[dict, dict]:
    """``({sector: lit share of every column}, {sector: weight at every time})``.

    The weights of the sectors beside the sun add up to 1, so the sum of weight times lit share is the lit share of a column over time without a field for every time.
    """
    azimuth = np.asarray(azimuth, dtype=float) % 360.0
    count = int(round(360.0 / SUN_SECTOR))
    shares, weights = {}, {}
    for sector in range(count):
        away = np.abs((azimuth - sector * SUN_SECTOR + 180.0) % 360.0 - 180.0)
        weight = np.maximum(1.0 - away / SUN_SECTOR, 0.0)
        power = weight * np.asarray(direct, dtype=float)
        if not power.any():
            continue
        share = np.zeros(np.asarray(horizon).shape[0])
        for step in np.flatnonzero(power):
            share += power[step] * shading.lit(horizon, azimuth[step], elevation[step])
        shares[sector], weights[sector] = share / power.sum(), weight
    return shares, weights


def weather_of(cfg, period: Period, x: float, y: float):
    """The weather over the period (:func:`axqua.heat.forcing.build`); its ``time_s`` counts from the beginning of the period."""
    from pyproj import Transformer

    h = cfg.heat
    lon, lat = Transformer.from_crs(cfg.crs_epsg, 4326, always_xy=True).transform(x, y)
    try:
        weather = forcing.read_weather(h.weather, utc_offset=float(h.weather_utc_offset))
        return forcing.build(weather, start=period.origin + period.start, duration=period.length,
                             lat=float(lat), lon=float(lon), wind_height=float(h.wind_height),
                             step=float(h.forcing_step))
    except ValueError as exc:
        raise errors.ConfigError(
            str(exc), subject="heat.weather",
            remedy="Check the table named in heat.weather: its time column, its clock "
                   "(heat.weather_utc_offset) and that it covers the part of "
                   "boundaries.inflow that is computed.") from exc


def wind_of(cfg, period: Period):
    """The stress of the wind on the water surface over the period (:func:`axqua.heat.forcing.wind_stress`), or None where the wind does not drive the water."""
    h = cfg.heat
    if not h.wind_currents:
        return None
    table = forcing.read_weather(h.weather, utc_offset=float(h.weather_utc_offset))
    wind = forcing.wind_components(table, start=period.origin + period.start, duration=period.length,
                                   height=float(h.wind_height), step=float(h.forcing_step))
    if wind is None:
        period.notes.append(f"{Path(h.weather).name} has no wind speed or no wind direction: the "
                            "wind does not drive the water")
        return None
    x, y = forcing.wind_stress(wind["wind_x"], wind["wind_y"])
    return wind.assign(stress_x=x, stress_y=y)


def wind_share(of_mesh, surface: Surface, min_depth: float) -> np.ndarray:
    """What turns a force per area of the water surface into one per volume of the uppermost cells [1/m], where the water is deeper than *min_depth*."""
    z_lo, z_hi = of_mesh.cell_bounds
    open_water = surface.top_cell >= 0
    depth = np.where(open_water, z_hi[surface.top_cell] - z_lo[surface.bed_cell], 0.0)
    return np.where(depth[surface.cell_column] > min_depth, surface.top_share, 0.0)


def wind_source(wind, period: Period) -> str:
    """The entry of ``constant/fvOptions`` for the wind: its force on the water surface, given to the uppermost cells. A force and no boundary condition, so that exactly this force enters, whatever the turbulence at the lid is."""
    clock = period.spinup + wind["time_s"].to_numpy()
    return f"""
// The force of the wind on the water surface [m/s2]
windOnTheWater
{{
    type            vectorSemiImplicitSource;
    selectionMode   all;
    volumeMode      specific;

    sources
    {{
        U
        {{
            implicit    none;
            explicit
            {{
                type        exprField;
                functions<scalar>
                {{
                    windX {_table(clock, wind["stress_x"])};
                    windY {_table(clock, wind["stress_y"])};
                }}
                expression  "vector(fn:windX(time())*windTop, fn:windY(time())*windTop, 0*windTop)";
            }}
        }}
    }}
}}
"""


def _table(times, values) -> str:
    """The values over time as an OpenFOAM table; before and after it, the solver takes its first and last value."""
    rows = " ".join(f"({t:.8g} {v:.7g})" for t, v in zip(times, values))
    return f"table ({rows})"


def heat_source(cfg, surface: Surface, weather, period: Period) -> str:
    """The entry of ``constant/fvOptions`` for the heat exchange, as the formulas of :func:`axqua.heat.fluxes.surface_fluxes`. Temperatures of the solver are in Kelvin."""
    h = cfg.heat
    clock = period.spinup + weather["time_s"].to_numpy()
    air = weather["t_air"].to_numpy()
    fu = float(h.wind_factor) * fluxes.WIND_B * (1.0 + fluxes.WIND_C * weather["wind2"].to_numpy())
    series = {
        "sunDirect": (1.0 - h.albedo) * weather["direct"].to_numpy(),
        "sunDiffuse": (1.0 - h.albedo) * weather["diffuse"].to_numpy(),
        "skyRadiation": h.emissivity * weather["longwave"].to_numpy(),
        "landRadiation": h.emissivity * fluxes.EMISSIVITY_LAND * fluxes.SIGMA
                         * (air + fluxes.KELVIN) ** 4,
        "vapor": weather["e_hpa"].to_numpy(), "airTemperature": air, "windFunction": fu,
        "pressureFactor": fluxes.GAMMA_PER_P * weather["pressure"].to_numpy(),
    }
    lit = "1"
    if surface.sun:
        terms = []
        for sector, weight in surface.weights.items():
            series[f"sunSector{sector}"] = weight
            terms.append(f"fn:sunSector{sector}(time())*sunlit{sector}")
        lit = "(" + " + ".join(terms) + ")"
    tables = "\n".join(f"                    {name} {_table(clock, values)};"
                       for name, values in series.items())
    share = float(h.surface_light_share)
    return f"""
// The heat exchange of the water surface and the light in the water [K/s]
heatExchange
{{
    type            scalarSemiImplicitSource;
    selectionMode   all;
    volumeMode      specific;

    sources
    {{
        T
        {{
            implicit    none;
            explicit
            {{
                type        exprField;
                functions<scalar>
                {{
{tables}
                }}
                variables
                (
                    "Tw = T - {fluxes.KELVIN:g}"
                    "sun = fn:sunDirect(time())*{lit} + fn:sunDiffuse(time())*skyView"
                    "longwave = fn:skyRadiation(time())*skyView + fn:landRadiation(time())*(1 - skyView) - {h.emissivity * fluxes.SIGMA:.9g}*sqr(sqr(T))"
                    "latent = fn:windFunction(time())*(fn:vapor(time()) - 6.108*exp(17.27*Tw/(Tw + 237.3)))"
                    "sensible = fn:windFunction(time())*fn:pressureFactor(time())*(fn:airTemperature(time()) - Tw)"
                );
                expression  "(heatTop*({share:g}*sun + longwave + latent + sensible) + heatLight*{1.0 - share:g}*sun)/{fluxes.RHO_W * fluxes.CP_W:g}";
            }}
        }}
    }}
}}
"""


# --------------------------------------------------------------------------- #
# the case
# --------------------------------------------------------------------------- #

def outflow_shares(of_mesh, total: float) -> dict[str, float]:
    """Discharge of every outlet [m3/s]: the steady discharge, divided between several outlets as the velocity of the 2D result goes through them. Under a lid, one pressure at several outlets would divide it by chance."""
    outlets = list(of_mesh.outlet_patches)
    if len(outlets) == 1:
        return {outlets[0]: total}
    mesh, flux = of_mesh.polymesh, {}
    uv = np.nan_to_num(np.asarray(of_mesh.column_uv, dtype=float)) if of_mesh.column_uv is not None else None
    for name in outlets:
        faces = mesh.patch_face_ids(name)
        corners = mesh.points[mesh.faces[faces]]
        area = 0.5 * np.cross(corners[:, 2] - corners[:, 0], corners[:, 3] - corners[:, 1])
        flux[name] = (np.hypot(area[:, 0], area[:, 1]).sum() if uv is None else
                      max(float((area[:, :2] * uv[of_mesh.cell_column[mesh.owner[faces]]]).sum()), 0.0))
    whole = sum(flux.values())
    if whole <= 0:
        return {name: total / len(outlets) for name in outlets}
    return {name: total * value / whole for name, value in flux.items()}


def write_fields(of_mesh, cfg, case_dir: Path, *, state, period: Period, surface: Surface,
                 initial: float, layers=None) -> list[Path]:
    """Write ``0/``: the flow of the 2D result, the temperature of the start (*initial* everywhere, or that of the :class:`~axqua.heat.profile.Profile` *layers* at the height of every cell), and the fields of :class:`Surface`."""
    from axqua.solvers.openfoam import fields as of_fields

    zero = Path(case_dir) / "0"
    zero.mkdir(parents=True, exist_ok=True)
    k, epsilon, omega = of_fields.turbulence_scales(state, cfg)
    walls = of_mesh.wall_patches
    kelvin = initial + fluxes.KELVIN
    clock = [float(t) for t in period.solver_time(period.times)]

    def table(inlet, outlet, wall, top) -> dict[str, dict[str, str]]:
        def entry(rule, patch):
            return rule(patch) if callable(rule) else dict(rule)

        out = {patch: entry(inlet, patch) for patch in of_mesh.inlet_patches}
        out |= {patch: entry(outlet, patch) for patch in of_mesh.outlet_patches}
        out |= {patch: entry(wall, patch) for patch in walls}
        out[of_mesh.top_patch] = entry(top, of_mesh.top_patch)
        return out

    def scalar(name, dimensions, internal, *rules) -> str:
        return of_fields.render_field("volScalarField", name, dimensions, internal, table(*rules))

    def transported(value: float, wall: dict) -> tuple:
        here = f"uniform {value:.6g}"
        return ({"type": "fixedValue", "value": here},
                {"type": "inletOutlet", "inletValue": here, "value": here}, wall, gradient)

    gradient = {"type": "zeroGradient"}
    derived = {"type": "calculated", "value": "uniform 0"}
    flux = {"type": "fixedFluxPressure", "rho": "rhok", "value": "uniform 0"}
    files = {
        "U": of_fields.render_field(
            "volVectorField", "U", "[0 1 -1 0 0 0 0]",
            of_fields.vector_list(of_fields.initial_velocity(of_mesh, np.ones(of_mesh.n_cells), state)),
            table(lambda p: {"type": "flowRateInletVelocity",
                             "volumetricFlowRate": f"constant {period.inflows[p]:.8g}",
                             "value": "uniform (0 0 0)"},
                  # The discharge and not the pressure is given at the outflow: a pressure
                  # that is the same over the depth does not hold layers of warm and cold
                  # water, and would draw the cold water out first.
                  lambda p: {"type": "flowRateOutletVelocity",
                             "volumetricFlowRate": f"constant {period.outflows[p]:.8g}",
                             "value": "uniform (0 0 0)"},
                  {"type": "noSlip"}, {"type": "slip"})),
        "p_rgh": scalar("p_rgh", "[0 2 -2 0 0 0 0]", "uniform 0", flux, flux, flux, flux),
        "T": scalar("T", "[0 0 0 1 0 0 0]",
                    f"uniform {kelvin:.8g}" if layers is None else of_fields.scalar_list(
                        layers.at(0.5 * sum(of_mesh.cell_bounds)) + fluxes.KELVIN),
                    lambda p: {"type": "uniformFixedValue",
                               "uniformValue": _table(clock, [t + fluxes.KELVIN for t in
                                                              period.temperatures[p]])},
                    {"type": "inletOutlet", "inletValue": f"uniform {kelvin:.8g}",
                     "value": f"uniform {kelvin:.8g}"}, gradient, gradient),
        # No turbulent exchange through the inflow: beside the prescribed temperature it would
        # take heat out of the model against the flow (3 % of the surface heat in a pool).
        "alphat": scalar("alphat", "[0 2 -1 0 0 0 0]", "uniform 0",
                         {"type": "fixedValue", "value": "uniform 0"}, derived, derived, derived),
        "nut": scalar("nut", "[0 2 -1 0 0 0 0]", "uniform 0", derived, derived,
                      (derived if cfg.openfoam.turbulence == "laminar" else
                       lambda p: of_fields._wall_entries(of_mesh, cfg, p)), derived),
        "heatTop": scalar("heatTop", "[0 0 0 0 0 0 0]", of_fields.scalar_list(surface.top_share),
                          gradient, gradient, gradient, gradient),
        "heatLight": scalar("heatLight", "[0 0 0 0 0 0 0]", of_fields.scalar_list(surface.light_share),
                            gradient, gradient, gradient, gradient),
        "skyView": scalar("skyView", "[0 0 0 0 0 0 0]",
                          of_fields.scalar_list(surface.sky[surface.cell_column]),
                          gradient, gradient, gradient, gradient),
    }
    if surface.wind_share is not None:
        files["windTop"] = scalar("windTop", "[0 0 0 0 0 0 0]",
                                  of_fields.scalar_list(surface.wind_share),
                                  gradient, gradient, gradient, gradient)
    for sector, share in surface.sun.items():
        name = f"sunlit{sector}"
        files[name] = scalar(name, "[0 0 0 0 0 0 0]",
                             of_fields.scalar_list(share[surface.cell_column]),
                             gradient, gradient, gradient, gradient)
    if cfg.openfoam.turbulence != "laminar":
        files["k"] = scalar("k", "[0 2 -2 0 0 0 0]", f"uniform {k:.6g}", *transported(
            k, {"type": "kqRWallFunction", "value": f"uniform {k:.6g}"}))
        if cfg.openfoam.turbulence == "kEpsilon":
            files["epsilon"] = scalar("epsilon", "[0 2 -3 0 0 0 0]", f"uniform {epsilon:.6g}",
                                      *transported(epsilon, {"type": "epsilonWallFunction",
                                                             "value": f"uniform {epsilon:.6g}"}))
        else:
            files["omega"] = scalar("omega", "[0 0 -1 0 0 0 0]", f"uniform {omega:.6g}",
                                    *transported(omega, {"type": "omegaWallFunction",
                                                         "value": f"uniform {omega:.6g}"}))
    files["gradT"] = of_fields.render_field(
        "volVectorField", "gradT", "[0 -1 0 1 0 0 0]", "uniform (0 0 0)",
        table(gradient, gradient, gradient, gradient))
    for name, text in files.items():
        (zero / name).write_text(text)
    return [zero / name for name in files]


_SCHEMES = """ddtSchemes
{
    default         Euler;
}

gradSchemes
{
    default         Gauss linear;
    limited         cellLimited Gauss linear 1;
}

divSchemes
{
    default         none;
    div(phi,U)      Gauss linearUpwind limited;
    // no new highest or lowest temperature from the transport
    div(phi,T)      Gauss limitedLinear 1;
    div(phi,k)      Gauss upwind;
    div(phi,epsilon) Gauss upwind;
    div(phi,omega)  Gauss upwind;
    div((nuEff*dev2(T(grad(U))))) Gauss linear;
}

laplacianSchemes
{
    default         Gauss linear limited corrected 0.33;
}

interpolationSchemes
{
    default         linear;
}

snGradSchemes
{
    default         limited corrected 0.33;
}

wallDist
{
    method          meshWave;
}
"""

_SOLUTION = """solvers
{
    p_rgh
    {
        solver          GAMG;
        smoother        GaussSeidel;
        tolerance       1e-07;
        relTol          0.05;
    }

    p_rghFinal
    {
        $p_rgh;
        // What is left of the continuity error is a source of heat: with a relative
        // tolerance of 0.01 the mixing of 10 and 22 deg C gave water of 22.9 deg C.
        tolerance       1e-08;
        relTol          0;
    }

    "(U|T|k|epsilon|omega)"
    {
        solver          PBiCGStab;
        preconditioner  DILU;
        tolerance       1e-07;
        relTol          0.05;
    }

    "(U|T|k|epsilon|omega)Final"
    {
        $U;
        tolerance       1e-08;
        relTol          0;
    }
}

PIMPLE
{
    momentumPredictor yes;
    nOuterCorrectors 2;
    nCorrectors     2;
    nNonOrthogonalCorrectors 1;
    // the discharge is given at every inflow and outflow, so the pressure needs a level
    pRefCell        0;
    pRefValue       0;
}

relaxationFactors
{
    equations
    {
        ".*"            1;
    }
}
"""


def _monitor(name: str, body: str, interval: float) -> str:
    return f"""    {name}
    {{
        writeControl    runTime;
        writeInterval   {interval:g};
        log             no;
        writeFields     no;
        fields          (T);
{body}
    }}"""


def control_dict(of_mesh, cfg, period: Period, surface: Surface) -> str:
    """``system/controlDict`` with the monitors of the temperature: at every outflow, of all the water, of its surface and at the loggers."""
    end = period.spinup + period.length
    interval = max(period.write_interval / 10.0, 1e-6)
    names = ["heatTop", "heatLight", "skyView", *(f"sunlit{s}" for s in surface.sun),
             *(["windTop"] if surface.wind_share is not None else [])]
    library = 'libs            ("libfieldFunctionObjects.so");'
    monitors = [f"""    // The fields of the heat exchange that do not change in time
    heatFields
    {{
        type            readFields;
        {library}
        fields          ({' '.join(names)} gradT);
    }}

    // For the turbulence between layers of warm and cold water
    gradientT
    {{
        type            grad;
        {library}
        field           T;
        result          gradT;
        executeControl  timeStep;
        writeControl    none;
    }}"""]
    for patch in of_mesh.outlet_patches:
        monitors.append(_monitor(f"T_{patch.replace('-', '_')}", f"""        type            surfaceFieldValue;
        {library}
        regionType      patch;
        name            {patch};
        operation       weightedAverage;
        weightField     phi;""", interval))
    monitors.append(_monitor("T_surface", f"""        type            surfaceFieldValue;
        {library}
        regionType      patch;
        name            {of_mesh.top_patch};
        operation       areaAverage;""", interval))
    monitors.append(_monitor("T_water", f"""        type            volFieldValue;
        {library}
        regionType      all;
        operation       volAverage;""", interval))
    if period.loggers:
        places = "\n".join("            ({:.6f} {:.6f} {:.6f})".format(*item["probe"])
                           for item in period.loggers)
        monitors.append(f"""    loggers
    {{
        type            probes;
        libs            ("libsampling.so");
        writeControl    runTime;
        writeInterval   {interval:g};
        fields          (T);
        probeLocations
        (
{places}
        );
    }}""")
    body = "\n\n".join(monitors)
    step = max(min(0.2 * float(cfg.openfoam.max_courant) * of_mesh.grid.dx
                   / max(cfg.hydrodynamics.initial_velocity_guess, 0.1), 1.0), 1e-3)
    return f"""application     {SOLVER};

startFrom       startTime;
startTime       0;
stopAt          endTime;
endTime         {end:.10g};
deltaT          {step:g};

adjustTimeStep  yes;
maxCo           {MAX_COURANT:g};
maxDeltaT       {min(period.write_interval, 60.0, period.max_step):.4g};

writeControl    adjustable;
writeInterval   {period.write_interval:.10g};
purgeWrite      0;
writeFormat     binary;
writePrecision  10;
writeCompression off;
timeFormat      general;
timePrecision   10;
runTimeModifiable no;

functions
{{
{body}
}}
"""


def turbulence_source(period: Period) -> str:
    """The entry of ``fvOptions`` with which warm water above cold water damps the turbulence between them, and cooling from above feeds it: the production by buoyancy ``G = -g beta alphat dT/dz`` in the equation of k.

    This is not OpenFOAM's own ``buoyancyTurbSource``. Its incompressible form (v2406) has the opposite sign of its compressible one, so stable layers *produce* turbulence: in a lock exchange of 12 K (2026-12-19) the fronts stopped after 6 m, where they go 15 m with this source and 19 m in theory, without friction. The gradient of the temperature comes from the function object ``gradientT``, because the expressions of an ``fvOption`` have no gradient.
    """
    production = f"-{GRAVITY:g}*{period.expansion:.6g}*alphat*gradT.z()"
    return f"""
// Layers of warm water above cold water damp the turbulence between them
buoyancyTurbulence
{{
    type            scalarSemiImplicitSource;
    selectionMode   all;
    volumeMode      specific;
    sources
    {{
        k
        {{
            explicit {{ type exprField; expression "max({production}, 0)"; }}
            implicit {{ type exprField; expression "min({production}, 0)/(k + 1e-12)"; }}
        }}
    }}
}}
"""


def write_dicts(of_mesh, cfg, case_dir: Path, *, period: Period, surface: Surface, weather,
                wind=None) -> list[Path]:
    from axqua.solvers.openfoam import dicts

    case_dir = Path(case_dir)
    system, constant = case_dir / "system", case_dir / "constant"
    stage = system / dicts.STAGE_DIRS["run"]
    stage.mkdir(parents=True, exist_ok=True)
    constant.mkdir(parents=True, exist_ok=True)
    transport = f"""transportModel  Newtonian;
nu              {cfg.openfoam.water_viscosity:g};

// Density: rho = rho_0 (1 - beta (T - TRef))
beta            {period.expansion:.6g};
TRef            {period.reference + fluxes.KELVIN:.8g};

Pr              {PRANDTL:g};
Prt             {PRANDTL_TURBULENT:g};
"""
    options = heat_source(cfg, surface, weather, period)
    if wind is not None:
        options += wind_source(wind, period)
    if cfg.openfoam.turbulence != "laminar" and period.expansion > 0:
        options += turbulence_source(period)
    files = {
        stage / "controlDict": dicts._dict_file(
            "controlDict", control_dict(of_mesh, cfg, period, surface), location="system"),
        stage / "fvSchemes": dicts._dict_file("fvSchemes", _SCHEMES, location="system"),
        stage / "fvSolution": dicts._dict_file("fvSolution", _SOLUTION, location="system"),
        system / "decomposeParDict": dicts.decompose_par_dict(cfg),
        constant / "fvOptions": dicts._dict_file("fvOptions", options, location="constant"),
        constant / "g": dicts.gravity(),
        constant / "transportProperties": dicts._dict_file(
            "transportProperties", transport, location="constant"),
        constant / "turbulenceProperties": dicts.turbulence_properties(cfg),
    }
    for path, text in files.items():
        path.write_text(text)
    dicts.activate(case_dir, "run")
    return list(files)


@dataclass
class TemperatureArtifacts:
    """What a build of the temperature case produced."""

    case_dir: Path
    mesh: object
    period: Period
    surface: Surface
    record: dict = field(default_factory=dict)

    def lines(self) -> list[str]:
        p = self.period
        first, last = p.inflow_temperature().min(), p.inflow_temperature().max()
        return [f"water temperature model built in {self.case_dir}",
                f"  {self.mesh.n_cells:,} cells in {self.mesh.n_layers} layers, {p.volume:,.0f} m3 "
                f"of water below {p.surface:,.0f} m2 of water surface",
                f"  inflow {p.discharge:g} m3/s at {first:.1f} to {last:.1f} deg C over "
                f"{p.length / 3600.0:.1f} h, after {p.spinup:.0f} s of spin-up",
                *(f"  note: {note}" for note in p.notes)]


def locate_loggers(cfg, of_mesh, surface: Surface) -> tuple[list[dict], list[str]]:
    """The loggers of the block ``heat`` that stand in the water of the model, each with the center of the cell at the bed of its column, and a note on the others."""
    from scipy.spatial import cKDTree

    from axqua.heat import observations

    h = cfg.heat
    if h.observation_points is None:
        return [], []
    points = observations.read_points(h.observation_points, cfg.crs_epsg)
    distance, column = cKDTree(np.asarray(of_mesh.grid.cell_xy)).query(points[["x", "y"]].to_numpy())
    inside = distance <= 0.75 * of_mesh.grid.dx
    out = []
    for name, c in zip(points["id"][inside], column[inside]):
        cell = int(surface.bed_cell[c])
        out.append({"id": str(name), "column": int(c), "cell": cell,
                    "probe": [float(v) for v in of_mesh.cell_centres[cell]]})
    left = points["id"][~inside].tolist()
    return out, ([f"outside the water of the model and not compared: logger {', '.join(left)}"]
                 if left else [])


def build_case(cfg, *, state=None, hotstart: str | Path | None = None) -> TemperatureArtifacts:
    """Build the case ``openfoam-temperature`` for the steady flow of *state* (the 2D result, by default the steady one of the case)."""
    import shutil

    from axqua.solvers.openfoam.case import _inlet_discharges, _no_liquid_patch
    from axqua.solvers.openfoam.hotstart import load_hotstart
    from axqua.solvers.openfoam.planview import Columns
    from axqua.solvers.openfoam.polymesh import validate, write_polymesh
    from axqua.workflow import resolve_discharge

    if not cfg.openfoam.temperature:
        raise errors.ConfigError(
            "this case does not ask for the water temperature in OpenFOAM",
            subject="openfoam.temperature",
            remedy="Switch on openfoam.temperature in the case settings, with the weather in "
                   "the block heat.")
    _check_settings(cfg)
    period, table_discharge = period_of(cfg)
    work = lid_config(cfg)
    work.openfoam.validate()
    case_dir = Path(cfg.openfoam_temperature_case_dir)
    if state is None:
        state = load_hotstart(work, hotstart)
    if state is None:
        raise errors.ConfigError(
            "the model of the water temperature needs the steady 2D result of the reach: its "
            "water surface is the upper end of the model", subject="openfoam.temperature",
            remedy="Run the steady 2D simulation of the case first.")
    try:
        q = float(resolve_discharge(work, None))
    except ValueError:
        q = 0.0
    if q <= 0:
        raise errors.ConfigError("no discharge for the model of the water temperature",
                                 subject="boundaries.prescribed_flowrate",
                                 remedy="Set boundaries.prescribed_flowrate in the case file.")

    part_notes: list[str] = []
    case_dir.mkdir(parents=True, exist_ok=True)
    own = part.with_own_boundaries(work, state, case_dir, part_notes)
    cut_out, work = own is not work, own
    of_mesh = lid_mesh(work, state, solver=SOLVER)
    of_mesh.polymesh.patch(of_mesh.top_patch).type = "patch"    # water, not a wall: no distance to it
    problems = validate(of_mesh.polymesh)
    if problems:
        raise errors.MeshError("the mesh of the water temperature is not valid: " + "; ".join(problems),
                               subject="openfoam",
                               remedy="This is a defect of aXqua; please report it.")
    period.inflows = {k: float(v) for k, v in _inlet_discharges(of_mesh, work, q).items()}
    if not of_mesh.outlet_patches:
        raise _no_liquid_patch(of_mesh, "outflow")
    period.discharge = sum(period.inflows.values())
    if cut_out:
        period.temperatures = _temperatures_of_the_part(period)
    missing = [name for name in period.inflows if name not in period.temperatures]
    if missing:
        raise errors.ConfigError(f"the inflow table has no water temperature for {', '.join(missing)}",
                                 subject="boundaries.inflow",
                                 remedy="Add a column T <name> for every inflow line.")
    period.outflows = outflow_shares(of_mesh, period.discharge)

    surface = surface_of(of_mesh, cfg)
    z_lo, z_hi = of_mesh.cell_bounds
    plan = of_mesh.grid.dx ** 2
    period.volume = float(((z_hi - z_lo)).sum() * plan)
    period.surface = float((surface.top_cell >= 0).sum() * plan)
    layers = profile.of_case(cfg)
    # with the measured layers of the beginning, the run starts at the beginning: the flow of a spin-up would wash them away
    own_spinup = 0.0 if layers is not None else math.ceil(period.volume / period.discharge)
    period.spinup = float(own_spinup if cfg.openfoam.temperature_spinup is None
                          else cfg.openfoam.temperature_spinup)
    # the solver saves at multiples of the interval, so the first result is the beginning
    period.spinup = math.ceil(period.spinup / period.write_interval - 1e-9) * period.write_interval
    xy = np.asarray(of_mesh.grid.cell_xy, dtype=float).mean(axis=0)
    weather = weather_of(cfg, period, *xy)
    add_shade(surface, of_mesh, cfg, weather)
    wind = wind_of(cfg, period)
    if wind is not None:
        surface.wind_share = wind_share(of_mesh, surface, float(cfg.heat.wind_min_depth))

    inflow = period.inflow_temperature()
    lowest = min(min(v) for k, v in period.temperatures.items() if k in period.inflows)
    highest = max(max(v) for k, v in period.temperatures.items() if k in period.inflows)
    initial = float(cfg.heat.initial_temperature if cfg.heat.initial_temperature is not None else inflow[0])
    at_start = [initial] if layers is None else layers.temperature
    lowest, highest = min(lowest, float(np.min(at_start))), max(highest, float(np.max(at_start)))
    period.reference, period.expansion = expansion(lowest, highest)
    period.max_step, oscillation, thin = buoyancy_step(z_hi - z_lo, lowest, highest, period.expansion)
    period.notes.append(
        f"time step at most {period.max_step:.3g} s: water of {lowest:.1f} to {highest:.1f} deg C, "
        f"layered within two cells of {thin:.2g} m, would oscillate up and down every "
        f"{oscillation:.0f} s")
    period.loggers, notes = locate_loggers(cfg, of_mesh, surface)
    period.notes += notes
    _notes(cfg, period, table_discharge, lowest, highest, q if cut_out else period.discharge)
    period.notes += part_notes
    period.notes += [str(n) for n in of_mesh.notes]

    if case_dir.exists():
        _clear_case(case_dir)
    case_dir.mkdir(parents=True, exist_ok=True)
    write_polymesh(of_mesh.polymesh, case_dir)
    write_fields(of_mesh, work, case_dir, state=state, period=period, surface=surface, initial=initial,
                 layers=layers)
    write_dicts(of_mesh, work, case_dir, period=period, surface=surface, weather=weather, wind=wind)
    Columns.of(of_mesh).save(case_dir)
    surface.save(case_dir)
    weather.to_csv(case_dir / "constant" / "weather.csv", index=False, float_format="%.6g")
    (case_dir / "case.foam").write_text("")
    period.save(case_dir)
    art = TemperatureArtifacts(case_dir=case_dir, mesh=of_mesh, period=period, surface=surface)
    from axqua.core.capabilities import refresh_markers

    refresh_markers(cfg)
    for line in art.lines():
        log.info("%s", line)
    shutil.rmtree(case_dir / "postProcessing", ignore_errors=True)
    return art


def _temperatures_of_the_part(period: Period) -> dict[str, list[float]]:
    """The temperature of the water that enters a part of the reach: that of the inflow lines of the case, where all have the same."""
    series = list(period.temperatures.values())
    if any(not np.allclose(other, series[0], atol=0.05) for other in series[1:]):
        raise errors.ConfigError(
            "the inflow lines of the case have different water temperatures, and how they mix on the way to this part of the reach is not yet available",
            subject="openfoam.roi",
            remedy="Remove the outline of the OpenFOAM model so that it computes the whole reach, or give all inflow lines one temperature.")
    period.notes.append("the water enters this part of the reach with the temperature of the inflow table: what the sun and the air change on the way to it is left out")
    return {name: list(series[0]) for name in period.inflows}


def buoyancy_step(heights, lowest: float, highest: float, beta: float) -> tuple[float, float, float]:
    """``(longest time step [s], period of the oscillation [s], thickness of a cell [m])`` for the sharpest layers the mesh can hold.

    The run may form layers that neither the inflow nor the start has, so the step is chosen for the whole span of the temperatures (at least :data:`LEAST_SPAN`) across two of the thinnest cells (the thinnest :data:`THIN_SHARE` left out). Water that is pushed out of such layers oscillates with the buoyancy frequency ``N = sqrt(g beta dT / dz)``, and the step is :data:`BUOYANCY_STEP` / N.
    """
    heights = np.asarray(heights, dtype=float)
    thin = float(np.quantile(heights[heights > 0], THIN_SHARE)) if (heights > 0).any() else 1.0
    span = max(highest - lowest, LEAST_SPAN)
    frequency = math.sqrt(max(GRAVITY * beta * span / (2.0 * thin), 1e-12))
    return BUOYANCY_STEP / frequency, 2.0 * math.pi / frequency, thin


def _notes(cfg, period: Period, table_discharge, lowest: float, highest: float, discharge: float) -> None:
    """What somebody who reads the result has to know about the assumptions."""
    low, high = float(np.min(table_discharge)), float(np.max(table_discharge))
    off = max(abs(low - discharge), abs(high - discharge)) / discharge
    if off > DISCHARGE_TOLERANCE:
        period.notes.append(
            f"the flow is steady at {discharge:.3g} m3/s, the discharge of the case, while "
            f"the inflow table has {low:.3g} to {high:.3g} m3/s in this period")
    if lowest < 6.0:
        period.notes.append(
            "water is heaviest at 4 deg C, which a density that falls evenly with the "
            f"temperature does not reproduce; the water is as cold as {lowest:.1f} deg C, where "
            "differences of the density are small")
    if cfg.heat.bed_exchange:
        period.notes.append("the heat exchange with the sediment (heat.bed_exchange) is not yet "
                            "available in this simulation and is left out")


def _clear_case(case_dir: Path) -> None:
    """Remove what an earlier build and run left; anything that is not part of such a case stays."""
    import shutil

    from axqua.solvers.openfoam.layout import processor_folders
    from axqua.solvers.openfoam.planview import COLUMNS_FILE

    for entry in [path for _, path in time_folders(case_dir)] + processor_folders(case_dir) + [
            case_dir / name for name in ("constant", "system", "postProcessing", "VTK")]:
        if entry.is_dir():
            shutil.rmtree(entry)
    for name in (*PRODUCTS, RECORD, SURFACE_FILE, COLUMNS_FILE, "case.foam"):
        (case_dir / name).unlink(missing_ok=True)


# --------------------------------------------------------------------------- #
# running
# --------------------------------------------------------------------------- #

def is_built(case_dir: Path) -> bool:
    return ((Path(case_dir) / "constant" / "polyMesh" / "faces").is_file()
            and (Path(case_dir) / RECORD).is_file())


def run_case(cfg, *, n_processors: int | None = None, runtime=None, check_mesh: bool = True,
             reconstruct: bool = True, sink=None, show_progress: bool = True, should_stop=None):
    """Run the solver on the built case, for the period it was built for."""
    from axqua.solvers.openfoam.runtime import OpenFoamRuntime

    case_dir = Path(cfg.openfoam_temperature_case_dir)
    period = Period.load(case_dir)
    own = lid_config(cfg).openfoam
    own.solver, own.device = SOLVER, "cpu"
    try:
        now, _ = period_of(cfg)
    except errors.AxquaError:
        now = None
    if now is None or (now.times, now.temperatures) != (period.times, period.temperatures):
        log.warning("the inflow table or the period has changed since the model was built; the run "
                    "computes the period from %g to %g s it was built for", period.start, period.end)
    runtime = runtime or OpenFoamRuntime(own, device="cpu")
    if check_mesh:
        usable, failed, _ = runtime.check_mesh(case_dir)
        if not usable:
            raise errors.MeshError(
                "checkMesh found problems that prevent a run", subject=str(case_dir),
                remedy="Build the case with larger cells (openfoam.cell_size or cell_size_factor).",
                failed_checks=list(failed))
        if failed:
            log.info("checkMesh: runnable, with marginal faces: %s", "; ".join(failed))
    for name in PRODUCTS:
        (case_dir / name).unlink(missing_ok=True)
    n = int(n_processors if n_processors is not None else own.n_processors)
    proc = runtime.run_stage(case_dir, "run", end_time=period.spinup + period.length,
                             n_processors=n, show_progress=show_progress, sink=sink,
                             should_stop=should_stop)
    if should_stop is not None and should_stop():
        return proc
    if proc.returncode != 0:
        raise errors.SolverError(
            f"{SOLVER} ended with code {proc.returncode}", subject=str(case_dir),
            remedy="Read the log of the run for the first error. Larger cells "
                   "(openfoam.cell_size_factor) make the flow more stable.",
            component=SOLVER, return_code=proc.returncode)
    if reconstruct and n > 1:
        runtime.reconstruct(case_dir)
    return proc


# --------------------------------------------------------------------------- #
# after the run
# --------------------------------------------------------------------------- #

@dataclass
class Evaluation:
    files: list[Path] = field(default_factory=list)
    summary: dict[str, float] = field(default_factory=dict)

    def lines(self) -> list[str]:
        s = self.summary
        if not s:
            return []
        out = [f"water temperature: inflow {s['inflow_mean']:.2f}, outflow {s['outflow_mean']:.2f} "
               f"deg C on average over the period; the surface is up to {s['layering']:.2f} K "
               "warmer than the water at the bed (95 % of the area stay below)"]
        if "balance_error" in s:
            out.append(f"heat balance: {s['heat_surface']:+.3g} K from the air and the sun, "
                       f"{s['heat_flow']:+.3g} K from the flow, {s['heat_stored']:+.3g} K stored "
                       f"in the water; {s['balance_error']:+.2g} K not accounted for")
        return out


def read_probes(case_dir: str | Path, name: str) -> tuple[np.ndarray, np.ndarray]:
    """``(times, values)`` of the points of a ``probes`` monitor, over all starts of the run."""
    times, values = [], []
    root = Path(case_dir) / "postProcessing" / name
    for _, folder in time_folders(root):
        path = folder / "T"
        if path.is_file():
            data = np.loadtxt(path, comments="#", ndmin=2)
            if data.size:
                times.append(data[:, 0])
                values.append(data[:, 1:])
    if not times:
        return np.zeros(0), np.zeros((0, 0))
    return np.concatenate(times), np.concatenate(values)


def evaluate(cfg) -> Evaluation:
    """Write the temperatures over time, their figure and the result for QGIS, and compare them with the loggers."""
    import pandas as pd

    from axqua.core.selafin import append_frame
    from axqua.solvers.openfoam import planview, report

    case_dir = Path(cfg.openfoam_temperature_case_dir)
    period = Period.load(case_dir)
    saved = [(value, folder) for value, folder in time_folders(case_dir)
             if value >= period.spinup - 1e-6 and (folder / "T").is_file() and value > 0]
    if not saved:
        raise errors.SolverError(
            f"{case_dir} has no result of the water temperature", subject=str(case_dir),
            remedy="Run the simulation of the water temperature. A run on several processes has "
                   "to be reconstructed (the option Reconstruct afterwards).")
    columns = planview.Columns.load(case_dir)
    with np.load(case_dir / SURFACE_FILE) as data:
        top, bed, sky, sun, weights = (data[name] for name in ("top_cell", "bed_cell", "sky",
                                                               "sun", "weights"))
    open_ = top >= 0
    weather = pd.read_csv(case_dir / "constant" / "weather.csv")
    depth = np.bincount(columns.cell_column, weights=columns.thickness, minlength=columns.n_columns)
    out = Evaluation()
    path = case_dir / RESULT_NAME
    path.unlink(missing_ok=True)
    layering, flux = [], []
    for number, (value, folder) in enumerate(saved):
        view = planview.read(cfg, case_dir, time=folder.name)
        t = planview.read_cells(folder / "T", columns.n_cells) - fluxes.KELVIN
        mean = np.bincount(columns.cell_column, weights=t * columns.thickness,
                           minlength=columns.n_columns) / np.maximum(depth, 1e-9)
        at_bed = t[bed]
        at_top = np.where(open_, t[np.maximum(top, 0)], mean)
        clock = float(period.table_time(value))
        layering.append(np.percentile((at_top - at_bed)[open_], 95))
        since = clock - period.start
        lit = sum((np.interp(since, weather["time_s"], w) * share[open_]
                   for w, share in zip(weights, sun)), 0.0) if len(sun) else 1.0
        flux.append((clock, mean_flux(cfg, weather, since, at_top[open_], sky[open_], lit)))
        extra = [("TEMPERATURE", "DEGC", mean), ("TEMP SURFACE", "DEGC", at_top),
                 ("TEMP BED", "DEGC", at_bed), ("TEMP LAYERING", "K", at_top - at_bed)]
        _, _, variables = planview.node_variables(view, extra)
        if number == 0:
            planview.write_slf(view, path, time=clock, extra=extra)
        else:
            append_frame(path, clock, variables)
    out.files.append(path)

    series = _series(cfg, period, case_dir, weather, flux, report)
    if series is not None:
        frame, out.summary = series
        out.summary["layering"] = float(max(layering))
        frame.to_csv(case_dir / SERIES_NAME, index=False, float_format="%.6g")
        out.files += [case_dir / SERIES_NAME, _figure(frame, case_dir / FIGURE_NAME)]
    compared = compare_loggers(cfg, period, case_dir)
    if compared is not None:
        out.files += compared["files"]
        out.summary["loggers_rmse"] = compared["rmse"]
    for line in out.lines():
        log.info("%s", line)
    return out


def mean_flux(cfg, weather, seconds: float, t_surface, sky, lit=1.0) -> float:
    """Heat flux through the water surface [W/m2], the mean of the columns, *seconds* after the beginning of the period."""
    h = cfg.heat
    now = {name: float(np.interp(seconds, weather["time_s"], weather[name]))
           for name in ("direct", "diffuse", "longwave", "t_air", "e_hpa", "wind2", "pressure")}
    parts = fluxes.surface_fluxes(t_surface, sky=sky, lit=lit, albedo=h.albedo, emissivity=h.emissivity,
                                  wind_factor=h.wind_factor, **now)
    return float(np.mean(sum(np.broadcast_to(v, np.shape(t_surface)) for v in parts.values())))


def _series(cfg, period: Period, case_dir: Path, weather, flux, report):
    """``(table over time, summary)`` from the monitors, or None where a run left none."""
    import pandas as pd

    monitors = report.read_monitors(case_dir, prefix="T_")
    water = monitors.get("water")
    outlets = {name: monitors[name] for name in period.outflows if name in monitors}
    if water is None or len(outlets) != len(period.outflows):
        return None
    clock = period.table_time(water[0])
    inside = clock >= period.start - 1e-6
    solver, clock = water[0][inside], clock[inside]
    if clock.size < 2:
        return None

    def at(monitor):
        return np.interp(solver, *monitor) - fluxes.KELVIN

    total = sum(period.outflows.values())
    outflow = sum(period.outflows[name] * at(m) for name, m in outlets.items()) / total
    inflow = np.interp(clock, period.times, period.inflow_temperature())
    frame = pd.DataFrame({
        "time_s": clock,
        "time_utc": pd.to_datetime(period.origin + clock, unit="s").strftime("%Y-%m-%d %H:%M:%S"),
        "T_inflow": inflow, "T_outflow": outflow, "T_water": at(water),
        "T_surface": at(monitors["surface"]) if "surface" in monitors else np.nan,
        "T_air": np.interp(clock - period.start, weather["time_s"], weather["t_air"]),
        "heat_flux_W_m2": np.interp(clock, *np.array(flux).T)})
    span = clock[-1] - clock[0]
    stored = float(frame["T_water"].iloc[-1] - frame["T_water"].iloc[0])
    flow = float(trapezoid(inflow - outflow, clock) * period.discharge / period.volume)
    summary = {"inflow_mean": float(trapezoid(inflow, clock) / span),
               "outflow_mean": float(trapezoid(outflow, clock) / span),
               "heat_stored": stored, "heat_flow": flow}
    if len(flux) > 2:
        heat = float(trapezoid(frame["heat_flux_W_m2"], clock) * period.surface
                     / (fluxes.RHO_W * fluxes.CP_W * period.volume))
        summary |= {"heat_surface": heat, "balance_error": stored - flow - heat}
    return frame, summary


def _figure(frame, path: Path) -> Path:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    hours = frame["time_s"] / 3600.0
    fig, (upper, lower) = plt.subplots(2, 1, figsize=(8, 6), sharex=True, height_ratios=(3, 1),
                                       layout="constrained")
    for name, label, color, style in (("T_inflow", "inflow", "#0072B2", "-"),
                                      ("T_outflow", "outflow", "#D55E00", "-"),
                                      ("T_surface", "water surface", "#E69F00", "--")):
        upper.plot(hours, frame[name], color=color, ls=style, label=label)
    upper.set_ylabel("Water temperature [°C]")
    upper.grid(alpha=0.3)
    upper.legend(frameon=False, ncols=3, loc="lower center", bbox_to_anchor=(0.5, 1.0))
    lower.plot(hours, frame["heat_flux_W_m2"], color="#333333")
    lower.axhline(0.0, color="#999999", lw=0.8)
    lower.set_ylabel("Heat flux into\nthe water [W/m²]")
    lower.set_xlabel("Time since the first row of the inflow table [h]")
    lower.grid(alpha=0.3)
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return path


def compare_loggers(cfg, period: Period, case_dir: Path) -> dict | None:
    """Compare the water at the bed with the loggers of the block ``heat`` (:mod:`axqua.heat.comparison`), or None where there is nothing to compare."""
    import pandas as pd

    from axqua.heat import comparison, observations

    h = cfg.heat
    if not period.loggers or h.observations is None:
        return None
    times, values = read_probes(case_dir, "loggers")
    if not times.size:
        return None
    seconds = period.origin + period.table_time(times)
    simulated = pd.concat([pd.DataFrame({"id": item["id"], "seconds": seconds,
                                         "temperature": values[:, i] - fluxes.KELVIN})
                           for i, item in enumerate(period.loggers)], ignore_index=True)
    measured = observations.read_series(h.observations, utc_offset=float(h.observations_utc_offset))
    limits = (period.origin + period.start, period.origin + period.end)
    table = comparison.scores(simulated, measured, *limits)
    if table.empty:
        return None
    folder = Path(cfg.postprocessing_dir) / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    table.to_csv(folder / "scores.csv", index=False, float_format="%.3f")
    simulated[simulated["seconds"] >= limits[0]].to_csv(folder / "series.csv", index=False,
                                                        float_format="%.4f")
    figure = comparison.plot(folder / "comparison.png", simulated, measured, table, *limits)
    log.info("%s -> %s", comparison.summary(table), folder)
    return {"files": [folder / "scores.csv", folder / "series.csv", Path(figure)],
            "rmse": float(table["rmse"].mean())}
