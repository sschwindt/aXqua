"""The soil zones of a hydrology case as GAIA's bed: the sediment columns of the soil table, the bed of every node and the file GAIA starts from.

The masses here are those GAIA itself computed from its keywords on the test catchment of aXqua (TELEMAC v9.1.1, 2026-12-04): a start file with them gave the same results as the keywords to the last digit, so a change of these numbers is a change of what GAIA computes.
"""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path

import numpy as np
import pytest
import yaml

from axqua.hydrology import bed, sediment, soil
from test_hydrology import X0, Y0, _catchment


def _morpho(**changes):
    """The block ``morphodynamics`` the wizard recommends for a loam: a cohesive class of 60 % and a sand of 40 %, 0.3 m."""
    from axqua.config import Morphodynamics

    settings = sediment.recommend(soil="texture", texture="loam").settings
    values = {k.split(".", 1)[1]: v for k, v in settings.items() if v is not None}
    values.update(changes)
    return Morphodynamics(**values)


def _block(**changes) -> bed.Block:
    """The bed of :func:`_morpho` as GAIA reads it from the steering file aXqua writes."""
    from types import SimpleNamespace

    from axqua.solvers.telemac import gaia_bed

    return gaia_bed.block(SimpleNamespace(morphodynamics=_morpho(**changes),
                                          geometry_slf="geometry.slf",
                                          boundary_cli="boundaries.cli"))


def _uniform(b: bed.Block, n: int = 3) -> bed.NodeBed:
    """Every one of *n* nodes with the bed of the block."""
    nothing = np.full(n, np.nan)
    return bed.NodeBed(fractions=np.tile(np.array(b.fractions)[:, None], (1, n)),
                       thickness=nothing.copy(), mud_erosion_shear=nothing.copy(),
                       partheniades=nothing.copy(), mud_concentration=nothing.copy(),
                       zone=np.ones(n, int), sealed=np.zeros(n, bool))


# --------------------------------------------------------------------------- #
# the soil table
# --------------------------------------------------------------------------- #


def test_the_soil_table_reads_the_sediment_of_each_zone(tmp_path):
    path = tmp_path / "soil.csv"
    path.write_text("zone_id,texture,theta_i,sand_pct,silt,clay,fraction_2,"
                    "erodible_depth_m,critical_shear,partheniades,dry_density\n"
                    "1,loam,0.2,,,,,,,,\n"
                    "2,clay loam,0.3,25,40,35,,0.2,1.5,0.002,1450\n"
                    "3,sandy loam,0.2,,,,0.7,0,,,\n")
    zones = soil.read_soil_table(path)
    assert not zones[1].sediment.given
    second = zones[2].sediment
    assert second.shares == pytest.approx((25.0, 40.0, 35.0))
    assert (second.layer_thickness, second.mud_erosion_shear, second.partheniades,
            second.mud_concentration) == (0.2, 1.5, 0.002, 1450.0)
    assert zones[3].sediment.fractions == (0.0, 0.7)        # an empty class has no share
    assert zones[3].sediment.layer_thickness == 0.0
    again = soil.read_soil_table(soil.write_soil_table(tmp_path / "again.csv", zones))
    assert {z: v.sediment for z, v in again.items()} == {
        z: v.sediment for z, v in zones.items()}


def test_a_row_ends_its_fractions_at_the_last_class_it_fills(tmp_path):
    """An empty fraction_3 column in a case of two classes (review of 2026-12-04: the tuple took the length of the widest row, and the build refused the zone)."""
    path = tmp_path / "soil.csv"
    path.write_text("zone_id,texture,fraction_1,fraction_2,fraction_3\n"
                    "1,loam,0.6,0.4,\n2,clay,0.2,0.3,0.5\n")
    zones = soil.read_soil_table(path)
    assert zones[1].sediment.fractions == (0.6, 0.4)
    assert bed.zone_bed(_block(), zones[1]).fractions == pytest.approx((0.6, 0.4))
    # a zero for a class the case does not have is no share either
    zero = soil.zone_soil(3, texture_name="loam",
                          sediment=soil.ZoneSediment(fractions=(0.6, 0.4, 0.0)))
    assert bed.zone_bed(_block(), zero).fractions == pytest.approx((0.6, 0.4))
    with pytest.raises(ValueError, match="fraction_3"):
        bed.zone_bed(_block(), zones[2])
    again = soil.read_soil_table(soil.write_soil_table(tmp_path / "again.csv", zones))
    assert again[1].sediment.fractions == (0.6, 0.4)


