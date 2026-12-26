.. _help-workflow-structures:

II. River simulations with hydraulic structures
===============================================

This workflow leads to a three-dimensional model of the flow at a hydraulic structure, such as a weir, a fishway, a bridge or a culvert. TELEMAC computes the reach in which the structure stands, and OpenFOAM resolves the flow at the structure itself. A flood wave, layers of warm and cold water, and fine sediment can be added afterwards.

.. admonition:: When to use this workflow
   :class: info

   The workflow fits where the flow at the structure is the question of the project: water that is pressed through an opening, a jet below a weir, the velocities in the pools of a fishway. The depth-averaged equations of TELEMAC-2D assume that the pressure increases with the depth as in water at rest, and this assumption fails at such places. If only the water levels and velocities of the reach matter, the bridges, culverts and weirs of TELEMAC are sufficient (:doc:`river`), and they need a small part of the computing time.

**Length and width decide.** An OpenFOAM model of a long reach has too many cells. For a stretch that is longer than 10 km, or more than ten times as long as wide, use the bridge and culvert routine of TELEMAC and follow workflow I. When the workflow is opened, aXqua estimates the length and the width from the model outline and shows a note if the stretch is too long. A structure in a long reach can still be resolved: TELEMAC computes the whole reach, and OpenFOAM only a short part around the structure (:ref:`step Choose the OpenFOAM model <workflow-structures-openfoam-settings>`).

**What each program contributes.**

.. figure:: ../img/structure-flow.png
   :alt: Velocity around a bridge pier, computed with TELEMAC-2D and with OpenFOAM

   The same made-up bridge pier (1 m in diameter) in a shallow river at 2.4 m³/s. TELEMAC-2D replaces the pier by a resistance, so the flow loses energy there but has no wake. OpenFOAM resolves the pier: the water is fastest beside it, and a slow wake extends for more than 5 m behind it. Steps in the colors are the cells of the mesh (0.5 m in plan).

.. list-table::
   :header-rows: 1
   :widths: 26 37 37

   * -
     - TELEMAC
     - OpenFOAM
   * - Purpose
     - Survey plan, water levels of the reach, start of the OpenFOAM run
     - Flow at the structure
   * - Structures
     - Coefficients for piers, decks and culverts
     - Resolved by the mesh, without coefficients
   * - Mesh convergence study
     - Not needed, because its result is only a start
     - Required
   * - Calibration
     - Optional
     - If measurements are available

**Planned structures.** Nothing can be measured at a structure that is not built yet. Tick *Nothing can be measured* in the window *Workflow*, and the survey, the calibration and the validation are no longer part of the workflow. This is not possible in a case whose settings name measurement files. The results then rest on the estimated roughness, so report them with the range that follows from its lowest and highest plausible value.

.. figure:: ../img/gui-workflow-structures.png
   :alt: The window Workflow for a river with a bridge, up to the choice of the OpenFOAM model

   The window *Workflow* for a case with a bridge. (1) The steps with their states. (2) The explanation of the selected step. (3) The button that opens the place in aXqua where the step is done.

From the map to the survey
--------------------------

The survey needs a rough model, as in workflow I. The steps are the same, so this section only names what a structure changes. Where measurements exist already, tick *Measurements are available already*.

.. _workflow-structures-geodata:

Draw the geodata layers
~~~~~~~~~~~~~~~~~~~~~~~

There are two ways to describe the reach:

* **Layers drawn in QGIS.** The terrain model, the model outline and the liquid boundaries are required, as described in :ref:`workflow I <workflow-river-geodata>`. The terrain model must show the riverbed and not the structure: remove a bridge or a weir from it before drawing it as a structure.
* **A model drawn in Blender.** A laboratory flume, a planned channel or a fishway often exists as a three-dimensional drawing only. aXqua reads its objects as the bed, the structures, and the inflow and outflow (:ref:`geometry from Blender <case-blender>`). Both programs use this geometry. A geometry that TELEMAC cannot represent is computed with OpenFOAM alone: skip the steps of TELEMAC, and the run starts with still water at the level of the outflow.

.. _workflow-structures-structures:

Draw the structures
~~~~~~~~~~~~~~~~~~~

