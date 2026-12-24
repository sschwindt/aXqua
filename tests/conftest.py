"""Shared pytest fixtures."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from axqua.logsetup import reset_logging

#: The fake solver fixtures (plan §27): stand-ins that sleep, print real-shaped output
#: and return a configurable exit code, so the runner can be tested without TELEMAC or
#: OpenFOAM installed.
FAKES = Path(__file__).parent / "fakes"


@pytest.fixture(autouse=True)
def _reset_axqua_logging():
    """Drop any logging handlers a test (or pipeline.run) attached, so per-test
    logfiles in tmp dirs don't leak handlers into later tests."""
    yield
    reset_logging()


@pytest.fixture(autouse=True)
def _isolate_axqua_dirs(tmp_path_factory):
    """Point every axqua user directory at a temporary one.

    Without this the suite writes jobs, a SQLite index and solver profiles into the
    developer's real ``~/.config`` and ``~/.local/share`` - and, worse, a test could
    read or cancel one of their actual jobs. Autouse rather than opt-in, because the
    failure mode is silent and only shows up on someone's own machine.

    **It patches through a ``MonkeyPatch`` of its own, not through the ``monkeypatch``
    fixture a test receives.** They used to be the same object, so a test that called
    ``monkeypatch.undo()`` to get one real function back also undid every line below,
    and then worked on the developer's computer: one such test wrote a profile naming
    a pytest folder as the OpenFOAM installation into ``~/.config/axqua``, which the
    next real job of that computer then failed on.
    """
    with pytest.MonkeyPatch.context() as monkeypatch:
        yield from _isolated(tmp_path_factory, monkeypatch)


def _isolated(tmp_path_factory, monkeypatch):
    root = tmp_path_factory.mktemp("axqua-home")
    for var, name in (("AXQUA_CONFIG_DIR", "config"),
                      ("AXQUA_DATA_DIR", "data"),
                      ("AXQUA_STATE_DIR", "state"),
                      ("AXQUA_CACHE_DIR", "cache"),
                      ("AXQUA_JOB_ROOT", "jobs")):
        monkeypatch.setenv(var, str(root / name))
    # A launcher preference leaking in from the developer's shell would make the
    # selection tests assert about their machine rather than about the code.
    monkeypatch.delenv("AXQUA_LAUNCHER", raising=False)

    # Solver resolution too (axqua.core.machine). This one bit: three surface-stage
    # tests write a stub pysource beside a stub config and expect it to be used, but
    # a machine settings file OUTRANKS the case config - so the suite passed on a
    # machine that had ~/.config/axqua/solvers.yml and failed on one that did not,
    # for no reason in the code under test. AXQUA_HOME moves the settings file into
    # the tmp dir, the env vars are cleared, and AXQUA_SOLVER_ROOT stops discovery
    # wandering into a site install.
    monkeypatch.setenv("AXQUA_HOME", str(root / "solvers"))
    (root / "solvers").mkdir(parents=True, exist_ok=True)
    # ... and the profile, which outranks the settings file: the default one is found
    # beside it (so it moves with AXQUA_HOME), and one named through the environment is
    # cleared like the solver variables.
    for var in ("AXQUA_TELEMAC_PYSOURCE", "AXQUA_OPENFOAM_BASHRC", "AXQUA_VISIT",
                "AXQUA_PARAVIEW", "AXQUA_SOLVER_ROOT", "AXQUA_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    yield root


@pytest.fixture
def fake_pysource() -> Path:
    """A TELEMAC setup script that really can be captured and validated."""
    return FAKES / "fake_pysource.sh"


@pytest.fixture
def fake_bashrc() -> Path:
    """The OpenFOAM counterpart."""
    return FAKES / "fake_bashrc.sh"


@pytest.fixture
def fake_case(tmp_path, fake_pysource):
    """A minimal, loadable case wired to the fake TELEMAC, with a built ``.cas``.

    Enough for the job system: the geodata files are never opened, because no test here
    meshes anything - the point is the runner, not the mesher.
    """
    from axqua.config import load_config

    # Present but empty: nothing here meshes, so the files are never opened - but
    # `axqua <config> --check` validates that they exist, and that check is part of
    # what these tests cover.
    for name in ("dem.tif", "roi.gpkg", "liquid.gpkg"):
        (tmp_path / name).touch()
    (tmp_path / "case-config.yml").write_text(f"""
project:
  name: fakecase
  crs_epsg: 25832
telemac:
  pysource: {fake_pysource}
  n_processors: 1
geodata:
  dem_initial: dem.tif
  boundary: roi.gpkg
boundaries:
  liquid_boundaries: liquid.gpkg
  prescribed_flowrate: 2.4
  prescribed_elevation: 100.0
hydrodynamics:
  duration: 125
""", encoding="utf-8")
    cfg = load_config(tmp_path / "case-config.yml")
    cfg.ensure_dirs()
    cfg.model_path(cfg.cas_file).write_text("/ fake steering file\n", encoding="utf-8")
    return cfg


@pytest.fixture
def fake_env(monkeypatch):
    """Environment variables that make the fake solvers quick and successful."""
    monkeypatch.setenv("FAKE_STEPS", "3")
    monkeypatch.setenv("FAKE_SLEEP", "0")
    monkeypatch.setenv("FAKE_RC", "0")
    yield


def has_systemd_user() -> bool:
    """Whether a systemd *user manager* is reachable - not merely installed."""
    from axqua.jobs.launchers.systemd import SystemdUserLauncher
    return SystemdUserLauncher.available()


requires_posix = pytest.mark.skipif(os.name == "nt",
                                    reason="POSIX process groups only")


class _OsOnWindows:
    """The ``os`` module as a module sees it on Windows: ``name`` is ``"nt"``, all else is this computer's.

    Patched into one module (``monkeypatch.setattr(module, "os", _OsOnWindows())``) rather than setting ``os.name`` itself, which would make :mod:`pathlib` build Windows paths it cannot build on Linux.
    """

    name = "nt"

    def __getattr__(self, attr):
        import os
        return getattr(os, attr)


@pytest.fixture
def as_windows(monkeypatch):
    """Call with the modules that should believe they run on Windows."""
    def patch(*modules):
        for module in modules:
            monkeypatch.setattr(module, "os", _OsOnWindows())
    return patch


@pytest.fixture(autouse=True)
def _fresh_wsl_discovery(monkeypatch):
    """What discovery found in WSL is kept per process; a test must not see another test's (review of 2026-11-06)."""
    from axqua.core import machine

    monkeypatch.setattr(machine, "_WSL_FOUND", {})
    monkeypatch.setattr(machine, "_WSL_DISTROS", None)


@pytest.fixture(autouse=True)
def _telemac_from_nowhere(monkeypatch):
    """No test downloads TELEMAC: a plan that is run without a repository of its own (``telemac_repository`` of test_install.py) fails at once."""
    monkeypatch.setenv("TELEMAC_REPO", "/no/telemac/in/a/test")