@pytest.mark.parametrize("row, word", [
    ("1,loam,30,50,,", "in part"),
    ("1,loam,-5,50,55,", "no composition"),
    ("1,loam,,,,1.4", "dry"),
])
def test_impossible_sediment_columns_do_not_stop_the_infiltration(tmp_path, row, word):
    """A table read for the infiltration reads whatever its sediment columns say (review of 2026-12-04: a dry_density in g/cm3 or a lone clay column made tables of 1.6.0 unreadable); sediment transport names them."""
    path = tmp_path / "soil.csv"
    path.write_text(f"zone_id,texture,sand,silt,clay,mud_concentration\n{row}\n")
    zone = soil.read_soil_table(path)[1]
    assert zone.ks_mm_h == pytest.approx(3.4)
    assert word in " ".join(zone.sediment.problems())


# --------------------------------------------------------------------------- #
# the bed of a zone
# --------------------------------------------------------------------------- #


def test_the_block_is_what_gaia_reads_from_its_steering_file():
    """The keywords aXqua writes, those of extra_keywords over them, GAIA's defaults for the rest (review of 2026-12-04: the start file read the fields alone and gave equal shares where GAIA gives 100 % of the first class)."""
    loam = _block()
    assert loam.kinds == ("CO", "NCO") and loam.fractions == pytest.approx((0.6, 0.4))
    assert (loam.thickness, loam.mud_concentration, loam.partheniades) == \
        ((0.3,), (1300.0,), (0.001,))
    assert loam.active and loam.active_layer == 10000.0 and loam.porosity == (0.4, 0.4)
    bare = _block(sediment_classes=[{"diameter": 2e-5, "type": "CO"},
                                    {"diameter": 1.5e-4, "type": "NCO"}],
                  layer_thickness=None, mud_concentration=None, mud_erosion_shear=None,
                  partheniades=None, bed_layers=2)
    assert bare.fractions == (1.0, 0.0)                     # CLASSES INITIAL FRACTION 1;0
    assert bare.thickness == (50.0, 50.0)                   # 100 m over the strata
    assert bare.mud_concentration == (50.0, 100.0)
    assert bare.mud_erosion_shear == (0.5, 1.0)
    extra = _block(active_layer_thickness=0.1, extra_keywords={
        "LAYERS INITIAL THICKNESS": "0.2", "LAYERS MUD CONCENTRATION": "1500",
        "ACTIVE LAYER THICKNESS": "0.05", "CLASSES INITIAL FRACTION": "0.3;0.7",
        "LAYERS NON COHESIVE BED POROSITY": "0.35"})
    assert extra.thickness == (0.2,) and extra.mud_concentration == (1500.0,)
    assert extra.active_layer == 0.05 and extra.fractions == (0.3, 0.7)
    assert extra.porosity == (0.35, 0.35)


def test_sand_goes_to_the_sand_and_silt_and_clay_to_the_cohesive_classes():
    loam = _block()
    assert bed.shares_to_fractions(loam, (40, 40, 20)) == (pytest.approx((0.6, 0.4)), ())
    assert bed.shares_to_fractions(loam, (25, 40, 35))[0] == pytest.approx((0.75, 0.25))
    # two sands share the sand of a zone as the block shares them
    two = _block(sediment_classes=[
        {"diameter": 2e-5, "density": 2650, "type": "CO", "fraction": 0.5},
        {"diameter": 1.5e-4, "density": 2650, "type": "NCO", "fraction": 0.3},
        {"diameter": 5e-4, "density": 2650, "type": "NCO", "fraction": 0.2}])
    assert bed.shares_to_fractions(two, (50, 30, 20))[0] == pytest.approx((0.5, 0.3, 0.2))
    # no cohesive class: the fines count as sand, and the note says so
    sand = _block(sediment_classes=[{"diameter": 2.5e-4, "density": 2650, "type": "NCO",
                                     "fraction": 1.0}])
    fractions, notes = bed.shares_to_fractions(sand, (40, 40, 20))
    assert fractions == pytest.approx((1.0,)) and "non-cohesive" in notes[0]


