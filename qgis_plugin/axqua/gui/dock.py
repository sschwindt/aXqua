"""The panel: the tabs of the workflow, and the job list below them.

The tabs are fixed and follow the workflow (:mod:`.sections`): Configuration, Case
Setup, Preprocessing, Simulations (Baseline (Telemac), OpenFOAM, Mesh convergence,
Morphodynamics), Calibration & validation, Postprocessing and Batch-processing. *Help*
opens the online documentation at the section of the tab that is showing.

What a tab offers still comes from ``axqua case-status --json``: the plugin does not
know what TELEMAC or OpenFOAM can do, it *asks*, so a capability added to aXqua appears
here without a plugin release. The capability matrix decides which boxes a tab shows and
which of their buttons are enabled.

The job list is below the tabs and stays visible from every one of them, because a job
is submitted on one tab and its result is used on another.

The panel also carries the :class:`PluginContext` - the small object every widget uses
to reach the runner client, the project and the message bar. Passing one context beats
threading four constructor arguments through every widget, and it keeps the widgets free
of solver knowledge.
"""

from __future__ import annotations

from pathlib import Path

from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import (QDockWidget, QGroupBox, QHBoxLayout, QPushButton, QSplitter,
                                 QTabWidget, QVBoxLayout, QWidget)

from ..compat import (CRITICAL, INFO, WARNING, enum_value, exec_dialog, is_deleted,
                      log_message, push_message)
from ..core import styles
from ..core import project as project_io
from ..core.runner_client import RunnerClient, submit_warnings, user_text
from . import findings as fnd
from . import help as help_pages
from . import sections
from .capability_tabs import CaseView
from .case_tab import CaseTab
from .configuration_tab import ConfigurationTab
from .jobs_widget import JobsWidget
from .section_pages import (BatchPage, PreprocessingPage, ProgramPage, QgisPage,
                            SectionPage, SolverChoicePage)
from .settings_dialog import SettingsDialog, read_settings

#: What a sub-tab says when the active case has nothing for it. A sub-tab with a
#: choice of the simulation program has one text per program.
EMPTY = {
    ("hydraulics", "telemac"): "This case does not use TELEMAC. Switch on the TELEMAC "
                               "settings in Case settings.",
    ("hydraulics", "openfoam"): "This case does not use OpenFOAM. Switch on the "
                                "OpenFOAM settings in Case settings to simulate the "
                                "free surface in three dimensions.",
    ("hydraulics", "mesh", "telemac"): "This case does not use TELEMAC, so no mesh "
                                       "study of a TELEMAC model can be run.",
    ("hydraulics", "mesh", "openfoam"): "This case does not use OpenFOAM. Switch on "
                                        "the OpenFOAM settings in Case settings to "
                                        "study the mesh of the OpenFOAM model.",
    ("hydraulics", "morphodynamics", "telemac"): "This case does not use TELEMAC.",
    ("hydraulics", "morphodynamics", "openfoam"): (
        "This case does not use OpenFOAM for morphodynamics. Switch on Fine sediment "
        "over a fixed bed in Case settings > Morphodynamic simulation to simulate fine "
        "sediment with sediDriftFoam2 over a bed that stays in place."),
    ("hydraulics", "hydrology"): (
        "This case is not in hydrology mode. Switch on Hydrology mode in Case settings "
        "(page Mesh configuration or Hydrology) to simulate rainfall-runoff over a "
        "catchment with TELEMAC."),
    ("calibration", ""): "This case has no simulation that can be calibrated.",
}


