"""The survey planner, module by module, on a small channel that needs no file.

The channel is the one of ``survey_case``: 200 m by 60 m, flowing in the direction of x, 0.9 m deep in the middle, with a pool of 1.6 m between x = 140 m and x = 170 m that cannot be waded. Zone 1 is the upstream half, zone 2 the downstream half.
"""

from __future__ import annotations

import datetime
import json
import re
import types
from dataclasses import replace

import numpy as np
import pytest
import survey_case

from axqua.survey import conditions, placement, schedule, walk
from axqua.survey.boat import BoatRouter, BoatWater, plan_boat, slowest_resolved, station_minutes, target_depth, unmeasured
from axqua.survey.drone import footprint_size, plan_airborne
from axqua.survey.field import FlowField, SurveyError
from axqua.survey.ground import plan_ground
from axqua.survey.kayak import fast_patches, plan_kayak
from axqua.survey.lake import CHAIN, DEEPEST, LOGGER, PROFILE, plan_lake_temperature, profile_heights
from axqua.survey.settings import KINDS, GroundSettings, ParameterNeed, SurveySettings, TimeSettings, clock_minutes
from axqua.survey.temperature import CLASSES, INFLOW, OUTFLOW, REACH, _deal, class_patches, classify, expected_warming, noon_heat_flux, plan_temperature

X0, Y0 = survey_case.X0, survey_case.Y0
ACCESS, LEAVE = survey_case.ACCESS, survey_case.LEAVE


def channel_flow() -> FlowField:
    x, y, ikle, depth, u, bed = survey_case.channel()
    nx = int(round(survey_case.WIDTH / survey_case.STEP)) + 1
    column = np.arange(x.size) % nx
    return FlowField(x=x, y=y, triangles=ikle - 1, depth=depth, u=u, v=np.zeros_like(u), bed=bed, hops=np.minimum(column, nx - 1 - column), zone=np.where(x < X0 + survey_case.WIDTH / 2, 1, 2), source="r2d.slf")


@pytest.fixture(scope="module")
def flow() -> FlowField:
    return channel_flow()


def zone_needs(points: int = 6) -> list[ParameterNeed]:
    return [ParameterNeed("zone1", "zone", 1, points), ParameterNeed("zone2", "zone", 2, points)]


# --------------------------------------------------------------------------- #
# settings
# --------------------------------------------------------------------------- #


def test_the_defaults_are_the_numbers_the_user_gave():
    g = GroundSettings()
    assert g.max_depth == 1.2 and g.velocity_limits == [[0.6, 2.0], [0.9, 1.4], [1.2, 1.0]]
    assert (g.speed_land, g.speed_with_current) == (3.0, 1.5) and g.speed_against_current == [[0.3, 1.0], [0.5, 0.5], [0.8, 0.1]]
    assert (g.time_per_depth, g.time_probe_height, g.time_water_depth) == (60.0, 40.0, 60.0)
    assert g.pressure_interval_h == 4.0 and (g.surveyors, g.surveyors_per_dgps) == (1, 3)
    s = SurveySettings()
    assert s.kinds == ["ground"] and s.time.day_hours == 8.0 and s.time.start == ""
    assert (s.time.short_break_minutes, s.time.short_break_every_h, s.time.long_break_minutes, s.time.long_break_every_h) == (10.0, 2.0, 30.0, 4.0)
    assert (s.kayak.kayakers, s.kayak.log_interval, s.kayak.max_velocity, s.kayak.break_every_h, s.kayak.break_minutes) == (2, 5.0, 3.0, 2.0, 10.0)
    assert s.temperature.method == "loggers"


def test_a_vertical_takes_its_depths_the_probe_adjustments_and_the_water_depth():
    g = GroundSettings()
    assert [g.depths_at(d) for d in (0.1, 0.29, 0.3, 0.49, 0.5, 1.1)] == [1, 1, 2, 2, 3, 3]
    assert [g.vertical_seconds(n) for n in (1, 2, 3)] == [160.0, 260.0, 360.0]
    assert g.heights(1) == [0.6] and g.heights(2) == [0.2, 0.8] and g.heights(3) == [0.2, 0.6, 0.8]


@pytest.mark.parametrize("depth, velocity, ok", [
    (0.5, 1.9, True), (0.5, 2.1, False), (0.6, 2.0, True), (0.8, 1.4, True), (0.8, 1.5, False),
    (1.1, 1.0, True), (1.1, 1.1, False), (1.2, 0.5, True), (1.3, 0.1, False),
])
def test_what_can_be_waded(depth, velocity, ok):
    assert bool(GroundSettings().wadeable(depth, velocity)) is ok


def test_settings_survive_json_and_ignore_what_they_do_not_know():
    s = SurveySettings.from_dict({"kinds": ["ground", "kayak"], "ground": {"surveyors": "3", "max_depth": "deep", "velocity_limits": [[0.5, 1.5]]}, "time": {"start": "07:30", "use_daylight": "no"}, "of a later version": 1, "kayak": {"unknown": 2}})
    assert s.kinds == ["ground", "kayak"]
    assert s.ground.surveyors == 3                      # a number written as text
    assert s.ground.max_depth == 1.2                    # text that is no number keeps the default
    assert s.ground.velocity_limits == [[0.5, 1.5]]
    assert s.time.start == "07:30" and s.time.use_daylight is False
    again = SurveySettings.from_dict(json.loads(json.dumps(s.as_dict())))
    assert again.as_dict() == s.as_dict()
    assert SurveySettings.from_dict(None).as_dict() == SurveySettings().as_dict()


def test_settings_say_what_is_wrong_with_them():
    assert SurveySettings().problems() == []
    s = SurveySettings.from_dict({"kinds": ["ground", "submarine"], "ground": {"surveyors": 0}, "time": {"date": "20.06.2026", "start": "25:00"}})
    text = "; ".join(s.problems())
    assert "unknown kind of survey: submarine" in text
    assert "at least one surveyor" in text
    assert "'20.06.2026' is not of the form YYYY-MM-DD" in text
    assert "'25:00' is not of the form HH:MM" in text
    assert "no kind of survey is chosen" in SurveySettings.from_dict({"kinds": []}).problems()


def test_every_number_a_plan_divides_by_is_checked():
    wrong = SurveySettings.from_dict({"airborne": {"fps": 0, "width_px": 0, "height_px": -1, "cruise_speed": 0, "battery_minutes": 0, "hfov_deg": 180, "overlap": 1.0}, "ground": {"max_depth": 0, "bank_strip": 0}})
    text = "; ".join(wrong.problems())
    for part in ("the frame rate of the video", "the width of the video", "the height of the video", "the cruise speed of the drone", "the flight time of a battery", "the largest wading depth", "the strip along the wetted edge that can be walked on"):
        assert f"{part} must be larger than zero" in text
    assert "the field of view of the video lies between 0 and 180 degrees" in text and "the overlap of the video frames lies between 0 and 1" in text


@pytest.mark.parametrize("ground, said", [
    ({"speed_against_current": [0.3, 1.0]}, "the walking speeds against the current are pairs"),
    ({"speed_against_current": [[0.3, "slow"]]}, "the walking speeds against the current are pairs"),
    ({"speed_against_current": [[0.3, 0.0]]}, "the walking speeds against the current must be larger than zero"),
    ({"velocity_limits": [[0.6]]}, "the velocity limits of wading are pairs"),
    ({"velocity_limits": []}, "the velocity limits of wading are pairs"),
    ({"heights_two": [0.2, "x"]}, "the heights of the readings at two depths are numbers between 0 and 1"),
    ({"heights_one": [1.2]}, "the heights of the readings at one depth are numbers between 0 and 1"),
])
def test_a_list_of_the_wrong_shape_is_a_problem_and_no_crash(ground, said):
    assert any(said in text for text in SurveySettings.from_dict({"ground": ground}).problems())


def test_a_clock_time_is_read_in_both_spellings():
    assert clock_minutes("07:30") == 450.0 and clock_minutes("07h30m") == 450.0 and clock_minutes("0:00") == 0.0
    assert clock_minutes("24:00") is None and clock_minutes("half past seven") is None


# --------------------------------------------------------------------------- #
# schedule
# --------------------------------------------------------------------------- #


def test_times_are_written_as_clock_and_duration():
    assert schedule.fmt_clock(0) == "00:00" and schedule.fmt_clock(485.6) == "08:06"
    assert schedule.fmt_duration(35) == "35 min" and schedule.fmt_duration(125) == "2 h 05 min"


def test_a_day_without_a_start_begins_at_midnight_and_lasts_eight_hours():
    window = schedule.day_window(TimeSettings(), [{"date": "2026-06-20", "sunrise": 300.0, "sunset": 400.0}])
    assert (window.start, window.end, window.limit) == (0.0, 480.0, "working hours")


def test_the_sunset_ends_a_day_that_has_a_start():
    sun = [{"date": "2026-06-20", "sunrise": 300.0, "sunset": 1200.0}, {"date": "2026-06-21", "sunrise": 300.0, "sunset": 1100.0}]
    late = TimeSettings(start="14:00")
    window = schedule.day_window(late, sun)
    assert (window.start, window.end, window.limit, window.date) == (840.0, 1200.0, "sunset", "2026-06-20")
    assert schedule.day_window(late, sun, day=1).end == 1100.0
    assert schedule.day_window(late, sun, day=5).end == 1100.0                    # past the forecast: the last day known
    assert schedule.day_window(TimeSettings(start="14:00", use_daylight=False), sun).limit == "working hours"
    assert schedule.day_window(TimeSettings(start="08:00"), sun).end == 960.0     # eight hours end before the sunset


def test_breaks_come_every_two_and_every_four_hours():
    breaks = schedule.Breaks(TimeSettings(), 0.0)
    assert breaks.due(119.0) == (0.0, "")
    assert breaks.due(120.0) == (10.0, "break")
    breaks.taken(130.0, "break")
    assert breaks.due(240.0) == (30.0, "long break")
    breaks.taken(270.0, "long break")
    assert breaks.due(389.0) == (0.0, "") and breaks.due(390.0) == (10.0, "break")
    assert schedule.Breaks(TimeSettings(short_break_minutes=0, long_break_minutes=0), 0.0).due(1000.0) == (0.0, "")


# --------------------------------------------------------------------------- #
# daylight, weather, network coverage
# --------------------------------------------------------------------------- #


def no_internet(*args, **kwargs):
    raise AssertionError("a test reached for the internet")


def test_sunrise_and_sunset_of_munich():
    rise, down = conditions.sun_times(48.14, 11.58, datetime.date(2026, 6, 21), 2.0)
    assert abs(rise - (5 * 60 + 13)) < 5 and abs(down - (21 * 60 + 17)) < 5
    rise, down = conditions.sun_times(48.14, 11.58, datetime.date(2026, 12, 21), 1.0)
    assert abs(rise - (8 * 60 + 1)) < 5 and abs(down - (16 * 60 + 22)) < 5
    assert conditions.sun_times(78.0, 15.0, datetime.date(2026, 6, 21), 2.0) == (None, None)


def test_which_hours_are_no_hours_for_a_survey():
    assert conditions.bad_hour({"code": 3, "precipitation": 0.0, "gusts": 5.0}) == ""
    assert conditions.bad_hour({"code": 95}) == "thunderstorm"
    assert conditions.bad_hour({"code": 3, "gusts": 16.0}) == "storm gusts"
    assert conditions.bad_hour({"code": 61, "precipitation": 2.5}) == "rain"
    assert conditions.bad_hour({"code": 3, "gusts": 11.0}) == "" and conditions.bad_hour({"code": 3, "gusts": 11.0}, drone=True) == "gusts"
    assert conditions.bad_hour({"code": 51, "precipitation": 0.3}) == "" and conditions.bad_hour({"code": 51, "precipitation": 0.3}, drone=True) == "rain"
    assert conditions.bad_hour({}) == ""