Draw every part of the structure as one feature with its type and its elevations: weirs and walls, piers, abutments and bridge decks (:ref:`bridges and culverts <case-bridges>`). Both programs read the same layer. The elevations decide the result more than any other input: an error of 5 cm in the crest of a weir changes the water level above it by 5 cm. Take them from construction drawings or from a survey with a total station, and convert them to the height system of the terrain model.

A culvert that is drawn as a line exists only in TELEMAC. Draw it as two walls and a roof if OpenFOAM is to resolve it.

.. figure:: ../img/gui-map-structures.png
   :alt: Map of a bridge with its deck, pier and abutments, and the outline of the OpenFOAM model around it

   A made-up bridge over the river of the example case ``example-isar``, drawn as four polygons of the layer ``structures``, on the water depth of the steady simulation. (1) The deck. (2) The pier. (3) One of the two abutments. (4) The outline of the OpenFOAM model (dashed), which *Around structures* draws later.

.. _workflow-structures-roughness:

Estimate the bed roughness
~~~~~~~~~~~~~~~~~~~~~~~~~~

Enter a representative **grain size in millimeters** in the window *Bed roughness* (:ref:`roughness estimate <help-roughness-estimate>`). Concrete is much smoother than a riverbed: give it a roughness zone of its own, with a :math:`k_s` of approximately 1 to 3 mm. For a planned structure, this estimate is final. Simulate its range as well.

.. _workflow-structures-baseflow:

Set the baseflow discharge
~~~~~~~~~~~~~~~~~~~~~~~~~~

Enter the discharge expected on the survey day (:ref:`workflow I <workflow-river-baseflow>`).

.. _workflow-structures-build:

Build the model
~~~~~~~~~~~~~~~

Build the TELEMAC model on the tab *Preprocessing* (:ref:`preprocessing-workflow`). A coarse mesh is sufficient to plan a survey.

.. _workflow-structures-basic-run:

Run a basic steady simulation
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Submit the box *Steady 2D* on the tab *Simulations > Baseline (Telemac)* (:ref:`hydraulics-dry-runs`).

.. _workflow-structures-survey-plan:

Plan the survey
~~~~~~~~~~~~~~~

Use the :ref:`Survey planner <help-survey-planner>`. The calibration of the OpenFOAM model compares velocities near the structure, so measure in the approach flow and in the flow below the structure. Plan verticals with several depths: the change of the velocity over the depth is what distinguishes the 3D model from the 2D model.

.. warning::

   The water directly above and below a weir is dangerous. The roller below a weir holds swimmers back even at a low discharge. Do not wade there. Use a probe on a pole from the bank or from a bridge, or film the water surface from a drone.

.. _workflow-structures-survey:

Run the survey
~~~~~~~~~~~~~~

Measure the water levels above and below the structure in addition to the velocities. Their difference is the first value with which the model is compared, and it is quick to measure. Note the discharge of the gauging station, and the position of gates and flaps if the structure has any.

.. _workflow-structures-measurements:

Enter the measurements
~~~~~~~~~~~~~~~~~~~~~~

Select the files on the page *Calibration and validation* of the case settings (:ref:`calibration-ground-truth`).

.. _workflow-structures-reach-flow:

The flow of the reach with TELEMAC
----------------------------------

The TELEMAC result determines how high the OpenFOAM mesh is, where its first water surface lies and with which velocities it starts. Without it, OpenFOAM would have to fill the channel first, which takes most of the computing time (:ref:`warm-up-concept`).

.. _workflow-structures-survey-discharge:

Set the discharge to simulate
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Enter the discharge of the survey day, or the design discharge of a planned structure, and the water level at the outflow line that belongs to it. Where several discharges matter, begin with the highest one. The OpenFOAM mesh ends shortly above the water surface of TELEMAC, so a mesh that was built for a low discharge has no space for a higher one.

.. _workflow-structures-model:

Build the TELEMAC model
~~~~~~~~~~~~~~~~~~~~~~~

Build the model again if it prepared a survey. Give every opening between piers and walls at least five cells across the flow, with a refinement zone if necessary; the build warns where an opening has fewer.

.. _workflow-structures-steady:

Simulate the reach
~~~~~~~~~~~~~~~~~~

