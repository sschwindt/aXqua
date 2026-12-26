.. _help-workflow-river:

I. River simulations
====================

This workflow leads to a calibrated and validated model of a river reach with TELEMAC. It begins with the geodata, uses a first, rough model to plan the field survey, and then builds the model that the project needs. Floods, water temperature and sediment transport can be added afterwards.

.. admonition:: When to use this workflow
   :class: info

   The workflow fits river reaches without considerable concrete structures and without pressurized flow, that is, where the water has a free surface everywhere. TELEMAC solves the flow averaged over the water depth (2D) or in layers that follow the water surface (3D), and both suit long reaches. A small weir, a bridge or a culvert is no obstacle, as long as the project asks for the water levels and velocities of the reach: draw it in the layer ``structures`` (:ref:`bridges and culverts <case-bridges>`), and TELEMAC accounts for piers, for a deck that the water touches and for water that flows over it. A weir with gates, a fishway, or a bridge or culvert whose own flow is the question of the project needs a model that resolves the structure, which is the task of workflow II (:doc:`structures`).

**The idea.** A model needs measurements to be calibrated, and a survey needs a model to be planned, because the model shows where the water can be waded and where a measurement informs the calibration. The workflow resolves this in two rounds. The first round builds a rough model with one estimated roughness value, only to plan the survey. The second round repeats the simulation for the discharge of the survey and calibrates the model with the measurements. Where measurements exist already, tick *Measurements are available already* in the window *Workflow*, and the first round shrinks to the geodata.

.. list-table::
   :header-rows: 1
   :widths: 26 37 37

   * -
     - First round
     - Second round
   * - Purpose
     - Plan the survey
     - Answer the question of the project
   * - Discharge
     - Expected on the survey day
     - Observed on the survey day
   * - Roughness
     - One estimated value
     - Calibrated per roughness zone
   * - Mesh
     - Edge lengths chosen by experience
     - Verified with a mesh convergence study
   * - Use of the results
     - Only for the survey plan
     - Reports, design, further simulations

From the map to the survey
--------------------------

.. _workflow-river-geodata:

Draw the geodata layers
~~~~~~~~~~~~~~~~~~~~~~~

Create a case on the tab *Case Setup* with *New case...*, then draw or select its layers. Three inputs are required:

* a **digital elevation model** (GeoTIFF) that includes the riverbed below the water. A terrain model from airborne laser scanning usually ends at the water surface, and a model built on it has too little space for the water;
* the **outline of the model**, a polygon around the area that can become wet;
* the **liquid boundaries**, one line where the water enters and one where it leaves the model. Place both in straight sections with a uniform flow, well upstream and downstream of the part of the reach that matters.

If a flood is among the goals, draw the outline around the floodplain from the beginning. Three more layers improve the model: **mesh zones** for the edge lengths of the triangles, a **channel centerline** along which the triangles are stretched, and **roughness zones**, which become the calibration parameters. Draw one roughness zone for each kind of surface that looks different in the field or in an aerial image, such as the gravel bed, riprap, or vegetated banks. All layers need the coordinate reference system of the project, with meters as the unit. See :ref:`case-geodata`, :ref:`case-boundaries` and :ref:`case-mesh`.

.. figure:: ../img/gui-map-geodata.png
   :alt: Map of a river reach with the outline of the model, the inflow and outflow lines, the channel centerline and the mesh zones over the terrain

   The layers of the example case ``example-isar``, a reach with two channels, over the relief of its terrain model. (1) The outline of the model. (2) One of the two inflow lines. (3) The outflow line. (4) The channel centerline. (5) A mesh zone of the floodplain (green), with longer edges than the zones of the channel (blue).

.. _workflow-river-roughness:

Estimate the bed roughness
~~~~~~~~~~~~~~~~~~~~~~~~~~

Enter a representative **grain size in millimeters** in the window *Bed roughness*. It computes a roughness :math:`k_s` from it and enters the same value for all roughness zones, no matter how many are drawn (:ref:`roughness estimate <help-roughness-estimate>`). A photograph of the bed with a scale or a count of 100 pebbles on a gravel bar is sufficient. Select the state of the bed if the model does not resolve its forms: ripples and dunes in sand, or steps in a steep stream.

The survey plan is not sensitive to this estimate: an error of the roughness shifts the water depths of the whole reach by a similar amount, while the pattern of shallow and deep, slow and fast water remains.