def test_the_suggested_window_is_the_longest_run_of_daylight_without_bad_weather():
    day = {"sunrise": 350.0, "sunset": 1210.0, "hours": []}
    assert conditions.suggest_window(day, 8.0) == {"start": "06:00", "end": "14:00", "reason": "from sunrise, within the working hours"}
    day["hours"] = [{"minute": 60.0 * h, "code": 61 if h < 10 else 3, "precipitation": 3.0 if h < 10 else 0.0, "gusts": 4.0} for h in range(24)]
    found = conditions.suggest_window(day, 8.0)
    assert (found["start"], found["end"]) == ("10:00", "18:00") and "without rain" in found["reason"]
    assert conditions.suggest_window(day, 12.0)["end"] == "20:00"                 # the sunset, not the working hours
    day["hours"] = [dict(hour, code=96) for hour in day["hours"]]
    found = conditions.suggest_window(day, 8.0)
    assert found["start"] == "" and "choose another day" in found["reason"]
    assert conditions.suggest_window({"sunrise": None, "sunset": None}, 8.0) == {}


def test_the_twelve_countries_have_a_coverage_source_and_a_correction_service():
    assert set(conditions.COUNTRIES) == {"de", "ch", "fr", "at", "it", "nl", "cz", "dk", "se", "ca", "cn", "us"}
    for code, entry in conditions.COUNTRIES.items():
        assert entry["name"] and entry["mobile"][0] and entry["rtk"], code
        assert code in conditions.RTK_URLS


@pytest.mark.parametrize("lon, lat, code", [(11.58, 48.14, "de"), (7.45, 46.95, "ch"), (2.35, 48.86, "fr"), (16.37, 48.21, "at"), (12.5, 41.9, "it"), (4.9, 52.37, "nl"), (14.42, 50.09, "cz"), (12.57, 55.68, "dk"), (18.07, 59.33, "se"), (-75.7, 45.42, "ca"), (116.4, 39.9, "cn"), (-104.99, 39.74, "us"), (0.0, 0.0, "")])
def test_the_country_of_a_position_without_the_internet(lon, lat, code):
    assert conditions.country_offline(lon, lat) == code


def test_without_the_internet_the_surveyors_are_told_to_check_the_coverage(monkeypatch):
    monkeypatch.setattr(conditions, "_get", no_internet)
    found = conditions.coverage(11.58, 48.14, online=False)
    assert found["country"] == "DE" and found["checked"] is False and found["mast"] is None
    assert found["statement"].startswith("No coverage map could be queried for this position. The surveyors should check the mobile coverage on the river before the survey: Mobilfunk-Monitoring of the Bundesnetzagentur")
    assert "SAPOS" in found["statement"] and "gigabitgrundbuch.bund.de" in found["statement"]
    nowhere = conditions.coverage(0.0, 0.0, online=False)
    assert nowhere["country"] == "" and "The surveyors should check the mobile coverage" in nowhere["statement"]
    border = conditions.coverage(7.59, 47.56, online=False)                       # Basel, where Germany and France begin
    assert border["country"] == "CH" and any("close to a border (Germany, France would also be possible)" in note for note in border["notes"])
    assert not any("close to a border" in note for note in found["notes"])        # Munich


def test_the_outlines_tell_bavaria_from_austria():
    # the Isar in Munich and the Inn at Muehldorf lie inside the bounding box of Austria
    assert conditions.country_offline(11.58, 48.14) == "de" and conditions.country_offline(12.52, 48.24) == "de"
    assert conditions.country_offline(13.04, 47.80) == "at" and conditions.countries_nearby(13.04, 47.80, "at") == ["de"]
    assert conditions.country_offline(4.35, 50.85) == "" and conditions.country_offline(-0.12, 51.5) == ""      # Brussels, London
    from axqua.survey.outlines import OUTLINES

    assert set(OUTLINES) == set(conditions.COUNTRIES)


def test_a_network_that_does_not_answer_is_a_note_and_no_error(monkeypatch):
    def down(*args, **kwargs):
        raise OSError("no route to host")

    monkeypatch.setattr(conditions, "_get", down)
    found = conditions.coverage(11.58, 48.14, online=True)
    assert found["country"] == "DE" and found["checked"] is False
    assert any("the country could not be looked up (no route to host)" in note for note in found["notes"])
    assert any("OpenStreetMap could not be asked" in note for note in found["notes"])
    assert "The surveyors should check the mobile coverage" in found["statement"]


def test_the_swiss_coverage_model_is_quoted_with_its_source(monkeypatch):
    def answer(url, data=None, timeout=None):
        if url.startswith(conditions.NOMINATIM):
            return json.dumps({"address": {"country_code": "CH", "country": "Switzerland"}}).encode()
        if url.startswith(conditions.SWISS_WMS):
            return (b"name = '1'" if "mobilnetz-4g" in url else b"name = '3'")
        return json.dumps({"elements": [{"lat": 46.96, "lon": 7.45, "tags": {"operator": "Swisscom"}}]}).encode()

    monkeypatch.setattr(conditions, "_get", answer)
    found = conditions.coverage(7.45, 46.95, online=True)
    assert found["country"] == "CH" and found["checked"] is True and (found["operators_4g"], found["operators_5g"]) == (1, 3)
    assert "outdoor coverage by 1 operator with 4G and by 3 with 5G" in found["statement"]
    assert "OpenStreetMap shows 1 mobile mast within 5 km, the nearest 1.1 km from the middle of the reach (Swisscom)" in found["statement"]
    assert "should check" not in found["statement"] and "swipos" in found["statement"]
    assert any("OFCOM" in source for source in found["sources"]) and any("OpenStreetMap" in source for source in found["sources"])


def test_numbers_and_their_nouns_agree():
    assert conditions._many(1, "operator") == "1 operator" and conditions._many(0, "operator") == "0 operators" and conditions._many(3, "mobile mast") == "3 mobile masts"


def test_a_day_without_the_internet_has_its_sun_and_no_weather(monkeypatch, flow):
    monkeypatch.setattr(conditions, "_get", no_internet)
    cfg = types.SimpleNamespace(crs_epsg=25832)
    settings = SurveySettings.from_dict({"time": {"date": "2026-06-20"}})
    found = conditions.look_up(cfg, flow, settings, online=False)
    assert abs(found["lon"] - 11.69) < 0.05 and abs(found["lat"] - 48.18) < 0.05
    assert found["weather"] is False and len(found["days"]) == 7 and found["days"][0]["date"] == "2026-06-20"
    assert found["days"][0]["sunrise_text"] and found["days"][0]["sunset_text"] and found["suggestion"]["start"]
    assert any("switched off" in note for note in found["notes"])
    assert any("computed by aXqua" in source for source in found["sources"])
    assert [day["date"] for day in conditions.sun_of(found)][:2] == ["2026-06-20", "2026-06-21"]
    none = conditions.look_up(cfg, flow, SurveySettings(), online=False)
    assert none["days"] == [] and any("no survey day is set" in note for note in none["notes"]) and conditions.sun_of(none) == []


def test_a_forecast_is_read_and_one_that_fails_is_a_note(monkeypatch, flow):
    cfg = types.SimpleNamespace(crs_epsg=25832)
    day = datetime.date.today() + datetime.timedelta(days=3)
    settings = SurveySettings.from_dict({"kinds": ["airborne"], "time": {"date": day.isoformat()}})

    def down(*args, **kwargs):
        raise OSError("timed out")

    monkeypatch.setattr(conditions, "_get", down)
    found = conditions.look_up(cfg, flow, settings, online=True)
    assert found["weather"] is False and len(found["days"]) == 7
    assert any("the weather forecast could not be fetched (timed out)" in note for note in found["notes"])

    stamp = day.isoformat()
    forecast = {
        "timezone": "Europe/Berlin", "utc_offset_seconds": 7200,
        "daily": {"time": [stamp], "sunrise": [f"{stamp}T05:12"], "sunset": [f"{stamp}T21:15"], "weather_code": [61], "temperature_2m_max": [21.0], "temperature_2m_min": [11.0], "precipitation_sum": [4.0], "precipitation_probability_max": [80], "wind_speed_10m_max": [6.0], "wind_gusts_10m_max": [12.0]},
        "hourly": {"time": [f"{stamp}T{h:02d}:00" for h in range(24)], "temperature_2m": [15.0] * 24, "precipitation": [0.5 if h < 9 else 0.0 for h in range(24)], "precipitation_probability": [50] * 24, "weather_code": [3] * 24, "wind_speed_10m": [3.0] * 24, "wind_gusts_10m": [5.0] * 24},
    }

    def answer(url, data=None, timeout=None):
        if url.startswith(conditions.OPEN_METEO):
            return json.dumps(forecast).encode()
        raise OSError("timed out")

    monkeypatch.setattr(conditions, "_get", answer)
    found = conditions.look_up(cfg, flow, settings, online=True)
    assert found["weather"] is True and found["timezone"] == "Europe/Berlin (UTC+2 h)"
    first = found["days"][0]
    assert (first["sunrise"], first["sunset"], first["weather"], first["sunrise_text"]) == (312.0, 1275.0, "slight rain", "05:12")
    assert len(first["hours"]) == 24
    # a drone does not fly in the light rain of the morning
    assert found["suggestion"]["start"] == "09:00" and "without rain" in found["suggestion"]["reason"]
    assert any("Open-Meteo" in source for source in found["sources"])


# --------------------------------------------------------------------------- #
# where the measurements are placed
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("name, rule, zone", [
    ("zone4", "zone", 4), ("ZONE12", "zone", 12), ("zone 4", "everywhere", None), ("VELOCITY DIFFUSIVITY", "shear", None), ("Cmu", "shear", None),
    ("ROUGHNESS COEFFICIENT OF BOUNDARIES", "banks", None), ("SECONDARY CURRENTS PRODUCTION COEFFICIENT", "bends", None),
    ("THRESHOLD VALUE OF DEPTH", "margins", None), ("LAW OF BOTTOM FRICTION", "everywhere", None),
])
def test_a_parameter_name_says_where_its_measurements_belong(name, rule, zone):
    assert placement.guess_rule(name)[:2] == (rule, zone)


def test_a_sediment_parameter_is_named_as_one_velocities_say_little_about():
    rule, zone, note = placement.guess_rule("GAIA: SHIELDS PARAMETERS")
    assert rule == "everywhere" and note == placement.SEDIMENT_NOTE


def test_no_measurement_near_the_inflow_and_the_outflow(flow):
    from axqua.bayescal import MIN_BOUNDARY_NODES

    allowed = placement.reachable_mask(flow, 0.05)
    assert allowed.any() and flow.hops[allowed].min() == MIN_BOUNDARY_NODES
    assert flow.depth[allowed].min() >= 0.05
    assert placement.reachable_mask(flow, 0.05, 0).sum() > allowed.sum()


def test_the_rules_choose_their_water(flow):
    allowed = placement.reachable_mask(flow, 0.05)
    zone, _ = placement.rule_mask(flow, ParameterNeed("zone2", "zone", 2), allowed)
    assert zone.any() and set(flow.zone[zone].tolist()) == {2}
    margins, _ = placement.rule_mask(flow, ParameterNeed("p", "margins"), allowed)
    assert margins.any() and flow.depth[margins].max() <= placement.MARGIN_DEPTH
    banks, _ = placement.rule_mask(flow, ParameterNeed("p", "banks"), allowed)
    assert banks.any() and np.abs(flow.y[banks] - (Y0 + survey_case.HEIGHT / 2)).min() > 15.0      # away from the middle
    shear, _ = placement.rule_mask(flow, ParameterNeed("p", "shear"), allowed)
    assert 0 < shear.sum() <= 0.3 * allowed.sum()
    assert np.abs(flow.y[shear] - (Y0 + survey_case.HEIGHT / 2)).mean() > np.abs(flow.y[allowed] - (Y0 + survey_case.HEIGHT / 2)).mean()
    everywhere, _ = placement.rule_mask(flow, ParameterNeed("p", "everywhere"), allowed)
    assert (everywhere == allowed).all()
    straight, _ = placement.rule_mask(flow, ParameterNeed("p", "bends"), allowed & (flow.x < X0 + 120))
    assert not straight.any()                                                     # a straight channel has no bend