def test_a_zone_takes_its_columns_else_its_texture_else_the_block():
    b = _block()
    zone = soil.zone_soil(2, texture_name="clay loam", sediment=soil.ZoneSediment(
        layer_thickness=0.1, mud_concentration=1500))
    own = bed.zone_bed(b, zone)
    assert own.composition == "texture" and own.fractions == pytest.approx((0.67, 0.33))
    assert (own.thickness, own.mud_concentration, own.mud_erosion_shear) == \
        (0.1, 1500.0, None)                                  # None: the block's
    # a table of one zone is the soil of the block: its texture alone changes nothing
    assert bed.zone_bed(b, zone, textures=False).fractions == pytest.approx((0.6, 0.4))
    # sealed is sealed, whatever its row says (review of 2026-12-04)
    sealed = bed.zone_bed(b, soil.zone_soil(3, texture_name="sealed",
                                            sediment=soil.ZoneSediment(layer_thickness=0.3)))
    assert sealed.thickness == 0.0 and "sealed" in sealed.notes[0]
    given = bed.zone_bed(b, soil.zone_soil(4, sediment=soil.ZoneSediment(
        fractions=(1.0, 1.0)), ks_mm_h=1, suction_m=0.1, theta_s=0.4))
    assert given.composition == "fractions" and given.fractions == (0.5, 0.5)
    assert "scaled" in given.notes[0]
    with pytest.raises(ValueError, match="fraction_3"):
        bed.zone_bed(b, soil.zone_soil(5, texture_name="loam", sediment=soil.ZoneSediment(
            fractions=(0.2, 0.3, 0.5))))


# --------------------------------------------------------------------------- #
# the file GAIA starts from
# --------------------------------------------------------------------------- #


def test_the_masses_are_those_gaia_computes_from_its_keywords():
    """A loam of 0.3 m: GAIA put 195.924 kg/m2 of sand and 293.886 kg/m2 of mud into its active layer, and nothing into the stratum below (ACTIVE LAYER THICKNESS 10,000 m)."""
    from axqua.solvers.telemac import gaia_bed

    b = _block(mud_erosion_shear=0.2)
    own = _uniform(b)
    own.mud_erosion_shear[1], own.partheniades[1] = 0.7, 0.002      # one node has a zone with values of its own
    values = {name: v for name, _, v in gaia_bed.start_variables(b, own, np.zeros(3))}
    assert values["LAY1 MAS SAND1"] == pytest.approx(195.924, abs=5e-4)
    assert values["LAY1 MASS MUD1"] == pytest.approx(293.886, abs=5e-4)
    assert values["LAYER1  THICKNES"] == pytest.approx(0.3)
    assert not values["LAYER2  THICKNES"].any() and not values["LAY2 MAS SAND1"].any()
    assert values["LAYER1  CONC"][0] == 1300 and values["LAYER2  TOCEMU"][0] == 0.2
    assert values["LAYER1  PARTHE"][0] == 0.001
    assert values["LAYER2  TOCEMU"][1] == 0.7 and values["LAYER1  PARTHE"][1] == 0.002
    # GAIA matches its variables on 16 characters: these are its names
    assert set(values) == {
        "BOTTOM", "LAYER1  THICKNES", "LAYER2  THICKNES", "LAY1 SAND RAT1",
        "LAY2 SAND RAT1", "LAY1 RAT MUD1", "LAY2 RAT MUD1", "LAY1 MAS SAND1",
        "LAY2 MAS SAND1", "LAY1 MASS MUD1", "LAY2 MASS MUD1", "LAYER1  CONC",
        "LAYER2  CONC", "LAYER1  TOCEMU", "LAYER2  TOCEMU", "LAYER1  PARTHE",
        "LAYER2  PARTHE"}
    # without a zone of its own values GAIA takes them from its keywords, which a calibration can vary
    names = {name for name, _, _ in gaia_bed.start_variables(b, _uniform(b), np.zeros(3))}
    assert set(values) - names == {"LAYER1  TOCEMU", "LAYER2  TOCEMU", "LAYER1  PARTHE", "LAYER2  PARTHE"}


def test_a_thin_active_layer_is_filled_from_the_strata_as_gaia_fills_it():
    """Two strata of 0.15 m under an active layer of 0.05 m: GAIA's own start was 0.05/0.1/0.15 m."""
    from axqua.solvers.telemac import gaia_bed

    b = _block(layer_thickness=0.15, bed_layers=2, active_layer_thickness=0.05)
    values = {name: v[0] for name, _, v in gaia_bed.start_variables(b, _uniform(b),
                                                                     np.zeros(3))}
    assert [values[f"LAYER{j}  THICKNES"] for j in (1, 2, 3)] == \
        pytest.approx([0.05, 0.1, 0.15])
    assert [values[f"LAY{j} MAS SAND1"] for j in (1, 2, 3)] == \
        pytest.approx([32.654, 65.3081, 97.9621], abs=5e-4)
    assert [values[f"LAY{j} MASS MUD1"] for j in (1, 2, 3)] == \
        pytest.approx([48.981, 97.9621, 146.943], abs=5e-4)


