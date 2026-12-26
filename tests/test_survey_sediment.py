"""The survey of the riverbed sediment: grain sizes of the whole bed, samples of the fine sediment, and elevations that show a change of the bed."""

from __future__ import annotations

import re
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
import survey_case
from test_survey import ACCESS, X0, Y0, channel_flow

from axqua.survey import sediment
from axqua.survey.field import FlowField
from axqua.survey.sediment import CURRENTS, DRY, ELEVATION, FINES, GRAINS, bed_shear_stress, classify, dry_riverbed, level_of_detection, node_areas, plan_sediment, sample_mass
from axqua.survey.settings import SurveySettings


@pytest.fixture(scope="module")
def flow() -> FlowField:
    return channel_flow()


@pytest.fixture(scope="module")
def walkable():
    """Both dry margins of the channel, drawn as walkable."""
    import shapely

    return shapely.unary_union([shapely.box(X0, Y0, X0 + 200.0, Y0 + 4.0), shapely.box(X0, Y0 + 56.0, X0 + 200.0, Y0 + 60.0)])


def settings(**values) -> SurveySettings:
    return SurveySettings.from_dict({"sediment": values})


@pytest.fixture(scope="module")
def plan(flow, walkable) -> dict:
    """Stones are counted down to 0.9 m here: the strong current of the channel is nowhere shallower than 0.7 m."""
    return plan_sediment(flow, settings(count_depth=0.9), ACCESS, walkable=walkable, ks=0.1)


def of(plan: dict, what: str) -> list[dict]:
    return [p for p in plan["points"] if p["what"] == what]


# -- the numbers it rests on --------------------------------------------------------


def test_the_level_of_detection_joins_the_errors_of_both_surveys():
    assert level_of_detection(0.03, 0.03) == pytest.approx(1.96 * 0.03 * np.sqrt(2.0)) == pytest.approx(0.083, abs=1e-3)
    assert level_of_detection(0.1, 0.03) == pytest.approx(0.205, abs=1e-3)


def test_the_mass_of_a_sample_follows_its_largest_grain():
    """Church et al. (1987) after Bunte and Abt (2001), equation 5.40: 1,388,000 D^3 at 0.1 %."""
    assert sample_mass(20.0) == pytest.approx(1_388_000 * 0.020 ** 3, rel=2e-3)
    assert sample_mass(64.0) == pytest.approx(138_800 * 0.064 ** 3, rel=2e-3)
    assert sample_mass(128.0) == pytest.approx(27_760 * 0.128 ** 3, rel=2e-3)


def test_the_shear_stress_is_that_of_the_logarithmic_law(flow):
    from axqua.mesh_validity import shear_velocity_loglaw

    stress = bed_shear_stress(flow, 0.1)
    node = int(np.argmax(flow.depth))
    assert stress[node] == pytest.approx(1000.0 * shear_velocity_loglaw(flow.depth[node], flow.speed[node], 0.1) ** 2)
    assert np.isfinite(bed_shear_stress(flow, 5.0)).all()            # stones larger than the water is deep


def test_the_areas_of_the_nodes_add_up_to_the_mesh(flow):
    assert node_areas(flow).sum() == pytest.approx(200.0 * 60.0)


# -- the kinds of riverbed ------------------------------------------------------------


def test_the_wetted_bed_is_sorted_into_three_equal_areas_by_shear_stress(flow):
    stress, area = bed_shear_stress(flow, 0.1), node_areas(flow)
    current = classify(flow, stress, np.zeros(len(flow.x), dtype=bool), area)
    shares = [area[current == c].sum() for c in range(3)]
    assert max(shares) / min(shares) < 1.05 and not (current == DRY).any()
    assert stress[current == 0].max() <= stress[current == 1].min() and stress[current == 1].max() <= stress[current == 2].min()


def test_low_ground_behind_a_dike_is_no_riverbed(flow):
    """Both margins are dry. The upper one is cut off from the water by a dike of 3 m."""
    bed = flow.bed.copy()
    y = flow.y - Y0
    assert dry_riverbed(flow, 1.0)[(y == 0) | (y == 60)].all()
    bed[(y > 56) & (y < 59)] += 3.0
    diked = replace(flow, bed=bed, _cache={})
    dry = dry_riverbed(diked, 1.0)
    assert dry[y == 0].all() and not dry[y > 56].any()
    assert not dry_riverbed(flow, 0.0).any()