def test_a_wall_of_the_model_is_a_bank():
    """A channel that is wet from wall to wall has banks too: its walls, not its inflow and its outflow."""
    walled = channel_flow()
    walled.depth = np.full_like(walled.depth, 0.5)
    edge = walled.wet_edge_distance()
    wall = (np.abs(walled.y - Y0) < 0.1) | (np.abs(walled.y - (Y0 + survey_case.HEIGHT)) < 0.1)
    inside = walled.hops > 0
    assert (walled.outline_nodes() == (wall | ~inside)).all()
    assert (edge[wall & inside] == 0).all() and int(edge.max()) == 15            # 30 m to the middle on a mesh of 2 m
    middle = np.abs(walled.y - (Y0 + survey_case.HEIGHT / 2)) < 0.1
    assert (edge[middle & (walled.hops == 0)] == 15).all()                       # the inflow is no bank
    allowed = placement.reachable_mask(walled, 0.05)
    banks, _ = placement.rule_mask(walled, ParameterNeed("p", "banks"), allowed)
    assert banks.any() and np.abs(walled.y[banks] - (Y0 + survey_case.HEIGHT / 2)).min() > 20.0


def test_a_zone_shallower_than_its_largest_roughness_is_remarked(flow):
    allowed = placement.reachable_mask(flow, 0.05)
    deep, remark = placement.rule_mask(flow, ParameterNeed("zone1", "zone", 1, 6, limits=[0.02, 0.3]), allowed)
    assert remark == "" and flow.depth[deep].min() >= 0.3
    _, remark = placement.rule_mask(flow, ParameterNeed("zone1", "zone", 1, 6, limits=[0.02, 2.0]), allowed)
    assert "shallower than its largest ks (2 m)" in remark


def test_spread_points_keep_their_spacing():
    rng = np.random.default_rng(1)
    xy = rng.uniform(0.0, 100.0, size=(400, 2))
    chosen = placement.spread(xy, 12, xy=xy, spacing=10.0)
    assert len(chosen) == len(set(chosen)) == 12
    picked = xy[chosen]
    gaps = np.hypot(picked[:, None, 0] - picked[None, :, 0], picked[:, None, 1] - picked[None, :, 1])[np.triu_indices(12, 1)]
    assert gaps.min() >= 10.0
    assert len(placement.spread(xy, 500, xy=xy, spacing=30.0)) < 30                 # the room runs out before the wish
    assert placement.spread(xy, 0) == [] and placement.spread(np.empty((0, 2)), 3) == []
    far = placement.spread(xy, 1, taken=np.array([[0.0, 0.0]]))
    assert np.hypot(*xy[far[0]]) > 100.0                                          # the farthest from what is taken


def test_every_parameter_gets_its_points_and_a_zone_without_water_is_named(flow):
    allowed = placement.reachable_mask(flow, 0.05)
    needs = zone_needs() + [ParameterNeed("zone7", "zone", 7, 4), ParameterNeed("unused", "everywhere", None, 5, use=False)]
    points = placement.place(flow, needs, allowed)
    assert points.served == {"zone1": 6, "zone2": 6, "zone7": 0}
    assert len(points) == 12 and len(set(points.node)) == 12
    assert [flow.zone[node] for node, purposes in zip(points.node, points.purposes) if purposes == ["zone1"]] == [1] * 6
    x, y = flow.x[points.node], flow.y[points.node]
    gaps = np.hypot(x[:, None] - x[None, :], y[:, None] - y[None, :])[np.triu_indices(12, 1)]
    assert gaps.min() >= 2.0 * flow.edge_length - 1e-9
    assert any("zone7" in text and "the zone is not calibrated" in text for text in points.warnings)


def test_a_point_serves_every_parameter_whose_rule_accepts_it(flow):
    allowed = placement.reachable_mask(flow, 0.05)
    points = placement.place(flow, [ParameterNeed("zone1", "zone", 1, 6), ParameterNeed("all", "everywhere", None, 6)], allowed)
    assert points.served == {"zone1": 6, "all": 6}
    assert len(points) < 12 and ["zone1", "all"] in points.purposes


def test_a_dry_model_takes_no_measurement(flow):
    points = placement.place(flow, zone_needs(), np.zeros(len(flow.x), dtype=bool))
    assert len(points) == 0 and "no node of the model can take a measurement" in points.warnings[0]


# --------------------------------------------------------------------------- #
# walking
# --------------------------------------------------------------------------- #


def test_the_walking_speed_against_the_current_falls_with_the_depth():
    speeds = walk.against_speed(GroundSettings(), np.array([0.2, 0.4, 0.6, 0.9])) * 3.6
    assert speeds.tolist() == pytest.approx([1.5, 1.0, 0.5, 0.1])


def test_walking_upstream_takes_longer_and_the_pool_is_walked_around(flow):
    ground = GroundSettings()
    middle = Y0 + survey_case.HEIGHT / 2
    sites = [ACCESS, (X0 + 60.0, middle), (X0 + 100.0, middle), (X0 + 120.0, Y0 + 10.0), (X0 + 190.0, Y0 + 10.0), (X0 + 155.0, middle)]
    grid = walk.build_grid(flow, ground, sites)
    assert grid.water.any() and not grid.passable[grid.water & (grid.depth > ground.max_depth)].any()
    router = walk.Router(grid, sites)
    assert router.seconds[1, 2] == pytest.approx(40.0 / (1.5 / 3.6), rel=0.15)    # 40 m with the current
    # against the current in 0.9 m of water the 40 m would take 24 min: the way back leaves the river and follows the bank
    assert 1.5 * router.seconds[1, 2] < router.seconds[2, 1] < 300.0
    back = router.line(2, 1)
    assert walk.length(back) > 80.0 and (min(p[1] for p in back) < Y0 + 5.0 or max(p[1] for p in back) > Y0 + survey_case.HEIGHT - 5.0)    # along one of the two banks
    assert router.reachable().tolist()[:5] == [True] * 5
    line = router.line(3, 4)                                                      # past the pool, in water a surveyor can stand in
    assert line[0] == sites[3] and line[-1] == sites[4] and walk.length(line) >= 70.0
    depth, u, v, inside = flow.sample(np.array([p[0] for p in line]), np.array([p[1] for p in line]))
    assert bool(ground.wadeable(depth[inside], np.hypot(u, v)[inside]).all())
    assert 0.0 <= router.wet_share(0, 1) <= 1.0 and router.wet_share(1, 2) == 1.0
    # the pool itself: the site is moved to the nearest water that can be waded, and the nodes of the pool are not offered
    reachable = walk.reachable_nodes(grid, flow, *ACCESS)
    pool = (flow.depth > ground.max_depth)
    assert reachable.any() and not (reachable & pool).any()


def test_land_is_walked_faster_than_water(flow):
    from shapely.geometry import box

    ground = GroundSettings()
    sites = [(X0 + 40.0, Y0 - 10.0), (X0 + 140.0, Y0 - 10.0)]                      # both on the bank, 13 m from the water
    grid = walk.build_grid(flow, ground, sites, walkable=box(X0 + 30.0, Y0 - 15.0, X0 + 150.0, Y0 + 4.0))    # a meadow from the points to the water
    router = walk.Router(grid, sites)
    assert router.seconds[0, 1] == pytest.approx(100.0 / (3.0 / 3.6), rel=0.1)
    assert router.wet_share(0, 1) == 0.0 and grid.links == [] and walk.link_warnings(grid) == []


def test_dry_ground_is_walked_on_along_the_wetted_edge_only(flow):
    """The user's rule of 2026-11-16: terrain beside a river is often next to impassable, so a walk on land keeps within 1 m of the wetted edge unless a walkable area says otherwise."""
    from scipy.ndimage import distance_transform_edt

    ground = GroundSettings()
    assert ground.bank_strip == 1.0
    sites = [(X0 + 40.0, Y0 - 10.0), (X0 + 140.0, Y0 - 10.0)]
    grid = walk.build_grid(flow, ground, sites)
    land = grid.passable & ~grid.water
    away = distance_transform_edt(~grid.water) * grid.cell
    cells = [grid.cell_of(*site) for site in sites]
    strip = land.copy()
    strip.flat[cells] = False                                                      # the two sites are joined by a line, they are no strip
    assert strip.any() and away[strip].max() <= 1.0 + grid.cell                    # the strip: 1 m, drawn on cells of about 1 m
    assert not grid.passable[~grid.water & (away > 1.0 + grid.cell)].sum() > len(sites)
    # the sites lie 13 m from the water: a straight line joins each to the strip, and the walk between them follows the edge of the water
    assert [round(d) for _x, _y, d in grid.links] == pytest.approx([12, 12], abs=2) and len(walk.link_warnings(grid)) == 2
    assert "lies 1" in walk.link_warnings(grid)[0] and "draw a walkable area" in walk.link_warnings(grid)[0]
    router = walk.Router(grid, sites)
    assert router.seconds[0, 1] == pytest.approx((12.0 + 100.0 + 12.0) / (3.0 / 3.6), rel=0.2) and router.seconds[0, 1] > 1.15 * 100.0 / (3.0 / 3.6)
    line = router.line(0, 1)
    assert line[0] == sites[0] and line[-1] == sites[1] and len(line) >= 4
    assert all(Y0 < y < Y0 + 4.0 for _x, y in line[1:-1])                          # along the wetted edge at y = 3 m, not along y = -10 m
    assert line[1][0] == pytest.approx(X0 + 40.0, abs=2.0) and line[-2][0] == pytest.approx(X0 + 140.0, abs=2.0)
    # a wider strip is a setting
    wide = walk.build_grid(flow, GroundSettings(bank_strip=6.0), sites)
    assert (wide.passable & ~wide.water).sum() > 3 * land.sum()
    assert (grid.strip_walked, wide.strip_walked) == (1.0, 6.0)


def test_a_coarse_raster_walks_a_wider_strip_and_says_so(flow):
    """Review of 2026-11-16: on a reach long enough for cells of 3 m the strip is one ring of them, and the factsheet named the 1 m asked for."""
    from axqua.survey import factsheet

    sites = [(X0 + 40.0, Y0 - 10.0)]
    grid = walk.build_grid(flow, GroundSettings(), sites, min_cell=3.0)
    assert grid.cell == 3.0 and grid.strip_walked == 3.0 and "strip of 3 m" in walk.link_warnings(grid)[0]
    away = __import__("scipy.ndimage", fromlist=["x"]).distance_transform_edt(~grid.water) * grid.cell
    land = grid.passable & ~grid.water
    land.flat[grid.cell_of(*sites[0])] = False
    assert land.any() and away[land].max() <= grid.strip_walked + 0.5 * grid.cell  # one ring of cells, the corners of the ring on the diagonal, no more
    context = {"settings": SurveySettings()}
    assert factsheet._land(context, {"bank_strip": 3.0, "cell": 3.0}) == "On land the walk keeps within 3 m of the wetted edge (the walking raster of this reach has cells of 3 m, wider than the 1 m asked for)."
    assert factsheet._land(context, {"bank_strip": 1.0, "cell": 1.0}) == factsheet._land(context) == "On land the walk keeps within 1 m of the wetted edge."


