"""The window *Workflow*: the steps of a guided workflow, which are done, and where the next one is done.

The window only guides. It knows nothing about a workflow: the phases, the steps, their texts and their states are what ``axqua workflow`` answers for the case, so a change of a workflow in aXqua needs no change here. The button of a step opens the tab, the page of the case settings or the window in which the step is done, and the window itself is not modal, so that it stays beside the panel during the work.

The states are read from the files of the case each time the case is read again (a job has ended, a setting was saved) and when the window is brought to the front, because a step can also be finished in a terminal.
"""

from __future__ import annotations

import html
import re
from pathlib import Path

from qgis.PyQt.QtCore import QEvent, Qt
from qgis.PyQt.QtGui import QBrush, QColor
from qgis.PyQt.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton, QSplitter, QTextBrowser,
                                 QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ..compat import USER_ROLE, enum_value
from ..core.job_model import step_jobs
from ..core.runner_client import user_text
from ..core.tasks import run_async
from . import help as help_pages
from . import sections
from .style import AXQUA_PURPLE, FOUND_GREEN

#: The entries of the menu *Workflows*: ``(key, entry, available)``. The menu exists before axqua has answered anything, so the list is kept here; ``test_plugin_workflows.py`` compares it with the library.
MENU_ENTRIES = (
    ("river", "I. River simulations", True),
    ("structures", "II. River simulations with hydraulic structures", True),
    ("reservoir", "III. Reservoir and lake simulations", False),
    ("catchment", "IV. Agro-hydrologic and catchment simulations", False),
    ("ecohydraulics", "V. Ecohydraulics", False),
)

#: How a state is written behind the title of a step.
STATE_TEXT = {"done": "done", "open": "", "waiting": "waiting", "skipped": "skipped", "unneeded": "not needed"}
GRAY = "#767676"


def to_html(text: str) -> str:
    """The text of a step, with the names of buttons and tabs (between asterisks) in bold."""
    return re.sub(r"\*([^*]+)\*", r"<b>\1</b>", html.escape(text))


