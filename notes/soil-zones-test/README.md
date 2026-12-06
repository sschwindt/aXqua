# Soil-zone test on the agrohydrology example (2026-12-04, interrupted)

Three soil zones on the field of `cases/example-agrohydrology`, against the unchanged example:

| Zone | Where | Soil table |
| --- | --- | --- |
| 1 upper slope | south, high ground, 14,283 m² | sandy loam, Ks 5 mm/h, sand/silt/clay 65/25/10 % |
| 2 middle | east, toward the north edge, 31,151 m² | silt loam, Ks 0.61 mm/h (the example's soil), no sediment columns |
| 3 west arm | steep bank to the west, 10,376 m² | silty clay loam, Ks 0.3 mm/h, erodible 0.15 m, critical shear 1.2 N/m², Partheniades 5e-4, dry density 1450 kg/m³ |

The case file is the example's with `soil_table`/`soil_zones` pointing at these files and the block `morphodynamics` as `axqua hydrology sediment --soil zones --thickness 0.3` recommends it (`wizard.json`).

What already worked before the interruption: the checkup (one warning: Ks 0.61 of zone 2 is ten times below Rawls for a silt loam, the example's own value), the wizard (mixed model, classes for the area mean 30/53/17 %), the build (`gaia-start.slf`: zone 1 classes 0.35/0.65, zone 2 0.8/0.2, zone 3 0.9/0.1 with 0.15 m and its mud values; the unchanged example writes no start file), and GAIA read every variable of the start file ("MASS RETRIEVED FROM THE PREVIOUS SEDIMENTOLOGICAL FILE", concentration, TOCE and Partheniades "READ FROM PREVIOUS FILE"). Both runs were stopped at 29 of 480 simulated minutes for a shutdown.

Restart: `bash notes/soil-zones-test/rerun.sh` (about 45 min with 7 cores each), then `~/miniforge3/envs/axqua-env/bin/python notes/soil-zones-test/analyze.py` for the per-zone table and `run/soil-zones-test.png`.