def test_the_steps_of_the_walking_graph_are_those_of_the_full_raster(flow):
    """Review of 2026-11-16: the steps are computed for the passable pairs only; the times must be those the full-raster computation gave."""
    ground = GroundSettings()
    grid = walk.build_grid(flow, ground, [ACCESS])
    ny, nx, cell = grid.ny, grid.nx, grid.cell
    water, u, v, passable = grid.water, grid.u, grid.v, grid.passable
    v_land, v_with, v_against = ground.speed_land * walk.KMH, ground.speed_with_current * walk.KMH, walk.against_speed(ground, grid.depth)
    expected = {}
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
        a = (slice(max(0, -dy), ny - max(0, dy)), slice(max(0, -dx), nx - max(0, dx)))
        b = (slice(max(0, dy), ny - max(0, -dy)), slice(max(0, dx), nx - max(0, -dx)))
        ok = passable[a] & passable[b]
        if abs(dx) + abs(dy) == 2:
            ok &= passable[a[0], b[1]] & passable[b[0], a[1]]
        both = water[a] & water[b]
        fu = np.where(both, 0.5 * (u[a] + u[b]), np.where(water[b], u[b], u[a]))
        fv = np.where(both, 0.5 * (v[a] + v[b]), np.where(water[b], v[b], v[a]))
        fs = np.hypot(fu, fv)
        cosine = np.where(fs > walk.STILL, (dx * fu + dy * fv) / (np.hypot(dx, dy) * np.where(fs > walk.STILL, fs, 1.0)), 1.0)
        slow = np.where(both, np.minimum(v_against[a], v_against[b]), np.where(water[b], v_against[b], v_against[a]))
        pace = np.where(water[a] | water[b], np.where(cosine >= 0, v_with, v_with + (slow - v_with) * (-cosine)), v_land)
        index = np.arange(nx * ny).reshape(ny, nx)
        for i, j, t in zip(index[a][ok], index[b][ok], (cell * np.hypot(dx, dy) / pace)[ok]):
            expected[(int(grid.node_of[i]), int(grid.node_of[j]))] = float(t)
    graph = grid.graph.tocoo()
    found = {(int(i), int(j)): float(t) for i, j, t in zip(graph.row, graph.col, graph.data)}
    assert found.keys() == expected.keys() and all(found[k] == pytest.approx(expected[k], rel=1e-12) for k in expected)


def test_a_point_close_to_the_strip_is_joined_without_a_warning(flow):
    grid = walk.build_grid(flow, GroundSettings(), [ACCESS])                       # at the wetted edge: on the strip
    assert grid.links == [] and grid.passable.flat[grid.cell_of(*ACCESS)] and walk.reachable_nodes(grid, flow, *ACCESS).any()
    near = (X0 + 60.0, Y0 - 2.5)                                                   # a few steps up the bank
    grid = walk.build_grid(flow, GroundSettings(), [near])
    assert len(grid.links) == 1 and 2.0 < grid.links[0][2] < 6.0 and walk.link_warnings(grid) == []
    assert grid.passable.flat[grid.cell_of(*near)] and walk.reachable_nodes(grid, flow, *near).any()
    assert grid.cell == 1.0 and grid.graph.shape[0] == len(grid.nodes) == int(grid.passable.sum())      # cells of 1 m, and only those that can be walked on are in the graph


def test_a_walkable_area_that_does_not_reach_the_water_leads_nowhere(flow):
    from shapely.geometry import box

    site = (X0 + 60.0, Y0 - 25.0)
    island = box(X0 + 50.0, Y0 - 29.0, X0 + 70.0, Y0 - 15.0)                       # a parking lot, 18 m from the water
    grid = walk.build_grid(flow, GroundSettings(), [site], walkable=island)
    assert grid.passable.flat[grid.cell_of(X0 + 52.0, Y0 - 20.0)]                  # the area can be walked on
    assert len(grid.links) == 1 and grid.links[0][2] == pytest.approx(27.0, abs=3.0)    # and the point is joined to the water all the same
    assert walk.reachable_nodes(grid, flow, *site).any()
    assert "lies 2" in walk.link_warnings(grid)[0]


def test_a_walkable_area_is_no_way_through_water_that_cannot_be_waded(flow):
    from shapely.geometry import box

    ground = GroundSettings()
    grid = walk.build_grid(flow, ground, [ACCESS], walkable=box(X0 + 130.0, Y0, X0 + 180.0, Y0 + 60.0))    # drawn across the pool
    assert not grid.passable[grid.water & (grid.depth > ground.max_depth)].any()
    far = walk.build_grid(flow, ground, [ACCESS], walkable=box(X0 - 5000.0, Y0 - 5000.0, X0 + 5000.0, Y0 + 5000.0))
    assert far.cell <= 2.0 * grid.cell                                             # an area as large as the valley does not coarsen the raster