Submit *Steady 2D*. The log contains a report for every deck, which says whether the water passes below it, presses against it or flows over it (:ref:`bridge report <hydraulics-bridge-report>`). If the water does not reach the deck at the highest discharge and the piers are narrow, reconsider whether OpenFOAM is needed at all.

.. _workflow-structures-steady-3d:

Add a 3D simulation
~~~~~~~~~~~~~~~~~~~

This step is optional. A bend or a confluence above the structure turns the flow near the bed in another direction than at the surface. TELEMAC-3D computes this approach flow, and the OpenFOAM model can start from its velocity profile (``openfoam.pre_run.dimension: 3d``, :ref:`preprocessing-openfoam-choices`).

.. _workflow-structures-structure-flow:

The flow at the structure with OpenFOAM
---------------------------------------

.. _workflow-structures-openfoam-settings:

Choose the OpenFOAM model
~~~~~~~~~~~~~~~~~~~~~~~~~

Tick *Simulate with OpenFOAM* at the top of the page *OpenFOAM* of the case settings; its settings are locked until then. Three choices decide what the model can show and how long it computes (:ref:`preprocessing-openfoam-choices`):

* **The water surface** (page *OpenFOAM*). With *vof*, the water surface is a result. This is the choice for weirs, for water over a deck, and for every structure at which the water level drops. With *rigid-lid*, the water surface is that of TELEMAC and cannot move. Such a run takes minutes and is suited for testing the mesh and the boundaries.
* **The cell size** (page *Mesh configuration*, frame *OpenFOAM lattice*). Divide every opening into at least eight cells across the flow and over its height (:ref:`bridges in OpenFOAM <preprocessing-openfoam-bridges>`). Half the cell size means approximately eight to sixteen times the computing time: four times the cells in plan, more layers, and a shorter time step.
* **The extent** (page *OpenFOAM*). OpenFOAM does not have to compute the whole reach. Click *Around structures* beside *Outline of the OpenFOAM model*, or draw an outline around the structure yourself. The shorter model gets its inflows, its outflows and their water levels from the TELEMAC result (:ref:`how a part gets its boundaries <preprocessing-openfoam-part>`). The water enters with the same velocity over the whole depth, and a natural velocity profile needs tens of water depths to develop. Leave as much straight channel above the structure as the computing time permits, at least ten water depths, and end the model below the structure where the water surface is calm again.

.. figure:: ../img/gui-case-editor-openfoam.png
   :alt: The page OpenFOAM of the case settings after the outline was drawn around the bridge

   The page *OpenFOAM* of the case settings for the bridge above. (1) The page. (2) The file with the outline of the model. (3) *Around structures* draws it. (4) What aXqua found: how far the outline reaches, the number of cells, and where the water of the steady 2D result enters and leaves the model.

.. _workflow-structures-openfoam-run:

Build and run the OpenFOAM model
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Click *Build* and then *Submit* in the box *Free surface (VOF)* (:ref:`help-hydraulics-openfoam`). The build states the number of cells and time steps before anything is computed. After the run, compare three values: the outflow with the inflow, the water level above the structure at the last two saved times, and this water level with that of TELEMAC. The two programs may differ by some centimeters at a structure, because TELEMAC uses coefficients there. A difference of decimeters needs an explanation before the model is used.

.. _workflow-structures-openfoam-mesh:

Study the mesh convergence
~~~~~~~~~~~~~~~~~~~~~~~~~~

Select *OpenFOAM* on the sub-tab *Mesh convergence* (:ref:`mesh-study-run`). The study varies the cell size in plan and keeps the number of layers, so repeat the run with more layers as well if the flow below a deck matters. The finest mesh dominates the computing time. If the report says that the runs were too short, the step stays open: set a longer ``openfoam.end_time`` and submit the study again. A study of the TELEMAC mesh is not needed in this workflow, because the OpenFOAM run only starts from its result.

.. _workflow-structures-openfoam-calibration:

Calibrate the model
~~~~~~~~~~~~~~~~~~~

The box *Calibration of the OpenFOAM model (BAL)* adjusts one roughness of the bed, and the coefficients of the turbulence model on request, to the measured velocities (:ref:`calibration-run`). Its many runs use a coarse mesh below the water surface of TELEMAC, so a calibration of the TELEMAC model before this step improves that water surface. At a structure, the shape of the opening usually governs the flow and not the roughness. A roughness that the measurements cannot determine is a common result: report it as such, and keep the estimated value.

