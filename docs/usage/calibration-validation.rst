.. _help-calibration:

Calibration & validation
========================

A numerical model contains parameters that cannot be measured directly, most importantly the roughness of the riverbed. **Calibration** adjusts these parameters until the model reproduces field measurements. **Validation** then tests the calibrated model against measurements that were not used for the calibration. aXqua performs both with `HydroBayesCal <https://hydrobayescal.readthedocs.io>`_.

Two terms are used throughout this section. **Calibration parameters** are the uncertain inputs of the model that are adjusted, for example the roughness of a zone. **Calibration targets** are the measured quantities that the model is compared with, for example the water depth at surveyed points.


.. admonition:: Watch the aXqua calibration and validation tutorial on YouTube
   :class: tip dropdown

   .. raw:: html

      <div class="video-embed">
        <iframe
          src="https://www.youtube.com/embed/_bUUwujPwac"
          title="TELEMAC 2D simulations with aXqua: dry start"
          loading="lazy"
          allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share"
          referrerpolicy="strict-origin-when-cross-origin"
          allowfullscreen>
        </iframe>
      </div>

   `Open the tutorial on YouTube <https://youtu.be/_bUUwujPwac>`_.


.. _calibration-introduction:

Introduction to Bayesian calibration
------------------------------------

A calibration by trial and error ends with one set of parameter values and no statement about how reliable these values are. Bayesian calibration answers a more useful question: which parameter values are probable, given the measurements and their errors?

This page describes the calibration of a river model. A catchment in the hydrology mode is calibrated in the same way, but on the runoff and the sediment that were measured at its outflow lines (:ref:`calibration on the measured runoff <hydrology-calibration>`), and validated with another storm.

The user states for each calibration parameter the range in which its true value is expected. This range is the **prior** distribution. Bayes' theorem combines the prior with the measurements. Parameter values with which the model reproduces the measurements become more probable, and all others become less probable. The result is the **posterior** distribution of each parameter. A narrow posterior indicates that the measurements determine the parameter well. A posterior that is as wide as the prior indicates that the measurements contain no information about this parameter.

The direct evaluation of Bayes' theorem requires many thousands of model runs, which is not feasible for a model that runs for hours. HydroBayesCal therefore replaces the model by a **surrogate model**, in the following steps:

#. The numerical model is run for a limited number of parameter combinations that are spread evenly over the prior ranges (30 by default, a Sobol sequence).
#. A Gaussian process emulator is trained with these runs. The emulator is a statistical model that predicts the result of the numerical model for any parameter combination within a fraction of a second, together with the uncertainty of its own prediction (Rasmussen and Williams 2006).
#. The emulator is evaluated for thousands of random parameter combinations from the prior ranges, the **prior sample**. The posterior distribution is the part of this sample that agrees with the measurements, within their errors.
#. **Bayesian active learning** scores 2,000 unused combinations of the prior sample by how much one run of the numerical model there would change the posterior, and selects the highest score (Oladyshkin et al. 2020). The model is run for this combination, and the emulator is trained again. The selected runs gather where the posterior is, because the score favors combinations whose predictions come close to the measurements, but they are taken from the prior sample, not drawn from the posterior.
#. Steps 3 and 4 are repeated until the selected number of runs is reached (50 by default).

In this way, a few dozen model runs are sufficient where a direct Bayesian calibration would require thousands. The prior sample is drawn with a fixed seed (``random_seed`` in the emitted ``config_Telemac.py``), so a repeated calibration or a restart gives the same posterior. ``calibration-report.json`` lists under ``sampling`` how many parameter sets each step used and where they come from. The calibrated value of a parameter is the tallest bar of its posterior histogram; HydroBayesCal's log gives the median of bootstrapped histogram peaks instead, which can differ a little. Applications to reservoir models are documented by Mouris et al. (2023) and Schwindt et al. (2023).

.. _calibration-ground-truth:

Ground truth data setup
-----------------------

Field measurements are called ground truth. Where the measurements have not been taken yet, the :ref:`survey planner <help-survey-planner>` at the end of this section determines where the calibration needs them. aXqua accepts measurements in a workbook with a fixed structure, which is called the calibration target template. Create it for a case with:

.. code-block:: text

   axqua targets <case-file>

The command writes the workbook ``calibration-target-data.xlsx`` into ``user-sources/ground-truth/``. Its sheets are:

.. list-table::
   :header-rows: 1
   :widths: 24 76

   * - Sheet
     - Content
   * - ``hydraulics``
     - One row per measurement point: velocity components, their fluctuations, water depth and bed elevation. The velocity magnitude and the turbulent kinetic energy are computed by formulas in the sheet.
   * - ``morphodynamics``
     - Grain sizes (d16 to d90) and the fraction of fine sediment per sample. The measured bed change is filled in automatically from the DEM of difference (:ref:`case-morphodynamics`).
   * - ``parameters``
     - The calibration parameters with their lower and upper limits, selected from a list of available TELEMAC and GAIA parameters.

Each row has an ID. The positions of the measurements are read from a point layer that contains the same IDs, so that coordinates do not have to be typed in. Enter the workbook and the point layers in the case file:

.. code-block:: yaml

   ground_truth:
     targets:
       file: user-sources/ground-truth/calibration-target-data.xlsx
       hydraulics_positions: user-sources/geodata/measurement-points.gpkg
       sediment_positions: user-sources/geodata/sediment-samples.gpkg
       join_key: ID

Then repeat the preprocessing, which compiles the measurements into the tables that the calibration reads. The IDs have to be unique within a sheet. Measurements of several survey days whose numbering restarts at zero therefore need distinct IDs.

Two alternatives to the workbook exist. ``ground_truth.measurements`` names a table that the user compiled, with the coordinates x, y and z in the first three columns and one column per measured quantity. ``ground_truth.sources`` lists original instrument files together with the point layer of their positions, which aXqua compiles into such a table.

**Measurements in one layer or table.** If the measured values and their positions already exist in one file, this file is sufficient. Enter it as a source of the kind ``points``:

.. code-block:: yaml

   ground_truth:
     sources:
       - category: hydraulics
         kind: points
         positions: user-sources/ground-truth/velocity-measurements.gpkg

The file is a point layer (GeoPackage, shapefile or GeoJSON) in any coordinate reference system, or a table (CSV file or Excel workbook) with the columns ``x`` and ``y`` in the coordinate reference system of the case. aXqua recognizes the following column names, in upper or lower case and with or without a unit in square brackets or parentheses, for example ``v(x) [m/s]`` or ``v_x (m/s)``:

.. list-table::
   :header-rows: 1
   :widths: 44 56

   * - Quantity
     - Column names
   * - Coordinates of a table
     - ``x`` and ``y``, or ``easting`` and ``northing``
   * - Velocity components in m/s
     - ``u``, ``v``, ``w``, or ``v(x)``, ``v(y)``, ``v(z)``, or ``v_x``, ``v_y``, ``v_z``, or ``VelX``, ``VelY``, ``VelZ``
   * - Total water depth in m
     - ``h``, ``depth``, ``water_depth`` or ``Total Depth``
   * - Depth of a reading below the water surface in m
     - ``MeasD`` or ``Meas. Depth``

The velocity magnitude that is compared with the model is computed from the horizontal components. The velocity of each measurement vertical is compared at 0.6 of the water depth above the riverbed. Where a layer contains several readings at one position, below and above that height, aXqua fits a logarithmic velocity profile to the readings at their measured heights and reads the velocity at 0.6 of the water depth above the riverbed off this profile. The profile is not extended beyond the readings: any other vertical (a single reading, readings all below or all above that height, or a velocity that does not grow with height) is represented by its reading nearest that height, which is moved there along a logarithmic profile with the roughness length of its own readings, or else with the median roughness length of the same survey. The measurement depth of a reading (*Meas. Depth* of a FlowTracker) counts down from the water surface. A reading without a recorded depth is taken to stand at 0.6 of the water depth above the riverbed and is used as it is. Points outside the model outline are left out of the calibration, and so are points less than 15 mesh nodes from an inflow or outflow line: there, the flow is what the boundary prescribes, not what the river does. aXqua names these points and the boundary they are close to in a warning, which the plugin shows when the results of the job are loaded, together with the remedy: *Increase ROI beyond the concerned liquid boundary.* A model outline that reaches further upstream or downstream than the measurements keeps them away from the boundaries. In the plugin, the files are entered in the case settings (*Open case settings...* on the *Case Setup* tab), page *Calibration and validation*, in the table *Measurement files* of the frame *Measurements*. *Add file...* adds a point layer or a table, and the column *Use for* assigns each file to the calibration or to the validation. A file for the validation needs the name of its flow situation and its discharge (:ref:`validation situation <validation-setup>`).

Velocity measurements with a SonTek FlowTracker2 are transferred into the ``hydraulics`` sheet with the script ``extract_flowtracker.py``, which aXqua places next to the workbook. Note that the velocity fluctuation is the standard deviation of the velocity samples. It is not the column ``VxErr`` of the instrument export, which is the standard error of the mean velocity.

.. _help-survey-planner:

**The survey planner.** Calibration can only determine a parameter where a measurement responds to it. A roughness zone without a measurement point is therefore not calibrated (:ref:`calibration-setup`), and a turbulence parameter is constrained by measurements in shear zones, not in the uniform flow of the main channel. The survey planner answers two questions before the field work: where does the calibration need measurements, and how long does the survey take? It places the measurements in the flow field of the model, so it requires a built case and a steady simulation at the discharge that is expected on the survey day (:ref:`help-hydraulics`). Open it with *Survey planner...* on the tab *Calibration & validation*. Its window has eleven tabs, which can be visited in any order:

.. list-table::
   :header-rows: 1
   :widths: 20 80

   * - Tab
     - Content
   * - *Survey*
     - The kinds of survey to plan, the calibration parameters with the rule that places their measurements, the number of measurements per parameter, and the result file to plan with (the steady run of the case, or the hydrology run of a case in the hydrology mode, unless another file is named).
   * - *Access*
     - The points where the surveyors reach and leave the river. *Set points on the map* creates ``survey-plan.gpkg`` with the layer ``access_points``, adds the layer to the map, and starts editing it. Click on the map to set a point and select its role: ``access`` (start and end of a wading survey, put-in of the kayaks, launch of the boat), ``leave`` (take-out of the kayaks), or ``takeoff`` (take-off point of the drone, if it is not the access point). *Save the points* ends the editing. *Draw areas on the map* and *Save the areas* do the same for the layer ``walkable_areas``, the polygons of dry ground that can be walked on, and *Draw bridges on the map* and *Save the bridges* for the layer ``crossings`` (see ground-based velocimetry below).
   * - *Ground-based*, *Airborne*, *Kayak*, *Boat*, *Temperature*, *Sediment*, *Soil*
     - The assumptions of each kind of survey, with the defaults described below. Every value can be changed.
   * - *Time and weather*
     - The survey day and the start of the working day (both optional), the longest working day, and the breaks. *Look up* reads sunrise, sunset, the weather forecast and what is known about the network coverage at the reach, and suggests a start time.
   * - *Plan*
     - *Plan the survey* computes the plan, adds its layers to the map, and lists the maps and factsheets, which open with a click.