.. figure:: ../img/gui-roughness.png
   :alt: The window Bed roughness with a grain size of 64 mm and the estimated roughness
   :width: 60%

   The window *Bed roughness*. (1) The grain size, the only required entry. (2) What the size stands for, and the state of the bed. (3) The estimated roughness and its range for the calibration. (4) The button that enters both for all roughness zones of the case.

.. _workflow-river-baseflow:

Set the baseflow discharge
~~~~~~~~~~~~~~~~~~~~~~~~~~

Choose the discharge at which the survey will probably take place, for example the mean low flow or the typical discharge of the season in which you plan to measure. The nearest gauging station is the best source. Enter it as *Prescribed flowrate* on the page *Liquid boundaries*, and select the condition of the outflow line: a water level, or a stage-discharge relation, which aXqua derives from the cross-section at the outflow line if no rating curve is available (:ref:`case-boundaries`).

.. _workflow-river-build:

Build the model
~~~~~~~~~~~~~~~

The tab *Preprocessing* lists in its checkup table what the case has and what is missing. *Build* generates the mesh and writes the input files of TELEMAC (:ref:`preprocessing-workflow`). For this first model, a coarse mesh is sufficient: edge lengths of one tenth of the channel width show the pattern of the flow.

.. _workflow-river-basic-run:

Run a basic steady simulation
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Submit the box *Steady 2D* on the tab *Simulations > Baseline (Telemac)*. The simulation fills the dry reach until the same discharge leaves the model that enters it (:ref:`hydraulics-dry-runs`). Compare the wetted area with an aerial image taken at a similar discharge. Large differences at this point usually stem from the terrain model or from the water level at the outflow, not from the roughness.

.. _workflow-river-survey-plan:

Plan the survey
~~~~~~~~~~~~~~~

The :ref:`Survey planner <help-survey-planner>` reads the result of the basic run. It places measurements in every roughness zone, routes the surveyors through water that can be waded, and adds up the time. Choose the kinds of survey that the river and the equipment permit, and those that the goals of the model require:

.. list-table::
   :header-rows: 1
   :widths: 26 37 37

   * - Kind of survey
     - Suits
     - Does not provide
   * - Ground-based (wading)
     - Water that can be waded; point velocities at one to three depths, and water depths
     - Data from deep or fast water
   * - Airborne (drone video)
     - Velocity fields of large areas, also in deep and fast water
     - Water depths, and velocities below the surface
   * - Kayak (drifter)
     - Long reaches of several kilometers
     - Water depths, and velocities below the surface
   * - Water temperature
     - Required for the goal water temperature: loggers inside the reach, at every inflow and at the outflow
     - Hydraulic data
   * - Riverbed sediment
     - Required for the goal sediment transport: grain sizes of the whole riverbed, and elevations or fine sediment measured again after a flood
     - Hydraulic data

If the river is too deep or too fast to be crossed on foot, one access point reaches one bank only. The planner says how much of the water it leaves out. Set a second access point on the other bank, or draw a bridge (:ref:`survey planner <help-survey-planner>`).

A drone and a kayak measure the velocity of the water surface, whereas the calibration compares velocities at 0.6 of the water depth above the riverbed. aXqua converts them with a logarithmic velocity profile (:ref:`surface velocity <help-surface-velocity>`). Whether this profile holds in the reach can only be seen in measurements at several depths, so plan a ground-based survey together with the drone or the kayaks: the planner then places at least five verticals with two or more depths in the filmed water.

.. figure:: ../img/example-survey-map-wading.png
   :alt: Survey map with twelve numbered places to measure and the walking route along the river

   The map that the planner draws for a ground-based survey of the example case ``example-isar``. The symbol of each place says at how many depths to measure, and the line is the way of the surveyors from the access point and back.

.. _workflow-river-survey:

Run the survey
~~~~~~~~~~~~~~

The factsheet of the planner has the timetable, the settings and the safety limits on one page, and the map shows where to measure. The discharge of the survey day will differ from the planned one. Move a point that turns out to be too deep or too fast, and record the position of the place that was measured. Note the discharge of the gauging station at the beginning and at the end of the survey, and measure the water level near the outflow line of the model: both become boundary conditions in the second round. If the project permits it, plan a second survey at a clearly different discharge, because the validation requires one.