def test_one_class_gives_gaia_its_thickness_and_shares_but_no_masses():
    from axqua.solvers.telemac import gaia_bed

    clay = _block(sediment_type="CO", bedload=False, sediment_classes=[
        {"diameter": 5e-6, "density": 2650, "type": "CO", "fraction": 1.0}])
    names = [name for name, _, _ in gaia_bed.start_variables(clay, _uniform(clay),
                                                             np.zeros(3))]
    assert names == ["BOTTOM", "LAYER1  THICKNES", "LAY1 RAT MUD1", "LAYER1  CONC"]


# --------------------------------------------------------------------------- #
# the build
# --------------------------------------------------------------------------- #


def _sediment(case: Path, *options: str) -> dict:
    """The answer of ``axqua hydrology sediment``, its settings written into the case file."""
    from axqua import cli

    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        assert cli.main(["hydrology", "sediment", str(case), *options, "--json"]) == 0
    answer = json.loads(buffer.getvalue())["data"]
    data = yaml.safe_load(case.read_text())
    for key, value in answer["settings"].items():
        block, name = key.split(".", 1)
        data.setdefault(block, {})
        if value is not None:
            data[block][name] = value
    case.write_text(yaml.safe_dump(data, sort_keys=False))
    return answer


def _zoned(root: Path, table: str, *, sealed: bool = False) -> Path:
    """The test catchment with a west and an east soil zone, the soil *table* and, with *sealed*, a sealed yard in the west."""
    import geopandas as gpd
    from shapely.geometry import box

    extra = "  soil_zones: user-sources/soil-zones.gpkg\n"
    if sealed:
        extra += "  sealed_surfaces: user-sources/sealed.gpkg\n"
    case = _catchment(root, extra=extra)
    src = root / "user-sources"
    gpd.GeoDataFrame({"Zone ID": [1, 2]}, geometry=[
        box(X0 - 1, Y0 - 1, X0 + 30, Y0 + 51), box(X0 + 30, Y0 - 1, X0 + 61, Y0 + 51)],
        crs="EPSG:25832").to_file(src / "soil-zones.gpkg")
    gpd.GeoDataFrame(geometry=[box(X0 + 5, Y0 + 30, X0 + 20, Y0 + 45)],
                     crs="EPSG:25832").to_file(src / "sealed.gpkg")
    (src / "soil.csv").write_text(table)
    return case


def test_the_build_gives_every_soil_zone_its_own_bed(tmp_path):
    from axqua.config import load_config
    from axqua.core.selafin import read_slf
    from axqua.solvers.telemac import gaia_bed, pipeline

    case = _zoned(tmp_path, "zone_id,texture,theta_i,mud_erosion_shear,layer_thickness,"
                            "mud_concentration\n1,loam,0.2,,,\n2,clay loam,0.3,2.0,0.1,1500\n",
                  sealed=True)
    _sediment(case, "--soil", "zones")
    cfg = load_config(case)
    pipeline.run(cfg, validate_env=False, log_to_file=False)
    model = Path(cfg.model_dir)
    gaia = (model / "gaia.cas").read_text()
    assert f"PREVIOUS SEDIMENTOLOGICAL COMPUTATION FILE : {gaia_bed.START_FILE}" in gaia
    assert "PREVIOUS SEDIMENTOLOGICAL COMPUTATION FILE FORMAT : 'SERAFIND'" in gaia
    start = read_slf(model / gaia_bed.START_FILE)
    geometry = read_slf(model / "geometry.slf")
    assert np.array_equal(start["x"], geometry["x"])                 # double precision
    assert np.array_equal(start["values"]["BOTTOM"], geometry["values"]["BOTTOM"])
    x, y = start["x"] - X0, start["y"] - Y0
    values = start["values"]
    yard = (x > 5) & (x < 20) & (y > 30) & (y < 45)
    west, east = (x < 29) & ~yard, x > 31
    assert yard.any() and not values["LAYER1  THICKNES"][yard].any()
    assert values["LAYER1  THICKNES"][west] == pytest.approx(0.3)
    assert values["LAYER1  THICKNES"][east] == pytest.approx(0.1)
    assert values["LAYER1  CONC"][east] == pytest.approx(1500)
    assert values["LAYER1  TOCEMU"][east] == pytest.approx(2.0)
    assert values["LAYER1  TOCEMU"][west] == pytest.approx(sediment.MUD_EROSION_SHEAR)
    mass = values["LAY1 MASS MUD1"] + values["LAY1 MAS SAND1"]
    assert not mass[yard].any()
    mud = values["LAY1 MASS MUD1"][~yard] / mass[~yard]
    assert mud[west[~yard]] == pytest.approx(0.6) and mud[east[~yard]] == pytest.approx(0.67)


