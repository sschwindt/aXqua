"""SELAFIN reader round-trip and mesh-convergence report maths.

* ``selafin.read_slf`` reads back exactly what ``write_geometry`` wrote (the only
  reader we have), incl. BOTTOM / FRIC_ID / BOTTOM FRICTION variables.
* the convergence report computes relative change, observed order and GCI, and
  the converged verdict, on synthetic levels — and ``run_mesh_convergence`` drives
  an injected (fake) TELEMAC simulator so the orchestration is exercised without
  the solver.

Pure-python (numpy/scipy). Run via:
    mamba run -n axqua-env pytest tests/test_convergence.py
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pytest

from axqua import convergence, percent_levels, ratio_levels, selafin
from axqua.convergence import LevelResult, build_report, estimate_next_runtime, run_mesh_convergence


def _rt_level(label, cell, depth, vel, rt):
    n = int(2e5 / cell ** 2)
    return LevelResult(label, cell, n, n // 2, cell * 0.7, cell * 0.1, rt,
                       {"WATER DEPTH": np.full(6, depth),
                        "SCALAR VELOCITY": np.full(6, vel)})


def test_percent_levels():
    class _Mesh:
        channel_size, floodplain_size = 1.0, 3.0

    class _Cfg:
        mesh = _Mesh()

    lv = percent_levels(_Cfg())
    assert [round(x[1], 2) for x in lv] == [1.4, 1.2, 1.0, 0.8, 0.6]   # coarse->fine
    assert "coarser" in lv[0][0] and lv[2][0] == "baseline" and "finer" in lv[-1][0]


def test_ratio_levels():
    class _Mesh:
        channel_size, floodplain_size = 1.0, 3.0
        size_scale = 1.0

    class _Cfg:
        mesh = _Mesh()

    lv = ratio_levels(_Cfg(), ratio=1.3)               # 1 coarser + baseline + 2 finer
    assert [round(x[1], 4) for x in lv] == [1.3, 1.0, round(1 / 1.3, 4),
                                            round(1 / 1.69, 4)]
    assert [round(x[2], 4) for x in lv] == [3.9, 3.0, round(3 / 1.3, 4),
                                            round(3 / 1.69, 4)]
    assert "coarser" in lv[0][0] and lv[1][0] == "baseline"
    assert lv[2][0] == "finer x1.30" and lv[3][0] == "finer x1.69"
    import pytest

    with pytest.raises(ValueError):
        ratio_levels(_Cfg(), ratio=1.0)                # r must exceed 1 (Celik: >=1.3)


def test_recommendation_and_xlsx(tmp_path):
    # 5 meshes (coarse->fine) with a converging water depth / velocity
    levels = [_rt_level("+40% coarser", 1.4, 1.20, 0.80, 20),
              _rt_level("+20% coarser", 1.2, 1.08, 0.86, 35),
              _rt_level("baseline", 1.0, 1.03, 0.89, 60),
              _rt_level("-20% finer", 0.8, 1.015, 0.90, 120),
              _rt_level("-40% finer", 0.6, 1.012, 0.905, 260)]
    rep = build_report(levels, ["WATER DEPTH", "SCALAR VELOCITY"], 0.02,
                       np.zeros((6, 2)))
    rep.case = "inn"
    rec = rep.recommendation()
    # the baseline is the coarsest mesh within tolerance under refinement
    assert rec["converged"] and rec["cell_size"] == 1.0
    assert rec["speedup_vs_finest"] > 1.0

    out = rep.to_xlsx(tmp_path / "report.xlsx")
    assert out.exists()
    import openpyxl
    ws = openpyxl.load_workbook(out).active
    text = " ".join(str(c.value) for row in ws.iter_rows() for c in row if c.value)
    assert "RECOMMENDATION" in text and "cell size = 1.000 m" in text
    assert "+40% coarser" in text and "-40% finer" in text


def test_a_mesh_as_it_was_read_is_written_with_its_triangles(tmp_path):
    """read_slf counts the nodes from 0 and the file from 1; three functions handed the numbers on as they were, and every triangle connected the wrong nodes (review of 2026-12-26)."""
    x, y = np.array([0.0, 1.0, 1.0, 0.0]), np.array([0.0, 0.0, 1.0, 1.0])
    ikle, edge = np.array([[0, 1, 2], [0, 2, 3]]), np.array([1, 2, 3, 4])
    for number in (0, 1):
        path = selafin.write_initial_state(tmp_path / "r2d.slf", x, y, ikle + number, edge, np.ones(4), velocity_u=np.zeros(4), velocity_v=np.zeros(4))
        np.testing.assert_array_equal(selafin.read_slf(path)["ikle"], ikle)
    seed = selafin.extract_hotstart(path, tmp_path / "seed.slf")
    np.testing.assert_array_equal(selafin.read_slf(seed)["ikle"], ikle)
    with pytest.raises(ValueError, match="name the nodes 1 to 5"):
        selafin.write_initial_state(path, x, y, np.array([[1, 2, 5]]), edge, np.ones(4))


def test_selafin_read_roundtrip(tmp_path):
    x = np.array([0.0, 1.0, 1.0, 0.0])
    y = np.array([0.0, 0.0, 1.0, 1.0])
    ikle = np.array([[1, 2, 3], [1, 3, 4]])           # 1-based
    ipobo = np.array([1, 2, 3, 4])
    bottom = np.array([10.0, 11.0, 12.0, 13.0])
    fric = np.array([1, 1, 2, 2])
    rough = np.array([0.2, 0.2, 0.5, 0.5])
    p = selafin.write_geometry(tmp_path / "g.slf", x=x, y=y, ikle=ikle, ipobo=ipobo,
                               bottom=bottom, friction_id=fric, roughness=rough)

    d = selafin.read_slf(p)
    np.testing.assert_allclose(d["x"], x)
    np.testing.assert_allclose(d["y"], y)
    np.testing.assert_array_equal(d["ikle"], ikle - 1)           # reader is 0-based
    assert d["var_names"] == ["BOTTOM", "FRIC_ID", "BOTTOM FRICTION"]
    np.testing.assert_allclose(d["values"]["BOTTOM"], bottom)
    np.testing.assert_allclose(d["values"]["BOTTOM FRICTION"], rough)
    np.testing.assert_allclose(d["values"]["FRIC_ID"], fric)
    assert d["time"] == 0.0 and d["n_times"] == 1


def _level(label, cell, depth, vel, n_probes=6):
    return LevelResult(
        label=label, cell_size=cell, n_elem=int(1000 / cell), n_nodes=int(600 / cell),
        min_edge=cell * 0.7, dt=cell * 0.1, runtime_s=cell,
        qoi={"WATER DEPTH": np.full(n_probes, depth),
             "SCALAR VELOCITY": np.full(n_probes, vel)},
    )


def test_relative_change_and_verdict():
    # depth converges (1.20 -> 1.05 -> 1.02), velocity already settled
    levels = [_level("coarse", 2.0, 1.20, 0.80),
              _level("medium", 2.0 / np.sqrt(2), 1.05, 0.802),
              _level("fine", 1.0, 1.02, 0.803)]
    rep = build_report(levels, ["WATER DEPTH", "SCALAR VELOCITY"], 0.02,
                       np.zeros((6, 2)))
    # finest relative change for depth = |1.02-1.05|/1.02 ~ 2.94% > 2% -> not converged
    assert abs(rep.rel_change["WATER DEPTH"][-1] - 0.03 / 1.02) < 1e-6
    assert rep.converged is False
    # a looser 5% tolerance converges
    rep5 = build_report(levels, ["WATER DEPTH", "SCALAR VELOCITY"], 0.05,
                        np.zeros((6, 2)))
    assert rep5.converged is True
    # monotone depth -> a finite positive observed order and a GCI
    assert rep.observed_order["WATER DEPTH"] is not None
    assert rep.observed_order["WATER DEPTH"] > 0
    assert rep.gci_fine["WATER DEPTH"] is not None
    assert "CONVERGED" not in rep.format() or "NOT converged" in rep.format()


def test_run_mesh_convergence_with_fake_solver():
    probes = np.array([[0.0, 0.0], [1.0, 1.0], [2.0, 0.5]])

    # fake simulator: QoI = exact + C * cell_size**2 (2nd-order, converging)
    def simulate(label, ch, fp, pts, quantities):
        depth = 1.0 + 0.05 * ch ** 2
        vel = 0.9 + 0.02 * ch ** 2
        qoi = {"WATER DEPTH": np.full(len(pts), depth),
               "SCALAR VELOCITY": np.full(len(pts), vel)}
        return LevelResult(label, ch, int(2000 / ch), int(1200 / ch), ch * 0.7,
                           ch * 0.1, ch, qoi)

    rep = convergence.run_mesh_convergence(
        _DummyCfg(), discharge=47.0, probes=probes, tolerance=0.02,
        simulate=simulate,
        levels=[("coarse", 2.0, 6.0), ("medium", 1.4, 4.2), ("fine", 1.0, 3.0)],
    )
    assert [lv.label for lv in rep.levels] == ["coarse", "medium", "fine"]
    # 2nd-order field -> observed order near 2
    assert 1.5 < rep.observed_order["WATER DEPTH"] < 2.5
    # successive changes shrink
    assert rep.rel_change["WATER DEPTH"][1] < rep.rel_change["WATER DEPTH"][0]
    assert "Mesh-convergence study" in rep.format()


class _DummyCfg:
    """Minimal stand-in so default_probes/base_dir aren't reached (probes given)."""

    def postprocessing_path(self, name):  # pragma: no cover - base_dir unused here
        import tempfile
        from pathlib import Path
        return Path(tempfile.mkdtemp()) / name


