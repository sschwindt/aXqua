"""Plugin tests that need neither QGIS nor a solver.

This covers the parts of the plugin that are pure logic: executable discovery, the JSON
boundary, the project file, the polling policy, and the capability-to-tab mapping. Those
are also the parts most likely to break silently, because a wrong answer there looks like
a working plugin that shows the wrong thing.

The widgets are not tested here - they need a QGIS application object. The
QGIS-in-the-loop checks are in ``test_plugin_qgis.py``, which skips itself when PyQGIS is
absent.

Run with::

    pytest qgis_plugin/tests
"""

from __future__ import annotations

import importlib.util
import json
import os
import stat
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]

# Loaded under an alias by conftest, because the plugin folder and the installed library
# share the name ``axqua`` and only one of them can own it in a pytest process.
from axqua_plugin.core import job_model, project as project_io  # noqa: E402
from axqua_plugin.core import runner_client  # noqa: E402
from axqua_plugin.gui.capability_tabs import NOT_IN_HYDROLOGY_MODE, CaseView  # noqa: E402


# ------------------------------------------------------------------ metadata


def test_qgis_can_read_the_metadata():
    """Read the file the way QGIS does when it looks for plugins.

    ``findPlugins`` in ``qgis/utils.py`` parses ``metadata.txt`` with ``configparser``
    and drops a plugin whose file does not parse, silently. The plugin is then absent
    from the Plugin Manager. A changelog line in the first column was enough: every
    test passed, because the tests import the plugin directly, and no QGIS could
    enable it.
    """
    import configparser

    parser = configparser.ConfigParser()
    with (PLUGIN_ROOT / "axqua" / "metadata.txt").open(encoding="utf-8") as handle:
        parser.read_file(handle)
    assert parser.get("general", "name") == "aXqua"
    assert parser.get("general", "qgisMinimumVersion") == "3.44"
    # every release of the changelog is a continuation line of the one key
    assert "0.2.0" in parser.get("general", "changelog", raw=True)
    # plugins.qgis.org reads every value with interpolation, so a single "%" refused the
    # upload of 1.3.3 ("'%' must be followed by '%' or '('"), though QGIS itself loaded it
    for key in parser["general"]:
        parser.get("general", key)


def test_metadata_declares_both_qgis_generations():
    """QGIS 4 is Qt6-only and decides compatibility from ``qgisMaximumVersion``; the old
    ``supportsQt6`` flag was removed from core and is ignored."""
    text = (PLUGIN_ROOT / "axqua" / "metadata.txt").read_text(encoding="utf-8")
    fields = dict(line.split("=", 1) for line in text.splitlines()
                  if "=" in line and not line.startswith(" "))
    assert fields["qgisMinimumVersion"].strip() == "3.44"
    assert float(fields["qgisMaximumVersion"].strip()) >= 4.0
    assert "supportsQt6" not in fields
    # plugins.qgis.org requires all three links plus a GPL-compatible license.
    for key in ("homepage", "repository", "tracker", "license", "description", "about"):
        assert fields[key].strip(), f"metadata.txt needs a {key}"
    assert "GPL" in fields["license"]


def test_the_package_version_is_the_manifests():
    """``__init__.py`` used to repeat the number, and drifted from it across two
    releases without anything noticing. The manifest is what QGIS shows, so it is the
    source and the module reads it."""
    import axqua_plugin

    text = (PLUGIN_ROOT / "axqua" / "metadata.txt").read_text(encoding="utf-8")
    declared = next(line.split("=", 1)[1].strip() for line in text.splitlines()
                    if line.startswith("version="))
    assert axqua_plugin.__version__ == declared
    assert declared != "0.0.0", "the manifest could not be read at import time"


def test_the_changelog_is_headed_by_the_shipped_version():
    """A manifest whose changelog opens with an older version is the first thing a
    plugin-repository reviewer notices."""
    text = (PLUGIN_ROOT / "axqua" / "metadata.txt").read_text(encoding="utf-8")
    fields = dict(line.split("=", 1) for line in text.splitlines()
                  if "=" in line and not line.startswith(" "))
    assert fields["changelog"].strip() == fields["version"].strip()


def test_no_compiled_resources_are_shipped():
    """A ``.qrc``-compiled module is built against one Qt major version and fails to
    import on the other - the most common reason a plugin loads on 3.x and not on 4."""
    offenders = [p.name for p in (PLUGIN_ROOT / "axqua").rglob("*")
                 if p.suffix == ".qrc" or p.name.endswith("_rc.py")]
    assert offenders == []


def test_nothing_imports_pyqt5_or_pyqt6_directly():
    """``qgis.PyQt`` is the shim that makes one codebase work on both."""
    import re
    pattern = re.compile(r"^\s*(?:from|import)\s+PyQt[56]\b", re.M)
    offenders = [p.relative_to(PLUGIN_ROOT) for p in (PLUGIN_ROOT / "axqua").rglob("*.py")
                 if pattern.search(p.read_text("utf-8"))]
    assert offenders == []


def test_the_plugin_never_imports_axqua():
    """The rule the whole architecture rests on: QGIS's Python is not the solver's."""
    import re
    # `from axqua...` inside the plugin package refers to the plugin itself, so the
    # test looks for the two spellings that would reach the *installed* package.
    pattern = re.compile(r"^\s*import\s+axqua\s*$|^\s*from\s+axqua\s+import\s+"
                         r"(?!annotations)", re.M)
    offenders = []
    for path in (PLUGIN_ROOT / "axqua").rglob("*.py"):
        text = path.read_text("utf-8")
        if pattern.search(text):
            offenders.append(path.relative_to(PLUGIN_ROOT))
    assert offenders == []


# ----------------------------------------------------------- executable discovery


