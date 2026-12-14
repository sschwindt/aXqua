"""Suspended sediment at the inflow of a hydrograph run: the column SSC of the hydrograph table, its unit, the column of GAIA's suspended class in TELEMAC's liquid boundaries file, and the suspended sediment the water holds at the start. No solver is involved."""
from __future__ import annotations

import numpy as np
import pytest

from axqua import hydraulics, steering, unsteady
from axqua.core import errors
from test_heat import LINES
from test_unsteady import _cfg, _write_case_fixtures


@pytest.mark.parametrize("column, key, factor", [
    ("SSC [g/m3]", ("c", ""), 1e-3), ("SSC (mg/l)", ("c", ""), 1e-3),
    ("SSC_Hauterive [kg/m3]", ("c", "hauterive"), 1.0), ("concentration g/l", ("c", ""), 1.0),
    ("SSC", ("c", ""), None)])
def test_a_column_of_suspended_sediment_names_its_unit(column, key, factor):
    assert hydraulics._line_key(column) == key
    assert hydraulics.concentration_factor(column) == factor


def _cohesive_case(tmp_path, table: str):
    cfg = _cfg(tmp_path)
    _write_case_fixtures(cfg)
    m = cfg.morphodynamics
    m.enabled, m.bedload = True, False
    m.sediment_classes = [{"diameter": 2e-5, "density": 2650, "type": "CO"}]
    cfg.boundaries.inflow.write_text(table)
    return cfg


def test_the_sediment_of_the_inflow_reaches_gaia_in_its_unit(tmp_path):
    cfg = _cohesive_case(tmp_path, "time,Q,SSC [g/m3]\n2026-02-22 00:00,50,22\n"
                                   "2026-02-22 01:00,300,580\n2026-02-22 02:00,120,\n")
    setup = unsteady.build_unsteady_case(cfg)
    rows = setup.liquid_boundaries.read_text().splitlines()
    assert rows[1].split() == ["T", "Q(1)", "SL(2)", "TR(1,1)"]
    assert rows[2].split() == ["s", "m3/s", "m", "kg/m3"]
    # g/m3 to kg/m3; the missing value is interpolated in time
    assert [float(r.split()[-1]) for r in rows[3:]] == pytest.approx([0.022, 0.58, 0.58])
    gaia = setup.gaia_cas.read_text()
    assert "INITIAL SUSPENDED SEDIMENTS CONCENTRATION VALUES : 0.022" in gaia
    assert cfg.morphodynamics.tracer_names == ["COH SEDIMENT1"]
    # the concentration is a tracer of TELEMAC-2D, written to its results file
    printouts = next(line for line in setup.cas.read_text().splitlines()
                     if line.startswith("VARIABLES FOR GRAPHIC PRINTOUTS"))
    assert "T*" in printouts.split(":", 1)[1].strip(" '").split(",")


def test_a_cli_built_without_tracers_lets_the_sediment_in_and_out(tmp_path, caplog):
    """The case was built without GAIA (tracer code 2, a wall, in every row) and the hydrograph run reuses its .cli."""
    cfg = _cohesive_case(tmp_path, "time,Q,SSC [g/m3]\n2026-02-22 00:00,50,22\n"
                                   "2026-02-22 01:00,300,580\n")
    cli = cfg.model_path(cfg.boundary_cli)

    def codes():
        return [(row.split()[:3], row.split()[7], row.split("#")[1].strip())
                for row in cli.read_text().splitlines()]

    assert {c[1] for c in codes()} == {"2"}
    with caplog.at_level("WARNING", logger="axqua"):
        unsteady.build_unsteady_case(cfg)
    assert [(code, comment) for _, code, comment in codes()] == [
        ("5", "inflow"), ("5", "inflow"), ("2", ""), ("4", "outflow"), ("4", "outflow")]
    assert "built without tracers; 4 liquid row(s)" in caplog.text
    # the node numbers and the other columns stay; a second build changes nothing
    before = cli.read_text()
    assert [row.split()[11:13] for row in before.splitlines()][0] == ["1", "1"]
    caplog.clear()
    with caplog.at_level("WARNING", logger="axqua"):
        unsteady.build_unsteady_case(cfg)
    assert cli.read_text() == before and "built without tracers" not in caplog.text


