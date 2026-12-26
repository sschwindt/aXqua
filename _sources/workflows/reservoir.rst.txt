.. _help-workflow-reservoir:

III. Reservoir and lake simulations
===================================

This workflow leads to a model of a reservoir or a lake. TELEMAC-2D computes the water levels and the flow through the lake, and TELEMAC-3D the layers of warm and cold water and the turbid water of a flood. OpenFOAM can resolve the surroundings of an intake or a spillway. The survey takes place from a boat, because the water of a lake cannot be waded.

.. admonition:: When to use this workflow
   :class: info

   The workflow fits lakes and reservoirs whose level is held by a dam or by the outflow of the lake, and whose water flows slowly. For an impounded river that can still be waded, workflow I is sufficient (:doc:`river`). For an estuary, the tide and the salt of the sea are not yet available: the steps below apply to its fresh water only.

**Which program for which question.** A lake differs from a river in one respect above all: its water is deep and slow, and the sun warms its upper meters faster than the wind mixes them down. Where that matters, a depth-averaged model has nothing to compute it with.

.. list-table::
   :header-rows: 1
   :widths: 40 24 36

   * - Question
     - Program
     - Reason
   * - Water levels, a flood through the lake, the paths of the through-flow, the time the water stays in the lake
     - TELEMAC-2D
     - The water is mixed over the depth, or the question does not depend on the layers.
   * - Layers of warm and cold water, the temperature an outlet releases
     - TELEMAC-3D
     - A 2D model has one temperature from the bed to the surface.
   * - A turbid inflow that dives below the clear water and flows along the bed
     - TELEMAC-3D with GAIA
     - The turbid water is heavier than the water of the lake and flows below it.
   * - The flow at an intake, a spillway or a bottom outlet
     - OpenFOAM, as a part of the TELEMAC model
     - The water flows under pressure or with a strong change over the depth.

Mouris et al. (2023) modeled the sedimentation of the Banja reservoir in Albania with TELEMAC-2D and GAIA. Because the water flowed slowly, the roughness of the bed had little influence on the flow, and the authors named as the limit of their model that a 2D model cannot represent the three-dimensional flow and the layers, which is expected to affect where the sediment settles.

**Why OpenFOAM does not compute the whole lake.** The only study found that computed a whole lake with OpenFOAM, including the heat at its surface, is that of Abbasi et al. (2016): Lake Binaba in Ghana, 31 ha, 1.1 m deep on average, 35,617 cells and four days of the lake. A reservoir of some square kilometers and a season instead of a few days needs hundreds of times as many cells and time steps at the same resolution. This is an estimate, not a measurement. TELEMAC-3D needs far fewer cells for the same lake, because its planes follow the depth and its mesh can be coarse where the water is slow. In the tests of aXqua, its layers stayed at rest where they had to, and the boundary between warm and cold water tilted under wind by as much as the theory says (:ref:`layers in TELEMAC-3D <engines-telemac-layers>`). OpenFOAM is therefore a goal of this workflow for the surroundings of a structure, and for a small and shallow lake over a few days (:ref:`water temperature in three dimensions <hydraulics-openfoam-temperature>`).

**Planned reservoirs.** Nothing can be measured in a reservoir that is not built yet. Tick *Nothing can be measured* in the window *Workflow*, and the survey, the calibration and the validation are no longer part of the workflow. The results then rest on estimated values, so report them as such.

.. figure:: ../img/gui-workflow-reservoir.png
   :alt: The window Workflow for a lake with the step that sets the water level

   The window *Workflow* for a lake. (1) The steps with their states. (2) The explanation of the selected step. (3) The button that opens the place in aXqua where the step is done. The check boxes above the steps add the goals of this workflow.

From the map to the survey
--------------------------

The survey needs a rough model of the lake, as in workflow I. Where measurements exist already, tick *Measurements are available already*.

.. _workflow-reservoir-geodata:

Draw the geodata layers
~~~~~~~~~~~~~~~~~~~~~~~

The model needs the terrain model, the model outline and the liquid boundaries (:ref:`case-geodata`). Three things differ from a river:

* **The bed of the lake.** A terrain model from a flight or from a laser scan ends at the water surface. The bed below it comes from an echo sounder, usually from a boat with a GNSS receiver. Merge the soundings into the terrain model and check the seam at the shore, where the two surveys meet.
* **The liquid boundaries.** Draw one line across every inflow and one in front of every outlet: a turbine intake, a bottom outlet, a spillway, or the outflow of a natural lake. Draw each line across the deep water in front of the structure, and leave at least two cells between neighboring lines (:ref:`outlets of a dam <case-discharge-outlets>`).
* **No centerline.** A lake has no channel. Without a centerline, the mesh has triangles of regular shape (:ref:`case-mesh`). Refine the mesh where the water flows fast, at the inflows and in front of the outlets.

