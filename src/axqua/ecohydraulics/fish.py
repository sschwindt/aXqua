"""What fish need: suitable depths, velocities and grains, and how long they can swim against the water.

Every value was read in the source named beside it. Where a source gives a range and no curve, the range counts as suitable (1) and everything else as unsuitable (0), and :attr:`Stage.kind` says so. Own values are read from a table (:func:`read_table`), or from the workbook ``Fish.xlsx`` of River Architect (:func:`read_workbook`).

The method (suitability curves, the layout of the workbook) is that of River Architect 2.10.0 (``sharc.py``, BSD-3-Clause, River Architect Development Team; Schwindt et al. 2020, doi 10.1016/j.softx.2020.100438). River Architect takes the numbers of the workbook as they are; aXqua computes in meters, so it converts a workbook in U.S. customary units.
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from axqua.core.errors import ConfigError

FOOT = 0.3048
GRAVITY = 9.81
#: What a suitability curve can be about, with its unit.
QUANTITIES = {"depth": "m", "velocity": "m/s", "grain": "mm"}
#: The lifestages for which the Swiss methods grade a loss of habitat and the falling rate of the water.
CLASSES = ("larval", "juvenile", "adult")


@dataclass(frozen=True)
class Curve:
    """Suitability (0 to 1) over a quantity, linear between its points. Beyond the last point the suitability is that of the last point, before the first that of the first."""

    points: tuple[tuple[float, float], ...]

    def __call__(self, values) -> np.ndarray:
        x, y = np.asarray(self.points, dtype=float).T
        return np.interp(np.asarray(values, dtype=float), x, y)


@dataclass(frozen=True)
class Range:
    """Suitable from *low* to *high*, unsuitable elsewhere."""

    low: float = 0.0
    high: float = math.inf

    def __call__(self, values) -> np.ndarray:
        values = np.asarray(values, dtype=float)
        return ((values >= self.low) & (values <= self.high)).astype(float)


@dataclass(frozen=True)
class Stage:
    """A lifestage of a species with what it needs. *grade* names the class of :data:`CLASSES` whose Swiss grades apply."""

    species: str
    name: str
    source: str
    depth: Curve | Range | None = None
    velocity: Curve | Range | None = None
    grain: Curve | Range | None = None
    grade: str = ""

    @property
    def key(self) -> str:
        return f"{self.species}/{self.name}"

    @property
    def kind(self) -> str:
        return "range" if any(isinstance(c, Range) for c in (self.depth, self.velocity, self.grain)) else "curve"

    def __post_init__(self) -> None:
        if self.depth is None and self.velocity is None:
            raise ConfigError(f"{self.key} has neither a depth nor a velocity", subject=self.key)

    def as_dict(self) -> dict:
        def show(curve):
            if curve is None:
                return None
            if isinstance(curve, Range):
                return {"low": curve.low, "high": None if math.isinf(curve.high) else curve.high}
            return {"points": [list(p) for p in curve.points]}

        return {"key": self.key, "species": self.species, "stage": self.name, "kind": self.kind, "grade": self.grade, "source": self.source, **{q: show(getattr(self, q)) for q in QUANTITIES}}


def _curve(scale: float, *points: tuple[float, float]) -> Curve:
    return Curve(tuple((round(x * scale, 4), y) for x, y in points))


_FWS = "Raleigh, Zuckerman and Nelson (1986), U.S. Fish and Wildlife Service, Biological Report 82(10.124), Figures 2 to 5, mean velocity of the water column"
_BAFU = "Tonolla (Ed., 2023), report on hydropeaking measures for the Swiss Federal Office for the Environment, Table 5"
_AIN = "Mallet et al. (2000), doi 10.1111/j.1095-8649.2000.tb02145.x, optimal ranges in the Ain"
_NASE = "Ovidio and Nzau Matondo (2024), doi 10.3390/su16146007, Table 2"
_INCH = 25.4

#: The lifestages aXqua brings along. The curves of the U.S. Fish and Wildlife Service are converted from feet.
STAGES: tuple[Stage, ...] = (
    Stage("brown trout", "spawning", _FWS,
          _curve(FOOT, (0, 0), (0.2, 0), (0.8, 1), (100, 1)),
          _curve(FOOT, (0, 0), (0.3, 0), (0.7, 1), (1.7, 1), (3.9, 0)),
          _curve(_INCH, (0, 0), (0.1, 0), (0.25, 1), (3.0, 1), (3.4, 0))),
    Stage("brown trout", "fry", _FWS,
          _curve(FOOT, (0, 0), (0.66, 0.19), (1.31, 1), (1.61, 1), (2.3, 0.82), (4.6, 0)),
          _curve(FOOT, (0, 0), (0.1, 0.38), (0.6, 1), (0.9, 0.94), (1.2, 0.47), (2.9, 0)), grade="larval"),
    Stage("brown trout", "juvenile", _FWS,
          _curve(FOOT, (0, 0), (0.5, 0.12), (1, 0.61), (2, 0.84), (3, 1), (4, 0.27), (7, 0.24), (8, 0.08)),
          _curve(FOOT, (0, 0.58), (0.1, 0.88), (0.5, 1), (1, 0.92), (1.5, 0.70), (2, 0.26), (3.5, 0.05), (4.3, 0)), grade="juvenile"),
    Stage("brown trout", "adult", _FWS,
          _curve(FOOT, (0, 0), (1.6, 0.87), (2, 0.95), (2.6, 1), (3.6, 0.84), (4, 0.45), (5, 0.30), (7, 0.21)),
          _curve(FOOT, (0, 0.21), (0.1, 0.70), (0.5, 1), (1, 0.69), (1.5, 0.50), (2.4, 0.20), (3.1, 0.03), (5, 0.03), (6, 0)), grade="adult"),
    Stage("brown trout (Swiss ranges)", "larval", _BAFU, Range(0.02, 0.30), Range(0.0, 0.30), grade="larval"),
    Stage("brown trout (Swiss ranges)", "juvenile", _BAFU, Range(0.10, 0.70), Range(0.05, 0.30), grade="juvenile"),
    Stage("brown trout (Swiss ranges)", "adult", _BAFU, Range(0.20), Range(0.0, 0.60), grade="adult"),
    Stage("grayling", "spawning", "Nykänen and Huusko (2002), doi 10.1111/j.1095-8649.2002.tb01730.x, optimal ranges", Range(0.30, 0.40), Range(0.50, 0.60), Range(16, 32)),
    Stage("grayling", "larval", "Nykänen and Huusko (2003), doi 10.1034/j.1600-0633.2003.00013.x, larvae of 17 to 21 mm", Range(0.10, 0.30), Range(0.0, 0.10), grade="larval"),
    Stage("grayling", "0+", _AIN, Range(0.50, 0.60), Range(0.70, 1.10), Range(0.5, 16), grade="juvenile"),
    Stage("grayling", "1+", _AIN, Range(0.80, 1.20), Range(0.70, 1.10), Range(0.5, 16), grade="juvenile"),
    Stage("grayling", "adult", _AIN, Range(1.00, 1.40), Range(0.70, 1.10), Range(0.5, 16), grade="adult"),
    Stage("nase", "spawning", _NASE, Range(0.15, 0.50), Range(0.70, 1.10), Range(27, 100)),
    Stage("nase", "larval", _NASE, None, Range(0.01, 0.10), grade="larval"),
)


# --------------------------------------------------------------------------- #
# own values
# --------------------------------------------------------------------------- #

COLUMNS = ("species", "lifestage", "quantity", "value", "suitability")


def _stage(species: str, name: str, source: str, rows: dict[str, list[tuple[float, float]]], where: str) -> Stage:
    curves = {}
    for quantity, points in rows.items():
        points = sorted(points, key=lambda p: p[0])
        if len(points) < 2:
            raise ConfigError(f"{where}: {species}/{name} has only one point for the {quantity}", subject=where, remedy="A curve needs at least two points.")
        if any(not 0.0 <= y <= 1.0 for _, y in points):
            raise ConfigError(f"{where}: a suitability of {species}/{name} is not between 0 and 1", subject=where)
        curves[quantity] = Curve(tuple(points))
    grade = name.strip().lower()
    return Stage(species, name, source, grade={"fry": "larval", "larvae": "larval"}.get(grade, grade if grade in CLASSES else ""), **curves)


def read_table(path: Path) -> list[Stage]:
    """The lifestages of a CSV table with the columns :data:`COLUMNS`, one row per point of a curve: depth in m, velocity in m/s, grain in mm. A column ``source`` is taken over."""
    path = Path(path)
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:                          # the plain CSV of Excel in Western Europe
        text = raw.decode("cp1252", errors="replace")
    delimiter = ";" if text.split("\n", 1)[0].count(";") > text.split("\n", 1)[0].count(",") else ","
    lines = list(csv.DictReader(text.splitlines(), delimiter=delimiter))
    header = {str(name).strip().lower(): name for name in (lines[0] if lines else {}) if name}
    missing = [name for name in COLUMNS if name not in header]
    if missing:
        raise ConfigError(f"{path.name} has no column {', '.join(missing)}", subject=str(path), remedy="Its columns are " + ", ".join(COLUMNS) + ", with one row per point of a curve.")
    found: dict[tuple[str, str], dict[str, list]] = {}
    sources: dict[tuple[str, str], str] = {}
    for number, line in enumerate(lines, start=2):
        if not any(str(value or "").strip() for value in line.values()):
            continue
        species, name, quantity = (str(line[header[c]] or "").strip() for c in COLUMNS[:3])
        quantity = quantity.lower()
        if quantity not in QUANTITIES:
            raise ConfigError(f"{path.name}, line {number}: {quantity!r} is no quantity", subject=str(path), remedy="Use " + ", ".join(f"{q} ({u})" for q, u in QUANTITIES.items()) + ".")
        try:
            point = tuple(float(str(line[header[c]]).strip().replace(",", ".")) for c in COLUMNS[3:])
        except ValueError:
            raise ConfigError(f"{path.name}, line {number}: value and suitability have to be numbers", subject=str(path)) from None
        found.setdefault((species, name), {}).setdefault(quantity, []).append(point)
        if "source" in header and str(line[header["source"]] or "").strip():
            sources[(species, name)] = str(line[header["source"]]).strip()
    return [_stage(species, name, sources.get((species, name), path.name), rows, path.name) for (species, name), rows in found.items()]


#: Layout of River Architect's ``Fish.xlsx``: blocks of eight columns from column C, four lifestages of two columns each.
_FIRST, _BLOCK, _OFFSETS = 3, 8, (0, 2, 4, 6)
_ROWS = {"velocity": 9, "depth": 38, "grain": 72}


def read_workbook(path: Path) -> list[Stage]:
    """The lifestages of a ``Fish.xlsx`` in the layout of River Architect, converted to meters where its cell C1 says U.S. customary."""
    import warnings

    import openpyxl

    path = Path(path)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")                 # the list of units in a cell is of no use here
        sheet = openpyxl.load_workbook(path, data_only=True).worksheets[0]
    units = str(sheet.cell(1, 3).value or "").lower()
    if "customary" in units:
        scale = FOOT
    elif "si" in units.split() or "metric" in units or units.startswith("si"):
        scale = 1.0
    else:
        raise ConfigError(f"{path.name} does not say in its cell C1 whether its values are SI (metric) or U.S. customary", subject=str(path), remedy="Use the workbook Fish.xlsx of River Architect, or a CSV table with the columns " + ", ".join(COLUMNS) + ".")
    stages = []
    for column in range(_FIRST, sheet.max_column + 1, _BLOCK):
        species = sheet.cell(2, column).value
        for offset in _OFFSETS if species else ():
            name = sheet.cell(5, column + offset).value
            rows: dict[str, list] = {}
            for quantity, row in _ROWS.items():
                while row <= sheet.max_row:
                    x, y = sheet.cell(row, column + offset).value, sheet.cell(row, column + offset + 1).value
                    if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
                        break
                    rows.setdefault(quantity, []).append((x * scale * (1000.0 if quantity == "grain" else 1.0), float(y)))
                    row += 1
            rows = {quantity: points for quantity, points in rows.items() if len(points) > 1}
            for points in rows.values():                # River Architect: unsuitable beyond the last point
                last = max(points)
                if last[1] > 0.0:
                    points.append((last[0] * 1.0001, 0.0))
            if name and ("depth" in rows or "velocity" in rows):
                stages.append(_stage(str(species).strip(), str(name).strip(), f"{path.name} (River Architect)", rows, path.name))
    if not stages:
        raise ConfigError(f"{path.name} has no suitability curve where River Architect keeps them", subject=str(path))
    return stages


def available(table: Path | None = None) -> dict[str, Stage]:
    """All lifestages by their key ``species/lifestage``; those of the user's *table* come first and replace aXqua's own of the same name."""
    own = [] if table is None else (read_workbook if Path(table).suffix.lower() in (".xlsx", ".xlsm") else read_table)(Path(table))
    stages = {stage.key.lower(): stage for stage in own}
    for stage in STAGES:
        stages.setdefault(stage.key.lower(), stage)
    return stages


def choose(names, table: Path | None = None) -> list[Stage]:
    """The lifestages called *names*: ``species/lifestage``, or a species for all of its lifestages."""
    stages = available(table)
    chosen: list[Stage] = []
    for name in names:
        wanted = " ".join(str(name).split()).lower()
        hits = [stages[wanted]] if wanted in stages else [s for s in stages.values() if s.species.lower() == wanted]
        if not hits:
            raise ConfigError(f"there are no habitat values for {name!r}", subject="ecohydraulics.species", remedy="Choose among " + ", ".join(s.key for s in stages.values()) + ", or enter a table with your own values.")
        chosen += [s for s in hits if s not in chosen]
    return chosen


# --------------------------------------------------------------------------- #
# swimming
# --------------------------------------------------------------------------- #

#: Katopodis and Gervais (2016), DFO Canadian Science Advisory Secretariat, Research Document 2016/002, Tables 3a and 3b: ``U/sqrt(g l) = k (t / sqrt(l/g))**b``. k for the speed that 50, 75 and 95 % of the fish hold for the time t; valid from 3 seconds to 30 minutes.
FATIGUE = {
    "salmon and walleye": (-0.250, {50: 4.004, 75: 2.719, 95: 2.070}),
    "pike": (-0.329, {50: 3.811, 75: 2.935, 95: 2.437}),
    "eel": (-0.367, {50: 3.722, 75: 2.735, 95: 2.201}),
    "sturgeon": (-0.130, {50: 0.756, 75: 0.635, 95: 0.562}),
    "herring": (-0.402, {50: 10.119, 75: 8.895, 95: 8.123}),
    "catfish and sunfish": (-0.202, {50: 2.176, 75: 1.696, 95: 1.424}),
}
SHORTEST, LONGEST = 3.0, 1800.0
#: Resting: where the water is slower than this share of the speed the fish holds for 30 minutes, it recovers. An assumption of aXqua; the report has no test of the recovery.
REST_SHARE = 0.5

#: species -> group of :data:`FATIGUE`, body height and width as a share of the length. The groups are those of the report (barbel, chub, bream and grayling are part of the salmon and walleye group); the sizes are Table 3 of the Austrian guideline (Leitfaden zum Bau von Fischaufstiegshilfen, 2021), the largest share of the lengths listed.
SWIMMERS = {
    "brown trout": ("salmon and walleye", 0.20, 0.12),
    "grayling": ("salmon and walleye", 0.225, 0.125),
    "nase": ("salmon and walleye", 0.185, 0.12),
    "barbel": ("salmon and walleye", 0.185, 0.135),
    "chub": ("salmon and walleye", 0.22, 0.125),
    "bream": ("salmon and walleye", 0.30, 0.10),
    "huchen": ("salmon and walleye", 0.165, 0.135),
    "pike": ("pike", 0.135, 0.10),
}
#: Depth a fish needs to pass, in body heights, and never less than this [m] (Austrian guideline, section 4.2.3.1, after DWA-M 509).
DEPTH_HEIGHTS, SMALLEST_DEPTH = 2.5, 0.20

#: Fish region -> minimum depth [m], and the highest velocity [m/s] in a passage shorter than 5 m, of 5 to 10 m, and longer (Saxon State Office for Environment, Agriculture and Geology, 12/2014, after DWA-M 509).
REGIONS = {
    "upper trout region": (0.21, (2.0, 1.7, 1.1)),
    "lower trout region": (0.25, (1.9, 1.6, 1.1)),
    "grayling region": (0.30, (1.8, 1.5, 1.0)),
    "barbel region": (0.35, (1.6, 1.4, 0.9)),
}


#: Below the first length [m] a passage is a short one, above the second a long one.
SHORT_PASSAGE, LONG_PASSAGE = 5.0, 10.0


def allowed_velocity(region: str, length: float) -> float:
    """The highest velocity [m/s] of the *region* in a passage of this *length* [m]."""
    limits = REGIONS[region][1]
    return limits[0] if length < SHORT_PASSAGE else limits[1] if length <= LONG_PASSAGE else limits[2]


@dataclass(frozen=True)
class Swimmer:
    """A fish of a *length* [m] of a group of :data:`FATIGUE`. *share* is the percentage of the fish that reach the speeds used (50, 75 or 95)."""

    group: str
    length: float
    share: int = 75

    def __post_init__(self) -> None:
        if self.group not in FATIGUE:
            raise ConfigError(f"{self.group!r} is no group of swimmers", subject="ecohydraulics.swimmer", remedy="Its groups: " + ", ".join(FATIGUE))
        if self.share not in (50, 75, 95):
            raise ConfigError(f"a share of {self.share} % is not in the tables of the swimming tests", subject="ecohydraulics.fish_share", remedy="Choose 50, 75 or 95.")
        if not 0.02 <= self.length <= 3.0:
            raise ConfigError(f"a fish of {self.length:g} m is outside of what was tested", subject="ecohydraulics.fish_length", remedy="Enter the body length in meters, for example 0.3.")

    @property
    def exponent(self) -> float:
        return FATIGUE[self.group][0]

    @property
    def _factor(self) -> float:
        """A of ``U = A t**b`` for this length."""
        return FATIGUE[self.group][1][self.share] * math.sqrt(GRAVITY * self.length) * math.sqrt(self.length / GRAVITY) ** (-self.exponent)

    def speed(self, seconds: float) -> float:
        """The speed through the water [m/s] the fish holds for this time."""
        return self._factor * float(seconds) ** self.exponent

    def endurance(self, speed) -> np.ndarray:
        """How long [s] the fish holds this speed through the water."""
        with np.errstate(divide="ignore"):
            return (np.asarray(speed, dtype=float) / self._factor) ** (1.0 / self.exponent)

    @property
    def fastest(self) -> float:
        """The speed [m/s] held for 3 seconds, the shortest time that was tested."""
        return self.speed(SHORTEST)

    @property
    def resting(self) -> float:
        """Below this velocity [m/s] of the water, the fish recovers."""
        return REST_SHARE * self.speed(LONGEST)

    def advance(self, against, across=0.0) -> tuple[np.ndarray, np.ndarray]:
        """Best way over ground against the component *against* [m/s] of the water (negative with the water) and *across* it: the speed over ground and the speed through the water [m/s].

        The fish chooses the speed that brings it farthest before it is exhausted, the maximum of ``g U**(1/b)`` with ``U**2 = (g + against)**2 + across**2``. Without a component across this is ``U = against / (1 + b)`` as in the report, a third faster than the water for the salmon group. It is never faster than :attr:`fastest`. A speed over ground of zero or less means that it is swept away.
        """
        v, w = np.broadcast_arrays(np.asarray(against, dtype=float), np.asarray(across, dtype=float))
        p = -1.0 / self.exponent
        along = (p * v + np.sqrt((p * v) ** 2 + 4.0 * (p - 1.0) * w ** 2)) / (2.0 * (p - 1.0))
        along = np.where((v <= 0.0) & (w == 0.0), 0.0, along)
        # nobody tested a speed above that of 3 seconds: where the best one is higher, the fish sprints at that one, and gets less far
        sprint = np.hypot(along, w) > self.fastest
        along = np.where(sprint, np.sqrt(np.maximum(self.fastest ** 2 - w ** 2, 0.0)), along)
        return along - v, np.where(sprint, np.maximum(self.fastest, w), np.hypot(along, w))

    def effort(self, length, against, across=0.0) -> np.ndarray:
        """Share of its strength that the fish spends on a *length* [m]: the time it needs over the time until it is exhausted; infinite where it makes no way against the water even at the speed it holds for 3 seconds."""
        ground, speed = self.advance(against, across)
        with np.errstate(divide="ignore", invalid="ignore"):
            share = np.asarray(length, dtype=float) / ground / self.endurance(speed)
        return np.where(speed <= 0.0, 0.0, np.where((ground > 1e-9) & (speed <= self.fastest), share, np.inf))

    def distance(self, velocity: float) -> float:
        """How far [m] the fish gets against a steady *velocity* [m/s] without a rest."""
        effort = float(self.effort(1.0, velocity))
        return math.inf if effort == 0.0 else 1.0 / effort


def passage_depth(species: str, length: float) -> float:
    """The depth [m] a fish of this *species* and *length* needs to pass."""
    height = SWIMMERS[species][1] if species in SWIMMERS else max(row[1] for row in SWIMMERS.values())
    return round(max(DEPTH_HEIGHTS * height * length, SMALLEST_DEPTH), 3)


__all__ = ["CLASSES", "COLUMNS", "Curve", "FATIGUE", "QUANTITIES", "REGIONS", "Range", "STAGES", "SWIMMERS", "Stage", "Swimmer", "allowed_velocity", "available", "choose", "passage_depth", "read_table", "read_workbook"]
