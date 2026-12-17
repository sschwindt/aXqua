"""The window *Bed roughness*: what it asks axqua, what it shows, and that it enters only what it has shown."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("qgis.core", reason="PyQGIS is not importable in this interpreter")

ANSWER = {"ks": 0.14, "ks_min": 0.042, "ks_max": 0.24, "steps": ["gravel: ks = 4.5 x mean diameter dm"], "notes": ["A < note"], "applied": None}


@pytest.fixture
def window(qgis_app, monkeypatch):
    from axqua_plugin.gui import roughness_dialog

    def at_once(_description, work, *, on_success=None, on_error=None, **_kwargs):
        try:
            answer = work()
        except Exception as exc:  # noqa: BLE001 - as the real task does
            on_error(exc)
        else:
            on_success(answer)

    asked, refreshed = [], []

    def roughness(case, options, *, apply=False):
        asked.append((options, apply))
        return {**ANSWER, "applied": {"zones": [1, 4], "written": [], "kept": []} if apply else None}

    monkeypatch.setattr(roughness_dialog, "run_async", at_once)
    client = SimpleNamespace(roughness=roughness)
    context = SimpleNamespace(client=client, client_or_warn=lambda: client, refresh_case=lambda: refreshed.append(1))
    dialog = roughness_dialog.RoughnessDialog(context, Path("/cases/reach.axq-case"))
    dialog.asked, dialog.refreshed = asked, refreshed
    yield dialog
    dialog.deleteLater()


def test_the_grain_size_is_the_required_entry(window):
    from axqua_plugin.gui.style import REQUIRED_STYLE
    from qgis.PyQt.QtWidgets import QLabel

    marked = [label.text() for label in window.findChildren(QLabel) if label.styleSheet() == REQUIRED_STYLE and label is not window.value]
    assert marked == ["Representative grain size [mm]"]
    assert not window.estimate_button.isEnabled() and not window.apply_button.isEnabled()
    window.grain.setText("32")
    assert window.estimate_button.isEnabled() and not window.apply_button.isEnabled()


def test_it_enters_the_estimate_that_was_shown(window):
    window.grain.setText("32,5")                                   # a decimal comma
    window.estimate()
    assert window.asked[-1][0]["grain-size"] == "32.5" and window.asked[-1][1] is False
    assert "0.14 m" in window.value.text() and "A < note" in window.answer.toPlainText()
    window.entries["depth"].setText("2")                           # another bed than the one shown
    assert not window.apply_button.isEnabled() and window.value.text() == ""
    window.apply()
    assert len(window.asked) == 1
    window.estimate()
    window.apply()
    assert window.asked[-1] == ({**window.options()}, True) and window.refreshed
    assert "roughness zones 1, 4" in window.answer.toPlainText() and not window.apply_button.isEnabled()


def test_a_word_where_a_number_belongs_is_named(window):
    window.grain.setText("32")
    window.entries["depth"].setText("deep")
    window.estimate()
    assert window.asked == [] and "Mean water depth" in window.answer.toPlainText()


def test_a_refusal_is_shown_in_the_window(window):
    def refuses(*_args, **_kwargs):
        raise RuntimeError("a bed with dunes does not form in gravel")

    window.ctx.client.roughness = refuses
    window.grain.setText("32")
    window.estimate()
    assert "dunes" in window.answer.toPlainText() and window.estimate_button.isEnabled()


def test_the_choices_are_those_of_the_library():
    """The lists of the window against ``axqua.roughness``, read as text: the library is not there under QGIS."""
    import ast

    from axqua_plugin.gui import roughness_dialog

    tree = ast.parse((Path(__file__).resolve().parents[2] / "src/axqua/roughness.py").read_text(encoding="utf-8"))
    tables = {node.targets[0].id: ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign) and node.targets[0].id in ("SIZES", "BEDS")}
    assert [key for key, _text in roughness_dialog.SIZES] == list(tables["SIZES"])
    assert [key for key, _text in roughness_dialog.BEDS] == ["auto", *tables["BEDS"]]


def test_the_client_leaves_empty_entries_out():
    from axqua_plugin.core import runner_client

    sent = []
    client = runner_client.RunnerClient("stub")
    client.call = lambda args, **kwargs: sent.append(args) or SimpleNamespace(data={})
    client.roughness("/c/a.axq-case", {"grain-size": "32", "depth": "", "size": "dm"}, apply=True)
    assert sent == [["roughness", "/c/a.axq-case", "--grain-size", "32", "--size", "dm", "--apply"]]
