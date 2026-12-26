"""How much habitat a river offers at a discharge, and how that changes with the discharge.

The suitability of the depth, the velocity and, where the case knows it, the grain of the bed is combined at every node of the mesh; the areas the nodes stand for add up to the habitat of the reach. The method is that of River Architect 2.10.0 (``sharc.py``, BSD-3-Clause; Schwindt et al. 2020, doi 10.1016/j.softx.2020.100438), on the mesh of the model instead of on rasters. The comparison of two flow regimes and its grades follow the report on hydropeaking measures for the Swiss Federal Office for the Environment (Tonolla, Ed., 2023, chapter 6).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from axqua.core.errors import ConfigError
from axqua.ecohydraulics.fish import Stage
from axqua.survey.field import FlowField
from axqua.survey.sediment import node_areas

COMBINATIONS = ("geometric mean", "product", "minimum")

GRADES = ("very good", "good", "moderate", "unsatisfactory", "bad")
#: Loss of suitable area [%] at which the next grade begins (Tonolla 2023, Table 4, for brown trout: a proposal, and for adults the values of the Swiss guideline of 2017).
LOSS_LIMITS = {"larval": (20.0, 40.0, 60.0, 70.0), "juvenile": (20.0, 40.0, 50.0, 60.0), "adult": (10.0, 20.0, 30.0, 50.0)}


def suitability(stage: Stage, flow: FlowField, *, grain: np.ndarray | None = None, combine: str = "geometric mean") -> np.ndarray:
    """Suitability (0 to 1) of every node for *stage*; zero where it is dry. *grain* is the grain size of the bed [mm] per node, NaN where unknown: there the grain is left out."""
    if combine not in COMBINATIONS:
        raise ConfigError(f"{combine!r} is no way of combining suitabilities", subject="ecohydraulics.combine", remedy="Choose " + ", ".join(COMBINATIONS) + ".")
    parts = []
    if stage.depth is not None:
        parts.append(stage.depth(flow.depth))
    if stage.velocity is not None:
        parts.append(stage.velocity(flow.speed))
    if stage.grain is not None and grain is not None:
        known = np.isfinite(grain)
        parts.append(np.where(known, stage.grain(np.where(known, grain, 0.0)), np.nan))
    stack = np.array(parts)
    counted = np.isfinite(stack)
    if combine == "minimum":
        out = np.where(counted, stack, 1.0).min(axis=0)
    else:
        out = np.where(counted, stack, 1.0).prod(axis=0)
        if combine == "geometric mean":
            out = out ** (1.0 / counted.sum(axis=0))
    return np.where(flow.wet, out, 0.0)


@dataclass
class HabitatCurve:
    """The habitat of one lifestage over the discharge. Areas in m2, in the order of the discharges."""

    stage: Stage
    discharge: np.ndarray
    wetted: np.ndarray
    #: Sum of area times suitability: the weighted usable area.
    weighted: np.ndarray
    #: Area with a suitability of at least the threshold.
    suitable: np.ndarray
    threshold: float = 0.5
    maps: dict[float, np.ndarray] = field(default_factory=dict, repr=False)
    #: The area [m2] of every node that is evaluated.
    areas: np.ndarray | None = field(default=None, repr=False)

    def lasting(self, low: float, high: float) -> float:
        """The area [m2] that is suitable at every simulated discharge from *low* to *high* at the same place; NaN where fewer than two of them were simulated."""
        within = [q for q in self.maps if low * (1 - 1e-6) <= q <= high * (1 + 1e-6)]
        if self.areas is None or len(within) < 2:
            return float("nan")
        return float(self.areas[np.all([self.maps[q] >= max(self.threshold, 1e-9) for q in within], axis=0)].sum())

    def at(self, discharge, what: str = "suitable") -> np.ndarray:
        """The habitat at any *discharge* within the simulated range, linear between the simulated ones; NaN outside."""
        return np.interp(np.asarray(discharge, dtype=float), self.discharge, getattr(self, what), left=np.nan, right=np.nan)

    @property
    def best(self) -> float:
        """The simulated discharge [m3/s] with the largest weighted usable area."""
        return float(self.discharge[int(np.argmax(self.weighted))])


def curve(stage: Stage, flows: dict[float, FlowField], *, grain: np.ndarray | None = None, combine: str = "geometric mean", threshold: float = 0.5, inside: np.ndarray | None = None) -> HabitatCurve:
    """The habitat of *stage* in every one of the *flows* (``discharge -> flow``). *inside* limits the evaluation to a part of the nodes."""
    if not flows:
        raise ConfigError("there is no result to evaluate", subject="ecohydraulics.discharges")
    discharges = sorted(flows)
    keep = np.ones(len(flows[discharges[0]].x), dtype=bool) if inside is None else np.asarray(inside, dtype=bool)
    wetted, weighted, suitable, maps = [], [], [], {}
    for q in discharges:
        flow = flows[q]
        area = np.where(keep, node_areas(flow), 0.0)
        index = suitability(stage, flow, grain=grain, combine=combine)
        wetted.append(area[flow.wet].sum())
        weighted.append((area * index).sum())
        suitable.append(area[index >= max(threshold, 1e-9)].sum())
        maps[q] = np.where(keep, index, 0.0)
    return HabitatCurve(stage, np.array(discharges, dtype=float), np.array(wetted), np.array(weighted), np.array(suitable), threshold, maps, np.where(keep, node_areas(flows[discharges[0]]), 0.0))


@dataclass(frozen=True)
class RegimeChange:
    """The habitat under the present flow regime against a reference (Tonolla 2023, chapter 6, steps 5 to 9): compared is the smaller of the areas at the low and at the high discharge of each. *loss* is in percent, negative for a gain.

    The method looks at the two ends only. *between* is the smallest area on the way from the low to the high discharge of the present regime, at the discharge *between_at*: where it is smaller than both ends, the comparison can be too favorable. *lasting_reference* and *lasting_present* are the areas that stay suitable at the same place at all simulated discharges of the regime, which eggs and fry depend on (aXqua's own numbers, without a grade).
    """

    stage: str
    reference: float
    present: float
    loss: float
    grade: str
    limiting: str
    between: float = float("nan")
    between_at: float = float("nan")
    lasting_reference: float = float("nan")
    lasting_present: float = float("nan")

    @property
    def dips(self) -> bool:
        """Whether the area between the two discharges is clearly smaller than at both of them."""
        return self.between < 0.95 * self.present


def grade(value: float, limits) -> str:
    """The grade of *value*, where every one of the *limits* begins the next one."""
    return GRADES[int(np.searchsorted(np.asarray(limits, dtype=float), value, side="right"))]


def loss_of(before: float, after: float) -> float:
    """The loss [%] from *before* to *after*, negative for a gain; NaN where there was nothing before."""
    return 100.0 * (before - after) / before if before > 0 else float("nan")


def compare_regimes(habitat: HabitatCurve, reference: tuple[float, float], present: tuple[float, float]) -> RegimeChange:
    """What the *present* regime ``(low, high)`` [m3/s] leaves of the habitat of the *reference* regime."""
    areas = {}
    for name, regime in (("reference", reference), ("present", present)):
        values = habitat.at(np.array(sorted(regime)))
        if not np.isfinite(values).all():
            low, high = habitat.discharge[[0, -1]]
            raise ConfigError(f"the {name} discharges {min(regime):g} and {max(regime):g} m3/s are not within the simulated range of {low:g} to {high:g} m3/s", subject="ecohydraulics.discharges", remedy="Add the missing discharges to the series and run it again.")
        areas[name] = values
    before, after = areas["reference"].min(), areas["present"].min()
    loss = loss_of(before, after)
    limits = LOSS_LIMITS.get(habitat.stage.grade)
    passed = (habitat.discharge >= min(present)) & (habitat.discharge <= max(present))
    between, at = min(zip(habitat.suitable[passed], habitat.discharge[passed]), default=(float("nan"), float("nan")))
    return RegimeChange(habitat.stage.key, float(before), float(after), float(loss), grade(loss, limits) if limits and np.isfinite(loss) else "", "low" if areas["present"][0] <= areas["present"][1] else "high",
                        float(between), float(at), habitat.lasting(min(reference), max(reference)), habitat.lasting(min(present), max(present)))


@dataclass(frozen=True)
class Season:
    """The habitat on the days of a season: mean and the 10, 50 and 90 % quantiles [m2], the number of days, and the share of days outside of the simulated discharges, which are not counted."""

    stage: str
    days: int
    outside: float
    mean: float
    low: float
    median: float
    high: float


def in_season(dates, start: str | None, end: str | None) -> np.ndarray:
    """Whether each of the pandas *dates* is within the season ``MM-DD`` to ``MM-DD``, which may include the turn of the year."""
    day = dates.dt.strftime("%m-%d")
    if not start or not end:
        return np.ones(len(dates), dtype=bool)
    inside = (day >= start) & (day <= end) if start <= end else (day >= start) | (day <= end)
    return inside.to_numpy()


def over_season(habitat: HabitatCurve, dates, discharge, start: str | None = None, end: str | None = None) -> Season:
    """The habitat of every day of a discharge record in the season. River Architect weighs the areas with the flow duration curve; the mean over the days is the same integral without its steps."""
    values = np.asarray(discharge, dtype=float)[in_season(dates, start, end)]
    values = values[np.isfinite(values)]
    if not len(values):
        raise ConfigError("the discharge record has no day in this season", subject="ecohydraulics.flow_record")
    area = habitat.at(values, "weighted")
    known = area[np.isfinite(area)]
    if not len(known):
        raise ConfigError(f"no day of the record lies within the simulated discharges ({habitat.discharge[0]:g} to {habitat.discharge[-1]:g} m3/s)", subject="ecohydraulics.discharges")
    low, median, high = np.quantile(known, (0.1, 0.5, 0.9))
    return Season(habitat.stage.key, len(values), 1.0 - len(known) / len(values), float(known.mean()), float(low), float(median), float(high))


__all__ = ["COMBINATIONS", "GRADES", "HabitatCurve", "LOSS_LIMITS", "RegimeChange", "Season", "compare_regimes", "curve", "grade", "in_season", "loss_of", "over_season", "suitability"]
