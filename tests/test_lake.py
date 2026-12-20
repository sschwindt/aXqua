"""Lakes and reservoirs in 2D: the through-flow that a run starts with, and whether the flow has settled. Pure Python, no solver."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from axqua.core import selafin
from axqua.solvers.telemac import lake


def _basin(nx=41, ny=11, length=200.0, width=50.0):
    """A rectangular basin of triangles; the first and the last column are its ends."""
    xs, ys = np.linspace(0, length, nx), np.linspace(0, width, ny)
    x, y = (a.ravel() for a in np.meshgrid(xs, ys, indexing="ij"))
    i = np.arange(nx * ny).reshape(nx, ny)
    a, b, c, d = i[:-1, :-1].ravel(), i[1:, :-1].ravel(), i[1:, 1:].ravel(), i[:-1, 1:].ravel()
    return SimpleNamespace(x=x, y=y, triangles=np.vstack([np.column_stack([a, b, c]), np.column_stack([a, c, d])])), i


def _discharge(mesh, index, column, depth, u):
    """Discharge [m3/s] through one column of nodes."""
    nodes = index[column]
    q = depth[nodes] * u[nodes]
    return float((0.5 * (q[1:] + q[:-1]) * np.diff(mesh.y[nodes])).sum())


def test_the_start_takes_the_discharge_through_every_cross_section():
    mesh, index = _basin()
    depth = np.full(mesh.x.size, 2.0)
    u, v = lake.through_flow(mesh, depth, [(index[0], 10.0)], index[-1])
    middle = (mesh.x > 20.0) & (mesh.x < 180.0)
    assert np.allclose(u[middle], 10.0 / (2.0 * 50.0), rtol=0.02) and np.abs(v[middle]).max() < 0.01

    # a deep channel along one side: more of the flow takes the deep water, the discharge stays
    depth = np.where(mesh.y < 20.0, 4.0, 1.0)
    u, v = lake.through_flow(mesh, depth, [(index[0], 10.0)], index[-1])
    assert all(_discharge(mesh, index, k, depth, u) == pytest.approx(10.0, rel=0.06) for k in (10, 20, 30))
    assert u[index[20][1]] / u[index[20][-2]] == pytest.approx(4.0 ** (2.0 / 3.0), rel=0.05)


def test_water_without_an_outflow_stays_at_rest():
    mesh, index = _basin()
    depth = np.where((mesh.x > 95.0) & (mesh.x < 105.0), 0.0, 2.0)            # a dry ridge across the basin
    for inflows, outflow in (([(index[0], 10.0)], index[-1]), ([(index[0], 10.0)], []), ([], index[-1])):
        u, v = lake.through_flow(mesh, depth, inflows, outflow)
        assert not u.any() and not v.any()
    # two inflows, of which only the one on the side of the outflow drives a flow
    u, _ = lake.through_flow(mesh, depth, [(index[0], 10.0), (index[25], 4.0)], index[-1])
    assert not u[mesh.x < 95.0].any() and _discharge(mesh, index, 33, depth, u) == pytest.approx(4.0, rel=0.05)


def _result(path, mesh, flow, n=40, end=4000.0):
    """A result whose velocity U is ``flow(t)`` everywhere in 2 m of water."""
    size, times = mesh.x.size, np.linspace(0.0, end, n + 1)
    still = np.zeros(size)

    def values(t):
        return [("VELOCITY U", "M/S", np.full(size, flow(t))), ("VELOCITY V", "M/S", still), ("WATER DEPTH", "M", still + 2.0)]

    ikle = mesh.triangles + 1
    selafin._write_selafin(path, mesh.x, mesh.y, ikle, np.zeros(size, int), values(0.0), title="lake", date=(2026, 1, 1, 0, 0, 0), double_precision=True)
    for t in times[1:]:
        selafin.append_frame(path, float(t), values(t))
    return path


def test_the_drift_of_a_lake_is_told_from_its_waves(tmp_path):
    mesh, _ = _basin(11, 5)
    # a flow that grows with the logarithm of time by 10 % in a run of twice the length
    grows = lake.flow_change(_result(tmp_path / "a.slf", mesh, lambda t: 0.1 * (1 + 0.1 * np.log2(max(t, 1.0) / 4000.0))), mesh)
    assert grows.doubled == pytest.approx(0.10, rel=0.1) and not grows.settled and grows.window == 1000.0
    # a wave of 20 % around a steady flow
    waves = lake.flow_change(_result(tmp_path / "b.slf", mesh, lambda t: 0.1 * (1 + 0.2 * np.sin(2 * np.pi * t / 500.0))), mesh)
    assert waves.settled and waves.speed == pytest.approx(0.1, rel=0.02)
    assert "a run of twice the length" in waves.describe()
    # too few time steps, or no flow, say nothing
    assert lake.flow_change(_result(tmp_path / "c.slf", mesh, lambda t: 0.1, n=3), mesh) is None
    assert lake.flow_change(_result(tmp_path / "d.slf", mesh, lambda t: 0.0), mesh) is None


def test_the_steady_run_of_a_lake_says_whether_its_flow_has_settled(tmp_path, caplog):
    from axqua.jobs.executor import SURFACED_LOGGERS

    assert lake.log.name in SURFACED_LOGGERS                        # the warning reaches the result page
    mesh, _ = _basin(11, 5)
    selafin.write_geometry(tmp_path / "geometry.slf", mesh.x, mesh.y, mesh.triangles + 1, np.zeros(mesh.x.size, int), np.zeros(mesh.x.size))
    cfg = SimpleNamespace(results_slf="r2d.slf", geometry_slf="geometry.slf", model_path=lambda name: tmp_path / name, initialization=SimpleNamespace(water_level=None))
    _result(tmp_path / "r2d.slf", mesh, lambda t: 1e-5 * t)
    assert lake.report(cfg) is None                                  # a river is judged by its discharge balance alone
    cfg.initialization.water_level = 102.0
    with caplog.at_level("INFO", logger="axqua"):
        assert not lake.report(cfg).settled
    assert "has not settled" in caplog.text and "longer hydrodynamics.duration" in caplog.text
    caplog.clear()
    _result(tmp_path / "r2d.slf", mesh, lambda t: 0.1)
    with caplog.at_level("INFO", logger="axqua"):
        assert lake.report(cfg).settled
    assert "has settled" in caplog.text and not [r for r in caplog.records if r.levelname == "WARNING"]