def _order2_level(label, cell):
    """Clean 2nd-order data on any ladder: value = exact + C * cell**2."""
    return _level(label, cell, 1.0 + 0.05 * cell ** 2, 0.9 + 0.02 * cell ** 2)


def test_gci_verdict_and_asymptotic():
    # 4 meshes on an r=1.3 ladder with clean 2nd-order data: the finest triplet's
    # asymptotic-range check passes, the verdict is GCI-based, converged at 5%
    sizes = [1.69, 1.3, 1.0, 1.0 / 1.3]
    levels = [_order2_level(f"L{i}", c) for i, c in enumerate(sizes)]
    rep = build_report(levels, ["WATER DEPTH", "SCALAR VELOCITY"], 0.05,
                       np.zeros((6, 2)))
    assert rep.verdict_basis == "gci"
    for q in rep.quantities:
        assert abs(rep.asymptotic_ratio[q] - 1.0) < 0.1
        assert rep.gci_med[q] is not None
    assert rep.converged is True
    assert "GCI of the finest grid triplet" in rep.format()

    # oscillating data: no order computable -> relative-change fallback basis
    noisy = [_level("L0", 1.69, 1.20, 0.8), _level("L1", 1.3, 1.00, 0.8),
             _level("L2", 1.0, 1.10, 0.8), _level("L3", 1.0 / 1.3, 1.05, 0.8)]
    rep_noisy = build_report(noisy, ["WATER DEPTH"], 0.05, np.zeros((6, 2)))
    assert rep_noisy.verdict_basis == "rel_change"
    assert rep_noisy.gci_fine["WATER DEPTH"] is None


def test_p_clamped_for_gci():
    # e21/e32 = 6 on an r=1.3 ladder -> raw p = ln6/ln1.3 ~ 6.8 (the ering noise
    # pathology); the GCI must use the clamped p, not the absurd raw order
    levels = [_level("coarse", 1.69, 1.30, 0.8), _level("med", 1.3, 1.06, 0.8),
              _level("fine", 1.0, 1.02, 0.8)]
    rep = build_report(levels, ["WATER DEPTH"], 0.05, np.zeros((6, 2)))
    p, pu = rep.observed_order["WATER DEPTH"], rep.order_used["WATER DEPTH"]
    assert p > 2.5
    assert pu == convergence.THEORETICAL_ORDER
    expect = 1.25 * (0.04 / 1.02) / (1.3 ** 2 - 1.0)
    assert abs(rep.gci_fine["WATER DEPTH"] - expect) < 1e-9


def test_estimate_next_runtime():
    # runtimes following t = 100 * dx**-3 -> the log-log fit recovers the exponent
    levels = [_rt_level("a", 2.0, 1.0, 0.8, 100 * 2.0 ** -3),
              _rt_level("b", 1.4, 1.0, 0.8, 100 * 1.4 ** -3),
              _rt_level("c", 1.0, 1.0, 0.8, 100.0)]
    est, basis = estimate_next_runtime(levels, 1.0 / 1.3)
    assert "fitted" in basis
    assert abs(est - 100 * (1.0 / 1.3) ** -3) < 1.0
    # a single runtime -> theoretical dx^-3 fallback from the finest level
    est1, basis1 = estimate_next_runtime([levels[-1]], 0.5)
    assert "theoretical" in basis1 and abs(est1 - 800.0) < 1e-6
    # no runtimes recorded (injected test simulators) -> None
    lv = _level("x", 1.0, 1.0, 0.8)
    lv.runtime_s = None
    assert estimate_next_runtime([lv], 0.5)[0] is None


def _fake_simulate(label, ch, fp, pts, quantities):
    qoi = {"WATER DEPTH": np.full(len(pts), 1.0 + 0.05 * ch ** 2),
           "SCALAR VELOCITY": np.full(len(pts), 0.9 + 0.02 * ch ** 2)}
    return LevelResult(label, ch, int(2000 / ch), int(1200 / ch), ch * 0.7,
                       ch * 0.1, ch, qoi)