def _fake_axqua(tmp_path: Path, *, version: str = "axqua 1.2.0",
                    exit_code: int = 0) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    script = tmp_path / "axqua"
    script.write_text(f"#!/bin/sh\necho '{version}'\nexit {exit_code}\n", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


@pytest.mark.skipif(os.name == "nt", reason="shell script stub")
def test_discovery_order_prefers_the_setting(tmp_path, monkeypatch):
    configured = _fake_axqua(tmp_path / "a", version="axqua 9.9.9")
    (tmp_path / "b").mkdir(parents=True, exist_ok=True)
    other = _fake_axqua(tmp_path / "b", version="axqua 0.0.1")
    monkeypatch.setenv(runner_client.ENV_VAR, str(other))

    info = runner_client.find_executable(str(configured))
    assert info.source == "settings" and info.version == "9.9.9"


@pytest.mark.skipif(os.name == "nt", reason="shell script stub")
def test_discovery_falls_back_to_the_environment_then_path(tmp_path, monkeypatch):
    (tmp_path / "b").mkdir(parents=True, exist_ok=True)
    from_env = _fake_axqua(tmp_path / "b")
    monkeypatch.setenv(runner_client.ENV_VAR, str(from_env))
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert runner_client.find_executable(None).source == "environment"

    monkeypatch.delenv(runner_client.ENV_VAR, raising=False)
    monkeypatch.setattr("shutil.which", lambda name: str(from_env))
    assert runner_client.find_executable(None).source == "PATH"


def _conda_axqua(prefix: Path, version: str = "axqua 1.3.1") -> Path:
    folder = prefix / ("Scripts" if os.name == "nt" else "bin")
    script = _fake_axqua(folder, version=version)
    return script.rename(folder / "axqua.exe") if os.name == "nt" else script


def test_the_environments_conda_made_are_found_where_they_are(tmp_path):
    """QGIS has no conda environment on its PATH, so pip install axqua in one left the plugin without a program (the student's report of 2026-11-07)."""
    home = tmp_path / "home"
    elsewhere = tmp_path / "D" / "envs" / "work"
    (home / ".conda").mkdir(parents=True)
    (home / ".conda" / "environments.txt").write_text(f"{home / 'miniforge3'}\n{elsewhere}\n", "utf-8")
    other = _conda_axqua(home / "miniforge3" / "envs" / "geo")
    wanted = _conda_axqua(home / "miniforge3" / "envs" / "axqua-env")
    listed = _conda_axqua(elsewhere)
    (home / "miniforge3" / "envs" / "empty").mkdir()
    local = tmp_path / "AppData" / "Local"
    in_appdata = _conda_axqua(local / "anaconda3")
    found = runner_client.conda_programs(home, {"LOCALAPPDATA": str(local)})
    assert found[0] == str(wanted)                          # the environment named for aXqua first
    assert sorted(found) == sorted(map(str, [wanted, other, listed, in_appdata]))
    assert runner_client.conda_programs(tmp_path / "nobody", {}) == []


@pytest.mark.skipif(os.name == "nt", reason="shell script stub")
def test_discovery_ends_in_the_conda_environments(tmp_path, monkeypatch):
    home = tmp_path / "home"
    _conda_axqua(home / "miniforge3" / "envs" / "axqua-env")
    monkeypatch.delenv(runner_client.ENV_VAR, raising=False)
    monkeypatch.setattr("shutil.which", lambda name: None)
    monkeypatch.setattr(runner_client, "conda_programs",
                        lambda home_=None, environ=None, real=runner_client.conda_programs: real(home, {}))
    info = runner_client.find_executable(None)
    assert info.source == "conda environment" and info.version == "1.3.1"
    assert info.path.endswith(os.path.join("axqua-env", "bin", "axqua"))


def test_a_missing_executable_names_every_place_it_looked(monkeypatch):
    """Never a silent fallback to a different interpreter (plan §28)."""
    monkeypatch.delenv(runner_client.ENV_VAR, raising=False)
    monkeypatch.setattr("shutil.which", lambda name: None)
    with pytest.raises(runner_client.RunnerNotFound) as excinfo:
        runner_client.find_executable(None)
    message = str(excinfo.value)
    assert "plugin setting" in message
    assert runner_client.ENV_VAR in message
    assert "PATH" in message
    assert "conda" in message
    # The instruction has to be one that actually works: since 1.0.1 the program is on
    # PyPI, and the install command names it there rather than a checkout of main.
    assert "pip install axqua" in message


@pytest.mark.skipif(os.name == "nt", reason="shell script stub")
def test_an_axqua_too_old_for_this_plugin_is_refused_by_name(tmp_path, monkeypatch):
    """An older aXqua presented as a series of unexplained parse failures at every verb rather than as one sentence here. Since 1.2 the plugin also calls commands 1.1 does not have (``profile inspect``, ``hydrology sediment``)."""
    old = _fake_axqua(tmp_path, version="axqua 1.1.1")
    monkeypatch.delenv(runner_client.ENV_VAR, raising=False)
    monkeypatch.setattr("shutil.which", lambda name: None)
    with pytest.raises(runner_client.RunnerNotFound) as excinfo:
        runner_client.find_executable(str(old))
    assert "1.2 or newer" in str(excinfo.value)


@pytest.mark.skipif(os.name == "nt", reason="shell script stub")
def test_an_unusual_version_string_is_accepted(tmp_path, monkeypatch):
    """Refusing to run something because its version is a git describe string would be
    worse than the problem the check exists for."""
    dev = _fake_axqua(tmp_path, version="axqua 1.2.0.dev3+g1a2b3c4")
    monkeypatch.delenv(runner_client.ENV_VAR, raising=False)
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert runner_client.find_executable(str(dev)).version.startswith("1.2.0")


@pytest.mark.skipif(os.name == "nt", reason="shell script stub")
def test_something_that_is_not_axqua_is_rejected(tmp_path, monkeypatch):
    """A wrong binary must be caught at configuration time, not at submit time."""
    impostor = _fake_axqua(tmp_path, version="Python 3.12.1")
    monkeypatch.delenv(runner_client.ENV_VAR, raising=False)
    monkeypatch.setattr("shutil.which", lambda name: None)
    with pytest.raises(runner_client.RunnerNotFound) as excinfo:
        runner_client.find_executable(str(impostor))
    assert "does not look like axqua" in str(excinfo.value)


# ------------------------------------------------------------------ the envelope


class _StubClient(runner_client.RunnerClient):
    """A client whose subprocess call is replaced by a canned document."""

    def __init__(self, payload: dict, *, returncode: int = 0) -> None:
        super().__init__("stub")
        self._payload = payload
        self._returncode = returncode

    @property
    def info(self):
        return runner_client.RunnerInfo("stub", "0.2.0", "settings")

    def call(self, args, *, timeout=None, expect_json=True):
        result = runner_client.Result(
            ok=bool(self._payload.get("ok")),
            command=str(self._payload.get("command") or ""),
            data=self._payload.get("data"),
            error=self._payload.get("error") or {},
            returncode=self._returncode)
        if not result.ok:
            error = result.error
            raise runner_client.RunnerError(
                str(error.get("message")), code=str(error.get("code") or ""),
                remedy=str(error.get("remedy") or ""))
        return result


def test_a_structured_failure_reaches_the_user_with_its_remedy():
    client = _StubClient({"ok": False, "error": {
        "code": "axqua.environment",
        "message": "the telemac environment is not available",
        "remedy": "Check the setup script in the solver profile."}}, returncode=4)
    with pytest.raises(runner_client.RunnerError) as excinfo:
        client.list_jobs()
    assert excinfo.value.code == "axqua.environment"
    assert "setup script" in excinfo.value.user_text()


def test_output_that_is_not_json_is_reported_as_such(tmp_path, monkeypatch):
    script = tmp_path / "axqua"
    script.write_text("#!/bin/sh\nif [ \"$1\" = \"--version\" ]; then echo "
                      "'axqua 1.2.0'; else echo 'Segmentation fault'; fi\n",
                      encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    client = runner_client.RunnerClient(str(script))
    with pytest.raises(runner_client.RunnerError) as excinfo:
        client.list_jobs()
    assert "not JSON" in str(excinfo.value)


def test_a_document_preceded_by_stray_output_still_parses():
    """Narration goes to stderr, but a library warning on stdout should degrade the
    message rather than the feature."""
    parsed = runner_client._parse('WARNING: something\n{"ok": true, "data": []}')
    assert parsed == {"ok": True, "data": []}


def test_arguments_are_passed_as_a_list_never_a_shell_string(tmp_path, monkeypatch):
    """A path with a space or a quote must not become two arguments (plan §7)."""
    seen = {}

    def fake_run(argv, **kwargs):
        seen["argv"] = argv
        class Proc:
            returncode = 0
            stdout = '{"ok": true, "data": {}}'
            stderr = ""
        return Proc()

    monkeypatch.setattr(runner_client.subprocess, "run", fake_run)
    client = runner_client.RunnerClient("stub")
    client._info = runner_client.RunnerInfo("stub", "0.2.0", "settings")
    client.case_status("/tmp/a case/with 'quotes'/case-config.yml")
    assert isinstance(seen["argv"], list)
    assert "/tmp/a case/with 'quotes'/case-config.yml" in seen["argv"]


def test_axqua_is_started_without_the_python_and_the_libraries_of_qgis(monkeypatch, tmp_path):
    """QGIS for Windows sets PYTHONHOME, PYTHONPATH, GDAL_DATA and PROJ_DATA for its own
    Python; inherited, they made the axqua of a Miniforge environment start QGIS's Python or
    read another proj.db (review of 2026-11-06)."""
    qgis = tmp_path / "OSGeo4W"
    base = {"PYTHONHOME": str(qgis / "apps" / "Python312"), "PYTHONPATH": "x", "GDAL_DATA": "g",
            "PROJ_DATA": "p", "proj_lib": "p", "QT_PLUGIN_PATH": "q", "HOME": "h",
            "PATH": os.pathsep.join([str(qgis / "bin"), str(tmp_path / "miniforge3" / "Scripts"), "/usr/bin"])}
    env = runner_client.backend_env(base, root=qgis)
    for name in ("PYTHONHOME", "PYTHONPATH", "GDAL_DATA", "PROJ_DATA", "proj_lib", "QT_PLUGIN_PATH"):
        assert name not in env
    assert env["HOME"] == "h" and env["PYTHONIOENCODING"] == "utf-8" and env["PYTHONUTF8"] == "1"
    monkeypatch.setattr(runner_client, "os", _OnWindows())
    env = runner_client.backend_env(base, root=qgis)
    assert str(qgis / "bin") not in env["PATH"].split(os.pathsep)
    assert str(tmp_path / "miniforge3" / "Scripts") in env["PATH"].split(os.pathsep)

    seen = {}

    def fake_run(argv, **kwargs):
        seen.update(kwargs)
        class Proc:
            returncode = 0
            stdout = '{"ok": true, "data": {}}'
            stderr = ""
        return Proc()

    monkeypatch.setattr(runner_client, "os", os)
    monkeypatch.setattr(runner_client.subprocess, "run", fake_run)
    monkeypatch.setenv("PYTHONHOME", "/somewhere/qgis/python")
    client = runner_client.RunnerClient("stub")
    client._info = runner_client.RunnerInfo("stub", "1.3.1", "settings")
    client.list_jobs()
    assert "PYTHONHOME" not in seen["env"]
    assert seen["encoding"] == "utf-8" and seen["errors"] == "replace"


class _OnWindows:
    name = "nt"

    def __getattr__(self, attr):
        return getattr(os, attr)


def test_what_windows_said_is_on_a_line_of_its_own():
    error = runner_client.RunnerError("could not run axqua",
                                      stderr="[WinError 2] Das System kann die angegebene Datei nicht finden")
    lines = error.user_text().splitlines()
    assert lines[0] == "could not run axqua"
    assert lines[1] == "System output:" and lines[2].startswith("[WinError 2]")


def test_an_axqua_in_the_python_of_qgis_is_named_as_such(monkeypatch, tmp_path):
    root = tmp_path / "QGIS 3.44"
    monkeypatch.setattr(runner_client, "qgis_root", lambda: root)
    monkeypatch.setattr(runner_client, "os", _OnWindows())
    inside = str(root / "apps" / "Python312" / "Scripts" / "axqua.exe")
    assert runner_client.in_qgis_python(inside)
    assert not runner_client.in_qgis_python(str(tmp_path / "miniforge3" / "envs" / "axqua-env" / "Scripts" / "axqua.exe"))
    assert "Python of QGIS" in runner_client.RunnerInfo(inside, "1.3.1", "PATH").describe()


# -------------------------------------------------------------------- the project


def test_the_project_file_round_trips(tmp_path):
    project = project_io.AxquaProject(name="inn")
    project.path = tmp_path / "inn.axqua-prj"
    project.add_case(tmp_path / "cases" / "case-config.yml")
    project.profile = "telemac_linux"
    project.job_root = "/scratch/axqua"
    written = project_io.save(project)

    reloaded = project_io.load(written)
    assert reloaded.name == "inn"
    assert reloaded.profile == "telemac_linux"
    assert reloaded.job_root == "/scratch/axqua"
    assert reloaded.active_case_path() == (tmp_path / "cases" / "case-config.yml")


def test_a_case_beside_the_project_is_stored_relatively(tmp_path):
    """So the project directory can be moved or shared without every path breaking."""
    project = project_io.AxquaProject(path=tmp_path / "p.axqua-prj")
    stored = project.add_case(tmp_path / "cases" / "case-config.yml")
    assert stored == str(Path("cases") / "case-config.yml")


def test_a_case_elsewhere_stays_absolute(tmp_path):
    project = project_io.AxquaProject(path=tmp_path / "p.axqua-prj")
    stored = project.add_case("/elsewhere/case-config.yml")
    assert stored == "/elsewhere/case-config.yml"


def test_status_in_a_project_file_is_ignored_not_trusted(tmp_path):
    """Older drafts carried job state. The job directories are authoritative, and a
    stale copy here would show a state that has not been true for days."""
    path = tmp_path / "old.axqua-prj"
    path.write_text(json.dumps({"schema_version": 1, "cases": [],
                                "status": {"job-1": "RUNNING"},
                                "jobs": ["job-1"]}), encoding="utf-8")
    project = project_io.load(path)
    assert not hasattr(project, "status")
    assert project_io.save(project, path) and "status" not in path.read_text()


def test_a_newer_project_file_is_refused_clearly(tmp_path):
    path = tmp_path / "future.axqua-prj"
    path.write_text(json.dumps({"schema_version": 99}), encoding="utf-8")
    with pytest.raises(ValueError) as excinfo:
        project_io.load(path)
    assert "Update the plugin" in str(excinfo.value)


def test_saving_is_atomic(tmp_path):
    project = project_io.AxquaProject(path=tmp_path / "p.axqua-prj", name="p")
    project_io.save(project)
    assert [p.name for p in tmp_path.iterdir()] == ["p.axqua-prj"]


# ---------------------------------------------------------------- polling policy


def _job(state: str, **kwargs) -> job_model.Job:
    return job_model.Job(job_id="2026-08-14-x-steady-aaaaaa", root=Path("/nowhere"),
                         state=state, **kwargs)


def test_a_terminal_job_is_never_polled_again(tmp_path):
    table = job_model.JobTable()
    table.replace([{"job_id": "j1", "root": str(tmp_path), "state": "COMPLETED"}])
    (tmp_path / "status.json").write_text(
        json.dumps({"state": "RUNNING"}), encoding="utf-8")
    assert table.poll() == []


def test_polling_stops_when_nothing_is_running():
    table = job_model.JobTable()
    table.replace([{"job_id": "j1", "root": "/x", "state": "COMPLETED"}])
    assert table.interval_ms(visible=True) == 0


def test_polling_slows_down_when_the_dock_is_hidden():
    table = job_model.JobTable()
    table.replace([{"job_id": "j1", "root": "/x", "state": "RUNNING"}])
    assert table.interval_ms(visible=True) == job_model.INTERVAL_ACTIVE_MS
    assert table.interval_ms(visible=False) == job_model.INTERVAL_HIDDEN_MS


def test_an_unchanged_status_file_is_not_reparsed(tmp_path):
    """Stat before parse - the single biggest saving, because most polls find nothing."""
    status = tmp_path / "status.json"
    status.write_text(json.dumps({"state": "RUNNING", "progress":
                                  {"kind": "solver_run", "iteration": 5}}),
                      encoding="utf-8")
    job = job_model.Job(job_id="j", root=tmp_path, state="RUNNING")
    assert job.refresh_from_disk() is True         # first read
    assert job.refresh_from_disk() is False        # mtime unchanged


def test_a_status_file_caught_mid_replace_is_not_an_error(tmp_path):
    status = tmp_path / "status.json"
    status.write_text("{ truncated", encoding="utf-8")
    job = job_model.Job(job_id="j", root=tmp_path, state="RUNNING")
    assert job.refresh_from_disk() is False        # the next poll will get it
    assert job.state == "RUNNING"


def test_a_refresh_keeps_live_progress_from_being_blanked(tmp_path):
    """``list`` reports state but not the iteration count, so a naive replace would make
    a running job look stalled on every refresh."""
    table = job_model.JobTable()
    table.replace([{"job_id": "j1", "root": str(tmp_path), "state": "RUNNING"}])
    table.get("j1").progress = {"kind": "solver_run", "iteration": 500}
    table.replace([{"job_id": "j1", "root": str(tmp_path), "state": "RUNNING"}])
    assert table.get("j1").progress["iteration"] == 500


@pytest.mark.parametrize("progress,expected", [
    ({"kind": "solver_run", "simulated_time": 50.0, "duration": 100.0, "iteration": 20},
     "50%"),
    ({"kind": "ladder", "levels_done": 2, "levels_total": 4}, "level 2/4"),
    ({"kind": "calibration", "iteration": 12, "max_iterations": 50,
      "best_objective": 0.0472}, "run 12/50"),
    ({"kind": "calibration", "iteration": 11, "max_iterations": 114,
      "stage": "initial design", "flow": "September 2025", "flow_index": 2,
      "n_flows": 3}, "run 11/114, initial design, September 2025 (2/3)"),
    ({"kind": "calibration", "iteration": 70, "max_iterations": 0,
      "stage": "active learning"}, "run 70, active learning"),
    ({"kind": "openfoam_build", "cells": 1579074}, "1,579,074 cells"),
])
def test_progress_reads_correctly_for_every_job_kind(progress, expected):
    """One column that is always meaningful, which is the visible payoff of typing
    progress per kind rather than flattening it."""
    job = _job("RUNNING", progress=progress)
    assert expected in job.progress_text


# ------------------------------------------------------------- capability -> tabs


MATRIX = {
    "case_dir": "/cases/inn",
    "solvers": [
        {"solver": "telemac", "enabled": True, "env_ok": True, "capabilities": [
            {"capability": "steady2d", "implemented": "yes", "configured": True,
             "built": True, "run": False},
            {"capability": "free_surface_3d", "implemented": "n/a"},
            {"capability": "unsteady2d", "implemented": "yes", "configured": False,
             "built": None, "run": None},
            {"capability": "morphodynamics", "implemented": "yes", "configured": False,
             "built": None, "run": None},
        ]},
        {"solver": "openfoam", "enabled": False, "env_ok": None, "capabilities": [
            {"capability": "steady2d", "implemented": "n/a"},
            {"capability": "morphodynamics", "implemented": "no"},
        ]},
    ],
}


def test_a_category_error_is_hidden_entirely():
    """OpenFOAM's free surface is inherently 3D and transient, so a 'Steady 2D' tab
    under it is not a missing feature - showing it disabled would send the user looking
    for a switch that does not exist."""
    view = CaseView.from_payload(MATRIX)
    telemac = view.solver("telemac")
    names = [c.name for c in telemac.visible_capabilities]
    assert "free_surface_3d" not in names
    assert "steady2d" in names


def test_an_unimplemented_capability_is_shown_disabled_with_a_reason():
    view = CaseView.from_payload(MATRIX)
    capability = view.solver("openfoam").capability("morphodynamics")
    assert capability.visible is True
    assert capability.enabled is False
    assert "gap in axqua" in capability.reason


def test_a_capability_the_case_does_not_ask_for_says_so():
    view = CaseView.from_payload(MATRIX)
    capability = view.solver("telemac").capability("unsteady2d")
    assert capability.enabled is True and capability.can_submit is False
    assert "the case file" in capability.reason


def test_a_capability_with_no_job_kind_is_disabled_rather_than_dead():
    """A capability axqua implements without a job kind used to render *enabled*, with
    a Build and a Submit button that could not do anything, because there is no
    ``--kind`` to send. None of today's capabilities is in that position, so this uses
    one the plugin has never heard of.
    """
    from axqua_plugin.gui.capability_tabs import CapabilityView

    capability = CapabilityView(name="ice_cover", solver="telemac", implemented="yes",
                                configured=True)
    assert capability.visible is True                  # the gap is worth seeing
    assert capability.submittable is False
    assert capability.enabled is False
    assert capability.can_submit is False
    assert capability.state_text == "not available yet"
    assert "cannot be started from the plugin yet" in capability.reason


def test_a_hydrology_case_says_why_it_offers_no_steady_run_and_what_a_calibration_needs():
    """In hydrology mode the steady run, the unsteady runs, the 3D runs and the vertical study are not configured, whatever the case file holds, and the calibration only with a measured runoff. "Add the relevant block" was the wrong advice: the block may well be there. The mesh study runs the hydrology run on every mesh since 2026-12-22, so it has no reason of the mode."""
    def payload(hydrology):
        return {"solvers": [{"solver": "telemac", "enabled": True, "capabilities": [
            {"capability": "hydrology", "implemented": "yes", "configured": hydrology},
            {"capability": "calibration", "implemented": "yes", "configured": False},
            {"capability": "unsteady2d", "implemented": "yes", "configured": False},
            {"capability": "vertical_convergence", "implemented": "yes", "configured": False},
            {"capability": "mesh_convergence", "implemented": "yes",
             "configured": False}]}]}

    telemac = CaseView.from_payload(payload(True)).solver("telemac")
    assert "Measured runoff" in telemac.capability("calibration").reason
    assert "hydrology run" in telemac.capability("unsteady2d").reason
    assert "steady 2D result" in telemac.capability("vertical_convergence").reason
    for name in ("calibration", "unsteady2d", "vertical_convergence"):
        assert "relevant block" not in telemac.capability(name).reason
    assert "mesh_convergence" not in NOT_IN_HYDROLOGY_MODE
    river = CaseView.from_payload(payload(False)).solver("telemac")
    assert "relevant block" in river.capability("mesh_convergence").reason
    # a river case is told where the two things a calibration needs are entered (trial of 2026-12-19)
    assert "measurement files" in river.capability("calibration").reason and "Calibration parameters..." in river.capability("calibration").reason
    # the mode is TELEMAC's: an OpenFOAM box of the same case keeps its own advice
    mixed = payload(True)
    mixed["solvers"].append({"solver": "openfoam", "enabled": False, "capabilities": [
        {"capability": name, "implemented": "yes", "configured": False} for name in ("mesh_convergence", "calibration")]})
    openfoam = CaseView.from_payload(mixed).solver("openfoam")
    for name in ("mesh_convergence", "calibration"):      # OpenFOAM has no roughness zones to calibrate
        assert "relevant block" in openfoam.capability(name).reason


def test_morphodynamics_runs_with_the_flow_and_the_tab_says_so():
    """GAIA is coupled to the steady and unsteady runs by a block of the case file.
    The tab said "no job kind - run it from a Python driver", which was wrong twice."""
    view = CaseView.from_payload(MATRIX)
    capability = view.solver("telemac").capability("morphodynamics")
    assert capability.visible is True and capability.can_submit is False
    assert capability.state_text != "not available yet"
    assert "coupled with GAIA" in capability.reason
    assert "Python driver" not in capability.reason


def test_morphodynamics_of_openfoam_is_a_simulation_of_its_own():
    """Under the same name TELEMAC couples GAIA to its hydraulic runs, and OpenFOAM
    computes fine sediment over a bed that stays in place, with a build and a run. The
    explanation of the first must not stand on the tab of the second."""
    from axqua_plugin.gui.capability_tabs import CapabilityView

    fine = CapabilityView(name="morphodynamics", solver="openfoam", implemented="yes",
                          configured=True, built=False, run=False)
    assert fine.title == "Fine sediment over a fixed bed"
    assert (fine.build_kind, fine.submit_kind) == (
        "openfoam-sediment-build", "openfoam-sediment")
    assert fine.enabled and fine.can_submit and fine.needs_build
    assert fine.reason == "" and fine.state_text == "configured"

    asked_for_nothing = CapabilityView(name="morphodynamics", solver="openfoam",
                                       implemented="yes", configured=False)
    assert "does not ask for Fine sediment over a fixed bed" in asked_for_nothing.reason

    gaia = CapabilityView(name="morphodynamics", solver="telemac", implemented="yes",
                          configured=True)
    assert gaia.title == "Morphodynamics" and gaia.submit_kind is None
    assert "coupled with GAIA" in gaia.reason


def test_the_unsteady_3d_tab_is_the_unsteady_job_with_the_3d_switch_set():
    """It said "no job kind" while a check box on the Unsteady 2D tab did its job."""
    from axqua_plugin.gui.capability_tabs import CapabilityView

    capability = CapabilityView(name="unsteady3d", solver="telemac", implemented="yes",
                                configured=True, built=False)
    assert capability.submit_kind == "unsteady" and capability.build_kind == "build-3d"
    assert capability.fixed_options == {"mode_3d": True}
    assert capability.can_submit is True and capability.needs_build is True
    plain = CapabilityView(name="unsteady2d", solver="telemac", implemented="yes",
                           configured=True)
    assert plain.submit_kind == "unsteady" and plain.fixed_options == {}


def test_the_hydrograph_of_openfoam_has_a_build_and_a_run_of_its_own():
    """The capability has the name of TELEMAC's 3D run, which is the job unsteady with a
    switch; that switch means nothing to OpenFOAM."""
    from axqua_plugin.core import batch
    from axqua_plugin.gui.capability_tabs import CapabilityView
    from axqua_plugin.gui.sections import SECTIONS

    view = CapabilityView(name="unsteady3d", solver="openfoam", implemented="yes",
                          configured=True, built=False)
    assert view.title == "Unsteady (hydrograph)"
    assert (view.build_kind, view.submit_kind) == ("openfoam-unsteady-build", "openfoam-unsteady")
    assert view.fixed_options == {} and view.needs_build
    asked_for_nothing = CapabilityView(name="unsteady3d", solver="openfoam",
                                       implemented="yes", configured=False)
    assert "Simulate a hydrograph with OpenFOAM" in asked_for_nothing.reason

    kinds = [step.kind for step in batch.STEPS]
    assert (kinds.index("steady-3d") < kinds.index("unsteady")
            < kinds.index("openfoam-unsteady-build") < kinds.index("openfoam-unsteady"))
    simulations = next(section for section in SECTIONS if section.key == "hydraulics")
    assert ("openfoam", "unsteady3d") in simulations.subsection("openfoam").capabilities


def test_a_capability_that_is_part_of_another_run_says_so():
    """The gain-lose reach is a block of the case file. With it, the exchange is built
    and simulated with the steady model, so "run it from a Python driver" was wrong and
    "no job kind" hid that it had already run."""
    from axqua_plugin.gui.capability_tabs import CapabilityView

    capability = CapabilityView(name="gain_lose", solver="telemac", implemented="yes",
                                configured=True, built=True, run=True)
    assert capability.can_submit is False              # still nothing to submit here
    assert capability.state_text == "configured, built, run"
    assert "together with the Steady 2D simulation" in capability.reason
    assert "Python driver" not in capability.reason
    unused = CapabilityView(name="gain_lose", solver="telemac", implemented="yes",
                            configured=False)
    assert unused.state_text == "not set up"


def test_actions_follow_configured_built_and_run():
    view = CaseView.from_payload(MATRIX)
    steady = view.solver("telemac").capability("steady2d")
    assert steady.can_submit is True
    assert steady.needs_build is False        # built is True
    assert steady.has_results is False        # never run
    assert steady.state_text == "configured, built"


def test_only_declared_solvers_get_tabs():
    """A case with no ``openfoam:`` block should not grow an OpenFOAM tab."""
    view = CaseView.from_payload(MATRIX)
    assert [s.name for s in view.enabled_solvers] == ["telemac"]


def test_a_capability_this_plugin_has_never_heard_of_still_gets_a_tab():
    """The point of generating tabs: axqua can grow one without a plugin release."""
    payload = {"solvers": [{"solver": "telemac", "enabled": True, "capabilities": [
        {"capability": "ice_jam", "implemented": "yes", "configured": True}]}]}
    capability = CaseView.from_payload(payload).solver("telemac").capability("ice_jam")
    assert capability.visible and capability.title == "Ice jam"


# --------------------------------------------------------------- audit regressions
#
# One test per defect the end-to-end audit found. They are grouped here rather than
# scattered because what they have in common is the reason they existed: each was a
# plausible-looking line that nothing exercised.


def test_a_queued_job_keeps_the_dashboard_polling():
    """QUEUED was in neither the terminal nor the active set, so ``interval_ms`` said
    "stop the timer" for a dashboard whose only job had just been submitted - and the
    row then never moved until the user pressed Refresh."""
    table = job_model.JobTable()
    table.replace([{"job_id": "JOB-1", "root": "/tmp/JOB-1", "state": "QUEUED"}])
    assert table.has_active is True
    assert table.interval_ms(visible=True) == job_model.INTERVAL_ACTIVE_MS
    assert table.interval_ms(visible=False) == job_model.INTERVAL_HIDDEN_MS


def test_a_completed_job_stops_the_timer():
    table = job_model.JobTable()
    table.replace([{"job_id": "JOB-1", "root": "/tmp/JOB-1", "state": "COMPLETED"}])
    assert table.interval_ms(visible=True) == 0


@pytest.mark.parametrize("payload", [
    {"kind": "solver_run", "duration": "n/a", "simulated_time": 12.0},
    {"kind": "solver_run", "duration": 100.0, "simulated_time": None, "iteration": "?"},
    {"kind": "calibration", "best_objective": "pending"},
    {"kind": "openfoam_build", "cells": "many"},
])
def test_a_broken_progress_payload_does_not_raise_in_a_timer_slot(payload):
    """``status.json`` is written by the solver side, and a crashed run can leave a
    string where a number belongs. Formatting it with ``:.4g`` raises inside a QTimer
    slot, with the table half painted and the traceback nowhere the user can see."""
    job = job_model.Job(job_id="JOB-1", root=Path("/tmp/JOB-1"), progress=payload)
    assert isinstance(job.progress_text, str)
    assert isinstance(job.objective_text, str)


def test_a_usable_number_is_still_formatted():
    job = job_model.Job(job_id="JOB-1", root=Path("/tmp/JOB-1"),
                        progress={"kind": "calibration", "best_objective": 0.0123456})
    assert job.objective_text == "0.01235"
    assert job_model._number(True) is None       # a flag is not a count


def test_an_unstructured_failure_shows_what_axqua_printed():
    """axqua dying with a traceback used to reach the user as "axqua returned something
    that is not JSON" - a statement about the protocol, for what is usually one readable
    line about a missing library."""
    exc = runner_client.RunnerError(
        "axqua returned something that is not JSON",
        returncode=1,
        stderr="Traceback (most recent call last):\n  ...\n"
               "ImportError: libgdal.so.32: cannot open shared object file")
    text = exc.user_text()
    assert "libgdal" in text
    assert "exited with code 1" in text


def test_a_structured_failure_shows_the_remedy_and_not_the_noise():
    """When axqua explains itself, its remedy is the answer - and stderr is then full of
    the narration it deliberately sent there."""
    exc = runner_client.RunnerError(
        "the mesh has 14 zero-area elements", remedy="Lower breakline_size and rebuild.",
        stderr="INFO reading DEM\nINFO meshing\n" * 50)
    text = exc.user_text()
    assert text == ("the mesh has 14 zero-area elements\n"
                    "Lower breakline_size and rebuild.")


def test_user_text_handles_anything_thrown_at_it():
    assert runner_client.user_text(ValueError("plain")) == "plain"
    assert "remedy" in runner_client.user_text(
        runner_client.RunnerError("failed", remedy="remedy"))


def test_the_list_of_cases_round_trips_through_the_settings_of_qgis(tmp_path):
    project = project_io.AxquaProject()
    project.add_case(tmp_path / "a.axq-case")
    project.add_case(tmp_path / "b.axq-case")
    project.active_case = project.cases[1]
    again = project_io.from_settings(project_io.as_settings(project))
    assert again.cases == [str(tmp_path / "a.axq-case"), str(tmp_path / "b.axq-case")]
    assert again.active_case == str(tmp_path / "b.axq-case")
    for broken in ("", "not json", "[1, 2]", None):
        assert project_io.from_settings(broken).cases == []


def test_a_case_added_before_the_project_is_saved_survives_the_save(tmp_path):
    """Stored relative to QGIS's working directory, an entry resolved later against the
    project's own folder - a path that had never existed anywhere."""
    case = tmp_path / "cases" / "inn" / "case-config.yml"
    case.parent.mkdir(parents=True)
    case.write_text("telemac: {}\n", encoding="utf-8")

    project = project_io.AxquaProject()
    project.add_case(case)
    assert Path(project.cases[0]).is_absolute()
    assert project.active_case_path() == case

    project_io.save(project, tmp_path / "reach.axqua-prj")
    # Now that there is a folder to be relative to, the entry becomes portable.
    assert project.cases[0] == str(Path("cases") / "inn" / "case-config.yml")
    assert project.active_case_path() == case
    assert project_io.load(tmp_path / "reach.axqua-prj").active_case_path() == case


def test_the_glob_fallback_is_bounded(tmp_path):
    """An OpenFOAM job directory holds a time directory per write per rank. Walking one
    unbounded is minutes of stat calls with nothing on screen to explain the freeze."""
    from axqua_plugin.core import result_loader

    results = tmp_path / "results"
    results.mkdir()
    for rank in range(3):
        deep = results / f"processor{rank}" / "0.1" / "uniform"
        deep.mkdir(parents=True)
        (deep / "time").write_text("noise", encoding="utf-8")
    (results / "reach.slf").write_text("mesh", encoding="utf-8")

    found = result_loader.discover(tmp_path)
    assert [i.name for i in found.layers] == ["reach"]
    assert found.from_manifest is False
    assert len(result_loader._walk(results, 4)) == 4


def test_the_manifest_wins_over_the_glob(tmp_path):
    from axqua_plugin.core import result_loader

    results = tmp_path / "results"
    results.mkdir()
    (results / "r2d.slf").write_text("mesh", encoding="utf-8")
    (results / "results.json").write_text(json.dumps({
        "job_id": "JOB-7",
        "results": [{"name": "depth", "path": "results/r2d.slf", "kind": "mesh",
                     "style": "water-depth", "variable": "WATER DEPTH"}]}),
        encoding="utf-8")

    found = result_loader.discover(tmp_path)
    assert found.from_manifest is True and found.job_id == "JOB-7"
    assert found.layers[0].variable == "WATER DEPTH"


def test_the_crs_of_the_case_is_read_from_the_manifest(tmp_path):
    from axqua_plugin.core import result_loader

    results = tmp_path / "results"
    results.mkdir()
    (results / "r2d.slf").write_text("mesh", encoding="utf-8")
    entry = {"name": "depth", "path": "results/r2d.slf", "kind": "mesh"}
    manifest = results / "results.json"

    manifest.write_text(json.dumps({"crs_epsg": 25832, "results": [entry]}), "utf-8")
    assert result_loader.discover(tmp_path).crs_epsg == 25832
    # a job that predates the entry, and one whose entry is unusable
    manifest.write_text(json.dumps({"results": [entry]}), "utf-8")
    assert result_loader.discover(tmp_path).crs_epsg is None
    manifest.write_text(json.dumps({"crs_epsg": "utm", "results": [entry]}), "utf-8")
    assert result_loader.discover(tmp_path).crs_epsg is None


def test_a_corrupt_manifest_falls_back_to_the_glob(tmp_path):
    from axqua_plugin.core import result_loader

    results = tmp_path / "results"
    results.mkdir()
    (results / "r2d.slf").write_text("mesh", encoding="utf-8")
    (results / "results.json").write_text("{ this is not json", encoding="utf-8")

    found = result_loader.discover(tmp_path)
    assert found.from_manifest is False
    assert [i.name for i in found.layers] == ["r2d"]


# ------------------------------------------------- Qt6 and security regressions
#
# Both classes of problem below were reported by plugins.qgis.org's own analysis on
# upload, which is a slow way to find out. These run them locally instead.


#: Enums that Qt6 requires to be written scoped. QGIS's checker reads the source and
#: flags the unscoped literal, and on Qt6 the unscoped spelling genuinely stops working -
#: so the literal must not appear outside compat.py, which resolves it by name for both.
UNSCOPED_ENUMS = [
    (r"QgsUnitTypes\.LayoutMillimeters", "QgsUnitTypes.LayoutUnit.LayoutMillimeters"),
    (r"QgsLayoutItemPicture\.FormatSVG", "QgsLayoutItemPicture.Format.FormatSVG"),
    (r"QgsTask\.CanCancel", "QgsTask.Flag.CanCancel"),
    (r"QgsColorRampShader\.Interpolated", "QgsColorRampShader.Type.Interpolated"),
    (r"QgsLegendStyle\.(Title|Group|Subgroup|SymbolLabel)", "QgsLegendStyle.Style.*"),
    (r"Qt\.(UserRole|AlignRight|AlignCenter|MatchExactly)\b", "Qt.<Scope>.*"),
    # QGIS's Qt6 check flagged QgsWkbTypes.PointGeometry on 2026-10-25; the member lives in Qgis.GeometryType since QGIS 3.30, and the QgsWkbTypes spellings are aliases.
    (r"QgsWkbTypes\.(GeometryType\.)?(Point|Line|Polygon|Unknown|Null)Geometry\b",
     "Qgis.GeometryType.*"),
    # The same check refused 1.8.0 on 2026-12-14 for QgsEditFormConfig.SuppressOn, the fallback of
    # survey_layers._no_form for a QGIS older than the plugin supports.
    (r"QgsEditFormConfig\.Suppress(On|Off|Default)\b", "Qgis.AttributeFormSuppression.*"),
]

#: Every scope ``Qt`` member the plugin uses lives under. Anything else spelled
#: ``Qt.Something`` is an unscoped literal, which is the Qt6 hazard - listing the scopes
#: rather than the members means a *newly written* unscoped enum is caught too, which
#: the six patterns above could not do.
QT_SCOPES = {"ItemDataRole", "AlignmentFlag", "DockWidgetArea", "ItemFlag", "MatchFlag",
             "CheckState", "CursorShape", "Orientation", "TextFormat", "KeyboardModifier",
             "WindowType", "FocusPolicy", "ScrollBarPolicy", "PenStyle", "GlobalColor"}


def test_no_new_unscoped_qt_enum_creeps_in():
    """The rule compat.py states, enforced generally rather than case by case."""
    import re

    used = re.compile(r"\bQt\.([A-Z][A-Za-z_]*)")
    offenders = []
    for path in (PLUGIN_ROOT / "axqua").rglob("*.py"):
        if path.name == "compat.py":
            continue
        for n, line in enumerate(path.read_text("utf-8").splitlines(), 1):
            for name in used.findall(line):
                if name not in QT_SCOPES:
                    offenders.append(f"{path.relative_to(PLUGIN_ROOT)}:{n}  Qt.{name}")
    assert offenders == [], (
        "unscoped Qt enum - resolve it in compat.py with enum_value: " + str(offenders))


def test_every_enum_of_qt_and_qgis_is_written_with_its_enum():
    """Resolve each ``Class.Member`` the plugin writes and refuse an enum member without its enum.

    The patterns above name the spellings the Qt6 check of the plugin repository has refused so far,
    one refusal at a time (2026-10-25, 2026-12-14). This asks PyQGIS instead, so it also finds a
    spelling nobody has listed yet: every name a module imports from ``qgis.*`` is looked up, and
    ``QgsEditFormConfig.SuppressOn`` is reported because its value is a member of an enum while its
    name is not that enum. compat.py resolves enums from text and has no such literal.
    """
    import ast
    import enum

    if importlib.util.find_spec("qgis") is None:
        pytest.skip("needs PyQGIS to resolve the names")
    import importlib as _importlib

    def enum_of(owner, attr):
        try:
            value = getattr(owner, attr)
        except Exception:                               # noqa: BLE001 - a name QGIS resolves lazily
            return None
        if isinstance(value, type):
            return None
        kind = type(value)
        if not (isinstance(value, enum.Enum) or type(kind).__name__ == "enumtype"):
            return None
        return None if attr == kind.__name__ else kind.__name__

    offenders = []
    for path in sorted((PLUGIN_ROOT / "axqua").rglob("*.py")):
        tree = ast.parse(path.read_text("utf-8"))
        names = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("qgis"):
                try:
                    module = _importlib.import_module(node.module)
                except ImportError:
                    continue
                for alias in node.names:
                    if hasattr(module, alias.name):
                        names[alias.asname or alias.name] = getattr(module, alias.name)
        for node in ast.walk(tree):
            if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                    and node.value.id in names):
                scope = enum_of(names[node.value.id], node.attr)
                if scope:
                    offenders.append(f"{path.relative_to(PLUGIN_ROOT)}:{node.lineno}:"
                                     f"{node.col_offset}  {node.value.id}.{node.attr} (enum {scope})")
    assert offenders == [], "write the enum before the member, or resolve it in compat.py: " + str(offenders)


@pytest.mark.parametrize("pattern,scoped", UNSCOPED_ENUMS)
def test_no_unscoped_qt_enum_outside_compat(pattern, scoped):
    """compat.py is the one file allowed to name both spellings - that is its job."""
    import re

    bad = re.compile(pattern)
    offenders = []
    for path in (PLUGIN_ROOT / "axqua").rglob("*.py"):
        if path.name == "compat.py":
            continue
        for n, line in enumerate(path.read_text("utf-8").splitlines(), 1):
            if bad.search(line):
                offenders.append(f"{path.relative_to(PLUGIN_ROOT)}:{n}")
    assert offenders == [], (f"unscoped enum; use the scoped form ({scoped}) via "
                            f"compat: {offenders}")


def test_no_exec_underscore_anywhere():
    """``exec_`` was removed in Qt6. compat routes it through getattr, so neither a member call nor a function of that name exists anywhere, compat included: QGIS's Qt6 check reads compat too and asked on 2026-10-25 for its ``def exec_`` to be renamed."""
    import re

    bad = re.compile(r"\.exec_\(|\bdef exec_\b")
    offenders = [str(p.relative_to(PLUGIN_ROOT))
                 for p in (PLUGIN_ROOT / "axqua").rglob("*.py")
                 if bad.search(p.read_text("utf-8"))]
    assert offenders == []


def test_optional_enums_degrade_instead_of_raising():
    """``enum_value(..., default=None)`` is what stops a member that a given QGIS lacks
    from breaking the import - and with it the whole plugin - rather than costing one
    styling nicety. QgsMeshRendererVectorSettings.ColoringMethod is exactly that case.
    """
    if importlib.util.find_spec("qgis") is None:
        pytest.skip("compat imports PyQGIS, which is not available here")

    from axqua_plugin.compat import enum_value          # noqa: PLC0415

    class Empty:
        pass

    assert enum_value(Empty, "Nope.Nope", default=None) is None
    with pytest.raises(AttributeError):
        enum_value(Empty, "Nope.Nope")


def test_the_plugin_passes_a_security_scan():
    """The same bandit analysis plugins.qgis.org runs on upload.

    Every subprocess call here passes an argument **list** with no shell, which is what
    makes running a user-configured executable safe; the ``# nosec`` markers record that
    reasoning at the call site rather than hiding it in a config file.
    """
    import subprocess
    import sys

    if importlib.util.find_spec("bandit") is None:
        pytest.skip("bandit is not installed")
    proc = subprocess.run([sys.executable, "-m", "bandit", "-r",
                           str(PLUGIN_ROOT / "axqua"), "-q", "-f", "json"],
                          capture_output=True, text=True)
    results = json.loads(proc.stdout or "{}").get("results", [])
    assert results == [], "\n".join(
        f"{r['filename']}:{r['line_number']} [{r['test_id']}] {r['issue_text']}"
        for r in results)


def test_a_waiting_job_says_whom_it_waits_for_in_the_progress_column():
    """Its progress is still empty, and "run 0" beside STARTING reads as a job that
    hangs."""
    from axqua_plugin.core.job_model import Job as JobRow

    waiting = JobRow(job_id="b", root=Path("."), state="STARTING", kind="calibration",
                     phase="waiting for 2026-10-08-example-isar-steady-8e7bc5",
                     progress={"kind": "calibration"})
    assert waiting.progress_text == "waiting for 2026-10-08-example-isar-steady-8e7bc5"
    running = JobRow(job_id="b", root=Path("."), state="RUNNING", kind="calibration", phase="",
                     progress={"kind": "calibration", "iteration": 5,
                               "max_iterations": 12})
    assert running.progress_text == "run 5/12"
    # a phase left over on a job that has ended is not a reason to say it waits
    ended = JobRow(job_id="b", root=Path("."), state="CANCELLED", kind="calibration",
                   phase="waiting for x", progress={"kind": "calibration"})
    assert not ended.progress_text.startswith("waiting")


# ------------------------------------------------------------------ the fixed tabs

#: The tabs the user's instructions prescribe, in their order, with their sub-tabs.
#: The user's corrections of 2026-10-16: Mesh convergence and Morphodynamic simulation
#: moved into Simulations, whose TELEMAC sub-tab is the baseline. The user's order of
#: 2026-10-24: a sub-tab Hydrology, TELEMAC only.
PRESCRIBED = [
    ("Configuration", []),
    ("Case Setup", []),
    ("Preprocessing", []),
    ("Simulations", ["Baseline (Telemac)", "OpenFOAM", "Mesh convergence",
                     "Morphodynamics", "Hydrology"]),
    ("Calibration & validation", []),
    ("Postprocessing", ["QGIS", "ParaView", "VisIt"]),
    ("Batch-processing", []),
]

DOCS = PLUGIN_ROOT.parent / "docs"


def test_the_tabs_are_the_prescribed_ones_in_their_order():
    from axqua_plugin.gui import sections

    assert [(s.title, [sub.title for sub in s.subsections])
            for s in sections.SECTIONS] == PRESCRIBED


def test_every_tab_and_sub_tab_opens_a_label_that_exists_on_its_page():
    """Help opens ``<page>.html#<label>``. A label that moved to another page, or was
    renamed, would open the right book at the wrong place without any error."""
    from axqua_plugin.gui import sections

    keys = sections.help_keys()
    # 7 tabs, 8 sub-tabs, 4 installation wizards (the compiler for the GPU since 2026-12-11), 2 Setup Wizards and the windows of the example case, of the import of a TELEMAC case, of Clean Up, of the hydrology data wizard, of the sediment transport wizard, of the survey planner, of the surface velocity and of the calibration parameters, and the roughness estimate, the overview of the workflows one page per workflow (five since 2026-12-26), and the window Ecohydraulics
    assert len(keys) == len({key for key, _, _ in keys}) == 7 + 8 + 4 + 2 + 8 + 7 + 1
    for key, page, label in keys:
        text = (DOCS / f"{page}.rst").read_text(encoding="utf-8")
        assert f".. _{label}:" in text, f"{key}: {label} is not on {page}"
    assert sections.help_target("hydraulics") == ("usage/hydraulic-simulations",
                                                  "help-hydraulics")
    assert sections.help_target("hydraulics", "openfoam")[1] == "help-hydraulics-openfoam"
    # a study within Simulations opens its own page
    assert sections.help_target("hydraulics", "mesh") == ("usage/mesh-convergence",
                                                          "help-mesh-convergence")
    assert sections.help_target("hydraulics", "morphodynamics")[0] == \
        "usage/morphodynamic-simulations"
    assert sections.help_target("hydraulics", "hydrology") == (
        "usage/hydrology-simulations", "help-hydrology")


def test_a_capability_is_shown_on_the_tab_of_its_section():
    from axqua_plugin.gui import sections

    assert sections.placement("telemac", "steady2d") == ("hydraulics", "telemac")
    assert sections.placement("telemac", "gain_lose") == ("hydraulics", "telemac")
    assert sections.placement("openfoam", "free_surface_3d") == ("hydraulics", "openfoam")
    assert sections.placement("telemac", "vertical_convergence") == ("hydraulics",
                                                                     "mesh")
    assert sections.placement("openfoam", "mesh_convergence") == ("hydraulics", "mesh")
    assert sections.placement("telemac", "morphodynamics") == ("hydraulics",
                                                               "morphodynamics")
    assert sections.placement("openfoam", "morphodynamics") == ("hydraulics",
                                                                "morphodynamics")
    assert sections.placement("openfoam", "calibration") == ("calibration", "")


def test_a_capability_nobody_placed_still_gets_shown():
    """aXqua may grow a capability this plugin has never heard of. It appears with the
    simulations of its solver instead of nowhere."""
    from axqua_plugin.gui import sections

    assert sections.placement("telemac", "ice_cover") == ("hydraulics", "telemac")
    assert sections.placement("delft3d", "tides") == ("hydraulics", "")


def test_help_opens_the_published_documentation_at_the_section_of_the_tab():
    """Without a copy built on this computer, Help opens the published documentation (no copy is built into the plugin)."""
    from axqua_plugin.gui import help as help_pages

    assert help_pages.url_for("hydraulics", "mesh") == (
        "https://axqua.eu/usage/mesh-convergence.html#help-mesh-convergence")
    assert help_pages.url_for("postprocessing", "visit").endswith(
        "usage/postprocessing.html#help-postprocessing-visit")
    assert help_pages.url_for_window("install-telemac").endswith(
        "installation/simulation-software.html#install-telemac")
    assert not hasattr(help_pages, "LOCAL")


def test_help_opens_the_documentation_in_the_language_of_qgis(monkeypatch):
    from axqua_plugin.gui import help as help_pages

    monkeypatch.setattr(help_pages, "language", lambda: "de")
    assert help_pages.url_for("case") == "https://axqua.eu/de/usage/case-setup.html#help-case-setup"
    monkeypatch.setattr(help_pages, "language", lambda: "fr")
    assert help_pages.url_for("case").startswith("https://axqua.eu/fr/usage/")


def test_help_opens_a_copy_built_on_this_computer_when_the_browser_can_read_it(tmp_path,
                                                                             monkeypatch):
    """The user's decision of 2026-10-18: the local copy first, the published one otherwise."""
    from axqua_plugin.gui import help as help_pages

    site = tmp_path / "site"
    help_pages.configure({"local": str(site), "languages": ["en", "de"], "readable": True})
    assert help_pages.url_for("case") == f"{site.as_uri()}/usage/case-setup.html#help-case-setup"
    monkeypatch.setattr(help_pages, "language", lambda: "de")
    assert help_pages.url_for("case").startswith(f"{site.as_uri()}/de/usage/")
    monkeypatch.setattr(help_pages, "language", lambda: "fr")      # not built in French
    assert help_pages.url_for("case").startswith(f"{site.as_uri()}/usage/")
    # a browser in a sandbox that cannot read the copy gets the published documentation
    help_pages.configure({"local": str(site), "languages": ["en"], "readable": False})
    assert help_pages.url_for("case").startswith("https://axqua.eu/fr/")


def test_a_local_page_is_opened_through_a_page_that_keeps_its_section(tmp_path):
    """xdg-open and Chromium drop the part after # of a file address."""
    from axqua_plugin.gui import help as help_pages

    site = tmp_path / "site"
    site.mkdir()
    help_pages.configure({"local": str(site), "languages": ["en"], "readable": True})
    url = help_pages.url_for("case")
    page = help_pages.forwarding_page(url)
    assert page == site / "_help" / "open.html"
    text = page.read_text(encoding="utf-8")
    assert f'content="0; url={url}"' in text and f'location.replace("{url}")' in text


def test_a_finding_links_to_its_code_on_the_page_of_its_severity():
    from axqua_plugin.gui import help as help_pages

    warning = help_pages.url_for_code("axqua.environment.ambient")
    assert warning.endswith("troubleshooting/warnings.html#axqua-environment-ambient")
    error = help_pages.url_for_code("axqua.config.invalid_value", "error")
    assert error.endswith("troubleshooting/errors.html#axqua-config-invalid-value")


# ------------------------------------------------------------------ batch


def test_the_steps_of_a_batch_keep_the_order_of_the_workflow():
    from axqua_plugin.core import batch

    assert batch.ordered(["calibration", "steady", "nonsense", "preprocessing",
                          "steady"]) == ["preprocessing", "steady", "calibration"]
    assert [s.kind for s in batch.STEPS if s.default] == ["preprocessing", "steady"]


def test_the_fine_sediment_steps_follow_the_hydraulic_ones_in_a_batch():
    """In the order of the tabs: behind the hydraulic simulations, before the
    calibration. They belong to OpenFOAM, which the step says, because TELEMAC has a
    capability of the same name."""
    from axqua_plugin.core import batch

    kinds = [s.kind for s in batch.STEPS]
    build, run = kinds.index("openfoam-sediment-build"), kinds.index("openfoam-sediment")
    assert kinds.index("steady-3d") < build < run < kinds.index("calibration")
    assert batch.step("openfoam-sediment").solver == "openfoam"
    assert batch.step("openfoam-sediment").needs == "morphodynamics"
    assert batch.ordered(["openfoam-sediment", "steady", "openfoam-sediment-build"]) == [
        "steady", "openfoam-sediment-build", "openfoam-sediment"]


def test_the_batch_script_waits_for_each_job_and_stops_at_a_failed_one(tmp_path):
    import subprocess

    from axqua_plugin.core import batch

    text = batch.script("/data/my reach/case.axq-case", ["steady", "preprocessing"],
                        axqua="/opt/my env/bin/axqua")
    assert "AXQUA='/opt/my env/bin/axqua'" in text          # a space stays one word
    assert "CASE='/data/my reach/case.axq-case'" in text
    assert text.index("run_step preprocessing") < text.index("run_step steady")
    assert '[ "$state" = "COMPLETED" ] || exit 1' in text
    script = tmp_path / "batch.sh"
    script.write_text(text, encoding="utf-8")
    assert subprocess.run(["bash", "-n", str(script)]).returncode == 0


def test_the_choices_of_a_wizard_become_the_flags_of_the_install_command():
    """An empty field sends nothing, so that aXqua applies its own default."""
    from axqua_plugin.core.runner_client import install_flags

    assert install_flags(None) == []
    assert install_flags({"folder": "", "tag": "", "jobs": 0, "visualization": True,
                          "smoke_test": True, "bind": True, "examples": False}) == []
    assert install_flags({"folder": "/home/x/opt", "tag": "v9.1.1",
                          "salome": "/home/x/SALOME 9.15.tar.gz"}) == [
        "--folder", "/home/x/opt", "--tag", "v9.1.1",
        "--salome", "/home/x/SALOME 9.15.tar.gz"]          # one argument, with its space
    assert install_flags({"reuse_openfoam": "no", "jobs": 4, "visualization": False,
                          "examples": True, "smoke_test": False, "bind": False,
                          "base": "ubuntu24", "telemac_examples": "none"}) == [
        "--reuse-openfoam", "no", "--jobs", "4", "--base", "ubuntu24",
        "--telemac-examples", "none", "--no-visualization", "--examples",
        "--no-smoke-test", "--no-bind"]
    assert install_flags({"telemac_examples": "inputs"}) == []       # the default
    assert install_flags({"telemac_examples": "all"}) == ["--telemac-examples", "all"]
    # the one question of the wizards about the postprocessors; VisIt is the default
    assert install_flags({"scope": "user"}) == []                     # the default
    assert install_flags({"scope": "system"}) == ["--for-all-users"]
    assert install_flags({"viewers": "both"}) == []
    assert install_flags({"viewers": "paraview"}) == ["--no-visit"]
    assert install_flags({"viewers": "none"}) == ["--no-visualization"]
    assert install_flags({"visit": False}) == ["--no-visit"]          # what a script sends
    # OpenFOAM for the GPU only on a yes: no and no answer leave the cores, the default
    assert install_flags({"gpu": "no", "nvhpc": "/home/x/nvidia/hpc_sdk"}) == []
    assert install_flags({"gpu": "", "nvhpc": "/home/x/nvidia/hpc_sdk"}) == []
    assert install_flags({"gpu": "yes", "nvhpc": "/home/x/nvidia/hpc_sdk"}) == [
        "--gpu", "--nvhpc", "/home/x/nvidia/hpc_sdk"]
    # TELEMAC: aXqua's changes and the build for the GPU when possible ("auto") send
    # nothing; the folders of the compilers go along as hints whatever the answer
    assert install_flags({"telemac_gpu": "auto", "nvhpc": "", "amdflang": "",
                          "stock": False}) == []
    assert install_flags({"telemac_gpu": "no"}) == ["--no-gpu"]
    assert install_flags({"telemac_gpu": "yes", "amdflang": "/home/x/opt/amd"}) == [
        "--gpu", "--amdflang", "/home/x/opt/amd"]
    assert install_flags({"telemac_gpu": "auto", "nvhpc": "/home/x/opt/nvidia/hpc_sdk"}) == [
        "--nvhpc", "/home/x/opt/nvidia/hpc_sdk"]
    assert install_flags({"stock": True}) == ["--stock"]
    assert install_flags({"accept_license": True}) == ["--accept-license"]


def test_the_client_asks_for_an_example_with_its_name_and_folder(monkeypatch):
    from axqua_plugin.core import runner_client

    sent = []

    class Answer:
        data = {"folder": "/work/example-isar"}

    client = runner_client.RunnerClient.__new__(runner_client.RunnerClient)
    monkeypatch.setattr(runner_client.RunnerClient, "call",
                        lambda self, args, **kwargs: sent.append(list(args)) or Answer())
    assert client.example_get("example-isar", "/work") == {"folder": "/work/example-isar"}
    client.example_list()
    assert sent == [["example", "get", "example-isar", "--folder", "/work"],
                    ["example", "list"]]


def test_the_water_temperature_is_a_simulation_of_openfoam_and_a_part_of_telemacs():
    from axqua_plugin.core import batch
    from axqua_plugin.gui.capability_tabs import CapabilityView
    from axqua_plugin.gui.sections import SECTIONS

    layers = CapabilityView(name="water_temperature", solver="openfoam", implemented="yes",
                            configured=True, built=False)
    assert layers.title == "Water temperature in three dimensions" and layers.needs_build
    assert (layers.build_kind, layers.submit_kind) == ("openfoam-temperature-build",
                                                       "openfoam-temperature")
    off = CapabilityView(name="water_temperature", solver="openfoam", implemented="yes",
                         configured=False)
    assert "Simulate the water temperature with OpenFOAM" in off.reason
    tracer = CapabilityView(name="water_temperature", solver="telemac", implemented="yes",
                            configured=True)
    assert tracer.submit_kind is None and "Unsteady 2D simulation" in tracer.reason

    kinds = [step.kind for step in batch.STEPS]
    assert (kinds.index("steady") < kinds.index("openfoam-temperature-build")
            < kinds.index("openfoam-temperature"))
    simulations = next(section for section in SECTIONS if section.key == "hydraulics")
    for solver in ("telemac", "openfoam"):
        assert (solver, "water_temperature") in simulations.subsection(solver).capabilities
