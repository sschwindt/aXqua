"""What the window *Ecohydraulics* does with its entries, without Qt: read numbers, change the case, find the layers of a result."""

from __future__ import annotations

from pathlib import Path


def numbers(text: str, what: str, *, count: int | None = None) -> list[float]:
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
            if value <= 0:
                raise ValueError(f"{what}: {word} is not larger than 0.")
            out.append(value)
    if count is not None and out and len(out) != count:
        raise ValueError(f"{what}: enter {count} numbers, the low and the high discharge.")
    return out


def shown(values) -> str:
    """Numbers as the entry shows them."""
    return ", ".join(f"{float(v):g}" for v in values or [])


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
    return lines + [f"{float(q):g} m3/s: not simulated yet" for q in info.get("open") or []]


__all__ = ["figure", "map_files", "numbers", "shown", "states", "with_settings"]