class PluginContext:
    """What every widget needs, in one place."""

    def __init__(self, iface, dock) -> None:
        self.iface = iface
        self.dock = dock
        settings = read_settings()
        self.client = RunnerClient(settings["executable"] or None)
        # How results are drawn belongs to the CASE, not to this installation: the
        # depth below which water is not surface flow is `hydrodynamics.wet_depth`,
        # which aXqua's own reports already use, and the top of the velocity color
        # scale is `postproc.velocity_scale_max`, which a chute and a lowland river do
        # not share. Until a case is open these are the style defaults, which match
        # the defaults of those two settings.
        self.min_depth = styles.DEFAULT_MIN_DEPTH
        self.velocity_cap = styles.DEFAULT_VELOCITY_MAX
        # the cases the panel knows, kept in the settings of QGIS (core/project.py)
        self.project = project_io.from_settings(_stored_cases())
        self.case_view: CaseView | None = None
        self.profile: dict | None = None
        self.actions: dict = {}             # what the plugin menu can do, by name
        self.runner_ok = False
        self.runner_checked = False
        self.runner_error = ""

    def apply_display(self, view) -> None:
        """Take the drawing thresholds from the case that is open, if it says any.

        A case with no answer leaves the defaults standing rather than resetting to
        them, so closing a case does not silently restyle a layer already loaded.
        """
        display = dict(getattr(view, "display", None) or {})
        if "wet_depth" in display:
            self.min_depth = float(display["wet_depth"])
        if "velocity_scale_max" in display:
            self.velocity_cap = float(display["velocity_scale_max"])

    # -- messaging ----------------------------------------------------------------
    def _message(self, text: str, level) -> None:
        # Both places, deliberately: the message bar is the one line the user needs now
        # and disappears after eight seconds, while the log tab is the durable record
        # the bug-reporting instructions ask people to copy.
        push_message(self.iface.messageBar(), "aXqua", text, level)
        log_message(text, level)

    def info(self, text: str) -> None:
        self._message(text, INFO)

    def warn(self, text: str) -> None:
        self._message(text, WARNING)

    def error(self, text: str) -> None:
        self._message(text, CRITICAL)

    # -- the runner ---------------------------------------------------------------
    def set_runner_ok(self, ok: bool, detail: str = "") -> None:
        """Record what the Configuration tab's background probe found."""
        self.runner_ok = ok
        self.runner_checked = True
        self.runner_error = detail

    def client_or_warn(self) -> RunnerClient | None:
        """The client, or a message saying exactly what to fix.

        Every action goes through this, so "axqua is not installed" is reported once,
        clearly, rather than as a different traceback per button.

        It answers from what the Configuration tab's probe already found and **never
        probes here**: this runs inside a button handler, a probe is a subprocess, and
        one against an unreachable path costs 30 s per candidate before the click does
        anything at all. While the first probe is still in flight the action proceeds -
        the background call resolves the executable itself and reports any failure
        through its own error path, which is where that message belongs anyway.
        """
        if self.runner_checked and not self.runner_ok:
            self.error(self.runner_error or "axqua could not be found. Set its path in "
                                            "aXqua > Settings.")
            return None
        return self.client

    def active_case_or_warn(self) -> Path | None:
        case = self.project.active_case_path()
        if case is None:
            self.warn("Add a case on the tab Case Setup first.")
            return None
        if not case.exists():
            self.warn(f"{case} is listed in the project but is not on disk.")
            return None
        return case

    # -- delegated to the dock ----------------------------------------------------
    def open_settings(self) -> None:
        self.dock.open_settings()

    def import_project(self, path: Path) -> None:
        self.dock.import_project(path)

    def add_case(self, path: Path) -> None:
        self.dock.add_case(path)

    def remove_case(self, path: Path) -> None:
        self.dock.remove_case(path)

    def set_active_case(self, stored: str) -> None:
        self.dock.set_active_case(stored)

    def refresh_case(self) -> None:
        self.dock.refresh_case()

    def job_submitted(self, job_id: str) -> None:
        self.dock.job_submitted(job_id)

    def load_latest_results(self, kind: str) -> None:
        self.dock.load_latest_results(kind)

    def load_selected_results(self) -> None:
        self.dock.jobs_tab._load_results()

    def submit(self, kind: str, options: dict | None = None) -> None:
        self.dock.submit([kind], options)

    def submit_sequence(self, kinds) -> None:
        self.dock.submit(list(kinds))

    def profile_changed(self, profile) -> None:
        self.dock.profile_changed(profile)

    def software_found(self, overview) -> None:
        self.dock.software_found(overview)

    def run_action(self, name: str) -> None:
        action = self.actions.get(name)
        if action is None:
            self.warn("This function is not available.")
            return
        action()


