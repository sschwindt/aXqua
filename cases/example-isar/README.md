# Example: Isar River in QGIS, from preprocessing to Bayesian calibration and validation

This example runs the complete TELEMAC workflow of aXqua from the QGIS plugin: build a two-dimensional (2D) model from geodata, run it to a steady state, load the result into QGIS, calibrate two roughness values against measured flow velocities and water depths with HydroBayesCal, and validate the calibrated model against measurements of another discharge. Every step is a button in the plugin. The same steps are listed as terminal commands at the end.

The example is a small version of a research case. It uses the same input data and a mesh that is three times coarser. Like every new case of aXqua, it computes with finite volumes on the processor cores, and the whole workflow takes about 13 hours on 8 processor cores of a laptop, most of them for the calibration. To try the workflow in less than an hour, set `finite_volumes: false` in the block `hydrodynamics` of the case file: TELEMAC then computes with finite elements, which give nearly the same results in this example (section *Finite volumes or finite elements* below).

## What the example computes

The model covers a braided reach of the Isar River of about 6.6 ha. The terrain model and the boundary conditions stem from a survey in March 2025, when the discharge was 2.4 m³/s. It enters through two inflow lines (1.6 and 0.8 m³/s) and leaves through one outflow line. Between them, the river loses about 65 L/s into a gravel bar and gains this discharge back farther downstream. A depth-averaged model has no groundwater, so aXqua takes the discharge out of the surface flow along the losing line and returns it along the gaining line (block `gain_lose` of the case file).

| Item | Value in this example |
| --- | --- |
| Case file | `example-isar.axq-case` |
| Mesh | about 26,500 nodes and 52,600 triangles, edge length about 0.9 m across the channel |
| Bed roughness | equivalent sand roughness k_s in six zones, from 0.004 m (sand) to 0.5 m (vegetation) |
| Turbulence model | k-epsilon, selected by aXqua because the cells are wider than the flow is deep |
| Numerical method | finite volumes (HLLC scheme, second order in space) on 8 processor cores |
| Simulated time | 6000 s; inflow and outflow balance to within 0.1 % after about 3000 s |
| Calibration data | 33 verticals of a SonTek FlowTracker2, measured on November 24 and 25, 2025 at 2.6 m³/s; the velocity of each vertical is taken at 0.6 of the water depth above the riverbed, from a logarithmic profile fitted to its readings; the calibration uses this velocity and the water depth of each vertical |
| Calibration parameters | k_s of roughness zone 4 (coarse gravel, 17 verticals) and of zone 5 (coarse gravel with cobbles, 11 verticals) |
| Calibration runs | 8 initial simulations and 4 simulations selected by Bayesian active learning |
| Validation data | 83 verticals, measured on September 30, 2025 at 5.3 m³/s (54 of them 15 mesh nodes or more from the outflow and used) |

**Two measurement campaigns, two flow situations.** The case has velocity measurements of two days. On November 24 and 25, 2025, the FlowTracker2 recorded 2.6 m³/s in the main channel, which is the discharge of the model. These measurements are the calibration data. The campaign comprises 56 verticals, of which 23 lie upstream of the model, in the cross sections at which the two inflows were gauged. aXqua leaves measurement points outside the model out and reports their number. On September 30, 2025, the main channel carried 5.3 m³/s and the side channel 0.2 m³/s. These measurements are the validation data: the calibration does not use them, and they describe another flow situation. The positions of both campaigns are those of the DGPS survey as corrected in October 2026.

All measurements of one campaign are calibration data. aXqua does not hold a part of them back for a validation, because the points of one survey in one flow field are not independent of each other (documentation, section *Bayesian calibration & validation setup*).

Measured run times with 8 processor cores of a laptop with finite volumes, and with 8 processor cores of a workstation with 16 cores with finite elements (`finite_volumes: false`):