aXqua cannot see that a survey has taken place. Mark the step with *Mark as done*; entering the measurements does the same.

.. _workflow-river-measurements:

Enter the measurements
~~~~~~~~~~~~~~~~~~~~~~

Select the files with the measured values and the layer with their positions on the page *Calibration and validation* of the case settings, in the table *Measurement files* (:ref:`calibration-ground-truth`). Set *Use for* to *Calibration* for the survey of the discharge to calibrate, and to *Validation* for a survey at another discharge. aXqua reads the files of the SonTek FlowTracker2 directly; other measurements are entered as a point layer or with the workbook of ``axqua targets``. Velocities from a drone or a kayak are measured at the water surface: convert them first with the window *Surface velocity* (:ref:`surface velocity <help-surface-velocity>`), and enter the point layer that it writes.

.. figure:: ../img/gui-case-editor-measurements.png
   :alt: The page Calibration and validation of the case settings with two measurement files

   The page *Calibration and validation* of the example case. (1) The table *Measurement files*: the first survey is used for the calibration, the second one, at another discharge, for the validation. (2) *Add file...* adds a survey. (3) *Save* writes the case file.

Steady hydraulics
-----------------

.. _workflow-river-survey-discharge:

Set the discharge of the survey
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Replace the planned baseflow by the discharge observed during the survey, and the water level at the outflow line by the one that belongs to it. The calibration attributes every difference between model and measurement to its parameters. With a wrong discharge, the calibrated roughness therefore compensates for an error that is not its own.

.. _workflow-river-model:

Build the model for the surveyed flow
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Build the model again on the tab *Preprocessing*. The new input files have the discharge of the survey, and the measurements become calibration points. Read the warnings of the build: a measurement outside of the model, or one whose elevation disagrees with the terrain model by decimeters, points to an error in the positions or in the height reference (:ref:`preprocessing-checkup`).

.. _workflow-river-steady:

Simulate the surveyed flow
~~~~~~~~~~~~~~~~~~~~~~~~~~

Submit *Steady 2D* again. The simulation is complete when inflow and outflow differ by less than the tolerance, 0.1 % by default. Every later simulation starts from this result (:ref:`hydraulics-hotstarts`).

.. _workflow-river-steady-3d:

Add a 3D simulation
~~~~~~~~~~~~~~~~~~~

This step is optional. A depth-averaged model describes most river reaches well, because a river is much wider than deep. TELEMAC-3D is worth its additional computing time where the velocity profile itself matters, such as in sharp bends, at confluences and in deep pools. In shallow water, few layers fit over the depth, and the 3D result adds little. Build and submit the box *Steady 3D* (:ref:`hydraulics-dry-runs`).

.. _workflow-river-mesh-convergence:

Study the mesh convergence
~~~~~~~~~~~~~~~~~~~~~~~~~~

The study repeats the steady simulation on four meshes and reports how much the results depend on the edge length (:doc:`../usage/mesh-convergence`). It comes before the calibration for a reason: a coarse mesh has a numerical resistance of its own, which the calibration would compensate with a smaller roughness. If the report says that the runs were too short, the step stays open: set a longer ``hydrodynamics.duration`` and submit the study again. If the study recommends another mesh, enter its edge lengths, build the model again and repeat the steady simulation.

.. _workflow-river-calibration:

Calibrate the model
~~~~~~~~~~~~~~~~~~~

Give every roughness zone with measurements a smallest and a largest :math:`k_s` in the roughness table, in the columns ``ks_min`` and ``ks_max``. The window *Calibration parameters* shows which zones the calibration varies and adds further parameters. Then submit the box of the calibration (:ref:`calibration-setup`). The calibration runs the model many times and ends with a probable value and a range for every parameter. A parameter whose range did not become narrower was not informed by the measurements: report it as such, or measure in its zone.

.. _workflow-river-validation:

Validate the model
~~~~~~~~~~~~~~~~~~

The validation computes another flow situation with the calibrated values and compares it with the measurements of that situation (:ref:`validation <validation-setup>`). It answers whether the roughness describes the river or only the day of the survey. Measurements held back from the calibration survey cannot answer this question, because they stem from the same flow field.

