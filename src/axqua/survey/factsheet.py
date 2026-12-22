"""The factsheet of a survey plan: one A4 page per kind of survey, as an OpenDocument text (``.odt``).

A factsheet is what the surveyors take to the river: the plan in numbers, the timetable with the start, the breaks and the end, daylight and weather, what is known about the mobile network and the DGPS corrections, the assumptions the times rest on, and what to mind in the field. The page is A4 with narrow margins (1.27 cm) and set in Arial 10 pt.

The file is written with the standard library, because an ``.odt`` is a zip archive of four XML files. **One page is a promise**, so the sheet counts its own lines while it is written (:attr:`Sheet.units`), breaking every paragraph and table cell with the character widths of Arial (:func:`wrapped_lines`), and :func:`write_factsheet` leaves out the least important content, step by step, until the page holds it: first the single steps of the timetable (the layers of ``survey-plan.gpkg`` and ``survey-plan.json`` keep every one), then the timetable shrinks to one row per surveyor and working day, then the later hints go, then all warnings but the first. ``tests/test_survey_planner.py`` converts factsheets with LibreOffice, where it is installed, and counts the pages.
"""

from __future__ import annotations

import datetime
import math
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from axqua.survey.conditions import GUST_LIMIT_DRONE
from axqua.survey.schedule import fmt_duration
from axqua.survey.settings import SurveySettings, plan_title
from axqua.survey.surface import MIN_PROFILES

#: The text width of the page [cm]: A4 with margins of 1.27 cm.
WIDTH = 21.0 - 2 * 1.27
_PT = 72.0 / 2.54
#: The height of one line of Arial 10 pt [pt], and the lines the page holds (66.9).
LINE = 11.5
PAGE_LINES = (29.7 - 2 * 1.27) * _PT / LINE
#: Lines the page is filled with at most; the rest is the reserve for a font that runs wider than Arial.
PAGE_UNITS = 64.0
#: Advance widths of Arial in 1/1000 of the font size, by character; Liberation Sans and Helvetica have the same.
_ADVANCE = dict(zip(
    " !\"#$%&'()*+,-./0123456789:;<=>?@ABCDEFGHIJKLMNOPQRSTUVWXYZ[\\]^_`abcdefghijklmnopqrstuvwxyz{|}~",
    (278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556, 1015,
     667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556, 333,
     556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584)))
_ADVANCE.update({"•": 350, "°": 400, "²": 333, "³": 333})
#: Bold Arial runs about this much wider than regular.
_BOLD = 1.08
#: The levels of detail of a factsheet: 0 holds everything, every further one leaves out more (see :func:`write_factsheet`).
LEVELS = 6
#: A timetable with more steps than this becomes one row per surveyor and working day from level 2 on.
OVERVIEW_FROM = 12

_NS = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0" '
       'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
       'xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0" xmlns:svg="urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0" '
       'xmlns:meta="urn:oasis:names:tc:opendocument:xmlns:meta:1.0" xmlns:dc="http://purl.org/dc/elements/1.1/" office:version="1.2"')
_FONTS = '<office:font-face-decls><style:font-face style:name="Arial" svg:font-family="Arial" style:font-family-generic="swiss" style:font-pitch="variable"/></office:font-face-decls>'
_MIME = "application/vnd.oasis.opendocument.text"


def text_width(text: str, *, bold: bool = False, size: float = 10.0) -> float:
    """The width of *text* in Arial [pt]. A character the table does not know counts as a wide one."""
    return sum(_ADVANCE.get(ch, 667) for ch in str(text)) * size / 1000.0 * (_BOLD if bold else 1.0)