| Step | Button in the plugin | Finite volumes (laptop) | Finite elements (workstation) |
| --- | --- | --- | --- |
| Build the model | *Preprocessing* > *Build* | 1 min | 1 min |
| Steady simulation | *Simulations* > *Baseline (Telemac)* > *Steady 2D* > *Submit* | 55 min | 2.5 min |
| Bayesian calibration | *Calibration & validation* > *Submit* | 11 h | 30 min |
| Validation | *Calibration & validation* > *Validate* | 1 h | 2.5 min |
| Mesh convergence study (optional) | *Mesh convergence* > *Submit* | not measured | 30 min |
| Three-dimensional model (optional) | *Simulations* > *Baseline (Telemac)* > *Steady 3D* > *Build*, then *Submit* | the same (TELEMAC-3D always computes with finite elements) | 19 min |

## Requirements

1. **The folder of the example.** It contains the case file, this guide, and the input data in `user-sources/` (about 6 MB): the terrain model, cut to the outline of the model, the layers and tables that describe the reach, and the velocity measurements. To get the folder, click *Example case...* on the *Case Setup* tab of the plugin, or run `axqua example get example-isar --folder <folder>` in a terminal. Everything the example produces is written to `axqua-case/` in the same folder.
2. **aXqua with a TELEMAC installation.** aXqua has to know where TELEMAC is installed. Step 1 below sets this up in the plugin. In a terminal, `axqua profile init` writes the profile of this computer with the TELEMAC installation it finds, and `axqua profile check` starts TELEMAC once and reports every problem with its remedy.
3. **HydroBayesCal 1.16.0 or newer** in the Python environment of aXqua. aXqua refuses older versions: before 1.11.0, the calibration of this example stops after its first eight simulations, because some verticals are dry in all of them; before 1.12.1, the initial design never tries the lowest values of the roughness ranges; before 1.12.2, the scikit-learn surrogate stops at the first iteration with TELEMAC; and from 1.16.0 on, a repeated calibration draws the same random sample and so gives the same result:

   ```bash
   pip install "hydrobayescal>=1.16.0"
   ```

4. **QGIS 3.44 or newer with the aXqua plugin** (documentation, section *QGIS plugin*).

## Start QGIS with the plugin

Start QGIS and open the panel with the aXqua button in the toolbar or with *Plugins > aXqua > aXqua panel*. The panel docks on the right side of the window. Its tabs follow the workflow from left to right, and the list of jobs below the tabs is visible from every tab. The button *Help* at the top right opens the documentation at the section of the tab that is showing.

## Step 1: Configure the computer and open the case

1. Go to the tab *Configuration*. The first line names the `axqua` program and its version. If it reports an error, click *Settings...* and select the program.
2. On a computer without a profile, click *Create profile...*. aXqua enters what it finds on the computer into the profile editor: Python, TELEMAC, OpenFOAM, ParaView and VisIt. Click *Save*. The editor checks the profile and marks each entry that is not in order with a triangle, orange for a warning and dark red for an error. A click on a triangle opens the message with its remedy. A warning about OpenFOAM does not affect this example. Close the editor with *Exit*.
3. Go to the tab *Case Setup*. An example that was downloaded with *Example case...* is in the list of cases already. Otherwise, click *Add case...* and select `example-isar.axq-case` in the folder of the example.
4. The line below the list of cases now reads `telemac - environment ok`, followed by what the case can do.

*Open case settings...* in the box *Case settings* opens the settings of the case, which shows every setting of the reach by page: terrain model, liquid boundaries, mesh, roughness and so on. The required settings are written in bold dark purple. *Check* reports what is not in order. For this example, the check finds nothing.

*Save project* on the same tab stores the list of cases in a small project file (`.axqua-prj`), so that the case is listed again after a restart of QGIS. This is optional.

## Step 2: Build the model

1. Go to the tab *Preprocessing* and click *Build*. The job appears in the list of jobs below the tabs.
2. Wait until the state of the job is `COMPLETED` (about 1 min). The tab then states `The model is built.`

The build clips the terrain model to the model outline, generates the mesh, interpolates the bed elevation and the roughness zones onto the mesh nodes, assigns the boundary conditions, and writes the TELEMAC input files into `axqua-case/simulation/`. The file `axqua.log` in the same folder reports the mesh quality and every decision of the build, for example the selected turbulence model. The table *Preprocessing checkup* states for every simulation of the case whether the case file asks for it, whether it is built, and whether it has been run.

