"""The box *Survey planner* on the *Calibration & validation* tab.

It stands above the calibration, because that is the order of the work: plan the survey, measure, calibrate, validate. The box only opens the windows (:mod:`.survey_wizard` before the survey, :mod:`.surface_dialog` after a survey of the water surface). The window is not modal: the access points of the survey are set on the map while it is open, so the box keeps it and brings it to the front when it is asked for again.
"""

from __future__ import annotations

from pathlib import Path

from qgis.PyQt.QtWidgets import QGroupBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from ..compat import is_deleted

INTRO = ("Before the field work: where does the calibration need measurements, and how long does the survey take? The planner places measurements in every roughness zone and where the other "
         "calibration parameters act, and plans a ground-based survey with a velocity probe, drone videos, drifting kayaks, or a survey of the water temperature or the riverbed sediment, "
         "with a map and a one-page factsheet for the field.")
NEEDS = "It plans in the water of the steady run, so build the model and run the steady simulation at the discharge you expect on the survey day first."
#: The same for a case in hydrology mode, which has no steady run and no water to wade in.
CATCHMENT_INTRO = ("Before the field work: how few measurements describe the soil of the catchment, and where? The planner divides it into parts of the same soil and land cover, and plans readings of the soil "
                   "moisture, soil cores, infiltration tests, a rain gauge and runoff stations at the outflow lines, with a map and a one-page factsheet for the field.")
CATCHMENT_NEEDS = "It plans on the result of the hydrology run, so build the model and simulate a first storm with estimated values first."


class SurveyBox(QGroupBox):
    """Opens the Survey planner for the active case."""

    def __init__(self, context, parent=None) -> None:
        super().__init__("Survey planner", parent)
        self.ctx = context
        self.wizard = None
        self.surface = None
        layout = QVBoxLayout(self)
        self.texts = (QLabel(INTRO), QLabel(NEEDS))
        for label in self.texts:
            label.setWordWrap(True)
            layout.addWidget(label)
        row = QHBoxLayout()
        self.open_button = QPushButton("Survey planner...")
        self.open_button.clicked.connect(self.open_wizard)
        row.addWidget(self.open_button)
        self.surface_button = QPushButton("Surface velocity...")
        self.surface_button.setToolTip("After a drone or kayak survey: convert velocities of the water surface into calibration points")
        self.surface_button.clicked.connect(self.open_surface)
        row.addWidget(self.surface_button)
        row.addStretch(1)
        layout.addLayout(row)

    def set_catchment(self, catchment: bool) -> None:
        """Describe the survey of a catchment or that of a river; only a river has a surface velocity."""
        for label, text in zip(self.texts, (CATCHMENT_INTRO, CATCHMENT_NEEDS) if catchment else (INTRO, NEEDS)):
            label.setText(text)
        self.surface_button.setVisible(not catchment)

    def _case(self) -> Path | None:
        path = self.ctx.project.active_case_path()
        return Path(path) if path else None

    def open_surface(self):
        """Show the window that converts surface velocities for the active case."""
        from .surface_dialog import SurfaceDialog

        case = self._case()
        if case is None:
            self.ctx.warn("Add a case on the tab Case Setup first.")
            return None
        if self.surface is not None and not is_deleted(self.surface):
            self.surface.close()
            self.surface.deleteLater()
        self.surface = SurfaceDialog(self.ctx, case, parent=self.window())
        self.surface.show()
        return self.surface

    def open_wizard(self):
        """Show the planner of the active case; the one that is open already where it is for that case."""
        from .survey_wizard import SurveyWizard

        case = self._case()
        if case is None:
            self.ctx.warn("Add a case on the tab Case Setup first.")
            return None
        if self.wizard is not None and not is_deleted(self.wizard):
            if self.wizard.case == case and self.wizard.isVisible():
                self.wizard.raise_()
                self.wizard.activateWindow()
                return self.wizard
            self.wizard.close()
            self.wizard.deleteLater()
        iface = getattr(self.ctx, "iface", None)
        try:
            parent = iface.mainWindow() if iface is not None else None
        except (AttributeError, RuntimeError):
            parent = None
        self.wizard = SurveyWizard(self.ctx, case, parent or self.window())
        self.wizard.show()
        return self.wizard
