"""Suspended sediment of GAIA in the finite volumes of TELEMAC-2D: a corrected coupling.

GAIA gives TELEMAC-2D the erosion and the settling velocity of every suspended class, and TELEMAC transports the class as a tracer. Up to v9.1 the finite-volume kernel takes both explicitly from the start of the time step (``init_trac.f``), which goes wrong in the thin water of a storm on a field:

* a class that settles through more than the water depth in one step deposits more than the water contains. The concentration turns negative, changes its sign from step to step and grows until TELEMAC stops the run (sand of 0.15 mm settles 4 mm in a step of 0.25 s);
* below GAIA's minimum depth (``MINIMAL VALUE OF THE WATER HEIGHT``, 1 mm) nothing settles any more, so a film that soaks into the soil concentrates its sediment without a limit;
* the bed receives the settling velocity times the concentration at the *end* of the step (``fv_balance.f``), the water loses that at its start, so sediment is created or lost between the two.

The corrected coupling divides erosion and settling by ``1 + w dt / h``, which is the implicit form: it is stable for every depth and keeps the equilibrium concentration. Water that soaks into the soil or evaporates leaves its sediment at the surface, suspended sediment also settles below the minimum depth, and the bed receives what the water loses.

**How it gets into a run.** The two routines are TELEMAC's (GPL-3), so aXqua (BSD-3) does not contain them. :func:`write_routines` reads them from the TELEMAC installation of the user, inserts the lines of this module and writes the copies into the ``FORTRAN FILE`` folder of the case, where they replace the originals for this case only; TELEMAC is not changed or built again. Where a file does not have the lines the insertion looks for (another version, or a release with a correction of its own), nothing is written and a warning says so.

Checked on a V-shaped catchment of 60 by 50 m with a loam that erodes easily (2026-12-23): TELEMAC's own coupling stopped after 300 s with 2559 g/l; the corrected one ran to the end, and erosion minus deposition, summed over all 4461 steps, was 2.988 kg against the 3.035 kg that the tracers gained. With the last correction left out, it was 4.601 kg.
"""

from __future__ import annotations

import functools
import logging
from pathlib import Path

from axqua.solvers.telemac.turbulence_fortran import MARKER, is_generated

log = logging.getLogger("axqua")

#: The routines, with their place in the sources of TELEMAC.
PREP, BALANCE = "prep_advection_gaia.f", "fv_balance.f"
SOURCES = {PREP: "gaia", BALANCE: "telemac2d"}
ROUTINES = tuple(SOURCES)

_KEEP = """\
!     AXQUA: THE SETTLING VELOCITY BEFORE THE CLIPPING
      IF(.NOT.ALLOCATED(AXQ_WD)) ALLOCATE(AXQ_WD(NPOIN))
      DO I=1,NPOIN
        AXQ_WD(I)=MAX(FLUDPT%ADR(J)%P%R(I),0.D0)
      ENDDO
!
"""
_IMPLICIT = """\
!     AXQUA: THE FINITE VOLUMES TAKE THE SOURCE EXPLICITLY. HERE IT
!     GETS THE IMPLICIT FORM: WATER THAT SOAKS INTO THE SOIL LEAVES
!     ITS SEDIMENT AT THE SURFACE, THE REST SETTLES IN WHAT REMAINS.
!     BELOW HMIN NOTHING ERODES, BUT THE SUSPENSION STILL SETTLES
      DO I=1,NPOIN
        IF(HN_TEL%R(I).GT.1.D-9) THEN
          AXQ_R=0.D0
          IF(AXQ_RAIN) AXQ_R=MAX(-AXQ_PLUIE%R(I),0.D0)*DT
          AXQ_R=MIN(AXQ_R,HN_TEL%R(I))
          AXQ_H=HN_TEL%R(I)-AXQ_R
          AXQ_F=AXQ_H/MAX(AXQ_H+AXQ_WD(I)*DT,1.D-30)
          FLUER_ADV%R(I)=FLUER_ADV%R(I)*AXQ_F
          FLUER%ADR(J)%P%R(I)=FLUER%ADR(J)%P%R(I)*AXQ_F
          FLUDPT%ADR(J)%P%R(I)=AXQ_WD(I)*AXQ_F+AXQ_R/DT
          FLUDPT_ADV%R(I)=-FLUDPT%ADR(J)%P%R(I)
        ENDIF
      ENDDO
!
"""
_USE = "      USE DECLARATIONS_TELEMAC2D, ONLY : AXQ_PLUIE=>PLUIE,AXQ_RAIN=>RAIN\n"
_DECLARE = ("      DOUBLE PRECISION AXQ_F,AXQ_R,AXQ_H\n"
            "      DOUBLE PRECISION, ALLOCATABLE, SAVE :: AXQ_WD(:)\n")