A job runs independently of QGIS. QGIS can be closed while a job runs, and the list of jobs shows the job with its current state when QGIS is opened again.

Jobs of one case run one after the other. A job that is submitted while another job of the same case is running waits for it, and the column *Progress* shows `waiting for` with the name of that job. *Build* and the *Submit* of the next step can therefore be clicked in direct succession.

## Step 3: Run the steady simulation and load the result

1. Go to the tab *Simulations*, sub-tab *Baseline (Telemac)*. In the box *Steady 2D*, click *Submit*.
2. In the list of jobs, the column *Progress* shows the simulated share of the 6000 s and the number of time steps. The run is complete after about 55 min on a laptop.
3. Select the completed job in the list and click *Load results* below the list.

QGIS adds three layers in the group `axqua` of the layer panel:

| Layer | Content |
| --- | --- |
| *TELEMAC result (steady)* | water depth in blue; cells with less than 1 cm of water are transparent |
| *TELEMAC result (steady) - velocity* | flow velocity from yellow (slow) to purple (fast) with arrows; dry ground and standing water are transparent |
| *Mesh geometry* | the mesh with the bed elevation |

The layers carry the coordinate reference system of the case (EPSG:25832), so they align with a base map or an orthophoto. The water depth lies on top. Switch it off in the layer panel to see the flow velocity, and switch both result layers off to see the bed elevation.

To compare the result with the measurements at the discharge of the model, add the layer `user-sources/ground-truth/flowtracker-2025-11.gpkg` to the map.

## Step 4: Check that the simulation reached a steady state

A steady simulation is only useful when the discharge that leaves the model equals the discharge that enters it. aXqua evaluates this after every steady run and writes the following files into `axqua-case/simulation/`:

| File | Content |
| --- | --- |
| `flux-convergence.png` | discharge through each open boundary over the simulated time |
| `convergence-rate.png` | relative difference between inflow and outflow, with the tolerance of 0.1 % marked |
| `wetting-report.csv` | wetted area split into flowing water, stagnant film, and isolated puddles |
| `outlet-profile.csv` | water surface, depth, and Froude number in bands upstream of the outflow line |

In this example, the difference between inflow and outflow falls below 0.1 % after about 3000 s of simulated time and stays there (after about 3400 s with finite elements); a repeated build may need a few hundred seconds more, which the 6000 s of the run leave room for. The button *View logs* below the list of jobs shows the same numbers in the log of the selected job.

## Step 5: Calibrate the roughness

1. Go to the tab *Calibration & validation* and click *Submit*. Leave the option *Prepare only* as it is.
2. aXqua first checks which roughness zones the measurement points can calibrate and asks in the window *Calibration: roughness zones*. In both zones, the median measured water depth lies below the largest ks of the case file: 0.29 m in zone 4 (17 points) and 0.30 m in zone 5 (11 points). In water shallower than the roughness elements, the logarithmic friction law does not apply, so aXqua lowers the largest ks of each zone to that depth. Click *Calibrate only zones 4, 5*. The other button, *Abort and check the ground truth in QGIS*, submits nothing and adds the roughness zones and the measurement points to the map.
3. The list of jobs shows the number of the current simulation in the column *Progress*, for example `iter 5/12`. The calibration takes about 11 h on a laptop, because each of its 12 simulations takes about as long as the steady simulation.

The calibration first writes the measurements into the table `axqua-case/calibration-validation/measurements-calibration.csv`, with one row per vertical inside the model. HydroBayesCal then proceeds in two stages. It runs the model for eight combinations of the two roughness values that cover the ranges given in the case file, with the largest values lowered as above (0.02 to 0.285 m for zone 4 and 0.05 to 0.303 m for zone 5), and trains a surrogate model on the results. A surrogate model is a fast statistical approximation of the simulation, here a Gaussian process. In the second stage, Bayesian active learning selects four additional combinations, one after the other, at which a simulation improves the estimate of the roughness values the most.

With *Prepare only* ticked, the job writes the table of measurements and the configuration of HydroBayesCal and stops. This is a quick way to inspect the calibration inputs before spending the computing time.

