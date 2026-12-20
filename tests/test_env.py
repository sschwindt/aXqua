"""How the TELEMAC solver is launched (:mod:`axqua.env`).

The launcher scripts (``telemac2d.py`` / ``telemac3d.py``) import numpy, which the
bare pysource shell does not necessarily provide, so they have to be run with an
interpreter that has it. These tests pin *how* that interpreter is chosen, because
the tempting shortcut - wrapping the call in ``mamba run -n <some-env>`` - bakes a
machine assumption into the package (that mamba exists, that the env has that name,
and that ``MAMBA_ROOT_PREFIX`` resolves) and breaks on any machine where one of
those is different.

Run via: mamba run -n axqua-env pytest tests/test_env.py
"""

from __future__ import annotations

import subprocess
import sys

import pytest


def _runtime(tmp_path, **kw):
    from axqua.config import TelemacEnv
    from axqua.env import TelemacRuntime

    pysource = tmp_path / "pysource.sh"
    pysource.write_text("true\n")
    return TelemacRuntime(TelemacEnv(pysource=pysource, **kw))


def _captured_command(runtime, tmp_path, monkeypatch, **kw):
    """The shell command run_solver would run, without running it."""
    seen = {}

    def fake_run(command, cwd=None, check=True, on_line=None, **kwargs):
        # **kwargs so this stub survives ShellRuntime.run growing a parameter (it has
        # gained should_stop/env for cancellable, detached runs); the assertions here
        # are about the command string, not the call signature.
        seen["command"] = command
        seen.update(kwargs)
        return None

    monkeypatch.setattr(runtime, "run", fake_run)
    runtime.run_solver("case.cas", cwd=tmp_path, **kw)
    return seen["command"]


def test_launcher_runs_under_axquas_own_interpreter(tmp_path, monkeypatch):
    """Default: the interpreter axqua is running in - which has numpy by
    construction, since axqua depends on it."""
    rt = _runtime(tmp_path)
    cmd = _captured_command(rt, tmp_path, monkeypatch, ncsize=1)

    assert sys.executable in cmd
    # the launcher is resolved inside the sourced shell, so no install layout is
    # assumed here either
    assert '"$(command -v telemac2d.py)"' in cmd
    assert "case.cas" in cmd


def test_no_conda_environment_is_hard_coded(tmp_path, monkeypatch):
    """The machine assumption this module must not make.

    Asserted on the command *shape*, not on substrings: the interpreter is
    ``sys.executable``, and its path legitimately carries the environment name
    (``.../envs/axqua-env/bin/python``, and on a conda install the string
    "conda" too) whenever axqua itself runs inside one. What must not appear
    is an env-*activation* wrapper naming an environment.
    """
    rt = _runtime(tmp_path)
    cmd = _captured_command(rt, tmp_path, monkeypatch, ncsize=1)

    for wrapper in ("mamba run", "conda run", "conda activate", "source activate"):
        assert wrapper not in cmd
    # the only interpreter named is the running one - no environment is named
    # (the settings that leave the choice of the cores to the system stand before it)
    words = [word for word in cmd.split() if not word.startswith(("OMPI_MCA_", "PRTE_MCA_"))]
    assert words[0] == sys.executable


def test_solver_python_can_be_overridden(tmp_path, monkeypatch):
    """Config first, then the env var, then sys.executable - so a machine can
    redirect it without editing a config, and a case can pin it without touching
    the machine."""
    rt = _runtime(tmp_path, solver_python="/opt/other/bin/python")
    cmd = _captured_command(rt, tmp_path, monkeypatch, ncsize=1)
    assert "/opt/other/bin/python" in cmd

    rt2 = _runtime(tmp_path)
    monkeypatch.setenv("AXQUA_TELEMAC_PYTHON", "/opt/env/bin/python")
    cmd2 = _captured_command(rt2, tmp_path, monkeypatch, ncsize=1)
    assert "/opt/env/bin/python" in cmd2

    # the config wins over the environment
    rt3 = _runtime(tmp_path, solver_python="/opt/cfg/bin/python")
    cmd3 = _captured_command(rt3, tmp_path, monkeypatch, ncsize=1)
    assert "/opt/cfg/bin/python" in cmd3


@pytest.mark.parametrize("ncsize,expect", [(1, False), (8, True)])
def test_parallel_flag_follows_the_core_count(tmp_path, monkeypatch, ncsize, expect):
    rt = _runtime(tmp_path)
    cmd = _captured_command(rt, tmp_path, monkeypatch, ncsize=ncsize)
    assert ("--ncsize=" in cmd) is expect
    # the sortie listing the flux analysis reads is always requested, unzipped so a
    # parallel run's copy can be found
    assert "-s --nozip" in cmd


def test_solver_can_be_switched_to_3d(tmp_path, monkeypatch):
    rt = _runtime(tmp_path)
    cmd = _captured_command(rt, tmp_path, monkeypatch, ncsize=1, solver="telemac3d")
    assert '"$(command -v telemac3d.py)"' in cmd