.. figure:: ../img/gui-survey-planner.png
   :alt: The window of the survey planner with its tab Survey
   :width: 80%

   The tab *Survey* of the survey planner. (1) The tabs; those of the kinds of survey that are not planned are gray. (2) The kinds of survey to plan. (3) The calibration parameters, where each is measured and with how many points. (4) *Next* leads to the next tab.

The planner reads the calibration parameters from the case file and suggests a placement rule for each. It also lists every roughness zone of the zone map that the calibration does not name. Such a zone is selected if the case declares no calibration parameter yet, and is listed without being selected otherwise. Parameters that the case does not declare yet can be added with *Add parameter...*:

.. list-table::
   :header-rows: 1
   :widths: 26 74

   * - Rule
     - Where the measurements are placed
   * - *inside a roughness zone*
     - Inside one roughness zone, spread over the water depths and velocities that occur in it. This is the rule of every roughness parameter that belongs to a zone.
   * - *over the wetted model*
     - Spread over the wetted model, for a parameter that acts on the whole reach.
   * - *in shear zones*
     - Where the velocity changes most across the flow, such as the edges of recirculation zones. This is the rule of turbulence parameters.
   * - *in bends*
     - Where the streamlines curve most.
   * - *along the banks*
     - Along the banks, close to the wetted edge. A solid wall of the model counts as a bank where the water reaches it.
   * - *in shallow margins*
     - In the shallow margins that fall dry at a lower discharge.

No measurement is placed closer than 15 mesh nodes to an inflow or outflow boundary, because the flow there is prescribed by the boundary condition and not computed by the model. Six measurements are planned per parameter by default.

**Ground-based velocimetry.** A surveyor wades from the access point to each measurement vertical with a velocity probe, for example a SonTek FlowTracker2, and returns to the access point at the end of the day. The planner places verticals only in water that can be waded, orders the verticals into a short round, and routes the walk on a grid of 1 m cells with the water depths and flow velocities of the result. Terrain beside a river is often next to impassable (riparian forest, riprap, steep banks, private land), and the model contains no information about it. On dry ground, the walk therefore stays within a strip of 1 m along the wetted edge of the result, which is the wetted edge at the discharge of the survey day. This holds for gravel bars inside the model and for the banks outside it. Dry ground that can be walked on beyond the strip, such as a gravel bar, a path or a meadow, is drawn as a polygon in the layer ``walkable_areas`` (tab *Access*); the areas apply to dry ground only and do not lead the walk across water that cannot be waded. An access point that neither the strip nor an area connects to the water is joined to the nearest walkable ground by a straight line, and the plan issues a warning if this line is longer than 10 m, because nothing indicates that it can be walked. The strip ends at the inflow and outflow boundaries of the model, where the river continues, so the walk crosses the river only where the result shows wadeable water.

Many rivers cannot be crossed on foot at the discharge of the survey day. The plan then covers only the water on the side of the access point, and a warning states how much of the wadeable water is not reached and where an access point on the other bank would reach it. Set this second point with the role ``access`` as well. The surveyors then measure one bank, change to the other access point by road (30 min by default), measure the other bank, and return. If there is a bridge in the reach, draw it as a line from bank to bank in the layer ``crossings``, and the walk uses the bridge. A lower discharge, an airborne survey or a kayak survey are the alternatives. The defaults are:

.. list-table::
   :header-rows: 1
   :widths: 34 66

   * - Assumption
     - Default
   * - Wadeable water
     - Not deeper than 1.2 m. Up to a depth of 0.6 m not faster than 2 m/s, up to 0.9 m not faster than 1.4 m/s, and up to 1.2 m not faster than 1 m/s.
   * - Walking speed
     - 3 km/h on land and 1.5 km/h in the water with the current. Against the current 1 km/h in water deeper than 0.3 m, 0.5 km/h in water deeper than 0.5 m, and 0.1 km/h in water deeper than 0.8 m.
   * - Change of the bank
     - Over a bridge of the layer ``crossings`` at the walking speed on land, or by road to another access point in 30 min, including packing and unpacking. The faster way is used.
   * - Dry ground
     - Walked on within 1 m of the wetted edge and inside the walkable areas, nowhere else. The width of the strip is the setting *On land, no farther from the wetted edge than* on the tab *Ground-based*.
   * - Time at a vertical
     - 60 s for the water depth, and for every measured depth 40 s to set the probe to its height and 60 s of velocity averaging.
   * - Measured depths
     - One depth in water shallower than 0.3 m (at 0.6 of the water depth above the riverbed), two depths from 0.3 m (0.2 and 0.8), and three depths from 0.5 m (0.2, 0.6 and 0.8). The map shows the three kinds of verticals with different symbols.
   * - Velocity profiles
     - If a drone or kayaks survey the water surface in the same plan, at least 5 verticals with two or more measured depths lie in the water that is surveyed there (:ref:`surface velocity <help-surface-velocity>`).
   * - Pressure sensor
     - The pressure sensor of the probe is adjusted to the atmospheric pressure at the start and every 4 h. The map shows where.
   * - Positions
     - A second surveyor records the position of every vertical with a DGPS rover while the velocity is measured. The DGPS therefore delays the survey only where it loses its data reception.
   * - Surveyors
     - One surveyor with a probe. With more surveyors, every surveyor gets a walk path of their own, and the DGPS surveyor gets a separate path that visits their verticals. At most three probes per DGPS rover are recommended.
   * - Working day
     - 8 h at most, with a break of 10 min every 2 h and of 30 min every 4 h. A survey that does not fit into one day continues on the next day from the access point.

**Airborne velocimetry.** A camera drone hovers above the river and films tracers on the water surface. Particle tracking or particle image velocimetry (PTV or PIV) with `pXv <https://pxv.readthedocs.io/>`_ turns each video into the surface velocity of the filmed area, so one hover position replaces many verticals, also where the water is too deep or too fast to wade. The planner assumes a DJI camera drone with the camera pointing straight down and plans the hover positions, the flight height above the water surface (40 m by default, 120 m at most), the heading of the frame, the duration of each video (180 s), the route, and the battery changes. The factsheet lists the coordinates of every hover position, the flight settings, the size of the frame on the water, the size of a tracer in pixels, and hints on ground control points and on the calibration panel for the lens correction. The video shows the velocity of the water surface only, so plan a ground-based survey together with the flights: it places verticals for the velocity profile in the filmed water, and :ref:`surface velocity <help-surface-velocity>` describes how both become calibration points.

**Kayak drifter velocimetry.** A kayak that is not paddled drifts at the velocity of the water surface. A DGPS rover on the kayak that logs a position every 5 s therefore records the surface velocity along the drift line: only the horizontal position and the distance between two consecutive positions matter (Barker et al. 2018). The planner needs an access point and a leave point. It traces drift lines through the flow field of the model, computes the duration of a float from the modeled velocity, and marks patches faster than 3 m/s, which are to be avoided. Two kayakers are the default for safety reasons; a single kayaker floats the reach twice. A break of 10 min is planned every 2 h, and only a DGPS that loses its connection delays a float. The method is efficient for long reaches, but it requires a pick-up at the leave point and the transport of the kayaks. Velocities measured at a few points with an ADV or an ADCP relate the surface velocity to the depth-averaged velocity and support the validation.

.. _survey-boat:

**Boat-based velocimetry (ADCP).** Lakes, reservoirs, estuaries and rivers too deep to wade are surveyed from a boat with an acoustic Doppler current profiler (ADCP). The planner places two kinds of measurement:

.. list-table::
   :header-rows: 1
   :widths: 20 80

   * - Measurement
     - What the plan assumes
   * - Station
     - The boat holds its place while the ADCP averages the velocity profile. Slow water needs more pings for the same relative error, so a station lasts until the mean reaches 10 % of the velocity of the model, at least 2 min. One ping has an error of 0.1 m/s in one cell, an assumption: take the value of your instrument from its specification or planning software. Water that needs more than 20 min (slower than about 0.03 m/s with these values) is no velocity target. A warning names the parameters that have no station for this reason, and they are calibrated with water levels and the discharge instead.
   * - Transect
     - The boat crosses every inflow and outflow in pairs of transects in opposite directions, at 0.5 m/s, until all transects of one section together last 720 s (Mueller et al. 2013). They measure the discharge that the model prescribes or computes there.
   * - Water the ADCP does not measure
     - The top of the water (the depth of the transducer and the blanking distance, 0.3 m together) and the water just above the bed, where the echo of the side lobes from the bed hides about 6 % of the depth for beams 20 degrees from the vertical. A station therefore measures the velocity at 0.6 h above the riverbed only where the water is at least 0.75 m deep, and the plan places stations only there.
   * - Route
     - Over water at least 0.5 m deep and around islands, at 8 km/h, from the access point, where the boat is launched every day (30 min with the compass calibration and a test of the ADCP), and back.

If a drone or kayaks survey the water surface in the same plan, 5 stations measure the velocity profile in that water (:ref:`surface velocity <help-surface-velocity>`). Reading the files of an ADCP into calibration points is not yet available; export the profiles of the stations as a table with position, depth and velocity per cell.

In a lake or a reservoir, that is a case that starts from a level water surface or computes layers of different temperature, the plan adds notes: only the margins can be waded, a kayak drifts with the wind rather than with the flow of the model, and the water surface that a drone films moves with the wind more than with the throughflow. The steady run of the model has no wind, so survey on a calm day and record the wind.

**Water temperature.** The planner sorts the wetted reach into four kinds of water: slow or fast (limit 0.2 m/s) and shallow or deep (limit 0.3 m). Slow, shallow water warms up in the sun within an hour, while deep, fast water keeps the temperature of the river upstream, so every kind of water that occurs gets at least one point. The points are either fixed loggers that stay in the river or the readings of a mobile probe that is moved from point to point. The walk to the points follows the rules of the ground-based survey, including the strip along the wetted edge, the walkable areas, the bridges and further access points.

The temperature model (:ref:`hydraulics-temperature`) needs more data than the points inside the reach, and the plan and its factsheet account for them:

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - Data
     - Requirement
   * - Temperature of every inflow
     - The model reads it as an input over the whole period. The planner therefore places one more logger at every inflow, in well-mixed water where most of the discharge passes, and one at the outflow, which shows how much the reach changes the temperature. These loggers stay in the river even if a mobile probe reads the other points, because the river warms during a round with the probe.
   * - Discharge of every inflow
     - Over the same period, for example from a gauging station.
   * - Weather
     - Air temperature, humidity and global radiation of a station nearby, at least hourly. Wind and air pressure improve the result.
   * - Shade
     - A surface model with trees and buildings, if they shade the water.
   * - Loggers
     - An accuracy of 0.2 °C, a reading every 10 min and a period of 7 days by default. Intervals of several hours miss the highest temperature of the day (`Dunham et al. 2005 <https://www.fs.usda.gov/rm/pubs/rmrs_gtr150.pdf>`_, `Heck et al. 2018 <https://pubs.usgs.gov/publication/tm3A25>`_). Compare all loggers in one water bath before and after the campaign.
   * - Protection from the sun
     - A white tube that is open to the flow. In shallow, still water, the sun raised the reading of unprotected loggers by 0.4 °C on average and by up to 1.6 °C (`Johnson and Wilby 2013 <https://doi.org/10.3390/w5041622>`_).
   * - Deep, slow pools
     - Two sensors, one near the bed and one near the surface, in slow water deeper than 1 m, because such a pool can be stratified while the 2D model computes the mean over the depth.
   * - Second period
     - A validation needs measurements from a period with other weather or another discharge.