HydroBayesCal runs its simulations in the folder of the built case and writes each tested roughness value into the friction table there. A job that is submitted during the calibration therefore waits until the calibration has ended. aXqua then restores the friction table and the steering file of the built case.

## Step 6: Read the calibration result

HydroBayesCal writes its results into `axqua-case/calibration-validation/auto-saved-results-HydroBayesCal/`:

| File | Content |
| --- | --- |
| `plots/WATER DEPTH_SCALAR VELOCITY/calibration-target-agreement.png` | modeled against measured flow velocity and water depth at the 33 verticals, before and after the calibration |
| `calibration-data/WATER DEPTH_SCALAR VELOCITY/collocation-points-WATER DEPTH_SCALAR VELOCITY.csv` | the 12 tested combinations of the two roughness values |
| `calibration-data/WATER DEPTH_SCALAR VELOCITY/model-results-calibration-WATER DEPTH_SCALAR VELOCITY.csv` | the modeled water depth and velocity at each vertical, one row per simulation |
| `calibration-data/WATER DEPTH_SCALAR VELOCITY/model-results-extraction.csv` | the same values, labeled by vertical |
| `surrogate-gpe/` | the trained surrogate models |

aXqua adds a report in `axqua-case/calibration-validation/report/`: `posteriors.png` shows the prior range and the posterior of each roughness value, `roughness-zones.png` maps the zones with their calibrated values, and `evidence.png` shows how the evidence developed over the iterations. The file `logfile.log` in `auto-saved-results-HydroBayesCal/` reports the most probable roughness values after every iteration and ends with an assessment of the agreement between the model and the measurements. The results of the 12 simulations remain in `axqua-case/simulation/` as `r2d_1.slf` to `r2d_12.slf` and can be added to the map as mesh layers.

Read the result in the order of the section *Quality analysis* of the documentation. In this example, it reads as follows:

1. **The model remains too slow and too shallow, whatever the roughness.** In all 12 simulations, the modeled velocities are lower than the measured ones at 70 to 76 % of the verticals. The mean velocity at the verticals lies 17 to 37 % below the measured 0.64 m/s. The mean water depth is 0.18 to 0.24 m, against 0.28 m measured. Seven or eight verticals of one cross section are dry in every simulation, although 0.19 to 0.35 m of water were measured there. HydroBayesCal reports for the velocity a mean difference of -31 % before the calibration and -38 % after it, and a root mean square error over both quantities that decreases only from 0.33 to 0.32.
2. **The roughness cannot correct both quantities.** A rougher bed raises the water and slows the flow, so it brings the modeled depth closer to the measurements and the modeled velocity farther away. HydroBayesCal states this in its log: the depth and velocity residuals are correlated, and the optimum of the roughness will lie at a limit of its range. Of 5000 roughness combinations that HydroBayesCal draws from the prior ranges, only one remains plausible. aXqua takes it as the calibrated values: 0.28 m in zone 4 and 0.30 m in zone 5, close to the upper limits of both ranges.

A systematic difference that no tested combination removes, together with parameter values close to a limit, indicates a deviation that the roughness cannot compensate. The discharge is not the cause here, because the calibration data were measured at the discharge of the model. The correction of the DGPS positions in October 2026 did not change the positions of these two campaigns. The dry cross section points to the terrain model, which stems from a survey earlier in 2025 and may not represent the channels of November in this braided reach, and with it to the distribution of the discharge among the channels. Wider roughness ranges would not solve this. The example therefore demonstrates the workflow and its diagnostics, and it does not yield roughness values for the reach.

## Step 7: Validate the calibrated model

A validation examines whether the calibrated roughness values also hold in another flow situation. The case file names the measurements of September 30, 2025 as validation data, with the discharges of that day: 5.1 m³/s in the main channel and 0.2 m³/s in the side channel (block `calibration.validation`).