class WorkflowWindow(QDialog):
    """One guided workflow for one case."""

    def __init__(self, context, key: str, case: Path, parent=None) -> None:
        super().__init__(parent)
        self.ctx = context
        self.key = key
        self.case = Path(case)
        self.data: dict = {}
        self._steps: dict[str, dict] = {}
        self._items: dict[str, QTreeWidgetItem] = {}
        self._jobs: dict = {}                     # step -> its job that runs, waits or has failed
        self._filling = False
        self._busy = False
        self._again = False
        self.setWindowTitle(f"Workflow - {self.case.stem}")
        self.resize(900, 620)

        layout = QVBoxLayout(self)
        self.title = QLabel()
        self.title.setStyleSheet("font-size: 14pt; font-weight: bold;")
        layout.addWidget(self.title)
        self.fits = self._wrapped(layout)
        self.advice = self._wrapped(layout)
        self.advice.setStyleSheet(f"color: {AXQUA_PURPLE};")
        self.advice.hide()

        self.choices = QHBoxLayout()
        self.at_hand = QCheckBox("Measurements are available already")
        self.at_hand.setToolTip("Removes the steps that prepare a survey")
        self.at_hand.toggled.connect(lambda on: self._change(data_at_hand=on))
        self.choices.addWidget(self.at_hand)
        self.no_data = QCheckBox("Nothing can be measured")
        self.no_data.setToolTip("The structure is only planned: removes the survey, the calibration and the validation")
        self.no_data.toggled.connect(lambda on: self._change(no_data=on))
        self.no_data.hide()
        self.choices.addWidget(self.no_data)
        self.goals_label = QLabel("Goals:")
        self.choices.addSpacing(16)
        self.choices.addWidget(self.goals_label)
        self.goal_boxes: dict[str, QCheckBox] = {}
        self.choices.addStretch(1)
        layout.addLayout(self.choices)

        splitter = QSplitter(enum_value(Qt, "Orientation.Horizontal", "Horizontal"))
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Step", "State"])
        self.tree.currentItemChanged.connect(lambda *_: self._show_step())
        splitter.addWidget(self.tree)
        splitter.addWidget(self._step_panel())
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([430, 450])
        layout.addWidget(splitter, 1)

        bottom = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setFormat("%v of %m steps done")
        bottom.addWidget(self.progress, 1)
        for text, slot in (("Refresh", self.refresh), ("Help", self.open_help), ("Close", self.close)):
            button = QPushButton(text)
            button.setAutoDefault(False)
            button.clicked.connect(lambda _checked=False, run=slot: run())
            bottom.addWidget(button)
        layout.addLayout(bottom)
        self._ask(lambda client: client.workflow_start(self.case, self.key))

    # -- construction ---------------------------------------------------------------
    @staticmethod
    def _wrapped(layout) -> QLabel:
        label = QLabel()
        label.setWordWrap(True)
        layout.addWidget(label)
        return label

    def _step_panel(self) -> QWidget:
        panel = QWidget()
        column = QVBoxLayout(panel)
        column.setContentsMargins(8, 0, 0, 0)
        self.step_title = self._wrapped(column)
        self.step_title.setStyleSheet("font-weight: bold;")
        self.step_text = QTextBrowser()
        column.addWidget(self.step_text, 1)
        self.waits = self._wrapped(column)
        self.waits.setStyleSheet(f"color: {AXQUA_PURPLE};")
        row = QHBoxLayout()
        self.action_button = QPushButton()
        self.done_button = QPushButton()
        self.skip_button = QPushButton()
        self.help_button = QPushButton("Read more")
        for button, slot in ((self.action_button, self.run_action), (self.done_button, self.toggle_done),
                             (self.skip_button, self.toggle_skip), (self.help_button, self.open_step_help)):
            button.setAutoDefault(False)
            button.clicked.connect(lambda _checked=False, run=slot: run())
            row.addWidget(button)
        row.addStretch(1)
        column.addLayout(row)
        return panel

    # -- asking axqua ---------------------------------------------------------------
    def _ask(self, work) -> None:
        """One call at a time: the choices are a file, and a second call that reads it before the first has written it would undo the first."""
        client = self.ctx.client_or_warn()
        if client is None:
            return
        self._busy = True
        self._enable(False)
        run_async("aXqua: reading the workflow", lambda: work(client), on_success=self._arrived, on_error=self._failed, on_cancel=self._released, owner=self)

    def _released(self) -> None:
        self._busy = False
        self._enable(True)

    def _failed(self, exc: Exception) -> None:
        self._again = False
        self._released()
        self._fill_choices()                       # a refused choice goes back to what the case has
        self.ctx.error(user_text(exc))

    def _arrived(self, data: dict) -> None:
        self._released()
        self.show_status(data or {})
        if self._again:
            self._again = False
            self.refresh()

    def refresh(self) -> None:
        """Read the states again; a call that is running is followed by another one."""
        if self._busy:
            self._again = True
            return
        self._ask(lambda client: client.workflow_status(self.case))

    def _change(self, **changes) -> None:
        if not self._filling and not self._busy:
            self._ask(lambda client: client.workflow_set(self.case, **changes))

    def changeEvent(self, event) -> None:                    # noqa: N802 - Qt calls this name
        super().changeEvent(event)
        if event.type() == enum_value(QEvent, "Type.ActivationChange", "ActivationChange") and self.isActiveWindow() and self.data and not self._busy:
            self.refresh()

    # -- showing --------------------------------------------------------------------
    def show_status(self, data: dict) -> None:
        workflow = data.get("workflow")
        if not workflow:
            return
        chosen = self.current_step()
        moved = chosen is None or chosen["key"] == self.data.get("next")
        self.data = data
        self.title.setText(f"{workflow['numeral']}. {workflow['title']}")
        self.fits.setText(to_html(workflow.get("fits") or ""))
        if "advice" in data:                       # only the answer to opening the workflow has one
            self.advice.setText(to_html(data["advice"]))
            self.advice.setVisible(bool(data["advice"]))
        self.no_data.setVisible(bool(workflow.get("plannable")))
        self._fill_choices()
        self.progress.setMaximum(max(int(data.get("total") or 0), 1))
        self.progress.setValue(int(data.get("done") or 0))
        self._fill_tree()
        # whoever was at the step to do next is taken to the new one; whoever reads another step stays there
        target = data.get("next") if moved or chosen["key"] not in self._items else chosen["key"]
        if target in self._items:
            self.tree.setCurrentItem(self._items[target])
        self._show_step()

    def _fill_choices(self) -> None:
        choices = self.data.get("choices") or {}
        self._filling = True
        self.at_hand.setChecked(bool(choices.get("data_at_hand")))
        self.no_data.setChecked(bool(choices.get("no_data")))
        for phase in self.data.get("phases") or []:
            if not phase["goal"]:
                continue
            box = self.goal_boxes.get(phase["key"])
            if box is None:
                box = QCheckBox(phase["title"])
                box.setToolTip(phase.get("text") or "")
                box.toggled.connect(lambda _on: self._change(goals=[key for key, one in self.goal_boxes.items() if one.isChecked()]))
                self.goal_boxes[phase["key"]] = box
                self.choices.insertWidget(self.choices.count() - 1, box)
            box.setChecked(bool(phase["active"]))
        self.goals_label.setVisible(bool(self.goal_boxes))
        self._filling = False

    def _fill_tree(self) -> None:
        self.tree.blockSignals(True)
        self.tree.clear()
        self._steps, self._items = {}, {}
        self._jobs = self._step_jobs()
        for phase in self.data["phases"]:
            if not phase["active"]:
                continue
            top = QTreeWidgetItem([phase["title"], ""])
            font = top.font(0)
            font.setBold(True)
            top.setFont(0, font)
            top.setToolTip(0, phase.get("text") or "")
            self.tree.addTopLevelItem(top)
            for step in phase["steps"]:
                is_next = step["key"] == self.data.get("next")
                item = QTreeWidgetItem([step["title"], self._state_text(step)])
                item.setData(0, USER_ROLE, step["key"])
                if is_next:
                    item_font = item.font(0)
                    item_font.setBold(True)
                    item.setFont(0, item_font)
                shade = AXQUA_PURPLE if is_next else {"done": FOUND_GREEN, "open": None}.get(step["state"], GRAY)
                if shade:
                    for column in (0, 1):
                        item.setForeground(column, QBrush(QColor(shade)))
                top.addChild(item)
                self._steps[step["key"]], self._items[step["key"]] = step, item
            top.setExpanded(True)
        self.tree.resizeColumnToContents(0)
        self.tree.blockSignals(False)

    def _step_jobs(self) -> dict:
        return step_jobs(self.data.get("phases") or [], self.ctx.dock.jobs_tab.table_model, self.case)

    def _state_text(self, step: dict) -> str:
        """What stands behind a step: the state of its files or, while a job does the step, that of the job."""
        job = self._jobs.get(step["key"])
        if job is not None and job.is_active:
            return "running" if job.state in ("RUNNING", "POSTPROCESSING") else "queued"
        words = ["next" if step["key"] == self.data.get("next") else STATE_TEXT.get(step["state"], step["state"]), "failed" if job is not None else "",
                 "optional" if step["optional"] and step["state"] != "done" else ""]
        return ", ".join(word for word in words if word)

    def show_jobs(self) -> None:
        """Show which steps run, without asking axqua: a job has moved on."""
        if not self.data:
            return
        self._jobs = self._step_jobs()
        for key, item in self._items.items():
            item.setText(1, self._state_text(self._steps[key]))
        self._show_waits()

    def _show_waits(self) -> None:
        """The line below the text of a step: its job, or the steps that come first."""
        step = self.current_step()
        job = self._jobs.get(step["key"]) if step else None
        text = ""
        if job is not None and job.is_active:
            text = f"{self._state_text(step).capitalize()}: {job.progress_text}".rstrip(": ")
        elif job is not None:
            text = "The last job of this step failed. Select it in the job list and click View logs."
        elif step and step["waits_for"]:
            text = "First: " + ", ".join(step["waits_for"])
        self.waits.setText(text)
        self.waits.setVisible(bool(text))

    def current_step(self) -> dict | None:
        item = self.tree.currentItem()
        return self._steps.get(item.data(0, USER_ROLE)) if item is not None else None

    def _show_step(self) -> None:
        step = self.current_step()
        self.step_title.setText(step["title"] if step else "Select a step")
        self.step_text.setHtml(f"<p>{to_html(step['text'])}</p>" if step else "")
        self._show_waits()
        action = (step or {}).get("action") or {}
        self.action_button.setText(action.get("label") or "")
        self.action_button.setVisible(action.get("kind", "none") != "none")
        self.done_button.setText("Mark as not done" if step and step["state"] == "done" else "Mark as done")
        self.done_button.setVisible(bool(step and step["confirmable"]))
        self.skip_button.setText("Take up again" if step and step["state"] == "skipped" else "Skip")
        self.skip_button.setVisible(bool(step and step["state"] not in ("done", "unneeded")))
        self.help_button.setVisible(step is not None)

    def _enable(self, on: bool) -> None:
        for widget in (self.at_hand, self.no_data, *self.goal_boxes.values(), self.done_button, self.skip_button):
            widget.setEnabled(on)

    # -- the buttons of a step --------------------------------------------------------
    def run_action(self) -> None:
        step = self.current_step()
        if step is None:
            return
        kind, target = step["action"]["kind"], step["action"]["target"]
        dock = self.ctx.dock
        if self.ctx.project.active_case_path() != self.case:
            self.ctx.warn(f"This window belongs to {self.case.name}. Make it the active case on the tab Case Setup first.")
            return
        dock.show()
        if kind == "tab":
            key, _, sub = target.partition("-")
            dock.show_section(key, sub)
        elif kind == "settings":
            dock.show_section("case")
            dock.case_tab.edit_case(block=target)
        elif kind == "window":
            dock.open_window(target)

    def toggle_done(self) -> None:
        step = self.current_step()
        if step is not None:
            self._change(**{"undone" if step["state"] == "done" else "done": [step["key"]]})

    def toggle_skip(self) -> None:
        step = self.current_step()
        if step is not None:
            self._change(**{"unskip" if step["state"] == "skipped" else "skip": [step["key"]]})

    # -- help -------------------------------------------------------------------------
    def open_help(self) -> str:
        return help_pages.open_window_help(f"workflow-{self.key}")

    def open_step_help(self) -> str:
        step = self.current_step()
        if step is None:
            return self.open_help()
        page, _label = sections.WINDOWS[f"workflow-{self.key}"]
        url = f"{help_pages.base()}{page}.html#{step['label']}"
        help_pages.open_url(url)
        return url


__all__ = ["MENU_ENTRIES", "WorkflowWindow", "to_html"]