def test_extension_flow(tmp_path):
    probes = np.array([[0.0, 0.0], [1.0, 1.0], [2.0, 0.5]])
    prompts, answers = [], [True, False]

    def ask(prompt, default=False):
        prompts.append(prompt)
        return answers.pop(0)

    rep = convergence.run_mesh_convergence(
        _DummyCfg(), discharge=47.0, probes=probes, tolerance=1e-4,  # unreachable
        simulate=_fake_simulate, base_dir=tmp_path,
        levels=[("coarse", 2.0, 6.0), ("medium", 1.4, 4.2), ("fine", 1.0, 3.0)],
        extend_ratio=1.3, ask=ask,
    )
    # one extension accepted, the second declined -> exactly one extra level
    assert len(rep.levels) == 4
    assert rep.levels[-1].label == "finer x2.60"     # 2.0 / (1.0/1.3)
    assert abs(rep.levels[-1].cell_size - 1.0 / 1.3) < 1e-9
    assert len(prompts) == 2
    assert "estimated runtime" in prompts[0] and "NOT converged" in prompts[0]

    # declining immediately runs no extra level
    rep2 = convergence.run_mesh_convergence(
        _DummyCfg(), discharge=47.0, probes=probes, tolerance=1e-4,
        simulate=_fake_simulate, base_dir=tmp_path,
        levels=[("coarse", 2.0, 6.0), ("medium", 1.4, 4.2), ("fine", 1.0, 3.0)],
        extend_ratio=1.3, ask=lambda prompt, default=False: False,
    )
    assert len(rep2.levels) == 3


def test_default_ask_timeout_assumes_yes(monkeypatch):
    """An unanswered interactive [y/N] prompt assumes 'yes' after the timeout (so an
    unattended study keeps refining); explicit replies are still honored."""
    import io
    import select

    from axqua import convergence

    class _TTY(io.StringIO):
        def isatty(self):
            return True

    # (a) nothing ready before the timeout -> 'yes', even though the default is 'no'
    monkeypatch.setattr(select, "select", lambda r, w, x, t: ([], [], []))
    monkeypatch.setattr("sys.stdin", _TTY(""))
    assert convergence._default_ask("refine?", default=False, timeout=0.01) is True

    # (b)-(d) input ready before the timeout: explicit answers win, Enter -> default
    monkeypatch.setattr(select, "select", lambda r, w, x, t: (list(r), [], []))
    monkeypatch.setattr("sys.stdin", _TTY("n\n"))
    assert convergence._default_ask("refine?", default=False) is False
    monkeypatch.setattr("sys.stdin", _TTY("y\n"))
    assert convergence._default_ask("refine?", default=False) is True
    monkeypatch.setattr("sys.stdin", _TTY("\n"))
    assert convergence._default_ask("refine?", default=False) is False
    print("PROMPT-TIMEOUT TEST PASSED")


def test_auto_extend_refines_until_converged(tmp_path):
    # QoI is constant (1.0) once the cell size drops to <= 1.0, so the first
    # refinement below the baseline drives the successive relative change to 0.
    def simulate(label, ch, fp, pts, quantities):
        val = 1.0 + max(0.0, ch - 1.0)
        qoi = {"WATER DEPTH": np.full(len(pts), val),
               "SCALAR VELOCITY": np.full(len(pts), val)}
        return LevelResult(label, ch, int(2000 / ch), int(1200 / ch), ch * 0.7,
                           ch * 0.1, ch, qoi)

    probes = np.array([[0.0, 0.0], [1.0, 1.0], [2.0, 0.5]])
    # no ask= passed: auto_extend must auto-approve the extension (pytest stdin is
    # not a tty, so without auto_extend the default would decline and not converge)
    rep = convergence.run_mesh_convergence(
        _DummyCfg(), discharge=47.0, probes=probes, tolerance=0.05,
        simulate=simulate, base_dir=tmp_path,
        levels=[("coarse", 2.0, 6.0), ("medium", 1.4, 4.2), ("fine", 1.0, 3.0)],
        extend_ratio=1.3, max_extra_levels=8, auto_extend=True,
    )
    assert rep.converged
    assert len(rep.levels) == 4          # one extension was enough, then it stopped


def test_auto_extend_bounded_by_max_extra_levels(tmp_path):
    # never converges (unreachable tolerance) -> auto-refinement stops at the cap
    rep = convergence.run_mesh_convergence(
        _DummyCfg(), discharge=47.0, probes=probes_lin(), tolerance=1e-12,
        simulate=_fake_simulate, base_dir=tmp_path,
        levels=[("coarse", 2.0, 6.0), ("medium", 1.4, 4.2), ("fine", 1.0, 3.0)],
        extend_ratio=1.3, max_extra_levels=2, auto_extend=True,
    )
    assert not rep.converged
    assert len(rep.levels) == 5          # 3 base + 2 extra (the cap)


def test_auto_extend_stops_gracefully_on_failed_level(tmp_path):
    # a refinement that cannot be built/run (e.g. BAMG gives up) must not crash the
    # study: the extension stops and the report covers the completed levels.
    def simulate(label, ch, fp, pts, quantities):
        if ch < 1.0:                     # any refinement below baseline fails
            raise RuntimeError("BAMG failed")
        return _fake_simulate(label, ch, fp, pts, quantities)

    rep = convergence.run_mesh_convergence(
        _DummyCfg(), discharge=47.0, probes=probes_lin(), tolerance=1e-12,
        simulate=simulate, base_dir=tmp_path,
        levels=[("coarse", 2.0, 6.0), ("medium", 1.4, 4.2), ("fine", 1.0, 3.0)],
        extend_ratio=1.3, max_extra_levels=5, auto_extend=True,
    )
    assert len(rep.levels) == 3          # no extra level survived; no exception raised
    assert [label for label, _ in rep.failed] and "BAMG failed" in rep.format()


def _ladder():
    return [("coarser x1.30", 1.3, 3.9), ("baseline", 1.0, 3.0),
            ("finer x1.30", 1 / 1.3, 3 / 1.3), ("finer x1.69", 1 / 1.69, 3 / 1.69)]


def _failing(*labels):
    def simulate(label, ch, fp, pts, quantities):
        if label in labels:
            raise RuntimeError("tracer = -1324.7,\n  a numerical instability")
        return _fake_simulate(label, ch, fp, pts, quantities)
    return simulate


