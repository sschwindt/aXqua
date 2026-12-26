.. _help-ecohydraulics:

Ecohydraulics
=============

aXqua evaluates for fish what the hydraulic model computes: where they find suitable habitat, where they are trapped when the water falls, and whether they find a way upstream. It can also change the riverbed by restoration measures and compare the river before and after. The evaluation needs a finished steady simulation (:doc:`hydraulic-simulations`), and it is as good as the depths and velocities of that model. The methods for habitat, pools and routes follow the program River Architect (Schwindt et al. 2020; Larrieu et al. 2021), on the mesh of the model instead of on rasters.

.. admonition:: Suitable is not the same as inhabited
   :class: info

   The evaluation knows the depth, the velocity and, where you enter it, the grain size of the bed. It does not know the water temperature, the oxygen, the food, the shelter under banks and roots, or the obstacles outside of the model. It says where fish could live and pass, not how many do. Discuss the choice of the species, their habitat values and the results with a fish biologist who knows the river.

Everything is in the window *Ecohydraulics*, which the steps of the workflow open (:doc:`../workflows/ecohydraulics`). The window saves its entries in the case, on the page *Ecohydraulics* of the case settings (:ref:`case-ecohydraulics`), before every evaluation and simulation, and it asks when you close it with entries that are not saved. In a terminal, the same evaluations are the actions of ``axqua eco``.

**The ends of the model are left out.** The flow at an inflow or an outflow is that of the boundary condition, not that of the river. Therefore, aXqua does not evaluate the 15 rows of mesh nodes next to them, the same distance as for measurement points. The answer says how many meters that are. Make the model longer than the reach you are interested in.

.. _eco-discharges:

Series of discharges
--------------------

Habitat, pools and routes change with the discharge. The job *Series of discharges* simulates the model at every discharge of the case until the flow is steady:

* Each run starts from the finished result with the nearest discharge, which takes much less time than a start from a dry bed.
* It is repeated from its own end, up to four times, until the volume of water in the reach changes by less than the tolerance of the steady simulation (``hydrodynamics.flux_tolerance``). A discharge that does not become steady is named with the rate at which the reach still fills or drains.
* A calibrated case uses its calibrated values.
* The water level at the outflow follows from the rating curve of the case. Where the case prescribes a level instead, that level belongs to the discharge of the case. aXqua then shifts it along the rating curve that it derives from the outflow section, unless you enter a level for each discharge (*Outflow levels*). Enter measured levels where you have them: on the sample reach of River Architect, the derived level was 0.26 m too low at seven times the discharge of the case.
* In a case with sediment transport, each run has its own sediment files and starts on the bed as it was built. The bed keeps moving during the run, so it is repeated only once.

.. figure:: ../img/gui-eco-discharges.png
   :alt: The tab Discharges of the window Ecohydraulics with five simulated discharges

   The window *Ecohydraulics*. (1) The tabs, one for each evaluation. (2) The discharges to simulate. (3) The outflow levels, for a case that prescribes its level. (4) What has been simulated already. (5) The button that starts the job.

A discharge with a valid result is not simulated again. After a new build, a change of the roughness or the outflow level, or a new calibration, the results are out of date. The evaluations then leave them out and say so, and the job repeats them. Calibrate the model before you simulate the discharges.

Choose at least five discharges, from low flow to the highest discharge of interest. Between two simulated discharges, aXqua interpolates linearly. It does not extrapolate.

.. code-block:: text

   axqua submit <case-file> --kind discharge-series
   axqua eco info <case-file>

.. _eco-habitat:

Habitat
-------

Every lifestage of a fish prefers certain depths, velocities and grains of the bed. A suitability curve gives each value of such a quantity an index between 0 (unsuitable) and 1 (optimal). At every node of the mesh, aXqua reads the index of the depth, of the depth-averaged velocity and, where it is known, of the grain size, and combines them, by default with the geometric mean:

.. math::

   S = \left( S_h \cdot S_v \cdot S_d \right)^{1/3}

On the sample reach of River Architect (60 discharges, 14 lifestages), this gives the same suitability at every place as River Architect itself.

Two areas follow from the index :math:`S` and the area :math:`A` that each node represents:

* the **weighted usable area** :math:`\sum S A`, which counts a place with an index of 0.5 by half,
* the **suitable area**, the area of all places with an index of at least 0.5 (*Suitable from* in the case settings).