def test_the_strip_does_not_lead_around_the_end_of_the_model(flow):
    """Beyond an inflow or an outflow the river goes on: the strip along the wetted edge ends there, or the plan would cross water of any depth on dry ground."""
    ground = GroundSettings(max_depth=0.2)                                         # only the margins can be waded: no way across
    left, right = (X0 + 100.0, Y0 + 2.5), (X0 + 100.0, Y0 + 57.5)
    grid = walk.build_grid(flow, ground, [left, right])
    router = walk.Router(grid, [left, right])
    assert not np.isfinite(router.seconds[0, 1]) and not np.isfinite(router.seconds[1, 0])
    assert not walk.reachable_nodes(grid, flow, *left)[flow.y > Y0 + 40.0].any() and walk.reachable_nodes(grid, flow, *left)[flow.y < Y0 + 10.0].any()
    beyond = ~grid.water & (grid.center(np.arange(grid.nx * grid.ny))[0].reshape(grid.ny, grid.nx) < X0)    # the cells upstream of the inflow
    middle = np.abs(grid.center(np.arange(grid.nx * grid.ny))[1].reshape(grid.ny, grid.nx) - (Y0 + 30.0)) < 20.0
    assert not grid.passable[beyond & middle].any()
    # the strip along the bank goes on to the end of the water, also beside a wall of the model
    full = FlowField(x=flow.x, y=flow.y, triangles=flow.triangles, depth=np.full_like(flow.depth, 2.0), u=flow.u, v=flow.v, bed=flow.bed, hops=flow.hops, zone=flow.zone)
    walls = walk.build_grid(full, ground, [left])
    beside = walls.passable & ~walls.water
    assert beside[walls.cell_of(X0 + 100.0, Y0 - 0.5) // walls.nx, walls.cell_of(X0 + 100.0, Y0 - 0.5) % walls.nx]
    cx = walls.center(np.arange(walls.nx * walls.ny))[0].reshape(walls.ny, walls.nx)
    assert not beside[(cx < X0) | (cx > X0 + survey_case.WIDTH)].any()
    # a model without its liquid boundaries cannot know where the river goes on
    blind = FlowField(x=flow.x, y=flow.y, triangles=flow.triangles, depth=flow.depth, u=flow.u, v=flow.v, bed=flow.bed, zone=flow.zone)
    assert np.isfinite(walk.Router(walk.build_grid(blind, ground, [left, right]), [left, right]).seconds[0, 1])


def nearest_neighbor(seconds, sites, start=0):
    left, order, here = list(sites), [], start
    while left:
        nxt = min(left, key=lambda s: seconds[here, s])
        order.append(nxt)
        left.remove(nxt)
        here = nxt
    return order


@pytest.mark.parametrize("seed", range(12))
def test_the_order_of_a_tour_is_a_permutation_and_never_worse_than_the_nearest_neighbor(seed):
    rng = np.random.default_rng(seed)
    n = int(rng.integers(2, 14))
    xy = rng.uniform(0.0, 100.0, size=(n + 1, 2))
    distance = np.hypot(xy[:, None, 0] - xy[None, :, 0], xy[:, None, 1] - xy[None, :, 1])
    seconds = distance * rng.uniform(1.0, 4.0, size=distance.shape)               # not symmetric, as walking in a current
    sites = list(range(1, n + 1))
    order = walk.order_sites(seconds, sites)
    assert sorted(order) == sites
    assert walk.tour_seconds(seconds, order) <= walk.tour_seconds(seconds, nearest_neighbor(seconds, sites)) + 1e-9


def test_a_tour_of_no_site_and_of_one():
    seconds = np.array([[0.0, 5.0], [7.0, 0.0]])
    assert walk.order_sites(seconds, []) == [] and walk.tour_seconds(seconds, []) == 0.0
    assert walk.order_sites(seconds, [1]) == [1] and walk.tour_seconds(seconds, [1]) == 12.0


def test_a_tour_is_cut_and_dealt_without_losing_a_site():
    rng = np.random.default_rng(3)
    seconds = rng.uniform(10.0, 60.0, size=(11, 11))
    service = np.full(11, 200.0)
    order = list(range(1, 11))
    for parts in (1, 2, 3, 10, 15):
        cut = walk.split_tour(seconds, order, service, parts)
        assert [site for part in cut for site in part] == order                   # the order of the tour is kept
        assert len(cut) == min(parts, 10)
        dealt = walk.deal_tour(seconds, order, service, parts)
        assert sorted(site for run in dealt for site in run) == order and len(dealt) == min(parts, 10)
    sizes = [len(part) for part in walk.split_tour(seconds, order, service, 2)]
    assert max(sizes) - min(sizes) <= 2


def test_a_stretch_of_the_tour_is_as_long_as_its_team_is_large():
    seconds = np.full((41, 41), 30.0)
    service = np.full(41, 200.0)
    order = list(range(1, 41))
    three, one = walk.split_tour(seconds, order, service, [3, 1])
    assert three + one == order and (len(three), len(one)) == (30, 10)
    assert [len(part) for part in walk.split_tour(seconds, order, service, [1, 1])] == [20, 20]
    assert [len(part) for part in walk.split_tour(seconds, order, service, [3, 3, 2])] == [15, 15, 10]
    assert walk.split_tour(seconds, order, service, [0, 0]) == walk.split_tour(seconds, order, service, 2)      # weights that say nothing
    assert walk.split_tour(seconds, [5], service, [3, 1]) == [[5]]


def test_a_grid_without_ground_to_walk_on_is_said(flow):
    grid = walk.build_grid(flow, GroundSettings(), [ACCESS])
    grid.passable[:] = False
    with pytest.raises(SurveyError, match="no ground of the reach can be walked on or waded") as caught:
        grid.nearest_passable(*ACCESS)
    assert "lower discharge" in caught.value.remedy


def test_the_length_of_a_line():
    assert walk.length([(0, 0), (3, 4), (3, 10)]) == 11.0 and walk.length([(1, 1)]) == 0.0


# --------------------------------------------------------------------------- #
# the ground-based survey
# --------------------------------------------------------------------------- #


def day_settings(**ground) -> SurveySettings:
    return SurveySettings.from_dict({"ground": ground, "time": {"date": "2026-06-20", "start": "08:00"}})


def test_a_wading_survey_starts_and_ends_at_the_access_point(flow):
    settings = day_settings()
    plan = plan_ground(flow, settings, zone_needs(), ACCESS)
    points, summary = plan["points"], plan["summary"]
    assert summary["verticals"] == len(points) == 12 and summary["surveyors"] == 1 and summary["days"] == 1
    assert [p["label"] for p in points] == [f"{i:02d}" for i in range(1, 13)] and [p["sequence"] for p in points] == list(range(1, 13))
    ground = settings.ground
    for p in points:
        assert bool(ground.wadeable(p["depth"], p["velocity"])) and p["depth"] >= ground.min_depth
        assert p["n_depths"] == ground.depths_at(p["depth"])
        assert p["minutes"] == pytest.approx(ground.vertical_seconds(p["n_depths"]) / 60.0, abs=0.06)
        assert p["serves"] == f"zone{p['zone']}"
    assert summary["one_depth"] + summary["two_depths"] + summary["three_depths"] == 12
    assert summary["readings"] == sum(p["n_depths"] for p in points)
    three = next(p for p in points if p["n_depths"] == 3)
    assert three["heights"] == "0.2 h, 0.6 h, 0.8 h" and three["heights_m"].split(", ")[1] == f"{0.6 * three['depth']:.2f}"
    walks = [p for p in plan["paths"] if p["who"] == "surveyor"]
    assert len(walks) == 13 and walks[0]["from"] == "access" and walks[0]["to"] == "01"
    assert walks[-1]["kind"] == "return" and walks[-1]["to"] == "access" and walks[-1]["coords"][-1] == ACCESS
    assert all(a["to"] == b["from"] for a, b in zip(walks, walks[1:]))             # one line, in the direction of the walk
    assert not [p for p in plan["paths"] if p["who"] == "DGPS"] and summary["dgps_rovers"] == 1
    timeline = plan["timeline"]
    assert timeline[0]["what"] == "Start at the access point" and timeline[0]["start"] == "08:00" and timeline[-1]["what"] == "Back at the access point"
    starts = [(row["day"], row["start"]) for row in timeline]
    assert starts == sorted(starts)
    assert summary["per_day"][0]["start"] == "08:00" and summary["per_day"][0]["end"] == timeline[-1]["end"]
    assert plan["warnings"] == []


def test_the_probe_is_adjusted_to_the_atmosphere_at_the_start_and_every_four_hours(flow):
    plan = plan_ground(flow, day_settings(), zone_needs(30), ACCESS)
    marks = [e for e in plan["events"] if e["kind"] == "pressure adjustment"]
    assert marks[0]["at"] == "access" and marks[0]["start"] == "08:00" and marks[0]["minutes"] == 5.0
    assert plan["summary"]["pressure_adjustments"] == len(marks) >= 2
    minutes = [clock_minutes(e["start"]) for e in marks]
    assert all(240.0 <= b - a <= 300.0 for a, b in zip(minutes, minutes[1:]))
    assert all(e["at"] != "access" for e in marks[1:])                            # in the river, at the vertical that follows
    kinds = {e["kind"] for e in plan["events"]}
    assert {"break", "long break"} <= kinds
    assert plan["summary"]["break_minutes"] == sum(e["minutes"] for e in plan["events"] if e["kind"] in ("break", "long break"))
    never = plan_ground(flow, day_settings(pressure_interval_h=0, pressure_minutes=0), zone_needs(), ACCESS)
    assert never["summary"]["pressure_adjustments"] == 0


def test_a_short_working_day_makes_a_survey_of_several_days(flow):
    settings = SurveySettings.from_dict({"time": {"date": "2026-06-20", "start": "08:00", "day_hours": 0.5}})
    plan = plan_ground(flow, settings, zone_needs(), ACCESS)
    summary = plan["summary"]
    assert summary["days"] > 1 and len(summary["per_day"]) == summary["days"] and summary["verticals"] == 12
    assert [day["date"] for day in summary["per_day"]][:2] == ["2026-06-20", ""]   # without the sun of the days, only the first has a date
    for day in summary["per_day"]:
        assert day["start"] == "08:00" and clock_minutes(day["end"]) <= clock_minutes(day["latest_end"]) == 510.0
    assert sum(day["verticals"] for day in summary["per_day"]) == 12
    returns = [p for p in plan["paths"] if p["kind"] == "return"]
    assert len(returns) == summary["days"] and {p["day"] for p in returns} == set(range(1, summary["days"] + 1))
    assert sorted({p["day"] for p in plan["points"]}) == list(range(1, summary["days"] + 1))


def test_the_sunset_ends_the_day_of_a_survey_that_has_a_start(flow):
    sun = [{"date": "2026-06-20", "sunrise": 300.0, "sunset": 520.0}, {"date": "2026-06-21", "sunrise": 300.0, "sunset": 520.0}, {"date": "2026-06-22", "sunrise": 300.0, "sunset": 520.0}]
    plan = plan_ground(flow, day_settings(), zone_needs(), ACCESS, sun=sun)
    first = plan["summary"]["per_day"][0]
    assert first["limit"] == "sunset" and first["latest_end"] == "08:40" and plan["summary"]["days"] > 1
    assert plan["summary"]["per_day"][1]["date"] == "2026-06-21"


def test_several_surveyors_share_the_verticals_and_the_rover_has_a_path_of_its_own(flow):
    one = plan_ground(flow, day_settings(), zone_needs(), ACCESS)
    plan = plan_ground(flow, day_settings(surveyors=2), zone_needs(), ACCESS)
    summary = plan["summary"]
    assert summary["surveyors"] == 2 and summary["dgps_rovers"] == 1 and summary["verticals"] == 12
    assert {p["surveyor"] for p in plan["points"]} == {1, 2}
    assert all(p["label"] == f"{p['surveyor']}.{p['order']:02d}" for p in plan["points"])
    rover = [p for p in plan["paths"] if p["who"] == "DGPS"]
    assert rover and rover[0]["from"] == "access" and rover[-1]["to"] == "access"
    assert {p["to"] for p in rover} - {"access"} == {p["label"] for p in plan["points"]}   # the rover records every vertical
    assert clock_minutes(summary["per_day"][0]["end"]) < clock_minutes(one["summary"]["per_day"][0]["end"])
    assert len([e for e in plan["events"] if e["kind"] == "pressure adjustment" and e["at"] == "access"]) == 2   # one probe each
    four = plan_ground(flow, day_settings(surveyors=4), zone_needs(), ACCESS)
    assert four["summary"]["dgps_rovers"] == 2                                    # at most three surveyors per rover
    assert {p["number"] for p in four["paths"] if p["who"] == "DGPS"} == {1, 2}
    # the team of three takes three quarters of the verticals, not half of them: the fourth surveyor would work alone for twice as long
    counts = [sum(1 for p in four["points"] if p["surveyor"] == who) for who in (1, 2, 3, 4)]
    assert sum(counts) == 12 and counts[3] <= 4 and sum(counts[:3]) >= 8 and max(counts) - min(counts) <= 2


def test_more_surveyors_than_verticals_is_said(flow):
    plan = plan_ground(flow, day_settings(surveyors=3), [ParameterNeed("zone1", "zone", 1, 2)], ACCESS)
    assert plan["summary"]["verticals"] == 2
    assert any("2 of the 3 surveyors have verticals to measure" in text for text in plan["warnings"])


def test_a_zone_that_cannot_be_waded_is_named_with_what_to_do(flow):
    pool = np.where((flow.x >= X0 + 140) & (flow.x <= X0 + 170) & (flow.depth > 1.2), 3, flow.zone)
    deep = FlowField(x=flow.x, y=flow.y, triangles=flow.triangles, depth=flow.depth, u=flow.u, v=flow.v, bed=flow.bed, hops=flow.hops, zone=pool)
    plan = plan_ground(deep, day_settings(), [ParameterNeed("zone1", "zone", 1, 3), ParameterNeed("zone3", "zone", 3, 3)], ACCESS)
    assert plan["summary"]["verticals"] == 3
    text = " | ".join(plan["warnings"])
    assert "zone3: no wading measurement can be placed for roughness zone 3" in text and "the zone is not calibrated" in text
    assert "roughness zone 3 is too deep or too fast to wade at this discharge (depth up to 1.6 m" in text and "airborne or a kayak survey" in text


#: Only the margins of the channel can be waded: nobody crosses it on foot.
NO_WAY_ACROSS = {"max_depth": 0.2}
OTHER_BANK = (ACCESS[0], Y0 + survey_case.HEIGHT - (ACCESS[1] - Y0))


def test_water_beyond_a_channel_that_cannot_be_crossed_is_not_left_out_in_silence(flow):
    settings = day_settings(**NO_WAY_ACROSS)
    plan = plan_ground(flow, settings, zone_needs(), ACCESS)
    assert all(p["y"] < Y0 + 30.0 for p in plan["points"])
    warning = next(w for w in plan["warnings"] if "cannot be crossed on foot" in w)
    x, y = (float(number) for number in re.search(r"near (\d+), (\d+)", warning).groups())
    assert y > Y0 + 50.0 and X0 <= x <= X0 + survey_case.WIDTH              # the place it names is on the other bank
    again = plan_ground(flow, settings, zone_needs(), ACCESS, more_access=[(x, y)])
    assert not any("cannot be crossed" in w for w in again["warnings"])     # following the advice solves it
    assert not any("cannot be crossed" in w for w in plan_ground(flow, day_settings(), zone_needs(), ACCESS)["warnings"])


def test_a_second_access_point_brings_the_other_bank_into_the_same_day(flow):
    settings = day_settings(bank_change_minutes=25.0, **NO_WAY_ACROSS)
    plan = plan_ground(flow, settings, zone_needs(), ACCESS, more_access=[OTHER_BANK])
    sides = [p["y"] > Y0 + 30.0 for p in plan["points"]]
    assert any(sides) and not all(sides)
    assert sum(a != b for a, b in zip(sides, sides[1:])) == 1               # one bank after the other, not to and fro
    s = plan["summary"]
    assert s["bank_changes"] == 2 and s["road_minutes"] == pytest.approx(50.0) and s["days"] == 1     # there, and back to the first access point
    first, last = plan["points"][0], plan["points"][-1]
    assert last["end_min"] - first["start_min"] > s["measuring_minutes"] + 25.0
    assert [row["what"] for row in plan["timeline"] if "road" in row["what"]] == ["Change to another access point by road", "Change of the bank by road, back to the access point"]
    road = [p for p in plan["paths"] if p["kind"] == "road"]
    assert len(road) == 2 and all(p["who"] == "road" and p["minutes"] == 25.0 and p["length"] is None for p in road)
    walked = [p for p in plan["paths"] if p["who"] == "surveyor"]
    assert s["walk_length"] == pytest.approx(sum(walk.length(p["coords"]) for p in walked), abs=1.0)
    assert not any(min(y for _x, y in p["coords"]) < Y0 + 20.0 and max(y for _x, y in p["coords"]) > Y0 + 40.0 for p in walked)     # no walk is drawn through the deep water
    assert sum(p["minutes"] for p in walked) == pytest.approx(s["walking_minutes"], abs=0.05 * len(walked))


def test_a_bridge_drawn_from_one_access_point_to_the_other_is_the_way_that_counts(flow):
    bridge = walk.Crossing(ACCESS, OTHER_BANK, 70.0, "footbridge")
    plan = plan_ground(flow, day_settings(**NO_WAY_ACROSS), zone_needs(), ACCESS, more_access=[OTHER_BANK], crossings=[bridge])
    assert {p["y"] > Y0 + 30.0 for p in plan["points"]} == {True, False} and plan["summary"]["bank_changes"] == 0
    grid = walk.build_grid(flow, GroundSettings(**NO_WAY_ACROSS), [ACCESS], crossings=[bridge, *walk.transfers([ACCESS, OTHER_BANK], GroundSettings())])
    assert walk.Router(grid, [ACCESS, OTHER_BANK]).seconds[0, 1] == pytest.approx(70.0)


def test_a_bridge_is_walked_over_water_that_cannot_be_waded(flow):
    bridge = walk.Crossing((X0 + 100.0, Y0 - 0.5), (X0 + 100.0, Y0 + 60.5), 61.0 / (3.0 * walk.KMH), "footbridge")
    plan = plan_ground(flow, day_settings(**NO_WAY_ACROSS), zone_needs(), ACCESS, crossings=[bridge])
    sides = {p["y"] > Y0 + 30.0 for p in plan["points"]}
    assert sides == {True, False} and plan["summary"]["bank_changes"] == 0
    assert not any("cannot be crossed" in w for w in plan["warnings"])
    over = [p for p in plan["paths"] if min(y for _x, y in p["coords"]) < Y0 + 10.0 and max(y for _x, y in p["coords"]) > Y0 + 50.0]
    assert len(over) == 2 and all(any(abs(x - X0 - 100.0) < 2.0 for x, _y in p["coords"]) for p in over)
    assert all(p["length"] == pytest.approx(walk.length(p["coords"]), abs=0.1) for p in over)          # a bridge is walked


def test_a_bridge_whose_end_is_drawn_above_deep_water_still_leads_to_the_bank(flow):
    bridge = walk.Crossing((X0 + 100.0, Y0 + 8.0), (X0 + 100.0, Y0 + 52.0), 60.0)
    assert not GroundSettings(**NO_WAY_ACROSS).wadeable(*[float(value[0]) for value in flow.sample([X0 + 100.0], [Y0 + 8.0])[:2]])
    grid = walk.build_grid(flow, GroundSettings(**NO_WAY_ACROSS), [ACCESS], crossings=[bridge])
    assert walk.unreached(grid, flow, *ACCESS)["share"] == 0.0


def test_a_second_access_point_is_only_used_where_it_is_faster(flow):
    """On a river that can be waded, the second point on the same bank changes nothing: walking there is faster than the road."""
    alone = plan_ground(flow, day_settings(), zone_needs(), ACCESS)
    both = plan_ground(flow, day_settings(), zone_needs(), ACCESS, more_access=[(ACCESS[0] + 80.0, ACCESS[1])])
    assert both["summary"]["bank_changes"] == 0 and both["summary"]["walk_length"] == alone["summary"]["walk_length"]


def test_temperature_points_on_the_other_bank_are_reached_over_a_second_access_point(flow):
    settings = SurveySettings.from_dict({"ground": NO_WAY_ACROSS, "temperature": {"method": "probe", "points": 12}})
    waded = [{p["y"] > Y0 + 30.0 for p in plan_temperature(flow, settings, ACCESS, more_access=more)["points"] if p["reach"] == "wading"} for more in ([], [OTHER_BANK])]
    assert waded == [{False}, {True, False}]


def test_a_wading_survey_needs_an_access_point_at_the_river(flow):
    with pytest.raises(SurveyError, match="needs an access point") as caught:
        plan_ground(flow, day_settings(), zone_needs(), None)
    assert "access_points" in caught.value.remedy and caught.value.code == "survey.not_possible"
    with pytest.raises(SurveyError, match="m from the water of the model"):
        plan_ground(flow, day_settings(), zone_needs(), (X0 + 9000.0, Y0))


# --------------------------------------------------------------------------- #
# the airborne survey
# --------------------------------------------------------------------------- #


def test_the_footprint_of_the_camera():
    width, height, gsd = footprint_size(40.0, 70.0, 3840, 2160)
    assert width == pytest.approx(56.0, abs=0.05) and height == pytest.approx(31.5, abs=0.05) and gsd == pytest.approx(0.0146, abs=0.0001)
    assert footprint_size(80.0, 70.0, 3840, 2160)[0] == pytest.approx(2.0 * width)


def test_the_drone_hovers_over_the_water_of_every_parameter(flow):
    plan = plan_airborne(flow, day_settings(), zone_needs(), ACCESS, takeoff_level=401.0)
    stations, summary = plan["stations"], plan["summary"]
    assert summary["stations"] == len(stations) >= 2 and summary["altitude"] == 40.0 and summary["batteries"] >= 1
    assert [s["station"] for s in stations] == list(range(1, len(stations) + 1))
    for s in stations:
        assert s["altitude"] == 40.0 and s["hover_s"] == 180.0 and len(s["polygon"]) >= 4
        assert s["water_level"] == pytest.approx(400.0, abs=0.01) and s["above_takeoff"] == pytest.approx(39.0, abs=0.01)
        assert s["heading"] % 180 == 90                                           # the long side of the frame across or along a flow toward the east
        assert s["px_per_frame"] == pytest.approx(s["velocity"] / 30.0 / (s["gsd_cm"] / 100.0), rel=0.05)
    assert set(summary["stations_of"]) == {"zone1", "zone2"} and min(summary["stations_of"].values()) >= 1
    assert plan["route"][0]["coords"][0] == ACCESS and plan["route"][-1]["coords"][-1] == ACCESS
    assert summary["flight_minutes"] >= len(stations) * 3.0 and summary["video_gb"] > 0
    assert plan["timeline"][0]["start"] == "08:00"
    assert 0.0 < summary["filmed_share"] <= 1.0


def test_an_altitude_above_the_limit_and_tracers_too_small_are_warned_of(flow):
    high = SurveySettings.from_dict({"airborne": {"altitude": 150.0}})
    plan = plan_airborne(flow, high, zone_needs(), ACCESS)
    assert plan["summary"]["altitude"] == 120.0
    text = " | ".join(plan["warnings"])
    assert "the altitude of 150 m is above the limit of 120 m" in text
    assert "too small to detect reliably" in text                                # 3.5 cm tracers on 4.4 cm pixels
    assert not any("too small" in w for w in plan_airborne(flow, SurveySettings(), zone_needs(), ACCESS)["warnings"])


def test_a_flight_without_an_access_point_is_planned_and_says_so(flow):
    plan = plan_airborne(flow, SurveySettings(), zone_needs(), None)
    assert plan["stations"] and any("no access point is set" in text for text in plan["warnings"])


def test_more_flight_time_than_a_battery_holds_needs_a_second_battery(flow):
    settings = SurveySettings.from_dict({"airborne": {"battery_minutes": 8.0, "stations_per_parameter": 4}})
    plan = plan_airborne(flow, settings, zone_needs(), ACCESS)
    assert plan["summary"]["batteries"] >= 2 and {s["battery"] for s in plan["stations"]} == set(range(1, plan["summary"]["batteries"] + 1))


def test_a_station_that_one_battery_cannot_reach_is_warned_of(flow):
    settings = SurveySettings.from_dict({"airborne": {"battery_minutes": 2.0}})          # the hover alone takes three minutes
    plan = plan_airborne(flow, settings, zone_needs(), ACCESS)
    assert len([text for text in plan["warnings"] if "more than one battery holds (2 min)" in text]) == len(plan["stations"])
    assert not any("more than one battery holds" in text for text in plan_airborne(flow, SurveySettings(), zone_needs(), ACCESS)["warnings"])


def test_the_drone_does_not_fly_after_the_end_of_the_day(flow):
    """Ten minutes of daylight hold two stations of about four minutes; the battery would last for all of them."""
    sun = [{"date": f"2026-06-{20 + day}", "sunrise": 300.0, "sunset": 490.0} for day in range(8)]
    settings = SurveySettings.from_dict({"airborne": {"stations_per_parameter": 3, "battery_minutes": 60.0}, "time": {"date": "2026-06-20", "start": "08:00"}})
    plan = plan_airborne(flow, settings, zone_needs(), ACCESS, sun=sun)
    stations = plan["stations"]
    assert len(stations) >= 4 and max(s["day"] for s in stations) >= 2
    assert all(s["end_min"] <= 490.0 + 1e-6 for s in stations)
    for day in {s["day"] for s in stations}:
        assert min(s["start_min"] for s in stations if s["day"] == day) >= 480.0
    days = max(s["day"] for s in stations)
    assert plan["summary"]["days"] == days and len([row for row in plan["timeline"] if row["what"] == "End of the day"]) == days - 1
    assert all(clock_minutes(row["end"]) <= 490.0 for row in plan["timeline"] if row["kind"] == "hover")
    whole = plan_airborne(flow, SurveySettings.from_dict({"airborne": {"stations_per_parameter": 3, "battery_minutes": 60.0}, "time": {"date": "2026-06-20", "start": "08:00"}}), zone_needs(), ACCESS)
    assert {s["day"] for s in whole["stations"]} == {1} and whole["summary"]["batteries"] == 1


# --------------------------------------------------------------------------- #
# the kayak survey
# --------------------------------------------------------------------------- #


def test_two_kayakers_float_once_from_the_access_to_the_leave_point(flow):
    plan = plan_kayak(flow, day_settings(), zone_needs(), ACCESS, LEAVE)
    tracks, summary = plan["tracks"], plan["summary"]
    assert (summary["kayakers"], summary["rounds"], summary["floats"]) == (2, 1, 2) and len(tracks) == 2
    for track in tracks:
        xs = [c[0] for c in track["coords"]]
        assert xs == sorted(xs) and xs[0] < X0 + 70 and xs[-1] > X0 + 140          # downstream, from the put-in toward the take-out
        assert abs(track["fixes"] - track["drift_minutes"] * 60.0 / 5.0) < 2.0        # one position every 5 s; the minutes are rounded
        assert track["spacing_max"] == pytest.approx(track["velocity_max"] * 5.0, abs=0.06)
        assert track["serves"] == "zone1, zone2"
    assert tracks[0]["start"] == "08:00" and tracks[1]["start"] == "08:02"         # staggered
    assert summary["log_interval"] == 5.0 and plan["avoid"] == [] and plan["warnings"] == []
    assert plan["timeline"][0]["kind"] == "start" and plan["timeline"][-1]["kind"] == "end"


def test_one_kayaker_floats_the_reach_twice(flow):
    plan = plan_kayak(flow, SurveySettings.from_dict({"kayak": {"kayakers": 1}}), zone_needs(), ACCESS, LEAVE)
    summary = plan["summary"]
    assert summary["rounds"] == 2 and summary["floats"] == 2 and [t["round"] for t in plan["tracks"]] == [1, 2]
    assert any(row["kind"] == "shuttle" for row in plan["timeline"])
    shuttle = next(row for row in plan["timeline"] if row["kind"] == "shuttle")
    assert clock_minutes(shuttle["end"]) - clock_minutes(shuttle["start"]) == 30.0
    assert clock_minutes(plan["tracks"][1]["start"]) >= clock_minutes(shuttle["end"])


def test_water_faster_than_the_limit_is_marked_to_avoid(flow):
    assert fast_patches(flow, 3.0) == []
    patches = fast_patches(flow, 1.5)
    assert patches and all(p["velocity_max"] > 1.5 for p in patches)
    box = patches[0]["geometry"].bounds
    assert box[0] >= X0 + 130 and box[2] <= X0 + 180                              # the pool
    plan = plan_kayak(flow, SurveySettings.from_dict({"kayak": {"max_velocity": 1.5}}), zone_needs(), ACCESS, LEAVE)
    assert plan["avoid"] and plan["summary"]["avoid_patches"] == len(plan["avoid"]) and plan["summary"]["avoid_area"] > 0


def test_a_kayak_survey_needs_both_points(flow):
    with pytest.raises(SurveyError, match="needs a leave point") as caught:
        plan_kayak(flow, SurveySettings(), zone_needs(), ACCESS, None)
    assert "role 'leave'" in caught.value.remedy
    with pytest.raises(SurveyError, match="needs an access point"):
        plan_kayak(flow, SurveySettings(), zone_needs(), None, LEAVE)


def test_a_long_float_has_its_breaks(flow):
    settings = SurveySettings.from_dict({"kayak": {"break_every_h": 0.01, "break_minutes": 10}})
    plan = plan_kayak(flow, settings, zone_needs(), ACCESS, LEAVE)
    marks = [e for e in plan["events"] if e["kind"] == "break"]
    assert marks and all(e["minutes"] == 10.0 and e["survey"] == "kayak" for e in marks)
    assert plan["tracks"][0]["minutes"] >= plan["tracks"][0]["drift_minutes"] + 10.0


# --------------------------------------------------------------------------- #
# the temperature survey
# --------------------------------------------------------------------------- #


def test_water_is_slow_or_fast_and_shallow_or_deep():
    cls = classify(np.array([0.1, 0.5, 0.1, 0.5]), np.array([0.1, 0.1, 0.5, 0.5]), 0.2, 0.3)
    assert [CLASSES[c] for c in cls] == ["slow, shallow", "slow, deep", "fast, shallow", "fast, deep"]
    assert CLASSES[int(classify(0.3, 0.2, 0.2, 0.3))] == "fast, deep"              # the limits belong to the upper class


def test_points_are_dealt_by_area_with_one_for_every_class():
    dealt = _deal(np.array([10.0, 80.0, 10.0]), 8)
    assert sum(dealt) == 8 and min(dealt) >= 1 and dealt[1] == max(dealt)
    assert _deal(np.array([10.0, 80.0, 30.0]), 2) == [0, 1, 1]
    assert sum(_deal(np.array([1.0, 1.0, 1.0, 1.0]), 4)) == 4


def test_loggers_stand_in_every_class_of_water(flow):
    settings = SurveySettings.from_dict({"temperature": {"slow_velocity": 0.6, "shallow_depth": 0.4}, "time": {"start": "08:00"}})
    plan = plan_temperature(flow, settings, ACCESS)
    points, summary = plan["points"], plan["summary"]
    assert summary["points"] == 8 and summary["boundary_points"] == 2 and len(points) == 10 and summary["method"] == "loggers"
    assert [p["label"] for p in points] == [f"T{i:02d}" for i in range(1, 11)]
    assert sum(summary["by_class"].values()) == 8
    present = {name for name, share in summary["area_share"].items() if share > 0}
    assert present >= {"slow, shallow", "fast, deep"} and all(summary["by_class"][name] >= 1 for name in present)
    for p in points:
        assert p["water"] == CLASSES[int(classify(p["depth"], p["velocity"], 0.6, 0.4))] and p["method"] == "logger"
    waded = [p for p in points if p["reach"] == "wading"]
    assert waded and all(p["start"] and clock_minutes(p["end"]) - clock_minutes(p["start"]) == 10.0 for p in waded)
    assert plan["paths"][0]["from"] == "access" and plan["paths"][-1]["to"] == "access" and plan["paths"][0]["who"] == "temperature"
    assert {patch["water"] for patch in plan["patches"]} <= set(CLASSES) and sum(patch["area"] for patch in plan["patches"]) > 5000.0


def test_the_patches_are_classified_with_the_limits_of_the_settings(flow):
    patches = class_patches(flow, 0.6, 0.4)
    area = {name: sum(p["area"] for p in patches if p["water"] == name) for name in CLASSES}
    assert area["fast, deep"] > area["slow, shallow"] > 0
    assert sum(area.values()) == pytest.approx(200.0 * 54.0, rel=0.1)             # the wetted channel
    assert not [p for p in class_patches(flow, 0.0, 0.0) if p["water"] != "fast, deep"]


def test_a_mobile_probe_reads_more_points_in_less_time(flow):
    settings = SurveySettings.from_dict({"temperature": {"method": "probe", "points": 12}, "time": {"start": "08:00"}})
    plan = plan_temperature(flow, settings, ACCESS)
    assert plan["summary"]["points"] == 12 and {p["method"] for p in plan["points"] if p["role"] == REACH} == {"probe"}
    assert plan["summary"]["working_minutes"] == pytest.approx(12.0 + 2 * 10.0, abs=0.5)      # and the two loggers at the inflow and the outflow


def test_a_logger_stands_at_the_inflow_and_at_the_outflow(flow):
    """The temperature of the inflow drives the model over the whole period, so a round with a mobile probe does not replace these loggers."""
    for method in ("loggers", "probe"):
        points = plan_temperature(flow, SurveySettings.from_dict({"temperature": {"method": method}}), ACCESS)["points"]
        ends = {p["role"]: p for p in points if p["role"] != REACH}
        assert set(ends) == {INFLOW, OUTFLOW} and {p["method"] for p in ends.values()} == {"logger"}
        assert ends[INFLOW]["x"] < X0 + 30.0 and ends[OUTFLOW]["x"] > X0 + 170.0               # within 15 nodes of 2 m
        assert all(p["depth"] > 0.6 for p in ends.values())                                     # well-mixed water, not the margin
    plan = plan_temperature(flow, SurveySettings.from_dict({"temperature": {"boundary_loggers": False}}), ACCESS)
    assert {p["role"] for p in plan["points"]} == {REACH} and plan["summary"]["boundary_points"] == 0


def test_the_discharge_through_the_open_boundaries_is_that_of_the_result(flow):
    sections = flow.open_sections()
    y = flow.y[sections[0]["nodes"]]
    order = np.argsort(y)
    through = (flow.depth * flow.u)[sections[0]["nodes"]][order]
    by_hand = float((0.5 * (through[1:] + through[:-1]) * np.diff(y[order])).sum())
    assert len(sections) == 2 and sorted(np.sign(s["discharge"]) for s in sections) == [-1.0, 1.0]
    assert max(s["discharge"] for s in sections) == pytest.approx(by_hand, rel=1e-6) and by_hand > 20.0
    assert flow.water_volume()[0] == pytest.approx(200.0 * 54.0, rel=0.05)


def test_a_reach_too_short_to_warm_is_named(flow):
    """The channel of the tests exchanges its water within minutes: no logger can see the sun in it."""
    where = {"lat": 48.0, "lon": 11.0, "date": "2026-06-21"}
    found = expected_warming(flow, where)
    area, volume = flow.water_volume()
    seconds = volume / found["discharge"]
    assert found["warming"] == pytest.approx(found["heat_flux"] * seconds / (4.18e6 * volume / area), rel=1e-6) and found["warming"] < 0.1
    assert 600.0 < found["heat_flux"] < 950.0 and noon_heat_flux(48.0, 11.0, "2026-12-21") < 0.5 * found["heat_flux"]
    plan = plan_temperature(flow, SurveySettings(), ACCESS, where=where)
    assert any("read the temperature of the inflow" in text for text in plan["warnings"])
    by_class = plan_temperature(flow, SurveySettings.from_dict({"temperature": {"slow_velocity": 0.9, "shallow_depth": 0.4, "loggers": 9}}), ACCESS, where=where)["summary"]["by_class"]
    assert by_class["fast, deep"] == 1 and by_class["slow, shallow"] + by_class["slow, deep"] == 9 - by_class["fast, deep"] - by_class["fast, shallow"] >= 7      # the fast, deep water is the largest
    slow = replace(flow, u=flow.u / 100.0, v=flow.v / 100.0, _cache={})
    assert expected_warming(slow, where)["warming"] > 0.4
    assert not any("read the temperature of the inflow" in text for text in plan_temperature(slow, SurveySettings(), ACCESS, where=where)["warnings"])


def test_a_slow_deep_pool_gets_a_sensor_at_the_bed_and_one_at_the_surface(flow):
    settings = SurveySettings.from_dict({"temperature": {"slow_velocity": 9.0, "two_sensors_depth": 0.8}})
    plan = plan_temperature(flow, settings, ACCESS)
    assert {p["sensors"] for p in plan["points"]} == {1, 2} and all((p["sensors"] == 2) == (p["depth"] >= 0.8) for p in plan["points"])
    assert plan["summary"]["loggers"] == sum(p["sensors"] for p in plan["points"])


def test_water_too_deep_to_wade_gets_its_logger_from_a_boat(flow):
    settings = SurveySettings.from_dict({"temperature": {"slow_velocity": 0.2, "shallow_depth": 1.3}})
    plan = plan_temperature(flow, settings, ACCESS)                               # "deep" is the pool alone
    deep = [p for p in plan["points"] if p["water"] == "fast, deep"]
    assert deep and all(p["reach"] == "boat, or a line from the bank" and p["start"] == "" for p in deep)
    assert plan["summary"]["not_on_foot"] == len(deep)
    assert not [path for path in plan["paths"] if path["to"] in {p["label"] for p in deep}]      # nobody walks to it
    assert [p["label"] for p in plan["points"]][-len(deep):] == [p["label"] for p in deep]        # the last of the list
    assert any("'fast, deep' water cannot be waded from the access point" in text for text in plan["warnings"])


def test_temperature_points_without_an_access_point_have_no_walk(flow):
    plan = plan_temperature(flow, SurveySettings(), None)
    assert plan["points"] and plan["paths"] == [] and plan["timeline"] == []
    assert any("no access point is set" in text for text in plan["warnings"])


def test_the_kinds_of_survey_are_those_the_user_named():
    assert KINDS == ("ground", "airborne", "kayak", "boat", "temperature", "sediment", "soil")     # the sediment since 2026-12-19, step 5d of the river workflow; the boat since 2026-12-21, step 5 of the workflow of lakes, reservoirs and estuaries; the soil since 2026-12-22, step 5 of the agro-hydrology workflow


# --------------------------------------------------------------------------- #
# a boat with an ADCP, on a lake
# --------------------------------------------------------------------------- #


def lake_needs(points: int = 6) -> list[ParameterNeed]:
    return [ParameterNeed("zone1", rule="zone", zone=1, points=points), ParameterNeed("zone2", rule="zone", zone=2, points=points)]


def boat_settings(**boat) -> SurveySettings:
    return SurveySettings.from_dict({"kinds": ["boat"], "boat": boat, "time": {"start": "08:00"}})


def test_the_adcp_does_not_see_the_top_of_the_water_and_a_share_of_the_depth_above_the_bed():
    b = SurveySettings().boat
    top, bottom = unmeasured([10.0], b)
    assert top[0] == pytest.approx(0.3) and bottom[0] == pytest.approx(10.0 * (1.0 - np.cos(np.radians(20.0))))     # about 6 % with beams of 20 degrees
    assert target_depth(b) == pytest.approx(0.75)        # 0.6 h above the bed lies 0.4 h from the surface, which must be below 0.3 m


def test_a_station_lasts_until_the_mean_of_the_pings_reaches_its_error():
    b = SurveySettings().boat
    minutes = station_minutes([0.05, 1.0, 0.0], b)
    assert minutes[0] == pytest.approx((0.1 / (0.1 * 0.05)) ** 2 / 60.0)      # 400 pings at one per second
    assert minutes[1] == b.station_minutes and np.isinf(minutes[2])
    assert station_minutes([slowest_resolved(b)], b)[0] == pytest.approx(b.max_station_minutes)
    assert slowest_resolved(b) == pytest.approx(0.0289, abs=1e-4)


def test_a_lake_gets_its_stations_where_the_water_moves_and_a_transect_at_every_end():
    flow = survey_case.lake_flow()
    s = boat_settings()
    plan = plan_boat(flow, s, lake_needs(), survey_case.SLIPWAY, still_water=True)
    stations = plan["stations"]
    assert len(stations) == 12 and {row["purpose"] for row in stations} == {"calibration"}
    for row in stations:
        assert row["velocity"] >= round(slowest_resolved(s.boat), 3) and row["depth"] >= target_depth(s.boat)
        assert row["minutes"] <= s.boat.max_station_minutes + 0.05 and row["start"]
    assert sorted(row["role"] for row in plan["transects"]) == ["inflow", "outflow"]
    for row in plan["transects"]:
        assert row["transects"] % 2 == 0 and row["transects"] >= 2 and row["exposure"] >= 720
    assert plan["timeline"][1]["kind"] == "launch" and plan["timeline"][-1]["what"].startswith("Boat out of the water")
    assert plan["route"][0]["coords"][0] == pytest.approx(survey_case.SLIPWAY) and plan["route"][-1]["to"] == "access"
    assert any("calm day" in text for text in plan["warnings"])


def test_a_parameter_whose_water_is_too_slow_for_the_adcp_gets_no_station_and_is_named():
    flow = survey_case.lake_flow(jet=False)               # the throughflow alone: millimeters per second
    plan = plan_boat(flow, boat_settings(), lake_needs(), survey_case.SLIPWAY, still_water=True)
    assert plan["stations"] == [] and len(plan["transects"]) == 2       # the discharge is still measured at the ends
    for name in ("zone1", "zone2"):
        assert any(text.startswith(f"{name}: its water is slower than") and "calibrate there with water levels" in text for text in plan["warnings"])
    assert not any("none of its water can be reached" in text for text in plan["warnings"])
    assert any("% of the water the boat can measure is slower than" in text and "throughflow" in text for text in plan["warnings"])


def test_the_boat_goes_around_an_island():
    flow = survey_case.lake_flow(island=True)
    water = BoatWater(flow, SurveySettings().boat)
    west, east = (survey_case.X0 + 230.0, survey_case.Y0 + 150.0), (survey_case.X0 + 370.0, survey_case.Y0 + 150.0)
    router = BoatRouter(water, [west, east])
    straight = 140.0 / water.speed
    assert router.seconds[0, 1] > 1.05 * straight
    line = np.asarray(router.line(0, 1))
    xs = np.concatenate([np.linspace(a, b, 20) for a, b in zip(line[:-1, 0], line[1:, 0])])
    ys = np.concatenate([np.linspace(a, b, 20) for a, b in zip(line[:-1, 1], line[1:, 1])])
    assert np.hypot(xs - (survey_case.X0 + 300.0), ys - (survey_case.Y0 + 150.0)).min() > 25.0


def test_a_boat_survey_needs_an_access_point_at_the_water():
    flow = survey_case.lake_flow()
    with pytest.raises(SurveyError, match="needs an access point"):
        plan_boat(flow, boat_settings(), lake_needs(), None)
    with pytest.raises(SurveyError, match="from water deep enough"):
        plan_boat(flow, boat_settings(), lake_needs(), (survey_case.X0 + 300.0, survey_case.Y0 - 5000.0))


def test_the_boat_measures_the_profile_under_the_water_a_drone_films():
    flow = survey_case.lake_flow()
    filmed = flow.wet & (flow.x < survey_case.X0 + 150.0)            # the spreading inflow
    plan = plan_boat(flow, boat_settings(profile_stations=3), [], survey_case.SLIPWAY, surveyed_surface=filmed)
    profiles = [row for row in plan["stations"] if row["purpose"] != "calibration"]
    assert len(profiles) == 3 and plan["summary"]["profiles"] == 3
    assert all(row["x"] < survey_case.X0 + 150.0 for row in profiles)


def test_an_end_without_water_deep_enough_for_the_boat_gets_no_transect():
    flow = survey_case.lake_flow()
    plan = plan_boat(flow, boat_settings(min_depth=2.0), lake_needs(), survey_case.SLIPWAY)
    assert [row["role"] for row in plan["transects"]] == ["outflow"]          # the inflow channel is 1.5 m deep
    assert any(text.startswith("the inflow with") and "take it from a gauge" in text for text in plan["warnings"])


def test_the_route_of_the_boat_is_straight_over_open_water():
    flow = survey_case.lake_flow()
    water = BoatWater(flow, SurveySettings().boat)
    a, b = (survey_case.X0 + 200.0, survey_case.Y0 + 80.0), (survey_case.X0 + 400.0, survey_case.Y0 + 220.0)
    assert BoatRouter(water, [a, b]).line(0, 1) == [a, b]
    assert not water.clear((survey_case.X0 + 300.0, survey_case.Y0 - 50.0), b)          # from land


def test_the_timetable_of_the_boat_names_its_stations_and_transects():
    from axqua.survey.factsheet import timetable_rows

    plan = plan_boat(survey_case.lake_flow(), boat_settings(), lake_needs(), survey_case.SLIPWAY)
    steps = [step for _, step in timetable_rows("boat", plan, condensed=True)]
    assert steps[1] == "Launch the boat, calibrate the compass and test the ADCP"
    measured = [step for step in steps if step.startswith("Station")]
    assert measured and all(step.endswith(", with the trips between") for step in measured if " to " in step)
    assert sum(step.count("transect Q") for step in steps) == 2


# --------------------------------------------------------------------------- #
# the temperature of a lake
# --------------------------------------------------------------------------- #


def test_the_sensors_follow_the_lake_profile_of_the_epa_as_heights_above_the_bed():
    assert profile_heights(10.0) == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 8.5, 9.5]      # 0.5, 1.5, 2 ... 8 m from the surface, and 1 m above the bed
    assert profile_heights(3.0) == [1.0, 1.5, 2.0, 2.5]                                     # at most 3 m deep: every 0.5 m
    assert profile_heights(1.2) == [0.6]
    deep = profile_heights(62.0)
    assert deep[:2] == [1.0, 2.0] and 12.0 in deep and 17.0 in deep and 13.0 not in deep     # every 5 m between 15 and 50 m from the surface, then 10 m
    assert all(b - a >= 0.5 - 1e-9 for a, b in zip(deep, deep[1:]))


