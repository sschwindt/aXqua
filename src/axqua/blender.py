"""A Blender model as the geometry of a case.

A structure that is planned often exists as a Blender file and not as a drawing or a survey. This module reads such a file once, with Blender itself, and turns its objects into the parts of the block ``surfaces`` (:mod:`axqua.core.surfaces`): one STL file per object under ``user-sources/cad/<name of the model>/`` and one entry with its role in the case file. From there on, nothing knows that Blender was involved, so a workstation that computes the case needs no Blender.

**The role of an object** comes from, in this order, its custom property ``axqua``, its name, and the names of its collections. In a name, the last word that aXqua knows decides, because the noun stands last: an "inlet wall" is a wall and a "bridge pier 2" is a pier (:data:`ROLE_WORDS`). An object without a known word is left out and reported; nothing is guessed, because a forgotten railing in the terrain model is harder to find than a message.

**Nothing in the file is executed.** A Blender file can contain Python code that runs when it is opened. Blender is started with ``--disable-autoexec`` and without the add-ons and settings of the user.

**Coordinates.** Blender stores them with seven digits, so a model drawn in UTM coordinates has lost its decimeters already. Models are therefore drawn near the origin. The add-on BlenderGIS records which map coordinates the origin has, and those become ``surfaces.dx`` and ``surfaces.dy``; otherwise, the shift is entered by hand or the case is computed in its own coordinates.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from axqua.config import SURFACE_ROLES
from axqua.core import errors

log = logging.getLogger("axqua")

#: The program, where it is not found by itself.
ENVIRONMENT = "AXQUA_BLENDER"
#: Where the parts go, relative to the folder of the case file.
FOLDER = Path("user-sources") / "cad"
#: Beside the parts: which model they are from and what became of each object.
RECORD = "objects.json"
#: Seconds for opening and converting a model.
TIMEOUT = 1800
#: Farther from the origin than this [m], the coordinates of Blender are coarser than 8 mm.
FAR_FROM_ORIGIN = 1.0e5

#: The words of a name and the role they stand for. A word also counts with an ending ("walls", "pier2").
ROLE_WORDS: dict[str, tuple[str, ...]] = {
    "bed": ("bed", "riverbed", "terrain", "ground", "channel", "floor", "ramp", "weir", "dam", "sill", "embankment", "levee", "boulder", "rock", "stone"),
    "wall": ("wall", "sidewall", "floodwall", "baffle", "building", "house"),
    "pier": ("pier", "pillar", "column", "pile"),
    "abutment": ("abutment",),
    "deck": ("deck", "slab", "soffit", "ceiling", "roof", "girder"),
    "inflow": ("inflow", "inlet"),
    "outflow": ("outflow", "outlet"),
    "roi": ("roi", "outline", "domain"),
    "ignore": ("ignore", "air", "sky", "reference"),
}


class BlenderError(errors.GeodataError):
    """The model could not be read."""


@dataclass
class Model:
    """What was read from a Blender file."""

    path: Path
    parts: list[dict]                          # the entries of surfaces.parts, files as absolute paths
    objects: list[dict]                        # every object with its role and where the role is from
    dx: float = 0.0                            # map coordinates of the origin of the model
    dy: float = 0.0
    epsg: int | None = None                    # as recorded by BlenderGIS
    notes: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        out = [f"{self.path.name}: {len(self.parts)} of {len(self.objects)} objects are used"]
        for item in self.objects:
            size = " x ".join(f"{high - low:.2f}" for low, high in zip(item["low"], item["high"]))
            out.append(f"  {item['role'] or 'left out':9s} {item['name']} ({size} m, {item['triangles']} triangles)")
        return out + self.notes


def find_blender() -> Path:
    """The Blender program of this computer."""
    named = os.environ.get(ENVIRONMENT)
    if named:
        if Path(named).is_file():
            return Path(named)
        raise BlenderError(f"{ENVIRONMENT} names {named}, which does not exist", subject=ENVIRONMENT,
                           remedy="Correct the variable, or remove it so that aXqua looks for Blender itself.")
    found = shutil.which("blender")
    if found:
        return Path(found)
    places = []
    if sys.platform == "win32":
        root = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Blender Foundation"
        places = sorted(root.glob("Blender */blender.exe"), reverse=True)
    elif sys.platform == "darwin":
        places = [Path("/Applications/Blender.app/Contents/MacOS/Blender")]
    for place in places:
        if place.is_file():
            return place
    raise BlenderError("Blender was not found on this computer", subject=ENVIRONMENT,
                       remedy=f"Install Blender (blender.org), or name the program in the environment variable {ENVIRONMENT}. "
                              "Alternatively, export the objects as STL files and enter them under surfaces.parts.")


def role_by_words(text: str) -> str:
    """The role that the last known word of *text* names, else an empty text."""
    for word in reversed(re.findall(r"[a-z]+", str(text).lower())):
        for role, known in ROLE_WORDS.items():
            if word in known or any(word == name + "s" for name in known):
                return role
    return ""


def role_of(item: dict) -> tuple[str, str]:
    """The role of an object and where it is from: ``property``, ``name``, ``collection`` or nothing."""
    given = str((item.get("properties") or {}).get("axqua") or "").strip().lower()
    if given:
        role = given if given in SURFACE_ROLES else role_by_words(given)
        if not role:
            raise BlenderError(f"the object {item['name']!r} has the custom property axqua = {given!r}, which is no role", subject=item["name"],
                               remedy="Use one of: " + ", ".join(SURFACE_ROLES) + ".")
        return role, "property"
    role = role_by_words(item["name"])
    if role:
        return role, "name"
    for collection in item.get("collections") or ():
        role = role_by_words(collection)
        if role:
            return role, "collection"
    return "", ""


def _run(blend: Path, folder: Path, program: Path) -> dict:
    """Let Blender write the objects of *blend* into *folder*. Returns its list."""
    command = [str(program), "--background", "--factory-startup", "--disable-autoexec", str(blend),
               "--python-exit-code", "3", "--python", str(Path(__file__).with_name("blender_export.py")), "--", str(folder)]
    # Blender brings its own Python and libraries; those of the environment aXqua runs in do not fit them
    environment = {key: value for key, value in os.environ.items() if key not in ("PYTHONHOME", "PYTHONPATH", "LD_LIBRARY_PATH")}
    try:
        done = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=TIMEOUT, env=environment, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BlenderError(f"Blender could not read {blend.name}: {exc}", subject=str(blend), remedy=f"Open the file in Blender ({program}) and check that it loads.") from exc
    listing = folder / RECORD
    if done.returncode or not listing.is_file():
        said = [line for line in (done.stdout + "\n" + done.stderr).splitlines() if line.strip()][-5:]
        raise BlenderError(f"Blender could not read {blend.name} (exit status {done.returncode}): " + " | ".join(said), subject=str(blend),
                           remedy="Open the file in Blender and check that it loads. A file that was saved with a newer Blender needs that version.")
    return json.loads(listing.read_text(encoding="utf-8"))


def _roughness(objects: list[dict], notes: list[str]) -> None:
    """``ks`` and ``zone_id`` of the bed objects: a value without a zone gets one, equal values share it."""
    bed = [item for item in objects if item["role"] == "bed"]
    taken = {}
    for item in bed:
        ks, zone = item["properties"].get("ks"), item["properties"].get("zone_id")
        if ks is None:
            continue
        try:
            item["ks"], item["zone_id"] = float(ks), None if zone is None else int(zone)
        except (TypeError, ValueError):
            raise BlenderError(f"the object {item['name']!r} has ks = {ks!r} and zone_id = {zone!r}; both have to be numbers", subject=item["name"], remedy="Correct the custom properties in Blender.") from None
        if not item["ks"] > 0:
            raise BlenderError(f"the object {item['name']!r} has ks = {ks}; a roughness is above 0 m", subject=item["name"], remedy="Correct the custom property in Blender.")
        if item["zone_id"] is not None:
            taken[item["zone_id"]] = item["ks"]
    for item in bed:
        if item.get("ks") is not None and item["zone_id"] is None:
            item["zone_id"] = next((z for z, ks in taken.items() if ks == item["ks"]), max(taken, default=0) + 1)
            taken[item["zone_id"]] = item["ks"]
    without = [item["name"] for item in bed if item.get("ks") is None]
    if taken and without:
        notes.append("no roughness ks is given for " + ", ".join(without) + "; they get the default of the case")


def read_model(blend: str | os.PathLike, folder: str | os.PathLike, *, program: str | os.PathLike | None = None, epsg: int | None = None) -> Model:
    """Read *blend* and write its parts into *folder*, which is emptied of the parts of an earlier reading first.

    *epsg* is the coordinate reference system of the case, against which the one recorded by BlenderGIS is checked.
    """
    blend, folder = Path(blend).expanduser().resolve(), Path(folder).expanduser().resolve()
    if not blend.is_file():
        raise BlenderError(f"{blend} does not exist", subject=str(blend), remedy="Check the name of the file.")
    program = Path(program) if program else find_blender()
    # beside the target and not in /tmp, which a Blender installed as a snap cannot see
    folder.parent.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="reading-", dir=folder.parent))
    try:
        answer = _run(blend, scratch, program)
        objects, notes = answer["objects"], []
        for item in objects:
            item["role"], item["role_from"] = role_of(item)
        unknown = [item["name"] for item in objects if not item["role"]]
        if unknown:
            notes.append("left out, because neither the name nor the collection says what they are: " + ", ".join(unknown)
                         + ". Name them after their role (" + ", ".join(role for role in SURFACE_ROLES if role != "ignore") + ") or give them the custom property axqua")
        if answer.get("hidden"):
            notes.append("left out, because they are hidden in Blender: " + ", ".join(answer["hidden"]))
        if not any(item["role"] == "bed" for item in objects):
            raise BlenderError(f"{blend.name} has no object for the riverbed (its objects: " + (", ".join(item["name"] for item in objects) or "none") + ")", subject=str(blend),
                               remedy="Name the terrain or the channel floor \"bed\" or \"terrain\", put it in a collection of that name, or give it the custom property axqua with the value bed.")
        _roughness(objects, notes)
        farthest = max(abs(value) for item in objects if item["role"] not in ("", "ignore") for value in (*item["low"][:2], *item["high"][:2]))
        if farthest > FAR_FROM_ORIGIN:
            notes.append(f"the model lies {farthest / 1000:.0f} km from the origin of Blender, which stores coordinates with seven digits: they are only exact to about {farthest * 6e-8:.2g} m there. "
                         "Move the model near the origin and enter the shift as surfaces.dx and surfaces.dy")
        for role, where in (("inflow", "enters"), ("outflow", "leaves")):
            if not any(item["role"] == role for item in objects):
                notes.append(f"no object says where the water {where}: draw a vertical plane across the flow and name it \"{role}\", or draw the line in QGIS (boundaries.liquid_boundaries)")
        parts = []
        model = Model(path=blend, parts=parts, objects=objects, notes=notes)
        _georeference(model, answer.get("scene") or {}, epsg)
        # from here on the folder changes: whatever can refuse the model has done so
        for old in folder.glob("*.stl") if (folder / RECORD).is_file() else ():
            old.unlink()
        folder.mkdir(parents=True, exist_ok=True)
        for item in objects:
            if item["role"] in ("", "ignore"):
                continue
            target = folder / item["file"]
            shutil.move(scratch / item["file"], target)
            part = {"file": str(target), "role": item["role"], "name": item["name"]}
            if item.get("ks") is not None:
                part.update(zone_id=item["zone_id"], ks=item["ks"])
            parts.append(part)
        (folder / RECORD).write_text(json.dumps({"model": str(blend), "modified": blend.stat().st_mtime, "blender": answer["blender"], "objects": objects}, indent=1), encoding="utf-8")
        return model
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _georeference(model: Model, scene: dict, epsg: int | None) -> None:
    """The map coordinates of the origin, as the add-on BlenderGIS records them in the scene."""
    if scene.get("crs x") is None or scene.get("crs y") is None:
        return
    model.dx, model.dy = float(scene["crs x"]), float(scene["crs y"])
    code = re.search(r"(\d{4,5})\s*$", str(scene.get("SRID") or ""))
    model.epsg = int(code.group(1)) if code else None
    if epsg and model.epsg and model.epsg != epsg:
        raise BlenderError(f"the model is placed on the map in EPSG:{model.epsg} and the case uses EPSG:{epsg}", subject="project.crs_epsg",
                           remedy="Change the coordinate reference system of the scene in BlenderGIS, or that of the case.")
    model.notes.append(f"the origin of the model has the map coordinates {model.dx:.2f}, {model.dy:.2f} (recorded by BlenderGIS)")


def changed_since(parts) -> list[str]:
    """Models that were saved again after *parts* (files) were read from them, where the model is on this computer."""
    out = []
    for folder in sorted({Path(part).parent for part in parts}):
        try:
            record = json.loads((folder / RECORD).read_text(encoding="utf-8"))
            if Path(record["model"]).stat().st_mtime > float(record["modified"]) + 1.0:
                out.append(record["model"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return out


def enter_in_case(case: str | os.PathLike, model: Model) -> Path | None:
    """Enter the parts of *model* in the block ``surfaces`` of a case file. Returns the backup of the file, if one was made."""
    from axqua.casecli import _write
    from axqua.core.casecheck import read_raw

    case = Path(case).expanduser().resolve()
    raw = read_raw(case)
    block = raw.get("surfaces") or {}
    block["parts"] = case_parts(model, case.parent)
    if model.dx or model.dy:
        block.update(dx=model.dx, dy=model.dy)
    raw["surfaces"] = block
    return _write(case, raw)


def case_parts(model: Model, folder: Path) -> list[dict]:
    """The entries for ``surfaces.parts``, with the files relative to the case where they are below it."""
    out = []
    for part in model.parts:
        file = Path(part["file"])
        try:
            file = file.relative_to(Path(folder).resolve())
        except ValueError:
            pass
        out.append({**part, "file": file.as_posix()})
    return out
