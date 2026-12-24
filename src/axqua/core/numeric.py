"""Small numerical helpers that numpy 1 and numpy 2 spell differently."""

from __future__ import annotations

import numpy as np

#: ``np.trapezoid`` of numpy 2 is ``np.trapz`` of numpy 1, and pyproject.toml sets no lower limit for numpy.
trapezoid = getattr(np, "trapezoid", None) or getattr(np, "trapz")  # noqa: B009 - numpy 2 has no trapz to name

__all__ = ["trapezoid"]