.. figure:: ../img/gui-eco-habitat.png
   :alt: The tab Habitat with the lifestages, two flow regimes, the result as text and the suitable area over the discharge

   The tab *Habitat* for the example reach at the Isar. (1) The lifestages to evaluate. (2) Two flow regimes, which are invented here. (3) The result in words. (4) The suitable area over the discharge. (5) The buttons that load the maps in QGIS and open the figure and the folder.

aXqua knows these lifestages:

.. list-table::
   :header-rows: 1
   :widths: 26 30 44

   * - Species
     - Lifestages
     - Source of the values
   * - Brown trout
     - spawning, fry, juvenile, adult
     - Suitability curves of the U.S. Fish and Wildlife Service (Raleigh et al. 1986)
   * - Brown trout (Swiss ranges)
     - larval, juvenile, adult
     - Ranges of a case example in a report on hydropeaking for the Swiss Federal Office for the Environment (Tonolla 2023)
   * - Grayling
     - spawning, larval, 0+, 1+, adult
     - Optimal ranges in rivers in Finland (Nykänen and Huusko 2002, 2003) and in France (Mallet et al. 2000)
   * - Nase
     - spawning, larval
     - Ranges of a literature review (Ovidio and Nzau Matondo 2024)

A **curve** changes gradually. A **range** counts everything inside as suitable and everything outside as unsuitable. For grayling, the ranges are the optimal ones, and fish live outside of them as well, so the areas are a lower limit. Habitat values differ between rivers and between seasons. If values were measured in your river or in a similar one, enter them as a table (*Own habitat values*) with one row per point of a curve:

.. code-block:: text

   species,lifestage,quantity,value,suitability
   barbel,adult,depth,0.3,0
   barbel,adult,depth,0.8,1
   barbel,adult,velocity,0.0,0.2
   barbel,adult,velocity,0.6,1
   barbel,adult,velocity,1.5,0

The quantities are ``depth`` in m, ``velocity`` in m/s and ``grain`` in mm. The numbers of this example are invented. The workbook ``Fish.xlsx`` of River Architect works as well; its values in feet are converted to meters.

**Spawning grounds** need gravel of the right size. Draw polygons with the median grain size of the bed (button *Draw* beside *Grain size of the bed*). Where the grain size is unknown, the depth and the velocity decide alone, and the spawning area is too large.

**Two flow regimes.** A power plant or a diversion changes the discharges that the fish live with. Enter the low and the high discharge of the natural regime and of the present or planned one, for example the 20 % and 80 % percentiles of the daily minima and maxima in the season of the lifestage. For each regime, the smaller of the two suitable areas counts, because the fish have to live through both. The loss gets a grade that was proposed in Switzerland for brown trout:

The comparison looks at these two discharges only. Two more numbers show when it can be too favorable:

* **The area in between.** On the way from the low to the high discharge, the suitable area can become smaller than at both ends, for example when the channel is already too fast and the floodplain still dry. aXqua then says at which discharge, and the grade counts for the two ends alone. How serious this is depends on the lifestage and on how long the river stays at these discharges.
* **The area that is suitable all the time at the same place**, at every simulated discharge from the low to the high one. Eggs and fry cannot follow the water when their place moves from the channel to the floodplain and back within an hour. This number is an addition of aXqua without a grade. It can be close to zero although the grade says *very good*. For a lifestage that makes few demands on the depth and the velocity, or that can swim to its new place, the grade can still be right. For one with narrow limits that cannot move away, trust this number more than the grade.

.. list-table:: Loss of suitable area [%] and its grade (Tonolla 2023, Table 4)
   :header-rows: 1

   * - Lifestage
     - very good
     - good
     - moderate
     - unsatisfactory
     - bad
   * - larval
     - < 20
     - 20 to 40
     - 40 to 60
     - 60 to 70
     - > 70
   * - juvenile
     - < 20
     - 20 to 40
     - 40 to 50
     - 50 to 60
     - > 60
   * - adult
     - < 10
     - 10 to 20
     - 20 to 30
     - 30 to 50
     - > 50

**A season.** With a table of daily discharges (*Daily discharges*) and the first and the last day of the season, aXqua computes the usable area of every day and reports its mean and its spread. This mean is the seasonal habitat area of River Architect.

.. code-block:: text

   axqua eco habitat <case-file>

.. _eco-stranding:

Stranding
---------

When the discharge falls quickly, for example below a power plant that produces peak electricity, fish are trapped in two ways.

