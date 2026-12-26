"""Talking to axqua - over the command line, and only over the command line.

**The plugin never imports axqua.** That is not a stylistic preference; it is what
makes the whole thing work. QGIS ships its own Python, and axqua needs gmsh,
rasterio, geopandas and a solver's environment. Requiring those to coexist inside the
QGIS interpreter would make installation a support nightmare and would break the moment
QGIS updated. So the boundary is a subprocess and a JSON document, and either side can
be reinstalled without touching the other.

Everything here is therefore small and cheap: a job id, a state, a path. No field arrays
ever cross this line (plan §26).

**Discovery** follows the plan's order exactly, and fails loudly rather than falling back
to something that might be a different axqua:

1. the path configured in the plugin's settings;
2. ``$AXQUA_EXE``;
3. ``shutil.which("axqua")``;
4. the conda environments of this computer (:func:`conda_programs`), one named for aXqua first: QGIS has none of them on its ``PATH``;
5. otherwise an error naming all four.

The find is validated by running ``axqua --version`` **when it is configured**, not
when a job is submitted. A wrong or half-installed executable discovered at submit time
is a mystery; discovered in the settings dialog it is a sentence.

Running a subprocess *is* this module's job, so a security scanner will flag it. Every
call here passes an **argument list with no shell**, which is what makes that safe: the
vector reaches ``execve`` untouched, so a path containing a space, a quote or a semicolon
stays one argument and cannot become a second command. The executable itself is checked
to be an existing, executable file before it is ever run.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess  # nosec B404
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

ENV_VAR = "AXQUA_EXE"
#: The pre-rename spelling. Still honored, because a shell profile written before the
#: rename is not something the plugin should silently ignore.
LEGACY_ENV_VAR = "HYDROMATE_EXE"
SETTINGS_KEY = "axqua/executable"

#: Variables that QGIS sets for its own Python and its own libraries. Inherited, they make the axqua of another Python environment start QGIS's Python (``PYTHONHOME``), import QGIS's packages (``PYTHONPATH``) or read a ``proj.db`` and GDAL plugins of other versions: on QGIS for Windows the first call failed before aXqua said a word (review of 2026-11-06).
QGIS_VARIABLES = (
    "PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "PYTHONEXECUTABLE", "PYTHONUSERBASE",
    "PYTHONNOUSERSITE", "GDAL_DATA", "GDAL_DRIVER_PATH", "GDAL_FILENAME_IS_UTF8",
    "PROJ_DATA", "PROJ_LIB", "QT_PLUGIN_PATH", "QGIS_PREFIX_PATH",
)

#: Short calls only. Nothing here ever runs a solver - that is the whole point of the
#: job runner - so a call that takes this long has gone wrong.
DEFAULT_TIMEOUT = 60.0


class RunnerError(RuntimeError):
    """A axqua call failed. Carries the structured error when there was one."""

    def __init__(self, message: str, *, code: str = "", remedy: str = "",
                 subject: str = "", returncode: int | None = None,
                 stderr: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.remedy = remedy
        self.subject = subject
        self.returncode = returncode
        self.stderr = stderr

    def user_text(self) -> str:
        """Everything known about the failure, in the order a reader needs it.

        A structured error carries its own remedy and that is the whole answer. An
        *unstructured* one - a traceback, a missing shared library, a solver environment
        that will not source - carries no remedy, and then the tail of what axqua
        actually printed is the only diagnosis there is. Discarding it, as this used to,
        left the user with "axqua returned something that is not JSON" for every one of
        those failures.
        """
        parts = [self.message]
        if self.remedy:
            parts.append(self.remedy)
        else:
            # what the program or Windows wrote, in the language of the computer: on a line of its own, never inside the English sentence
            detail = _tail(self.stderr)
            if self.returncode:
                parts.append(f"axqua exited with code {self.returncode}.")
            if detail:
                parts.append(f"System output:\n{detail}")
        return "\n".join(parts)


class RunnerNotFound(RunnerError):
    """axqua could not be located. The message names every place looked."""


def user_text(exc: Exception) -> str:
    """The most informative rendering of *exc* there is.

    Every error callback in the plugin goes through this. ``str(exc)`` on a
    :class:`RunnerError` is only its first line, and silently drops the remedy that
    axqua computed and sent precisely so the user would not have to guess - which is
    what every asynchronous failure path used to do, exactly where jobs fail.
    """
    return exc.user_text() if isinstance(exc, RunnerError) else str(exc)


def submit_warnings(data) -> list[str]:
    """The warnings an ``axqua submit`` answer carries, as sentences.

    A submit that succeeds can still have changed something, such as the process count of a TELEMAC built without MPI (the Windows test computer, 2026-11-09); axqua gives such warnings in its answer since then, and an older axqua gives none.
    """
    out = []
    for text in (data.get("warnings") or []) if isinstance(data, dict) else []:
        text = str(text).strip()
        if text:
            text = text[0].upper() + text[1:]
            out.append(text if text.endswith((".", "!", "?")) else text + ".")
    return out


@dataclass
class RunnerInfo:
    """What a validated executable turned out to be."""

    path: str
    version: str
    source: str          # settings | environment | PATH | conda environment

    def describe(self) -> str:
        text = f"axqua {self.version} at {self.path} (found via {self.source})"
        return text + ("\n\n" + QGIS_PYTHON_WARNING if in_qgis_python(self.path) else "")


@dataclass
class Result:
    """One CLI call's outcome."""

    ok: bool
    command: str
    data: Any = None
    error: dict[str, Any] = field(default_factory=dict)
    returncode: int = 0
    stdout: str = ""
    stderr: str = ""


