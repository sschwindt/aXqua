"""Habitat, stranding and swimming routes (axqua.ecohydraulics), on small meshes with a known answer."""

from __future__ import annotations

import numpy as np
import pytest

from axqua.core.errors import ConfigError
from axqua.ecohydraulics import fish, habitat, routes, stranding
from axqua.survey.field import FlowField

TROUT = fish.Swimmer("salmon and walleye", 0.25, 75)


def _flow(depth, u, v=0.0, *, nx=121, ny=21, size=0.5) -> FlowField:
    """A flat rectangular mesh of nodes *size* apart; depth and velocity are numbers or functions of x and y."""
    x, y = (a.ravel() for a in np.meshgrid(np.arange(nx) * size, np.arange(ny) * size))
    number = np.arange(nx * ny).reshape(ny, nx)
    a, b, c, d = (part.ravel() for part in (number[:-1, :-1], number[:-1, 1:], number[1:, 1:], number[1:, :-1]))
    triangles = np.concatenate([np.column_stack([a, b, c]), np.column_stack([a, c, d])])
    values = [np.broadcast_to(f(x, y) if callable(f) else f, x.shape).astype(float) for f in (depth, u, v)]
    return FlowField(x, y, triangles, *values, np.zeros(len(x)))


def _upstream(flow, swimmer=TROUT, depth=0.2, **kwargs):
    """The route against a flow in the direction of x."""
    return routes.find_route(flow, np.flatnonzero(flow.x == flow.x.max()), np.flatnonzero(flow.x == 0), swimmer, depth, **kwargs)


# ------------------------------------------------------------------ the fish


def test_the_swimming_equations_give_the_example_of_the_report():
    """Katopodis and Gervais (2016), section 6: a fish of 25 cm of the salmon group holds 1 m/s for 260, 55 and 18 s and swims 25, 6 and 2 m against it (read off their figure 5)."""
    for share, seconds, meters in ((50, 260, 25), (75, 55, 6), (95, 18, 2)):
        swimmer = fish.Swimmer("salmon and walleye", 0.25, share)
        assert swimmer.endurance(1.0) == pytest.approx(seconds, rel=0.07)
        assert swimmer.distance(1.0) == pytest.approx(meters, rel=0.10)


@pytest.mark.parametrize("against, across", [(1.0, 0.0), (1.0, 0.5), (-0.5, 1.0), (0.0, 1.0)])
def test_the_fish_swims_at_the_speed_that_brings_it_farthest(against, across):
    ground = np.linspace(1e-3, 6, 60001)
    best = ground[np.argmax(ground * TROUT.endurance(np.hypot(ground + against, across)))]
    assert TROUT.advance(against, across)[0] == pytest.approx(best, abs=2e-3)


def test_drifting_is_free_and_too_fast_is_impossible():
    assert TROUT.effort(10.0, -1.0) == 0.0
    assert np.isinf(TROUT.effort(1.0, 3.0)) and np.isinf(TROUT.effort(1.0, -0.5, 3.0))


def test_a_fish_sprints_through_a_short_fast_place():
    """Where the best speed is above that of 3 seconds, the fish swims at that one: 3 seconds long, and faster than the water."""
    trout = fish.Swimmer("salmon and walleye", 0.30, 75)
    ground, speed = trout.advance(1.8)
    assert speed == pytest.approx(trout.fastest) and ground == pytest.approx(trout.fastest - 1.8)
    assert trout.distance(1.8) == pytest.approx(3 * (trout.fastest - 1.8)) and trout.distance(1.8) > 1.4
    around = trout.fastest * (1 + trout.exponent)       # there the best speed is that of 3 seconds: no step in the effort
    assert trout.effort(1.0, around - 1e-6) == pytest.approx(trout.effort(1.0, around + 1e-6), rel=1e-4)
    slot = _upstream(_flow(0.5, lambda x, y: np.where(x == 25, 1.8, 0.1)), trout)
    assert slot.passable and slot.effort < 1.0


