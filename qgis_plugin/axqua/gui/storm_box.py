"""Another storm over a calibrated catchment, on the *Calibration & validation* tab.

A case in hydrology mode is validated with a storm the calibration has not seen. That storm is a case of its own: the calibrated soil and roughness, with the rain, the water content at the start and the measured runoff of that storm. The box writes the case file (``axqua hydrology storm``) and opens it, and from there every tab works as for any case. Below, it shows how the last hydrology run of the open case compares with what was measured, which is the fit of a calibrated case or the validation of another storm. It takes the place of the box *Validation with data of another flow situation*, which is for rivers.
"""

from __future__ import annotations

from pathlib import Path

from qgis.PyQt.QtCore import QUrl
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import (QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                                 QPushButton, QVBoxLayout)

from ..core.runner_client import user_text
from ..core.tasks import run_async

INTRO = ("A validation runs the calibrated catchment under a storm that the calibration has "
         "not seen, and compares its runoff with what was measured then. aXqua writes a case "
         "for that storm with the calibrated soil and roughness. You give it the rain, the "
         "water content of the soil at the start and the measured runoff in the Data wizard, "
         "and then build and run it.")


def summarize(comparison: dict) -> str:
    """The comparison of the last hydrology run with the measured runoff, a line per outflow line."""
    rows = comparison.get("lines") or []
    if not rows:
        return ""
    source = comparison.get("calibrated_with") or ""
    said = ["Last hydrology run" + (f", with the values calibrated in {source}" if source else "") + ":"]
    for row in rows:
        parts = []
        for key, what in (("volume_difference", "runoff volume"), ("peak_difference", "peak"), ("sediment_difference", "sediment yield")):
            if row.get(key) is not None:
                parts.append(f"{what} {100 * float(row[key]):+.0f} %")
        if row.get("efficiency") is not None:
            parts.append(f"efficiency {float(row['efficiency']):.2f}")
        said.append(f"{row.get('line')}: " + (", ".join(parts) or "no reading during the simulation"))
    return "\n".join(said)


class StormBox(QGroupBox):
    """The case of another storm, and the comparison of the last run."""

    def __init__(self, context, parent=None) -> None:
        super().__init__("Validation with another storm", parent)
        self.ctx = context
        self.case: Path | None = None
        self.comparison: dict = {}
        layout = QVBoxLayout(self)
        intro = QLabel(INTRO)
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText("for example its date, 2024-06-02")
        form.addRow("Name of the storm", self.name)
        layout.addLayout(form)
        buttons = QHBoxLayout()
        self.new_button = QPushButton("New case for this storm")
        self.new_button.clicked.connect(self.new_storm)
        buttons.addWidget(self.new_button)
        self.figure_button = QPushButton("Open the figure")
        self.figure_button.clicked.connect(self.open_figure)
        buttons.addWidget(self.figure_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.hint = QLabel("")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.result = QLabel("")
        self.result.setWordWrap(True)
        layout.addWidget(self.result)
        self.show_info({})

    def refresh(self) -> None:
        case = self.ctx.project.active_case_path()
        self.case = Path(case) if case is not None else None
        if self.case is None or not self.case.exists():
            self.show_info({})
            return
        client, chosen = self.ctx.client, self.case
        run_async("aXqua: reading the comparison with the measured runoff",
                  lambda: client.validation_info(chosen), on_success=self.show_info,
                  on_error=lambda exc: self.show_info({}, note=user_text(exc)), owner=self)

    def show_info(self, info: dict, *, note: str = "") -> None:
        """Fill the box from ``axqua validation <case>``."""
        info = info or {}
        calibrated = bool(info.get("calibrated"))
        self.new_button.setEnabled(calibrated)
        self.comparison = info.get("runoff_comparison") or {}
        self.result.setText(summarize(self.comparison))
        self.figure_button.setEnabled(bool(self.comparison.get("figure")))
        self.hint.setText(note or ("" if calibrated or not info else
                                   "The case has no finished calibration yet, so there are no "
                                   "calibrated values for another storm."
                                   if not self.comparison.get("calibrated_with") else ""))
        self.hint.setVisible(bool(self.hint.text()))

    def new_storm(self) -> None:
        name = self.name.text().strip()
        if not name:
            self.hint.setText("Give the storm a name first.")
            self.hint.setVisible(True)
            return
        client, case = self.ctx.client, self.case
        run_async("aXqua: writing the case of the storm",
                  lambda: client.hydrology_storm(case, name), on_success=self._written,
                  on_error=lambda exc: self.ctx.error(user_text(exc)), owner=self)

    def _written(self, answer: dict) -> None:
        self.name.clear()
        case = Path(answer["case"])
        self.ctx.add_case(case)
        self.ctx.set_active_case(self.ctx.project.store(case))
        needs = ", ".join(answer.get("to_enter") or [])
        self.ctx.info(f"{case.name} is open. Enter its {needs} in the Data wizard "
                      "on the tab Simulations > Hydrology, then build and run it.")

    def open_figure(self) -> None:
        figure = str(self.comparison.get("figure") or "")
        if figure and Path(figure).is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(figure))