def test_without_a_column_gaia_keeps_its_own_inflow(tmp_path, caplog):
    cfg = _cohesive_case(tmp_path, "t,Q\n0,40\n1,70\n")
    with caplog.at_level("WARNING", logger="axqua"):
        setup = unsteady.build_unsteady_case(cfg)
    # a cohesive class is in suspension without suspended_load
    assert "will transport no sediment" not in caplog.text
    assert setup.liquid_boundaries.read_text().splitlines()[1].split() == ["T", "Q(1)", "SL(2)"]
    assert "INITIAL SUSPENDED" not in setup.gaia_cas.read_text()


def test_a_concentration_without_a_unit_is_refused(tmp_path):
    cfg = _cohesive_case(tmp_path, "time,Q,SSC\n2026-02-22 00:00,50,22\n2026-02-22 01:00,300,580\n")
    with pytest.raises(ValueError, match=r"names no unit.*SSC \[g/m3\]"):
        unsteady.build_unsteady_case(cfg)


def test_the_column_is_read_only_where_gaia_carries_a_suspended_class(tmp_path):
    cfg = _cohesive_case(tmp_path, "time,Q,SSC [g/m3]\n2026-02-22 00:00,50,22\n"
                                   "2026-02-22 01:00,300,580\n")
    cfg.morphodynamics.enabled = False
    setup = unsteady.build_unsteady_case(cfg)
    assert "TR(" not in setup.liquid_boundaries.read_text()
    # sand alone, without suspended_load, carries nothing in suspension either
    cfg.morphodynamics.enabled = True
    cfg.morphodynamics.sediment_classes = [{"diameter": 0.001, "density": 2650}]
    setup = unsteady.build_unsteady_case(cfg)
    assert "TR(" not in setup.liquid_boundaries.read_text()
    # and TELEMAC-2D prints no tracer it does not have
    assert "T*" not in setup.cas.read_text()


def test_one_series_for_two_suspended_classes_is_not_yet_available(tmp_path):
    cfg = _cohesive_case(tmp_path, "time,Q,SSC [g/m3]\n2026-02-22 00:00,50,22\n"
                                   "2026-02-22 01:00,300,580\n")
    cfg.morphodynamics.sediment_classes.append({"diameter": 4e-6, "density": 2650,
                                                "type": "CO"})
    with pytest.raises(errors.ConfigError, match="not yet available"):
        unsteady.build_unsteady_case(cfg)


def test_every_inflow_line_has_its_sediment_after_the_temperature(tmp_path):
    cfg = _cfg(tmp_path)
    path = tmp_path / "q.csv"
    path.write_text("time,Q Rossens,Q Hauterive,T,SSC Rossens [mg/l],SSC Hauterive [mg/l]\n"
                    "2019-06-21 00:00,2.5,10,14,5,50\n2019-06-21 00:30,2.5,60,15,7,900\n")
    series = hydraulics.read_line_series(path, LINES, temperatures=True, concentrations=True)
    assert list(series.concentrations[3]) == pytest.approx([0.05, 0.9])
    out = steering.write_liquid_boundaries(cfg, LINES, series, lambda q: 373.0)
    text = out.read_text().splitlines()
    assert text[1].split() == ["T", "Q(1)", "SL(2)", "Q(3)", "TR(1,1)", "TR(3,1)",
                               "TR(1,2)", "TR(3,2)"]
    assert text[2].split()[-4:] == ["degC", "degC", "kg/m3", "kg/m3"]
    assert [float(v) for v in text[4].split()[-2:]] == [0.007, 0.9]
    # the water at the start holds the sediment of the inflow, weighted by its discharge
    assert unsteady._first_concentration(series) == pytest.approx((2.5 * 0.005 + 10 * 0.05) / 12.5)
    # a line without a column of its own and no column for all is named
    path.write_text("time,Q Rossens,Q Hauterive,SSC Rossens [mg/l]\n"
                    "2019-06-21 00:00,2.5,10,5\n2019-06-21 00:30,2.5,60,7\n")
    with pytest.raises(ValueError, match="no suspended sediment for Hauterive"):
        hydraulics.read_line_series(path, LINES, concentrations=True)
    assert np.isfinite(hydraulics.read_line_series(path, LINES).discharge).all()