.. _workflow-structures-openfoam-validation:

Validate the model
~~~~~~~~~~~~~~~~~~

The validation computes another flow situation with the calibrated values and the water surface as a result, and compares it with the measurements of that situation (:ref:`validation <validation-setup>`).

.. _workflow-structures-unsteady:

Unsteady hydraulics and floods
------------------------------

Many questions about a flood need no unsteady run: the highest water level at a weir follows from a steady run at the peak discharge. An unsteady run is required where the speed of the change matters, for example how fast the water rises in a fishway, or when a deck begins to be submerged.

.. _workflow-structures-hydrograph:

Enter the hydrograph
~~~~~~~~~~~~~~~~~~~~

Select a table with the time and the discharge of every inflow line as *Inflow* on the page *Liquid boundaries*, use a stage-discharge relation at the outflow line, and build the TELEMAC model again (:ref:`case-boundaries`).

.. _workflow-structures-unsteady-run:

Run the flood with TELEMAC
~~~~~~~~~~~~~~~~~~~~~~~~~~

Submit the box *Unsteady 2D* (:ref:`hydraulics-hotstarts`). It computes the whole flood, usually within minutes to hours.

.. _workflow-structures-openfoam-hydrograph:

Run the flood with OpenFOAM
~~~~~~~~~~~~~~~~~~~~~~~~~~~

Choose the part of the flood that matters, for example the minutes around the peak, on the page *OpenFOAM*, frame *Unsteady simulation (hydrograph)*. Then build and submit the box *Unsteady (hydrograph)* (:ref:`flood wave in OpenFOAM <hydraulics-openfoam-unsteady>`). The run starts from the state that TELEMAC computed for the beginning of this part, and its mesh reaches above the highest water level.

.. _workflow-structures-temperature:

Water temperature
-----------------

In a shallow, turbulent river, the water has the same temperature from the bed to the surface, and the 2D simulation of workflow I is the right one (:ref:`workflow-river-temperature`). Structures create the exception: in the slow and deep water above a weir, warm water can lie above cold water. OpenFOAM computes these layers.

.. _workflow-structures-temperature-data:

Enter weather and temperatures
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Select the weather series and, where trees or walls cast shadows, the surface model on the page *Hydraulic simulation*, frame *Water temperature*. The inflow table needs dates and a temperature column for every inflow line. Enter how fast the light fades in the water, which a Secchi disk measures within minutes. For a comparison, place loggers at two depths in the deepest part: a single logger cannot show a layer.

.. _workflow-structures-openfoam-temperature:

Run the temperature simulation
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Build and submit the box *Water temperature in three dimensions* (:ref:`water temperature in three dimensions <hydraulics-openfoam-temperature>`). Check the heat balance in the log, then look at the difference between the surface and the bed. Where it stays below the accuracy of the loggers, the water is mixed, and the faster 2D simulation is sufficient.

.. _workflow-structures-morphodynamics:

Fine sediment
-------------

Fine sediment settles in the slow water above a weir and in the pools of a fishway. The solver of Nils Reidar Olsen computes how the flow transports it and where it settles, over a bed whose elevation does not change (:ref:`engines-openfoam-sediment`). The erosion and the rise of a gravel bed are questions for GAIA in workflow I (:ref:`workflow-river-morphodynamics`).

.. _workflow-structures-sediment-data:

Enter the fine sediment
~~~~~~~~~~~~~~~~~~~~~~~

Tick *Simulate the fine sediment* on the page *Morphodynamic simulation*, and enter the grain size and the concentration at the inflow (:ref:`help-morphodynamics-openfoam`). A water sample from a flood provides both. The concentration rises strongly with the discharge, so a sample taken at low flow underestimates what a flood transports.

.. _workflow-structures-sediment-run:

Run with fine sediment
~~~~~~~~~~~~~~~~~~~~~~

Select *OpenFOAM* on the sub-tab *Morphodynamics*, then build and submit the box *Fine sediment over a fixed bed*. The simulation needs a water surface without steps and columns of water without gaps, so it is not yet available where the water touches a deck. It computes the water above a weir or below it, not the fall between them.
