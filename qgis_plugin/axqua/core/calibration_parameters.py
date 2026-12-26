"""The calibration parameters window as data: how its choices go into the case file.

Pure Python, no Qt: the window (:mod:`..gui.calibration_parameters_wizard`) shows the answer of ``axqua calibration <case> --parameters`` and calls :func:`merged` with what the user chose; the plugin then writes the result through ``axqua case write``.

Three kinds of parameter, written to three places:

* the roughness zones are in the roughness table of the case, which the window does not write;
* the outflow level is ``calibration.outflow_slope`` or ``calibration.outflow_offset`` (``[min, max]``), never both;
* further parameters are entries ``{name, min, max}`` of ``calibration.parameters``; an entry for a roughness zone there (``zone<N>``, the way before the roughness table) is kept as it was.
"""

from __future__ import annotations

import math

#: The ways to calibrate the outflow level, as the window offers them.
OUTFLOW_KINDS = ("none", "slope", "offset")
#: The setting of each way.
OUTFLOW_KEYS = {"slope": "outflow_slope", "offset": "outflow_offset"}


def parse_range(low_text: str, high_text: str, *, positive: bool = False) -> tuple[float, float]:
    """Two typed numbers as ``(min, max)``; :class:`ValueError` with a sentence otherwise. A decimal comma is read as a point."""
    try:
        low, high = (float(str(text).strip().replace(",", ".")) for text in (low_text, high_text))
    except ValueError:
        raise ValueError("Enter two numbers, for example 1.0e-5 and 2.0e-3.") from None
    if not (math.isfinite(low) and math.isfinite(high)):
        raise ValueError("Enter two finite numbers.")
    if not high > low:
        raise ValueError("The largest value must be larger than the smallest.")
    if positive and not low > 0:
        raise ValueError("An energy slope is larger than 0.")
    return low, high


def merged(data: dict, outflow: str, outflow_range: tuple[float, float] | None,
           further: list[dict]) -> dict:
    """The case file *data* with the outflow level and the further parameters as chosen.

    *outflow* is one of :data:`OUTFLOW_KINDS`; *further* the chosen entries ``{name, min,
    max}`` (a ``comment`` is kept). Every other entry of the block ``calibration`` stays
    as it was, and so do the entries of ``calibration.parameters`` for roughness zones.
    """
    if outflow not in OUTFLOW_KINDS:
        raise ValueError(f"unknown way to calibrate the outflow level: {outflow!r}")
    data = dict(data or {})
    block = dict(data.get("calibration") or {})
    for key in OUTFLOW_KEYS.values():
        block.pop(key, None)
    if outflow != "none":
        if outflow_range is None:
            raise ValueError("The outflow level needs a range.")
        block[OUTFLOW_KEYS[outflow]] = [float(outflow_range[0]), float(outflow_range[1])]
    kept = [dict(entry) for entry in block.get("parameters") or []
            if str(entry.get("name", "")).strip().lower().startswith("zone")]
    earlier = {str(entry.get("name", "")).strip(): entry
               for entry in block.get("parameters") or []}
    chosen = []
    for entry in further:
        name = str(entry["name"]).strip()
        row = {"name": name, "min": float(entry["min"]), "max": float(entry["max"])}
        comment = entry.get("comment") or (earlier.get(name) or {}).get("comment")
        if comment:
            row["comment"] = comment
        chosen.append(row)
    if kept or chosen:
        block["parameters"] = kept + chosen
    else:
        block.pop("parameters", None)
    data["calibration"] = block
    return data


def summary(outflow: str, outflow_range: tuple[float, float] | None,
            further: list[dict]) -> list[str]:
    """What Save writes, one line per setting."""
    lines = []
    if outflow == "none":
        lines.append("Outflow level: not calibrated (calibration.outflow_slope and "
                     "calibration.outflow_offset removed)")
    else:
        what = "energy slope at the outlet" if outflow == "slope" else "offset of the outflow level"
        unit = "" if outflow == "slope" else " m"
        low, high = outflow_range or (float("nan"), float("nan"))
        lines.append(f"Outflow level: {what} from {low:g} to {high:g}{unit} "
                     f"(calibration.{OUTFLOW_KEYS[outflow]})")
    if further:
        lines += [f"{entry['name']}: {float(entry['min']):g} to {float(entry['max']):g} "
                  "(calibration.parameters)" for entry in further]
    else:
        lines.append("No further parameters (calibration.parameters keeps only roughness "
                     "zones, if it has any)")
    return lines


def zones_advice(zones: list[dict]) -> str:
    """What to write into the roughness table while it gives no zone a range: a table of one ks per zone is complete for a simulation, and says nothing about a calibration."""
    if not zones or any(zone.get("calibrated") for zone in zones):
        return ""
    zone = zones[0]
    low, high = (f"{factor * float(zone['ks']):.2g}" for factor in (0.3, 1.7))
    what = "ks in meters" if zone.get("unit", "m") else f"{zone.get('symbol') or 'roughness'} value"
    return (f"The roughness table calibrates no zone yet. Add the columns ks_min and ks_max to the table, and enter the smallest and the largest {what} for each zone that the "
            f"calibration should vary, for example {low} and {high} for zone {zone['zone']}. A zone without these values stays fixed.")


def zone_text(zone: dict) -> str:
    """One roughness zone of the table, as the window lists it."""
    symbol = zone.get("symbol", "ks")
    metric = zone.get("unit", "m") == "m"               # a Manning or Strickler value has no length

    def value(key: str) -> str:
        return f"{(100 if metric else 1) * float(zone[key]):g}"

    unit = " cm" if metric else ""
    if zone.get("calibrated"):
        return f"{symbol} calibrated between {value('ks_min')} and {value('ks_max')}{unit}" + (" (range of the case file)" if zone.get("source") == "case" else "")
    return f"{symbol} fixed at {value('ks')}{unit}"
