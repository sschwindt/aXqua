.. _help-workflow-ecohydraulics:

V. Ecohydraulics
================

This workflow evaluates for fish what the other workflows compute. It answers four questions: Where do fish find suitable habitat, and at which discharges? Where are they trapped when a power plant reduces its discharge? Do they find a way upstream? And what does a restoration measure change?

.. admonition:: When to use this workflow
   :class: info

   The workflow starts where another one ends. Habitat, stranding and restoration need a river model of workflow I (:doc:`river`). The way through a weir, a ramp or a fishway needs a model of the structure from workflow II (:doc:`structures`), and that into a reservoir a model of workflow III (:doc:`reservoir`).

**What can be expected of the result.** The evaluation compares depths and velocities with the needs of a fish. It is most reliable where it compares: two discharges, two flow regimes, the river before and after a measure. The areas themselves depend on the habitat values, which differ between rivers. Do not use them as a number of fish.

**Goals.** The first phase is always needed. Tick the goals of your project in the window *Workflow*; each works without the others. The methods, their formulas and their sources are described in :doc:`../usage/ecohydraulics`.

.. figure:: ../img/gui-workflow-ecohydraulics.png
   :alt: The window Workflow with the steps of the ecohydraulics and the explanation of the habitat evaluation

   The window *Workflow* for a reach of the Isar with all goals. (1) The steps with their states. (2) The explanation of the selected step. (3) The button that opens the place in aXqua where the step is done.

The model and its discharges
----------------------------

Habitat that is large at low flow can be gone at a flood, and a riffle that stops the fish in summer is passable in spring. Therefore, one simulation is not sufficient.

.. _workflow-ecohydraulics-river-model:

Finish the model
~~~~~~~~~~~~~~~~

Open the case of the river or of the structure. Its steady simulation is the start of everything that follows. The suitability of a place changes within a few centimeters of depth and a few centimeters per second, which is the accuracy of a good calibration, so calibrate and validate the model first where you can. If that is not possible, use the results for comparisons only.

The size of the cells matters as well. Larvae live in a strip of shallow water along the banks that is often narrower than two meters. If the cells are larger than half of this strip, the model does not know it.

.. _workflow-ecohydraulics-discharges:

Choose the discharges
~~~~~~~~~~~~~~~~~~~~~

Open the window *Ecohydraulics* and enter the discharges on the tab *Discharges*. These rules help:

* Begin at the lowest discharge of the season of interest and end at the highest one that the fish live with. For the stability of added gravel, include a flood.
* Take at least five, and place them closer together where the wetted area grows quickly, because gravel bars and side channels are flooded there.
* For hydropeaking, include the low and the high discharge of the power plant. For a comparison with the natural regime, include its discharges as well.

.. _workflow-ecohydraulics-series:

Simulate the discharges
~~~~~~~~~~~~~~~~~~~~~~~

Click *Simulate the discharges*. The job *Series of discharges* takes about as long as one steady simulation per discharge, and less where two discharges are close together (:ref:`eco-discharges`). The tab lists which discharges are finished, and which of them did not become steady. A discharge can stay unsteady because eddies move in the flow. Its result is still usable for the habitat, but look at its map before you use it.

Habitat of fish
---------------

.. _workflow-ecohydraulics-fish:

Choose the lifestages
~~~~~~~~~~~~~~~~~~~~~

Tick the lifestages on the tab *Habitat*. Choose the species that is typical of the river, and all of its lifestages, because a population needs places for all of them. aXqua knows brown trout, grayling and nase (:ref:`eco-habitat`). For other species, and where values from your own river exist, enter a table with *Own habitat values* in the case settings.

.. _workflow-ecohydraulics-grain:

Draw the grain size of the bed
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

This step is for spawning grounds only. Trout and grayling dig their eggs into gravel, and fine or very coarse material is useless for them. Draw polygons and enter the median grain size of each in millimeters. The sediment samples of the survey provide it (:ref:`survey planner <help-survey-planner>`).

.. _workflow-ecohydraulics-habitat-area:

Evaluate the habitat
~~~~~~~~~~~~~~~~~~~~

Click *Evaluate the habitat*. Read the figure and the map together:

* **The figure** shows the suitable area over the discharge. A lifestage whose area is small at the usual discharges can be the bottleneck of the population.
* **The map** shows where the area is. Suitable places that are large, connected and at the same position at several discharges are worth more than scattered ones that move with the water level.

aXqua does not know the shelter that banks, roots and large stones offer, which often decides about adult trout. Map it in the field and take it into account when you judge the result.

.. _workflow-ecohydraulics-regimes:

Compare two flow regimes
~~~~~~~~~~~~~~~~~~~~~~~~

Enter the low and the high discharge of both regimes and evaluate again. For each regime, the smaller of the two areas counts. The result says how much habitat the present regime takes away, and whether its low or its high discharge is the reason. The first calls for a higher minimum discharge, the second for a lower peak or for places that stay calm at the peak.

Do not stop at the grade. Read the area that stays suitable all the time at the same place, and the note on the discharges in between (:ref:`eco-habitat`). During hydropeaking, the suitable places often move from the channel to the floodplain and back. The areas at both ends can then be large, while eggs and fry find no place that lasts. A lifestage that makes few demands on the depth and the velocity, or that swims to its new place, copes better, and the grade can still be right for it. Decide this for each lifestage.

Stranding during hydropeaking
-----------------------------

.. _workflow-ecohydraulics-pools:

Find the pools that are cut off
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Enter the depth that the fish needs to leave and the speed at which it can swim on the tab *Stranding*, and click *Evaluate the stranding*. The map shows every pool and the discharge at which it loses its connection to the river (:ref:`eco-stranding`). Places from which the fish cannot leave because the water on the way is too fast are named separately. Look at the largest ones first, and check them in the field: a terrain model often misses the small channel that drains a pool.