def _check_command(runtime, monkeypatch):
    """The shell command check_available runs, without running it."""
    seen = {}

    def fake_run(command, cwd=None, check=True, **kwargs):
        seen["command"] = command
        return subprocess.CompletedProcess(command, 0, "3.12.15\n", "")

    monkeypatch.setattr(runtime, "run", fake_run)
    assert runtime.check_available() == "3.12.15"
    return seen["command"]


def test_the_check_runs_with_the_interpreter_of_the_launchers(tmp_path, monkeypatch):
    """A bare ``python``, which Ubuntu 26.04 does not have without python-is-python3,
    failed the check of every TELEMAC job that QGIS started (2026-12-10), while the
    launchers themselves ran with aXqua's own interpreter."""
    import shlex

    monkeypatch.delenv("AXQUA_TELEMAC_PYTHON", raising=False)
    command = _check_command(_runtime(tmp_path), monkeypatch)
    assert command.startswith(f"{shlex.quote(sys.executable)} - <<'__TMSETUP_PY__'\n")
    assert "from data_manip.formats.selafin import Selafin" in command
    assert not command.startswith("python ")

    monkeypatch.setenv("AXQUA_TELEMAC_PYTHON", "/opt/my python/bin/python3")
    command = _check_command(_runtime(tmp_path), monkeypatch)
    assert command.startswith("'/opt/my python/bin/python3' - <<")


# --------------------------------------------------------------------------- #
# TELEMAC built natively on Windows, entered by a .bat through cmd (the Windows
# test computer, 2026-11-09: a here-document and $(command -v ...) stopped both jobs)
# --------------------------------------------------------------------------- #


def _windows_runtime(tmp_path, monkeypatch, path):
    from axqua.config import TelemacEnv
    from axqua.core.environment import SolverEnvironment
    from axqua.env import TelemacRuntime

    runtime = TelemacRuntime(TelemacEnv(pysource=tmp_path / "pysource.win.bat"))
    runtime.environment = SolverEnvironment(kind="windows",
                                            setup_script=r"C:\Users\stud\opt\telemac\configs\pysource.win.bat")
    runtime.environment.assume_entered = False
    monkeypatch.setattr(runtime.environment, "capture", lambda **kw: {"PATH": path})
    monkeypatch.delenv("AXQUA_TELEMAC_PYTHON", raising=False)
    return runtime


def test_the_check_of_a_windows_telemac_runs_its_snippet_from_a_file(tmp_path, monkeypatch):
    runtime = _windows_runtime(tmp_path, monkeypatch, "")
    seen = {}

    def fake_run(command, cwd=None, check=True, **kwargs):
        seen["command"] = command
        snippet = command.split('" "')[1].rstrip('"')
        seen["code"] = open(snippet, encoding="utf-8").read()
        return subprocess.CompletedProcess(command, 0, "3.12.15\n", "")

    monkeypatch.setattr(runtime, "run", fake_run)
    assert runtime.check_available() == "3.12.15"
    assert "<<" not in seen["command"]
    assert seen["command"].startswith(f'"{sys.executable}" "')       # the batch file sets no Python
    assert "from data_manip.formats.selafin import Selafin" in seen["code"]


def test_a_windows_telemac_is_started_by_the_full_path_of_its_launcher(tmp_path, monkeypatch):
    scripts = tmp_path / "telemac" / "scripts" / "python3"
    scripts.mkdir(parents=True)
    (scripts / "telemac2d.py").write_text("")             # not executable, no .PY in PATHEXT
    runtime = _windows_runtime(tmp_path, monkeypatch, rf"C:\Windows\system32;{scripts};C:\Windows")
    command = _captured_command(runtime, tmp_path, monkeypatch, ncsize=1)
    assert command == f'"{sys.executable}" "{scripts / "telemac2d.py"}" "case.cas" -s --nozip'
    assert "$(" not in command and "'" not in command


def test_a_windows_telemac_without_its_launcher_says_so(tmp_path, monkeypatch):
    runtime = _windows_runtime(tmp_path, monkeypatch, r"C:\Windows\system32")
    monkeypatch.setattr(runtime, "run", lambda *a, **k: pytest.fail("nothing to run"))
    lines = []
    proc = runtime.run_solver("case.cas", cwd=tmp_path, check=False, on_line=lines.append)
    assert proc.returncode == 1
    assert lines and "telemac2d.py is not on the PATH" in lines[0]
    with pytest.raises(RuntimeError, match="telemac2d.py is not on the PATH"):
        runtime.run_solver("case.cas", cwd=tmp_path)


