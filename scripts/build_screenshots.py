#!/usr/bin/env python3
"""Take the screenshots of the plugin that the documentation shows.

The figures ``docs/img/gui-*.png`` are not made by hand. This script starts QGIS
without a window, opens the aXqua panel with one case, brings each tab and each editor
to the front, and saves a picture of it in which the places a text refers to are framed
and numbered. A figure therefore shows the plugin as it is, and is made again with one
command when the plugin changes::

    python scripts/build_screenshots.py --case <folder>/<name>.axq-case

The case has to be built and to have a completed steady job, so that the tabs show
what a user sees while working: the job list with its jobs, the checkup table, the
results. The figures of the hydrology mode need a case in that mode and are taken on
their own: ``--only "hydrology editor,hydrology,hydrology wizard,hydrology sediment wizard"``. The
names of the figures of a case with a structure begin with ``structures``, those of a lake
with ``lake``; ``--only "structures *"`` takes all of them (the cases are described in
``docs/CLAUDE.md``). A case with the blocks ``calibration``, ``openfoam`` and ``fine_sediment``
shows those boxes filled, and the figure of the fine sediment simulation needs that
block. The script fails, and says which figure, when a widget that a caption explains
is not on the screen: a figure whose numbers no longer match its caption is worse than
none. How many marks each figure has is recorded in ``gui-screenshots.json`` beside
the figures, which a test compares with the captions.

QGIS is started through ``scripts/qgis_dev.sh`` (the QGIS of the conda environment
``qgis-dev``) with a QGIS profile of its own in a temporary folder, so no profile of
the user is touched. The same file is what runs inside QGIS: started there, it takes
the screenshots; started with Python, it starts QGIS and then reduces the pictures to
a palette of colors, which keeps the repository small.
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path

#: The size of the panel in the figures, in pixels.
PANEL = (800, 980)
MARK = "#d7301f"


def draw_marks(pixmap, frames) -> None:
    """Frame each rectangle and number it, in the style every figure here uses.

    Module level rather than inside :func:`take_screenshots` because not every figure
    needs a case: the settings dialog is the plugin talking about itself, and
    ``scripts/build_settings_screenshot.py`` takes it without building anything. Two
    copies of this drawing would drift, and a reader would see it.
    """
    from qgis.PyQt.QtCore import QRect, Qt
    from qgis.PyQt.QtGui import QColor, QFont, QPainter, QPen

    from axqua.compat import enum_value

    painter = QPainter(pixmap)
    painter.setRenderHint(enum_value(QPainter, "RenderHint.Antialiasing",
                                     "Antialiasing"))
    font = QFont(painter.font())
    font.setBold(True)
    font.setPixelSize(15)
    painter.setFont(font)
    for rect in frames:                               # all frames first ...
        painter.setPen(QPen(QColor(MARK), 3))
        painter.setBrush(QColor(0, 0, 0, 0))
        painter.drawRoundedRect(rect, 6, 6)
    for number, rect in enumerate(frames, start=1):   # ... so no number is covered
        badge = QRect(max(rect.left() - 12, 2), max(rect.top() - 12, 2), 24, 24)
        painter.setPen(QPen(QColor("white"), 1))
        painter.setBrush(QColor(MARK))
        painter.drawEllipse(badge)
        painter.drawText(badge, int(enum_value(Qt, "AlignmentFlag.AlignCenter",
                                               "AlignCenter")), str(number))
    painter.end()


def inside_qgis() -> bool:
    try:
        from qgis.utils import iface
    except ImportError:
        return False
    return iface is not None


# ============================================================ the part inside QGIS


def take_screenshots() -> None:
    # The painting imports moved with the painting: draw_marks owns them now.
    from qgis.PyQt.QtCore import QEventLoop, QPoint, QRect, QTimer
    from qgis.PyQt.QtWidgets import QGroupBox, QListWidget, QPushButton, QTableWidget
    from qgis.utils import iface, plugins

    out = Path(os.environ["AXQUA_SHOTS_OUT"])
    case = Path(os.environ["AXQUA_SHOTS_CASE"])
    #: the figures to take, by the names of the loop at the end; empty: all of a river
    only = {n.strip() for n in os.environ.get("AXQUA_SHOTS_ONLY", "").split(",")
            if n.strip()}
    out.mkdir(parents=True, exist_ok=True)
    report: dict = {"figures": {}, "failed": {}}

    def save_report() -> None:
        (out / ".gui-screenshots-run.json").write_text(json.dumps(report, indent=1),
                                                       encoding="utf-8")

    def wait(ms: int) -> None:
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def until(condition, seconds: float = 60.0) -> bool:
        for _ in range(int(seconds * 5)):
            try:
                if condition():
                    return True
            except Exception:                            # noqa: BLE001 - not there yet
                pass
            wait(200)
        return False

    def first(root, kind, text: str = ""):
        """The first visible child of *kind* whose text or title starts with *text*."""
        for child in root.findChildren(kind):
            label = child.title() if isinstance(child, QGroupBox) else (
                child.text() if hasattr(child, "text") else "")
            if child.isVisible() and str(label).replace("&", "").startswith(text):
                return child
        raise LookupError(f"no visible {kind.__name__} '{text}'")

    def box_of(root, target) -> QRect:
        if isinstance(target, QRect):
            return target
        if isinstance(target, (list, tuple)):            # several widgets, one frame
            rect = box_of(root, target[0])
            for other in target[1:]:
                rect = rect.united(box_of(root, other))
            return rect
        return QRect(target.mapTo(root, QPoint(0, 0)), target.size())

    #: What a figure shows in place of the folders of the computer it was made on.
    neutral = sorted({
        os.environ.get("AXQUA_HOME", ""): "/home/user/.config/axqua",
        os.environ.get("AXQUA_JOB_ROOT", ""): "/home/user/.local/share/axqua/jobs",
        str(case.parent.parent): "/home/user/cases",
        str(Path.home()): "/home/user",
        "/home/modelling": "/opt",
    }.items(), key=lambda pair: -len(pair[0]))

    def said(text: str) -> str:
        for private, public in neutral:
            if private:
                text = text.replace(private, public)
        return text

    def neutralize(root) -> None:
        """Replace the folders of this computer in every text of *root*."""
        from qgis.PyQt.QtWidgets import (QLabel, QLineEdit, QPlainTextEdit,
                                         QTableWidget as Table, QTextBrowser)
        for child in root.findChildren(QLabel) + root.findChildren(QLineEdit):
            if said(child.text()) != child.text():
                child.setText(said(child.text()))
                if isinstance(child, QLineEdit):
                    child.setCursorPosition(0)
        for child in root.findChildren(QLineEdit):       # the gray text of an empty row
            if said(child.placeholderText()) != child.placeholderText():
                child.setPlaceholderText(said(child.placeholderText()))
        for child in root.findChildren(QPlainTextEdit):
            if said(child.toPlainText()) != child.toPlainText():
                child.setPlainText(said(child.toPlainText()))
        for child in root.findChildren(QTextBrowser):
            if said(child.toPlainText()) != child.toPlainText():
                child.setHtml(said(child.toHtml()))
        for child in root.findChildren(QListWidget):
            for row in range(child.count()):
                child.item(row).setText(said(child.item(row).text()))
        for child in root.findChildren(Table):
            for row in range(child.rowCount()):
                for column in range(child.columnCount()):
                    item = child.item(row, column)
                    if item is not None and said(item.text()) != item.text():
                        item.setText(said(item.text()))

    def shot(root, name: str, marks: list) -> None:
        """Save a picture of *root* with the *marks* framed and numbered."""
        neutralize(root)
        wait(500)
        for number, mark in enumerate(marks, start=1):
            for widget in (mark if isinstance(mark, (list, tuple)) else [mark]):
                if not isinstance(widget, QRect) and widget.visibleRegion().isEmpty():
                    # the caption would explain a number the picture does not have
                    raise LookupError(f"mark {number} of {name} is not on the screen")
        pixmap = root.grab()
        limits = pixmap.rect().adjusted(2, 2, -2, -2)
        draw_marks(pixmap, [box_of(root, target).adjusted(-4, -4, 4, 4)
                            .intersected(limits) for target in marks])
        pixmap.save(str(out / f"{name}.png"))
        report["figures"][name] = len(marks)
        save_report()

    def attempt(name: str, action) -> None:
        """One figure failing must not cost the others."""
        try:
            action()
        except Exception:                                # noqa: BLE001
            report["failed"][name] = traceback.format_exc(limit=3)
            save_report()

    def buttons(root, *texts):
        return [first(root, QPushButton, text) for text in texts]

    dock = plugins["axqua"].dock
    client = dock.ctx.client
    dock.setFloating(True)
    dock.resize(*PANEL)
    dock.show()
    tab = dock.configuration_tab
    until(lambda: "axqua " in tab.runner_label.text(), 90)
    until(lambda: tab.profile is not None, 60)
    until(lambda: bool(tab.overview.get("targets")), 90)
    dock.add_case(case)                    # as *Add case...* does: the list is filled
    dock.set_active_case(str(case))
    until(lambda: dock.ctx.case_view is not None, 90)
    until(lambda: "checking" not in dock.case_tab.capability_label.text(), 120)
    dock.jobs_tab.refresh()
    until(lambda: dock.jobs_tab.table.rowCount() > 0, 10 if only else 30)
    wait(1500)

    # ---- Configuration -----------------------------------------------------------
    def configuration() -> None:
        from qgis.PyQt.QtWidgets import QScrollArea, QSplitter

        dock.show_section("configuration")
        # The tab scrolls in a panel that is lower than its three boxes. The picture is
        # taken of a panel high enough to show them, with the added height given to
        # the tab and not to the job list below it.
        splitter = dock.findChild(QSplitter)
        before = splitter.sizes()
        need = tab.findChild(QScrollArea).widget().sizeHint().height() + 70
        dock.resize(PANEL[0], need + before[-1] + 40)
        wait(300)
        splitter.setSizes([need, before[-1]])
        wait(400)
        try:
            shot(dock, "gui-configuration", [
                first(tab, QGroupBox, "aXqua program"),
                first(tab, QGroupBox, "Profile of this computer"),
                first(tab, QGroupBox, "Simulation"),
                dock.help_button])
        finally:
            dock.resize(*PANEL)
            wait(200)
            splitter.setSizes(before)

    def profile_editor() -> None:
        from axqua.gui.profile_editor import ProfileEditor
        editor = ProfileEditor(client, tab.profile)
        editor.resize(760, 760)
        editor.show()
        rows = editor._widgets
        shot(editor, "gui-profile-editor", [
            rows["installations.telemac"].parentWidget(),
            rows["solvers.telemac.setup_script"].parentWidget(),
            rows["solvers.telemac.mpi_processes"].parentWidget(),
            [editor.save_button, editor.cancel_button, editor.exit_button]])
        editor.reject()

    def wizard() -> None:
        from axqua.gui.install_wizard import InstallWizard
        window = InstallWizard(client, "openfoam", tab.overview)
        window.resize(792, 780)                # every hint whole, with "Install for"
        window.show()
        fields = window._widgets
        shot(window, "gui-install-wizard", [
            fields["scope"].parentWidget(),
            fields["folder"].parentWidget(),
            fields["reuse_openfoam"].parentWidget(),
            fields["viewers"].parentWidget(),
            window.next_button])
        window.close()

    def setup_wizard() -> None:
        """The tab Existing installation, for the OpenFOAM that a login shell of the
        computer carries (another release, no sediment solvers): the verdict that a
        valid installation lacks aXqua modules. AXQUA_SHOTS_OPENFOAM names another."""
        from axqua.gui.setup_wizard import SetupWizard
        script = os.environ.get("AXQUA_SHOTS_OPENFOAM",
                                "/home/modelling/OpenFOAM/OpenFOAM-9/etc/bashrc")
        window = SetupWizard(client, "openfoam", found=script)
        window.resize(792, 860)
        window.show()
        window.go_next()
        window.check()
        until(lambda: window.answer is not None, 120)
        wait(500)
        # the neutral folders written into the field must not count as another file
        window.script_edit.blockSignals(True)
        shot(window, "gui-setup-wizard", [
            window.tabs.tabBar(),
            window.pattern_label,
            window.script_edit.parentWidget(),
            [window.verdict_label, window.modules_label],
            window.use_button])
        window.close()

    # ---- Case Setup --------------------------------------------------------------
    def case_setup() -> None:
        dock.show_section("case")
        page = dock.case_tab
        shot(dock, "gui-case-setup", [
            buttons(page, "Add case", "Example case"),
            page.case_list,
            page.capability_label,
            buttons(page, "Open case settings", "Check")])

    def case_editor() -> None:
        from axqua.gui.case_editor import CaseEditor
        read = client.case_read(case)
        editor = CaseEditor(client, case, read.get("data") or {}, client.schema())
        editor.resize(900, 760)
        editor.show()
        wait(300)

        def select(block: str) -> None:
            names = [editor.section_list.item(i).text().lower()
                     for i in range(editor.section_list.count())]
            row = next(i for i, text in enumerate(names) if block in text)
            editor.section_list.setCurrentRow(row)
            wait(300)

        from qgis.PyQt.QtWidgets import QComboBox

        select("geodata")
        page = editor.stack.currentWidget()
        browse = first(page, QPushButton, "...")
        adder = next(box for box in page.findChildren(QComboBox)
                     if box.isVisible() and box.itemText(0).startswith("Add setting"))
        shot(editor, "gui-case-editor", [
            editor.section_list,
            browse.parentWidget(),
            adder,
            [editor.save_button, editor.cancel_button, editor.exit_button]])
        try:
            # both are frames of the page Morphodynamic simulation
            from qgis.PyQt.QtWidgets import QScrollArea

            for frame, name in (("Sediment transport", "gui-case-editor-morphodynamics"),
                                ("Fine sediment", "gui-case-editor-fine-sediment")):
                select("morphodynamic")
                scroll = editor.stack.currentWidget()
                box = first(scroll, QGroupBox, frame)
                if isinstance(scroll, QScrollArea):
                    scroll.ensureWidgetVisible(box, 0, 0)
                    wait(200)
                shot(editor, name, [
                    editor.section_list.visualItemRect(editor.section_list.currentItem())
                    .translated(editor.section_list.viewport().mapTo(editor,
                                                                    QPoint(0, 0))),
                    box])
        finally:
            editor.reject()

    # ---- the workflow tabs -------------------------------------------------------
    def preprocessing() -> None:
        dock.show_section("preprocessing")
        page = dock.page("preprocessing")
        shot(dock, "gui-preprocessing", [
            page.build_button, first(page, QTableWidget), dock.jobs_tab.table])

    def capability_box(page, solver: str, capability: str):
        inner = page.tab(solver, capability)
        parent = inner.parentWidget()
        return inner, (parent if isinstance(parent, QGroupBox) else inner)

    def sub_tab_bar(key: str):
        return dock.subtabs[key].tabBar()

    def hydraulics() -> None:
        dock.show_section("hydraulics", "telemac")
        page = dock.page("hydraulics", "telemac")
        inner, box = capability_box(page, "telemac", "steady2d")
        shot(dock, "gui-hydraulics-telemac", [
            sub_tab_bar("hydraulics"), box, inner.submit_button, inner.results_button,
            dock.jobs_tab])
        dock.show_section("hydraulics", "openfoam")
        page = dock.page("hydraulics", "openfoam")
        inner, box = capability_box(page, "openfoam", "free_surface_3d")
        warm_up = inner._build_fields["pre_run"]
        shot(dock, "gui-hydraulics-openfoam", [
            [inner.options_form.labelForField(warm_up), warm_up],
            inner.build_button, inner.submit_button])

    def fine_sediment() -> None:
        dock.show_section("hydraulics", "morphodynamics")
        page = dock.page("hydraulics", "morphodynamics")
        page.choose("openfoam")
        wait(300)
        inner, box = capability_box(page, "openfoam", "morphodynamics")
        shot(dock, "gui-morphodynamics-openfoam", [
            page.solver_choice, inner.options_box, inner.build_button,
            inner.submit_button, inner.results_button])

    def mesh_convergence() -> None:
        dock.show_section("hydraulics", "mesh")
        page = dock.page("hydraulics", "mesh")
        page.choose("telemac")
        wait(300)
        inner, box = capability_box(page, "telemac", "mesh_convergence")
        shot(dock, "gui-mesh-convergence", [page.solver_choice, inner.options_box,
                                            inner.submit_button, inner.results_button])

    def calibration() -> None:
        dock.show_section("calibration")
        page = dock.page("calibration")
        box = page.validation
        until(lambda: bool(box.info), 60)
        wait(500)
        inner, _box = capability_box(page, "telemac", "calibration")
        dock.resize(PANEL[0], 1330)
        wait(400)
        try:
            shot(dock, "gui-calibration", [
                inner.options_box, inner.submit_button,
                box.layer.parentWidget() or box.layer,
                [box.save_button, box.run_button]])
        finally:
            dock.resize(*PANEL)

    def postprocessing() -> None:
        dock.show_section("postprocessing", "qgis")
        page = dock.page("postprocessing", "qgis")
        shot(dock, "gui-postprocessing-qgis", [
            first(page, QGroupBox, "Results on the map"),
            first(page, QGroupBox, "Predefined map styles"),
            first(page, QGroupBox, "Map for a report and movie")])
        dock.show_section("postprocessing", "paraview")
        page = dock.page("postprocessing", "paraview")
        until(lambda: page.table.rowCount() > 0, 60)
        page.table.selectRow(0)
        shot(dock, "gui-postprocessing-paraview", [
            sub_tab_bar("postprocessing"), page.table, page.export_button,
            page.open_button])

    # ---- the hydrology mode (a case in hydrology mode: --only hydrology...) -------
    def hydrology_editor() -> None:
        from axqua.gui.case_editor import CaseEditor
        read = client.case_read(case)
        editor = CaseEditor(client, case, read.get("data") or {}, client.schema())
        editor.resize(1180, 760)                   # the label of the switch in one piece
        editor.show()
        wait(300)
        names = [editor.section_list.item(i).text()
                 for i in range(editor.section_list.count())]
        editor.section_list.setCurrentRow(names.index("Mesh configuration"))
        wait(300)
        try:
            # the texts first: a long path in the header wraps, and its neutral
            # replacement does not, which moves the list after it was measured
            neutralize(editor)
            wait(300)
            switch = editor._switch_boxes["hydrology"][0]     # the one on the mesh page
            page = editor.section_list.visualItemRect(
                editor.section_list.item(names.index("Hydrology"))).translated(
                editor.section_list.viewport().mapTo(editor, QPoint(0, 0)))
            shot(editor, "gui-case-editor-hydrology", [
                switch, first(editor.stack.currentWidget(), QGroupBox, "TELEMAC mesh"),
                page])
        finally:
            editor.reject()

    def hydrology() -> None:
        dock.show_section("hydraulics", "hydrology")
        page = dock.page("hydraulics", "hydrology")
        until(lambda: page.data.summary.text().startswith("Catchment"), 60)
        until(lambda: page.data.check_button.isEnabled(), 120)
        wait(500)
        inner, box = capability_box(page, "telemac", "hydrology")
        shot(dock, "gui-hydrology", [
            sub_tab_bar("hydraulics"), [inner.build_button, inner.submit_button],
            page.data.summary, page.data.finding_list,
            [page.data.wizard_button, page.data.sediment_button,
             page.data.check_button]])

    def hydrology_wizard() -> None:
        from axqua.gui.hydrology_wizard import HydrologyWizard
        page = dock.page("hydraulics", "hydrology")
        window = HydrologyWizard(dock.ctx, case, page.data.info)
        window.resize(860, 1500)
        window.show()
        until(lambda: "<a href" in window._portal_labels[0][0].text(), 60)
        wait(500)
        rain = window.tabs.widget(0).widget()
        shot(window, "gui-hydrology-wizard", [
            window.tabs.tabBar(), window._portal_labels[0][0],
            first(rain, QGroupBox, "A rain record"),
            first(rain, QGroupBox, "A design storm"),
            first(rain, QGroupBox, "A past event"), window.next_button])
        window.close()

    def sediment_wizard() -> None:
        """The Sediment transport wizard on its tab Recommendation."""
        from axqua.gui.sediment_wizard import SedimentWizard
        dock.show_section("hydraulics", "hydrology")    # the box reads the case's data
        page = dock.page("hydraulics", "hydrology")
        until(lambda: bool((page.data.info or {}).get("sediment")), 60)
        window = SedimentWizard(dock.ctx, case, page.data.info)
        window.resize(860, 900)
        window.show()
        window.tabs.setCurrentIndex(2)                 # asks for the recommendation
        until(lambda: window.answer is not None, 120)
        wait(500)
        shot(window, "gui-sediment-wizard", [
            window.tabs.tabBar(), window.title_label, window.reasons_label,
            window.warnings_label, window.settings_label, window.transport])
        window.close()

    def batch() -> None:
        dock.show_section("batch")
        page = dock.page("batch")
        shot(dock, "gui-batch", [first(page, QListWidget), page.submit_button,
                                 page.script_button])

    def workflow() -> None:
        """The window *Workflow*. It starts the river workflow for the case if the case has none."""
        window = dock.open_workflow("river")
        if not until(lambda: bool(window.data) and not window._busy, 60):
            raise LookupError("axqua did not answer with the steps of the workflow")
        window.resize(1000, 640)
        wait(500)
        shot(window, "gui-workflow", [
            [window.goals_label, *window.goal_boxes.values()], window.tree,
            window.step_text, window.action_button])
        dock.close_workflow()

    # ---- maps, on a canvas of their own ------------------------------------------
    settings = (client.case_read(case).get("data") or {})

    def file_of(key: str) -> Path:
        """The file that the setting *key* of the case names (``geodata.boundary``)."""
        block, entry = key.split(".")
        value = (settings.get(block) or {}).get(entry)
        if not value:
            raise LookupError(f"the case has no {key}")
        return case.parent / value

    def drawn(path: Path, symbol: dict, *, kind: str = "line", layer: str = "", where: str = "", field: str = "type"):
        """A vector layer with one simple symbol; *where* keeps the features whose column *field* (the beginning of its name) begins with it, or does not with a leading ``not``."""
        from qgis.core import QgsFillSymbol, QgsLineSymbol, QgsSingleSymbolRenderer, QgsVectorLayer
        found = QgsVectorLayer(f"{path}|layername={layer}" if layer else str(path), path.stem, "ogr")
        if not found.isValid():
            raise LookupError(f"{path} cannot be read")
        if where:
            column = next(f.name() for f in found.fields() if f.name().lower().startswith(field))
            word = where.removeprefix("not ")
            found.setSubsetString(f"lower(\"{column}\") {'NOT ' if word != where else ''}LIKE '{word}%'")
        maker = QgsFillSymbol if kind == "fill" else QgsLineSymbol
        found.setRenderer(QgsSingleSymbolRenderer(maker.createSimple(symbol)))
        return found

    def relief(path: Path):
        from qgis.core import QgsHillshadeRenderer, QgsRasterLayer
        found = QgsRasterLayer(str(path), path.stem)
        renderer = QgsHillshadeRenderer(found.dataProvider(), 1, 315.0, 45.0)
        renderer.setOpacity(0.45)
        found.setRenderer(renderer)
        return found

    def result(path: Path, variable: str, style: str):
        """A result as *Load results* draws it."""
        from axqua.core.result_loader import ResultItem, ResultLoader
        loader = ResultLoader(min_depth=0.01 if style == "water-depth" else 0.001)      # sheet flow is millimeters deep
        item = ResultItem(name=path.stem, path=path, kind="mesh", style="water-depth" if style == "sheet" else style, variable=variable)
        layer = loader._layer_for(item)
        loader._style(layer, item)
        loader._last_step(layer, item)
        if loader.warnings:
            raise LookupError("; ".join(loader.warnings))
        return layer

    def map_shot(name: str, layers: list, extent, marks: list = (), size=(1200, 760), time=None) -> None:
        """A picture of *layers* (top first) around *extent*, with rectangles in map coordinates as *marks*, at the *time* of a result."""
        from qgis.core import QgsCoordinateReferenceSystem
        from qgis.gui import QgsMapCanvas
        canvas = QgsMapCanvas()
        canvas.resize(*size)
        crs = QgsCoordinateReferenceSystem(f"EPSG:{(settings.get('project') or {}).get('crs_epsg', 25832)}")
        canvas.setDestinationCrs(crs)
        for layer in layers:
            if not layer.crs().isValid():
                layer.setCrs(crs)
        canvas.setLayers(layers)
        if time is not None:
            canvas.setTemporalRange(time)
        canvas.setExtent(extent)
        canvas.show()
        canvas.refresh()
        wait(1500)
        canvas.waitWhileRendering()
        wait(500)
        to = canvas.getCoordinateTransform()

        def frame(box) -> QRect:
            a, b = to.transform(box.xMinimum(), box.yMaximum()), to.transform(box.xMaximum(), box.yMinimum())
            return QRect(int(a.x()), int(a.y()), max(int(b.x() - a.x()), 12), max(int(b.y() - a.y()), 12))

        shot(canvas, name, [frame(box) for box in marks])
        canvas.close()

    def boxes(layer) -> list:
        return [feature.geometry().boundingBox() for feature in layer.getFeatures()]

    def around(center, width: float, height: float):
        from qgis.core import QgsRectangle
        return QgsRectangle(center.x() - width / 2, center.y() - height / 2, center.x() + width / 2, center.y() + height / 2)

    def zones_by_kind() -> tuple:
        """The mesh zones of the channel and those of the floodplain."""
        path = file_of("geodata.mesh_zones")
        return (drawn(path, {"color": "79,129,189,95", "outline_color": "#4f81bd", "outline_width": "0.3"}, kind="fill", where="main channel", field="zone"),
                drawn(path, {"color": "118,150,60,60", "outline_color": "#76963c", "outline_width": "0.3"}, kind="fill", where="not main channel", field="zone"))

    def map_geodata() -> None:
        """The layers a river model starts from, drawn over the terrain."""
        outline = drawn(file_of("geodata.boundary"), {"color": "0,0,0,0", "outline_color": "#1f1f1f", "outline_width": "0.7"}, kind="fill")
        channel, floodplain = zones_by_kind()
        axis = drawn(file_of("geodata.channel_centerline"), {"color": "#e69f00", "width": "0.7", "line_style": "dash"})
        lines = file_of("boundaries.liquid_boundaries")
        inflow = drawn(lines, {"color": "#0072b2", "width": "2.2"}, where="inflow")
        outflow = drawn(lines, {"color": "#d55e00", "width": "2.2"}, where="outflow")
        extent = outline.extent()
        extent.scale(1.06)
        longest = max(axis.getFeatures(), key=lambda f: f.geometry().length()).geometry()
        on_axis = longest.interpolate(longest.length() * 0.62).asPoint()
        # the longest straight stretch of the outline, and a place in the floodplain beside it
        corners = [v for f in outline.getFeatures() for v in f.geometry().vertices()]
        a, b = max(zip(corners, corners[1:]), key=lambda pair: pair[0].distance(pair[1]))
        edge = type(on_axis)(0.5 * (a.x() + b.x()), 0.5 * (a.y() + b.y()))
        ground = max(floodplain.getFeatures(), key=lambda f: f.geometry().area()).geometry().poleOfInaccessibility(1.0)[0].asPoint()
        map_shot("gui-map-geodata", [inflow, outflow, axis, floodplain, channel, outline, relief(file_of("geodata.dem_initial"))], extent,
                 [around(edge, 24, 16), max(boxes(inflow), key=lambda box: box.width() + box.height()), boxes(outflow)[0], around(on_axis, 34, 20), around(ground, 30, 20)])

    def map_mesh() -> None:
        """The mesh at the first inflow line, with the bed elevation."""
        from qgis.core import QgsMeshLayer
        from qgis.PyQt.QtGui import QColor
        mesh = QgsMeshLayer(str(case.parent / "axqua-case" / "simulation" / "geometry.slf"), "mesh", "mdal")
        look = mesh.rendererSettings()
        look.setActiveScalarDatasetGroup(-1)
        edges = look.nativeMeshSettings()
        edges.setEnabled(True)
        edges.setColor(QColor("#5b5b5b"))
        edges.setLineWidth(0.12)
        look.setNativeMeshSettings(edges)
        mesh.setRendererSettings(look)
        lines = file_of("boundaries.liquid_boundaries")
        inflow = drawn(lines, {"color": "#0072b2", "width": "1.6"}, where="inflow")
        first_line = max(boxes(inflow), key=lambda box: box.width() * box.height())
        middle = first_line.center()
        axis = drawn(file_of("geodata.channel_centerline"), {"color": "#e69f00", "width": "0.6"})
        nearest = min((f.geometry() for f in axis.getFeatures()), key=lambda g: g.distance(type(g).fromPointXY(middle)))
        inside = nearest.interpolate(nearest.lineLocatePoint(type(nearest).fromPointXY(middle)) + 22.0).asPoint()
        view = around(inside, 72.0, 46.0)
        map_shot("gui-map-mesh", [inflow, mesh, *zones_by_kind()], view,
                 [first_line, around(inside, 9.0, 6.0), around(type(inside)(inside.x() + 21.0, inside.y() - 15.0), 9.0, 6.0)])

    # ---- the windows a workflow opens --------------------------------------------
    def workflow_of(key: str, name: str, step: str):
        """The window *Workflow* of the workflow *key* with its step *step* selected."""
        def take() -> None:
            window = dock.open_workflow(key)
            if not until(lambda: bool(window.data) and not window._busy, 60):
                raise LookupError("axqua did not answer with the steps of the workflow")
            window.resize(1000, 760)
            window.tree.setCurrentItem(window._items[step])
            wait(500)
            shot(window, name, [window.tree, window.step_text, window.action_button])
            dock.close_workflow()
        return take

    def roughness() -> None:
        window = dock.open_roughness()
        window.grain.setText("64")
        window.estimate()
        until(lambda: window.shown is not None and window.apply_button.isEnabled(), 60)
        window.resize(640, 700)
        shot(window, "gui-roughness", [window.grain, [window.size, window.bed], window.value, window.apply_button])
        window.close()

    def eco(tab: str, name: str, marks, action: str = "", size=(900, 980)):
        """The window *Ecohydraulics* at one of its tabs, with the answer of *action*."""
        def take() -> None:
            window = dock.open_ecohydraulics(tab)
            window.resize(*size)
            until(lambda: window.stages.count() > 0, 90)
            if action:
                window.evaluate(tab, action)
                until(lambda: tab in window.answers, 180)
            wait(500)
            window._scale()
            wait(200)
            shot(window, name, marks(window))
            window.close()
        return take

    def survey_planner() -> None:
        from axqua.gui.survey_wizard import SurveyWizard
        window = SurveyWizard(dock.ctx, case)
        window.resize(860, 1240)
        window.show()
        until(lambda: window.table.rowCount() > 0, 90)
        shot(window, "gui-survey-planner", [
            window.tabs.tabBar(), list(window.kind_boxes.values()), window.table, window.next_button])
        window.close()

    def surface_velocity() -> None:
        """The surface velocities of ``surface-velocity.gpkg`` beside the measurements of the case."""
        from axqua.gui.surface_dialog import SurfaceDialog
        window = SurfaceDialog(dock.ctx, case)
        window.resize(780, 660)
        window.show()
        window.field.setText(str(case.parent / "user-sources" / "ground-truth" / "surface-velocity.gpkg"))
        window.convert()
        until(lambda: window.add_button.isEnabled(), 120)
        # the shown text belongs to the entries, and the neutral folders must not count as a change of them
        window.field.blockSignals(True)
        shot(window, "gui-surface-velocity", [window.field, window.verticals, window.answer, [window.figure_button, window.add_button]])
        window.close()

    def calibration_parameters() -> None:
        from axqua.gui.calibration_parameters_wizard import CalibrationParametersWizard
        window = CalibrationParametersWizard(dock.ctx, case)
        window.resize(820, 640)
        window.show()
        until(lambda: window.zone_table.rowCount() > 0, 90)
        wait(300)
        shot(window, "gui-calibration-parameters", [window.tabs.tabBar(), window.zone_table, window.table_button])
        window.close()

    def opened_editor(title: str, size=(1000, 780)):
        """The case settings with the page *title* in front, and that page."""
        from axqua.gui.case_editor import CaseEditor
        editor = CaseEditor(client, case, client.case_read(case).get("data") or {}, client.schema())
        editor.resize(*size)
        editor.show()
        wait(300)
        names = [editor.section_list.item(i).text() for i in range(editor.section_list.count())]
        editor.section_list.setCurrentRow(names.index(title))
        wait(300)
        neutralize(editor)
        wait(300)
        return editor, editor.stack.currentWidget()

    def measurements() -> None:
        from axqua.gui.case_editor import MeasurementTable
        editor, page = opened_editor("Calibration and validation", (1420, 780))
        table = page.findChild(MeasurementTable)
        for column, width in enumerate((50, 330, 90, 120, 130)):
            table.table.setColumnWidth(column, width)
        try:
            shot(editor, "gui-case-editor-measurements", [
                table.table, first(table, QPushButton, "Add file"), editor.save_button])
        finally:
            editor.reject()

    def findings() -> None:
        """What *Check* says about a case with two mistakes in it."""
        dock.show_section("case")
        page = dock.case_tab
        page.check_case()
        until(lambda: bool(page.finding_list.findings), 90)
        wait(500)
        dock.resize(PANEL[0], 760)
        wait(300)
        try:
            shot(dock, "gui-findings", [first(page, QPushButton, "Check"), page.finding_list])
        finally:
            dock.resize(*PANEL)

    def logs() -> None:
        from axqua.gui.log_dialog import LogDialog
        job = next(j for j in dock.jobs_tab.table_model if j.kind == "steady" and j.state == "COMPLETED")
        window = LogDialog(job, dock.ctx)
        window.resize(1180, 600)
        window.show_it()
        until(lambda: len(window.view.toPlainText()) > 400, 60)
        wait(500)
        bar = window.view.verticalScrollBar()
        bar.setValue(bar.maximum())
        shot(window, "gui-logs", [window.solver_toggle, window.follow, window.path_label, window.view])
        window.close()

    # ---- a case with a structure (--only "structures *") --------------------------
    def structures_editor() -> None:
        editor, page = opened_editor("OpenFOAM", (1240, 760))
        row = editor.rows["openfoam.roi"]
        editor.cut_part(row)
        until(lambda: "cells" in editor.status.text(), 180)
        neutralize(editor)
        try:
            shot(editor, "gui-case-editor-openfoam", [
                editor.section_list.visualItemRect(editor.section_list.currentItem()).translated(
                    editor.section_list.viewport().mapTo(editor, QPoint(0, 0))),
                row.widget.parentWidget(), row.part_button, editor.status])
        finally:
            editor.reject()

    def structures_map() -> None:
        """The bridge and the outline of the OpenFOAM model on the water depth of the steady run."""
        from qgis.core import QgsWkbTypes
        path = file_of("geodata.structures")
        deck = drawn(path, {"color": "213,94,0,70", "outline_color": "#d55e00", "outline_width": "0.6"}, kind="fill", layer="structures", where="bridge deck")
        abutments = drawn(path, {"color": "#7a7a7a", "outline_color": "#1f1f1f", "outline_width": "0.4"}, kind="fill", layer="structures", where="bridge abutment")
        pier = drawn(path, {"color": "#1f1f1f", "outline_color": "#1f1f1f", "outline_width": "0.4"}, kind="fill", layer="structures", where="bridge pier")
        part = drawn(case.parent / "user-sources" / "geodata" / "openfoam-outline.gpkg", {"color": "0,0,0,0", "outline_color": "#6a3d9a", "outline_width": "1.0", "outline_style": "dash"}, kind="fill")
        depth = result(case.parent / "axqua-case" / "simulation" / "r2d.slf", "WATER DEPTH", "water-depth")
        middle = boxes(deck)[0].center()
        # where the outline crosses the water upstream of the bridge
        ring = next(part.getFeatures()).geometry().convertToType(QgsWkbTypes.GeometryType.LineGeometry, True)
        cut = min((ring.interpolate(s).asPoint() for s in range(int(ring.length()))), key=lambda p: abs(p.x() - (middle.x() - 25.0)) + abs(p.y() - (middle.y() - 8.0)))
        # one frame around the whole bridge would hide it: the deck is marked at its free end
        map_shot("gui-map-structures", [pier, abutments, deck, part, depth, relief(file_of("geodata.dem_initial"))], around(middle, 84.0, 53.0),
                 [around(type(middle)(0.5 * (middle.x() + boxes(abutments)[1].center().x()), 0.5 * (middle.y() + boxes(abutments)[1].center().y())), 3.4, 3.0),
                  boxes(pier)[0], boxes(abutments)[0], around(cut, 7.0, 5.0)])

    # ---- a lake or a reservoir (--only "lake *") -----------------------------------
    def lake_editor() -> None:
        from qgis.PyQt.QtWidgets import QScrollArea
        editor, page = opened_editor("Hydraulic simulation", (1000, 760))
        box = first(page, QGroupBox, "Layers of different temperature")
        if isinstance(page, QScrollArea):
            page.ensureWidgetVisible(box, 0, 0)
            wait(300)
        try:
            shot(editor, "gui-case-editor-layers", [
                editor.section_list.visualItemRect(editor.section_list.currentItem()).translated(
                    editor.section_list.viewport().mapTo(editor, QPoint(0, 0))), box])
        finally:
            editor.reject()

    # ---- more of the hydrology mode ------------------------------------------------
    def hydrology_tab(title: str, name: str, ready, marks, size=(860, 900)):
        def take() -> None:
            from axqua.gui.hydrology_wizard import TABS, HydrologyWizard
            dock.show_section("hydraulics", "hydrology")
            page = dock.page("hydraulics", "hydrology")
            until(lambda: bool(page.data.info), 60)
            window = HydrologyWizard(dock.ctx, case, page.data.info)
            window.resize(*size)
            window.show()
            window.tabs.setCurrentIndex(TABS.index(title))
            until(lambda: ready(window), 90)
            wait(500)
            shot(window, name, marks(window))
            window.close()
        return take

    def hydrology_storm() -> None:
        """The box in which a calibrated catchment gets another storm, with the comparison of its last run."""
        dock.show_section("calibration")
        box = dock.page("calibration").storm
        until(lambda: box.new_button.isEnabled() and bool(box.result.text()), 90)
        box.name.setText("2024-06-02")
        dock.resize(PANEL[0], 1500)                   # the box lies below the calibration
        wait(500)
        try:
            shot(box, "gui-storm", [box.name, box.new_button, box.result])
        finally:
            dock.resize(*PANEL)

    def hydrology_map() -> None:
        """The water depth on a field when the most water runs off, and the lines over which it leaves."""
        from axqua.core import styles
        from axqua.core.result_loader import _dataset_index, ensure_reference_time, time_range_of
        from qgis.core import QgsMeshDatasetIndex
        outline = drawn(file_of("geodata.boundary"), {"color": "0,0,0,0", "outline_color": "#1f1f1f", "outline_width": "0.5"}, kind="fill")
        lines = drawn(file_of("boundaries.liquid_boundaries"), {"color": "#d55e00", "width": "1.8"}, where="outflow")
        depth = result(case.parent / "axqua-case" / "simulation" / "r2d-hydrology.slf", "WATER DEPTH", "sheet")
        group, speed = _dataset_index(depth, "WATER DEPTH"), _dataset_index(depth, "SCALAR VELOCITY")
        step = max(range(depth.datasetCount(QgsMeshDatasetIndex(group, 0))), key=lambda k: depth.datasetMetadata(QgsMeshDatasetIndex(speed, k)).maximum())
        # sheet flow is millimeters deep, and a few hollows of the terrain would set the color scale
        look = depth.rendererSettings()
        look.setScalarSettings(group, styles.depth_settings(styles.DepthStyle(minimum=0.001, maximum=0.006)))
        depth.setRendererSettings(look)
        ensure_reference_time(depth)
        extent = outline.extent()
        extent.scale(1.08)
        map_shot("gui-map-runoff", [lines, outline, depth, relief(file_of("geodata.dem_initial"))], extent,
                 [around(f.geometry().interpolate(0.5 * f.geometry().length()).asPoint(), 26, 20) for f in lines.getFeatures()],
                 size=(1000, 860), time=time_range_of(depth, group, step))

    # ---- the panel in QGIS, with a result on the map -----------------------------
    def window() -> None:
        from qgis.core import QgsMeshLayer, QgsProject

        def loaded() -> list:
            return [layer for layer in QgsProject.instance().mapLayers().values()
                    if isinstance(layer, QgsMeshLayer)]

        dock.load_latest_results("steady")        # what *Load results* does
        if not until(lambda: len(loaded()) >= 2, 120):
            raise LookupError("the steady result of the case did not load")
        layers = loaded()
        depth = next(layer for layer in layers if "velocity" not in layer.name().lower()
                     and "geometry" not in layer.name().lower())
        for layer in layers:                              # the depth alone, with lines
            node = iface.layerTreeView().layerTreeModel().rootGroup().findLayer(layer.id())
            if node is not None:
                node.setItemVisibilityChecked(layer is depth)
        iface.setActiveLayer(depth)
        dock.show_section("postprocessing", "qgis")
        page = dock.page("postprocessing", "qgis")
        page.apply_style()
        iface.messageBar().clearWidgets()
        main = iface.mainWindow()
        dock.setFloating(False)
        main.resize(1500, 900)
        dock.setMinimumWidth(640)
        wait(800)
        canvas = iface.mapCanvas()
        extent = depth.extent()
        extent.scale(0.42)
        canvas.setExtent(extent)
        canvas.refreshAllLayers()
        wait(9000)
        shot(main, "gui-qgis-window", [dock, canvas, page.style_button])
        canvas.grab().save(str(out / "gui-map-streamlines.png"))
        report["figures"]["gui-map-streamlines"] = 0
        save_report()

    for name, action in (("configuration", configuration),
                         ("profile editor", profile_editor), ("wizard", wizard),
                         ("setup wizard", setup_wizard),
                         ("case setup", case_setup), ("case editor", case_editor),
                         ("preprocessing", preprocessing), ("hydraulics", hydraulics),
                         ("mesh convergence", mesh_convergence),
                         ("fine sediment", fine_sediment),
                         ("calibration", calibration), ("postprocessing", postprocessing),
                         ("batch", batch), ("workflow", workflow), ("window", window),
                         ("hydrology editor", hydrology_editor),
                         ("hydrology", hydrology),
                         ("hydrology wizard", hydrology_wizard),
                         ("hydrology sediment wizard", sediment_wizard),
                         ("map geodata", map_geodata), ("map mesh", map_mesh),
                         ("roughness", roughness), ("survey planner", survey_planner),
                         ("eco workflow", workflow_of("ecohydraulics", "gui-workflow-ecohydraulics", "habitat-area")),
                         ("eco discharges", eco("Discharges", "gui-eco-discharges", lambda w: [w.tabs.tabBar(), w.discharges, w.levels, w.states, w.simulate_button], size=(860, 450))),
                         ("eco habitat", eco("Habitat", "gui-eco-habitat", lambda w: [w.stages, [w.natural, w.present], w.answer, w.figure, [w.map_button, w.folder_button]], "habitat")),
                         ("eco stranding", eco("Stranding", "gui-eco-stranding", lambda w: [[w.stranding_depth, w.stranding_speed], [w.base, w.fall], w.event_button, w.answer], "stranding", (900, 1040))),
                         ("eco passage", eco("Passage", "gui-eco-passage", lambda w: [[w.fish, w.share], w.region, w.route_lines, w.result, w.answer], "passage")),
                         ("eco restoration", eco("Restoration", "gui-eco-restoration", lambda w: [w.measures, w.variant_button, w.compare_button, w.answer], "compare")),
                         ("surface velocity", surface_velocity),
                         ("measurements", measurements),
                         ("calibration parameters", calibration_parameters),
                         ("findings", findings), ("logs", logs),
                         ("structures workflow", workflow_of("structures", "gui-workflow-structures", "openfoam-settings")),
                         ("structures editor", structures_editor), ("structures map", structures_map),
                         ("lake workflow", workflow_of("reservoir", "gui-workflow-reservoir", "water-level")),
                         ("lake editor", lake_editor),
                         ("hydrology workflow", workflow_of("catchment", "gui-workflow-catchment", "land-cover")),
                         ("hydrology soil", hydrology_tab(
                             "Soil", "gui-hydrology-soil", lambda w: all("<a href" in entry[0].text() for entry in w._portal_labels[:2]),
                             lambda w: [w.tabs.tabBar(), *[box for box in w.tabs.currentWidget().findChildren(QGroupBox) if box.isVisible()][:4]], (860, 1180))),
                         ("hydrology land cover", hydrology_tab(
                             "Land cover", "gui-hydrology-land-cover", lambda w: w.cover_table.rowCount() > 0,
                             lambda w: [w.field_cover, first(w.tabs.currentWidget(), QPushButton, "Download"), w.cover_table,
                                        first(w.tabs.currentWidget(), QPushButton, "Use these values")], (980, 800))),
                         ("hydrology runoff", hydrology_tab(
                             "Measured runoff", "gui-hydrology-runoff", lambda w: w.runoff_line.count() > 0,
                             lambda w: [w.runoff_line, first(w.tabs.currentWidget(), QPushButton, "Use")])),
                         ("hydrology storm", hydrology_storm), ("hydrology map", hydrology_map)):
        if only and not any(name == n or (n.endswith("*") and name.startswith(n[:-1])) for n in only):
            continue
        if not only and name.split(" ")[0] in ("hydrology", "structures", "lake", "findings", "eco"):
            continue                      # they need a case of their own
        attempt(name, action)
    report["done"] = True
    save_report()
    QTimer.singleShot(200, lambda: os._exit(0))


# ============================================================ the part that starts QGIS


def with_palette(image, colors: int = 128, rare: int = 16):
    """*image* with a palette of *colors*, of which up to *rare* are kept for colors that cover few pixels and mean something, such as the symbols of a map. The usual choice of a palette (median cut) replaces them by the next color that covers many."""
    import numpy as np
    from PIL import Image

    image = image.convert("RGB")
    first = image.quantize(colors=colors - rare, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    pixels = np.asarray(image)
    lost = np.abs(pixels.astype(int) - np.asarray(first.convert("RGB"))).sum(axis=-1) > 60
    if not lost.any():
        return first
    strip = Image.fromarray(pixels[lost][None, :, :])
    more = strip.quantize(colors=rare, method=Image.Quantize.MAXCOVERAGE, dither=Image.Dither.NONE)
    palette = Image.new("P", (1, 1))
    palette.putpalette((first.getpalette()[:3 * (colors - rare)] + more.getpalette()[:3 * rare])[:768])
    return image.quantize(palette=palette, dither=Image.Dither.NONE)


def reduce_colors(folder: Path, names: list[str]) -> None:
    """Store the figures with a palette of colors: a window has few of them."""
    try:
        from PIL import Image
    except ImportError:
        print("Pillow is not installed; the figures are kept as QGIS wrote them.")
        return
    for name in names:
        path = folder / f"{name}.png"
        if not path.is_file():
            continue
        before = path.stat().st_size
        with_palette(Image.open(path), 256 if name.startswith("gui-map") or name == "gui-qgis-window" else 128).save(path, optimize=True)
        print(f"  {name}.png  {before // 1024} -> {path.stat().st_size // 1024} KiB")


def main(argv: list[str] | None = None) -> int:
    import argparse
    import subprocess
    import tempfile

    repo = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--case", type=Path, required=True,
                        help="a case file whose model is built and has a steady result")
    parser.add_argument("--out", type=Path, default=repo / "docs" / "img")
    parser.add_argument("--timeout", type=float, default=900.0)
    parser.add_argument("--only", default="",
                        help="the figures to take, comma-separated names of the loop of "
                             "take_screenshots; 'hydrology editor,hydrology,hydrology "
                             "wizard' needs a case in hydrology mode")
    args = parser.parse_args(argv)
    if not args.case.is_file():
        print(f"no such case file: {args.case}", file=sys.stderr)
        return 1

    with tempfile.TemporaryDirectory(prefix="axqua-shots-") as scratch:
        env = dict(os.environ, QGIS_CUSTOM_CONFIG_PATH=scratch, QGIS_PROFILE="shots",
                   QT_QPA_PLATFORM="offscreen", LANG="en_US.UTF-8", LC_ALL="en_US.UTF-8", LANGUAGE="en",
                   AXQUA_SHOTS_CASE=str(args.case.resolve()),
                   AXQUA_SHOTS_OUT=str(args.out.resolve()), AXQUA_SHOTS_ONLY=args.only)
        report = args.out / ".gui-screenshots-run.json"
        report.unlink(missing_ok=True)
        try:
            subprocess.run([str(repo / "scripts" / "qgis_dev.sh"), "--nologo",
                            "--noversioncheck", "--code", str(Path(__file__).resolve())],
                           env=env, timeout=args.timeout, check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            print("QGIS did not finish in time.", file=sys.stderr)
    if not report.is_file():
        print("QGIS wrote no report; the plugin may not have loaded.", file=sys.stderr)
        return 1
    done = json.loads(report.read_text(encoding="utf-8"))
    report.unlink()
    for name, why in done.get("failed", {}).items():
        print(f"FAILED {name}: {why.strip().splitlines()[-1]}", file=sys.stderr)
    reduce_colors(args.out, sorted(done.get("figures", {})))
    # the marks of each figure, for the test that compares them with the captions
    marks = args.out / "gui-screenshots.json"
    known = json.loads(marks.read_text(encoding="utf-8")) if marks.is_file() else {}
    known.update(done.get("figures", {}))
    marks.write_text(json.dumps(dict(sorted(known.items())), indent=1) + "\n",
                     encoding="utf-8")
    print(f"{len(done.get('figures', {}))} figures in {args.out}")
    return 0 if done.get("done") and not done.get("failed") else 1


if inside_qgis():
    try:
        take_screenshots()
    except Exception:                                    # noqa: BLE001 - never hang QGIS
        Path(os.environ.get("AXQUA_SHOTS_OUT", "."),
             ".gui-screenshots-run.json").write_text(
            json.dumps({"figures": {}, "failed": {"start": traceback.format_exc()}}),
            encoding="utf-8")
        os._exit(1)
elif __name__ == "__main__":
    raise SystemExit(main())
