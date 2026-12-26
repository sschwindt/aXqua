"""Make the plugin importable alongside the installed ``axqua`` package.

Both are called ``axqua`` - the plugin because that is the folder name QGIS installs
and shows, the library because that is its name on PyPI. Inside QGIS they never meet: the
plugin runs in QGIS's Python and the library in the solver's, which is the entire point of
the CLI boundary. In a single pytest process they *would* meet, and the installed package
would win.

So the plugin is loaded here under the alias **``axqua_plugin``**, from its own
directory. That keeps one ``pytest`` at the repository root able to run both suites, and
it costs nothing at runtime because QGIS imports the real folder by its real name.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest

# Numbers in English whatever the computer is set to: under a German number format, QGIS's
# mesh library reads "0.2" of the text files these tests write as 0 (TELEMAC's own results
# are binary and are read correctly). Before QGIS starts, or it has no effect.
os.environ["LC_ALL"] = "C.UTF-8"

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_DIR = PLUGIN_ROOT / "axqua"
ALIAS = "axqua_plugin"


def _load_alias() -> None:
    if ALIAS in sys.modules:
        return
    spec = importlib.util.spec_from_file_location(
        ALIAS, PACKAGE_DIR / "__init__.py",
        submodule_search_locations=[str(PACKAGE_DIR)])
    if spec is None or spec.loader is None:         # pragma: no cover
        raise ImportError(f"could not load the plugin package from {PACKAGE_DIR}")
    module = importlib.util.module_from_spec(spec)
    # Registered before execution so the package's own relative imports resolve against
    # the alias rather than falling back to the installed library.
    sys.modules[ALIAS] = module
    spec.loader.exec_module(module)


_load_alias()


@pytest.fixture(autouse=True)
def _published_documentation(monkeypatch):
    """Help opens the published English documentation in a test.

    Help asks ``axqua docs`` where a local copy is, which would run the aXqua of the computer the tests run on and give each computer other addresses. A test of the local copy or of the language sets them itself.
    """
    from axqua_plugin.gui import help as help_pages

    monkeypatch.setattr(help_pages, "_location", {})
    monkeypatch.setattr(help_pages, "_asking", None, raising=False)
    monkeypatch.setattr(help_pages, "language", lambda: "en")


@pytest.fixture(autouse=True)
def _no_conda_environments_of_this_computer(monkeypatch):
    """The search for axqua finds no conda environment in a test: it would find the aXqua of the computer the tests run on. A test of the search calls ``conda_prefixes`` with a home folder of its own."""
    from axqua_plugin.core import runner_client

    real = runner_client.conda_programs
    monkeypatch.setattr(runner_client, "conda_programs",
                        lambda home=None, environ=None: real(home, environ) if home is not None else [])


@pytest.fixture(scope="session")
def qgis_app():
    """One QGIS application for the whole session, for the test files that need one and do not make their own.

    Kept until the session ends: an application a test module made for itself was collected after that module, and the next module that used QGIS crashed the process.
    """
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from qgis.core import QgsApplication

    app = QgsApplication.instance()
    if app is None:
        app = QgsApplication([], False)
        QgsApplication.setPrefixPath(os.environ.get("QGIS_PREFIX_PATH", "/usr"), True)
        app.initQgis()
    yield app