def test_a_cancel_on_windows_ends_the_whole_tree_of_the_run(monkeypatch, as_windows):
    """Ending only the cmd of the batch file left TELEMAC's launcher and telemac2d.exe running after CANCELLED (the Windows test computer, 2026-11-09)."""
    from axqua import env as env_mod

    as_windows(env_mod)
    seen = []
    monkeypatch.setattr(env_mod.subprocess, "run", lambda argv, **kw: seen.append(argv))

    class Proc:
        pid = 4242
        waited = killed = False

        def wait(self, timeout=None):
            self.waited = True

        def kill(self):
            self.killed = True

        def terminate(self):
            pytest.fail("terminate ends only the cmd, not what it started")

    proc = Proc()
    env_mod._terminate_tree(proc, grace=1)
    assert seen == [["taskkill", "/PID", "4242", "/T", "/F"]]
    assert proc.waited and not proc.killed


def _shell(tmp_path):
    from axqua.env import ShellRuntime

    script = tmp_path / "setup.sh"
    script.write_text("true\n")
    return ShellRuntime(script)


@pytest.mark.skipif(sys.platform == "win32", reason="bash command lines")
def test_a_silent_run_is_cancelled_without_waiting_for_its_next_line(tmp_path):
    """The cancel was noticed only after a line of output, and a parallel TELEMAC prints in bursts: its tree ended 6 s after the request (the Windows test computer, 2026-11-11)."""
    import time

    runtime = _shell(tmp_path)
    lines: list[str] = []
    seen: list[float] = []

    def keep(line: str) -> None:
        lines.append(line)
        seen.append(time.monotonic())

    # the cancel comes 0.5 s after the first line, while the command is silent; a fixed time after the start raced a slow runner, which had not printed the line yet (CI, 2026-11-12)
    proc = runtime.run("echo started; sleep 30; echo never", cwd=tmp_path, check=True,
                       on_line=keep, should_stop=lambda: bool(seen) and time.monotonic() > seen[0] + 0.5,
                       grace=5)
    assert seen and time.monotonic() - seen[0] < 5
    assert lines == ["started"]
    assert proc.returncode != 0                       # stopped, not raised


@pytest.mark.skipif(sys.platform == "win32", reason="bash command lines")
def test_a_cancellable_run_keeps_every_line_in_order(tmp_path):
    runtime = _shell(tmp_path)
    lines: list[str] = []
    proc = runtime.run("for i in $(seq 1 500); do echo line $i; done; sleep 0.4; echo end",
                       cwd=tmp_path, on_line=lines.append, should_stop=lambda: False)
    assert lines == [f"line {i}" for i in range(1, 501)] + ["end"]
    assert proc.stdout.splitlines() == lines and proc.returncode == 0


@pytest.mark.skipif(sys.platform == "win32", reason="bash command lines")
def test_a_failing_cancellable_run_still_raises(tmp_path):
    runtime = _shell(tmp_path)
    with pytest.raises(subprocess.CalledProcessError):
        runtime.run("echo x; exit 3", cwd=tmp_path, on_line=lambda line: None,
                    should_stop=lambda: False)


@pytest.mark.skipif(sys.platform == "win32", reason="bash command lines")
def test_the_lines_are_handed_over_on_the_calling_thread(tmp_path):
    """The callbacks write the job's logs and progress; they stay on the thread that started the run."""
    import threading

    runtime = _shell(tmp_path)
    threads = set()
    runtime.run("echo a; echo b", cwd=tmp_path,
                on_line=lambda line: threads.add(threading.get_ident()),
                should_stop=lambda: False)
    assert threads == {threading.get_ident()}


@pytest.mark.skipif(sys.platform == "win32", reason="bash command lines")
def test_a_reader_that_runs_ahead_waits_and_loses_nothing(tmp_path, monkeypatch):
    """Review of 2026-11-12: an unbounded queue let a fast solver fill the memory of a slow caller instead of waiting on its pipe."""
    import time

    from axqua import env as env_mod

    monkeypatch.setattr(env_mod, "_READ_AHEAD", 5)
    lines: list[str] = []

    def slow(line):
        time.sleep(0.001)
        lines.append(line)

    _shell(tmp_path).run("for i in $(seq 1 300); do echo $i; done", cwd=tmp_path, on_line=slow,
                         should_stop=lambda: False)
    assert lines == [str(i) for i in range(1, 301)]


@pytest.mark.skipif(sys.platform == "win32", reason="bash command lines")
def test_a_callback_that_raises_ends_the_command(tmp_path, monkeypatch):
    """Review of 2026-11-12: the reader went on draining the pipe of a solver nobody waited for."""
    from axqua import env as env_mod

    ended = []
    real = env_mod._terminate_tree
    monkeypatch.setattr(env_mod, "_terminate_tree", lambda proc, grace: (ended.append(proc.pid), real(proc, grace=1)))

    def broken(line):
        raise OSError("disk full")

    with pytest.raises(OSError, match="disk full"):
        _shell(tmp_path).run("echo first; sleep 30", cwd=tmp_path, on_line=broken, should_stop=lambda: False)
    assert len(ended) == 1
