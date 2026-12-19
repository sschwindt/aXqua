"""A Blender model as the geometry of a case. The reading itself needs Blender and runs where it is installed; the rest works on the list that the script in Blender writes."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import geopandas as gpd
import numpy as np
import pytest
import yaml

from axqua import blender, blendercli, surface_stage
from axqua.config import load_config
from axqua.core.structures import load_structures

BLENDER = shutil.which("blender")


def _box(low, high):
    (x0, y0, z0), (x1, y1, z1) = low, high
    v = np.array([(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)], float)
    quads = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    return np.array([v[list(t)] for a, b, c, d in quads for t in ((a, b, c), (a, c, d))])


def _plane(*corners):
    a, b, c, d = np.array(corners, float)
    return np.array([(a, b, c), (a, c, d)])


# a channel of 40 m by 8 m with walls and a bridge on one pier
OBJECTS = {
    "Gravel": (_plane((0, 0, 100), (40, 0, 100), (40, 8, 100), (0, 8, 100)), ["Terrain"], {"ks": 0.03}),
    "Side wall": (_box((0, 8, 99), (40, 8.5, 104)), ["Structures"], {}),
    "Bridge deck": (_box((18, -0.5, 102), (22, 8.5, 102.6)), ["Structures"], {}),
    "Bridge pier 1": (_box((19.7, 3.7, 99), (20.3, 4.3, 102)), ["Structures"], {}),
    "Railing": (_box((18, 0, 102.6), (22, 0.1, 103.6)), ["Details"], {}),
    "Upstream": (_plane((0, 0, 99), (0, 8, 99), (0, 8, 103), (0, 0, 103)), [], {"axqua": "inflow"}),
    "Outlet": (_plane((40, 0, 99), (40, 8, 99), (40, 8, 103), (40, 0, 103)), [], {}),
}


class FakeBlender:
    """Writes into the folder what blender_export.py writes there."""

    def __init__(self, monkeypatch, objects=OBJECTS, scene=None, code=0):
        self.objects, self.scene, self.code, self.command = objects, scene or {}, code, None
        monkeypatch.setattr(blender.subprocess, "run", self)
        monkeypatch.setenv("PYTHONPATH", "/somewhere")

    def __call__(self, command, **kw):
        from axqua.blender_export import _write_stl

        self.command, self.environment = command, kw["env"]
        folder, listing = Path(command[-1]), []
        for index, (name, (triangles, collections, properties)) in enumerate(self.objects.items(), start=1):
            corners = triangles.reshape(-1, 3)
            file = f"{index:03d}-{name.lower().replace(' ', '-')}.stl"
            _write_stl(folder / file, triangles)
            listing.append({"name": name, "file": file, "collections": collections, "properties": properties, "triangles": len(triangles), "low": corners.min(0).tolist(), "high": corners.max(0).tolist()})
        if not self.code:
            (folder / "objects.json").write_text(json.dumps({"blender": "4.0.2", "unit_length": 1.0, "objects": listing, "hidden": ["Old pier"], "scene": self.scene}))
        return subprocess.CompletedProcess(command, self.code, "", "Error: file format is newer\n")


def _case(tmp_path):
    (tmp_path / "model.blend").write_bytes(b"BLENDER")
    (tmp_path / "x.sh").write_text("")
    case = tmp_path / "river.axq-case"
    case.write_text("project: {name: bridge, crs_epsg: 25832}\ntelemac: {pysource: x.sh}\nboundaries: {prescribed_flowrate: 12.0, prescribed_elevation: 101.5}\n"
                    "surfaces: {resolution: 0.1}\nopenfoam: {cell_size: 1.0, n_layers: 10, domain: roi, align_to_flow: false, headroom_mode: fixed, auto_bed_layer: false}\n")
    return case


@pytest.mark.parametrize("name, role", [
    ("inlet wall", "wall"), ("wall inlet", "inflow"), ("Bridge pier 2", "pier"), ("Piers.003", "pier"), ("Bridge_Deck", "deck"), ("Sidewalls", "wall"), ("river bed left", "bed"),
    ("stairs", ""), ("Cube.001", ""), ("bedrock-sampling", ""), ("bridge", "")])
def test_the_last_known_word_of_a_name_is_the_role(name, role):
    assert blender.role_by_words(name) == role


def test_a_property_outranks_the_name_and_the_name_the_collection():
    assert blender.role_of({"name": "Wall", "collections": ["Terrain"], "properties": {"axqua": "ignore"}}) == ("ignore", "property")
    assert blender.role_of({"name": "Wall", "collections": ["Terrain"], "properties": {}}) == ("wall", "name")
    assert blender.role_of({"name": "Cube", "collections": ["Scene", "Terrain"], "properties": {}}) == ("bed", "collection")
    with pytest.raises(blender.BlenderError, match="which is no role"):
        blender.role_of({"name": "Cube", "collections": [], "properties": {"axqua": "fish"}})


def test_a_model_becomes_the_parts_of_a_case(tmp_path, monkeypatch, capsys):
    fake, case = FakeBlender(monkeypatch, scene={"crs x": 690000.0, "crs y": 5340000.0, "SRID": "EPSG:25832"}), _case(tmp_path)
    assert blendercli.run_blender([str(case), str(tmp_path / "model.blend"), "--apply", "--blender", "/opt/blender", "--json"]) == 0
    answer = json.loads(capsys.readouterr().out)["data"]
    # no code of the file may run, and the Python of aXqua is none of Blender's business
    assert fake.command[0] == "/opt/blender" and fake.command.index("--disable-autoexec") < fake.command.index(str(tmp_path / "model.blend"))
    assert "PYTHONPATH" not in fake.environment
    assert {o["name"]: o["role"] for o in answer["objects"]} == {"Gravel": "bed", "Side wall": "wall", "Bridge deck": "deck", "Bridge pier 1": "pier", "Railing": "", "Upstream": "inflow", "Outlet": "outflow"}
    assert any("Railing" in note for note in answer["notes"]) and any("Old pier" in note for note in answer["notes"])

    written = yaml.safe_load(case.read_text())["surfaces"]
    assert (written["resolution"], written["dx"], written["dy"]) == (0.1, 690000.0, 5340000.0)
    assert written["parts"][0] == {"file": "user-sources/cad/model/001-gravel.stl", "role": "bed", "name": "Gravel", "zone_id": 1, "ks": 0.03}
    assert len(written["parts"]) == 6 and (tmp_path / "river.axq-case.bak").is_file()

    cfg = load_config(case)
    surface_stage.run(cfg)
    found = {s.name: s for s in load_structures(cfg)}
    deck, pier, wall = found["Bridge deck"], found["Bridge pier 1-1"], found["Side wall-1"]
    assert (deck.kind, deck.z_low, deck.z_high) == ("deck", pytest.approx(102.0), pytest.approx(102.6))
    assert deck.polygon.bounds == pytest.approx((690018, 5339999.5, 690022, 5340008.5), abs=0.11)
    assert (pier.kind, pier.crest) == ("pier", pytest.approx(102.0)) and not pier.mode_given
    assert wall.mode == "solid" and wall.mode_given
    lines = gpd.read_file(cfg.boundaries.liquid_boundaries)
    assert list(lines["Type (inflow/outflow)"]) == ["inflow", "outflow"] and lines.length.min() > 7.5


def test_an_openfoam_model_is_built_from_the_parts_without_telemac(tmp_path, monkeypatch):
    """The terrain, the outline and the structures of a case with CAD parts came from the TELEMAC build alone, so a pure OpenFOAM case had none."""
    from axqua.solvers.openfoam.case import build_case

    FakeBlender(monkeypatch)
    case = _case(tmp_path)
    model = blender.read_model(tmp_path / "model.blend", tmp_path / "user-sources" / "cad" / "model", program="/opt/blender")
    blender.enter_in_case(case, model)
    cfg = load_config(case)
    assert not cfg.geodata.dem_initial.exists()
    mesh = build_case(cfg).mesh
    assert cfg.geodata.dem_initial.is_file()
    at_bridge = np.abs(mesh.cell_centres[:, 0] - 20.0) < 1.0
    inside = (mesh.cell_centres[:, 2] > 102.05) & (mesh.cell_centres[:, 2] < 102.55)
    assert {patch.name for patch in mesh.polymesh.patches} >= {"inlet-1", "outlet-1", "bed"}
    assert not (at_bridge & inside).any()
    # nothing but the prescribed level says how high the water stands: it has to fit under the top, and is there from the start
    assert mesh.lid.min() == pytest.approx(101.5 + cfg.openfoam.freeboard)
    from axqua.solvers.openfoam.fields import initial_alpha
    from axqua.solvers.openfoam.planview import Columns

    water = (initial_alpha(mesh) * Columns.of(mesh).thickness * mesh.grid.dx ** 2).sum()
    assert water == pytest.approx(1.5 * mesh.grid.cell_area * mesh.grid.n_columns, rel=1e-3)


def test_a_model_that_was_saved_again_is_reported(tmp_path, monkeypatch, caplog):
    import os

    FakeBlender(monkeypatch)
    case, blend = _case(tmp_path), tmp_path / "model.blend"
    folder = tmp_path / "user-sources" / "cad" / "model"
    (folder).mkdir(parents=True)
    (folder / "own.stl").write_text("drawn by hand")
    model = blender.read_model(blend, folder, program="/opt/blender")
    assert (folder / "own.stl").is_file()                     # no record there: not from an earlier reading
    files = [part["file"] for part in model.parts]
    assert blender.changed_since(files) == []
    os.utime(blend, (blend.stat().st_mtime + 60,) * 2)
    assert blender.changed_since(files) == [str(blend)]
    blender.enter_in_case(case, model)
    surface_stage.run(load_config(case))
    assert "was saved again after its parts were read" in caplog.text
    FakeBlender(monkeypatch, {k: v for k, v in OBJECTS.items() if "ridge" not in k})
    blender.read_model(blend, folder, program="/opt/blender")
    assert len(list(folder.glob("*.stl"))) == 4 and blender.changed_since(files) == []


@pytest.mark.parametrize("objects, scene, message", [
    ({"Cube": OBJECTS["Gravel"]}, {}, "has no object for the riverbed"),
    (OBJECTS, {"crs x": 1.0, "crs y": 2.0, "SRID": "EPSG:31468"}, "EPSG:31468 and the case uses EPSG:25832"),
    ({"bed": (OBJECTS["Gravel"][0], [], {"ks": "rough"})}, {}, "both have to be numbers")])
def test_a_model_that_cannot_be_used_says_why(tmp_path, monkeypatch, objects, scene, message):
    if "Cube" in objects:
        objects = {"Cube": (objects["Cube"][0], ["Scene"], {})}
    FakeBlender(monkeypatch, objects, scene)
    _case(tmp_path)
    with pytest.raises(blender.BlenderError, match=message):
        blender.read_model(tmp_path / "model.blend", tmp_path / "parts", program="/opt/blender", epsg=25832)
    assert not (tmp_path / "parts").exists() or not list((tmp_path / "parts").glob("*.stl"))


def test_a_model_far_from_the_origin_and_a_file_blender_refuses(tmp_path, monkeypatch):
    far = {name: (triangles + np.array([690000.0, 5340000.0, 0.0]), c, p) for name, (triangles, c, p) in OBJECTS.items()}
    FakeBlender(monkeypatch, far)
    _case(tmp_path)
    notes = blender.read_model(tmp_path / "model.blend", tmp_path / "parts", program="/opt/blender").notes
    assert any("seven digits" in note and "0.32 m" in note for note in notes)
    FakeBlender(monkeypatch, code=1)
    with pytest.raises(blender.BlenderError, match="file format is newer"):
        blender.read_model(tmp_path / "model.blend", tmp_path / "parts", program="/opt/blender")
    monkeypatch.setenv(blender.ENVIRONMENT, str(tmp_path / "nothing"))
    with pytest.raises(blender.BlenderError, match="which does not exist"):
        blender.find_blender()


MODEL = """
import bpy, sys
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.unit_settings.scale_length = 0.5
def add(name, points, faces, target):
    data = bpy.data.meshes.new(name); data.from_pydata(points, [], faces)
    item = bpy.data.objects.new(name, data); target.objects.link(item); return item
