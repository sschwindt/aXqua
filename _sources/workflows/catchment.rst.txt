.. _help-workflow-catchment:

IV. Agro-hydrologic and catchment simulations
=============================================

This workflow leads to a model of a field or a catchment under a storm. TELEMAC-2D computes how much of the rain infiltrates, how the rest runs off, and with GAIA, how much soil it transports. A first, rough model shows where measurements are worth their effort, because nobody can measure the soil of many square kilometers.

.. admonition:: When to use this workflow
   :class: info

   The workflow fits areas whose runoff comes from the rain that falls on them: a field, a slope, a small catchment. It simulates single storms, with infiltration after Green and Ampt. It does not simulate groundwater, flow through the soil or snow, so it is not suitable for the water balance of a season. For a river whose discharge is known, use workflow I (:doc:`river`).

**What can be expected of the model.** The runoff volume follows from the rain, the hydraulic conductivity of the soil and its water content before the storm. The time of the peak follows from the roughness and the terrain. All of them can be measured or limited with reasonable effort. The eroded mass depends in addition on the critical shear stress of the soil, which differs by orders of magnitude between soils and is exceeded only in a few flow paths. Therefore, trust the runoff of an uncalibrated model more than its sediment, and the places where it erodes more than the mass.

**Steps that measurements replace.** Where the soil, the rain and the runoff of a storm have been measured already, tick *Measurements are available already* in the window *Workflow*. The estimates of the soil and the rain, the rough simulation and the survey are then not needed. The layers and the land cover remain, because every model of the area is based on them. For an area where nothing was measured and nothing can be, tick *Nothing can be measured*. The results are then estimates and should be reported as such.

.. figure:: ../img/gui-workflow-catchment.png
   :alt: The window Workflow for a field with the step that sets the roughness of the land cover

   The window *Workflow* for the example case ``example-agrohydrology``. (1) The steps with their states. (2) The explanation of the selected step. (3) The button that opens the place in aXqua where the step is done.

From the map to the survey
--------------------------

A rough model with estimated values is sufficient to plan the survey. It shows where the runoff collects and through which stretches of the outline it leaves.

.. _workflow-catchment-geodata:

Draw the geodata layers
~~~~~~~~~~~~~~~~~~~~~~~

The model needs a terrain model, the outline of the catchment, and the lines where the water leaves (:ref:`case-geodata`). Tick *Hydrology mode* on the page *Mesh configuration* of the case settings (:ref:`case-mesh`). Three things decide whether the result is right:

* **The outline** follows the drainage divide, because it is a wall in the model. QGIS derives it from the terrain model. If only a field is simulated, the outline is the edge of the field, and the water of the slope above it is missing in the model.
* **The outflow lines** are drawn wherever water leaves. A catchment usually has one; a field often drains over several of its edges, for which the outlet *overfall* is made (:ref:`hydrology-outlet`). Draw the stretch that a gauge measures as a line of its own, so that the model gives its runoff separately.
* **The terrain model** should show the furrows, ditches and field roads that guide the water. A resolution of 1 m is available for free in many countries.

.. _workflow-catchment-land-cover:

Set the roughness of the land cover
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Plants, tillage and streets slow the runoff, not the grains of the soil. The tab *Land cover* of the *Data wizard...* (sub-tab *Hydrology*) offers two ways (:ref:`land cover <hydrology-land-cover>`):

* **One field:** choose its cover, for example cultivated soil with little residue. The whole field gets the Manning's :math:`n` of this cover.
* **A catchment:** download its land cover. The satellite map ESA WorldCover tells cropland, grassland, forest, bare ground, wetland and water apart, and OpenStreetMap adds streets, railways, buildings, and paved ground, where nothing infiltrates. Each class gets a Manning's :math:`n` from a table for shallow flow and a range for the calibration.

One estimate per class is sufficient now. Load the layer in QGIS and check it, because a satellite map can mistake a meadow for a field, and small streets may be missing in OpenStreetMap.

