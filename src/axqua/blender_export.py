"""Runs inside Blender, started by :mod:`axqua.blender`: writes every visible object as a binary STL file in meters, with a list of them.

``blender --background model.blend --python blender_export.py -- <folder>``

Blender brings its own Python, so nothing of aXqua is imported here.
"""

import json
import re
import sys
from pathlib import Path


def _triangles(instance, unit):
    """The triangles of an object as Blender shows it (modifiers applied), in world coordinates and meters."""
    import numpy as np

    try:
        mesh = instance.object.to_mesh()
    except RuntimeError:                      # a light, a camera, an empty
        return np.zeros((0, 3, 3))
    if mesh is None:
        return np.zeros((0, 3, 3))
    mesh.calc_loop_triangles()
    points = np.empty(3 * len(mesh.vertices))
    corners = np.empty(3 * len(mesh.loop_triangles), dtype=np.int64)
    mesh.vertices.foreach_get("co", points)
    mesh.loop_triangles.foreach_get("vertices", corners)
    matrix = np.array(instance.matrix_world, dtype=float)
    points = points.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]
    instance.object.to_mesh_clear()
    return points[corners].reshape(-1, 3, 3) * unit


def _write_stl(path, triangles):
    import numpy as np

    record = np.zeros(len(triangles), dtype=[("normal", "<f4", 3), ("corners", "<f4", (3, 3)), ("attribute", "<u2")])
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    length = np.linalg.norm(normals, axis=1)
    record["normal"] = normals / np.where(length > 0, length, 1.0)[:, None]
    record["corners"] = triangles
    with open(path, "wb") as handle:
        handle.write(b"aXqua, from Blender".ljust(80, b" "))
        handle.write(np.uint32(len(triangles)).tobytes())
        handle.write(record.tobytes())


def _plain(value):
    return value if isinstance(value, (int, float, str, bool)) else None


def _properties(owner):
    return {key: _plain(owner[key]) for key in ("axqua", "ks", "zone_id") if owner is not None and key in owner.keys()}


def main(folder):
    import bpy
    import numpy as np

    folder = Path(folder)
    scene = bpy.context.scene
    units = scene.unit_settings
    unit = float(units.scale_length) if units.system != "NONE" else 1.0
    pieces, seen = {}, set()
    for instance in bpy.context.evaluated_depsgraph_get().object_instances:
        original = instance.object.original
        seen.add(original.name)
        triangles = _triangles(instance, unit)
        if len(triangles) == 0:
            continue
        owner = instance.parent.original if instance.is_instance and instance.parent else None
        name = original.name if owner is None else f"{owner.name} {original.name}"
        piece = pieces.setdefault(name, {"triangles": [], "original": original, "owner": owner})
        piece["triangles"].append(triangles)

    objects = []
    for index, (name, piece) in enumerate(pieces.items(), start=1):
        triangles = np.concatenate(piece["triangles"])
        file = f"{index:03d}-" + (re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-").lower() or "object") + ".stl"
        _write_stl(folder / file, triangles)
        original, owner = piece["original"], piece["owner"]
        collections = [c.name for c in original.users_collection]
        if owner is not None:
            collections += [c.name for c in owner.users_collection]
        given = {}
        for material in getattr(original.data, "materials", None) or ():
            given = {**_properties(material), **given}
        given = {**given, **_properties(owner), **_properties(original)}
        corners = triangles.reshape(-1, 3)
        objects.append({"name": name, "file": file, "collections": collections, "properties": given,
                        "triangles": int(len(triangles)), "low": corners.min(axis=0).tolist(), "high": corners.max(axis=0).tolist()})
    answer = {"blender": bpy.app.version_string, "unit_length": unit, "objects": objects,
              "hidden": sorted(o.name for o in scene.objects if o.name not in seen and o.type in ("MESH", "CURVE", "SURFACE", "META", "FONT")),
              "scene": {key: _plain(scene[key]) for key in ("crs x", "crs y", "SRID") if key in scene.keys()}}
    (folder / "objects.json").write_text(json.dumps(answer, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[sys.argv.index("--") + 1])
