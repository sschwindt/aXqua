"""The assumptions of a survey plan, with the defaults a user can change.

Every number a plan rests on is a field here, so that the wizard of the QGIS plugin can show it, the factsheet can state it, and ``survey-settings.json`` can keep it with the plan. :meth:`SurveySettings.from_dict` reads what the plugin sends: unknown keys are ignored and missing ones keep their default, so that a plugin and a library of different versions understand each other.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field

#: The kinds of survey a plan can hold, in the order they are reported.
KINDS = ("ground", "airborne", "kayak", "boat", "temperature", "sediment", "soil")

KIND_TITLES = {
    "ground": "Ground-based velocimetry (wading)",
    "airborne": "Airborne velocimetry (drone video)",
    "kayak": "Kayak drifter velocimetry",
    "boat": "Boat-based velocimetry (ADCP)",
    "temperature": "Water temperature",
    "sediment": "Riverbed sediment",
    "soil": "Soil, rain and runoff of a catchment",
}


def plan_title(kind: str, plan: dict | None = None) -> str:
    """The title of the map and the factsheet of a plan of *kind*: :data:`KIND_TITLES`, except that the bed of a lake is no riverbed."""
    if kind == "sediment" and ((plan or {}).get("summary") or {}).get("lake"):
        return "Sediment of a lake or a reservoir"
    return KIND_TITLES.get(kind, kind)

#: Where the measurements of a calibration parameter are placed.
RULES = {
    "zone": "inside one roughness zone, spread over its depths and velocities",
    "everywhere": "spread over the wetted model",
    "shear": "where the velocity changes most across the flow (shear zones, edges of recirculation)",
    "bends": "where the streamlines curve most (bends)",
    "banks": "along the banks, close to the wetted edge",
    "margins": "in the shallow margins that wet and dry",
}


@dataclass
class GroundSettings:
    """Point velocimetry by wading."""

    # wadeability: no wading deeper than max_depth; (depth up to [m], largest velocity [m/s])
    max_depth: float = 1.2
    velocity_limits: list = field(default_factory=lambda: [[0.6, 2.0], [0.9, 1.4], [1.2, 1.0]])
    # walking [km/h]; against the current: (deeper than [m], speed)
    speed_land: float = 3.0
    # dry ground can be walked on this far from the wetted edge [m], and inside the walkable areas the user draws
    bank_strip: float = 1.0
    speed_with_current: float = 1.5
    speed_against_current: list = field(default_factory=lambda: [[0.3, 1.0], [0.5, 0.5], [0.8, 0.1]])
    # durations at a vertical [s]
    time_per_depth: float = 60.0
    time_probe_height: float = 40.0
    time_water_depth: float = 60.0
    # the pressure sensor of the probe is adjusted to the atmosphere
    pressure_interval_h: float = 4.0
    pressure_minutes: float = 5.0
    # how many depths a vertical is measured at
    min_depth: float = 0.05
    depth_two_points: float = 0.3
    depth_three_points: float = 0.5
    # heights of the readings, as shares of the water depth above the riverbed
    heights_one: list = field(default_factory=lambda: [0.6])
    heights_two: list = field(default_factory=lambda: [0.2, 0.8])
    heights_three: list = field(default_factory=lambda: [0.2, 0.6, 0.8])
    surveyors: int = 1
    surveyors_per_dgps: int = 3
    dgps_seconds: float = 30.0          # recording one position, with data reception
    profile_verticals: int = 5          # verticals at two depths or more in the water that a drone or a kayak surveys at the surface
    bank_change_minutes: float = 30.0   # from one access point to another by road, packing and unpacking included

    def depths_at(self, depth: float) -> int:
        """How many depths a vertical of water depth *depth* is measured at."""
        if depth >= self.depth_three_points:
            return 3
        return 2 if depth >= self.depth_two_points else 1

    def heights(self, n: int) -> list[float]:
        return list({1: self.heights_one, 2: self.heights_two}.get(n, self.heights_three))

    def vertical_seconds(self, n: int) -> float:
        """The time one vertical with *n* depths takes."""
        return n * (self.time_per_depth + self.time_probe_height) + self.time_water_depth

    def wadeable(self, depth, velocity):
        """Whether water of *depth* and *velocity* (arrays) can be waded."""
        import numpy as np

        depth = np.asarray(depth, dtype=float)
        velocity = np.asarray(velocity, dtype=float)
        limit = np.zeros_like(depth)
        lower = -np.inf
        for upto, vmax in sorted(self.velocity_limits):
            limit = np.where((depth > lower) & (depth <= upto), float(vmax), limit)
            lower = upto
        return (depth <= self.max_depth) & (velocity <= limit)


@dataclass
class AirborneSettings:
    """Surface velocimetry from the video of a hovering drone, evaluated with pXv."""

    altitude: float = 40.0              # above the water surface [m]
    max_altitude: float = 120.0
    hfov_deg: float = 70.0              # horizontal field of view of the video
    width_px: int = 3840
    height_px: int = 2160
    fps: float = 30.0
    hover_seconds: float = 180.0
    overlap: float = 0.2
    cruise_speed: float = 5.0           # between the stations [m/s]
    battery_minutes: float = 25.0       # usable flight time of one battery
    stations_per_parameter: int = 3     # hover stations in the water of every parameter
    max_stations: int = 20
    tracer_size: float = 0.035          # [m], the corn tracers of the Isar and Inn surveys


@dataclass
class KayakSettings:
    """Drifting kayaks with a DGPS rover, after Barker et al. (2018)."""

    kayakers: int = 2
    floats: int = 1                     # how often every kayaker drifts down the reach
    log_interval: float = 5.0           # one DGPS position every [s]
    max_velocity: float = 3.0           # faster patches are avoided [m/s]
    min_depth: float = 0.2              # a kayak with its paddler floats [m]
    break_every_h: float = 2.0
    break_minutes: float = 10.0
    shuttle_minutes: float = 30.0       # carrying the kayak back for another float


@dataclass
class BoatSettings:
    """A boat with an acoustic Doppler current profiler (ADCP), for water that cannot be waded: lakes, reservoirs, estuaries and deep rivers."""

    min_depth: float = 0.5              # the boat with its ADCP goes no shallower [m]
    cruise_speed: float = 8.0           # between two places [km/h]
    transect_speed: float = 0.5         # across a section while measuring [m/s]
    draft: float = 0.1                  # of the transducer below the water surface [m]
    blanking: float = 0.2               # below the transducer, where the ADCP measures nothing [m]
    beam_angle: float = 20.0            # of the beams from the vertical [deg]
    ping_noise: float = 0.1             # standard deviation of the horizontal velocity of one ping in one cell [m/s]; an assumption, from the specification of the instrument
    ping_rate: float = 1.0              # profiles per second
    relative_error: float = 0.1         # of the velocity of the model, which the mean of a station reaches
    station_minutes: float = 2.0        # a station takes at least
    max_station_minutes: float = 20.0   # slower water is no velocity target
    boundary_transects: bool = True     # a transect across every inflow and outflow
    transect_pairs: int = 1             # at least; a pair is two transects in opposite directions
    min_exposure: float = 720.0         # of all transects of one section together [s]
    launch_minutes: float = 30.0        # launching the boat, calibrating the compass and testing the ADCP, every day
    profile_stations: int = 5           # stations in the water that a drone or a kayak surveys at the surface


@dataclass
class TemperatureSettings:
    """Fixed loggers or a mobile probe, by patches of slow, shallow and fast, deep water."""

    method: str = "loggers"             # loggers | probe
    loggers: int = 8
    points: int = 12                    # readings of a mobile probe
    slow_velocity: float = 0.2          # slower counts as slow [m/s]
    shallow_depth: float = 0.3          # shallower counts as shallow [m]
    reading_seconds: float = 60.0       # a probe needs this to settle
    install_minutes: float = 10.0       # fixing one logger
    boundary_loggers: bool = True       # one more logger at every inflow and outflow
    two_sensors_depth: float = 1.0      # slow water this deep gets a sensor near the bed and one near the surface [m]
    logger_accuracy: float = 0.2        # of a calibrated logger [deg C]
    campaign_days: float = 7.0          # how long the loggers stay
    interval_minutes: float = 10.0      # between two readings of a logger
    chains: int = 1                     # thermistor chains in a lake or a reservoir, the first at the deepest point
    outflow_chains: bool = True         # one more chain in front of every outflow of a lake or a reservoir
    casts: int = 6                      # temperature profiles from the boat in a lake or a reservoir, each with the Secchi depth
    cast_minutes: float = 10.0          # one profile with the Secchi depth
    chain_minutes: float = 30.0         # anchoring one chain from the boat, with a profile beside it


@dataclass
class SedimentSettings:
    """Grain sizes of the whole riverbed, samples of the fine sediment, and elevations that show a change of the bed."""

    samples: int = 12                   # places whose grain size is determined
    photos: bool = True                 # dry bed is photographed, and an algorithm evaluates the photos
    photo_checks: int = 2               # places where stones are counted too, to check the algorithm
    photo_minutes: float = 10.0
    stones: int = 400                   # counted at one place
    count_minutes: float = 60.0
    count_depth: float = 0.6            # deeper, nobody reaches the bed by hand [m]
    boat_samples: int = 0               # more places in deeper water, sampled from a boat with a grab sampler
    bar_height: float = 1.0             # dry ground up to this height above the water is riverbed [m]
    fine_samples: int = 4               # samples for sieving, where fine sediment settles
    fine_minutes: float = 20.0
    fine_largest_grain: float = 20.0    # larger stones are sorted out of these samples [mm]
    second_survey: str = "points"       # points | dem | fines | none: what is measured again after a flood
    elevation_points: int = 20
    elevation_seconds: float = 60.0
    control_points: int = 10            # on ground that cannot have moved
    control_minutes: float = 3.0        # for one of them, with the way there
    dgps_accuracy: float = 0.03         # vertical, one standard deviation [m]
    dem_accuracy: float = 0.1           # vertical, one standard deviation [m]
    smallest_change: float = 0.1        # of the bed elevation that the second survey is to show [m]
    # in a lake or a reservoir, everything from the boat (axqua/survey/lakebed.py)
    traps: int = 3                      # sediment traps anchored on the bed, emptied on a later trip
    trap_minutes: float = 20.0
    grab_minutes: float = 10.0          # one grab sample of the bed, with its description
    water_samples: int = 3              # beside every turbidity logger, to turn the turbidity into a concentration
    turbidity_minutes: float = 30.0     # to fix a turbidity logger and take its water samples
    survey_order: str = "special"       # IHO S-44 order of the soundings: exclusive | special | 1a | 1b | 2


@dataclass
class SoilSettings:
    """The soil, the rain and the runoff of a catchment in the hydrology mode: what Green-Ampt needs per soil and land cover, and the runoff to compare the model with."""

    moisture_accuracy: float = 0.03     # the mean soil moisture of the catchment within this, at 95 % [m3/m3]; Famiglietti et al. 2008
    moisture_points: int = 0            # readings of the handheld probe; 0: as many as the accuracy needs
    min_points: int = 3                 # places in every part of the catchment that is surveyed
    moisture_minutes: float = 1.5       # one reading of the probe in the top 6 cm
    porosity_accuracy: float = 0.05     # of the porosity of each part, at 95 % [m3/m3]; sets the number of soil cores
    core_minutes: float = 15.0          # one soil core of 100 cm3, for bulk density, porosity, moisture and texture
    ks_factor: float = 2.0              # the geometric mean of Ks within this factor, at 95 %; sets the number of infiltration tests
    infiltration_method: str = "single ring (Beerkan)"   # single ring (Beerkan) | double ring | rainfall simulator
    infiltration_minutes: float = 60.0  # one infiltration test, set-up included
    rings: int = 3                      # tests one surveyor runs at the same time, at neighboring places; a test then keeps them infiltration_minutes / rings at its place
    moisture_stations: int = 1          # soil moisture loggers that stay through the season
    station_minutes: float = 60.0       # installing one of them, with sensors at two depths
    rain_gauges: int = 1
    gauge_minutes: float = 60.0
    outlet_share: float = 0.2           # an outflow line that drains at least this share of the runoff gets a runoff station
    outlet_minutes: float = 120.0       # installing a level logger at a runoff station
    min_share: float = 0.05             # a part of the catchment smaller than this share of the area that infiltrates is not surveyed
    max_strata: int = 4                 # at most this many parts of the catchment are surveyed, the largest first
    edge_distance: float = 10.0         # places keep this distance from the outline, where the part allows it (headlands of a field) [m]
    runoff_depth: float = 0.02          # the map shows where the model has at least this depth at some time [m]
    erosion: str = "auto"               # auto | dem | none: a terrain model before and after the season; auto: dem when the case computes sediment transport
    control_points: int = 6             # on ground that cannot move, in both terrain models
    control_minutes: float = 5.0
    dem_accuracy: float = 0.03          # vertical, one standard deviation, of each terrain model [m]


@dataclass
class TimeSettings:
    """The working day."""

    date: str = ""                      # YYYY-MM-DD; empty: no calendar day
    start: str = ""                     # HH:MM; empty: 00:00
    day_hours: float = 8.0
    use_daylight: bool = True           # do not work past sunset when the day is known
    short_break_minutes: float = 10.0
    short_break_every_h: float = 2.0
    long_break_minutes: float = 30.0
    long_break_every_h: float = 4.0


@dataclass
class ParameterNeed:
    """A calibration parameter and where its measurements are placed."""

    name: str
    rule: str = "everywhere"
    zone: int | None = None
    points: int = 6
    use: bool = True
    declared: bool = False              # of the case: a calibration parameter it declares, or a zone of its roughness zone map
    note: str = ""
    limits: list | None = None          # (smallest, largest) value of the calibration range


@dataclass
class SurveySettings:
    kinds: list = field(default_factory=lambda: ["ground"])
    parameters: list = field(default_factory=list)      # ParameterNeed as dicts
    points_per_parameter: int = 6
    min_spacing: float = 0.0            # between two points [m]; 0: two mesh edges
    result: str = ""                    # a result file other than the steady run's
    online: bool = True                 # look up weather, sun and network coverage
    ground: GroundSettings = field(default_factory=GroundSettings)
    airborne: AirborneSettings = field(default_factory=AirborneSettings)
    kayak: KayakSettings = field(default_factory=KayakSettings)
    boat: BoatSettings = field(default_factory=BoatSettings)
    temperature: TemperatureSettings = field(default_factory=TemperatureSettings)
    sediment: SedimentSettings = field(default_factory=SedimentSettings)
    soil: SoilSettings = field(default_factory=SoilSettings)
    time: TimeSettings = field(default_factory=TimeSettings)

    def as_dict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict | None) -> "SurveySettings":
        return _fill(cls(), data or {})

    def needs(self) -> list[ParameterNeed]:
        return [_fill(ParameterNeed(name=str(p.get("name", ""))), p)
                for p in self.parameters if isinstance(p, dict) and p.get("name")]

    def problems(self) -> list[str]:
        """What is wrong with the numbers, in words; empty when they can be planned with."""
        out = []
        unknown = [k for k in self.kinds if k not in KINDS]
        if unknown:
            out.append(f"unknown kind of survey: {', '.join(map(str, unknown))} (one of {', '.join(KINDS)})")
        if not self.kinds:
            out.append("no kind of survey is chosen")
        g = self.ground
        if g.surveyors < 1:
            out.append("a ground-based survey needs at least one surveyor")
        if g.profile_verticals < 0:
            out.append("the number of velocity profiles must not be negative")
        if not g.bank_change_minutes >= 0:
            out.append("the time to change to another access point must not be negative")
        if not g.depth_two_points <= g.depth_three_points:
            out.append("the depth from which three depths are measured lies below the one for two depths")
        for value, text in ((g.speed_land, "the walking speed on land"), (g.speed_with_current, "the walking speed with the current"), (self.time.day_hours, "the working day"), (self.airborne.altitude, "the flight altitude"), (self.airborne.hover_seconds, "the hover time"), (self.kayak.log_interval, "the DGPS interval of the kayak"),
                            (self.airborne.fps, "the frame rate of the video"), (self.airborne.width_px, "the width of the video"), (self.airborne.height_px, "the height of the video"), (self.airborne.cruise_speed, "the cruise speed of the drone"), (self.airborne.battery_minutes, "the flight time of a battery"), (g.max_depth, "the largest wading depth"), (g.bank_strip, "the strip along the wetted edge that can be walked on")):
            if not value > 0:
                out.append(f"{text} must be larger than zero")
        if not 0 < self.airborne.hfov_deg < 180:
            out.append("the field of view of the video lies between 0 and 180 degrees")
        if not 0 <= self.airborne.overlap < 1:
            out.append("the overlap of the video frames lies between 0 and 1")
        against, limits = _pairs(g.speed_against_current), _pairs(g.velocity_limits)
        if against is None:
            out.append("the walking speeds against the current are pairs of a depth [m] and a speed [km/h], such as [[0.3, 1.0], [0.5, 0.5]]")
        elif any(speed <= 0 for _, speed in against):
            out.append("the walking speeds against the current must be larger than zero")
        if limits is None or not limits:
            out.append("the velocity limits of wading are pairs of a depth [m] and a velocity [m/s], such as [[0.6, 2.0], [0.9, 1.4]]")
        for name, values in (("one depth", g.heights_one), ("two depths", g.heights_two), ("three depths", g.heights_three)):
            if _numbers(values) is None:
                out.append(f"the heights of the readings at {name} are numbers between 0 and 1")
        o = self.boat
        for value, text in ((o.cruise_speed, "the speed of the boat between two places"), (o.transect_speed, "the speed of the boat across a section"), (o.min_depth, "the shallowest water of the boat"), (o.ping_noise, "the error of one ping"),
                            (o.ping_rate, "the pings per second"), (o.relative_error, "the error of the mean at a station"), (o.station_minutes, "the shortest station"), (o.max_station_minutes, "the longest station")):
            if not value > 0:
                out.append(f"{text} must be larger than zero")
        if o.draft < 0 or o.blanking < 0 or o.launch_minutes < 0 or o.min_exposure < 0 or o.profile_stations < 0 or o.transect_pairs < 1:
            out.append("the draft, the blanking distance, the time to launch the boat, the exposure and the profile stations must not be negative, and a section needs at least one pair of transects")
        if not 0 <= o.beam_angle < 60:
            out.append("the angle of the beams of the ADCP lies between 0 and 60 degrees")
        if o.station_minutes > o.max_station_minutes:
            out.append("the shortest station is longer than the longest")
        if self.kayak.kayakers < 1:
            out.append("a kayak survey needs at least one kayaker")
        if self.temperature.method not in ("loggers", "probe"):
            out.append("the temperature method is 'loggers' or 'probe'")
        for name, text in (("logger_accuracy", "the accuracy of a logger"), ("campaign_days", "the days the loggers stay in the river"), ("interval_minutes", "the interval between two readings of a logger")):
            if not getattr(self.temperature, name) > 0:
                out.append(f"{text} must be larger than 0")
        if self.temperature.chains < 0 or self.temperature.casts < 0 or self.temperature.chain_minutes < 0 or not self.temperature.cast_minutes > 0:
            out.append("the chains, the profiles from the boat and the time to anchor a chain must not be negative, and a profile takes longer than 0 min")
        b = self.sediment
        if b.second_survey not in ("points", "dem", "fines", "none"):
            out.append("the second survey of the sediment is 'points', 'dem', 'fines' or 'none'")
        if b.samples < 1:
            out.append("a sediment survey needs at least one place whose grain size is determined")
        if not 0 < b.fine_largest_grain <= 128:
            out.append("the largest grain of a sample for sieving lies between 0 and 128 mm")
        for name, text in (("dgps_accuracy", "the vertical accuracy of the DGPS"), ("dem_accuracy", "the vertical accuracy of the terrain model"), ("smallest_change", "the change of the bed elevation to detect")):
            if not getattr(b, name) > 0:
                out.append(f"{text} must be larger than 0")
        if b.survey_order not in ("exclusive", "special", "1a", "1b", "2"):
            out.append("the order of the soundings is 'exclusive', 'special', '1a', '1b' or '2' (IHO S-44)")
        if b.traps < 0 or b.water_samples < 0 or not (b.trap_minutes > 0 and b.grab_minutes > 0 and b.turbidity_minutes > 0):
            out.append("the sediment traps and the water samples must not be negative, and a trap, a grab sample and a turbidity logger take longer than 0 min")
        s = self.soil
        for name, text in (("moisture_accuracy", "the accuracy of the mean soil moisture"), ("porosity_accuracy", "the accuracy of the porosity"), ("moisture_minutes", "a reading of the soil moisture"), ("core_minutes", "a soil core"), ("infiltration_minutes", "an infiltration test"), ("dem_accuracy", "the vertical accuracy of a terrain model")):
            if not getattr(s, name) > 0:
                out.append(f"{text} must be larger than 0")
        if not s.ks_factor > 1:
            out.append("the factor within which the mean Ks is to be known must be larger than 1")
        if s.rings < 1:
            out.append("a surveyor runs at least one infiltration test at a time")
        if s.moisture_points < 0 or s.min_points < 1 or s.max_strata < 1 or s.moisture_stations < 0 or s.rain_gauges < 0 or s.control_points < 0:
            out.append("the readings, the stations, the rain gauges and the control points of the soil survey must not be negative, and it surveys at least one part of the catchment with at least one place")
        if not (0 <= s.min_share < 1 and 0 <= s.outlet_share <= 1) or s.edge_distance < 0 or not s.runoff_depth > 0:
            out.append("the smallest share of a part of the catchment lies between 0 and 1, the share of a runoff station between 0 and 1, the distance from the outline is not negative, and the depth of the runoff on the map is larger than 0")
        if s.erosion not in ("auto", "dem", "none"):
            out.append("the erosion survey is 'auto', 'dem' or 'none'")
        for text in (self.time.date,):
            if text and _date(text) is None:
                out.append(f"the date {text!r} is not of the form YYYY-MM-DD")
        if self.time.start and clock_minutes(self.time.start) is None:
            out.append(f"the start time {self.time.start!r} is not of the form HH:MM")
        return out


def _pairs(value) -> list | None:
    """*value* as a list of number pairs, or None where it is not one."""
    try:
        return [(float(a), float(b)) for a, b in value]
    except (TypeError, ValueError):
        return None


def _numbers(value) -> list | None:
    try:
        out = [float(v) for v in value]
    except (TypeError, ValueError):
        return None
    return out if out and all(0 < v < 1 for v in out) else None


def _date(text: str):
    import datetime

    try:
        return datetime.date.fromisoformat(str(text).strip())
    except ValueError:
        return None


def clock_minutes(text: str) -> float | None:
    """``"07:30"`` or ``"07h30m"`` as minutes after midnight, or None."""
    import re

    match = re.fullmatch(r"\s*(\d{1,2})\s*[:h]\s*(\d{2})\s*m?\s*", str(text))
    if not match:
        return None
    hours, minutes = int(match.group(1)), int(match.group(2))
    return hours * 60.0 + minutes if hours < 24 and minutes < 60 else None


def _fill(target, data: dict):
    """Copy the keys of *data* that *target* (a dataclass) has, keeping the type of each default."""
    for item in dataclasses.fields(target):
        if item.name not in data or data[item.name] is None:
            continue
        value, current = data[item.name], getattr(target, item.name)
        try:
            if dataclasses.is_dataclass(current):
                if isinstance(value, dict):
                    _fill(current, value)
            elif isinstance(current, bool):
                setattr(target, item.name, value if isinstance(value, bool) else str(value).strip().lower() in ("1", "true", "yes", "on"))
            elif isinstance(current, int):
                setattr(target, item.name, int(float(value)))
            elif isinstance(current, float):
                setattr(target, item.name, float(value))
            elif isinstance(current, str):
                setattr(target, item.name, str(value))
            elif isinstance(current, list):
                if isinstance(value, (list, tuple)):
                    setattr(target, item.name, [list(v) if isinstance(v, tuple) else v for v in value])
            elif item.name == "zone":
                setattr(target, item.name, None if value in (None, "") else int(float(value)))
            elif isinstance(value, (list, tuple)):
                setattr(target, item.name, list(value))
        except (TypeError, ValueError):
            continue                               # an unreadable value keeps the default
    return target


__all__ = ["AirborneSettings", "BoatSettings", "GroundSettings", "KINDS", "KIND_TITLES", "KayakSettings", "ParameterNeed", "RULES", "SedimentSettings", "SoilSettings", "SurveySettings", "TemperatureSettings", "TimeSettings", "clock_minutes", "plan_title"]
