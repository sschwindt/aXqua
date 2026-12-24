"""Suspended sediment of GAIA in the finite volumes of TELEMAC-2D: a corrected coupling.

GAIA gives TELEMAC-2D the erosion and the settling velocity of every suspended class, and TELEMAC transports the class as a tracer. Up to v9.1 the finite-volume kernel takes both explicitly from the start of the time step (``init_trac.f``), which goes wrong in the thin water of a storm on a field:

* a class that settles through more than the water depth in one step deposits more than the water contains. The concentration turns negative, changes its sign from step to step and grows until TELEMAC stops the run (sand of 0.15 mm settles 4 mm in a step of 0.25 s);
* below GAIA's minimum depth (``MINIMAL VALUE OF THE WATER HEIGHT``, 1 mm) nothing settles any more, so a film that soaks into the soil concentrates its sediment without a limit;
* the bed receives the settling velocity times the concentration at the *end* of the step (``fv_balance.f``), the water loses that at its start, so sediment is created or lost between the two.

The corrected coupling divides erosion and settling by ``1 + w dt / h``, which is the implicit form: it is stable for every depth and keeps the equilibrium concentration. Water that soaks into the soil or evaporates leaves its sediment at the surface, suspended sediment also settles below the minimum depth, and the bed receives what the water loses.

**How it gets into a run.** aXqua has the correction as a patch of its own (:func:`axqua.install.recipes.telemac_sediment_patch`, GPL-3 as TELEMAC), which ``axqua install telemac`` applies before TELEMAC is compiled. A TELEMAC without it is corrected in the case: :func:`write_routines` reads the two routines from the installation, inserts the same lines and writes the copies into the ``FORTRAN FILE`` folder, where they replace the originals for this case only. Whether the installation has the correction is read from the compiled library, because sources can be changed without being compiled. Where a file does not have the lines the insertion looks for (another version, or a release with a correction of its own), nothing is written and a warning says so.

The lines are in ``init_trac.f``, which only the finite volumes call, and not in GAIA's ``prep_advection_gaia.f``: TELEMAC compiles GAIA before TELEMAC-2D, so GAIA cannot use the rain and the time step of TELEMAC-2D.

Checked on a V-shaped catchment of 60 by 50 m with a loam that erodes easily (2026-12-23): TELEMAC's own coupling stopped after 300 s with 2559 g/l; the corrected one ran to the end, and erosion minus deposition, summed over all 4461 steps, was 2.988 kg against the 3.035 kg that the tracers gained. With the last correction left out, it was 4.601 kg.
"""

from __future__ import annotations

import functools
import logging
from pathlib import Path

from axqua.solvers.telemac.turbulence_fortran import MARKER, is_generated

log = logging.getLogger("axqua")

#: The routines, with their place in the sources of TELEMAC.
SOURCE_TERMS, BALANCE = "init_trac.f", "fv_balance.f"
SOURCES = {SOURCE_TERMS: "telemac2d", BALANCE: "telemac2d"}
ROUTINES = tuple(SOURCES)
#: The routine that an earlier aXqua copied instead of :data:`SOURCE_TERMS`; a copy of aXqua is removed.
FORMER = ("prep_advection_gaia.f",)
#: The routine of aXqua, by which a corrected source file and a corrected build of TELEMAC are recognized.
ROUTINE = "AXQ_SETTLING_FV"

#: The entry of :func:`installed_routines` that says that the compiled TELEMAC has the correction.
BUILT = "built-in"

