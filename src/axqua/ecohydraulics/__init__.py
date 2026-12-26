"""Ecohydraulics: habitat, stranding, swimming routes and restoration measures on the results of a model (workflow V)."""

from __future__ import annotations

import re


def checked(cfg):
    """*cfg*, whose settings of the ecohydraulics are right. Reading a case does not check them; a wrong one raises a :class:`~axqua.core.errors.ConfigError` that names it."""
    from axqua.core.errors import ConfigError

    try:
        cfg.ecohydraulics.validate()
    except (ValueError, FileNotFoundError) as exc:
        name = re.match(r"ecohydraulics\.\w+", str(exc))
        raise ConfigError(str(exc), subject=name[0] if name else "ecohydraulics", remedy="Correct the entry in the case settings, page Ecohydraulics.") from exc
    return cfg


__all__ = ["checked"]
