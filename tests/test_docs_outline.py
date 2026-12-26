"""The documentation outline is a contract, so it is pinned here.

The outline of sections, subsections and subsubsections was prescribed
(``docs/restructuring-instructions.md``, removed on 2026-10-27 once this file had taken it over), and two other things are built on it: the
navigation menu, which lists the sections and opens their subsections on demand, and the QGIS plugin,
whose tabs open the documentation at the ``help-`` labels. A heading that is renamed or
moved in passing would break both without any build error, so the structure is read back
from the sources here - plain text only, no Sphinx, so the test runs wherever the suite
does.

Change the outline and this file together.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

DOCS = Path(__file__).resolve().parents[1] / "docs"

#: section title -> (index document, [(subsection title, document, subsubsections)]).
#: ``None`` for the subsubsections leaves the headings of that page free.
OUTLINE: list[tuple[str, str, list[tuple[str, str, list[str] | None]]]] = [
    ("Installation & Configuration", "installation/index", [
        # what a computer needs, for Linux and Windows, the user's order of 2026-12-14
        ("Requirements", "requirements",
         ["Hardware", "Linux", "Windows", "System packages for administrators"]),
        ("QGIS plugin", "qgis-plugin", None),
        # the first two headings are the user's own (2026-10-15)
        ("Simulation Software", "simulation-software",
         ["Installation wizards (short version)", "User rights", "TELEMAC", "OpenFOAM"]),
        ("Plugin setup", "plugin-setup",
         ["Plugin profile", "Define solver bindings", "Job execution"]),
        ("Postprocessors", "postprocessors", ["VisIt", "ParaView"]),
        # installing on a remote computer without sudo, the user's order of 2026-12-09
        ("Installation over ssh without administrator rights", "remote-ssh",
         ["Connect with X forwarding", "Check the remote computer",
          "Install the aXqua program (backend)", "Install the aXqua plugin",
          "Keep jobs running after the connection is closed",
          "Install the simulation software", "Check the installation"]),
    ]),
    ("Usage", "usage/index", [
        # the names of the pages of the case settings (the user's corrections of
        # 2026-10-16: Project settings, Liquid boundaries, Initial conditions)
        ("aXqua case setup", "case-setup",
         ["Project settings", "Geodata", "Liquid boundaries", "Initial conditions",
          "Mesh configuration", "Wall roughness", "Hydraulic simulation",
          "Hydrology", "Morphodynamic simulation", "Ecohydraulics"]),
        ("Preprocessing", "preprocessing",
         ["aXqua workflow", "Meshing", "Pre-processing checkup", "TELEMAC choices",
          "OpenFOAM choices"]),
        ("Hydraulic simulations", "hydraulic-simulations",
         # the water temperature is the user's order of 2026-12-01
         ["aXqua warm-up concept", "TELEMAC dry runs 2D/3D", "TELEMAC hotstarts",
          "Temperature dynamics", "OpenFOAM"]),
        ("Mesh convergence", "mesh-convergence",
         ["Mesh study setup", "Run mesh convergence study", "Study report"]),
        ("Morphodynamic simulations", "morphodynamic-simulations",
         ["Concept", "TELEMAC-GAIA Setup", "OpenFOAM Setup"]),
        # the hydrology mode, the user's order of 2026-10-24; a section that can be read
        # on its own, the user's order of 2026-10-25; sediment transport, 2026-10-31
        ("Hydrology", "hydrology-simulations",
         ["Concept", "Case setup", "Data setup", "Wind and evaporation",
          "Boundaries and outlet", "Sediment transport", "Preprocessing",
          "Run and results",
          "Mesh resolution, calibration and limits"]),
        ("Calibration & validation", "calibration-validation",
         ["Introduction to Bayesian calibration", "Ground truth data setup",
          "Bayesian calibration & validation setup", "Run HydroBayesCal",
          "Quality analysis"]),
        # with workflow V (2026-12-26)
        ("Ecohydraulics", "ecohydraulics",
         ["Series of discharges", "Habitat", "Stranding", "Passage", "Restoration measures", "Files"]),
        ("Postprocessing", "postprocessing", ["QGIS map generation", "ParaView", "VisIt"]),
        ("Batch-processing (visual automation)", "batch-processing", None),
    ]),
    # what aXqua adds to each engine (the user's order of 2026-12-10), a section of its
    # own with a subsection per engine since the user's order of 2026-12-14
    ("Simulation Engines", "engines/index", [
        ("TELEMAC", "telemac",
         ["Finite elements and finite volumes", "The finite-volume scheme", "2D and 3D",
          "Finite volumes (FV) extensions", "Hydrology / Green-Ampt extensions"]),
        ("OpenFOAM", "openfoam",
         ["A mesh that follows the riverbed", "Inflow and outflow boundaries",
          "BAW stage-discharge outflow", "The rigid lid",
          "Olsen's sediment solvers", "Water temperature in three dimensions",
          "OpenFOAM releases", "interFoam on GPUs"]),
    ]),
    # which functions to use in which order for a task, the user's order of 2026-12-17, below
    # Usage and Simulation Engines (the user's order of 2026-12-21); the
    # headings inside a page are compared with the definition in tests/test_workflows.py
    ("Workflow Templates", "workflows/index", [
        ("I. River simulations", "river",
         ["From the map to the survey", "Steady hydraulics", "Unsteady hydraulics and floods",
          "Water temperature", "Sediment transport and morphodynamics"]),
        ("II. River simulations with hydraulic structures", "structures",
         ["From the map to the survey", "The flow of the reach with TELEMAC",
          "The flow at the structure with OpenFOAM", "Unsteady hydraulics and floods",
          "Water temperature", "Fine sediment"]),
        ("III. Reservoir and lake simulations", "reservoir",
         ["From the map to the survey", "Steady flow through the lake",
          "Floods through the reservoir", "Layers of different temperature",
          "Turbid inflows and fine sediment",
          "The flow at an intake or a spillway with OpenFOAM"]),
        ("IV. Agro-hydrologic and catchment simulations", "catchment",
         ["From the map to the survey", "Runoff and sediment of the measured storm",
          "A river through the catchment", "Several storms, wind and evaporation",
          "Design storms and other land use"]),
        ("V. Ecohydraulics", "ecohydraulics",
         ["The model and its discharges", "Habitat of fish", "Stranding during hydropeaking",
          "The way upstream", "Restoration measures"]),
    ]),
    ("Automation & Terminal Usage", "automation/index", [
        ("Terminal syntax", "terminal-syntax", None),
        ("Batch-processing (headless)", "batch-headless", None),
    ]),
    ("Code documentation", "code/index", [
        ("General structure & UML", "structure-uml", None),
    ]),
    ("Troubleshooting", "troubleshooting/index", [
        ("General tips & logfiles", "tips-logfiles", None),
        ("Warning messages", "warnings", None),
        ("Error messages", "errors", None),
    ]),
]

#: The targets the plugin opens from its tabs and sub-tabs.
HELP_LABELS = [
    "help-configuration", "help-postprocessors", "help-case-setup", "help-preprocessing",
    "help-hydraulics", "help-hydraulics-telemac", "help-hydraulics-openfoam",
    "help-mesh-convergence", "help-morphodynamics", "help-morphodynamics-telemac",
    "help-morphodynamics-openfoam", "help-calibration", "help-postprocessing",
    "help-postprocessing-qgis", "help-postprocessing-paraview",
    "help-postprocessing-visit", "help-batch", "help-hydrology",
    "help-hydrology-wizard",
    "help-sediment-wizard",
    "help-workflows", "help-workflow-river", "help-workflow-structures",
    "help-workflow-reservoir", "help-workflow-catchment",
    "help-workflow-ecohydraulics", "help-ecohydraulics",
    "help-survey-planner",        # the survey planner, the user's order of 2026-11-14
]


def _headings(document: str, underline: str) -> list[str]:
    """Headings of *document* that are underlined with *underline* characters."""
    lines = (DOCS / f"{document}.rst").read_text(encoding="utf-8").splitlines()
    found = []
    for title, rule in zip(lines, lines[1:]):
        if title.strip() and rule and set(rule) == {underline} and len(rule) >= len(title):
            found.append(title.strip())
    return found


def _title(document: str) -> str:
    return _headings(document, "=")[0]


def _toctree(document: str) -> list[str]:
    """Entries of the toctrees of *document*, as written."""
    lines = (DOCS / f"{document}.rst").read_text(encoding="utf-8").splitlines()
    entries, inside = [], False
    for line in lines:
        if line.startswith(".. toctree::"):
            inside = True
        elif inside and line.strip() and not line.startswith(" "):
            inside = False
        elif inside and line.strip() and not line.strip().startswith(":"):
            entries.append(line.strip())
    return entries


def test_the_sections_are_the_prescribed_ones_in_order():
    expected = ["Purpose <self>"] + [index for _, index, _ in OUTLINE] + ["license"]
    assert _toctree("index") == expected
    assert _title("license") == "License and disclaimer"
    assert "Purpose" in _headings("index", "-")


@pytest.mark.parametrize("title, index, subsections", OUTLINE, ids=[o[0] for o in OUTLINE])
def test_a_section_lists_its_subsections_in_order(title, index, subsections):
    assert _title(index) == title
    folder = index.rsplit("/", 1)[0]
    entries = _toctree(index)
    documents = [document for _, document, _ in subsections]
    # Code documentation continues with one page per package after the pinned first one.
    assert entries[:len(documents)] == documents
    if title != "Code documentation":
        assert entries == documents
    for subsection, document, _ in subsections:
        assert _title(f"{folder}/{document}") == subsection


_PINNED = [(f"{index.rsplit('/', 1)[0]}/{document}", subsubsections)
           for _, index, subsections in OUTLINE
           for _, document, subsubsections in subsections if subsubsections is not None]


@pytest.mark.parametrize("document, subsubsections", _PINNED, ids=[p[0] for p in _PINNED])
def test_a_subsection_has_its_subsubsections_in_order(document, subsubsections):
    assert _headings(document, "-") == subsubsections


#: The extensions of TELEMAC, one heading each below the subsubsection of its group (the
#: user's order of 2026-12-14: one "Finite volumes (FV) extensions" and one "Hydrology /
#: Green-Ampt extensions" that list every change).
ENGINE_EXTENSIONS = {
    "Finite volumes (FV) extensions": [
        "TELEMAC as released and the patched TELEMAC", "Turbulence models in finite volumes",
        "Wall friction in finite volumes", "Suspended sediment in finite volumes",
        "Multilayer finite volumes in TELEMAC-3D", "Finite volumes on GPUs"],
    "Hydrology / Green-Ampt extensions": ["Hydrology mode", "Green-Ampt infiltration"],
}


def test_every_extension_of_telemac_is_a_heading_of_its_group():
    lines = (DOCS / "engines/telemac.rst").read_text(encoding="utf-8").splitlines()
    groups, current = {}, None
    for title, rule in zip(lines, lines[1:]):
        if not (title.strip() and rule and len(rule) >= len(title.strip())):
            continue
        if set(rule) == {"-"}:
            current = title.strip()
        elif set(rule) == {"~"}:
            groups.setdefault(current, []).append(title.strip())
    assert groups == ENGINE_EXTENSIONS


def test_every_page_is_reachable_from_the_menu():
    """A page outside every toctree builds, and is then found by nobody."""
    listed = {"index", "license"}
    for _, index, _ in OUTLINE:
        folder = index.rsplit("/", 1)[0]
        listed.add(index)
        listed.update(f"{folder}/{entry}" for entry in _toctree(index))
    on_disk = {str(path.relative_to(DOCS).with_suffix("")) for path in DOCS.rglob("*.rst")
               if "_build" not in path.parts and "_incoming" not in path.parts}
    assert on_disk == listed


def test_the_help_targets_of_the_plugin_exist():
    text = "\n".join(path.read_text(encoding="utf-8") for path in DOCS.rglob("*.rst"))
    labels = set(re.findall(r"^\.\. _([a-z0-9-]+):\s*$", text, flags=re.MULTILINE))
    assert not [label for label in HELP_LABELS if label not in labels]


def test_the_uml_diagrams_show_the_code_as_it_is():
    """The diagrams of the code documentation are generated from the sources. One that
    was not generated again after a class or a dependency changed describes a program
    that no longer exists. Graphviz is not needed for this comparison."""
    import subprocess
    import sys

    script = DOCS.parent / "scripts" / "build_uml.py"
    done = subprocess.run([sys.executable, str(script), "--check"],
                          capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    for name in ("uml-packages", "uml-case", "uml-backends", "uml-jobs", "uml-computer"):
        assert f"img/{name}.svg" in "".join(
            path.read_text(encoding="utf-8") for path in (DOCS / "code").glob("*.rst"))


#: The pages of the workflow, each with the pictures of the plugin it shows. A page
#: says where in the plugin its subject is set up, and the picture shows the place.
SCREENSHOTS = {
    "installation/qgis-plugin": ["gui-settings", "gui-qgis-window"],
    "installation/simulation-software": ["gui-setup-wizard", "gui-install-wizard"],
    "installation/plugin-setup": ["gui-configuration", "gui-profile-editor"],
    "usage/case-setup": ["gui-case-setup", "gui-case-editor"],
    "usage/preprocessing": ["gui-preprocessing", "gui-map-mesh"],
    "usage/hydraulic-simulations": ["gui-hydraulics-telemac", "gui-hydraulics-openfoam"],
    "usage/mesh-convergence": ["gui-mesh-convergence"],
    "usage/morphodynamic-simulations": ["gui-case-editor-morphodynamics",
                                        "gui-case-editor-fine-sediment",
                                        "gui-morphodynamics-openfoam"],
    "usage/calibration-validation": ["gui-survey-planner", "gui-surface-velocity",
                                     "gui-calibration-parameters", "gui-calibration"],
    "usage/postprocessing": ["gui-postprocessing-qgis", "gui-map-streamlines",
                             "gui-postprocessing-paraview"],
    "usage/batch-processing": ["gui-batch"],
    "usage/hydrology-simulations": ["gui-case-editor-hydrology", "gui-hydrology-land-cover",
                                    "gui-hydrology-wizard", "gui-hydrology-soil",
                                    "gui-sediment-wizard", "gui-hydrology",
                                    "gui-hydrology-runoff"],
    "workflows/index": ["gui-workflow"],
    "workflows/river": ["gui-map-geodata", "gui-roughness", "gui-case-editor-measurements"],
    "workflows/structures": ["gui-workflow-structures", "gui-map-structures",
                             "gui-case-editor-openfoam"],
    "workflows/reservoir": ["gui-workflow-reservoir", "gui-case-editor-layers"],
    "usage/ecohydraulics": ["gui-eco-discharges", "gui-eco-habitat", "gui-eco-stranding", "gui-eco-passage", "gui-eco-restoration"],
    "workflows/ecohydraulics": ["gui-workflow-ecohydraulics"],
    "workflows/catchment": ["gui-workflow-catchment", "gui-map-runoff", "gui-storm"],
    "troubleshooting/errors": ["gui-findings"],
    "troubleshooting/tips-logfiles": ["gui-logs"],
}


def test_every_step_of_the_workflow_shows_where_it_is_set_up_in_the_plugin():
    """The pictures are taken by ``scripts/build_screenshots.py`` and numbered; the
    caption of each explains its numbers. A picture nobody shows, a page that lost its
    picture, and a caption that explains another number of marks than its picture has
    (the script records them in ``gui-screenshots.json``) are noticed here."""
    import json

    marks = json.loads((DOCS / "img" / "gui-screenshots.json").read_text(encoding="utf-8"))
    shown = []
    for document, names in SCREENSHOTS.items():
        text = (DOCS / f"{document}.rst").read_text(encoding="utf-8")
        found = re.findall(r"^\.\. figure:: \.\./img/(gui-[a-z0-9-]+)\.png$", text,
                           flags=re.MULTILINE)
        assert found == names, document
        for name in names:
            assert (DOCS / "img" / f"{name}.png").is_file(), name
            block = text.split(f".. figure:: ../img/{name}.png", 1)[1].split("\n\n", 2)
            options, caption = block[0], block[1]
            assert ":alt:" in options and caption.startswith("   "), name
            numbers = re.findall(r"\((\d)\)", caption)
            # a caption counts its marks from 1 without a gap, as many as the picture has
            assert numbers == [str(n) for n in range(1, len(numbers) + 1)], name
            assert len(numbers) == marks[name], name
        shown += names
    on_disk = sorted(path.stem for path in (DOCS / "img").glob("gui-*.png"))
    assert on_disk == sorted(shown) == sorted(marks)


def test_the_sections_stand_out_in_the_menu():
    """The sections of the outline (Purpose, Installation & Configuration, ...) are set
    in bold capital letters in the navigation menu."""
    css = (DOCS / "_static" / "axqua.css").read_text(encoding="utf-8")
    rule = css.split(".wy-menu-vertical li.toctree-l1 > a,", 1)[1].split("}", 1)[0]
    assert "font-weight: 700" in rule and "text-transform: uppercase" in rule
    assert "li.toctree-l1.current > a" in rule


def test_the_subsections_are_folded_until_their_section_is_opened():
    """The menu shows the sections, and a section opens with its fold button or when one of its pages is shown.

    The theme folds the menu in this way by itself. The stylesheet therefore must not set the display of any menu level, which is how the second level was once forced open and the fold button of a section hidden, and the whole tree has to be in every page, because a section without its subsections in the page gets no fold button.
    """
    css = (DOCS / "_static" / "axqua.css").read_text(encoding="utf-8")
    rules = re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL))
    assert any("toctree-l1" in selector for selector, _ in rules)
    for selector, body in rules:
        if "toctree-l" in selector:
            assert "display" not in body, " ".join(selector.split())
    conf = (DOCS / "conf.py").read_text(encoding="utf-8")
    assert '"collapse_navigation": False' in conf


def test_no_page_contains_an_em_dash():
    """One of the writing rules of this documentation, and the one a machine can check."""
    for path in DOCS.rglob("*.rst"):
        if "_build" in path.parts:
            continue
        assert "—" not in path.read_text(encoding="utf-8"), path


def test_a_fishway_is_never_called_a_fish_pass():
    """The structure is a fishway, and fish passage is what happens through it (the user, 2026-12-04, as the domain expert: "fish pass" is not correct).

    The pages and the docstrings that the reference of the code shows are checked, and the help texts of the plugin with them. "Fish passage" is correct and passes, and so do file names such as ``roi-fishpass.gpkg`` of a case on the second workstation.
    """
    wrong = re.compile(r"\bfish[ -]pass(es)?\b", re.IGNORECASE)
    root = DOCS.parent
    paths = [p for p in DOCS.rglob("*.rst") if "_build" not in p.parts]
    paths += list((root / "src" / "axqua").rglob("*.py")) + list((root / "qgis_plugin").rglob("*.py"))
    found = [f"{path.relative_to(root)}:{number}"
             for path in paths
             for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
             if wrong.search(line)]
    assert not found, found


def test_a_lifestage_is_one_word():
    """The user, 2026-12-26, as the domain expert: "lifestage" must be one word. The pages, the package, the plugin with its labels and the scripts are checked."""
    wrong = re.compile(r"\blife[ _-]+stages?\b", re.IGNORECASE)
    root = DOCS.parent
    paths = [p for p in DOCS.rglob("*.rst") if "_build" not in p.parts]
    paths += [p for folder in ("src/axqua", "qgis_plugin", "scripts") for p in (root / folder).rglob("*.py")]
    found = [f"{path.relative_to(root)}:{number}"
             for path in paths
             for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
             if wrong.search(line)]
    assert not found, found


def test_nothing_in_the_documentation_carries_anything():
    """The user's rule of 2026-12-14: never write "<...> carries <...>", a metaphor that
    is no good for engineers. A file has or contains a value, the flow transports
    sediment, a river conveys a discharge.

    The pages are checked, and the docstrings that the reference of the code shows
    (module, class and function docstrings and ``#:`` comments of ``src/axqua``). The
    vendored OpenFOAM installer is left as published: every change to it changes its
    identity, and an existing OpenFOAM folder would then need to be installed again.
    """
    import ast

    word = re.compile(r"\bcarr(y|ies|ied|ying)\b", re.IGNORECASE)
    root = DOCS.parent
    found = [f"{path.relative_to(root)}:{number}"
             for path in DOCS.rglob("*.rst") if "_build" not in path.parts
             for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
             if word.search(line)]
    package = root / "src" / "axqua"
    for path in package.rglob("*.py"):
        if "vendor" in path.relative_to(package).parts:
            continue
        text = path.read_text(encoding="utf-8")
        lines = text.splitlines()
        documented = set()
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                                 ast.AsyncFunctionDef)) and node.body:
                first = node.body[0]
                if (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                        and isinstance(first.value.value, str)):
                    documented.update(range(first.lineno, first.end_lineno + 1))
        documented.update(n for n, line in enumerate(lines, 1) if line.lstrip().startswith("#:"))
        found += [f"{path.relative_to(root)}:{n}" for n in sorted(documented)
                  if word.search(lines[n - 1])]
    assert not found, found
