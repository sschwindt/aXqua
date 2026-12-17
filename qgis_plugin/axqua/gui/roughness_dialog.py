"""The window *Bed roughness*: a first value of ks from one grain size, entered for the whole bed.

It computes nothing itself. *Estimate* shows what ``axqua roughness`` answers, with the calculation line by line, and *Enter in the case* sends the same entries again with ``--apply``, so that the value in the case is the one that was shown.
"""

from __future__ import annotations

import html
from pathlib import Path

from qgis.PyQt.QtWidgets import QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTextBrowser, QVBoxLayout

from ..core.runner_client import user_text
from ..core.tasks import run_async
from . import help as help_pages
from .style import REQUIRED_STYLE, mark_required

SIZES = (("dm", "Mean diameter dm"), ("d50", "D50 (half of the grains are finer)"), ("d84", "D84"), ("d90", "D90"))
BEDS = (("auto", "Choose by the grain size"), ("plane", "Plane bed, no distinct forms"), ("ripples", "Sand with ripples"), ("dunes", "Sand with dunes"),
        ("riffle-pool", "Gravel with riffles and pools"), ("step-pool", "Boulders with steps and pools"))
RESOLVED = (("", "Decide by their length and the cell size"), ("yes", "Yes, nothing is added"), ("no", "No, add their resistance"))
#: ``option -> (label, tooltip)`` of the entries that may stay empty.
OPTIONAL = {
    "depth": ("Mean water depth [m]", "Needed for dunes, and to verify that the water is deeper than the roughness"),
    "velocity": ("Mean flow velocity [m/s]", "Refines the estimate for ripples and dunes"),
    "width": ("Channel width [m]", "The spacing of riffles is about six channel widths"),
    "form-height": ("Height of the forms [m]", "Steps, riffles or dunes; empty: the usual height"),
    "form-length": ("Spacing of the forms [m]", "From one form to the next; empty: the usual spacing"),
}
INTRO = ("The estimate is a start for a model without measurements. One value is entered for all roughness zones, with a range that the calibration "
         "can vary. It replaces the values in the roughness table; the table from before is kept as a copy that ends with .bak.")