def find_executable(configured: str | None = None) -> RunnerInfo:
    """Locate and validate axqua, or raise with an actionable message."""
    candidates: list[tuple[str, str]] = []
    if configured:
        candidates.append((str(configured), "settings"))
    from_env = os.environ.get(ENV_VAR) or os.environ.get(LEGACY_ENV_VAR)
    if from_env:
        candidates.append((from_env, "environment"))
    on_path = shutil.which("axqua")
    if on_path:
        candidates.append((on_path, "PATH"))
    in_conda = conda_programs()
    candidates += [(path, "conda environment") for path in in_conda]

    problems: list[str] = []
    for path, source in candidates:
        try:
            version = _probe(path)
        except RunnerError as exc:
            problems.append(f"  {source}: {path} - {exc.message}"
                            + (f"\n    System output: {_tail(exc.stderr, 2)}" if exc.stderr else ""))
            continue
        return RunnerInfo(path=path, version=version, source=source)

    # Never a silent fallback to some other interpreter: say what was tried.
    lines = ["axqua could not be found.", "", "Looked in:",
             f"  1. the plugin setting ({configured or 'not set'})",
             f"  2. ${ENV_VAR} ({from_env or 'not set'})",
             f"  3. PATH ({on_path or 'not found'})",
             f"  4. conda and Miniforge environments ({len(in_conda) or 'none'} with axqua)"]
    if problems:
        lines += ["", "What was tried:"] + problems
    lines += ["", "Install it with",
              "    pip install axqua",
              "in the Python environment of your choice, then set the path in "
              "aXqua > Settings."]
    raise RunnerNotFound("\n".join(lines))


#: The folders conda, Miniforge, Mambaforge, Miniconda and Anaconda are installed in, below the home folder (installed for one user) or below ``%LOCALAPPDATA%``, ``%ProgramData%`` and ``/opt`` (for all users).
CONDA_FOLDERS = ("miniforge3", "mambaforge", "miniconda3", "anaconda3", "micromamba", "Miniforge3",
                 "Miniconda3", "Anaconda3", os.path.join(".local", "share", "mamba"))


def conda_prefixes(home: Path | None = None, environ: dict | None = None) -> list[Path]:
    """The folders of the conda environments of this computer, base environments included.

    QGIS never has an environment on its ``PATH`` (on Windows the Anaconda Prompt sets it, QGIS's start menu entry does not), so ``pip install axqua`` in an environment left the plugin without a program until its path was typed in (the student's report of 2026-11-07). conda writes every environment it creates into ``~/.conda/environments.txt``, wherever its folder is; the usual folders are looked in as well, for an environment made by mamba or an older conda.
    """
    home = Path(home) if home is not None else Path.home()
    environ = os.environ if environ is None else environ
    prefixes: list[Path] = []
    try:
        listed = (home / ".conda" / "environments.txt").read_text("utf-8", errors="replace").splitlines()
    except OSError:
        listed = []
    prefixes += [Path(line.strip()) for line in listed if line.strip() and not line.startswith("#")]
    roots = [home / name for name in CONDA_FOLDERS]
    for key in ("LOCALAPPDATA", "ProgramData", "PROGRAMDATA"):
        if environ.get(key):
            roots += [Path(environ[key]) / name for name in CONDA_FOLDERS]
    if os.name != "nt":
        roots += [Path("/opt") / name for name in CONDA_FOLDERS]
    roots.append(home / ".conda")              # environments conda made there, with no write access to its own folder
    for root in roots:
        prefixes.append(root)
        try:
            prefixes += sorted(p for p in (root / "envs").iterdir() if p.is_dir())
        except OSError:
            pass
    seen: set[str] = set()
    unique = []
    for prefix in prefixes:
        key = os.path.normcase(str(prefix))
        if key not in seen:
            seen.add(key)
            unique.append(prefix)
    return unique


def conda_programs(home: Path | None = None, environ: dict | None = None) -> list[str]:
    """Every axqua of a conda environment, an environment whose name contains "axqua" first; never one inside QGIS's Python."""
    found = []
    for prefix in conda_prefixes(home, environ):
        program = prefix / "Scripts" / "axqua.exe" if os.name == "nt" else prefix / "bin" / "axqua"
        if program.is_file() and not in_qgis_python(str(program)):
            found.append(str(program))
    return sorted(found, key=lambda path: "axqua" not in Path(path).parents[1].name.lower())


def _probe(path: str) -> str:
    """Run ``--version`` and check it parses. A wrong binary is caught here.

    *path* is resolved and checked to be an existing regular file **before** it is
    executed. That is not ceremony: the value arrives from a settings field, an
    environment variable or ``PATH``, and running it is the one moment where a wrong
    value becomes a wrong process rather than a wrong string.
    """
    resolved = Path(path).expanduser()
    if not resolved.is_file():
        raise RunnerError("no such file")
    if not os.access(resolved, os.X_OK):
        raise RunnerError("not executable")
    if os.name == "nt" and resolved.suffix.lower() not in (".exe", ".bat", ".cmd", ".com"):
        # os.access says yes to any file on Windows; running it fails with a WinError 193
        raise RunnerError("not a Windows program: select the axqua.exe in the Scripts folder of the environment aXqua is installed in")
    try:
        # A list, never a string, and never shell=True: the argument vector goes to
        # execve untouched, so nothing in *path* can be interpreted as a command,
        # a pipe or a redirection. This is what makes an arbitrary configured path
        # safe to run rather than merely usual.
        proc = subprocess.run(  # nosec B603
            [str(resolved), "--version"], capture_output=True, **_text(),
            timeout=30, env=backend_env(), **_no_window())
    except FileNotFoundError:
        raise RunnerError("no such file") from None
    except PermissionError:
        raise RunnerError("not executable") from None
    except (OSError, subprocess.SubprocessError) as exc:
        raise RunnerError("it could not be started", stderr=str(exc)) from exc
    text = (proc.stdout or proc.stderr or "").strip()
    if proc.returncode != 0:
        raise RunnerError(f"'--version' exited with {proc.returncode}: {text[:200]}")
    if not text.lower().startswith("axqua"):
        # Something else answered. Reporting it as a wrong executable is far kinder than
        # letting it fail obscurely at submit time.
        raise RunnerError(f"this does not look like axqua (said {text[:60]!r})")
    version = text.split()[-1]
    _require_minimum(version)
    return version


#: The oldest axqua this plugin works with. An older one presented as a series of unexplained parse failures; since 1.0 the plugin also calls commands that 0.5 does not have (``docs``, ``cleanup``), and since 1.1 commands that 1.0 does not have (``hydrology``), so plugin and program are released together.
MINIMUM_VERSION = (1, 2)