1. On the tab *Calibration & validation*, the box *Validation with data of another flow situation* shows the validation layer and the two inflows of the model, each with the discharge that it carries in the calibrated case (0.8 and 1.6 m³/s) and the discharge of the validation situation (0.2 and 5.1 m³/s).
2. Click *Validate*. The job takes about 1 h on a laptop.
3. When the job has ended, the box summarizes the result. *Open the figure* shows the modeled against the measured values. *Load results* in the job list also shows a warning: 29 of the 83 September verticals lie less than 15 mesh nodes from the outflow and are not used, because the flow there is what the outflow boundary prescribes. The remedy the warning names, *Increase ROI beyond the concerned liquid boundary.*, would mean a model outline that reaches further downstream than the measurements.

The validation runs the calibrated model with the discharges of the validation situation. aXqua derives the water level at the outflow for 5.3 m³/s in the same way as for the discharge of the case. The steering file `validation-september-2025.cas` in `axqua-case/simulation/` differs from that of the built case only in the discharges, the water level at the outflow, the names of its own result and friction files, and the two calibrated roughness values. The results are written to `axqua-case/calibration-validation/validation/`:

| File | Content |
| --- | --- |
| `validation-september-2025.csv` | measured and modeled flow velocity and water depth at each of the 54 verticals that are used |
| `validation-september-2025.json` | the statistics, and the boundary values and roughness values of the run |
| `validation-september-2025.png` | modeled against measured values with the errors of the measurements |

In this example, the calibrated model underestimates the flow velocity of the validation situation by 0.27 m/s on average (27 %) and overestimates the water depth by 0.02 m (4 %). The root mean square errors are 0.34 m/s and 0.10 m. Every vertical is wet in the model. Inflow and outflow differ by less than 0.01 % at the end of the run.

Away from the outflow, the model reproduces the pattern of the flow well: modeled and measured values correlate at 0.90 for the velocity and 0.85 for the depth. Yet the model is too slow throughout, and only 19 % of the velocities and 17 % of the depths lie within one measurement error of the measured value. With both roughness values close to the limits of their ranges, this systematic deviation is no matter of roughness: the calibration has adjusted the roughness to a deviation of another origin. Showing this is the purpose of a validation with independent data. A validation with a part of the calibration data would not have shown it.

The numbers of a repeated run differ slightly from those above, because the mesh generator does not reproduce a mesh node by node.

## Optional steps

**Mesh convergence.** On the tab *Simulations*, sub-tab *Mesh convergence*, with the simulation program *TELEMAC*, the box *Mesh convergence* repeats the steady simulation on four meshes with a refinement ratio of 1.3 (edge lengths of 1.17, 0.90, 0.69, and 0.53 m across the channel) and compares water depth and flow velocity at the 33 calibration verticals inside the model. The study takes about 30 min with finite elements and writes its report into `axqua-case/postprocessing/mesh-convergence/` as a workbook (`mesh-convergence.xlsx`) and as text (`mesh-convergence.txt`). The report states the grid convergence index and recommends a cell size. In this example, computed with finite elements, the verdict is `NOT converged`: between the two finest meshes, the water depth at the verticals still changes by 5.0 % and the flow velocity by 9.1 %, against a tolerance of 5 %. The mesh of this example is therefore too coarse for a final model, which is the price of its short run time. With the option *Refine automatically until converged*, the study continues with finer meshes until the tolerance is met. The column *Progress* of the list of jobs shows the number of completed meshes, for example `level 2/4`.

**Three-dimensional model.** On the tab *Simulations*, sub-tab *Baseline (Telemac)*, the box *Steady 3D* becomes active as soon as a 2D result exists, because the 3D simulation starts from it. *Build* writes the TELEMAC-3D steering files within seconds. *Submit* runs the variant that is selected under *Variant*: the hydrostatic simulation, which verifies the discharge balance in 3D and takes about 19 min, or the non-hydrostatic simulation, which takes about 10 min. *Load results* then adds the depth-averaged result to the map. For the coarse mesh of this example, aXqua selects only two vertical levels, so that the 3D result adds little to the 2D result. The step demonstrates the workflow. The box *Vertical convergence* on the sub-tab *Mesh convergence* repeats the 3D simulation with different numbers of vertical levels. It was not run for this guide.