A small reservoir that exists only as a three-dimensional drawing can be read from Blender, as in :ref:`workflow II <workflow-structures-geodata>`.

.. _workflow-reservoir-roughness:

Estimate the bed roughness
~~~~~~~~~~~~~~~~~~~~~~~~~~

Enter a representative **grain size in millimeters** in the window *Bed roughness* (:ref:`roughness estimate <help-roughness-estimate>`), for example that of the fine sediment that covers the bed of most reservoirs. One value for all zones is sufficient. In deep and slow water, the roughness hardly changes the flow: the heat at the surface, the temperature of the inflows and the fine sediment matter more.

.. _workflow-reservoir-water-level:

Set the level of the lake
~~~~~~~~~~~~~~~~~~~~~~~~~

Enter the level as *Water level at the start* on the page *Initial conditions* (:ref:`case-initialization`). The model starts with a level lake at this height, and the water already flows from the inflows to the outlets. Filling a dry lake would take days of simulated time. The operator of the dam or a gauge on the lake gives the level. Where an outflow line holds a water level, enter the same level there, because a difference runs through the lake as a wave.

.. _workflow-reservoir-baseflow:

Set the inflows and the outlets
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Enter the discharge of every inflow line, and for every outlet that takes a given discharge, the word ``discharge`` in the column *Outlet* and its discharge in *Target flow* (:ref:`outlets of a dam <case-discharge-outlets>`). A spillway without an entry takes what the other outlets leave. Use the discharges expected on the day of the survey; the operator of the dam knows them. For a steady run, the outlets have to take as much as the inflows bring, or the level rises or falls during the run.

.. _workflow-reservoir-build:

Build the model
~~~~~~~~~~~~~~~

Build the model on the tab *Preprocessing* (:ref:`preprocessing-workflow`). Where every line takes a discharge, the checkup table states how fast the level of the lake would rise or fall.

.. _workflow-reservoir-basic-run:

Run a basic steady simulation
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Submit the box *Steady 2D* (:ref:`hydraulics-dry-runs`). The lake starts level and with the velocities of the through-flow, so the run is short. The discharge balance of a lake closes while its large eddies still develop, and the log states how much a run of twice the length would still change. For the survey plan, a change of some percent does not matter.

.. _workflow-reservoir-survey-plan:

Plan the survey
~~~~~~~~~~~~~~~

Use the :ref:`Survey planner <help-survey-planner>` with *Boat-based velocimetry (ADCP)* (:ref:`the survey from a boat <survey-boat>`), and set the slipway as the access point. In a lake, the planner plans the other kinds of survey from the boat as well:

* *Water temperature*: thermistor chains anchored at the deepest point and in front of the outlets, profiles from the boat with the Secchi depth, and a logger in every inflow (:ref:`the temperature of a lake <survey-lake-temperature>`).
* *Riverbed sediment*: grab samples of the bed, sediment traps, turbidity loggers with water samples in the inflows and outlets, and the depths to be sounded again in a second survey (:ref:`the sediment of a lake <survey-lake-sediment>`).

A drone or kayaks measure the velocity at the water surface only. In a river the velocity below the surface follows from it, but in a lake the wind and the layers drive the surface water in another direction than the water below. Plan them only together with the boat, which then measures profiles where they film.

.. figure:: ../img/example-survey-map-boat.png
   :alt: Survey map of a lake with stations, transects and the route of the boat

   The map of a boat survey on a small, made-up lake. The boat holds its place at the stations S01 to S06 and measures the velocity profile. It crosses the lake along the green transects Q1 and Q2 to measure the discharge of the inflow and of the outflow.

.. _workflow-reservoir-survey:

Run the survey
~~~~~~~~~~~~~~

Go out on a calm day: wind turns the water of a lake within hours, and waves disturb the ADCP. Agree on the day with the operator of the dam, and record the level of the lake and the discharges of the inflows and outlets at the time of the survey.

.. warning::

   Keep away from intakes, spillways and bottom outlets. They draw water even when the surface looks calm, and a boat that drifts into the current in front of them cannot escape it. Wear life jackets, and do not go out alone.

.. _workflow-reservoir-measurements:

Enter the measurements
~~~~~~~~~~~~~~~~~~~~~~

Select the files on the page *Calibration and validation* of the case settings (:ref:`calibration-ground-truth`). Enter the velocity of every ADCP station at 0.6 of the depth above the bed, as a table or a point layer with the quantity in a column. Reading the files of an ADCP directly is not yet available. The readings of the thermistor chains belong to the page *Hydraulic simulation*, frame *Water temperature*, with the height of every sensor above the bed (:ref:`layers in a lake <hydraulics-layers>`). Where the survey measured temperatures only, skip this step: the calibration and the validation of the flow then have nothing to compare with.

.. _workflow-reservoir-steady-flow:

Steady flow through the lake
----------------------------

With measurements, the 2D model of the lake becomes defensible for water levels, for the paths of the through-flow and for the time the water stays in the lake. It is also the start of every simulation in 3D.

.. _workflow-reservoir-survey-discharge:

Set the flow to simulate
~~~~~~~~~~~~~~~~~~~~~~~~

Enter the level and the discharges at the time of the survey, or the design values of a planned reservoir. The model is compared with the measurements, so it has to compute the flow in which they were taken.

.. _workflow-reservoir-model:

Build the model for the surveyed flow
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Build the model again, so that its input files have the values of the survey and the measurements become calibration points.

.. _workflow-reservoir-steady:

Simulate the lake
~~~~~~~~~~~~~~~~~

Submit *Steady 2D* and check in the log that inflow and outflow agree and that a longer run would change little.

.. _workflow-reservoir-mesh-convergence:

Study the mesh convergence
~~~~~~~~~~~~~~~~~~~~~~~~~~

Run the study as in workflow I (:ref:`mesh-study-run`). Velocities of a few millimeters per second change between any two runs, so the relative change at points in slow water says little. Judge the study by the points near the inflows and in front of the outlets, where the water flows.

.. _workflow-reservoir-calibration:

Calibrate the model
~~~~~~~~~~~~~~~~~~~

This step is optional. The calibration (:ref:`calibration-run`) can determine the roughness only where the water flows fast enough for the roughness to matter, near the inflows and in front of the outlets. Elsewhere, the ADCP measures what the wind and the layers do, which a steady 2D model does not compute. A roughness that the measurements cannot determine is a common result in a lake: report it as such, and keep the estimate.

.. _workflow-reservoir-validation:

Validate the model
~~~~~~~~~~~~~~~~~~

Compare the calibrated model with measurements from another situation, for example another level of the reservoir or another season (:ref:`validation <validation-setup>`). Without a second survey, the model is calibrated but not validated.

.. _workflow-reservoir-unsteady:

Floods through the reservoir
----------------------------

A lake stores much of a flood and releases it later. The unsteady run shows how fast the level rises and how much water the spillway passes. It starts from the steady result (:ref:`hydraulics-hotstarts`).

.. _workflow-reservoir-hydrograph:

Enter the hydrograph
~~~~~~~~~~~~~~~~~~~~

Select a table with the time and the discharge of every inflow line as *Inflow* on the page *Liquid boundaries*. A column ``Q`` and the name of an outlet, such as ``Q turbine``, gives the operation of that outlet over time; an outlet without one keeps its constant discharge (:ref:`outlets of a dam <case-discharge-outlets>`). Build the model again.

.. _workflow-reservoir-unsteady-run:

Run the unsteady simulation
~~~~~~~~~~~~~~~~~~~~~~~~~~~

Submit the box *Unsteady 2D*. Let the run continue after the peak until the level falls again. Compare the highest level with the crest of the dam and with the level at which the operator opens the gates.

.. _workflow-reservoir-temperature:

Layers of different temperature
-------------------------------

In summer, the sun warms the upper meters of a lake, and the warm water stays above the cold water. The layers decide where an inflow goes, what an outlet releases and how long the water at the bed stays without contact to the air. TELEMAC-3D computes them (:ref:`layers in a lake <hydraulics-layers>`, :ref:`layers in TELEMAC-3D <engines-telemac-layers>`).

.. _workflow-reservoir-layers-data:

Enter weather, inflow temperatures and the start profile
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Tick *Simulate layers of different temperature in 3D* on the page *Hydraulic simulation*. Four inputs decide the result:

* **The weather**, with the wind speed and the wind direction, because the wind drives the currents of a lake and mixes its upper layer.
* **The temperatures of the inflows** over time, one column for every inflow line.
* **The profile at the start**, from a thermistor chain or a profile from the boat. Without it, the water starts with one temperature, and the layers of a season do not form within a run of a few days.
* **The light in the water**, 1.7 divided by the Secchi depth.

An outlet that draws its water from a certain height needs the height of its opening in the layer of the liquid boundaries.

.. figure:: ../img/gui-case-editor-layers.png
   :alt: The frame Layers of different temperature on the page Hydraulic simulation
   :width: 80%

   The settings of the layers. (1) The page *Hydraulic simulation* of the case settings. (2) The frame *Layers of different temperature (TELEMAC-3D)* at its end. The profile at the start, the weather and the loggers are in the frames of the water temperature above it.

.. _workflow-reservoir-layers-run:

Run the layers in 3D
~~~~~~~~~~~~~~~~~~~~

Click *Submit* in the box *Unsteady 3D*. The evaluation in ``postprocessing/temperature-layers/`` shows the temperature over the height at the deepest place and of the water at every outlet, and compares the run with the thermistor chains of the case. Two checks before the result is used:

* **The heat budget** in the log: the heat that came through the surface has to match the warming of the lake.
* **The planes.** Repeat the run with more planes (*Number of planes over the depth*). Where the boundary between the layers moves by less than the distance between two planes, the planes are sufficient.

.. note::

   The calibration of the layers with the thermistor chains is not yet available. The comparison in ``scores.csv`` shows how far the model is from the chains.

.. figure:: ../img/example-temperature-layers.png
   :alt: Water temperature over the depth of a lake during two days, and the temperature at the surface and at the bed
   :width: 80%

   The result ``layers.png`` of a small, made-up lake, 8 m deep, with a strong through-flow. Above: the temperature over the depth and over time at the deepest point. Below: the temperature at the surface and at the bed. The cold water at the bed is gone after two hours, and on both days the sun warms a thin layer at the surface.

.. _workflow-reservoir-morphodynamics:

Turbid inflows and fine sediment
--------------------------------

A flood brings fine sediment into the lake. Where the lake becomes deep enough, the turbid water dives below the clear water and flows along the bed toward the dam as a turbidity current. There it settles or leaves through an outlet. The simulation is part of that of the layers, so this goal needs the data of the layers as well (:ref:`turbid water in a lake <hydraulics-turbid-water>`, :ref:`turbid water in TELEMAC-3D <engines-telemac-turbid-water>`).

.. _workflow-reservoir-turbid-data:

Enter the fine sediment of the inflows
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Switch on the sediment transport on the page *Morphodynamic simulation*, with one cohesive class for the fine sediment, its settling velocity and the bed shear stress below which it settles. Add the concentration of every inflow to the inflow table, in a column such as ``SSC [kg/m3]``. The turbidity loggers, the water samples and the sediment traps of the survey provide these values: the relation between turbidity and concentration differs from river to river, so convert the readings of a turbidity logger with water samples taken at the same place.

.. _workflow-reservoir-turbid-run:

Run the turbid inflow in 3D
~~~~~~~~~~~~~~~~~~~~~~~~~~~

Submit the box *Unsteady 3D*. The evaluation in ``postprocessing/turbid-water/`` shows the concentration at every inflow and outlet, the depth at which the turbid water dives below the clear water, and how much of the sediment settles in the lake and how much leaves through each outlet. Compare the mass that settles per square meter with that of the sediment traps. A second bathymetry shows the change of the bed only where it exceeds the uncertainty of two soundings, which in a deep lake takes years of sedimentation.

.. _workflow-reservoir-structure-flow:

The flow at an intake or a spillway with OpenFOAM
-------------------------------------------------

OpenFOAM resolves the surroundings of a structure in three dimensions, as a part of the TELEMAC model: the vortex in front of an intake, the water that falls over a spillway, or the jet of a bottom outlet. The steps are those of workflow II (:ref:`workflow-structures-structure-flow`).

.. _workflow-reservoir-openfoam-settings:

Choose the OpenFOAM model
~~~~~~~~~~~~~~~~~~~~~~~~~

Tick *Simulate with OpenFOAM* at the top of the page *OpenFOAM*, and draw a polygon around the structure as *Outline of the OpenFOAM model*. The model gets its inflows, its outflows and their water levels from the TELEMAC result where the water crosses the polygon (:ref:`a part of the reach <preprocessing-openfoam-part>`). An outlet with a given discharge becomes an outflow with the water level of TELEMAC in the OpenFOAM model, so check that its discharge agrees after the run. Leave at least ten water depths of the lake inside the polygon.

.. _workflow-reservoir-openfoam-run:

Build and run the OpenFOAM model
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Click *Build* and then *Submit* in the box *Free surface (VOF)* (:ref:`help-hydraulics-openfoam`). Compare the discharge of every outlet with that of TELEMAC.

.. _workflow-reservoir-openfoam-mesh:

Study the mesh convergence
~~~~~~~~~~~~~~~~~~~~~~~~~~

Select *OpenFOAM* on the sub-tab *Mesh convergence* (:ref:`mesh-study-run`). The finest mesh dominates the computing time.

.. rubric:: References

Abbasi, A., Annor, F. O., and van de Giesen, N. (2016). "Investigation of temperature dynamics in small and shallow reservoirs, case study: Lake Binaba, Upper East Region of Ghana." *Water*, 8(3), 84. `doi:10.3390/w8030084 <https://doi.org/10.3390/w8030084>`_

Mouris, K., Acuña Espinoza, E., Schwindt, S., Mohammadi, F., Haun, S., Wieprecht, S., and Oladyshkin, S. (2023). "Stability criteria for Bayesian calibration of reservoir sedimentation models." *Modeling Earth Systems and Environment*, 9, 3643-3661. `doi:10.1007/s40808-023-01712-7 <https://doi.org/10.1007/s40808-023-01712-7>`_
