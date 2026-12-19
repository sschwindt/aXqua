# The QGIS plugin (`qgis_plugin/axqua/`)

A GPL-2.0-or-later QGIS 3.44+/4.x plugin (aXqua itself stays BSD-3-Clause, which is
GPL-compatible). **It never imports `axqua`**: QGIS ships its own Python and aXqua
needs gmsh, rasterio, geopandas and a solver environment, so the boundary is a subprocess
and a JSON document and either side can be reinstalled alone. A test asserts this by
reading the source.

`compat.py` is the *only* module that knows QGIS 3.44 and QGIS 4 apart. QGIS 4.0 is
released and **Qt6-only**; compatibility is declared with `qgisMaximumVersion=4.99` and the
old `supportsQt6` flag was removed from core and is ignored. So: `qgis.PyQt` imports only,
`exec()` not `exec_()`, `QRegularExpression` not `QRegExp`, enums resolved **by name**
(`enum_value(Qt, "MatchFlag.MatchExactly", "MatchExactly")`) rather than branched on a
version, and **no `.qrc`/`pyrcc`** - a compiled resource module is built against one Qt
major version and is the most common reason a plugin loads on one QGIS and not the other.

**The tabs are fixed** (`gui/sections.py`, pure data): Configuration, Case Setup,
Preprocessing, Simulations [Baseline (Telemac) | OpenFOAM | Mesh convergence |
Morphodynamics | Hydrology], Calibration & validation, Postprocessing [QGIS | ParaView | VisIt],
Batch-processing - the user's corrections of 2026-10-16 merged the former tabs Hydraulic
simulation, Mesh convergence and Morphodynamic simulation into *Simulations* (key
`hydraulics`, kept so that labels and placements did not move) and renamed its TELEMAC
sub-tab *Baseline (Telemac)*; pinned by `test_the_tabs_are_the_prescribed_ones_in_their_order`.
A sub-tab with `choose_solver` (Mesh convergence, Morphodynamics) is a
`section_pages.SolverChoicePage`: a combo box *Simulation program* (TELEMAC/OpenFOAM)
filters the boxes to one solver, with an empty text per solver (`dock.EMPTY` keyed
`(section, sub, solver)`). A sub-tab may name a docs page of its own (`SubSection.page`),
so Help on *Mesh convergence* still opens `usage/mesh-convergence`. **What a tab offers
still comes from `axqua case-status --json`**: `sections.placement` only says *where* a
capability is shown, as a box (`section_pages.SectionPage` wrapping the unchanged
`CapabilityTab`); `n/a` hides a box (OpenFOAM has no depth-averaged mode - a category
error, not a gap), `no` shows it disabled *with the reason*, and the buttons enable from
`configured`/`built`/`run`. A capability nobody has placed is shown under Simulations in the
sub-tab of its solver, so adding a capability to aXqua still surfaces with no plugin
change. The OpenFOAM mesh study is the kind `openfoam-mesh-convergence`
(`capability_tabs.BY_SOLVER`, options `n_processors`, `auto_extend`, `pre_run`). The build of
the 2D model has the Preprocessing tab to itself (its button is hidden in the Steady 2D box),
with the capability matrix as the "checkup" table. **The job list is below the tabs**, not
one of them: a job is submitted on one tab and its result is used on another.

**No project file any more** (the user, 2026-10-16: "a project is a case"). The Case Setup
tab has the boxes *Cases* (New, Add, Example, Remove from list; the list) and *Case
settings* (the active case, *Open case settings...*, Check, Open folder, Refresh). The list
of cases and the active one live in QSettings (`core/project.SETTINGS_KEY`,
`as_settings`/`from_settings`), written by `AxquaDock._remember_cases` on every change;
*Add case...* still accepts a `.axqua-prj`/`.hydromate-prj` and adds its cases
(`import_cases`). The project's `profile`/`job_root`/`launcher` overrides are gone: the
computer profile carries the job root and the launcher, so `submit` and `list` no longer
pass them. Plugin tests never touch the settings file of the test QGIS (an autouse
fixture stubs `_stored_cases` and `_remember_cases`; the test QgsApplication writes
`~/.local/share/profiles/default/Unknown Organization.ini`, not a real QGIS profile).