def test_a_failed_coarse_mesh_is_left_out_and_named(tmp_path):
    """The storm of the agro-hydrology example stopped on the mesh 1.3 times coarser, and the study with it (2026-12-22)."""
    seen = []
    rep = convergence.run_mesh_convergence(
        _DummyCfg(), discharge=47.0, probes=probes_lin(), tolerance=1e-12, levels=_ladder(),
        simulate=_failing("coarser x1.30"), base_dir=tmp_path,
        on_level=lambda done, total, label: seen.append((done, total, label)))
    assert [x.label for x in rep.levels] == ["baseline", "finer x1.30", "finer x1.69"]
    assert rep.failed == [("coarser x1.30", "tracer = -1324.7, a numerical instability")]
    assert "'coarser x1.30' (tracer = -1324.7, a numerical instability)" in rep.format()
    assert seen[-1] == (3, 3, "finer x1.69")
    from openpyxl import load_workbook
    sheet = load_workbook(rep.to_xlsx(tmp_path / "study.xlsx")).worksheets[0]
    assert "tracer = -1324.7" in sheet["A3"].value


def test_a_failed_fine_mesh_ends_the_refinement(tmp_path):
    ran = []

    def simulate(label, *args):
        ran.append(label)
        return _failing("finer x1.69")(label, *args)

    rep = convergence.run_mesh_convergence(
        _DummyCfg(), discharge=47.0, probes=probes_lin(), tolerance=1e-12, levels=_ladder(),
        simulate=simulate, base_dir=tmp_path, extend_ratio=1.3, auto_extend=True)
    assert [x.label for x in rep.levels] == ["coarser x1.30", "baseline", "finer x1.30"]
    assert ran[-1] == "finer x1.69" and [label for label, _ in rep.failed] == ["finer x1.69"]


@pytest.mark.parametrize("labels", [("baseline",), ("finer x1.30",), ("coarser x1.30", "finer x1.69")])
def test_a_study_needs_the_mesh_of_the_case_and_three_meshes(tmp_path, labels):
    with pytest.raises(RuntimeError, match="numerical instability"):
        convergence.run_mesh_convergence(
            _DummyCfg(), discharge=47.0, probes=probes_lin(), levels=_ladder(),
            simulate=_failing(*labels), base_dir=tmp_path)


def test_a_cancelled_run_is_no_failed_mesh(tmp_path):
    class Cancelled(Exception):
        pass

    ran = []

    def simulate(label, *args):
        ran.append(label)
        return _failing("coarser x1.30")(label, *args)

    def check():
        if ran:
            raise Cancelled

    with pytest.raises(Cancelled):
        convergence.run_mesh_convergence(
            _DummyCfg(), discharge=47.0, probes=probes_lin(), levels=_ladder(),
            simulate=simulate, base_dir=tmp_path, check=check)
    assert ran == ["coarser x1.30"]


def probes_lin():
    return np.array([[0.0, 0.0], [1.0, 1.0], [2.0, 0.5]])


def _write_fake_result(level_dir, depth_value):
    """A real (tiny) result SELAFIN + level.json for the resume scan."""
    # the level folder is a flat, self-contained model (no model/ subfolder)
    level_dir.mkdir(parents=True, exist_ok=True)
    x = np.array([0.0, 2.0, 2.0, 0.0])
    y = np.array([0.0, 0.0, 2.0, 2.0])
    ikle = np.array([[1, 2, 3], [1, 3, 4]])
    ipobo = np.array([1, 2, 3, 4])
    selafin.write_initial_state(level_dir / "r2d.slf", x, y, ikle, ipobo,
                                depth=np.full(4, depth_value),
                                velocity_u=np.full(4, 0.8),
                                velocity_v=np.zeros(4))


def test_resume(tmp_path):
    probes = np.array([[0.5, 0.5], [1.0, 1.0]])
    coarse_dir = tmp_path / "coarse"
    _write_fake_result(coarse_dir, depth_value=1.2)
    (coarse_dir / "level.json").write_text(json.dumps(
        {"label": "coarse", "channel_size": 2.0, "floodplain_size": 6.0,
         "scale": 2.0, "cell_size": 2.0, "n_elem": 2, "n_nodes": 4,
         "min_edge": 1.4, "dt": 0.2, "runtime_s": 111.0}))

    ran = []

    def simulate(label, ch, fp, pts, quantities):
        ran.append(label)
        return _fake_simulate(label, ch, fp, pts, quantities)

    levels = [("coarse", 2.0, 6.0), ("medium", 1.4, 4.2), ("fine", 1.0, 3.0)]
    rep = convergence.run_mesh_convergence(
        _DummyCfg(), discharge=47.0, probes=probes, simulate=simulate,
        base_dir=tmp_path, levels=levels,
        ask=lambda prompt, default=False: True,      # accept the resume offer
    )
    # the completed level was reused (QoI re-extracted from its r2d.slf)
    assert ran == ["medium", "fine"]
    reused = rep.levels[0]
    assert reused.runtime_s == 111.0 and reused.scale == 2.0
    np.testing.assert_allclose(reused.qoi["WATER DEPTH"], 1.2)
    np.testing.assert_allclose(reused.qoi["SCALAR VELOCITY"], 0.8)

    # a size mismatch in level.json invalidates the stored level -> re-run
    meta = json.loads((coarse_dir / "level.json").read_text())
    meta["channel_size"] = 2.5
    (coarse_dir / "level.json").write_text(json.dumps(meta))
    ran.clear()
    convergence.run_mesh_convergence(
        _DummyCfg(), discharge=47.0, probes=probes, simulate=simulate,
        base_dir=tmp_path, levels=levels,
        ask=lambda prompt, default=False: True,
    )
    assert ran == ["coarse", "medium", "fine"]


def test_geom_stats_ignores_zero_length_edges():
    # node 3 duplicates node 0 (merged parallel results do this at subdomain
    # interfaces); the zero-length edge 0-3 must not poison min_edge/dt
    data = {"x": np.array([0.0, 1.0, 0.0, 0.0]),
            "y": np.array([0.0, 0.0, 1.0, 0.0]),
            "ikle": np.array([[0, 1, 2], [0, 3, 1]]),
            "values": {}}
    min_edge, depth, vel = convergence._geom_stats(data, np.array([[0.3, 0.3]]))
    assert min_edge == 1.0
    assert np.isfinite(convergence._cfl_dt(min_edge, depth, vel))


