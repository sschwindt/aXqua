# The guided workflows (`axqua/workflows/`, `axqua workflow`)

Five workflows by the user's design of 2026-12-11 (I rivers, II rivers with hydraulic structures, III reservoirs and lakes, IV catchments, V ecohydraulics), implemented one after the other and released one by one. `Workflow.available` is whether it has phases; one without is listed as "not yet available" in the menu, in `axqua workflow list` and on `docs/workflows/index.rst`.

- `model.py`: `Workflow` > `Phase` > `Step` > `Action`, frozen. A phase that is a `goal` counts only where the user chose it. `Step.needs` names earlier steps only (pinned). A `before_data` step prepares a survey. `Step.jobs` are the kinds of jobs that do the step (pinned: every step with the action `tab` has them), for the state *running* in the plugin.
- `catalog.py`: the definition, data only. The texts are for the plugin: button and tab names between single asterisks, no reST.
- `advice.py`: `advise(cfg, key)`, the user's rule for a reach with structures: workflow I where the stretch is longer than 10 km or more than ten times as long as wide. Length and width follow from area and perimeter of the model outline (`length_and_width`, a ribbon of the same two numbers), so a winding reach counts along its course. Computed only by `axqua workflow start` (the geodata libraries take 0.8 s to load); the window keeps the note until the workflow is opened again.
- `state.py`: `TESTS` (`name -> predicate on the config`) recognizes finished steps by the files of the case; `evaluate` puts them together with the `Choices` of the user, which are the only thing stored (`<sim_dir>/workflow-<case file>.json`).

Rules that were found on real cases (KB15, example-isar, isar-heat):

- **The rough run before the survey is not the run of the surveyed flow.** Building and simulating again count only when the files are newer than *all* measurement files (`built-after-data`, `steady-after-data`); a missing measurement file makes them not done.
- A step without a test is done when the user says so, **or when a step that needs it is done**: whoever has simulated the surveyed flow has set its discharge.
- A case that names measurement files has measurements at hand, also where one of the files is missing; the next step is then to enter it, not to plan a survey.
- Only a step without a test can be marked as done; one with a test can be skipped.
- **Nothing can be measured** (`Workflow.plannable`, `Choices.no_data`, `Step.needs_data`): a structure that is only planned. The survey, the calibration and the validation are then not needed, and "after the survey" loses its meaning (`state.WITHOUT_DATA`). The roughness estimate stays, because it is then the roughness of the model. A case that names measurement files refuses the choice with that reason; in a stored choice the files win.
- Cell size and layers of the OpenFOAM model are on the page *Mesh configuration*, everything else of it on the page *OpenFOAM*: the step texts say so.

The package imports nothing heavy (pinned), because the plugin asks for the state often. A new workflow needs: its entry in `catalog.py`, its tests in `TESTS`, `docs/workflows/<key>.rst` with one heading and label per step, its line in `gui/sections.WINDOWS` and `MENU_ENTRIES`, `OUTLINE` and `HELP_LABELS` in `tests/test_docs_outline.py`, and a new copy for the plugin tests (`AXQUA_UPDATE_COPIES=1`).

## The roughness estimate (`axqua/roughness.py`, `axqua roughness`, the window *Bed roughness*)

Step `roughness` of the workflows: ks from one grain size in millimeters (the user's order), entered alike for all zones. Sources and checks are in the module docstring and on `usage/case-setup`. Three things to keep: **forms that the terrain model and mesh resolve add nothing** (longer than ten channel cells, so riffles and pools nearly never), because a 2D model computes their resistance already; the factor 4.5 for dm is derived from the three factors of López and Barragán, who give none for dm; and the range is symmetric (0.3 to 1.7), because the nominal value of a zone is the middle of its range. `tests/test_roughness_estimate.py` (`test_roughness.py` is about the roughness zones).