def test_a_lake_gets_a_chain_at_its_deepest_point_and_in_front_of_its_outflow():
    from axqua.survey.factsheet import timetable_rows

    flow = survey_case.lake_flow()
    s = SurveySettings.from_dict({"kinds": ["temperature"], "temperature": {"chains": 2, "casts": 6}, "time": {"start": "08:00"}})
    plan = plan_lake_temperature(flow, s, survey_case.SLIPWAY)
    rows = plan["points"]
    chains = [row for row in rows if row["method"] == CHAIN]
    deepest = next(row for row in chains if row["role"] == DEEPEST)
    assert deepest["depth"] == pytest.approx(float(flow.depth.max()), abs=0.05) and deepest["heights"].startswith("1, 2, 3")
    outflow = next(row for row in chains if row["role"] == OUTFLOW)
    assert outflow["x"] > survey_case.X0 + survey_case.LAKE_WIDTH - 100.0                     # at the outflow, not at the inflow
    assert len(chains) == 3 and sum(row["method"] == PROFILE for row in rows) == 6
    assert [row["role"] for row in rows if row["method"] == LOGGER] == [INFLOW]
    assert all(row["reach"] == "boat" and row["start"] for row in rows) and plan["patches"] == [] and plan["summary"]["lake"]
    assert all(row["depth"] >= 3.0 for row in rows if row["method"] == PROFILE)               # not at the shallow edge
    assert all(leg["survey"] == "temperature" for leg in plan["route"]) and plan["route"][-1]["kind"] == "return"
    steps = [step for _, step in timetable_rows("boat", plan, condensed=True)]
    assert steps[1] == "Launch the boat and test the probe" and any("chain" in step.lower() and "profile" in step.lower() for step in steps)
    assert "below the surface" not in " ".join(row["what"] for row in plan["timeline"])