Not every reach can be used to calibrate a temperature model. On a short or deep reach, the water leaves the model before the sun warms it noticeably, and loggers in the main channel only repeat the temperature of the inflow. The planner estimates the largest warming between inflow and outflow around noon of a clear day from the water depth, the residence time and the heat flux through the water surface. It warns if this warming is less than three times the accuracy of a logger. Slow, shallow margins and side arms warm more, so the plan then puts only one point into each kind of fast water and the others into slow water. A longer reach or a lower discharge gives a stronger signal.

Thermal images from a drone show the temperature of the water surface only. The sensors drift during the flight (`Dugdale et al. 2019 <https://doi.org/10.1002/hyp.13395>`_), and the images need loggers in the water to be corrected. In a side channel with 24 loggers, an error of 0.53 °C remained after such a correction (`Collas et al. 2019 <https://doi.org/10.3390/rs11202367>`_). They help to find cold or warm patches before the loggers are placed, but do not replace loggers.

.. _survey-lake-temperature:

**Water temperature in a lake or a reservoir.** In still water, that is a case that starts from a level water surface or computes layers of different temperature (:ref:`layers in a lake <hydraulics-layers>`), the temperature changes with the height above the bed more than from place to place, and most of the water cannot be waded. The plan then measures from the boat (settings of the tab *Boat*) instead of sorting the water into four kinds:

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - Data
     - Plan
   * - Thermistor chains
     - A chain of loggers anchored on the bed stays in the lake for the whole period the model computes, because layers form and break up over weeks. The first chain stands at the deepest point, where the layers are thickest (`de Eyto et al. 2016 <http://eprints.dkit.ie/id/eprint/517>`_); further chains (*Thermistor chains*) stand in other deep water, and one more chain in front of every outflow, because the height from which an outflow draws its water sets the temperature it releases. Where a chain already stands within 15 mesh edges of an outflow, as at the dam of a reservoir whose deepest point lies there, that chain serves the outflow as well.
   * - Heights of the sensors
     - The heights follow the lake profile of the EPA (`Baker et al. 1997 <https://archive.epa.gov/emap/archive-emap/web/pdf/field_fo.pdf>`_): a reading at the surface, at 1.5 m and 2 m, every meter down to 15 m and every 5 m down to 50 m from the surface, and 1 m above the bed; where the water is at most 3 m deep, every 0.5 m. The form does not say how deep the surface reading is and ends at 50 m: aXqua puts the top sensor 0.5 m under the water surface, so that it stays in the water when the level drops a little, and adds a sensor every 10 m below 50 m. Both are assumptions. The plan gives them as heights above the bed at the water level of the model, and the sensors of a chain stay at those heights above the bed while the water level changes. Note the water level at the outflow over the whole period.
   * - Profiles from the boat
     - A probe lowered on a cable reads a profile at each place (*Profiles from the boat*), spread over the water at least 0.3 times as deep as the deepest point, with the Secchi depth at each. Where the temperature changes by 1 °C per meter or more (the metalimnion), read every meter.
   * - Secchi depth
     - The depth at which a white disk lowered into the water disappears; take the mean of the depths where it disappears and where it reappears. How fast the light fades with the depth (``heat.light_extinction``) is then about 1.7 divided by the Secchi depth (Poole and Atkins 1929).
   * - Inflows and outflows
     - A logger in every inflow, from the boat or, where the water is too shallow for the boat, by wading or from the bank; the temperature and the discharge of every inflow and the water level at the outflow over the whole period.
   * - Weather
     - Wind speed and direction at the height the case expects (``heat.wind_height``, 10 m), air temperature, humidity and global radiation, at least hourly, from a station on a raft or at an open shore. Over a lake the wind mixes the upper layer, so a station behind trees or buildings is of little use.

The route of the boat joins the chains, the profiles and the loggers in the inflows that the boat reaches, from the access point and back; the map shows the chains as squares, the profiles as circles and the loggers as triangles. The settings *Anchoring one chain* (30 min) and *One profile takes* (10 min) set the time at each place.

**Riverbed sediment.** A simulation of sediment transport (:ref:`help-morphodynamics`) needs the grain sizes of the whole riverbed, and a calibration of it needs a second survey after a flood, because it compares a simulated change with a measured change. The planner covers both:

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - Data
     - Plan
   * - Grain sizes of the whole riverbed
     - The flow sorts the sediment: stones stay where the current is strong, and fine sediment settles where it is weak. The planner sorts the wetted riverbed into three equal areas of weak, medium and strong current by the bed shear stress of the steady run and adds the dry riverbed beside the water. Every part gets at least one of the 12 places, and the places are spread over the roughness zones because the roughness of a zone follows from its grain size.
   * - Dry riverbed
     - Photos that an algorithm evaluates, such as `GRAINet <https://doi.org/10.5194/hess-25-2567-2021>`_, which needs approximately 0.25 cm per pixel (a drone 10 m above the ground). The algorithm has to be checked for the sediment of the reach, so stones are also counted at two of these places. Draw gravel bars as walkable areas, or the plan cannot reach them.
   * - Riverbed under water
     - Counts of 400 stones by hand in water up to 0.6 m deep, because photos through water do not work. 400 stones determine the median grain size to within approximately 10 %, and 100 stones have nearly twice this error (`Bunte and Abt 2001 <https://www.fs.usda.gov/rm/pubs/rmrs_gtr074.pdf>`_). In deeper water, samples need a boat and a grab sampler. The plan states how much of the riverbed cannot be sampled by hand.
   * - Fine sediment
     - Four samples for sieving in calm water, where fine sediment settles. The largest grain sets the mass of a sample: 11 kg for 20 mm. Larger stones are sorted out and weighed in the field.
   * - Second survey
     - One of three: elevations at 20 fixed points with a DGPS, a second terrain model, or the fine sediment at the same places. Choose the fine sediment if the riverbed stays in place and only fine sediment moves.
   * - Check points
     - Ten points on ground that cannot have moved, such as a road, a bridge or a wall, measured in both surveys.

An elevation difference is a change of the riverbed only if it is larger than the errors of both surveys together. The smallest detectable change is :math:`1.96 \sqrt{\sigma_1^2 + \sigma_2^2}` at a confidence of 95 %, with the vertical standard deviations :math:`\sigma_1` and :math:`\sigma_2` of the two surveys (`Lane et al. 2003 <https://doi.org/10.1002/esp.483>`_, `Wheaton et al. 2010 <https://doi.org/10.1002/esp.1886>`_). Two DGPS surveys with 0.03 m each detect changes larger than 0.08 m, whereas a DGPS survey compared with a terrain model with an error of 0.1 m detects only changes larger than 0.2 m. The elevation points are therefore measured twice, before and after the flood.

.. admonition:: Check points show errors that look like erosion
   :class: important

   If the DGPS is set up differently in the second survey, for example with another reference station or rod height, all elevations shift by the same amount. This looks like erosion or deposition along the whole reach. Compare the check points first: with ten check points, their mean difference must be smaller than 0.03 m. Otherwise, do not use the elevation differences.

The grain sizes are entered in the tab ``morphodynamics`` of the table of calibration targets (``axqua targets``).

.. _survey-lake-sediment:

**Sediment of a lake or a reservoir.** A lake or a reservoir catches the sediment of its inflows: the coarse part settles where an inflow enters, and the fine part spreads and settles on the deep bed, partly transported there by turbid water that flows along the bed (:ref:`turbid water <hydraulics-turbid-water>`). In still water, that is a case that starts from a level water surface or computes layers of different temperature, the plan takes everything from the boat (settings of the tab *Boat*) and uses the frame *In a lake or a reservoir* of the tab *Sediment*:

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - Data
     - Plan
   * - Fine sediment that enters and leaves
     - A turbidity logger in every inflow and in front of every outflow, recording over the whole period, with water samples beside each (*Water samples beside each turbidity logger*, 3). The concentration of the samples turns the turbidity into a concentration; that relation holds only for the site and the range of conditions sampled (`Rasmussen et al. 2009 <https://pubs.usgs.gov/tm/tm3c4/>`_), so take samples at low and at high discharge. What leaves through the outflow shows how much of the inflowing sediment the lake keeps.
   * - The bed
     - Grab samples from the boat (*Places whose grain size is determined*), spread over the position and the depth of the bed that the boat reaches and over the roughness zones. Their grain sizes and the dry density of the deposit, from a sample of known volume, are inputs of the sediment model.
   * - What settles
     - Sediment traps anchored on the bed (*Sediment traps*, 3): the first at the deepest point, where fine sediment collects, the next in front of each inflow, the largest inflow first, the others spread over the deep water. They are emptied on a later trip, and the dry mass over the area of the opening and the time in the water is the deposition. `Bloesch and Burns (1980) <https://doi.org/10.1007/BF02502505>`_ reviewed the shape and placement of traps.
   * - A second point in time
     - *Measured again after a flood*: the same depths sounded again from the boat (``points``), a second bathymetry (``dem``), or the grab samples taken again at the same places (``fines``).

A difference of two soundings counts only where it is larger than what both can produce. The standard S-44 of the International Hydrographic Organization (Edition 6.0.0, Table 1) gives the largest total vertical uncertainty of a sounding at 95 % as :math:`\sqrt{a^2 + (b\,d)^2}` at the depth :math:`d`, with :math:`a` = 0.25 m and :math:`b` = 0.0075 for the Special Order, 0.5 m and 0.013 for the Orders 1a and 1b, and 1.0 m and 0.023 for the Order 2. Two soundings of the same order show a change only where it is larger than :math:`\sqrt{2}` times that: 0.36 m in 5 m of water for the Special Order, 0.71 m for the Order 1a. A reservoir fills by such amounts in years rather than in one season, so the plan warns when *Smallest change of the bed to detect* is smaller, and the traps measure what settles in weeks. Set *Order of the soundings* to the order the survey company guarantees.

.. note::

   Reading the soundings, the trapped masses and the turbidity loggers into calibration targets is not yet available.

.. _survey-soil:

**Soil, rain and runoff of a catchment.** A case in the :ref:`hydrology mode <help-hydrology>` computes the runoff of a storm with the Green-Ampt infiltration, which needs for every soil and land cover the saturated hydraulic conductivity :math:`K_s`, the porosity, the suction at the wetting front, and the soil moisture at the start of the storm. Its result is the runoff that leaves through the outflow lines, and that runoff is what the model is compared with. Nobody can measure the soil everywhere in a catchment of several square kilometers, so this survey measures each quantity as often as the mean of a part of the catchment needs, from spreads published for real fields. The plan rests on the hydrology run of the case (``r2d-hydrology.slf``), on its soil zones and :ref:`land cover <hydrology-land-cover>`, and on the volumes through the outflow lines that the hydrology report writes into ``boundary-volumes.csv``. It is refused for a case that is not in the hydrology mode, and the water surveys of a case in the hydrology mode get a note that the last printout of a storm is no steady flow.

The catchment is divided into parts, each a soil zone with one land cover. Sealed ground and land cover without infiltration (buildings, roads, water) are not surveyed, a part smaller than 5 % of the ground that infiltrates is left out, and at most 4 parts are surveyed, the largest first. The plan names every part it leaves out.

.. list-table::
   :header-rows: 1
   :widths: 24 76

   * - Data
     - Plan
   * - Soil moisture at the start of a storm
     - A reading of a handheld probe in the top 6 cm at every place. The number of readings that gives the mean soil moisture of the catchment within :math:`\delta` = 0.03 m³/m³ at 95 % is :math:`N = (t\,\sigma / \delta)^2`, with Student's :math:`t` for :math:`N - 1` degrees of freedom and :math:`\sigma` the standard deviation of soil moisture over an area of the size of the catchment. Famiglietti et al. (2008) measured :math:`\sigma` = 0.036 m³/m³ over 2.5 m and 0.071 m³/m³ over 50 km, which gives about 12 readings for a field of 6 ha and 15 for 64 ha (Jacobs et al. 2004 needed 3 to 32 per field of 800 m by 800 m for 0.02 m³/m³). Every part gets at least 3 places. All readings are taken first, within a few hours, because the soil dries from one hour to the next; the plan warns when they take more than 4 h. A logger near the center of the largest part records the moisture through the season and gives it at the start of every storm: a place whose moisture follows the mean of the field exists in most fields (Vachaud et al. 1985).
   * - :math:`K_s`
     - Infiltration tests with a single ring after the Beerkan method (Lassabatère et al. 2006), which also gives the retention curve. :math:`K_s` spreads over orders of magnitude, so the plan asks for the geometric mean of each part within a factor :math:`f` = 2 at 95 %: :math:`n = (t\,s / \ln f)^2` tests, with :math:`s = \sqrt{\ln(1 + CV^2)}` the standard deviation of :math:`\ln K_s` for the coefficient of variation of 77.3 % that Usowicz and Lipiec (2021) measured on 216 cores. That is 7 tests per part, and 4 for a factor of 3.
   * - Porosity, texture and the moisture probe
     - Soil cores of 100 cm³. The bulk density :math:`\rho_b` gives the porosity :math:`1 - \rho_b / \rho_s` with :math:`\rho_s` = 2.65 g/cm³, the texture gives the suction at the wetting front (:ref:`hydrology-data-setup`), and the moisture of the core, weighed before and after drying, calibrates the probe, which is read beside it. 6 cores per part give the porosity within 0.05 m³/m³ for the coefficient of variation of the bulk density of 8.9 % that the same study found.
   * - Rain
     - A rain gauge in the open nearest the middle of the catchment, on ground that infiltrates and is not covered by trees or buildings in the land cover. The rain of the model is uniform in space.
   * - Runoff
     - A runoff station at every outflow line that drains at least 20 % of the runoff of the hydrology run, at the node of the line where the run had its highest water depth. An outflow line over which the water leaves along a whole edge of a field (outlet ``overfall``) cannot be gauged as a whole; the plan says so and suggests a ditch or a gutter along a part of it. Without ``boundary-volumes.csv``, every outflow line gets a station.
   * - Erosion
     - Where the case computes sediment transport: two terrain models, before and after the season, with 6 control points spread over the catchment, on sealed ground where there is some and as marks set for the survey elsewhere. Two models with a vertical error of 0.03 m each show changes from :math:`1.96 \sqrt{0.03^2 + 0.03^2}` = 0.083 m, as for the riverbed above: sheet erosion of millimeters does not show, rills and gullies do.

The places of a part lie at the centers of compact pieces of equal area into which the part is divided (spatial coverage sampling by k-means, Walvoort et al. 2010), at least 10 m from the outline of the model, because headlands and edges of a field are compacted. The logger takes the place nearest the center of its part. The walk goes straight across the fields from the access point at 3 km/h. All places are read for soil moisture first, then the cores and tests follow in the order of the labels, with the rain gauge, the runoff stations and the control points where they lengthen the walk least. A surveyor runs three rings at the same time, so a test of 60 min keeps them 20 min at its place. The times per reading (1.5 min), core (15 min), test (60 min), logger and rain gauge (60 min each) and runoff station (120 min) are assumptions, not values from a source. On the made-up field of the tests (6 ha, two soils, cropland and grassland), the plan has 28 places and takes one surveyor 4 working days, most of them for the 28 infiltration tests. The runoff of one storm calibrates the model; the runoff of another storm is the second dataset that validates it (:ref:`calibration-setup`).

.. code-block:: text

   axqua survey plan <case-file> --kinds soil --start 08:00

.. note::

   Reading the soil moisture, the cores, the infiltration tests and the runoff into the case and into a calibration is not yet available.

**Time, weather and network coverage.** Without a start time, the timetable of a plan starts at 00:00 and states durations. With the survey day and *Look up*, the planner computes sunrise and sunset for the reach, reads the weather forecast from `Open-Meteo <https://open-meteo.com/>`_, and suggests a start time that keeps the working day within daylight and out of rain and strong wind. With a survey day and a start time, the working day ends at sunset at the latest, and a start time after sunset is refused unless *End before sunset when the day is known* is cleared. For the network coverage it names the coverage map of the national regulator and the real-time correction services of the DGPS for Germany, Switzerland, France, Austria, Italy, the Netherlands, the Czech Republic, Denmark, Sweden, Canada, China and the United States. In Switzerland it also reads the coverage model of the Federal Office of Communications at the reach, and everywhere it counts the mobile masts that OpenStreetMap shows within 5 km. Neither is a measurement of the reception on the river, so every factsheet states where its information comes from and asks the surveyors to check the coverage before the survey. The check box for the look-up can be cleared on a computer without internet access; the plan then contains sunrise and sunset only.

**The plan.** *Plan the survey* writes the folder ``axqua-case/calibration-validation/survey-plan/``:

.. list-table::
   :header-rows: 1
   :widths: 34 66

   * - File
     - Content
   * - ``survey-plan.gpkg``
     - The layers that QGIS shows: the access points, the walkable areas, the bridges (``crossings``), the verticals (``flowtracker_points``), the walk paths with their direction (``walk_paths``; a change by road has the kind ``road``), breaks, pressure adjustments and battery changes (``survey_events``), the hover positions, frames and route of the drone, the drift lines of the kayaks with the patches to avoid, the stations, transects and route of the boat (``boat_stations``, ``boat_transects``, ``boat_route``), the temperature points with the four kinds of water (in a lake the chains, profiles and loggers, whose route is in ``boat_route`` with the survey ``temperature``), the places of the sediment survey (``sediment_points``; in a lake the grab samples, traps, turbidity loggers and depths, whose route is in ``boat_route`` with the survey ``sediment``), and the places, stations and parts of a catchment (``soil_points``, ``soil_parts``; the walk is in ``walk_paths`` with the survey ``soil``).
   * - ``survey-map-<kind>.pdf`` and ``.png``
     - One map per kind of survey on an A4 sheet.
   * - ``survey-factsheet-<kind>.odt``
     - One page per kind of survey for the field: the plan in numbers, the timetable with start, breaks and end, sunrise, sunset and weather, the network coverage, the assumptions, and hints for the field work.
   * - ``pxv-station-<number>.yaml``
     - One project file for pXv per hover position, with the coordinate system, the height of the take-off point above the water, the number of frames to skip, and the size of the tracers in the picture.
   * - ``survey-plan.json`` and ``survey-settings.json``
     - Every number of the plan, and the assumptions it is based on. The wizard starts with the assumptions of the last plan.

The access points, the walkable areas and the bridges are kept when a survey is planned again; all other layers are replaced. The layers are replaced only after the maps and factsheets of the new plan have been drawn, so a plan that fails leaves the previous plan in place. A kind of survey that cannot be planned, for example a kayak survey without a leave point, does not stop the others and is listed with its reason. The same plan is available in the terminal:

.. code-block:: text

   axqua survey init <case-file>
   axqua survey plan <case-file> --kinds ground,kayak --date 2026-06-15 --start 08:00

The plan holds for the discharge of the simulation it was computed with. Run the steady simulation again if the discharge on the survey day differs considerably, and move a vertical in the field where the water is deeper or faster than planned. After the survey, the measured values and positions are entered as ground truth as described above.

.. _help-surface-velocity:

**Surface velocity into calibration points.** A drone video and a drifting kayak measure the velocity at the water surface only. The calibration compares the model with the velocity at 0.6 of the water depth above the riverbed, which is lower, so a surface velocity must not be used as it is. After the survey, *Surface velocity...* on the tab *Calibration & validation* converts it. Select the GeoPackage that pXv wrote, and the file with the velocity profiles if the measurement files of the case do not name it yet. *Convert* calculates the velocity at 0.6 of the water depth :math:`h` from the surface velocity with the logarithmic velocity profile:

.. math::

   \frac{u(0.6\,h)}{u(h)} = 1 + \frac{\ln 0.6}{\ln(h / z_0)}

The water depth comes from the steady run of the case, and the roughness length :math:`z_0` is the median of the verticals measured at two depths or more. With a depth of 0.5 m and a roughness length of 5 mm, the velocity at 0.6 of the depth is 0.89 times the surface velocity.

.. important::

   The ratio depends on the shape of the velocity profile, and the video does not show it. Measure at least 5 verticals at two depths or more in the filmed water on the same day. The window compares the converted velocities with these verticals and warns if the profiles are not logarithmic, if both differ by more than 15 %, or if the directions do not agree. A difference that is the same everywhere usually comes from a wrong flight height above the water.

Without measured profiles, the roughness length is assumed from the bed roughness of the case. The result then has larger errors and a warning, because the ratio of the depth-averaged velocity to the surface velocity varies between approximately 0.7 and 0.9 in natural rivers (`Hauet et al. 2018 <https://doi.org/10.1051/e3sconf/20184006015>`_). Water shallower than 30 roughness lengths is left out, because the logarithmic profile does not apply there.

.. figure:: ../img/gui-surface-velocity.png
   :alt: The window Surface velocity with the result of a conversion
   :width: 70%

   The window *Surface velocity* with made-up velocities for the example case ``example-isar``. (1) The surface velocities from pXv. (2) The velocity profiles, only if the measurement files of the case do not name them yet. (3) The result, with what to check first. (4) The figure of the comparison, and the button that adds the points to the case.