**Pools that are cut off.** A pool in a hollow or a side channel loses its connection to the river while it still holds water. aXqua takes the largest connected body of water at the lowest discharge as the main channel. At every other discharge, a body of water without a connection to it is a pool. Only water that is deep enough for the fish to leave counts (*Depth the fish needs to leave*). This depth decides more than any other value how many pools are found, so state it with every result. The default of 0.06 m is the value of River Architect for salmon fry. Pools smaller than 1 m² are left out.

When the river falls, water stays in the hollows of the gravel bars. A steady simulation does not know this, because it does not know the higher discharge before it. aXqua therefore extends the water level beside a hollow into it, wherever the highest simulated discharge had water, as in the method of Larrieu et al. (2021). So include the high discharge of the event in the series. The level in a hollow follows that of the river, as in permeable gravel. On a tight bed, a pool keeps its water longer.

The method was compared with an unsteady simulation of a real gravel-cobble reach (the sample data of River Architect), in which the discharge fell from 56.6 to 14.2 m³/s within six hours. The simulated fall cut off 71 m², and aXqua found 73 m², of which 66 m² were at the same places.

**Places behind fast water.** A place can be connected to the river by water that is deep enough and still have no way out, because this water is too fast for the fish (*Speed the fish can swim*). Slower water is no obstacle in any direction. Faster water takes the fish along, and by swimming it can only turn aside from the direction of the flow. The faster the water, the less it can turn. aXqua counts such a place as cut off as well, and names its area separately. The rule is that of Larrieu et al. (2021), and the default of 0.58 m/s is the value of Larrieu and Pasternack (2021) for juvenile Chinook salmon. With 0, only the depth decides. For young brown trout, the swimming equations of the section :ref:`Passage <eco-passage>` give these speeds:

.. list-table:: Speed that 75 % of the brown trout hold [m/s]
   :header-rows: 1

   * - Body length
     - for 10 seconds
     - for 1 minute
   * - 3 cm
     - 0.40
     - 0.26
   * - 5 cm
     - 0.55
     - 0.35
   * - 10 cm
     - 0.85
     - 0.55
   * - 15 cm
     - 1.10
     - 0.70

The model knows a connection only as wide as its cells. Before you rely on a large place that is cut off by a single narrow gate, look at the gate in the field, or refine the mesh there.

**Gravel bars that fall dry.** Fish on a flat gravel bar have to follow the water. How many of them strand depends on how fast the level falls and how far the way to the water is. This needs the unsteady simulation of an event (:ref:`help-hydraulics-telemac`). *Enter the event in the case* writes its hydrograph: a rise from the low to the high discharge, a time at the high discharge, and the fall. aXqua evaluates the result between the largest wetted area and the smallest one after it:

* the share of the wetted area that falls dry,
* the falling rate at every place that falls dry, as a mean from a depth of 0.2 m until it is dry. In deeper water, the fish have time to leave. A place that was never that deep counts from the moment when its water begins to fall, not from the hours at the high discharge. The rate of the reach is the 80 % quantile, because steps of the terrain cause single rates that do not occur in nature,
* the way from the edge of the high water to the water that remains, measured along the mesh.

**The simulation of the event.** *Simulate the event* starts it as a part of the series of discharges: a calibrated case uses its calibrated roughness and outflow level, and the run starts from the result of the series at the low discharge of the event. Include this discharge in the series and simulate it first. The box *Unsteady 2D* on the tab *Simulations* and the batch start the same simulation with the values of the case file, and the evaluation says so where the case is calibrated.

**The outflow level during the event.** Where the outflow has a rating curve, its level follows the discharge. A prescribed level stays constant, which is right behind a weir or in front of a lake. In a river that goes on freely, the falling rate near the outflow is then wrong. Enter an outflow level for each discharge of the series, and the unsteady simulation follows them too.

.. figure:: ../img/gui-eco-stranding.png
   :alt: The tab Stranding with the event of a power plant, the pools in the side channel and the falling rate on the gravel bars

   The tab *Stranding* with an invented event. (1) The depth the fish needs to leave, and the speed it can swim. (2) The event of the power plant. (3) The button that starts its unsteady simulation. (4) The result with the grades.

