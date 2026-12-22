"""The Survey planner without its window: the form as a table, and the texts it shows.

The window (:mod:`..gui.survey_wizard`) decides nothing. Its forms are the tables of :data:`FORMS`, one row per setting of ``axqua survey``, keyed by the dotted name the setting has in the JSON document (``ground.max_depth``). What the library answers (``survey info``, ``survey conditions``, ``survey plan``) is turned into the lines the window shows by the functions below, which need no QGIS and are tested without one.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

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

#: The layers of ``survey-plan.gpkg`` a plan fills, in the order they are drawn (the last on top), with the kind of survey each belongs to and its name in the layer tree.
PLAN_LAYERS = (
    ("soil_parts", "soil", "Soil: parts of the catchment"),
    ("temperature_patches", "temperature", "Temperature: patches of water"),
    ("kayak_avoid", "kayak", "Kayak: water to avoid"),
    ("drone_footprints", "airborne", "Drone: filmed areas"),
    ("drone_route", "airborne", "Drone: route"),
    ("boat_route", "boat", "Boat: route"),
    ("kayak_tracks", "kayak", "Kayak: drift lines"),
    ("boat_transects", "boat", "Boat: transects for the discharge"),
    ("walk_paths", "", "Walk paths"),
    ("drone_positions", "airborne", "Drone: hover positions"),
    ("boat_stations", "boat", "Boat: stations"),
    ("temperature_points", "temperature", "Temperature: points"),
    ("sediment_points", "sediment", "Sediment: samples and elevations"),
    ("soil_points", "soil", "Soil: places and stations"),
    ("survey_events", "", "Breaks and adjustments"),
    ("flowtracker_points", "ground", "Velocity verticals"),
)

#: What the table of the parameters calls a placement rule. The library's sentence is the tool tip; a rule this list does not know is shown with that sentence.
RULE_TITLES = {
    "zone": "inside a roughness zone",
    "everywhere": "over the wetted model",
    "shear": "in shear zones",
    "bends": "in bends",
    "banks": "along the banks",
    "margins": "in shallow margins",
}


def rule_title(key: str, description: str = "") -> str:
    return RULE_TITLES.get(key) or description or key


#: The layer of ``survey-plan.gpkg`` the user sets points in, and the roles a point can have.
ACCESS_LAYER = "access_points"
ROLES = ("access", "leave", "takeoff")
ACCESS_NAME = "Access points (survey plan)"
#: The layer of ``survey-plan.gpkg`` the user draws the dry ground in that can be walked on.
WALKABLE_LAYER = "walkable_areas"
WALKABLE_NAME = "Walkable areas (survey plan)"
#: The layer of ``survey-plan.gpkg`` the user draws the bridges in, for a river that cannot be waded across.
CROSSING_LAYER = "crossings"
CROSSING_NAME = "Crossings (survey plan)"
GROUP_NAME = "Survey plan"


@dataclass(frozen=True)
class Field:
    """One setting of the plan: its dotted key, what the form calls it, and how it is edited.

    ``kind`` is ``float``, ``int``, ``bool``, ``choice`` (``choices`` are ``(value, text)``), ``pairs`` (a list of two numbers each, written ``0.6: 2; 0.9: 1.4``) or ``numbers`` (a list of numbers, written ``0.2; 0.6; 0.8``).
    """

    key: str
    label: str
    kind: str = "float"
    unit: str = ""
    low: float = 0.0
    high: float = 1.0e6
    decimals: int = 2
    step: float = 0.1
    tip: str = ""
    choices: tuple = ()


@dataclass(frozen=True)
class Group:
    title: str
    fields: tuple
    note: str = ""


GROUND = (
    Group("Where a person can wade", (
        Field("ground.max_depth", "Deepest water", unit="m", high=3.0, tip="No vertical and no walk path lies in deeper water."),
        Field("ground.velocity_limits", "Largest velocity up to a depth", kind="pairs", unit="depth in m: velocity in m/s", tip="Up to the depth before the colon, water faster than the velocity after it is not waded. The default: up to 0.6 m at most 2 m/s, up to 0.9 m at most 1.4 m/s, up to 1.2 m at most 1 m/s."),
        Field("ground.min_depth", "Shallowest water for a reading", unit="m", high=1.0, tip="The probe needs this much water."),
    )),
    Group("Walking", (
        Field("ground.speed_land", "On land", unit="km/h", low=0.1, high=10.0, decimals=1),
        Field("ground.bank_strip", "On land, no farther from the wetted edge than", unit="m", low=0.1, high=500.0, decimals=1, step=0.5, tip="Terrain beside a river is often next to impassable, so the plan walks on dry ground only within this strip along the water of the model result, and inside the walkable areas drawn on the tab Access."),
        Field("ground.bank_change_minutes", "Change to another access point by road", unit="min", high=600.0, decimals=0, step=5.0, tip="Where the river cannot be crossed on foot, set an access point on each bank. The surveyors then drive from one to the other in this time, packing and unpacking included."),
        Field("ground.speed_with_current", "In the water, with the current", unit="km/h", low=0.05, high=10.0, decimals=1),
        Field("ground.speed_against_current", "In the water, against the current", kind="pairs", unit="deeper than m: km/h", tip="Against the current the speed falls with the depth. The default: deeper than 0.3 m 1 km/h, deeper than 0.5 m 0.5 km/h, deeper than 0.8 m 0.1 km/h. In shallower water the speed with the current applies."),
    )),
    Group("Time at a vertical", (
        Field("ground.time_per_depth", "Measuring at one depth", unit="s", low=1.0, high=3600.0, decimals=0, step=10.0, tip="At least 60 s for a mean velocity."),
        Field("ground.time_probe_height", "Setting the probe to a depth", unit="s", high=3600.0, decimals=0, step=10.0),
        Field("ground.time_water_depth", "Measuring the water depth", unit="s", high=3600.0, decimals=0, step=10.0),
    )),
    Group("Depths of a vertical", (
        Field("ground.depth_two_points", "Two depths from a water depth of", unit="m", high=5.0, tip="Shallower verticals are measured at one depth."),
        Field("ground.profile_verticals", "Velocity profiles in filmed water", kind="int", high=100, tip="If a drone or kayaks survey the water surface in the same plan, this many verticals are placed in that water at two depths or more. Only they show how the velocity changes with the depth."),
        Field("ground.depth_three_points", "Three depths from a water depth of", unit="m", high=5.0),
        Field("ground.heights_one", "Height of the one reading", kind="numbers", unit="share of the water depth above the riverbed"),
        Field("ground.heights_two", "Heights of the two readings", kind="numbers", unit="shares of the water depth above the riverbed"),
        Field("ground.heights_three", "Heights of the three readings", kind="numbers", unit="shares of the water depth above the riverbed"),
    ), note="The three kinds of vertical get a marker of their own on the map: a circle for one depth, a triangle for two, a square for three."),
    Group("Pressure sensor of the probe", (
        Field("ground.pressure_interval_h", "Adjust to the atmosphere every", unit="h", low=0.25, high=24.0, decimals=1, step=0.5, tip="At the start, and again after this time. The plan shows where."),
        Field("ground.pressure_minutes", "One adjustment takes", unit="min", high=60.0, decimals=0, step=1.0),
    )),
    Group("Surveyors and DGPS", (
        Field("ground.surveyors", "Surveyors with a velocity probe", kind="int", low=1, high=12, tip="Every surveyor gets a walk path of their own."),
        Field("ground.surveyors_per_dgps", "Probes one DGPS surveyor serves", kind="int", low=1, high=6, tip="A second surveyor records every position with the DGPS rover while the probe measures. At most three probes per rover are recommended."),
        Field("ground.dgps_seconds", "Recording one position", unit="s", low=1.0, high=600.0, decimals=0, step=5.0, tip="With data reception. The DGPS limits the survey only where the corrections are not received."),
    ), note="With more than one probe the DGPS surveyor walks from vertical to vertical, and the plan draws that path too."),
)

AIRBORNE = (
    Group("Flight", (
        Field("airborne.altitude", "Height above the water", unit="m", low=5.0, high=500.0, decimals=0, step=5.0),
        Field("airborne.max_altitude", "Largest height allowed", unit="m", low=5.0, high=500.0, decimals=0, step=10.0, tip="120 m above the ground in the open category of the European Union."),
        Field("airborne.hover_seconds", "Video at one position", unit="s", low=10.0, high=3600.0, decimals=0, step=30.0),
        Field("airborne.overlap", "Overlap of neighboring frames", low=0.0, high=0.9, tip="As a share of the frame."),
        Field("airborne.cruise_speed", "Speed between the positions", unit="m/s", low=0.5, high=25.0, decimals=1),
        Field("airborne.battery_minutes", "Flight time of one battery", unit="min", low=1.0, high=120.0, decimals=0, step=1.0),
    )),
    Group("Camera", (
        Field("airborne.hfov_deg", "Horizontal field of view", unit="°", low=10.0, high=150.0, decimals=1, step=1.0, tip="Of the video mode, which is often narrower than that of a photograph."),
        Field("airborne.width_px", "Frame width", kind="int", unit="px", low=320, high=16000),
        Field("airborne.height_px", "Frame height", kind="int", unit="px", low=240, high=16000),
        Field("airborne.fps", "Frames per second", low=1.0, high=240.0, decimals=2, step=1.0),
        Field("airborne.tracer_size", "Size of a tracer", unit="m", low=0.001, high=1.0, decimals=3, step=0.005, tip="A tracer should cover at least two pixels."),
    )),
    Group("How much is filmed", (
        Field("airborne.stations_per_parameter", "Hover positions per calibration parameter", kind="int", low=1, high=50),
        Field("airborne.max_stations", "Most hover positions", kind="int", low=1, high=500),
    )),
)

KAYAK = (
    Group("Kayaks", (
        Field("kayak.kayakers", "Kayakers", kind="int", low=1, high=12, tip="Two are the default, for safety. One kayaker drifts down the reach twice."),
        Field("kayak.floats", "Drifts of every kayaker", kind="int", low=1, high=20),
        Field("kayak.shuttle_minutes", "Bringing a kayak back up", unit="min", high=600.0, decimals=0, step=5.0, tip="Between two drifts down the reach."),
    )),
    Group("Recording", (
        Field("kayak.log_interval", "One DGPS position every", unit="s", low=0.1, high=120.0, decimals=1, step=1.0),
    )),
    Group("Water a kayak drifts in", (
        Field("kayak.max_velocity", "Avoid water faster than", unit="m/s", low=0.2, high=10.0, decimals=1),
        Field("kayak.min_depth", "Shallowest water", unit="m", low=0.05, high=2.0),
    )),
    Group("Breaks", (
        Field("kayak.break_every_h", "A break every", unit="h", low=0.25, high=24.0, decimals=1, step=0.5),
        Field("kayak.break_minutes", "A break takes", unit="min", high=120.0, decimals=0, step=5.0),
    )),
)

BOAT = (
    Group("Boat", (
        Field("boat.min_depth", "Shallowest water for the boat", unit="m", low=0.1, high=10.0, tip="The boat with its ADCP goes no shallower."),
        Field("boat.cruise_speed", "Speed between two places", unit="km/h", low=0.5, high=60.0, decimals=1, step=1.0),
        Field("boat.launch_minutes", "Launching, calibrating the compass and testing the ADCP", unit="min", high=240.0, decimals=0, step=5.0, tip="Every day, at the access point."),
    )),
    Group("ADCP", (
        Field("boat.draft", "Depth of the transducer in the water", unit="m", high=2.0),
        Field("boat.blanking", "Blanking distance", unit="m", high=2.0, tip="Next to the transducer, where the ADCP measures nothing."),
        Field("boat.beam_angle", "Angle of the beams from the vertical", unit="°", high=59.0, decimals=0, step=1.0, tip="Near the bed, the echo of the side lobes hides 1 - cos of this angle of the depth: about 6 % at 20°."),
        Field("boat.ping_noise", "Error of one ping in one cell", unit="m/s", low=0.001, high=2.0, decimals=3, step=0.01, tip="An assumption: take the value of your instrument for the size of its cells from its specification or planning software."),
        Field("boat.ping_rate", "Pings per second", low=0.1, high=50.0, decimals=1, step=0.5),
    )),
    Group("Stations", (
        Field("boat.relative_error", "The mean reaches an error of", unit="of the velocity", low=0.01, high=1.0, step=0.01, tip="0.1 is 10 % of the velocity of the model. A station lasts until the mean of its pings is this exact."),
        Field("boat.station_minutes", "A station takes at least", unit="min", low=0.5, high=120.0, decimals=1, step=0.5),
        Field("boat.max_station_minutes", "Water that needs longer is no target", unit="min", low=0.5, high=240.0, decimals=0, step=5.0, tip="Slower water is calibrated with water levels and the discharge instead."),
        Field("boat.profile_stations", "Velocity profiles in filmed water", kind="int", high=100, tip="If a drone or kayaks survey the water surface in the same plan, this many stations are placed in that water. Only they show how the velocity changes with the depth."),
    )),
    Group("Transects for the discharge", (
        Field("boat.boundary_transects", "A transect at every inflow and outflow", kind="bool"),
        Field("boat.transect_pairs", "Pairs of transects at least", kind="int", low=1, high=20, tip="A pair is two transects in opposite directions."),
        Field("boat.min_exposure", "All transects of a section together at least", unit="s", low=0.0, high=7200.0, decimals=0, step=60.0, tip="720 s after Mueller et al. (2013), USGS TM 3-A22."),
        Field("boat.transect_speed", "Speed of the boat on a transect", unit="m/s", low=0.05, high=5.0, step=0.05, tip="Not faster than the water."),
    )),
)

TEMPERATURE = (
    Group("Instrument", (
        Field("temperature.method", "Method", kind="choice", choices=(("loggers", "fixed loggers that stay in the river"), ("probe", "a mobile probe carried from point to point"))),
        Field("temperature.loggers", "Loggers inside the reach", kind="int", low=1, high=500),
        Field("temperature.boundary_loggers", "One more logger at every inflow and outflow", kind="bool", tip="The model needs the temperature of every inflow over the whole period. They stay in the river also if a mobile probe reads the other points."),
        Field("temperature.install_minutes", "Fixing one logger", unit="min", high=240.0, decimals=0, step=1.0),
        Field("temperature.points", "Readings of a mobile probe", kind="int", low=1, high=2000),
        Field("temperature.reading_seconds", "One reading takes", unit="s", low=1.0, high=3600.0, decimals=0, step=10.0, tip="The time a probe needs to settle."),
    )),
    Group("Recording", (
        Field("temperature.campaign_days", "Loggers stay in the river for", unit="days", low=0.5, high=400.0, decimals=1, step=1.0, tip="Several full days with different weather. A validation needs a second period."),
        Field("temperature.interval_minutes", "One reading every", unit="min", low=0.1, high=240.0, decimals=0, step=5.0, tip="Not longer than 30 min, or the highest temperature of the day is missed."),
        Field("temperature.logger_accuracy", "Accuracy of a logger", unit="°C", low=0.001, high=2.0, tip="The plan warns if the sun warms the water by less than three times this value between inflow and outflow."),
    )),
    Group("Kinds of water", (
        Field("temperature.two_sensors_depth", "Two sensors in slow water deeper than", unit="m", low=0.1, high=100.0, tip="One near the bed and one near the surface, because a slow, deep pool can be stratified. The model computes the mean over the depth."),
        Field("temperature.slow_velocity", "Slow is slower than", unit="m/s", low=0.01, high=5.0),
        Field("temperature.shallow_depth", "Shallow is shallower than", unit="m", low=0.01, high=5.0),
    ), note="The points are shared among slow and shallow, slow and deep, fast and shallow, and fast and deep water, because these patches warm and cool differently."),
    Group("In a lake or a reservoir", (
        Field("temperature.chains", "Thermistor chains", kind="int", high=50, tip="The first stands at the deepest point, the others in deep water. Their sensors follow the lake profile of the EPA."),
        Field("temperature.outflow_chains", "One more chain in front of every outflow", kind="bool", tip="The height from which an outflow draws its water sets the temperature it releases."),
        Field("temperature.chain_minutes", "Anchoring one chain", unit="min", high=480.0, decimals=0, step=5.0),
        Field("temperature.casts", "Profiles from the boat", kind="int", high=200, tip="Each with the Secchi depth, which sets how fast the light fades with the depth in the heat model."),
        Field("temperature.cast_minutes", "One profile takes", unit="min", low=1.0, high=240.0, decimals=0, step=1.0),
    ), note="A case that starts from a level water surface or computes layers of temperature is a lake or a reservoir. There the plan measures profiles from the boat (tab Boat) instead of the four kinds of water."),
)

SEDIMENT = (
    Group("Grain sizes", (
        Field("sediment.samples", "Places whose grain size is determined", kind="int", low=1, high=500),
        Field("sediment.photos", "Photograph dry riverbed instead of counting stones", kind="bool", tip="An algorithm evaluates the photos. Photos through water do not work."),
        Field("sediment.photo_checks", "Count stones too at", unit="places", kind="int", low=0, high=100, tip="At some of the photographed places, to check the algorithm."),
        Field("sediment.photo_minutes", "One photo takes", unit="min", high=240.0, decimals=0, step=5.0),
        Field("sediment.stones", "Stones counted at one place", kind="int", low=50, high=2000, tip="400 stones determine the median grain size to within about 10 %, 100 stones have nearly twice this error."),
        Field("sediment.count_minutes", "One stone count takes", unit="min", low=1.0, high=480.0, decimals=0, step=5.0),
        Field("sediment.count_depth", "Reach the bed by hand down to", unit="m", low=0.1, high=2.0, tip="In deeper water, samples need a boat and a grab sampler."),
        Field("sediment.boat_samples", "More places sampled from a boat", kind="int", low=0, high=500),
        Field("sediment.bar_height", "Dry riverbed lies at most this high above the water", unit="m", low=0.1, high=10.0, decimals=1, tip="Draw gravel bars as walkable areas, or the plan does not reach them."),
    ), note="The places are shared among riverbed with weak, medium and strong current and dry riverbed, because the flow sorts the sediment by its size."),
    Group("Fine sediment", (
        Field("sediment.fine_samples", "Samples for sieving", kind="int", low=0, high=500, tip="In calm water, where fine sediment settles."),
        Field("sediment.fine_minutes", "One sample takes", unit="min", high=240.0, decimals=0, step=5.0),
        Field("sediment.fine_largest_grain", "Largest grain of these samples", unit="mm", low=1.0, high=128.0, decimals=0, step=1.0, tip="It sets the mass of a sample. Larger stones are sorted out in the field."),
    )),
    Group("Second survey", (
        Field("sediment.second_survey", "Measured again after a flood", kind="choice", choices=(("points", "elevations at fixed points with a DGPS"), ("dem", "a second terrain model"), ("fines", "the fine sediment only (the bed stays in place)"), ("none", "nothing"))),
        Field("sediment.elevation_points", "Elevation points", kind="int", low=0, high=2000),
        Field("sediment.elevation_seconds", "One elevation takes", unit="s", low=1.0, high=3600.0, decimals=0, step=10.0),
        Field("sediment.control_points", "Check points on stable ground", kind="int", low=0, high=200, tip="On a road, a bridge or a wall. They must show the same elevation in both surveys. Otherwise, the difference is an error of the survey."),
        Field("sediment.control_minutes", "One check point takes", unit="min", high=120.0, decimals=0, step=1.0, tip="With the way there."),
        Field("sediment.dgps_accuracy", "Vertical accuracy of the DGPS", unit="m", low=0.001, high=1.0, decimals=3, tip="One standard deviation."),
        Field("sediment.dem_accuracy", "Vertical accuracy of the terrain model", unit="m", low=0.001, high=5.0, tip="One standard deviation."),
        Field("sediment.smallest_change", "Smallest change of the bed to detect", unit="m", low=0.01, high=10.0, tip="The plan warns if two surveys of this accuracy cannot show it."),
    ), note="A calibration of sediment transport compares a change with a change, so something has to be measured at two points in time."),
    Group("In a lake or a reservoir", (
        Field("sediment.traps", "Sediment traps", kind="int", high=50, tip="The first at the deepest point, the next in front of each inflow. They are emptied on a later trip."),
        Field("sediment.trap_minutes", "Anchoring one trap", unit="min", low=1.0, high=240.0, decimals=0, step=5.0),
        Field("sediment.grab_minutes", "One grab sample takes", unit="min", low=1.0, high=240.0, decimals=0, step=1.0, tip="The places whose grain size is determined are grab samples from the boat."),
        Field("sediment.water_samples", "Water samples beside each turbidity logger", kind="int", high=100, tip="They turn the turbidity into a concentration. The relation holds only for that site."),
        Field("sediment.turbidity_minutes", "One turbidity logger with its samples", unit="min", low=1.0, high=480.0, decimals=0, step=5.0),
        Field("sediment.survey_order", "Order of the soundings (IHO S-44)", kind="choice", choices=(("exclusive", "Exclusive Order"), ("special", "Special Order"), ("1a", "Order 1a"), ("1b", "Order 1b"), ("2", "Order 2")),
              tip="Sets how large a change of the bed two soundings show. In a lake the elevations are depths sounded from the boat."),
    ), note="A case that starts from a level water surface or computes layers of different temperature is a lake or a reservoir. There everything is sampled from the boat (tab Boat): grab samples, traps, and a turbidity logger in every inflow and outflow."),
)

SOIL = (
    Group("Soil moisture", (
        Field("soil.moisture_accuracy", "The mean soil moisture within", unit="m³/m³", low=0.005, high=0.2, decimals=3, step=0.005, tip="At 95 %. Sets the number of readings from the size of the catchment (Famiglietti et al. 2008)."),
        Field("soil.moisture_points", "Readings of the probe", kind="int", high=2000, tip="0: as many as the accuracy needs. Every place gets one reading anyway."),
        Field("soil.min_points", "Places in every part of the catchment, at least", kind="int", low=1, high=100),
        Field("soil.moisture_minutes", "One reading takes", unit="min", low=0.1, high=60.0, decimals=1, step=0.5),
        Field("soil.moisture_stations", "Moisture loggers through the season", kind="int", high=50, tip="They give the soil moisture at the start of every storm."),
        Field("soil.station_minutes", "Installing one logger takes", unit="min", low=1.0, high=480.0, decimals=0, step=5.0),
    ), note="All readings of one survey are taken within a few hours, because the soil dries from one hour to the next: the plan reads every place first, then does the rest of the work."),
    Group("Soil cores and infiltration", (
        Field("soil.porosity_accuracy", "The porosity of each part within", unit="m³/m³", low=0.005, high=0.3, decimals=3, step=0.005, tip="At 95 %. Sets the number of soil cores."),
        Field("soil.core_minutes", "One soil core takes", unit="min", low=1.0, high=240.0, decimals=0, step=5.0),
        Field("soil.ks_factor", "The mean Ks of each part within a factor of", low=1.1, high=10.0, decimals=1, step=0.1, tip="At 95 %. Ks spreads over orders of magnitude; a factor of 2 needs about 7 tests per part."),
        Field("soil.infiltration_method", "Infiltration tests", kind="choice", choices=(("single ring (Beerkan)", "single ring (Beerkan)"), ("double ring", "double ring"), ("rainfall simulator", "rainfall simulator"))),
        Field("soil.infiltration_minutes", "One test takes", unit="min", low=1.0, high=1440.0, decimals=0, step=5.0, tip="Set-up included. A clay soil takes hours."),
        Field("soil.rings", "Tests one surveyor runs at the same time", kind="int", low=1, high=20),
    )),
    Group("Rain and runoff", (
        Field("soil.rain_gauges", "Rain gauges", kind="int", high=50, tip="In the open, away from trees and buildings."),
        Field("soil.gauge_minutes", "Installing one gauge takes", unit="min", low=1.0, high=480.0, decimals=0, step=5.0),
        Field("soil.outlet_share", "A runoff station where a line drains at least", unit="of the runoff", high=1.0, decimals=2, step=0.05, tip="The share of the runoff of the hydrology run that leaves through the outflow line."),
        Field("soil.outlet_minutes", "Installing one runoff station takes", unit="min", low=1.0, high=960.0, decimals=0, step=10.0),
    ), note="The runoff of one storm calibrates the model; the runoff of another storm validates it."),
    Group("Parts of the catchment", (
        Field("soil.min_share", "Leave out parts smaller than", unit="of the area", high=0.5, decimals=2, step=0.01),
        Field("soil.max_strata", "Survey at most", unit="parts", kind="int", low=1, high=20),
        Field("soil.edge_distance", "Keep the places this far from the outline", unit="m", high=500.0, decimals=0, step=5.0, tip="Headlands and edges of a field are compacted or disturbed."),
        Field("soil.runoff_depth", "The map shows runoff from", unit="m", low=0.001, high=1.0, decimals=3, step=0.005),
    ), note="A part is a soil zone with one land cover. Sealed ground is not surveyed."),
    Group("Erosion", (
        Field("soil.erosion", "Two terrain models, before and after the season", kind="choice", choices=(("auto", "when the case computes sediment transport"), ("dem", "yes"), ("none", "no"))),
        Field("soil.control_points", "Control points", kind="int", high=200, tip="On ground that cannot move: a paved road, the corner of a building, or a stone set for it."),
        Field("soil.control_minutes", "One control point takes", unit="min", low=0.5, high=120.0, decimals=0, step=1.0),
        Field("soil.dem_accuracy", "Vertical accuracy of a terrain model", unit="m", low=0.001, high=5.0, decimals=3, tip="One standard deviation."),
    ), note="Sheet erosion of millimeters does not show between two terrain models; rills and gullies do."),
)

TIME = (
    Group("Working day", (
        Field("time.day_hours", "Longest working day", unit="h", low=0.5, high=24.0, decimals=1, step=0.5),
        Field("time.use_daylight", "End before sunset when the day is known", kind="bool"),
    )),
    Group("Breaks", (
        Field("time.short_break_minutes", "Short break", unit="min", high=120.0, decimals=0, step=5.0),
        Field("time.short_break_every_h", "every", unit="h", low=0.25, high=24.0, decimals=1, step=0.5),
        Field("time.long_break_minutes", "Long break", unit="min", high=240.0, decimals=0, step=5.0),
        Field("time.long_break_every_h", "every", unit="h", low=0.25, high=24.0, decimals=1, step=0.5),
    )),
)

FORMS = {"ground": GROUND, "airborne": AIRBORNE, "kayak": KAYAK, "boat": BOAT, "temperature": TEMPERATURE, "sediment": SEDIMENT, "soil": SOIL, "time": TIME}


def fields(form: str | None = None) -> list[Field]:
    """Every field of *form*, or of all forms."""
    groups = FORMS[form] if form else [group for groups in FORMS.values() for group in groups]
    return [item for group in groups for item in group.fields]


# -- the settings document ----------------------------------------------------------
def get(settings: dict, key: str, default=None):
    """The value at the dotted *key*."""
    node = settings
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def put(settings: dict, key: str, value) -> None:
    """Set the value at the dotted *key*, creating the blocks on the way."""
    node = settings
    parts = key.split(".")
    for part in parts[:-1]:
        if not isinstance(node.get(part), dict):
            node[part] = {}
        node = node[part]
    node[parts[-1]] = value


def _number(text: str) -> float:
    return float(str(text).strip().replace(",", "."))


def number_text(value) -> str:
    return f"{float(value):g}"


def pairs_text(pairs) -> str:
    """``[[0.6, 2.0], [0.9, 1.4]]`` as ``0.6: 2; 0.9: 1.4``."""
    return "; ".join(f"{number_text(a)}: {number_text(b)}" for a, b in pairs or [])


def parse_pairs(text: str) -> list[list[float]]:
    """The reverse of :func:`pairs_text`. Raises ValueError with words a person can act on."""
    out = []
    for piece in str(text).split(";"):
        if not piece.strip():
            continue
        left, colon, right = piece.partition(":")
        if not colon:
            raise ValueError(f"'{piece.strip()}' lacks the colon between its two numbers")
        try:
            out.append([_number(left), _number(right)])
        except ValueError:
            raise ValueError(f"'{piece.strip()}' is not two numbers") from None
    if not out:
        raise ValueError("at least one pair of numbers is needed")
    return sorted(out)


def numbers_text(values) -> str:
    return "; ".join(number_text(v) for v in values or [])


def parse_numbers(text: str) -> list[float]:
    out = []
    for piece in str(text).replace(",", ".").split(";"):
        if not piece.strip():
            continue
        try:
            out.append(float(piece))
        except ValueError:
            raise ValueError(f"'{piece.strip()}' is not a number") from None
    if not out:
        raise ValueError("at least one number is needed")
    return out


def heights_problem(key: str, values: list[float]) -> str:
    """What is wrong with the reading heights of *key*, or an empty text."""
    wanted = {"ground.heights_one": 1, "ground.heights_two": 2, "ground.heights_three": 3}.get(key)
    if wanted is None:
        return ""
    if len(values) != wanted:
        return f"{wanted} height{'s' if wanted > 1 else ''} needed, {len(values)} given"
    if any(not 0.0 < v < 1.0 for v in values):
        return "a height is a share of the water depth, between 0 and 1"
    return ""


# -- the parameters -----------------------------------------------------------------
def parameter_rows(info: dict) -> list[dict]:
    """The rows of the parameter table: what the case declares, then what the user added."""
    rows = []
    for item in info.get("parameters") or []:
        rows.append({"name": str(item.get("name") or ""), "rule": str(item.get("rule") or "everywhere"), "zone": item.get("zone"), "points": int(item.get("points") or 0), "use": bool(item.get("use", True)), "declared": bool(item.get("declared")), "note": str(item.get("note") or "")})
    return rows


def parameter_setting(row: dict) -> dict:
    """A row of the table as the entry of ``parameters`` in the settings."""
    out = {"name": row["name"], "rule": row["rule"], "points": int(row["points"]), "use": bool(row["use"])}
    if row.get("zone") is not None and row["rule"] == "zone":
        out["zone"] = int(row["zone"])
    return out


# -- what the library answers, in lines ---------------------------------------------
def access_lines(access: dict, roles: dict | None = None) -> list[str]:
    """Which points of the layer ``access_points`` the plan will use."""
    access = access or {}
    names = access.get("names") or {}
    lines = []
    for role in ("access", "leave", "takeoff"):
        point = access.get(role)
        if point:
            name = f" \"{names[role]}\"" if names.get(role) else ""
            lines.append(f"{role}{name}: {float(point[0]):.1f}, {float(point[1]):.1f}")
        if role == "access":
            lines += [f"access {number}: {float(x):.1f}, {float(y):.1f}" for number, (x, y) in enumerate(access.get("more_access") or [], start=2)]
    if not lines:
        lines.append("No point is set yet.")
    elif not access.get("access"):
        lines.append("A point with the role access is missing: the wading survey, the kayaks and the boat start there.")
    lines += [str(note) for note in access.get("notes") or []]
    return lines


def walkable_lines(walkable: dict) -> list[str]:
    """What the layer ``walkable_areas`` gives the plan."""
    walkable = walkable or {}
    count = int(walkable.get("count") or 0)
    if count:
        area = float(walkable.get("area") or 0.0)
        size = f"{area / 10000.0:.2f} ha" if area >= 10000.0 else f"{area:.0f} m\u00b2"
        lines = [f"{count} area{'s' if count > 1 else ''}, {size}: on land the plan walks inside {'them' if count > 1 else 'it'} and along the wetted edge."]
    else:
        lines = ["No area is drawn: on land the plan walks along the wetted edge only."]
    return lines + [str(note) for note in walkable.get("notes") or []]


def crossing_lines(crossings: dict) -> list[str]:
    """What the layer ``crossings`` gives the plan."""
    crossings = crossings or {}
    found = crossings.get("lines") or []
    lines = [f"{line.get('name') or 'crossing'}: {float(line.get('length') or 0.0):.0f} m, walked in both directions" for line in found]
    return (lines or ["No bridge is drawn: the plan crosses the river only where it can be waded."]) + [str(note) for note in crossings.get("notes") or []]


def conditions_lines(answer: dict, *, days: int = 3) -> list[str]:
    """Daylight, weather and coverage as the lines of the tab *Time and weather*."""
    lines = []
    for day in (answer.get("days") or [])[:days]:
        line = f"{day.get('date', '')}: sunrise {day.get('sunrise_text', '')}, sunset {day.get('sunset_text', '')}"
        if day.get("weather"):
            line += f"; {day['weather']}"
            if day.get("t_min") is not None and day.get("t_max") is not None:
                line += f", {float(day['t_min']):.0f} to {float(day['t_max']):.0f} °C"
            if day.get("precipitation") is not None:
                line += f", {float(day['precipitation']):.1f} mm of rain"
            if day.get("gusts") is not None:
                line += f", gusts up to {float(day['gusts']):.0f} m/s"
        lines.append(line)
    if answer.get("timezone"):
        lines.append(f"Times are local times, {answer['timezone']}.")
    suggestion = answer.get("suggestion") or {}
    if suggestion.get("start"):
        lines.append(f"Suggested working day: {suggestion['start']} to {suggestion.get('end', '')}" + (f" ({suggestion['reason']})" if suggestion.get("reason") else "") + ".")
    elif suggestion.get("reason"):
        lines.append(f"No start is suggested: {suggestion['reason']}.")
    statement = (answer.get("coverage") or {}).get("statement")
    if statement:
        lines.append(str(statement))
    lines += [f"Note: {note}" for note in answer.get("notes") or []]
    lines += [str(source) for source in answer.get("sources") or []]
    return lines


def suggested_start(answer: dict) -> str:
    """The start the library suggests, ``HH:MM``, or an empty text."""
    return str((answer.get("suggestion") or {}).get("start") or "")


def _days(summary: dict) -> str:
    days = int(summary.get("days") or 1)
    return "1 day" if days == 1 else f"{days} days"


def _span(summary: dict) -> str:
    """From when to when the survey takes; without a start time the clock of a plan starts at 00:00, so its end is a duration."""
    per_day = summary.get("per_day") or []
    start, end = (per_day[0] if per_day else summary).get("start", ""), (per_day[-1] if per_day else summary).get("end", "")
    text = f"{start} to {end}"
    if start == "00:00" and ":" in end:
        hours, minutes = end.split(":")
        text = f"{int(hours)} h {minutes} min" if int(hours) else f"{int(minutes)} min"
    return text + (f" on day {len(per_day)}" if len(per_day) > 1 else "")


def kind_line(kind: str, plan: dict) -> str:
    """One sentence on what a plan of *kind* holds."""
    s = plan.get("summary") or {}
    if kind == "ground":
        people = int(s.get("surveyors") or 1)
        return (f"{s.get('verticals', 0)} verticals ({s.get('one_depth', 0)} at one depth, {s.get('two_depths', 0)} at two, {s.get('three_depths', 0)} at three), "
                f"{people} surveyor{'s' if people > 1 else ''} with a probe, {float(s.get('walk_length') or 0) / 1000:.1f} km on foot, {_days(s)}, {_span(s)}")
    if kind == "airborne":
        batteries = int(s.get("batteries") or 1)
        return (f"{s.get('stations', 0)} hover positions at {float(s.get('altitude') or 0):.0f} m above the water, {float(s.get('flight_minutes') or 0):.0f} min in the air with "
                f"{batteries} batter{'ies' if batteries > 1 else 'y'}, {_span(s)}")
    if kind == "kayak":
        kayakers = int(s.get("kayakers") or 1)
        return (f"{s.get('floats', 0)} drifts of {float(s.get('length') or 0) / 1000:.2f} km by {kayakers} kayaker{'s' if kayakers > 1 else ''}, "
                f"about {s.get('fixes', 0)} positions, {_span(s)}")
    if kind == "boat":
        profiles = int(s.get("profiles") or 0)
        lines = int(s.get("transects") or 0)
        return (f"{s.get('stations', 0)} stations" + (f" ({profiles} for the velocity profile)" if profiles else "")
                + (f", {lines} transect section{'s' if lines > 1 else ''} for the discharge" if lines else "")
                + f", {float(s.get('cruise_length') or 0) / 1000:.1f} km by boat, {_days(s)}, {_span(s)}")
    if kind == "temperature" and s.get("lake"):
        chains, casts = int(s.get("chains") or 0), int(s.get("casts") or 0)
        return (f"{chains} thermistor chain{'s' if chains != 1 else ''}, {casts} profile{'s' if casts != 1 else ''} from the boat with the Secchi depth"
                + (f", {s['boundary_points']} logger{'s' if s['boundary_points'] > 1 else ''} in the inflows" if s.get("boundary_points") else "") + f", {_days(s)}, {_span(s)}")
    if kind == "temperature":
        what = "loggers" if s.get("method") == "loggers" else "readings of a mobile probe"
        at_ends = int(s.get("boundary_points") or 0)
        return f"{s.get('points', 0)} {what}" + (f" and {at_ends} logger{'s' if at_ends > 1 else ''} at the inflows and outflows" if at_ends else "") + f", {_days(s)}, {_span(s)}"
    if kind == "sediment" and s.get("lake"):
        parts = [f"{s.get('grain_samples', 0)} grab samples", f"{s.get('traps', 0)} sediment traps", f"{s.get('turbidity_points', 0)} turbidity loggers with {s.get('water_samples', 0)} water samples"]
        parts += [f"{s['elevation_points']} depths sounded again"] if s.get("elevation_points") else []
        return ", ".join(parts) + f", {_days(s)}, {_span(s)}"
    if kind == "soil":
        parts = [f"{s.get('places', 0)} places in {len(s.get('parts') or [])} parts of the catchment", f"{s.get('moisture', 0)} moisture readings", f"{s.get('cores', 0)} soil cores", f"{s.get('tests', 0)} infiltration tests"]
        parts += [f"{s[key]} {text}" for key, text in (("stations", "moisture loggers"), ("gauges", "rain gauges"), ("runoff_stations", "runoff stations"), ("control_points", "control points")) if s.get(key)]
        return ", ".join(parts) + f", {_days(s)}, {_span(s)}"
    if kind == "sediment":
        parts = [f"grain sizes at {s.get('grain_samples', 0)} places"]
        parts += [f"{s[key]} {text}" for key, text in (("fine_samples", "samples of the fine sediment"), ("elevation_points", "elevation points"), ("control_points", "check points")) if s.get(key)]
        return ", ".join(parts) + f", {_days(s)}, {_span(s)}"
    return ""


def plan_lines(answer: dict) -> list[str]:
    """What a plan holds, kind by kind, with its warnings, what was not planned and the notes."""
    lines = []
    plans = answer.get("plans") or {}
    for kind in KINDS:
        if kind not in plans:
            continue
        lines.append(f"{KIND_TITLES[kind]}: {kind_line(kind, plans[kind])}.")
        lines += [f"    Warning: {text}" for text in plans[kind].get("warnings") or []]
    for entry in (answer.get("skipped") or {}).values():
        lines.append(f"Not planned: {entry.get('title', '')}: {entry.get('reason', '')}." + (f" {entry['remedy']}" if entry.get("remedy") else ""))
    lines += [f"Note: {text}" for text in answer.get("notes") or []]
    if answer.get("folder"):
        lines.append(f"Maps, factsheets and survey-plan.gpkg are in {answer['folder']}.")
    return lines


def plan_files(answer: dict) -> list[tuple[str, str, str]]:
    """``(kind, map, factsheet)`` of the kinds a plan wrote files for; the map is the PDF where there is one."""
    out = []
    files = answer.get("files") or {}
    for kind in KINDS:
        entry = files.get(kind)
        if not entry:
            continue
        out.append((kind, str(entry.get("map_pdf") or entry.get("map") or ""), str(entry.get("factsheet") or "")))
    return out


def layers_to_load(answer: dict) -> list[tuple[str, str]]:
    """``(layer, title)`` of the layers of the plan that hold something, in drawing order."""
    counts = answer.get("layers") or {}
    return [(name, title) for name, _kind, title in PLAN_LAYERS if int(counts.get(name) or 0) > 0]


def layer_uri(gpkg: str | Path, layer: str) -> str:
    return f"{gpkg}|layername={layer}"