The window writes the folder ``axqua-case/calibration-validation/surface-velocity/`` with the points (``<name>-at-0.6h.gpkg``), a figure of the profiles and the comparison (``<name>-check.png``), and a report. Neighboring velocities of one video are not independent measurements, so averages over small areas become at most 40 points. *Add to the measurement files...* opens the case settings with the points entered. Give them a situation and a discharge if the video was not taken at the discharge of the case, then save. The points have no water depth, so they calibrate the velocity only. In the terminal, the same is:

.. code-block:: text

   axqua survey surface <case-file> --field station-01-velocity.gpkg --verticals flowtracker.gpkg

.. _calibration-setup:

Bayesian calibration & validation setup
---------------------------------------

The ``calibration`` block of the case file defines what is calibrated against which measurements:

.. code-block:: yaml

   calibration:
     calibration_quantities: ["WATER DEPTH"]
     extraction_quantities: ["WATER DEPTH", "SCALAR VELOCITY"]
     measurement_error: 0.10     # used where no measured error is available
     # init_runs: 32             # runs for the first training of the emulator (default: 10 per parameter, a power of two)
     # max_runs: 100             # limit of the total number of runs (default: none, until the active learning converges)
     parameters:
       - {name: zone1, min: 0.05, max: 0.50}   # ks of roughness zone 1 [m]
       - {name: zone2, min: 0.10, max: 1.00}   # ks of roughness zone 2 [m]

``calibration_quantities`` are the calibration targets. The names are those of the TELEMAC result variables: ``WATER DEPTH``, ``SCALAR VELOCITY``, ``TURBULENT ENERG.`` (requires the k-epsilon turbulence model) and ``CUMUL BED EVOL`` (requires GAIA).

``parameters`` lists the calibration parameters with the limits of their prior ranges. The name ``zone<N>`` refers to the roughness of zone N. A name that starts with ``gaia`` refers to a GAIA keyword, for example ``gaiaCLASSES SHIELDS PARAMETERS 1`` for the critical Shields parameter of the first grain size class. Parameters that are selected in the ``parameters`` sheet of the workbook are added to this list.

Select wide but physically plausible limits. If the posterior of a parameter accumulates at one of its limits, the true value probably lies outside the range, and the calibration has to be repeated with a wider range.

**The number of simulations.** The calibration first simulates ``init_runs`` sets of parameter values spread over the prior ranges (the initial design) and trains the surrogate model on them. The active learning then adds one set per iteration. Where the case file sets no ``init_runs``, aXqua uses 10 sets per calibration parameter, the sample size that Loeppky et al. (2009) recommend for the initial design of a computer experiment to which a Gaussian process is fitted, rounded up to the next power of two. The sets are drawn from a Sobol sequence, whose points cover the ranges evenly only at 16, 32, 64, 128 or another power of two. Two or three parameters thus get 32 initial sets, and four to six parameters 64. HydroBayesCal grows the initial design in blocks and checks after each block whether the surrogate model is sufficient, by how well it predicts each simulation it was not trained on and by whether the posterior still changes between blocks (``adaptive_init_runs``). aXqua makes the first block as large as the rule, so the design never stops below it; a larger ``init_runs`` in the case file is the limit up to which the design grows where the check fails. The active learning then continues until it converges (see *Did the active learning converge?* below), without a limit on the number of iterations unless the case file sets ``max_runs``. In a calibration at several discharges, each set is simulated once per situation, so 64 initial sets in three situations are 192 simulations. A case file with fewer initial sets than the rule is calibrated as set, with a warning in the results of the job. The numbers of a calibration are written to ``run-budget.json`` next to its HydroBayesCal configuration.

**The outflow level as a calibration parameter.** The outflow level comes from the rating of the outflow cross-section (``outflow_condition: stage_discharge``) or is prescribed (``elevation``). Where the water level of the reach is held up by a control that the terrain model does not resolve, or by one downstream of the model, that level is too low, and no roughness within its range raises the water level at the measurement points. ``outflow_offset`` adds the outflow level to the calibration parameters as an offset in meters to the level of the rating. Every situation keeps the level of the rating at its own discharge, and one offset is calibrated for all situations, as one roughness is:

.. code-block:: yaml

   calibration:
     outflow_offset: [0.0, 2.0]   # range of the offset above the rating level [m]

aXqua writes the TELEMAC routine ``user_sl.f`` into the folder ``user_fortran`` of the model folder, the folder HydroBayesCal rewrites; a case whose user Fortran folder has another name, or which holds a routine ``USER_SL`` of its own, cannot calibrate the offset. TELEMAC-2D calls the routine with every prescribed water level, and it adds the offset, raised linearly from 0 over the first 600 s of a run so that a run from the steady result does not start with a step at the outlet. A calibration run from the steady result therefore lasts 600 s longer, and no run that applies the offset lasts less than 1200 s, so that the offset has risen and the reach has settled before the run ends. The built steering file of the case is not changed: a calibration that would run it, or a ``calibration.control_file``, runs a copy named ``calibration2d-offset.cas``. HydroBayesCal sets the offset of each run in ``user_sl.f`` (parameter ``f.OUTFLOW_OFFSET``), and the validation runs with the calibrated offset. The *Survey planner* places no points of its own for the offset, because the water depths read at every vertical inform it. On the Inn reach KB15, the water level in the main channel at the September 2025 points was 0.45 m below the measured one at the level of the rating; an outflow level 1.31 m higher brought it to within 1 cm, while the water level over the patch upstream did not change. The offset is not yet available for TELEMAC-3D, for the outflow condition ``normal_depth`` and for outflow lines without a prescribed level (``free``).

**The energy slope at the outlet as a calibration parameter.** An offset moves the rating curve up by the same height at every discharge. Where the outflow level comes from the rating of the outflow cross-section (``outflow_condition: stage_discharge`` with ``rating_method: section``), the outflow level can instead be calibrated through the rating itself. The section rating is the normal depth of the section: Keulegan's law with the ks of the roughness zones and the bed slope of the reach. A water level held up by a control downstream of the model is a backwater, and in a backwater the energy slope at the outlet is much smaller than the bed slope. ``outflow_slope`` adds this energy slope to the calibration parameters, as a range in place of the bed slope; the window *Calibration parameters* (:ref:`Calibration parameters <help-calibration-parameters>`) writes it:

.. code-block:: yaml

   calibration:
     outflow_slope: [1.0e-5, 2.0e-3]   # range of the energy slope at the outlet [-]

