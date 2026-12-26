"""User configuration framework for the TELEMAC setup pipeline.

A single YAML file (see ``cases/example-Inn/case-config.yml``) describes the whole case: where the
TELEMAC environment lives, the coordinate system, the input geodata/hydraulics,
the meshing and friction strategy, and the calibration parameters handed to
HydroBayesCal. This module loads that YAML into validated dataclasses.

Design goals:
* one source of truth for paths so every stage agrees on file locations;
* sane defaults so a minimal YAML works, but every knob is overridable;
* fail loudly and early (missing inputs, inconsistent CRS) before TELEMAC runs.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import MISSING, dataclass, field, fields
from pathlib import Path
from typing import Any

import yaml

from axqua.core import schema
from axqua.core.boundaries import (  # noqa: F401  (part of this module's surface)
    HYDROLOGY_OUTLETS, OUTLET_LEVELS, RIVER_OUTLETS, outlet_level, takes_discharge)
from axqua.core.capabilities import (  # noqa: F401  (part of this module's surface)
    HYDROLOGY_WET_DEPTH, RIVER_WET_DEPTH, default_wet_depth)

log = logging.getLogger("axqua")

# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #


#: What the artifact folder was called before the project was renamed to aXqua.
LEGACY_SIM_DIR = "hydromate-case"
DEFAULT_SIM_DIR = "axqua-case"


def _resolve_sim_dir(cfg_dir: Path, configured: str | None) -> str:
    """The artifact folder, honoring one that predates the rename.

    New cases get ``axqua-case/``. But a case built before the rename has its results in
    ``hydromate-case/`` - possibly tens of gigabytes of them - and silently pointing at a
    fresh empty folder would present as a case that had never been built. So when the
    configured (or default) folder is **absent** and the old one is **present**, the old
    one wins, and says so.

    Deliberately narrow: it fires only when the new folder does not exist, so it can never
    override a case that has genuinely been migrated, and it never creates anything.
    """
    name = str(configured or DEFAULT_SIM_DIR)
    if name == LEGACY_SIM_DIR:
        return name
    target = _resolve(cfg_dir, name)
    legacy = _resolve(cfg_dir, LEGACY_SIM_DIR)
    if target is not None and not target.exists() and legacy is not None and legacy.is_dir():
        log.warning(
            "using the pre-rename artifact folder %s/ (there is no %s/ yet). Rename it "
            "when convenient - it is a plain move on the same filesystem - or set "
            "project.sim_dir explicitly.", legacy.name, target.name)
        return LEGACY_SIM_DIR
    return name


def _resolve(base: Path, value: str | os.PathLike | None) -> Path | None:
    """Resolve *value* relative to *base* unless it is already absolute."""
    if value is None:
        return None
    p = Path(value)
    return p if p.is_absolute() else (base / p)


def _only_known(cls, data: dict[str, Any]) -> dict[str, Any]:
    """Drop keys that are not dataclass fields of *cls* (forward-compatible)."""
    known = {f.name for f in fields(cls)}
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"{cls.__name__}: unknown config keys {sorted(unknown)}")
    return {k: v for k, v in data.items() if k in known}


# --------------------------------------------------------------------------- #
# sections
# --------------------------------------------------------------------------- #


@dataclass
class Environment:
    """How to enter a solver's installation on *this* machine.

    Optional everywhere: a config that only has ``telemac.pysource`` (every case
    written before this existed) resolves to a POSIX environment against that script,
    so nothing has to be migrated. See :mod:`axqua.core.environment`.

    ``kind`` is what makes Windows work. TELEMAC has native Windows builds configured
    through a ``.bat`` (``windows``); the Foundation OpenFOAM axqua targets has no
    native Windows build, so on Windows it is reached through ``wsl``.
    """

    kind: str | None = None            # posix | windows | wsl (default: match the host)
    setup_script: Path | None = None   # overrides telemac.pysource / openfoam.bashrc
    shell: str | None = None           # a bundled bash (blueCFD / ESI / TELEMAC-Windows)
    distro: str | None = None          # WSL only
    mpi_launcher: str | None = None    # mpirun (default) | mpiexec (MS-MPI) | srun
    overrides: dict[str, str] = field(default_factory=dict)

    def validate(self) -> None:
        if self.kind is not None and self.kind not in ("posix", "windows", "wsl"):
            raise ValueError(
                f"environment.kind must be 'posix', 'windows' or 'wsl', "
                f"got {self.kind!r}")
        if self.distro and self.kind != "wsl":
            raise ValueError("environment.distro only applies to kind: wsl")


#: Where a run computes (``telemac.device``, ``openfoam.device``).
DEVICES = ("cpu", "gpu")

#: ``EQUATIONS : 'SAINT-VENANT FV'`` in a TELEMAC-2D steering file (any spacing, ``=`` or
#: ``:``, quotes or none, and the French name ``EQUATIONS : 'SAINT-VENANT VF'``).
_FV_EQUATIONS = re.compile(
    r"^\s*EQUATIONS\s*[:=]\s*['\"]?\s*SAINT-VENANT\s+(FV|VF)\b",
    re.IGNORECASE | re.MULTILINE)


def _steering_text(cas_text: str) -> str:
    """*cas_text* without its comments (``/`` starts one)."""
    return "\n".join(line.split("/", 1)[0] for line in cas_text.splitlines())


def _steering_integer(text: str, keyword: str) -> int | None:
    found = re.search(rf"^\s*{re.escape(keyword)}\s*[:=]\s*(-?\d+)\b", text,
                      re.IGNORECASE | re.MULTILINE)
    return int(found.group(1)) if found else None


def finite_volume_steering(cas_text: str) -> bool:
    """Whether the steering file *cas_text* runs TELEMAC-2D in finite volumes."""
    return bool(_FV_EQUATIONS.search(_steering_text(cas_text)))


def gpu_kernel_steering(cas_text: str) -> bool:
    """Whether the GPU kernels of aXqua's patched TELEMAC compute the run of *cas_text*.

    Finite volumes with the HLLC scheme (``FINITE VOLUME SCHEME : 5``) and the first
    hydrostatic reconstruction (``OPTION OF THE HYDROSTATIC RECONSTRUCTION`` 1, also
    where the file leaves it out): the kernels share their arrays on the device and run
    together or not at all, and only the flux kernel of that scheme exists
    (``FVG_INIT`` of ``fv_gpu.f``). The hydrology mode, which writes the reconstruction
    2, therefore keeps the processor cores.
    """
    text = _steering_text(cas_text)
    return (bool(_FV_EQUATIONS.search(text))
            and _steering_integer(text, "FINITE VOLUME SCHEME") == 5
            and _steering_integer(text, "OPTION OF THE HYDROSTATIC RECONSTRUCTION")
            in (None, 1))


def telemac_processes(cfg: Any, count: int | None = None) -> int:
    """The processes of the TELEMAC runs HydroBayesCal starts for the case *cfg*.

    HydroBayesCal launches TELEMAC itself, not through aXqua's launcher, so the one
    process of the GPU (:meth:`TelemacEnv.computes_on_gpu`) is decided here: one where
    TELEMAC-2D computes the case's finite volumes on the GPU, else *count* or
    ``telemac.n_processors``.
    """
    telemac = cfg.telemac
    hydro = getattr(cfg, "hydrodynamics", None)
    if getattr(telemac, "gpu_without_mpi", False):
        return 1                    # a build for the GPU without MPI (AMD): every run
    if (getattr(telemac, "on_gpu", False) and telemac.solver == "telemac2d"
            and getattr(hydro, "finite_volumes", False)
            and getattr(hydro, "finite_volume_scheme", 5) == 5
            and not getattr(cfg, "hydrology_mode", False)):
        # the steering file of the calibration is the river case's (gpu_kernel_steering)
        return 1
    return int(count or telemac.n_processors or 1)


@dataclass
class TelemacEnv:
    """How to reach and run the TELEMAC solver.

    ``pysource`` is the shell script that, when sourced, exports HOMETEL and the
    TELEMAC PYTHONPATH (e.g. ``configs/pysource.mint22.sh``). The pipeline does
    not import TELEMAC's Python directly; it sources this script in a subshell
    for any solver call (see :mod:`axqua.env`).
    """

    pysource: Path
    # how to enter that installation (kind/shell/distro/mpi_launcher); omitted means
    # a POSIX shell sourcing `pysource`, which is what every existing case wants
    environment: Environment = field(default_factory=Environment)
    solver: str = "telemac2d"  # telemac2d | telemac3d
    n_processors: int = 1
    version: str = "v8p4"
    # Python used to RUN the TELEMAC launcher (telemac2d.py / telemac3d.py). Those
    # scripts import numpy, which the bare pysource shell does not necessarily
    # provide. Left unset, axqua runs them with **its own interpreter**
    # (``sys.executable``) - which has numpy by construction, since axqua needs
    # it - while the sourced pysource still supplies HOMETEL and the TELEMAC
    # PYTHONPATH. Set this only to use a *different* interpreter than the one
    # axqua runs in; ``AXQUA_TELEMAC_PYTHON`` overrides it per machine
    # without editing the config.
    solver_python: str | None = None
    #: Where the finite volumes of TELEMAC-2D compute: ``cpu`` (on ``n_processors``
    #: processes, with the installation of ``pysource``) or ``gpu`` (one process whose
    #: finite-volume kernels run on the graphics card, with the installation of
    #: ``gpu_pysource``: aXqua's patched TELEMAC compiled for the GPU). With ``gpu`` every
    #: TELEMAC run of the case uses that installation; a run in finite volumes with
    #: TELEMAC-2D runs on one process, any other run (finite elements, TELEMAC-3D) keeps
    #: ``n_processors`` on the processor cores (:meth:`computes_on_gpu`).
    device: str = "cpu"
    #: The environment script of the TELEMAC built for the GPU
    #: (``configs/pysource.axqua-fv-gpu.sh``). A setting of the computer, like
    #: ``pysource``: the profile's ``telemac_gpu`` entry outranks it.
    gpu_pysource: Path | None = None
    #: How this computer enters the installation of ``gpu_pysource``, from the profile's
    #: ``telemac_gpu`` entry where the case names none.
    gpu_environment: Environment = field(default_factory=Environment)

    @property
    def on_gpu(self) -> bool:
        """Whether the case asks for the GPU (``device: gpu``)."""
        return self.device == "gpu"

    @property
    def active_pysource(self) -> Path | None:
        """The environment script every TELEMAC run of the case enters."""
        return self.gpu_pysource if self.on_gpu else self.pysource

    @property
    def active_environment(self) -> Environment:
        """How every TELEMAC run of the case enters :attr:`active_pysource`."""
        return self.gpu_environment if self.on_gpu else self.environment

    def computes_on_gpu(self, cas_text: str, solver: str | None = None) -> bool:
        """Whether the run of the steering file *cas_text* computes on the GPU.

        Only TELEMAC-2D in finite volumes with the HLLC scheme and the first hydrostatic
        reconstruction has GPU kernels (:func:`gpu_kernel_steering`), and they compute
        on one process only (they are off in a parallel run, whose subdomains would not
        see each other's copies on the device). The steering file decides, not
        ``hydrodynamics.finite_volumes``: the hydrology mode chooses its kernel per run.
        """
        return (self.on_gpu and (solver or self.solver) == "telemac2d"
                and gpu_kernel_steering(cas_text))

    @property
    def gpu_without_mpi(self) -> bool:
        """Whether the case runs on a build for the GPU that has no MPI (AMD's amdflang
        brings none): every TELEMAC run of the case then computes on one process."""
        if not self.on_gpu:
            return False
        from axqua.core.installation import telemac_without_mpi

        return telemac_without_mpi(getattr(self.gpu_environment, "setup_script", None)
                                   or self.gpu_pysource)

    def validate(self) -> None:
        self.validate_installation()
        self.validate_choice()

    def validate_choice(self) -> None:
        """What the case chooses. Separate from the installation, which is a fact about
        the computer: an editor of the case checks this and not that."""
        if self.solver not in ("telemac2d", "telemac3d"):
            raise ValueError(f"telemac.solver must be telemac2d|telemac3d, got {self.solver!r}")
        if self.device not in DEVICES:
            raise ValueError(f"telemac.device must be 'cpu' or 'gpu', got {self.device!r}")

    def validate_installation(self) -> None:
        if self.on_gpu:
            # only where it is used: a case set to the processor cores loads on a computer
            # whose profile names a GPU installation that is not there (any longer)
            if self.gpu_pysource is None:
                raise FileNotFoundError(
                    "telemac.device is gpu, but no TELEMAC built for the GPU is named. "
                    "Point telemac.gpu_pysource (or telemac_gpu in the profile) at the "
                    "environment script of that build, e.g. "
                    "~/opt/telemac-fv/configs/pysource.axqua-fv-gpu.sh, or set "
                    "telemac.device: cpu.")
            if not Path(self.gpu_pysource).is_file():
                raise FileNotFoundError(
                    f"the TELEMAC installation for the GPU was not found: {self.gpu_pysource}. "
                    "Point telemac.gpu_pysource (or telemac_gpu in the profile) at the "
                    "environment script of the build for the GPU.")
            return
        if self.pysource is None:
            # Unset is its own mistake and deserves its own sentence: Path(None) raises
            # a TypeError from pathlib that says nothing about the configuration.
            raise FileNotFoundError(
                "telemac.pysource is not set. Point it at the environment script of "
                "your TELEMAC installation, e.g. "
                "/opt/telemac/configs/pysource.sh"
            )
        if not Path(self.pysource).is_file():
            raise FileNotFoundError(
                f"TELEMAC pysource script not found: {self.pysource}. "
                "Set telemac.pysource to e.g. "
                "/opt/telemac/configs/pysource.sh"
            )


#: Valid ``GroundTruthSource.profile`` rules. Must stay in step with
#: :data:`axqua.ground_truth.PROFILE_RULES` (fenced by a test).
PROFILE_RULES = ("single", "all", "drop-lowest", "depth-average", "log-profile")


@dataclass
class GroundTruthSource:
    """One raw ground-truth source to compile into the tidy measurements table.

    Measured values and their positions usually live in separate files: the
    *values* export (e.g. a SonTek FlowTracker ``.ft.sum`` workbook) and a
    *positions* point layer (shp/gpkg) joined on ``join_key``. ``category`` is the
    tab the source contributes to the tidy table (``hydraulics``, ``sediment``,
    ...); ``kind`` selects the adapter (``flowtracker`` or ``points``).
    """

    category: str
    kind: str = "flowtracker"            # flowtracker | points
    values: Path | None = None           # measured-values file (e.g. .ft.sum xlsx)
    positions: Path | None = None        # position layer (shp/gpkg) to join coords from
    join_key: str = "ID"

    #: Worksheet to read the values from. ``None`` keeps the historic behavior
    #: (the first sheet, one row per vertical). Name a per-reading profile sheet
    #: to give the ``profile`` rule several readings per vertical.
    sheet: str | int | None = None

    #: Which reading of a multi-depth vertical becomes a target - see
    #: :func:`axqua.ground_truth.select_profile_rows`. The default ``log-profile``
    #: reads the velocity at 0.6 of the depth above the bed off a logarithmic
    #: profile fitted to the readings of each vertical (the user's rule of
    #: 2026-11-11); a vertical with one reading at that height is kept as it is.
    profile: str = "log-profile"

    #: Column identifying the vertical a reading belongs to, for the profile
    #: rules. Defaults to ``join_key``.
    group_key: str | None = None

    def __post_init__(self) -> None:
        # Spelled out rather than imported from axqua.ground_truth: that module
        # pulls pandas, and this runs on every config load - including the
        # capability listing, which tests/test_capabilities.py requires to import
        # nothing heavy. test_profile_rules_match_the_implementation fences the
        # duplication.
        if self.profile not in PROFILE_RULES:
            raise ValueError(
                f"ground_truth source {self.category!r}: unknown profile rule "
                f"{self.profile!r}; expected one of {', '.join(PROFILE_RULES)}")
        if self.group_key is None:
            self.group_key = self.join_key


@dataclass
class CalibrationTargets:
    """The user-filled ``calibration-target-data.xlsx`` template and its links.

    ``file`` is the filled template (generated by ``axqua targets``; tabs
    ``hydraulics`` / ``morphodynamics`` / ``parameters``). Measurement rows are
    joined by their unique ``join_key`` (default ``ID``) to the per-category
    point layers in ``user-sources/geodata/`` - ``hydraulics_positions`` and
    ``sediment_positions`` (reprojected to the project CRS on ingest); rows may
    instead have explicit x/y, which win over the layer.
    """

    file: Path | None = None                  # filled calibration-target-data.xlsx
    hydraulics_positions: Path | None = None  # point layer for the hydraulics tab IDs
    sediment_positions: Path | None = None    # point layer for the morphodynamics tab IDs
    join_key: str = "ID"


@dataclass
class Geodata:
    """User-provided geodata files (paths resolved against the config dir).

    Pure geodata only - the boundary *conditions* (liquid boundary lines, inflow,
    rating curve, prescribed values) live in :class:`Boundaries`, and the
    calibration ground truth in :class:`GroundTruth`.
    """

    # baseline terrain (GeoTIFF) and ROI / max wetted extent polygon (shp/gpkg): every case
    # that is built needs both (validate() says so); a case imported from a TELEMAC
    # steering file (project.imported_from) has neither and is post-processed only
    dem_initial: Path | None = None
    boundary: Path | None = None
    dem_target: Path | None = None       # optional 2nd DEM for morphodynamic target
    breaklines: Path | None = None       # internal constraint lines (shp/gpkg)
    mesh_zones: Path | None = None       # polygons with a 'Zone Name' (channel/floodplain) for sizing
    channel_centerline: Path | None = None  # line the channel cells are elongated along
    roughness_zones: Path | None = None
    # dams / weirs / walls / buildings (polygons, or lines + a width)
    structures: Path | None = None  # polygons with a 'Zone ID' for per-node roughness
    roughness_table: Path | None = None  # csv: zone_id, roughness (e.g. ks) -> calibrated by HBC
    region_points: Path | None = None    # seed points carrying MATID + max area
    region_table: Path | None = None     # region-pts-table.txt (MATID legend)
    dem_of_difference: Path | None = None  # precomputed DoD (else derived from DEMs)
    # line layer of internal cross-sections ("baffles"): the discharge across each is
    # integrated from the result file after a run (axqua.sections), so a braided
    # reach can be split into its threads. Any CRS - reprojected on read.
    control_sections: Path | None = None
    control_section_name_field: str | None = None  # attribute holding each line's name

    def validate(self, *, produced: frozenset[str] = frozenset()) -> None:
        """Check the inputs exist.

        *produced* names the entries an earlier stage writes rather than the user
        supplying - the CAD surface stage, in practice. Those are allowed to be
        missing here, because validating a case before its first build is exactly when
        they do not exist yet, and refusing to validate would make ``--check`` useless
        for the one kind of case that most needs checking first. What produces them
        validates its own inputs instead (:meth:`Surfaces.validate`).
        """
        required = {"dem_initial": self.dem_initial, "boundary": self.boundary}
        missing = [name for name, p in required.items()
                   if name not in produced and (p is None or not Path(p).exists())]
        if missing:
            raise FileNotFoundError(f"Missing required geodata: {missing}")
        for name in ("dem_target", "breaklines", "mesh_zones", "channel_centerline",
                     "roughness_zones", "roughness_table", "region_points",
                     "region_table", "dem_of_difference", "control_sections"):
            p = getattr(self, name)
            if name not in produced and p is not None and not Path(p).exists():
                raise FileNotFoundError(f"geodata.{name} set but not found: {p}")


@dataclass
class Structures:
    """Dams, weirs, walls and buildings (optional; off unless a layer is given).

    Deliberately expressed as an ordinary vector layer with attributes rather than a
    triangulated surface: axqua writes the mesh itself, so a structure only has
    to say where its footprint is and how high it stands. No STL, no CAD step, and
    nothing QGIS cannot author or round-trip. See :mod:`axqua.core.structures`.
    """

    enabled: bool = True          # ignored unless geodata.structures is set
    # attribute names; each is looked up case-insensitively with sensible aliases
    type_field: str = "Type"          # dam / weir / wall / building / embankment ...
    mode_field: str = "Mode"          # optional explicit override: solid | overflow
    crest_field: str = "Crest (m)"    # LEVEL crest elevation [m a.s.l.]
    height_field: str = "Height (m)"  # or: height above the local ground [m]
    width_field: str = "Width (m)"    # line features only: buffer width [m]
    name_field: str = "Name"
    default_width: float = 1.0        # [m] when a line carries no width
    # For a solid structure in a 2D depth-averaged model there is no vertical wall to
    # remove, so the bed is raised to the crest plus this freeboard instead - the
    # standard practice for a never-overtopped wall in TELEMAC.
    solid_freeboard_2d: float = 2.0
    # Which elements a structure blanks, on a 2D mesh. Both guarantee that no element
    # spans a wall with open water on each side; they differ in what they cost.
    #
    #   "touch" (default) - every element the footprint intersects at all. Safe by
    #       construction and errs CLOSED: it eats about 0.45 of a cell on each side of
    #       an opening, so a drawn slot of w realizes w - 0.9 dx.
    #   "area"  - only elements the footprint covers by at least `blanking_area`.
    #       Measured on a synthetic vertical-slot flume with a 0.170 m diagonal slot
    #       (cases/slot-flume/blanking_rules.py): zero through-crossings at dx 0.10 to
    #       0.025 m, and a realized slot of 102-104% of drawn against 74-86% for
    #       "touch". It errs slightly OPEN instead: a few slivers of water stand inside
    #       the concrete without passing through it.
    #
    # `touch` remains the default because it is the conservative error on a structure
    # whose job is to stop water, and because it is what every existing result was
    # produced with. Choose `area` when an opening is only a few elements wide and
    # eroding it half a cell a side matters more than a sliver of water in a wall.
    blanking_rule: str = "touch"        # touch | area
    blanking_area: float = 0.5          # `area` only: covered fraction that blanks
    # How a SOLID structure reaches a 2D mesh.
    #
    #   "raise" (default) - the bed is lifted to crest + solid_freeboard_2d where the
    #       structure stands. The mesh does not know the wall is there, so the wall is
    #       PAINTED ONTO it: whether an opening survives depends on which elements got
    #       raised, and that is where `blanking_rule`, the medial axis and the whole
    #       erosion question come from. Every existing result was produced this way.
    #   "cut"   - the footprint is removed from the meshed domain, so the wall becomes
    #       a no-slip boundary and the opening is bounded by MESH EDGES cut from the
    #       polygon. The slot is then exact by construction: no blanking rule, no
    #       erosion, no medial axis, no seal check, and no need for a finer mesh -
    #       the geometry lives in the boundary rather than in the bed.
    #
    # `cut` is what a wall physically is and is the better representation where an
    # opening matters: on munich-vsf the pass slot is 0.1697 m drawn, the raise path
    # delivers 0.0894 m, and the level follows the narrowest slot (slot relation,
    # within 5%). It is not the default because it changes the domain itself, so every
    # result produced under `raise` would move.
    solid_mode: str = "raise"           # raise | cut
    # Vertices closer together than this are dropped from a cut footprint before it
    # becomes mesh boundary. A CAD-derived outline carries a vertex every raster cell,
    # and gmsh would put a node on each; 5 mm is far below the 0.17 m that matters.
    cut_simplify: float = 0.005
    # Bridges and culverts: the parts of a bridge are features of the same layer, told
    # apart by the type text (abutment, deck, pier); see axqua.core.structures.
    z_low_field: str = "Z low (m)"      # underside of a deck [m a.s.l.]
    z_high_field: str = "Z high (m)"    # top of a deck, an abutment or a pier [m a.s.l.]
    shape_field: str = "Shape"          # shape of a pier in plan: circular, square, ...
    coefficient_field: str = "Coefficient"  # a coefficient of one feature; empty: below
    # Discharge coefficient C of the opening under a deck, Q = C A sqrt(2 g dH), as in
    # HEC-RAS (0.7 to 0.9, 0.8 for most bridges).
    deck_coefficient: float = 0.8
    # Discharge over an abutment relative to the ideal broad-crested weir that the
    # shallow water equations compute (1: no loss at the crest).
    abutment_coefficient: float = 1.0
    # Drag coefficient of the piers; empty takes it from the shape of each pier.
    pier_drag: float | None = None
    # Manning coefficient of the walls of a culvert drawn as a line (0.013: concrete).
    culvert_manning: float = 0.013

    def validate(self) -> None:
        if self.default_width <= 0:
            raise ValueError("structures.default_width must be > 0")
        if not 0.3 <= self.deck_coefficient <= 1.0:
            raise ValueError("structures.deck_coefficient must be between 0.3 and 1, "
                             f"got {self.deck_coefficient}")
        if not 0.3 <= self.abutment_coefficient <= 1.0:
            raise ValueError("structures.abutment_coefficient must be between 0.3 and 1, "
                             f"got {self.abutment_coefficient}")
        if not 0.0 < self.culvert_manning <= 0.1:
            raise ValueError("structures.culvert_manning must be above 0 and at most 0.1, "
                             f"got {self.culvert_manning}")
        if self.pier_drag is not None and not 0.0 < self.pier_drag <= 5.0:
            raise ValueError("structures.pier_drag must be above 0 and at most 5, got "
                             f"{self.pier_drag}")
        if self.solid_mode not in ("raise", "cut"):
            raise ValueError("structures.solid_mode must be 'raise' or 'cut', "
                             f"got {self.solid_mode!r}")
        if self.cut_simplify < 0:
            raise ValueError("structures.cut_simplify must be >= 0")
        if self.blanking_rule not in ("touch", "area"):
            raise ValueError("structures.blanking_rule must be 'touch' or 'area', "
                             f"got {self.blanking_rule!r}")
        if not 0.0 < self.blanking_area <= 1.0:
            raise ValueError("structures.blanking_area must be in (0, 1], got "
                             f"{self.blanking_area}")


#: what a CAD part is, and therefore what it becomes downstream
SURFACE_ROLES = ("bed", "wall", "pier", "abutment", "deck", "inflow", "outflow", "roi", "ignore")
#: the roles that become features of ``geodata.structures``
STRUCTURE_ROLES = ("wall", "pier", "abutment", "deck")


@dataclass
class SurfacePart:
    """One STL part of a CAD assembly, and the role it plays in the model.

    ``bed`` parts are rasterised into the DEM; ``wall``, ``pier`` and ``abutment``
    parts become :class:`Structures` footprints with a crest, and a ``deck`` one with the
    elevations of its underside and its top; ``inflow`` / ``outflow`` parts become
    the lines of the liquid-boundary layer; ``roi`` overrides the domain outline that
    is otherwise the bed's own coverage; ``ignore`` is for the parts of a CFD export
    that are not geometry at all - the air-phase bounding patches of a VOF
    case being the usual ones.
    """

    file: Path
    role: str = "bed"
    zone_id: int | None = None    # roughness zone this material becomes
    ks: float | None = None       # its Nikuradse roughness [m], paired with zone_id
    name: str | None = None       # label in reports and layers; defaults to the stem

    def label(self) -> str:
        return self.name or Path(self.file).stem

    def validate(self) -> None:
        if self.role not in SURFACE_ROLES:
            raise ValueError(f"surfaces.parts[{self.label()}].role must be one of "
                             f"{list(SURFACE_ROLES)}, got {self.role!r}")
        if not Path(self.file).exists():
            raise FileNotFoundError(f"surfaces part not found: {self.file}")
        if (self.ks is not None) != (self.zone_id is not None):
            raise ValueError(
                f"surfaces.parts[{self.label()}]: zone_id and ks go together - a "
                f"roughness zone needs a value, and a value needs a zone to sit in")


@dataclass
class Surfaces:
    """CAD geometry as the terrain and domain of a case (optional; off by default).

    For a structure that was **designed rather than surveyed** - a fishway, a
    culvert, a flume - there is no DEM and there never will be. This block names the
    STL parts of the CAD assembly and what each one is, and the surface stage turns
    them into the ordinary artifacts the rest of axqua consumes: a DEM, an ROI
    polygon, liquid-boundary lines, structure footprints and roughness zones. Nothing
    downstream knows that a CAD file was involved. See :mod:`axqua.core.surfaces`.

    The transform places CAD-local coordinates on the map. Leave it at the identity to
    work in local coordinates: the model is physically the same either way, and only
    its position on a map is arbitrary. ``axqua georef`` derives one from a DXF.
    """

    parts: list[SurfacePart] = field(default_factory=list)
    resolution: float = 0.05           # DEM cell size [m]
    # the similarity transform onto project coordinates (see core.surfaces.Transform)
    scale: float = 1.0                 # 0.001 for a drawing in millimeters
    rotation_deg: float = 0.0
    dx: float = 0.0
    dy: float = 0.0
    dz: float = 0.0
    # facet classification; a facet between the two is neither rasterised nor turned
    # into a footprint, and is reported so the thresholds can be widened knowingly
    bed_max_slope_deg: float = 45.0
    wall_min_slope_deg: float = 70.0
    simplify: float | None = None      # polygon simplification tolerance [m]
    min_wall_area: float = 0.0         # drop wall footprints smaller than this [m2]
    max_triangles: int | None = None   # guard against an unexpectedly huge part
    # produced artifact names, written into preprocessing_dir
    dem_name: str = "dem-from-surfaces.tif"
    roi_name: str = "roi-from-surfaces.gpkg"
    boundaries_name: str = "liquid-boundaries-from-surfaces.gpkg"
    structures_name: str = "structures-from-surfaces.gpkg"
    roughness_zones_name: str = "roughness-zones-from-surfaces.gpkg"
    roughness_table_name: str = "roughness-table-from-surfaces.csv"

    @property
    def active(self) -> bool:
        return bool(self.parts)

    def by_role(self, role: str) -> list[SurfacePart]:
        return [p for p in self.parts if p.role == role]

    @property
    def has_structures(self) -> bool:
        return any(p.role in STRUCTURE_ROLES for p in self.parts)

    @property
    def has_roughness_zones(self) -> bool:
        return any(p.zone_id is not None for p in self.parts)

    def transform(self):
        """The :class:`axqua.core.surfaces.Transform` this block describes."""
        from axqua.core.surfaces import Transform

        return Transform(scale=self.scale, rotation_deg=self.rotation_deg,
                         dx=self.dx, dy=self.dy, dz=self.dz)

    def validate(self) -> None:
        if not self.active:
            return
        if self.resolution <= 0:
            raise ValueError("surfaces.resolution must be > 0")
        if self.scale <= 0:
            raise ValueError("surfaces.scale must be > 0")
        if not (0.0 < self.bed_max_slope_deg < 90.0):
            raise ValueError("surfaces.bed_max_slope_deg must be between 0 and 90")
        if not (0.0 < self.wall_min_slope_deg <= 90.0):
            raise ValueError("surfaces.wall_min_slope_deg must be between 0 and 90")
        if self.wall_min_slope_deg < self.bed_max_slope_deg:
            raise ValueError(
                "surfaces.wall_min_slope_deg must not be below bed_max_slope_deg, "
                "otherwise a facet would be both bed and wall")
        for part in self.parts:
            part.validate()
        if not self.by_role("bed"):
            raise ValueError(
                "surfaces needs at least one part with role: bed - the DEM has to "
                "come from somewhere")
        zones = [(p.zone_id, p.ks) for p in self.parts if p.zone_id is not None]
        by_zone: dict[int, float] = {}
        for zone_id, ks in zones:
            if by_zone.setdefault(zone_id, ks) != ks:
                raise ValueError(
                    f"surfaces: zone_id {zone_id} is given two different ks values "
                    f"({by_zone[zone_id]} and {ks}); one zone is one roughness")


@dataclass
class Boundaries:
    """Boundary conditions: the liquid-boundary lines plus the prescribed values.

    ``liquid_boundaries`` is the LINE layer whose 'Type (inflow/outflow)' field
    tags each line; it is required for a build. ``inflow`` (a discharge time series
    CSV) is OPTIONAL - it drives a later *unsteady* case; the steady initial run is
    driven by the scalar ``prescribed_flowrate`` (and ``prescribed_elevation`` /
    ``stage_discharge`` for the outflow).
    """

    liquid_boundaries: Path | None = None  # inflow/outflow boundary lines (shp/gpkg)
    inflow: Path | None = None           # discharge time series (csv); optional, for unsteady
    stage_discharge: Path | None = None  # outlet rating curve (csv), for outflow_condition=stage_discharge
    # downstream (outflow) boundary type:
    #   "elevation"       -> prescribed water level (cli 5 4 4) from prescribed_elevation (default)
    #   "stage_discharge" -> prescribed water level (cli 5 4 4) read from stage_discharge at Q
    #   "free"            -> Neumann / free outflow (cli 4 4 4), nothing prescribed
    outflow_condition: str = "elevation"
    # how a MISSING stage_discharge rating is synthesized for outflow_condition
    # "stage_discharge":
    #   "trapezoid" -> normal depth in a trapezoid as wide as the outflow line
    #   "section"   -> conveyance of the ACTUAL DEM cross-section along that line,
    #                  with the ks of the roughness zone each sample falls in.
    # The trapezoid puts the full width at the full depth, so on a natural V-shaped
    # section it over-estimates the flow area and returns a stage that is too low;
    # the outflow boundary then holds the level below the reach's own normal depth
    # and the flow accelerates through the outlet (a supercritical drawdown) to pass
    # the discharge through the too-small section.
    rating_method: str = "trapezoid"
    prescribed_flowrate: float | None = None   # upstream Q (m3/s) for the steady run
    prescribed_elevation: float | None = None  # downstream WSE (m) for outflow_condition=elevation
    # internal ('int-*') losing/gaining lines become TELEMAC SOURCE REGIONS: each
    # line is buffered to a strip this wide (m) so the exchange discharge spreads
    # over many cells (Q/area as a gentle depth rate) instead of hammering the few
    # nodes under the line - a sink concentrated on single nodes dries them, spikes
    # velocities and collapses the CFL-adaptive time step (TELEMAC has no depth
    # guard on negative sources).
    internal_source_region_width: float = 3.0
    # Whether the internal lines exchange water although the case has no gain_lose
    # block. Off: without that block there is no exchange, whatever the layer holds.
    # On: each line is applied as a fixed-rate source region, as before October 2026,
    # when a layer that carried the lines switched the exchange on by itself. A fixed
    # rate keeps withdrawing from a cell that is running dry, and velocities diverge
    # (the isar-2025 reach: U = -1002 m/s at the first time step). Prefer gain_lose,
    # which limits the withdrawal by the water depth.
    internal_sources: bool = False

    def validate(self, *, produced: frozenset[str] = frozenset()) -> None:
        if "liquid_boundaries" not in produced and (
                self.liquid_boundaries is None
                or not Path(self.liquid_boundaries).exists()):
            raise FileNotFoundError(
                f"boundaries.liquid_boundaries not found: {self.liquid_boundaries}"
            )
        for name in ("inflow", "stage_discharge"):
            p = getattr(self, name)
            if p is not None and not Path(p).exists():
                raise FileNotFoundError(f"boundaries.{name} set but not found: {p}")
        if self.outflow_condition not in RIVER_OUTLETS:
            raise ValueError(
                f"boundaries.outflow_condition must be one of {', '.join(RIVER_OUTLETS)}, "
                f"got {self.outflow_condition!r}"
            )
        if self.rating_method not in ("trapezoid", "section"):
            raise ValueError("boundaries.rating_method must be 'trapezoid' or "
                             f"'section', got {self.rating_method!r}")


@dataclass
class Initialization:
    """Initial-condition controls for the run (dry start vs pre-wetting)."""

    initial_conditions: str = "ZERO DEPTH"
    # DRY START (the default): a fully dry bed makes TELEMAC's DEBIMP abort at a
    # prescribed-Q inflow, so instead we seed only a thin water plug on the nodes
    # within dry_start_extent of the inflow line(s) - deep enough (dry_start_depth,
    # kept >= the normal depth so the inflow stays subcritical) for the discharge to
    # establish - and leave the rest of the domain DRY. The flow then wets the reach.
    dry_start_depth: float = 0.5          # inflow-plug seed depth [m]
    dry_start_extent: float | None = None  # plug buffer around the inflow line [m]; default ~5 cells
    # LEVEL WATER SURFACE: when set, instead of the dry start above, the run starts with
    # a level water surface at this height (m a.s.l.), as in a reservoir, a lake or an
    # impounded reach, and with the flow from the inflow to the outflow in it. Only ground the water can reach from the liquid boundaries at this
    # level is filled; hollows behind a ridge or below a dam stay dry.
    water_level: float | None = None
    # pre-wetting (hotstart): when set, instead of the dry start above, seed this
    # water depth (m) on the *channel mesh-zone* nodes (dry elsewhere) and continue
    # from it - wets the whole low-flow channel up front (the mesh-convergence study
    # uses it to skip advancing the wetting front per mesh). Needs geodata.mesh_zones.
    prewet_depth: float | None = None
    # HOW the pre-wet water surface is built (pre-wetting is enabled by prewet_depth):
    #   "normal-depth" (default) - cut a cross-section every prewet_bin_spacing along
    #       the channel centerline and seed the surface at the NORMAL-FLOW stage of
    #       that section at the case discharge (rating.stage_for_discharge), scaled by
    #       prewet_fill. The seeded surface then tracks the surface the run converges
    #       to, so no water is laid down above it.
    #   "constant" - the older seed: a longitudinally smoothed low percentile of the
    #       bed plus prewet_depth. On a braided reach that percentile sits well above
    #       the thalweg, so the seeded surface lands a median 0.28 m ABOVE the
    #       converged one (measured on isar-2025), flooding bar tops and bank shelves.
    #       The excess drains only where it can flow; on flat ground over coarse gravel
    #       it stops as a 1-5 cm immobile film - 4694 m2 (35 % of the wetted area) that
    #       had stopped shrinking by t=5000 s. Used automatically without a centerline.
    prewet_mode: str = "normal-depth"
    # Fraction of the normal depth above the thalweg to seed (normal-depth mode).
    # DELIBERATELY BELOW 1: under-seeding is recoverable (the flow refills a pool in
    # seconds), over-seeding is not (a perched film never leaves - a 2D model has no
    # infiltration or evaporation). Calibrated against the converged isar-2025 result:
    # 1.00 seeds a median +0.13 m too high, 0.70 lands at -0.03 m (p90 +0.21 m) and
    # seeds 8294 m2 against the 7101 m2 that actually carries flow.
    prewet_fill: float = 0.70
    # Never seed a film thinner than this (m): a feathered seed margin is exactly what
    # becomes stagnant film, and it carries no flow worth hotstarting.
    prewet_min_depth: float = 0.05
    prewet_bin_spacing: float = 20.0          # spacing of the seed cross-sections [m]
    prewet_transect_half_width: float = 60.0  # half-width of each seed cross-section [m]
    # Measure the pre-wet depth from each node's SPILL elevation instead of its bed,
    # so no water is seeded below the rim of a closed depression. A 2D model has no
    # infiltration and no evaporation, so water seeded into a bowl the flow would
    # never fill can never leave: it survives as a stagnant, wrongly wetted alcove
    # or side channel for the whole run, and a longer run cannot repair it. On
    # freely draining ground the spill elevation equals the bed, so the open channel
    # is seeded exactly as before. See steering.spill_elevations.
    drainable_prewet: bool = True
    # bed-elevation allowance (m) when deciding that a node drains freely: a node is
    # seeded when its spill elevation is within this of its own bed. Absorbs DEM and
    # mesh-interpolation noise; the water that can still be trapped per node is at
    # most this depth.
    drainable_tolerance: float = 0.02

    def validate(self) -> None:
        if self.water_level is not None and self.prewet_depth is not None:
            raise ValueError("initialization.water_level fills a lake or a reservoir to a "
                             "level, initialization.prewet_depth the channel of a river to "
                             "a depth: set only one of them")
        if self.prewet_mode not in ("normal-depth", "constant"):
            raise ValueError("initialization.prewet_mode must be 'normal-depth' or "
                             f"'constant', got {self.prewet_mode!r}")
        if not 0.0 < self.prewet_fill <= 1.0:
            raise ValueError("initialization.prewet_fill must be in (0, 1], got "
                             f"{self.prewet_fill!r}")
        if self.prewet_min_depth < 0.0:
            raise ValueError("initialization.prewet_min_depth must be >= 0, got "
                             f"{self.prewet_min_depth!r}")
        if self.prewet_bin_spacing <= 0.0 or self.prewet_transect_half_width <= 0.0:
            raise ValueError(
                "initialization.prewet_bin_spacing and prewet_transect_half_width "
                "must be positive"
            )


@dataclass
class GainLose:
    """A **gain-lose reach**: flow that leaves the surface through a porous body and
    returns to it downstream.

    A 2D depth-averaged model has no subsurface, so the underflow is represented as
    an internal withdrawal where water infiltrates plus an injection where it
    resurfaces. Set ``enabled: true`` and point ``zone`` at the porous body (a gravel
    bar, an alluvial patch); everything else has a working default.

    **Where the exchange happens** is ``faces``:

    * ``water-table`` (default): the faces follow the physics. The bar's saturated
      zone is bounded by the two channel levels it exchanges with, so the water table
      (:mod:`axqua.watertable`) is known, and then a node **loses** where it is
      wet and its free surface stands above the table, and **gains** where the table
      stands above the bed. Nothing has to be drawn, and the faces move with the
      stage instead of being frozen at build time - which matters, because it is
      genuinely fuzzy where percolation begins and ends.
    * ``lines``: the exchange is pinned to the ``int-*`` lines of
      ``boundaries.liquid_boundaries``, each buffered to a strip
      (``boundaries.internal_source_region_width``). Pick this when the exchange
      location is actually known - a spring line, a measured seepage face.

    **How big it is** is ``conductivity`` or ``discharge``:

    * ``conductivity`` (kf) drives it by default: the exchange follows Green-Ampt's
      saturated limit at the local head, so it responds to water level and kf is a
      physically meaningful **calibration parameter** (HydroBayesCal knows it as
      ``gainlose_kf``).
    * ``discharge`` overrides that with a measured total [m3/s], normalized over the
      losing face - available with either ``faces`` setting.

    ``mode`` selects the implementation and defaults to ``fortran`` when enabled:
    a generated ``USER_RAIN`` routine that withdraws **depth-limited** (tapering to
    zero as a cell approaches ``min_depth``, so a sink can never dry a cell) and
    reinjects exactly what it took. ``region`` uses TELEMAC SOURCE REGIONS instead -
    simpler, no compiler needed, but a fixed-rate sink diverges as the local depth
    approaches zero (rungs T2/T3 of the test ladder on the isar-2025 research case).

    The zone layer may have a porous-depth attribute (``depth_field``) and a name
    (``name_field``).
    """

    enabled: bool = False
    zone: Path | None = None       # the porous body: polygon layer (gpkg/shp)
    # WHERE the exchange takes place: derived from the water table, or pinned to the
    # int-* lines. See the class docstring - "water-table" needs only `zone`.
    faces: str = "water-table"     # water-table | lines
    # Measured total exchange [m3/s]. Overrides `conductivity` when set; normalized
    # over the losing face. Left None, the exchange is kf-driven and responds to
    # stage. With faces: lines and no value here, the int-* lines' own flow column is
    # used (the original spelling).
    discharge: float | None = None
    # How far the losing/gaining faces may reach OUTSIDE the zone polygon [m]. The
    # polygon usually outlines the bar itself, while the water it loses is in the
    # channel beside it, so the faces need to reach the adjacent wetted edge. None
    # -> one channel cell.
    zone_buffer: float | None = None
    # HOW the exchange is applied. Left "off", `enabled: true` selects "fortran" -
    # the depth-limited, mass-exact USER_RAIN routine, which is what a gain-lose
    # reach should use. Set it explicitly only to pick "region" (TELEMAC SOURCE
    # REGIONS: no compiler needed, but a fixed-rate sink diverges as the local depth
    # goes to zero - see test-approaches.md T2/T3). The default stays "off" so a case
    # that carries int-* lines but no gain_lose block behaves exactly as before.
    mode: str = "off"              # off | region | fortran
    # WHERE the surface water is withdrawn from. This is a PHYSICAL choice, not a
    # numerical one, tested on the isar-2025 research case.
    #   "line"  - a strip of boundaries.internal_source_region_width around the
    #             losing LINE. Correct when the water percolates BENEATH a patch
    #             that is dry on top: the surface loses water where it infiltrates
    #             (the upstream edge of the patch, i.e. the line), then the flow
    #             travels underground and resurfaces at the gaining line. The strip
    #             must be wide enough that its WET area can supply the discharge -
    #             on the Isar reach 12 m gives ~178 m2 -> 0.36 mm/s for
    #             0.065 m3/s, while 3 m gives only 42 m2 -> 1.54 mm/s (over
    #             max_rate).
    #   "patch" - the whole percolation polygon. Only meaningful when the patch is
    #             SUBMERGED, so there is surface water across it to withdraw. If
    #             the patch is dry on top (the Isar case), this takes water that is
    #             not there: the run stays stable but the exchange decays to almost
    #             nothing and no water reaches the gaining line.
    losing_region: str = "line"
    depth_field: str = "porous depth (m)"   # attribute naming the porous depth
    name_field: str = "Patch name"          # attribute naming each patch
    min_depth: float = 0.05    # [m] never extract below this water depth (fortran)
    taper_depth: float = 0.05  # [m] linear taper band above min_depth (fortran)
    # SATURATED HYDRAULIC CONDUCTIVITY k_f [m/s] of the porous body - the parameter
    # that sets how much water the reach exchanges. The withdrawal follows
    # Green-Ampt's saturated limit,
    #     f = k_f * (h + Lz + hf) / Lz   [m/s] per node,
    # with Lz the porous depth and hf the wetting-front suction, so the exchange
    # RESPONDS to water level instead of being fixed. Set `discharge` instead to
    # prescribe a measured total and ignore k_f.
    #
    # WHERE TO LOOK VALUES UP - riverbed conductivity is not a textbook constant; it
    # spans orders of magnitude with grain size and colmation, and varies within one
    # site. The standard pooled compilation is
    #     Calver, A. (2001), "Riverbed Permeabilities: Information from Pooled Data",
    #     Ground Water 39(4), 546-553.  doi:10.1111/j.1745-6584.2001.tb02343.x
    #     https://ngwa.onlinelibrary.wiley.com/doi/10.1111/j.1745-6584.2001.tb02343.x
    # which assembles published riverbed values over 1e-9 .. 1e-2 m/s, concentrated
    # in 1e-7 .. 1e-3 m/s. As a starting bracket for a gravel bed:
    #     clean open-framework gravel   1e-2 .. 1e-1
    #     moderately colmated gravel    1e-4 .. 1e-3     <- typical alluvial bar
    #     strongly colmated / silted    1e-7 .. 1e-5
    # Because the plausible range is this wide, k_f is exposed to HydroBayesCal as
    # the calibration parameter `gainlose_kf` (see targets.PARAMETER_CATALOG): pick a
    # bracket from the reference and let the calibration find the value.
    #
    # NB TELEMAC's own Green-Ampt (RAINFALL-RUNOFF MODEL 3) cannot be used for this:
    # it abstracts infiltration from RAINFALL only (no rain -> no infiltration) and
    # is a pure sink with no way to return the water. Only its formula is reused.
    conductivity: float | None = None   # k_f [m/s]; ~1e-4..1e-3 for a colmated gravel bed
    suction: float = 0.2                # hf [m], Green-Ampt wetting-front suction
    porous_depth: float = 0.5           # Lz [m] fallback when the patch layer has no field
    # [m/s] absolute ceiling on the local withdrawal rate (fortran). The routine
    # normalizes the target discharge over the currently WET part of the patch, so
    # a patch that is only half submerged still delivers the full Q; this ceiling
    # stops that concentration from becoming a point sink if the wet area shrinks
    # to almost nothing. 1 mm/s is ~20x the rate a fully wet Isar patch needs.
    max_rate: float = 0.001
    # Also DRAIN standing surface water off the patch itself (fortran mode). The
    # patch is a porous gravel bar: water lying on top of it infiltrates rather than
    # ponding, so any surface water there is an artifact of the 2D model, which has
    # no subsurface to take it. With losing_region: line the prescribed exchange is
    # withdrawn from the channel at the losing line and nothing removes water that
    # stands on the bar - on isar-2025 that left 620 m2 of it perched above the
    # local water surface. The drain is an ADDITIONAL losing region covering the
    # patch (outside the strips already used by the prescribed exchange), depth-
    # limited by the same min_depth / taper_depth guard, and whatever it takes is
    # added to what the gaining line reinjects - so the routine stays mass-exact and
    # the prescribed exchange is never double-counted. Redundant (and skipped) when
    # losing_region is already 'patch'.
    patch_drain: bool = False
    # WATER TABLE under the porous patch. "phreatic" represents the bar's saturated
    # zone as the surface joining the two channel water levels the bar exchanges with
    # - the losing line upstream and the gaining line downstream - fitted as a plane
    # (that IS the water table of the through-flow, and its gradient is what drives
    # the exchange). It does two things:
    #   * the pre-wet seeds any ground below it, so closed depressions on the bar
    #     start full. They can never fill otherwise: a depression sitting ABOVE the
    #     channel cannot be reached by surface flow, and the drainable-seed filter
    #     deliberately refuses to seed it.
    #   * the patch drain tapers to zero at the table instead of at min_depth, so it
    #     clears standing water off the bar top but cannot empty a pool that cuts
    #     below the water table.
    # On isar-2025 the plane (817.318 m at the losing line -> 816.807 m at the
    # gaining line, gradient 7.18 permille, residual 0.054 m) wets 116 m2 / 10.4 m3
    # inside the patch - filling the 0.33 m deep pool to its rim - while leaving 95 %
    # of the patch dry with 0.37 m of freeboard. It is clipped to the patch polygon:
    # the same plane would sit above 22 598 m2 of bed elsewhere in the domain.
    water_table: str = "off"                    # off | phreatic (needs mode: fortran)
    # Explicit water level [m a.s.l.] per internal line, e.g.
    #   {losing: 817.318, gaining: 816.807}
    # Left unset, the levels are read off the seeded normal-depth surface at build
    # time, which on this case lands within +-0.07 m of the converged levels - and
    # with opposite signs at the two ends, so mid-patch (where the pool is) the two
    # agree to ~2 mm. Set it when the converged levels are known.
    water_table_levels: dict | None = None
    # [m/s] ceiling on the patch drain, in BOTH exchange modes. Defaults to max_rate,
    # which is loose enough not to bind. It matters because the Green-Ampt rate
    # applies over the whole WET patch, and the patch toe is genuinely wetted by the
    # channel: uncapped, the drain keeps drawing from that toe rather than only
    # clearing the water standing on the bar, and the total exchange reinjected at
    # the gaining line grows well past the calibrated one. Set it when the drain is
    # meant only to remove standing water (on isar-2025 the drain settled around
    # 0.05 m3/s against a ~0.10 m3/s calibrated exchange).
    patch_drain_max_rate: float | None = None

    @property
    def active(self) -> bool:
        """True when a gain-lose exchange is to be built.

        ``enabled`` is the new switch; the deprecated ``percolation:`` block said the
        same thing with ``mode`` other than ``off``, so both are honored.
        """
        return bool(self.enabled) or self.mode != "off"

    @property
    def implementation(self) -> str:
        """``fortran`` | ``region`` - how the exchange is applied.

        ``fortran`` is the default for a newly enabled reach; ``mode`` only has to be
        set to choose ``region`` (or by an old config that spelled it out).
        """
        return "fortran" if self.mode == "off" else self.mode

    def validate(self) -> None:
        if self.mode not in ("off", "region", "fortran"):
            raise ValueError(
                f"gain_lose.mode must be 'off', 'region' or 'fortran', got {self.mode!r}"
            )
        if self.faces not in ("water-table", "lines"):
            raise ValueError("gain_lose.faces must be 'water-table' or 'lines', got "
                             f"{self.faces!r}")
        if self.losing_region not in ("patch", "line"):
            raise ValueError(
                "gain_lose.losing_region must be 'patch' or 'line', got "
                f"{self.losing_region!r}"
            )
        if not self.active:
            return
        if self.zone is None or not Path(self.zone).exists():
            raise FileNotFoundError(
                "gain_lose.enabled requires gain_lose.zone (the porous body, a "
                f"polygon layer); not found: {self.zone}"
            )
        if self.discharge is not None and self.discharge < 0:
            raise ValueError("gain_lose.discharge is the TOTAL exchange and must be "
                             f"positive (got {self.discharge})")
        if self.patch_drain and self.implementation != "fortran":
            raise ValueError(
                "gain_lose.patch_drain needs gain_lose.mode: fortran - the drain "
                "is a depth-limited withdrawal only the generated USER_RAIN routine "
                f"can apply (implementation is {self.implementation!r})"
            )
        if self.water_table not in ("off", "phreatic"):
            raise ValueError("gain_lose.water_table must be 'off' or 'phreatic', "
                             f"got {self.water_table!r}")
        if self.water_table != "off" and self.implementation != "fortran":
            raise ValueError(
                "gain_lose.water_table: phreatic needs gain_lose.mode: fortran - "
                "the table is the drain's taper floor inside the generated USER_RAIN "
                f"routine (implementation is {self.implementation!r})"
            )
        # last, because it is the least structural: with faces: lines the int-* lines'
        # own flow column can still supply the magnitude, so this only binds when the
        # faces come from the water table and there is nothing else to size them with
        if (self.faces == "water-table" and self.discharge is None
                and self.conductivity is None):
            raise ValueError(
                "gain_lose needs a magnitude: set `conductivity` (kf, the physical "
                "and calibratable route - see the reference in the config comment) "
                "or `discharge` (a measured total). With faces: lines the int-* "
                "lines' own flow column can supply it instead."
            )
        if self.water_table_levels is not None:
            unknown = set(self.water_table_levels) - {"losing", "gaining"}
            if unknown:
                raise ValueError(
                    "gain_lose.water_table_levels keys must be 'losing' and/or "
                    f"'gaining', got {sorted(unknown)}"
                )


#: Deprecated alias - the block was called ``Percolation`` while the feature lived in
#: the isar-2025 case. Kept so existing imports and case scripts keep working.
Percolation = GainLose


@dataclass
class Drying:
    """Removal of water too thin to be surface flow (a generated USER_RAIN term).

    On a coarse bed, water thinner than the grain roughness is not flowing over the
    bed - it is standing *within* it, and physically it drains into the substrate. A
    2D model has no substrate, so that water stays put and paints a wetted area far
    larger than the reach actually has: on isar-2025 the sub-centimetre band covered
    1503 m2 (13 % of the wetted area) while holding 4.4 m3 (0.16 % of the volume), at
    a mean speed of 0.000 m/s.

    TELEMAC offers no keyword for this. ``H CLIPPING`` + ``MINIMUM VALUE OF DEPTH``
    do the opposite - the dico states the truncation "is equivalent to adding mass" -
    and are marked "not fully implemented". So the withdrawal is generated into the
    same ``USER_RAIN`` routine the percolation exchange uses.

    The extracted water is **reinjected at the gaining line** together with the
    percolation water, which keeps the domain mass-exact. That matters for more than
    tidiness: a net domain sink S makes the steady-state boundary budget read
    ``|Q_in| - |Q_out| = S``, so a permanent sink would put a floor under the
    relative flux imbalance (0.0044 m3/s against 2.4 m3/s is 1.8e-3, above the 1e-3
    hydraulic tolerance) and no hotstart case would ever be written.
    """

    film_infiltration: bool = False
    # A node is treated as film when it is BOTH shallower than film_depth and slower
    # than film_velocity. The velocity gate is what keeps the term off the active
    # wet/dry margin, where the flow genuinely delivers water.
    film_depth: float = 0.01       # [m] below this depth the water may be film
    film_velocity: float = 0.005   # [m/s] ... and below this speed it is film
    # [m/s] withdrawal rate applied to film nodes, capped by the same
    # half-the-available-water-per-step limiter as the percolation sink, so it can
    # never dry a cell. 1e-5 m/s clears a 5 mm film in ~500 s.
    film_rate: float = 1.0e-5

    def validate(self, percolation=None) -> None:
        if not self.film_infiltration:
            return
        if self.film_depth <= 0 or self.film_velocity <= 0 or self.film_rate <= 0:
            raise ValueError(
                "drying.film_depth, film_velocity and film_rate must all be positive "
                "when drying.film_infiltration is on"
            )
        if percolation is not None and not (
                percolation.active and percolation.implementation == "fortran"):
            raise ValueError(
                "drying.film_infiltration currently needs a gain-lose reach in "
                "fortran mode. "
                "The term is generated into the same USER_RAIN routine, and the water "
                "it withdraws is reinjected at the percolation gaining line so the "
                "domain stays mass-exact - without a gaining line there is nowhere "
                "for it to go, and a net sink would put a floor under the boundary "
                f"flux imbalance (gain_lose is {percolation.implementation!r}, "
                f"active={percolation.active})"
            )


@dataclass
class GroundTruth:
    """Calibration ground truth: a tidy measurements table or raw sources to compile.

    Provide either ``measurements`` (a user-authored tidy multi-tab table) or
    ``sources`` (raw sources axqua compiles into that table). When ``sources``
    are given, ``measurements`` (if set) is the compiled artifact's output path.
    """

    measurements: Path | None = None     # tidy multi-tab ground-truth table (xlsx/csv)
    sources: list[GroundTruthSource] = field(default_factory=list)  # raw sources to compile
    targets: CalibrationTargets | None = None  # filled calibration-target-data.xlsx

    #: How well the survey's HORIZONTAL coordinates are known. A calibration reads
    #: the model at the measurement's coordinates, so a position error is charged
    #: to the model - or to whichever parameter happens to absorb it. Naming the
    #: survey's GNSS solution quality (``rtk-fixed`` / ``rtk-float`` / ``dgps`` /
    #: ``standalone``) turns that into an error bar instead. Leave unset and
    #: nothing changes; the default is no positional uncertainty at all.
    position_quality: str | None = None

    #: Explicit horizontal sigma [m], winning over ``position_quality`` - for a
    #: survey whose real accuracy is known rather than assumed.
    position_sigma: float | None = None

    def problems(self) -> list[str]:
        """Return ground-truth input problems as messages (empty when all OK).

        Ground truth feeds only the *calibration / HydroBayesCal* setup (pipeline
        stage 5), never the TELEMAC model build itself, so a missing or mismatched
        source must NOT abort the build. Callers treat these as warnings: the model
        setup still completes and only the HydroBayesCal setup is skipped.
        """
        issues: list[str] = []
        # measurements is a user-authored tidy table only when no raw sources /
        # targets are given (otherwise it is the artifact compiled from them).
        if self.measurements is not None and not self.sources \
                and self.targets is None \
                and not Path(self.measurements).exists():
            issues.append(
                f"ground_truth.measurements set but not found: {self.measurements}"
            )
        for src in self.sources:
            for field_name in ("values", "positions"):
                p = getattr(src, field_name)
                if p is not None and not Path(p).exists():
                    issues.append(
                        f"ground_truth source '{src.category}' {field_name} not found: {p}"
                    )
        if self.targets is not None:
            for field_name in ("file", "hydraulics_positions", "sediment_positions"):
                p = getattr(self.targets, field_name)
                if p is not None and not Path(p).exists():
                    issues.append(
                        f"ground_truth.targets.{field_name} set but not found: {p}"
                    )
        return issues


@dataclass
class MeshConfig:
    """gmsh meshing controls.

    Two strategies, chosen automatically:

    * **Anisotropic, flow-aligned** (preferred) - when ``geodata.mesh_zones`` and
      ``geodata.channel_centerline`` are given. Each mesh-zone polygon is classified
      by its ``Zone Name`` (substring, case-insensitive) into one of three types and
      sized by its own ``Max Edge Length (m)`` field (``zone_size_field``; the
      ``*_size`` values below are only fallbacks when that field is absent/blank):
      ``channel`` zones get triangles elongated along the centerline (cross-channel
      edge = the zone's max edge length, stretched by ``channel_anisotropy`` along
      the flow); ``floodplain`` zones get near-equilateral triangles of the zone's
      edge length; ``refinement`` zones get near-equilateral triangles at their
      (typically smaller) edge length for **local refinement**. The size grows
      between zones at ``growth_ratio`` per element. Where zones overlap the finest
      intent wins (refinement > channel > floodplain). Implemented with a
      metric-tensor background mesh and gmsh's BAMG algorithm.
    * **Isotropic fallback** - ``default_size`` everywhere, refined to
      ``breakline_size`` along breaklines and per-MATID via ``region_sizes``.

    ``region_sizes`` maps a MATID (as int) to a target maximum element edge
    length (m); it mirrors the 'max_area' intent of region-pts-table.txt but in
    edge-length terms used by gmsh size fields.
    """

    # global multiplier on EVERY target edge length below, including the per-zone
    # `Max Edge Length (m)` values read from the mesh_zones gpkg (which otherwise
    # silently override the *_size fallbacks). The mesh-convergence study varies
    # this to coarsen/refine the whole sizing field uniformly.
    size_scale: float = 1.0
    # size_scale of the horizontal mesh of the TELEMAC-3D runs; None = the 2D mesh.
    # A 3D run costs far more per horizontal cell (the vertical dimension, and a time
    # step set by the layer thickness), so the 3D model often gets a coarser mesh;
    # it is built in its own folder (solvers.telemac.threed.three_d_case).
    size_scale_3d: float | None = None

    # anisotropic, flow-aligned strategy (channel/floodplain zones + centerline)
    channel_size: float = 0.5           # channel edge length (m); fallback if not in the gpkg
    floodplain_size: float = 1.5        # floodplain edge length (m); also the default outside zones
    refinement_size: float = 0.5        # 'refinement' zone edge length (m); fallback if not in the gpkg
    growth_ratio: float = 1.2           # max edge-size growth per element (channel->floodplain)
    channel_anisotropy: float = 4.0     # along-flow / cross-flow edge ratio in the channel
    max_aspect_ratio: float = 4.0       # hard cap on cell aspect ratio (gmsh Mesh.AnisoMax)
    zone_name_field: str = "Zone Name"  # attribute in mesh_zones naming each zone
    # per-polygon max edge length [m] in mesh_zones (overrides the *_size defaults
    # above); read with a decimal-comma-tolerant parser so a German-locale gpkg works
    zone_size_field: str = "Max Edge Length (m)"
    roughness_zone_field: str = "Zone ID"  # integer-id attribute in roughness_zones

    # quality-report thresholds (warnings only; channel anisotropy is exempt)
    min_angle_deg: float = 30.0         # warn if floodplain cells dip below this
    max_angle_deg: float = 90.0         # warn on obtuse floodplain cells above this
    max_area_jump: float = 0.20         # warn on adjacent-cell area jumps over this (20%)

    # isotropic fallback strategy
    default_size: float = 10.0          # background target edge length (m)
    breakline_size: float = 3.0         # refined size along breaklines (m)
    region_sizes: dict[int, float] = field(default_factory=dict)
    min_size: float = 0.5
    grow_rate: float = 1.3              # gmsh Mesh.MeshSizeFromCurvature growth
    algorithm: int = 5                 # gmsh 2D algo (5 = Delaunay)


@dataclass
class FrictionZone:
    """A bed-friction zone tied to a MATID, the calibration target for TELEMAC."""

    matid: int
    name: str
    law: int = 4                       # 4 = Manning
    coefficient: float = 0.03          # initial value; perturbed by HydroBayesCal


@dataclass
class Friction:
    default_law: int = 4               # Manning
    default_coefficient: float = 0.03
    # law for the .tbl rows derived from geodata.roughness_zones + roughness_table
    # (5 = NIKU, Nikuradse k_s in meters - matching the ks roughness values)
    roughness_law: int = 5
    # lateral (wall) boundary friction -> TELEMAC LAW OF FRICTION ON LATERAL
    # BOUNDARIES / ROUGHNESS COEFFICIENT OF BOUNDARIES (3 = Strickler, 4 = Manning)
    boundary_law: int = 4
    boundary_coefficient: float = 0.03
    zones: list[FrictionZone] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Friction":
        zones = [FrictionZone(**_only_known(FrictionZone, z)) for z in d.get("zones", [])]
        return cls(
            default_law=d.get("default_law", 4),
            default_coefficient=d.get("default_coefficient", 0.03),
            roughness_law=d.get("roughness_law", 5),
            boundary_law=d.get("boundary_law", 4),
            boundary_coefficient=d.get("boundary_coefficient", 0.03),
            zones=zones,
        )


@dataclass
class Hydrodynamics:
    """Telemac2d steering knobs and prescribed boundary values."""

    regime: str = "steady"             # steady | unsteady
    # initial / maximum step. With variable_timestep on, TELEMAC shrinks it to hold
    # DESIRED COURANT NUMBER, so this is only the conservative starting step (0.25 s
    # keeps the first transient stable on a dry/wetting bed); the Courant target drives
    # the marching step thereafter.
    time_step: float = 0.25
    n_time_steps: int = 15000          # caps a FIXED-step run; for the variable-step run see duration
    # total simulated time [s] for the steady (variable-timestep) march. When None it
    # falls back to n_time_steps * time_step. Set it explicitly so the simulated
    # duration is decoupled from the (small) CFL start step above.
    duration: float | None = None
    graphic_printout_period: int = 500
    listing_printout_period: int = 500
    # OPT-IN steady-state auto-stop (TELEMAC's STOP IF A STEADY STATE IS REACHED).
    # OFF by default because it is UNRELIABLE with the variable time step: TELEMAC's
    # steady.f compares two CONSECUTIVE TIME STEPS with an ABSOLUTE per-step threshold
    # (|H - H_prev| < stop_criteria etc.), and the CFL-driven dt is tiny, so during a
    # slow transient (e.g. a low-discharge reach still filling from a dry start) the
    # per-step change drops below 1.E-4 m long before the boundary fluxes balance -
    # halting the run far from steady state. Convergence is judged instead by the
    # boundary-flux balance (axqua.flux_convergence). Enable this only with a
    # FIXED time step (variable_timestep: false), where a per-step change is meaningful.
    # stop_criteria order is H ; (U,V) ; tracers (TELEMAC's steady.f; the dico's English
    # help listing (U,V) first is wrong) - absolute changes in m, m/s, tracer units.
    stop_if_steady: bool = False
    stop_criteria: str = "1.E-4;1.E-4;1.E-4"   # absolute per-step change: H; (U,V); tracers
    # let TELEMAC adapt the time step to the CFL condition (DESIRED COURANT NUMBER):
    # a fixed time_step on a fine channel mesh (sub-metre cells) is a CFL violation
    # that diverges; with this on, time_step is only the initial/maximum step.
    # 0.6 is a conservative, stable target on the fine channel mesh (matching the 3D
    # run); raise it toward ~0.9 to march to steady state in fewer steps, or raise
    # n_time_steps if a run has not converged within the budget.
    variable_timestep: bool = True
    # the target Courant number; unset, it is FE_COURANT (0.30) for the finite elements and
    # FV_COURANT (0.70) for the finite volumes (Hydrodynamics.courant, since 2026-12-14; it was
    # 0.30 for both). Raise it toward ~0.6-0.9 to reach steady state in fewer steps once a
    # case is known to be stable.
    desired_courant: float | None = None
    # discretization: the classic finite-element kernel is the DEFAULT - it supports
    # the k-epsilon / Spalart-Allmaras / Smagorinski turbulence closures auto-selected
    # by turbulence_model below (the solver/* and tidal-flats keywords then apply).
    # Set finite_volumes=True for the HLLC finite-volume kernel instead - robust for
    # transcritical wetting/drying flow on steep terrain. TELEMAC as released accepts
    # only turbulence model 1 (constant viscosity) there; with aXqua's changes, which its
    # installer applies by default, every model runs (steering.fv_turbulence). A new case
    # (axqua case new, the template) sets it true (the user's decision of 2026-12-11);
    # the default stays false, so a case that does not set it keeps finite elements.
    # finite_volume_scheme 5 = HLLC Riemann solver, fv_space_order 2 = 2nd-order (MUSCL).
    finite_volumes: bool = False
    finite_volume_scheme: int = 5      # 0 Roe, 1 kinetic, 3 Zokagoa, 4 Tchamen, 5 HLLC, 6 WAF
    fv_space_order: int = 2
    # 0.9 strongly damps free-surface wiggles over steep bed gradients (FE; TELEMAC
    # default 1.0). Lower values (e.g. 0.1) under-damp and let the surface oscillate
    # into divergence on the high-aspect channel mesh.
    free_surface_gradient_compat: float = 0.9
    # CONTROL OF LIMITS + LIMIT VALUES: clip H/U/V/T so a local spike cannot cascade
    # to NaN (a divergence guard). Config-driven so switching it off for a diagnosis
    # is reproducible instead of a hand-edit to the generated .cas (lost on rebuild).
    control_of_limits: bool = True
    # Relative boundary-flux imbalance accepted as "converged" by the steady-run
    # analysis (axqua.flux_convergence). 1e-3 is the right grade when the result
    # is read as discharge / water depth / velocity - it is far inside field
    # measurement uncertainty and inside the mesh-convergence tolerance. Tighten to
    # 1e-4 when the result seeds a HydroBayesCal hotstart fleet, where a residual
    # transient would be inherited by every perturbed run.
    flux_tolerance: float = 1.0e-3
    # Depth [m] at or below which a node is NOT counted as wetted by the
    # wetted-extent report (axqua.wetting). This is a REPORTING convention, not a
    # model change: on a bed with Nikuradse ks 0.05-0.5 m, water 5 mm deep sits inside
    # the grain roughness and is not surface flow at all. On isar-2025 the sub-cm band
    # covered 1503 m2 - 13 % of the wetted AREA - while holding 4.4 m3, i.e. 0.16 % of
    # the volume: negligible in any budget, dominant in any picture. Use the same
    # threshold when filtering the result in ParaView so the picture and the report
    # agree. To actually remove that water from the model, see the `drying` block.
    # Empty: 0.01 m, and 1 mm in a hydrology case, whose sheet flow is millimeters deep.
    wet_depth: float | None = None
    # FE advection robustness for the distributive velocity scheme (14):
    #   implicitation 0.80 -> more implicit (stable) depth/velocity update (TELEMAC
    #     default 0.55, which is too explicit for the wetting front here);
    #   discretizations_in_space "11;11" -> LINEAR elements for H and U,V, required so
    #     the distributive scheme 14 is not rejected ("DISTRIBUTIVE SCHEMES NOT
    #     IMPLEMENTED FOR QUASI-BULLE AND QUADRATIC ELEMENTS");
    #   advection_sub_iterations / max_advection_iterations -> non-linearity sub-cycles
    #     and the per-step advection solve budget that keep the scheme converging.
    implicitation: float = 0.80
    discretizations_in_space: str = "11;11"
    advection_sub_iterations: int = 2       # NUMBER OF SUB-ITERATIONS FOR NON-LINEARITIES
    max_advection_iterations: int = 100     # MAXIMUM NUMBER OF ITERATIONS FOR ADVECTION SCHEMES
    # keep H unclipped (H CLIPPING : NO) so the tidal-flat / negative-depth treatment,
    # not a hard clip, handles drying - clipping H injects mass and destabilizes the
    # wetting front. Set True only to hard-floor the depth as a last resort.
    h_clipping: bool = False
    # finite-element linear solver: 2 = preconditioned CG (robust where plain CG,
    # solver 1, stalls); preconditioning 2 = diagonal; solver_accuracy = tolerance.
    solver: int = 2
    preconditioning: int = 2
    solver_accuracy: float = 1.0e-5
    # turbulence-transport solver accuracy (ACCURACY OF K / EPSILON / SPALART-ALLMARAS):
    # TELEMAC's 1e-9 default is far tighter than the turbulence quantities need and is
    # unreachable within the 50-iteration cap while the dry-start domain is still
    # ill-conditioned - that is the transient "GRACJG: EXCEEDING MAXIMUM ITERATIONS 50"
    # warning. 1e-6 converges quickly (fewer iterations) with no loss of meaning.
    turbulence_solver_accuracy: float = 1.0e-6
    # solve budget for the k-epsilon step (MAXIMUM NUMBER OF ITERATIONS FOR K AND
    # EPSILON). TELEMAC's default 50 is too few while the dry-start domain is still
    # ill-conditioned; 120 lets the turbulence solve converge without relaxing accuracy.
    max_keps_iterations: int = 120
    # solver of the k-epsilon system (SOLVER FOR K-EPSILON MODEL). TELEMAC's default 1,
    # the conjugate gradient, needs a symmetric matrix, which the k-epsilon system with
    # its sources is not: on the pre-wetted Inn KB15 mesh it failed about three times
    # per time step, some with a NaN precision (785 failures in 300 s); GMRES (7) failed
    # 59 times, at a median precision of 4e-4, and never with a NaN.
    keps_solver: int = 7
    # depth [m] below which a generated user_fortran/corvis.f resets k and epsilon to
    # their floors and the viscosity to the molecular one (TELEMAC's own threshold for
    # the shear production of k). Without it, k grew without bound at dry nodes of the
    # pre-wetted Inn KB15 mesh and the run diverged after 26 s; 0 leaves it out.
    keps_shallow_depth: float = 0.02
    # the same routine keeps the turbulent length scale C_mu^0.75 k^1.5 / epsilon at most
    # this many flow depths by raising epsilon. The run starts with k = 0 and epsilon at
    # its floor, and in the start-up transient k grew far faster than epsilon (KB15,
    # mesh finer by 1.3: k 0.18 -> 482 m2/s2 in a second, viscosity 1e5 m2/s, diverged
    # after 10 s). In the steady flow the length is ~3 cm in 0.9 m: inactive. 0: off.
    keps_length_limit: float = 1.0
    # turbulence closure. "auto" (the default) picks k-epsilon (3) where the channel
    # cells are larger than the flow depth, and Smagorinski LES (4) with the turbulence
    # generated at the bed (a generated smagor.f in user_fortran/) where their filter
    # width is at most les_depth_ratio depths - see steering.select_turbulence_model.
    # A literal int or name (1 const-visc, 3 k-epsilon, 4 Smagorinski, 5 mixing length,
    # 6 Spalart-Allmaras) overrides the auto choice. Spalart-Allmaras is never chosen
    # automatically: in TELEMAC-2D it has no turbulence from the bed and suits a flume
    # no wider than ten depths, not a river. NOTE: the finite volumes of TELEMAC as
    # released accept ONLY model 1 (aXqua's changes to TELEMAC run every model).
    turbulence_model: int | str = "auto"
    # mean-flow velocity guess [m/s], used for the constant eddy viscosity of model 1.
    initial_velocity_guess: float = 1.0
    # representative flow depth [m] for the choice of the turbulence model; when None it
    # is the median wetted depth of the steady result, else the normal-flow depth of the
    # channel cross-sections at the case discharge (steering.flow_scale).
    turbulence_length_scale: float | None = None
    # Smagorinski LES is chosen once the filter width of the channel cells is at most
    # this many flow depths (eddies smaller than the depth are never resolved in 2D).
    les_depth_ratio: float = 1.0
    # coefficient alpha of the eddy viscosity alpha * u* * h that the turbulence
    # generated at the bed adds to the Smagorinski viscosity (kappa/6, the depth average
    # of the parabolic profile, as in TELEMAC's mixing-length model); 0 leaves out the
    # generated routine and runs TELEMAC's own Smagorinski model.
    les_bed_coefficient: float = 0.0667
    velocity_diffusivity: float | None = None   # eddy viscosity [m2/s]; auto from U for model 1
    extra_keywords: dict[str, Any] = field(default_factory=dict)  # raw .cas overrides

    @property
    def courant(self) -> float:
        """The ``DESIRED COURANT NUMBER`` of the runs: ``desired_courant`` where the case sets it, else :data:`FE_COURANT` for the finite elements and :data:`FV_COURANT` for the finite volumes."""
        if self.desired_courant is not None:
            return float(self.desired_courant)
        return FV_COURANT if self.finite_volumes else FE_COURANT


#: The Courant number of a finite-element run whose case sets none: a conservative target for
#: the wetting and drying of the steady march with k-epsilon on a fine channel mesh.
FE_COURANT = 0.30
#: The Courant number of a finite-volume run whose case sets none. The finite volumes are
#: explicit, so their time step is proportional to it; TELEMAC's user manual recommends 0.9 for
#: them (TELEMAC-2D, chapter 7), and 0.7 keeps a margin below that (the user, 2026-12-14). Inn
#: KB15, 16 processes: 0.0057 s at 0.3, 0.017 s at 0.9.
FV_COURANT = 0.70


def class_fractions(classes: list[dict]) -> list[float] | None:
    """The ``fraction`` of each sediment class as given, None where no class names one. Fractions that are no composition (one negative, or none above zero) raise, because GAIA would stop at them; the case check and the GAIA writer both ask this."""
    if not any("fraction" in c for c in classes):
        return None
    values = [float(c.get("fraction", 0.0) or 0.0) for c in classes]
    if any(v < 0 for v in values) or not sum(values) > 0:
        raise ValueError("morphodynamics.sediment_classes: the fractions must be "
                         f"zero or more and add up to more than zero, got {values}")
    return values


@dataclass
class Morphodynamics:
    """GAIA morphodynamic block - extension point, off by default in v1.

    Two transport modes, independently toggleable and combinable (a GAIA run may do
    bedload only, suspension only, or both):

    * ``bedload`` -> ``BED LOAD FOR ALL SANDS : YES`` with
      ``BED-LOAD TRANSPORT FORMULA FOR ALL SANDS : bedload_formula`` in the GAIA
      steering file (1 = Meyer-Peter & Mueller).
    * ``suspended_load`` -> ``SUSPENSION FOR ALL SANDS : YES``; GAIA then transports
      the suspended sediment classes as TELEMAC **tracers** (no manual NUMBER OF
      TRACERS on the hydro side - GAIA declares them through the coupling).

    When ``enabled`` the hydrodynamic ``.cas`` gets ``COUPLING WITH : 'GAIA'`` + ``GAIA STEERING FILE``. GAIA runs at every hydraulic step: TELEMAC v9.1.1 has no ``COUPLING PERIOD FOR GAIA``, so ``coupling_period`` is kept for old case files and ignored with a warning when it is not 1. The coupling is wired into **every** hydrodynamic run that can take it - the steady ``steady2d.cas`` and, most usefully for morphodynamics, the hydrograph-driven ``unsteady2d.cas`` and its 3D twin ``unsteady3d.cas`` (a flood wave is what actually reworks the bed), so the same GAIA steering file drives 2D and 3D bed evolution.

    Beyond the two transport switches, the block exposes the bed-process capacities a
    real river morphodynamic run needs, all mapped to verified GAIA keywords:

    * ``morphological_factor`` -> ``MORPHOLOGICAL FACTOR`` - scales the bed evolution
      per hydraulic step so a long morphological response can be reached within a
      shorter hydrograph (1.0 = no acceleration).
    * ``slope_effect`` / ``slope_formula`` / ``friction_angle`` -> ``SLOPE EFFECT`` +
      ``FORMULA FOR SLOPE EFFECT`` (1 = Koch & Flokstra) + ``FRICTION ANGLE OF THE
      SEDIMENT`` [deg] - the gravitational pull that steers bedload down transverse
      bed slopes (bank erosion, bar shaping).
    * ``secondary_currents`` / ``secondary_currents_alpha`` -> ``SECONDARY CURRENTS``
      + ``SECONDARY CURRENTS ALPHA COEFFICIENT`` - the spiral-flow deviation of
      bedload in bends (relevant for a meandering reach).
    * ``bed_layers`` / ``active_layer_thickness`` -> ``NUMBER OF LAYERS FOR INITIAL
      STRATIFICATION`` + ``ACTIVE LAYER THICKNESS`` [m] - the bed stratigraphy for
      graded sediment / hiding.
    * ``prescribed_solid_discharges`` -> ``PRESCRIBED SOLID DISCHARGES`` [m3/s], one
      value per liquid boundary in the driver's FRONT2 order (0 = no supply /
      free-outflow; ``None`` = GAIA's equilibrium sediment inflow).
    * ``sediment_type`` -> ``CLASSES TYPE OF SEDIMENT`` (``NCO`` non-cohesive /
      ``CO`` cohesive), ``mass_balance`` -> ``MASS-BALANCE`` (log the sediment
      budget), ``graphic_printouts`` -> the GAIA ``VARIABLES FOR GRAPHIC PRINTOUTS``.

    For a soil (the hydrology mode, written by its sediment transport wizard, :mod:`axqua.hydrology.sediment`) a class of ``sediment_classes`` may have its own ``type`` (``NCO``/``CO``, else ``sediment_type``) and ``fraction`` (``CLASSES INITIAL FRACTION``), and the block the layer of soil that can erode:

    * ``suspension_formula`` -> ``SUSPENSION TRANSPORT FORMULA FOR ALL SANDS`` (3 = van Rijn); ``None`` leaves GAIA's default.
    * ``layer_thickness`` -> ``LAYERS INITIAL THICKNESS`` [m], the erodible soil above a bed that does not erode (for a field, the plough layer).
    * ``mud_erosion_shear`` / ``partheniades`` / ``mud_concentration`` -> ``LAYERS CRITICAL EROSION SHEAR STRESS OF THE MUD`` [N/m2], ``LAYERS PARTHENIADES CONSTANT`` [kg/m2/s] and ``LAYERS MUD CONCENTRATION`` [g/l], the erosion of a cohesive soil after Partheniades.
    * ``equilibrium_inflow`` -> ``EQUILIBRIUM INFLOW CONCENTRATION``: the water of an inflow line brings the suspended sediment it can transport.
    * ``soil``: what the wizard was given, to start from when it is opened again.

    Fine sediment in a lake or a reservoir (a turbidity current, the unsteady TELEMAC-3D run with ``stratification``) is a cohesive class whose own keys may give

    * ``settling_velocity`` -> ``CLASSES SETTLING VELOCITIES`` [m/s], of the flocs where they settle faster than single grains; else GAIA computes it from the diameter (Stokes below 0.1 mm).
    * ``deposition_shear`` -> ``CLASSES CRITICAL SHEAR STRESS FOR MUD DEPOSITION`` [N/m2], the bed shear stress below which the mud settles; else GAIA's 1000, so that it settles everywhere.
    """

    enabled: bool = False
    bedload: bool = True                 # BED LOAD FOR ALL SANDS : YES
    suspended_load: bool = False         # SUSPENSION FOR ALL SANDS : YES (carried as tracers)
    bedload_formula: int = 1             # BED-LOAD TRANSPORT FORMULA (1 = Meyer-Peter & Mueller)
    coupling_period: int = 1             # ignored: TELEMAC has no COUPLING PERIOD FOR GAIA
    gaia_results_base: str = "rgaia"
    sediment_classes: list[dict[str, Any]] = field(default_factory=list)
    # --- bed-process capacities (all verified GAIA keywords; safe defaults) ---
    sediment_type: str = "NCO"           # CLASSES TYPE OF SEDIMENT (NCO non-cohesive / CO cohesive)
    morphological_factor: float = 1.0    # MORPHOLOGICAL FACTOR (bed-evolution acceleration)
    slope_effect: bool = True            # SLOPE EFFECT (transverse bed-slope pull on bedload)
    slope_formula: int = 1               # FORMULA FOR SLOPE EFFECT (1 = Koch & Flokstra)
    friction_angle: float = 40.0         # FRICTION ANGLE OF THE SEDIMENT [deg]
    secondary_currents: bool = False     # SECONDARY CURRENTS (spiral-flow bedload deviation in bends)
    secondary_currents_alpha: float = 1.0  # SECONDARY CURRENTS ALPHA COEFFICIENT
    bed_layers: int = 1                  # NUMBER OF LAYERS FOR INITIAL STRATIFICATION
    active_layer_thickness: float | None = None  # ACTIVE LAYER THICKNESS [m]; None -> GAIA default
    prescribed_solid_discharges: list[float] | None = None  # per liquid boundary (FRONT2 order)
    mass_balance: bool = True            # MASS-BALANCE (log the sediment budget)
    graphic_printouts: str | None = None  # GAIA VARIABLES FOR GRAPHIC PRINTOUTS; None -> default set
    # --- a soil (hydrology mode; see the docstring). None leaves GAIA's default ---
    suspension_formula: int | None = None   # SUSPENSION TRANSPORT FORMULA FOR ALL SANDS
    layer_thickness: float | None = None    # LAYERS INITIAL THICKNESS [m]
    mud_erosion_shear: float | None = None  # LAYERS CRITICAL EROSION SHEAR STRESS OF THE MUD [N/m2]
    partheniades: float | None = None       # LAYERS PARTHENIADES CONSTANT [kg/m2/s]
    mud_concentration: float | None = None  # LAYERS MUD CONCENTRATION [g/l]
    equilibrium_inflow: bool = False        # EQUILIBRIUM INFLOW CONCENTRATION
    soil: str | None = None                 # what the sediment wizard was given
    extra_keywords: dict[str, Any] = field(default_factory=dict)

    #: The class GAIA is given when the case lists none.
    DEFAULT_CLASS = {"diameter": 0.001, "density": 2650}

    @property
    def classes(self) -> list[dict]:
        """The sediment classes GAIA is given: ``sediment_classes``, else :data:`DEFAULT_CLASS`."""
        return self.sediment_classes or [dict(self.DEFAULT_CLASS)]

    def class_type(self, c: dict) -> str:
        """The type of class *c*: its own ``type``, else ``sediment_type``."""
        return c.get("type") or self.sediment_type

    def fractions(self) -> list[float] | None:
        """:func:`class_fractions` of the classes GAIA is given."""
        return class_fractions(self.classes)

    def validate(self) -> None:
        """What GAIA would stop at, named before a build: fractions of the classes that are no composition, and a type that is neither CO nor NCO (also ``sediment_type`` of the class GAIA is given when the case lists none)."""
        if not self.enabled:
            return
        for c in self.classes:
            kind = self.class_type(c)
            if kind not in ("CO", "NCO"):
                where = ("sediment_classes: the type of a class" if self.sediment_classes
                         else "sediment_type")
                raise ValueError(f"morphodynamics.{where} is CO or NCO, got {kind!r}")
            for key in ("settling_velocity", "deposition_shear"):
                if c.get(key) is not None and not float(c[key]) > 0:
                    raise ValueError(f"morphodynamics.sediment_classes: {key} of a class must be "
                                     f"larger than 0, got {c[key]!r}")
        self.fractions()

    @property
    def suspended_classes(self) -> int:
        """How many classes GAIA transports in suspension, which is how many tracers TELEMAC has: the cohesive classes always, the others with ``suspended_load``; 0 when off."""
        return len(self.tracer_names)

    @property
    def tracer_names(self) -> list[str]:
        """The names TELEMAC gives the suspended classes of GAIA, its tracers, in TELEMAC's order: class by class (``lecdon_telemac2d_gaia.f`` adds them in the order of the classes), a cohesive class as ``COH SEDIMENT<n>`` and, with ``suspended_load``, a non-cohesive one as ``NCOH SEDIMENT<n>``, each kind numbered on its own; empty when off."""
        if not self.enabled:
            return []
        names, counts = [], {"CO": 0, "NCO": 0}
        for c in self.classes:
            kind = self.class_type(c)
            if kind == "CO" or (kind == "NCO" and self.suspended_load):
                counts[kind] += 1
                names.append(f"{'COH' if kind == 'CO' else 'NCOH'} SEDIMENT{counts[kind]}")
        return names


@dataclass
class FineSediment:
    """Fine sediment transported by the flow over a bed which stays in place.

    The transport of one grain size in suspension, its settling onto the bed and its
    pick-up from the bed, computed in three dimensions. The bed elevation does not
    change: what the simulation returns is how much fine sediment the riverbed takes up
    or gives off, per bed area. That is the quantity to look at where fines move
    through a reach whose gravel bed stays where it is.

    A fact about the reach and the goal of the modeling, so it is not a block of one
    simulation program. Today the OpenFOAM backend computes it, with the solver
    ``sediDriftFoam2`` of Nils Reidar B. Olsen
    (:mod:`axqua.solvers.openfoam.sediment`), and ``morphodynamics`` stays the block
    of the coupled TELEMAC and GAIA simulation, where the bed moves.
    """

    # Simulate the fine sediment. The other settings of this block have no effect
    # while this is off.
    enabled: bool = False
    # Diameter of the grains [m]. The simulation carries one grain size.
    grain_size: float = 0.0002
    # Settling velocity of the grains in still water [m/s]. Leave empty to have it
    # computed from the grain size after Ferguson and Church (2004).
    fall_velocity: float | None = None
    # Sediment concentration of the water that enters the reach [kg/m3]. One number
    # for all inflow lines, or one per line, such as {inlet-1: 0.02, inlet-2: 0}.
    inflow_concentration: float | dict[str, float] = 0.0
    # What the bed gives back to the flow. suspended: the reference concentration of
    # van Rijn, for a bed that consists of the fine sediment. bedload: his bed load
    # formula. off: the bed only takes sediment up, as a gravel bed with open pores.
    pick_up: str = "suspended"
    # Roughness height with which the shear stress on the grains is computed [m].
    # Leave empty for the median roughness of the wetted bed.
    roughness: float | None = None
    # Thickness of the cells at the bed [m]. Leave empty for the smallest water depth
    # of the model divided by its number of layers.
    bottom_layer: float | None = None
    # Largest number of iterations of the steady simulation.
    iterations: int = 2000
    # Time over which the computed rates act [s]. Leave empty to get rates only.
    period: float | None = None
    # Thickness of the bed layer whose content of fines is reported [m].
    layer_thickness: float = 0.1
    # Share of pores between the coarse grains of that layer, before fines fill
    # them [-].
    porosity: float = 0.3
    # Share of fines in the dry mass of that layer at the start [-].
    initial_fraction: float = 0.0

    def validate(self) -> None:
        if not self.enabled:
            return
        if self.pick_up not in ("suspended", "bedload", "off"):
            raise ValueError("fine_sediment.pick_up must be 'suspended', 'bedload' or "
                             f"'off', got {self.pick_up!r}")
        positive = {"grain_size": self.grain_size, "layer_thickness": self.layer_thickness}
        for name in ("fall_velocity", "roughness", "bottom_layer", "period"):
            if getattr(self, name) is not None:
                positive[name] = getattr(self, name)
        for name, value in positive.items():
            if not float(value) > 0:
                raise ValueError(f"fine_sediment.{name} must be larger than 0, "
                                 f"got {value!r}")
        if self.grain_size > 0.002:
            # The formulas of the solver are those of van Rijn for sand; a larger grain
            # is no fine sediment and does not travel in suspension.
            raise ValueError(
                f"fine_sediment.grain_size is {self.grain_size:g} m. The grain size is "
                "given in meters and the simulation is made for sand and silt, up to "
                "0.002 m")
        if int(self.iterations) < 1:
            raise ValueError("fine_sediment.iterations must be at least 1")
        if not 0 < float(self.porosity) < 1:
            raise ValueError("fine_sediment.porosity is a share between 0 and 1, "
                             f"got {self.porosity!r}")
        if not 0 <= float(self.initial_fraction) < 1:
            raise ValueError("fine_sediment.initial_fraction is a share from 0 to less "
                             f"than 1, got {self.initial_fraction!r}")
        values = (self.inflow_concentration.values()
                  if isinstance(self.inflow_concentration, dict)
                  else [self.inflow_concentration])
        for value in values:
            if not isinstance(value, (int, float)) or isinstance(value, bool) \
                    or float(value) < 0:
                raise ValueError("fine_sediment.inflow_concentration is a mass per "
                                 f"volume of water in kg/m3 and cannot be {value!r}")
            if float(value) > 100:
                # 100 kg/m3 is 4 % of the volume: no river carries that in suspension,
                # and the usual slip is a value in mg/l
                raise ValueError(
                    f"fine_sediment.inflow_concentration is {value:g} kg/m3, which is "
                    "more than a river transports. The unit is kg/m3: 20 mg/l are 0.02")




@dataclass
class RunoffRecord:
    """The runoff measured at one outflow line of a catchment during the storm of the case, for a calibration (:mod:`axqua.hydrology.calibration`): a hydrograph (``values``), or the volume of the whole event (``volume``), as a tank collects it."""

    #: The outflow line the station gauges: its name in the liquid-boundary layer, else ``outflow line <n>`` in the order of the layer. A gauge on a part of a field edge needs that part as an outflow line of its own.
    line: str = ""
    #: Table of time and discharge (CSV or Excel). Times are seconds from the start of the rain series, or dates when the rain series is dated.
    values: Path | None = None
    #: Unit of the discharges in ``values``: ``m3/s`` or ``l/s``.
    units: str = "m3/s"
    #: Hours added to the dates of ``values`` to get the clock of the rain series, for example -1 for a gauge in Central European Time and rain in UTC.
    clock_offset: float = 0.0
    #: Runoff volume of the event [m3], where no hydrograph was recorded.
    volume: float | None = None
    #: Error of the measurement as a share of the value. 0.1 is an assumption; the figure of the gauge is better.
    error: float = 0.1
    #: Suspended sediment that left through the line during the event [kg], for the calibration of the sediment.
    sediment_yield: float | None = None
    #: Or a table of time and suspended sediment concentration [g/l] of samples taken during the event; with ``values`` it gives the yield. Times as in ``values``.
    concentrations: Path | None = None
    #: Error of the sediment yield as a share of the value. 0.2 is an assumption.
    sediment_error: float = 0.2

    def problems(self) -> list[str]:
        out = []
        name = self.line or "a runoff record"
        if not str(self.line).strip():
            out.append("a runoff record names no outflow line")
        if (self.values is None) == (self.volume is None):
            out.append(f"{name}: give either a table of the discharge (values) or the volume of the event")
        if self.values is not None and not Path(self.values).is_file():
            out.append(f"{name}: the table {self.values} does not exist")
        if self.units not in ("m3/s", "l/s"):
            out.append(f"{name}: the units are m3/s or l/s, not {self.units!r}")
        if self.volume is not None and not float(self.volume) > 0.0:
            out.append(f"{name}: a runoff volume of {self.volume:g} m3 calibrates nothing")
        for what, share in (("error", self.error), ("sediment_error", self.sediment_error)):
            if not 0.0 < float(share) < 1.0:
                out.append(f"{name}: {what} is a share between 0 and 1, not {share:g}")
        if self.sediment_yield is not None and not float(self.sediment_yield) > 0.0:
            out.append(f"{name}: a sediment yield of {self.sediment_yield:g} kg calibrates nothing")
        if self.concentrations is not None:
            if not Path(self.concentrations).is_file():
                out.append(f"{name}: the table {self.concentrations} does not exist")
            if self.values is None:
                out.append(f"{name}: the concentrations need the discharge (values) to give a sediment yield")
            if self.sediment_yield is not None:
                out.append(f"{name}: give either the sediment yield or the concentrations")
        return out


@dataclass
class Hydrology:
    """Rainfall-runoff over a catchment with TELEMAC-2D: the hydrology mode.

    Rain falls on every node, part of it infiltrates after Green-Ampt, part of the surface water evaporates, and the rest runs off to the outlet. The outline of the case is the drainage divide, a solid wall by definition, and the outflow lines of ``boundaries.liquid_boundaries`` are where water leaves; inflow lines are optional and bring in the hydrographs of catchments upstream that are not in the model.

    The mode changes the mesh too: triangles of near-equal sides everywhere, sized by the mesh zones, with no channel centerline (see :mod:`axqua.solvers.telemac.mesh`). TELEMAC only; the infiltration routine is generated by aXqua (:mod:`axqua.solvers.telemac.greenampt`).
    """

    # Hydrology mode: simulate rainfall-runoff over the catchment (TELEMAC only). The
    # other settings of this block have no effect while this is off.
    enabled: bool = False
    # ---- rain ----
    # Rain series: a table of time and rain, or the file the data wizard writes
    # (start_s, end_s, rain_mm_h). The model's time zero is the start of the series.
    rainfall: Path | None = None
    # mm/h: the values are intensities. mm: they are depths per interval.
    rainfall_units: str = "mm/h"
    # Whether a time stamp is the start or the end of its interval. Weather services
    # stamp the end (the rain of 12:00 to 13:00 is reported at 13:00).
    rainfall_stamp: str = "end"
    # Date and time of the model's time zero, for a dated series (ISO, e.g.
    # 2024-06-02T14:00). Leave empty to start at the first interval.
    rainfall_start: str | None = None
    # ---- infiltration ----
    # green-ampt: infiltration after Green-Ampt. none: no infiltration (Ks = 0).
    infiltration: str = "green-ampt"
    # Solution of Green-Ampt. sadeghi: de Vos et al. (2024), the explicit solution of
    # Sadeghi et al. with Chu's ponding time; ponded water infiltrates after the rain.
    # exact: Ks (1 + a/F) on the infiltrated depth. travert: TELEMAC's own equations.
    green_ampt: str = "sadeghi"
    # A node also ponds when water from upslope stands on it deeper than runon_depth,
    # not only when the rain exceeds its capacity (an extension of de Vos et al.).
    ponding_by_runon: bool = True
    runon_depth: float = 0.001
    # Polygons of the soil zones, with a zone number per polygon. Leave empty for one
    # soil over the whole catchment.
    soil_zones: Path | None = None
    soil_zone_field: str = "Zone ID"
    # Table of the soil zones: zone_id, texture, ks_mm_h, suction_m, theta_s,
    # theta_i. What a row leaves empty comes from its texture (Rawls et al., 1983).
    # With sediment transport, optional columns say what each zone can lose to
    # erosion: sand, silt, clay [%] (or fraction_1, fraction_2, ... per sediment
    # class), layer_thickness [m], mud_erosion_shear [N/m2], partheniades
    # [kg/m2/s] and mud_concentration [kg/m3] (axqua.hydrology.bed).
    soil_table: Path | None = None
    # One texture class for the whole catchment when there is no soil table, e.g.
    # loam or sandy loam (Rawls et al., 1983).
    soil_texture: str | None = None
    # Volumetric water content at the start of the event [-], for zones without
    # their own theta_i, e.g. the ERA5-Land soil moisture the data wizard fetches.
    initial_water_content: float | None = None
    # Effective saturation at the start [-] where no water content is given: 0 is a
    # dry soil, 1 a saturated one.
    initial_saturation: float = 0.3
    # Polygons of sealed surfaces (roofs, roads): no infiltration there.
    sealed_surfaces: Path | None = None
    # ---- wind and sun ----
    # Weather series: a table of time and any of wind_speed_10m, wind_direction_10m
    # (direction the wind comes from), shortwave_radiation, temperature,
    # relative_humidity, et0 (mm/h), evaporation (mm/h).
    weather: Path | None = None
    # Apply the wind of the weather series (TELEMAC's wind stress).
    wind: bool = False
    # Wind drag coefficient: flather or wu (depend on the wind speed), or constant.
    wind_formula: str = "flather"
    # TELEMAC applies no wind where the water is shallower than this [m].
    wind_threshold_depth: float = 1.0
    # Evaporation of surface water. none, et0 (the et0 column times open_water_factor),
    # penman (FAO-56 Penman-Monteith from radiation, temperature, humidity and wind),
    # or series (the evaporation column as it is).
    evaporation: str = "none"
    # Evaporation of open water as a multiple of ET0 (FAO-56: 1.05 for water less
    # than 2 m deep).
    open_water_factor: float = 1.05
    # ---- outlet and run ----
    # Condition of the outflow lines. normal_depth: TELEMAC's stage-discharge curve Z(Q), from boundaries.stage_discharge or from the normal flow through the section of each outflow line. free: depth and velocity have no gradient, which holds only where the flow leaves supercritical (steep, smooth outlets); a slower outlet fills up into a pond. elevation: the fixed level boundaries.prescribed_elevation, e.g. of a lake the catchment drains into. overfall: the terrain falls away beyond the outflow lines (the lower edge of a field, a terrace, a bank), so no level is held there: water leaves at critical flow at most and none comes back.
    outlet_condition: str = "normal_depth"
    # Bed slope at the outlet for normal_depth [-]. Leave empty to take it from the
    # terrain model upstream of the outflow line.
    outlet_slope: float | None = None
    # Simulated time after the last rain [s], for the runoff to drain.
    drain_time: float = 3600.0
    # Interval of the result maps [s].
    printout_period: float = 300.0
    # Numerical kernel of the hydrology run. finite-volumes: TELEMAC's HLLC scheme
    # with the hydrostatic reconstruction of Chen and Noelle, made for water that is
    # shallower than the steps of the bed between nodes. finite-elements: the
    # numerics of hydrodynamics; thin films drain slower and the outlet is fragile.
    kernel: str = "finite-volumes"
    # ---- measured runoff ----
    # The runoff measured at the outflow lines during the storm of the case, which a
    # calibration compares with the model: a list of {line, values, units,
    # clock_offset, volume, error, sediment_yield, concentrations, sediment_error}.
    runoff_records: list[RunoffRecord] = field(default_factory=list)
    # The case file whose calibration gave this case its soil and roughness, in a case
    # for another storm (axqua hydrology storm). For the reports only.
    calibrated_with: str | None = None

    def validate(self) -> None:
        if not self.enabled:
            return
        choices = {"rainfall_units": ("mm/h", "mm"), "rainfall_stamp": ("start", "end"),
                   "infiltration": ("green-ampt", "none"),
                   "green_ampt": ("sadeghi", "exact", "travert"),
                   "wind_formula": ("flather", "wu", "constant"),
                   "evaporation": ("none", "et0", "penman", "series"),
                   "outlet_condition": HYDROLOGY_OUTLETS,
                   "kernel": ("finite-volumes", "finite-elements")}
        for name, allowed in choices.items():
            if getattr(self, name) not in allowed:
                raise ValueError(f"hydrology.{name} must be one of {allowed}, got "
                                 f"{getattr(self, name)!r}")
        if self.rainfall is None:
            raise ValueError("hydrology.rainfall is needed: the rain series that "
                             "drives the catchment")
        for name in ("rainfall", "soil_zones", "soil_table", "sealed_surfaces",
                     "weather"):
            path = getattr(self, name)
            if path is not None and not Path(path).exists():
                raise FileNotFoundError(f"hydrology.{name} set but not found: {path}")
        if self.infiltration == "green-ampt" and self.soil_table is None \
                and not self.soil_texture:
            raise ValueError("hydrology needs a soil for Green-Ampt: "
                             "hydrology.soil_table or hydrology.soil_texture")
        if (self.wind or self.evaporation != "none") and self.weather is None:
            raise ValueError("hydrology.weather is needed for wind and evaporation")
        if self.initial_water_content is not None \
                and not 0.0 <= float(self.initial_water_content) < 0.6:
            raise ValueError("hydrology.initial_water_content is a volumetric share "
                             f"from 0 to 0.6, got {self.initial_water_content!r}")
        if not 0.0 <= float(self.initial_saturation) <= 1.0:
            raise ValueError("hydrology.initial_saturation is between 0 and 1, got "
                             f"{self.initial_saturation!r}")
        positive = {"drain_time": self.drain_time, "printout_period": self.printout_period,
                    "open_water_factor": self.open_water_factor,
                    "wind_threshold_depth": self.wind_threshold_depth}
        if self.outlet_slope is not None:
            positive["outlet_slope"] = self.outlet_slope
        for name, value in positive.items():
            if not float(value) > 0.0:
                raise ValueError(f"hydrology.{name} must be larger than 0, got {value!r}")
        if float(self.runon_depth) < 0.0:
            raise ValueError("hydrology.runon_depth cannot be negative")


#: What a calibration of the water temperature can vary (``heat.calibrate``).
HEAT_PARAMETERS = ("wind_factor", "bed_diffusivity", "groundwater_temperature")


@dataclass
class Heat:
    """Water temperature in the unsteady TELEMAC-2D run: a tracer with the heat exchange of :mod:`axqua.heat`.

    The unsteady run transports the temperature from the inflow lines (a temperature column per line in ``boundaries.inflow``) through the reach and exchanges heat with the sun, the sky, the air and the bed. The steady run is not affected: it gives the flow the unsteady run starts from.
    """

    # Simulate the water temperature in the unsteady run (TELEMAC-2D only).
    enabled: bool = False
    # ---- weather ----
    # Weather series: a table of time, air temperature [deg C], relative humidity [%] or
    # vapor pressure [hPa], and global radiation [W/m2]; wind [m/s], air pressure [hPa]
    # and cloud cover are used where the table has them.
    weather: Path | None = None
    # Offset of the clock of the weather table from UTC [h], e.g. 0 for MeteoSwiss and
    # the DWD, 1 for CET.
    weather_utc_offset: float = 0.0
    # Offset of the clock of the hydrograph table (boundaries.inflow) from UTC [h].
    inflow_utc_offset: float = 0.0
    # Height above the ground at which the wind was measured [m].
    wind_height: float = 10.0
    # ---- surface ----
    # Share of the solar radiation the water surface reflects [-].
    albedo: float = 0.06
    # Emissivity of the water surface [-].
    emissivity: float = 0.97
    # Factor on the wind function of evaporation and sensible heat (Shuttleworth 1993)
    # [-]; a calibration parameter.
    wind_factor: float = 1.0
    # Water shallower than this exchanges heat as if it were this deep [m], which keeps
    # thin films from boiling or freezing.
    min_depth: float = 0.05
    # ---- shade ----
    # Surface model with vegetation and buildings, in the reference system of the case.
    # Leave empty for a reach without shade.
    surface_model: Path | None = None
    # How far from a node something can shade it [m].
    shade_distance: float = 300.0
    # Cell size the surface model is read at [m]. A coarser cell keeps its highest value.
    shade_resolution: float = 1.0
    # Number of directions of the horizon around a node.
    shade_sectors: int = 36
    # ---- three dimensions ----
    # Share of the sunlight that the water absorbs at its surface; the rest reaches
    # deeper water. A 2D simulation heats the whole depth evenly and does not use it.
    surface_light_share: float = 0.4
    # How fast the light fades with the depth [1/m]: 0.2 in clear lakes, approximately 1
    # in rivers and 3 and more in turbid water. 1.7 divided by the Secchi depth is a
    # good estimate.
    light_extinction: float = 1.0
    # Water temperature over the depth at the start:
    # a table of elevation [m a.s.l.] and temperature [deg C]. Leave empty for the same
    # temperature everywhere (initial_temperature).
    start_profile: Path | None = None
    # Let the wind of the weather table drive the water. The table needs the direction the wind comes from.
    wind_currents: bool = True
    # The wind drives water that is deeper than this [m].
    wind_min_depth: float = 1.0
    # ---- bed and groundwater ----
    # Exchange heat with a layer of sediment (Zhang and Johnson 2016).
    bed_exchange: bool = False
    # Thickness of the layer [m].
    bed_thickness: float = 0.1
    # Bulk density of the layer [kg/m3].
    bed_density: float = 1600.0
    # Specific heat of the layer [J/kg/K].
    bed_heat_capacity: float = 1673.0
    # Thermal diffusivity of the layer [m2/s]; a calibration parameter.
    bed_diffusivity: float = 5.0e-7
    # Temperature below the layer [deg C]. Leave empty for a layer that only exchanges
    # heat with the water.
    bed_deep_temperature: float | None = None
    # Temperature of the layer at the start [deg C]. Leave empty for that of the water.
    bed_initial_temperature: float | None = None
    # Temperature of the water that a porous body (gain_lose) returns to the surface
    # [deg C]. Needed where the case models that exchange, unless it follows the river.
    groundwater_temperature: float | None = None
    # Let the returning water have the temperature of the river: the mean of the inflow
    # temperatures (weighted by discharge) over the last groundwater_window hours. It then
    # changes with the season and needs no calibration; groundwater_temperature is not used.
    groundwater_from_river: bool = False
    # Hours over which the returning water takes the mean of the river temperature [h].
    groundwater_window: float = 24.0
    # ---- run ----
    # Water temperature at the start [deg C]. Leave empty for the mean of the inflows.
    initial_temperature: float | None = None
    # Time step of the forcing file [s].
    forcing_step: float = 600.0
    # ---- measurements and calibration ----
    # Hours after the start from which the run takes the mean, the highest and the lowest
    # water temperature of every node (until its end). Leave empty for a run without them;
    # a calibration of the temperature needs them.
    statistics_from: float | None = None
    # Measured water temperatures: a table of id, time and temperature [deg C], several
    # rows per time (sensors at two heights) are averaged. The layers in 3D compare every
    # sensor at its height above the bed [m] where the table has a column height.
    observations: Path | None = None
    # Positions of the loggers: a point layer or a table of id, x and y.
    observation_points: Path | None = None
    # Offset of the clock of the measurements from UTC [h].
    observations_utc_offset: float = 0.0
    # Error of a measured temperature [deg C], as a standard deviation.
    observation_error: float = 0.5
    # What the model cannot reproduce with any parameter set [deg C], as a standard
    # deviation, combined with observation_error into the error of every target. The
    # initial design reports the value at which its best set misses the targets by
    # exactly the combined error.
    model_error: float = 0.0
    # Size of the prior sample of the temperature calibration: random parameter sets
    # the surrogate is evaluated on, of which the posterior is the accepted part. A
    # small error accepts few of them; the surrogate is cheap, so the default is large.
    prior_samples: int = 50_000
    # What a calibration of the temperature varies, with the smallest and the largest
    # value: wind_factor, bed_diffusivity, groundwater_temperature.
    calibrate: dict[str, list[float]] = field(default_factory=dict)
    # Parameter sets one run of the initial design carries, each as a temperature of its
    # own in the same flow; 1 runs every set alone.
    sets_per_run: int = 32

    @property
    def bed(self) -> tuple[float, float, float, float] | None:
        """Thickness, density, specific heat and diffusivity of the sediment layer, or None."""
        if not self.bed_exchange:
            return None
        return (float(self.bed_thickness), float(self.bed_density),
                float(self.bed_heat_capacity), float(self.bed_diffusivity))

    def _validate_calibration(self) -> None:
        """The measurements and the ranges of a calibration of the temperature."""
        if self.statistics_from is not None and float(self.statistics_from) < 0.0:
            raise ValueError("heat.statistics_from is a number of hours after the start, got "
                             f"{self.statistics_from!r}")
        if float(self.observation_error) <= 0.0:
            raise ValueError("heat.observation_error must be larger than 0, got "
                             f"{self.observation_error!r}")
        if float(self.model_error) < 0.0:
            raise ValueError("heat.model_error cannot be negative, got "
                             f"{self.model_error!r}")
        if int(self.prior_samples) < 1000:
            raise ValueError("heat.prior_samples is at least 1000, got "
                             f"{self.prior_samples!r}")
        if not 1 <= int(self.sets_per_run) <= 64:
            raise ValueError("heat.sets_per_run is a number of parameter sets from 1 to 64, got "
                             f"{self.sets_per_run!r}")
        for name, limits in self.calibrate.items():
            if name not in HEAT_PARAMETERS:
                raise ValueError(f"heat.calibrate: unknown parameter {name!r}; it can vary "
                                 + ", ".join(HEAT_PARAMETERS))
            if len(limits) != 2 or not float(limits[0]) < float(limits[1]):
                raise ValueError(f"heat.calibrate.{name} is the smallest and the largest "
                                 f"value, got {limits!r}")
            if name == "bed_diffusivity" and not self.bed_exchange:
                raise ValueError("heat.calibrate.bed_diffusivity needs heat.bed_exchange")
            if name in ("wind_factor", "bed_diffusivity") and float(limits[0]) < 0.0:
                raise ValueError(f"heat.calibrate.{name} cannot be negative")
            if name == "groundwater_temperature" and self.groundwater_from_river:
                raise ValueError("heat.calibrate.groundwater_temperature cannot be varied "
                                 "while heat.groundwater_from_river takes the temperature of "
                                 "the returning water from the river")

    def validate(self) -> None:
        if not self.enabled:
            return
        if self.weather is None:
            raise ValueError("heat.weather is needed: the weather series that drives the "
                             "heat exchange")
        self._validate_calibration()
        self.validate_values()

    def validate_values(self) -> None:
        """The files and the numbers, which the simulations in three dimensions use also where the 2D simulation (:attr:`enabled`) is off."""
        for name in ("weather", "surface_model", "observations", "observation_points",
                     "start_profile"):
            path = getattr(self, name)
            if path is not None and not Path(path).exists():
                raise FileNotFoundError(f"heat.{name} set but not found: {path}")
        for name in ("albedo", "emissivity", "surface_light_share"):
            if not 0.0 <= float(getattr(self, name)) <= 1.0:
                raise ValueError(f"heat.{name} is a share from 0 to 1, got "
                                 f"{getattr(self, name)!r}")
        for name in ("wind_height", "min_depth", "shade_distance", "shade_resolution",
                     "bed_thickness", "bed_density", "bed_heat_capacity", "bed_diffusivity",
                     "forcing_step", "groundwater_window", "light_extinction",
                     "wind_min_depth"):
            if not float(getattr(self, name)) > 0.0:
                raise ValueError(f"heat.{name} must be larger than 0, got "
                                 f"{getattr(self, name)!r}")
        if float(self.wind_factor) < 0.0:
            raise ValueError("heat.wind_factor cannot be negative")
        if int(self.shade_sectors) < 8:
            raise ValueError("heat.shade_sectors must be at least 8")



@dataclass
class Stratification:
    """Layers of different temperature in a lake or a reservoir: the unsteady TELEMAC-3D run with the temperature as a property that acts on the flow.

    Warm water is lighter than cold water and stays above it. The run (:mod:`axqua.solvers.telemac.layers`) takes the discharge and the temperature of the inflow lines from ``boundaries.inflow`` and the weather, the light in the water and the shade from the block ``heat``, whether or not ``heat.enabled`` simulates the temperature in two dimensions as well. Without ``heat.weather`` the water exchanges no heat with the air.
    """

    # Simulate the layers in the unsteady TELEMAC-3D run.
    enabled: bool = False
    # Number of planes of the mesh between the bed and the water surface.
    levels: int = 17
    # Time step [s]. Leave empty to let aXqua choose it from the mesh and the layers.
    time_step: float | None = None
    # Time between two results [s].
    write_interval: float = 3600.0

    def validate(self) -> None:
        if not self.enabled:
            return
        if not 5 <= int(self.levels) <= 60:
            raise ValueError("stratification.levels is a number of planes from 5 to 60, got "
                             f"{self.levels!r}")
        if not float(self.write_interval) > 0.0:
            raise ValueError("stratification.write_interval must be larger than 0, got "
                             f"{self.write_interval!r}")
        if self.time_step is not None and not float(self.time_step) > 0.0:
            raise ValueError("stratification.time_step must be larger than 0, got "
                             f"{self.time_step!r}")


@dataclass
class Ecohydraulics:
    """Habitat, stranding and swimming routes of fish (:mod:`axqua.ecohydraulics`), evaluated on the results of the model at several discharges."""

    # ---- habitat ----
    # Lifestages to evaluate: species/lifestage (brown trout/adult), or a species for all of its lifestages.
    # aXqua knows brown trout, grayling and nase; others come from fish_table.
    species: list[str] = field(default_factory=list)
    # Own habitat values: a CSV table with the columns species, lifestage, quantity (depth,
    # velocity or grain), value (m, m/s, mm) and suitability (0 to 1), or a Fish.xlsx of River Architect.
    fish_table: Path | None = None
    # How the suitabilities of depth, velocity and grain are combined: geometric mean, product or minimum.
    combine: str = "geometric mean"
    # A place counts as suitable from this suitability on.
    threshold: float = 0.5
    # Polygons that limit the evaluation, for example to the reach without the zones at the model boundaries.
    area: Path | None = None
    # Polygons with the grain size of the bed (column Grain size (mm)); it decides for spawning.
    grain_zones: Path | None = None
    # ---- discharges ----
    # Discharges [m3/s] to simulate (job discharge-series), each until it is steady.
    discharges: list[float] = field(default_factory=list)
    # Outflow water levels [m] at these discharges, in the same order, for a case that prescribes its
    # level. Empty: the level of the case is shifted along the rating curve aXqua derives.
    outflow_levels: list[float] = field(default_factory=list)
    # Low and high discharge [m3/s] of the natural flow regime, and of the present or planned one.
    reference_regime: list[float] = field(default_factory=list)
    present_regime: list[float] = field(default_factory=list)
    # Table of date and daily discharge [m3/s], and the season of the lifestages (MM-DD).
    flow_record: Path | None = None
    season_start: str = ""
    season_end: str = ""
    # ---- stranding ----
    # Depth [m] the fish needs to leave a place. 0.06 m is what River Architect takes for salmon fry (0.2 ft).
    stranding_depth: float = 0.06
    # Speed [m/s] it swims at most to leave it; faster water takes it along. 0.58 m/s is what Larrieu and
    # Pasternack (2021) take for juvenile Chinook salmon (1.9 ft/s). 0: the flow is not considered.
    stranding_speed: float = 0.58
    # The falling rate is evaluated below this depth [m] (0.2 in the Swiss guideline, less for larvae).
    rate_depth: float = 0.20
    # ---- swimming routes ----
    # The fish that has to pass: brown trout, grayling, nase, barbel, chub, bream, huchen or pike.
    fish: str = "brown trout"
    # Its body length [m], and the percentage of the fish of this length that have to pass (50, 75 or 95).
    fish_length: float = 0.30
    fish_share: int = 75
    # Depth [m] it needs to pass. Empty: 2.5 times its body height, at least 0.20 m.
    passage_depth: float | None = None
    # Fish region whose limits of depth and velocity are compared: upper trout region,
    # lower trout region, grayling region or barbel region.
    fish_region: str = ""
    # Two lines with a column Role (start, target). Empty: from the outflow to the inflow of the model.
    route_lines: Path | None = None
    # ---- restoration ----
    # The case whose river this one changes (axqua eco variant); the reports compare with it.
    variant_of: str = ""

    def __post_init__(self) -> None:
        # a list with one entry is easily written without its brackets, and several entries as one text
        for name in ("species", "discharges", "outflow_levels", "reference_regime", "present_regime"):
            value = getattr(self, name)
            if isinstance(value, str):
                # with semicolons a comma is a decimal comma, as in the window Ecohydraulics
                parts = value.strip().strip("[]").split(";" if ";" in value else ",")
                value = [part.strip() if name == "species" else part.strip().replace(",", ".") for part in parts if part.strip()]
            elif value is None:
                value = []
            elif not isinstance(value, (list, tuple)):
                value = [value]
            setattr(self, name, [str(v) for v in value] if name == "species" else [self._number(name, v) for v in value])

    @staticmethod
    def _number(name: str, value) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            raise ValueError(f"ecohydraulics.{name} is a list of numbers, for example [2, 5, 10], and {value!r} is none") from None

    def validate(self) -> None:
        # the names of fish and limits live in axqua.ecohydraulics.fish, which loads numpy anyway
        from axqua.ecohydraulics.fish import REGIONS, SWIMMERS
        from axqua.ecohydraulics.habitat import COMBINATIONS

        for name, value, known in (("combine", self.combine, COMBINATIONS), ("fish", self.fish, tuple(SWIMMERS)), ("fish_region", self.fish_region, ("", *REGIONS))):
            if value not in known:
                raise ValueError(f"ecohydraulics.{name} must be one of {', '.join(k for k in known if k)}, got {value!r}")
        if int(self.fish_share) not in (50, 75, 95):
            raise ValueError(f"ecohydraulics.fish_share is 50, 75 or 95 (percent of the fish), got {self.fish_share!r}")
        if not 0.0 < float(self.threshold) <= 1.0:
            raise ValueError(f"ecohydraulics.threshold is a suitability above 0 and up to 1, got {self.threshold!r}")
        if not 0.02 <= float(self.fish_length) <= 3.0:
            raise ValueError(f"ecohydraulics.fish_length is the body length in meters, got {self.fish_length!r}")
        for name in ("stranding_depth", "rate_depth", "passage_depth"):
            value = getattr(self, name)
            if value is not None and not 0.0 < float(value) <= 2.0:
                raise ValueError(f"ecohydraulics.{name} is a depth in meters, got {value!r}")
        if not 0.0 <= float(self.stranding_speed) <= 10.0:
            raise ValueError(f"ecohydraulics.stranding_speed is a speed in m/s, or 0 to leave the flow out, got {self.stranding_speed!r}")
        if any(not float(q) > 0.0 for q in self.discharges):
            raise ValueError("ecohydraulics.discharges have to be larger than 0 m3/s")
        if self.outflow_levels and len(self.outflow_levels) != len(self.discharges):
            raise ValueError(f"ecohydraulics.outflow_levels names {len(self.outflow_levels)} levels for {len(self.discharges)} discharges")
        for name in ("reference_regime", "present_regime"):
            values = getattr(self, name)
            if values and (len(values) != 2 or any(not float(q) > 0.0 for q in values)):
                raise ValueError(f"ecohydraulics.{name} is a low and a high discharge in m3/s, for example [3.5, 25]")
        for name in ("season_start", "season_end"):
            value = str(getattr(self, name) or "")
            if value and not re.fullmatch(r"(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])", value):
                raise ValueError(f"ecohydraulics.{name} is a day of the year as MM-DD, for example 03-15, got {value!r}")
        for name in ("fish_table", "area", "grain_zones", "flow_record", "route_lines"):
            path = getattr(self, name)
            if path is not None and not Path(path).is_file():
                raise FileNotFoundError(f"ecohydraulics.{name} not found: {path}")


@dataclass
class DemOfDifference:
    """DEM-of-Difference (DoD) computation with a minimum level of detection (LoD).

    When ``enabled``, stage 1 computes the bed-change raster
    ``dem_target - dem_initial`` on the ROI-clipped initial grid (so the DoD is
    inherently clipped to ``geodata.boundary``) and applies a **minimum level of
    detection** (minLoD) - the survey-uncertainty floor below which a difference is
    indistinguishable from noise. Cells with ``|dz| < LoD`` are either masked to
    nodata (``mask_below_lod: true``, the default) or set to 0.

    The LoD [m] is resolved, in priority order, from:

    * an explicit ``min_lod`` (a fixed threshold you already trust), else
    * the **propagated survey uncertainty**
      ``LoD = t * sqrt(uncertainty_initial^2 + uncertainty_target^2)`` where each
      ``uncertainty_*`` is that DEM's vertical error (1-sigma, m) and ``t`` is the
      two-tailed critical value for ``confidence_level`` (0.95 -> 1.96), the
      best-available spatially-uniform propagated-error method (Brasington/Wheaton),
      else
    * 0 (report the raw difference, no thresholding) when neither is given.
    """

    enabled: bool = False
    uncertainty_initial: float | None = None   # vertical 1-sigma error of dem_initial [m]
    uncertainty_target: float | None = None    # vertical 1-sigma error of dem_target [m]
    confidence_level: float = 0.95             # two-tailed -> t/z critical value for the propagated LoD
    min_lod: float | None = None               # explicit minimum LoD [m]; overrides the propagated value
    mask_below_lod: bool = True                # |dz| < LoD -> nodata (True) or 0.0 (False)
    output: str = "dem-of-difference.tif"      # output filename in preprocessing_dir

    def validate(self) -> None:
        if not self.enabled:
            return
        if not 0.0 < self.confidence_level < 1.0:
            raise ValueError(
                "dem_of_difference.confidence_level must be in (0, 1), got "
                f"{self.confidence_level}"
            )
        for name in ("uncertainty_initial", "uncertainty_target", "min_lod"):
            v = getattr(self, name)
            if v is not None and v < 0.0:
                raise ValueError(f"dem_of_difference.{name} must be >= 0, got {v}")


@dataclass
class CalibrationParameter:
    """One calibration parameter forwarded to HydroBayesCal.

    ``name`` must follow HydroBayesCal's prefix convention:
    ``zone<N>`` (friction), ``gaia<KEYWORD> <class>`` (GAIA), ``vg_zone...``
    (vegetation), ``f.<name>`` (Fortran) or a literal TELEMAC keyword.
    """

    name: str
    min: float
    max: float
    comment: str = ""


@dataclass
class ValidationSituation:
    """Measurements from ANOTHER flow situation, to validate a calibrated model.

    Every dataset under ``ground_truth`` is calibration data. A validation needs data
    the calibration has not seen, and in a river that means another situation: another
    discharge, another survey. Measurements of one survey are taken in one flow field
    within hours of each other; holding some of them back tests how well the model
    interpolates within that flow field, not whether its parameters hold when the
    discharge changes. Splitting one dataset (leave-one-out, k-fold, a random share)
    is therefore not offered.

    The situation is described by what differs from the calibrated case: its
    measurements (``sources``, as under ``ground_truth``) and its boundary values.
    Mesh, bed and every other setting are those of the calibrated model.
    """

    name: str = "validation"
    sources: list[GroundTruthSource] = field(default_factory=list)
    #: Total inflow of the situation [m3/s]. Without ``inflows`` it is distributed
    #: over the inflow boundaries like the discharge of the calibrated case.
    prescribed_flowrate: float | None = None
    #: Discharge per inflow boundary [m3/s], by the number of the liquid boundary
    #: (as TELEMAC numbers them; ``axqua validation`` lists them). For a reach
    #: whose branches convey another share of the flow in this situation.
    inflows: dict[int, float] = field(default_factory=dict)
    #: Outflow water level [m], where the case prescribes one
    #: (``boundaries.outflow_condition: elevation``). With a rating curve the level
    #: follows from the discharge.
    prescribed_elevation: float | None = None
    duration: float | None = None       # simulated time [s]; default: the case's

    @property
    def total_flowrate(self) -> float | None:
        if self.inflows:
            return float(sum(self.inflows.values()))
        return None if self.prescribed_flowrate is None else float(self.prescribed_flowrate)

    @classmethod
    def from_dict(cls, d: dict[str, Any], cfg_dir: Path | None = None
                  ) -> "ValidationSituation":
        d = _only_known(cls, dict(d or {}))
        sources = []
        for src in d.pop("sources", None) or []:
            src = _only_known(GroundTruthSource, dict(src))
            if cfg_dir is not None:
                src["values"] = _resolve(cfg_dir, src.get("values"))
                src["positions"] = _resolve(cfg_dir, src.get("positions"))
            sources.append(GroundTruthSource(**src))
        inflows = {int(k): float(v) for k, v in (d.pop("inflows", None) or {}).items()}
        return cls(sources=sources, inflows=inflows, **d)


@dataclass
class Calibration:
    parameters: list[CalibrationParameter] = field(default_factory=list)
    calibration_quantities: list[str] = field(default_factory=lambda: ["WATER DEPTH"])
    extraction_quantities: list[str] = field(
        default_factory=lambda: ["WATER DEPTH", "SCALAR VELOCITY"]
    )
    measurement_error: float = 0.10    # fraction of measured value
    # BAL / sampling settings (passed through to config_Telemac.py). None derives them
    # from the number of calibrated parameters (calibration.run_budget): init_runs 10
    # per parameter, rounded up to a power of two (Loeppky, Sacks and Welch 2009; an
    # even Sobol design). max_runs None is no limit while until_converged holds (the
    # active learning runs until it converges), else init_runs plus twice the 25
    # iterations the convergence check needs at least.
    init_runs: int | None = None
    max_runs: int | None = None
    parameter_sampling_method: str = "sobol"
    gp_library: str = "gpy"
    # Mean of the gpytorch emulators (HydroBayesCal sampling['gp_mean'], PR 33 of
    # 2026-11-17): "constant" (the emulator of HydroBayesCal up to 1.13), "linear", or
    # "hydraulic", a trend that follows the physics of each parameter (bed friction law,
    # ks and Cmu of the OpenFOAM model through the log layer). On a k-epsilon channel the
    # hydraulic mean cut the emulator error of the velocity by a factor of 4 to 8.
    gp_mean: str = "constant"
    # HydroBayesCal predicts the surrogate at prior_samples points and keeps a prior
    # sample with probability likelihood / largest likelihood. Since 1.12.2 it predicts
    # in pieces, so memory grows in proportion to the number (before, one dense
    # covariance of prior_samples squared entries per location: 25000 OOM-killed a
    # 16 GB box). A sharp posterior keeps few of them: Inn KB15 with 120 targets kept
    # 1006 of 60000 (1.7 %) after the model error, approximately 1 min per iteration
    # on the main workstation.
    prior_samples: int = 5000
    # HydroBayesCal >= 1.5 grows the initial design in Sobol blocks and stops as
    # soon as it is measurably sufficient (GP leave-one-out predictivity, error-bar
    # calibration, posterior resolution, stability), instead of always running
    # init_runs. init_runs stays the ceiling and the first block is the rule of
    # init_runs (10 per parameter, a power of two), so the design never stops below
    # it and grows beyond it only where HydroBayesCal measures it insufficient.
    # False = all init_runs in one block.
    adaptive_init_runs: bool = True
    init_runs_min: int | None = None       # first block; None -> the rule of init_runs
    # Run the active learning until the log evidence and the relative entropy reach a
    # plateau (calibration_report.convergence: at least 25 iterations, then steps of
    # one, each checking the last five), with no limit unless the case sets max_runs; a warning where the two show
    # no sign of leveling off (bayescal._launch_in_passes). The default since the
    # user's rule of 2026-11-23. False: exactly max_runs.
    until_converged: bool = True
    # BAL point selection: 'auto' exploits the posterior until more than one
    # well-separated mode is detected, then adds exploration. Pure exploitation is
    # how a local maximum survives to the end of a calibration.
    bal_exploration_tradeoff: str | bool = "auto"
    # Which solver HydroBayesCal drives, and which case files it perturbs. The
    # defaults calibrate the steady 2D case built by pipeline.run; a 3D profile
    # calibration points them at the 3D steering file instead (HydroBayesCal maps
    # 'Telemac3d' to telemac3d.py and extracts per-plane vertical profiles, picking
    # the sigma plane nearest each measurement height).
    solver_name: str = "Telemac2d"        # 'Telemac2d' | 'Telemac3d'
    control_file: str | None = None       # .cas to calibrate (default: cfg.cas_file)
    results_base: str | None = None       # results basename (default: from the .cas)
    # Start every run of the calibration from the converged result of the steady run
    # (r2d.slf) instead of repeating that run from its dry or pre-wetted start: the
    # flow then only settles to the roughness being tested. The steering file of
    # these runs is calibration2d.cas (bayescal.write_calibration_hotstart).
    hotstart: bool = False
    # Simulated time of each of those runs [s]; None derives it from the reach
    # (bayescal.calibration_hotstart_duration).
    hotstart_duration: float | None = None
    #: Independent datasets from other flow situations (see ValidationSituation).
    validation: list[ValidationSituation] = field(default_factory=list)
    #: Calibration data measured at discharges of their own, each described like a
    #: validation situation (name, sources, discharge). With them, one set of
    #: parameters is calibrated against all situations together (HydroBayesCal's
    #: multi-flow driver); measurements under ``ground_truth`` join them at the
    #: discharge of the case.
    situations: list[ValidationSituation] = field(default_factory=list)
    # How the Gaussian process emulator treats several outputs (HydroBayesCal's
    # multitask_selection): 'variables' one multi-output GPE per location whose
    # outputs are the calibration targets (correlated depth and velocity),
    # 'locations', 'all', or 'SO_sequential' (independent single-output GPEs).
    multitask_selection: str = "variables"
    # What the calibration does with a measurement that no parameter set within the
    # ranges reproduces (bayescal.STRUCTURAL_ERRORS). 'none': the point keeps its
    # measurement error. 'unreachable': after the initial simulations, the distance
    # from the measured value to the range of the simulated values is added to the
    # error of that point and quantity (in quadrature); then, per situation and
    # quantity, the variances are multiplied by the chi-square per point at the best
    # initial run where it exceeds 1 (a group no single set fits), and the active
    # learning runs with these errors. For a model that cannot reproduce part of the measurements,
    # such as a water level held up by a riffle the terrain model does not resolve.
    structural_error: str = "none"
    # The outflow level as a calibration parameter: a range [min, max] in m of an offset added to the level every situation gets from the rating at its own discharge (or to boundaries.prescribed_elevation), one offset for all situations. For a reach whose water level is held up by a control the terrain model does not resolve or that lies downstream of the model (axqua.solvers.telemac.outflow_offset).
    outflow_offset: list[float] | None = None
    # The outflow level as a calibration parameter through the rating of the outflow section (rating_method: section): a range [min, max] of the energy slope at the outlet [-], in place of the bed slope of the reach that the rating uses. One slope for all situations gives one stage-discharge curve; HydroBayesCal samples its log10. For a backwater from a control downstream of the model. Not together with outflow_offset (axqua.solvers.telemac.outflow_offset).
    outflow_slope: list[float] | None = None

    @classmethod
    def from_dict(cls, d: dict[str, Any], cfg_dir: Path | None = None) -> "Calibration":
        params = [CalibrationParameter(**_only_known(CalibrationParameter, p))
                  for p in d.get("parameters", [])]

        def situations_of(key: str) -> list[ValidationSituation]:
            given = d.get(key) or []
            if isinstance(given, dict):           # one situation, written without a list
                given = [given]
            return [ValidationSituation.from_dict(item, cfg_dir) for item in given]

        rest = {k: v for k, v in d.items()
                if k not in ("parameters", "validation", "situations")}
        return cls(parameters=params, validation=situations_of("validation"),
                   situations=situations_of("situations"), **_only_known(cls, rest))


@dataclass
class PreRun:
    """Run TELEMAC first, and seed the OpenFOAM case from its result.

    OpenFOAM is the expensive model in the chain and TELEMAC is cheap, so the water
    surface should be approximately known before ``interFoam`` starts. That seed does
    four jobs at once (see :mod:`axqua.solvers.openfoam.hotstart`): it puts the
    wetted cells of the 3D mesh into water at t=0, it clamps the lid a freeboard above
    the surface so most air cells never exist, it trims the plan footprint to the
    wetted corridor, and it gives every column a starting velocity.

    Without it a case is built cold under a flat lid - many times more air cells plus
    the whole filling transient, paid for in the slowest solver available.

    The seed is an approximation and is treated as one: the 3D free surface is still
    solved and free to leave it (that is what ``freeboard`` and ``wet_margin`` are
    room for, and :func:`axqua.solvers.openfoam.report.surface_freedom` checks
    afterwards whether it needed more). Under ``openfoam.mode: rigid-lid`` the surface
    is genuinely prescribed by the seed, which is the trade that mode exists to make.
    """

    # THE TOGGLE. False: use an existing r2d.slf if there happens to be one, never
    # start a solver. A user who has their own 2D result, or who wants the cold-start
    # behavior, unchecks this.
    enabled: bool = True
    # A converged result from the real 2D study beats anything this block produces, so
    # it is used when present. False forces the dedicated coarse pre-run every time.
    reuse: bool = True
    dimension: str = "2d"           # 2d | 3d (3d also seeds the velocity profile)
    # Pin the sigma-plane count instead of inferring it from depth vs cell size.
    # For a reach whose vertical resolution has already been settled by
    # vertical_convergence_3d.py - and, deliberately, to override the inference on a
    # mesh it judges too flat, which is a choice worth making consciously rather than
    # by accident (see prerun.MIN_USEFUL_LEVELS).
    n_levels: int | None = None

    # ---- the dedicated coarse pre-run --------------------------------------
    # Multiplier on mesh.size_scale. This scales the WHOLE sizing field, including the
    # per-zone `Max Edge Length (m)` values carried in the mesh-zones gpkg - scaling
    # only channel_size/floodplain_size does nothing when the gpkg sets that field.
    size_scale: float = 2.0
    # The pre-run is pre-wetted, so it can march faster than the production dry start
    # (whose 0.30 default is sized for a wetting front advancing over a dry bed).
    courant: float = 0.6
    prewet_depth: float = 0.5       # [m] hotstart the channel mesh-zone
    duration: float | None = None   # [s] else hydrodynamics.duration
    n_processors: int | None = None  # else telemac.n_processors
    directory: str = "pre-run"      # under model_dir
    # What to do when the seed has not reached flux balance. A seed that is merely
    # close is still far better than a cold start, so `warn` is the default; `error`
    # is for a workflow that must not build on an unconverged surface. It applies to
    # whichever seed is adopted - a reused r2d.slf, a coarse pre-run, or the 3D run
    # under `dimension: 3d` - not only to one this block produced. A seed whose flux
    # balance cannot be judged at all (no listing beside it) is reported as such and
    # does not raise: refusing a result carried in from another machine would be
    # obstructive.
    require: str = "warn"           # warn | error

    def validate(self) -> None:
        if self.dimension not in ("2d", "3d"):
            raise ValueError(
                f"openfoam.pre_run.dimension must be '2d' or '3d', "
                f"got {self.dimension!r}")
        if self.require not in ("warn", "error"):
            raise ValueError(
                f"openfoam.pre_run.require must be 'warn' or 'error', "
                f"got {self.require!r}")
        if self.size_scale <= 0:
            raise ValueError("openfoam.pre_run.size_scale must be > 0")
        if self.n_levels is not None and self.n_levels < 2:
            raise ValueError("openfoam.pre_run.n_levels must be at least 2 "
                             f"(sigma planes), got {self.n_levels}")


#: Where an OpenFOAM run computes (``openfoam.device``), and TELEMAC's finite volumes
#: (``telemac.device``); defined above :class:`TelemacEnv`.


@dataclass
class OpenFoam:
    """The optional OpenFOAM free-surface (interFoam) extension.

    Entirely additive: a case config without an ``openfoam:`` block gets this
    dataclass at its defaults and nothing in the TELEMAC path ever consults it.
    See :mod:`axqua.solvers.openfoam` for what the values mean physically.

    The defaults are tuned for a small gravel-bed reach hotstarted from a converged
    TELEMAC 2D result. The two that matter most:

    * ``freeboard`` sets how much air the domain contains. The lid is clamped this far
      above the 2D free surface instead of being a flat plane over the terrain, which
      is what keeps the air phase from dominating the Courant number - but it must
      stay well above any surface rise the 3D run can produce, or the flow hits the
      lid.
    * ``auto_bed_layer`` pins the bed-adjacent layer to the reach's own ``ks`` so
      OpenFOAM's rough wall function is admissible. On a gravel bed that layer is a
      large fraction of the depth; refining past it silently invalidates the wall
      function rather than improving anything (see :mod:`axqua.solvers.openfoam.quality`).
    """

    # ---- environment --------------------------------------------------------
    # the OpenFOAM etc/bashrc to source (as telemac.pysource is for TELEMAC)
    bashrc: Path | None = None
    # how to enter that installation. On Windows this is `kind: wsl` plus a `distro`,
    # because the Foundation OpenFOAM axqua targets has no native Windows build.
    environment: Environment = field(default_factory=Environment)
    n_processors: int = 1
    #: Where interFoam computes: ``cpu`` (on ``n_processors`` processor cores, with the
    #: installation of ``bashrc``) or ``gpu`` (one process that offloads to the GPU, with
    #: the installation of ``gpu_bashrc``: OpenFOAM's GPU branch, compiled for the GPU
    #: together with Olsen's solvers and the library of the BAW). Honored by the
    #: OpenFOAM run, the fine sediment run and the mesh study; the calibration runs on
    #: the processor cores, because HydroBayesCal starts its runs with ``bashrc``.
    device: str = "cpu"
    #: The environment script of the OpenFOAM built for the GPU (``shell-rc.sh`` of
    #: ``install.py --gpu``). A setting of the computer, like ``bashrc``: the profile's
    #: ``openfoam_gpu`` entry outranks it.
    gpu_bashrc: Path | None = None
    #: How this computer enters the installation of ``gpu_bashrc`` (WSL and its
    #: distribution on Windows), from the profile's ``openfoam_gpu`` entry where the case
    #: names none. Its own, not that of ``environment``: the two installations may live
    #: in different places.
    gpu_environment: Environment = field(default_factory=Environment)
    #: ``interFoam`` (algebraic VOF with interface compression) or ``interIsoFoam``
    #: (isoAdvector, geometric interface advection). ESI v2406 only for the latter.
    solver: str = "interFoam"
    #: Reconstruction scheme when ``solver`` is ``interIsoFoam``: ``plicRDF``,
    #: ``gradAlpha`` or ``isoAlpha``. Ignored by ``interFoam``.
    iso_reconstruction: str = "plicRDF"

    # ---- the TELEMAC pre-run that seeds this case ---------------------------
    pre_run: PreRun = field(default_factory=PreRun)

    # ---- what is actually solved --------------------------------------------
    # vof        two-phase interFoam: a resolved air-water interface. The surface can
    #            move, overtop a dam and wet a dry bar - and ~90% of the cells are air,
    #            which is what makes it slow.
    # rigid-lid  the lid sits ON the 2D free surface as a slip wall and the domain is
    #            water only. The air phase is removed by construction rather than
    #            approximated, so there is no interface, no air Courant limit and no
    #            air cells. The surface is then an INPUT (from the converged 2D run),
    #            not a result - which is the right trade when what you want is the
    #            vertical velocity structure, and the wrong one if you need the surface
    #            to respond. See axqua.solvers.openfoam.mesh.
    mode: str = "vof"

    # ---- mesh ---------------------------------------------------------------
    cell_size: float = 0.5          # plan lattice spacing dx [m]
    # Alternative to cell_size, expressed relative to the TELEMAC channel resolution:
    # 3.0 means "three times coarser than the 2D mesh". Self-adjusting across cases,
    # and the natural way to ask for a cheap test run.
    cell_size_factor: float | None = None
    n_layers: int = 14              # sigma layers per column
    domain: str = "wetted"          # wetted | roi

    # ---- part of the reach and outlets --------------------------------------
    # An ROI for the OpenFOAM domain alone, overriding geodata.boundary. The point is
    # a **sub-model**: the 2D run covers the whole reach cheaply, while most reaches
    # have only a short stretch worth solving in 3D - a structure, a confluence, a
    # fishway - and the uniform channel above and below it costs VOF cells at no
    # gain. Kept separate from geodata.boundary so one case config can describe both
    # models; pointing geodata.boundary at the smaller polygon would silently re-cut
    # the 2D mesh the seed comes from.
    #
    # A crop that removes the case's liquid boundaries makes this a sub-model in the
    # full sense: it then needs its own inflow and outflow lines and its own
    # prescribed Q and stage, read from the parent result at those stations rather
    # than guessed. See cases/munich-vsf/make_openfoam_roi.py.
    roi: Path | None = None
    # The tailwater for that sub-model [m a.s.l.]. A crop moves the outflow to a new
    # station, where the reach does not carry the stage the case prescribes at its own
    # far end - so prescribing the case value there would impose a level the parent
    # model never had. Read it from the parent result at the crop face instead.
    # ``boundaries.prescribed_elevation`` is deliberately not reused: the 2D case is
    # converged against it, and editing it to suit the 3D crop would silently change
    # the model the seed comes from.
    # A single number where the crop really has one outfall; a {patch: level}
    # mapping where it does not. Cutting a reach mid-stream generally leaves
    # SEVERAL open faces at different stations, and the parent's water surface
    # across them spans whatever its own slope puts there - 1.18 m across the
    # three faces of the KB15 40 m crop. One number on all of them would impose a
    # tailwater the parent never had. A mapping must name every outlet patch.
    outlet_stage: float | dict[str, float] | None = None
    #: How far above the tailwater an outlet stays OPEN [m]; above that the crop face
    #: is a wall. The outlet spans bed to lid, so without this its upper part is an
    #: open pressure boundary to AIR, and with the lid open as well the air phase has
    #: a free circulation loop through the domain that nothing pins. Measured on
    #: munich-vsf: that loop grew monotonically from 7.0 to 9.7 m3/s - about 7.5 m/s
    #: through a 1.28 m2 face - and once large enough it reversed the outlet and
    #: dragged water in, so every leg lost its result after about t=40 whatever the
    #: cell size. Walling the air part leaves the lid as the only way air enters or
    #: leaves, which is what the free surface is for.
    #:
    #: Not zero: the surface at the crop face has to be free to move, or the wall
    #: becomes a weir and a new artifact replaces the old one. The default leaves a
    #: quarter of a meter.
    outlet_air_margin: float = 0.25
    #: What the outlets of a two-phase case hold. ``level``: the water level that
    #: ``boundaries.outflow_condition`` gives at the discharge of the case, for the
    #: whole run. ``rating-curve``: the level that a stage-discharge relation gives at
    #: the discharge that actually leaves through the outlet, at every time step, with
    #: the boundary condition of the BAW (Thorenz 2024) that the OpenFOAM installation
    #: of aXqua builds. The relation is ``boundaries.stage_discharge`` where it has at
    #: least two pairs, else it is derived from the terrain by
    #: ``boundaries.rating_method`` over a range of discharges around the case's own.
    outflow_boundary: str = "level"
    # The sub-model's own inflow/outflow lines. A crop that moves the domain away from
    # the case's liquid boundaries leaves it with none - the water has nowhere to enter
    # or leave - and the build stops with exactly that message. Same reasoning as
    # ``roi``: the 2D case keeps its own lines, because it is converged against them.
    liquid_boundaries: Path | None = None

    # ---- mesh ---------------------------------------------------------------
    wet_margin: float = 5.0         # [m] buffer around the 2D wetted extent
    lid: str = "follow"             # follow (the 2D free surface) | flat
    lid_elevation: float | None = None      # pin the lid to this level [m a.s.l.]
    freeboard: float = 0.5          # [m] air layer kept above the free surface
    # How freeboard / wet_margin are chosen. `auto` sizes both from the pre-run's own
    # flow (velocity head + a depth allowance; see State2D.headroom) and treats the
    # values above as FLOORS, so the surface keeps room to disagree with the 2D seed
    # on a fast reach without paying for air on a slow one. `fixed` uses them as
    # written. Ignored under mode: rigid-lid, where the lid IS the surface.
    headroom_mode: str = "auto"     # auto | fixed
    bank_slope: float = 0.1         # [-] used to turn a surface rise into wet_margin
    lid_smoothing: int = 2          # averaging passes over the lid
    # Running-max radius (in cells) applied before smoothing. 2, not 1: on the isar
    # reach a 1-cell dilation left one severely non-orthogonal face (70.16 deg, which
    # fails checkMesh) where the lid dipped over a shallow cell, and 2 removes it
    # while also improving the worst aspect ratio and the smallest cell volume.
    lid_dilation: int = 2
    align_to_flow: bool = True      # rotate the lattice onto the reach's axis
    min_column_height: float = 0.10  # [m] floor on lid - bed
    layer_expansion: float = 1.0    # top/bed layer thickness ratio
    bed_layer_height: float | None = None   # explicit bed-layer thickness [m]
    # Pin the bed layer to ~2x ks so the rough wall function is admissible. None means
    # "decide from the mode": on for the two-phase case, OFF under a rigid lid. Pinning
    # costs mesh quality - in a 0.13 m water column it consumes half the column and
    # leaves slivers above - and under a rigid lid on a shallow reach the wall function
    # is inadmissible at those depths anyway, so it would be paying for nothing.
    # Measured on isar at 5x coarsening: pinning gave 48 incorrectly oriented face
    # pyramids and 84 deg non-orthogonality; without it, 20 and 46 deg.
    auto_bed_layer: bool | None = None
    # Let a rigid-lid build cut n_layers to what the bed roughness and the shallowest
    # meshed column allow. None means "decide from the mode": on under a rigid lid,
    # irrelevant otherwise. False keeps the configured n_layers.
    #
    # The reduction is right by default - carrying a two-phase layer count into a
    # water-only column makes cells three to four times thinner, and past a point
    # thinner than the grains on the bed. But it is driven by min_water_depth, which is
    # ALSO the trim threshold, so a case cannot buy layers back without discarding real
    # wet area. munich-vsf is that case: ks 0.08 m against a 0.20 m floor gives two
    # layers, in a reach whose median meshed column is 0.77 m deep and whose whole
    # reason for being solved in 3D is the vertical structure of a slot jet.
    auto_layers: bool | None = None
    # rigid-lid only: the shallowest water column that is meshed at all, and the floor
    # on column height. A column thinner than this cannot be divided into n_layers
    # cells without collapsing into slivers that checkMesh rejects. 0.20 m took the
    # isar 5x test mesh to zero bad faces.
    min_water_depth: float = 0.20
    # rigid-lid only: build anyway when the lid-step test says the mode does not
    # apply. The test measures how far the PRESCRIBED free surface moves within two
    # cells as a fraction of the local depth (mesh.lid_steps). Above ~0.5 the lid is
    # doubtful and the build warns; above 1.0 the surface steps further than the
    # water is deep - a weir, a drop structure, or the slots of a fishway - and a
    # lid cannot answer a drop by plunging, so it converts the head into velocity
    # instead. That is not a lid, and the build refuses rather than spend days
    # producing a number nobody should use: two munich-vsf runs finished, balanced
    # their discharge to -0.000%, held Courant at 0.90 for 61 hours, and were
    # invalid.
    #
    # Set true to build anyway - for a deliberate experiment, or to compare against
    # the two-phase answer. The verdict still reaches the result either way
    # (report.lid_applicability -> run-verdict.txt), so overriding suppresses the
    # refusal, never the finding.
    allow_stepped_lid: bool = False
    boundary_tolerance: float | None = None  # [m] liquid-line match (default 1.5*dx)
    max_plan_columns: int = 4_000_000

    # ---- physics ------------------------------------------------------------
    turbulence: str = "kOmegaSST"   # kOmegaSST | kEpsilon | laminar
    water_density: float = 998.2
    water_viscosity: float = 1.0e-6
    air_density: float = 1.0
    air_viscosity: float = 1.48e-5
    surface_tension: float = 0.07
    roughness_constant: float = 0.5   # nutkRoughWallFunction Cs
    friction_ks: float = 0.05         # fallback ks [m] with no roughness zones
    # k-epsilon closure coefficients, at OpenFOAM's own defaults. Written into
    # constant/turbulenceProperties only when turbulence == "kEpsilon", so a kOmegaSST
    # case is unaffected. They exist as config fields because they are calibration
    # PARAMETERS (see axqua.solvers.openfoam.calibration): OpenFOAM silently falls
    # back to built-in values for a coefficient that is absent from the file, so a
    # perturbed coefficient has to be written explicitly or the perturbation is a
    # no-op that nothing reports.
    kepsilon_cmu: float = 0.09
    kepsilon_c1: float = 1.44
    kepsilon_c2: float = 1.92
    kepsilon_sigmak: float = 1.0
    kepsilon_sigma_eps: float = 1.3

    # ---- run ----------------------------------------------------------------
    spinup_time: float = 30.0       # [s] stage 1 (settle the interface)
    end_time: float = 300.0         # [s] end of stage 2
    write_interval: float = 10.0    # [s] of simulated time
    # How many time directories to keep (OpenFOAM's purgeWrite; 0 = keep all).
    # 0 is right for a single production run whose whole time series is wanted.
    # A calibration campaign sets it to n_avg_timesteps + 1: only the trailing
    # window is ever read, and dozens of binary time directories per run x tens of
    # runs is a lot of disk written to be deleted.
    purge_write: int = 0
    initial_time_step: float = 0.001
    max_time_step: float = 0.5
    max_courant: float = 0.9        # stage 2 (stage 1 uses spinup_courant)
    spinup_courant: float = 0.3
    # Courant limit of the flow in stage 2 where it may be larger than max_courant.
    # The time step of a two-phase run obeys two limits: one at the water surface
    # (max_courant) and one in every cell, and the cells that reach the second one
    # first are air crossing thin layers, where the accuracy of a time step is of no
    # interest. With 3 here the surface keeps its limit and the step of the Isar
    # example doubles. None keeps one number for both.
    max_flow_courant: float | None = None
    # Pressure solutions per time step: correctors of the pressure (nCorrectors) and,
    # within each, corrections for faces that are not at a right angle to the line
    # between their cells (nNonOrthogonalCorrectors). 3 and 2 are on the safe side
    # for a mesh that follows a steep bed. Each corrector costs one solution per
    # non-orthogonal correction plus one, in each of the two outer correctors of the
    # production stage: 18 with the defaults, 8 with 2 and 1.
    pressure_correctors: int = 3
    non_orthogonal_correctors: int = 2
    # Interface compression (cAlpha) of the production stage; the spin-up uses half
    # of it. 1 is the usual value. In a shallow reach the surface crosses the layers
    # that follow the bed wherever the bed slopes and is smeared there: on the Isar
    # example (2 m lattice, 8 layers, 40 s) 1 left 19 % of the water in full cells
    # and a surface 0.26 m thick, 2 left 39 % and 0.12 m, at a third more steps. On
    # the 1 m lattice (14 layers, 600 s) 2 left 60 % against 36 % and 0.06 against
    # 0.23 m; the reach averages stayed, but single columns changed by 0.09 m/s and
    # 1.7 cm (rms), the bed shear stress rose by a tenth and the water lost through
    # the top went from 0.8 to 1.5 % of the discharge.
    interface_compression: float = 1.0
    # Cap on |U| enforced by the limitVelocity fvConstraint. Water never reaches it;
    # an air jet does, and this is the most effective single stop on the air phase
    # collapsing the time step. None -> 5x the expected water velocity.
    air_velocity_cap: float | None = None

    # ---- hydrograph ---------------------------------------------------------
    # Compute a part of the hydrograph of boundaries.inflow with OpenFOAM, in a model
    # of its own beside the steady one (folder openfoam-unsteady). The unsteady 2D
    # simulation of TELEMAC comes first: its result gives the state the run starts
    # from and the highest water surface, for which the mesh is built.
    hydrograph: bool = False
    # Beginning of the part that is computed [s], counted from the first row of the
    # hydrograph. A free-surface model is expensive per second of flow, so the part
    # around the peak is usually enough. Empty: from the beginning.
    hydrograph_start: float | None = None
    # End of the part that is computed [s], counted from the first row of the
    # hydrograph. Empty: to its end.
    hydrograph_end: float | None = None
    # Time between two saved results [s]. Empty: a fiftieth of the part computed.
    hydrograph_write_interval: float | None = None

    # ---- temperature --------------------------------------------------------
    # Compute the water temperature in three dimensions with OpenFOAM, in a model of
    # its own (folder openfoam-temperature): the steady flow of the case below a fixed
    # water surface, into which warm and cold water enter, and which exchanges heat
    # with the sun and the air. Warm water is lighter, so it can flow above cold water.
    # The weather and the shade are those of the block heat, the temperature of the
    # inflow is in the table boundaries.inflow.
    temperature: bool = False
    # Beginning of the part that is computed [s], counted from the first row of the
    # table boundaries.inflow. Empty: from the beginning.
    temperature_start: float | None = None
    # End of the part that is computed [s], counted from the first row of the table.
    # Empty: to its end.
    temperature_end: float | None = None
    # Time between two saved results [s]. Empty: a fiftieth of the part computed.
    temperature_write_interval: float | None = None
    # Time before the beginning during which the flow develops, with the weather and
    # the inflow temperature of the beginning [s]. Empty: the time the water needs to
    # flow through the model.
    temperature_spinup: float | None = None

    def _validate_hydrograph(self) -> None:
        start, end, interval = (self.hydrograph_start, self.hydrograph_end,
                                self.hydrograph_write_interval)
        if start is not None and start < 0:
            raise ValueError("openfoam.hydrograph_start counts from the first row of the "
                             f"hydrograph and cannot be negative, got {start:g}")
        if end is not None and end <= (start or 0.0):
            raise ValueError(f"openfoam.hydrograph_end ({end:g} s) has to be later than the "
                             f"beginning of the part that is computed ({start or 0.0:g} s)")
        if interval is not None and interval <= 0:
            raise ValueError("openfoam.hydrograph_write_interval must be > 0")

    def _validate_temperature(self) -> None:
        start, end = self.temperature_start, self.temperature_end
        if start is not None and start < 0:
            raise ValueError("openfoam.temperature_start counts from the first row of the "
                             f"inflow table and cannot be negative, got {start:g}")
        if end is not None and end <= (start or 0.0):
            raise ValueError(f"openfoam.temperature_end ({end:g} s) has to be later than the "
                             f"beginning of the part that is computed ({start or 0.0:g} s)")
        if self.temperature_write_interval is not None and self.temperature_write_interval <= 0:
            raise ValueError("openfoam.temperature_write_interval must be > 0")
        if self.temperature_spinup is not None and self.temperature_spinup < 0:
            raise ValueError("openfoam.temperature_spinup cannot be negative")

    def validate_choice(self, *, free_surface: bool = True) -> None:
        """The device the case chooses, without the installation, which the check of a
        job's environment asks about. The rule on the solver holds for the free-surface
        model only (*free_surface*): the fine sediment run computes with sediDriftFoam2,
        whatever ``solver`` says (code review of 2026-12-12)."""
        if self.device not in DEVICES:
            raise ValueError(f"openfoam.device must be 'cpu' or 'gpu', got {self.device!r}")
        if free_surface and self.device == "gpu" and self.solver != "interFoam":
            raise ValueError(
                f"openfoam.device: gpu runs interFoam only, not {self.solver}: OpenFOAM's "
                "GPU branch offloads MULES, the interface algorithm of interFoam, and "
                "neither isoAdvector nor potentialFreeSurfaceFoam. Use solver: interFoam, "
                "or device: cpu.")

    def validate(self) -> None:
        self.pre_run.validate()
        self.validate_choice()
        self._validate_hydrograph()
        self._validate_temperature()
        if self.mode not in ("vof", "rigid-lid"):
            raise ValueError(
                f"openfoam.mode must be 'vof' or 'rigid-lid', got {self.mode!r}")
        if self.cell_size_factor is not None and self.cell_size_factor <= 0:
            raise ValueError("openfoam.cell_size_factor must be > 0")
        if self.outflow_boundary not in ("level", "rating-curve"):
            raise ValueError("openfoam.outflow_boundary must be 'level' or "
                             f"'rating-curve', got {self.outflow_boundary!r}")
        if self.outflow_boundary == "rating-curve" and self.mode == "rigid-lid":
            raise ValueError(
                "openfoam.outflow_boundary: rating-curve needs a free surface: under "
                "mode: rigid-lid the level at the outlet is the lid itself. Use mode: "
                "vof, or outflow_boundary: level.")
        if self.outflow_boundary == "rating-curve" and self.outlet_stage is not None:
            raise ValueError(
                "openfoam.outlet_stage gives a sub-model fixed levels at its crop faces; "
                "it cannot be combined with outflow_boundary: rating-curve. Remove one "
                "of the two.")
        if self.domain not in ("wetted", "roi"):
            raise ValueError(
                f"openfoam.domain must be 'wetted' or 'roi', got {self.domain!r}")
        if (self.liquid_boundaries is not None
                and not Path(self.liquid_boundaries).exists()):
            raise ValueError(
                f"openfoam.liquid_boundaries {self.liquid_boundaries} does not exist. "
                "A cropped domain needs its own inflow and outflow lines; write them "
                "first, or remove the key to use the case's own.")
        if self.roi is not None and not Path(self.roi).exists():
            # Checked here rather than at mesh time: a missing sub-model ROI should
            # stop the build in the first second, not after the pre-run has spent an
            # hour producing a seed for a domain that cannot be cut.
            raise ValueError(
                f"openfoam.roi {self.roi} does not exist. Draw the outline first (the "
                "button Around structures of the plugin, or 'axqua part <case>'), or "
                "remove the key to compute the whole reach.")
        if self.headroom_mode not in ("auto", "fixed"):
            raise ValueError("openfoam.headroom_mode must be 'auto' or 'fixed', "
                             f"got {self.headroom_mode!r}")
        if self.lid not in ("follow", "flat"):
            raise ValueError(f"openfoam.lid must be 'follow' or 'flat', got {self.lid!r}")
        if self.turbulence not in ("kOmegaSST", "kEpsilon", "laminar"):
            raise ValueError(
                "openfoam.turbulence must be 'kOmegaSST', 'kEpsilon' or 'laminar', "
                f"got {self.turbulence!r}")
        if self.cell_size <= 0:
            raise ValueError("openfoam.cell_size must be > 0")
        if self.n_layers < 1:
            raise ValueError("openfoam.n_layers must be >= 1")
        if self.freeboard <= 0:
            raise ValueError("openfoam.freeboard must be > 0 (the air layer above "
                             "the free surface)")
        if self.pressure_correctors < 1:
            raise ValueError("openfoam.pressure_correctors must be at least 1")
        if self.non_orthogonal_correctors < 0:
            raise ValueError("openfoam.non_orthogonal_correctors must not be negative")
        if self.interface_compression < 0:
            raise ValueError("openfoam.interface_compression must not be negative")
        if self.max_flow_courant is not None and self.max_flow_courant < self.max_courant:
            raise ValueError(
                f"openfoam.max_flow_courant ({self.max_flow_courant:g}) is smaller than "
                f"max_courant ({self.max_courant:g}). It is the limit of all cells, "
                "the water surface included, so the smaller number would be the "
                "limit of both: lower max_courant instead, or remove the entry.")
        if self.end_time <= self.spinup_time:
            raise ValueError(
                f"openfoam.end_time ({self.end_time}) must exceed spinup_time "
                f"({self.spinup_time}): stage 2 continues from where stage 1 stopped")
        if self.bashrc is not None and not Path(self.bashrc).is_file():
            raise FileNotFoundError(
                f"OpenFOAM bashrc not found: {self.bashrc}. Point openfoam.bashrc at "
                "the etc/bashrc of your install (e.g. "
                "/opt/openfoam9/etc/bashrc)."
            )
        # only where it is used: a case set to the processor cores loads on a computer
        # whose solvers.yml names a GPU installation that is not there (any longer)
        if (self.device == "gpu" and self.gpu_bashrc is not None
                and not Path(self.gpu_bashrc).is_file()):
            raise FileNotFoundError(
                f"the OpenFOAM installation for the GPU was not found: {self.gpu_bashrc}. "
                "Point openfoam.gpu_bashrc (or openfoam_gpu in the profile) at the "
                "shell-rc.sh of the build for the GPU.")


# --------------------------------------------------------------------------- #
# top-level config
# --------------------------------------------------------------------------- #


#: The entries ``postproc`` accepts (see :class:`PostProcessing`).
TELEMAC_MAPS = ("depth", "velocity", "free-surface")
OPENFOAM_OUTPUTS = ("paraview", "visit", "vtk")
VISIT_SCENES = ("free-surface", "velocity-plan", "profiles")
#: The predefined map styles of the QGIS plugin (``core/styles.MAP_STYLES`` there).
MAP_STYLES = ("depth-streamlines", "depth-arrows", "velocity-streamlines",
              "velocity-arrows")


@dataclass
class PostProcessing:
    """Visualisation: which tool draws the figures, and what to draw.

    ``visit`` is the VisIt **launcher** (an executable), not a script to source -
    which is why it is not spelled like ``telemac.pysource`` / ``openfoam.bashrc``
    even though it occupies the same slot in its block. VisIt ships its own Python,
    so axqua generates a script and runs it with ``visit -cli -nowin -s`` rather
    than importing anything (see :mod:`axqua.postproc`). ``environment`` covers the
    rare install that still needs a setup script, and is what makes this work
    through WSL on Windows.

    Additive: a config with no ``postproc:`` block gets these defaults and nothing
    in either solver path consults them.
    """

    visit: Path | None = None
    environment: Environment = field(default_factory=Environment)
    backend: str = "visit"
    scenes: list[str] = field(default_factory=lambda: [
        "free-surface", "velocity-plan", "profiles"])
    # separate ints rather than a tuple, so the YAML round-trip is exact
    image_width: int = 1600
    image_height: int = 1000
    animation_fps: int = 10
    #: Upper end of the velocity color scale [m/s], for every figure of this case -
    #: the plugin's map styles and the generated VisIt/ParaView scenes alike.
    #:
    #: A property of the REACH, not of the computer looking at it. 5 m/s suits a
    #: lowland river, where a faster node is usually a wetting/drying artifact in a
    #: nearly-dry cell and letting one such node set the scale flattens the whole map;
    #: a chute or a fishway genuinely runs faster and wants a higher number. The
    #: lower end of the depth scale is not here because it already exists as
    #: ``hydrodynamics.wet_depth``, which is the same threshold aXqua's own reports
    #: use - that is the point of it.
    velocity_scale_max: float = 5.0
    #: Which maps of a TELEMAC result *Load results* adds in QGIS: ``depth``,
    #: ``velocity`` (both styled by the plugin) and ``free-surface``.
    telemac_maps: list[str] = field(default_factory=lambda: ["depth", "velocity"])
    #: A predefined map style the plugin applies to the water depth layer of a loaded
    #: TELEMAC result: velocity arrows or streamlines over the water depth or over the
    #: velocity magnitude. Empty: the layers keep their plain depth and velocity style.
    map_style: str = ""
    #: What an OpenFOAM result offers for ParaView and VisIt: ``paraview`` (the file
    #: ``case.foam``), ``visit`` (the case's ``system/controlDict``, which VisIt opens)
    #: and ``vtk`` (a conversion with foamToVTK after every run, which QGIS can read
    #: too and which can double the size of a case).
    openfoam_outputs: list[str] = field(default_factory=lambda: ["paraview", "visit"])

    def validate(self) -> None:
        for name, value, known in (("telemac_maps", self.telemac_maps, TELEMAC_MAPS),
                                   ("openfoam_outputs", self.openfoam_outputs,
                                    OPENFOAM_OUTPUTS),
                                   ("scenes", self.scenes, VISIT_SCENES)):
            unknown = sorted(set(value or []) - set(known))
            if unknown:
                raise ValueError(f"postproc.{name}: unknown entr"
                                 f"{'ies' if len(unknown) > 1 else 'y'} "
                                 f"{', '.join(unknown)}; known: {', '.join(known)}")
        if self.map_style and self.map_style not in MAP_STYLES:
            raise ValueError(f"postproc.map_style must be one of {', '.join(MAP_STYLES)} "
                             f"or empty, got {self.map_style!r}")
        if self.backend not in ("visit",):
            raise ValueError(
                f"postproc.backend must be 'visit', got {self.backend!r}")
        if self.velocity_scale_max <= 0:
            raise ValueError("postproc.velocity_scale_max must be positive, got "
                             f"{self.velocity_scale_max!r}")
        if self.visit is not None and not Path(self.visit).exists():
            raise FileNotFoundError(
                f"VisIt launcher not found: {self.visit}. Point postproc.visit at "
                "the `visit` executable of your install, e.g. "
                "/opt/visit/bin/visit")
        for name, value in (("image_width", self.image_width),
                            ("image_height", self.image_height),
                            ("animation_fps", self.animation_fps)):
            if int(value) <= 0:
                raise ValueError(f"postproc.{name} must be positive, got {value}")


@dataclass
class Config:
    name: str
    crs_epsg: int
    config_dir: Path
    # all produced artifacts live under axqua-case/, split by workflow phase
    preprocessing_dir: Path   # preprocessing.py products (DEM clips, meshes, ground truth)
    model_dir: Path           # the TELEMAC case (build): geometry/cli/cas/tbl + results
    postprocessing_dir: Path  # mesh-convergence study and other post-processing
    calibration_dir: Path     # HydroBayesCal artifacts (calibration CSV, config_Telemac.py)
    telemac: TelemacEnv
    geodata: Geodata
    boundaries: Boundaries
    initialization: Initialization
    mesh: MeshConfig
    friction: Friction
    hydrodynamics: Hydrodynamics
    morphodynamics: Morphodynamics
    ground_truth: GroundTruth
    calibration: Calibration
    # DoD computation (optional; disabled by default so existing cases are unaffected)
    dem_of_difference: DemOfDifference = field(default_factory=DemOfDifference)
    # gain-lose reach: flow through a porous body (optional; off by default)
    gain_lose: GainLose = field(default_factory=GainLose)
    # removal of water too thin to be surface flow (optional; off by default)
    drying: Drying = field(default_factory=Drying)
    # dams / weirs / walls / buildings (optional; see axqua.core.structures)
    structures: Structures = field(default_factory=Structures)
    # CAD geometry as terrain (optional; see axqua.core.surfaces)
    surfaces: Surfaces = field(default_factory=Surfaces)
    # OpenFOAM free-surface extension (optional; see axqua.solvers.openfoam)
    openfoam: OpenFoam = field(default_factory=OpenFoam)
    # fine sediment over a bed that stays in place (optional; off by default)
    fine_sediment: FineSediment = field(default_factory=FineSediment)
    heat: Heat = field(default_factory=Heat)
    # layers of different temperature in a lake or a reservoir, in three dimensions (optional; off by default)
    stratification: Stratification = field(default_factory=Stratification)
    ecohydraulics: Ecohydraulics = field(default_factory=Ecohydraulics)
    # rainfall-runoff over a catchment, the hydrology mode (optional; off by default)
    hydrology: Hydrology = field(default_factory=Hydrology)
    postproc: PostProcessing = field(default_factory=PostProcessing)
    # where the OpenFOAM case tree is written; defaults to <sim_dir>/openfoam
    openfoam_dir: Path | None = None
    # A case imported from a TELEMAC steering file aXqua did not build
    # (``axqua case import``): the steering file. Such a case has no geodata and is
    # post-processed only; a build or a run is refused (axqua.solvers.telemac.importcase).
    imported_from: Path | None = None
    # Top-level blocks the YAML actually contained. Every solver section has a
    # dataclass with defaults, so `cfg.openfoam` exists whether or not the case asked
    # for OpenFOAM; this records what was *declared*, which is what decides whether a
    # solver is ENABLED for the case (see axqua.core.capabilities). Recorded as
    # raw key names rather than resolved backends so config.py stays free of any
    # knowledge of which solvers exist.
    declared_blocks: frozenset[str] = frozenset()

    # canonical output filenames inside model_dir -----------------------------
    geometry_slf: str = "geometry.slf"
    boundary_cli: str = "boundaries.cli"
    cas_file: str = "steady2d.cas"           # the initial run - always steady
    # additional hydrograph-driven run, written only when the inflow carries a
    # varying time series (otherwise a constant-Q inflow needs no unsteady case)
    unsteady_cas_file: str = "unsteady2d.cas"
    liquid_boundaries_file: str = "inflow-hydrograph.liq"  # Q(t)/SL(t) for unsteady2d.cas
    # serialized FRONT2-ordered LiquidBoundary list written during the build, so the
    # standalone unsteady / 3D scripts get the boundary numbering without re-meshing
    liquid_boundaries_json: str = "liquid-boundaries.json"
    control_sections_file: str = "control-sections.txt"    # unsteady flux-verification sections
    sections_output_file: str = "r-control-sections.txt"   # SECTIONS OUTPUT FILE
    results_unsteady_slf: str = "r2d-unsteady.slf"         # unsteady2d.cas RESULTS FILE
    # the hydrology run (rainfall-runoff, hydrology mode) and the files it reads
    hydrology_cas_file: str = "hydrology2d.cas"
    results_hydrology_slf: str = "r2d-hydrology.slf"
    forcing_file: str = "forcing.txt"            # rain + evaporation (FORMATTED DATA FILE 1)
    atmosphere_file: str = "atmosphere.txt"      # wind (ASCII ATMOSPHERIC DATA FILE)
    outlet_rating_file: str = "outlet-rating.txt"  # STAGE-DISCHARGE CURVES FILE
    results3d_unsteady_slf: str = "r3d-unsteady.slf"       # unsteady telemac3d 3D RESULT FILE
    results2d_from_3d_unsteady_slf: str = "r3d-2d-unsteady.slf"  # unsteady 3D 2D RESULT FILE
    ic_slf: str = "initial-conditions.slf"   # hotstart file when prewet_depth is set
    # internal source/sink polygons (SOURCE REGIONS DATA FILE) for a losing-gaining reach
    source_regions_file: str = "source-regions.txt"
    heat_forcing_file: str = "heat-forcing.txt"  # weather of a heat run (FORMATTED DATA FILE 1)
    heat_horizon_file: str = "heat-horizon.txt"  # shade per node (FORMATTED DATA FILE 2)
    waqtel_cas: str = "waqtel.cas"           # WAQTEL STEERING FILE of a heat run
    user_fortran_dir: str = "user_fortran"   # FORTRAN FILE folder (percolation.mode: fortran)
    friction_tbl: str = "friction.tbl"
    zones_file: str = "zones.bfr"
    gaia_cas: str = "gaia.cas"
    results_slf: str = "r2d.slf"
    results3d_slf: str = "r3d.slf"          # TELEMAC-3D 3D RESULT FILE (add3d.py)
    results2d_from_3d_slf: str = "r3d-2d.slf"  # TELEMAC-3D depth-averaged 2D RESULT FILE
    ground_truth_xlsx: str = "ground-truth.xlsx"  # compiled tidy table (in preprocessing_dir)
    calibration_csv: str = "measurements-calibration.csv"
    hbc_config: str = "config_Telemac.py"
    # per-phase compound logfile name; each script logs into its own output folder
    log_file: str = "axqua.log"

    def preprocessing_path(self, filename: str) -> Path:
        return Path(self.preprocessing_dir) / filename

    def model_path(self, filename: str) -> Path:
        return Path(self.model_dir) / filename

    def postprocessing_path(self, filename: str) -> Path:
        return Path(self.postprocessing_dir) / filename

    def calibration_path(self, filename: str) -> Path:
        return Path(self.calibration_dir) / filename

    def surfaces_produce(self) -> frozenset[str]:
        """Which geodata/boundaries entries the CAD surface stage writes.

        Only the ones still pointing at the stage's own output: a case is free to take
        its bed from CAD and its roughness zones from a layer drawn in QGIS, and an
        entry the user redirected is theirs to provide.
        """
        if not self.surfaces.active:
            return frozenset()
        candidates = {
            "dem_initial": self.surfaces.dem_name,
            "boundary": self.surfaces.roi_name,
            "structures": self.surfaces.structures_name,
            "roughness_zones": self.surfaces.roughness_zones_name,
            "roughness_table": self.surfaces.roughness_table_name,
            "liquid_boundaries": self.surfaces.boundaries_name,
        }
        owner = {"liquid_boundaries": self.boundaries}
        produced = set()
        for key, filename in candidates.items():
            current = getattr(owner.get(key, self.geodata), key, None)
            if current is not None and Path(current) == self.preprocessing_path(filename):
                produced.add(key)
        return frozenset(produced)

    @property
    def hydrology_mode(self) -> bool:
        """Is this a hydrology case (rainfall-runoff over a catchment)?

        The one test of the mode. Code that is also handed stand-ins for a config reads it as ``getattr(cfg, "hydrology_mode", False)``."""
        return bool(self.hydrology.enabled)

    @property
    def outflow_condition(self) -> str:
        """The condition of the outflow lines: the outlet of a hydrology case, else
        ``boundaries.outflow_condition``."""
        if self.hydrology_mode:
            return self.hydrology.outlet_condition
        return self.boundaries.outflow_condition

    @property
    def wet_depth(self) -> float:
        """The depth [m] at or below which water counts as dry in the reports and the maps: ``hydrodynamics.wet_depth``, else 1 mm in a hydrology case and 1 cm in a river case."""
        if self.hydrodynamics.wet_depth is not None:
            return float(self.hydrodynamics.wet_depth)
        return default_wet_depth(self.hydrology_mode)

    @property
    def rigid_lid(self) -> bool:
        """Convenience: is the OpenFOAM case single-phase under a fixed lid?"""
        return self.openfoam.mode == "rigid-lid"

    @property
    def openfoam_case_dir(self) -> Path:
        """The OpenFOAM case root (``<sim_dir>/openfoam`` unless configured).

        Derived rather than required so a config predating the OpenFOAM extension
        still resolves it; it sits beside ``simulation/``, not inside it, because an
        OpenFOAM case owns its whole directory (``0/ constant/ system/ processor*/``).
        """
        if self.openfoam_dir is not None:
            return Path(self.openfoam_dir)
        return Path(self.model_dir).parent / "openfoam"

    def openfoam_path(self, filename: str) -> Path:
        return self.openfoam_case_dir / filename

    @property
    def fine_sediment_case_dir(self) -> Path:
        """The OpenFOAM case of the fine sediment simulation, beside the other one.

        A folder of its own, because the simulation runs another solver on a mesh with
        other patch names and another vertical spacing than the free-surface case.
        """
        return self.openfoam_case_dir.with_name(self.openfoam_case_dir.name + "-sediment")

    @property
    def openfoam_unsteady_case_dir(self) -> Path:
        """The OpenFOAM case of the hydrograph, beside the one of the steady run, whose result it must not replace."""
        return self.openfoam_case_dir.with_name(self.openfoam_case_dir.name + "-unsteady")

    @property
    def openfoam_temperature_case_dir(self) -> Path:
        """The OpenFOAM case of the water temperature, beside the one of the free-surface run."""
        return self.openfoam_case_dir.with_name(self.openfoam_case_dir.name + "-temperature")

    @property
    def ground_truth_path(self) -> Path:
        """Where the tidy ground-truth table lives (explicit input, else compiled)."""
        if self.ground_truth.measurements is not None:
            return Path(self.ground_truth.measurements)
        return self.preprocessing_path(self.ground_truth_xlsx)

    def validate(self) -> None:
        """Refuse a case that cannot be built, at the first thing that is wrong."""
        for _about, step in self.checks():
            step()

    def checks(self) -> list[tuple[str, Any]]:
        """What :meth:`validate` verifies, as separate steps: ``(what about, step)``.

        ``validate`` runs them in this order and stops at the first that raises, which
        is right before a build. An editor of the case runs every one of them
        (:mod:`axqua.core.casecheck`) so that it can show all problems at once. A step
        marked ``machine`` is about this computer and not about the reach - where
        TELEMAC is installed - and belongs to the check of the profile.
        """
        def produced() -> frozenset[str]:
            # What the surface stage will write does not have to exist yet; its own
            # inputs (the STL parts) are validated instead.
            return self.surfaces_produce() if self.surfaces.active else frozenset()

        if self.imported_from is not None:
            # a TELEMAC case aXqua did not build: its files, not geodata to build from
            return [("machine", self.telemac.validate_installation),
                    ("telemac", self.telemac.validate_choice),
                    ("project", self._check_imported),
                    ("postproc", self.postproc.validate)]
        return [
            ("machine", self.telemac.validate_installation),
            ("telemac", self.telemac.validate_choice),
            ("surfaces", self.surfaces.validate),
            ("geodata", lambda: self.geodata.validate(produced=produced())),
            ("boundaries", lambda: self.boundaries.validate(
                produced=produced() | self._closed_catchment())),
            ("ground_truth", self._note_ground_truth),
            ("boundaries", self._check_outflow),
            ("initialization", self._check_prewet),
            ("morphodynamics", self._check_bed_change_data),
            ("morphodynamics", self.morphodynamics.validate),
            ("gain_lose", self.percolation.validate),
            ("machine", self.telemac.environment.validate),
            ("machine", self.openfoam.environment.validate),
            ("structures", self.structures.validate),
            ("openfoam", self.openfoam.validate),
            ("fine_sediment", self.fine_sediment.validate),
            ("hydrology", self.hydrology.validate),
            ("hydrology", self._check_hydrology),
            ("heat", self.heat.validate),
            ("heat", self._check_heat),
            ("stratification", self.stratification.validate),
            ("stratification", self._check_stratification),
            ("ecohydraulics", self.ecohydraulics.validate),
            ("machine", self.postproc.environment.validate),
            ("postproc", self.postproc.validate),
            ("initialization", self.initialization.validate),
            ("drying", lambda: self.drying.validate(self.percolation)),
            ("dem_of_difference", self.dem_of_difference.validate),
            ("dem_of_difference", self._check_difference_data),
        ]

    @property
    def imported(self) -> bool:
        """Whether the case was imported from a TELEMAC steering file (``project.imported_from``) and is post-processed only."""
        return self.imported_from is not None

    def refuse_if_imported(self, what: str) -> None:
        """Refuse *what* (a build, a job kind) for a case imported from a TELEMAC steering file: it is post-processed only, and a build or a run would write into the folder of a model aXqua did not make."""
        if self.imported_from is None:
            return
        from axqua.core.errors import ConfigError

        raise ConfigError(
            f"{self.name} is imported from the TELEMAC steering file "
            f"{Path(self.imported_from).name}: aXqua post-processes its results, but does "
            f"not build or run it, so {what} is not started",
            subject="project.imported_from",
            remedy="Run the steering file with TELEMAC itself, then load its results "
                   "again. To build a model with aXqua, create a case from geodata.")

    def _check_imported(self) -> None:
        """An imported case needs its steering file, its geometry file and a result."""
        from axqua.solvers.telemac import importcase

        importcase.check(self)

    def _note_ground_truth(self) -> None:
        # ground truth is non-fatal: it feeds only the calibration/HydroBayesCal
        # setup, so a missing/mismatched source warns and skips that setup rather
        # than aborting the model build (see GroundTruth.problems / pipeline stage 5).
        for problem in self.ground_truth.problems():
            log.warning("%s; HydroBayesCal setup will be skipped", problem)

    def _check_outflow(self) -> None:
        cond = self.outflow_condition
        # a name that is no outflow condition is the finding of the block it is in
        level = OUTLET_LEVELS.get(cond, "unknown")
        if level == "rating" and self.boundaries.stage_discharge is None:
            # A MISSING rating is a supported state, not an error: `rating_method`
            # exists to say how one is synthesized, and `workflow.prepare_steady_inputs`
            # does it from the outflow liquid line and the DEM before the build. So
            # this refused cases that work - munich-vsf among them, where
            # `preprocessing.py` runs fine but a bare `load_config(...).validate()`
            # raised. It refuses only when synthesis is impossible too.
            # What synthesis needs - the outflow liquid line and the DEM - is
            # required of every case and has been validated above, so there is
            # nothing left to refuse on. Say what will happen instead.
            log.info("boundaries.stage_discharge is not set; the outflow rating will "
                     "be synthesized (rating_method: %s) from the outflow line and "
                     "the DEM", self.boundaries.rating_method)
        if level == "fixed" and self.boundaries.prescribed_elevation is None:
            key = ("hydrology.outlet_condition" if self.hydrology_mode
                   else "boundaries.outflow_condition")
            # the setting to fill in comes first: the case check takes the first key of a message for its subject
            raise ValueError(f"boundaries.prescribed_elevation is required by {key}: {cond}")
        if takes_discharge(cond) and self.initialization.water_level is None:
            # no line holds the level: it is the one of the start plus what the balance changes
            raise ValueError(f"initialization.water_level is required by boundaries.outflow_condition: {cond}")

    def _closed_catchment(self) -> frozenset[str]:
        """A hydrology case may have no liquid boundary at all: a closed depression whose rain stays in it. Its missing lines are then not an error."""
        if self.hydrology_mode and self.boundaries.liquid_boundaries is None:
            return frozenset({"liquid_boundaries"})
        return frozenset()

    def _check_hydrology(self) -> None:
        """What a hydrology case cannot be combined with."""
        if not self.hydrology_mode:
            return
        # what the hydrology build does not write: refused, so that a case that asks
        # for it is not run without it
        if self.gain_lose.active:
            raise ValueError(
                "hydrology and a gain-lose reach cannot be combined: in fortran mode "
                "both drive TELEMAC's rain term, and the hydrology build writes no "
                "source regions. Remove the gain_lose block or switch the hydrology "
                "mode off.")
        if self.boundaries.internal_sources:
            raise ValueError(
                "boundaries.internal_sources adds fixed-rate source regions, which the "
                "hydrology build does not write. Set it to false or switch the "
                "hydrology mode off.")
        if self.initialization.prewet_depth is not None:
            raise ValueError(
                "initialization.prewet_depth seeds the channel of a river reach; a "
                "hydrology case starts dry and is wetted by the rain. Leave it empty.")
        if self.initialization.water_level is not None:
            raise ValueError(
                "initialization.water_level fills a lake or a reservoir; a hydrology case "
                "starts dry and is wetted by the rain. Leave it empty.")

    def _check_heat(self) -> None:
        """What the water temperature cannot be combined with, and what it needs besides its own block."""
        if not self.heat.enabled:
            return
        if self.hydrology_mode:
            raise ValueError("heat is simulated in the unsteady run of a river case, which "
                             "the hydrology mode does not have. Switch one of them off.")
        if self.hydrodynamics.finite_volumes:
            raise ValueError("heat needs the finite-element kernel: set "
                             "hydrodynamics.finite_volumes to false")
        if self.morphodynamics.enabled:
            raise ValueError("heat and morphodynamics cannot be combined yet: both couple a "
                             "module to TELEMAC. Switch one of them off.")
        if self.boundaries.inflow is None:
            raise ValueError("boundaries.inflow is required by heat: the hydrograph table "
                             "with dates and the temperature of every inflow line")
        exchange = self.gain_lose.active or self.boundaries.internal_sources
        if self.heat.groundwater_from_river:
            if not (self.gain_lose.active and self.gain_lose.implementation == "fortran"):
                raise ValueError("heat.groundwater_from_river needs the exchange with a "
                                 "porous body (gain_lose) in its fortran implementation, "
                                 "whose returning water it gives the river temperature")
        elif exchange and self.heat.groundwater_temperature is None:
            raise ValueError("heat.groundwater_temperature is required by the exchange with "
                             "a porous body (gain_lose): the temperature of the water that "
                             "returns to the surface, or set heat.groundwater_from_river")

    def _check_stratification(self) -> None:
        """What a run with layers of different temperature cannot be combined with, and what it needs besides its own block."""
        if not self.stratification.enabled:
            return
        self.heat.validate_values()
        if self.hydrology_mode:
            raise ValueError("stratification is simulated in the unsteady 3D run of a lake or a "
                             "reservoir, which the hydrology mode does not have. Switch one of "
                             "them off.")
        if self.gain_lose.active:
            raise ValueError("stratification and the exchange with a porous body (gain_lose) "
                             "cannot be combined: TELEMAC-3D does not compute the exchange")
        if self.boundaries.inflow is None:
            raise ValueError("boundaries.inflow is required by stratification: the table with "
                             "the discharge and the temperature of every inflow line")

    def _check_prewet(self) -> None:
        if self.initialization.prewet_depth is not None and self.geodata.mesh_zones is None:
            raise ValueError(
                "initialization.prewet_depth needs geodata.mesh_zones (with a "
                "'*channel*' Zone Name) to define the region to pre-wet."
            )

    def _check_bed_change_data(self) -> None:
        # A note, not an error (2026-12-14): the measured bed change is a reference for the
        # result, not an input of the run, and a GAIA run without one is a legitimate
        # scenario (the Inn flood runs with fine sediment, a reach whose bed change is no
        # ground truth at all, such as the Isar). A hydrology case is not calibrated.
        if self.morphodynamics.enabled and not self.hydrology_mode \
                and self.geodata.dem_target is None \
                and self.geodata.dem_of_difference is None:
            log.warning("morphodynamics.enabled but no geodata.dem_target / dem_of_difference: "
                        "the bed change of the GAIA run has no measured reference to be "
                        "compared with")

    def _check_difference_data(self) -> None:
        if self.dem_of_difference.enabled and self.geodata.dem_target is None \
                and self.geodata.dem_of_difference is None:
            raise ValueError(
                "dem_of_difference.enabled but no geodata.dem_target (to difference "
                "against geodata.dem_initial) nor a precomputed geodata.dem_of_difference."
            )

    @property
    def percolation(self) -> GainLose:
        """Deprecated alias for :attr:`gain_lose`.

        ``percolation`` was the name while the feature lived in the isar-2025 case;
        it is now core axqua and is spelled ``gain_lose``. Kept so existing case
        scripts and configs keep working.
        """
        return self.gain_lose

    def ensure_dirs(self) -> None:
        for d in (self.preprocessing_dir, self.model_dir,
                  self.postprocessing_dir, self.calibration_dir):
            Path(d).mkdir(parents=True, exist_ok=True)


def _load_environment(raw, cfg_dir: Path) -> "Environment":
    """Build an :class:`Environment` from a config block.

    A bare string is accepted as shorthand for the kind (``environment: wsl``), since
    that is the common case and a one-key mapping would be noise.
    """
    if raw is None:
        return Environment()
    if isinstance(raw, str):
        return Environment(kind=raw)
    data = _only_known(Environment, dict(raw))
    # A WSL setup script is a path INSIDE the distro, so it must not be resolved
    # against the config directory on the host.
    if data.get("setup_script") is not None and data.get("kind") != "wsl":
        data["setup_script"] = _resolve(cfg_dir, data["setup_script"])
    return Environment(**data)


def _machine_environment(solver: str, environment: "Environment", script) -> "Environment":
    """*environment* of the case, or where it names no kind, how the profile of this computer enters *solver*.

    Where the program lives is the profile's, and so is how it is entered: on Windows, TELEMAC and OpenFOAM are entered in WSL (``environment: wsl`` and the distribution of the profile entry, or a script named by its \\\\wsl.localhost path). The case used to take the script from the profile and the kind from nowhere, so a job on Windows sourced a Linux script through cmd (review of 2026-11-06).
    """
    if environment.kind is not None:
        return environment
    from axqua.core import wsl as _wsl
    from axqua.core.profile import load_active

    import re

    text = str(script) if script is not None else ""
    if re.match(r"^[A-Za-z]:[\\/]", text):
        return environment          # a file of Windows (an environment variable or a case override chose it): no WSL
    binding = None
    try:
        active = load_active()
        if active is not None and active.solvers.get(solver) is not None:
            # the profile says how to enter ITS script; another script chosen above it is no concern of the profile
            from axqua.core.profile import same_script
            chosen = active.script(solver)
            binding = active.solvers[solver] if chosen is not None and same_script(chosen, text) else None
    except Exception:  # noqa: BLE001 - an unreadable profile is reported by its own check
        binding = None
    inside = _wsl.from_unc(text) if text else None
    kind = getattr(binding, "environment", None) or ("wsl" if inside else None)
    if kind not in ("wsl", "windows"):
        return environment          # posix is what an environment without a kind is on Linux anyway
    distro = environment.distro or getattr(binding, "distro", None) or (inside[0] if inside else None)
    return Environment(kind=kind, setup_script=environment.setup_script,
                       shell=environment.shell or getattr(binding, "shell", None),
                       distro=distro if kind == "wsl" else None,
                       mpi_launcher=environment.mpi_launcher or getattr(binding, "mpi_launcher", None),
                       overrides=dict(environment.overrides))


def _load_gain_lose(raw: dict, cfg_dir: Path) -> GainLose:
    """Build the :class:`GainLose` block from ``gain_lose:`` or the deprecated
    ``percolation:``.

    The feature was called *percolation* while it lived in the isar-2025 case; it is
    now core and spelled ``gain_lose``. The old block still loads, mapped onto the
    new fields:

    * ``mode: off`` meant "no exchange", which is now ``enabled: false``; any other
      mode means enabled;
    * ``losing_region: line`` pinned the exchange to the ``int-*`` lines, which is
      now ``faces: lines`` (``patch`` mapped to the zone, i.e. ``water-table``);
    * everything else keeps its name.

    A config with both blocks is a mistake worth surfacing rather than resolving
    silently.
    """
    new = dict(raw.get("gain_lose") or {})
    old = dict(raw.get("percolation") or {})
    if new and old:
        raise ValueError(
            "config has both `gain_lose:` and the deprecated `percolation:` block - "
            "keep only `gain_lose:` (see the GainLose docstring for the mapping)"
        )
    if old:
        log.warning("`percolation:` is deprecated - rename the block to `gain_lose:` "
                    "(mode -> enabled, losing_region -> faces); loading it as before")
        new = old
        if "mode" in new:
            new.setdefault("enabled", str(new["mode"]).lower() != "off")
        else:
            new.setdefault("enabled", True)
        if "losing_region" in new:
            new.setdefault(
                "faces", "lines" if new["losing_region"] == "line" else "water-table")
        else:
            new.setdefault("faces", "lines")   # the old default was the int-* lines
    if "zone" in new and new["zone"] is not None:
        new["zone"] = _resolve(cfg_dir, new["zone"])
    return GainLose(**_only_known(GainLose, new))


def load_config(path: str | os.PathLike) -> Config:
    """Load and validate a YAML config into a :class:`Config`."""
    path = Path(path).resolve()
    cfg_dir = path.parent
    with open(path) as fh:
        raw = yaml.safe_load(fh) or {}
    if isinstance(raw, dict):
        schema.restore_words(raw)       # an unquoted `off` is a choice, not a "no"

    # deprecated keys, renamed in place and reported once (axqua.core.schema)
    schema.warn_legacy(schema.apply_legacy(raw), path.name)

    project = raw.get("project", {})
    sim_dir = _resolve_sim_dir(cfg_dir, project.get("sim_dir"))
    # per-phase output dirs under axqua-case/
    preprocessing_dir = _resolve(
        cfg_dir, project.get("preprocessing_dir") or f"{sim_dir}/preprocessing")
    model_dir = _resolve(cfg_dir, project.get("model_dir") or f"{sim_dir}/simulation")
    postprocessing_dir = _resolve(
        cfg_dir, project.get("postprocessing_dir") or f"{sim_dir}/postprocessing")
    calibration_dir = _resolve(
        cfg_dir, project.get("calibration_dir")
        or f"{sim_dir}/calibration-validation")

    # telemac env
    tdict = dict(raw.get("telemac", {}))
    # Where the solver lives is a property of the MACHINE, not of the reach. The
    # config value is now the last resort before discovery, behind the environment,
    # the per-machine settings file and a gitignored case-local override - so a
    # shared case config never has to name anyone's home directory. See
    # axqua.core.machine.
    from axqua.core import machine as _machine

    _t = _machine.resolve("telemac", configured=tdict.get("pysource"), case_dir=cfg_dir)
    tdict["pysource"] = _t.path if _t else _resolve(cfg_dir, tdict.get("pysource"))
    tdict["environment"] = _machine_environment(
        "telemac", _load_environment(tdict.get("environment"), cfg_dir), tdict.get("pysource"))
    # the build for the GPU, found in the same order (variable, solvers.local.yml,
    # profile, solvers.yml, the case, discovery)
    if tdict.get("gpu_pysource") is not None:
        tdict["gpu_pysource"] = _resolve(cfg_dir, tdict["gpu_pysource"])
    _t_gpu = _machine.resolve("telemac_gpu", configured=tdict.get("gpu_pysource"),
                              case_dir=cfg_dir)
    if _t_gpu:
        tdict["gpu_pysource"] = _t_gpu.path
    tdict["gpu_environment"] = _machine_environment(
        "telemac_gpu", _load_environment(tdict.get("gpu_environment"), cfg_dir),
        tdict.get("gpu_pysource"))
    telemac = TelemacEnv(**_only_known(TelemacEnv, tdict))

    # CAD surfaces: parsed before geodata because, when present, they *supply* the
    # geodata a surveyed case would have provided as files
    sdict = dict(raw.get("surfaces") or {})
    parts = []
    for entry in sdict.pop("parts", None) or []:
        pdict = dict(entry)
        pdict["file"] = _resolve(cfg_dir, pdict.get("file"))
        parts.append(SurfacePart(**_only_known(SurfacePart, pdict)))
    surfaces = Surfaces(parts=parts, **_only_known(Surfaces, sdict))

    # geodata (resolve every path against the config dir)
    gdict = dict(raw.get("geodata") or {})
    _geodata_scalars = {"control_section_name_field"}   # plain strings, not paths
    for key in list(gdict):
        if key not in _geodata_scalars:
            gdict[key] = _resolve(cfg_dir, gdict[key])
    if surfaces.active:
        # The surface stage writes these; an explicit geodata entry still wins, so a
        # case can take its bed from CAD and its roughness zones from a drawn layer.
        produced = {
            "dem_initial": preprocessing_dir / surfaces.dem_name,
            "boundary": preprocessing_dir / surfaces.roi_name,
        }
        if surfaces.has_structures:
            produced["structures"] = preprocessing_dir / surfaces.structures_name
        if surfaces.has_roughness_zones:
            produced["roughness_zones"] = (preprocessing_dir
                                           / surfaces.roughness_zones_name)
            produced["roughness_table"] = (preprocessing_dir
                                           / surfaces.roughness_table_name)
        for key, value in produced.items():
            gdict.setdefault(key, value)
    geodata = Geodata(**_only_known(Geodata, gdict))

    # boundaries: liquid-boundary lines / inflow / rating are paths; the rest scalars
    bdict = dict(raw.get("boundaries") or {})
    for key in ("liquid_boundaries", "inflow", "stage_discharge"):
        if key in bdict:
            bdict[key] = _resolve(cfg_dir, bdict[key])
    if surfaces.active and (surfaces.by_role("inflow") or surfaces.by_role("outflow")):
        bdict.setdefault("liquid_boundaries",
                         preprocessing_dir / surfaces.boundaries_name)
    boundaries = Boundaries(**_only_known(Boundaries, bdict))

    initialization = Initialization(
        **_only_known(Initialization, raw.get("initialization", {}) or {}))

    # ground truth: a compiled/authored measurements table + raw sources to compile
    gtdict = dict(raw.get("ground_truth") or {})
    gt_raw = gtdict.pop("sources", None) or []
    measurements = _resolve(cfg_dir, gtdict.get("measurements"))
    sources = []
    for src in gt_raw:
        src = _only_known(GroundTruthSource, src)
        src["values"] = _resolve(cfg_dir, src.get("values"))
        src["positions"] = _resolve(cfg_dir, src.get("positions"))
        sources.append(GroundTruthSource(**src))
    targets = None
    tdict = gtdict.get("targets")
    if tdict:
        tdict = _only_known(CalibrationTargets, dict(tdict))
        for key in ("file", "hydraulics_positions", "sediment_positions"):
            if key in tdict:
                tdict[key] = _resolve(cfg_dir, tdict[key])
        targets = CalibrationTargets(**tdict)
    ground_truth = GroundTruth(measurements=measurements, sources=sources,
                               targets=targets,
                               **_only_known(GroundTruth,
                                             {k: v for k, v in gtdict.items()
                                              if k in ("position_quality",
                                                       "position_sigma")}))

    mesh = MeshConfig(**_only_known(MeshConfig, raw.get("mesh", {}) or {}))
    # YAML maps keys may come back as str; coerce region_sizes keys to int
    mesh.region_sizes = {int(k): float(v) for k, v in (mesh.region_sizes or {}).items()}

    friction = Friction.from_dict(raw.get("friction", {}) or {})
    hydro = Hydrodynamics(**_only_known(Hydrodynamics, raw.get("hydrodynamics", {}) or {}))
    morph = Morphodynamics(**_only_known(Morphodynamics, raw.get("morphodynamics", {}) or {}))
    dod = DemOfDifference(
        **_only_known(DemOfDifference, raw.get("dem_of_difference", {}) or {}))
    gain_lose = _load_gain_lose(raw, cfg_dir)
    drying = Drying(**_only_known(Drying, raw.get("drying", {}) or {}))
    structures = Structures(**_only_known(Structures, raw.get("structures", {}) or {}))
    fine_sediment = _load_fine_sediment(raw.get("fine_sediment"))
    hydrology = _load_hydrology(raw.get("hydrology"), cfg_dir)
    heat = _load_heat(raw.get("heat"), cfg_dir)
    strat = _only_known(Stratification, dict(raw.get("stratification") or {}))
    eco = _only_known(Ecohydraulics, dict(raw.get("ecohydraulics") or {}))
    for key in ("fish_table", "area", "grain_zones", "flow_record", "route_lines"):
        if eco.get(key) is not None:
            eco[key] = _resolve(cfg_dir, eco[key])
    calib = Calibration.from_dict(raw.get("calibration", {}) or {}, cfg_dir)

    # OpenFOAM extension: absent block -> defaults, and nothing consults them
    ofdict = dict(raw.get("openfoam") or {})
    for key in ("bashrc", "gpu_bashrc"):
        if ofdict.get(key) is not None:
            ofdict[key] = _resolve(cfg_dir, ofdict[key])
    # The sub-model's geodata. Resolved against the preprocessing folder first - that
    # is where the surfaces stage and its helpers write geodata - then against the
    # config's own folder, so both `roi: roi-fishpass.gpkg` and a full path work.
    for key in ("roi", "liquid_boundaries"):
        if ofdict.get(key) is None:
            continue
        candidate = Path(str(ofdict[key])).expanduser()
        if not candidate.is_absolute():
            beside = Path(preprocessing_dir) / candidate
            candidate = beside if beside.exists() else _resolve(cfg_dir, candidate)
        ofdict[key] = candidate
    _of = _machine.resolve("openfoam", configured=ofdict.get("bashrc"),
                           case_dir=cfg_dir)
    if _of:
        ofdict["bashrc"] = _of.path
    # the build for the GPU, found in the same order (variable, solvers.local.yml,
    # profile, solvers.yml, the case, discovery)
    _of_gpu = _machine.resolve("openfoam_gpu", configured=ofdict.get("gpu_bashrc"),
                               case_dir=cfg_dir)
    if _of_gpu:
        ofdict["gpu_bashrc"] = _of_gpu.path
    ofdict["environment"] = _machine_environment(
        "openfoam", _load_environment(ofdict.get("environment"), cfg_dir), ofdict.get("bashrc"))
    ofdict["gpu_environment"] = _machine_environment(
        "openfoam_gpu", _load_environment(ofdict.get("gpu_environment"), cfg_dir),
        ofdict.get("gpu_bashrc"))
    ofdict["pre_run"] = PreRun(**_only_known(PreRun, dict(ofdict.get("pre_run") or {})))
    openfoam = OpenFoam(**_only_known(OpenFoam, ofdict))
    openfoam_dir = _resolve(cfg_dir, project.get("openfoam_dir")) if \
        project.get("openfoam_dir") else None
    imported_from = _resolve(cfg_dir, project.get("imported_from")) if \
        project.get("imported_from") else None

    # Post-processing: absent block -> defaults, and nothing consults them
    ppdict = dict(raw.get("postproc") or {})
    # The VisIt launcher is resolved like a solver's setup script: it is a path on
    # this computer, so the profile is where it belongs and the case value is the
    # fallback. Nothing found leaves it unset, and the bare command `visit` is tried.
    _visit = _machine.resolve("visit", configured=ppdict.get("visit"), case_dir=cfg_dir)
    if _visit:
        ppdict["visit"] = _visit.path
    ppdict["environment"] = _load_environment(ppdict.get("environment"), cfg_dir)
    postproc = PostProcessing(**_only_known(PostProcessing, ppdict))

    cfg = Config(
        name=project.get("name", path.stem),
        crs_epsg=int(project.get("crs_epsg", 25832)),
        config_dir=cfg_dir,
        preprocessing_dir=preprocessing_dir,
        model_dir=model_dir,
        postprocessing_dir=postprocessing_dir,
        calibration_dir=calibration_dir,
        telemac=telemac,
        geodata=geodata,
        boundaries=boundaries,
        initialization=initialization,
        mesh=mesh,
        friction=friction,
        hydrodynamics=hydro,
        morphodynamics=morph,
        ground_truth=ground_truth,
        calibration=calib,
        dem_of_difference=dod,
        gain_lose=gain_lose,
        drying=drying,
        structures=structures,
        surfaces=surfaces,
        openfoam=openfoam,
        fine_sediment=fine_sediment,
        hydrology=hydrology,
        heat=heat,
        stratification=Stratification(**strat),
        ecohydraulics=Ecohydraulics(**eco),
        postproc=postproc,
        openfoam_dir=openfoam_dir,
        imported_from=imported_from,
        declared_blocks=frozenset(raw),
    )
    # apply optional output-filename overrides
    for key, value in (raw.get("outputs", {}) or {}).items():
        if hasattr(cfg, key):
            setattr(cfg, key, value)
    return cfg


def _load_fine_sediment(raw: Any) -> FineSediment:
    """The ``fine_sediment`` block. The inflow concentration per line is kept with the
    names of the lines as text, which is what a case written back by aXqua holds."""
    data = _only_known(FineSediment, dict(raw or {}))
    per_line = data.get("inflow_concentration")
    if isinstance(per_line, str):
        # a form hands over what was typed: "0.02", or "{inlet-1: 0.02, inlet-2: 0}"
        try:
            per_line = yaml.safe_load(per_line)
        except yaml.YAMLError:
            pass                                  # the check names the value as it is
    if isinstance(per_line, dict):
        per_line = {str(name): value for name, value in per_line.items()}
    if per_line is not None:
        data["inflow_concentration"] = per_line
    return FineSediment(**data)


def _load_hydrology(raw: Any, cfg_dir: Path) -> Hydrology:
    """The ``hydrology`` block, with its data files resolved against the case."""
    data = _only_known(Hydrology, dict(raw or {}))
    for key in ("rainfall", "soil_zones", "soil_table", "sealed_surfaces", "weather"):
        if data.get(key) is not None:
            data[key] = _resolve(cfg_dir, data[key])
    records = []
    for item in data.get("runoff_records") or []:
        if isinstance(item, RunoffRecord):
            records.append(item)
            continue
        item = _only_known(RunoffRecord, dict(item or {}))
        for key in ("values", "concentrations"):
            if item.get(key) is not None:
                item[key] = _resolve(cfg_dir, item[key])
        records.append(RunoffRecord(**item))
    data["runoff_records"] = records
    return Hydrology(**data)


def _load_heat(raw: Any, cfg_dir: Path) -> Heat:
    """The ``heat`` block, with its data files resolved against the case."""
    data = _only_known(Heat, dict(raw or {}))
    for key in ("weather", "surface_model", "observations", "observation_points",
                "start_profile"):
        if data.get(key) is not None:
            data[key] = _resolve(cfg_dir, data[key])
    data["calibrate"] = {str(name): [float(v) for v in limits]
                         for name, limits in (data.get("calibrate") or {}).items()}
    return Heat(**data)


# --------------------------------------------------------------------------- #
# writing a config back out
# --------------------------------------------------------------------------- #

# Blocks whose contents are pure derived state or machine-local bookkeeping, and so
# have no place in a config file that someone else may open.
_DUMP_SKIP_TOP = frozenset({"config_dir", "declared_blocks"})


def _dump_value(value: Any, base: Path) -> Any:
    """Convert one config value into something YAML can round-trip.

    Paths are written **relative to the config file** wherever they sit underneath it,
    exactly as ``load_config`` resolves them - so a dumped config stays portable to
    another machine, which is the whole reason a case ships its data under its own
    directory. A path outside that tree (a solver install, an absolute scratch dir)
    is written absolute, because making it relative would be a lie about where it is.
    """
    if isinstance(value, Path):
        try:
            return str(value.relative_to(base))
        except ValueError:
            return str(value)
    if isinstance(value, (list, tuple)):
        return [_dump_value(v, base) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted(_dump_value(v, base) for v in value)
    if isinstance(value, dict):
        return {str(k): _dump_value(v, base) for k, v in value.items()}
    if hasattr(value, "__dataclass_fields__"):
        return {f.name: _dump_value(getattr(value, f.name), base)
                for f in fields(value)}
    return value


def config_to_dict(cfg: "Config", *, base: Path | None = None,
                   portable: bool = False) -> dict[str, Any]:
    """The config as plain data, shaped the way ``load_config`` reads it back.

    *portable* leaves out the settings that describe the computer
    (:data:`axqua.core.schema.MACHINE_FIELDS`), which is the form a case file is
    shared in. The default keeps them, because the other caller is a job record: a
    job has to be reproducible from its own folder, including the installation it ran
    with.
    """
    base = Path(base) if base else Path(cfg.config_dir)
    out: dict[str, Any] = {"project": {
        "name": cfg.name,
        "crs_epsg": cfg.crs_epsg,
        "preprocessing_dir": _dump_value(cfg.preprocessing_dir, base),
        "model_dir": _dump_value(cfg.model_dir, base),
        "postprocessing_dir": _dump_value(cfg.postprocessing_dir, base),
        "calibration_dir": _dump_value(cfg.calibration_dir, base),
    }}
    if cfg.openfoam_dir is not None:
        out["project"]["openfoam_dir"] = _dump_value(cfg.openfoam_dir, base)
    if cfg.imported_from is not None:
        out["project"]["imported_from"] = _dump_value(cfg.imported_from, base)

    for f in fields(cfg):
        if f.name in _DUMP_SKIP_TOP or f.name in out["project"]:
            continue
        value = getattr(cfg, f.name)
        if hasattr(value, "__dataclass_fields__"):
            if _never_asked_for(cfg, f, value, base):
                continue
            out[f.name] = _dump_value(value, base)

    # output filename overrides, only where they differ from the defaults - a dump
    # should record decisions, not restate the defaults back at the reader
    defaults = {"geometry_slf": "geometry.slf", "boundary_cli": "boundaries.cli",
                "cas_file": "steady2d.cas", "results_slf": "r2d.slf"}
    outputs = {k: getattr(cfg, k) for k, v in defaults.items()
               if hasattr(cfg, k) and getattr(cfg, k) != v}
    if outputs:
        out["outputs"] = outputs
    if portable:
        schema.strip_machine_fields(out)
    return out


def _never_asked_for(cfg: "Config", f, value, base: Path) -> bool:
    """Whether a top-level block is absent from the case and still at its defaults.

    Every optional block has a dataclass with defaults, so ``cfg.openfoam`` exists
    whether or not the case mentions OpenFOAM - and a block that is *written* is a
    block that is *declared* on the next load. A dump that wrote them all therefore
    turned every TELEMAC case into one that also asks for OpenFOAM: the job copy of a
    case grew an OpenFOAM marker, and a migrated case grew OpenFOAM tabs in the plugin.

    The comparison leaves the machine settings out, because the loader fills those in
    from the profile of the computer for every block, declared or not. A block that a
    script changed after loading no longer equals its defaults and is written.
    """
    if not cfg.declared_blocks or f.name in cfg.declared_blocks:
        return False
    if f.default_factory is MISSING:
        return False
    current = _dump_value(value, base)
    default = _dump_value(f.default_factory(), base)
    for name in schema.MACHINE_FIELDS.get(f.name, ()):
        current.pop(name, None)
        default.pop(name, None)
    return current == default


def dump_config(cfg: "Config", path: str | os.PathLike | None = None, *,
                base: Path | None = None, portable: bool = False) -> str:
    """Write *cfg* back out as YAML; returns the text, and writes it if given a path.

    The counterpart to :func:`load_config`, and the reason it exists is that anything
    which *edits* a case - a form in a plugin, a migration, a scripted sweep - needs
    to put the result back. Doing that by rewriting the YAML text keeps the comments
    but requires a parser that understands the file; going through the dataclass loses
    the comments but cannot produce a config that will not load.

    This takes the second route deliberately. A comment that survives an edit it no
    longer describes is worse than no comment, and the template configs in
    ``cases/case-template/`` are where the explanations are meant to live.
    """
    text = yaml.safe_dump(config_to_dict(cfg, base=base, portable=portable),
                          sort_keys=False, default_flow_style=False, allow_unicode=True)
    if path is not None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        log.info("wrote %s", path)
    return text