def wrapped_lines(text: str, width: float, *, lead: str = "", bold: bool = False) -> int:
    """How many lines *text* takes in a column of *width* [pt], broken at spaces and after hyphens as a word processor does. *lead* is set bold before it."""
    space = text_width(" ", bold=bold)
    lines, used = 1, 0.0
    words = [(word, True) for word in str(lead).split()] + [(word, bold) for word in str(text).split()]
    for word, strong in words:
        pieces = [piece + "-" for piece in word.split("-")]
        pieces[-1] = pieces[-1][:-1]
        first = True
        for piece in pieces:
            if not piece:
                continue
            w = text_width(piece, bold=strong)
            gap = space if first and used > 0 else 0.0
            if used + gap + w > width and used > 0:
                lines, used, gap = lines + 1, 0.0, 0.0
            if w > width:                             # longer than the line: broken inside the word
                lines += int(w // width)
                w = w % width
            used += gap + w
            first = False
    return lines


class Sheet:
    """The page while it is written: its content, and how many lines it takes."""

    def __init__(self) -> None:
        self.body: list[str] = []
        self.auto: list[str] = []
        self.units = 0.0
        self._tables = 0

    def title(self, text: str, sub: str = "") -> None:
        self.body.append(f'<text:p text:style-name="Title">{escape(text)}</text:p>')
        self.units += 1.7
        if sub:
            self.body.append(f'<text:p text:style-name="Body">{escape(sub)}</text:p>')
            self.units += wrapped_lines(sub, WIDTH * _PT) + 0.13

    def heading(self, text: str) -> None:
        self.body.append(f'<text:p text:style-name="Heading">{escape(text)}</text:p>')
        self.units += 1.5

    def para(self, text: str, lead: str = "", style: str = "Body") -> None:
        bold = f'<text:span text:style-name="B">{escape(lead)}</text:span> ' if lead else ""
        self.body.append(f'<text:p text:style-name="{style}">{bold}{escape(text)}</text:p>')
        self.units += wrapped_lines(text, (WIDTH - (0.35 if style == "Bullet" else 0.0)) * _PT, lead=lead) + 0.13

    def bullet(self, text: str) -> None:
        self.para(text, "•", style="Bullet")

    def table(self, rows: list[list[str]], widths: list[float], *, header: list[str] | None = None, bold: tuple = ()) -> None:
        """A table of the full text width; *widths* are shares of it. Columns named in *bold* are set bold."""
        if not rows:
            return
        self._tables += 1
        name = f"T{self._tables}"
        total = float(sum(widths))
        cm = [WIDTH * w / total for w in widths]
        self.auto.append(f'<style:style style:name="{name}" style:family="table"><style:table-properties style:width="{WIDTH:.3f}cm" table:align="margins" fo:margin-top="0cm" fo:margin-bottom="0.08cm"/></style:style>')
        for i, width in enumerate(cm):
            self.auto.append(f'<style:style style:name="{name}.{i}" style:family="table-column"><style:table-column-properties style:column-width="{width:.3f}cm"/></style:style>')
        out = [f'<table:table table:name="{name}" table:style-name="{name}">']
        out += [f'<table:table-column table:style-name="{name}.{i}"/>' for i in range(len(cm))]

        def row_xml(cells, style: str, strong: tuple) -> str:
            parts = []
            for i, cell in enumerate(cells):
                text = escape(str(cell))
                if i in strong and text:
                    text = f'<text:span text:style-name="B">{text}</text:span>'
                parts.append(f'<table:table-cell table:style-name="{style}" office:value-type="string"><text:p text:style-name="Cell">{text}</text:p></table:table-cell>')
            return "<table:table-row>" + "".join(parts) + "</table:table-row>"

        for cells, style, strong in ([(header, "CellHead", tuple(range(len(cm))))] if header else []) + [(r, "CellBody", bold) for r in rows]:
            cells = list(cells) + [""] * (len(cm) - len(cells))
            out.append(row_xml(cells, style, strong))
            self.units += 0.1 + max(wrapped_lines(str(cell), (width - 0.16) * _PT - 1.0, bold=i in strong) for i, (cell, width) in enumerate(zip(cells, cm)))
        out.append("</table:table>")
        self.body.append("".join(out))
        self.units += 0.25

    # ------------------------------------------------------------------ #

    def content(self) -> str:
        auto = (
            '<style:style style:name="B" style:family="text"><style:text-properties fo:font-weight="bold"/></style:style>'
            '<style:style style:name="CellBody" style:family="table-cell"><style:table-cell-properties fo:padding-top="0.01cm" fo:padding-bottom="0.01cm" fo:padding-left="0.08cm" fo:padding-right="0.08cm" fo:border-left="none" fo:border-right="none" fo:border-top="none" fo:border-bottom="0.5pt solid #b5b5b5"/></style:style>'
            '<style:style style:name="CellHead" style:family="table-cell"><style:table-cell-properties fo:padding-top="0.01cm" fo:padding-bottom="0.01cm" fo:padding-left="0.08cm" fo:padding-right="0.08cm" fo:border-left="none" fo:border-right="none" fo:border-top="none" fo:border-bottom="0.75pt solid #000000"/></style:style>'
            + "".join(self.auto))
        return (f'<?xml version="1.0" encoding="UTF-8"?>\n<office:document-content {_NS}>{_FONTS}<office:automatic-styles>{auto}</office:automatic-styles>'
                f'<office:body><office:text>{"".join(self.body)}</office:text></office:body></office:document-content>')

    @staticmethod
    def styles() -> str:
        font = 'style:font-name="Arial" fo:font-family="Arial" style:font-family-generic="swiss" fo:font-size="10pt" fo:language="en" fo:country="US"'

        def paragraph(name: str, properties: str, text: str = "") -> str:
            return (f'<style:style style:name="{name}" style:family="paragraph" style:parent-style-name="Standard"><style:paragraph-properties {properties}/>'
                    + (f"<style:text-properties {text}/>" if text else "") + "</style:style>")

        return (
            f'<?xml version="1.0" encoding="UTF-8"?>\n<office:document-styles {_NS}>{_FONTS}<office:styles>'
            f'<style:default-style style:family="paragraph"><style:paragraph-properties fo:orphans="2" fo:widows="2" style:writing-mode="lr-tb"/><style:text-properties {font}/></style:default-style>'
            f'<style:default-style style:family="table"><style:table-properties table:border-model="collapsing"/></style:default-style>'
            f'<style:style style:name="Standard" style:family="paragraph" style:class="text"><style:paragraph-properties fo:margin-top="0cm" fo:margin-bottom="0cm" fo:line-height="100%"/><style:text-properties {font}/></style:style>'
            + paragraph("Title", 'fo:margin-top="0cm" fo:margin-bottom="0.06cm" fo:keep-with-next="always"', 'fo:font-size="13pt" fo:font-weight="bold"')
            + paragraph("Heading", 'fo:margin-top="0.16cm" fo:margin-bottom="0.04cm" fo:keep-with-next="always"', 'fo:font-weight="bold"')
            + paragraph("Body", 'fo:margin-top="0cm" fo:margin-bottom="0.05cm"')
            + paragraph("Bullet", 'fo:margin-left="0.35cm" fo:text-indent="-0.35cm" fo:margin-top="0cm" fo:margin-bottom="0.05cm"')
            + paragraph("Cell", 'fo:margin-top="0cm" fo:margin-bottom="0cm"')
            + '</office:styles><office:automatic-styles><style:page-layout style:name="pm1"><style:page-layout-properties fo:page-width="21cm" fo:page-height="29.7cm" style:print-orientation="portrait" '
              'fo:margin-top="1.27cm" fo:margin-bottom="1.27cm" fo:margin-left="1.27cm" fo:margin-right="1.27cm"/></style:page-layout></office:automatic-styles>'
              '<office:master-styles><style:master-page style:name="Standard" style:page-layout-name="pm1"/></office:master-styles></office:document-styles>')

    def save(self, path: Path, title: str = "") -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        now = datetime.datetime.now().replace(microsecond=0).isoformat()
        meta = (f'<?xml version="1.0" encoding="UTF-8"?>\n<office:document-meta {_NS}><office:meta><dc:title>{escape(title)}</dc:title>'
                f'<meta:generator>aXqua</meta:generator><meta:creation-date>{now}</meta:creation-date><dc:date>{now}</dc:date></office:meta></office:document-meta>')
        manifest = ('<?xml version="1.0" encoding="UTF-8"?>\n<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.2">'
                    f'<manifest:file-entry manifest:full-path="/" manifest:version="1.2" manifest:media-type="{_MIME}"/>'
                    + "".join(f'<manifest:file-entry manifest:full-path="{name}" manifest:media-type="text/xml"/>' for name in ("content.xml", "styles.xml", "meta.xml"))
                    + "</manifest:manifest>")
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(zipfile.ZipInfo("mimetype"), _MIME, compress_type=zipfile.ZIP_STORED)     # first and stored, as the format asks
            archive.writestr("META-INF/manifest.xml", manifest)
            archive.writestr("content.xml", self.content())
            archive.writestr("styles.xml", self.styles())
            archive.writestr("meta.xml", meta)
        return path


# --------------------------------------------------------------------------- #
# what every kind of survey shares
# --------------------------------------------------------------------------- #


def _g(value, digits: int = 2) -> str:
    """A number as short as it reads: ``1.2``, ``40``, ``0.35``."""
    try:
        return f"{round(float(value), digits):g}"
    except (TypeError, ValueError):
        return str(value)


def _count(number, noun: str) -> str:
    """``1 patch``, ``3 patches``."""
    number = int(number or 0)
    plural = noun[:-1] + "ies" if noun.endswith("y") else noun + ("es" if noun.endswith(("ch", "s", "x")) else "s")
    return f"{number} {noun if number == 1 else plural}"


def _span(row: dict, several_days: bool) -> str:
    clock = row["start"] if row["start"] == row["end"] else f"{row['start']}-{row['end']}"
    return f"D{row['day']} {clock}" if several_days else clock


_SHORT = {"pressure": "Pressure adjustment of the probe", "long break": "Long break"}
_GROUPS = {"ground": ("measure", "Verticals"), "temperature": ("measure", "Points"), "sediment": ("measure", "Places"), "soil": ("measure", "Places"), "airborne": ("hover", "Stations"), "boat": ("measure", "Stations and transects")}


def _label(kind: str, what: str) -> str:
    return what.split(":")[0].split()[-1] if kind in ("airborne", "boat") else what.split()[-1]


#: The steps of a soil survey by the first letter of their label: singular and plural.
_SOIL_STEPS = {"moisture": ("soil moisture at", "soil moisture at"), "P": ("core and test at", "cores and tests at"), "R": ("rain gauge", "rain gauges"), "Q": ("runoff station", "runoff stations"), "K": ("control point", "control points")}


def _soil_steps(rows: list[dict]) -> str:
    """What a soil survey did in a row of steps: ``Soil moisture at P01 to P28`` or ``Cores and tests at P01 to P05, runoff station Q1``."""
    groups: dict[str, list[str]] = {}
    for row in rows:
        label = row["what"].split()[-1]
        groups.setdefault("moisture" if row["what"].startswith("Soil moisture") else label[:1] if label[:1] in _SOIL_STEPS else "P", []).append(label)
    parts = []
    for key, labels in groups.items():
        one, many = _SOIL_STEPS[key]
        parts.append(f"{one} {labels[0]}" if len(labels) == 1 else f"{many} {labels[0]} and {labels[1]}" if len(labels) == 2 else f"{many} {labels[0]} to {labels[-1]}")
    text = ", ".join(parts)
    return text[:1].upper() + text[1:]


def _boat_steps(rows: list[dict]) -> str:
    """What a boat measured in a row, by the first word of each step: ``Stations S01 to S04, transect Q1`` or ``Chains C1 and C2, profiles P01 to P04``."""
    groups: dict[str, list[str]] = {}
    for row in rows:
        groups.setdefault(row["what"].split()[0].lower(), []).append(_label("boat", row["what"]))
    parts = []
    for word, labels in groups.items():
        if len(labels) == 1:
            parts.append(f"{word} {labels[0]}")
        else:
            parts.append(f"{word}s {labels[0]} and {labels[1]}" if len(labels) == 2 else f"{word}s {labels[0]} to {labels[-1]}")
    text = ", ".join(parts)
    return text[:1].upper() + text[1:]


def timetable_rows(kind: str, plan: dict, *, condensed: bool = False) -> list[tuple[str, str]]:
    """``(time, step)`` rows of the timetable. *condensed* joins the points measured in a row into one step."""
    timeline = plan.get("timeline") or []
    several_days = len({r["day"] for r in timeline}) > 1
    several = len({r.get("surveyor", 1) for r in timeline}) > 1
    merge, plural = _GROUPS.get(kind, ("", ""))
    rows: list[tuple[str, str]] = []
    run: list[dict] = []

    def who(row: dict) -> str:
        return f"S{row['surveyor']}: " if several else ""

    def flush() -> None:
        if not run:
            return
        first, last = run[0], run[-1]
        if len(run) == 1:
            rows.append((_span(first, several_days), who(first) + first["what"]))
        else:
            tail = ": hover, with the flights between" if kind == "airborne" else ", with the trips between" if kind == "boat" else ", with the walks between"
            steps = _boat_steps(run) if kind == "boat" else _soil_steps(run) if kind == "soil" else f"{plural} {_label(kind, first['what'])} to {_label(kind, last['what'])}"
            rows.append((_span({"day": first["day"], "start": first["start"], "end": last["end"]}, several_days), f"{who(first)}{steps}{tail}"))
        run.clear()

    for row in timeline:
        if condensed and row["kind"] == merge and (not run or (run[-1]["day"], run[-1].get("surveyor", 1)) == (row["day"], row.get("surveyor", 1))):
            run.append(row)
            continue
        flush()
        if condensed and row["kind"] == merge:
            run.append(row)
            continue
        rows.append((_span(row, several_days), who(row) + _SHORT.get(row["kind"], row["what"])))
    flush()
    return rows


def overview_rows(kind: str, plan: dict) -> list[list[str]]:
    """The timetable as one row per surveyor and working day: ``[who, from-to, what is measured, breaks and adjustments]``."""
    timeline = plan.get("timeline") or []
    several_days = len({r["day"] for r in timeline}) > 1
    several = len({r.get("surveyor", 1) for r in timeline}) > 1
    merge, plural = _GROUPS.get(kind, ("", "Steps"))
    groups: dict[tuple, list[dict]] = {}
    for row in timeline:
        groups.setdefault((row.get("surveyor", 1), row["day"]), []).append(row)
    out = []
    for (surveyor, day), rows in sorted(groups.items()):
        measured = [row for row in rows if row["kind"] == merge]
        if not measured:
            what = "; ".join(row["what"] for row in rows if row["kind"] not in ("start", "end", "break", "long break", "pressure", "launch", "return"))
        elif len(measured) == 1:
            what = measured[0]["what"]
        else:
            what = _boat_steps(measured) if kind == "boat" else _soil_steps(measured) if kind == "soil" else f"{plural} {_label(kind, measured[0]['what'])} to {_label(kind, measured[-1]['what'])}"
        stops = [f"{'pressure' if row['kind'] == 'pressure' else 'battery' if row['kind'] == 'battery' else 'launch' if row['kind'] == 'launch' else 'break'} {row['start']}" for row in rows if row["kind"] in ("break", "long break", "pressure", "battery", "launch")]
        who = " ".join(text for text in (f"S{surveyor}" if several else "", f"Day {day}" if several_days or not several else "") if text)
        out.append([who, f"{rows[0]['start']}-{rows[-1]['end']}", what, ", ".join(stops)])
    return out


def _timetable(sheet: Sheet, kind: str, plan: dict, level: int) -> None:
    rows = timetable_rows(kind, plan, condensed=level >= 1)
    if not rows:
        return
    sheet.heading("Timetable")
    if level >= 2 and len(rows) > OVERVIEW_FROM:     # too many steps for the page: one row per surveyor and day, never a cut list
        overview = overview_rows(kind, plan)
        if len(overview) > OVERVIEW_FROM:
            left = len(overview) - (OVERVIEW_FROM - 1)
            overview = overview[:OVERVIEW_FROM - 1] + [["", "", f"and {left} more working days (see survey-plan.json)", ""]]
        sheet.table(overview, [1.9, 2.4, 6.2, 7.96], header=["Who" if "S" in overview[0][0] else "Day", "Time", "Measures", "Stops (start)"])
        return
    if len(rows) <= 9:
        sheet.table([list(r) for r in rows], [2.6, 15.86], header=["Time", "Step"])
        return
    half = math.ceil(len(rows) / 2)
    left, right = rows[:half], rows[half:] + [("", "")] * (2 * half - len(rows))
    sheet.table([[*a, *b] for a, b in zip(left, right)], [2.5, 6.73, 2.5, 6.73], header=["Time", "Step", "Time", "Step"])


def _facts(sheet: Sheet, facts: list[tuple[str, str]]) -> None:
    facts = [(k, v) for k, v in facts if v]
    half = math.ceil(len(facts) / 2)
    left, right = facts[:half], facts[half:] + [("", "")] * (2 * half - len(facts))
    sheet.heading("The plan in numbers")
    sheet.table([[*a, *b] for a, b in zip(left, right)], [2.9, 6.33, 2.9, 6.33], bold=(0, 2))


def _days_used(plan: dict) -> int:
    return max(int((plan.get("summary") or {}).get("days") or 1), 1)


def _daylight(sheet: Sheet, plan: dict, context: dict) -> None:
    conditions, settings = context.get("conditions") or {}, context["settings"]
    days = conditions.get("days") or []
    sheet.heading("Daylight and weather")
    if not days:
        start = settings.time.start or "00:00"
        sheet.para(f"No survey day is set, so the plan has no sunrise, sunset or weather. Its clock starts at {start}" + ("" if settings.time.start else " with the first step, because no start time is set either") + f"; a working day has at most {_g(settings.time.day_hours)} h.")
        return
    for i, day in enumerate(days[:min(_days_used(plan), 3)]):
        text = f"sunrise {day.get('sunrise_text') or 'unknown'}, sunset {day.get('sunset_text') or 'unknown'}"
        if day.get("weather") or day.get("t_max") is not None:
            parts = [str(day.get("weather") or "").strip()]
            if day.get("t_min") is not None and day.get("t_max") is not None:
                parts.append(f"{_g(day['t_min'], 0)} to {_g(day['t_max'], 0)} °C")
            if day.get("precipitation") is not None:
                chance = f" (probability {_g(day['probability'], 0)} %)" if day.get("probability") is not None else ""
                parts.append(f"precipitation {_g(day['precipitation'], 1)} mm{chance}")
            if day.get("wind") is not None:
                gusts = f", gusts up to {_g(day['gusts'], 0)} m/s" if day.get("gusts") is not None else ""
                parts.append(f"wind up to {_g(day['wind'], 0)} m/s{gusts}")
            text += ". Forecast: " + ", ".join(p for p in parts if p)
        sheet.para(text + ".", f"{day.get('date', '')}:" if day.get("date") else f"Day {i + 1}:")
    tail = []
    suggestion = conditions.get("suggestion") or {}
    if suggestion.get("start"):
        tail.append(f"Suggested working window of the first day: {suggestion['start']} to {suggestion['end']} ({suggestion.get('reason', '')}).")
    elif suggestion.get("reason"):
        tail.append(suggestion["reason"][:1].upper() + suggestion["reason"][1:] + ".")
    if conditions.get("timezone"):
        tail.append(f"Times are in {conditions['timezone']}.")
    if not conditions.get("weather"):
        tail += [note[:1].upper() + note[1:] + "." for note in conditions.get("notes") or [] if "forecast" in note]
    if tail:
        sheet.para(" ".join(tail))


def _network(sheet: Sheet, context: dict, extra: str = "") -> None:
    cover = (context.get("conditions") or {}).get("coverage") or {}
    sheet.heading("Mobile network and DGPS corrections")
    statement = cover.get("statement") or "Nothing is known about the mobile network at the reach. The surveyors should check the DGPS network coverage before the survey."
    sheet.para(statement + (" " + extra if extra else ""))


def _warnings(sheet: Sheet, plan: dict, level: int) -> None:
    warnings = list(plan.get("warnings") or [])
    if not warnings:
        return
    keep = len(warnings) if level < 4 else 1
    sheet.heading("Warnings of the plan")
    for text in warnings[:keep]:
        named = text.split(" ", 1)[0].endswith(":")       # the name of a parameter stays as it is written
        sheet.bullet((text if named else text[:1].upper() + text[1:]) + ("" if text.endswith((".", "?")) else "."))
    if keep < len(warnings):
        sheet.bullet(f"{len(warnings) - keep} more in survey-plan.json.")


def _hints(sheet: Sheet, hints: list[str], level: int) -> None:
    hints = [text for text in hints if text]
    keep = (len(hints), len(hints), len(hints), max(len(hints) - 2, 3), 3, 2)[min(level, LEVELS - 1)]
    sheet.heading("In the field")
    for text in hints[:keep]:
        sheet.bullet(text)


def _foot(sheet: Sheet, kind: str, context: dict, level: int) -> None:
    sources = (context.get("conditions") or {}).get("sources") or []
    made = context.get("made") or datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    of_the_run = "the plan places the runoff stations by the volumes of that run" if kind == "soil" else "the plan holds for the discharge of that run"
    text = f"Planned with aXqua {context.get('version', '')} on {made} on the flow field of {context.get('source', 'the model')} (printout at t = {_g(context.get('time', 0), 0)} s); {of_the_run}. Map: {context.get('map', f'survey-map-{kind}.pdf')}. Layers for QGIS and the field tablet: {context.get('gpkg', 'survey-plan.gpkg')}."
    if sources and level < LEVELS - 1:
        text += " Sources: " + "; ".join(sources) + "."
    sheet.para(text)


def _land(context: dict, summary: dict | None = None) -> str:
    """Where the walk goes on dry ground: the strip the plan walked on, which is whole cells of its raster and may be wider than the one asked for."""
    count = int((context.get("walkable") or {}).get("count") or 0)
    areas = f" or inside the {count} walkable areas of the plan" if count > 1 else " or inside the walkable area of the plan" if count else ""
    asked = float(context["settings"].ground.bank_strip)
    walked = float((summary or {}).get("bank_strip") or asked)
    coarse = f" (the walking raster of this reach has cells of {_g((summary or {}).get('cell', walked))} m, wider than the {_g(asked)} m asked for)" if walked > asked + 1e-6 else ""
    return f"On land the walk keeps within {_g(walked)} m of the wetted edge{coarse}{areas}."


def _breaks(settings: SurveySettings) -> str:
    t = settings.time
    parts = []
    if t.short_break_minutes > 0 and t.short_break_every_h > 0:
        parts.append(f"{_g(t.short_break_minutes)} min every {_g(t.short_break_every_h)} h")
    if t.long_break_minutes > 0 and t.long_break_every_h > 0:
        parts.append(f"{_g(t.long_break_minutes)} min every {_g(t.long_break_every_h)} h")
    daylight = ", and not past sunset" if t.use_daylight else ""
    return ("Breaks: " + " and ".join(parts) + ". " if parts else "No breaks are planned. ") + f"A working day has at most {_g(t.day_hours)} h{daylight}."


def _period(summary: dict) -> str:
    per_day = summary.get("per_day")
    if per_day:
        if len(per_day) == 1:
            return f"{per_day[0]['start']} to {per_day[0]['end']}"
        if len(per_day) > 3:
            return f"{len(per_day)} days, from {per_day[0]['start']} on day 1 to {per_day[-1]['end']} on day {per_day[-1]['day']}"
        return f"{len(per_day)} days: " + ", ".join(f"day {d['day']} {d['start']} to {d['end']}" for d in per_day)
    if summary.get("start"):
        days = int(summary.get("days") or 1)
        return f"{summary['start']} to {summary['end']}" + (f" (on day {days})" if days > 1 else "")
    return ""


def _served(rows: list[dict]) -> str:
    counts: dict[str, int] = {}
    for row in rows:
        for name in str(row.get("serves") or "").split(","):
            if name.strip():
                counts[name.strip()] = counts.get(name.strip(), 0) + 1
    return ", ".join(f"{name} ({count})" for name, count in counts.items())


# --------------------------------------------------------------------------- #
# the kinds of survey
# --------------------------------------------------------------------------- #


def _ground(sheet: Sheet, plan: dict, context: dict, level: int) -> None:
    s, settings = plan.get("summary") or {}, context["settings"]
    g = settings.ground
    rovers = int(s.get("dgps_rovers") or 1)
    _facts(sheet, [
        ("Verticals", f"{s.get('verticals', 0)}: {s.get('one_depth', 0)} at one depth, {s.get('two_depths', 0)} at two, {s.get('three_depths', 0)} at three ({s.get('readings', 0)} velocity readings)"),
        ("Time", _period(s)),
        ("Surveyors", f"{s.get('surveyors', 1)} with a probe, {rovers} with a DGPS rover"),
        ("Measuring", fmt_duration(s.get("measuring_minutes", 0))),
        ("Walking", f"{fmt_duration(s.get('walking_minutes', 0))} over {_g(s.get('walk_length', 0) / 1000.0)} km, {_g(s.get('walk_in_water', 0) / 1000.0)} km of it in water"),
        ("Change of the bank", f"{_count(s['bank_changes'], 'change')} to another access point by road, {fmt_duration(s.get('road_minutes', 0))} in all" if s.get("bank_changes") else ""),
        ("Breaks", f"{fmt_duration(s.get('break_minutes', 0))}; {_count(s.get('pressure_adjustments', 0), 'pressure adjustment')} of {_g(g.pressure_minutes)} min"),
        ("Deepest, fastest", f"{_g(s.get('max_depth', 0))} m, {_g(s.get('max_velocity', 0))} m/s at a vertical"),
        ("Verticals for", _served(plan.get("points") or [])),
    ])
    _timetable(sheet, "ground", plan, level)
    _daylight(sheet, plan, context)
    lag = float(s.get("dgps_lag_minutes") or 0.0)
    _network(sheet, context, f"A second surveyor records the position of every vertical with the DGPS rover while the velocity is measured ({_g(g.dgps_seconds)} s per position), so the DGPS costs time only where it loses its data reception." + (f" With one rover for up to {g.surveyors_per_dgps} probes, the rover reaches a vertical up to {_g(lag, 0)} min after its surveyor." if lag >= 1 else ""))
    sheet.heading("Assumptions")
    limits = ", ".join(f"up to {_g(d)} m depth not faster than {_g(v)} m/s" for d, v in sorted(g.velocity_limits))
    against = ", ".join(f"{_g(v)} km/h where deeper than {_g(d)} m" for d, v in sorted(g.speed_against_current))
    sheet.para(f"not deeper than {_g(g.max_depth)} m; {limits}.", "Wading:")
    sheet.para(f"{_g(g.speed_land)} km/h on land, {_g(g.speed_with_current)} km/h in water with the current; against the current {against}. {_land(context, s)}" + (f" The change to another access point by road is planned with {_g(g.bank_change_minutes)} min." if s.get("bank_changes") else ""), "Walking:")
    sheet.para(f"{_g(g.time_per_depth)} s per measured depth, {_g(g.time_probe_height)} s to set the probe to each height and {_g(g.time_water_depth)} s for the water depth. One depth ({', '.join(_g(h) + ' h' for h in g.heights_one)}) below {_g(g.depth_two_points)} m of water, two ({', '.join(_g(h) + ' h' for h in g.heights_two)}) from {_g(g.depth_two_points)} m, three ({', '.join(_g(h) + ' h' for h in g.heights_three)}) from {_g(g.depth_three_points)} m; h is the water depth, and the heights count from the riverbed.", "At a vertical:")
    sheet.para(f"The pressure sensor of the probe is adjusted to the atmosphere at the start and every {_g(g.pressure_interval_h)} h ({_g(g.pressure_minutes)} min, star on the map). {_breaks(settings)} No vertical lies closer than 15 mesh nodes to the inflow or the outflow of the model.", "Day:")
    _warnings(sheet, plan, level)
    _hints(sheet, [
        "Measure where the map shows the vertical and record the position of the probe, not of the bank. Where the water is deeper or faster than planned, do not wade: move the vertical and record where it was measured.",
        "Read the gauge or note the discharge at the start and at the end. The plan and the wadeable area hold for the discharge of the model run.",
        "The probe records the measuring depth from the water surface; aXqua converts it into the height above the riverbed.",
        "Hold the probe upstream of your legs, facing the flow, and stand still while it averages.",
        "Charge the rover and the data logger, and take the correction service login into the field.",
    ], level)


def _airborne(sheet: Sheet, plan: dict, context: dict, level: int) -> None:
    s, settings = plan.get("summary") or {}, context["settings"]
    a = settings.airborne
    above = s.get("above_takeoff")
    height = f"{_g(s.get('altitude', a.altitude))} m above the water surface"
    if above:
        height += f" ({_g(above[0], 1)} m above the take-off point)" if abs(above[1] - above[0]) < 0.05 else f" ({_g(above[0], 1)} to {_g(above[1], 1)} m above the take-off point)"
    else:
        height += "; the level of the take-off point is not known"
    _facts(sheet, [
        ("Hover stations", f"{s.get('stations', 0)}, each filmed for {_g(a.hover_seconds)} s"),
        ("Time", _period(s)),
        ("Flight height", height),
        ("Flight", f"{_g(s.get('flight_minutes', 0), 1)} min in the air, {_count(s.get('batteries', 1), 'battery')} of {_g(a.battery_minutes)} min, {_g(s.get('route_length', 0) / 1000.0)} km"),
        ("Frame on the water", f"{_g(s.get('frame_width', 0), 1)} m x {_g(s.get('frame_height', 0), 1)} m, {_g(s.get('gsd_cm', 0))} cm per pixel"),
        ("Camera", f"straight down, {a.width_px} x {a.height_px} pixels, {_g(a.fps)} frames/s, {_g(a.hfov_deg)} deg horizontal field of view"),
        ("Tracers", f"{_g(a.tracer_size * 100)} cm, {_g(s.get('tracer_px', 0), 1)} pixels in the video"),
        ("Farthest station", f"{_g(s.get('longest_distance', 0), 0)} m from the take-off point; about {_g(s.get('video_gb', 0), 1)} GB of video"),
        ("Stations for", ", ".join(f"{name} ({count})" for name, count in (s.get("stations_of") or {}).items())),
        ("Filmed", f"{_g(100 * float(s.get('filmed_share') or 0), 0)} % of the wetted area of the model"),
    ])
    stations = plan.get("stations") or []
    several_days = len({st["day"] for st in stations}) > 1
    if stations:
        sheet.heading("Drone positions")
        if above:
            last, value = "Above take-off", lambda st: (_g(st["above_takeoff"], 1) + " m") if st.get("above_takeoff") is not None else ""
        else:
            last, value = "Water level", lambda st: (f"{float(st['water_level']):.2f} m") if st.get("water_level") is not None else ""
        cells = [[str(st["station"]), _span(st, several_days), f"{st['x']:.0f}", f"{st['y']:.0f}", f"{_g(st['heading'], 0)} deg", value(st), str(st["battery"])] for st in stations]
        if len(cells) <= 10 and level == 0:
            sheet.table(cells, [1.0, 2.6, 2.4, 2.6, 2.0, 3.3, 1.6], header=["No.", "Hover", "Easting", "Northing", "Heading", last, "Battery"])
        else:
            short = [[c[0], c[1].rsplit("-", 1)[0], c[2], c[3], c[4]] for c in cells]
            half = math.ceil(len(short) / 2)
            right = short[half:] + [[""] * 5] * (2 * half - len(short))
            sheet.table([[*x, *y] for x, y in zip(short[:half], right)], [1.0, 2.2 if several_days else 1.7, 2.0, 2.2, 1.9] * 2, header=["No.", "Start", "Easting", "Northing", "Heading"] * 2)
        sheet.para(f"Coordinates in EPSG:{context.get('epsg', '')}. Heading: the compass direction of the top of the frame, which looks downstream (layer drone_positions).")
    if level < 2:
        _timetable(sheet, "airborne", plan, 1)
    elif level < 4:                                  # the table of the positions has the hover times: the other steps fit a sentence
        steps = [f"{time} {step[:1].lower() + step[1:]}" for time, step in timetable_rows("airborne", {"timeline": [row for row in plan.get("timeline") or [] if row["kind"] != "hover"]})]
        if steps:
            sheet.para("; ".join(steps) + ".", "Timetable:")
    _daylight(sheet, plan, context)
    _network(sheet, context, "The drone flies without the mobile network; the DGPS of the ground control points needs it.")
    sheet.heading("Assumptions")
    sheet.para(f"A DJI camera drone hovers at every station for {_g(a.hover_seconds)} s with the camera straight down and flies between the stations at {_g(a.cruise_speed)} m/s. One battery gives {_g(a.battery_minutes)} min of flight; the plan lands for a new one before that. The flight height counts from the water surface, because the scale of the video does. Every calibration parameter gets {a.stations_per_parameter} stations in its water, at most {a.max_stations} in all. {_breaks(settings)}")
    _warnings(sheet, plan, level)
    _hints(sheet, [
        "Switch on the video captions of the DJI drone: pXv reads the position and the height of the camera from the flight record (SRT file) of the video. Without it, lay out at least four ground control points per frame on both banks, at the level of the water surface, and survey them with the DGPS.",
        "Film a calibration panel (checkerboard) with the resolution and the zoom of the flight before take-off, so that the lens distortion can be corrected.",
        ("Set the height above the take-off point that the plan lists, or check the height above the water on the first station" if above else "The controller shows the height above the take-off point: add the height of the take-off point above the water, or check the flight height on the first station") + f"; an error of 2 m at {_g(s.get('altitude', a.altitude))} m is {_g(200.0 / max(float(s.get('altitude', a.altitude)), 1.0), 0)} % in every velocity.",
        "Seed tracers upstream of the frame where the surface has no foam or debris, across the whole width, and keep both banks in the frame: the video is stabilized on them.",
        f"The video shows the velocity of the water surface, which is faster than the velocity in the water that the model is calibrated with. Measure at least {MIN_PROFILES} verticals at two depths or more in the same frames on the same day: they give the velocity profile.",
        "The files pxv-station-NN.yaml beside the plan start the evaluation of each video in pXv. Convert its result with Surface velocity... in aXqua.",
        f"Do not fly in rain or in gusts above {_g(GUST_LIMIT_DRONE)} m/s, keep the drone in sight, and check the airspace and the permits of the reach (nature reserves, people, bridges, power lines).",
    ], (0, 0, 0, 3, 4, 5)[min(level, LEVELS - 1)])


def _kayak(sheet: Sheet, plan: dict, context: dict, level: int) -> None:
    s, settings = plan.get("summary") or {}, context["settings"]
    k = settings.kayak
    tracks = plan.get("tracks") or []
    spacing = f"{_g(min(t['spacing_min'] for t in tracks), 1)} to {_g(max(t['spacing_max'] for t in tracks), 1)} m apart" if tracks else ""
    kayakers = int(s.get("kayakers") or k.kayakers)
    _facts(sheet, [
        ("Kayakers", f"{kayakers}" + (" (each reach is floated twice)" if kayakers == 1 else ", who float together for safety")),
        ("Time", _period(s)),
        ("Floats", f"{s.get('floats', 0)} on {_count(s.get('lines', 0), 'drift line')}, {_g(s.get('length', 0) / 1000.0)} km each"),
        ("One float", f"about {fmt_duration(s.get('float_minutes_max', 0))} of drifting"),
        ("DGPS positions", f"one every {_g(k.log_interval)} s, about {s.get('fixes', 0)} in all, {spacing}"),
        ("Velocity", f"up to {_g(s.get('velocity_max', 0))} m/s on the drift lines; limit {_g(k.max_velocity)} m/s"),
        ("Shallowest", f"{_g(s.get('depth_min', 0))} m on the drift lines (a kayak needs {_g(k.min_depth)} m)"),
        ("Avoid", f"{_count(s.get('avoid_patches', 0), 'patch')} faster than {_g(k.max_velocity)} m/s, {_g(s.get('avoid_area', 0), 0)} m², hatched on the map" if s.get("avoid_patches") else f"no patch is faster than {_g(k.max_velocity)} m/s"),
        ("Positions in", ", ".join(f"{name} ({count})" for name, count in (s.get("fixes_in") or {}).items())),
    ])
    _timetable(sheet, "kayak", plan, level)
    _daylight(sheet, plan, context)
    _network(sheet, context, "Only a DGPS that loses its connection delays a float: wait in an eddy until the fix is back, and note the time.")
    sheet.heading("Assumptions")
    sheet.para(f"A kayak that is not paddled drifts at the velocity of the water surface, so a float takes the length of its drift line over the velocity of the model along it. The DGPS on the kayak logs a position every {_g(k.log_interval)} s; only the plan position (x, y) and the distance between two consecutive positions matter, which is the velocity over that interval. Breaks: {_g(k.break_minutes)} min every {_g(k.break_every_h)} h of drifting" + (f"; carrying the kayaks back for another float takes {_g(k.shuttle_minutes)} min" if int(s.get("rounds") or 1) > 1 else "") + f". Patches faster than {_g(k.max_velocity)} m/s are avoided. Method: Barker et al. (2018), River Research and Applications 34(2), doi 10.1002/rra.3238.")
    _warnings(sheet, plan, level)
    _hints(sheet, [
        "Mount the DGPS antenna on the kayak, clear of the paddler, and check the fix and the logging interval at the put-in.",
        "Paddle with light strokes only, to keep the kayak on its line and to take it up to or down to the velocity of the water, above all where a riffle runs into a glide. Then let it drift: the kayak floats at flow velocity.",
        "The method pays on long reaches. It needs a pick-up at the take-out and the transport of the kayaks, so arrange both before the survey.",
        "Take enough food and drink, a life jacket and a helmet, and scout the hatched patches from the bank before the first float.",
        f"The kayak measures the surface velocity. Measure at least {MIN_PROFILES} verticals at two depths or more (ADV or ADCP) close to the drift lines on the same day: they give the ratio to the velocity that the model is calibrated with (Barker et al. found 0.71 for the depth-averaged velocity at their site).",
    ], level)


def _boat(sheet: Sheet, plan: dict, context: dict, level: int) -> None:
    from axqua.survey.boat import CALIBRATION, TURN_MINUTES

    s, settings = plan.get("summary") or {}, context["settings"]
    o = settings.boat
    stations, lines = plan.get("stations") or [], plan.get("transects") or []
    _facts(sheet, [
        ("Stations", f"{_count(s.get('stations', 0), 'station')}, {_g(s.get('station_minutes', 0), 0)} min in all" + (f"; {s['profiles']} of them for the velocity profile under the filmed water" if s.get("profiles") else "")),
        ("Serve", _served([row for row in stations if row["purpose"] == CALIBRATION])),
        ("Transects", "; ".join(f"{row['label']} at the {row['role']}: {row['transects']} x {_g(row['length'], 0)} m, {_g(row['exposure'], 0)} s (model: {_g(row['discharge'], 3)} m3/s)" for row in lines)),
        ("Too slow", f"{_g(100 * float(s.get('slow_share') or 0), 0)} % of the water the boat can measure is slower than {_g(s.get('slowest', 0), 3)} m/s" if s.get("slow_share") else ""),
        ("Not measured", f"the top {_g(s.get('top', 0))} m of the water and {_g(100 * float(s.get('bottom_share') or 0), 0)} % of the depth above the bed; the velocity at 0.6 h above the bed needs water at least {_g(s.get('target_depth', 0))} m deep"),
        ("Time", _period(s)),
        ("On the water", f"{fmt_duration(s.get('cruise_minutes', 0))} over {_g(float(s.get('cruise_length') or 0) / 1000.0)} km at {_g(o.cruise_speed)} km/h" if s.get("cruise_length") else ""),
    ])
    _timetable(sheet, "boat", plan, level)
    _daylight(sheet, plan, context)
    _network(sheet, context, "The ADCP records the position of the boat with its GNSS receiver; where the GNSS fails, the bottom track of the ADCP takes its place.")
    sheet.heading("Assumptions")
    sheet.para(f"One ping of the ADCP has an error of {_g(o.ping_noise)} m/s in one cell, an assumption: take the value of your instrument for the size of its cells from its specification or planning software. At {_g(o.ping_rate)} pings per second, a station lasts until the mean has {_g(100 * o.relative_error)} % of the velocity of the model, at least {_g(o.station_minutes)} min; water that needs more than {_g(o.max_station_minutes)} min is no velocity target. "
               f"A section is measured with at least {_count(2 * o.transect_pairs, 'transect')} in opposite directions and {_g(o.min_exposure, 0)} s in all (Mueller et al. 2013, USGS TM 3-A22), at {_g(o.transect_speed)} m/s and {_g(TURN_MINUTES)} min to turn. "
               f"The boat goes over water at least {_g(o.min_depth)} m deep at {_g(o.cruise_speed)} km/h, and launching takes {_g(o.launch_minutes)} min every day. {_breaks(settings)}")
    sheet.para("the water level at the outflow during the survey (a gauge or a pressure logger), the discharge of every inflow, and the wind.", "Record as well:")
    _warnings(sheet, plan, level)
    _hints(sheet, [
        "Calibrate the compass of the ADCP on the water before the first transect, away from steel, and make a moving-bed test before the transects of a river that transports sediment.",
        "Hold the place at a station for the whole time, and note its start and end. Each profile shows the velocity at 0.6 h above the bed, and whether the flow follows the logarithmic law there.",
        "Drive the transects slowly and steadily from bank to bank. Start and end where the water is deep enough for a few profiles, and estimate the distance to the bank at both ends: the ADCP does not measure the edges.",
        "Reading the files of an ADCP into calibration points is not yet available in aXqua: export the profiles of the stations as a table (position, depth and velocity per cell).",
        "Wear life jackets, check the forecast for wind and thunderstorms, and tell somebody on land the plan of the day.",
    ], level)


def _lake_temperature(sheet: Sheet, plan: dict, context: dict, level: int) -> None:
    from axqua.survey.lake import CHAIN, DEEPEST, LOGGER, SECCHI_FACTOR, TOP_SENSOR
    from axqua.survey.temperature import REACH

    s, settings = plan.get("summary") or {}, context["settings"]
    t, o = settings.temperature, settings.boat
    rows = plan.get("points") or []
    chains = [row for row in rows if row["method"] == CHAIN]
    deepest = next((row for row in chains if row["role"] == DEEPEST), None)
    _facts(sheet, [
        ("Chains", "; ".join(f"{row['label']} {'at the deepest point' if row['role'] == DEEPEST else 'in deep water' if row['role'] == REACH else 'in front of the outflow'}: {row['sensors']} sensors in {_g(row['depth'], 1)} m of water" for row in chains)),
        ("Sensors", f"{deepest['heights']} m above the bed at {deepest['label']}" if deepest else ""),
        ("Profiles", f"{_count(s.get('casts', 0), 'profile')} from the boat, each with the Secchi depth" if s.get("casts") else ""),
        ("Inflows", f"{_count(s.get('boundary_points', 0), 'logger')}" + (" (one by wading or from the bank)" if any(row["method"] == LOGGER and row["reach"] != "boat" for row in rows) else "") if s.get("boundary_points") else ""),
        ("To bring", f"{_count(s.get('loggers', 0), 'logger')} accurate to {_g(t.logger_accuracy)} °C, a probe with a cable to the bed, a Secchi disk"),
        ("Recording", f"every {_g(t.interval_minutes)} min for {_g(t.campaign_days)} days ({s.get('readings', 0)} readings)"),
        ("Time", _period(s)),
        ("On the water", f"{fmt_duration(s.get('cruise_minutes', 0))} over {_g(float(s.get('cruise_length') or 0) / 1000.0)} km at {_g(o.cruise_speed)} km/h" if s.get("cruise_length") else ""),
    ])
    _timetable(sheet, "boat", plan, level)
    _daylight(sheet, plan, context)
    _network(sheet, context, "The position of every chain and profile is recorded with the GNSS receiver of the boat.")
    sheet.heading("Assumptions")
    sheet.para(f"The heights follow the lake profile form of the EPA (Baker et al. 1997): the surface (taken as {_g(TOP_SENSOR)} m under it), 1.5 and 2 m, every meter to 15 m and every 5 m to 50 m from the surface (every 10 m deeper, assumed), and 1 m above the bed; every 0.5 m where the water is at most 3 m deep. "
               f"The plan gives them as heights above the bed at the water level of the model. The first chain stands at the deepest point (de Eyto et al. 2016), one in front of every outflow, because the height an outflow draws from sets the temperature it releases. "
               f"Anchoring a chain takes {_g(t.chain_minutes)} min, a profile with the Secchi depth {_g(t.cast_minutes)} min, a logger in an inflow {_g(t.install_minutes)} min; launching the boat takes {_g(o.launch_minutes)} min every day. {_breaks(settings)}")
    sheet.para(f"the temperature and discharge of every inflow and the water level at the outflow over the whole period; wind speed and direction {_g(_wind_height(context))} m above the water, air temperature, humidity and global radiation, at least hourly, from a station on a raft or at an open shore; "
               f"the Secchi depth, from which how fast the light fades with the depth follows as {_g(SECCHI_FACTOR)} / Secchi depth (heat.light_extinction, Poole and Atkins 1929); a second period for the validation.", "The model also needs:")
    _warnings(sheet, plan, level)
    _hints(sheet, [
        "Anchor each chain on the bed with a buoy under water, so that its sensors stay at the planned heights above the bed, and mark it with a surface buoy. Note the water level at the outflow over the whole campaign: it gives the depth of every sensor.",
        "Read each profile slowly from 1 m above the bed up, and wait at each height until the reading is steady. Where the temperature changes by 1 °C per meter or more (the metalimnion), read every meter.",
        "Lower the Secchi disk on the shaded side of the boat; note the depth where it disappears and where it reappears, and take their mean.",
        "Set all loggers to the same clock and the same interval, and leave them together in a bucket of water for an hour before and after the campaign to compare them.",
        "Layers form and break up over weeks: leave the chains in the lake for the whole period the model computes.",
        "Wear life jackets, check the forecast for wind and thunderstorms, and tell somebody on land the plan of the day.",
    ], level)


def _wind_height(context: dict) -> float:
    """The height above the water at which the case expects the wind [m]: ``heat.wind_height`` of the case, 10 m without one."""
    return float(context.get("wind_height") or 10.0)


def _temperature(sheet: Sheet, plan: dict, context: dict, level: int) -> None:
    if (plan.get("summary") or {}).get("lake"):
        return _lake_temperature(sheet, plan, context, level)
    s, settings = plan.get("summary") or {}, context["settings"]
    t = settings.temperature
    loggers = (s.get("method") or t.method) == "loggers"
    by_class, share = s.get("by_class") or {}, s.get("area_share") or {}
    _facts(sheet, [
        ("Method", f"{s.get('points', 0)} fixed loggers" if loggers else f"mobile probe, {s.get('points', 0)} readings"),
        ("In- and outflow", f"{_count(s.get('boundary_points', 0), 'more logger')} (triangles on the map)" if s.get("boundary_points") else ""),
        ("To bring", f"{_count(s.get('loggers', 0), 'logger')} accurate to {_g(t.logger_accuracy)} °C" if s.get("loggers") else ""),
        ("Recording", f"every {_g(t.interval_minutes)} min for {_g(t.campaign_days)} days ({s.get('readings', 0)} readings)" if s.get("loggers") else ""),
        ("Warming", f"at most {_g(s['warming'])} °C in {_g(s.get('residence_hours', 0), 1)} h through the model" if s.get("warming") is not None else ""),
        ("Time", _period(s)),
        ("Slow water", f"slower than {_g(t.slow_velocity)} m/s"),
        ("Shallow water", f"shallower than {_g(t.shallow_depth)} m"),
        ("Points by water", ", ".join(f"{name}: {count}" for name, count in by_class.items())),
        ("Wetted area", ", ".join(f"{name}: {_g(100 * float(value), 0)} %" for name, value in share.items())),
        ("Walking", f"{fmt_duration(s.get('walking_minutes', 0))} over {_g(s.get('walk_length', 0) / 1000.0)} km" if s.get("walk_length") else ""),
        ("Not by wading", f"{_count(s.get('not_on_foot', 0), 'point')} from a boat or on a line from the bank" if s.get("not_on_foot") else ""),
    ])
    _timetable(sheet, "temperature", plan, level)
    _daylight(sheet, plan, context)
    _network(sheet, context, "The position of every point is recorded with the DGPS.")
    sheet.heading("Assumptions")
    work = f"Installing a logger takes {_g(t.install_minutes)} min; the same walk collects the loggers at the end of the campaign." if loggers else f"The probe settles for {_g(t.reading_seconds)} s at every point."
    sheet.para(f"The wetted reach of the model is sorted into slow or fast water (limit {_g(t.slow_velocity)} m/s) and shallow or deep water (limit {_g(t.shallow_depth)} m). Every kind of water that exists gets at least one point; the others are dealt by wetted area. {work} The walk follows the wading rules of a ground-based survey (not deeper than {_g(settings.ground.max_depth)} m). {_land(context, s)} {_breaks(settings)}")
    sheet.para("temperature and discharge of every inflow over the whole period; air temperature, humidity and global radiation of a nearby weather station, at least hourly; a surface model where trees or buildings shade the water; a second period for the validation."
               + (" Put one logger where the water of the porous body returns to the river." if s.get("returning_water") else ""), "The model also needs:")
    _warnings(sheet, plan, level)
    _hints(sheet, [
        "Slow, shallow water warms in the sun within an hour, while deep, fast water keeps the temperature of the river upstream: measure both kinds on the same day, and note the time of every reading.",
        ("Shade every logger from direct sun (a white tube open to the flow; in shallow, still water the sun adds 0.4 °C on average and up to 1.6 °C), fix it to a stone or a steel bar, and note its height above the riverbed and the water depth there." if loggers else "Hold the probe in flowing water upstream of your legs and wait until the reading is steady."),
        ("Set all loggers to the same clock and the same interval, and leave them together in a bucket of water for an hour before and after the campaign to compare them." if loggers else "Compare the probe with a reference thermometer before and after the round. The river warms during the round: the loggers at the inflow and the outflow show by how much."),
        f"A slow, deep pool can be stratified or fed by groundwater: where it is deeper than {_g(t.two_sensors_depth)} m, put one sensor near the bed and one near the surface.",
        "Record the position of every point with the DGPS, and take a photo of the place.",
    ], level)


def _lake_sediment(sheet: Sheet, plan: dict, context: dict, level: int) -> None:
    from axqua.survey.lake import DEEPEST
    from axqua.survey.lakebed import IHO_ORDERS, TRAP

    s, settings = plan.get("summary") or {}, context["settings"]
    b, o = settings.sediment, settings.boat
    rows = plan.get("points") or []
    traps = [row for row in rows if row["what"] == TRAP]
    where = {DEEPEST: "at the deepest point", "inflow of the model": "in front of an inflow"}
    second, order = s.get("second_survey"), s.get("survey_order") or b.survey_order
    a, slope = IHO_ORDERS.get(order, (0.0, 0.0))
    _facts(sheet, [
        ("Bed", f"{_count(s.get('grain_samples', 0), 'grab sample')} from the boat" if s.get("grain_samples") else ""),
        ("Traps", "; ".join(f"{row['label']} {where.get(row['role'], 'in deep water')}, {_g(row['depth'], 1)} m" for row in traps)),
        ("Turbidity", f"{_count(s.get('turbidity_points', 0), 'logger')} ({s.get('inflows', 0)} in inflows, {s.get('outflows', 0)} in outflows), {_count(s.get('water_samples', 0), 'water sample')}" if s.get("turbidity_points") else ""),
        ("Second survey", {"points": f"{_count(s.get('elevation_points', 0), 'depth')} sounded again", "dem": "a second bathymetry", "fines": "the grab samples again at the same places", "none": "none"}.get(second, "")),
        ("Detectable", f"changes of the bed larger than {_g(s['detectable'])} m where the lake is {_g(s.get('median_depth', 0), 1)} m deep, {_g(s.get('detectable_deepest', 0))} m at the deepest point" if s.get("detectable") else ""),
        ("Time", _period(s)),
        ("On the water", f"{fmt_duration(s.get('cruise_minutes', 0))} over {_g(float(s.get('cruise_length') or 0) / 1000.0)} km at {_g(o.cruise_speed)} km/h" if s.get("cruise_length") else ""),
    ])
    _timetable(sheet, "boat", plan, level)
    _daylight(sheet, plan, context)
    _network(sheet, context, "The position of every place is recorded with the GNSS receiver of the boat.")
    sheet.heading("Assumptions")
    sheet.para(f"The grab samples are spread over the position and the depth of the bed that the boat reaches and over the roughness zones; the first trap stands at the deepest point, the next in front of each inflow. "
               f"A grab sample takes {_g(b.grab_minutes)} min, anchoring a trap {_g(b.trap_minutes)} min, a turbidity logger with {b.water_samples} water samples {_g(b.turbidity_minutes)} min; launching the boat takes {_g(o.launch_minutes)} min every day. "
               f"A sounding of IHO order {order} is uncertain by up to sqrt({a:g}² + ({slope:g} d)²) m at 95 % in water d m deep (IHO S-44 Edition 6.0.0), and the difference of two by sqrt(2) times that. {_breaks(settings)}")
    sheet.para("the concentration of fine sediment in every inflow over the whole period, from its turbidity logger and the water samples beside it (the relation holds only for that site, Rasmussen et al. 2009), and the discharge; "
               "the grain sizes of the suspended sediment (from the water samples) and of the bed (from the grab samples), and the dry density of the deposit, from a sample of known volume; the trapped mass, the area of the trap opening and the days in the water; a second period for the validation.", "The model also needs:")
    _warnings(sheet, plan, level)
    _hints(sheet, [
        "Lower the grab slowly over the last meters, so that its pressure wave does not blow away the soft top of the bed; note the color, smell and layers before bagging the sample.",
        "Anchor each trap on the bed with a buoy under water and mark it with a surface buoy; its opening stays above the bed so that mud stirred up from the bed does not fill it (Bloesch and Burns 1980 on shape and placement). Note the day it was set and the day it is emptied.",
        "Take the water samples beside each turbidity logger at low and at high discharge, and sample the outflow as well: what leaves the lake shows how much of the inflowing sediment it keeps.",
        ("Check the echo sounder every day against a known depth, and note the water level at the outflow: the bed elevation is the water level minus the depth. Use the same sound velocity, draft and reference in both surveys." if second in ("points", "dem") else ""),
        "Wear life jackets, check the forecast for wind and thunderstorms, and tell somebody on land the plan of the day.",
    ], level)


def _sediment(sheet: Sheet, plan: dict, context: dict, level: int) -> None:
    if (plan.get("summary") or {}).get("lake"):
        return _lake_sediment(sheet, plan, context, level)
    s, settings = plan.get("summary") or {}, context["settings"]
    b = settings.sediment
    second, checks = s.get("second_survey"), s.get("control_points", 0)
    elevations = second in ("points", "dem")
    _facts(sheet, [
        ("Grain sizes", f"{_count(s.get('grain_samples', 0), 'place')}: {_count(s.get('photos', 0), 'photo')}, {_count(s.get('counts', 0), 'stone count')}" + (f", {s['not_on_foot']} by boat" if s.get("not_on_foot") else "")),
        ("Fine sediment", f"{_count(s.get('fine_samples', 0), 'sample')} of {_g(s.get('sample_mass', 0), 0)} kg" if s.get("fine_samples") else ""),
        ("Elevations", f"{_count(s.get('elevation_points', 0), 'point')}" if s.get("elevation_points") else ""),
        ("Check points", f"{checks} on ground that cannot have moved" if checks else ""),
        ("Detectable", f"changes of the bed larger than {_g(s['detectable'])} m" if s.get("detectable") else ""),
        ("Time", _period(s)),
        ("Places by bed", ", ".join(f"{name}: {count}" for name, count in (s.get("by_current") or {}).items() if count)),
        ("Riverbed", ", ".join(f"{name}: {_g(100 * float(value), 0)} %" for name, value in (s.get("area_share") or {}).items() if value)),
        ("Walking", f"{fmt_duration(s.get('walking_minutes', 0))} over {_g(s.get('walk_length', 0) / 1000.0)} km" if s.get("walk_length") else ""),
    ])
    _timetable(sheet, "sediment", plan, level)
    _daylight(sheet, plan, context)
    _network(sheet, context, "The position and the elevation of every place are recorded with the DGPS.")
    sheet.heading("Assumptions")
    sheet.para(f"The wetted bed is sorted into three equal areas of weak, medium and strong current by the bed shear stress of the model; dry ground up to {_g(b.bar_height)} m above the water counts as riverbed where it can be walked on. "
               f"A photo takes {_g(b.photo_minutes)} min, a count of {b.stones} stones {_g(b.count_minutes)} min, a sample of the fine sediment {_g(b.fine_minutes)} min. Stones are counted and samples taken in water up to {_g(b.count_depth)} m deep; the walk follows the wading rules of a ground-based survey (not deeper than {_g(settings.ground.max_depth)} m). {_land(context, s)} {_breaks(settings)}")
    again = {
        "points": f"measure the elevations at the same points again after a flood. Against a terrain model with an error of {_g(b.dem_accuracy)} m, only changes larger than {_g(s.get('detectable_against_dem', 0))} m show.",
        "dem": f"record a second terrain model after a flood, with the check points in both (error of each {_g(b.dem_accuracy)} m).",
        "fines": "take the samples of the fine sediment again after a flood or a flushing, at the same places, with the same sampler and the same largest grain.",
    }.get(second)
    if again:
        if checks and elevations:
            again += f" The check points must agree within {_g(s.get('check_limit', 0))} m on average, or the difference is an error of the survey and not a change of the riverbed."
        sheet.para(again, "Second survey:")
    _warnings(sheet, plan, level)
    _hints(sheet, [
        "The flow at low water is only a guide to where the grain size changes: walk the reach first, and add a place wherever the riverbed looks different.",
        (f"Photograph dry bed straight from above with a scale in the picture, or from a drone about 10 m above the ground (0.25 cm per pixel), and count stones at {s.get('checked', 0)} of these places, too, to check the algorithm." if s.get("photos") else ""),
        f"Count {b.stones} stones on a grid wider than the largest stone, and measure the middle one of their three axes. 100 stones have nearly twice the error.",
        (f"Press an open barrel into the bed before you take the fine sediment, or the flow washes it out of the sample. Sort out stones larger than {_g(s.get('largest_grain', 0), 0)} mm and weigh them in the field." if s.get("fine_samples") else ""),
        ("Use the same reference station, rod height and coordinate system in both surveys, and note them." if elevations else ""),
    ], level)


def _soil(sheet: Sheet, plan: dict, context: dict, level: int) -> None:
    s, settings = plan.get("summary") or {}, context["settings"]
    o = settings.soil
    parts = s.get("parts") or []
    _facts(sheet, [
        ("Places", f"{_count(s.get('places', 0), 'place')} in {_count(len(parts), 'part')} of the catchment"),
        ("Soil moisture", f"{_count(s.get('moisture', 0), 'reading')} (the mean within {_g(s.get('moisture_accuracy', 0))} m³/m³ needs {s.get('moisture_needed', 0)})"),
        ("Soil cores", f"{_count(s.get('cores', 0), 'core')} of 100 cm³"),
        ("Infiltration", f"{_count(s.get('tests', 0), 'test')}, {s.get('infiltration_method', '')}"),
        ("Moisture loggers", _count(s.get("stations", 0), "logger") if s.get("stations") else ""),
        ("Rain", _count(s.get("gauges", 0), "gauge") if s.get("gauges") else ""),
        ("Runoff", ", ".join(f"line {line['line']}" + (f" ({_g(100 * line['share'], 0)} % of the runoff)" if line.get("share") is not None else "") for line in s.get("runoff_lines") or [])),
        ("Erosion", f"two terrain models, {_count(s.get('control_points', 0), 'control point')}; changes from {_g(s['detectable'])} m on" if s.get("detectable") else ""),
        ("Time", _period(s)),
        ("Walking", f"{fmt_duration(s.get('walking_minutes', 0))} over {_g(s.get('walk_length', 0) / 1000.0)} km" if s.get("walk_length") else ""),
    ])
    if parts:
        sheet.heading("Parts of the catchment")
        rows = [[p["label"][:1].upper() + p["label"][1:], f"{_g(100 * p['share'], 0)} %", f"{_g(p['ks'])} mm/h", str(p["places"]), str(p["cores"]), str(p["tests"])] for p in parts]
        sheet.table(rows, [7.46, 1.8, 2.3, 2.3, 2.3, 2.3], header=["Soil and land cover", "Share", "Ks (table)", "Places", "Cores", "Tests"])
    _timetable(sheet, "soil", plan, level)
    _daylight(sheet, plan, context)
    sheet.heading("Assumptions")
    sheet.para(f"The mean soil moisture of a catchment of {_g(s.get('extent', 0) / 1000.0)} km across spreads by about {_g(s.get('spread', 0), 3)} m³/m³ (Famiglietti et al. 2008), so {s.get('moisture_needed', 0)} readings give its mean within {_g(o.moisture_accuracy)} m³/m³ at 95 %; every part gets at least {o.min_points}. "
               f"{s.get('tests_per_part', 0)} tests per part give the geometric mean of Ks within a factor of {_g(o.ks_factor)} for a coefficient of variation of {_g(100 * s.get('ks_cv', 0), 0)} %, and {s.get('cores_per_part', 0)} cores the porosity within {_g(o.porosity_accuracy)} m³/m³ for one of {_g(100 * s.get('bulk_cv', 0), 1)} % in the bulk density (Usowicz and Lipiec 2021). "
               f"A reading takes {_g(o.moisture_minutes)} min, a core {_g(o.core_minutes)} min, a test {_g(o.infiltration_minutes)} min{f' with {o.rings} rings at a time' if o.rings > 1 else ''}, a logger, a rain gauge and a runoff station {_g(o.station_minutes)}, {_g(o.gauge_minutes)} and {_g(o.outlet_minutes)} min; these times are assumptions. The walk goes straight across the fields at {_g(settings.ground.speed_land)} km/h. {_breaks(settings)}")
    _warnings(sheet, plan, level)
    _hints(sheet, [
        "Calibrate the moisture probe against the gravimetric moisture of the cores of the same places.",
        "Repeat the moisture readings on several days: the place whose readings stay closest to the mean of all is where the logger belongs (Vachaud et al. 1985).",
        "Measure Ks in the season of the event: tillage, a crust and the growth of the crop change it within weeks. Wheel tracks and headlands are compacted; survey them as a part of their own where they are large.",
        "Set up the rain gauge in the open, away from trees and buildings, and keep the moisture loggers and the runoff stations running until a storm has been recorded. The runoff of one storm calibrates the model; the runoff of another storm validates it.",
        ("Use the same control points and the same reference station in both terrain models. Sheet erosion of millimeters does not show; rills and gullies do." if s.get("detectable") else ""),
        plan.get("not_yet", ""),
    ], level)


_WRITERS = {"ground": _ground, "airborne": _airborne, "kayak": _kayak, "boat": _boat, "temperature": _temperature, "sediment": _sediment, "soil": _soil}


def build(kind: str, plan: dict, context: dict, level: int = 0) -> Sheet:
    """The factsheet of one kind of survey at a level of detail (0 is everything)."""
    sheet = Sheet()
    conditions = context.get("conditions") or {}
    where = [context.get("case") or "", conditions.get("date") or "no survey day set"]
    if conditions.get("lat") is not None:
        where.append(f"{abs(conditions['lat']):.4f}° {'N' if conditions['lat'] >= 0 else 'S'}, {abs(conditions['lon']):.4f}° {'E' if conditions['lon'] >= 0 else 'W'}")
    sheet.title(f"Survey plan: {plan_title(kind, plan)}", ", ".join(w for w in where if w))
    _WRITERS[kind](sheet, plan, context, level)
    _foot(sheet, kind, context, level)
    return sheet


def write_factsheet(path: Path, kind: str, plan: dict, context: dict) -> dict:
    """Write the one-page factsheet of *kind*. Returns ``{"path", "level", "units", "fits"}``; a level above zero says that content was left out to keep the page, and ``fits`` is False where even the last level counts more lines than the page holds."""
    context = dict(context)
    context["settings"] = context.get("settings") or SurveySettings()
    for level in range(LEVELS):
        sheet = build(kind, plan, context, level)
        if sheet.units <= PAGE_UNITS:
            break
    sheet.save(path, f"Survey plan: {plan_title(kind, plan)}")
    return {"path": str(path), "level": level, "units": round(sheet.units, 1), "fits": sheet.units <= PAGE_LINES}


__all__ = ["LEVELS", "PAGE_LINES", "PAGE_UNITS", "Sheet", "build", "overview_rows", "text_width", "timetable_rows", "wrapped_lines", "write_factsheet"]
