"""A case file is checked as a whole, and what is wrong comes back as findings.

Loading a case stops at the first problem. An editor has to show all of them, each at
the setting it concerns, and has to accept a case that is half filled in.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from axqua import casecli
from axqua.core import schema_meta
from axqua.core.casecheck import check_case


def _case(folder: Path, text: str, files=("dem.tif", "outline.gpkg", "lines.gpkg")) -> Path:
    for name in files:
        (folder / name).write_bytes(b"")
    path = folder / "reach.axq-case"
    path.write_text(text, encoding="utf-8")
    return path


COMPLETE = """\
project: {name: reach, crs_epsg: 25832, sim_dir: axqua-case}
telemac: {solver: telemac2d}
geodata: {dem_initial: dem.tif, boundary: outline.gpkg}
boundaries: {liquid_boundaries: lines.gpkg, prescribed_flowrate: 2.4, outflow_condition: free}
"""


def _by_subject(findings):
    return {f.subject: f for f in findings}


def test_a_complete_case_has_no_findings_and_checking_writes_nothing(tmp_path):
    path = _case(tmp_path, COMPLETE)
    before = sorted(p.name for p in tmp_path.iterdir())
    assert check_case(path) == []
    assert sorted(p.name for p in tmp_path.iterdir()) == before


def test_every_missing_file_is_named_at_its_setting(tmp_path):
    """The loader stops at the first one. A form has to mark them all."""
    path = _case(tmp_path, COMPLETE.replace("dem.tif", "missing-dem.tif").replace(
        "lines.gpkg", "data/missing-lines.gpkg"))
    found = _by_subject(check_case(path))
    assert set(found) == {"geodata.dem_initial", "boundaries.liquid_boundaries"}
    assert all(f.code == "axqua.config.missing_file" and f.severity == "error"
               for f in found.values())
    # a relative path is read from the folder of the case file, and the message says where
    assert str(tmp_path / "data" / "missing-lines.gpkg") in \
        found["boundaries.liquid_boundaries"].message


def test_a_misspelled_setting_is_named_with_the_one_that_was_meant(tmp_path):
    path = _case(tmp_path, COMPLETE + "mesh: {chanel_size: 0.5}\n")
    (finding,) = check_case(path)
    assert finding.code == "axqua.config.unknown_key"
    assert finding.subject == "mesh.chanel_size"
    assert finding.remedy == "Did you mean channel_size?"


def test_a_misspelled_block_is_named_too(tmp_path):
    path = _case(tmp_path, COMPLETE + "geodta: {dem_target: dem.tif}\n")
    found = _by_subject(check_case(path))
    assert found["geodta"].remedy == "Did you mean geodata?"


def test_a_case_that_was_just_started_is_incomplete_not_broken(tmp_path):
    """What ``axqua case new`` writes: the checks say what is still to be entered."""
    path = _case(tmp_path, "project: {name: reach, crs_epsg: 25832}\n", files=())
    found = check_case(path)
    subjects = {f.subject: f.severity for f in found}
    assert subjects["geodata.dem_initial"] == subjects["geodata.boundary"] == "error"
    assert subjects["telemac"] == "warning"                    # no simulation program
    assert subjects["boundaries.prescribed_flowrate"] == "warning"
    assert len(found) == len(subjects)                         # each thing said once


@pytest.mark.parametrize("text,code", [
    ("project: {name: [unclosed\n", "axqua.config.yaml_syntax"),
    ("- a\n- list\n", "axqua.config.not_a_case"),
])
def test_a_file_that_is_no_case_is_one_finding_and_no_exception(tmp_path, text, code):
    path = _case(tmp_path, text, files=())
    (finding,) = check_case(path)
    assert finding.code == code and finding.severity == "error"


def test_an_empty_file_and_a_missing_one_do_not_raise(tmp_path):
    assert check_case(_case(tmp_path, "", files=()))           # incomplete, with findings
    (finding,) = check_case(tmp_path / "no-such.axq-case")
    assert finding.code == "axqua.config.unreadable"


def test_a_value_the_case_cannot_have_is_reported_as_a_fact(tmp_path):
    path = _case(tmp_path, COMPLETE.replace("outflow_condition: free",
                                            "outflow_condition: tidal"))
    (finding,) = check_case(path)
    assert finding.code == "axqua.config.invalid_value"
    assert "outflow_condition" in finding.message


def test_every_block_reports_its_own_problem(tmp_path):
    """Validation before a build stops at the first. Here are two, in two blocks."""
    text = COMPLETE.replace("outflow_condition: free", "outflow_condition: elevation")
    path = _case(tmp_path, text.replace("solver: telemac2d", "solver: telemac4d"))
    found = _by_subject(check_case(path))
    assert found["boundaries.prescribed_elevation"].code == "axqua.config.invalid_value"
    assert "telemac4d" in found["telemac.solver"].message


def test_where_telemac_is_installed_is_not_a_problem_of_the_case(tmp_path):
    """It is a fact about the computer, and the check of the profile reports it. In
    this test there is no TELEMAC at all, and the case is still in order."""
    assert check_case(_case(tmp_path, COMPLETE)) == []


# ----------------------------------------------------------------- the field table


def test_the_table_lists_every_setting_with_a_kind_a_form_knows():
    sections = schema_meta.build()
    fields = [item for section in sections for item in section["fields"]]
    assert len(fields) > 240
    assert {item["kind"] for item in fields} <= set(schema_meta.KINDS)
    assert all(item["label"] for item in fields)
    json.dumps(sections)                                # what the plugin receives


def test_every_curated_setting_exists_and_is_essential():
    """A label for a setting that was renamed would label nothing, silently."""
    by_key = {item["key"]: item for section in schema_meta.build()
              for item in section["fields"]}
    assert set(schema_meta.CURATED) <= set(by_key)
    assert set(schema_meta.CHOICES) <= set(by_key)
    # an advanced one has a label of its own and is offered under Add setting...
    assert {key for key, item in by_key.items() if item["essential"]} == \
        {key for key, entry in schema_meta.CURATED.items() if not entry.get("advanced")}
    assert by_key["heat.albedo"]["label"] == "Albedo of the water surface"
    assert not by_key["heat.albedo"]["essential"]
    assert by_key["geodata.dem_initial"]["kind"] == "raster"
    assert by_key["geodata.mesh_zones"]["kind"] == "vector"
    assert by_key["geodata.roughness_table"]["kind"] == "table"
    assert by_key["project.sim_dir"]["kind"] == "folder"
    assert by_key["boundaries.outflow_condition"]["choices"] == [
        "elevation", "stage_discharge", "free", "discharge"]
    # "auto" or a number: kept as it is typed
    assert by_key["hydrodynamics.turbulence_model"]["kind"] == "text"


def test_a_setting_without_a_label_of_its_own_is_explained_by_its_source_comment():
    by_key = {item["key"]: item for section in schema_meta.build()
              for item in section["fields"]}
    growth = by_key["mesh.growth_ratio"]
    assert not growth["essential"] and growth["label"] == "Growth ratio"
    assert "growth" in growth["help"]


def test_the_sections_follow_the_documentation_and_miss_no_block():
    sections = schema_meta.build()
    assert [s["title"] for s in sections][:3] == ["Project settings", "Geodata",
                                                  "Liquid boundaries"]
    from axqua.config import load_config

    path = Path(__file__).resolve().parent.parent / "cases" / "example-isar" / \
        "example-isar.axq-case"
    declared = load_config(path).declared_blocks
    assert declared <= {s["block"] for s in sections}


def test_the_editor_pages_are_the_ones_the_user_named(tmp_path):
    """The user's corrections of 2026-10-16 to the case editor, and the Hydrology
    page of the hydrology mode the user ordered on 2026-10-24; Ecohydraulics came with
    workflow V (2026-12-26)."""
    sections = schema_meta.build()
    pages = schema_meta.pages(sections)
    titles = [page["title"] for page in pages]
    assert titles == ["Project settings", "Geodata", "Liquid boundaries",
                      "Initial conditions", "Mesh configuration", "Wall roughness",
                      "Hydraulic simulation", "Hydrology", "Morphodynamic simulation",
                      "Ecohydraulics", "TELEMAC", "OpenFOAM", "Calibration and validation",
                      "Post-processing"]
    frames = {page["key"]: [frame["title"] for frame in page["frames"]] for page in pages}
    # the simulations beside the steady one, the structures and the geometry from CAD or
    # Blender are frames of the OpenFOAM page, the measurements of the page of
    # calibration and validation
    assert frames["openfoam"] == ["", "Unsteady simulation (hydrograph)",
                                  "Water temperature in three dimensions", "Structures",
                                  "Geometry from CAD or Blender"]
    # a frame whose heading in the source of the settings has another name stays empty,
    # and its settings end up in the frame without a title (found 2026-12-20)
    assert frames == {key: [title for _, title, _ in named]
                      for key, _, _, named in schema_meta.PAGES}
    assert frames["calibration"] == ["Measurements", "Calibration and validation"]
    # the lattice of the OpenFOAM model is set with the mesh
    assert frames["mesh"] == ["TELEMAC mesh", "OpenFOAM lattice"]
    mesh_keys = pages[titles.index("Mesh configuration")]["frames"][1]["keys"]
    assert {"openfoam.cell_size", "openfoam.cell_size_factor",
            "openfoam.n_layers"} <= set(mesh_keys)
    openfoam_keys = pages[titles.index("OpenFOAM")]["frames"][0]["keys"]
    assert "openfoam.cell_size" not in openfoam_keys and "openfoam.mode" in openfoam_keys
    # the outlets stand under the mesh heading of the dataclass and are boundaries
    assert {"openfoam.outflow_boundary", "openfoam.outlet_stage", "openfoam.roi",
            "openfoam.liquid_boundaries"} <= set(openfoam_keys)
    assert "openfoam.outflow_boundary" not in mesh_keys
    drying = pages[titles.index("Initial conditions")]["frames"][1]
    assert drying["title"] == "Drying of thin films" and "grain" in drying["info"]
    assert {page["key"] for page in pages if page["switch"]} == {
        "telemac", "openfoam", "calibration", "hydrology"}
    # the hydrology mode is switched where the mesh is set up, too (the user's words:
    # "a check-button for Hydrology-mode must also be integrated in mesh generation")
    telemac_mesh = pages[titles.index("Mesh configuration")]["frames"][0]
    assert telemac_mesh["switch"]["block"] == "hydrology"
    assert telemac_mesh["switch"]["seed"] == {"enabled": True}
    # which edge length wins, said where it is entered (the user's order of 2026-11-20):
    # the field of the mesh zones layer, the settings of the frame are fallbacks
    assert "wins" in telemac_mesh["note"] and "Max Edge Length" in telemac_mesh["note"]
    assert "zones without one" in telemac_mesh["note"]
    assert frames["hydrology"] == ["Rain", "Infiltration (Green-Ampt)", "Wind and sun",
                                   "Outlet and run", "Measured runoff"]
    # every setting is on exactly one frame, but for the one a switch stands for
    hidden = {item["key"] for section in sections for item in section["fields"]
              if item["hidden"]}
    assert hidden == {"hydrology.enabled"}
    on_frames = [key for page in pages for frame in page["frames"] for key in frame["keys"]]
    every = [item["key"] for section in sections for item in section["fields"]
             if not item["hidden"]]
    assert sorted(on_frames) == sorted(every)


def test_what_is_required_is_on_the_form_and_follows_the_options():
    by_key = {item["key"]: item for section in schema_meta.build()
              for item in section["fields"]}
    for key in ("project.name", "geodata.dem_initial", "geodata.boundary",
                "boundaries.liquid_boundaries", "boundaries.prescribed_flowrate"):
        assert by_key[key]["required"] and by_key[key]["essential"], key
    def check(condition) -> None:
        """A condition has one of the four forms the editor evaluates."""
        assert set(condition) in ({"key", "in"}, {"key", "set"}, {"block"}, {"all"}), condition
        if "set" in condition:
            # the mark of an imported case has no row: the editor reads it from the file
            assert condition["key"] == "project.imported_from", condition
        elif "key" in condition:
            assert condition["key"] in by_key, condition
        for part in condition.get("all", ()):
            check(part)

    for key, conditions in schema_meta.REQUIRED_WHEN.items():
        assert key in by_key and by_key[key]["essential"], key
        assert by_key[key]["required_when"] == conditions
        for condition in conditions:
            check(condition)
    assert by_key["fine_sediment.grain_size"]["required_when"] == [
        {"key": "fine_sediment.enabled", "in": [True]}]
    # a catchment is driven by its rain: no discharge, and an outflow line only if it
    # has an outlet; and it has no channel mesh
    for table, field in ((schema_meta.REQUIRED_UNLESS, "required_unless"),
                         (schema_meta.DISABLED_WHEN, "disabled_when")):
        for key, conditions in table.items():
            assert key in by_key and by_key[key][field] == conditions, key
            for condition in conditions:
                check(condition)
    assert by_key["boundaries.prescribed_flowrate"]["required_unless"] == [
        {"block": "hydrology"}, {"key": "project.imported_from", "set": True}]
    # a case imported from a TELEMAC steering file is post-processed only (2026-11-20)
    for key in ("geodata.dem_initial", "geodata.boundary", "boundaries.liquid_boundaries"):
        assert {"key": "project.imported_from", "set": True} in by_key[key]["required_unless"]
    # the outflow level is needed in hydrology mode too when the outlet is a level
    level = {"all": [{"block": "hydrology"},
                     {"key": "hydrology.outlet_condition", "in": ["elevation"]}]}
    assert level in by_key["boundaries.prescribed_elevation"]["required_when"]
    assert "elevation" not in str(by_key["boundaries.prescribed_elevation"]
                                  ["required_unless"])
    assert {"block": "hydrology"} in by_key["geodata.channel_centerline"]["disabled_when"]
    assert by_key["postproc.telemac_maps"]["kind"] == "multichoice"


def test_the_post_processing_choices_are_those_of_the_code():
    from axqua import config
    from axqua.postproc.scenes import available_names

    assert config.VISIT_SCENES == available_names()
    by_key = {item["key"]: item for section in schema_meta.build()
              for item in section["fields"]}
    assert tuple(by_key["postproc.scenes"]["choices"]) == config.VISIT_SCENES
    assert tuple(by_key["postproc.telemac_maps"]["choices"]) == config.TELEMAC_MAPS
    assert tuple(by_key["postproc.openfoam_outputs"]["choices"]) == config.OPENFOAM_OUTPUTS
    assert tuple(by_key["postproc.map_style"]["choices"]) == config.MAP_STYLES


# ------------------------------------------------------------------ the commands


def _json_out(capsys):
    return json.loads(capsys.readouterr().out)


def test_a_new_case_can_be_written_read_and_checked(tmp_path, capsys, monkeypatch):
    target = tmp_path / "reach.axq-case"
    assert casecli.run_case(["new", str(target), "--name", "reach", "--json"]) == 0
    created = _json_out(capsys)["data"]
    assert created["data"]["project"] == {"name": "reach", "crs_epsg": 25832,
                                          "sim_dir": "axqua-case"}
    assert casecli.run_case(["new", str(target), "--json"]) != 0     # never overwritten
    capsys.readouterr()

    for name in ("dem.tif", "outline.gpkg"):
        (tmp_path / name).write_bytes(b"")
    data = created["data"]
    data["geodata"] = {"dem_initial": "dem.tif", "boundary": "outline.gpkg",
                       "mesh_zones": ""}                      # left empty in the form
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"data": data})))
    assert casecli.run_case(["write", str(target), "--json"]) == 0
    written = _json_out(capsys)["data"]
    assert Path(written["backup"]).name == "reach.axq-case.bak"      # the original
    assert {f.get("subject") for f in written["findings"]} == {
        "boundaries.liquid_boundaries", "boundaries.prescribed_flowrate",
        "boundaries.prescribed_elevation"}

    assert casecli.run_case(["read", str(target), "--json"]) == 0
    read = _json_out(capsys)["data"]["data"]
    assert read["geodata"] == {"dem_initial": "dem.tif", "boundary": "outline.gpkg"}

    assert casecli.run_check([str(target), "--json"]) == 0           # findings, exit 0
    assert len(_json_out(capsys)["data"]["findings"]) == 3


def test_the_backup_is_the_first_original_and_is_not_replaced(tmp_path, capsys,
                                                             monkeypatch):
    target = _case(tmp_path, "# written by hand\n" + COMPLETE)
    for name in ("first", "second"):
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(
            {"project": {"name": name, "crs_epsg": 25832}})))
        casecli.run_case(["write", str(target), "--json"])
        capsys.readouterr()
    assert "# written by hand" in (tmp_path / "reach.axq-case.bak").read_text()
    assert "second" in target.read_text()


def test_the_schema_command_prints_the_table(capsys):
    assert casecli.run_schema(["--json"]) == 0
    sections = _json_out(capsys)["data"]["sections"]
    assert sections[0]["block"] == "project" and sections[0]["label"] == "case-project"


# --------------------------------------------------------------------------- #
# the two false positives munich-vsf exposed
# --------------------------------------------------------------------------- #

def test_the_outputs_block_is_known(tmp_path):
    """`kinds` is built from the block dataclasses, and `outputs` has none - it is read
    by the loader onto top-level fields such as results_slf. Reporting it as unknown
    told the user to remove a block that the OpenFOAM hotstart and the calibration's
    result naming both depend on."""
    from axqua.core.casecheck import check_case

    case = tmp_path / "case-config.yml"
    case.write_text(
        "project:\n  name: t\n  crs_epsg: 25832\n"
        "outputs:\n  results_slf: r2d-fill.slf\n")
    codes = [f.code for f in check_case(case)]
    assert "axqua.config.unknown_key" not in codes


def test_a_path_the_loader_resolves_elsewhere_is_not_called_missing(tmp_path,
                                                                   monkeypatch):
    """Not every path is read relative to the case file: openfoam.roi names a layer the
    ROI helper writes into the preprocessing folder, so the loader resolves it there.
    Re-deriving it from the raw YAML against the case folder reported two present files
    as missing and told the user to select them again."""
    from axqua.core import casecheck

    # the loader says the file is over here, and it exists
    elsewhere = tmp_path / "axqua-case" / "preprocessing"
    elsewhere.mkdir(parents=True)
    (elsewhere / "roi.gpkg").write_text("")

    raw = {"openfoam": {"roi": "roi.gpkg"}}
    kinds = {"openfoam.roi": "vector"}

    # without the loader's answer it is reported...
    bare = casecheck._missing_files(raw, kinds, tmp_path)
    assert [f.code for f in bare] == ["axqua.config.missing_file"]

    # ...and with it, it is not
    informed = casecheck._missing_files(
        raw, kinds, tmp_path, {"openfoam.roi": elsewhere / "roi.gpkg"})
    assert informed == []


def test_a_genuinely_missing_file_is_still_reported(tmp_path):
    """The relaxation must not swallow the case it exists for."""
    from axqua.core import casecheck

    raw = {"geodata": {"dem_initial": "nope.tif"}}
    kinds = {"geodata.dem_initial": "raster"}
    out = casecheck._missing_files(
        raw, kinds, tmp_path, {"geodata.dem_initial": tmp_path / "nope.tif"})
    assert [f.code for f in out] == ["axqua.config.missing_file"]