# -- the plan -------------------------------------------------------------------------


def test_every_kind_of_riverbed_gets_a_grain_size(plan):
    grains = of(plan, GRAINS)
    assert len(grains) == 12 == plan["summary"]["grain_samples"] and {p["current"] for p in grains} == set(CURRENTS)
    assert {p["zone"] for p in grains} == {1, 2}
    assert all((p["method"] in ("photo", "photo and stone count")) == (p["current"] == "dry riverbed") for p in grains)
    assert sum(p["method"] == "photo and stone count" for p in grains) == plan["summary"]["checked"] == min(2, plan["summary"]["photos"])
    assert all(p["depth"] <= 0.9 for p in grains + of(plan, FINES))          # within reach by hand


def test_the_fine_sediment_is_sampled_in_calm_water(plan):
    fines = of(plan, FINES)
    assert len(fines) == 4 and {p["current"] for p in fines} == {"weak current"} and plan["summary"]["sample_mass"] == 11.1


def test_no_two_places_share_a_node_and_the_labels_follow_the_walk(plan):
    points = plan["points"]
    assert len({(p["x"], p["y"]) for p in points}) == len(points) == 36
    assert [p["label"][1:] for p in points] == [f"{n:02d}" for n in range(1, 37)] and {p["label"][0] + p["what"] for p in points} == {"G" + GRAINS, "F" + FINES, "Z" + ELEVATION}
    starts = [(p["day"], p["start"]) for p in points]
    assert starts == sorted(starts)


def test_the_check_points_come_first(plan):
    work = [row for row in plan["timeline"] if row["kind"] in ("check", "measure")]
    assert work[0]["kind"] == "check" and work[0]["what"] == "Check points on stable ground near the access point" and sum(row["kind"] == "check" for row in work) == 1
    hours, minutes = (int(part) for part in work[0]["end"].split(":"))
    assert 60 * hours + minutes == 30                                     # ten points of 3 min from 00:00 on
    s = plan["summary"]
    assert (s["control_points"], s["detectable"], s["detectable_against_dem"]) == (10, 0.083, 0.205) and s["check_limit"] == pytest.approx(0.083 / np.sqrt(10), abs=1e-3)


def test_the_second_survey_decides_what_is_measured(flow, walkable):
    made = {kind: plan_sediment(flow, settings(second_survey=kind), ACCESS, walkable=walkable, ks=0.1) for kind in ("dem", "fines", "none")}
    assert all(not of(p, ELEVATION) for p in made.values())
    assert [made[kind]["summary"]["control_points"] for kind in ("dem", "fines", "none")] == [10, 0, 0]
    assert any("only from 0.28 m on" in text for text in made["dem"]["warnings"])       # two terrain models of 0.1 m against a change of 0.1 m
    assert made["fines"]["summary"]["detectable"] is None and not any("second survey" in text for text in made["fines"]["warnings"])
    assert any("no second survey is planned" in text for text in made["none"]["warnings"])


def test_a_survey_without_check_points_is_warned_about(flow):
    plan = plan_sediment(flow, settings(control_points=0), ACCESS, ks=0.1)
    assert any("no check points on stable ground" in text for text in plan["warnings"]) and plan["summary"]["check_limit"] is None
    assert not any(row["kind"] == "check" for row in plan["timeline"])


def test_deep_bed_is_named_or_sampled_from_a_boat(flow):
    by_hand = plan_sediment(flow, settings(count_depth=0.84), ACCESS, ks=0.1)
    assert by_hand["summary"]["out_of_hand"] > 0.3 and any("to be sampled by hand" in text for text in by_hand["warnings"])
    boat = plan_sediment(flow, settings(count_depth=0.84, boat_samples=3), ACCESS, ks=0.1)
    deep = [p for p in boat["points"] if p["reach"] == "boat"]
    assert len(deep) == 3 and all(      # never the shallow margin of the far bank, which is out of reach as well
        p["method"] == "grab sampler from a boat" and p["depth"] >= 0.84 and not p["start"] for p in deep)
    assert boat["summary"]["grain_samples"] == by_hand["summary"]["grain_samples"] + 3 == 14      # 11 of the 12 places fit
    assert any(re.fullmatch(r"only \d of \d places fit into the bed with strong current that can be sampled by hand", text) for text in boat["warnings"])
    assert not any("to be sampled by hand" in text for text in boat["warnings"])