**Several steps at once.** On the tab *Batch-processing*, tick the steps to run and click *Submit the ticked steps*. The jobs are submitted in the order of the list, and each waits for the one before it. *Generate batch-processing script...* writes a shell script that runs the same steps without QGIS and stops when a step fails.

## The other tabs and boxes

| Tab or box | State in this example |
| --- | --- |
| *Simulations* > *Baseline (Telemac)*: *Unsteady 2D*, *Unsteady 3D* | inactive, because the case file prescribes a constant discharge and no hydrograph (`boundaries.inflow`) |
| *Simulations* > *Baseline (Telemac)*: *Gain-lose reach* | nothing to submit. The exchange with the gravel bar is a block of the case file, and it is built and simulated together with the steady 2D model. The box states `configured, built, run` after step 3 |
| *Simulations* > *OpenFOAM* | states that this case does not use OpenFOAM |
| *Simulations* > *Morphodynamics* | nothing to submit. Sediment transport is switched on with the block `morphodynamics` of the case file and is then computed together with the flow. This example has no such block |
| *Postprocessing* > *QGIS* | loads the result of the selected job, adds an A3 print layout, and exports a movie of an unsteady result |
| *Postprocessing* > *ParaView*, *VisIt* | list the TELEMAC results of the case. *Export* converts the selected results into files that both programs read, and *Open in ParaView* or *Open in VisIt* starts the program of the profile with them |
| *Configuration* > *Simulation software* | states where TELEMAC, OpenFOAM, ParaView and VisIt are installed. *Install ...* opens the installation wizard of a program that is missing |

The list of jobs below the tabs shows all jobs with their state. *Cancel* stops a running or waiting job, *View logs* shows its log, and *Open job directory* opens its folder. The algorithms *Submit a simulation job*, *Check job status*, and *Import job results* in the Processing Toolbox do the same from a model or a script.

## The same workflow in a terminal

Run the commands in the folder of the example:

```bash
axqua profile check
axqua submit example-isar.axq-case --kind preprocessing
axqua submit example-isar.axq-case --kind steady
axqua submit example-isar.axq-case --kind calibration
axqua submit example-isar.axq-case --kind validation
axqua list
axqua status <job id> --watch
```

`axqua submit` prints the identifier of the job and returns at once. The four jobs can be submitted in direct succession, because a job waits for the previous job of the same case. `axqua status <job id> --watch` follows a job until it ends.

## Finite volumes or finite elements

The example computes with finite volumes (`finite_volumes: true` in the block `hydrodynamics`), as every new case of aXqua. With `finite_volumes: false`, TELEMAC computes with finite elements, which take about a tenth of the time in this example: one steady simulation took 7 min instead of 55 min on the same laptop. The results hardly differ. The calibration gives the same roughness values with both methods (0.28 m in zone 4 and 0.30 m in zone 5), and in the validation, the mean differences between model and measurements differ by less than 0.01 m/s for the velocity and by 0.01 m for the water depth. The finite volumes conserve the water volume exactly and suit flows that change between subcritical and supercritical conditions and fronts that run over dry ground (documentation, section *Simulation engines*). Whichever method is chosen, use the same one for the calibration and the validation.

## Run the resolution of the research case

Set `size_scale: 1.0` in the block `mesh` of the case file, `duration: 5000.0` and `finite_volumes: false` in the block `hydrodynamics`, and repeat the steps. The mesh then has about 230,000 nodes. The build takes about 13 min and one steady simulation with finite elements about 1.5 h with 16 processor cores, so that a calibration with 12 simulations takes most of a day. With finite volumes, each simulation takes many times longer.

## Start over

Delete the folder `axqua-case/` in the folder of the example to remove everything the example has produced. The jobs in the list below the tabs are stored separately in the job folder of aXqua (by default `~/.local/share/axqua/jobs/`) and can be deleted there.

## License of the data

The input data in `user-sources/` may be copied, redistributed, and adapted for any purpose, provided that aXqua is cited (Creative Commons Attribution 4.0 International). They are provided as they are, without any warranty and without liability for their use. The file `LICENSE.md` in this folder states the terms and the citation.
