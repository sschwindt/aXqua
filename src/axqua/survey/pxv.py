"""Starter project files for pXv: what the survey plan knows about a hover station, in the file pXv reads.

`pXv <https://github.com/sschwindt/pXv>`_ turns the video of a hovering drone into surface velocities, and one YAML file describes a run of it completely. The plan already knows the coordinate system, the height of the take-off point above the water, how many frames to skip so that a tracer moves a distance that can be tracked, and how large a tracer is in the picture. What only the video shows (where the water and the dry banks are) is left to the person who evaluates it. Keys that are left out keep the defaults of pXv, which refuses keys it does not know, so only keys of its documented schema are written.
"""

from __future__ import annotations

import math
from pathlib import Path

from axqua.survey.settings import AirborneSettings

#: The vectors of a video are averaged over cells of this size [m].
CELL = 0.5


def project_name(station: int) -> str:
    return f"pxv-station-{int(station):02d}.yaml"


def project_text(station: dict, airborne: AirborneSettings, epsg: int, case: str = "") -> str:
    """The project file of one hover *station* of the plan."""
    number = int(station["station"])
    gsd = float(station["gsd_cm"]) / 100.0
    tracer = float(airborne.tracer_size) / gsd
    area = 0.25 * math.pi * tracer ** 2
    above = station.get("above_takeoff")
    offset = float(station["altitude"]) - float(above) if above is not None else 0.0
    height = (f"  water_offset_m: {offset:.2f}         # the take-off point lies this far above the water surface, from the terrain model: check it in the field, 2 m are 5 % of the velocity at 40 m\n"
              if above is not None else "  water_offset_m: 0.0          # SET THIS: how far the take-off point lies above the water surface; the plan does not know the level of the take-off point\n")
    title = f" of {case}" if case else ""
    return f"""# Starter project file for pXv, written by aXqua for hover station {number}{title}.
# After the flight:
#   1. Put the video and its flight record (SRT file) beside this file and correct video.path.
#   2. Open the file with "pxv gui {project_name(number)}" and draw the water to evaluate (analysis.include) and the dry banks the picture is stabilized on (stabilize.static_mask).
#   3. Run "pxv run {project_name(number)}", then convert the result with "axqua survey surface".
# The result is the velocity at the water surface only. It needs velocity profiles measured in the water beside it.
name: station-{number:02d}
video:
  path: station-{number:02d}.MP4
  step: {int(station["frame_step"])}                      # a tracer moves about {float(station["px_per_frame"]) * int(station["frame_step"]):.0f} pixels between two evaluated frames
stabilize:
  enabled: true
geometry:
  mode: camera                 # height, direction and lens from the flight record; without one use gcp with ground control points
  epsg: {int(epsg)}
{height}ptv:
  enabled: true
  detector: bright             # for the seeded tracers of {100 * airborne.tracer_size:g} cm, {tracer:.1f} pixels wide
  min_area_px: {max(int(0.25 * area), 2)}
  max_area_px: {max(int(6.0 * area), 20)}
piv:
  enabled: true
grid:
  cell_px: {max(int(round(CELL / gsd)), 16)}                  # cells of about {max(int(round(CELL / gsd)), 16) * gsd:.1f} m
export:
  outdir: station-{number:02d}
  gpkg: true
"""


def write_projects(folder: Path, stations: list[dict], airborne: AirborneSettings, epsg: int, case: str = "") -> list[str]:
    """One project file per station in *folder*. Returns the names of the files."""
    names = []
    for station in stations:
        (Path(folder) / project_name(station["station"])).write_text(project_text(station, airborne, epsg, case), encoding="utf-8")
        names.append(project_name(station["station"]))
    return names


__all__ = ["project_name", "project_text", "write_projects"]