def test_a_kind_of_riverbed_that_is_deep_everywhere_is_sampled_from_a_boat(flow):
    plan = plan_sediment(flow, settings(), ACCESS, ks=0.1)                  # 0.6 m: the whole strong current is deeper
    assert {p["current"] for p in of(plan, GRAINS) if p["reach"] == "boat"} == {"strong current"}
    assert any("the bed with strong current is nowhere in water at most 0.6 m deep" in text for text in plan["warnings"]) and not any("to be sampled by hand" in text for text in plan["warnings"])


def test_a_gravel_bar_out_of_reach_is_named(flow, walkable):
    wide = replace(flow, depth=np.maximum(flow.depth - 0.35, 0.0), _cache={})          # at low water, wide margins fall dry
    access = (X0 + 60.0, Y0 + 9.0)
    plan = plan_sediment(wide, settings(), access, ks=0.1)
    assert any("draw it as a walkable area" in text for text in plan["warnings"])
    import shapely

    drawn = plan_sediment(wide, settings(), access, walkable=shapely.box(X0, Y0, X0 + 200.0, Y0 + 60.0), ks=0.1)
    assert not any("draw it as a walkable area" in text for text in drawn["warnings"]) and drawn["summary"]["photos"] > plan["summary"]["photos"]


def test_a_zone_without_a_sample_is_named(flow):
    plan = plan_sediment(replace(flow, zone=1 + np.clip((flow.x - X0) // 25.0, 0, 7).astype(int), _cache={}), settings(samples=4), ACCESS, ks=0.1)
    assert any("no grain size is determined in roughness zones" in text for text in plan["warnings"])


def test_without_an_access_point_the_places_stand_without_a_walk(flow):
    plan = plan_sediment(flow, settings(), None, ks=0.1)
    assert len(of(plan, GRAINS)) == 12 and not plan["paths"] and not plan["timeline"] and plan["summary"]["days"] == 0
    assert any("no access point is set" in text for text in plan["warnings"])


def test_a_result_without_water_plans_nothing(flow):
    plan = plan_sediment(replace(flow, depth=np.zeros(len(flow.x)), _cache={}), settings(), ACCESS, ks=0.1)
    assert plan["points"] == [] and plan["warnings"]


def test_impossible_settings_are_named():
    text = "; ".join(settings(second_survey="later", samples=0, fine_largest_grain=500, dgps_accuracy=0, smallest_change=0).problems())
    for part in ("'points', 'dem', 'fines' or 'none'", "at least one place", "between 0 and 128 mm", "accuracy of the DGPS", "change of the bed elevation"):
        assert part in text


# -- with the case --------------------------------------------------------------------


def test_the_plan_asks_for_the_survey_a_process_needs(tmp_path):
    from axqua.config import load_config
    from axqua.survey import planner

    cfg = load_config(survey_case.write_case(tmp_path))
    assert planner._of_the_processes(cfg, SurveySettings()) == []
    cfg.heat.enabled = cfg.fine_sediment.enabled = True
    notes = planner._of_the_processes(cfg, SurveySettings())
    assert len(notes) == 2 and "Water temperature" in notes[0] and "Riverbed sediment" in notes[1]
    field = SimpleNamespace(**{**vars(cfg), "hydrology_mode": True})            # a field has no riverbed
    assert [("Riverbed" in text) for text in planner._of_the_processes(field, SurveySettings())] == [False]
    both = SurveySettings.from_dict({"kinds": ["temperature", "sediment"]})
    assert ["stays in place" in text for text in planner._of_the_processes(cfg, both)] == [True]
    both.sediment.second_survey = "fines"
    assert planner._of_the_processes(cfg, both) == []


def test_the_constants_of_the_map_know_every_method():
    from axqua.survey.output import SEDIMENT_MARKERS

    assert {sediment.PHOTO, sediment.COUNT, sediment.CHECKED, "boat", FINES, ELEVATION} == set(SEDIMENT_MARKERS)
