# Water temperature in aXqua: what is still open (state of 2026-12-04)

The heat work has landed on `main`. What holds is in `src/axqua/heat/CLAUDE.md`, including what the Isar side arms showed (2026-12-02 to 04). This file keeps only the open items; delete it when they are done. Rules: commit and push only when the user asks; documentation in American English, without em dash and without hard-wrapped lines.

## Release 1.6.0, committed and not pushed

- On `main`, ahead of `origin/main`:
  - `b5963cf1`: the water temperature in the case settings.
  - `0de82f6b`: HydroBayesCal >= 1.16.0.
  - `4efd8384`: aXqua 1.6.0 (version in the four places, changelog in `qgis_plugin/axqua/metadata.txt`).
  - The commit of the heat notes.
- **Pushing releases 1.6.0 to GitHub and PyPI** through `auto-release`, and PyPI never takes a version twice. Push only on the user's word, then watch `tests`, `auto-release` and `release` (see the `release` skill).
- Checked before:
  - Library suite green (`axqua-env`'s editable install refreshed with `pip install --no-deps -e .`).
  - Docs build `-W` clean; `scripts/build_plugin_zip.py --check` ok.
  - Plugin suite under the system `python3` (`QT_QPA_PLATFORM=offscreen PYTHONPATH=src python3 -m pytest qgis_plugin/tests`): 3 local failures in result loading, from the dataset statistics of the local QGIS. They fail without the changes too, and CI passed them.

## The Isar side arms

Open. See the paragraph in `src/axqua/heat/CLAUDE.md`. Next step, the user's choice:
- Field data: a logger in the bar groundwater or where the water comes up, the water depth at S13/S26/S27, a radiation sensor at the reach.
- Or calibrate with the main channel and the side-arm means and minima, and state the rest as model error.

## The local Isar heat case (`cases/isar-heat/`, never committed)

- `isar-heat.axq-case`: 2025-03-18, 00:00 to 20:00 CET.
  - Inflow from `user-sources/heat/inflow-18b.csv`: the right-bank temperature is from the lower sensor of S15 only, because the upper one reads up to 3.5 degC too high by day.
  - Discharge 1.6 + 0.8 m3/s, constant.
- `isar-heat-2025-02-19.axq-case` and `isar-heat-2025-03-19.axq-case`, with `axqua-case/scenarios/2025-02-19/` and `2025-03-19/`: the other two situations, for a validation in another period.
- `axqua-case/calibration-validation/heat/`: the calibration of 2026-12-03 with HydroBayesCal 1.16.0 (wind factor 1.95, returning water 8.42 degC).
- `axqua-case/simulation/r2d-unsteady.slf` and `axqua-case/postprocessing/water-temperature/`: the run with those values.
- **Do not use** the numbers of the first Isar run (MAE 0.44 against 0.56 degC): its inflow was up to 1.6 degC too warm on the right bank.