.. list-table:: Grades of the Swiss guideline of 2017 (printed in Moreira et al. 2019)
   :header-rows: 1
   :widths: 36 13 13 13 13 12

   * - Quantity
     - very good
     - good
     - moderate
     - unsatisfactory
     - bad
   * - Share that falls dry [%]
     - < 10
     - 10 to 30
     - 30 to 40
     - 40 to 50
     - > 50
   * - Falling rate, larvae of trout and grayling [cm/min]
     - < 0.2
     - 0.2 to 0.3
     - 0.3 to 0.4
     - 0.4 to 0.5
     - > 0.5
   * - Falling rate, juvenile grayling [cm/min]
     - < 1
     - 1 to 1.2
     - 1.2 to 2
     - 2 to 3
     - > 3
   * - Falling rate, juvenile brown trout [cm/min]
     - < 1.5
     - 1.5 to 3
     - 3 to 4.5
     - 4.5 to 6
     - > 6

The grades apply to daylight. At night and on gravel bars with hollows, more fish strand. In experiments with larvae of brown trout, only rates below 0.1 cm/min reduced the stranding substantially (Tonolla 2023). Let the unsteady simulation write a result every minute or two (``hydrodynamics.graphic_printout_period``, counted in time steps), because the falling rate of a place cannot be more precise than the time between two results.

.. code-block:: text

   axqua eco event <case-file> --base 5 --peak 45 --rise 15 --hold 120 --fall 15
   axqua submit <case-file> --kind unsteady --option calibrated_values=true
   axqua eco stranding <case-file>

.. _eco-passage:

Passage
-------

To swim upstream, a fish needs water that is deep enough, and it has to hold a speed that is higher than the velocity of the water. It can hold a high speed for seconds and a low speed for hours. Katopodis and Gervais (2016) evaluated the swimming tests of 132 species and give the relation for groups of similar swimmers. For a fish with the length :math:`l`, the speed :math:`U` that it holds for the time :math:`t` is

.. math::

   \frac{U}{\sqrt{g l}} = k \left( \frac{t}{\sqrt{l / g}} \right)^{b}

For the group of trout, grayling, barbel, nase, chub and bream, :math:`b` is -0.25, and :math:`k` is 4.0 for the average fish, 2.7 for the speed that 75 % of the fish reach, and 2.1 for the speed that 95 % reach. Of trout with a length of 25 cm, 75 % swim 5.5 m against a velocity of 1 m/s before they are exhausted, and 95 % swim 1.9 m.

aXqua moves the fish along the edges of the mesh, where the water is deep enough. Each stretch takes a share of its strength: the time it needs for the stretch, divided by the time it could hold this speed. The fish swims at the speed that brings it farthest, but not faster than the speed it holds for 3 seconds, the shortest time in the tests. Drifting with the flow costs nothing. In slow water it recovers, and the next stretch starts with full strength. The route that aXqua reports is the one whose hardest stretch takes the least strength. **Below 100 %, the fish gets through.**

The evaluation is made twice:

* **mean flow:** the fish swims in the velocity averaged over the depth. This is on the safe side.
* **near the bed:** the fish keeps to the bed, where the water is slower. The velocity at half the body height above the bed follows from the logarithmic velocity profile and the roughness of the bed, in a calibrated case the calibrated one. This needs a friction law with a roughness height (Nikuradse, Strickler or Manning).

If a place is passable near the bed only, the passage depends on a rough bed without gaps and on a fish that uses it.

.. figure:: ../img/gui-eco-passage.png
   :alt: The tab Passage with the entries for a brown trout and the way upstream at five discharges

   The tab *Passage* for a brown trout of 30 cm. (1) The fish, and the share of the fish that have to pass. (2) The fish region whose limits are compared. (3) A layer with start and target, empty for the whole reach. (4) The results to evaluate. (5) The answer for every discharge, with the reason where the fish does not get through.

**The entries.** *Fish* and *Body length* decide about the strength and the depth. Take the weakest swimmer that has to pass. Without an entry of your own, the fish needs 2.5 times its body height and at least 0.20 m of water, the rule of the Austrian guideline for fishways (BMLRT 2021). The routes lead from the outflow to the inflow of the model, and of several inflows to the one with the largest discharge. They begin and end 15 to 30 mesh nodes inside of the model, because the velocities near a boundary are those of its condition, so the ends of the reach are not judged. The answer says how many meters that are. For a single structure, draw one line below and one line above it (button *Draw* beside *Start and target*) and give them the roles *start* and *target*.

**Limits of the fish region.** German practice gives a minimum depth and a maximum velocity that depends on the length of the passage. With a fish region, aXqua says whether some way in the mean flow keeps these values, and if not, why. The length is that of the part that is faster than the limit for long passages, with a velocity that changes linearly between two nodes of the mesh. aXqua tries every way, so a fast channel beside a suitable one does no harm:

.. list-table:: Limits for passages with a fixed bed (LfULG 2014, after DWA-M 509)
   :header-rows: 1

   * - Fish region
     - Minimum depth [m]
     - Velocity [m/s], shorter than 5 m
     - 5 to 10 m
     - longer than 10 m
   * - upper trout region
     - 0.21
     - 2.0
     - 1.7
     - 1.1
   * - lower trout region
     - 0.25
     - 1.9
     - 1.6
     - 1.1
   * - grayling region
     - 0.30
     - 1.8
     - 1.5
     - 1.0
   * - barbel region
     - 0.35
     - 1.6
     - 1.4
     - 0.9

**A weir, a ramp or a fishway.** Where the flow at a structure is three-dimensional, evaluate the result of the OpenFOAM model (entry *Result*). aXqua reads its view from above, with velocities averaged over the depth. Fast layers near the surface and the turbulence in the pools are not part of the evaluation. Compare the power density of the pools with the guideline separately.

**What to keep in mind.** The swimming tests ended after 30 minutes, so how a fish recovers is an assumption of aXqua: it recovers where the water is slower than half the speed that it holds for 30 minutes. In a natural river, stones that the mesh does not resolve offer more resting places, so a natural riffle can be passable although the evaluation says no. Use the result to find the hardest place and to compare discharges or variants, not as proof that a place is impassable. In still water, below 0.3 m/s, many fish lose the direction of the flow.

.. code-block:: text

   axqua eco passage <case-file>
   axqua eco passage <case-file> --result axqua-case/openfoam/depth-averaged.slf

.. _eco-restoration:

Restoration measures
--------------------

A gravel bank, a side channel or a removed embankment changes the bed, and with it the depths and velocities at every discharge. aXqua changes the terrain model and simulates the new river:

#. **Draw the measures.** Each is a polygon with *Change (m)*, positive to raise the bed and negative to lower it, or with *Level (m)*, the elevation of the new bed. Around the polygon, the terrain runs out at the slope *Slope 1:n*, 1:3 if you enter none. Overlapping measures are applied in the order of the layer. *Grain size (mm)* is for gravel that is added.
#. **Write the new case.** *New case with the measures* writes the changed terrain, a case file with the settings, the calibrated roughness and the calibrated outflow level of the original, and the volumes of fill and excavation. The original case stays as it is. The measurements do not belong to the changed river, so the new case has none. If the measure changes the roughness, for example by vegetation, change the roughness zones of the new case.
#. **Build and simulate** the new case, with the same discharges as the original. Look at the mesh: a side channel needs at least three to five cells across its width.
#. **Compare.** The comparison shows the suitable area before and after at every discharge and the pools that are cut off. A measure can improve the habitat at low flow and create a trap when the water falls.

.. figure:: ../img/gui-eco-restoration.png
   :alt: The tab Restoration with the comparison of the habitat before and after a side channel was connected

   The tab *Restoration* of the case with an invented side channel. (1) The layer with the measures. (2) The button that writes the new case, which is active in the original case only. (3) The button that compares the new case with the river before. (4) The result.

For added gravel, the comparison names the simulated discharge at which it begins to move: where the bed shear stress exceeds the critical value :math:`\tau_c = 0.047\,(\rho_s - \rho)\,g\,d` on more than 10 % of its area. Include a flood in the discharges to use this. Gravel that moves is not a failure, because rivers move their gravel, but it has to be added again.

.. code-block:: text

   axqua eco layer <case-file> --layer measures
   axqua eco variant <case-file> --name side-channel --measures user-sources/geodata/measures.gpkg
   axqua eco compare <variant-case-file>

.. _eco-files:

Files
-----

The evaluations write to ``postprocessing/ecohydraulics`` of the case. *Add to the map* loads the map layers in QGIS.

