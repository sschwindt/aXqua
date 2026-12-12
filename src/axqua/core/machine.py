"""Where the solvers live on *this* machine - never in the shared repository.

A case configuration describes a **reach**: its geodata, its discharge, its
roughness, its calibration targets. Those travel. The path to a TELEMAC
``pysource.sh`` or an OpenFOAM ``etc/bashrc`` describes a **machine**, and putting
one in a tracked ``case-config.yml`` makes the case unopenable by anyone else and
turns every checkout into a merge conflict over somebody's home directory.

That is not hypothetical here: fourteen tracked case configs named one of three
different users' absolute paths, and one of them was committed pointing at a
second machine entirely.

Resolution order, first hit wins:

1. the environment - ``AXQUA_TELEMAC_PYSOURCE`` / ``AXQUA_OPENFOAM_BASHRC``. This
   is what a CI job, a container or a module-load script sets, and it beats
   everything so a batch system can override without editing a file.
2. a **case-local override** - ``solvers.local.yml`` beside the case config,
   gitignored. For a case that legitimately needs a different build from the rest
   of the machine. Ahead of the machine setting, because precedence follows
   specificity.
3. the **active profile** - the ``*.axq-profile`` of this computer
   (:mod:`axqua.core.profile`). This is what the QGIS plugin edits, and the
   documented place for these paths.
4. the **machine settings file** - ``$AXQUA_HOME/solvers.yml``, else
   ``$XDG_CONFIG_HOME/axqua/solvers.yml``, else ``~/.config/axqua/solvers.yml``.
   The mechanism that preceded the profile; still read, so an installation that
   was set up with it keeps working.
5. whatever the case config itself says - kept so every existing config keeps
   working unchanged, and because a self-contained case on a single-user machine
   is a reasonable thing to have.
6. **discovery** of the usual install layouts, so a fresh checkout on a machine
   that has the solver often needs no configuration at all.

Only step 5 is in the repository, and it is the fallback rather than the
mechanism.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("axqua")

#: Environment variable per solver key.
ENV_VARS = {
    "telemac": "AXQUA_TELEMAC_PYSOURCE",
    "openfoam": "AXQUA_OPENFOAM_BASHRC",
    # the OpenFOAM built for the GPU, a second installation beside the first
    "openfoam_gpu": "AXQUA_OPENFOAM_GPU_BASHRC",
    # the TELEMAC whose finite volumes compute on the GPU (aXqua's patched TELEMAC)
    "telemac_gpu": "AXQUA_TELEMAC_GPU_PYSOURCE",
    "visit": "AXQUA_VISIT",
    "paraview": "AXQUA_PARAVIEW",
}

#: Filename of the per-machine settings, wherever it is found.
SETTINGS_NAME = "solvers.yml"

#: Filename of the per-case override, which sits beside the case config.
LOCAL_NAME = "solvers.local.yml"

#: Glob patterns searched during discovery, in order of preference. Deliberately
#: not anyone's home directory: these are the layouts an install *creates*, under
#: roots that are conventional rather than personal.
DISCOVERY = {
    "telemac": (
        "/opt/telemac*/configs/pysource.*.sh",
        # where `axqua install telemac --for-all-users` puts it
        "/opt/telemac*/telemac-mascaret/configs/pysource.*.sh",
        "/usr/local/telemac*/configs/pysource.*.sh",
        "telemac*/configs/pysource.*.sh",
        "*/telemac-mascaret/configs/pysource.*.sh",
    ),
    "openfoam": (
        # the sediment stack of `axqua install openfoam --for-all-users`: its own
        # script, which adds the solvers to the OpenFOAM it is built on
        "/opt/openfoam-sediment*/shell-rc.sh",
        "/opt/openfoam*/etc/bashrc",
        "/usr/lib/openfoam/openfoam*/etc/bashrc",
        "OpenFOAM-*/etc/bashrc",
        "*/OpenFOAM-*/etc/bashrc",
    ),
    # the GPU stack of `install.py --gpu` of aXqua's OpenFOAM installer; never an
    # etc/bashrc of its own, so the build for the CPU is not mistaken for it
    "openfoam_gpu": (
        "/opt/openfoam-gpu*/shell-rc.sh",
        # the folder gpu of `axqua install openfoam --gpu --for-all-users`
        "/opt/openfoam-sediment*/gpu/shell-rc.sh",
        "openfoam-gpu*/shell-rc.sh",
    ),
    # aXqua's patched TELEMAC built for the GPU: a pysource of its own beside the one
    # for the processor (configs/pysource.axqua-fv-gpu.sh), never the latter
    "telemac_gpu": (
        "/opt/telemac*/configs/pysource.*gpu*.sh",
        "telemac*/configs/pysource.*gpu*.sh",
    ),
    "visit": ("/opt/visit*/bin/visit", "/opt/*/apps/visit*/bin/visit",
              "visit*/bin/visit", "*/visit*/bin/visit"),
    "paraview": ("/opt/ParaView*/bin/paraview", "ParaView*/bin/paraview",
                 "*/ParaView*/bin/paraview"),
}

#: On Windows, below the home folders of a WSL distribution: where aXqua's own installers put TELEMAC and OpenFOAM when they install for one user (``~/opt``, ``~/.local``).
WSL_HOME_DISCOVERY = {
    "telemac": ("opt/telemac-mascaret/configs/pysource.*.sh",),
    "openfoam": (".local/openfoam-sediment*/shell-rc.sh",),
    "openfoam_gpu": (".local/openfoam-gpu*/shell-rc.sh", ".local/openfoam-sediment*/gpu/shell-rc.sh"),
    "telemac_gpu": ("opt/telemac*/configs/pysource.*gpu*.sh",),
}


def belongs_elsewhere(key: str, path: Path) -> bool:
    """:func:`axqua.core.profile.belongs_elsewhere` (the GPU build's script is not TELEMAC's)."""
    from axqua.core.profile import belongs_elsewhere as rule

    return rule(key, path)


def _wsl_distros() -> list[str]:
    """The WSL 2 distributions of this user, the default first (Windows only; cached per process)."""
    global _WSL_DISTROS
    if _WSL_DISTROS is None:
        from axqua.core import wsl
        found = [d for d in wsl.distros() if d.version != 1]
        _WSL_DISTROS = [d.name for d in sorted(found, key=lambda d: not d.default)]
    return _WSL_DISTROS


_WSL_DISTROS: list[str] | None = None


def _discover_in_wsl(key: str) -> Path | None:
    """An installation inside a WSL distribution, as Windows reaches it (``\\\\wsl.localhost\\<distro>\\...``).

    TELEMAC and OpenFOAM run in WSL on Windows (the user's decision of 2026-11-06), so a Windows computer whose programs are installed has them there; looked for only where nothing else named one.
    """
    if os.name != "nt" or key not in WSL_HOME_DISCOVERY:
        return None
    if key in _WSL_FOUND:
        return _WSL_FOUND[key]
    from axqua.core import wsl
    found = None
    for distro in _wsl_distros():
        if distro.lower().startswith("docker-desktop"):
            continue                       # Docker's own, never an installation; looking would start it
        root = Path(wsl.to_unc(distro, "/"))
        try:
            homes = sorted(p for p in (root / "home").iterdir() if p.is_dir())
        except OSError:
            homes = []
        # in the order of preference, as on Linux: the first pattern with a file wins, its newest version
        groups = [[root.glob(p.lstrip("/"))] for p in DISCOVERY.get(key, ()) if p.startswith("/")]
        groups += [[home.glob(p) for home in homes] for p in WSL_HOME_DISCOVERY[key]]
        for group in groups:
            readable = sorted(m for matches in group for m in matches if m.is_file() and "template" not in m.name
                              and not belongs_elsewhere(key, m))
            if readable:
                found = readable[-1]
                break
        if found is not None:
            break
    if found is not None:
        _WSL_FOUND[key] = found     # what is not there yet may be installed while this process runs
    return found


#: What was found in WSL, per program (asked once per process: each look starts the distribution).
_WSL_FOUND: dict[str, Path | None] = {}


#: Roots the relative DISCOVERY patterns are joined to. ``AXQUA_SOLVER_ROOT``
#: lets a site add its own (e.g. a shared software folder) without that root
#: ever appearing in the repository.
def _discovery_roots() -> list[Path]:
    roots = [Path(p) for p in os.environ.get("AXQUA_SOLVER_ROOT", "").split(os.pathsep) if p]
    roots += [Path("/opt"), Path("/usr/local")]
    return roots


def settings_path() -> Path:
    """Where the per-machine settings file lives (whether or not it exists)."""
    if os.environ.get("AXQUA_HOME"):
        return Path(os.environ["AXQUA_HOME"]) / SETTINGS_NAME
    base = os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")
    unix_style = Path(base) / "axqua"
    if os.name == "nt" and os.environ.get("APPDATA"):
        # %APPDATA%\axqua, the folder of profiles.yml and the job settings too; a computer that already has its settings in ~/.config/axqua (aXqua 1.3 and older) keeps them
        appdata = Path(os.environ["APPDATA"]) / "axqua"
        legacy = any((unix_style / name).is_file() for name in (SETTINGS_NAME, "default.axq-profile"))
        return (unix_style if legacy else appdata) / SETTINGS_NAME
    return unix_style / SETTINGS_NAME


def _read_yaml(path: Path) -> dict:
    try:
        import yaml

        with open(path, "r", encoding="utf-8") as handle:
            return yaml.safe_load(handle) or {}
    except Exception as exc:  # noqa: BLE001 - a bad settings file must not kill a build
        log.warning("could not read solver settings %s (%s: %s); ignoring it",
                    path, type(exc).__name__, exc)
        return {}


def _discover(key: str) -> Path | None:
    """Find an install by convention. A SITE root outranks a system one.

    ``AXQUA_SOLVER_ROOT`` exists so a site can point at its own builds, and the
    absolute patterns below are ordered before the relative ones. Searching them in
    written order therefore let any system install silently outrank the variable - on
    a machine carrying /usr/lib/openfoam/openfoam2406 the variable did nothing at all,
    which is precisely the machine someone sets it on. The relative patterns are tried
    against the explicitly named roots first; everything after that is unchanged.
    """
    patterns = DISCOVERY.get(key, ())
    named = [Path(p) for p in
             os.environ.get("AXQUA_SOLVER_ROOT", "").split(os.pathsep) if p]
    passes: list[tuple[list[Path], tuple[str, ...]]] = []
    if named:
        passes.append((named, tuple(p for p in patterns if not p.startswith("/"))))
    passes.append((_discovery_roots(), patterns))

    for roots, group in passes:
        for pattern in group:
            if pattern.startswith("/"):
                matches = sorted(Path("/").glob(pattern.lstrip("/")))
            else:
                matches = []
                for root in roots:
                    if root.is_dir():
                        matches += sorted(root.glob(pattern))
            readable = [m for m in matches if m.is_file() and not belongs_elsewhere(key, m)]
            if readable:
                return readable[-1]     # the highest-sorting, i.e. newest version
    return _discover_in_wsl(key)



@dataclass(frozen=True)
class Resolved:
    """Where a solver was found, and which rule found it."""

    path: Path | None
    source: str

    def __bool__(self) -> bool:
        return self.path is not None

    def line(self, key: str) -> str:
        if self.path is None:
            return (f"{key}: not configured. Set {ENV_VARS.get(key, '')}, or add it "
                    f"to {settings_path()}, or name it in the case config.")
        return f"{key}: {self.path}  (from {self.source})"


def resolve(key: str, *, configured=None, case_dir=None,
            use_profile: bool = True) -> Resolved:
    """Find *key*'s setup script for this machine. See the module docstring.

    *use_profile* False skips the active profile. That is how a profile is first
    *written* from what a computer already has: detection must see the settings the
    profile is about to replace, not the profile.
    """
    env = os.environ.get(ENV_VARS.get(key, ""))
    if env:
        return Resolved(Path(env).expanduser(), f"${ENV_VARS[key]}")

    # Case-local BEFORE machine-wide: precedence follows specificity, or an
    # override that exists to give one case a different build from the rest of
    # the machine would be silently outranked by the machine setting it is there
    # to override.
    if case_dir is not None:
        local = Path(case_dir) / LOCAL_NAME
        if local.is_file():
            value = _read_yaml(local).get(key)
            if value:
                path = Path(str(value)).expanduser()
                if not path.is_absolute():
                    path = (Path(case_dir) / path).resolve()
                return Resolved(path, str(local))

    if use_profile:
        # Imported here: the profile module locates its default file through this one.
        from axqua.core import profile as _profile

        active = _profile.load_active()
        script = active.script(key) if active is not None else None
        if script is not None:
            return Resolved(Path(script), str(active.path))

    machine = settings_path()
    if machine.is_file():
        value = _read_yaml(machine).get(key)
        if value:
            return Resolved(Path(str(value)).expanduser(), str(machine))

    if configured:
        # Relative to the CASE, exactly as the case-local override above is. A config
        # has always been allowed to say `pysource: pysource.sh` and mean the one
        # beside it, and `load_config` used to resolve that against the config's own
        # directory before handing it over. Returning it unresolved here made the
        # meaning depend on the working directory instead, so a case that had always
        # loaded stopped validating - and only on a machine with no settings file,
        # because one of those outranks the config and hid it.
        path = Path(str(configured)).expanduser()
        if not path.is_absolute() and case_dir is not None:
            path = (Path(case_dir) / path).resolve()
        return Resolved(path, "case config")

    found = _discover(key)
    if found:
        log.info("discovered %s at %s; record it in %s to pin it",
                 key, found, settings_path())
        return Resolved(found, "discovered")
    return Resolved(None, "not found")


def write_settings(values: dict, path: Path | None = None) -> Path:
    """Write the per-machine settings file. The QGIS plugin's entry point.

    Merges into whatever is already there rather than replacing it, so setting
    OpenFOAM does not silently drop a working TELEMAC entry.
    """
    import yaml

    target = Path(path) if path is not None else settings_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    current = _read_yaml(target) if target.is_file() else {}
    current.update({k: str(v) for k, v in values.items() if v is not None})
    with open(target, "w", encoding="utf-8") as handle:
        yaml.safe_dump(current, handle, sort_keys=True)
    log.info("wrote solver settings to %s", target)
    return target


def report(case_dir=None) -> list[str]:
    """One line per solver: where it resolves and which rule won."""
    return [resolve(key, case_dir=case_dir).line(key) for key in sorted(ENV_VARS)]