#: aXqua's own routine, at the end of ``init_trac.f``: no file more in TELEMAC's list of sources.
SETTLING = """\
!> @brief Implicit form of the erosion and the settling of a suspended
!!        class of GAIA in the finite volumes (aXqua)
!!
!!        INIT_TRAC applies both explicitly from the start of the step,
!!        which is unstable where the class settles through more than
!!        the water depth in one step. Dividing them by 1+W*DT/H is the
!!        implicit form: stable at every depth, with the same
!!        equilibrium. Water that soaks into the soil or evaporates
!!        leaves its sediment at the surface, and the class also
!!        settles below HMIN, where nothing erodes.
!!
!! @param[in]     J         Number of the suspended class
      SUBROUTINE AXQ_SETTLING_FV(J)
!
      USE DECLARATIONS_GAIA, ONLY: FLUER,FLUER_ADV,FLUDPT,FLUDPT_ADV,
     &                             CSRATIO,XWC,SEDCO,TOBCW_MEAN,
     &                             TOCD_MUD0
      USE DECLARATIONS_TELEMAC2D, ONLY: HN,NPOIN,DT,RAIN,PLUIE
      IMPLICIT NONE
!
      INTEGER, INTENT(IN) :: J
!
      INTEGER I
      DOUBLE PRECISION W,R,H1,F
!
      DO I=1,NPOIN
        IF(HN%R(I).GT.1.D-9) THEN
!         THE SETTLING VELOCITY. GAIA SETS IT TO ZERO WHERE ITS OWN
!         DEPTH IS BELOW HMIN: THERE IT IS COMPUTED AS GAIA DOES
          W=FLUDPT%ADR(J)%P%R(I)
          IF(W.LE.0.D0) THEN
            W=XWC(J)*CSRATIO%ADR(J)%P%R(I)
            IF(SEDCO(J)) W=W*(1.D0-MIN(TOBCW_MEAN%R(I)
     &                        /MAX(TOCD_MUD0(J),1.D-30),1.D0))
          ENDIF
          W=MAX(W,0.D0)
!         THE WATER THAT LEAVES INTO THE SOIL OR THE AIR IN THIS STEP
          R=0.D0
          IF(RAIN) R=MIN(MAX(-PLUIE%R(I),0.D0)*DT,HN%R(I))
          H1=HN%R(I)-R
          F=H1/MAX(H1+W*DT,1.D-30)
          FLUER_ADV%R(I)=FLUER_ADV%R(I)*F
          FLUER%ADR(J)%P%R(I)=FLUER%ADR(J)%P%R(I)*F
          FLUDPT%ADR(J)%P%R(I)=W*F+R/DT
          FLUDPT_ADV%R(I)=-FLUDPT%ADR(J)%P%R(I)
        ENDIF
      ENDDO
!
!-----------------------------------------------------------------------
!
      RETURN
      END
"""

#: Per routine what is replaced: a text that occurs once in TELEMAC's file, and what takes its place.
CHANGES = {
    SOURCE_TERMS: (
        ("     &         TN%ADR(ITRAC)%P%R,KENT,FLBOR,HN,EMPT)\n",
         "     &         TN%ADR(ITRAC)%P%R,KENT,FLBOR,HN,EMPT)\n"
         f"          CALL {ROUTINE}(ISUSP)\n"),
    ),
    BALANCE: (
        ("Y=FLUDPT%ADR(ISUSP)%P,Z=T%ADR(ITRAC)%P)",
         "Y=FLUDPT%ADR(ISUSP)%P,Z=AXQ_TN%ADR(ITRAC)%P)"),
        ("      USE DECLARATIONS_TELEMAC, ONLY:COUPLING\n",
         "      USE DECLARATIONS_TELEMAC2D, ONLY:AXQ_TN=>TN\n"
         "      USE DECLARATIONS_TELEMAC, ONLY:COUPLING\n"),
    ),
}


def patched(name: str, source: str) -> str | None:
    """The source file *name* of TELEMAC with the corrected coupling, or None where it does not have the lines the insertion looks for. A file that is corrected already comes back as it is."""
    text = source.replace("\r\n", "\n")
    if (ROUTINE if name == SOURCE_TERMS else "AXQ_TN") in text:
        return text
    for old, new in CHANGES[name]:
        if text.count(old) != 1:
            return None
        text = text.replace(old, new)
    return text.rstrip("\n") + "\n" + SETTLING if name == SOURCE_TERMS else text


def needed(cfg, finite_volumes: bool) -> bool:
    """Whether a run of the case transports suspended sediment in the finite volumes."""
    return bool(finite_volumes) and int(cfg.morphodynamics.suspended_classes) > 0


