"""The window *Ecohydraulics*: habitat, stranding, the way upstream and restoration measures of one case.

It computes nothing itself. The entries are saved in the block ``ecohydraulics`` of the case, ``axqua eco`` evaluates, and the window shows its answer, its figure and its map layers. The simulations it starts are jobs like all others (tab *Jobs*).
"""

from __future__ import annotations

import html
from pathlib import Path

from qgis.PyQt.QtCore import Qt, QUrl
from qgis.PyQt.QtGui import QDesktopServices, QPixmap
from qgis.PyQt.QtWidgets import (QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QSplitter,
                                 QTabWidget, QTextBrowser, QVBoxLayout, QWidget)

from ..compat import enum_value, exec_dialog
from ..core import eco
from ..core.runner_client import user_text
from ..core.tasks import run_async
from . import help as help_pages
from . import structure_layers

TABS = ("Discharges", "Habitat", "Stranding", "Passage", "Restoration")
INTRO = {
    "Discharges": "Habitat, pools and the way upstream change with the discharge. aXqua simulates each of these discharges until it is steady, starting from the steady result of the case. Choose at least five, from low flow to the highest discharge of interest.",
    "Habitat": "Choose the lifestages. A place is suitable where depth and velocity suit the fish. The two flow regimes are optional: they show what a power plant or a diversion takes away.",
    "Stranding": "The first part finds pools that are cut off when the discharge falls, and places that the fish can only leave through water that is too fast for it. The falling rate needs the unsteady simulation of an event.",
    "Passage": "aXqua looks for the way upstream that takes the least strength, for the mean flow and for fish that keep to the bed. Without lines, the way leads from the outflow to the inflow of the model.",
    "Restoration": "Draw a measure as a polygon and enter by how much it raises (+) or lowers (-) the bed, or the level of the new bed. aXqua writes a case of its own for the changed river. Build it, simulate it with the same discharges, and compare.",
}


def _spin(low: float, high: float, step: float, decimals: int, unit: str) -> QDoubleSpinBox:
    box = QDoubleSpinBox()
    box.setDecimals(decimals)
    box.setRange(low, high)
    box.setSingleStep(step)
    box.setSuffix(f" {unit}")
    return box