.. _workflow-catchment-soil:

Estimate the soil
~~~~~~~~~~~~~~~~~

The soil decides how much of the rain runs off. Before the survey, one texture class for the whole catchment is sufficient, or the textures of the global map SoilGrids, both on the tab *Soil* of the *Data wizard...* (:ref:`hydrology-data-setup`). Enter an estimate of the water content before the storm on the tab *Initial moisture*. These values only have to produce a plausible runoff, because the survey replaces them.

.. _workflow-catchment-rain:

Choose a rain event
~~~~~~~~~~~~~~~~~~~

Choose one storm on the tab *Rain* of the *Data wizard...*: a design storm from the table of the national meteorological agency, a record of a rain gauge, or a past storm from a download. It has to produce runoff, so prefer a short and heavy storm to a long and weak one. Reanalysis data underestimate short, heavy rain considerably.

.. _workflow-catchment-build:

Build the model
~~~~~~~~~~~~~~~

Build the model on the tab *Preprocessing* (:ref:`hydrology-preprocessing`). The checkup names places where the terrain falls away across the outline. Water would leave the catchment there in reality, but not in the model: move the outline to the divide, or draw an outflow line.

.. _workflow-catchment-basic-run:

Run a basic simulation of the storm
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Submit the box *Hydrology* (:ref:`hydrology-run`). The high water mark and the highest velocity show the flow paths, and the table ``boundary-volumes.csv`` shows which outflow line takes how much of the runoff. The volumes themselves are not to be interpreted yet.

.. figure:: ../img/gui-map-runoff.png
   :alt: Map of a field with the water depth during a storm and three outflow lines
   :width: 80%

   The water depth on the field of the example case ``example-agrohydrology`` when the flow is fastest, over the relief of the terrain. The color scale ends at 6 mm (dark blue); ground with less than 1 mm of water is gray. The outflow lines (orange) are (1) the west edge, (2) the southeast edge and (3) the north edge. Most of the water collects in furrows and leaves over the north edge.

.. _workflow-catchment-survey-plan:

Plan the survey
~~~~~~~~~~~~~~~

Select *Soil, rain and runoff* in the :ref:`Survey planner <help-survey-planner>`. It divides the catchment into parts with the same soil and the same land cover and computes for each part how many measurements determine its mean, instead of spreading points over the whole area (:ref:`soil, rain and runoff of a catchment <survey-soil>`):

* readings of the **soil moisture**, the state of the soil before the storm;
* **soil cores** for the porosity, that is, how compact the soil is, and for its texture;
* **infiltration tests** for the hydraulic conductivity, the least certain of all values;
* a **rain gauge**, and a **runoff station** at every outflow line that takes a considerable share of the runoff;
* with sediment transport, **control points** for a comparison of the terrain before and after a storm.

.. figure:: ../img/example-survey-map-soil.png
   :alt: Survey map of a field with infiltration tests, soil cores, a rain gauge and a runoff station

   The map that the planner draws for the same field: twelve places for the soil moisture (P), seven of them with an infiltration test, a rain gauge (R1), a runoff station (Q1), and control points for a comparison of the terrain before and after a storm (K).

.. _workflow-catchment-survey:

Run the survey
~~~~~~~~~~~~~~

The soil is measured on one or two dry days. Storms do not wait for a survey, so set up the rain gauge, the runoff stations and the moisture loggers before the season and leave them there. A calibration needs one measured storm, and a validation a second one. For the sediment, take water samples at the runoff station several times during the storm, also while the runoff rises, when it often has the highest concentration.

.. _workflow-catchment-measurements:

Enter the measurements
~~~~~~~~~~~~~~~~~~~~~~

