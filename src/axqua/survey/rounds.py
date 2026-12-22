"""One person's walk over the places of a survey: the shortest round from and back to the access point, with its timetable, breaks and walk lines.

The survey of the water temperature and the one of the riverbed sediment both visit a list of places one after the other and differ only in what is done there. The wading survey with several surveyors and a DGPS rover has its own plan in :mod:`axqua.survey.ground`.
"""

from __future__ import annotations

import numpy as np

from axqua.survey import walk
from axqua.survey.schedule import fmt_clock
from axqua.survey.settings import SurveySettings

_NAMES = {"start": "Start at the access point", "break": "Break", "long break": "Long break", "end": "Back at the access point", "return": "Walk back to the access point"}


def plan_round(grid, sites, walked, service, settings: SurveySettings, sun, warnings: list, *, survey: str, name, doing, first=(), router=None) -> dict:
    """The round over *sites* (site 0 is the access point).

    *walked* says for every site after the first whether it is reached on foot, *service* is the time at every site in seconds. ``name(position, site)`` gives the label of a site by its place in the round, ``doing(site)`` what is done there, and the sites of *first* come before all others. Without a *grid* (no access point) the sites keep their order and nothing is walked. A *router* that answers like :class:`axqua.survey.walk.Router` for *sites* takes the place of the walk on the grid, such as the straight lines across the fields of a catchment.

    Returns ``{"order", "events", "when" (site -> its event), "paths", "marks" (the breaks), "timeline"}``.
    """
    from axqua.survey.ground import CHANGE, timetable

    order = list(range(1, len(sites)))
    out = {"order": order, "events": [], "when": {}, "paths": [], "marks": [], "timeline": []}
    if grid is None and router is None:
        return out
    router = router if router is not None else walk.Router(grid, sites)
    ok = router.reachable()
    # a point that needs a boat is not walked to: the router would lead to the nearest water that can be waded
    walkable = [i for i in order if ok[i] and walked[i - 1]]
    ahead = [i for i in first if i in walkable]
    on_round = ahead + walk.order_sites(router.seconds, [i for i in walkable if i not in ahead])
    order = on_round + [i for i in order if i not in walkable]
    events = timetable(router, on_round, np.asarray(service, dtype=float), settings, sun, 1, warnings)
    label = {site: name(position, site) for position, site in enumerate(order, start=1)}
    place = lambda site: "access" if site == 0 else label[site]  # noqa: E731
    for event in events:
        if event["kind"] == "measure":
            out["when"][event["site"]] = event
        if event["kind"] in ("walk", "return"):
            for path in router.path_rows(event["from"], event["site"], event["start"], who=survey, number=1, day=event["day"] + 1, order=event["order"], kind=event["kind"]):
                out["paths"].append({**path, "from": place(path["from"]), "to": place(path["to"])})
        if event["kind"] in ("break", "long break"):
            out["marks"].append({"kind": event["kind"], "survey": survey, "day": event["day"] + 1, "at": place(event["site"]), "start": fmt_clock(event["start"]), "end": fmt_clock(event["end"]), "minutes": round(event["end"] - event["start"], 1), "x": sites[event["site"]][0], "y": sites[event["site"]][1]})
    for event in sorted(events, key=lambda e: (e["day"], e["start"], e["end"])):
        by_road = event.get("by_road", 0.0)
        if event["kind"] == "walk" and not by_road:
            continue
        what = CHANGE if event["kind"] == "walk" else (f"{doing(event['site'])} {label[event['site']]}".strip() if event["kind"] == "measure" else _NAMES[event["kind"]])
        out["timeline"].append({"day": event["day"] + 1, "start": fmt_clock(event["start"]), "end": fmt_clock(event["end"]), "what": what, "kind": "transfer" if event["kind"] == "walk" else event["kind"]})
    out.update(order=order, events=events)
    return out


def round_numbers(found: dict) -> dict:
    """Days, times and distances of a round of :func:`plan_round`, as the summary of a plan has them."""
    events = found["events"]
    total = lambda kinds: float(sum(e["end"] - e["start"] for e in events if e["kind"] in kinds))  # noqa: E731
    road = float(sum(e.get("by_road", 0.0) for e in events))
    return {
        "days": (max(e["day"] for e in events) + 1) if events else 0,
        "start": fmt_clock(min(e["start"] for e in events)) if events else "", "end": fmt_clock(max(events, key=lambda e: (e["day"], e["end"]))["end"]) if events else "",   # the end of the last day
        "walking_minutes": round(total(("walk", "return")) - road, 1), "road_minutes": round(road, 1), "bank_changes": sum(bool(e.get("by_road")) for e in events),
        "working_minutes": round(total(("measure",)), 1), "break_minutes": round(total(("break", "long break")), 1),
        "walk_length": round(sum(p["length"] for p in found["paths"] if p["kind"] != "road")),
    }


def clock_of(event: dict | None) -> dict:
    """The columns ``day``, ``start`` and ``end`` of a point by its event, empty for a point that is not on the round."""
    return {"day": event["day"] + 1 if event else 0, "start": fmt_clock(event["start"]) if event else "", "end": fmt_clock(event["end"]) if event else ""}


__all__ = ["clock_of", "plan_round", "round_numbers"]