def test_write_readme_from_report(tmp_path):
    levels = [_rt_level("coarser x1.30", 1.3, 1.20, 0.80, 20),
              _rt_level("baseline", 1.0, 1.03, 0.89, 60),
              _rt_level("finer x1.30", 1 / 1.3, 1.015, 0.90, 120),
              _rt_level("finer x1.69", 1 / 1.69, 1.012, 0.905, 260)]
    rep = build_report(levels, ["WATER DEPTH", "SCALAR VELOCITY"], 0.05,
                       np.zeros((6, 2)))
    rep.case = "inn"
    out = convergence.write_readme(tmp_path, report=rep)
    assert out == tmp_path / "README.md"
    text = out.read_text()
    # the reviewer-requested pointers: central xlsx + what it compares
    assert "mesh-convergence.xlsx" in text
    assert ("compares them with 3 additional simulations: 1 performed on a "
            "coarser mesh and 2 performed on successively refined meshes") in text
    # governing equations, quantities, criteria, file inventory, packaging
    assert "shallow water" in text and "TELEMAC-2D" in text
    assert "water depth h [m]" in text and "sampled at 6 fixed probe points" in text
    assert "Celik" in text and "Grid" in text and "tolerance: 5%" in text
    assert "| baseline | 1.000 |" in text and "| finer x1.69 |" in text
    # each level folder is a flat, self-contained model (no redundant model/ subdir)
    assert "geometry.slf" in text and "r2d.slf" in text
    assert "- `model/`" not in text and "  - `geometry.slf`" not in text
    # the README is deliberately tool-agnostic
    assert "axqua" not in text.lower()


def test_write_readme_scan_mode(tmp_path):
    # no report: the levels are recovered from the per-level level.json files
    for lbl, cs, ne in (("baseline", 0.40, 75919), ("coarser x1.30", 0.52, 45873),
                        ("finer x1.30", 0.31, 119960)):
        d = tmp_path / convergence._slug(lbl)
        d.mkdir()
        (d / "level.json").write_text(json.dumps(
            {"label": lbl, "channel_size": cs, "floodplain_size": 3 * cs,
             "scale": 1.0, "cell_size": cs, "n_elem": ne, "n_nodes": ne // 2,
             "min_edge": 0.03, "dt": 0.01, "runtime_s": 100.0}))
    out = convergence.write_readme(
        tmp_path, case="ering", tolerance=0.05, n_probes=40,
        turbulence="Spalart-Allmaras",
        extra_entries={"old/": "a superseded earlier study run"})
    text = out.read_text()
    assert "Telemac case name: 'ering'" in text \
        and "sampled at 40 fixed probe points" in text
    assert ("compares them with 2 additional simulations: 1 performed on a "
            "coarser mesh and 1 performed on successively refined meshes") in text
    # rows come out coarse -> fine
    assert text.index("| coarser x1.30 |") < text.index("| baseline |") \
        < text.index("| finer x1.30 |")
    assert "Spalart-Allmaras turbulence closure" in text
    assert "`old/`: a superseded earlier study run" in text
    assert "axqua" not in text.lower()


if __name__ == "__main__":
    test_relative_change_and_verdict()
    print("CONVERGENCE TESTS PASSED")


# --------------------------------------------------------------------------- #
# a study says which mesh it is on
# --------------------------------------------------------------------------- #
def test_the_study_reports_each_mesh_as_it_finishes(tmp_path):
    """A study ran for twenty minutes and its job showed "level 0" until the end."""
    seen = []
    convergence.run_mesh_convergence(
        _DummyCfg(), discharge=47.0, probes=probes_lin(), tolerance=1e-12,
        simulate=_fake_simulate, base_dir=tmp_path,
        levels=[("coarse", 2.0, 6.0), ("medium", 1.4, 4.2), ("fine", 1.0, 3.0)],
        extend_ratio=1.3, max_extra_levels=1, auto_extend=True,
        on_level=lambda done, total, label: seen.append((done, total, label)))
    assert seen[:4] == [(0, 3, "coarse"), (1, 3, "medium"), (2, 3, "fine"),
                        (3, 3, "fine")]
    # the extension is announced as one more mesh before it runs, then counted
    assert seen[4][:2] == (3, 4) and seen[5][:2] == (4, 4)


def test_a_failing_listener_does_not_stop_the_study(tmp_path):
    def broken(done, total, label):
        raise RuntimeError("the dashboard is gone")

    rep = convergence.run_mesh_convergence(
        _DummyCfg(), discharge=47.0, probes=probes_lin(), tolerance=0.5,
        simulate=_fake_simulate, base_dir=tmp_path,
        levels=[("coarse", 2.0, 6.0), ("medium", 1.4, 4.2), ("fine", 1.0, 3.0)],
        extend_ratio=None, on_level=broken)
    assert len(rep.levels) == 3


def test_probes_outside_the_model_are_left_out(tmp_path):
    """A campaign's gauging sections upstream of the model are no probes: on the Isar
    example they were 23 of 56 and decided the verdict."""
    import types

    import geopandas as gpd
    import pandas as pd
    from shapely.geometry import box

    from axqua import ground_truth
    from axqua.convergence import default_probes

    outline = tmp_path / "roi.gpkg"
    gpd.GeoDataFrame(geometry=[box(0, 0, 10, 10)], crs="EPSG:25832").to_file(outline)
    table = tmp_path / "ground-truth.xlsx"
    ground_truth.write_tidy({"hydraulics": pd.DataFrame(
        {"x": [5.0, 50.0, 2.0], "y": [5.0, 5.0, 8.0], "z": 0.0, "u": 1.0})}, table)
    cfg = types.SimpleNamespace(ground_truth_path=table, crs_epsg=25832,
                                geodata=types.SimpleNamespace(boundary=outline,
                                                              channel_centerline=None))
    assert default_probes(cfg).tolist() == [[5.0, 5.0], [2.0, 8.0]]


def _utm_strip(tmp_path):
    """A channel strip at UTM coordinates with 0.2 m short edges, written twice:
    as a double-precision geometry and as a single-precision result, the way
    TELEMAC writes one. The depth rises linearly across the strip."""
    x0, y0 = 759_500.0, 5_348_500.0
    xs = x0 + np.arange(0.0, 4.01, 1.0)
    ys = y0 + np.array([0.0, 0.2, 0.4])
    X, Y = np.meshgrid(xs, ys)
    x, y = X.ravel(), Y.ravel()
    nx = xs.size
    ikle = []
    for j in range(ys.size - 1):
        for i in range(nx - 1):
            a, b, c, d = j * nx + i, j * nx + i + 1, (j + 1) * nx + i + 1, (j + 1) * nx + i
            ikle += [[a + 1, b + 1, c + 1], [a + 1, c + 1, d + 1]]
    ikle = np.array(ikle)
    ipobo = np.zeros(x.size, dtype=int)
    depth = 1.0 + (y - y0)                                 # 1.0 .. 1.4 m
    geo = selafin.write_geometry(tmp_path / "geometry.slf", x, y, ikle, ipobo,
                                 bottom=np.zeros(x.size))
    res = selafin._write_selafin(
        tmp_path / "r2d.slf", x, y, ikle, ipobo,
        [("WATER DEPTH", "M", depth), ("VELOCITY U", "M/S", np.ones(x.size)),
         ("VELOCITY V", "M/S", np.zeros(x.size))],
        title="result", date=(2026, 11, 2, 0, 0, 0), double_precision=False)
    return geo, res, np.array([[x0 + 1.5, y0 + 0.13]])


