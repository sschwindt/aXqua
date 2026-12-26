"""The window *Ecohydraulics*: what it writes into the case, and what it shows of an answer."""

from __future__ import annotations

import copy
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("qgis.core", reason="PyQGIS is not importable in this interpreter")

CASE = {"project": {"name": "reach", "crs_epsg": 25832}, "ecohydraulics": {"discharges": [2.0, 5.0], "species": ["brown trout/adult"], "threshold": 0.6, "present_regime": [2.0, 5.0]}}
INFO = {"stages": [{"key": "brown trout/adult", "species": "brown trout", "stage": "adult", "source": "a report"}, {"key": "nase/spawning", "species": "nase", "stage": "spawning", "source": "a review"}],
        "swimmers": ["brown trout", "barbel"], "regions": {"barbel region": {}}, "runs": [{"discharge": 2.0, "steady": True, "notes": []}], "open": [5.0], "views": ["/cases/axqua-case/simulation/openfoam/depth-averaged.slf"]}


class Client:
    def __init__(self):
        self.case, self.asked = copy.deepcopy(CASE), []

    def case_read(self, case):
        return {"data": copy.deepcopy(self.case)}

    def case_write(self, case, data):
        self.case = copy.deepcopy(data)
        return {}

    def eco(self, action, case, options=None):
        self.asked.append((action, dict(options or {})))
        return {"info": copy.deepcopy(INFO), "habitat": {"lines": ["a <line>"], "files": ["/x/habitat.csv", "/x/habitat-a.slf", "/x/habitat.png"]}, "passage": {"lines": ["passable"], "files": []},
                "event": {"file": str(Path(case).parent / "user-sources/event.csv"), "duration": 7200, "fall_rate": 2.7},
                "variant": {"case": str(Path(case).with_name("reach-bank.axq-case")), "fill": 120.4, "excavation": 0.0, "values": []}}[action]


@pytest.fixture
def window(qgis_app, monkeypatch, tmp_path):
    from axqua_plugin.gui import eco_dialog

    def at_once(_title, work, *, on_success=None, on_error=None, on_cancel=None, owner=None):
        try:
            answer = work()
        except Exception as exc:  # noqa: BLE001 - as the task does
            on_error(exc)
            return
        on_success(answer)

    monkeypatch.setattr(eco_dialog, "run_async", at_once)
    client, said = Client(), []
    context = SimpleNamespace(client=client, client_or_warn=lambda: client, submit=lambda kind, options=None: said.append(kind), add_case=lambda case: said.append(case.name), set_active_case=said.append,
                              project=SimpleNamespace(store=lambda case: f"stored {case.name}"), iface=None)
    dialog = eco_dialog.EcoDialog(context, tmp_path / "reach.axq-case")
    return SimpleNamespace(dialog=dialog, client=client, said=said)


def test_the_window_shows_the_case(window):
    dialog = window.dialog
    assert dialog.discharges.text() == "2, 5" and dialog.present.text() == "2, 5" and dialog.natural.text() == ""
    assert "2 m3/s: simulated" in dialog.states.text() and "5 m3/s: not simulated yet" in dialog.states.text()
    assert dialog.settings()["species"] == ["brown trout/adult"] and dialog.fish.currentText() == "brown trout"
    assert (dialog.base.value(), dialog.peak.value()) == (2.0, 5.0)              # the event starts from the present regime
    assert dialog.result.count() == 2 and not dialog.compare_button.isEnabled() and dialog.variant_button.isEnabled()


def test_the_entries_are_saved_before_the_job_starts(window):
    dialog = window.dialog
    dialog.discharges.setText("2; 5; 7,5")
    dialog.natural.setText("2, 5")
    dialog.simulate()
    block = window.client.case["ecohydraulics"]
    assert window.said == ["discharge-series"] and block["discharges"] == [2.0, 5.0, 7.5] and block["reference_regime"] == [2.0, 5.0]
    assert block["threshold"] == 0.6 and "route_lines" not in block          # what the window does not show stays, what is empty is not written
    dialog.discharges.setText("2, x")
    dialog.simulate()
    assert window.said == ["discharge-series"] and "'x' is not a number" in dialog.answer.toPlainText()


def test_an_answer_stays_with_its_tab(window):
    dialog = window.dialog
    dialog.show_tab("Habitat")
    dialog.evaluate("Habitat", "habitat")
    assert "a <line>" in dialog.answer.toPlainText() and dialog.map_button.isEnabled() and dialog.figure_button.isEnabled()
    dialog.show_tab("Passage")
    assert dialog.answer.toPlainText() == "" and not dialog.map_button.isEnabled()
    dialog.result.setCurrentIndex(1)
    dialog.evaluate("Passage", "passage", {"result": dialog.result.currentData()})
    assert window.client.asked[-1] == ("passage", {"result": INFO["views"][0]}) and "passable" in dialog.answer.toPlainText()


def test_the_event_becomes_the_inflow_of_the_case(window):
    window.client.case["boundaries"] = {"inflow": "gauge.csv", "prescribed_flowrate": 2.0}
    window.dialog.base.setValue(2)
    window.dialog.peak.setValue(45)
    window.dialog.enter_event()
    assert window.client.case["boundaries"] == {"inflow": "user-sources/event.csv", "prescribed_flowrate": 2.0}
    assert "Before, that was gauge.csv." in window.dialog.answer.toPlainText()


def test_the_new_variant_is_opened(window):
    dialog = window.dialog
    dialog.new_variant()
    assert "Give the variant a name" in dialog.answer.toPlainText()
    dialog.variant_name.setText("bank")
    dialog.measures.setText("measures.gpkg")
    dialog.new_variant()
    assert window.said == ["reach-bank.axq-case", "stored reach-bank.axq-case"] and "120 m3 of fill" in dialog.answer.toPlainText()
    assert dialog.case.name == "reach-bank.axq-case"


def test_the_dock_opens_the_window_at_a_tab():
    source = (Path(__file__).parents[1] / "axqua/gui/dock.py").read_text(encoding="utf-8")
    assert 'key.partition(":")[0] == "ecohydraulics"' in source
    from axqua_plugin.core import eco

    assert eco.numbers("", "x") == [] and eco.shown([2.0, 7.5]) == "2, 7.5"
    with pytest.raises(ValueError, match="enter 2 numbers"):
        eco.numbers("1, 2, 3", "Natural regime", count=2)