def _require_minimum(version: str) -> None:
    parts = []
    for piece in version.split(".")[:2]:
        digits = "".join(c for c in piece if c.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    if len(parts) < 2:
        # An unparseable version (a git describe string, a local build) is accepted:
        # refusing to run something merely because its version is unusual would be worse
        # than the problem this check exists for.
        return
    if tuple(parts) < MINIMUM_VERSION:
        raise RunnerError(
            f"this plugin needs axqua {MINIMUM_VERSION[0]}.{MINIMUM_VERSION[1]} or "
            f"newer, and this one is {version}",
            remedy="Upgrade it with 'pip install --upgrade axqua' in its Python environment.")


def qgis_root() -> Path | None:
    """The folder QGIS for Windows is installed in (``C:\\OSGeo4W``, ``C:\\Program Files\\QGIS 3.44.5``), or ``None``."""
    if os.environ.get("OSGEO4W_ROOT"):
        return Path(os.environ["OSGEO4W_ROOT"])
    try:
        from qgis.core import QgsApplication
        prefix = Path(QgsApplication.prefixPath())
    except Exception:  # noqa: BLE001 - outside QGIS there is no QGIS folder
        return None
    return prefix.parents[1] if prefix.parent.name.lower() == "apps" else None


def _long(path: str) -> str:
    """*path* in its long form: QGIS for Windows often names its folder in 8.3 form (``C:\\PROGRA~1\\QGIS34~1.5``) while ``PATH`` has the long names, or the other way round."""
    absolute = os.path.abspath(path)
    if os.name != "nt":
        return absolute
    try:   # pragma: no cover - Windows only
        import ctypes
        buffer = ctypes.create_unicode_buffer(32768)
        if ctypes.windll.kernel32.GetLongPathNameW(absolute, buffer, len(buffer)):
            return buffer.value
    except (AttributeError, OSError, ValueError):
        pass
    return absolute


def _inside(path: str, folder: Path | None) -> bool:
    if folder is None or not path:
        return False
    try:
        return os.path.normcase(_long(path)).startswith(os.path.normcase(_long(str(folder))) + os.sep)
    except (OSError, ValueError):
        return False


def backend_env(base: dict | None = None, *, root: Path | None = None) -> dict:
    """The environment axqua, ParaView and VisIt are started with: QGIS's, without what belongs to QGIS's Python.

    On Windows the folders of QGIS also leave ``PATH``, so the DLLs of QGIS's GDAL are not found before those of aXqua's. The backend runs in Python's UTF-8 mode, so what it writes and reads is UTF-8 on every computer.
    """
    env = {key: value for key, value in (os.environ if base is None else base).items()
           if key.upper() not in QGIS_VARIABLES}
    if os.name == "nt":
        root = root if root is not None else qgis_root()
        for key in [k for k in env if k.upper() == "PATH"]:
            env[key] = os.pathsep.join(entry for entry in env[key].split(os.pathsep)
                                       if entry and not _inside(entry, root))
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def in_qgis_python(path: str) -> bool:
    """Whether *path* is an axqua installed into the Python of QGIS itself.

    It passes ``--version`` there and fails at the first mesh (no gmsh, no rasterio), and ``pip install axqua`` into QGIS's Python can break QGIS's own numpy, PROJ and GDAL.
    """
    return os.name == "nt" and (_inside(path, qgis_root()) or _inside(path, Path(sys.prefix)))


#: Said about an axqua inside QGIS's Python.
QGIS_PYTHON_WARNING = (
    "This axqua is installed in the Python of QGIS. It lacks the programs aXqua needs for "
    "meshes and rasters, and installing them there can break QGIS. Install axqua in an "
    "environment of its own (Miniforge or Anaconda: conda create -n axqua-env python=3.12, "
    "then pip install axqua) and enter that axqua.exe here.")


def _text() -> dict:
    """How the output of axqua is read: UTF-8, and a byte that is not UTF-8 is replaced, not an error."""
    return {"encoding": "utf-8", "errors": "replace"}


def _no_window() -> dict:
    """Stop a console window flashing up on Windows for every call."""
    if os.name != "nt":
        return {}
    startupinfo = subprocess.STARTUPINFO()          # type: ignore[attr-defined]
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW   # type: ignore[attr-defined]
    return {"startupinfo": startupinfo,
            "creationflags": subprocess.CREATE_NO_WINDOW}    # type: ignore[attr-defined]


class RunnerClient:
    """A thin, synchronous wrapper around the axqua CLI.

    Synchronous on purpose: every call is short. Callers that must not block the GUI
    wrap *this* in a ``QgsTask`` (see :mod:`axqua_plugin.core.tasks`), which is the
    right place for the threading - a client that started threads itself could not be
    used from a Processing algorithm or a test.
    """

    def __init__(self, executable: str | None = None, *,
                 timeout: float = DEFAULT_TIMEOUT) -> None:
        self._configured = executable
        self.timeout = timeout
        self._info: RunnerInfo | None = None

    # -- discovery ----------------------------------------------------------------
    @property
    def info(self) -> RunnerInfo:
        if self._info is None:
            self._info = find_executable(self._configured)
        return self._info

    @property
    def executable(self) -> str:
        return self.info.path

    def validate(self) -> RunnerInfo:
        """Re-probe, forgetting any cached answer. What the settings dialog calls."""
        self._info = None
        return self.info

    # -- the call -----------------------------------------------------------------
    def call(self, args: Sequence[str], *, timeout: float | None = None,
             expect_json: bool = True, input_text: str | None = None) -> Result:
        """Run one axqua command. *input_text* is what the command reads on stdin.

        The argument list is passed as a **list**, never joined into a shell string, so
        a path with a space or a quote in it cannot become two arguments or a second
        command (plan §7).
        """
        argv = [self.executable, *[str(a) for a in args]]
        if expect_json and "--json" not in argv:
            argv.append("--json")
        try:
            # argv[0] has already been validated by _probe (an existing, executable
            # file); the rest are this module's own flags plus paths the user chose in
            # a file dialog. Passed as a list with no shell, so a path containing a
            # space, a quote or a semicolon stays one argument and cannot start a
            # second command.
            proc = subprocess.run(  # nosec B603
                argv, capture_output=True, **_text(), input=input_text,
                timeout=timeout or self.timeout, env=backend_env(), **_no_window())
        except subprocess.TimeoutExpired as exc:
            raise RunnerError(
                f"axqua did not answer within {timeout or self.timeout:.0f}s",
                remedy="The job root may be on a slow or unreachable filesystem.",
            ) from exc
        except (OSError, subprocess.SubprocessError) as exc:
            raise RunnerError("could not run axqua", stderr=str(exc)) from exc

        if not expect_json:
            return Result(ok=proc.returncode == 0, command=" ".join(args),
                          data=proc.stdout, returncode=proc.returncode,
                          stdout=proc.stdout, stderr=proc.stderr)

        payload = _parse(proc.stdout)
        if payload is None:
            raise RunnerError(
                "axqua returned something that is not JSON",
                remedy="Run the same command in a terminal to see what it printed.",
                returncode=proc.returncode,
                stderr=(proc.stderr or proc.stdout)[-2000:],
            )
        result = Result(ok=bool(payload.get("ok")), command=str(payload.get("command", "")),
                        data=payload.get("data"), error=payload.get("error") or {},
                        returncode=proc.returncode, stdout=proc.stdout,
                        stderr=proc.stderr)
        if not result.ok:
            error = result.error
            raise RunnerError(str(error.get("message") or "axqua reported a failure"),
                              code=str(error.get("code") or ""),
                              remedy=str(error.get("remedy") or ""),
                              subject=str(error.get("subject") or ""),
                              returncode=proc.returncode, stderr=proc.stderr)
        return result

    # -- the verbs the plugin uses ------------------------------------------------
    def case_status(self, config: str | os.PathLike, *, check_env: bool = False) -> dict:
        """The capability matrix. **This is what generates the tabs** (plan §17)."""
        args = ["case-status", str(config), "--no-write"]
        if check_env:
            args.append("--check-env")
        return self.call(args).data

    def list_jobs(self, *, job_root: str | None = None, state: str | None = None,
                  case: str | None = None, rebuild: bool = False) -> list[dict]:
        args = ["list"]
        if job_root:
            args += ["--job-root", str(job_root)]
        if state:
            args += ["--state", state]
        if case:
            args += ["--case", case]
        if rebuild:
            args.append("--rebuild")
        return list(self.call(args).data or [])

    def job_status(self, job_id: str, *, job_root: str | None = None) -> dict:
        args = ["status", job_id]
        if job_root:
            args += ["--job-root", str(job_root)]
        return self.call(args).data

    def submit(self, config: str | os.PathLike, kind: str, *,
               profile: str | None = None, job_root: str | None = None,
               processes: int | None = None, options: dict | None = None,
               launcher: str | None = None, dry_run: bool = False) -> dict:
        args = ["submit", str(config), "--kind", kind]
        if profile:
            args += ["--profile", profile]
        if job_root:
            args += ["--job-root", str(job_root)]
        if processes:
            args += ["--np", str(int(processes))]
        if launcher and launcher != "auto":
            args += ["--launcher", launcher]
        for key, value in (options or {}).items():
            args += ["--option", f"{key}={json.dumps(value)}"]
        if dry_run:
            args.append("--dry-run")
        return self.call(args, timeout=180.0).data

    def cancel(self, job_id: str, *, job_root: str | None = None,
               timeout: float = 20.0) -> dict:
        args = ["cancel", job_id, "--timeout", str(timeout)]
        if job_root:
            args += ["--job-root", str(job_root)]
        # The call must outlast the grace period it is asking for.
        return self.call(args, timeout=timeout + 30.0).data

    def log_path(self, job_id: str, *, solver: bool = False,
                 job_root: str | None = None) -> str | None:
        args = ["logs", job_id, "--path"]
        if solver:
            args.append("--solver")
        if job_root:
            args += ["--job-root", str(job_root)]
        try:
            return (self.call(args).data or {}).get("path")
        except RunnerError:
            # No log yet is a normal state early in a job, not something to raise about.
            return None

    def profiles(self) -> dict:
        return self.call(["profiles", "list"]).data or {}

    # -- a case file --------------------------------------------------------------
    def schema(self) -> dict:
        """``{sections: [...]}``: every setting of a case file, for the editor."""
        return self.call(["schema"], timeout=60).data or {}

    def case_read(self, case: str | os.PathLike) -> dict:
        """``{path, folder, data}``: the case file as it is written."""
        return self.call(["case", "read", str(case)]).data or {}

    def case_write(self, case: str | os.PathLike, data: dict) -> dict:
        """Write the case and check it. Returns ``{path, backup, findings}``."""
        return self.call(["case", "write", str(case)], timeout=120,
                         input_text=json.dumps({"data": data})).data or {}

    def case_import(self, case: str | os.PathLike, steering: str | os.PathLike, *,
                    name: str = "", crs: int = 25832) -> dict:
        """Write the case file *case* for the TELEMAC steering file *steering*, for
        post-processing (``axqua case import``). Returns ``{case, steering, solver,
        geometry, results: [{name, path, exists}], missing}``."""
        args = ["case", "import", str(case), "--steering", str(steering),
                "--crs", str(int(crs))]
        if name:
            args += ["--name", str(name)]
        return self._newer_call(args, 120, "Importing a TELEMAC case", FEATURES_SINCE)

    def case_new(self, case: str | os.PathLike, name: str = "") -> dict:
        """Create a case file with the entries every case has."""
        args = ["case", "new", str(case)] + (["--name", name] if name else [])
        return self.call(args, timeout=60).data or {}

    # -- the documentation and the clean-up ----------------------------------------
    def docs(self) -> dict:
        """``{published, local, languages, readable, reason}``: where Help finds the docs."""
        return self.call(["docs"], timeout=20).data or {}

    def cleanup_list(self, case: str | os.PathLike) -> dict:
        """``{case, folders, categories: [{key, title, explanation, default, bytes, items}], bytes, blocked}``: what of a case can go."""
        return self.call(["cleanup", str(case)], timeout=600).data or {}

    def cleanup_apply(self, case: str | os.PathLike, ids: Sequence[str], *,
                      keep: str = "last") -> dict:
        """Remove the items *ids* of :meth:`cleanup_list`; ``{removed, failed, freed_bytes}``."""
        args = ["cleanup", str(case), "--keep", keep, "--remove", *[str(i) for i in ids]]
        return self.call(args, timeout=7200).data or {}

    # -- the example cases --------------------------------------------------------
    def example_list(self) -> dict:
        """``{source, examples: [{name, title, summary, megabytes, files}]}``."""
        return self.call(["example", "list"], timeout=120).data or {}

    def example_get(self, name: str, folder: str | os.PathLike) -> dict:
        """Put the example *name* into ``<folder>/<name>``. Returns ``{folder, case,
        guide, files, megabytes, source}``. An example is a few megabytes."""
        return self.call(["example", "get", str(name), "--folder", str(folder)],
                         timeout=900).data or {}

    def case_check(self, case: str | os.PathLike) -> dict:
        """``{path, findings}``: everything that is wrong with the case."""
        return self.call(["check", str(case)], timeout=120).data or {}

    # -- the profile of this computer ---------------------------------------------
    def profile_path(self) -> dict:
        """``{path, exists}`` of the active profile."""
        return self.call(["profile", "path"]).data or {}

    def profile_show(self) -> dict:
        """The active profile. Raises :class:`RunnerError` where there is none."""
        return self.call(["profile", "show"]).data or {}

    def profile_detect(self) -> dict:
        """What aXqua finds on this computer, as a profile that is not saved yet."""
        return self.call(["profile", "detect"], timeout=60).data or {}

    def profile_check(self, *, probe: bool = True) -> dict:
        """``{path, findings}``. With *probe*, the simulation programs are started
        once, which is what tells a working installation from a path that exists."""
        args = ["profile", "check"] + ([] if probe else ["--no-probe"])
        return self.call(args, timeout=180).data or {}

    def profile_write(self, profile: dict) -> dict:
        """Save *profile* as the active profile. Returns ``{path, backup, findings}``;
        *backup* is where a file that could not be read was kept."""
        return self.call(["profile", "write"], input_text=json.dumps(profile),
                         timeout=60).data or {}

    def profile_locate(self, program: str, folder: str | os.PathLike) -> dict:
        """``{program, folder, script, candidates}``: the environment script or the
        launcher of *program* in the folder it is installed in. *script* is empty
        where the folder holds none, or several."""
        return self.call(["profile", "locate", str(program), str(folder)],
                         timeout=60).data or {}

    def profile_inspect(self, solver: str, script: str | os.PathLike) -> dict:
        """What the installation that *script* sets up can do: ``{valid, verdict,
        modules, findings, folder, ...}``. Writes nothing."""
        return self.call(["profile", "inspect", str(solver), str(script)],
                         timeout=180).data or {}

    def profile_use(self, solver: str, script: str | os.PathLike) -> dict:
        """``profile_inspect``, and the script entered in the profile unless the
        installation is unusable (``entered``)."""
        return self.call(["profile", "use", str(solver), str(script)],
                         timeout=240).data or {}

    # -- calibration --------------------------------------------------------------
    def calibration_info(self, case: str | os.PathLike) -> dict:
        """``{zones, parameters, calibrated_zones, excluded_zones, capped_zones,
        warnings, points, needs_confirmation, ...}``: which roughness zones a
        calibration of the case would vary (``axqua calibration``). Writes nothing."""
        return self.call(["calibration", str(case)], timeout=600).data or {}

    def calibration_parameters(self, case: str | os.PathLike, *,
                               slope: Sequence[float] | None = None,
                               offset: Sequence[float] | None = None) -> dict:
        """``{zones, roughness_table, outflow, further, discharges, preview}``: what the
        case can calibrate besides its roughness zones, and with *slope* or *offset*
        (``(min, max)``) the outflow level that range sets at each calibration discharge
        (``axqua calibration --parameters``). Writes nothing."""
        args = ["calibration", str(case), "--parameters"]
        for flag, given in (("--slope", slope), ("--offset", offset)):
            if given is not None:
                args += [flag, *(repr(float(value)) for value in given)]
        return self._newer_call(args, 300, "The calibration parameters window",
                                FEATURES_SINCE)

    # -- validation ---------------------------------------------------------------
    def validation_info(self, case: str | os.PathLike) -> dict:
        """``{situations, boundaries, outflow_condition, calibrated, reports}``: what
        the validation form of a case shows."""
        return self.call(["validation", str(case)], timeout=120).data or {}

    # -- the hydrology mode ---------------------------------------------------------
    def hydrology_storm(self, case: str | os.PathLike, name: str) -> dict:
        """``{case, values, to_enter, settings}``: writes the case of another storm with the
        calibrated soil and roughness of *case*."""
        return self.call(["hydrology", "storm", str(case), "--name", name], timeout=120).data or {}

    def hydrology_info(self, case: str | os.PathLike) -> dict:
        """``{latitude, longitude, area_m2, countries, files, ...}`` of a case."""
        return self.call(["hydrology", "info", str(case)], timeout=120).data or {}

    def hydrology_check(self, case: str | os.PathLike, *, terrain: bool = True) -> dict:
        """``{enabled, findings}``: the hydrology checkup of a case."""
        args = ["hydrology", "check", str(case)] + ([] if terrain else ["--no-terrain"])
        return self.call(args, timeout=600).data or {}

    def hydrology_portals(self, case: str | os.PathLike | None = None,
                          countries: Sequence[str] = ()) -> dict:
        """``{advice, countries, national, global}``: where the data come from."""
        args = ["hydrology", "portals"] + ([str(case)] if case else [])
        for code in countries:
            args += ["--country", code]
        return self.call(args, timeout=120).data or {}

    def hydrology_textures(self) -> dict:
        """The Green-Ampt parameters of the texture classes (Rawls et al., 1983)."""
        return self.call(["hydrology", "textures"], timeout=60).data or {}

    def hydrology_rainfall(self, case: str | os.PathLike, file: str | os.PathLike, *,
                           units: str = "mm/h", stamp: str = "end",
                           start: str = "") -> dict:
        """Turn a rain record into the series of the case; ``{settings, ...}``."""
        args = ["hydrology", "rainfall", str(case), "--file", str(file),
                "--units", units, "--stamp", stamp] + (["--start", start] if start else [])
        return self.call(args, timeout=120).data or {}

    def hydrology_design(self, case: str | os.PathLike, *, pairs: str = "",
                         file: str | os.PathLike | None = None, duration: float = 60.0,
                         step: float = 5.0, distribution: str = "euler2") -> dict:
        """A design storm from a depth-duration table; ``{settings, blocks, ...}``."""
        args = ["hydrology", "design", str(case), "--duration", f"{duration:g}",
                "--step", f"{step:g}", "--distribution", distribution]
        args += ["--file", str(file)] if file else ["--pairs", pairs]
        return self.call(args, timeout=120).data or {}

    def hydrology_lines(self, case: str | os.PathLike,
                        changes: list | None = None) -> dict:
        """``{lines, outlet_condition, outlets}``: the liquid-boundary lines of a case.
        With *changes* (``[{row, kind, discharge, outlet}]``), a copy of the layer with
        them is written, and ``settings`` points the case at it."""
        args = ["hydrology", "lines", str(case)]
        if changes is not None:
            args += ["--set", json.dumps(changes)]
        return self.call(args, timeout=120).data or {}

    def hydrology_landcover(self, case: str | os.PathLike | None = None, *,
                            file: str | os.PathLike | None = None,
                            changes: dict | None = None, cover: str = "") -> dict:
        """``{covers, classes, rows}``: the covers with their Manning n and the land cover table of the case, or the table *file* the case does not name yet. With *changes* (``{class: {cover, n, infiltration, calibration}}``) the table is changed and ``settings`` points at the surfaces without infiltration; with *cover*, ``settings`` give the whole case that one roughness."""
        args = ["hydrology", "landcover"] + ([str(case)] if case else [])
        if file:
            args += ["--file", str(file)]
        if changes is not None:
            args += ["--set", json.dumps(changes)]
        if cover:
            args += ["--cover", cover]
        return self.call(args, timeout=120).data or {}

    def hydrology_sediment(self, case: str | os.PathLike, *, soil: str = "texture",
                           texture: str = "", shares: Sequence[float] = (),
                           d50_mm: float | None = None,
                           thickness: float | None = None,
                           slope: float | None = None) -> dict:
        """``{model, title, settings, reasons, warnings, slope}``: the GAIA setup the
        library recommends for the soil and the slope of the case."""
        args = ["hydrology", "sediment", str(case), "--soil", soil]
        if texture:
            args += ["--texture", texture]
        if soil == "shares":
            for name, value in zip(("sand", "silt", "clay"), shares):
                args += [f"--{name}", f"{float(value):g}"]
        if d50_mm is not None:
            args += ["--d50", f"{float(d50_mm):g}"]
        if thickness is not None:
            args += ["--thickness", f"{float(thickness):g}"]
        if slope is not None:                     # known: the terrain is not read again
            args += ["--slope", f"{float(slope):.6g}"]
        return self.call(args, timeout=300).data or {}

    def hydrology_fetch(self, case: str | os.PathLike, what: str, **options) -> dict:
        """Download ``event``, ``moisture``, ``soil``, ``sealed`` or ``landcover`` for the case."""
        args = ["hydrology", "fetch", str(case), what]
        for name in ("start", "end", "at"):
            if options.get(name):
                args += [f"--{name}", str(options[name])]
        return self.call(args, timeout=900).data or {}

    # -- the survey planner ---------------------------------------------------------
    def survey_info(self, case: str | os.PathLike) -> dict:
        """``{settings, parameters, kinds, rules, roles, folder, gpkg, access, layers, crs_epsg, result, result_exists, last_plan, ...}``: what the Survey planner shows before anything is planned."""
        return self._survey_call(["survey", "info", str(case)], 300)

    def survey_init(self, case: str | os.PathLike) -> dict:
        """Create ``survey-plan.gpkg`` with the layer of the access points; ``{gpkg, layer, created, roles, crs_epsg, access}``."""
        return self._survey_call(["survey", "init", str(case)], 300)

    def survey_conditions(self, case: str | os.PathLike, settings: dict | None = None, *, offline: bool = False) -> dict:
        """``{days, timezone, suggestion, coverage, notes, sources}``: daylight, weather and network coverage at the reach."""
        return self._survey("conditions", case, settings, offline, 600)

    def survey_plan(self, case: str | os.PathLike, settings: dict | None = None, *, offline: bool = False) -> dict:
        """Plan the survey; ``{folder, gpkg, layers, plans, skipped, files, notes, ...}``. A reach of some kilometers takes minutes."""
        return self._survey("plan", case, settings, offline, 7200)

    def survey_surface(self, case: str | os.PathLike, field: str, verticals: list[str] = (), points: int = 40) -> dict:
        """Convert the surface velocities in *field* into points at 0.6 of the water depth; ``{files: {points, figure, report}, lines, warnings, summary, ...}``. *verticals* are files with velocities measured in the water, in addition to those of the case."""
        args = ["survey", "surface", str(case), "--field", str(field), "--points", str(points)]
        for path in verticals:
            args += ["--verticals", str(path)]
        return self._newer_call(args, 900, "The window Surface velocity", WORKFLOW_SINCE)

    def _survey(self, action: str, case, settings: dict | None, offline: bool, timeout: float) -> dict:
        """The settings travel as a JSON file: they are a document, not a handful of options."""
        args = ["survey", action, str(case)] + (["--offline"] if offline else [])
        if settings is None:
            return self._survey_call(args, timeout)
        handle, name = tempfile.mkstemp(prefix="axqua-survey-", suffix=".json")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(settings, stream)
            return self._survey_call(args + ["--settings", name], timeout)
        finally:
            try:
                os.unlink(name)
            except OSError:
                pass

    # -- the guided workflows ---------------------------------------------------------
    def workflow_status(self, case: str | os.PathLike) -> dict:
        """``{workflow, choices, phases, next, done, total}``: the steps of the workflow of a case and their states."""
        return self._workflow_call(["workflow", "status", str(case)])

    def workflow_start(self, case: str | os.PathLike, key: str) -> dict:
        """Choose the workflow *key* for a case; a case that follows it already keeps its choices."""
        return self._workflow_call(["workflow", "start", str(case), "--workflow", key])

    def workflow_set(self, case: str | os.PathLike, *, data_at_hand: bool | None = None, no_data: bool | None = None, goals=None, done=(), undone=(), skip=(), unskip=()) -> dict:
        """Change the choices of a case. ``goals`` are all goals, not the added ones."""
        args = ["workflow", "set", str(case)]
        if data_at_hand is not None:
            args += ["--data-at-hand", "yes" if data_at_hand else "no"]
        if no_data is not None:
            args += ["--no-data", "yes" if no_data else "no"]
        if goals is not None:
            args += ["--goals", ",".join(goals)]
        for flag, keys in (("--done", done), ("--undone", undone), ("--skip", skip), ("--unskip", unskip)):
            if keys:
                args += [flag, ",".join(keys)]
        return self._workflow_call(args)

    def roughness(self, case: str | os.PathLike, options: dict, *, apply: bool = False) -> dict:
        """``{ks, ks_min, ks_max, steps, notes, applied}``: the bed roughness from a grain size. *options* are the options of ``axqua roughness`` without the dashes; empty ones are left out. With *apply*, the value is entered in the case."""
        args = ["roughness", str(case)]
        for name, value in options.items():
            if value not in (None, ""):
                args += [f"--{name}", str(value)]
        return self._newer_call(args + (["--apply"] if apply else []), 120, "The window Bed roughness", WORKFLOW_SINCE)

    def eco(self, action: str, case: str | os.PathLike, options: dict | None = None) -> dict:
        """The answer of ``axqua eco <action>``: ``info`` (life stages, fish, simulated discharges), the evaluations ``habitat``, ``stranding``, ``passage`` and ``compare`` (``lines``, ``notes``, ``files``), and ``event``, ``layer`` and ``variant``, which write a file. *options* are its options without the dashes; empty ones are left out."""
        args = ["eco", action, str(case)]
        for name, value in (options or {}).items():
            if value not in (None, ""):
                args += [f"--{name}", str(value)]
        return self._newer_call(args, 1800, "The window Ecohydraulics", ECO_SINCE)

    def structure_layers(self, case: str | os.PathLike, out: str = "") -> dict:
        """``{path, created, layers, type_field, types}``: the GeoPackage of the structures with its two layers, created as far as they are missing."""
        return self._newer_call(["structures", str(case)] + (["--out", out] if out else []), 120,
                                "The button Draw of the setting Structures", WORKFLOW_SINCE)

    def openfoam_part(self, case: str | os.PathLike, out: str = "") -> dict:
        """``{path, area, upstream, downstream, cells, crossings, eddy}``: an outline around the structures for the OpenFOAM model, written as a GeoPackage, and where the water of the 2D result crosses it. The case file is not changed."""
        return self._newer_call(["part", str(case)] + (["--out", out] if out else []), 300,
                                "The button Around structures", WORKFLOW_SINCE)

    def blender_parts(self, case: str | os.PathLike, model: str) -> dict:
        """``{parts, dx, dy, objects, notes}``: the objects of a Blender model as entries of ``surfaces.parts``, written as STL files beside the case. The case file is not changed."""
        return self._newer_call(["blender", str(case), str(model)], 1800,
                                "The button Blender of the setting Parts", WORKFLOW_SINCE)

    def _workflow_call(self, args: list[str]) -> dict:
        return self._newer_call(args, 60, "The window Workflow", WORKFLOW_SINCE)

    def _survey_call(self, args: list[str], timeout: float) -> dict:
        """One call of ``axqua survey`` (:meth:`_newer_call`)."""
        return self._newer_call(args, timeout, "the Survey planner", SURVEY_SINCE)

    def _newer_call(self, args: list[str], timeout: float, feature: str, since: str,
                    input_text: str | None = None) -> dict:
        """One call of a command or an option that *feature* needs, which aXqua has since version *since*. The plugin is updated in QGIS and the program with pip, so a new plugin can meet an older aXqua; that one answers that it could not understand the arguments, which tells a user nothing."""
        try:
            return self.call(args, timeout=timeout, input_text=input_text).data or {}
        except RunnerError as exc:
            if exc.subject != "arguments":
                raise
            try:
                version = self._version()
            except AttributeError:                                # a client that never looked for its aXqua
                version = None
            raise RunnerError(
                f"{feature} needs aXqua {since} or newer, and the aXqua this plugin runs{f' ({version})' if version else ''} does not know it",
                code=exc.code, subject=exc.subject, returncode=exc.returncode, stderr=exc.stderr,
                remedy="Upgrade it with 'pip install --upgrade axqua' in its Python environment, then restart QGIS.") from exc

    # -- results for ParaView and VisIt -------------------------------------------
    def export_list(self, case: str | os.PathLike) -> dict:
        """``{folder, results: [...]}``: the TELEMAC results of a case, and which of
        them are exported already."""
        return self.call(["export", str(case), "--list"], timeout=120).data or {}

    def export_results(self, case: str | os.PathLike, names: Sequence[str] = (), *,
                       frames: str = "all") -> dict:
        """Convert results of a case into files ParaView and VisIt open."""
        args = ["export", str(case), "--frames", str(frames)]
        for name in names:
            args += ["--result", str(name)]
        return self.call(args, timeout=3600).data or {}

    # -- installing the simulation programs ---------------------------------------
    def install_overview(self) -> dict:
        """``{host, targets: [{target, title, installed, running, last}], ...}``."""
        return self.call(["install", "overview"], timeout=60).data or {}

    def _version(self) -> str | None:
        """The version of the aXqua this client runs, or ``None`` where it is not found (the call then says why)."""
        try:
            return self.info.version
        except (RunnerError, OSError):
            return None

    def install_plan(self, target: str, options: dict | None = None) -> dict:
        """What installing *target* would do, and what is missing. Changes nothing.

        The first call downloads the installer scripts (2 MB), hence the long limit.
        """
        return self.call(["install", "plan", target, *install_flags(options, self._version())],
                         timeout=300).data or {}

    def install_packages(self, target: str, options: dict | None = None, *,
                         elevate: bool = False) -> dict:
        """The system packages *target* needs. With *elevate*, the missing ones are
        installed, and the desktop asks for the administrator password."""
        args = ["install", "packages", target, *install_flags(options, self._version())]
        return self.call(args + (["--elevate"] if elevate else []),
                         timeout=3600 if elevate else 300).data or {}

    def install_start(self, target: str, options: dict | None = None) -> dict:
        """Start the installation as a process of its own; returns its status."""
        return self.call(["install", "start", target, *install_flags(options, self._version())],
                         timeout=300).data or {}

    def install_status(self, ident: str, *, tail: int = 0) -> dict:
        """The state of one installation, with the last *tail* lines of its log."""
        args = ["install", "status", ident] + (["--tail", str(tail)] if tail else [])
        return self.call(args, timeout=60).data or {}

    def install_cancel(self, ident: str) -> dict:
        return self.call(["install", "cancel", ident], timeout=120).data or {}

    def kinds(self) -> list[dict]:
        return list(self.call(["submit", "x", "--help-kinds"]).data or [])


#: ``option -> flag`` of ``axqua install``, for the options that carry a value.
_INSTALL_VALUES = (("folder", "--folder"), ("tag", "--tag"), ("salome", "--salome"),
                   ("reuse_openfoam", "--reuse-openfoam"), ("openfoam_version", "--openfoam-version"),
                   ("jobs", "--jobs"),
                   ("installers", "--installers"), ("ref", "--ref"), ("base", "--base"),
                   ("reinstall", "--reinstall"), ("replaces", "--replaces"))


#: The values of the installation wizard's ``route`` that build TELEMAC in Windows itself: on one core, or in parallel (``--mpi``).
NATIVE_ROUTES = ("windows", "windows-mpi")

#: The first aXqua whose ``--native`` builds TELEMAC in parallel and which knows ``--one-core``; an older one builds on one core with ``--native`` alone and refuses the flag.
ONE_CORE_SINCE = (1, 3, 5)

#: The first aXqua with ``axqua survey`` (the Survey planner of the tab Calibration and validation).
SURVEY_SINCE = "1.4.0"
#: The first aXqua with ``axqua workflow`` (the menu Workflows).
WORKFLOW_SINCE = "1.9.0"
#: The first aXqua with ``axqua eco``.
ECO_SINCE = "1.10.0"
#: The first aXqua with ``axqua calibration --parameters``, ``axqua case import`` and the
#: map layers of a case's own results in ``axqua export --list``.
FEATURES_SINCE = "1.5.0"


def _version_parts(version: str | None, count: int) -> tuple[int, ...] | None:
    """The first *count* numbers of *version*, or ``None`` where it does not start with them (a git describe string, a local build)."""
    parts = []
    for piece in str(version or "").split(".")[:count]:
        digits = ""
        for char in piece:
            if not char.isdigit():
                break
            digits += char
        if not digits:
            return None
        parts.append(int(digits))
    return tuple(parts) if len(parts) == count else None


def install_flags(options: dict | None, version: str | None = None) -> list[str]:
    """The command-line form of the choices made in an installation wizard.

    An empty value sends no flag, so that aXqua applies its own default. The switches
    are sent only where they differ from the default, for the same reason, with one
    exception: the build of TELEMAC in Windows itself, whose default became the parallel
    build in aXqua 1.3.5. Both of its builds are named, ``--one-core`` only to an aXqua
    that knows it (*version*, the aXqua the plugin runs; an unknown one is taken as new).
    """
    options = options or {}
    flags: list[str] = []
    for key, flag in _INSTALL_VALUES:
        value = options.get(key)
        if value not in (None, "", 0):
            flags += [flag, str(value)]
    if options.get("scope") == "system":                        # "user" is the default
        flags.append("--for-all-users")
    if options.get("telemac_examples") in ("all", "none"):      # "inputs" is the default
        flags += ["--telemac-examples", str(options["telemac_examples"])]
    # "viewers" is the one question of the wizards: both programs, ParaView alone, or
    # none. The two switches are what a script sends.
    viewers = options.get("viewers")
    if options.get("visualization") is False or viewers == "none":
        flags.append("--no-visualization")
    elif options.get("visit") is False or viewers == "paraview":
        flags.append("--no-visit")
    if options.get("examples"):
        flags.append("--examples")
    if options.get("smoke_test") is False:
        flags.append("--no-smoke-test")
    if options.get("bind") is False:
        flags.append("--no-bind")
    # OpenFOAM for the GPU: only on a "yes". "no" and no answer send nothing, because
    # the processor cores are the default; the wizard does not start without an answer.
    if options.get("gpu") in (True, "yes"):
        flags.append("--gpu")
        if options.get("nvhpc"):
            flags += ["--nvhpc", str(options["nvhpc"])]
        if options.get("gpu_arch"):
            flags += ["--gpu-arch", str(options["gpu_arch"])]
    # TELEMAC: aXqua's changes and the build for the GPU ("auto", the default, sends
    # nothing); the folders of the compilers are sent whatever the answer, as hints
    if options.get("telemac_gpu") == "yes":
        flags.append("--gpu")
    elif options.get("telemac_gpu") == "no":
        flags.append("--no-gpu")
    if options.get("telemac_gpu") is not None:
        for key in ("nvhpc", "amdflang"):
            if options.get(key):
                flags += [f"--{key}", str(options[key])]
    if options.get("stock"):
        flags.append("--stock")
    # the wizard Compiler for the GPU: nothing is downloaded before the license is accepted
    if options.get("accept_license"):
        flags.append("--accept-license")
    # TELEMAC on Windows: built in Windows itself (on one core or in parallel), and which modules
    if options.get("route") in NATIVE_ROUTES:
        flags.append("--native")
        if options.get("route") == "windows-mpi":
            flags.append("--mpi")
        elif (_version_parts(version, 3) or ONE_CORE_SINCE) >= ONE_CORE_SINCE:
            flags.append("--one-core")              # before 1.3.5, --native alone is the one-core build
        if options.get("modules") == "all":
            flags += ["--modules", "all"]
    return flags


def _tail(text: str, lines: int = 6) -> str:
    """The last few non-empty lines of a subprocess's output.

    Bounded on both axes - the count and each line's length - because this ends up in a
    message bar, and a 2 KB traceback pasted into one would push the useful part of the
    interface off the screen.
    """
    kept = [line.rstrip()[:200] for line in (text or "").splitlines() if line.strip()]
    return "\n".join(kept[-lines:])


def _parse(text: str) -> dict | None:
    """Read the JSON document, tolerating anything printed before it.

    axqua sends narration to stderr precisely so this is unnecessary - but a stray
    warning from a library on stdout should degrade the message, not the feature.
    """
    text = (text or "").strip()
    if not text:
        return None
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        if start < 0:
            return None
        try:
            payload = json.loads(text[start:])
        except json.JSONDecodeError:
            return None
    return payload if isinstance(payload, dict) else None