* **The soil:** hydraulic conductivity, suction, porosity and water content per soil zone in the soil table (tab *Soil* of the *Data wizard...*). The columns ``ks_min`` and ``ks_max`` take the range that the infiltration tests leave open.
* **The rain** of the measured storm and the water content before it (tabs *Rain* and *Initial moisture*).
* **The runoff and the sediment:** the hydrograph or the runoff volume of every gauged outflow line, and the sediment yield or the concentrations of the samples (tab *Measured runoff*, :ref:`calibration on the measured runoff <hydrology-calibration>`).

If the runoff was not measured, skip this step in the window *Workflow*. The model then has a measured soil, which is a good deal better than an estimated one, but nothing to compare its runoff with.

Runoff and sediment of the measured storm
-----------------------------------------

With the measured soil and rain, the simulation can be compared with the measured runoff.

.. _workflow-catchment-sediment:

Set up the sediment transport
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The *Sediment transport wizard...* on the sub-tab *Hydrology* suggests the grain classes and formulas for the soil of the case (:ref:`hydrology-sediment`). Read three things in its recommendation: the shares of clay, silt and sand, the critical shear stress and the thickness of the soil that can erode. The critical shear stress decides whether the soil erodes at all, and no texture class gives it, so the first masses are an estimate until a sediment yield has been measured. Soils of different kinds get values of their own in the soil table (:ref:`soil zones <hydrology-soil-sediment>`).

The simulation with sediment takes several times as long as the one of the water alone. If only the water is of interest, switch the sediment transport off in the wizard. The runoff hardly changes, because a storm moves millimeters of soil.

.. _workflow-catchment-model:

Build the model of the measured storm
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Build the model again, so that it has the measured soil, the measured rain and the sediment. The checkup names soil zones without values, gaps in the rain, and a soil that does not fit the grain classes.

.. _workflow-catchment-storm-run:

Simulate the measured storm
~~~~~~~~~~~~~~~~~~~~~~~~~~~

Submit the box *Hydrology* again. The report compares the simulated with the measured runoff (:ref:`validation with another storm <hydrology-validation>` describes its numbers). Read it in this order:

#. **The water balance** has to close. An error of more than 1 % points to printouts that are too far apart.
#. **The runoff volume.** If it is too large, the soil of the model infiltrates too little or is too wet before the storm. If it is too small, check first whether the rain gauge missed a part of the storm.
#. **The time of the peak.** A peak that comes too early points to a roughness that is too low.
#. **The sediment** last, because the runoff moves it. A wrong runoff cannot give the right sediment.

.. _workflow-catchment-mesh-convergence:

Study the mesh convergence
~~~~~~~~~~~~~~~~~~~~~~~~~~

The study repeats the storm on four meshes and compares the runoff, the highest water depth and the sediment (:ref:`a catchment in the hydrology mode <mesh-study-catchment>`). On the example field, the runoff was the same on all meshes, while the sediment yield differed by a factor of two without a trend. In such a case, choose the mesh for the runoff, and report the sediment as a range. Choose the mesh before the calibration, because calibrated values belong to the mesh they were calibrated on.

.. _workflow-catchment-calibration:

Calibrate the model
~~~~~~~~~~~~~~~~~~~

This step is optional and only useful with a measured storm. The Bayesian calibration adjusts the hydraulic conductivity and the roughness to the measured runoff and reports how certain the values are (:ref:`calibration on the measured runoff <hydrology-calibration>`). One hydrograph determines at most three values and one runoff volume a single one, and aXqua refuses more. The report contains a soil table and a roughness table with the calibrated values: select them in the case settings and build the model again.

.. _workflow-catchment-sediment-calibration:

Calibrate the sediment
~~~~~~~~~~~~~~~~~~~~~~

With a measured sediment yield, a second calibration adjusts the critical shear stress of the soil (:ref:`calibration of the sediment <hydrology-calibration-sediment>`). Do it after the runoff and with the calibrated runoff in the case.

.. _workflow-catchment-validation:

Validate with another storm
~~~~~~~~~~~~~~~~~~~~~~~~~~~

