"""The corrected coupling of suspended sediment in TELEMAC-2D's finite volumes (:mod:`axqua.solvers.telemac.gaia_coupling`). The routines here are made up: aXqua holds no source of TELEMAC."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from axqua.solvers.telemac import gaia_coupling

PREP = """!> made up
      SUBROUTINE PREP_ADVECTION_GAIA(U)
      USE BIEF
      USE DECLARATIONS_GAIA
      IMPLICIT NONE
      DOUBLE PRECISION, INTENT(IN) :: U
      INTEGER I
      DOUBLE PRECISION C,
     &                 D
!
!     CLIPPING OF EROSION AND DEPOSITION ACCORDING TO HMIN
!
      C=0.D0
      IF(OPTBAN.NE.0) THEN
        CALL CPSTVC(HN_TEL,T1)
      ENDIF
      END
"""
BALANCE = """      SUBROUTINE FV_BALANCE
      USE DECLARATIONS_TELEMAC, ONLY:COUPLING
      IMPLICIT NONE
            CALL OS('X=YZ    ',X=FLUDP%ADR(ISUSP)%P,
     &              Y=FLUDPT%ADR(ISUSP)%P,Z=T%ADR(ITRAC)%P)
      END
"""
SOURCES = {gaia_coupling.PREP: PREP, gaia_coupling.BALANCE: BALANCE}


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
    prep, balance = ((folder / name).read_text() for name in gaia_coupling.ROUTINES)
    assert "Z=AXQ_TN%ADR(ITRAC)%P)" in balance and "ONLY:AXQ_TN=>TN" in balance
    lines = prep.splitlines()
    at = {text: next(i for i, line in enumerate(lines) if text in line) for text in
          ("&                 D", "DOUBLE PRECISION AXQ_F", "ALLOCATE(AXQ_WD", "CLIPPING OF EROSION", "AXQ_F=AXQ_H", "IF(OPTBAN")}
    assert list(at.values()) == sorted(at.values())      # declared after the last declaration with its second line, kept before the clipping, applied after it
    assert all(len(line) <= 72 for text in (prep, balance) for line in text.splitlines())
    assert "GPL-3" in prep and "GPL-3" in balance


@pytest.mark.parametrize("classes, volumes", [(0, True), (2, False)])
def test_a_run_that_needs_no_correction_has_no_copies(tmp_path, installation, classes, volumes):
    folder = gaia_coupling.write_routines(_case(tmp_path), True)
    (folder / "own.f").write_text("      END\n")
    assert gaia_coupling.write_routines(_case(tmp_path, classes), volumes) is None
    assert [p.name for p in folder.iterdir()] == ["own.f"]


def test_a_routine_of_the_user_stays(tmp_path, installation):
    mine = tmp_path / "user_fortran" / gaia_coupling.BALANCE
    mine.parent.mkdir()
    mine.write_text("      SUBROUTINE FV_BALANCE\n      END\n")
    gaia_coupling.write_routines(_case(tmp_path), True)
    assert mine.read_text() == "      SUBROUTINE FV_BALANCE\n      END\n"
    gaia_coupling.write_routines(_case(tmp_path, 0), True)
    assert mine.is_file()


def test_another_version_of_telemac_is_left_alone(tmp_path, installation, caplog):
    installation[gaia_coupling.PREP] = PREP.replace("ACCORDING TO HMIN", "BELOW HMIN")
    assert gaia_coupling.write_routines(_case(tmp_path), True) is None
    assert "could not be corrected: prep_advection_gaia.f" in caplog.text
    assert not (tmp_path / "user_fortran" / gaia_coupling.BALANCE).exists()      # both or none: one alone would not balance
    installation.clear()
    assert gaia_coupling.write_routines(_case(tmp_path), True) is None
    assert "cannot be read" in caplog.text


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