.. figure:: ../img/example-validation.png
   :alt: Modeled against measured velocity and water depth of the validation survey

   The validation of the example case ``example-isar``. Each point is a measured vertical, and a point on the line is reproduced exactly. The water depths are 4 % too large on average, while the velocities are 27 % too low. The calibration had moved both roughness values close to the limits of their ranges, so this deviation does not come from the roughness. Only measurements that the calibration has not seen can show this.

.. _workflow-river-unsteady:

Unsteady hydraulics and floods
------------------------------

A roughness that was calibrated at baseflow describes the bed of the baseflow channel. In a flood, the water also flows over banks and floodplains, whose roughness the baseflow survey cannot inform. If possible, validate the model with water levels of an observed flood, such as flood marks, before using it for flood depths.

.. _workflow-river-hydrograph:

Enter the hydrograph
~~~~~~~~~~~~~~~~~~~~

Select a table with the time and the discharge of every inflow line as *Inflow* on the page *Liquid boundaries*, and build the model again (:ref:`case-boundaries`). The first discharge of the table should equal the discharge of the steady simulation, because the flood starts from its result. Use a stage-discharge relation at the outflow line, since a constant water level would hold the flood back or draw it down.

.. _workflow-river-unsteady-run:

Run the unsteady simulation
~~~~~~~~~~~~~~~~~~~~~~~~~~~

Submit the box *Unsteady 2D* (:ref:`hydraulics-hotstarts`). Afterwards, verify that the water never reached the closed outline of the model at the peak of the flood. Where it did, the outline acts as a wall that the river does not have.

.. _workflow-river-unsteady-3d:

Run the flood in 3D
~~~~~~~~~~~~~~~~~~~

This step is optional. The box *Unsteady 3D* repeats the hydrograph with TELEMAC-3D.

.. _workflow-river-temperature:

Water temperature
-----------------

The simulation of the water temperature is described in :ref:`hydraulics-temperature`. Note that it needs its own survey data: the temperature of the inflow as a time series, the weather of a station near the reach, and temperature loggers inside the reach. The kind of survey *Water temperature* of the :ref:`survey planner <help-survey-planner>` plans the loggers, and warns if the reach is too short or too deep for the sun to warm the water noticeably.

.. _workflow-river-temperature-data:

Enter weather and temperatures
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Tick *Simulate the water temperature in the unsteady run* on the page *Hydraulic simulation*, and select the weather series, the surface model for the shade, and the loggers with their positions. The inflow table needs a temperature column for every inflow line. Enter the offset of every clock from UTC: a wrong offset shifts the sun against the water.

.. _workflow-river-temperature-run:

Run the temperature simulation
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The temperature is computed in the run *Unsteady 2D*, which ends with a comparison with the loggers. Compare the errors with those of the inflow temperature without a model, which aXqua reports beside them: a simulation is useful only if it is better.

.. _workflow-river-temperature-calibration:

Calibrate the temperature
~~~~~~~~~~~~~~~~~~~~~~~~~

This step is optional. Calibrate the flow first. Then tick *Calibrate the water temperature instead of the flow* in the box of the calibration. The sensitivity shows first which parameters the loggers can determine.

.. _workflow-river-morphodynamics:

Sediment transport and morphodynamics
-------------------------------------

The module GAIA of TELEMAC computes the sediment transport and the change of the bed elevation (:ref:`help-morphodynamics-telemac`). The transport depends strongly on the bed shear stress, which in turn depends on the roughness. A morphodynamic simulation therefore requires calibrated hydraulics.

.. _workflow-river-sediment-data:

Enter the sediment data
~~~~~~~~~~~~~~~~~~~~~~~

Switch on the sediment transport on the page *Morphodynamic simulation*, and enter the grain sizes and the transport formula (:ref:`case-morphodynamics`). The grain sizes should cover the whole bed. To calibrate the sediment transport, observations of two points in time are required, such as elevations at fixed points before and after a flood. A change of the bed is measured only where it exceeds the combined error of both surveys, and only if points on stable ground show no change. The kind of survey *Riverbed sediment* of the :ref:`survey planner <help-survey-planner>` plans both.

.. _workflow-river-sediment-run:

Run with sediment transport
~~~~~~~~~~~~~~~~~~~~~~~~~~~

Build the model again, then submit the steady or the unsteady simulation: GAIA runs together with both. Most of the sediment moves during floods, so the unsteady simulation is usually the relevant one.