The routine ``user_sl.f`` then holds the outflow cross-section and solves the rating for the discharge of each run (the sum of the ``PRESCRIBED FLOWRATES``) at the sampled slope. The level rises by the difference between the normal stage at that slope and at the bed slope of the reach, over the same 600 s ramp as the offset. One slope is calibrated for all situations, so the result is one stage-discharge curve, and the validation gets the level of that curve at its own discharge. HydroBayesCal samples the decimal logarithm of the slope (parameter ``f.OUTFLOW_LOG_SLOPE``), because the slope spans several orders of magnitude, and the calibration report shows the slope itself. The rules of the offset apply (the folder ``user_fortran``, TELEMAC-2D only), and a case calibrates either the offset or the slope, not both. A case with a rating curve of its own (``boundaries.stage_discharge``) cannot calibrate the slope, because its levels are not the normal stage of the section, and a run without a prescribed discharge stops with a message. On the Inn reach KB15 the outflow level that fits the September 2025 points, 1.31 m above the rating at 54.3 m³/s, needs either a ks of 10.7 m in the outflow section (a Manning's n of 0.21, which no river reaches) or an energy slope of 3.8·10⁻⁵ instead of the bed slope of 2.0·10⁻³. Within the measured discharges (46 to 55 m³/s) the offset and the slope give levels within 12 cm of each other; they part only at discharges that no measurement covers, where neither can be trusted without a measured water level.

.. _help-calibration-parameters:

**The window Calibration parameters.** The calibration targets are the measured quantities that the model is compared with (water depth and velocity); the calibration parameters are what the calibration varies so that the model reproduces them. On the tab *Calibration & validation*, the box *Calibration parameters* opens a window that sets them without editing the case file. Its four tabs can be visited in any order:

.. list-table::
   :header-rows: 1
   :widths: 22 78

   * - Tab
     - Content
   * - Roughness zones
     - The zones of the roughness table with their ranges, and whether they are calibrated. A zone without a range in the table is calibrated if ``calibration.parameters`` of the case file gives it one, and the window says so. The ranges of the table (columns ``ks_min`` and ``ks_max``, in meters for :math:`k_s`) and the column ``calibration`` are changed in the table itself (*Open the roughness table*); the window reads a changed table when you come back to it.
   * - Outflow level
     - Not calibrated, the energy slope at the outlet, or an offset of the outflow level. An option that the case cannot use is grayed out with the reason, for example a rating curve that is not the one of the outflow cross-section. The energy slope is suggested from 1·10⁻⁵ up to the bed slope of the reach, which the window shows. *Show the outflow levels* gives, for the discharge of every calibration situation, the level of the rating curve and the range of levels that the entered range sets; a smaller energy slope holds the water higher.
   * - Further parameters
     - Parameters that fit the case, with a typical range: the keywords of the TELEMAC module of the calibration, the conductivity of a gain-lose reach, and the GAIA coefficients of a case with sediment transport that need no class number. Tick a parameter to calibrate it, and adjust its range. Every parameter costs runs: a rule of thumb asks for ten TELEMAC runs per parameter.
   * - Save
     - What *Save* writes into the block ``calibration`` of the case file: ``outflow_slope`` or ``outflow_offset``, and the ticked parameters as ``parameters``. Entries of ``parameters`` for roughness zones are kept.

.. figure:: ../img/gui-calibration-parameters.png
   :alt: The window Calibration parameters with the roughness zones of a case
   :width: 70%

   The window *Calibration parameters* of the example case ``example-isar``. (1) The four tabs. (2) The roughness zones: zones 4 and 5 are calibrated, with ranges from the case file, and the others keep their value. (3) The button that opens the roughness table.

In a terminal, ``axqua calibration my-reach.axq-case --parameters`` lists the same, and ``--slope 1e-5 2e-3`` or ``--offset -0.5 1.5`` adds the outflow levels of a range.

**Which roughness zones are calibrated.** Before a calibration starts, aXqua counts the calibration points in each roughness zone that the roughness table calibrates (the points that the calibration uses, without those outside the model or near an inflow or outflow line). A point counts in the zone whose roughness the mesh gives it. Two rules follow from these counts:

* A zone **without a calibration point** is not calibrated. The measurements contain no information about its roughness, so its posterior would stay as wide as its prior, and the reported value would be a number that the data do not support. The zone keeps the value of the built model, the middle of its range.
* A zone whose water is **shallower than its largest ks** gets a smaller largest ks: when the median measured water depth at its points lies below ``ks_max``, ``ks_max`` is lowered to that depth. The logarithmic friction law of Nikuradse describes a flow that is much deeper than its roughness height. At a relative submergence h/ks below about 1, the roughness elements reach through much of the water column, and the resistance is the form drag of these elements, which the law does not describe. Below h/ks of about 0.09, TELEMAC limits the friction coefficient and prints ``EXTREMLY HIGH VALUE OF FRICTION``. If the lowered limit is not above ``ks_min``, the zone is not calibrated.

Both rules are reported as warnings and written to ``zone-plan.json`` next to the HydroBayesCal configuration. In the plugin, *Submit* on the *Calibration & validation* tab asks first when a zone is left out or its largest ks is lowered: *Calibrate only zones ...* starts the calibration with the zones listed, and *Abort and check the ground truth in QGIS* starts nothing and adds the roughness zones and the calibration points, labeled with their zone, to the map. In a terminal, ``axqua calibration <case-file>`` lists the points, the median measured depth and the decision for each zone without starting anything. On the Inn reach KB15, the first calibration varied zone 4, which has no measurement point, and zone 1, the main channel, with one point; both posteriors stayed nearly as wide as their priors.

.. _calibration-backwater:

**How far upstream the outflow level reaches.** The water level at the outflow boundary is an assumption of the model: the rating of the outflow cross-section, a measured rating curve or a fixed level. A change of this level spreads upstream and decays. Where measurement points lie within its reach, a calibration that keeps the outflow level fixed assigns an error of that level to the roughness. After the steady simulation, and again before a calibration starts, aXqua therefore estimates on the steady result how much of a change of the outflow level remains at each distance from the outlet. Every 10 m along the channel centerline, it computes the discharge, the wetted width, the mean depth, the Froude number Fr and the conveyance K of the cross-section with the friction law of TELEMAC. For a small change of the water level, the energy equation gives a decay rate of :math:`\kappa = 2 S_f (\mathrm{d} \ln K / \mathrm{d} z) / (1 - \mathrm{Fr}^2)` per meter upstream, with the friction slope :math:`S_f = Q^2 / K^2`; in a wide channel, this is approximately :math:`3.4 S_f / (h (1 - \mathrm{Fr}^2))`. A change therefore decays quickly where the flow is shallow and steep, passes almost unchanged through a deep and slow pool, and does not pass a cross-section with critical flow. The friction slope holds the bed friction only, while a 2D model also loses energy to turbulence, bends and the shape of the bed. aXqua therefore uses the slope of the energy line of the result where this is steeper, because the model itself loses that energy, and reports the estimate with bed friction alone as an upper bound. A measurement point takes the place along the centerline where the main channel has the water level of the point in the steady result. For a point in the main channel, this is its own cross-section. A point in a side arm, a patch or a pool behind a bar has the water level of the place upstream where its water joins the main channel, and a change of the outflow level reaches it only through that place; a point that is dry in the result takes the water level of the nearest wet node. A measurement point lies within the reach when at least 10 % of a change remains there, and aXqua names such points in a warning when the calibration does not vary the outflow level (``outflow_slope`` or ``outflow_offset``). The check writes ``backwater-reach.png``, ``backwater-reach.csv`` and ``backwater-reach.json`` next to the steady result and next to the HydroBayesCal configuration of a calibration; the figure shows the water level along the reach and the share of a change that remains, with the measurement points. The estimate holds for a small change: a rise that drowns a riffle changes the reach itself, which the check of a result with that level shows. On the Inn reach KB15 at 54.3 m³/s with the outflow level of the rating of the outflow cross-section, the riffle 350 to 400 m above the outlet reduces a change to 10 %, and less than 1 % reaches the measurement points 630 to 730 m above the outlet. With the outflow level raised by 1.2 m by a backwater (an energy slope at the outlet of 3.8·10⁻⁵ at 47.8 m³/s), the riffle is drowned, and up to 83 % of a further change reaches the 19 points in the main channel: a change of 5 % of the outlet depth (9 cm) moves the water level there by up to 8 cm, four times the error of the measured depths. The other 71 of the 90 points lie up to 0.95 m above the main channel beside them; their water level is set above the upper riffle, 835 to 885 m from the outlet, where 2 to 15 % of a change remains. Two validation runs at 47.8 m³/s whose outflow levels differ by 1.21 m (and whose roughness differs slightly) confirm this: the water level changed by 0.27 to 0.38 m at the 19 points in the main channel and by -3 to 0 cm at the other points. The estimate with bed friction alone gave up to 53 % at these points, because the riffle loses three to four times more energy in the model than its bed friction.

.. _validation-setup:

**Validation.** A validation examines whether the calibrated parameters describe the reach, or only the day on which the calibration data were measured. It therefore requires measurements that the calibration has not used and that stem from **another flow situation**: another discharge, measured in another survey.

All measurements of the ``ground_truth`` block are calibration data. aXqua does not withhold a part of them for a validation. The measurements of one survey are taken within a few hours in one flow field, and neighboring points are therefore not independent of each other. A model that predicts some of these points from the others (leave-one-out cross-validation, k-fold cross-validation or a random share) demonstrates that it interpolates within that flow field. It does not demonstrate that its roughness values hold at another discharge, at which other parts of the bed are wetted and other roughness elements are submerged.

The validation data are defined in the case file as a **situation**, with its measurements and its boundary values:

.. code-block:: yaml

   calibration:
     validation:
       - name: September 2025
         inflows: {1: 0.2, 3: 5.1}    # discharge [m3/s] per inflow of the model
         sources:
           - category: hydraulics
             kind: points
             positions: user-sources/ground-truth/september.gpkg

.. list-table::
   :header-rows: 1
   :widths: 26 74

   * - Entry
     - Meaning
   * - ``name``
     - A short name of the situation. It names the files of the validation.
   * - ``sources``
     - The measurements, in the form of the sources of the ``ground_truth`` block.
   * - ``prescribed_flowrate``
     - The total discharge of the situation in m³/s. For a model with several inflows, the discharge is distributed among them in the proportions of the calibrated case.
   * - ``inflows``
     - The discharge of each inflow in m³/s, for a reach whose branches conveyed another share of the flow. The inflows are identified by the number of their liquid boundary. ``axqua validation <case-file>`` lists the inflows of the model with the discharge of each in the calibrated case.
   * - ``prescribed_elevation``
     - The water level at the outflow in m, for a case with ``outflow_condition: elevation``. With a rating curve, aXqua derives the water level from the discharge of the situation.
   * - ``duration``
     - The simulated time in seconds, if it differs from that of the case.

**In the plugin.** The tab *Calibration & validation* has the box *Validation with data of another flow situation*. Select the point layer with the validation data with *Browse...*, or with *From QGIS...* from the point layers that are open in QGIS. Enter the discharge of each inflow: the box lists the inflows of the model with the discharge of the calibrated case. *Save* writes the situation into the case file. The same situations appear in the case settings (*Open case settings...*, page *Calibration and validation*): in the table *Measurement files*, each file whose column *Use for* says *Validation* belongs to the situation named in the column *Situation*, with the discharge of that situation. The discharge belongs to the situation, so a change in one row changes it in every row of that situation, and a path in the columns *File* and *Positions* can be corrected in place. Settings of a situation that the table does not show, such as the discharge of each inflow, are kept.

.. _calibration-run:

Run HydroBayesCal
-----------------

The calibration requires the additional package HydroBayesCal (:doc:`../installation/qgis-plugin`) and a built case with a completed steady simulation. Each run of the calibration repeats this steady simulation with another set of parameter values.

In the plugin, click *Submit* on the *Calibration & validation* tab. The option *Prepare only* writes all input files without starting the runs, so that they can be inspected first. In a terminal:

.. code-block:: text

   axqua submit <case-file> --kind calibration --option prepare_only=true
   axqua submit <case-file> --kind calibration

.. figure:: ../img/gui-calibration.png
   :alt: The Calibration & validation tab of the plugin
   :width: 70%

   The tab *Calibration & validation* for a case with measurements. (1) The option *Prepare only*. (2) *Submit* starts the calibration. (3) The measurements of the validation situation, selected as a file or from the layers that are open in QGIS, and below them the discharge of each inflow in that situation. (4) *Save* stores the validation situation in the case file, and *Validate* runs it.

The computing time is approximately the number of runs times the duration of one steady simulation, times the number of situations in a calibration at several discharges. Without a ``max_runs``, the number of runs is known only once the active learning has converged. The job list shows the number of the current set of parameter values and the stage, and in a calibration at several discharges the situation that is running, for example ``run 11/64, initial design, September 2025 (2/3)``. The number after the slash is ``max_runs``; without one, it is the size of the initial design while that runs, and no number follows during the active learning.

**Starting each run from the steady result.** By default, each run repeats the steady simulation from its dry or pre-wetted start, so most of its computing time is spent on filling the reach. With ``hotstart: true``, each run instead continues from the converged result of the steady simulation (``r2d.slf``), and the flow only has to settle to the roughness values being tested:

.. code-block:: yaml

   calibration:
     hotstart: true
     hotstart_duration: 2500    # simulated time of each run [s]; optional

The steering file of these runs is ``calibration2d.cas``, which aXqua derives from the built ``steady2d.cas``. Each run writes its own result file, so the steady result is not overwritten. Without ``hotstart_duration``, each run lasts 1.2 times the residence time of the reach. The residence time is the volume of water in the steady result divided by the discharge, which is the time in which the reach exchanges its water once. On a short reach, where this is less than 1,500 s, 500 s are added, because aXqua judges over the last 500 s or more whether the run has settled, and these should not include the time in which the reach still fills. On the Inn reach KB15, with the roughness of all calibrated zones at the lower or at the upper limit of their ranges, the flow had settled after this time (3,000 s), and each run took 17 to 29 minutes on 16 cores instead of 56 minutes from the dry start. The same holds when the discharge of a run differs from that of the steady result: started from the result at 54.3 m³/s, runs at 45.8 and 55.4 m³/s with the roughness at the limits of the ranges held their water volume within 0.05 % after approximately 2,400 s, while 1.2 residence times are 3,500 and 2,900 s. When the calibration varies the outflow level (``outflow_slope`` or ``outflow_offset``), the residence time is that of the reach filled to the highest outflow level of the range, as a level pool over the steady result, and the 600 s over which the level rises are added: a raised outflow level backs the water up through the reach, and the run has settled only once this larger volume has been exchanged. On KB15, the smallest energy slope of the range raises the outflow level by up to 2.2 m, and the reach then holds up to approximately 267,000 instead of 134,000 m³. Test runs with this outflow level, continued to 9,000 s, had settled within the durations derived this way: at 55.4 m³/s with the largest roughness (6,200 s), the velocity at the 68 calibration points was within 0.8 cm/s of its final value after 5,300 s and within 0.2 cm/s after 6,600 s, against up to 4.4 cm/s after the 3,500 s of an earlier trial; at 45.8 m³/s with the smallest roughness (6,600 s), the stored volume stayed within 0.1 % of its final value from 3,800 s on. With the volume of the steady result alone, 49 of the 150 runs of a trial calibration ended with inflow and outflow more than 0.1 % apart on average over their last 500 s, up to 5.4 %. The calibration report states for every run whether it ended within the tolerance of the case (``run_balance`` in ``calibration-report.json``), read from the listings of the calibration job. A run counts as settled when the volume stored in the reach changes by less than the tolerance of the inflow, judged by the trend of the stored volume over the last third of the run (at least 500 s). A shorter window does not suffice, because at a small roughness the simulated flow does not become fully steady. The bed friction then no longer damps large horizontal flow structures, such as recirculating flow in a pool, which are many times wider than the depth and therefore resolved by the depth-averaged equations instead of the turbulence model (Chu et al. 1991), and the stored volume swings: on KB15 at 45.8 m³/s with the smallest roughness, by ±134 m³ with a period of approximately 1,700 s, so that inflow and outflow of the settled run differed by up to 1.2 % on average over 500 s, while the trend over the last third stayed below 0.13 %. A run that only just exceeds the tolerance and has a large swing (``swing`` in ``run_balance``) can therefore still be settled. The option requires a steady simulation that was run on the current mesh and reached a steady state; aXqua refuses a result of an earlier build. In the plugin, the options are *Start each simulation from the steady result* and *Simulated time of each simulation* in the case settings, page *Calibration and validation*.

HydroBayesCal performs its runs in the folder of the built case (``axqua-case/simulation/``) and writes each tested set of parameter values into the friction table and the steering file there. aXqua restores both files when the calibration ends, so that a later simulation uses the case as it was built. For the same reason, jobs of one case run one after the other: a job that is submitted during a calibration waits until the calibration has ended. The folder ``cases/example-isar/`` of the repository contains a complete example with a run time of about half an hour, including a step-by-step guide for the plugin.

.. _validation-run:

**Validation run.** After the calibration, click *Validate* in the box *Validation with data of another flow situation*, or submit the job in a terminal:

.. code-block:: text

   axqua submit <case-file> --kind validation

The validation runs the calibrated model with the boundary values of the validation situation. Its steering file is derived from that of the built case and differs only in the prescribed discharges and water levels, in the names of its own result files, and in the calibrated parameter values. The mesh and all other settings are those of the calibrated model, so that a difference between model and measurement cannot stem from a model that was built differently. The run starts the way the calibration runs started: from the dry or pre-wetted start of the built case or, with ``hotstart: true``, from the steady result for the same number of residence times as the calibration runs. If the discharge of the validation situation is higher than that of the steady result, the residence time at the discharge of the steady result counts, because the reach first has to fill. In an example, the reach contained 2,230 m³ of water at 2.4 m³/s and 4,220 m³ at 5.3 m³/s; the water depths and flow velocities at the measurement points stopped changing after approximately 1,000 s, and the run lasts 1,700 s. If a run has not settled, the result says so, and ``duration`` of the situation sets a longer time. The calibrated values are the per-parameter posterior maxima of the last calibration: for each parameter, the tallest bar of the histogram of its posterior samples, as ``posteriors.png`` of the calibration report shows it. A roughness zone that the measurements do not determine can be fixed after the calibration: set ``calibration`` to ``False`` for it in the roughness table, and the validation uses its nominal ks (the ``ks`` column, else the middle of its range) instead of the calibrated value. The files of the built case and the result of the steady simulation are not changed.

aXqua then reads the model at the validation points and writes three files into ``axqua-case/calibration-validation/validation/``: a table with the measured and the modeled value at each point (``validation-<name>.csv``), a summary (``validation-<name>.json``), and a figure of the modeled against the measured values (``validation-<name>.png``). Measurement points outside the model are counted and excluded, and points less than 15 mesh nodes from an inflow or outflow line are left out with the same warning as in the calibration.

**Several discharges.** Roughness values that were calibrated at one discharge are not necessarily valid at another one. Measurements of several surveys at different discharges can therefore be calibrated together. Each survey is a **calibration situation**, described like a validation situation, with a name, its measurements and its discharge:

.. code-block:: yaml

   calibration:
     situations:
       - name: August 2026
         prescribed_flowrate: 55.4    # [m3/s]
         sources:
           - category: hydraulics
             kind: points
             positions: user-sources/ground-truth/KB15_Aug26.gpkg
       - name: November 2025
         prescribed_flowrate: 47.8
         sources:
           - category: hydraulics
             kind: points
             positions: user-sources/ground-truth/KB15_Nov25.gpkg

With situations, every tested set of parameter values is simulated at the discharge of each situation, and HydroBayesCal fits one common set to the measurements of all of them. Measurements under ``ground_truth`` join as one more situation at the discharge of the case. Each situation gets its own steering file ``steady2d-<name>.cas``, which differs from the built case only in the prescribed discharges, the outflow water level, the name of its results file and, with ``hotstart: true``, in the start from the steady result for 1.2 residence times at the discharge of the situation. The outflow water level and the distribution over several inflows follow the rules of a validation situation. The input and result files go to ``axqua-case/calibration-validation/multiflow/``. The computing time grows with the number of situations, because every run is repeated for each of them.

In the plugin, add the files in the table *Measurement files* (case settings, page *Calibration and validation*), select *Calibration* in the column *Use for*, and enter the name of the situation and its discharge. A file of the calibration without a situation name was measured at the discharge of the case.

The surrogate model of HydroBayesCal is a multi-output Gaussian process emulator by default: for each measurement location, one emulator predicts the water depth and the velocity together, including their correlation (``multitask_selection: variables``). ``SO_sequential`` trains independent single-output emulators instead.

**Points the model cannot reproduce.** A measured value that no set of parameter values within the ranges reproduces cannot inform the calibration, but with its measurement error alone it decides the likelihood: every tested set misses it by the same large amount, and the posterior then rests on the few sets that miss it least. On the Inn reach KB15, the water depth at the November 2025 points was 17 to 38 cm too low in all 16 initial simulations, and the velocity there 0.11 to 0.54 m/s too high, because the terrain model does not hold the water level of the pool up; HydroBayesCal accepted 1 of 60,000 prior samples. With ``structural_error: unreachable``, aXqua runs HydroBayesCal in two passes. The first pass runs the initial simulations only. aXqua then compares, for each point and target, the measured value with the range of the simulated values; where the value lies outside the range, the distance to the range is added to the error of that point and target (as the root of the sum of the squares). A group of points can still each lie inside the simulated range without any one set reaching all of them. aXqua therefore takes the initial simulation that fits all situations and targets best and computes, for each situation and target, the chi-square per point at that simulation (the squared misfit divided by the variance HydroBayesCal uses, averaged over the points). Where it exceeds 1, the variances of these points are multiplied by it, so the group counts only as much as the model can fit. On KB15 this applied mainly to the velocities of August 2026 (factor 10.1) and March 2026 (factor 8.0); the other surveys and targets lay between 0.9 and 1.3. The second pass trains the emulator on the saved simulations and runs the active learning with these errors. A point that the model reaches, in a group that the model fits, keeps its measurement error, so it counts fully:

.. code-block:: yaml

   calibration:
     structural_error: unreachable    # none (default): every point keeps its measurement error

The errors and their parts are written to ``model-error-<name>.csv`` next to the calibration points, with the measured value, the measurement error, the smallest and largest simulated value, the misfit that remains, the value of the best initial simulation, the factor on the variance and the combined error. With these errors the posterior is wider, but it can still be narrow compared to the ranges: HydroBayesCal keeps a prior sample with a probability equal to its likelihood divided by the largest likelihood, and on KB15 it kept 1,006 of 60,000 prior samples (1.7 percent). Raise ``calibration.prior_samples`` (default 5,000) when the log reports few accepted samples; HydroBayesCal needs approximately 200. The sufficiency check of the initial design in the first pass still uses the measurement errors, so it may extend the initial design further than necessary. In the plugin, the setting is *Model error at points the simulated flow cannot reach* in the case settings, page *Calibration and validation*. The calibration option *Continue from the saved simulations* (``--option resume=true`` for ``axqua submit``) continues an earlier calibration of the case. Where it had finished its initial simulations only, it starts with the second pass and uses them. Where its active learning had begun, it continues the active learning from every simulation that all situations had finished, so a calibration that was cancelled or stopped during a run loses only that run.

The script ``run_Bayes_cal_multiflow.py`` in the case folder is the older way to the same calibration, with the measurements of each discharge listed in the script. Run it with ``--smoke`` first. This short test with three runs verifies the complete chain before days of computing time are spent.

**OpenFOAM.** The box *Calibration of the OpenFOAM model (BAL)* on the tab *Calibration & validation* (job ``openfoam-calibration``) calibrates the bed roughness ``ks`` of the OpenFOAM model and, optionally, the k-epsilon coefficients such as ``Cmu`` (``calibration.parameters``). It uses the same calibration situations as the TELEMAC calibration and fits one parameter set to all of them. A calibration needs dozens of runs, so they run on a coarse mesh (``cell_size_factor`` 4) under a rigid lid, which follows the water surface of a TELEMAC run at the discharge of each situation. The job runs these TELEMAC runs first, with the calibrated TELEMAC values when the case has a TELEMAC calibration (roughness zones and the energy slope at the outlet), and reuses them as long as those values do not change. These TELEMAC runs use the number of processes of the TELEMAC case, and the OpenFOAM model of a situation is built again whenever its TELEMAC run is repeated. A situation that gives each inflow line its own discharge is accepted only when these discharges keep the proportions of the *Target flow* of the lines, because the OpenFOAM model splits the discharge of a situation in those proportions. The measured quantity is the horizontal flow velocity at 0.6 of the water depth above the riverbed (``U_MAG``): the velocity components of a FlowTracker are given in the frame of the probe, which was turned into the local flow at each vertical, so they cannot be compared with the east and north components of the model, and the vertical component is mostly the tilt of the probe. Points outside the model and close to an inflow or outflow line are left out, as for TELEMAC. The option *Smoke test* runs three short runs per situation and tests the whole chain in minutes. The results are written to ``axqua-case/calibration-validation/openfoam/multiflow/``. The roughness of an OpenFOAM model is one value for the entire bed, so it is not comparable with the roughness values per zone of a TELEMAC calibration. In the box *Validation with data of another flow situation*, the model *OpenFOAM* runs the calibrated OpenFOAM model in the validation situation (job ``openfoam-validation``), with the settings of the calibration runs or, with *Production model with a free surface*, with the case's own resolution and a free surface, which shows what the rigid lid left out. The calibration at several discharges needs HydroBayesCal 1.15.0 or newer. The script ``run_Bayes_cal_openfoam.py`` of a case folder remains the way to calibrate the velocity components against an ADV survey in a fixed frame.

.. _calibration-quality:

Quality analysis
----------------

HydroBayesCal writes its results into the folder ``auto-saved-results-HydroBayesCal`` within ``axqua-case/calibration-validation/`` (``multiflow/`` for calibration situations). After a calibration, aXqua writes a report into the folder ``report`` next to it, also when the calibration was cancelled during its active learning: the report then covers the iterations that were saved, and *Load results* of the cancelled job shows it. A cancel stops HydroBayesCal and the simulation that runs, which is lost, and puts the roughness table of the built case back. A calibration cancelled during its initial simulations has no report yet.

The report contains:

.. list-table::
   :header-rows: 1
   :widths: 34 66

   * - File
     - Content
   * - ``posteriors.png``
     - For each calibrated parameter, the prior (its range) and the posterior of the last iteration, with the calibrated value marked, and one line that states the number of calibration points in the zone and whether the posterior is narrow, not identifiable, or at a limit of its range.
   * - ``roughness-zones.png``
     - A map of all roughness zones with their ks (calibrated, fixed, or left out), the calibration points, and the inflow and outflow lines, in the colors of ``posteriors.png``.
   * - ``evidence.png``
     - The Bayesian model evidence and the relative entropy over the parameter sets of the calibration, with the verdict whether the active learning has converged (step 1 below).
   * - ``roughness-zones-calibrated.gpkg``
     - The roughness zones with their ks in cm, their status and a label. *Load results* adds this layer to QGIS, labeled with the zone and its ks.
   * - ``calibration-report.json``
     - The numbers of the figures: calibrated values, credible intervals, variance reduction, the flags of HydroBayesCal, and the decision for each zone.

Assess a calibration in four steps:

#. **Did the active learning converge?** HydroBayesCal records two indicators after every iteration. The Bayesian model evidence (BME) expresses how well the model reproduces the measurements on average over the parameter ranges. The relative entropy (RE) expresses how much information the measurements added to the prior. The active learning has converged when both reach a plateau (Oladyshkin et al. 2020). aXqua judges the plateau on the last five iterations, as Mouris et al. (2023) did: over them, neither the natural logarithm of the BME nor the RE may vary by more than 1. Both are measured in the same unit, and a change of the evidence by less than a factor of e is "not worth more than a bare mention" (Kass and Raftery 1995). A plateau counts only after at least 25 iterations of active learning: earlier ones tend to be false, and in the studies cited here, three-parameter calibrations began to converge after 25 iterations (Oladyshkin et al. 2020; Schwindt et al. 2023) and a four-parameter calibration after 46 (Mouris et al. 2023). ``evidence.png`` states the verdict and shades the five iterations it rests on. By default (*Run the active learning until it converges*, ``until_converged: true``), aXqua runs the 25 iterations and then continues one iteration at a time, each from all simulations saved so far, and checks after every iteration whether the last five form a plateau. The calibration therefore stops at the first iteration that completes a plateau; a check only every five iterations would cost up to four more sets of simulations. The number of iterations this takes is not known beforehand, and aXqua sets no limit to it: a ``max_runs`` in the case file is the only one. From the 25th iteration on, aXqua checks every five iterations whether the two indicators are leveling off at all. It compares how much each varied over the last five iterations with how much it varied over the earlier windows of five iterations. Where an indicator varies by more than 1 and by no less than over a typical earlier window (the median), the calibration shows no sign of a plateau, and a warning in the results of the job says so while the active learning continues. Common causes are a parameter range that is too narrow and measurements that no set of parameter values reproduces. With ``until_converged: false``, the calibration runs exactly ``max_runs`` simulations (by default ``init_runs`` plus 50). A calibration that was cancelled or stopped at its ``max_runs`` continues from all its saved simulations with the option *Continue the active learning from all saved simulations* of the box *Calibration* (job option ``extend``).
#. **Is the posterior narrower than the prior?** Compare the two distributions of each parameter. A posterior that is clearly narrower than the prior and lies inside the range identifies the parameter. A posterior at a limit of the range calls for a wider range. A posterior that resembles the prior means that the measurements do not constrain this parameter.
#. **Does the calibrated model reproduce the calibration targets?** The calibrated value of each parameter is the peak of its own posterior distribution (the per-parameter posterior maximum): the tallest bar of the histogram in ``posteriors.png``, refined to the mean of the samples in that bar. The number of bars follows from the number of posterior samples, so that one bar is not taller than its neighbors by chance alone. The most probable combination of all parameters, the joint maximum, is reported next to it in ``calibration-report.json``. HydroBayesCal compares the model results for this set with the measurements. Check whether the remaining differences are of the size of the measurement errors, and whether they are distributed randomly or concentrated in one part of the reach. A systematic deviation indicates an error in the model, for example in the terrain data or the boundary conditions, that no parameter value can compensate.
#. **Does the calibrated model reproduce independent data?** Run the validation (:ref:`validation run <validation-run>`). The differences are typically somewhat larger than for the calibration targets. Much larger differences indicate that the calibration has compensated errors of the model structure through the parameters.

The validation reports the following statistics for each quantity, for example the flow velocity and the water depth:

.. list-table::
   :header-rows: 1
   :widths: 26 74

   * - Statistic
     - Meaning
   * - Number of points
     - The validation points on the mesh of the model. Points outside the model, and points that are dry in the model although water was measured, are reported separately.
   * - Bias
     - The mean of the modeled minus the measured values. A negative bias of the velocity means that the model is too slow on average. The relative bias refers to the mean measured value.
   * - Root mean square error (RMSE)
     - The typical difference between model and measurement at one point. It contains the bias and the scatter.
   * - Mean absolute error
     - The mean magnitude of the differences, which is less sensitive to single large differences than the RMSE.
   * - Correlation
     - The correlation coefficient between modeled and measured values. A high correlation with a large bias indicates a correct spatial pattern at a wrong level.
   * - Share within the measurement error
     - The share of points at which model and measurement differ by no more than the error of the measurement. The error is that of the instrument combined with the relative ``measurement_error`` of the calibration, as HydroBayesCal weighs a point. From HydroBayesCal 1.16.0 on, a quantity measured from a datum, such as a water level, a bed elevation or a temperature, gets no relative share, because 10 % of a water level of 816 m would be 82 m; its error is that of the instrument alone. About 68 % are expected for a model without systematic deviation, and about 95 % within twice the error.

The validation also states the remaining difference between inflow and outflow at the end of its run. If this difference exceeds the tolerance of the case, the run had not reached a steady state, and the ``duration`` of the validation situation has to be increased.

The `HydroBayesCal documentation <https://hydrobayescal.readthedocs.io>`_ describes the result files and figures in detail.

References
~~~~~~~~~~

Barker, J. R., Pasternack, G. B., Bratovich, P. M., Massa, D. A., Wyrick, J. R., and Johnson, T. R. (2018). "Kayak drifter surface velocity observation for 2D hydraulic model validation." *River Research and Applications*, 34(2), 124-134. `doi:10.1002/rra.3238 <https://doi.org/10.1002/rra.3238>`_

Chu, V. H., Wu, J.-H., and Khayat, R. E. (1991). "Stability of transverse shear flows in shallow open channels." *Journal of Hydraulic Engineering*, 117(10), 1370-1388. `doi:10.1061/(ASCE)0733-9429(1991)117:10(1370) <https://doi.org/10.1061/(ASCE)0733-9429(1991)117:10(1370)>`_

Famiglietti, J. S., Ryu, D., Berg, A. A., Rodell, M., and Jackson, T. J. (2008). "Field observations of soil moisture variability across scales." *Water Resources Research*, 44(1), W01423. `doi:10.1029/2006WR005804 <https://doi.org/10.1029/2006WR005804>`_

Jacobs, J. M., Mohanty, B. P., Hsu, E.-C., and Miller, D. (2004). "SMEX02: Field scale variability, time stability and similarity of soil moisture." *Remote Sensing of Environment*, 92(4), 436-446. `doi:10.1016/j.rse.2004.02.017 <https://doi.org/10.1016/j.rse.2004.02.017>`_

Kass, R. E., and Raftery, A. E. (1995). "Bayes factors." *Journal of the American Statistical Association*, 90(430), 773-795. `doi:10.1080/01621459.1995.10476572 <https://doi.org/10.1080/01621459.1995.10476572>`_

Lassabatère, L., Angulo-Jaramillo, R., Soria Ugalde, J. M., Cuenca, R., Braud, I., and Haverkamp, R. (2006). "Beerkan estimation of soil transfer parameters through infiltration experiments: BEST." *Soil Science Society of America Journal*, 70(2), 521-532. `doi:10.2136/sssaj2005.0026 <https://doi.org/10.2136/sssaj2005.0026>`_

Loeppky, J. L., Sacks, J., and Welch, W. J. (2009). "Choosing the sample size of a computer experiment: A practical guide." *Technometrics*, 51(4), 366-376. `doi:10.1198/TECH.2009.08040 <https://doi.org/10.1198/TECH.2009.08040>`_

Mouris, K., Acuña Espinoza, E., Schwindt, S., Mohammadi, F., Haun, S., Wieprecht, S., and Oladyshkin, S. (2023). "Stability criteria for Bayesian calibration of reservoir sedimentation models." *Modeling Earth Systems and Environment*, 9, 3643-3661. `doi:10.1007/s40808-023-01712-7 <https://doi.org/10.1007/s40808-023-01712-7>`_

Mueller, D. S., Wagner, C. R., Rehmel, M. S., Oberg, K. A., and Rainville, F. (2013). *Measuring discharge with acoustic Doppler current profilers from a moving boat* (ver. 2.0). U.S. Geological Survey Techniques and Methods, book 3, chap. A22. `doi:10.3133/tm3A22 <https://doi.org/10.3133/tm3A22>`_

Oladyshkin, S., Mohammadi, F., Kroeker, I., and Nowak, W. (2020). "Bayesian3 active learning for the Gaussian process emulator using information theory." *Entropy*, 22(8), 890. `doi:10.3390/e22080890 <https://doi.org/10.3390/e22080890>`_

Rasmussen, C. E., and Williams, C. K. I. (2006). *Gaussian processes for machine learning*. MIT Press.

Schwindt, S., Callau Medrano, S., Mouris, K., Beckers, F., Haun, S., Nowak, W., Wieprecht, S., and Oladyshkin, S. (2023). "Bayesian calibration points to misconceptions in three-dimensional hydrodynamic reservoir modeling." *Water Resources Research*, 59(3), e2022WR033660. `doi:10.1029/2022WR033660 <https://doi.org/10.1029/2022WR033660>`_

Usowicz, B., and Lipiec, J. (2021). "Spatial variability of saturated hydraulic conductivity and its links with other soil properties at the regional scale." *Scientific Reports*, 11, 8293. `doi:10.1038/s41598-021-86862-3 <https://doi.org/10.1038/s41598-021-86862-3>`_

Vachaud, G., Passerat de Silans, A., Balabanis, P., and Vauclin, M. (1985). "Temporal stability of spatially measured soil water probability density function." *Soil Science Society of America Journal*, 49(4), 822-828. `doi:10.2136/sssaj1985.03615995004900040006x <https://doi.org/10.2136/sssaj1985.03615995004900040006x>`_

Walvoort, D. J. J., Brus, D. J., and de Gruijter, J. J. (2010). "An R package for spatial coverage sampling and random sampling from compact geographical strata by k-means." *Computers & Geosciences*, 36(10), 1261-1267. `doi:10.1016/j.cageo.2010.04.005 <https://doi.org/10.1016/j.cageo.2010.04.005>`_