def test_an_inflow_too_shallow_for_the_boat_is_reached_by_wading():
    flow = survey_case.lake_flow()
    s = SurveySettings.from_dict({"kinds": ["temperature"], "boat": {"min_depth": 4.0}, "time": {"start": "08:00"}})
    plan = plan_lake_temperature(flow, s, survey_case.SLIPWAY)
    logger = next(row for row in plan["points"] if row["method"] == LOGGER)
    assert logger["reach"] == "wading, or from the bank" and logger["start"] == "" and logger["order"] == 0
    assert any("too shallow for the boat" in text for text in plan["warnings"])


# --------------------------------------------------------------------------- #
# the sediment of a lake
# --------------------------------------------------------------------------- #


def test_two_soundings_show_a_change_only_beyond_their_uncertainty_after_iho_s44():
    from axqua.survey.lakebed import detectable_change, tvu

    assert float(tvu("special", 0.0)) == pytest.approx(0.25) and float(tvu("1a", 0.0)) == pytest.approx(0.5)
    assert float(tvu("special", 10.0)) == pytest.approx(np.hypot(0.25, 0.075))                  # sqrt(a^2 + (b d)^2), Table 1 of Edition 6.0.0
    assert float(tvu("2", 20.0)) == pytest.approx(np.hypot(1.0, 0.46))
    assert float(detectable_change("special", 5.0)) == pytest.approx(np.sqrt(2.0) * np.hypot(0.25, 0.0375))
    assert float(detectable_change("exclusive", 5.0)) < float(detectable_change("special", 5.0)) < float(detectable_change("1a", 5.0)) < float(detectable_change("2", 5.0))


