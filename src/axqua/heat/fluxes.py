"""The heat exchange of water with the air, the sun and the bed (the reference implementation).

Sign: a flux is positive when it warms the water. Temperatures in deg C, fluxes in W/m2, vapor pressures and the air pressure in hPa, wind in m/s at 2 m above the ground.

The budget is the one of Dorthe, Pfister and Lane (2025, doi 10.1029/2024WR038860): solar radiation, longwave radiation of the sky and of the water, sensible and latent heat, and the conductive exchange with one layer of sediment (Zhang and Johnson 2016). What differs from HEC-RAS is named where it differs.
"""

from __future__ import annotations

import math

import numpy as np

#: Stefan-Boltzmann constant [W/m2/K4], water density [kg/m3] and specific heat [J/kg/K].
SIGMA = 5.670374e-8
RHO_W = 1000.0
CP_W = 4182.0
KELVIN = 273.15

#: Wind function of open water (Shuttleworth 1993, from Penman 1948): latent heat flux per hPa of vapor pressure deficit, ``WIND_B (1 + WIND_C u2)`` in W/m2/hPa. 6.43 MJ/m2/day/kPa is 7.442 W/m2/hPa.
WIND_B = 7.442
WIND_C = 0.536

#: Psychrometric constant per hPa of air pressure [1/K], FAO-56 equation 8.
GAMMA_PER_P = 6.65e-4

#: Longwave emissivity of the land and the vegetation that cover the part of the sky a node does not see.
EMISSIVITY_LAND = 0.97


def saturation_vapor_pressure(t_c):
    """Saturation vapor pressure over water [hPa] (FAO-56 equation 11)."""
    t = np.asarray(t_c, dtype=float)
    return 6.108 * np.exp(17.27 * t / (t + 237.3))


def clear_sky_emissivity(t_air_c, e_hpa):
    """Emissivity of the clear sky, Brutsaert (1975): 1.24 (e/T)^(1/7), e in hPa and T in K."""
    e = np.maximum(np.asarray(e_hpa, dtype=float), 0.01)
    return 1.24 * (e / (np.asarray(t_air_c, dtype=float) + KELVIN)) ** (1.0 / 7.0)


def longwave_down(t_air_c, e_hpa, cloud_fraction):
    """Longwave radiation of the sky [W/m2]; clouds as Crawford and Duchon (1999): ``eps = c + (1 - c) eps_clear`` with the cloud fraction *c* from 0 to 1."""
    c = np.clip(np.asarray(cloud_fraction, dtype=float), 0.0, 1.0)
    eps = np.minimum(c + (1.0 - c) * clear_sky_emissivity(t_air_c, e_hpa), 1.0)
    return eps * SIGMA * (np.asarray(t_air_c, dtype=float) + KELVIN) ** 4


def wind_at_2m(wind, height_m):
    """Wind at 2 m from a measurement at *height_m* (FAO-56 equation 47)."""
    if abs(height_m - 2.0) < 1e-9:
        return np.asarray(wind, dtype=float)
    return np.asarray(wind, dtype=float) * 4.87 / math.log(67.8 * height_m - 5.42)


def surface_fluxes(t_water, *, direct, diffuse, longwave, t_air, e_hpa, wind2, pressure,
                   lit=1.0, sky=1.0, albedo=0.06, emissivity=0.97, wind_factor=1.0):
    """The fluxes through the water surface, ``{name: W/m2}``, positive into the water.

    *lit* is the share of the surface the direct sun reaches (0 or 1 for a node), *sky* the sky view factor, which the diffuse radiation and the longwave radiation of the sky are weighted with; the rest of the hemisphere radiates at the air temperature.
    """
    tw = np.asarray(t_water, dtype=float)
    sun = (1.0 - albedo) * (direct * np.asarray(lit, float) + diffuse * np.asarray(sky, float))
    surround = EMISSIVITY_LAND * SIGMA * (t_air + KELVIN) ** 4
    sky = np.asarray(sky, dtype=float)
    lw_in = emissivity * (sky * longwave + (1.0 - sky) * surround)
    lw_out = emissivity * SIGMA * (tw + KELVIN) ** 4
    fu = wind_factor * WIND_B * (1.0 + WIND_C * wind2)
    latent = -fu * (saturation_vapor_pressure(tw) - e_hpa)
    sensible = -fu * GAMMA_PER_P * pressure * (tw - t_air)
    return {"solar": sun, "longwave": lw_in - lw_out, "latent": latent, "sensible": sensible}


def bed_conductance(thickness, density, heat_capacity, diffusivity):
    """Conductance between the water and the middle of the sediment layer [W/m2/K], ``rho c alpha / (h/2)``."""
    return density * heat_capacity * diffusivity / (0.5 * thickness)