.. list-table::
   :header-rows: 1
   :widths: 38 62

   * - File
     - Content
   * - ``discharge-series.json``
     - The simulated discharges with their result files, and whether they became steady
   * - ``habitat.csv``, ``habitat.png``
     - Wetted, usable and suitable area of every lifestage at every discharge
   * - ``habitat-<lifestage>.slf``
     - Map of the suitability, one layer group per discharge
   * - ``habitat-regimes.csv``, ``habitat-season.csv``
     - Comparison of two flow regimes, and the habitat of a season
   * - ``stranding-pools.gpkg``, ``stranding-pools.csv``
     - The places that are cut off with their area, their depth, the discharge, and whether shallow or fast water cuts them off
   * - ``stranding.slf``, ``falling-water.slf``
     - Maps of the highest discharge at which a place is cut off, of the falling rate, and of the way to the water
   * - ``falling-water.csv``, ``stranding.png``
     - Share that falls dry, falling rate and way to the water with their grades
   * - ``passage.csv``, ``passage.gpkg``, ``passage.png``
     - The routes, and the stretches that take more than 10 % of the strength with length, velocity and depth
   * - ``restoration.csv``, ``restoration.png``
     - Habitat before and after the measures (in the folder of the variant)

References
~~~~~~~~~~

BMLRT (2021). *Leitfaden zum Bau von Fischaufstiegshilfen 2021*. Bundesministerium für Landwirtschaft, Regionen und Tourismus, Vienna.

Katopodis, C., and Gervais, R. (2016). *Fish swimming performance database and analyses*. DFO Canadian Science Advisory Secretariat, Research Document 2016/002.

Larrieu, K. G., and Pasternack, G. B. (2021). "Automated analysis of lateral river connectivity and fish stranding risks. Part 2: Juvenile Chinook salmon stranding at a river rehabilitation site." *Ecohydrology*, 14(6), e2303. `doi:10.1002/eco.2303 <https://doi.org/10.1002/eco.2303>`_

Larrieu, K. G., Pasternack, G. B., and Schwindt, S. (2021). "Automated analysis of lateral river connectivity and fish stranding risks. Part 1: Review, theory and algorithm." *Ecohydrology*, 14, e2268. `doi:10.1002/eco.2268 <https://doi.org/10.1002/eco.2268>`_

LfULG (2014). *Richtwerte zur Gewährleistung eines ichthyologisch wirksamen Wanderkorridores innerhalb befestigter und strukturloser Sohlabschnitte*. Sächsisches Landesamt für Umwelt, Landwirtschaft und Geologie, Referat Fischerei.

Mallet, J. P., et al. (2000). "Habitat preferences of European grayling in a medium size stream, the Ain river, France." *Journal of Fish Biology*. `doi:10.1111/j.1095-8649.2000.tb02145.x <https://doi.org/10.1111/j.1095-8649.2000.tb02145.x>`_

Moreira, M., Hayes, D. S., Boavida, I., Schletterer, M., Schmutz, S., and Pinheiro, A. (2019). "Ecologically-based criteria for hydropeaking mitigation: A review." *Science of The Total Environment*, 657, 1508-1522. `doi:10.1016/j.scitotenv.2018.12.107 <https://doi.org/10.1016/j.scitotenv.2018.12.107>`_

Nykänen, M., and Huusko, A. (2002). "Suitability criteria for spawning habitat of riverine European grayling." *Journal of Fish Biology*. `doi:10.1111/j.1095-8649.2002.tb01730.x <https://doi.org/10.1111/j.1095-8649.2002.tb01730.x>`_

Nykänen, M., and Huusko, A. (2003). "Size-related changes in habitat selection by larval grayling (*Thymallus thymallus* L.)." *Ecology of Freshwater Fish*. `doi:10.1034/j.1600-0633.2003.00013.x <https://doi.org/10.1034/j.1600-0633.2003.00013.x>`_

Ovidio, M., and Nzau Matondo, B. (2024). "Ecology and sustainable conservation of the nase, *Chondrostoma nasus*: A literature review." *Sustainability*, 16, 6007. `doi:10.3390/su16146007 <https://doi.org/10.3390/su16146007>`_

Raleigh, R. F., Zuckerman, L. D., and Nelson, P. C. (1986). *Habitat suitability index models and instream flow suitability curves: Brown trout*. U.S. Fish and Wildlife Service, Biological Report 82(10.124).

Schwindt, S., Larrieu, K., Pasternack, G. B., and Rabone, G. (2020). "River Architect." *SoftwareX*, 11, 100438. `doi:10.1016/j.softx.2020.100438 <https://doi.org/10.1016/j.softx.2020.100438>`_

Tonolla, D. (Ed.) (2023). *Erarbeitung und Beurteilung von Schwall-Sunk Massnahmen: Neue Erkenntnisse aus Forschung und Praxis*. Report commissioned by the Swiss Federal Office for the Environment (BAFU).
