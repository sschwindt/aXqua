"""The layers of the structures of a case: opened in the map with a drop-down list for the type, ready to draw in.

aXqua creates the file (``axqua structures``), because it knows the columns that it reads. Nothing here imports axqua.
"""

from __future__ import annotations

import os

#: What the layers are called in the map.
TITLES = {"structures": "Structures (polygons)", "structure_lines": "Structures (lines: culverts, walls)",
          # drawn for the window Ecohydraulics (axqua eco layer)
          "route-lines": "Start and target of the fish (lines)", "measures": "Restoration measures (polygons)",
          "grain-zones": "Grain size of the bed (polygons)", "area": "Area of the evaluation (polygon)"}


def _open(path: str, name: str):
    """The layer *name* of the file, if it is in the map already."""
    from qgis.core import QgsProject, QgsProviderRegistry

    for layer in QgsProject.instance().mapLayers().values():
        parts = QgsProviderRegistry.instance().decodeUri("ogr", layer.source()) if layer.providerType() == "ogr" else {}
        if parts.get("layerName") == name and os.path.exists(parts.get("path") or "") and os.path.samefile(parts["path"], path):
            return layer
    return None


def show(answer: dict, *, iface=None) -> list:
    """Add the layers that ``axqua structures`` names to the map (once) and switch the one with the polygons to editing. Returns them."""
    from qgis.core import QgsEditorWidgetSetup, QgsProject, QgsVectorLayer

    path, shown = answer["path"], []
    for name in reversed(list(answer.get("layers") or {})):            # the polygons end up on top
        layer = _open(path, name)
        if layer is None:
            layer = QgsVectorLayer(f"{path}|layername={name}", TITLES.get(name, name), "ogr")
            if not layer.isValid():
                continue
            index = layer.fields().indexOf(answer.get("type_field") or "")
            words = (answer.get("types") or {}).get(name) or []
            if index >= 0 and words:
                layer.setEditorWidgetSetup(index, QgsEditorWidgetSetup("ValueMap", {"map": [{word: word} for word in words]}))
            QgsProject.instance().addMapLayer(layer)
        shown.insert(0, layer)
    if shown:
        if not shown[0].isEditable():
            shown[0].startEditing()
        if iface is not None:
            try:
                iface.setActiveLayer(shown[0])
                iface.actionAddFeature().trigger()
            except (AttributeError, RuntimeError):      # a QGIS without that tool, or without a window
                pass
    return shown