def test_a_bed_the_keywords_describe_writes_no_start_file(tmp_path):
    """One zone without sediment columns: the keywords alone; a file of an earlier build is removed, since GAIA would not read it."""
    from axqua.config import load_config
    from axqua.solvers.telemac import gaia_bed, pipeline

    case = _catchment(tmp_path)
    _sediment(case, "--soil", "texture", "--texture", "silt loam")
    cfg = load_config(case)
    stale = Path(cfg.model_dir) / gaia_bed.START_FILE
    stale.parent.mkdir(parents=True, exist_ok=True)
    stale.write_text("an earlier build")
    pipeline.run(cfg, validate_env=False, log_to_file=False)
    assert not stale.exists()
    assert "PREVIOUS SEDIMENTOLOGICAL" not in (Path(cfg.model_dir) / "gaia.cas").read_text()


# --------------------------------------------------------------------------- #
# the recommendation and the checkup
# --------------------------------------------------------------------------- #


def test_the_wizard_sets_up_the_classes_for_the_soil_zones(tmp_path):
    from axqua.config import load_config

    case = _zoned(tmp_path, "zone_id,texture,theta_i\n1,sand,0.1\n2,clay,0.3\n")
    answer = _sediment(case, "--soil", "zones")
    s = answer["settings"]
    # a sand beside a clay: both kinds, so that each zone keeps what it is made of
    assert answer["model"] == "mixed"
    assert [c["type"] for c in s["morphodynamics.sediment_classes"]] == ["CO", "NCO"]
    assert s["morphodynamics.soil"] == sediment.ZONES_SOIL
    # the mean of the zones weighted by area (two halves): sand (92 + 20) / 2
    assert answer["shares"]["sand"] == pytest.approx(56.0, abs=0.5)
    assert "soil zones" in answer["reasons"][0] and "different rules" in answer["reasons"][1]
    # without a texture, the zones of the case are its soil
    cfg = load_config(case)
    assert sediment.recommend_for_case(cfg, slope=0.01).settings[
        "morphodynamics.soil"] == sediment.ZONES_SOIL
    # another soil chosen: the build still gives each zone its shares, and the answer says so
    other = sediment.recommend_for_case(cfg, slope=0.01, soil="sand")
    assert any("--soil zones" in w for w in other.warnings)


def test_soil_zones_alike_keep_one_kind_of_class(tmp_path):
    case = _zoned(tmp_path, "zone_id,texture,theta_i\n1,sand,0.1\n2,loamy sand,0.1\n3,sealed,\n")
    answer = _sediment(case, "--soil", "zones")
    assert answer["model"] == "sand"
    assert len(answer["settings"]["morphodynamics.sediment_classes"]) == 1


def test_the_soil_zones_need_a_case_with_zones(tmp_path):
    from axqua.config import load_config

    with pytest.raises(ValueError, match="soil"):
        sediment.recommend_for_case(load_config(_catchment(tmp_path)), slope=0.01,
                                    soil="zones")