def test_a_level_is_read_on_its_double_precision_geometry(tmp_path):
    # TELEMAC stores a result's coordinates in float32, which resolves 0.5 m at a
    # UTM northing: the 0.2 m edges collapse and the shortest edge reads 0.5 m
    geo, res, point = _utm_strip(tmp_path)
    data = selafin.read_slf(res)
    stored_edge, _, _ = convergence._geom_stats(data, point)
    edge, depth, _ = convergence._geom_stats(data, point, geo)
    assert stored_edge != pytest.approx(0.2, abs=0.01)
    assert edge == pytest.approx(0.2, abs=1e-6)
    assert depth == pytest.approx(1.13, abs=1e-6)
    qoi = convergence.extract_at_points(res, ["WATER DEPTH"], point, geometry=geo)
    assert qoi["WATER DEPTH"][0] == pytest.approx(1.13, abs=1e-6)


def test_a_geometry_of_another_mesh_is_not_used(tmp_path):
    geo, res, point = _utm_strip(tmp_path)
    data = selafin.read_slf(res)
    data = {**data, "x": np.append(data["x"], 0.0), "y": np.append(data["y"], 0.0)}
    x, _, _ = convergence.mesh_coordinates(data, geo)
    assert x is data["x"]


def test_the_report_has_a_figure_and_the_values_at_the_points(tmp_path):
    from openpyxl import load_workbook

    levels = [_level("coarse", 2.0, 0.42, 0.38), _level("medium", 1.5, 0.40, 0.37),
              _level("fine", 1.15, 0.41, 0.36)]
    report = build_report(levels, ["WATER DEPTH", "SCALAR VELOCITY"], 0.05,
                          np.zeros((6, 2)))
    convergence.write_study_report(report, tmp_path, "mesh-convergence", None)
    assert (tmp_path / "mesh-convergence.png").stat().st_size > 10_000
    sheet = load_workbook(tmp_path / "mesh-convergence.xlsx")["values at the points"]
    assert sheet.max_row == 1 + 6
    assert sheet.cell(row=2, column=4).value == pytest.approx(0.42)


def test_centerline_probes_stay_off_the_liquid_boundaries(tmp_path):
    # a probe on the inflow line reads one boundary node or another per mesh
    import types

    import geopandas as gpd
    from shapely.geometry import LineString

    from axqua.convergence import default_probes

    line = tmp_path / "centerline.gpkg"
    gpd.GeoDataFrame(geometry=[LineString([(0, 0), (100, 0)])],
                     crs="EPSG:25832").to_file(line)
    stale = tmp_path / "ground-truth.xlsx"
    stale.write_text("left by an earlier build")
    cfg = types.SimpleNamespace(
        ground_truth=types.SimpleNamespace(measurements=None, sources=[]),
        ground_truth_path=stale, crs_epsg=25832,
        geodata=types.SimpleNamespace(boundary=None, channel_centerline=line))
    probes = default_probes(cfg, n=4)
    assert probes[:, 0].tolist() == [12.5, 37.5, 62.5, 87.5]


def test_resume_reruns_a_level_of_another_turbulence_model(tmp_path):
    """A level folder of an older study that ran another closure is not reused."""
    import json
    from types import SimpleNamespace

    from axqua.convergence import _scan_completed, _slug

    cfg = SimpleNamespace(results_slf="r2d.slf", cas_file="steady2d.cas")
    d = tmp_path / _slug("baseline")
    d.mkdir()
    (d / "level.json").write_text(json.dumps({"channel_size": 1.5,
                                              "floodplain_size": 4.0}))
    (d / "r2d.slf").write_bytes(b"")
    (d / "steady2d.cas").write_text("/ TURBULENCE\nTURBULENCE MODEL : 6\n")
    levels = [("baseline", 1.5, 4.0)]
    assert _scan_completed(cfg, tmp_path, levels, turbulence_model=3) == {}
    assert _scan_completed(cfg, tmp_path, levels, turbulence_model=6) == {"baseline": d}
    assert _scan_completed(cfg, tmp_path, levels) == {"baseline": d}   # no model: sizes


def test_a_reused_level_is_averaged_over_the_end_of_its_run(tmp_path):
    """With k-epsilon the 2D flow oscillates at the inflow: a level is compared by its
    mean over the second half of the run, and the report shows the fluctuation."""
    import json
    import struct
    from types import SimpleNamespace

    from axqua.convergence import (LevelResult, _load_completed_level, build_report)
    from axqua.core import selafin

    def append(path, time, arrays):
        with open(path, "ab") as f:
            f.write(struct.pack(">i", 4) + struct.pack(">f", time) + struct.pack(">i", 4))
            for values in arrays:
                data = np.asarray(values, dtype=">f4").tobytes()
                f.write(struct.pack(">i", len(data)) + data + struct.pack(">i", len(data)))

    d = tmp_path / "baseline"
    d.mkdir()
    x = np.array([0.0, 2.0, 0.0, 2.0])
    y = np.array([0.0, 0.0, 2.0, 2.0])
    ikle = np.array([[1, 2, 4], [1, 4, 3]])
    res = selafin._write_selafin(
        d / "r2d.slf", x, y, ikle, np.zeros(4, dtype=int),
        [("WATER DEPTH", "M", np.full(4, 1.0)), ("VELOCITY U", "M/S", np.zeros(4)),
         ("VELOCITY V", "M/S", np.zeros(4))],
        title="result", date=(2026, 11, 3, 0, 0, 0), double_precision=False)
    for k, u in ((1, 0.2), (2, 1.0), (3, 1.4), (4, 0.6)):   # t = 100 .. 400 s
        append(res, 100.0 * k, [np.full(4, 1.0), np.full(4, u), np.zeros(4)])
    (d / "level.json").write_text(json.dumps(
        {"channel_size": 1.5, "floodplain_size": 4.0, "cell_size": 1.5,
         "runtime_s": 60.0}))
    cfg = SimpleNamespace(results_slf="r2d.slf", geometry_slf="geometry.slf")
    lv = _load_completed_level(cfg, d, "baseline", np.array([[1.0, 1.0]]),
                               ["WATER DEPTH", "SCALAR VELOCITY"], check_validity=False)
    assert lv.n_frames == 3                                  # t = 200, 300, 400 s
    assert abs(lv.qoi["SCALAR VELOCITY"][0] - 1.0) < 1e-6    # not the last 0.6
    assert abs(lv.fluctuation["SCALAR VELOCITY"] - np.sqrt(0.32 / 3)) < 1e-6
    coarse = LevelResult(label="coarse", cell_size=2.0, n_elem=2, n_nodes=4,
                         min_edge=2.0, dt=None, runtime_s=30.0,
                         qoi={"WATER DEPTH": np.array([1.0]),
                              "SCALAR VELOCITY": np.array([1.2])})
    rep = build_report([coarse, lv], ["WATER DEPTH", "SCALAR VELOCITY"], 0.05,
                       np.array([[1.0, 1.0]]))
    text = rep.format()
    assert "fluctuation in time" in text and "mean over the last 50%" in text
    assert rep.unsteady_quantities() == ["SCALAR VELOCITY"]    # 20 % change < 33 %