A second measured storm shows whether the calibrated values hold (:ref:`validation with another storm <hydrology-validation>`). Give it a name in the box *Validation with another storm* of the tab *Calibration & validation*. aXqua writes a second case with the calibrated soil and roughness, in which you enter the rain, the water content and the runoff of that storm. If the volume of the second storm is wrong while its peak comes at the right time, look at the water content before the storm first. Without a second storm, the model is calibrated but not validated: say so when you report its results.

.. figure:: ../img/gui-storm.png
   :alt: The box Validation with another storm with the comparison of the last run
   :width: 80%

   The box *Validation with another storm* on the tab *Calibration & validation*. (1) The name of the storm. (2) The button that writes the case of this storm. (3) The comparison of the last hydrology run with the measured runoff, here from before the calibration of a made-up catchment.

A river through the catchment
-----------------------------

This part belongs to the workflow if you select the goal *A river through the catchment*. The river already has a discharge where it enters the model, and the question is how much water and sediment the slopes add to it.

.. _workflow-catchment-river-lines:

Draw the river and give it its discharge
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Draw an inflow line where the river enters the catchment and an outflow line where it leaves, and give them their discharge and their outlet on the tab *River* of the *Data wizard...* (:ref:`river through the catchment <hydrology-river>`). Give the bed of the river a soil without infiltration, or the river loses water into it during the whole storm.

.. _workflow-catchment-river-run:

Run the storm with the river
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Build the model again and submit the box *Hydrology*. In ``boundary-volumes.csv``, the volume that leaves through the outflow line of the river minus the volume that enters is what the catchment delivers.

Several storms, wind and evaporation
------------------------------------

This part belongs to the workflow if you select the goal *Several storms, wind and evaporation*.

.. _workflow-catchment-weather-data:

Enter the weather
~~~~~~~~~~~~~~~~~

Select or download the weather series on the tab *Wind and sun* of the *Data wizard...* (:ref:`hydrology-weather`). Choose there whether the wind acts on the water, and how the evaporation is computed: with the equation of Penman and Monteith from radiation, temperature, humidity and wind, or from a series of measured values. During a storm of a few hours, the evaporation is much smaller than the rain. It matters where water stands in depressions for a day or longer. Only the water on the surface evaporates in the model.

.. _workflow-catchment-storm-series:

Simulate several storms
~~~~~~~~~~~~~~~~~~~~~~~

Storms that are a few hours apart belong in one rain series. Enter it on the tab *Rain*, build the model again and submit the box *Hydrology*. The soil does not dry in the model: the water that has infiltrated stays where it is, so the next storm meets a soil that takes up less. For a few hours this is realistic. Where days lie between two storms, the soil drains and dries in reality, and one series would overestimate the runoff of the second storm. Simulate each storm with its own water content then, in a case of its own (:ref:`validation with another storm <hydrology-validation>`).

Design storms and other land use
--------------------------------

This part belongs to the workflow if you select the goal *Design storms and other land use*. A tested model answers what a storm of a given return period, a wetter soil or another use of the land would do.

.. _workflow-catchment-scenario-case:

Write the case of the scenario
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

A scenario is a case of its own, so that the results of the measured storm remain. From a calibrated case, the box *Validation with another storm* writes it, with the calibrated soil and roughness and an open rain. Without a calibration, copy the case file and give the copy another folder for its results (``project.sim_dir``). Then enter the design storm on the tab *Rain*, change the water content before the storm, or give the fields another cover, for example residue instead of bare soil.

.. _workflow-catchment-scenario-run:

Run and compare the scenarios
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Build and run the case of the scenario and compare its water balance and its sediment budget with those of the measured storm. Change one thing at a time, or it remains open which change had which effect. The calibrated values lie in the range of the storm that they were calibrated with. The further a scenario is from it, the less certain is its result.

The simulation itself, its equations and all settings are described in :doc:`../usage/hydrology-simulations`. The example case ``example-agrohydrology`` (:ref:`example cases <help-example-case>`), a field in Lower Bavaria, has everything that is needed to try the simulation of a storm.