def test_a_lake_gets_grab_samples_traps_and_the_turbidity_of_its_inflow_and_outflow():
    from axqua.survey.factsheet import timetable_rows
    from axqua.survey.lakebed import TRAP, TURBIDITY, plan_lake_sediment
    from axqua.survey.sediment import ELEVATION, GRAINS

    flow = survey_case.lake_flow()
    s = SurveySettings.from_dict({"kinds": ["sediment"], "sediment": {"samples": 8, "traps": 3, "elevation_points": 6}, "time": {"start": "08:00"}})
    plan = plan_lake_sediment(flow, s, survey_case.SLIPWAY)
    rows = plan["points"]
    traps = [row for row in rows if row["what"] == TRAP]
    assert len(traps) == 3 and traps[0]["label"].startswith("S")
    deepest = next(row for row in traps if row["role"] == "deepest point")
    assert deepest["depth"] == pytest.approx(float(flow.depth.max()), abs=0.05)
    front = next(row for row in traps if row["role"] == INFLOW)
    assert front["x"] < survey_case.X0 + 100.0                                                      # in front of the inflow, at x = 0
    turbidity = {row["role"] for row in rows if row["what"] == TURBIDITY}
    assert turbidity == {INFLOW, OUTFLOW}
    assert sum(row["what"] == GRAINS for row in rows) == 8 and sum(row["what"] == ELEVATION for row in rows) == 6
    assert all(row["reach"] == "boat" and row["start"] and row["current"] == "lake" for row in rows)
    summary = plan["summary"]
    assert summary["lake"] and summary["water_samples"] == 3 * 2 and summary["detectable"] == pytest.approx(np.sqrt(2.0) * np.hypot(0.25, 0.0075 * summary["median_depth"]), abs=2e-3)
    assert any("show a change of the bed only from" in text for text in plan["warnings"])        # 0.1 m cannot be seen by soundings
    assert all(leg["survey"] == "sediment" for leg in plan["route"])
    steps = [step for _, step in timetable_rows("boat", plan, condensed=True)]
    assert steps[1].startswith("Launch the boat and check the echo sounder") and any("traps" in step or "trap " in step for step in steps)


def test_the_second_survey_of_a_lake_decides_what_is_sounded_again():
    from axqua.survey.lakebed import plan_lake_sediment
    from axqua.survey.sediment import ELEVATION

    flow = survey_case.lake_flow()
    fines = plan_lake_sediment(flow, SurveySettings.from_dict({"kinds": ["sediment"], "sediment": {"second_survey": "fines"}}), survey_case.SLIPWAY)
    assert not any(row["what"] == ELEVATION for row in fines["points"]) and fines["summary"]["detectable"] is None
    assert not any("show a change of the bed" in text for text in fines["warnings"])
    none = plan_lake_sediment(flow, SurveySettings.from_dict({"kinds": ["sediment"], "sediment": {"second_survey": "none"}}), survey_case.SLIPWAY)
    assert any("compared only with the sediment traps" in text for text in none["warnings"])
    bad = SurveySettings.from_dict({"kinds": ["sediment"], "sediment": {"survey_order": "3"}})
    assert any("IHO S-44" in text for text in bad.problems())


def test_a_chain_at_the_deepest_point_in_front_of_the_dam_serves_the_outflow_too():
    flow = survey_case.lake_flow()
    x = flow.x - survey_case.X0
    flow.depth = np.where((x > 470.0) & (x < 560.0) & flow.wet, flow.depth + 6.0, flow.depth)      # the deepest water lies in front of the outflow, as at a dam
    s = SurveySettings.from_dict({"kinds": ["temperature"], "temperature": {"chains": 1, "casts": 2}, "time": {"start": "08:00"}})
    plan = plan_lake_temperature(flow, s, survey_case.SLIPWAY)
    chains = [row for row in plan["points"] if row["method"] == CHAIN]
    assert [row["role"] for row in chains] == [DEEPEST] and chains[0]["x"] - survey_case.X0 > 450.0
    assert not any("outflow" in text for text in plan["warnings"])


def test_the_trap_in_front_of_an_inflow_goes_to_the_largest_inflow_first():
    from axqua.survey.lakebed import _inflow_fronts

    flow = survey_case.lake_flow()
    allowed = flow.wet & (flow.depth > 0.5)
    sections = flow.open_sections()
    big = next(s for s in sections if s["discharge"] > 0)
    small = {"nodes": next(s for s in sections if s["discharge"] < 0)["nodes"], "discharge": 0.1 * big["discharge"]}     # a small inflow at the eastern end
    flow.open_sections = lambda: [small, big]                       # listed before the large one
    fronts = _inflow_fronts(flow, allowed)
    assert len(fronts) == 2
    assert flow.x[fronts[0]] - survey_case.X0 < 100.0 and flow.x[fronts[1]] - survey_case.X0 > 500.0      # the large inflow at x = 0 first
