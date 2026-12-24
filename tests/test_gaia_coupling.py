"""The corrected coupling of suspended sediment in TELEMAC-2D's finite volumes (:mod:`axqua.solvers.telemac.gaia_coupling`): aXqua's patch of TELEMAC, and the copies in a case whose TELEMAC does not have it. The routines here are made up."""

from __future__ import annotations

import re
import subprocess
import sys
from types import SimpleNamespace

import pytest

from axqua.install import TELEMAC_TAG, recipes
from axqua.solvers.telemac import gaia_coupling

TERMS = """!> made up
      SUBROUTINE INIT_TRAC(SMTR)
      USE BIEF
      IMPLICIT NONE
          CALL PREP_ADVECTION_GAIA(U,V,0,1,
     &         ISUSP,LITBOR%ADR(ITRAC)%P%I,TBOR%ADR(ITRAC)%P%R,
     &         TN%ADR(ITRAC)%P%R,KENT,FLBOR,HN,EMPT)

          DO IS=1,NPOIN
          ENDDO
      RETURN
      END
"""
BALANCE = """      SUBROUTINE FV_BALANCE
      USE DECLARATIONS_TELEMAC, ONLY:COUPLING
      IMPLICIT NONE
            CALL OS('X=YZ    ',X=FLUDP%ADR(ISUSP)%P,
     &              Y=FLUDPT%ADR(ISUSP)%P,Z=T%ADR(ITRAC)%P)
      END
"""
SOURCES = {gaia_coupling.SOURCE_TERMS: TERMS, gaia_coupling.BALANCE: BALANCE}


def _case(tmp_path, classes=2):
    return SimpleNamespace(morphodynamics=SimpleNamespace(suspended_classes=classes), user_fortran_dir="user_fortran",
                           model_path=lambda name: tmp_path / name, telemac=None)


@pytest.fixture
def installation(monkeypatch):
    found = dict(SOURCES)
    monkeypatch.setattr(gaia_coupling, "installed_routines", lambda cfg: found)
    return found


def test_the_copies_have_the_corrected_coupling(tmp_path, installation):
    folder = gaia_coupling.write_routines(_case(tmp_path), True)
    terms, balance = ((folder / name).read_text() for name in gaia_coupling.ROUTINES)
    assert "Z=AXQ_TN%ADR(ITRAC)%P)" in balance and "ONLY:AXQ_TN=>TN" in balance
    lines = terms.splitlines()
    at = {text: next(i for i, line in enumerate(lines) if text in line) for text in ("HN,EMPT)", "CALL AXQ_SETTLING_FV(ISUSP)", "DO IS=1,NPOIN", "SUBROUTINE AXQ_SETTLING_FV(J)")}
    assert list(at.values()) == sorted(at.values())      # after GAIA has given its terms and before they are used
    assert all(len(line) <= 72 for text in (terms, balance) for line in text.splitlines())
    assert "GPL-3" in terms and "GPL-3" in balance


@pytest.mark.parametrize("classes, volumes", [(0, True), (2, False)])
def test_a_run_that_needs_no_correction_has_no_copies(tmp_path, installation, classes, volumes):
    folder = gaia_coupling.write_routines(_case(tmp_path), True)
    (folder / "own.f").write_text("      END\n")
    assert gaia_coupling.write_routines(_case(tmp_path, classes), volumes) is None
    assert [p.name for p in folder.iterdir()] == ["own.f"]


def test_a_telemac_that_was_compiled_with_the_correction_needs_no_copies(tmp_path, installation, caplog):
    """The compiled library counts: sources that have the patch and were not compiled are copied as they are."""
    folder = gaia_coupling.write_routines(_case(tmp_path), True)
    before = {name: (folder / name).read_text() for name in gaia_coupling.ROUTINES}
    installation.update({name: gaia_coupling.patched(name, text) for name, text in SOURCES.items()})
    assert gaia_coupling.write_routines(_case(tmp_path), True) == folder
    assert {name: (folder / name).read_text() for name in gaia_coupling.ROUTINES} == before
    installation[gaia_coupling.BUILT] = "yes"
    assert gaia_coupling.write_routines(_case(tmp_path), True) is None
    assert not list(folder.iterdir()) and not [r for r in caplog.records if r.levelname == "WARNING"]


