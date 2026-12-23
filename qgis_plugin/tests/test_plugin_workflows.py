"""The menu *Workflows* and the window *Workflow*.

A fake client answers with ``workflow_status.json``, a copy of what ``axqua workflow`` answers for an empty case. ``tests/test_workflows.py`` compares the copy with the library, which is not there under QGIS.
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("qgis.core", reason="PyQGIS is not importable in this interpreter")

COPY = Path(__file__).with_name("workflow_status.json")


def test_the_client_names_the_version_it_needs_and_sends_the_choices():
    from axqua_plugin.core import runner_client

    sent = []
    client = runner_client.RunnerClient("stub")
    client.call = lambda args, **kwargs: sent.append(args) or type("Answer", (), {"data": {"ok": 1}})()
    client.workflow_start("/c/a.axq-case", "river")
    client.workflow_set("/c/a.axq-case", data_at_hand=False, goals=[], done=["survey"])
    client.workflow_set("/c/a.axq-case", no_data=True)
    assert sent == [["workflow", "start", "/c/a.axq-case", "--workflow", "river"],
                    ["workflow", "set", "/c/a.axq-case", "--data-at-hand", "no", "--goals", "", "--done", "survey"],
                    ["workflow", "set", "/c/a.axq-case", "--no-data", "yes"]]

    def refuses(args, **kwargs):
        raise runner_client.RunnerError("unrecognized arguments", subject="arguments")

    client.call, client._version = refuses, lambda: "1.8.3"
    with pytest.raises(runner_client.RunnerError, match="needs aXqua 1.9.0 or newer"):
        client.workflow_status("/c/a.axq-case")


class Bar:
    def __init__(self):
        self.messages = []

    def pushMessage(self, *args, **kwargs):      # noqa: N802 - QGIS naming
        self.messages.append(args)


class Iface:
    """What the plugin needs of QGIS, and a record of the menu entries that are there."""

    def __init__(self):
        self.bar, self.menu = Bar(), []

    def messageBar(self):                        # noqa: N802 - QGIS naming
        return self.bar

    def mainWindow(self):                        # noqa: N802 - QGIS naming
        return None

    def addPluginToMenu(self, _menu, action):    # noqa: N802 - QGIS naming
        self.menu.append(action)

    def removePluginMenu(self, _menu, action):   # noqa: N802 - QGIS naming
        self.menu.remove(action)

    def addDockWidget(self, *_args):             # noqa: N802 - QGIS naming
        pass

    def __getattr__(self, name):
        if name in ("addToolBarIcon", "removeToolBarIcon", "removeDockWidget"):
            return lambda *args: None
        raise AttributeError(name)


class Client:
    """Answers with the copy and records what it was asked."""

    def __init__(self):
        self.answer = json.loads(COPY.read_text(encoding="utf-8"))
        self.asked = []

    def workflow_start(self, case, key):
        self.asked.append(("start", key))
        return copy.deepcopy(self.answer)

    def workflow_status(self, case):
        self.asked.append(("status",))
        return copy.deepcopy(self.answer)

    def workflow_set(self, case, **changes):
        self.asked.append(("set", changes))
        return copy.deepcopy(self.answer)

    def step(self, key):
        return next(step for phase in self.answer["phases"] for step in phase["steps"] if step["key"] == key)


@pytest.fixture
def panel(qgis_app, monkeypatch, tmp_path):
    from axqua_plugin.core import runner_client
    from axqua_plugin.gui import dock as dock_module
    from axqua_plugin.gui import workflow_window

    def no_axqua(*args, **kwargs):
        raise FileNotFoundError("axqua is not installed in this test")

    def at_once(_description, work, *, on_success=None, on_error=None, **_kwargs):
        try:
            answer = work()
        except Exception as exc:  # noqa: BLE001 - as the real task does
            on_error(exc)
        else:
            on_success(answer)

    monkeypatch.setattr(runner_client.subprocess, "run", no_axqua)
    monkeypatch.setattr(dock_module, "_stored_cases", lambda: "")
    monkeypatch.setattr(dock_module.AxquaDock, "_remember_cases", lambda self: None)
    monkeypatch.setattr(workflow_window, "run_async", at_once)
    case = tmp_path / "reach.axq-case"
    case.write_text("project: {name: reach}\n")
    dock = dock_module.AxquaDock(Iface())
    dock.ctx.project.add_case(case)
    dock.ctx.client, dock.ctx.runner_ok, dock.ctx.runner_checked = Client(), True, True
    yield dock
    dock.close_workflow()
    dock.deleteLater()


def select(window, key):
    window.tree.setCurrentItem(window._items[key])
    return window.current_step()


def test_the_menu_has_the_workflows_of_the_library_and_leaves_with_the_plugin(qgis_app, monkeypatch):
    from axqua_plugin.core import runner_client
    from axqua_plugin.gui import dock as dock_module
    from axqua_plugin.gui.workflow_window import MENU_ENTRIES
    from axqua_plugin.plugin import AxquaPlugin

    monkeypatch.setattr(runner_client.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError("no axqua")))
    monkeypatch.setattr(dock_module, "_stored_cases", lambda: "")
    iface = Iface()
    plugin = AxquaPlugin(iface)
    plugin.initGui()
    submenu = next(action.menu() for action in iface.menu if action.menu() is not None)
    entries = [action for action in submenu.actions() if action.text()]
    assert submenu.title() == "Workflows" and entries[-1].text() == "Which workflow fits?"
    assert [(entry.text().replace(" (not yet available)", ""), entry.isEnabled()) for entry in entries[:-1]] == [(text, available) for _key, text, available in MENU_ENTRIES]
    plugin.unload()
    assert iface.menu == []


def test_the_window_shows_the_steps_and_starts_at_the_next_one(panel):
    window = panel.open_workflow("river")
    assert panel.ctx.client.asked == [("start", "river")]
    assert window.title.text() == "I. River simulations"
    assert [window.tree.topLevelItem(i).text(0) for i in range(window.tree.topLevelItemCount())] == ["From the map to the survey", "Steady hydraulics", "Unsteady hydraulics and floods"]
    assert window.current_step()["key"] == "geodata" and window._items["geodata"].text(1) == "next"
    assert set(window.goal_boxes) == {"unsteady", "temperature", "morphodynamics"} and window.goal_boxes["unsteady"].isChecked()
    select(window, "build")
    assert window.waits.text() == "First: Draw the geodata layers, Set the baseflow discharge"
    assert "*" not in window.step_text.toPlainText()
    assert panel.open_workflow("river") is window                 # no second window


def test_the_choices_are_sent_to_axqua(panel):
    window = panel.open_workflow("river")
    asked = panel.ctx.client.asked
    window.at_hand.setChecked(True)
    assert asked[-1] == ("set", {"data_at_hand": True})
    window.goal_boxes["temperature"].setChecked(True)
    assert asked[-1] == ("set", {"goals": ["unsteady", "temperature"]})
    select(window, "survey")
    assert not window.done_button.isHidden()
    window.toggle_done()
    assert asked[-1] == ("set", {"done": ["survey"]})
    select(window, "build")
    assert window.done_button.isHidden()                          # recognized by its files
    window.toggle_skip()
    assert asked[-1] == ("set", {"skip": ["build"]})


def test_nothing_to_measure_is_offered_where_a_structure_may_only_be_planned(panel):
    window = panel.open_workflow("river")
    assert window.no_data.isHidden() and window.advice.isHidden()
    client = panel.ctx.client
    client.answer["workflow"]["plannable"] = True
    client.answer["advice"] = "The model area is about 12 km long. See step *Choose the OpenFOAM model*."
    panel.close_workflow()
    window = panel.open_workflow("river")
    assert not window.no_data.isHidden() and "<b>Choose the OpenFOAM model</b>" in window.advice.text()
    window.no_data.setChecked(True)
    assert client.asked[-1] == ("set", {"no_data": True})
    del client.answer["advice"]                                   # later answers have none: the note stays
    window.refresh()
    assert not window.advice.isHidden()


def test_a_finished_step_moves_the_window_to_the_next_one(panel):
    window = panel.open_workflow("river")
    client = panel.ctx.client
    client.step("geodata")["state"] = "done"
    client.answer["next"] = "roughness"
    panel._apply_case_view(None)                                  # the panel has read the case again
    assert client.asked[-1] == ("status",) and window.current_step()["key"] == "roughness"
    select(window, "calibration")                                 # whoever reads ahead stays there
    client.answer["next"] = "baseflow"
    window.refresh()
    assert window.current_step()["key"] == "calibration"


def test_every_button_of_a_step_leads_somewhere(panel, monkeypatch):
    opened = []
    monkeypatch.setattr(panel.case_tab, "edit_case", lambda block="": opened.append(block))
    monkeypatch.setattr(panel.page("calibration").survey, "open_wizard", lambda: opened.append("survey planner"))
    monkeypatch.setattr(panel, "open_roughness", lambda: opened.append("bed roughness"))
    window = panel.open_workflow("river")
    for key, step in window._steps.items():
        select(window, key)
        kind, target = step["action"]["kind"], step["action"]["target"]
        assert window.action_button.isHidden() == (kind == "none")
        panel.show_section("configuration")
        count = len(opened)
        window.run_action()
        if kind == "tab":
            section, sub = panel.current_section()
            assert target in (section, f"{section}-{sub}")
        elif kind != "none":
            assert len(opened) == count + 1, key
    assert {"geodata", "boundaries", "survey planner", "bed roughness"} <= set(opened)
    assert panel.iface.bar.messages == []


def test_help_opens_the_section_of_the_step(panel, monkeypatch):
    from axqua_plugin.gui import help as help_pages

    urls = []
    monkeypatch.setattr(help_pages, "open_url", urls.append)
    window = panel.open_workflow("river")
    select(window, "calibration")
    window.open_step_help()
    window.open_help()
    assert urls == ["https://axqua.eu/workflows/river.html#workflow-river-calibration", "https://axqua.eu/workflows/river.html#help-workflow-river"]


def test_a_refused_choice_goes_back_and_says_why(panel):
    window = panel.open_workflow("river")

    def refuses(case, **changes):
        raise RuntimeError("the disk is full")

    panel.ctx.client.workflow_set = refuses
    window.at_hand.setChecked(True)
    assert not window.at_hand.isChecked()
    assert any("the disk is full" in " ".join(map(str, message)) for message in panel.iface.bar.messages)


def test_without_a_case_the_window_does_not_open(panel):
    panel.ctx.project.remove_case(panel.ctx.project.active_case_path())
    assert panel.open_workflow("river") is None
    assert panel.current_section()[0] == "case" and panel.iface.bar.messages


# -- the jobs of the steps --------------------------------------------------------------


def job(panel, kind, state, number=1, **status):
    """A job of the active case, as ``axqua list`` names it and with its own ``status.json``."""
    case = panel.ctx.project.active_case_path()
    root = Path(case).parent / f"job-{number}"
    root.mkdir(exist_ok=True)
    (root / "status.json").write_text(json.dumps({"state": state, **status}), encoding="utf-8")
    return {"job_id": root.name, "root": str(root), "kind": kind, "case_name": "reach", "source_config": str(case), "state": state}


def prepared(panel):
    """The window of a case that can be built: everything before the first build is done."""
    window = panel.open_workflow("river")
    client = panel.ctx.client
    for key in ("geodata", "roughness", "baseflow"):
        client.step(key)["state"] = "done"
    client.step("build").update(state="open", waits_for=[])
    client.step("basic-run")["waits_for"] = [client.step("build")["title"]]
    client.answer["next"] = "build"
    window.refresh()
    return window


def test_a_step_is_running_while_its_job_runs_and_the_next_one_is_queued(panel):
    window = prepared(panel)
    assert window._items["build"].text(1) == "next"
    panel.jobs_tab._rows_arrived([job(panel, "steady", "QUEUED", 2), job(panel, "preprocessing", "RUNNING", progress={"kind": "preprocessing", "step": 2, "n_steps": 5, "step_name": "mesh"})])
    assert window._items["build"].text(1) == "running" and window.waits.text() == "Running: 2/5 mesh"
    assert window._items["basic-run"].text(1) == "queued"
    assert window._items["model"].text(1) == "waiting"            # the second build is another step
    other = job(panel, "preprocessing", "RUNNING")
    panel.jobs_tab._rows_arrived([{**other, "source_config": "/another/reach.axq-case"}])
    assert window._items["build"].text(1) == "next"


def test_a_job_that_was_submitted_early_is_shown_at_its_step(panel):
    """No button is locked, so a mesh study can be submitted before the run it belongs behind; its step read "waiting" while it ran (trial of 2026-12-20)."""
    window = prepared(panel)
    study = panel.ctx.client.step("mesh-convergence")
    assert study["state"] == "waiting" and study["waits_for"]
    panel.jobs_tab._rows_arrived([job(panel, "mesh-convergence", "RUNNING")])
    assert window._items["mesh-convergence"].text(1) == "running" and window._items["build"].text(1) == "next"
    panel.jobs_tab._rows_arrived([job(panel, "mesh-convergence", "FAILED")])
    assert window._items["mesh-convergence"].text(1) == "waiting"      # what comes first may be the reason
    panel.jobs_tab._rows_arrived([job(panel, "steady", "RUNNING")])
    assert window._items["basic-run"].text(1) == "waiting"             # two steps have this kind of job, and it is not known which one runs


def test_a_job_that_outlived_qgis_is_shown_without_a_click(panel, monkeypatch):
    """After a restart of QGIS the job list was empty until Refresh was clicked, and the step of a running study read "next" (trial of 2026-12-19)."""
    from axqua_plugin.gui.capability_tabs import CaseView
    from axqua_plugin.gui import jobs_widget

    window = prepared(panel)
    asked = []
    rows = [job(panel, "preprocessing", "RUNNING")]
    panel.ctx.client.list_jobs = lambda: asked.append(1) or rows
    monkeypatch.setattr(jobs_widget, "run_async", lambda _text, work, *, on_success=None, **_kwargs: on_success(work()))
    case = panel.ctx.project.active_case_path()
    panel._case_status_arrived(case, CaseView.from_payload({}))
    assert asked == [1] and window._items["build"].text(1) == "running"
    panel._case_status_arrived(case, CaseView.from_payload({}))
    assert asked == [1]                                           # once; the list follows its jobs by itself


def test_the_case_is_read_again_when_one_of_its_jobs_ends(panel, monkeypatch):
    window = prepared(panel)
    read = []
    monkeypatch.setattr(panel, "refresh_case", lambda: read.append(1))
    panel.jobs_tab._rows_arrived([job(panel, "preprocessing", "RUNNING")])
    assert not read
    job(panel, "preprocessing", "FAILED")
    panel.jobs_tab.table_model.get("job-1")._mtime = 0.0
    panel.jobs_tab._tick()
    assert read == [1]
    assert window._items["build"].text(1) == "next, failed" and "View logs" in window.waits.text()
    panel.jobs_tab._rows_arrived([job(panel, "preprocessing", "FAILED")])
    assert read == [1]                                            # it ended once
    panel.jobs_tab._rows_arrived([job(panel, "preprocessing", "COMPLETED", 3), job(panel, "preprocessing", "FAILED")])
    assert window._items["build"].text(1) == "next"               # a later job did it


def test_options_survive_a_refresh_of_the_same_case(panel):
    from axqua_plugin.gui.capability_tab_widget import CapabilityTab
    from axqua_plugin.gui.capability_tabs import CapabilityView

    view = CapabilityView(name="steady2d", solver="telemac", implemented="yes", configured=True, built=True, run=False)
    tab = CapabilityTab(view, panel.ctx)
    key, field = next(iter(tab._fields.items()))
    tab.apply(view)
    assert tab._fields[key] is field
    panel.ctx.project.active_case = "other.axq-case"
    tab.apply(view)
    assert tab._fields[key] is not field
    tab.deleteLater()


def test_a_step_of_a_catchment_opens_the_data_wizard_on_its_tab(panel, monkeypatch):
    """The case need not be in hydrology mode yet: its box has asked nothing, and the wizard switches the mode on when it saves."""
    from axqua_plugin.gui import hydrology_box

    opened = []
    page = panel.page("hydraulics", "hydrology")
    monkeypatch.setattr(type(page.data), "open_wizard", lambda self, tab="": opened.append(tab))
    monkeypatch.setattr(type(page.data), "open_sediment_wizard", lambda self: opened.append("sediment"))
    panel.open_window("hydrology-wizard:Measured runoff")
    assert opened == ["Measured runoff"] and panel.current_section() == ("hydraulics", "hydrology")
    panel.open_window("sediment-wizard")
    panel.open_window("storm")
    assert opened == ["Measured runoff", "sediment"] and panel.current_section()[0] == "calibration"
    monkeypatch.undo()
    box = hydrology_box.HydrologyDataBox(panel.ctx)
    assert box.case is None and box._case_or_warn() and box.case.name == "reach.axq-case"