class RoughnessDialog(QDialog):
    """Estimates the bed roughness of one case and enters it."""

    def __init__(self, context, case: Path, parent=None) -> None:
        super().__init__(parent)
        self.ctx = context
        self.case = Path(case)
        self.shown: dict | None = None              # the entries of the estimate that is on the screen
        self.setWindowTitle(f"Bed roughness - {self.case.stem}")
        self.resize(620, 620)
        layout = QVBoxLayout(self)
        intro = QLabel(INTRO)
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()
        self.grain = QLineEdit()
        self.grain.setPlaceholderText("for example 32")
        grain_label = QLabel("Representative grain size [mm]")
        mark_required(grain_label, True)
        form.addRow(grain_label, self.grain)
        self.size = self._choice(SIZES)
        form.addRow("The size is the", self.size)
        self.bed = self._choice(BEDS)
        form.addRow("State of the bed", self.bed)
        self.entries: dict[str, QLineEdit] = {}
        for key, (label, tip) in OPTIONAL.items():
            entry = QLineEdit()
            entry.setPlaceholderText("optional")
            entry.setToolTip(tip)
            entry.textChanged.connect(self._changed)
            self.entries[key] = entry
            form.addRow(label, entry)
        self.resolved = self._choice(RESOLVED)
        self.resolved.setToolTip("Forms that the terrain model shows and the mesh resolves slow the water down in the model already")
        form.addRow("Does the model resolve the forms?", self.resolved)
        self.grain.textChanged.connect(self._changed)
        for box in (self.size, self.bed, self.resolved):
            box.currentIndexChanged.connect(self._changed)
        layout.addLayout(form)

        self.value = QLabel()
        self.value.setStyleSheet(REQUIRED_STYLE)
        layout.addWidget(self.value)
        self.answer = QTextBrowser()
        layout.addWidget(self.answer, 1)

        row = QHBoxLayout()
        self.estimate_button = self._button(row, "Estimate", self.estimate)
        self.apply_button = self._button(row, "Enter in the case", self.apply)
        row.addStretch(1)
        self._button(row, "Help", lambda: help_pages.open_window_help("roughness-estimate"))
        self._button(row, "Close", self.close)
        layout.addLayout(row)
        self.estimate_button.setDefault(True)
        self._changed()

    @staticmethod
    def _choice(entries) -> QComboBox:
        box = QComboBox()
        for key, text in entries:
            box.addItem(text, key)
        return box

    @staticmethod
    def _button(row, text: str, slot) -> QPushButton:
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.clicked.connect(lambda _checked=False: slot())
        row.addWidget(button)
        return button

    # -- the entries ------------------------------------------------------------------
    def options(self) -> dict[str, str]:
        """The options of ``axqua roughness``. A decimal comma is read as a point, which a German keyboard makes likely."""
        numbers = {"grain-size": self.grain, **self.entries}
        texts = {key: entry.text().strip().replace(",", ".") for key, entry in numbers.items()}
        for key, text in texts.items():
            if text:
                try:
                    float(text)
                except ValueError:
                    label = "The grain size" if key == "grain-size" else OPTIONAL[key][0]
                    raise ValueError(f"{label}: {text!r} is not a number.") from None
        return {**texts, "size": self.size.currentData(), "bed": self.bed.currentData(), "forms-resolved": self.resolved.currentData()}

    def _changed(self, *_args) -> None:
        """An estimate belongs to the entries it was made with, so a change takes it off the screen."""
        self.shown = None
        self.value.clear()
        self.answer.clear()
        self.estimate_button.setEnabled(bool(self.grain.text().strip()))
        self.apply_button.setEnabled(False)

    # -- asking axqua -----------------------------------------------------------------
    def _ask(self, options: dict, *, apply: bool) -> None:
        client = self.ctx.client_or_warn()
        if client is None:
            return
        self.estimate_button.setEnabled(False)
        self.apply_button.setEnabled(False)
        run_async("aXqua: estimating the bed roughness", lambda: client.roughness(self.case, options, apply=apply),
                  on_success=lambda data: self._arrived(options, data or {}), on_error=self._failed, on_cancel=lambda: self.estimate_button.setEnabled(True), owner=self)

    def estimate(self) -> None:
        try:
            options = self.options()
        except ValueError as exc:
            self._say(str(exc))
            return
        self._ask(options, apply=False)

    def apply(self) -> None:
        if self.shown is not None:
            self._ask(self.shown, apply=True)

    def _failed(self, exc: Exception) -> None:
        self.estimate_button.setEnabled(True)
        self.apply_button.setEnabled(self.shown is not None)
        self._say(user_text(exc))

    def _say(self, text: str) -> None:
        self.answer.setPlainText(text)

    def _arrived(self, options: dict, data: dict) -> None:
        self.estimate_button.setEnabled(True)
        try:
            current = self.options()
        except ValueError:
            current = None
        applied = data.get("applied")
        if current != options and not applied:
            return                                  # the entries were changed while axqua computed
        self.shown = options
        self.value.setText(f"ks = {data['ks']:g} m, range for the calibration {data['ks_min']:g} to {data['ks_max']:g} m")
        parts = ["<ul>" + "".join(f"<li>{html.escape(line)}</li>" for line in data.get("steps") or []) + "</ul>"]
        parts += [f"<p>{html.escape(note)}</p>" for note in data.get("notes") or []]
        if applied:
            zones = applied.get("zones") or []
            where = "for the roughness zones " + ", ".join(map(str, zones)) if zones else "for the whole bed"
            parts.append(f"<p><b>Entered {where}.</b> Build the model again to use it.</p>")
        self.answer.setHtml("".join(parts))
        self.apply_button.setEnabled(not applied)
        if applied:
            self.ctx.refresh_case()


__all__ = ["RoughnessDialog"]