def test_the_flow_adaptation_length_of_the_inn_reach():
    # h / (2 c_f) with c_f = (0.41 / ln(12 h / ks))^2: 0.9 m deep over ks 0.155 m
    from axqua.convergence import flow_adaptation_length

    assert flow_adaptation_length(0.9, 0.155) == pytest.approx(48.2, abs=0.2)
    assert flow_adaptation_length(0.1, 0.5) == pytest.approx(0.1 / (2 * 0.05))


def _centerline_case(tmp_path, *, liquid=None, table=None):
    import types

    import geopandas as gpd
    from shapely.geometry import LineString

    line = tmp_path / "centerline.gpkg"
    gpd.GeoDataFrame(geometry=[LineString([(0, 0), (100, 0)])],
                     crs="EPSG:25832").to_file(line)
    return types.SimpleNamespace(
        ground_truth=(None if table else
                      types.SimpleNamespace(measurements=None, sources=[])),
        ground_truth_path=table, crs_epsg=25832,
        boundaries=types.SimpleNamespace(liquid_boundaries=liquid),
        geodata=types.SimpleNamespace(boundary=None, channel_centerline=line))


def test_centerline_probes_keep_their_distance_from_the_liquid_boundaries(tmp_path):
    """On the Inn KB15 reach a point 20 m below the inflow made three quarters of the
    velocity change between two meshes; the points now keep clear of both ends."""
    from axqua.convergence import default_probes

    cfg = _centerline_case(tmp_path)
    probes = default_probes(cfg, n=4, boundary_distance=20.0)
    assert probes[:, 0] == pytest.approx([27.5, 42.5, 57.5, 72.5])
    # a short reach keeps at least half of its line
    probes = default_probes(cfg, n=4, boundary_distance=40.0)
    assert probes[:, 0] == pytest.approx([31.25, 43.75, 56.25, 68.75])


def test_measurement_points_near_a_liquid_boundary_are_left_out(tmp_path):
    """Less than 15 mesh nodes from the inflow or outflow: not a probe (the user's rule
    of 2026-11-04, the same as in the calibration)."""
    import pandas as pd

    from axqua import ground_truth
    from axqua.convergence import default_probes
    from test_near_boundary import _strip

    model = _strip(tmp_path / "simulation")                  # 41 nodes, 1 m apart
    table = tmp_path / "ground-truth.xlsx"
    ground_truth.write_tidy({"hydraulics": pd.DataFrame(
        {"x": [3.0, 16.0, 20.0, 24.0, 38.0], "y": 1.0, "z": 0.0, "u": 1.0})}, table)
    cfg = _centerline_case(tmp_path, table=table)
    cfg.model_dir, cfg.geometry_slf, cfg.boundary_cli = model, "geometry.slf", \
        "boundaries.cli"
    probes = default_probes(cfg, n=4, boundary_distance=0.0)
    assert probes[:, 0].tolist() == [16.0, 20.0, 24.0]
    # too few left: the centerline takes over
    ground_truth.write_tidy({"hydraulics": pd.DataFrame(
        {"x": [3.0, 20.0, 38.0], "y": 1.0, "z": 0.0, "u": 1.0})}, table)
    probes = default_probes(cfg, n=4, boundary_distance=0.0)
    assert len(probes) == 4 and probes[:, 1].tolist() == [0.0] * 4


# -- runs that ended before the flow was steady (2026-12-20) ---------------------------


def _filling(label, ch, storing, tmp=None, duration=100.0):
    from axqua.convergence import _write_level_json

    level = LevelResult(label, ch, int(2000 / ch), int(1200 / ch), ch * 0.7, ch * 0.1, 50.0,
                        {"WATER DEPTH": np.array([1.0, 2.0]), "SCALAR VELOCITY": np.array([0.5, 0.8])},
                        storing=storing, duration=duration)
    if tmp is not None:
        tmp.mkdir(parents=True, exist_ok=True)
        (tmp / "r2d.slf").write_text("result")
        _write_level_json(tmp, level, ch, ch)
    return level


def test_the_storage_of_a_reach_is_a_trend_and_not_a_swing():
    from axqua.convergence import storing_share

    t = np.linspace(0, 300, 301)
    assert storing_share(t, np.full(301, 2.0), np.full(301, -1.8)) == pytest.approx(0.1)
    assert storing_share(t, np.full(301, 2.0), 2.0 + 0.2 * np.sin(2 * np.pi * t / 20)) < 0.01
    assert storing_share(t, np.full(301, 2.0), np.where(t < 150, 1.0, 2.0)) == pytest.approx(0.0, abs=1e-9)
    assert storing_share(t[:2], [2, 2], [2, 2]) is None


def test_meshes_that_agree_while_the_reach_fills_are_not_converged(tmp_path):
    """The first study of an OpenFOAM part ran 10 s per mesh, its reach gave off 9 to 15 % of the inflow at the end, and the report asked for finer meshes."""
    settled = [_filling("a", 2.0, 0.004), _filling("b", 1.5, 0.002), _filling("c", 1.0, None)]
    assert build_report(settled, convergence.DEFAULT_QUANTITIES, 0.05, np.zeros((2, 2))).converged
    levels = [_filling("a", 2.0, 0.004), _filling("b", 1.5, 0.12), _filling("c", 1.0, 0.03)]
    report = build_report(levels, convergence.DEFAULT_QUANTITIES, 0.05, np.zeros((2, 2)))
    assert not report.converged and [x.label for x in report.unsettled] == ["b", "c"]
    report.length_setting = "openfoam.end_time"
    text = report.format()
    assert "still filling" in text and "refine further" not in text
    assert "'b', the reach still stored or gave off 12.0% of the inflow" in text and "longer openfoam.end_time" in text
    assert report.recommendation()["converged"] is False
    import openpyxl

    cells = [c for row in openpyxl.load_workbook(report.to_xlsx(tmp_path / "r.xlsx")).active.iter_rows(values_only=True) for c in row]
    assert "NO RECOMMENDATION: the runs had not settled" in cells and not any("RECOMMENDATION: cell size" in str(c) for c in cells)


