"""The window *Surface velocity*: what it asks axqua, what it shows first, and that it saves nothing in the case by itself."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("qgis.core", reason="PyQGIS is not importable in this interpreter")

CASE = Path("/cases/reach.axq-case")
ANSWER = {"files": {"points": "/cases/surface-velocity/a-at-0.6h.gpkg", "figure": "/cases/surface-velocity/a-check.png"}, "notice": "surface only", "warnings": ["only 2 < 5 profiles"],
          "lines": ["surface only", "40 points at 0.6 of the water depth", "warning: only 2 < 5 profiles"]}


@pytest.fixture
def window(qgis_app, monkeypatch):
    from axqua_plugin.gui import surface_dialog

    def at_once(_description, work, *, on_success=None, on_error=None, **_kwargs):
        try:
            answer = work()
        except Exception as exc:  # noqa: BLE001 - as the real task does
            on_error(exc)
        else:
            on_success(answer)

    asked, opened, warned = [], [], []

    def survey_surface(case, field, verticals=(), points=40):
        asked.append((case, field, verticals, points))
        if field == "bad.gpkg":
            raise RuntimeError("no velocity components")
        return dict(ANSWER)

    monkeypatch.setattr(surface_dialog, "run_async", at_once)
    client = SimpleNamespace(survey_surface=survey_surface)
    dock = SimpleNamespace(show_section=lambda key: opened.append(key), case_tab=SimpleNamespace(edit_case=lambda **kwargs: opened.append(kwargs)))
    project = SimpleNamespace(active_case_path=lambda: CASE)
    context = SimpleNamespace(client=client, client_or_warn=lambda: client, dock=dock, project=project, warn=warned.append)
    dialog = surface_dialog.SurfaceDialog(context, CASE)
    dialog.asked, dialog.opened, dialog.warned = asked, opened, warned
    yield dialog
    dialog.deleteLater()


def test_it_converts_and_shows_the_warnings_first(window):
    assert not window.convert_button.isEnabled() and not window.add_button.isEnabled() and not window.figure_button.isEnabled()
    window.field.setText("a.gpkg")
    window.verticals.setText("ft.gpkg")
    window.points.setValue(25)
    window.convert()
    assert window.asked == [(CASE, "a.gpkg", ["ft.gpkg"], 25)]
    text = window.answer.toPlainText()
    assert text.startswith("Check before you use the points") and text.index("Only 2 < 5 profiles") < text.index("Result") < text.index("40 points")
    assert "warning:" not in text and "surface only" not in text
    assert window.add_button.isEnabled() and window.figure_button.isEnabled()
    window.points.setValue(30)                                     # the answer belongs to the entries before
    assert window.answer.toPlainText() == "" and not window.add_button.isEnabled()


def test_an_error_is_shown_and_leaves_nothing_to_add(window):
    window.field.setText("bad.gpkg")
    window.convert()
    assert "no velocity components" in window.answer.toPlainText() and not window.add_button.isEnabled() and window.convert_button.isEnabled()


def test_the_points_are_entered_in_the_settings_of_their_own_case_only(window):
    window.field.setText("a.gpkg")
    window.convert()
    window.add_points()
    assert window.opened == ["case", {"block": "ground_truth", "measurements": ANSWER["files"]["points"]}]
    window.ctx.project.active_case_path = lambda: Path("/cases/other.axq-case")
    window.add_points()
    assert len(window.opened) == 2 and "belongs to reach.axq-case" in window.warned[0]


def test_the_client_names_every_file(monkeypatch):
    from axqua_plugin.core.runner_client import RunnerClient

    calls = []
    client = RunnerClient.__new__(RunnerClient)
    monkeypatch.setattr(RunnerClient, "_newer_call", lambda self, args, *rest, **kwargs: calls.append(args) or {})
    client.survey_surface("c.axq-case", "a.gpkg", ["ft.gpkg", "adcp.csv"], 12)
    assert calls == [["survey", "surface", "c.axq-case", "--field", "a.gpkg", "--points", "12", "--verticals", "ft.gpkg", "--verticals", "adcp.csv"]]
