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
        self.case, self.asked, self.steady = copy.deepcopy(CASE), [], None

    def case_read(self, case):
        return {"data": copy.deepcopy(self.case)}

    def case_write(self, case, data):
        self.case = copy.deepcopy(data)
        return {}

    def eco(self, action, case, options=None):
        self.asked.append((action, dict(options or {})))
        return {"info": copy.deepcopy(INFO), "habitat": {"lines": ["a <line>"], "files": ["/x/habitat.csv", "/x/habitat-a.slf", "/x/habitat.png"]}, "passage": {"lines": ["passable"], "files": []},
                "event": {"file": str(Path(case).parent / "user-sources/event.csv"), "duration": 7200, "fall_rate": 2.7, "steady_discharge": self.steady},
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
    context = SimpleNamespace(client=client, client_or_warn=lambda: client, submit=lambda kind, options=None: said.append(kind if options is None else (kind, options)), add_case=lambda case: said.append(case.name), set_active_case=said.append,
                              project=SimpleNamespace(store=lambda case: f"stored {case.name}", active_case_path=lambda: tmp_path / "reach.axq-case"), iface=None)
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


def test_only_what_was_changed_is_written(window):
    dialog, client = window.dialog, window.client
    client.case["ecohydraulics"] |= {"stranding_depth": 0.0654, "species": ["Brown Trout"]}
    dialog.refresh()
    before = copy.deepcopy(client.case)
    dialog.evaluate("Habitat", "habitat")
    assert client.case == before                                                # no defaults, no rounding, no lifestages in place of the species
    dialog.fish_length.setValue(0.155)
    dialog.evaluate("Habitat", "habitat")
    assert client.case["ecohydraulics"] == before["ecohydraulics"] | {"fish_length": 0.155}


def test_a_case_that_was_not_read_is_not_emptied(window, monkeypatch):
    from axqua_plugin.gui import eco_dialog

    before = copy.deepcopy(window.client.case)

    def broken(action, case, options=None):
        raise RuntimeError("ecohydraulics.route_lines not found")

    monkeypatch.setattr(window.client, "eco", broken)
    dialog = eco_dialog.EcoDialog(window.dialog.ctx, window.dialog.case)
    dialog.discharges.setText("3")
    dialog.simulate()
    dialog.evaluate("Habitat", "habitat")
    text = dialog.answer.toPlainText()
    assert window.client.case == before and window.said == [] and "has not been read yet" in text and "route_lines not found" in text


def test_a_simulation_is_only_started_for_the_active_case(window):
    dialog = window.dialog
    dialog.ctx.project.active_case_path = lambda: Path("/cases/other.axq-case")
    dialog.simulate()
    dialog.event_button.click()
    assert window.said == [] and "Make reach.axq-case the active case" in dialog.answer.toPlainText()


def test_an_outflow_level_stays_with_its_discharge(window):
    dialog, client = window.dialog, window.client
    client.case["ecohydraulics"]["outflow_levels"] = [100.25, 101.5]
    dialog.refresh()
    assert dialog.levels.text() == "100.25, 101.5"
    dialog.discharges.setText("5, 25")
    dialog.simulate()
    assert dialog.levels.text() == "101.5, ?" and window.said == [] and "enter the level where ? stands" in dialog.answer.toPlainText()
    dialog.levels.setText("101.5, 103")
    dialog.simulate()
    assert client.case["ecohydraulics"]["outflow_levels"] == [101.5, 103.0] and window.said == ["discharge-series"]
    dialog.levels.setText("101.5")
    dialog.simulate()
    assert "1 levels for 2 discharges" in dialog.answer.toPlainText()
    dialog.levels.setText("")
    dialog.simulate()
    assert "outflow_levels" not in client.case["ecohydraulics"]


def test_an_evaluation_replaces_its_layers_on_the_map(window, tmp_path, monkeypatch):
    from osgeo import ogr
    from qgis.core import QgsProject

    from axqua_plugin.core import eco

    folder = tmp_path / "axqua-case/postprocessing/ecohydraulics"
    folder.mkdir(parents=True)
    path = folder / "stranding-pools.gpkg"

    def write(pools):
        path.unlink(missing_ok=True)
        source = ogr.GetDriverByName("GPKG").CreateDataSource(str(path))
        layer = source.CreateLayer("pools", geom_type=ogr.wkbPoint)
        for x in range(pools):
            feature = ogr.Feature(layer.GetLayerDefn())
            feature.SetGeometry(ogr.CreateGeometryFromWkt(f"POINT ({x} 0)"))
            layer.CreateFeature(feature)
        layer = source = None

    dialog = window.dialog
    dialog.info["folder"] = str(folder)
    on_map = lambda: [layer for layer in QgsProject.instance().mapLayers().values() if layer.source().startswith(str(path))]  # noqa: E731
    monkeypatch.setattr(window.client, "eco", lambda action, case, options=None: (write(3), {"lines": [], "files": [str(path)]})[1])
    try:
        dialog.evaluate("Stranding", "stranding")
        dialog.add_to_map()
        dialog.add_to_map()
        assert [layer.featureCount() for layer in on_map()] == [3]
        on_map()[0].setOpacity(0.4)
        seen = []
        monkeypatch.setattr(window.client, "eco", lambda action, case, options=None: (seen.append(len(on_map())), write(1), {"lines": [], "files": [str(path)]})[2])
        dialog.evaluate("Stranding", "stranding")
        assert seen == [0] and [layer.featureCount() for layer in on_map()] == [1] and on_map()[0].opacity() == pytest.approx(0.4)
    finally:
        for layer in on_map():
            QgsProject.instance().removeMapLayer(layer.id())
    assert eco.moved_levels([2.0], "", [2.0, 5.0]) == ""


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


def test_the_flow_can_be_left_out_of_the_stranding(window):
    dialog, client = window.dialog, window.client
    assert dialog.stranding_speed.value() == 0.58 and not dialog.unsaved()                  # that of the paper, where the case names none
    dialog.stranding_speed.setValue(0.0)
    assert dialog.stranding_speed.text() == "the flow is not considered"
    dialog.evaluate("Habitat", "habitat")
    assert client.case["ecohydraulics"]["stranding_speed"] == 0.0
    dialog.refresh()
    assert dialog.stranding_speed.value() == 0.0


def test_what_was_typed_is_saved_before_the_event_and_the_variant(window):
    dialog, client = window.dialog, window.client
    dialog.levels.setText("100.1, 100.4")
    dialog.simulate_event()
    assert client.case["ecohydraulics"]["outflow_levels"] == [100.1, 100.4] and window.said == [("unsteady", {"calibrated_values": True})]
    dialog.fish_length.setValue(0.5)
    dialog.variant_name.setText("bank")
    dialog.measures.setText("m.gpkg")
    dialog.new_variant()
    assert client.case["ecohydraulics"]["fish_length"] == 0.5


def test_the_event_keeps_the_steady_discharge_of_the_case(window):
    """A case without a discharge of its own takes the mean of its inflow series, and the event replaces that series."""
    window.client.case["boundaries"], window.client.steady = {"inflow": "gauge.csv"}, 12.0
    window.dialog.enter_event()
    assert window.client.case["boundaries"] == {"inflow": "user-sources/event.csv", "prescribed_flowrate": 12.0}
    assert "The steady discharge of the case, 12 m3/s" in window.dialog.answer.toPlainText()
    window.client.case["boundaries"]["prescribed_flowrate"] = 8.0
    window.dialog.enter_event()
    assert window.client.case["boundaries"]["prescribed_flowrate"] == 8.0


@pytest.mark.parametrize("discharges, shown", [(5, "5"), ("2, 5, 10", "2, 5, 10"), ("2; 5; 7,5", "2, 5, 7.5"), ([2, "7,5"], "2, 7.5")])
def test_a_list_may_be_written_as_one_value_or_text(window, discharges, shown):
    window.client.case["ecohydraulics"] = {"discharges": discharges, "species": "brown trout/adult"}
    window.dialog.refresh()
    assert window.dialog.discharges.text() == shown and window.dialog.settings()["species"] == ["brown trout/adult"] and not window.dialog.unsaved()


def test_an_entry_that_is_no_number_can_be_mended(window):
    window.client.case["ecohydraulics"] = {"discharges": ["much", 5], "species": ["brown trout/adult"]}
    window.dialog.refresh()
    assert window.dialog.discharges.text() == "much, 5" and "'much' is not a number" in window.dialog.answer.toPlainText() and not window.dialog.unsaved()
    window.dialog.discharges.setText("2, 5")
    window.dialog.simulate()
    assert window.client.case["ecohydraulics"]["discharges"] == [2.0, 5.0] and window.said == ["discharge-series"]


def test_changed_entries_are_not_lost(window, monkeypatch):
    dialog, client, asked = window.dialog, window.client, []
    answer = ["stay"]
    monkeypatch.setattr(dialog, "_ask", lambda: asked.append(1) or answer[0])
    dialog.show()
    dialog.discharges.setText("2, 5, 10")
    dialog.close()
    assert dialog.isVisible() and asked == [1] and client.case == CASE
    dialog.read_again()                                                      # Refresh saves, and shows what the case has then
    assert client.case["ecohydraulics"]["discharges"] == [2.0, 5.0, 10.0] and dialog.discharges.text() == "2, 5, 10"
    dialog.close()
    assert not dialog.isVisible() and asked == [1]                           # nothing to ask
    dialog.show()
    dialog.discharges.setText("2, x")
    answer[0] = "save"
    dialog.close()
    assert dialog.isVisible() and "'x' is not a number" in dialog.answer.toPlainText()
    dialog.discharges.setText("2, 7")
    dialog.reject()                                                          # the Escape key
    assert not dialog.isVisible() and client.case["ecohydraulics"]["discharges"] == [2.0, 7.0]
    dialog.show()
    dialog.discharges.setText("3")
    answer[0] = "discard"
    dialog.close()
    assert not dialog.isVisible() and client.case["ecohydraulics"]["discharges"] == [2.0, 7.0]


def test_a_case_has_one_window(window, monkeypatch, tmp_path):
    from axqua_plugin.gui import dock, eco_dialog

    monkeypatch.setattr(eco_dialog, "EcoDialog", lambda ctx, case, parent=None: made.append(case) or real(ctx, case))
    made, real, active = [], type(window.dialog), [tmp_path / "reach.axq-case"]
    window.dialog.ctx.active_case_or_warn = lambda: active[0]
    owner = SimpleNamespace(ctx=window.dialog.ctx)
    first = dock.AxquaDock.open_ecohydraulics(owner, "Habitat")
    window.client.asked.clear()
    assert dock.AxquaDock.open_ecohydraulics(owner, "Passage") is first and len(made) == 1 and first.tabs.currentIndex() == 3
    assert window.client.asked == [("info", {})]                             # what was simulated meanwhile is shown
    first.discharges.setText("9")
    assert dock.AxquaDock.open_ecohydraulics(owner) is first and first.discharges.text() == "9"
    active[0] = tmp_path / "other.axq-case"
    second = dock.AxquaDock.open_ecohydraulics(owner)
    assert second is not first and first.isVisible()                         # its entries are not saved yet
    first.discharges.setText("2, 5")
    second.close(), first.close()


def test_the_dock_opens_the_window_at_a_tab():
    source = (Path(__file__).parents[1] / "axqua/gui/dock.py").read_text(encoding="utf-8")
    assert 'key.partition(":")[0] == "ecohydraulics"' in source
    from axqua_plugin.core import batch, eco

    assert batch.ordered(["discharge-series", "calibration", "steady"]) == ["steady", "calibration", "discharge-series"]         # the series uses the calibrated values
    assert eco.numbers("", "x") == [] and eco.shown([2.0, 7.5]) == "2, 7.5"
    with pytest.raises(ValueError, match="enter 2 numbers"):
        eco.numbers("1, 2, 3", "Natural regime", count=2)