class EcoDialog(QDialog):
    """The five parts of the ecohydraulics of one case."""

    def __init__(self, context, case: Path, parent=None) -> None:
        super().__init__(parent)
        self.ctx, self.case = context, Path(case)
        self.info: dict = {}
        self.data: dict = {}
        self.answers: dict[str, dict] = {}
        #: The entries as the case has them; None until the case was read. Without them nothing is saved: an empty window would empty the case.
        self.read: dict | None = None
        #: What the entries showed when the case was read or saved last.
        self._as_read: list = []
        self._before: list[float] = []
        self._why = ""
        self._pixmap: QPixmap | None = None
        self.setWindowTitle(f"Ecohydraulics - {self.case.stem}")
        self.resize(820, 860)
        layout = QVBoxLayout(self)
        self.splitter = QSplitter(enum_value(Qt, "Orientation.Vertical", "Vertical"))
        layout.addWidget(self.splitter, 1)
        self.tabs = QTabWidget()
        self.splitter.addWidget(self.tabs)
        for name, page in zip(TABS, (self._discharges(), self._habitat(), self._stranding(), self._passage(), self._restoration())):
            self.tabs.addTab(page, name)
        below = QWidget()
        lower = QVBoxLayout(below)
        lower.setContentsMargins(0, 0, 0, 0)
        self.answer = QTextBrowser()
        lower.addWidget(self.answer, 1)
        self.figure = QLabel()
        self.figure.setAlignment(enum_value(Qt, "AlignmentFlag.AlignCenter", "AlignCenter"))
        self.figure.setMinimumHeight(10)
        lower.addWidget(self.figure, 2)
        self.splitter.addWidget(below)
        self.splitter.setSizes([380, 480])
        row = QHBoxLayout()
        self.map_button = self._button(row, "Add to the map", self.add_to_map)
        self.figure_button = self._button(row, "Open the figure", self.open_figure)
        self.folder_button = self._button(row, "Open the folder", self.open_folder)
        row.addStretch(1)
        self._button(row, "Help", lambda: help_pages.open_window_help("ecohydraulics"))
        self._button(row, "Close", self.close)
        layout.addLayout(row)
        self.tabs.currentChanged.connect(lambda _index: self._show_answer())
        self._show_answer()
        self.refresh()

    # -- the pages --------------------------------------------------------------------
    @staticmethod
    def _button(row, text: str, slot, tip: str = "") -> QPushButton:
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.setToolTip(tip)
        button.clicked.connect(lambda _checked=False: slot())
        row.addWidget(button)
        return button

    @staticmethod
    def _page(name: str) -> tuple[QWidget, QVBoxLayout, QFormLayout]:
        page = QWidget()
        layout = QVBoxLayout(page)
        intro = QLabel(INTRO[name])
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        layout.addLayout(form)
        return page, layout, form

    def _file_row(self, form, label: str, layer: str, what: str) -> QLineEdit:
        """An entry for a layer with the buttons *Draw* (a new layer in the map) and *Choose*."""
        entry = QLineEdit()
        row = QHBoxLayout()
        row.addWidget(entry, 1)
        self._button(row, "Draw", lambda: self.draw(layer, entry), f"Create an empty layer for {what} and open it in the map")
        self._button(row, "Choose", lambda: self._choose(entry))
        holder = QWidget()
        row.setContentsMargins(0, 0, 0, 0)
        holder.setLayout(row)
        form.addRow(label, holder)
        return entry

    def _discharges(self) -> QWidget:
        page, layout, form = self._page("Discharges")
        self.discharges = QLineEdit()
        self.discharges.setPlaceholderText("for example 2, 5, 10, 25, 50")
        self.discharges.editingFinished.connect(self._discharges_changed)
        form.addRow("Discharges [m3/s]", self.discharges)
        self.levels = QLineEdit()
        self.levels.setPlaceholderText("optional, one for each discharge")
        self.levels.setToolTip("For a case that prescribes its outflow level. Without an entry, aXqua shifts the level of the case along a rating curve that it derives from the outflow section.")
        form.addRow("Outflow levels [m]", self.levels)
        self.states = QLabel()
        self.states.setWordWrap(True)
        form.addRow("State", self.states)
        row = QHBoxLayout()
        self.simulate_button = self._button(row, "Simulate the discharges", self.simulate, "Start the job Series of discharges. Discharges that are simulated already are not repeated.")
        self._button(row, "Refresh", self.read_again, "Save the changed entries, and read the case and its simulated discharges again")
        row.addStretch(1)
        layout.addLayout(row)
        layout.addStretch(1)
        return page

    def _habitat(self) -> QWidget:
        page, layout, form = self._page("Habitat")
        self.stages = QListWidget()
        form.addRow("Lifestages", self.stages)
        self.grain_zones = self._file_row(form, "Grain size of the bed", "grain-zones", "the grain size of the bed, which decides for spawning grounds")
        self.natural, self.present = QLineEdit(), QLineEdit()
        for entry, label in ((self.natural, "Natural regime, low and high [m3/s]"), (self.present, "Present regime, low and high [m3/s]")):
            entry.setPlaceholderText("optional, for example 3.5, 25")
            form.addRow(label, entry)
        row = QHBoxLayout()
        self._button(row, "Evaluate the habitat", lambda: self.evaluate("Habitat", "habitat"))
        row.addStretch(1)
        layout.addLayout(row)
        return page

    def _stranding(self) -> QWidget:
        page, layout, form = self._page("Stranding")
        self.stranding_depth = _spin(0.005, 2.0, 0.01, 3, "m")
        form.addRow("Depth the fish needs to leave", self.stranding_depth)
        self.stranding_speed = _spin(0.0, 10.0, 0.05, 2, "m/s")
        self.stranding_speed.setSpecialValueText("the flow is not considered")
        self.stranding_speed.setToolTip("Water that is faster takes the fish along. 0.58 m/s is for young Chinook salmon (Larrieu and Pasternack 2021). At 0, only the depth decides.")
        form.addRow("Speed the fish can swim", self.stranding_speed)
        self.base, self.peak = _spin(0.0, 1e5, 1.0, 2, "m3/s"), _spin(0.0, 1e5, 1.0, 2, "m3/s")
        self.rise, self.hold, self.fall = (_spin(1.0, 1e4, 5.0, 0, "min") for _ in range(3))
        for box, value in ((self.rise, 15), (self.hold, 120), (self.fall, 15)):
            box.setValue(value)
        for label, box in (("Event: low discharge", self.base), ("Event: high discharge", self.peak), ("Event: rise within", self.rise), ("Event: hold for", self.hold), ("Event: fall within", self.fall)):
            form.addRow(label, box)
        row = QHBoxLayout()
        self._button(row, "Evaluate the stranding", lambda: self.evaluate("Stranding", "stranding"))
        self._button(row, "Enter the event in the case", self.enter_event, "Write the hydrograph of the event and enter it as the inflow series of the case")
        self.event_button = self._button(row, "Simulate the event", self.simulate_event, "Start the unsteady 2D simulation, with the calibrated values where the case is calibrated")
        row.addStretch(1)
        layout.addLayout(row)
        layout.addStretch(1)
        return page

    def _passage(self) -> QWidget:
        page, layout, form = self._page("Passage")
        self.fish = QComboBox()
        form.addRow("Fish", self.fish)
        self.fish_length = _spin(0.02, 3.0, 0.05, 3, "m")
        form.addRow("Body length", self.fish_length)
        self.share = QComboBox()
        for value in (50, 75, 95):
            self.share.addItem(f"{value} %", value)
        form.addRow("Share of the fish that have to pass", self.share)
        self.region = QComboBox()
        form.addRow("Limits of the fish region", self.region)
        self.route_lines = self._file_row(form, "Start and target", "route-lines", "a line where the fish start and one they want to reach")
        self.result = QComboBox()
        self.result.addItem("All simulated discharges (TELEMAC)", "")
        form.addRow("Result", self.result)
        row = QHBoxLayout()
        self._button(row, "Look for the way", lambda: self.evaluate("Passage", "passage", {"result": self.result.currentData()}))
        row.addStretch(1)
        layout.addLayout(row)
        layout.addStretch(1)
        return page

    def _restoration(self) -> QWidget:
        page, layout, form = self._page("Restoration")
        self.variant_name = QLineEdit()
        self.variant_name.setPlaceholderText("for example side channel")
        form.addRow("Name of the variant", self.variant_name)
        self.measures = self._file_row(form, "Measures", "measures", "the measures")
        row = QHBoxLayout()
        self.variant_button = self._button(row, "New case with the measures", self.new_variant)
        self.compare_button = self._button(row, "Compare with the river before", lambda: self.evaluate("Restoration", "compare"), "For the case of a variant, after its discharges were simulated")
        row.addStretch(1)
        layout.addLayout(row)
        layout.addStretch(1)
        return page

    def show_tab(self, name: str) -> None:
        if name in TABS:
            self.tabs.setCurrentIndex(TABS.index(name))

    # -- the case ---------------------------------------------------------------------
    def refresh(self) -> None:
        """Read the case, and what aXqua knows about its fish and its discharges."""
        client = self.ctx.client_or_warn()
        if client is None:
            return
        case = self.case
        run_async("aXqua: reading the ecohydraulics of the case", lambda: (client.case_read(case).get("data") or {}, client.eco("info", case)), on_success=lambda answer: self._filled(case, answer), on_error=self._failed, owner=self)

    def _discharges_changed(self) -> None:
        """Every outflow level stays with its discharge."""
        try:
            now = eco.numbers(self.discharges.text(), "Discharges")
        except ValueError:                              # said when it is saved
            return
        if now != self._before:
            self.levels.setText(eco.moved_levels(self._before, self.levels.text(), now))
            self._before = now

    def _filled(self, case: Path, answer) -> None:
        if case != self.case:                           # a late answer about the case before
            return
        self.data, self.info = answer
        block = self.data.get("ecohydraulics") or {}
        self.discharges.setText(eco.shown(block.get("discharges")))
        self.levels.setText(eco.shown(block.get("outflow_levels")))
        self.states.setText("\n".join(eco.states(self.info)) or "No discharge is entered yet.")
        chosen = {str(name).strip().lower() for name in eco.entries(block.get("species"))}
        self.stages.clear()
        checked, unchecked, checkable = (enum_value(Qt, "CheckState.Checked", "Checked"), enum_value(Qt, "CheckState.Unchecked", "Unchecked"), enum_value(Qt, "ItemFlag.ItemIsUserCheckable", "ItemIsUserCheckable"))
        for stage in self.info.get("stages") or []:
            item = QListWidgetItem(stage["key"].replace("/", ", "))
            item.setData(enum_value(Qt, "ItemDataRole.UserRole", "UserRole"), stage["key"])
            item.setToolTip(stage.get("source") or "")
            item.setFlags(item.flags() | checkable)
            item.setCheckState(checked if stage["key"].lower() in chosen or stage["species"].lower() in chosen else unchecked)
            self.stages.addItem(item)
        self.natural.setText(eco.shown(block.get("reference_regime")))
        self.present.setText(eco.shown(block.get("present_regime")))
        self.grain_zones.setText(str(block.get("grain_zones") or ""))
        self.stranding_depth.setValue(float(block.get("stranding_depth") or 0.06))
        speed = block.get("stranding_speed")
        self.stranding_speed.setValue(0.58 if speed is None else float(speed))
        if self.peak.value() == 0:                      # a first proposal for the event: the present regime, else the range of the discharges
            known = [v for v in map(eco.number, eco.entries(block.get("present_regime")) or eco.entries(block.get("discharges"))) if v is not None] or [0.0]
            self.base.setValue(min(known))
            self.peak.setValue(max(known))
        self._fill(self.fish, [(name, name) for name in self.info.get("swimmers") or []], block.get("fish") or "brown trout")
        self.fish_length.setValue(float(block.get("fish_length") or 0.30))
        self.share.setCurrentIndex(max(self.share.findData(int(block.get("fish_share") or 75)), 0))
        self._fill(self.region, [("do not compare", "")] + [(name, name) for name in self.info.get("regions") or {}], block.get("fish_region") or "")
        self.route_lines.setText(str(block.get("route_lines") or ""))
        views = [("All simulated discharges (TELEMAC)", "")] + [(f"OpenFOAM: {Path(p).parent.name}", p) for p in self.info.get("views") or []]
        self._fill(self.result, views, self.result.currentData() or "")
        self.compare_button.setEnabled(bool(block.get("variant_of")))
        self.variant_button.setEnabled(not block.get("variant_of"))
        try:
            self._before = eco.numbers(self.discharges.text(), "Discharges")
            self.read = self.settings()
        except ValueError as exc:                       # an entry of the case that is no number: everything is written when it is mended
            self.read = {}
            self._say(str(exc))
        self._as_read = self._raw()

    @staticmethod
    def _fill(box: QComboBox, entries, current) -> None:
        box.clear()
        for text, value in entries:
            box.addItem(text, value)
        box.setCurrentIndex(max(box.findData(current), 0))

    def _raw(self) -> list:
        """What the entries show, whether it can be read or not."""
        checked = enum_value(Qt, "CheckState.Checked", "Checked")
        texts = [entry.text().strip() for entry in (self.discharges, self.levels, self.grain_zones, self.natural, self.present, self.route_lines)]
        return texts + [self.stages.item(i).checkState() == checked for i in range(self.stages.count())] + [self.stranding_depth.value(), self.stranding_speed.value(), self.fish.currentData(), self.fish_length.value(), self.share.currentData(), self.region.currentData()]

    def unsaved(self) -> bool:
        """Whether the entries were changed since the case was read or saved."""
        return self.read is not None and self._raw() != self._as_read

    def read_again(self) -> None:
        if self.unsaved():
            self.save(self.refresh)
        else:
            self.refresh()

    def _ask(self) -> str:
        """What to do with changed entries when the window closes: save, discard or stay."""
        box = QMessageBox(self)
        box.setWindowTitle(self.windowTitle())
        box.setText(f"Some entries were changed and are not saved in {self.case.name}.")
        role = lambda name: enum_value(QMessageBox, f"ButtonRole.{name}", name)  # noqa: E731
        answers = {"save": box.addButton("Save", role("AcceptRole")), "discard": box.addButton("Close without saving", role("DestructiveRole")), "stay": box.addButton("Keep editing", role("RejectRole"))}
        exec_dialog(box)
        return next((name for name, button in answers.items() if button is box.clickedButton()), "stay")

    def reject(self) -> None:
        """Close, by the button, the frame of the window or the Escape key."""
        if self.unsaved():
            answer = self._ask()
            if answer == "save":
                self.save(self.reject)                  # closes when the case is written, and stays open where an entry is wrong
            if answer != "discard":
                return
            self._as_read = self._raw()
        super().reject()

    def settings(self) -> dict:
        """The entries of the window as settings of the case; raises ``ValueError`` with a sentence for the user."""
        role, checked = enum_value(Qt, "ItemDataRole.UserRole", "UserRole"), enum_value(Qt, "CheckState.Checked", "Checked")
        items = [self.stages.item(i) for i in range(self.stages.count())]
        discharges = eco.numbers(self.discharges.text(), "Discharges")
        return {
            "discharges": discharges, "outflow_levels": eco.outflow_levels(self.levels.text(), discharges),
            "species": [item.data(role) for item in items if item.checkState() == checked],
            "grain_zones": self.grain_zones.text().strip(),
            "reference_regime": eco.numbers(self.natural.text(), "Natural regime", count=2),
            "present_regime": eco.numbers(self.present.text(), "Present regime", count=2),
            "stranding_depth": round(self.stranding_depth.value(), 3), "stranding_speed": round(self.stranding_speed.value(), 2),
            "fish": self.fish.currentData(), "fish_length": round(self.fish_length.value(), 3), "fish_share": self.share.currentData(), "fish_region": self.region.currentData(),
            "route_lines": self.route_lines.text().strip(),
        }

    def save(self, then) -> None:
        """Write the entries that were changed into the case file, and *then* go on."""
        client = self.ctx.client_or_warn()
        if client is None:
            return
        if self.read is None:
            self._say(f"{self.case.name} has not been read yet, so nothing was saved or started. " + (self._why or "Wait a moment, or click Refresh on the tab Discharges."))
            return
        self._discharges_changed()
        try:
            settings = self.settings()
        except ValueError as exc:
            self._say(str(exc))
            return
        case, new, raw = self.case, eco.changed(settings, self.read), self._raw()
        if not new:
            self._as_read = raw
            then()
            return

        def write():
            data = eco.with_settings(client.case_read(case).get("data") or {}, new)
            return client.case_write(case, data)

        def saved(_answer) -> None:
            if case == self.case:
                self.read, self._as_read = settings, raw
                then()

        run_async("aXqua: saving the ecohydraulics of the case", write, on_success=saved, on_error=self._failed, owner=self)

    # -- what the buttons do ----------------------------------------------------------
    def _is_active(self) -> bool:
        """A job is started for the active case, and this window may show another one."""
        if self.ctx.project.active_case_path() == self.case:
            return True
        self._say(f"This window belongs to {self.case.name}, and a simulation starts for the active case. Make {self.case.name} the active case on the tab Case Setup first.")
        return False

    def _submit(self, kind: str, options: dict | None = None) -> None:
        if self._is_active():
            self.ctx.submit(kind, options)

    def simulate(self) -> None:
        if not self.discharges.text().strip():
            self._say("Enter the discharges first.")
            return
        if self._is_active():
            self.save(lambda: self._submit("discharge-series"))

    def simulate_event(self) -> None:
        if self._is_active():                           # the outflow levels of the tab Discharges are part of it
            self.save(lambda: self._submit("unsteady", {"calibrated_values": True}))

    def evaluate(self, tab: str, action: str, options: dict | None = None) -> None:
        client, case = self.ctx.client, self.case

        def ask():
            self._say("aXqua is evaluating the results...")
            # aXqua writes the files anew: a layer that stays open shows what is no longer there, and Windows does not let its file be replaced
            shown = self._take_off_the_map()

            def arrived(data) -> None:
                self._back_on_the_map(shown)
                self._arrived(tab, data or {})

            def failed(exc) -> None:
                self._back_on_the_map(shown)
                self._failed(exc)

            run_async(f"aXqua: evaluating ({action})", lambda: client.eco(action, case, options), on_success=arrived, on_error=failed, on_cancel=lambda: self._back_on_the_map(shown), owner=self)

        self.save(ask)

    def enter_event(self) -> None:
        client, case = self.ctx.client, self.case
        options = {"base": self.base.value(), "peak": self.peak.value(), "rise": self.rise.value(), "hold": self.hold.value(), "fall": self.fall.value()}

        def write():
            answer = client.eco("event", case, options)
            path = Path(answer["file"])
            inflow = path.relative_to(case.parent).as_posix() if path.is_relative_to(case.parent) else str(path)
            data = client.case_read(case).get("data") or {}
            bounds = dict(data.get("boundaries") or {})
            before = bounds.get("inflow")
            if bounds.get("prescribed_flowrate") is None and answer.get("steady_discharge") is not None:
                bounds["prescribed_flowrate"] = answer["steady_discharge"]      # it was the mean of the series that the event replaces
            data["boundaries"] = bounds | {"inflow": inflow}
            client.case_write(case, data)
            return answer, before if before != inflow else None

        run_async("aXqua: writing the event", write, on_success=self._event_entered, on_error=self._failed, owner=self)

    def _event_entered(self, answer) -> None:
        data, before = answer
        text = f"The event lasts {float(data['duration']) / 3600:.1f} hours, and the discharge falls by {float(data['fall_rate']):.2g} m3/s per minute. It is the inflow series of the case now."
        if data.get("steady_discharge") is not None:
            text += f" The steady discharge of the case, {float(data['steady_discharge']):.4g} m3/s, came from the series before. It is entered as the prescribed discharge now, so the steady run stays the same."
        self._say(text + (f" Before, that was {before}." if before else "") + " Simulate the event, then evaluate the stranding again.")

    def new_variant(self) -> None:
        name, layer = self.variant_name.text().strip(), self.measures.text().strip()
        if not name or not layer:
            self._say("Give the variant a name, and draw or choose its measures.")
            return
        client, case = self.ctx.client, self.case
        path = Path(layer) if Path(layer).is_absolute() else case.parent / layer
        # the variant is a copy of the case, so the entries go into it first
        self.save(lambda: run_async("aXqua: changing the terrain", lambda: client.eco("variant", case, {"name": name, "measures": path}), on_success=self._variant_written, on_error=self._failed, owner=self))

    def _variant_written(self, data: dict) -> None:
        case = Path(data["case"])
        self._say(f"{case.name}: {data['fill']:.0f} m3 of fill and {data['excavation']:.0f} m3 of excavation. " + " ".join(data.get("values") or []) + " The new case is open. Build it, run the steady simulation and its discharges, then compare it here with the river before.")
        self.ctx.add_case(case)
        self.ctx.set_active_case(self.ctx.project.store(case))
        self.case, self.read = case, None
        self.setWindowTitle(f"Ecohydraulics - {case.stem}")
        self.answers.clear()
        self.refresh()

    def draw(self, layer: str, entry: QLineEdit) -> None:
        client, case = self.ctx.client_or_warn(), self.case
        if client is None:
            return

        def shown(answer: dict) -> None:
            path = Path(answer["path"])
            entry.setText(path.relative_to(case.parent).as_posix() if path.is_relative_to(case.parent) else str(path))
            structure_layers.show(answer, iface=self.ctx.iface)
            self._say("The layer is open for editing in the map. Draw, enter the values, and save the edits.")

        run_async("aXqua: creating the layer", lambda: client.eco("layer", case, {"layer": layer}), on_success=shown, on_error=self._failed, owner=self)

    def _choose(self, entry: QLineEdit) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose a layer", str(self.case.parent), "GeoPackage or shapefile (*.gpkg *.shp)")
        if path:
            entry.setText(Path(path).relative_to(self.case.parent).as_posix() if Path(path).is_relative_to(self.case.parent) else path)

    # -- the answers ------------------------------------------------------------------
    def _say(self, text: str) -> None:
        self.answer.setPlainText(text)
        self.figure.clear()
        self._pixmap = None

    def _failed(self, exc: Exception) -> None:
        self._why = user_text(exc) if self.read is None else ""
        self._say(user_text(exc))

    def _arrived(self, tab: str, data: dict) -> None:
        self.answers[tab] = data
        self.show_tab(tab)
        self._show_answer()

    def _current(self) -> dict:
        return self.answers.get(TABS[self.tabs.currentIndex()]) or {}

    def _show_answer(self) -> None:
        data = self._current()
        self.answer.setHtml("".join(f"<p style='margin:2px 0'>{html.escape(line)}</p>" for line in data.get("lines") or []))
        self.map_button.setEnabled(bool(eco.map_files(data.get("files"))))
        self.figure_button.setEnabled(bool(eco.figure(data.get("files"))))
        self.folder_button.setEnabled(bool(data.get("files")))
        path = eco.figure(data.get("files"))
        self._pixmap = QPixmap(path) if path else None
        self._scale()

    def _scale(self) -> None:
        if self._pixmap is None or self._pixmap.isNull():
            self.figure.clear()
            return
        self.figure.setPixmap(self._pixmap.scaled(self.figure.size(), enum_value(Qt, "AspectRatioMode.KeepAspectRatio", "KeepAspectRatio"), enum_value(Qt, "TransformationMode.SmoothTransformation", "SmoothTransformation")))

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt's name
        super().resizeEvent(event)
        self._scale()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt's name
        super().showEvent(event)
        self._scale()

    def _take_off_the_map(self, files=None) -> dict[str, dict]:
        """Remove the layers of the evaluations of this case (or of *files*) from the map: ``file -> {name of the layer: its style}``."""
        from qgis.core import QgsMapLayerStyle, QgsProject

        folder = Path(self.info["folder"]) if self.info.get("folder") else None
        taken: dict[str, dict] = {}
        for layer in list(QgsProject.instance().mapLayers().values()):
            path = layer.source().split("|")[0]
            if (path in files) if files is not None else (folder is not None and Path(path).parent == folder):
                style = QgsMapLayerStyle()
                style.readFromLayer(layer)
                taken.setdefault(path, {})[layer.name()] = style
                QgsProject.instance().removeMapLayer(layer.id())
        return taken

    def _back_on_the_map(self, taken: dict[str, dict]) -> None:
        """Load the files again whose layers were removed, with the style they had. A file that the new evaluation no longer has stays away."""
        for layer in self._load([path for path in taken if Path(path).is_file()]):
            style = taken[layer.source().split("|")[0]].get(layer.name())
            if style is not None:
                style.writeToLayer(layer)

    def add_to_map(self) -> list:
        """Put the layers of the shown evaluation on the map, in place of those from before."""
        files = eco.map_files(self._current().get("files"))
        self._take_off_the_map(files)
        return self._load(files)

    def _load(self, files) -> list:
        from qgis.core import QgsCoordinateReferenceSystem, QgsMeshLayer, QgsProject, QgsVectorLayer

        added = []
        for path in files:
            stem = Path(path).stem.replace("-", " ")
            if path.lower().endswith(".slf"):
                layers = [QgsMeshLayer(path, stem, "mdal")]
            else:
                whole = QgsVectorLayer(path, "", "ogr")         # kept: its provider goes with it
                names = [s.split("!!::!!")[1] for s in whole.dataProvider().subLayers()] if whole.isValid() else []
                layers = [QgsVectorLayer(f"{path}|layername={name}", f"{stem}: {name}" if name not in stem else stem, "ogr") for name in names]
            for layer in layers:
                if layer.isValid():
                    if not layer.crs().isValid() or path.lower().endswith(".slf"):
                        layer.setCrs(QgsCoordinateReferenceSystem(f"EPSG:{int((self.data.get('project') or {}).get('crs_epsg') or 25832)}"))
                    QgsProject.instance().addMapLayer(layer)
                    added.append(layer)
        return added

    def open_figure(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(eco.figure(self._current().get("files"))))

    def open_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(str(self._current()["files"][0])).parent)))


__all__ = ["EcoDialog", "TABS"]