def step(t_water, t_bed, depth, dt, *, surface, bed=None, t_deep=None, min_depth=0.05,
         dry_depth=0.001):
    """One explicit step of a node without flow: ``(t_water, t_bed)`` after *dt* seconds.

    *surface* is the sum of the surface fluxes; *bed* is ``(thickness, density, heat_capacity, diffusivity)`` or None. Water shallower than *min_depth* takes the share ``depth / min_depth`` of every flux, so that its temperature changes as if it were that deep; water shallower than *dry_depth* takes none.
    """
    tw = np.asarray(t_water, dtype=float)
    tb = np.asarray(t_bed, dtype=float)
    h = np.asarray(depth, dtype=float)
    wet = h > dry_depth
    share = np.where(wet, h / np.maximum(h, min_depth), 0.0)
    q_bed = np.zeros_like(tw)
    new_bed = tb
    if bed is not None:
        thickness, density, heat_capacity, diffusivity = bed
        k = bed_conductance(*bed)
        q_bed = share * k * (tb - tw)
        deep = k * (t_deep - tb) if t_deep is not None else 0.0
        new_bed = tb + dt * (deep - q_bed) / (density * heat_capacity * thickness)
    flux = share * np.asarray(surface, dtype=float) + q_bed
    return np.where(wet, tw + dt * flux / (RHO_W * CP_W * np.maximum(h, 1e-9)), tw), new_bed


# --------------------------------------------------------------------------- #
# the sun
# --------------------------------------------------------------------------- #

def sun_position(seconds_utc, lat_deg, lon_deg):
    """Elevation and azimuth of the sun [deg], azimuth clockwise from north.

    *seconds_utc* are seconds since 1970-01-01 UTC. The declination and the equation of time are the Fourier series of Spencer (1971), which hold to about 0.1 deg and 0.5 minutes (the leap-year cycle included).
    """
    t = np.asarray(seconds_utc, dtype=float)
    days = t / 86400.0
    year_start = (np.datetime64("1970-01-01") + np.floor(days).astype("timedelta64[D]")).astype(
        "datetime64[Y]")
    doy0 = days - (year_start.astype("datetime64[D]") - np.datetime64("1970-01-01")).astype(float)
    g = 2.0 * np.pi * doy0 / 365.0
    decl = (0.006918 - 0.399912 * np.cos(g) + 0.070257 * np.sin(g) - 0.006758 * np.cos(2 * g)
            + 0.000907 * np.sin(2 * g) - 0.002697 * np.cos(3 * g) + 0.00148 * np.sin(3 * g))
    eqt = 229.18 * (0.000075 + 0.001868 * np.cos(g) - 0.032077 * np.sin(g)
                    - 0.014615 * np.cos(2 * g) - 0.040849 * np.sin(2 * g))
    minutes = (days - np.floor(days)) * 1440.0 + eqt + 4.0 * lon_deg
    ha = np.radians(minutes / 4.0 - 180.0)
    lat = math.radians(lat_deg)
    sin_el = np.sin(lat) * np.sin(decl) + np.cos(lat) * np.cos(decl) * np.cos(ha)
    el = np.arcsin(np.clip(sin_el, -1.0, 1.0))
    east = -np.cos(decl) * np.sin(ha)
    north = np.cos(lat) * np.sin(decl) - np.sin(lat) * np.cos(decl) * np.cos(ha)
    return np.degrees(el), np.degrees(np.arctan2(east, north)) % 360.0


def extraterrestrial(seconds_utc, elevation_deg):
    """Radiation on a horizontal plane above the atmosphere [W/m2]."""
    days = np.asarray(seconds_utc, dtype=float) / 86400.0
    year_start = (np.datetime64("1970-01-01") + np.floor(days).astype("timedelta64[D]")).astype(
        "datetime64[Y]")
    doy = days - (year_start.astype("datetime64[D]") - np.datetime64("1970-01-01")).astype(float)
    distance = 1.0 + 0.033 * np.cos(2.0 * np.pi * (doy + 1.0) / 365.0)
    return 1361.0 * distance * np.maximum(np.sin(np.radians(elevation_deg)), 0.0)


def diffuse_fraction(clearness):
    """Diffuse share of the global radiation from the clearness index (Erbs et al. 1982)."""
    k = np.clip(np.asarray(clearness, dtype=float), 0.0, 1.0)
    mid = 0.9511 - 0.1604 * k + 4.388 * k**2 - 16.638 * k**3 + 12.336 * k**4
    return np.where(k <= 0.22, 1.0 - 0.09 * k, np.where(k <= 0.80, mid, 0.165))