bed = add("Cube", [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [(0, 1, 2, 3)], scene.collection)
bed["axqua"] = "bed"; bed.scale = (80, 16, 1); bed.location = (0, 0, 200)
shape = bpy.data.collections.new("shape")
add("body", [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 0, 4), (1, 0, 4), (1, 1, 4)], [(0, 2, 1), (3, 4, 5), (0, 1, 4, 3), (1, 2, 5, 4), (2, 0, 3, 5)], shape)
for number in (1, 2):
    copy = bpy.data.objects.new(f"pier {number}", None); copy.instance_type = "COLLECTION"; copy.instance_collection = shape
    copy.location = (40, 4 * number, 198); scene.collection.objects.link(copy)
hidden = add("wall", [(0, 0, 0), (1, 0, 0), (1, 1, 0)], [(0, 1, 2)], scene.collection); hidden.hide_viewport = True
text = bpy.data.texts.new("start.py"); text.write("open(r'%s', 'w').write('x')" % sys.argv[-1]); text.use_module = True
bpy.ops.wm.save_as_mainfile(filepath=sys.argv[-2])
"""


@pytest.mark.skipif(BLENDER is None, reason="Blender is not installed")
def test_blender_itself_reads_a_model(tmp_path):
    """Units, scaled objects, linked copies, hidden objects, and a script in the file that must not run."""
    (tmp_path / "model.py").write_text(MODEL)
    subprocess.run([BLENDER, "--background", "--factory-startup", "--python", str(tmp_path / "model.py"), "--", str(tmp_path / "m.blend"), str(tmp_path / "ran")], check=True, capture_output=True)
    model = blender.read_model(tmp_path / "m.blend", tmp_path / "parts")
    assert not (tmp_path / "ran").exists()
    found = {item["name"]: item for item in model.objects}
    assert found["Cube"]["role"] == "bed" and found["Cube"]["high"] == pytest.approx([40, 8, 100])
    assert found["pier 2 body"]["role"] == "pier" and found["pier 2 body"]["low"] == pytest.approx([20, 4, 99])
    assert any("hidden in Blender: wall" in note for note in model.notes)
