# Water temperature (`axqua/heat/`, TELEMAC-2D, unsteady river runs)

Started on 2026-12-01 on the branch `heat` (the user: "I want to add heat to aXqua"), with the Isar data of March 2025 (30 loggers) as the first case and the Sarine (Rossens to Maigrauge) as the goal. Before that there was data preparation only (`compile_water_temperature_gpkg.py`, `compile_waterT_trimmed_gpkg.py` in `cases/isar-2025` of tag `v0.2.0`, no longer tracked); no heat transport existed in any version.

**What it is.** The temperature is the tracer of WAQTEL's thermal process (`WATER QUALITY PROCESS : 11`). TELEMAC's own `calcs2d_thermic.f` has neither shade nor a bed, so `solvers/telemac/heat.py` generates a routine of that name: solar radiation (direct with a horizon per node, diffuse with the sky view factor), longwave radiation, latent and sensible heat (wind function of Shuttleworth 1993), one sediment layer (Zhang and Johnson 2016, as in Dorthe, Pfister and Lane 2025, doi 10.1029/2024WR038860). `heat/fluxes.py` is the reference; the routine is line for line `fluxes.step`.

**Verified in TELEMAC v9.1.1 (2026-12-01, closed basin of 144 nodes, two days, a horizon of its own per node):** water within 0.16 mK and bed within 0.06 mK of the Python reference, for depths of 0.3 m and 2 cm, serial and on four processors; the energy of each term within 4e-6 (sensible heat of the 0.3 m basin 1.7e-3, because it sums to nearly zero).

**Traps, each found by running it:**
- The WAQTEL steering file must name `GEOMETRY FILE` and `BOUNDARY CONDITIONS FILE`, or PARTEL stops a parallel run ("FILE DOES NOT EXIST: 4").
- Inflow nodes need the tracer code 5 in the `.cli` (`boundary.write_cli`), outflow nodes 4.
- The tracer scheme (NERD, 13/14) adds the source as it is (`F = F + DT*SM`), so the source is divided by the NEW depth `H`, not by `HPROP`.
- **NERD treats negative rain as evaporation that leaves the tracer behind.** The withdrawal of `gain_lose` and `drying` is negative rain: on the Isar example, half an hour heated draining nodes to 1005 deg C. The routine takes the concentration back (`PLUIE*T/H`, `PLUIE < 0`); this is written for NERD, so the steering file names the scheme (14).
- The preprocessing writes no `unsteady2d.cas` of a heat run (it has no weather forcing yet); the `unsteady` job writes it. Since 2026-12-01 that job writes the case of every 2D run from the steady result before it starts (before, it ran the file of the preprocessing: from the dry start, into `r2d.slf`).
- The synthesized outflow rating has one point, at the steady discharge; `unsteady._synthesize_rating` computes one over the range of the hydrograph.

**The hydrograph table** (`hydraulics.read_line_series`): one discharge and one temperature column per inflow line, by the column `Name` of the liquid-boundary layer or by TELEMAC's number (`Q Hauterive`, `T(3)`). Also without heat: before, one hydrograph was split over all inflow lines in fixed proportions, which no hydropeaking reach can be simulated with.

**Not done:** GAIA and heat together, finite volumes, TELEMAC-3D, a temperature in the hotstart (the run starts from one value), temperature as a calibration target, a documentation page and its translations, precipitation, ice, riparian trees that change with the season. Grid north is taken for true north in the horizons.