def corrected(name: str, source: str) -> str | None:
    """The copy of TELEMAC's routine *name* for a case: :func:`patched` below a head that says what it is."""
    text = patched(name, source)
    if text is None:
        return None
    return (f"{MARKER} {name[:-2].upper()} of the TELEMAC installation\n"
            "!     with the corrected coupling of suspended sediment in the\n"
            "!     finite volumes. TELEMAC is free software under the GPL-3,\n"
            "!     and so is this copy. The lines of aXqua have AXQ names.\n") + text


@functools.lru_cache(maxsize=8)
def _installed(key, runtime) -> dict[str, str]:
    """The routines as the installation of *runtime* has them, and :data:`BUILT` where its build has the correction, read by its own Python: the folder may lie inside WSL."""
    code = ("import os, sys\n"
            "root = os.path.join(os.environ['HOMETEL'], 'sources')\n"
            f"for name, folder in {sorted(SOURCES.items())!r}:\n"
            "    with open(os.path.join(root, folder, name), encoding='latin-1') as f:\n"
            "        text = f.read()\n"
            "    sys.stdout.write('@@AXQUA ' + name + '\\n' + text.encode('ascii', 'replace').decode() + '\\n@@END\\n')\n"
            # the compiled TELEMAC, not its sources, says whether a run has the correction: sources may be patched and not built
            "import glob\n"
            "build = os.environ.get('BUILD_DIR') or ''\n"
            f"mark = {ROUTINE.lower()!r}.encode()\n"
            "for path in glob.glob(os.path.join(build, 'lib', '*telemac2d*')) + glob.glob(os.path.join(build, 'bin', '*telemac2d*')) if build else []:\n"
            "    if os.path.isfile(path):\n"
            "        with open(path, 'rb') as f:\n"
            "            if mark in f.read().lower():\n"
            f"                sys.stdout.write('@@AXQUA {BUILT}\\nyes\\n@@END\\n')\n"
            "                break\n")
    found = runtime.python(code, check=False)
    out = {}
    for part in (found.stdout or "").split("@@AXQUA ")[1:]:
        name, _, rest = part.partition("\n")
        out[name.strip()] = rest.rpartition("\n@@END")[0]
    return out


def installed_routines(cfg) -> dict[str, str]:
    """The routines from the TELEMAC installation of the case, with :data:`BUILT` where TELEMAC was compiled with the correction (:func:`axqua.install.recipes.telemac_sediment_patch`); empty where it cannot be read."""
    from axqua.env import TelemacRuntime

    try:
        runtime = TelemacRuntime(cfg.telemac)
        return _installed(str(runtime.pysource), runtime)
    except Exception as exc:                      # noqa: BLE001 - a build needs no installation
        log.debug("the sources of TELEMAC could not be read: %s", exc)
        return {}


def write_routines(cfg, finite_volumes: bool) -> Path | None:
    """Write the corrected routines into the ``FORTRAN FILE`` folder of the case where its run needs them, and remove them where not (no suspended sediment in the finite volumes, or a TELEMAC that was compiled with the correction); returns the folder when they are there."""
    try:
        folder = Path(cfg.model_path(cfg.user_fortran_dir))
    except Exception:                            # noqa: BLE001 - bare test configs
        return None
    def remove(names) -> None:
        for name in names:
            if is_generated(folder / name):
                (folder / name).unlink()

    remove(FORMER)
    if not needed(cfg, finite_volumes):
        remove(ROUTINES)
        return None
    sources = installed_routines(cfg)
    if BUILT in sources:
        remove(ROUTINES)
        log.info("  suspended sediment: this TELEMAC was compiled with aXqua's corrected coupling with the finite volumes")
        return None
    texts = {name: corrected(name, sources[name]) if name in sources else None for name in ROUTINES}
    missing = [name for name, text in texts.items() if text is None]
    if missing:
        log.warning("the coupling of the suspended sediment could not be corrected: %s of the TELEMAC installation %s. "
                    "The run uses TELEMAC's own coupling, whose concentrations can grow without a limit where the water is a few millimeters deep",
                    " and ".join(missing), "cannot be read" if not sources else "differ from the version aXqua knows")
        remove(ROUTINES)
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
