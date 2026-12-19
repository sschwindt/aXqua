"""The window *Surface velocity*: the velocities of a drone or kayak survey, converted into calibration points.

It computes nothing itself. *Convert* shows what ``axqua survey surface`` answers: how the profile was found, what the measured verticals say about it, and the warnings. The points are a file of their own, and *Add to the measurement files...* opens the case settings with that file entered, where the user saves it or not.
"""

from __future__ import annotations

import html
from pathlib import Path

from qgis.PyQt.QtWidgets import QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSpinBox, QTextBrowser, QVBoxLayout, QWidget

from ..core.runner_client import user_text
from ..core.tasks import run_async
from . import help as help_pages
from .style import mark_required
from .survey_wizard import open_file

INTRO = ("Video from a drone and drifting kayaks measure the velocity at the water surface only. The calibration compares the model with the velocity at 0.6 of the water depth above the riverbed, "
         "which is lower. The conversion needs to know how the velocity changes with the depth, and only velocities measured in the water at two depths or more show that.")
LAYERS = "Point layers and tables (*.gpkg *.shp *.geojson *.csv *.xlsx);;All files (*)"


class SurfaceDialog(QDialog):
    """Converts the surface velocities of one survey for one case."""

    def __init__(self, context, case: Path, parent=None) -> None:
        super().__init__(parent)
        self.ctx = context
        self.case = Path(case)
        self.data: dict = {}                        # the answer that is on the screen
        self.setWindowTitle(f"Surface velocity - {self.case.stem}")
        self.resize(760, 640)
        layout = QVBoxLayout(self)
        intro = QLabel(INTRO)
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()
        self.field, field_row = self._file_entry("The GeoPackage that pXv wrote", "Select the surface velocities")
        label = QLabel("Surface velocities")
        mark_required(label, True)
        form.addRow(label, field_row)
        self.verticals, verticals_row = self._file_entry("optional, if the case does not name them yet", "Select the velocities measured in the water")
        self.verticals.setToolTip("Velocities measured by wading or from a boat at two depths or more. The measurement files of the case are read in any case.")
        form.addRow("Velocity profiles", verticals_row)
        self.points = QSpinBox()
        self.points.setRange(1, 1000)
        self.points.setValue(40)
        self.points.setToolTip("Neighboring velocities of one video are not independent measurements, so only some averages become calibration points")
        self.points.valueChanged.connect(self._changed)
        form.addRow("Most points", self.points)
        layout.addLayout(form)

        self.answer = QTextBrowser()
        layout.addWidget(self.answer, 1)

        row = QHBoxLayout()
        self.convert_button = self._button(row, "Convert", self.convert)
        self.figure_button = self._button(row, "Open the figure", self.open_figure)
        self.add_button = self._button(row, "Add to the measurement files...", self.add_points)
        row.addStretch(1)
        self._button(row, "Help", lambda: help_pages.open_window_help("surface-velocity"))
        self._button(row, "Close", self.close)
        layout.addLayout(row)
        self.convert_button.setDefault(True)
        self._changed()

    def _file_entry(self, hint: str, title: str) -> tuple[QLineEdit, QWidget]:
        entry = QLineEdit()
        entry.setPlaceholderText(hint)
        entry.textChanged.connect(self._changed)
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(entry, 1)

        def browse() -> None:
            chosen, _ = QFileDialog.getOpenFileName(self, title, entry.text().strip() or str(self.case.parent), LAYERS)
            if chosen:
                entry.setText(chosen)

        self._button(row, "Browse...", browse)
        return entry, holder

    @staticmethod
    def _button(row, text: str, slot) -> QPushButton:
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.clicked.connect(lambda _checked=False: slot())
        row.addWidget(button)
        return button

    # -- asking axqua -----------------------------------------------------------------
    def entries(self) -> tuple[str, list[str], int]:
        verticals = self.verticals.text().strip()
        return self.field.text().strip(), [verticals] if verticals else [], self.points.value()

    def _changed(self, *_args) -> None:
        """An answer belongs to the entries it was made with, so a change takes it off the screen."""
        self.data = {}
        self.answer.clear()
        self._enable()

    def _enable(self, busy: bool = False) -> None:
        files = self.data.get("files") or {}
        self.convert_button.setEnabled(not busy and bool(self.field.text().strip()))
        self.figure_button.setEnabled(not busy and bool(files.get("figure")))
        self.add_button.setEnabled(not busy and bool(files.get("points")))

    def convert(self) -> None:
        client = self.ctx.client_or_warn()
        if client is None:
            return
        entries = self.entries()
        self._enable(busy=True)
        self.answer.setPlainText("Converting...")
        run_async("aXqua: converting the surface velocities", lambda: client.survey_surface(self.case, *entries),
                  on_success=lambda data: self._arrived(entries, data or {}), on_error=self._failed, on_cancel=self._changed, owner=self)

    def _failed(self, exc: Exception) -> None:
        self._changed()
        self.answer.setPlainText(user_text(exc))

    def _arrived(self, entries: tuple, data: dict) -> None:
        if entries != self.entries():
            self._changed()                         # the entries were changed while axqua computed
            return
        self.data = data
        warnings = data.get("warnings") or []
        facts = [line for line in data.get("lines") or [] if not line.startswith("warning: ") and line != data.get("notice")]      # the notice is the introduction of the window
        parts = [f"<p><b>{title}</b></p><ul>" + "".join(f"<li>{html.escape(text[:1].upper() + text[1:])}</li>" for text in texts) + "</ul>"
                 for title, texts in (("Check before you use the points", warnings), ("Result", facts)) if texts]
        self.answer.setHtml("".join(parts))
        self._enable()

    # -- what to do with the answer -----------------------------------------------------
    def open_figure(self) -> None:
        open_file(self.data["files"]["figure"])

    def add_points(self) -> None:
        """The points belong to a discharge, and only the user knows whether it is the one of the case: the settings open with the file entered, and nothing is saved here."""
        if self.ctx.project.active_case_path() != self.case:
            self.ctx.warn(f"This window belongs to {self.case.name}. Make it the active case on the tab Case Setup first.")
            return
        dock = self.ctx.dock
        dock.show_section("case")
        dock.case_tab.edit_case(block="ground_truth", measurements=self.data["files"]["points"])


__all__ = ["SurfaceDialog"]
