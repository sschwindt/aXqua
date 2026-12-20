"""The mesh of the simulations that compute the water below a fixed water surface.

The fine sediment (:mod:`~axqua.solvers.openfoam.sediment`) and the water temperature (:mod:`~axqua.solvers.openfoam.temperature`) have a solver that knows one phase. Their model ends at the water surface of the 2D result, whatever the free-surface model of the case is set to.
"""

from __future__ import annotations

import copy

from axqua.core import errors


def lid_config(cfg):
    """A copy of *cfg* whose OpenFOAM mesh has a lid on the water surface of the 2D result, judged by the rules of the rigid lid."""
    out = copy.deepcopy(cfg)
    out.openfoam.mode = "rigid-lid"
    out.openfoam.solver = "interFoam"      # not the free-surface solver that is exempt
                                           # from the lid test
    # the outlet of the BAW sets a free surface, which a lid on the 2D surface does not
    # have: the rigid lid refuses it, and these runs write outlets of their own
    # (found 2026-12-14: a case with the rating outflow failed to build as axqua.unexpected)
    out.openfoam.outflow_boundary = "level"
    return out


def lid_mesh(work, state, *, solver: str):
    """The mesh of *work* (a :func:`lid_config`) below the water surface of *state*. A surface that a lid does not fit is an error that says what it means for *solver*."""
    from axqua.solvers.openfoam import mesh as ofmesh

    try:
        return ofmesh.build_mesh(work, state=state)
    except ValueError as exc:
        if "RIGID LID DOES NOT APPLY" not in str(exc):
            raise
        raise errors.MeshError(
            str(exc).split("\n")[0],
            subject="openfoam.allow_stepped_lid",
            remedy=f"{solver} computes one phase under a fixed water surface, so "
                   "there is no other mode to change to. Where the water surface of "
                   "the 2D result steps that much, the velocities under the lid are "
                   "too high at the steps. Set openfoam.allow_stepped_lid to build "
                   "the case all the same; the result then says how far the lid was "
                   "from applying.") from exc