def test_no_finer_mesh_is_computed_for_runs_that_were_too_short(tmp_path, caplog):
    ran = []

    def simulate(label, ch, fp, probes, quantities):
        ran.append(label)
        return LevelResult(label, ch, 10, 10, ch, ch, 1.0, {q: np.array([1.0 + ch]) for q in quantities}, storing=0.1, duration=10.0)

    levels = [("a", 2.0, 2.0), ("b", 1.0, 1.0)]
    with caplog.at_level("WARNING"):
        report = run_mesh_convergence(SimpleNamespace(name="x"), discharge=1.0, levels=levels, simulate=simulate, probes=np.zeros((1, 2)),
                                      base_dir=tmp_path / "study", extend_ratio=1.3, auto_extend=True, check_validity=False, run_length=("openfoam.end_time", 10.0))
    assert ran == ["a", "b"] and not report.converged and "Set a longer openfoam.end_time" in caplog.text


def test_a_level_that_ended_early_is_run_again_over_a_longer_time(tmp_path):
    from axqua.convergence import _scan_completed

    cfg = SimpleNamespace(results_slf="r2d.slf")
    levels = [("settled", 2.0, 2.0), ("filling", 1.0, 1.0)]
    _filling("settled", 2.0, 0.001, tmp_path / "settled")
    _filling("filling", 1.0, 0.2, tmp_path / "filling")
    assert set(_scan_completed(cfg, tmp_path, levels, duration=100.0)) == {"settled", "filling"}       # nothing would change
    assert set(_scan_completed(cfg, tmp_path, levels, duration=400.0)) == {"settled"}
    assert set(_scan_completed(cfg, tmp_path, levels)) == {"settled", "filling"}

    # a level of an earlier study has no such record and gets it from its run
    path = tmp_path / "filling" / "level.json"
    path.write_text(json.dumps({k: v for k, v in json.loads(path.read_text()).items() if k not in ("storing", "duration")}))
    assert set(_scan_completed(cfg, tmp_path, levels, duration=400.0, balance=lambda folder: (0.2, 99.0))) == {"settled"}
    assert json.loads(path.read_text())["storing"] == 0.2


def test_a_lake_whose_eddies_still_develop_is_no_mesh_result(tmp_path):
    """The level at the outflow of a lake closes its discharge balance long before its flow has developed."""
    levels = [_filling("a", 2.0, 0.0), _filling("b", 1.5, 0.0), _filling("c", 1.0, 0.0)]
    for level, share in zip(levels, (0.02, 0.09, 0.03)):
        level.developing = share
    report = build_report(levels, convergence.DEFAULT_QUANTITIES, 0.05, np.zeros((2, 2)))
    assert not report.converged and [x.label for x in report.unsettled] == ["b"]
    text = report.format()
    assert "still changing" in text and "a run of twice the length would change the flow by 9.0%" in text
    report.to_xlsx(tmp_path / "r.xlsx")
    levels[1].developing = 0.03
    assert build_report(levels, convergence.DEFAULT_QUANTITIES, 0.05, np.zeros((2, 2))).converged


def _river(tmp_path):
    """The case template of a river with files of its own."""
    from axqua.config import load_config

    (tmp_path / "ks.csv").write_text("zone_id,ks\n1,0.05\n")
    (tmp_path / "dem.tif").write_bytes(b"terrain")
    case = tmp_path / "river.axq-case"
    case.write_text("project: {name: river, crs_epsg: 25832}\ngeodata: {dem_initial: dem.tif, roughness_table: ks.csv}\n"
                    "boundaries: {prescribed_flowrate: 50, prescribed_elevation: 400.0}\n")
    return load_config(case)


def test_a_finished_mesh_of_a_river_is_run_again_after_another_input(tmp_path, caplog):
    """The study is resumed after a change of the case: with another discharge, roughness or outflow level the finished meshes show another flow."""
    from axqua.convergence import _scan_completed, _slug, study_inputs

    cfg = _river(tmp_path)
    base, levels = tmp_path / "study", [("baseline", 2.0, 4.0), ("finer", 1.5, 3.0)]
    for label, ch, fp in levels:
        d = base / _slug(label)
        d.mkdir(parents=True)
        (d / "r2d.slf").write_bytes(b"")
        (d / "level.json").write_text(json.dumps({"channel_size": ch, "floodplain_size": fp, "storing": 0.0, "duration": 100.0,
                                                  "inputs": study_inputs(cfg, discharge=50.0)}))

    def finished(discharge=50.0):
        caplog.clear()
        return len(_scan_completed(cfg, base, levels, inputs=study_inputs(cfg, discharge=discharge)))

    assert finished() == 2 and not [r for r in caplog.records if r.levelname == "WARNING"]
    assert finished(80.0) == 0 and "other inputs (discharge)" in caplog.text
    cfg.boundaries.prescribed_elevation = 400.5
    assert finished() == 0 and "boundaries.prescribed_elevation" in caplog.text
    cfg.boundaries.prescribed_elevation = 400.0
    (tmp_path / "ks.csv").write_text("zone_id,ks\n1,0.08\n")
    assert finished() == 0 and "geodata.roughness_table" in caplog.text
    (tmp_path / "ks.csv").write_text("zone_id,ks\n1,0.05\n")
    # what does not change the steady flow, or is compared by itself, changes nothing here
    cfg.hydrodynamics.duration, cfg.hydrodynamics.graphic_printout_period, cfg.telemac.n_processors = 9000.0, 77, 3
    cfg.boundaries.prescribed_flowrate = 80.0                               # the study was asked for 50 all the same
    assert finished() == 2


def test_a_finished_mesh_of_an_older_study_is_kept_with_a_warning(tmp_path, caplog):
    from axqua.convergence import _scan_completed, study_inputs

    cfg = _river(tmp_path)
    d = tmp_path / "study" / "baseline"
    d.mkdir(parents=True)
    (d / "r2d.slf").write_bytes(b"")
    (d / "level.json").write_text(json.dumps({"channel_size": 2.0, "floodplain_size": 4.0, "storing": 0.0, "duration": 100.0}))
    levels = [("baseline", 2.0, 4.0)]
    assert set(_scan_completed(cfg, tmp_path / "study", levels, inputs=study_inputs(cfg, discharge=80.0))) == {"baseline"}
    assert "'baseline' of an earlier study did not record their inputs" in caplog.text and "delete their folders" in caplog.text


def test_the_study_of_a_river_records_the_inputs_of_its_runs(tmp_path, monkeypatch):
    """The TELEMAC route hands the inputs to the runs and to the comparison."""
    from axqua import convergence

    cfg = _river(tmp_path)
    seen = {}

    def simulator(cfg, discharge, **options):
        seen["runs"] = options["inputs"]
        raise RuntimeError("far enough")

    monkeypatch.setattr(convergence, "make_telemac_simulator", simulator)
    with pytest.raises(RuntimeError, match="far enough"):
        convergence.run_mesh_convergence(cfg, discharge=80.0, levels=[("baseline", 2.0, 4.0)], probes=np.zeros((1, 2)), base_dir=tmp_path / "study", check_validity=False)
    assert seen["runs"]["discharge"] == "80.0" and "geodata.dem_initial" in seen["runs"]