**Help opens the docs at the section of the tab that is showing** (`gui/help.py`): a copy built on this computer when `axqua docs --json` names one the default browser can read (the user's decision of 2026-10-18), else the published `https://axqua.eu/`; in English by default, in `de/` or `fr/` when *aXqua > Settings* chooses German or French or the language of QGIS (`help.SETTINGS_KEY`, since 2026-11-06; see the Windows paragraph below). The answer of `axqua docs` is asked once per session, in the background and through the client of the panel (`help.ask`, called when the axqua program has answered the runner check; `open_settings` forgets the answer, so a new program is asked again; an answer still on its way from the old program is dropped by a generation count, and a question on its way is not asked twice while its task is in `tasks._IN_FLIGHT`; the task has no owner, so closing the panel does not drop the answer, and a question cancelled in the task bar is asked again); `help.location()` runs nothing, and until the answer is there Help opens the published docs. Review of 2026-10-18: Help had built a `RunnerClient()` of its own, which ignored the program of the plugin settings, and ran it on the thread of the window. The case settings' Help goes through `help.base()` too (it named the published English docs). `configure()` is for tests; `qgis_plugin/tests/conftest.py` presets the published English docs so that no test runs the computer's aXqua. A local address with a `#label` is opened through `_help/open.html` beside the copy, because `xdg-open` and Chromium drop the fragment of a file URL. Each section and sub-section names its page and `help-...` label, and a test reads the `.rst` files to assert every label is on its page. **No copy of the docs is built into the archive**: `scripts/build_plugin_zip.py` lost `build_help`, `--help-only` and `--no-help`, a leftover `help/` folder in a linked plugin folder is left out of the archive, and the `plugin_help` tag of `docs/conf.py` is gone. **Clean Up** sits left of Help in the corner widget of the tabs (`gui/cleanup_dialog.py`, `dock.open_cleanup`): one case at a time, the categories of `axqua cleanup <case> --json` as a check tree with the space each frees, the safe categories ticked and the time steps of results not, a choice of how many time steps a result keeps (`saving()` recomputes from `frames`/`header_bytes`/`frame_bytes`), a confirmation, and `cleanup --remove <ids> --keep ...` in a background task; a case with a job that is not terminal shows the reason and disables *Remove selected*. A listing is shown only for the case still chosen when it arrives, and *Remove selected* acts on the case the tree shows (`listed`): a late listing of another case had replaced the tree, and its identifiers, paths relative to that case, were sent for the case chosen (review of 2026-10-18). What the library holds back because a run may still use it (`in_use`) is named in the status line. Its Help target is `sections.WINDOWS["cleanup"]` (`troubleshooting/tips-logfiles#help-cleanup`).

**Findings and triangles** (`gui/findings.py`): what `axqua profile check` returns, shown
as an orange (warning) or dark-red (error) triangle at the row whose dotted key equals the
finding's `subject`, on the tab title (`dock.mark`), and in a list. A click opens the
message, its remedy and a button into `troubleshooting/{warnings,errors}.html#<code>`;
`tests/test_profile.py` asserts every code the check can emit has that anchor. **Findings
never disable anything**: the profile editor (`gui/profile_editor.py`) saves whatever its
rows say and *then* shows the check. Its buttons are the three the instructions name -
Save (write, check, stay open), Cancel (discard since the last save), Exit (ask if
unsaved) - and `values()` starts from the loaded dictionary, so an entry without a row
(`solvers.telemac.overrides`) survives a save. The editor talks to `axqua profile
show|detect|write|check|locate --json`; the plugin still never imports `axqua`.
**A program has two rows: its installation folder and, below it, the file aXqua runs.**
Selecting the folder is enough: the editor asks `profile locate` and fills the row below
(`LOCATED`), once per folder, so that a row nobody changed never replaces what the row
below says. What `profile show` adds for display (`path`, `programs`) is stripped before
the editor keeps the profile (`NOT_IN_THE_FILE`); written back, it would end up in the
file as an entry nobody knows. The Configuration tab and the ParaView/VisIt pages read
the program from `programs`, which is the entry of the profile or the file found in its
folder. On a computer whose profile cannot be read, *Create profile...* says before
anything is saved that the file is kept (`UNREADABLE`), and the editor names the `.bak`
file afterwards.

**The case settings** (`gui/case_editor.py`, window title "Case settings: <file>")
build their pages from `axqua schema --json`: `pages` (from `core/schema_meta.PAGES`:
Project settings, Geodata, Liquid boundaries, Initial conditions, Mesh configuration, Wall
roughness, Hydraulic simulation, Morphodynamic simulation, TELEMAC, OpenFOAM, Calibration
and validation, Post-processing), each page with frames (`{title, info, keys}`); an older
aXqua that sends only `sections` gets one page per block, which the original tests still
exercise. The frames merge what the user asked merged: gain_lose on Liquid boundaries,
drying on Initial conditions (with an info button, `DRYING_INFO`), the `# ---- mesh ----`
group of the openfoam dataclass as *OpenFOAM lattice* on Mesh configuration
(`schema_meta._groups` reads the headings of the dataclass source), structures and
surfaces on OpenFOAM, ground_truth as *Measurements* on Calibration and validation. A
frame's non-essential fields are behind its own *Add setting...* (`_adders` keyed by frame
id: the page key, or `page:frame title`). A curated setting is essential unless its entry
says `advanced=True` (`schema_meta._c`): then it has its label and unit but is offered
under *Add setting...* (since 2026-12-04, for the water temperature: the user's order to
make it "well available" in the GUI). **The water temperature** is on Hydraulic simulation
in four frames (the `# ---- ... ----` groups of `config.Heat`); its clocks are essential,
the material constants advanced, and `schema_meta.DISABLED_WHEN` grays out the whole
temperature while `heat.enabled` is off, the bed layer without `heat.bed_exchange`, and
the constant or the river-mean groundwater by `heat.groundwater_from_river`. Pinned by
`test_the_water_temperature_is_on_the_page_of_the_hydraulic_simulation`
(`tests/test_plugin_qgis.py`), which builds the editor from the library's real schema. **Required entries are bold aXqua purple**
(`gui/style.py`, `#2e014b`, `mark_required`): `required` (minimal case) and `required_when`
(conditions `{key, in}` evaluated against the live rows with defaults for unset ones, or
`{block}` = the page switch) come from the schema, are re-evaluated on every widget change
(`changed` -> `update_required`), mark the page in the list while one is empty, and are
reported as `axqua.config.incomplete` findings on Save unless aXqua's own check names the
subject. **Switches** (`SWITCHES`: telemac, openfoam, calibration) are a check box at the top
of a page; off grays out the block's rows wherever they are (the lattice on the mesh page
too) and drops the block from `values()`, on seeds the entry the schema names (an empty block
is never written). **The measurement table** (`MeasurementTable`) replaces the YAML rows of
`ground_truth.sources` and `calibration.validation`: one row per file, *Use for* calibration
or validation, a situation name and its discharge for validation; keys of a situation the
table does not show (inflows, prescribed_elevation, duration) are kept; untouched it returns
its input exactly. A source without `kind` is a FlowTracker source (the loader's default) and
stays without one; the *File* and *Positions* cells are read back; the discharge is one per
situation, so editing it in one row sets it in the other rows of that situation, and one row
with a discharge is enough (found by the review of 2026-10-17). A row that moves out of a situation other rows stay in, by its role, by `set_role` or by a name typed in, leaves the discharge behind with them (`entry["joined"]`, the situation its discharge is of); a row alone in its situation renames it and keeps the discharge, so a first name typed over the default and a misspelling corrected row by row lose nothing (review of 2026-10-18); a file of the calibration keeps none. A `multichoice` kind is a row of check boxes (postproc lists). **A row that
was not touched is written back exactly as it was read** - only a row whose text changed is
converted (`Row.value`); `Row.peek` reads without recording an error. A list that does not
parse keeps its previous content and gets a finding. Findings from `axqua check` land on the
row whose key is the `subject`, on the page in the list, and in the bottom list; a finding for
a setting without a row adds the row. Both editors share `editor_base.EditorDialog` (Save /
Cancel / Exit); the case settings add *Help* at the bottom left (the docs label of the page).
`axqua case write` keeps `<name>.bak` once, because writing goes through the data and loses
hand-written comments - the header says so.

**The installation wizards** (`gui/install_wizard.py`) are one window with three **tabs** - Settings, Check, Installation - that can be visited in any order (the user's order of 2026-10-16; they were pages of a stacked widget), with *Back*/*Next* walking through them; opening the Check tab with settings other than those of the plan shown checks again. They decide nothing themselves: the form is a small table (`FIELDS`), the Check tab shows what `axqua install plan` answers, and the Installation tab polls `axqua install status --tail` every 2 s. The *Install* button sits at the bottom-left of the Check tab (the user's docs say so). An installation is a detached process of the library (see `axqua/install/` in the root notes), so closing the wizard or QGIS does not stop it; the Configuration tab keeps a 15 s timer while one runs and its button then reads *Show the installation...*, which reopens the wizard on the Installation tab. **The plugin never sees a password**: missing system packages are shown under the heading `REQUIRED USER ACTIONS in TERMINAL:` (bold, aXqua purple `#2e014b`, `gui/style.py`) in a box of at least 120 px with purple text; *Run fixes* runs `axqua install packages --elevate` (pkexec, the desktop's dialog) or, without a desktop dialog, opens a terminal window with the command (`terminal_argv`) and re-checks every 15 s; after a pkexec round it re-checks and repeats while the missing list shrinks (`MAX_FIX_ROUNDS` 3). When the fixes stop making progress, or the check itself fails, *Report issue* appears (also on the Installation tab of a failed installation): `gui/report_issue.py` writes a report (home folder as `~`) into an editable window with *Open on GitHub* (prefilled new-issue URL; needs a GitHub account), *Send by e-mail* (`mailto:`; no account) and *Copy report*; both addresses are read from `metadata.txt` (`tracker`, `email`). After a successful installation the cancel button reads *Installation complete* on dark gray-green (`DONE_GREEN`) and closes the window. A wizard is not a tab, so its Help target lives in `sections.WINDOWS`. **The postprocessors are one question** (`viewers`: *ParaView and VisIt (recommended)*, *ParaView only*, and for OpenFOAM *None*), which `install_flags` turns into `--no-visit` / `--no-visualization`; the recommended answer is the first and the default. **OpenFOAM asks *Use the GPU* and waits for the answer** (the user's order of 2026-12-09: "make sure that CPU remains the default but users must answer in the installation wizard whether they want to use GPU"): `GpuQuestion`, two radio buttons with *No* first and labeled the default, **neither checked when the wizard opens**, marked required (`REQUIRED`); without an answer `options()["gpu"]` is `""`, `load_plan` asks nothing and shows `GPU_UNANSWERED`, and `start` returns to Settings. *Yes* shows the row *NVIDIA HPC SDK* (`ONLY_WITH_GPU`, prefilled from the overview's `nvhpc_found`) and sends `--gpu --nvhpc <folder>`; *No* sends nothing, as the default should.

**The Setup Wizard** (`gui/setup_wizard.py`, the user's order of 2026-10-30). The buttons of TELEMAC and OpenFOAM on the Configuration tab read *Setup Wizard...* (`configuration_tab.button_text`; ParaView and VisIt keep *Install ParaView and VisIt...*, a running installation *Show the installation...*). Its tab *Setup* asks *Select existing config file* or *Install TELEMAC/OpenFOAM*; *Install* closes it with `choice == "install"` and the Configuration tab opens the unchanged installation wizard (reinstall question included), which kept the tests of the installation wizard and its tab indices as they were. The tab *Existing installation* explains the file (`PATTERNS`: `configs/pysource.<cfg>.sh`; `shell-rc.sh` or `etc/bashrc`), *Check* calls `axqua profile inspect` and shows its verdict and the parts as a table, *Use this installation* calls `axqua profile use` (only for the file the answer is about, and only when valid). An answer to an edited field is cleared, so the screenshot script blocks the field's signals while it writes the neutral folders into it. Help targets `setup-telemac`/`setup-openfoam` in `sections.WINDOWS`.

**Installing again** (the user's order of 2026-10-16). On the Configuration tab the box is *Simulation & postprocessing software*; a found program is dark green (`FOUND_GREEN`), "Not found on this computer." bold aXqua purple. *Install ...* for a program whose `installed` entry is set asks "Software already installed. Continue with re-installation?"; *Yes* opens the wizard with `reinstall=True`, whose Settings tab starts with *Existing installation*: `replace` (remove, then install in the same folder), `continue` (the installers' own resume), `new` (a new folder, `<folder>-2`; sends no option). `axqua install overview` reports per target `existing: {folder, removable, removes, release}` (`recipes.existing_installation`, told from the program aXqua runs; `release` for OpenFOAM, since 1.8.1); only an installation an aXqua installer made is removable, so for an OpenFOAM or ParaView of the operating system only `new` is offered. The library side is `Options.reinstall` / `--reinstall continue|replace`: `replace` adds a first step `rm -rf` of exactly `recipes._removal(...)` (TELEMAC's `telemac-mascaret` subfolder, a folder with the OpenFOAM installer's marker, the `apps/visit*` folders), as administrator for an installation for all users, before the folder is created again. **The OpenFOAM installer refuses to continue a folder another version of it started** (its identity hashes its own files): the plan now computes that identity with the installer's own function (`IDENTITY_DRIVER`, `installer_identity`) and reports `axqua.install.installer_changed` before anything runs, unless `replace` is chosen. Every change to the vendored installer changes the identity, so after an update every existing OpenFOAM folder needs `replace` or a new folder. **Another OpenFOAM release than the existing one** (`_other_release`, code review of 2026-12-14): the folder is the default folder of the chosen release whatever the choice, the texts of the choices name both releases (`REINSTALL_OTHER_RELEASE`), `replace` stays the default and sends `--replaces <existing folder>` (the user: a computer must not fill up with stale installations), `new` keeps the old one beside, and `continue` is disabled in the list. *OpenFOAM version* always sends its value (`v2406` too), except for an aXqua without the row.

**The ParaView and VisIt sub-tabs** (`section_pages.ProgramPage`) list the TELEMAC results
of the active case (`axqua export <case> --list`), export the selected ones in a background
task and start the program of the profile with the exported index file (`.pvd`; VisIt takes
`-o file.visit`) through `QProcess.startDetached`, wrapped in `launch()` so that a test can
replace it. One export serves both programs, so a page asks again whenever it is shown. The
box *OpenFOAM cases of the selected case* lists what `export --list` now also returns under
`openfoam` (`exportcli.openfoam_cases`: the free-surface and the fine-sediment case with
`case.foam` for ParaView and `system/controlDict` for VisIt) and starts the program with it.
**Map styles of a case**: a manifest entry may carry `extra.map_style` (TELEMAC sets it from
`postproc.map_style` on the depth layer, and leaves out maps not in `postproc.telemac_maps`);
`ResultItem.map_style` makes the loader call `apply_map_style` after the plain style. The
plugin's `styles.MAP_STYLES` keys must equal `axqua.config.MAP_STYLES` (a test reads the
library source).

**Validation** (`gui/validation_box.py`): the *Calibration & validation* tab is a
`CalibrationPage` - the capability boxes of a `SectionPage`, and below them a box for **one
validation situation**: a point layer (file dialog, or *From QGIS...* over the point layers
that are open), the discharge of every inflow of the built model (each labeled with the
discharge it carries in the calibrated case, from `axqua validation <case>`), and the
outflow level where the case prescribes one. *Save* merges the entry into
`calibration.validation` through `case read` / `case write`; *Validate* saves and submits
the `validation` kind. **There is no control that holds back calibration data, by the
user's rule** (measurements of one survey are not independent samples), and a test reads
every label of the box to keep it that way. `QFormLayout.setRowVisible` is Qt 6 only, so a
row is hidden through its field and `labelForField`.

**The Survey planner** (the user's order of 2026-11-14; library side in `src/axqua/survey/CLAUDE.md`). The *Calibration & validation* tab starts with the box *Survey planner* (`gui/survey_box.SurveyBox`, `CalibrationPage.survey`, shown once a case is read): planning the survey comes before calibrating. Its button opens `gui/survey_wizard.SurveyWizard`, one window per case, shown with `show()` and therefore **not modal**, because the access points are set on the map while it is open. Tabs (`TABS`): Survey (the kinds, the parameter table, points per parameter, the result to plan with), Access, Ground-based, Airborne, Kayak, Temperature, Time and weather, Plan; the tab of a kind that is not ticked is disabled and *Next*/*Back* walk over it. The window decides nothing: `survey_info` fills the forms and the table, *Set points on the map* calls `survey_init` and puts the layer `access_points` on the map in editing with the tool that adds a point (a value map on `role`, default `access`), *Save the points* commits the layer **before** the library reads the file, *Look up* shows `survey_conditions`, and *Plan the survey* sends the settings document through a temporary file (`runner_client.survey_plan`, removed also after an error) and shows the answer: one line per kind, a button per map and factsheet (disabled where the file is not there), and the layers of `survey-plan.gpkg` in the group *Survey plan*. `core/survey.py` is the pure part: the forms as data (`FORMS`, one entry per setting with its range), the texts of the answers, and the parsing of the pair lists ("0.6: 2.0; 0.9: 1.4"). `gui/survey_layers.py` styles the layers: verticals by number of depths (circle, triangle, square) and by surveyor, walk paths with arrows in the direction of the walk and dashed for the DGPS surveyor, events (pressure adjustment, breaks), drone stations with their frames, drift lines per kayaker, temperature points and patches by kind of water; an empty layer is not put on the map, the access points stay on top, and a new plan takes the old layers off the map before the library replaces them in the file (a layer that stays open would show features the file no longer holds). Declared roughness zones keep their rule and zone; a parameter the user adds can be removed again. A field that cannot be read is named with its tab and nothing is sent. Help target `sections.WINDOWS["survey-wizard"]` (`usage/calibration-validation#help-survey-planner`). Tests: `tests/test_plugin_survey_core.py` (pure; the forms against `survey_defaults.json`, the names against the library source read with `ast`) and `tests/test_plugin_survey.py` (under QGIS; a GeoPackage written with OGR, rendered colors, the window with a fake client). **Two things those tests found**: the kayak title differed between plugin and library, and **a loop that replaces `run_async` in every module must keep the real function in a variable first**: the task module is one of the modules, and once it is replaced no later module matches, so the panel started a real task that ran the computer's axqua and ended as "Qt Concurrent has caught an exception" when Python shut down (`test_plugin_startup_case.py` had the same loop). Reading a GeoPackage with `osgeo.ogr` in the process of a test QGIS that has it open crashed; read it back with a `QgsVectorLayer`. **A plan that fails puts the layers of the plan before back on the map** (`SurveyWizard._shown_before`, `survey_layers.shown_plan`, `show_plan(..., names=)`): the window takes the plan layers off the map before the library writes, and the library replaces them in the file only when the maps and factsheets of the new plan exist, so after a failure the file still holds the plan before. **The walkable areas** (the user's rule of 2026-11-16: dry ground is walked on only within 1 m of the wetted edge or inside polygons the user draws): the tab *Access* has a second pair of buttons, *Draw areas on the map* and *Save the areas*, for the layer `walkable_areas` (`survey_layers.show_walkable`, `commit_walkable`; green fill at the bottom of the group, no attribute form, the polygon tool started), a label with what the library read (`core.survey.walkable_lines`), and the field `ground.bank_strip` on the tab *Ground-based*. *Plan the survey* commits both user layers first.

**A plugin newer than its aXqua** (`RunnerClient._survey_call`, `SURVEY_SINCE` 1.4.0): the plugin is updated in QGIS and the program with pip, and an aXqua from before the planner answers `axqua survey` with "the arguments could not be understood" (it takes `survey` for a case file). Every survey call turns that answer (`subject == "arguments"`) into "the Survey planner needs aXqua 1.4.0 or newer" with the pip command. The version itself is not compared: an editable install keeps the number it was installed with.

**The Survey planner was tried in a real QGIS on a virtual display (2026-11-16)**, and that is the way to try any window that works with the map: `Xvfb` with `-dpi 96` and a window manager (`xfwm4 --compositor=off`), `scripts/qgis_dev.sh --nologo --noversioncheck --code <driver.py>` with `QGIS_CUSTOM_CONFIG_PATH`, `AXQUA_HOME`, `AXQUA_JOB_ROOT` and `AXQUA_DATA_DIR` set to scratch folders (no real user folder is touched; compare the modification times before and after), a scratch copy of a case with its steady result, and a driver that clicks the plugin's own buttons, clicks on the canvas with `QTest.mouseClick(canvas.viewport(), ...)` and takes screenshots with `QGuiApplication.primaryScreen().grabWindow(0)`. What it showed that no test with a fake client can: the attribute form of an access point is QGIS's own, **not modal**, and opens after the click on the map (find it among `QApplication.topLevelWidgets()`; click into a line edit before typing, or the text is appended to its NULL placeholder); a walkable area needs a right-click to finish and asks for nothing; the result layer needs its CRS set, or the click lands elsewhere; and the first plan crossed the Inn on dry ground around the ends of the model, which is fixed in the library (`walk._river_goes_on`).

**The example case** (`gui/example_dialog.py`): *Example case...* on the Case Setup tab
opens a window that shows what `axqua example list` answers, asks for a folder, and has
`axqua example get` put the example there; the case is then added to the list. The
window decides nothing (which examples exist and where they come from is the library's
answer) and says the path only in the folder field: a long path in the status line was
cut off in the first headless run. Its Help target is in `sections.WINDOWS`.

**Batch** (`core/batch.py`, pure): the steps are job kinds in workflow order; *Submit the
ticked steps* hands them over in ONE background call so their queue tickets are written in
that order (see the workspace queue in `src/axqua/jobs/CLAUDE.md`), and *Generate
batch-processing script* writes the `run_step` loop that also stops at a failed step.

**Polling policy** (`core/job_model.py`): only non-terminal rows, on screen or not; **stat before
parse** (compare `status.json`'s mtime and skip the read - most polls find nothing, so this
is the single biggest saving); ~2 s visible / ~30 s hidden; and the timer **stops** when
nothing is running. `JobTable.replace` preserves in-memory progress, because `list` reports
state but not the iteration count and a naive replace would blank the column on every
refresh and make a running job look stalled.

`.axqua-prj` is a **thin pointer** and carries **no simulation status** - the runner
writes status while QGIS is closed, so a copy here would be stale and two open windows
would fight over it. A file carrying one from an older draft has it *ignored*, not trusted.

Results load from the manifest, referenced where they are and never copied. Water depth is
**transparent below the case's own minimum depth** (5 mm of water on a bed with ks 0.05-0.5
m stands *inside* the grain roughness rather than flowing over it, and aXqua's own
reports use the same filter, so the map and the report agree); velocity is capped at 5 m/s
**with a warning**, because a depth-averaged result above that is nearly always a
wetting/drying artifact in a nearly-dry cell and one such node would flatten the map.
Everything else points at Layer Symbology - a plausible-looking wrong scale is harder to
notice than an obviously default one. **Four predefined map styles** (`styles.MAP_STYLES`,
`result_loader.apply_map_style`, one choice and one button on *Postprocessing > QGIS*,
applied to the layer selected in QGIS) draw the velocity as arrows or streamlines on top
of the water depth or of the velocity magnitude. **Drawing a real result for them found
what no test had**: the member that colors vectors by their magnitude was looked for on
`QgsMeshRendererVectorSettings`, where it does not exist (it is
`QgsInterpolatedLineColor.ColoringMethod`), so `compat.VECTOR_COLOR_RAMP` was always
`None` and every arrow ever drawn was black; an arrow stood on every mesh node, dry ones
included, because an arrow has a smallest length. Now: on a grid of the map
(`ARROW_SPACING` pixels), none below `VECTOR_MINIMUM` (0.05 m/s), colored by magnitude in
warm colors over the blue depth and dark over the velocity fill (a vector in the color of
its background cannot be seen). To look at a style without a display, render the layer
with `QgsMapRendererParallelJob`.
**`setStaticScalarDatasetIndex` is not in the Python interface of QGIS 3.44** (only the getter is; the setter is left out of the bindings), which had two consequences nobody had seen, because no test rendered a frame: the movie export called it and stopped at its first frame, and **a loaded result showed its first time step**, which of a steady run is the initial state with standing water and no velocity. Two different remedies, and the first attempt at the second was wrong. *A movie frame* is selected through the time its map is drawn for (`result_loader.time_range_of`; a layer whose file names no date gets a reference time first, `ensure_reference_time`, as QGIS gives one to layers added through its own dialogs and not to one a plugin adds). *A loaded result* gets its last step as the step it draws on a map without a time (`show_last_time_step(layer)`): that is a property of the layer, and since Python cannot set it, the description of the layer that a project file stores is written out (`writeLayerXml`), its element `static-active-dataset` changed, and read back (`readLayerXml`; id, style, CRS and extra datasets survive, checked by pictures). The loader does it for every mesh layer it adds or reuses, so the job list and the Processing algorithm both get it. **Do not set the time of the map canvas for this**, which the first version did: a print layout, a reopened project and the map after temporal navigation is switched off still showed the first step, the Temporal Controller was left with a range of 1 ms and one frame, and loading a job that ends earlier moved the other results to an intermediate step (all measured by the review of 2026-10-12). Tests of anything a map shows compare rendered pictures (`_picture` in `tests/test_plugin_qgis.py`), not what a layer says it is set to. Processing algorithms **validate, submit and return**;
they never execute.

**Two bugs found only by running it under real PyQGIS**, both of which present as silence
rather than as an error: `QgsTask` does **not** take a Python reference, so a task whose
only reference was a local was garbage collected before it ran - no tabs, an empty
dashboard, no error anywhere (`core/tasks._IN_FLIGHT` now holds them); and
`QListWidget.findItems` needs a real `Qt.MatchFlag` where Qt5 accepted a bare int.

**QGIS skips a plugin whose `metadata.txt` does not parse, without a message.** `findPlugins`
in `qgis/utils.py` reads it with `configparser` and drops the plugin on any error, so it is
simply absent from the Plugin Manager. A changelog line in the first column (`0.2.0`, not a
continuation line) did this for a month while every test passed, because the tests import
the plugin directly and `scripts/build_plugin_zip.py` read the file with a more forgiving
parser of its own. Both now read it the way QGIS does (`qgis_cannot_read`,
`test_qgis_can_read_the_metadata`). **The suite cannot tell whether QGIS loads the plugin;
only QGIS can.** `scripts/qgis_dev.sh` starts the QGIS of a conda environment (`qgis-dev`,
3.44) with a user profile of its own (`axqua-dev`) that links this checkout's plugin folder
and enables it; with `QT_QPA_PLATFORM=offscreen` and `--code <script>` the same command
drives the real plugin headless (add a case, grab each tab with `widget.grab()`, load a
result, `os._exit`), which is how the metadata defect and the missing layer CRS were found.

**No tab claims "no job kind" any more, and three small tables say why**
(`gui/capability_tabs.py`). `PART_OF`: gain-lose and morphodynamics are blocks of the case
file that run *with* the steady and unsteady simulations, so their tabs show the state from
the capability matrix and say there is nothing to submit. `FIXED_OPTIONS`: the Unsteady 3D
tab is the `unsteady` kind with `mode_3d` set (the check box that did this used to sit on
the Unsteady 2D tab, next to a tab that said it could not be done). **A box shows the
options of its build too, where the build is a job kind of its own** (`_build_fields`):
only the options of the run were shown, so *Use TELEMAC warm-up*, which the documentation
outline prescribes for the OpenFOAM sub-tab and which is an option of `openfoam-build`,
was in the table and nowhere on the screen. `OPTION_FIELDS` has a
`choice` type for the 3D `variant`; like the other two types it has a "not set" state that
is not sent. Loading a 3D job: the depth-averaged companion is the layer, styled by the
vector group `VELOCITY` because it has no `SCALAR VELOCITY`; the volume file is not offered.

**One name, two things: `BY_SOLVER`** (same file). Morphodynamics is the coupling with GAIA
for TELEMAC, which `PART_OF` explains as part of the hydraulic runs, and a simulation of its
own for OpenFOAM, fine sediment over a bed that stays in place, with the kinds
`openfoam-sediment-build` and `openfoam-sediment`. The tables above are keyed by the
capability alone, so the entry for (solver, capability) is looked up first: title, build
kind and run kind, and `PART_OF` does not apply where there is one. The batch has the same
trap: a `Step` names its `solver` where the capability it needs exists for two, or a case
that couples GAIA would be offered the fine sediment steps. Two things the new box needed:
a number type `count` in `OPTION_FIELDS` (the spin box of `int` ends at 4096, which is
processor cores and not iterations), and **a style for a polygon result**
(`result_loader.color_by_attribute`, the manifest entry's `style: graduated` with its
`variable`): the bed is a GeoPackage of one polygon per column, and loaded without a style
it showed the outline of the model in one color. Seven classes of equal count and no
outlines, because rates of deposition span orders of magnitude and outlines at the scale
of a reach cover the fills. Its test counts the colors that cover more than 2 % of a
rendered picture.

**Two layout defects that only the pictures showed** (2026-10-13, when they were taken
again for the new sub-tab). The step list of the batch was 150 pixels high, which seven
steps filled; with nine, the calibration and the validation were below the fold. It is as
high as its rows now and has no horizontal scroll bar, which in a narrow panel covered a
step (found by the test, whose dock is 134 pixels wide). And **the Configuration tab did
not scroll**: in a panel lower than its three boxes need (about 1,040 pixels), Qt squeezed
the rows, and the second line of an entry of the profile ("installed in ...") was cut off
at its middle, in the panel and in the published picture. Giving the labels a minimum
height made it worse, because the squeeze then took the missing pixels from them all the
same; the tab is in a scroll area now, like the pages of the workflow, and its picture is
taken of a panel high enough for it, with the added height given to the tab through the
splitter (the job list would take it otherwise).

The plugin folder and the library are both called `axqua`, which is right in both
places but means they cannot share a pytest process - `qgis_plugin/tests/conftest.py` loads
the plugin under the alias `axqua_plugin` so one `pytest` at the repo root runs both
suites.

**Hydrology** (the user's order of 2026-10-24; library side in the root notes). The sub-tab *Simulations > Hydrology* is a `gui/hydrology_box.HydrologyPage`: the capability box (kind `hydrology`, build `preprocessing`) and below it *Hydrology data* (summary of `axqua hydrology info`, the findings of `axqua hydrology check`, *Data wizard...*, *Check*). The same `HydrologyDataBox` titled *Hydrology checkup* sits on the Preprocessing tab in hydrology mode, whose Build is enabled by STEADY2D **or** HYDROLOGY being configured. `gui/hydrology_wizard.py` is one window with tabs Rain, Soil, Initial moisture, Wind and sun, Outlet, River (optional: a table of the liquid-boundary lines from `axqua hydrology lines`, discharge per inflow line and own outlet per outflow line, *Use these lines* writes the copy of the layer; it reads the lines when the tab is first shown), Save: each tab lists the national portals first, every route is an `axqua hydrology` call whose answer carries `settings` (dotted keys), and *Save* merges them through `case read`/`case write` with `hydrology.enabled: true`. **The case editor**: `SWITCHES["hydrology"]` (seed `enabled: true`) is the page switch of *Hydrology* and, mirrored through `schema_meta.FRAME_SWITCHES`, a check box at the top of the frame *TELEMAC mesh* (`_switch_box`/`_toggle` keep all boxes of a block in step); `hydrology.enabled` itself is `HIDDEN` (no row; `values()` writes it), and switching the mode off keeps the block with `enabled: false` instead of deleting the rain and soil. `required_unless` (schema) drops the requirement of the discharge, the outflow lines and the outflow level in the mode; `disabled_when` grays out the centerline, the channel anisotropy and the pre-wet depth. A condition can be `{"all": [...]}` (`case_editor.condition_met`; an older plugin reads it as not holding), which is how the outflow level is required in hydrology mode exactly when `hydrology.outlet_condition` is `elevation`. `HydrologyDataBox` gives each request a ticket and shows an answer only when it is the newest for the case still chosen, and a box that is not on the screen defers its refresh to `showEvent`, so one refresh of the case starts one checkup, not one per tab that carries the box. It keeps the request of each kind that still waits for its answer (`_waiting`, with the case file's mtime and size, `case_stamp`): a refresh does not ask again what is on its way for the same file, so a routine refresh keeps a checkup with the terrain the user started, while a changed case file, or the data wizard having saved or downloaded (`refresh(changed=True)`), asks again, the terrain too when that was the question. A newer request, another case or a cancel in the task bar ends the wait (`run_async(on_cancel=...)`, `RunnerTask` calls it instead of both callbacks; `cancel_all` drops it at unload), so nothing holds back the next checkup or leaves *Check* disabled. **The Sediment transport wizard** (`gui/sediment_wizard.py`, the user's order of 2026-10-30) is a second button of `HydrologyDataBox`: tabs Soil layer (thickness), Grain sizes (texture class of the case first, clay, sand, shares, d50), Recommendation (asks `axqua hydrology sediment` when shown and the choices changed; *Transport sediment (strongly recommended)* ticked), Save (merges `morphodynamics.*` through `case read`/`case write`; a None value removes the key; unticked writes `enabled: false`). The box's summary names the state from `info.sediment`. Help target `sediment-wizard`. After the wizard every box of the dock refreshes itself (`hydrology_box.data_changed(ctx)`, a weak registry of the boxes, so the one on the Preprocessing tab learns of a download too), because the page reaches a box only when `case_status` succeeds; the page's refresh that follows then finds the questions on their way and asks nothing twice.

**Windows (review of 2026-11-06, a student's report).** `runner_client.backend_env()` starts axqua, ParaView, VisIt and the terminal of *Run fixes* (`compat.start_detached`) without QGIS's `PYTHONHOME`, `PYTHONPATH`, GDAL, PROJ and Qt variables and, on Windows, without QGIS's folders on `PATH` (8.3 names compared in their long form), in Python's UTF-8 mode; every output is read as UTF-8 with replacement, and what Windows wrote goes on a `System output:` line of its own. An axqua inside QGIS's Python is named as such (`in_qgis_python`). **Help opens English pages by default** (`help.SETTINGS_KEY` `axqua/docs_language`: en | de | fr | qgis, in *aXqua > Settings*; `help.language_for` is the pure rule), because the plugin is English and the German pages are machine translations. **Questions and button boxes have English buttons** (`compat.question`, `compat.english_buttons`): QGIS loads Qt's translation, which put Ja/Nein under English questions; tests patch `<module>.question`, not `QMessageBox.question`. On Windows the install wizard speaks of the Linux home folder and the distribution and converts its folder dialog to and from `\\wsl.localhost` (`install_wizard.unc`/`linux`); the Setup Wizard opens `\\wsl.localhost`; the profile editor has rows `solvers.<code>.environment` and `distro`. **The active case is read once axqua has answered the startup check** (`ConfigurationTab.on_runner_ready` -> `dock._read_case_once`, only while `ctx.case_view` is None, so *Check* does not read it again; an answer, also of `--check-env`, for a case that is no longer active is dropped; before an answer the pages say `section_pages.NOT_READ`, not "Add a case"): until 2026-11-10 nothing read it at startup, and the workflow tabs said "Add a case on the tab Case Setup first." after every restart until *Refresh* was clicked.

## Clean Up in the plugin (`axqua cleanup`)

**Clean Up** (button left of Help; `cleanup.py`, `cleanupcli.py`, `gui/cleanup_dialog.py`) lists per case what can go, by category: TELEMAC working folders of interrupted runs (`*.cas_<YYYY-MM-DD-HHhMMminSSs>`), per-processor listings and older listings (grouped per folder), **time steps of SELAFIN results** (rewritten by copying the header and the kept frame records byte for byte, always keeping the last frame; checked on a real 42-frame result against `read_slf` and TELEMAC's own `Selafin` reader; `--keep every:N`), OpenFOAM processor folders only where `layout.Layout` says the case is reconstructed, intermediate time folders (0 and the latest stay), `previous-run/`, and VTK exports. Never offered: `user-sources`, geometry and initial conditions, the case file, the built model, the last time step, processor folders that hold the only copy. `apply` re-inventories and acts only on ids still listed, refuses while a job of the case is not terminal (`JobState.is_terminal` over the job index; a state this version does not know counts as running) and also while the lock or the queue of `model_dir` names a job (`jobs.workspace`), and checks every target lies in an output folder of the case and not in `user-sources`. Review of 2026-10-18, each pinned in `tests/test_cleanup.py`: a job index that cannot be read **blocks** (it used to count as no job); a job's `source_config` was the path as typed (`axqua submit` stored it unresolved; the real isar jobs on the main workstation say `isar-2025.axq-case`), so the cleanup resolved it in its own folder and missed the job: `submit` now stores the full path, and a relative one is resolved in the folder it was typed in, the `PWD` of the environment the launcher saved as `<job>/launch.env` (the file name alone decides where that is missing: a false match only makes the cleanup wait); a run started from a terminal is no job, so **no item of any category** is offered that a process of this computer works in or has open (`/proc/*/cwd` and `fd`, leaving out the process that asks and its ancestors, i.e. the QGIS that shows the results, also where it is process 1; an OpenFOAM case or a run folder a process works in is held back as a whole and not walked; a result whose last time step is incomplete is named under `in_use`) or that was written to in the last `RECENT_MINUTES` (15), and such items are listed under `in_use` (`cleanup.InUse`, which also walks each folder once for size and time); `user-sources` is never walked into, also where an output folder contains it, and an output folder that contains the folder of the case file (and other cases) is not looked at; `permitted()` is the one rule for both the walk and `apply`. A listing changes nothing in the case: the queue is read with `workspace.waiting_in(drop=False)`; asking the job list lets it correct jobs whose runner died, as `axqua list` does. Measured on the main workstation: isar-2025 15.4 GB that can go (15.1 GB of it time steps), isar-openfoam 2.5 GB.

**The menu *Workflows* and the window *Workflow*** (`gui/workflow_window.py`, `AxquaDock.open_workflow`, since 1.9.0). The submenu is a `QMenu` added with its `menuAction()` and removed in `unload`. Its entries are a list of their own (`MENU_ENTRIES`), because the menu exists before axqua has answered; `tests/test_workflows.py` compares it with the library. Everything else in the window is the answer of `axqua workflow`, so a new step needs no change here, only a new kind of target does: `run_action` for a tab or a page of the case settings (`CaseTab.edit_case(block=...)`), `AxquaDock.open_window` for a window. One call at a time (`_busy`), because the choices are a file; `_apply_case_view` refreshes an open window, and so does bringing it to the front. **The end of a job reads the case again** (`JobsWidget.changed` -> `AxquaDock._jobs_changed`, since 1.9.0; before, tabs and workflow stood still until *Refresh*), so `CapabilityTab` keeps its options as long as job kind and case are the same: somebody may be setting them. *running*, *queued* and *failed* come from the job list, not from axqua: `job_model.step_jobs` gives a job (by `Step.jobs`, its kinds) to the first step that is not done and waits for nothing else. `qgis_plugin/tests/workflow_status.json` is a copy of the answer, written by `AXQUA_UPDATE_COPIES=1 pytest tests/test_workflows.py`.
