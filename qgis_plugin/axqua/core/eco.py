"""What the window *Ecohydraulics* does with its entries, without Qt: read numbers, change the case, find the layers of a result."""

from __future__ import annotations

from pathlib import Path


#: What stands for an outflow level that nobody has entered yet.
UNKNOWN = "?"


def numbers(text: str, what: str, *, count: int | None = None, positive: bool = True) -> list[float]:
    """The numbers of an entry such as ``2, 5, 10`` or ``2; 5; 7,5``. With semicolons a comma is a decimal comma."""
    text = str(text or "").strip().strip("[]")
    if not text:
        return []
    parts = text.replace(",", ".").split(";") if ";" in text else text.replace(";", ",").split(",")
    out = []
    for part in parts:
        for word in part.split():
            try:
                value = float(word)
            except ValueError:
                raise ValueError(f"{what}: {word!r} is not a number. Separate the numbers with commas, or with semicolons where you use decimal commas.") from None
            if positive and value <= 0:
                raise ValueError(f"{what}: {word} is not larger than 0.")
            out.append(value)
    if count is not None and out and len(out) != count:
        raise ValueError(f"{what}: enter {count} numbers, the low and the high discharge.")
    return out


def entries(value) -> list:
    """The entries of a list of the case, which may also be written as one value or as one text (``2, 5`` or ``2; 7,5``). aXqua reads them the same way."""
    if value is None:
        return []
    if isinstance(value, str):
        parts = value.strip().strip("[]").split(";" if ";" in value else ",")
        return [part.strip() for part in parts if part.strip()]
    return list(value) if isinstance(value, (list, tuple)) else [value]


def number(value) -> float | None:
    """A number of the case, with a decimal point or a decimal comma; None for anything else."""
    try:
        return float(str(value).replace(",", "."))
    except ValueError:
        return None


def shown(values) -> str:
    """Numbers as the entry shows them, with all the digits they have. What is no number is shown as it is, so that it can be mended."""
    return ", ".join(str(v) if number(v) is None else f"{number(v):.10g}" for v in entries(values))


def outflow_levels(text: str, discharges: list[float]) -> list[float]:
    """The outflow levels of an entry, one for each of the *discharges* or none."""
    if UNKNOWN in text:
        raise ValueError(f"Outflow levels: enter the level where {UNKNOWN} stands, one for each discharge in the same order. Or leave the entry empty, then aXqua derives the levels.")
    levels = numbers(text, "Outflow levels", positive=False)
    if levels and len(levels) != len(discharges):
        raise ValueError(f"Outflow levels: there are {len(levels)} levels for {len(discharges)} discharges. Enter one for each discharge in the same order, or none.")
    return levels


def moved_levels(before: list[float], levels: str, discharges: list[float]) -> str:
    """The entry *levels* after the discharges changed from *before* to *discharges*: every level stays with its discharge, and a new discharge gets :data:`UNKNOWN`."""
    parts = [part.strip() for part in (levels.split(";") if ";" in levels else levels.split(",")) if part.strip()]
    if not parts or len(parts) != len(before):
        return levels
    known = dict(zip(before, parts))
    return ("; " if ";" in levels else ", ").join(known.get(q, UNKNOWN) for q in discharges)


def changed(settings: dict, before: dict) -> dict:
    """The entries of *settings* that are not those of *before*. Only what the user changed is written into the case."""
    return {key: value for key, value in settings.items() if key not in before or before[key] != value}


def with_settings(data: dict, settings: dict) -> dict:
    """The case *data* with the entries of the block ``ecohydraulics`` changed. An empty value takes an entry out, so that the default applies again."""
    data = dict(data)
    block = dict(data.get("ecohydraulics") or {})
    for key, value in settings.items():
        if value in (None, "", []):
            block.pop(key, None)
        else:
            block[key] = value
    if block:
        data["ecohydraulics"] = block
    else:
        data.pop("ecohydraulics", None)
    return data


def map_files(files) -> list[str]:
    """The files of an evaluation that are map layers."""
    return [str(f) for f in files or [] if Path(str(f)).suffix.lower() in (".gpkg", ".slf")]


def figure(files) -> str:
    """The figure of an evaluation."""
    return next((str(f) for f in files or [] if str(f).lower().endswith(".png")), "")


def states(info: dict) -> list[str]:
    """One line per discharge of the case: simulated or not, and whether it became steady."""
    lines = []
    for run in info.get("runs") or []:
        text = f"{float(run['discharge']):g} m3/s: " + ("simulated" if run.get("steady") else "simulated, not steady")
        notes = [note for note in run.get("notes") or [] if "Not steady" in note]
        lines.append(text + (f". {notes[-1]}" if notes else ""))
    old = {float(q) for q in info.get("out_of_date") or []}
    return lines + [f"{float(q):g} m3/s: " + ("simulated before the last build, calibration or change of the outflow levels, to be repeated" if float(q) in old else "not simulated yet") for q in info.get("open") or []]


__all__ = ["UNKNOWN", "changed", "entries", "figure", "map_files", "moved_levels", "number", "numbers", "outflow_levels", "shown", "states", "with_settings"]
