"""The plugin object QGIS loads, unloads and hands the interface to.

Deliberately thin. It creates a dock, a menu, a toolbar button and a Processing provider,
and removes all four again on unload. Everything else lives in :mod:`.gui` and
:mod:`.core`, so this file stays the kind of thing that can be read in one sitting when a
load failure has to be diagnosed.

**Unloading has to be complete.** A plugin reload leaves the previous instance's actions
and dock behind if they are not removed, and the second instance then races the first over
the same timer - which presents as a dashboard that refreshes twice, then four times, then
stops working. So every registration here has a matching removal.
"""

from __future__ import annotations

import logging

from qgis.PyQt.QtWidgets import QAction, QMenu

from .compat import DOCK_RIGHT, icon, theme_icon

log = logging.getLogger("axqua.plugin")

MENU = "&aXqua"


class AxquaPlugin:
    """The QGIS plugin interface: ``initGui`` and ``unload``, and nothing clever."""

    def __init__(self, iface) -> None:
        self.iface = iface
        self.dock = None
        self.provider = None
        self._actions: list[QAction] = []
        self._workflows: QMenu | None = None

    # -- lifecycle ----------------------------------------------------------------
    def initGui(self) -> None:      # noqa: N802 - QGIS calls this name
        from .gui.dock import AxquaDock

        self.dock = AxquaDock(self.iface, self.iface.mainWindow())
        self.iface.addDockWidget(DOCK_RIGHT, self.dock)
        self.dock.hide()
        # what the Postprocessing tab can start, by name
        self.dock.ctx.actions.update(layout=self._add_layout, movie=self._export_movie)

        # favicon.ico, not the .png: it carries 16, 24, 32, 48, 64, 128 and 256 px
        # in one file, so Qt takes the size the toolbar asks for rather than
        # downsampling one large bitmap into a 16 px button. The mark is thin white
        # curves on a dark drop, which is what a bad downsample destroys.
        show = QAction(icon("favicon.ico"), "aXqua panel",
                       self.iface.mainWindow())
        show.setCheckable(True)
        show.triggered.connect(self._toggle)
        self.dock.visibilityChanged.connect(show.setChecked)
        self._register(show, toolbar=True)

        settings = QAction(theme_icon("mActionOptions.svg"), "Settings...",
                           self.iface.mainWindow())
        settings.triggered.connect(lambda: self.dock.open_settings())
        self._register(settings)

        self._add_workflows()

        layout = QAction("Add the default A3 print layout", self.iface.mainWindow())
        layout.triggered.connect(self._add_layout)
        self._register(layout)

        movie = QAction("Export movie...", self.iface.mainWindow())
        movie.triggered.connect(self._export_movie)
        self._register(movie)

        # The documentation, at the section of the tab that is showing in the panel.
        help_action = QAction(theme_icon("mActionHelpContents.svg"), "Help",
                              self.iface.mainWindow())
        help_action.triggered.connect(lambda: self.dock.open_help())
        self._register(help_action)
        self._mark_menu()

        self._add_provider()

    def unload(self) -> None:
        # Before anything is destroyed: a background call that finishes afterwards would
        # deliver its result into a deleted dock. Cancelling is what makes a plugin
        # reload safe rather than merely usually safe.
        try:
            from .core.tasks import cancel_all
            cancel_all()
        except Exception as exc:                # noqa: BLE001 - unload must complete
            log.debug("could not cancel in-flight tasks: %s", exc)
        for action in self._actions:
            self.iface.removePluginMenu(MENU, action)
            self.iface.removeToolBarIcon(action)
            # Removing an action from the menus does not destroy it, and a reloaded
            # plugin that left its predecessor's actions alive is how a menu ends up
            # with three copies of every entry.
            action.deleteLater()
        self._actions.clear()
        if self._workflows is not None:
            self.iface.removePluginMenu(MENU, self._workflows.menuAction())
            self._workflows.deleteLater()
            self._workflows = None
        if self.dock is not None:
            self.dock.close_workflow()
            self.iface.removeDockWidget(self.dock)
            self.dock.deleteLater()
            self.dock = None
        self._remove_provider()

    # -- registration helpers -----------------------------------------------------
    def _register(self, action: QAction, *, toolbar: bool = False) -> None:
        self.iface.addPluginToMenu(MENU, action)
        if toolbar:
            self.iface.addToolBarIcon(action)
        self._actions.append(action)

    def _add_workflows(self) -> None:
        """The submenu *Workflows*: one entry per workflow, those that are not available yet grayed out."""
        from .gui import help as help_pages
        from .gui.workflow_window import MENU_ENTRIES

        menu = QMenu("Workflows", self.iface.mainWindow())
        for key, text, available in MENU_ENTRIES:
            entry = menu.addAction(text if available else f"{text} (not yet available)")
            entry.setEnabled(available)
            entry.triggered.connect(lambda _checked=False, chosen=key: self.dock.open_workflow(chosen))
        menu.addSeparator()
        menu.addAction("Which workflow fits?").triggered.connect(lambda: help_pages.open_window_help("workflows"))
        self.iface.addPluginToMenu(MENU, menu.menuAction())
        self._workflows = menu

    def _mark_menu(self) -> None:
        """Give the entry aXqua in the menu Plugins the icon of aXqua.

        QGIS creates that submenu with the first action added to it and gives it no
        icon; the actions inside have theirs (the panel the icon of aXqua, the
        settings a cogwheel).
        """
        menu = getattr(self.iface, "pluginMenu", lambda: None)()
        if menu is None:
            return
        for action in menu.actions():
            if action.menu() is not None and action.text().replace("&", "") == "aXqua":
                action.setIcon(icon("favicon.ico"))

    def _toggle(self, checked: bool) -> None:
        if self.dock is None:
            return
        self.dock.setVisible(checked)
        if checked:
            # Refreshing on show rather than on a timer means a hidden dock costs
            # nothing, which is half of the polling policy.
            self.dock.jobs_tab.refresh()

    # -- processing ---------------------------------------------------------------
    def _add_provider(self) -> None:
        try:
            from qgis.core import QgsApplication

            from .processing.provider import AxquaProvider
            self.provider = AxquaProvider()
            QgsApplication.processingRegistry().addProvider(self.provider)
        except Exception as exc:  # noqa: BLE001
            # Processing is a bonus, not the feature. A QGIS build without it, or a
            # provider that fails to construct, must not stop the dock from loading.
            self.provider = None
            self.iface.messageBar().pushMessage(
                "aXqua", f"Processing algorithms unavailable: {exc}", duration=5)

    def _remove_provider(self) -> None:
        if self.provider is None:
            return
        try:
            from qgis.core import QgsApplication
            QgsApplication.processingRegistry().removeProvider(self.provider)
        except (RuntimeError, AttributeError, ImportError) as exc:
            # Unloading must finish whatever happens - a plugin that raises here cannot
            # be reloaded without restarting QGIS - but the reason is logged rather than
            # discarded, because a provider that will not detach is worth knowing about.
            log.debug("could not remove the Processing provider: %s", exc)
        self.provider = None

    # -- the print layout ---------------------------------------------------------
    def _add_layout(self) -> None:
        from .gui.layouts import add_default_layout
        try:
            name = add_default_layout(self.iface)
        except Exception as exc:  # noqa: BLE001
            self.iface.messageBar().pushMessage(
                "aXqua", f"Could not create the layout: {exc}", duration=8)
            return
        self.iface.messageBar().pushMessage(
            "aXqua", f"Added the print layout {name!r}. Open it from "
            "Project > Layouts.", duration=8)

    # -- the movie ----------------------------------------------------------------
    def _export_movie(self) -> None:
        """Animate the active mesh layer over its own time steps.

        Documented in three places and, until now, reachable from none: the dialog
        existed but nothing ever constructed it.
        """
        from .compat import exec_dialog
        from .gui.movie_dialog import MovieDialog, animatable_layers
        layers = animatable_layers()
        if not layers:
            self.iface.messageBar().pushMessage(
                "aXqua", "No mesh layer with more than one time step is loaded. Load a "
                "result from the Jobs tab first.", duration=8)
            return
        exec_dialog(MovieDialog(self.iface, layers, self.iface.mainWindow()))
