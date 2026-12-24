"""numpy 1 and numpy 2 name the same function differently, and pyproject.toml accepts both (:mod:`axqua.core.numeric`)."""

from __future__ import annotations

import importlib
import re
from pathlib import Path

import numpy as np
import pytest

from axqua.core import numeric

SOURCE = Path(__file__).parents[1] / "src" / "axqua"


@pytest.mark.parametrize("has", ["trapezoid", "trapz"])
def test_the_trapezoid_rule_has_the_name_of_either_numpy(monkeypatch, has):
    def rule(y, x):
        return "computed"

    for name in ("trapezoid", "trapz"):
        monkeypatch.delattr(np, name, raising=False)
    monkeypatch.setattr(np, has, rule, raising=False)
    try:
        assert importlib.reload(numeric).trapezoid([1.0], [1.0]) == "computed"
    finally:
        monkeypatch.undo()
        importlib.reload(numeric)
    assert numeric.trapezoid(np.array([0.0, 2.0]), np.array([0.0, 1.0])) == 1.0


def test_no_module_asks_numpy_for_it_directly():
    found = [str(path.relative_to(SOURCE)) for path in SOURCE.rglob("*.py") if path.name != "numeric.py" and re.search(r"\bnp\.trap(ezoid|z)\b", path.read_text())]
    assert not found, f"use axqua.core.numeric.trapezoid in {found}"