class AxquaDock(QDockWidget):
    """The plugin's main window."""

    def __init__(self, iface, parent=None) -> None:
        super().__init__("aXqua", parent)
        self.iface = iface
        self.setObjectName("AxquaDock")
        self.ctx = PluginContext(iface, self)
        self.workflow_window = None               # the window of a guided workflow, while one is open

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(2, 2, 2, 2)
        splitter = QSplitter(enum_value(_qt(), "Orientation.Vertical", "Vertical"))
        layout.addWidget(splitter)
        self.setWidget(container)

        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self.help_button = QPushButton("Help")
        self.help_button.setToolTip("Open the documentation at the section of this tab")
        self.help_button.clicked.connect(self.open_help)
        # Clean Up left of Help (the user's order of 2026-10-18)
        self.cleanup_button = QPushButton("Clean Up")
        self.cleanup_button.setToolTip("Remove files of a case that nothing needs any more, "
                                       "to free disk space")
        self.cleanup_button.clicked.connect(self.open_cleanup)
        corner = QWidget()
        corner_row = QHBoxLayout(corner)
        corner_row.setContentsMargins(0, 0, 0, 0)
        corner_row.setSpacing(2)
        corner_row.addWidget(self.cleanup_button)
        corner_row.addWidget(self.help_button)
        self.tabs.setCornerWidget(corner)
        splitter.addWidget(self.tabs)

        #: every page that follows the active case, by (section key, sub key)
        self.pages: dict[tuple[str, str], QWidget] = {}
        #: the tab widget inside a section that has sub-tabs
        self.subtabs: dict[str, QTabWidget] = {}
        self._build_tabs()

        jobs_box = QGroupBox("Jobs")
        jobs_layout = QVBoxLayout(jobs_box)
        jobs_layout.setContentsMargins(2, 2, 2, 2)
        self.jobs_tab = JobsWidget(self.ctx)
        self.jobs_tab.changed.connect(self._jobs_changed)
        jobs_layout.addWidget(self.jobs_tab)
        splitter.addWidget(jobs_box)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([600, 320])
        self.jobs_tab.setMinimumHeight(170)

        self.configuration_tab.check_runner()

    # -- construction -------------------------------------------------------------
    def _build_tabs(self) -> None:
        self.configuration_tab = ConfigurationTab(self.ctx)
        self.configuration_tab.on_findings = lambda level: self.mark("configuration",
                                                                     level)
        # the case of the last session is in the list, and its tabs are filled when axqua answers: they said "Add a case" after every start until Refresh was clicked
        self.configuration_tab.on_runner_ready = self._read_case_once
        self.case_tab = CaseTab(self.ctx)
        self.case_tab.on_findings = lambda level: self.mark("case", level)
        special = {
            "configuration": self.configuration_tab,
            "case": self.case_tab,
            "preprocessing": PreprocessingPage(self.ctx),
            "batch": BatchPage(self.ctx),
        }
        for item in sections.SECTIONS:
            if item.key in special:
                widget = special[item.key]
                if hasattr(widget, "apply"):
                    self.pages[(item.key, "")] = widget
            elif item.subsections:
                widget = QTabWidget()
                self.subtabs[item.key] = widget
                for sub in item.subsections:
                    page = self._page(item.key, sub.key, sub.title)
                    self.pages[(item.key, sub.key)] = page
                    widget.addTab(page, sub.title)
            else:
                widget = self._page(item.key, "", item.title)
                self.pages[(item.key, "")] = widget
            self.tabs.addTab(widget, item.title.replace("&", "&&"))

    def _page(self, key: str, sub: str, title: str) -> QWidget:
        if key == "postprocessing":
            return (QgisPage(self.ctx) if sub == "qgis"
                    else ProgramPage(self.ctx, sub, title))
        if key == "calibration":
            from .validation_box import CalibrationPage
            return CalibrationPage(self.ctx, key, sub,
                                   empty_text=EMPTY.get((key, sub), ""))
        if (key, sub) == ("hydraulics", "hydrology"):
            from .hydrology_box import HydrologyPage
            return HydrologyPage(self.ctx, key, sub,
                                 empty_text=EMPTY.get((key, sub), ""))
        placed = sections.section(key).subsection(sub) if sub else None
        if placed is not None and placed.choose_solver:
            return SolverChoicePage(
                self.ctx, key, sub,
                empty_texts={solver: EMPTY.get((key, sub, solver), "")
                             for solver, _ in sections.SOLVERS})
        # the build of the 2D model has a tab of its own
        hide = (sections.PREPROCESSING_CAPABILITY,) if key == "hydraulics" else ()
        return SectionPage(self.ctx, key, sub, empty_text=EMPTY.get((key, sub), ""),
                           hide_build=hide)

    def page(self, key: str, sub: str = "") -> QWidget | None:
        return self.pages.get((key, sub))

    def index_of(self, key: str) -> int:
        return [item.key for item in sections.SECTIONS].index(key)

    def show_section(self, key: str, sub: str = "") -> None:
        """Bring a tab, and one of its sub-tabs, to the front."""
        self.tabs.setCurrentIndex(self.index_of(key))
        inner = self.subtabs.get(key)
        if inner is not None and sub:
            keys = [s.key for s in sections.section(key).subsections]
            inner.setCurrentIndex(keys.index(sub))

    def current_section(self) -> tuple[str, str]:
        """``(section key, sub key)`` of what is showing."""
        item = sections.SECTIONS[max(self.tabs.currentIndex(), 0)]
        inner = self.subtabs.get(item.key)
        sub = item.subsections[inner.currentIndex()].key if inner is not None else ""
        return item.key, sub

    def mark(self, key: str, level: str) -> None:
        """Put a warning triangle on a tab, or take it off (level '')."""
        self.tabs.setTabIcon(self.index_of(key),
                             fnd.triangle(level) if level else QIcon())

    # -- help ---------------------------------------------------------------------
    def open_help(self) -> str:
        key, sub = self.current_section()
        return help_pages.open_help(key, sub)

    # -- clean up -----------------------------------------------------------------
    def open_cleanup(self):
        """The window that removes what the cases no longer need; returns it (for a test)."""
        from .cleanup_dialog import CleanupDialog

        dialog = CleanupDialog(self.ctx.client, self.ctx.project.case_paths(),
                               active=self.ctx.project.active_case_path(), parent=self)
        dialog.show()
        self._cleanup_dialog = dialog          # kept, or the window is collected at once
        return dialog

    # -- the guided workflows ------------------------------------------------------
    def open_workflow(self, key: str):
        """The window of the workflow *key* for the active case; the one that is open already where it is for both."""
        from .workflow_window import WorkflowWindow

        case = self.ctx.active_case_or_warn()
        if case is None:
            self.show()
            self.show_section("case")
            return None
        window = self.workflow_window
        if window is not None and not is_deleted(window):
            if (window.key, window.case) == (key, case):
                window.show()
                window.raise_()
                window.activateWindow()
                return window
            self.close_workflow()
        self.workflow_window = WorkflowWindow(self.ctx, key, case, self.iface.mainWindow())
        self.workflow_window.show()
        return self.workflow_window

    def close_workflow(self) -> None:
        window, self.workflow_window = self.workflow_window, None
        if window is not None and not is_deleted(window):
            window.close()
            window.deleteLater()

    def open_window(self, key: str) -> None:
        """A window that belongs to a box of a tab, opened with its tab: what a step of a workflow names."""
        if key == "survey-planner":
            self.show_section("calibration")
            self.page("calibration").survey.open_wizard()
            return
        if key == "surface-velocity":
            self.show_section("calibration")
            self.page("calibration").survey.open_surface()
            return
        if key == "roughness-estimate":
            self.open_roughness()
            return
        if key.partition(":")[0] == "ecohydraulics":
            self.open_ecohydraulics(key.partition(":")[2])
            return
        if key == "storm":
            self.show_section("calibration")
            return
        if key.startswith(("hydrology-wizard", "sediment-wizard")):
            # the part behind the colon is the tab of the Data wizard the step needs
            window, _, tab = key.partition(":")
            self.show_section("hydraulics", "hydrology")
            box = self.page("hydraulics", "hydrology").data
            if window == "sediment-wizard":
                box.open_sediment_wizard()
            else:
                box.open_wizard(tab)
            return
        self.ctx.warn("This function is not available.")

    def open_roughness(self):
        """The window that estimates the bed roughness of the active case from a grain size; returns it (for a test)."""
        from .roughness_dialog import RoughnessDialog

        case = self.ctx.active_case_or_warn()
        if case is None:
            return None
        self._roughness_dialog = RoughnessDialog(self.ctx, case, parent=self)     # kept, or the window is collected at once
        self._roughness_dialog.show()
        return self._roughness_dialog

    def open_ecohydraulics(self, tab: str = ""):
        """The window *Ecohydraulics* of the active case, at one of its tabs: the one that is open already, else a new one."""
        from .eco_dialog import EcoDialog

        case = self.ctx.active_case_or_warn()
        if case is None:
            return None
        window = getattr(self, "_eco_dialog", None)
        if window is not None and not is_deleted(window) and window.isVisible():
            if window.case == case:
                window.show_tab(tab)
                if not window.unsaved():
                    window.refresh()                    # discharges may have been simulated since
                window.raise_()
                window.activateWindow()
                return window
            if not window.unsaved():                    # entries of another case stay on the screen until they are saved
                window.close()
        self._eco_dialog = EcoDialog(self.ctx, case, parent=self)     # kept, or the window is collected at once
        self._eco_dialog.show_tab(tab)
        self._eco_dialog.show()
        return self._eco_dialog

    # -- the list of cases --------------------------------------------------------
    def _remember_cases(self) -> None:
        """Keep the list of cases in the settings of QGIS, so that it survives a
        restart without anything being saved by hand."""
        from qgis.PyQt.QtCore import QSettings

        QSettings().setValue(project_io.SETTINGS_KEY, project_io.as_settings(self.ctx.project))

    def import_project(self, path: Path) -> None:
        """Add the cases of a project file of an earlier version."""
        try:
            added = project_io.import_cases(self.ctx.project, path)
        except (OSError, ValueError) as exc:
            self.ctx.error(f"Could not read {path.name}: {exc}")
            return
        self._remember_cases()
        self.case_tab.refresh()
        self.ctx.info(f"Added {added} case(s) of {path.name}.")
        self.refresh_case()
        self.jobs_tab.refresh()

    def add_case(self, path: Path) -> None:
        self.ctx.project.add_case(path)
        self._remember_cases()
        self.case_tab.refresh()
        self.refresh_case()

    def remove_case(self, path: Path) -> None:
        self.ctx.project.remove_case(path)
        self._remember_cases()
        self.case_tab.refresh()
        self.refresh_case()

    def set_active_case(self, stored: str) -> None:
        self.ctx.project.active_case = stored
        self._remember_cases()
        self.case_tab.refresh()
        self.refresh_case()

    # -- capabilities -------------------------------------------------------------
    def refresh_case(self) -> None:
        """Re-read the capability matrix and bring every tab into line with it.

        Nothing here touches the executable on the GUI thread. Resolving *where* axqua
        is can itself mean running ``--version`` against three candidate paths, so that
        happens inside the background call too, and a missing executable is reported
        through the same error path as any other failure.
        """
        case = self.ctx.project.active_case_path()
        if case is None:
            self._apply_case_view(None)
            return
        from ..core.tasks import run_async
        client = self.ctx.client
        run_async("aXqua: reading what this case can do",
                  lambda: client.case_status(case),
                  on_success=lambda payload: self._case_status_arrived(
                      case, CaseView.from_payload(payload or {})),
                  on_error=lambda exc: self.ctx.error(user_text(exc)), owner=self)

    def _read_case_once(self) -> None:
        """After a check of the axqua program: read the active case unless it is read already (the Check button probes again)."""
        if self.ctx.case_view is None:
            self.refresh_case()

    def _case_status_arrived(self, case: Path, view: CaseView) -> None:
        if case != self.ctx.project.active_case_path():
            return                  # the answer of a case that is no longer the active one
        self._apply_case_view(view)
        if not self.jobs_tab.listed:
            # A job outlives QGIS: after a restart, the list and the steps of the workflow show it without a click on Refresh. Asked here because axqua has just answered.
            self.jobs_tab.refresh()
        self._check_environments(case)

    def _check_environments(self, case: Path) -> None:
        """Ask again, this time with ``--check-env``.

        Two calls rather than one because they answer at different speeds: the capability
        matrix is a few file stats and must not wait, while probing a solver environment
        sources a shell profile and can take seconds. So the tabs fill immediately and
        "checking the environment..." is replaced when the answer arrives.
        """
        from ..core.tasks import run_async
        client = self.ctx.client
        run_async("aXqua: checking the solver environments",
                  lambda: client.case_status(case, check_env=True),
                  on_success=lambda payload: self._env_checked(
                      case, CaseView.from_payload(payload or {})),
                  # A failed environment probe is not worth a banner: the tabs are
                  # already filled and everything except the one status line works.
                  on_error=lambda exc: log_message(
                      f"environment check failed: {user_text(exc)}", WARNING),
                  owner=self)

    def _env_checked(self, case: Path, view: CaseView) -> None:
        if case != self.ctx.project.active_case_path():
            return
        if self.ctx.case_view is not None:
            self.ctx.case_view = view
            self.ctx.apply_display(view)
        self.case_tab.show_capabilities(view)

    def _apply_case_view(self, view: CaseView | None) -> None:
        self.ctx.case_view = view
        self.ctx.apply_display(view)
        self.case_tab.show_capabilities(view)
        for page in self.pages.values():
            if hasattr(page, "apply"):
                page.apply(view)
        if self.workflow_window is not None and not is_deleted(self.workflow_window) and self.workflow_window.isVisible():
            self.workflow_window.refresh()

    def profile_changed(self, profile) -> None:
        for page in self.pages.values():
            if hasattr(page, "show_profile"):
                page.show_profile(profile)

    def software_found(self, overview) -> None:
        """Tell the pages which programs aXqua found on this computer by itself, so
        that they work before a profile names them."""
        found: dict = {}
        for entry in (overview or {}).get("targets") or []:
            found.update(entry.get("installed") or {})
        for page in self.pages.values():
            if hasattr(page, "show_detected"):
                page.show_detected(found)

    # -- actions ------------------------------------------------------------------
    def open_settings(self) -> None:
        dialog = SettingsDialog(self)
        if exec_dialog(dialog):
            values = dialog.values()
            self.ctx.client = RunnerClient(values["executable"] or None)
            help_pages.configure(None)      # asked again with the new program
            self.configuration_tab.check_runner()

    def submit(self, kinds, options: dict | None = None) -> None:
        """Submit one job, or several of the active case in the order given.

        Several jobs are handed over one after the other in **one** background call, so
        that their tickets are written in this order: jobs of one case start in the
        order they were submitted.
        """
        client = self.ctx.client_or_warn()
        config = self.ctx.active_case_or_warn()
        if client is None or config is None or not kinds:
            return
        kinds = list(kinds)

        def work():
            submitted, warned = [], []
            for kind in kinds:
                data = client.submit(config, kind,
                                     options=options if len(kinds) == 1 else None)
                submitted.append(str((data or {}).get("job_id") or ""))
                warned += submit_warnings(data)
            return submitted, warned

        from ..core.tasks import run_async
        run_async("aXqua: submitting " + ", ".join(kinds), work,
                  on_success=self._submitted,
                  on_error=lambda exc: self.ctx.error(user_text(exc)), owner=self)

    def _submitted(self, result) -> None:
        job_ids, warned = result
        count = len(job_ids)
        text = ((f"Submitted {job_ids[0]}." if count == 1 else
                 f"Submitted {count} jobs. Each waits for the one before it.")
                + " They keep running if you close QGIS.")
        # A warning of the submit (a process count fitted to the installation) is shown with it, not only in axqua's stderr.
        if warned:
            self.ctx.warn(" ".join([text, *warned]))
        else:
            self.ctx.info(text)
        self.job_submitted(job_ids[-1] if job_ids else "")

    def job_submitted(self, job_id: str) -> None:
        # The job list is below every tab, so there is nowhere to switch to.
        self.jobs_tab.refresh()

    def _jobs_changed(self, ended: list) -> None:
        """Read the active case again when one of its jobs has ended: what is built and what has results is different now."""
        case = self.ctx.project.active_case_path()
        if any(job.belongs_to(case) for job in ended):
            self.refresh_case()
        window = self.workflow_window
        if window is not None and not is_deleted(window) and window.isVisible():
            window.show_jobs()

    def load_latest_results(self, kind: str) -> None:
        """Load the newest completed job of *kind* for the active case."""
        jobs = [j for j in self.jobs_tab.table_model
                if j.state == "COMPLETED" and (not kind or j.kind == kind)]
        if not jobs:
            self.ctx.warn("No completed job of that kind yet. Refresh the job list if "
                          "one finished while this was open.")
            return
        newest = max(jobs, key=lambda j: j.finished or j.updated or "")
        self.jobs_tab.select(newest.job_id)
        self.jobs_tab._load_results()


def _qt():
    from qgis.PyQt.QtCore import Qt
    return Qt


def _stored_cases() -> str:
    from qgis.PyQt.QtCore import QSettings

    return str(QSettings().value(project_io.SETTINGS_KEY, "") or "")