def test_what_is_compiled_is_read_from_the_library(tmp_path):
    """The snippet that TELEMAC's own Python runs."""
    sources = tmp_path / "sources" / "telemac2d"
    sources.mkdir(parents=True)
    for name, text in SOURCES.items():
        (sources / name).write_text(text)
    library = tmp_path / "builds" / "one" / "lib" / "libtelemac2d.so"
    library.parent.mkdir(parents=True)

    class Runtime:
        def python(self, code, check):
            return subprocess.run([sys.executable, "-c", code], env={"HOMETEL": str(tmp_path), "BUILD_DIR": str(tmp_path / "builds" / "one")}, capture_output=True, text=True, check=True)

    for content, built in ((b"..init_trac_..", False), (b"..axq_settling_fv_..", True), (b"..__AXQ_SETTLING_FV..", True)):
        library.write_bytes(content)
        found = gaia_coupling._installed.__wrapped__("key", Runtime())
        assert found[gaia_coupling.SOURCE_TERMS].strip() == TERMS.strip() and (gaia_coupling.BUILT in found) is built


def test_a_routine_of_the_user_stays(tmp_path, installation):
    mine = tmp_path / "user_fortran" / gaia_coupling.BALANCE
    mine.parent.mkdir()
    mine.write_text("      SUBROUTINE FV_BALANCE\n      END\n")
    gaia_coupling.write_routines(_case(tmp_path), True)
    assert mine.read_text() == "      SUBROUTINE FV_BALANCE\n      END\n"
    gaia_coupling.write_routines(_case(tmp_path, 0), True)
    assert mine.is_file()


def test_another_version_of_telemac_is_left_alone(tmp_path, installation, caplog):
    installation[gaia_coupling.SOURCE_TERMS] = TERMS.replace("HN,EMPT)", "H,EMPT)")
    assert gaia_coupling.write_routines(_case(tmp_path), True) is None
    assert "could not be corrected: init_trac.f" in caplog.text
    assert not (tmp_path / "user_fortran" / gaia_coupling.BALANCE).exists()      # both or none: one alone would not balance
    installation.clear()
    assert gaia_coupling.write_routines(_case(tmp_path), True) is None
    assert "cannot be read" in caplog.text


def test_the_patch_of_telemac_has_the_lines_of_the_copies():
    """``scripts/build_telemac_sediment_patch.py`` writes it from this module; a change of the lines needs a new patch."""
    text = recipes.telemac_sediment_patch(TELEMAC_TAG).read_text()
    head, *files = re.split(r"^diff --git ", text, flags=re.M)
    assert "GPL" in head and TELEMAC_TAG in head and len(files) == 2
    for part in files:
        name = part.split("\n", 1)[0].rsplit("/", 1)[1]
        body = part[part.index("\n@@"):].splitlines()
        added = [line[1:] for line in body if line.startswith("+")]
        removed = [line[1:] for line in body if line.startswith("-")]
        expected = [line for old, new in gaia_coupling.CHANGES[name] for line in new.splitlines() if line not in old.splitlines()]
        if name == gaia_coupling.SOURCE_TERMS:
            assert added == expected + gaia_coupling.SETTLING.splitlines() and not removed
        else:
            assert len(removed) == 1 and all(any(line in full for full in added) for line in expected) and len(added) == 2
    # neither patch touches a line of the other
    volumes = recipes.telemac_patch(TELEMAC_TAG).read_text()
    assert "sources/telemac2d/fv_balance.f" not in volumes and "PREP_ADVECTION_GAIA" not in volumes


def test_the_implicit_form_is_stable_and_keeps_the_mass_and_the_equilibrium():
    """The update of the routine in Python: h c loses (w F + r) c dt and gains E F dt."""
    def step(c, h, w, erosion, infiltration, dt):
        r = min(infiltration * dt, h)
        rest = h - r
        f = rest / max(rest + w * dt, 1e-30)
        mass = h * c + erosion * f * dt - (w * f + r / dt) * c * dt
        return mass / rest if rest > 0 else mass

    c = 100.0
    for _ in range(200):                                              # sand in 1 mm of water: w dt / h = 3.75
        c = step(c, 0.001, 0.015, 0.0, 0.0, 0.25)
        assert c >= 0.0
    assert c < 1e-6
    for _ in range(400):
        c = step(c, 0.001, 0.015, 0.03, 0.0, 0.25)
    assert c == pytest.approx(0.03 / 0.015)                           # E = w c
    assert step(10.0, 0.001, 0.0, 0.0, 0.0009 / 0.25, 0.25) == pytest.approx(10.0)      # soaking in does not concentrate
    assert step(10.0, 0.001, 0.015, 0.0, 1.0, 0.25) == pytest.approx(0.0, abs=1e-12)    # and a film that is gone leaves nothing