.. _workflow-ecohydraulics-event:

Enter an event of the power plant
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Enter the low and the high discharge of the power plant and the times of the rise and the fall, and click *Enter the event in the case*. aXqua writes the hydrograph and enters it as the inflow series of the case. The wave of a power plant becomes flatter on its way, so the operation of the turbines is only correct for a reach right below the plant. Farther downstream, use the record of a gauge near the reach.

.. _workflow-ecohydraulics-event-run:

Simulate the event
~~~~~~~~~~~~~~~~~~

Click *Simulate the event* on the tab *Stranding*. The run uses the calibrated values where the case is calibrated, and starts from the simulated discharge with which the event begins, so this discharge should be one of the series. If the case prescribes its outflow level, enter an outflow level for each discharge on the tab *Discharges* first, or the level stays the same during the event. The falling rate needs a result every minute or two. The interval is counted in time steps (``graphic_printout_period`` in the case settings, page *Hydraulic simulation*); the evaluation tells you if it is too long.

.. _workflow-ecohydraulics-falling-water:

Evaluate the falling water
~~~~~~~~~~~~~~~~~~~~~~~~~~

Click *Evaluate the stranding* again. The result now contains the share of the wetted area that falls dry, the falling rate there, and the way to the water, with the grades of the Swiss guideline.

.. figure:: ../img/example-eco-stranding.png
   :alt: Map of pools in a side channel that are cut off, and map of the falling rate on the gravel bars of the river

   Stranding in the example reach at the Isar in an invented operation of a power plant. Left: the pools that are cut off between 15 and 1.2 m³/s, most of them in the side channel. Right: how fast the water falls where the bed falls dry, when the discharge drops from 15 to 2.4 m³/s within 15 minutes.

Larvae strand already at a few millimeters per minute, but only during the weeks after they leave the gravel. A slower fall during these weeks can therefore help more than a small change during the whole year. Enter another event, for example with a longer fall or a higher low discharge, simulate it, and compare.

The way upstream
----------------

.. _workflow-ecohydraulics-route:

Choose the fish and its way
~~~~~~~~~~~~~~~~~~~~~~~~~~~

Enter the fish and its body length on the tab *Passage*. The weakest swimmer that has to pass decides about the velocity, and the largest fish about the depth, so evaluate both. Choose the fish region to compare the route with the limits of German practice. For a structure, draw a line below it and one above it with *Draw*, and give them the roles *start* and *target*. Without lines, the route leads from the outflow to the inflow of the model.

.. _workflow-ecohydraulics-structure-result:

Use the OpenFOAM result of a structure
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

A two-dimensional model does not resolve the jet over a weir or the flow through the slots of a fishway. Simulate the structure with workflow II and select its result under *Result*. The evaluation uses the velocities averaged over the depth. Look at the three-dimensional result as well, because a fast layer near the surface or a strong eddy in a pool is not visible in the average.

.. _workflow-ecohydraulics-way:

Look for the way
~~~~~~~~~~~~~~~~

Click *Look for the way*. aXqua finds the route that takes the least strength at each discharge and names its hardest stretch (:ref:`eco-passage`).

.. figure:: ../img/example-eco-passage.png
   :alt: Diagram of the strength a brown trout needs over the discharge, and map of its route upstream

   The way of a brown trout of 30 cm through the example reach. Left: the strength that the hardest stretch takes. Right: the route at one discharge. It follows the slower water along the banks, and the circles mark the places that decide.

Three results are possible:

* **Passable in the mean flow.** The fish gets through without help from the bed.
* **Passable near the bed only.** The passage depends on a rough bed without gaps. Do not smooth it, and check it after floods.
* **Not passable.** The answer names the reason: the water is too shallow, too fast, or the fast stretch is too long. The first calls for a low-flow channel, the second for a lower slope, the third for a resting place in between.

In a natural river with large stones, fish rest in places that the model does not resolve. A riffle that is not passable in the model is then a place to look at, not a proof.

Restoration measures
--------------------

.. _workflow-ecohydraulics-measures:

Draw the measures
~~~~~~~~~~~~~~~~~

Click *Draw* beside *Measures* on the tab *Restoration* and draw a polygon for each measure. Enter by how much it changes the bed, or the level of the new bed, and the slope at its edges (:ref:`eco-restoration`). Start from the bottleneck that the habitat or the stranding evaluation has shown: calm, shallow water for larvae, gravel for spawning, or a connection of a side channel that does not fall dry.

.. _workflow-ecohydraulics-variant:

Write the case of the changed river
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Enter a name and click *New case with the measures*. aXqua changes the terrain model, computes the volumes of fill and excavation, and opens a new case beside the original. Check its roughness zones: new gravel is usually smoother than an overgrown bank.

.. _workflow-ecohydraulics-variant-run:

Simulate the changed river
~~~~~~~~~~~~~~~~~~~~~~~~~~

Build the new case, run its steady simulation, and simulate the same discharges as in the original. Look at the mesh before you start: a new channel needs at least three to five cells across its width, and a mesh zone of its own if the cells are larger.

.. _workflow-ecohydraulics-effect:

Compare before and after
~~~~~~~~~~~~~~~~~~~~~~~~

Click *Compare with the river before* in the new case. The figure shows the suitable area of both states over the discharge, and the text the pools that are cut off.

.. figure:: ../img/example-eco-restoration.png
   :alt: Suitable area over the discharge before and after a side channel was connected to the river

   The suitable area before and after an invented measure in the example reach: a trench that connects the side channel to the river.

A good measure improves the bottleneck at the discharges that occur often, and creates no new trap. If it does not, change the polygons in the original case and write another variant.