def test_the_curves_of_the_trout_are_in_meters():
    """The report has feet: the fry curve peaks at 1.31 to 1.61 ft and 0.6 ft/s."""
    fry = fish.choose(["Brown Trout/fry"])[0]
    assert fry.depth(np.array([0.2, 0.42, 1.5])) == pytest.approx([0.188, 1.0, 0.0], abs=0.01)
    assert fry.velocity(0.6 * 0.3048) == pytest.approx(1.0, abs=1e-3)
    assert len(fish.choose(["grayling"])) == 5
    with pytest.raises(ConfigError, match="no habitat values for 'cod'"):
        fish.choose(["cod"])


def test_a_table_saved_by_a_german_excel(tmp_path):
    table = tmp_path / "fish.csv"
    table.write_bytes("species;lifestage;quantity;value;suitability\r\nÄsche;adult;depth;0,3;0\r\nÄsche;adult;depth;1,0;1\r\n".encode("cp1252"))
    assert fish.choose(["äsche/adult"], table)[0].species == "Äsche"


def test_a_table_of_the_user_replaces_the_values_of_the_same_name(tmp_path):
    table = tmp_path / "fish.csv"
    table.write_text("species;lifestage;quantity;value;suitability\nbarbel;adult;depth;0,3;0\nbarbel;adult;depth;1,0;1\nbrown trout;adult;velocity;0;1\nbrown trout;adult;velocity;1;0\n", encoding="utf-8")
    barbel, trout = fish.choose(["barbel/adult", "brown trout/adult"], table)
    assert barbel.depth(0.65) == pytest.approx(0.5) and barbel.grade == "adult"
    assert trout.depth is None and trout.velocity(0.5) == pytest.approx(0.5)
    table.write_text("species,lifestage,quantity,value,suitability\nbarbel,adult,depth,0.3,2\nbarbel,adult,depth,1,1\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="not between 0 and 1"):
        fish.available(table)


@pytest.mark.parametrize("units, scale", [("U.S. customary", 0.3048), ("SI (metric)", 1.0)])
def test_the_workbook_of_river_architect_is_converted(tmp_path, units, scale):
    """River Architect takes its Fish.xlsx, which is in feet, as it is."""
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.cell(1, 3, units)
    sheet.cell(2, 3, "Chinook Salmon")
    sheet.cell(5, 5, "fry")
    for row, points in ((9, [(0, 1), (2, 0)]), (38, [(0, 0), (4, 1)])):
        for i, (x, y) in enumerate(points):
            sheet.cell(row + i, 5, x)
            sheet.cell(row + i, 6, y)
    path = tmp_path / "Fish.xlsx"
    book.save(path)
    stage = fish.read_workbook(path)[0]
    assert stage.key == "Chinook Salmon/fry" and stage.grade == "larval"
    assert stage.depth(2 * scale) == pytest.approx(0.5) and stage.velocity(1 * scale) == pytest.approx(0.5)
    assert stage.depth(5 * scale) == 0.0                # unsuitable beyond the last point, as in River Architect
    sheet.cell(1, 3).value = None
    book.save(path)
    with pytest.raises(ConfigError, match="does not say in its cell C1"):
        fish.read_workbook(path)


# ------------------------------------------------------------------- habitat


def test_the_habitat_is_the_area_times_its_suitability():
    stage = fish.Stage("test", "adult", "", fish.Curve(((0.0, 0.0), (1.0, 1.0))), fish.Curve(((0.0, 1.0), (1.0, 0.0))), grade="adult")
    flows = {1.0: _flow(0.25, 0.0), 4.0: _flow(1.0, 0.75)}
    result = habitat.curve(stage, flows, threshold=0.5)
    area = 60.0 * 10.0
    assert result.wetted == pytest.approx([area, area])
    assert result.weighted == pytest.approx([0.5 * area, 0.5 * area])          # the geometric mean of 0.25 and 1, of 1 and 0.25
    assert habitat.curve(stage, flows, combine="product").weighted == pytest.approx([0.25 * area] * 2)
    assert habitat.curve(stage, flows, combine="minimum").suitable == pytest.approx([0.0, 0.0])
    assert result.at(2.5) == pytest.approx(area) and np.isnan(result.at(5.0))


def test_an_unknown_grain_is_left_out():
    stage = fish.Stage("test", "spawning", "", fish.Range(0.1, 1.0), None, fish.Range(16, 32))
    flow = _flow(0.5, 0.1)
    grain = np.where(flow.x < 20, 20.0, np.where(flow.x < 40, 100.0, np.nan))
    index = habitat.suitability(stage, flow, grain=grain)
    assert set(index[flow.x < 20]) == {1.0} and set(index[(flow.x >= 20) & (flow.x < 40)]) == {0.0} and set(index[flow.x >= 40]) == {1.0}


def test_two_regimes_are_compared_by_their_smaller_areas():
    """The example of Tonolla (2023), Table 7: larval 17283 and 21809 m2 before, 16178 and 24308 m2 now, a loss of 6 %."""
    stage = fish.choose(["brown trout (Swiss ranges)/larval"])[0]
    curve = habitat.HabitatCurve(stage, np.array([3.5, 5.0, 25.0, 45.0]), np.ones(4), np.ones(4), np.array([17283.0, 16178.0, 21809.0, 24308.0]))
    change = habitat.compare_regimes(curve, (3.5, 25.0), (45.0, 5.0))
    assert change.loss == pytest.approx(6.4, abs=0.1) and change.grade == "very good" and change.limiting == "low"
    assert habitat.grade(20.0, habitat.LOSS_LIMITS["larval"]) == "good" and habitat.grade(70.0, habitat.LOSS_LIMITS["larval"]) == "bad"
    with pytest.raises(ConfigError, match="not within the simulated range"):
        habitat.compare_regimes(curve, (1.0, 25.0), (5.0, 45.0))


def test_the_season_may_include_the_turn_of_the_year():
    pd = pytest.importorskip("pandas")
    dates = pd.Series(pd.date_range("2024-01-01", "2024-12-31"))
    curve = habitat.HabitatCurve(fish.STAGES[0], np.array([1.0, 3.0]), np.ones(2), np.array([100.0, 300.0]), np.ones(2))
    winter = habitat.over_season(curve, dates, np.where(dates.dt.month == 12, 2.0, 9.0), "12-01", "01-31")
    assert winter.days == 62 and winter.outside == pytest.approx(0.5) and winter.mean == pytest.approx(200.0)


# ----------------------------------------------------------------- stranding


def _side_pool(level: float) -> FlowField:
    """A channel of 4 m beside a bar of 0.6 m with a hollow in it."""
    def bed(x, y):
        return np.where(y <= 4, 0.0, 0.6) - np.where((abs(x - 40) <= 4) & (abs(y - 8) <= 1.5), 0.5, 0.0)

    flow = _flow(lambda x, y: np.maximum(level - bed(x, y), 0.0), 0.1)
    flow.bed = bed(flow.x, flow.y)
    return flow


def test_a_hollow_is_cut_off_when_the_water_leaves_the_bar():
    found = stranding.traps({10.0: _side_pool(1.0), 5.0: _side_pool(0.7), 2.0: _side_pool(0.5)}, min_depth=0.15)
    assert list(found.discharge) == [10.0, 5.0, 2.0] and found.cut_off[0] == 0.0
    assert {p.discharge for p in found.pools} == {5.0, 2.0} and found.worst == 5.0
    assert found.pools[0].x == pytest.approx(40, abs=0.3) and found.pools[0].depth == pytest.approx(0.6)
    assert np.nanmax(found.first) == 5.0 and np.isnan(found.first[found.main]).all()


def test_the_water_falls_on_a_bar():
    """A bar of 1:20 beside a channel, the level falls by 1 cm/min from 0.5 to 0.1 m: the water withdraws over 6.2 m."""
    flow = _flow(0.5, 0.0)
    times = np.arange(0, 41 * 60, 60.0)
    depths = np.maximum((0.5 - 0.01 * times / 60)[:, None] - np.maximum(flow.y - 2, 0) / 20, 0)
    result = stranding.falling_water(times, depths, flow)
    assert result.rate == pytest.approx(1.0) and result.dry_share == pytest.approx(62, abs=1)
    assert result.way == pytest.approx(6.2, abs=0.4) and result.dry_grade == "bad"
    assert result.rate_grades == {"larval": "bad", "juvenile grayling": "good", "juvenile brown trout": "very good"}
    with pytest.raises(ConfigError, match="does not fall"):
        stranding.falling_water(times, depths[::-1], flow)


def test_a_hollow_keeps_its_water_when_the_discharge_falls():
    """The run of the low discharge started from a lower one, so its hollow is dry. When the river falls from the high discharge, water stays in it up to the level of the river (Larrieu et al. 2021, section 4.2)."""
    high, middle, low = _side_pool(0.8), _side_pool(0.5), _side_pool(0.3)
    hollow = middle.y > 4
    for flow in (middle, low):
        flow.depth[hollow] = 0.0
    found = stranding.traps({10.0: high, 5.0: middle, 2.0: low}, min_depth=0.15)
    assert [(p.discharge, round(p.depth, 2)) for p in found.pools] == [(5.0, 0.4), (2.0, 0.2)] and found.cut_off[1] == pytest.approx(8.5 * 3.5, rel=0.01)
    assert middle.depth[hollow].max() == 0.0                                 # the flow of the run itself stays as it is
    never = _side_pool(0.55)                                                # a high discharge that never reached the hollow leaves nothing in it
    never.depth[hollow] = 0.0
    assert not stranding.traps({10.0: never, 5.0: middle, 2.0: low}, min_depth=0.15).pools


def _behind_a_jet(jet: float, crest: float = 0.5, level: float = 0.95) -> FlowField:
    """A river (y up to 4), a bay beside it (y from 7 on) that falls dry at a *level* below 0.45 m, and between them water that flows in the direction of x with the velocity *jet*. Behind x = 55, bay and jet are only *crest* deep at the high level."""
    def bed(x, y):
        return np.where(y < 4.1, 0.0, np.where(x > 55, 0.95 - crest, 0.45))

    flow = _flow(lambda x, y: np.maximum(level - bed(x, y), 0.0), lambda x, y: np.where((y > 4.1) & (y < 6.9), jet, 0.1))
    flow.bed = bed(flow.x, flow.y)
    flow.hops = np.minimum(np.rint(flow.x / 0.5), np.rint((60 - flow.x) / 0.5)).astype(int)
    return flow


def test_water_that_is_too_fast_cuts_a_place_off():
    """Larrieu et al. (2021), section 4.3: a fish of 0.58 m/s swims through 0.5 m/s in any direction. 2 m/s take it along, and it turns aside by 17 degrees at most."""
    def cut(jet, crest=0.5, speed=0.58):
        return stranding.traps({5.0: _behind_a_jet(jet, crest), 2.0: _behind_a_jet(0.1, crest, 0.4)}, 0.1, speed=speed)

    assert not cut(0.5, crest=0.05).pools and not cut(2.0, crest=0.05, speed=None).pools
    caught = cut(2.0, crest=0.05)                                            # the current leads into water that is too shallow
    assert [(p.discharge, p.fast) for p in caught.pools] == [(5.0, True)] and caught.behind == pytest.approx(caught.cut_off)
    assert caught.cut_off[0] == pytest.approx(55.25 * 5.75, rel=0.05)        # the bay and the jet itself
    assert not cut(2.0).pools                                                # here it takes the fish out of the model with the river
    assert not cut(0.7, crest=0.05).pools                                    # 0.7 m/s: 56 degrees, enough to cross


def test_the_way_out_does_not_depend_on_the_direction_of_the_edges():
    """Every direction belongs to exactly one edge of a node, so a current never ends at a node because no edge points exactly into it."""
    rng = np.random.default_rng(1)
    from scipy.spatial import Delaunay

    points = rng.random((400, 2)) * 20
    triangles = Delaunay(points).simplices
    flow = FlowField(points[:, 0], points[:, 1], triangles, np.ones(400), np.zeros(400), np.zeros(400), np.zeros(400))
    sectors = stranding._sectors(flow)
    assert np.bincount(sectors[0], weights=sectors[3] + sectors[4]) == pytest.approx(2 * np.pi)
    for bearing in rng.random(20) * 2 * np.pi:
        flow.u[:], flow.v[:] = 3 * np.cos(bearing), 3 * np.sin(bearing)
        ways = np.bincount(sectors[0], weights=stranding._passable(flow, sectors, 1e-6))
        assert ways.min() == ways.max() == 1
        assert np.bincount(sectors[0], weights=stranding._passable(flow, sectors, 1.5)).min() >= 1
    assert stranding._passable(flow, sectors, 3.0).all()


def test_the_time_at_the_highest_level_is_no_part_of_the_fall():
    """A bar with 15 cm of water at the peak, which holds for two hours with a small wave, and falls dry within ten minutes: 1.4 cm/min and not a tenth of it."""
    flow = _flow(0.5, 0.0)
    minutes = np.arange(0, 141)
    level = np.where(minutes <= 120, 0.0, -0.014 * (minutes - 120)) + np.where((minutes > 20) & (minutes < 110), 0.002 * np.sin(minutes), 0.0)
    depths = np.maximum(np.where(flow.y > 5, 0.15, 0.6) + level[:, None], 0.0)
    result = stranding.falling_water(60.0 * minutes, depths, flow)
    assert result.rate == pytest.approx(1.4, rel=0.02) and result.rate_grades["larval"] == "bad"
    held = depths[np.concatenate([[0], np.arange(110, 141)])]               # without the hold the answer is the same
    assert stranding.falling_water(60.0 * np.concatenate([[0], np.arange(110, 141)]), held, flow).rate == pytest.approx(result.rate)


def test_the_evaluated_area_limits_the_answer_and_not_the_water():
    flows = {10.0: _side_pool(1.0), 5.0: _side_pool(0.7), 2.0: _side_pool(0.5)}
    x = flows[2.0].x
    away = stranding.traps(flows, min_depth=0.15, inside=x < 20)
    assert not away.pools and away.cut_off.max() == 0 and np.isnan(away.first).all()
    whole = stranding.traps(flows, min_depth=0.15)
    assert away.wetted == pytest.approx((whole.wetted - whole.cut_off) * 19.75 / 60, rel=0.05)
    assert len(stranding.traps(flows, min_depth=0.15, inside=x > 20).pools) == len(whole.pools)
    # a bar whose water lies outside of the area
    flow = _flow(0.5, 0.0)
    times = np.arange(0, 41 * 60, 60.0)
    depths = np.maximum((0.5 - 0.01 * times / 60)[:, None] - np.maximum(flow.y - 2, 0) / 20, 0)
    bar = stranding.falling_water(times, depths, flow, inside=flow.y > 5)
    assert bar.dry_share == pytest.approx(100) and bar.way == pytest.approx(6.2, abs=0.4) and bar.rate == pytest.approx(1.0)
    assert np.isnan(bar.rates[flow.y < 5]).all()


def test_a_depth_that_leaves_no_fall_to_measure_is_refused():
    flow = _flow(0.5, 0.0)
    with pytest.raises(ConfigError, match="between 1 cm of water and the 1 cm that count as dry"):
        stranding.falling_water([0, 60], np.zeros((2, len(flow.x))), flow, rate_depth=0.01)


def test_the_event_of_a_power_plant():
    times, flow = stranding.event(5.0, 45.0, rise=600, hold=3600, fall=900, before=300, after=1800)
    assert list(times) == [0, 300, 900, 4500, 5400, 7200] and list(flow) == [5, 5, 45, 45, 5, 5]
    with pytest.raises(ConfigError, match="above its base"):
        stranding.event(5.0, 4.0, rise=1, hold=1, fall=1)


# -------------------------------------------------------------------- routes


@pytest.mark.parametrize("length", [3, 5, 6, 10])
def test_a_fast_section_is_passable_up_to_the_distance_of_the_fish(length):
    """Against 1 m/s three of four trout of 25 cm get 5.5 m far."""
    route = _upstream(_flow(0.5, lambda x, y: np.where((x >= 20) & (x <= 20 + length), 1.0, 0.1)))
    assert route.passable == (length < TROUT.distance(1.0))
    assert route.effort == pytest.approx(length / TROUT.distance(1.0), abs=0.05)        # the edges beside the section have half its velocity
    assert len(route.stretches) == 1 and route.length == pytest.approx(60.0)


def test_the_fish_takes_the_slow_way_and_recovers_in_between():
    beside = _upstream(_flow(0.5, lambda x, y: np.where((x >= 20) & (x <= 30) & (y > 2), 1.5, 0.1)))
    assert beside.passable and beside.effort < 0.01 and beside.limiting_velocity == pytest.approx(0.1)
    steps = _upstream(_flow(0.5, lambda x, y: np.where(((x >= 20) & (x <= 24)) | ((x >= 30) & (x <= 34)), 1.0, 0.1)))
    assert steps.passable and len(steps.stretches) == 2 and steps.effort == pytest.approx(4 / TROUT.distance(1.0), abs=0.05)
    at_once = _upstream(_flow(0.5, lambda x, y: np.where((x >= 20) & (x <= 28), 1.0, 0.1)))
    assert not at_once.passable


def test_a_sill_is_too_shallow_without_its_notch():
    closed = _upstream(_flow(lambda x, y: np.where(x == 25, 0.12, 0.5), 0.1))
    assert not closed.passable and "only 0.12 m of water" in closed.reason and closed.limiting_depth == pytest.approx(0.12)
    flow = _flow(lambda x, y: np.where((x == 25) & (y != 5), 0.12, 0.5), 0.1)
    notch = _upstream(flow)
    assert notch.passable and flow.y[notch.nodes[flow.x[notch.nodes] == 25]] == pytest.approx([5.0])


def test_the_limits_of_the_fish_region_are_those_of_some_way():
    """In the grayling region 0.30 m deep, 1.8 m/s over less than 5 m, 1.5 m/s up to 10 m, 1.0 m/s beyond (LfULG 2014)."""
    def judge(flow):
        return routes.within_limits(flow, np.flatnonzero(flow.x == 60), np.flatnonzero(flow.x == 0), "grayling region")

    def fast(speed, length, depth=0.5):
        return _flow(depth, lambda x, y: np.where((x >= 20) & (x <= 20 + length), speed, 0.1))

    assert judge(fast(1.0, 30)) == (True, "") and judge(fast(1.7, 4)) == (True, "") and judge(fast(1.4, 9)) == (True, "")
    assert judge(fast(1.7, 7)) == (False, "1.70 m/s over 7.44 m, where 1.50 m/s are allowed")          # 7 m between the fast nodes, and the part of an edge on both sides
    assert judge(fast(1.2, 15))[1] == "1.20 m/s over 15.2 m, where 1.00 m/s are allowed"
    assert "0.25 m of water, and 0.30 m are needed" in judge(fast(0.5, 5, 0.25))[1]
    # the easiest way is too shallow, a deeper one beside it is not
    assert judge(_flow(lambda x, y: np.where(y <= 5, 0.25, 0.5), lambda x, y: np.where(y <= 5, 0.1, 0.9))) == (True, "")


def test_a_fast_part_reaches_into_the_slow_water_beside_it():
    """Cells of 4 m with 1.7 m/s at two rows of nodes and 0.1 m/s around them: 4 m between the nodes, 7.5 m faster than 1.0 m/s."""
    def judge(rows):
        flow = _flow(0.5, lambda x, y: np.where((x >= 20) & (x <= 20 + 4 * (rows - 1)), 1.7, 0.1), nx=16, ny=5, size=4.0)
        return routes.within_limits(flow, np.flatnonzero(flow.x == 60), np.flatnonzero(flow.x == 0), "grayling region")

    assert judge(2) == (False, "1.70 m/s over 7.5 m, where 1.50 m/s are allowed") and judge(1) == (True, "")


def test_another_way_does_not_break_the_limits_of_the_fish_region():
    """Beside a channel of 1.7 m/s over 4 m, which the grayling region allows, lies one of 1.2 m/s over 12 m, which it does not."""
    def speed(x, y):
        return np.where(y < 4.9, np.where((x >= 20) & (x <= 24), 1.7, 0.1), np.where(y > 5.1, np.where((x >= 20) & (x <= 32), 1.2, 0.1), 0.1))

    def judge(depth):
        flow = _flow(depth, speed)
        return routes.within_limits(flow, np.flatnonzero(flow.x == 60), np.flatnonzero(flow.x == 0), "grayling region")

    both = lambda x, y: np.where(abs(y - 5) < 0.1, 0.0, 0.5)  # noqa: E731
    apart = lambda x, y: np.where((abs(y - 5) < 0.1) & (x > 15) & (x < 40), 0.0, 0.5)  # noqa: E731
    assert judge(apart) == (True, "") and judge(both) == (True, "")
    assert judge(lambda x, y: np.where((y < 5.1) & (x > 15) & (x < 40), 0.0, 0.5))[1] == "1.20 m/s over 12.2 m, where 1.00 m/s are allowed"


def test_the_way_itself_costs_no_strength():
    """A trout of 25 cm takes 98.8 % of its strength for 350 m against 0.25 m/s, whatever the search adds per meter of way."""
    route = _upstream(_flow(0.5, 0.25, nx=351, ny=5, size=1.0), fish.Swimmer("salmon and walleye", 0.25, 75))
    assert 0.9 < route.effort < 1.0 and route.passable and route.reason == "" and route.reached[route.nodes].all()


def test_the_reasons_why_there_is_no_way():
    assert "makes no headway" in _upstream(_flow(0.5, 4.0)).reason
    assert "no water connects" in _upstream(_flow(lambda x, y: np.where(x == 25, 0.0, 0.5), 0.1)).reason
    assert "nowhere 0.20 m deep" in _upstream(_flow(lambda x, y: np.where(x == 0, 0.1, 0.5), 0.1)).reason


def test_downstream_the_fish_drifts():
    flow = _flow(0.5, 1.5)
    route = routes.find_route(flow, np.flatnonzero(flow.x == 0), np.flatnonzero(flow.x == 60), TROUT, 0.2)
    assert route.passable and route.effort < 0.01


def test_near_a_rough_bed_the_water_is_slower():
    flow = _flow(0.2, 1.3)
    slower = routes.near_bed(flow, np.full(len(flow.x), 0.085), 0.03)
    assert slower.speed[0] == pytest.approx(1.3 * np.log(30 * 0.03 / 0.085) / np.log(11 * 0.2 / 0.085))
    assert routes.near_bed(flow, np.full(len(flow.x), 1.0), 0.03).speed[0] == pytest.approx(1.3 / 3)
    assert routes.near_bed(flow, np.full(len(flow.x), 1e-4), 0.19).speed[0] == pytest.approx(1.3)