def test_the_checkup_names_a_zone_the_classes_cannot_describe(tmp_path):
    from axqua.config import load_config
    from axqua.hydrology.checks import run_checks

    case = _zoned(tmp_path, "zone_id,texture,theta_i\n1,sand,0.1\n2,clay,0.3\n")
    _sediment(case, "--soil", "sand")                        # one sand class for both
    codes = {f.code: f for f in run_checks(load_config(case))}
    assert "zone 2" in codes["axqua.hydrology.soil_sediment_classes"].message
    _sediment(case, "--soil", "zones")
    assert "axqua.hydrology.soil_sediment_classes" not in {
        f.code for f in run_checks(load_config(case))}
    (tmp_path / "user-sources" / "soil.csv").write_text(
        "zone_id,texture,theta_i,fraction_1,fraction_2,fraction_3\n"
        "1,sand,0.1,0.2,0.3,0.5\n2,clay,0.3,,,\n")
    assert "axqua.hydrology.soil_sediment_invalid" in {
        f.code for f in run_checks(load_config(case))}
    data = yaml.safe_load(case.read_text())
    data["morphodynamics"] = {"enabled": False}
    case.write_text(yaml.safe_dump(data, sort_keys=False))
    assert "axqua.hydrology.soil_sediment_unused" in {
        f.code for f in run_checks(load_config(case))}
    # a column the build cannot use is named with sediment transport on
    (tmp_path / "user-sources" / "soil.csv").write_text(
        "zone_id,texture,theta_i,dry_density\n1,sand,0.1,1.4\n2,clay,0.3,\n")
    _sediment(case, "--soil", "zones")
    found = {f.code: f for f in run_checks(load_config(case))}
    assert "zone 1" in found["axqua.hydrology.soil_sediment_invalid"].message
    assert "axqua.hydrology.soil_invalid" not in found         # the infiltration reads it


def test_sealed_surfaces_hold_their_soil_without_a_soil_table(tmp_path):
    """infiltration: none, neither table nor texture, a sealed yard (review of 2026-12-04: no start file was written, and GAIA eroded the yard)."""
    from axqua.config import load_config
    from axqua.core.selafin import read_slf
    from axqua.solvers.telemac import gaia_bed, pipeline

    case = _zoned(tmp_path, "zone_id,texture\n1,loam\n", sealed=True)
    _sediment(case, "--soil", "texture", "--texture", "loam")
    data = yaml.safe_load(case.read_text())
    for key in ("soil_table", "soil_zones"):
        data["hydrology"].pop(key, None)
    data["hydrology"]["infiltration"] = "none"
    case.write_text(yaml.safe_dump(data, sort_keys=False))
    cfg = load_config(case)
    pipeline.run(cfg, validate_env=False, log_to_file=False)
    start = read_slf(Path(cfg.model_dir) / gaia_bed.START_FILE)
    x, y = start["x"] - X0, start["y"] - Y0
    yard = (x > 5) & (x < 20) & (y > 30) & (y < 45)
    thickness = start["values"]["LAYER1  THICKNES"]
    assert yard.any() and not thickness[yard].any()
    assert thickness[~yard] == pytest.approx(0.3)


def test_the_recommendation_falls_back_to_the_texture_where_the_zones_cannot_be_read(tmp_path):
    """A zone layer with an id the table lacks: the recommendation without a texture answers for the texture of the case, as before 1.6.1; --soil zones names the problem."""
    from axqua.config import load_config

    case = _zoned(tmp_path, "zone_id,texture,theta_i\n1,sand,0.1\n3,clay,0.3\n")
    cfg = load_config(case)
    answer = sediment.recommend_for_case(cfg, slope=0.01)
    assert answer.settings["morphodynamics.soil"] == "texture loam"
    with pytest.raises(ValueError, match="not in the soil table"):
        sediment.recommend_for_case(cfg, slope=0.01, soil="zones")


def test_several_zones_without_their_polygons_are_not_offered(tmp_path):
    """The build cannot tell the nodes their zone, so the wizard does not offer the zones and --soil zones says why (review of 2026-12-04)."""
    from axqua import hydrologycli
    from axqua.config import load_config

    case = _catchment(tmp_path)
    (tmp_path / "user-sources" / "soil.csv").write_text(
        "zone_id,texture,theta_i\n1,sand,0.1\n2,clay,0.3\n")
    cfg = load_config(case)
    assert hydrologycli._soil_zone_count(cfg) == 0
    with pytest.raises(ValueError, match="soil_zones is not set"):
        sediment.recommend_for_case(cfg, slope=0.01, soil="zones")


def test_zones_given_as_class_fractions_are_not_called_unknown(tmp_path):
    case = _zoned(tmp_path, "zone_id,texture,theta_i,fraction_1,fraction_2\n"
                            "1,sand,0.1,,\n2,clay,0.3,0.3,0.7\n")
    answer = _sediment(case, "--soil", "zones")
    assert not any("shares of the block" in w for w in answer["warnings"])
    assert any("fraction_1" in w and "2" in w for w in answer["warnings"])