#: Per routine what is replaced: a text that occurs once in TELEMAC's file, and what takes its place.
CHANGES = {
    PREP: (
        ("      USE DECLARATIONS_GAIA\n", _USE + "      USE DECLARATIONS_GAIA\n"),
        ("!     CLIPPING OF EROSION AND DEPOSITION ACCORDING TO HMIN\n",
         _KEEP + "!     CLIPPING OF EROSION AND DEPOSITION ACCORDING TO HMIN\n"),
        ("      IF(OPTBAN.NE.0) THEN\n        CALL CPSTVC(HN_TEL,T1)\n",
         _IMPLICIT + "      IF(OPTBAN.NE.0) THEN\n        CALL CPSTVC(HN_TEL,T1)\n"),
    ),
    BALANCE: (
        ("Y=FLUDPT%ADR(ISUSP)%P,Z=T%ADR(ITRAC)%P)",
         "Y=FLUDPT%ADR(ISUSP)%P,Z=AXQ_TN%ADR(ITRAC)%P)"),
        ("      USE DECLARATIONS_TELEMAC, ONLY:COUPLING\n",
         "      USE DECLARATIONS_TELEMAC2D, ONLY:AXQ_TN=>TN\n"
         "      USE DECLARATIONS_TELEMAC, ONLY:COUPLING\n"),
    ),
}


def needed(cfg, finite_volumes: bool) -> bool:
    """Whether a run of the case transports suspended sediment in the finite volumes."""
    return bool(finite_volumes) and int(cfg.morphodynamics.suspended_classes) > 0


def corrected(name: str, source: str) -> str | None:
    """TELEMAC's routine *name* with the corrected coupling, or None where *source* does not have the lines the insertion looks for."""
    text = source.replace("\r\n", "\n")
    for old, new in CHANGES[name]:
        if text.count(old) != 1:
            return None
        text = text.replace(old, new)
    if name == PREP:
        # after the last declaration, before the first statement
        lines = text.splitlines(keepends=True)
        last = max(i for i, line in enumerate(lines) if line.startswith(
            ("      DOUBLE PRECISION", "      TYPE(BIEF_OBJ)", "      INTEGER", "      LOGICAL")) and "AXQ" not in line)
        while lines[last + 1].startswith("     &"):
            last += 1
        lines.insert(last + 1, _DECLARE)
        text = "".join(lines)
    head = (f"{MARKER} {name[:-2].upper()} of the TELEMAC installation\n"
            "!     with the corrected coupling of suspended sediment in the\n"
            "!     finite volumes. TELEMAC is free software under the GPL-3,\n"
            "!     and so is this copy. The lines of aXqua have AXQ names.\n")
    return head + text


@functools.lru_cache(maxsize=8)
def _installed(key, runtime) -> dict[str, str]:
    """The routines as the installation of *runtime* has them, read by its own Python: the folder may lie inside WSL."""
    code = ("import os, sys\n"
            "root = os.path.join(os.environ['HOMETEL'], 'sources')\n"
            f"for name, folder in {sorted(SOURCES.items())!r}:\n"
            "    with open(os.path.join(root, folder, name), encoding='latin-1') as f:\n"
            "        text = f.read()\n"
            "    sys.stdout.write('@@AXQUA ' + name + '\\n' + text.encode('ascii', 'replace').decode() + '\\n@@END\\n')\n")
    found = runtime.python(code, check=False)
    out = {}
    for part in (found.stdout or "").split("@@AXQUA ")[1:]:
        name, _, rest = part.partition("\n")
        out[name.strip()] = rest.rpartition("\n@@END")[0]
    return out


def installed_routines(cfg) -> dict[str, str]:
    """The routines from the TELEMAC installation of the case, empty where it cannot be read."""
    from axqua.env import TelemacRuntime

    try:
        runtime = TelemacRuntime(cfg.telemac)
        return _installed(str(runtime.pysource), runtime)
    except Exception as exc:                      # noqa: BLE001 - a build needs no installation
        log.debug("the sources of TELEMAC could not be read: %s", exc)
        return {}


def write_routines(cfg, finite_volumes: bool) -> Path | None:
    """Write the corrected routines into the ``FORTRAN FILE`` folder of the case where its run needs them, and remove them where not; returns the folder when they are there."""
    try:
        folder = Path(cfg.model_path(cfg.user_fortran_dir))
    except Exception:                            # noqa: BLE001 - bare test configs
        return None
    if not needed(cfg, finite_volumes):
        for name in ROUTINES:
            if is_generated(folder / name):
                (folder / name).unlink()
        return None
    sources = installed_routines(cfg)
    texts = {name: corrected(name, sources[name]) if name in sources else None for name in ROUTINES}
    missing = [name for name, text in texts.items() if text is None]
    if missing:
        log.warning("the coupling of the suspended sediment could not be corrected: %s of the TELEMAC installation %s. "
                    "The run uses TELEMAC's own coupling, whose concentrations can grow without a limit where the water is a few millimeters deep",
                    " and ".join(missing), "cannot be read" if not sources else "differ from the version aXqua knows")
        for name in ROUTINES:
            if is_generated(folder / name):
                (folder / name).unlink()
        return None
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in texts.items():
        path = folder / name
        if path.exists() and not is_generated(path):
            log.warning("%s is not aXqua's; it is used as it is", path)
            continue
        path.write_text(text, encoding="ascii")
    log.info("  suspended sediment: corrected coupling with the finite volumes (%s)", ", ".join(ROUTINES))
    return folder
