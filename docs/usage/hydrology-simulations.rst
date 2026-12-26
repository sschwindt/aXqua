.. _help-hydrology:

Hydrology
=========

A hydrology simulation computes how rain on a catchment becomes runoff. Rain falls on every node of the mesh, part of it infiltrates into the soil, part of the surface water evaporates, and the rest flows over the terrain to the outlet. TELEMAC-2D solves the shallow water equations over the whole catchment, so that the hydrograph at the outlet, the water depths on the hillslopes and the flooded areas in the valley come from one model. This approach is called a hydrodynamic rainfall-runoff model, or rain on grid (Caviedes-Voullième et al. 2012, Fernández-Pato et al. 2016). It suits catchments up to some tens of square kilometers, flash floods, and fields and plots on which the path of the runoff matters, for example for soil erosion.

.. admonition:: Watch the aXqua Hydrology tutorial on YouTube
   :class: tip dropdown

   .. raw:: html

      <div class="video-embed">
        <iframe
          src="https://www.youtube.com/embed/RfoUXIGyqjo"
          title="TELEMAC 2D simulations with aXqua: dry start"
          loading="lazy"
          allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share"
          referrerpolicy="strict-origin-when-cross-origin"
          allowfullscreen>
        </iframe>
      </div>

   `Open the tutorial on YouTube <https://youtu.be/RfoUXIGyqjo>`_.


The hydrology mode is TELEMAC only. It is switched on in the case settings, with the check box *Hydrology mode* on the page *Mesh configuration* or on the page *Hydrology* (:ref:`case-hydrology`), and runs on the sub-tab *Simulations > Hydrology*.

.. figure:: ../img/gui-case-editor-hydrology.png
   :alt: The case settings with the check box Hydrology mode on the page Mesh configuration
   :width: 90%

   The case settings in hydrology mode. (1) The check box *Hydrology mode* at the top of the frame *TELEMAC mesh*: it gives the mesh near-equal triangles and grays out the settings the mode does not use, such as the length-to-width ratio of channel cells. (2) The edge lengths of the mesh: *Default size* outside the mesh zones; inside a zone its own ``Max Edge Length (m)``, else the edge length of its zone type. (3) The page *Hydrology* with rain, soil, wind and sun and the outlet; its switch and the check box *Hydrology mode* are one switch.

**What differs from a river case.** This section can be read on its own. A hydrology case uses the same case file, the same preprocessing, the same job system and the same postprocessing as a river case, which the preceding sections describe. Several of their steps, however, work differently in the hydrology mode or do not apply to it:

.. list-table::
   :header-rows: 1
   :widths: 18 38 44

   * - Step
     - River case
     - Hydrology case
   * - What drives the flow
     - The discharge at the inflow lines and the water level at the outflow lines (:ref:`case-boundaries`).
     - The rain on every node. The case needs outflow lines only. Inflow lines are optional, for example for a river that flows through the catchment with a discharge of its own (:ref:`river through the catchment <hydrology-river>`).
   * - Model outline
     - The region of interest around the wetted area (:ref:`case-geodata`).
     - The drainage divide of the catchment, or the edges of a field (:ref:`hydrology-outlet`).
   * - Mesh
     - Triangles stretched along the channel centerline (:ref:`case-mesh`).
     - Near-equal triangles everywhere; no centerline.
   * - Initial state
     - A dry bed with water at the inflow, or a pre-wetted channel (:ref:`case-initialization`).
     - A dry catchment. The initial water content of the soil is the initial condition that matters.
   * - Numerical kernel
     - Finite elements by default (:ref:`preprocessing-telemac-choices`).
     - Finite volumes with a reconstruction made for thin water films (:ref:`hydrology-concept`).
   * - Simulation
     - A steady dry run, then hotstarts and unsteady runs (:doc:`hydraulic-simulations`).
     - One unsteady run over the storm and the time after it, which also applies the hydrographs of the inflow lines.
   * - Is the run complete?
     - Inflow and outflow balance (``hydrodynamics.flux_tolerance``).
     - The water balance: rain, infiltration, evaporation, outflow and the water left on the catchment.
   * - Shallowest water shown
     - 1 cm.
     - 1 mm, because sheet flow is millimeters deep.
   * - Mesh convergence study
     - Available (:doc:`mesh-convergence`).
     - Available: every mesh runs the storm and is compared on the runoff through the outflow lines, the highest depth on the runoff paths and, with sediment transport, the soil erosion and the sediment yield (:ref:`hydrology-mesh-calibration`).
   * - Sediment transport
     - Available (:doc:`morphodynamic-simulations`).
     - Available and strongly recommended: GAIA is coupled into the hydrology run, and the *Sediment transport wizard...* recommends the setup for the soil and the slope (:ref:`hydrology-sediment`).
   * - Calibration and validation
     - Available (:doc:`calibration-validation`).
     - The calibration is available: the soil and the roughness on the measured runoff of the storm, then the soil's resistance to erosion on the measured sediment yield (:ref:`calibration on the measured runoff <hydrology-calibration>`). Another storm validates them, as a case of its own (:ref:`validation with another storm <hydrology-validation>`).

**The example case.** ``example-agrohydrology`` is an arable field of 5.6 ha on a hillslope in Lower Bavaria under a rain of 42.1 mm in 7 hours (:ref:`Example cases <help-example-case>`). Its guide (``README.md`` in the folder of the example) walks through every step of this section in the plugin: the checkup, the build, the run of about 25 minutes on 4 processor cores of a workstation (7 to 8 minutes without the sediment transport), the loading of the result, and a second run on a more permeable soil. On the *Case Setup* tab, *Example case...* downloads it; in a terminal, the command is:

.. code-block:: text

   axqua example get example-agrohydrology --folder <folder>

**The workflow in brief.** A hydrology case is set up and run in seven steps, each of which is explained in a subsection below:

#. Create the case on the *Case Setup* tab and switch on *Hydrology mode* in its settings (:ref:`hydrology-case-setup`).
#. Collect rain, soil and weather data with the *Data wizard...* on the sub-tab *Simulations > Hydrology* (:ref:`hydrology-data-setup`, :ref:`hydrology-weather`).
#. Draw the outflow lines and select the outlet condition (:ref:`hydrology-outlet`). Optionally, draw a river that flows through the catchment, with the discharge it brings and an outlet of its own, on the tab *River* of the data wizard (:ref:`river through the catchment <hydrology-river>`).
#. Set up sediment transport with the *Sediment transport wizard...* on the same sub-tab, which recommends a transport formula for the soil and the slope of the catchment (:ref:`hydrology-sediment`).
#. Check the data and build the model on the *Preprocessing* tab (:ref:`hydrology-preprocessing`).
#. Run the storm with *Submit* on the sub-tab *Simulations > Hydrology* (:ref:`hydrology-run`).
#. Load the result, read the hydrograph and the water balance, and check the mesh resolution (:ref:`hydrology-run`, :ref:`hydrology-mesh-calibration`).

In a terminal, the same steps are as follows; the last command converts the result for ParaView and VisIt:

.. code-block:: text

   axqua hydrology check <case-file>           # the checkup, with the terrain
   axqua <case-file>                           # build the model
   axqua submit <case-file> --kind hydrology   # run the storm as a job
   axqua export <case-file> --result r2d-hydrology.slf

.. _hydrology-concept:

Concept
-------

**Rain on grid.** TELEMAC-2D solves the depth-averaged shallow water equations, which express the conservation of mass and momentum of a water layer over the terrain (Hervouet 2007). In a river case, water enters the model through its inflow lines. In a hydrology case, the rain enters as a source term of the mass equation at every node, and the infiltration and the evaporation leave as sinks. The water then flows downslope under gravity against the resistance of the ground. Sheet flow on a hillslope is only millimeters deep, so its resistance is that of the soil surface, its clods, crop residue and vegetation, which hydrologists express as a Manning coefficient for overland flow (Engman 1986). The resolution of the mesh determines which furrows, rills and depressions the model resolves, and with them the paths and the travel time of the runoff (Caviedes-Voullième et al. 2012).

**Infiltration after Green and Ampt.** The Green-Ampt model describes infiltration as a sharp wetting front that moves down into the soil (Green and Ampt 1911). Behind the front the soil is saturated, ahead of it the soil keeps its initial water content. The infiltration capacity :math:`f` [m/s] follows from Darcy's law across the wetted layer:

.. math::

   f = K_s \left(1 + \frac{\psi \,(\theta_s - \theta_i)}{F}\right)

where :math:`K_s` is the saturated hydraulic conductivity, :math:`\psi` the suction head at the wetting front, :math:`\theta_s` and :math:`\theta_i` the water contents at saturation and at the start, and :math:`F` the depth infiltrated so far. At the start of a storm :math:`F` is small and the capacity large, so that all rain infiltrates. With growing :math:`F` the capacity falls toward :math:`K_s`. When it falls below the rain intensity, water ponds on the surface and runoff begins (Mein and Larson 1973). Chu (1978) extended the ponding time to rain whose intensity changes from one interval to the next. The product :math:`a = \psi (\theta_s - \theta_i)` combines the suction head and the moisture deficit into one length, which is what aXqua passes to TELEMAC per mesh node, together with :math:`K_s`.

**The implementation in TELEMAC.** TELEMAC-2D has included a Green-Ampt option since release 8.4 (``RAINFALL-RUNOFF MODEL : 3``), the integral form of Travert et al. (2022). The first implementation in TELEMAC is Broich et al. (2022). De Vos et al. (2024) tested the released form and found that ponded water does not infiltrate once the rain stops, and that the capacity rises when the rain intensifies after ponding. They recommend the explicit solution of Sadeghi et al. (2024) with the ponding time of Chu (1978). That revision is not part of a TELEMAC release, so aXqua generates the routine itself (``user_fortran/runoff_greenampt.f``) and offers three solutions:

.. list-table::
   :header-rows: 1
   :widths: 18 82

   * - ``green_ampt``
     - Infiltration capacity
   * - ``sadeghi``
     - The default, after de Vos et al. (2024): before ponding the exact capacity, so that all rain infiltrates; after ponding the explicit solution of Sadeghi et al. (2024) in the time since ponding. Ponded water keeps infiltrating after the rain. A node also ponds when water from upslope stands on it deeper than ``runon_depth``, which closes the gap that de Vos et al. name.
   * - ``exact``
     - The capacity :math:`K_s (1 + a/F)` on the infiltrated depth of each node, stepped in time. This is the form of Travert et al. without the term that causes the rise of the capacity, plus the infiltration of ponded water.
   * - ``travert``
     - The equations TELEMAC releases, for comparison.

The tests of aXqua compare the three solutions with the exact Green-Ampt solution under constant rain: the ``exact`` solution agrees to 0.2 %, ``sadeghi`` infiltrates 1 to 4 % less, and ``travert`` up to 9 % more. On a flat closed basin, TELEMAC with the generated routine and the reference of aXqua in Python give the same infiltrated depth to four digits, with the finite-volume and the finite-element kernel and on four processor cores.

**Rain, wind and sun.** The rain is one series for the whole catchment, held constant over each of its intervals. The wind of a weather series acts through TELEMAC's wind stress on water deeper than ``wind_threshold_depth`` (1 m), that is on ponds and lakes, not on the sheet flow of a hillslope. Evaporation is taken from the surface water at the FAO-56 reference evapotranspiration times the factor of open water, 1.05 for water less than 2 m deep (Allen et al. 1998). Soil water does not evaporate in this model, because the Green-Ampt model keeps no soil water budget that could give water back. During a storm both wind and evaporation are small against the rain; in the hours after it, evaporation empties the shallow ponds that a two-dimensional model otherwise keeps forever.

**The numerical kernel.** Sheet flow on a hillslope is often thinner than the step of the bed between two neighboring nodes: a slope of 5 % over cells of 4 m is a step of 0.2 m under a film of millimeters. A river case runs on TELEMAC's finite elements by default (:ref:`preprocessing-telemac-choices`). A hydrology case runs on the finite-volume kernel with the HLLC solver (Toro et al. 1994), whose hydrostatic reconstruction keeps a water surface at rest over a sloping bed. The classical reconstruction of Audusse et al. (2004) fails where the water is shallower than the step of the bed. TELEMAC therefore offers the reconstruction of Chen and Noelle (2017), which its own rain-runoff validation case uses, and which is the default of the hydrology mode (``kernel: finite-volumes``). With the finite-element kernel (``kernel: finite-elements``), a test catchment kept 13 % of its rain on the surface 30 minutes after the storm, against 0.5 % with finite volumes. The finite-volume kernel works with a constant turbulent viscosity, which is adequate for sheet flow, whose resistance comes from the ground and not from turbulence in the water column.

.. _hydrology-case-setup:

Case setup
----------

A hydrology case is a case file like any other (:doc:`case-setup`), with the block ``hydrology``. A minimal hydrology case file looks as follows:

.. code-block:: yaml

   project:
     name: my-catchment
     crs_epsg: 25832
   telemac:
     solver: telemac2d
     n_processors: 4
   geodata:
     dem_initial: user-sources/geodata/dem.tif
     boundary: user-sources/geodata/catchment.gpkg
   boundaries:
     liquid_boundaries: user-sources/geodata/outlet.gpkg
   mesh:
     default_size: 5.0                                # [m]
   hydrology:
     enabled: true
     rainfall: user-sources/hydrology/rainfall.csv
     soil_texture: silt loam
     initial_water_content: 0.25

The pages of the case settings are those of a river case, in the same order. What each of them means for a catchment:

*Project settings* (:ref:`case-project`). As in a river case: a metric coordinate reference system, the input data in ``user-sources/`` and everything aXqua produces in ``axqua-case/``. The result of the run is ``axqua-case/simulation/r2d-hydrology.slf``; the hydrograph and the water balance go to ``axqua-case/postprocessing/hydrology/``.

*Geodata* (:ref:`case-geodata`). The terrain model (``dem_initial``) and the outline of the catchment (``boundary``) are required. The outline follows the drainage divide, which QGIS derives from the terrain model and the position of the outlet with the tools of its *Processing Toolbox* (for example *GRASS > r.water.outlet*); draw it on a hillshade of the terrain model and check it with the hydrology checkup (:ref:`hydrology-preprocessing`). Mesh zones (``mesh_zones``) are optional and set a finer or coarser mesh in parts of the catchment, through their field ``Max Edge Length (m)``. Streams and ditches drawn as ``breaklines`` receive a finer mesh along them. Roughness zones (``roughness_zones`` and ``roughness_table``) give different surfaces their own roughness. The channel centerline is not used. Structures (``structures``), such as embankments, walls and buildings, are applied to the terrain as in a river case.

*Liquid boundaries* (:ref:`case-boundaries`). The layer ``liquid_boundaries`` holds the outflow lines, with the word ``outflow`` in the field ``Type (inflow/outflow)``, as in a river case. A hydrology case needs no discharge and no water level. Where to place the outflow lines, and which condition they get, is explained in :ref:`hydrology-outlet`. An inflow line brings the water of a catchment upstream that is not part of the model, or of a river that flows through the catchment: it takes its own discharge from the field ``Target flow`` of the layer, the constant discharge ``boundaries.prescribed_flowrate``, or the hydrograph ``boundaries.inflow`` (a table of time and discharge), which the hydrology run follows. An outflow line may have an outlet of its own in the field ``Outlet`` of the layer (:ref:`river through the catchment <hydrology-river>`); without it, the line takes ``hydrology.outlet_condition``. Without any outflow line, the catchment is closed and keeps all of its rain, and the checkup says so.

*Initial conditions* (:ref:`case-initialization`). The catchment starts dry. Only an inflow line gets the short stretch of water of the dry start, because TELEMAC cannot prescribe a discharge through a dry section. The pre-wetted channel and the drying of thin films of a river case are not available in the hydrology mode. The initial condition that matters is the water content of the soil (:ref:`hydrology-data-setup`).

*Mesh configuration* (:ref:`case-mesh`). The check box *Hydrology mode* gives the mesh near-equal triangles everywhere. ``default_size`` is the edge length outside the mesh zones, ``breakline_size`` the edge length along the breaklines, and ``growth_ratio`` (1.2) the largest size ratio of neighboring triangles. The edge length decides which furrows and rills the model resolves and how long the run takes. A mesh with the edge length :math:`h` has about :math:`1.15\,A/h^2` nodes on an area :math:`A`: 16,600 on the example field of 5.6 ha with 2 m, and about 58,000 on a catchment of 5 km² with 10 m. Halving :math:`h` gives four times the nodes and, through the time step, about eight times the computing time, so a large catchment gets a coarse ``default_size`` and finer mesh zones along its streams.

*Wall roughness* (:ref:`case-roughness`). The roughness of the ground is the roughness of the bed. A river case describes it by the equivalent sand roughness :math:`k_s` of Nikuradse, which presumes water much deeper than the roughness elements. Sheet flow a few millimeters deep runs between clods and stalks that are higher than the water is deep, so a hydrology case usually takes a Manning or Strickler coefficient for overland flow (Engman 1986), either for the whole catchment with ``friction.default_law`` and ``friction.default_coefficient``, or per roughness zone with ``friction.roughness_law``. The example case uses a Strickler coefficient of 30 m\ :sup:`1/3`/s (Manning's :math:`n` = 0.033) on the whole field. The roughness of the closed walls plays no part in a catchment.

On a field, the roughness is that of its tillage, its crop residue and its plants, which stand higher than the sheet flow is deep; the grain size of the soil, which sets the roughness of a riverbed, says little there. TR-55 tabulates Manning's :math:`n` for sheet flow about 3 cm deep (USDA SCS 1986, Table 3-1, a composite of the values compiled by Engman 1986), and aXqua offers its rows as *covers*, with open water from Chow (1959):

.. list-table::
   :header-rows: 1
   :widths: 22 58 20

   * - Cover
     - Surface
     - Manning's :math:`n`
   * - ``smooth``
     - Smooth surfaces: concrete, asphalt, gravel or bare soil
     - 0.011
   * - ``fallow``
     - Fallow, no residue
     - 0.05
   * - ``cultivated``
     - Cultivated soil, residue cover up to 20 %
     - 0.06
   * - ``cultivated-residue``
     - Cultivated soil, residue cover above 20 %
     - 0.17
   * - ``short-grass``
     - Short grass prairie
     - 0.15
   * - ``dense-grass``
     - Dense grasses
     - 0.24
   * - ``bermudagrass``
     - Bermudagrass
     - 0.41
   * - ``range``
     - Range (natural)
     - 0.13
   * - ``woods-light``
     - Woods, light underbrush
     - 0.40
   * - ``woods-dense``
     - Woods, dense underbrush
     - 0.80
   * - ``water``
     - Open water: a natural stream, clean and straight (Chow 1959, Table 5-6)
     - 0.030

TR-55 adds that only the cover up to a height of about 3 cm obstructs sheet flow, so a crop counts by its stalks and residue near the ground, which change over the season. One cover for a whole field is the tab *Land cover* of the data wizard, or ``axqua hydrology landcover <case> --cover cultivated`` in a terminal, which answers with ``friction.default_law: 4`` and the :math:`n` of the cover as ``default_coefficient``.

.. _hydrology-land-cover:

**The land cover of a catchment.** A catchment has fields, meadows, forest, villages and roads, and no single map has them all. ESA WorldCover (Zanaga et al. 2022) covers the whole earth at 10 m with eleven classes and an overall accuracy of 76.7 %, but its class *built-up* lumps roofs, roads and yards together, and a road narrower than its cells is missing. OpenStreetMap has the buildings, roads, railways and water bodies as its contributors drew them: complete in much of Europe, patchy elsewhere. aXqua therefore takes WorldCover for what grows and lays the buildings, roads, railways and water of OpenStreetMap on top. ``axqua hydrology fetch <case> landcover`` (or *Download the land cover* on the tab *Land cover* of the data wizard) writes three files into ``user-sources/hydrology``:

* ``land-cover.gpkg``, one polygon per class with its number in the field ``Zone ID``, as the roughness zones of the case;
* ``land-cover-roughness.csv``, the roughness table: per class its cover, Manning's :math:`n` in the column ``roughness``, a range for the calibration from half to twice that value (an assumption of aXqua, because TR-55 gives no range) in ``roughness_min`` and ``roughness_max``, whether water infiltrates there, and its share of the catchment;
* ``land-cover-sealed.gpkg``, the classes where no water infiltrates, as ``hydrology.sealed_surfaces``.

.. figure:: ../img/gui-hydrology-land-cover.png
   :alt: The tab Land cover of the data wizard with the classes of a downloaded land cover

   The tab *Land cover* of the data wizard. (1) One cover for a whole field. (2) The download for a catchment. (3) The classes of the land cover with their share, cover and Manning's :math:`n`, whether water infiltrates there, and whether the calibration varies them. (4) The button that writes changed values into the table.

The answer points the case at them and sets ``friction.roughness_law: 4`` (Manning). A road of OpenStreetMap is a line, which aXqua widens by its ``width`` or else by a width per road class (25 m for a motorway, 6 m for a residential street, 3 m for a track; assumptions of aXqua); it is paved unless its ``surface`` says otherwise, and a track is unpaved unless it is of ``tracktype=grade1``. Where two classes overlap, the first of this table takes the ground:

.. list-table::
   :header-rows: 1
   :widths: 24 12 22 18 24

   * - Class
     - Zone ID
     - Cover
     - Infiltration
     - Source
   * - Water
     - 205
     - ``water``
     - no
     - OpenStreetMap
   * - Buildings
     - 201
     - ``smooth``
     - no
     - OpenStreetMap
   * - Paved roads
     - 202
     - ``smooth``
     - no
     - OpenStreetMap
   * - Railways
     - 204
     - ``smooth``
     - yes
     - OpenStreetMap
   * - Unpaved roads and tracks
     - 203
     - ``smooth``
     - yes
     - OpenStreetMap
   * - Tree cover
     - 10
     - ``woods-light``
     - yes
     - WorldCover
   * - Shrubland
     - 20
     - ``range``
     - yes
     - WorldCover
   * - Grassland
     - 30
     - ``dense-grass``
     - yes
     - WorldCover
   * - Cropland
     - 40
     - ``cultivated``
     - yes
     - WorldCover
   * - Built-up, not in OpenStreetMap
     - 50
     - ``smooth``
     - no
     - WorldCover
   * - Bare or sparse vegetation
     - 60
     - ``smooth``
     - yes
     - WorldCover
   * - Snow and ice
     - 70
     - ``smooth``
     - yes
     - WorldCover
   * - Permanent water bodies
     - 80
     - ``water``
     - no
     - WorldCover
   * - Herbaceous wetland
     - 90
     - ``dense-grass``
     - yes
     - WorldCover
   * - Mangroves
     - 95
     - ``woods-dense``
     - yes
     - WorldCover
   * - Moss and lichen
     - 100
     - ``range``
     - yes
     - WorldCover

Which cover a class takes is aXqua's choice, and the class of a patch is a guess of the map, so both are yours to check before a simulation: the tab *Land cover* shows the table, where each class takes another cover or a typed value and its infiltration and calibration can be switched, and ``axqua hydrology landcover <case> --set '{"cropland": "cultivated-residue", "tree-cover": 0.6}'`` does the same in a terminal. A class that covers at least 10 % of the catchment and lets water infiltrate is marked for the calibration. A building is a roof of smooth surface here, over which the water runs as over the ground beside it; to make buildings obstacles that the flow goes around, draw them as ``solid`` structures (:ref:`case-geodata`). A raised roughness for buildings is also used in practice, but aXqua sets no value for it without a source. On a field, the 10 m cells of WorldCover reach over its edges, and hedges and the forest beside it appear as tree cover inside the outline: on the example field, 6 % of the area. One cover is the better choice there. The values of the table are those of sheet flow; for the floodplain of a river under deeper water they are too rough, and the command says so in a case that is not in the hydrology mode.

*Hydraulic simulation* (:ref:`case-hydraulics`). ``duration``, ``flux_tolerance`` and ``turbulence_model`` of a river case do not apply: the simulated time follows from the rain and ``hydrology.drain_time``, the run is judged by its water balance, and the kernel is set by ``hydrology.kernel``. ``hydrodynamics.wet_depth``, the shallowest water that counts as wet in the reports and on the maps, is 1 mm in the hydrology mode unless the case sets another value. The number of processor cores is set in the profile of the computer (``mpi_processes``, :ref:`solver-bindings`) or, without it, by ``telemac.n_processors``.

*Hydrology* (:ref:`case-hydrology`). The block ``hydrology`` holds the rain, the soil, the weather and the outlet. The data wizard writes most of these entries (:ref:`hydrology-data-setup`):

.. list-table::
   :header-rows: 1
   :widths: 26 18 56

   * - Entry
     - Default
     - Meaning
   * - ``rainfall``
     - required
     - The rain series: a table of time and rain (:ref:`hydrology-data-setup`).
   * - ``rainfall_units``
     - ``mm/h``
     - ``mm/h`` for intensities, ``mm`` for depths per interval.
   * - ``rainfall_stamp``
     - ``end``
     - Whether a time stamp is the ``start`` or the ``end`` of its interval.
   * - ``rainfall_start``
     - empty
     - Date and time of the model's time zero, for a series with dates.
   * - ``infiltration``
     - ``green-ampt``
     - ``green-ampt``, or ``none`` for a sealed catchment.
   * - ``green_ampt``
     - ``sadeghi``
     - The solution of the Green-Ampt model: ``sadeghi``, ``exact`` or ``travert`` (:ref:`hydrology-concept`).
   * - ``ponding_by_runon``, ``runon_depth``
     - yes, 0.001 m
     - A node with water from upslope deeper than ``runon_depth`` counts as ponded.
   * - ``soil_zones``, ``soil_zone_field``
     - empty, ``Zone ID``
     - Polygons of the soil zones and the field of their zone number.
   * - ``soil_table``
     - empty
     - The parameters of each soil zone (:ref:`hydrology-data-setup`), with sediment transport also what it can lose to erosion (:ref:`soil zones <hydrology-soil-sediment>`).
   * - ``soil_texture``
     - empty
     - One USDA texture class for the whole catchment, without a table.
   * - ``initial_water_content``
     - empty
     - The water content of the soil at the start [m³/m³], for zones without a value of their own.
   * - ``initial_saturation``
     - 0.3
     - The effective saturation that applies where no initial water content is given.
   * - ``sealed_surfaces``
     - empty
     - Polygons of roofs and roads, on which nothing infiltrates.
   * - ``weather``, ``wind``, ``evaporation``
     - empty, no, ``none``
     - The weather series and what is taken from it (:ref:`hydrology-weather`).
   * - ``wind_formula``, ``wind_threshold_depth``
     - ``flather``, 1.0 m
     - The drag of the wind, and the depth below which the wind does not act.
   * - ``open_water_factor``
     - 1.05
     - Evaporation of open water as a multiple of the reference evapotranspiration.
   * - ``outlet_condition``, ``outlet_slope``
     - ``normal_depth``, empty
     - The condition of the outflow lines and, for ``normal_depth``, the bed slope at the outlet (:ref:`hydrology-outlet`).
   * - ``drain_time``
     - 3600 s
     - Simulated time after the last rain.
   * - ``printout_period``
     - 300 s
     - Interval of the result maps.
   * - ``kernel``
     - ``finite-volumes``
     - The numerical kernel: ``finite-volumes`` or ``finite-elements`` (:ref:`hydrology-concept`).
   * - ``runoff_records``
     - empty
     - The runoff and the sediment measured at the outflow lines during the storm, for the calibration (:ref:`calibration on the measured runoff <hydrology-calibration>`).

*Morphodynamic simulation*. The block ``morphodynamics`` sets up sediment transport with GAIA, which the hydrology run couples (:ref:`hydrology-sediment`). The *Sediment transport wizard...* writes it, so the page needs no editing by hand.

*OpenFOAM* and *Calibration and validation*. The exchange with a porous body and the internal source regions of a river case are refused in the hydrology mode, because the hydrology run writes neither of them. OpenFOAM has no hydrology mode. The measurement files of the page *Calibration and validation* are depths and velocities of a river; a catchment is calibrated on the runoff and the sediment at its outflow lines instead (:ref:`calibration on the measured runoff <hydrology-calibration>`).

.. _hydrology-data-setup:

Data setup
----------

A hydrology case needs a terrain model, the outline of the catchment, a rain series and a soil. Weather is optional. The *Data wizard...* on the sub-tab *Simulations > Hydrology* guides through the data, one tab for each kind:

.. _help-hydrology-wizard:

**The data wizard.** Every tab first lists the data portals of the national meteorological agency for the country of the catchment, and then the routes aXqua has. The national agency comes first for a reason: its rain gauges and radar resolve the minutes and kilometers of a storm, and its design rainfall is what engineering practice expects. Global data sets fill in where nothing else is at hand. Nothing is written into the case file before *Save*; the files a route produces go into ``user-sources/hydrology`` beside the case file, each with a provenance file that names the source, its license and the required attribution.

.. list-table::
   :header-rows: 1
   :widths: 20 80

   * - Tab
     - Routes
   * - Rain
     - A rain record (a table of time and rain in mm/h or mm per interval); a design storm from a depth-duration table of one return period, such as KOSTRA-DWD in Germany or NOAA Atlas 14 in the United States, distributed as Euler type II (DWA-A 118), alternating block (Chow et al. 1988) or one block; or a past event downloaded from the archive of Open-Meteo (ERA5 and ERA5-Land). A reanalysis underestimates short intensities, 1-hour extremes by about 40 %.
   * - Soil
     - A soil map with a zone number per polygon and a table of the zones; one texture class for the whole catchment; or the textures of ISRIC SoilGrids (250 m). Sealed surfaces from a layer of one's own or from the class built-up of ESA WorldCover (10 m).
   * - Land cover
     - The roughness of the surface: one cover for a whole field, or the land cover map of a catchment from ESA WorldCover and OpenStreetMap, with a Manning's :math:`n` per class to confirm or change in a table (:ref:`land cover <hydrology-land-cover>`). The map also gives the sealed surfaces.
   * - Initial moisture
     - A value, or the soil moisture of ERA5-Land (0 to 7 cm) at the start of the event.
   * - Wind and sun
     - The weather series, whether its wind is applied, and how evaporation is computed.
   * - Outlet
     - The condition of the outflow lines and the numerical kernel (see below).
   * - River
     - Optional. The lines of the liquid boundaries in a table: the discharge of each inflow line and the outlet of each outflow line, for a river that flows through the catchment (:ref:`river through the catchment <hydrology-river>`). *Use these lines* writes a copy of the layer with the fields ``Target flow`` and ``Outlet`` into ``user-sources/hydrology``; the layer as drawn stays as it is. A hydrograph of the river can be selected below the table.
   * - Measured runoff
     - Optional. What was measured at an outflow line during the storm, for the calibration: a hydrograph or the runoff volume of the event, and the sediment that left with it (:ref:`calibration on the measured runoff <hydrology-calibration>`).

.. figure:: ../img/gui-hydrology-wizard.png
   :alt: The data wizard of the hydrology mode on its tab Rain
   :width: 80%

   The data wizard. (1) One tab for each kind of data. (2) The portals of the national agencies for the countries of the catchment, then the global data sets. (3) A rain record of your own, from a gauge, a radar product or a table of the agency. (4) A design storm from the depth-duration table of one return period. (5) A past event, downloaded from Open-Meteo. (6) *Next* goes to the next tab; *Save* on the last tab writes the choices into the case file.

**Rain series.** A time stamp of a rain record is the start or the end of its interval. Agencies stamp the end: the rain of 12:00 to 13:00 is reported at 13:00, which is the default of ``rainfall_stamp``. The model's time zero is the start of the first interval, or ``rainfall_start`` for a series with dates.

The station files of the DWD Climate Data Center are read as they are downloaded. ``MESS_DATUM`` holds the date as one number (``2024060213``), and the rain columns are depths in mm whatever ``rainfall_units`` and ``rainfall_stamp`` say: ``R1`` is the hour before the stamp, ``RWS_10`` the 10 minutes before it, and ``RS`` the precipitation day of the DWD, which runs from 05:50 UTC of the date to 05:50 UTC of the next day (07:30 local time before April 2001). A daily value is therefore placed about six hours after midnight, and it is far too coarse to resolve a storm. Other dates written as one number, such as the ``time`` column of MeteoSwiss, are read as dates as well.

The hyetograph file of TELEMAC itself, whose first line begins with ``#HYETOGRAPH``, is read as TELEMAC reads it: the two lines of its header are skipped, each further line gives a time in seconds and the rain depth in mm of the interval that ends at that time, and the first line marks where the series begins. The example case uses such a file.

A value of -999, the code of the DWD for a missing measurement, or an empty cell is no measurement. In the rain it stays an interval of its own, simulated as dry, and the checkup names the gaps; in the weather series it is interpolated between the readings around it. A value of the DWD covers its own hour, 10 minutes or day, so an hour or a day that a file does not have at all is a gap as well, rather than being covered by the next value. A units row under the header and a sum at the end are left out. A row inside the data whose time cannot be read stops the import with that value, because its rain could not be placed in time.

.. figure:: ../img/gui-hydrology-soil.png
   :alt: The tab Soil of the data wizard with the four ways to describe the soil
   :width: 80%

   The tab *Soil* of the data wizard. (1) The tabs, one per kind of data. (2) A soil map of your own with its table. (3) One texture class for the whole catchment, sufficient for a first model. (4) The textures of the global map SoilGrids. (5) The surfaces where no water infiltrates.

**Soil parameters.** The soil table has one row per zone, with the columns ``zone_id``, ``texture``, ``ks_mm_h``, ``suction_m``, ``theta_s`` and ``theta_i``; a value that a row leaves empty comes from its texture class. With sediment transport, further columns say what each zone can lose to erosion (:ref:`soil zones <hydrology-soil-sediment>`), and for a calibration, ``ks_min``, ``ks_max``, ``theta_i_min``, ``theta_i_max`` and ``calibration`` give the ranges (:ref:`calibration on the measured runoff <hydrology-calibration>`). Where no measurements exist, Rawls et al. (1983) give mean Green-Ampt parameters for the eleven USDA texture classes:

.. list-table::
   :header-rows: 1
   :widths: 30 20 20 15 15

   * - Texture class
     - :math:`K_s` [mm/h]
     - :math:`\psi` [m]
     - :math:`\theta_s`
     - :math:`\theta_r`
   * - sand
     - 117.8
     - 0.050
     - 0.437
     - 0.020
   * - loamy sand
     - 29.9
     - 0.061
     - 0.437
     - 0.036
   * - sandy loam
     - 10.9
     - 0.110
     - 0.453
     - 0.041
   * - loam
     - 3.4
     - 0.089
     - 0.463
     - 0.029
   * - silt loam
     - 6.5
     - 0.167
     - 0.501
     - 0.015
   * - sandy clay loam
     - 1.5
     - 0.219
     - 0.398
     - 0.068
   * - clay loam
     - 1.0
     - 0.209
     - 0.464
     - 0.155
   * - silty clay loam
     - 1.0
     - 0.273
     - 0.471
     - 0.039
   * - sandy clay
     - 0.6
     - 0.239
     - 0.430
     - 0.109
   * - silty clay
     - 0.5
     - 0.292
     - 0.479
     - 0.056
   * - clay
     - 0.3
     - 0.316
     - 0.475
     - 0.090

:math:`\theta_s` is the total porosity and :math:`\theta_r` the residual water content. The values are means over many soils of each class, and a single soil may differ from them by an order of magnitude in :math:`K_s`. The water content at the start of the event is the most sensitive of all inputs: a soil near saturation takes up little rain. It is given as ``initial_water_content`` or per zone; without it, aXqua assumes an effective saturation of 0.3 and the checkup says so.

.. _hydrology-weather:

Wind and evaporation
--------------------

The weather series is a table of time and any of the columns ``wind_speed_10m``, ``wind_direction_10m`` (the direction the wind comes from), ``shortwave_radiation`` [W/m²], ``temperature`` [°C], ``relative_humidity`` [%], ``et0`` [mm/h] and ``evaporation`` [mm/h]. Its time stamps follow ``rainfall_stamp``. With ``wind: true``, aXqua turns speed and direction into the two components of the wind and writes them for TELEMAC (``atmosphere.txt``); the drag coefficient follows Flather (``wind_formula``).

``evaporation`` takes one of four values: ``none``; ``et0``, the column et0 times ``open_water_factor``; ``penman``, the hourly FAO-56 Penman-Monteith equation from radiation, temperature, humidity and wind at the location of the catchment (Allen et al. 1998, eq. 53); and ``series``, the column evaporation as it is. The evaporation never takes more than the surface water that is there after infiltration.

.. _hydrology-outlet:

Boundaries and outlet
---------------------

**The outline is a wall.** The outline of a hydrology case is the drainage divide of the catchment. Along a divide, a solid wall is not an approximation but the definition of the divide: no surface water crosses it. Where the outline is not the divide, the terrain slopes out of the domain under the wall, and in the model the water collected upslope ponds against it. The hydrology checkup finds these places (:ref:`preprocessing-checkup`).

**The outlet.** Water leaves through the outflow lines of ``boundaries.liquid_boundaries``, drawn on the outline across the outlet of the catchment. As in a river case (:ref:`case-boundaries`), every node of the outline that is not covered by a line is a closed wall. Inflow lines are optional and bring in the hydrographs of catchments upstream that are not part of the model. ``hydrology.outlet_condition`` sets what the outflow lines prescribe:

.. list-table::
   :header-rows: 1
   :widths: 18 82

   * - Outlet
     - Meaning
   * - ``normal_depth``
     - The default. TELEMAC's stage-discharge curve Z(Q) of each outflow line: the level at which the section of that line conveys the discharge in uniform flow, from the terrain model, the bed roughness of the section and the bed slope upstream of it. A measured rating curve (``boundaries.stage_discharge``) takes its place where one exists.
   * - ``free``
     - Nothing is prescribed: depth and velocity have no gradient across the line. This holds only where the flow leaves supercritical, at a steep and smooth outlet.
   * - ``elevation``
     - The fixed level ``boundaries.prescribed_elevation``, for a catchment that drains into a lake or a large river.
   * - ``overfall``
     - No water is held at the outflow lines: the water leaves as over a brink, at critical flow at most, and none comes back. For an outline that is not a divide but the lower edge of a field, a terrace or a bank, over which the terrain falls away.

``normal_depth`` is the counterpart of the outflow condition ``stage_discharge`` of a river case, with one difference: a river case takes the level from the rating curve at the discharge that enters the model, which for a steady run is one level, while TELEMAC moves the level of a hydrology outlet along the curve with the discharge that leaves through it.

A free outlet appears to be the natural choice, since zero gradient on a uniform slope is normal flow. In the tests of aXqua it was not: a channel at 2 % with a Manning coefficient of 0.03 runs a few centimeters deep near critical flow, and its free outlet filled up into a standing pond with the finite-volume kernel and became unstable with the finite-element kernel, where TELEMAC reported velocities entering through the free boundary. ``normal_depth`` drained the equilibrium discharge :math:`Q = i A` of the same catchment to 0.01 % with both kernels.

**A field instead of a catchment.** A field, a plot or a terrace is often the object of a study, and its outline is no divide: water leaves it over whole edges, wherever the terrain falls away beyond them. These edges are outflow lines, and ``overfall`` is their condition. TELEMAC sets the depth at a node of a prescribed level to the level minus the bed elevation, and to zero where that is negative. aXqua therefore prescribes a level 1 m below the lowest node of the mesh, and every node of the lines gets a depth of zero. The finite-volume kernel takes that depth as a dry state outside the line, so water flows out of a wet cell the way it flows into dry land, and no water can come in. The finite-element kernel holds the nodes of the lines dry, which on the example field also let no water in. A Z(Q) curve does not fit such an edge, because one level for an edge that runs across the slope is the level of its lowest point only. The free outlet copies the state inside the domain to the outside, so water flows in wherever the velocity at the edge points into the domain. On the arable field of the example case ``example-agrohydrology``, a free outlet took in 2.7 m³/s through the lower edge of the field 16 minutes after the runoff began. The other edges of a field stay walls, so the field receives no run-on from its neighbors. The hydrology checkup shows whether any of its own water still crosses a wall.

.. _hydrology-river:

**A river through the catchment.** The runoff of a catchment usually drains into a river that already has a discharge where it enters the model. How much water and sediment the slopes deliver to that river is often the question of the study, and the river is optional in the hydrology mode. It is two lines of the layer of the liquid boundaries, where it crosses the outline: an **inflow** line where it enters, and an **outflow** line where it leaves. The inflow line takes the discharge of the river from the field ``Target flow`` [m³/s], or the case gives it as ``boundaries.prescribed_flowrate`` or as the hydrograph ``boundaries.inflow``. The outflow line has an outlet of its own, set in the field ``Outlet``: ``normal_depth`` for a river that continues downstream, or ``elevation`` where it flows into a lake or a larger river. The other outflow lines keep ``hydrology.outlet_condition``, for example ``overfall`` along the lower edges of a field beside the river. The tab *River* of the data wizard fills both fields in a table, so the layer needs no editing of its attributes in QGIS:

.. code-block:: text

   Type (inflow/outflow)   Target flow   Outlet
   inflow                  1.5
   outflow                               normal_depth
   outflow                                               (the edge of a field: the outlet of the case)

Where two outflow lines with different outlets touch, the build turns two nodes of the outline between them into walls. TELEMAC starts a new boundary only where the codes of neighboring nodes differ, so two touching lines with the same code would otherwise become one boundary with one level, and it accepts neither a single wall node between two liquid ones nor a single liquid node between two wall ones. The two nodes are taken from the longer of the two lines, so that a narrow river keeps its nodes; the log of the build names how many there were. The hydrology checkup warns when a river enters but every outflow line is free or an overfall, because the river would then leave the model as over a brink (:ref:`axqua-hydrology-river-without-outlet`).

The Green-Ampt infiltration applies to every node, also to the bed of the river. A river bed is saturated and takes up little water, so give the river channel a soil zone with :math:`K_s` = 0, or draw it as a sealed surface (``hydrology.sealed_surfaces``). On a test catchment with a river of 0.2 m³/s, the bed without such a zone took up 105 m³ of river water in 25 minutes, three times the rain on the catchment. The result reports the volume through each line in ``boundary-volumes.csv`` (:ref:`hydrology-run`): the water the catchment delivers to the river is the volume that leaves through the outflow line of the river minus the volume that enters through its inflow line.

**Roughness of the outlet.** The level of ``normal_depth`` depends on the roughness of the outlet section. With Manning's equation, :math:`h \sim (n Q / (b \sqrt{S}))^{3/5}`, so that an error of 20 % in :math:`n` changes the depth at the outlet by about 12 %. The disturbance fades upstream over a length of about :math:`h/S`: 50 m for a depth of 0.5 m on a slope of 1 %, 1 km for a depth of 1 m on a slope of 0.1 %. The outlet therefore belongs a few such lengths downstream of where results are read. The roughness is that of the roughness zones at the outlet, or of ``friction.default_law`` and ``default_coefficient``. Given as Manning's :math:`n` or a Strickler coefficient, it enters the section as :math:`C = R^{1/6}/n`, which is how TELEMAC computes the friction of these laws; a Nikuradse :math:`k_s` enters through the logarithmic law of Keulegan. The keyword ``LAW OF FRICTION ON LATERAL BOUNDARIES`` plays no part: TELEMAC applies it to solid walls only.

**Why not a depth from the local velocity.** A condition that sets the depth at each outlet node from the local velocity with Manning's equation prescribes a depth that goes to zero wherever the velocity is small, which drains ponded water at the start and during the recession, and it feeds the velocity back into the prescribed depth, which oscillates in subcritical flow. The Z(Q) curve of the whole section has the same physics without that feedback.

.. _hydrology-sediment:

Sediment transport
------------------

The runoff of a catchment transports soil: the flow detaches it where its shear stress exceeds what the soil resists, transports it downslope in suspension and as bed load, and deposits it where it slows down. How much soil leaves a field, or reaches a river that flows through the catchment, is often the question of a hydrology study, so aXqua strongly recommends sediment transport in the hydrology mode. It uses GAIA, TELEMAC's module for sediment transport and bed evolution, coupled into the hydrology run: GAIA computes the transport at every time step from the flow of TELEMAC-2D, with the finite-volume kernel of the hydrology mode as with the finite elements. The checkup asks for sediment transport as long as the case has not decided (:ref:`axqua-hydrology-sediment-undecided`).

.. _help-sediment-wizard:

**The Sediment transport wizard.** *Sediment transport wizard...* on the sub-tab *Simulations > Hydrology* opens a window with four tabs:

#. *Soil layer*: the thickness of the soil that can erode, above a bed that does not. On a field this is the plow layer, about 0.3 m on the subsoil; on a hillslope, the topsoil on the rock or on a compacted layer. Where the flow has removed the whole layer, erosion stops.
#. *Grain sizes*: what the soil is made of: the soil zones of the case, offered first where its soil table has several (:ref:`soil zones <hydrology-soil-sediment>`), a USDA texture class (the one the case gives for the infiltration, ``hydrology.soil_texture``, comes first among them), *Clay*, *Sand*, the shares of sand, silt and clay, or the median grain size :math:`d_{50}` from a sieve analysis. A texture class stands for the shares at the middle of its field in the texture triangle, so the shares or :math:`d_{50}` of the soil itself are better.
#. *Recommendation*: the transport formula and the sediment classes that aXqua recommends for the soil and the median slope of the catchment, with the reasons and what to look out for. The check box *Transport sediment (strongly recommended)* is ticked.
#. *Save* writes the block ``morphodynamics`` into the case file. With the check box unticked, the case is saved with ``enabled: false`` and remains hydraulic only; the checkup then no longer asks. Build the case again after a change.

.. figure:: ../img/gui-sediment-wizard.png
   :alt: The Sediment transport wizard on its tab Recommendation
   :width: 80%

   The *Sediment transport wizard* on its tab *Recommendation*. (1) One tab for the soil layer, the grain sizes, the recommendation and saving. (2) The recommended transport and the median slope of the catchment. (3) Why: the soil, the classes and the range of the formulas. (4) What to look out for. (5) The settings Save writes. (6) *Transport sediment*, ticked by default.

In a terminal, ``axqua hydrology sediment <case-file> --soil texture --texture "silt loam" --thickness 0.3`` gives the same recommendation (``--soil`` is one of ``texture``, ``clay``, ``sand``, ``shares`` with ``--sand``, ``--silt`` and ``--clay`` in %, ``grain`` with ``--d50`` in mm, or ``zones`` for the soil zones of the case).

**The recommendation.** The soil decides how it moves. Sand grains move one by one, rolling and saltating near the bed (bed load) or lifted into the flow (suspension), at a rate that depends on the grain size and the shear stress of the flow. Clay and fine silt stick together: they erode as aggregates once the shear stress exceeds a critical value, travel in suspension and settle where the flow slows. Most soils are a mixture of both. aXqua chooses among GAIA's formulas as follows:

.. list-table::
   :header-rows: 1
   :widths: 24 36 40

   * - Soil
     - Sediment classes
     - Transport
   * - Sand (at least 70 % sand, or :math:`d_{50}` from 0.062 to 2 mm)
     - One non-cohesive class: 0.25 mm, or :math:`d_{50}`
     - Bed load after van Rijn (1984a, GAIA formula 7) and, up to :math:`d_{50}` = 0.5 mm, suspension with the equilibrium concentration of van Rijn (1984b, formula 3)
   * - Clay (at least 40 % clay, or :math:`d_{50}` below 0.062 mm)
     - One cohesive class: 0.005 mm where clay dominates, 0.02 mm where silt does
     - Suspension only: erosion after Partheniades (1965) above a critical shear stress, deposition after Krone (1962)
   * - Loams and silts (everything between)
     - A cohesive class of the silt and clay share, and a non-cohesive class of 0.15 mm for the sand share
     - The sand after van Rijn, the fines after Partheniades and Krone
   * - Gravel (:math:`d_{50}` above 2 mm)
     - One non-cohesive class of :math:`d_{50}`
     - Bed load after Meyer-Peter and Müller (1948, formula 1), no suspension

van Rijn derived his bed-load formula for grains of 0.2 to 2 mm and his suspended load for 0.1 to 0.5 mm, which is the sand of soils; Meyer-Peter and Müller derived theirs for gravel and coarse sand, which is why the gravel takes it. Where the median slope of the catchment exceeds 2 %, the slope effect of Koch and Flokstra (1981) turns the bed load downhill. Above 20 % the formulas, which were derived for rivers, are far outside their range, and the wizard says so: read such results as an order of magnitude. GAIA computes the settling velocity of each class from its diameter.

A cohesive soil needs three parameters that a texture class does not give: the critical shear stress for erosion (0.5 N/m²) and the Partheniades constant (0.001 kg/m²/s), which are GAIA's defaults, and the dry density of the soil (1300 kg/m³, typical of arable topsoil). They are starting values. The erodibility of real soils spans orders of magnitude, so a study that reads absolute masses calibrates them against measured sediment yields.

.. _hydrology-soil-sediment:

**Soil zones.** The soil zones that give the infiltration (``hydrology.soil_zones`` with the soil table) can also say what each zone can lose to erosion. The sediment classes stay the same everywhere, as the block ``morphodynamics`` sets them up; a zone changes the share of each class, the thickness of its soil that can erode and its cohesive soil, through optional columns of the soil table:

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - Column
     - Meaning
   * - ``sand``, ``silt``, ``clay``
     - The shares of the zone [%], all three or none. Silt and clay go to the cohesive classes and sand to the non-cohesive ones, each part split among its classes as the block splits it.
   * - ``fraction_1``, ``fraction_2``, ...
     - The share of each sediment class, in the order of ``morphodynamics.sediment_classes``, instead of sand, silt and clay; scaled to add up to 1.
   * - ``layer_thickness``
     - The thickness of the soil that can erode [m]; 0 where nothing erodes, such as a paved yard or bare rock.
   * - ``mud_erosion_shear``
     - The critical shear stress for erosion of the cohesive soil [N/m²].
   * - ``partheniades``
     - The Partheniades constant of the cohesive soil [kg/m²/s].
   * - ``mud_concentration``
     - The dry density of the cohesive soil [kg/m³], which says how compact it is: its porosity is 1 minus the dry density divided by the density of the grains, 0.51 at 1300 kg/m³ and 2650 kg/m³.

An empty cell takes the value of the block ``morphodynamics`` as GAIA reads it, a keyword of ``extra_keywords`` included. A zone without shares of its own takes those of its texture class (the middle of its field in the texture triangle) when the table has several zones; a table of one zone describes the soil of the block, whose shares the wizard may have set more precisely, so its texture class alone changes nothing there. A zone whose texture is ``sealed``, whatever its ``layer_thickness``, and every node under a sealed surface (``hydrology.sealed_surfaces``), has no soil that can erode. For example:

.. code-block:: text

   zone_id,texture,theta_i,sand,silt,clay,layer_thickness,mud_erosion_shear,mud_concentration
   1,loam,0.25,,,,0.3,,
   2,clay loam,0.30,25,40,35,0.2,1.5,1450
   3,sealed,,,,,,,

The *Sediment transport wizard* offers *The soil zones of the case* first where the soil table has several zones (``--soil zones`` in a terminal). It sets up the classes for the mean of the zones weighted by their area outside sealed surfaces, and both a cohesive and a non-cohesive class wherever the zones fall under different rules, such as a sand beside a clay, so that each zone keeps what it is made of. The checkup names a zone made largely of a kind that the classes lack (:ref:`axqua-hydrology-soil-sediment-classes`).

GAIA's keywords give one bed for the whole model, so the build writes the bed of every node into ``gaia-start.slf`` beside the geometry, the file GAIA continues from (``PREVIOUS SEDIMENTOLOGICAL COMPUTATION FILE``). It holds per node what GAIA would compute from the keywords: the thickness of the layer, the mass of each class after GAIA's own rule, the dry density, and the critical shear stress and the Partheniades constant where a zone gives its own. Without them, GAIA takes these two from its keywords, which a calibration can then vary. On a test catchment, a uniform soil written this way and the same soil given by the keywords gave the same results to the last digit, also with erosion, and a case of two zones run on four processor cores differed from its serial run no more than a case without zones does. The porosity of the sand (``LAYERS NON COHESIVE BED POROSITY``, 0.4) is one value per bed layer in GAIA and cannot differ between zones. Where every zone comes out as the block, no file is written and the keywords alone describe the bed. The log of the build lists each zone with its shares, its thickness and its cohesive parameters.

.. _hydrology-sediment-coupling:

**Suspended sediment in thin water.** GAIA gives TELEMAC-2D the erosion and the settling velocity of every suspended class, and the finite-volume kernel of TELEMAC up to v9.1 applies both explicitly, with the values at the start of the time step. This suits a river, but not the water of a storm on a field, which is millimeters deep. Sand of 0.15 mm settles through about 4 mm of water in a time step of 0.25 s. Where the water is shallower, more sand is deposited than the water contains: the concentration becomes negative, changes its sign from step to step and grows until TELEMAC stops the run. In addition, nothing settles below GAIA's minimum depth of 1 mm, so that a film of water that soaks into the soil concentrates its sediment without a limit, and the bed receives the sediment of the end of the step while the water loses that of its start.

aXqua therefore corrects this coupling for a run with suspended sediment in the finite volumes. Erosion and settling of a step are divided by :math:`1 + w \, \Delta t / h` (settling velocity :math:`w`, time step :math:`\Delta t`, water depth :math:`h`), which is the implicit form of the same equation: it is stable at every depth and has the same equilibrium concentration. Water that soaks into the soil or evaporates leaves its sediment at the surface, the suspended sediment also settles below the minimum depth, and the bed receives what the water loses. Only in the first time step of a run does TELEMAC's finite-volume kernel still leave out the change of the bed, which is a fraction of a second. In deep water the correction changes next to nothing. A TELEMAC that aXqua 1.9.0 or a later version installed has this correction. For any other TELEMAC, the build reads the two routines ``init_trac.f`` and ``fv_balance.f`` from the installation, inserts the lines and writes the copies into the folder ``user_fortran`` of the case; TELEMAC itself stays as it is. Where that version of TELEMAC has other lines at these places, the build says so in the log and uses TELEMAC's own coupling. A test without any flow shows the difference: 1 g/l of a sediment that settles at 15 mm/s in still water 1.5 mm deep, in steps of 0.25 s. The concentration of TELEMAC's finite volumes is -1.5 g/l after one step, 5.1 g/l after four and beyond a billion after 20 s. With the correction, it is 0.29 g/l after one step and 0.007 g/l after four, as in the finite elements of TELEMAC, and it goes to zero. On a test catchment with a soil that erodes easily, TELEMAC's own coupling stopped the run after 5 minutes of rain with a concentration of 2559 g/l. With the correction, the run reached its end, and erosion minus deposition differed from the sediment that the water gained by 0.03 % of the eroded mass.

**What the build writes.** With ``morphodynamics.enabled``, the build writes the GAIA steering file ``gaia.cas`` beside ``hydrology2d.cas`` and couples it (``COUPLING WITH : 'GAIA'``). The suspended classes are tracers of TELEMAC-2D: the build declares that the rain contains none of them, and gives the inflow and outflow lines their codes for tracers, so that suspended sediment can leave the model. A river through the catchment (:ref:`river through the catchment <hydrology-river>`) brings the bed load that its flow can transport, GAIA's equilibrium at an inflow, and clear water without suspended sediment. The entries of the block that the wizard sets:

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - Entry
     - Meaning
   * - ``enabled``
     - Sediment transport on or off.
   * - ``sediment_classes``
     - The classes, each with ``diameter`` [m], ``density`` [kg/m³], ``type`` (``CO`` cohesive, ``NCO`` non-cohesive) and ``fraction`` of the soil.
   * - ``bedload``, ``bedload_formula``
     - Bed load of the non-cohesive classes, and its formula (7 van Rijn, 1 Meyer-Peter and Müller).
   * - ``suspended_load``, ``suspension_formula``
     - Suspension of the non-cohesive classes, and the formula of their equilibrium concentration (3 van Rijn). Cohesive classes are always in suspension.
   * - ``layer_thickness``
     - The thickness of the soil that can erode [m].
   * - ``mud_erosion_shear``, ``partheniades``, ``mud_concentration``
     - The critical shear stress [N/m²], the Partheniades constant [kg/m²/s] and the dry density [kg/m³] of a cohesive soil.
   * - ``slope_effect``
     - The slope effect of Koch and Flokstra on the bed load.
   * - ``soil``
     - What the wizard was given, to start from when it is opened again.

The other entries of the block, described in :doc:`morphodynamic-simulations`, keep their defaults.

**With a river.** A river that flows into the model narrows the sediment setups that TELEMAC v9.1.1 can run. The river brings clear water over a bed that its flow erodes at its full capacity, and the finite-volume kernel applies GAIA's erosion and deposition explicitly, with a deposition rate that grows with the grain size. Measured on a test catchment with a river of 0.2 and 1 m³/s: suspended sand of 0.1 and 0.15 mm runs, also together with a cohesive class, as the wizard sets it up for a loam; suspended sand of 0.25 to 0.5 mm runs only without a cohesive class and when the river enters at GAIA's equilibrium concentration (``morphodynamics.equilibrium_inflow``, which the wizard switches on for a sand), and coarser suspended sand stops TELEMAC also then; bed load without any class in suspension, which the wizard recommends for gravel, ends in a crash of GAIA. Without a river, all of these soils run. The checkup therefore refuses a case with a river whose sediment setup lies outside what ran (:ref:`axqua-hydrology-sediment-with-river`), and the wizard says so in its recommendation. Neither the number of bed layers nor the mixture of clay and sand as such is the cause: GAIA allows any combination of cohesive and non-cohesive classes.

**Results.** *Load results* adds the bed change of GAIA (``rgaia.slf``, in meters, negative where the soil eroded) and the bed shear stress, and the concentration of each suspended class in g/l from ``r2d-hydrology.slf``. The report of the run writes ``sediment-budget.csv`` into ``postprocessing/hydrology``: the mass eroded into suspension, the mass deposited again, the net loss of the bed to the suspension, the suspended mass transported out through the liquid boundaries and the mass still in suspension at the end, all in kg; ``boundary-volumes.csv`` gains the bed load through each boundary in kg (column ``bedload_kg``, positive entering). For a river through the catchment, the sediment that the catchment delivers to the river is the suspended load that leaves plus the bed load that leaves through the outflow line of the river minus the bed load that enters through its inflow line.

The erosion and the deposition come from GAIA's erosion and deposition fluxes at every listing printout, integrated over time, and so does the bed load through each boundary. The net loss of the bed, the suspended mass transported out and the mass left in suspension come from TELEMAC's balance of its tracers, summed over every time step: GAIA applies erosion and deposition through the source term of each suspended class, so the quantity that TELEMAC reports as created by the source term is erosion minus deposition. aXqua compares the two: when the integrated erosion minus deposition differs from TELEMAC's net loss by more than 5 %, the listing printouts are too far apart to integrate the fluxes, the log says so, and erosion and deposition are approximate (a shorter ``LISTING PRINTOUT PERIOD`` makes them exact); the net loss and the mass transported out remain exact. GAIA's own final sediment balance appears only when the last time step is a planned step number, which a run with a variable time step does not reach.

In a run on several processor cores with the finite-volume kernel, TELEMAC v9.1.1 writes into each processor's listing only the suspended mass that left through the boundaries of that processor's part of the mesh. aXqua therefore adds the listings of all processors before it deletes them. aXqua 1.2.0 read the main listing only and booked the mass that left through the other parts as deposited.

**Where the soil erodes.** GAIA compares the critical shear stress with the skin friction, the part of the bed shear stress that acts on the grains, and not with the whole shear stress that the map shows. On a rough field under a few millimeters of water, the skin friction is only about a tenth of the whole, because plants, clods and tillage take the rest. In the example, the bed shear stress reaches 7 N/m², but the critical value of 0.5 N/m² is exceeded only where the water collects to about 4 mm on a steep slope. Such a result depends strongly on the mesh and on the critical shear stress, so compare the sediment in the :ref:`mesh study <mesh-study-catchment>` and calibrate it. In the first meters inside an outflow line with the outlet ``overfall``, the water speeds up to the edge, over which it falls freely in the model. If the terrain goes on beyond the edge in reality, the erosion in this strip is overestimated.

**Limits.** GAIA detaches soil by the shear stress of the flow only. The detachment by raindrops, which dominates on bare soil under sheet flow a few millimeters deep, and the erosion of rills are not represented, so the model underestimates the erosion of interrill areas and is best used for where the eroded soil goes. The transport formulas were derived for rivers, and their parameters for a soil are starting values to be calibrated against measured sediment yields.

.. _hydrology-preprocessing:

Preprocessing
-------------

The preprocessing builds a hydrology case with the same five steps as a river case (:ref:`preprocessing-workflow`), and *Build* on the *Preprocessing* tab starts it as a job. In a terminal, the command is ``axqua <case-file>``. What the steps do in the hydrology mode:

#. **Terrain.** The terrain model is converted to the coordinate reference system of the case and cut to the outline.
#. **Mesh.** Gmsh (Geuzaine and Remacle 2009) divides the catchment into near-equal triangles with its Frontal-Delaunay algorithm, and each node receives its bed elevation from the terrain model, its roughness zone and its soil: :math:`K_s` (``KS``), the product of suction head and moisture deficit (``GA SUCTION A``) the moisture deficit (``GA DELTA THETA``) and the soil zone (``SOIL ZONE``), which the runoff routine reads from the geometry file. As in a river case, two builds from identical inputs give meshes that differ by less than 1 % in the number of nodes (:ref:`preprocessing-meshing`).
#. **Boundaries.** The nodes on the outflow lines get the code ``5 4 4`` (a prescribed level) or, with a free outlet, ``4 4 4``, each line by its own outlet; the nodes on inflow lines ``4 5 5``; all other nodes of the outline are walls (``2 2 2``). Between two touching outflow lines with different outlets, two nodes become walls (:ref:`river through the catchment <hydrology-river>`).
#. **Simulation settings.** aXqua writes the forcing (rain and evaporation, ``forcing.txt``), the wind (``atmosphere.txt``), the outlet curves of ``normal_depth``, the generated infiltration routine (``user_fortran/runoff_greenampt.f``), the steering file ``hydrology2d.cas`` and, with sediment transport, the GAIA steering file ``gaia.cas`` (:ref:`hydrology-sediment`). No ``steady2d.cas`` is written, because a catchment has no steady state.
#. **Measurements.** The measured runoff is read when the calibration starts, not by the build (:ref:`calibration on the measured runoff <hydrology-calibration>`).

The model is written to ``axqua-case/simulation/``. As for a river case, the log file ``axqua.log`` in that folder reports the quality of the mesh with its shortest edge, which limits the time step of the whole run, and the soil that each zone received.

**The hydrology checkup.** Before the build, the hydrology checkup examines the data of the case; it is described with the other checks in :ref:`preprocessing-checkup`. Its findings are shown in the box *Hydrology checkup* of the *Preprocessing* tab and on the sub-tab *Simulations > Hydrology*, and it runs at the start of every build, where an error stops the build. ``axqua check <case-file>`` includes it without the analysis of the terrain model, which ``axqua hydrology check <case-file>`` and the button *Check* add. The checkup:

* reads the rain series and the weather series, and names gaps, an unusually intense rain, rain from a reanalysis and weather that does not cover the run;
* checks the soil zones and their values against the texture classes of Rawls et al. (1983), and names a missing initial water content;
* names a closed catchment without an outflow line, a free outlet, the finite-element kernel and a drain time that is short for the size of the catchment, and estimates the number of elements of the mesh;
* names a river through the catchment without an outflow line that holds its level, an unknown outlet in the column ``Outlet``, a case that has not decided on sediment transport, a sediment setup that TELEMAC cannot run with a river inflow, and a grain size outside the range of the chosen transport formula;
* routes the water of every cell of the terrain model to the outline (priority flood, Barnes et al. 2014) and names every stretch of a wall over which a large area drains, where the outline does not follow the divide;
* fills the closed depressions of the terrain model to their spill level and names the largest ones with their volume, because a depression keeps the rain until it is full. That is right for a pond and wrong where the terrain model blocks a culvert or the opening of a bridge, which then has to be cut into the terrain model or modeled as an outflow line.

Every finding names its remedy, and :doc:`../troubleshooting/warnings` and :doc:`../troubleshooting/errors` explain each of them.

.. _hydrology-run:

Run and results
---------------

The run starts dry and lasts until ``drain_time`` after the last rain. *Submit* on the sub-tab *Simulations > Hydrology* runs it as a job, which continues when QGIS is closed (:ref:`plugin-job-execution`); in a terminal, the command is ``axqua submit <case-file> --kind hydrology``. The column *Progress* of the job list shows the simulated share of the storm. There is no steady state and no hotstart: every run starts from the dry catchment and replaces the result of the previous one, so copy the folder ``axqua-case/`` before a run whose predecessor is to be kept.

.. figure:: ../img/gui-hydrology.png
   :alt: The sub-tab Hydrology of the tab Simulations
   :width: 70%

   The sub-tab *Hydrology* of the tab *Simulations*. (1) The sub-tab. (2) *Build* prepares the case, *Submit* runs it as a job. (3) The data of the case, with the position and the area of the catchment and whether it transports sediment. (4) The findings of the hydrology checkup. (5) *Data wizard...* opens the data wizard (figure above), *Sediment transport wizard...* the setup of the sediment (:ref:`hydrology-sediment`); *Check* runs the checkup again, including the analysis of the terrain model.

After the run, aXqua writes into ``postprocessing/hydrology``:

* ``hydrograph.csv`` and ``hydrograph.png``: the rain above, the discharge at the outlet below, over one time axis;
* ``water-balance.csv``: rain, inflow, outflow, infiltrated and evaporated volumes, the water left on the catchment, TELEMAC's mass error, the runoff coefficient and the peak discharge with its time. The runoff coefficient is the net outflow (outflow minus inflow) over the rain, which for a catchment without inflow lines is the outflow over the rain;
* ``boundary-volumes.csv``: the volume through each liquid boundary over the run, positive entering, with its kind and outlet, and with sediment transport the bed load in kg. For a river through the catchment, the volume out at its outflow line minus the volume in at its inflow line is what the catchment delivers to it;
* ``sediment-budget.csv``, with sediment transport: the sediment budget of the run (:ref:`hydrology-sediment`).

The volumes come from TELEMAC's own water balance and from the line ``AXQUA HYDROLOGY`` that the generated routine writes into the listing. The water balance takes the place of the flux balance of a river case (:ref:`hydraulics-dry-runs`): rain and inflow equal infiltration, evaporation, outflow and the water left on the catchment, and the remainder is the error of the volume, given relative to the water that entered (rain and inflow). On the test catchments and the example case it closes to less than 0.001 % of the rain. With a river, the error also includes the integration of the boundary fluxes between two listing printouts, which grows with the discharge of the river. Water left on the catchment at the end points to depressions or to a drain time that was too short.

**Maps.** *Load results* adds the water depth, the velocity, the infiltrated depth and TELEMAC's high water mark and highest velocity of the run to QGIS (the high water mark drawn as the highest water depth, the mark minus the bed), with the styles of :ref:`help-postprocessing-qgis`. The map of the water depth shows water from 1 mm on, because the sheet flow of a hillslope is millimeters deep; a river case starts at 1 cm. The threshold is ``hydrodynamics.wet_depth``, which a case may set to another value. TELEMAC itself records its maxima only where the water is deeper than 1 cm (``preres_telemac2d.f``), so that on a hillslope the high water mark and the highest velocity show the furrows, channels and ponds, and not the sheet flow between them. The result also has, at the nodes of each outflow line, the discharge that leaves through that line (``OUTFLOW``, m³/s), the volume that has left through it so far (``OUTFLOW VOLUME``, m³) and its largest discharge so far (``PEAK OUTFLOW``, m³/s), zero elsewhere; these are TELEMAC's own fluxes through the liquid boundaries, the ones of the listing, one time step behind. With suspended sediment, the mass that has left through the line so far (``SEDIMENT YIELD``, kg, without the bed load) takes the place of the largest discharge, because TELEMAC-2D has room for four such variables only. The result holds one map every ``printout_period``. The *Temporal Controller* of QGIS steps through them, and *aXqua > Export movie* turns them into a video of the storm (:ref:`help-postprocessing-qgis`). For ParaView and VisIt, ``axqua export <case-file> --result r2d-hydrology.slf`` converts the result into VTK files (:ref:`Export of TELEMAC results <export-telemac-results>`).

**Disk space.** *Clean Up* (:ref:`help-cleanup`) offers to remove the earlier time steps of results. For a river case these are the filling of the reach; for a hydrology case they are the storm itself. The hydrograph and the water balance are kept, because they are read from the listing, and the high water mark and the highest velocity are kept in the last time step, but the maps of the storm are lost. Keep every 5th or 10th time step rather than only the last one.

.. _hydrology-mesh-calibration:

Mesh resolution, calibration and limits
---------------------------------------

**Mesh resolution.** The mesh decides which flow paths a catchment model resolves (Caviedes-Voullième et al. 2012), so a hydrology case needs a mesh convergence study as much as a river case. A storm has no steady state, so the study (:doc:`mesh-convergence`) runs the hydrology run of the case on four meshes whose edge lengths differ by the ratio 1.3 (Celik et al. 2008) and compares them on the runoff volume and the peak discharge through each outflow line and on the highest water depth at points on the runoff paths (:ref:`A catchment in the hydrology mode <mesh-study-catchment>`). It needs the hydrology run of the case first, because the points come from it. On the sub-tab *Mesh convergence*, *Submit* starts it as for a river case. Each refinement by 1.3 costs about 2.2 to 2.6 times the computing time of the previous mesh, so the study takes about ten times as long as one hydrology run.

.. _hydrology-calibration:

**Calibration on the measured runoff.** A storm leaves one thing to compare a runoff model with that covers the whole catchment: the runoff at its outflow lines. The Bayesian calibration with HydroBayesCal (:doc:`calibration-validation`) adjusts the saturated hydraulic conductivity :math:`K_s` of the soil and Manning's :math:`n` of the land cover to it. :math:`K_s` controls how much rain becomes runoff, and :math:`n` controls when it arrives at the outflow line. The calibration is optional, and it is only worth its computing time with measurements of the storm that the case simulates. What to measure in the field, with as little effort as possible, is planned by the survey planner: :ref:`Soil, rain and runoff of a catchment <survey-soil>`.

Enter the measurements on the tab *Measured runoff* of the *Data wizard...* (sub-tab *Hydrology*), one outflow line after the other. The case file then holds them in ``hydrology.runoff_records``:

.. code-block:: yaml

   hydrology:
     runoff_records:
     - line: north edge              # the name in the liquid-boundary layer
       values: user-sources/runoff-north.csv
       units: l/s                    # or m3/s
       clock_offset: -1              # [h] a gauge in CET, the rain in UTC
       error: 0.1                    # share of the value
       concentrations: user-sources/samples-north.csv
     - line: outflow line 2          # a line without a name, by its order
       values: user-sources/runoff-2.csv

* ``values`` is a table of time and discharge. Times are seconds from the start of the rain series, or dates if the rain series has dates. If the header of the discharge column names a unit, such as ``Q [l/s]``, it has to be the one in ``units``; aXqua stops where they differ.
* ``volume`` replaces ``values`` where only the runoff volume of the event is known (m³), for example from a tank. As soon as one entry is a volume, aXqua compares all of them as volumes.
* ``line`` is the whole outflow line. Lines with the same name in the layer are numbered in the order of the layer: *ditch (1)* and *ditch (2)*. Runoff that leaves over a long field edge can rarely be gauged as a whole. Draw the part that drains into your ditch or gutter as an outflow line of its own, and build the case again.

.. figure:: ../img/gui-hydrology-runoff.png
   :alt: The tab Measured runoff of the data wizard with the hydrograph of an outflow line
   :width: 80%

   The tab *Measured runoff* of the data wizard. (1) The outflow line at which the runoff was measured. (2) The button that takes the entries for this line. They are written into the case file on the last tab.

A hydrograph is compared at about 24 times that are spread evenly over the event. Readings of one hydrograph are not independent of each other: a model that is a little late is late at every reading. HydroBayesCal treats them as independent, so more readings would make the result look more certain than it is (Schoups and Vrugt 2010). The error of a reading is the given share of its value, and at least 2 % of the measured peak.

**What is calibrated.** For each soil zone, the calibration varies a factor on :math:`K_s`, on a logarithmic scale because :math:`K_s` is log-normally distributed in a soil. The optional columns ``ks_min`` and ``ks_max`` (mm/h) of the soil table give its range, ideally from the infiltration tests of the survey. If the table has no such column, every zone that covers at least 10 % of the catchment gets a range from a quarter to four times its :math:`K_s`, which is an assumption of aXqua. The initial water content is not calibrated unless you give its range in ``theta_i_min`` and ``theta_i_max``: a wetter soil and a lower :math:`K_s` have nearly the same effect on the runoff, so one storm cannot tell them apart, and the water content is the easier one to measure. ``calibration: no`` in the soil table leaves a zone out. The land cover table has the same column, and its ``roughness_min`` and ``roughness_max`` are the range of Manning's :math:`n` (:ref:`land cover <hydrology-land-cover>`).

The measured runoff of a storm determines only a few parameters. Jakeman and Hornberger (1993) found that even long records of rain and streamflow support models with about four. A single hydrograph has a volume, a peak and the time of the peak, so aXqua calibrates at most three parameters per hydrograph and one per runoff volume, and refuses to start with more. Keep the largest soil zone and the largest land cover then.

**Run.** Build the case, run its hydrology simulation, and select *Submit* on the sub-tab *Calibration*, or in a terminal:

.. code-block:: text

   axqua submit <case-file> --kind calibration
   axqua submit <case-file> --kind calibration --option prepare_only=true

Every run is the hydrology run of the case, including its sediment transport, with other values of the parameters. Two parameters need 32 initial runs and at least 25 more in the active learning, so the calibration takes about 60 times as long as one hydrology run. The report (:ref:`calibration-quality`) additionally shows the measured hydrograph with the range of all runs and the best run (``runoff.png``). aXqua also writes the soil table and the roughness table with the calibrated values into the folder of the report (``soil-calibrated.csv``, ``roughness-calibrated.csv``). To use them, select these files as *Soil table* and *Roughness table* in the case settings, and build the case again.

.. figure:: ../img/hydrology-calibration-twin.png
   :alt: Measured discharge as dots along the best run of the calibration, within the wide range of all runs
   :width: 80%

   Test of the calibration on a catchment of 60 m by 50 m: the "measured" hydrograph is that of a simulation with a known soil and roughness, with a random error of 5 %. The calibration found a Manning's :math:`n` of 0.047 (true value 0.045) and 1.9 times the :math:`K_s` it started from (true factor 2.0).

.. _hydrology-calibration-sediment:

**Calibration of the sediment.** The runoff moves the sediment, so the sediment is calibrated in a second step, when the calibrated runoff is in the case. The target is the suspended sediment that left through an outflow line during the event. Give it as a mass in ``sediment_yield`` (kg), or give the concentrations of samples along the hydrograph in ``concentrations`` (time and g/l; a column whose header names mg/l or g/m³ is converted), from which aXqua computes the mass; ``sediment_error`` is its error (a share, 0.2 unless you know better). The parameter is the critical shear stress of the cohesive soil, between a quarter and four times the value of the case. To vary another one, name the keyword of GAIA with its range in ``calibration.parameters``, for example ``gaiaLAYERS PARTHENIADES CONSTANT 1``, where the number is that of the bed layer. One sediment yield determines one parameter. Select *Calibrate the sediment instead of the runoff* on the sub-tab *Calibration*, or in a terminal:

.. code-block:: text

   axqua submit <case-file> --kind calibration --option sediment=true

The results are in the folder ``sediment`` below those of the runoff. A soil table with its own ``mud_erosion_shear`` or ``partheniades`` per zone outranks the keyword that the calibration varies, and aXqua says so instead of running the same model many times.

.. _hydrology-validation:

**Validation with another storm.** A calibrated model fits the storm it was calibrated with. Whether its soil and its roughness are right is only shown by a storm that the calibration has not seen. Fernández-Pato et al. (2016) calibrated Green-Ampt parameters of a shallow water model and found that the calibrated values depend on the initial conditions of the catchment and on the rain pattern of the event. Therefore, measure at least two storms, calibrate with one and validate with the other. Holding back a part of one hydrograph is no validation, because the same rain on the same soil produced all of it.

In aXqua, another storm over the catchment is a case of its own. In the box *Validation with another storm* of the tab *Calibration & validation*, give the storm a name and click *New case for this storm*, or in a terminal:

.. code-block:: text

   axqua hydrology storm <case-file> --name 2024-06-02

This writes a second case file beside the calibrated one and opens it. It has the same terrain, mesh settings, outlets and zones, and the calibrated soil and roughness in tables of its own below ``user-sources/hydrology``; the calibrated case stays as it is. The rain series, the initial water content and the measured runoff are left empty, because they belong to the storm. Enter them in the *Data wizard...*, build the case and run its hydrology simulation.

Every hydrology run of a case with a measured runoff is compared with it, before a calibration as well as afterwards. The results are in the folder ``hydrology`` below ``postprocessing``: ``runoff-comparison.png`` shows the hydrographs, and ``runoff-comparison.csv`` has for each outflow line:

* the runoff volume and the largest discharge of the measurement and of the simulation, with their relative differences, and by how much the simulated peak is late;
* the efficiency of Nash and Sutcliffe (1970), which is 1 if the simulation agrees with every reading and 0 if it is no better than the mean of the readings;
* the share of the readings that the simulation meets within their error;
* the sediment yield of both, if it was measured.

In the test catchment, the calibrated values were validated with a shorter and stronger storm on a wetter soil. The simulated volume was 3 % too large and the peak 2 % too small, with an efficiency of 0.997. Real measurements agree much less closely, because the test uses simulated measurements and knows the rain exactly.

.. figure:: ../img/example-runoff-comparison.png
   :alt: Measured and simulated hydrograph of a storm at one outflow line
   :width: 80%

   The figure ``runoff-comparison.png`` of this test: the second storm on the made-up catchment, simulated with the calibrated values (line) and measured (points with their error).

**Limits.** The hydrology mode simulates surface runoff with infiltration. It does not simulate flow below the surface: water that infiltrates is gone from the model and does not return as interflow or groundwater discharge. A catchment whose streams have a base flow therefore receives that base flow through an inflow line. Soil water does not evaporate (:ref:`hydrology-concept`), the rain is uniform in space, and snow is not represented. Gridded radar rain is planned for a later version.

**References**

* Allen, R. G., Pereira, L. S., Raes, D. and Smith, M. (1998). Crop evapotranspiration. FAO Irrigation and Drainage Paper 56. FAO, Rome.
* Audusse, E., Bouchut, F., Bristeau, M.-O., Klein, R. and Perthame, B. (2004). A fast and stable well-balanced scheme with hydrostatic reconstruction for shallow water flows. SIAM Journal on Scientific Computing, 25(6), 2050-2065.
* Barnes, R., Lehman, C. and Mulla, D. (2014). Priority-flood: An optimal depression-filling and watershed-labeling algorithm for digital elevation models. Computers & Geosciences, 62, 117-127.
* Broich, K., Obermaier, T., Alcamo, L. and Disse, M. (2022). TELEMAC as a hydrodynamic rainfall-runoff model: New extension using the Green-Ampt-infiltration. Proceedings of the XXVIIIth TELEMAC User Conference, Paris-Saclay, 143-145. https://hdl.handle.net/20.500.11970/110848
* Caviedes-Voullième, D., García-Navarro, P. and Murillo, J. (2012). Influence of mesh structure on 2D full shallow water equations and SCS Curve Number simulation of rainfall/runoff events. Journal of Hydrology, 448-449, 39-59.
* Celik, I. B., Ghia, U., Roache, P. J., Freitas, C. J., Coleman, H. and Raad, P. E. (2008). Procedure for estimation and reporting of uncertainty due to discretization in CFD applications. ASME Journal of Fluids Engineering, 130(7), 078001.
* Chen, G. and Noelle, S. (2017). A new hydrostatic reconstruction scheme based on subcell reconstructions. SIAM Journal on Numerical Analysis, 55(2), 758-784.
* Chow, V. T. (1959). Open-Channel Hydraulics. McGraw-Hill, New York.
* Chow, V. T., Maidment, D. R. and Mays, L. W. (1988). Applied Hydrology. McGraw-Hill, New York.
* Chu, S. T. (1978). Infiltration during an unsteady rain. Water Resources Research, 14(3), 461-466.
* De Vos, L. F., Broich, K., Wirthensohn, M. and Rüther, N. (2024). Revised implementation of the Green-Ampt infiltration method in TELEMAC-2D. Proceedings of the XXXth TELEMAC User Conference, Chambéry. https://hdl.handle.net/20.500.11970/114347
* Engman, E. T. (1986). Roughness coefficients for routing surface runoff. Journal of Irrigation and Drainage Engineering, 112(1), 39-53.
* Fernández-Pato, J., Caviedes-Voullième, D. and García-Navarro, P. (2016). Rainfall/runoff simulation with 2D full shallow water equations: Sensitivity analysis and calibration of infiltration parameters. Journal of Hydrology.
* Geuzaine, C. and Remacle, J.-F. (2009). Gmsh: A 3-D finite element mesh generator with built-in pre- and post-processing facilities. International Journal for Numerical Methods in Engineering, 79, 1309-1331. https://doi.org/10.1002/nme.2579
* Green, W. H. and Ampt, G. A. (1911). Studies on soil physics. The Journal of Agricultural Science, 4(1), 1-24.
* Hervouet, J.-M. (2007). Hydrodynamics of Free Surface Flows: Modelling with the Finite Element Method. Wiley, Chichester.
* Jakeman, A. J. and Hornberger, G. M. (1993). How much complexity is warranted in a rainfall-runoff model? Water Resources Research, 29(8), 2637-2649. https://doi.org/10.1029/93WR00877
* Koch, F. G. and Flokstra, C. (1981). Bed level computations for curved alluvial channels. Proceedings of the XIXth Congress of the IAHR, New Delhi.
* Krone, R. B. (1962). Flume studies of the transport of sediment in estuarial shoaling processes. Final report, Hydraulic Engineering Laboratory and Sanitary Engineering Research Laboratory, University of California, Berkeley.
* Mein, R. G. and Larson, C. L. (1973). Modeling infiltration during a steady rain. Water Resources Research, 9(2), 384-394.
* Meyer-Peter, E. and Müller, R. (1948). Formulas for bed-load transport. Proceedings of the 2nd Meeting of the IAHR, Stockholm, 39-64.
* Nash, J. E. and Sutcliffe, J. V. (1970). River flow forecasting through conceptual models part I: A discussion of principles. Journal of Hydrology, 10(3), 282-290. https://doi.org/10.1016/0022-1694(70)90255-6
* Partheniades, E. (1965). Erosion and deposition of cohesive soils. Journal of the Hydraulics Division, ASCE, 91(HY1), 105-139.
* Rawls, W. J., Brakensiek, D. L. and Miller, N. (1983). Green-Ampt infiltration parameters from soils data. Journal of Hydraulic Engineering, 109(1), 62-70.
* Sadeghi, S. H., Loescher, H. W., Jacoby, P. W. and Sullivan, P. L. (2024). A simple, accurate, and explicit form of the Green-Ampt model to estimate infiltration, sorptivity, and hydraulic conductivity. Vadose Zone Journal, 23(4).
* Schoups, G. and Vrugt, J. A. (2010). A formal likelihood function for parameter and predictive inference of hydrologic models with correlated, heteroscedastic, and non-Gaussian errors. Water Resources Research, 46, W10531. https://doi.org/10.1029/2009WR008933
* Toro, E. F., Spruce, M. and Speares, W. (1994). Restoration of the contact surface in the HLL-Riemann solver. Shock Waves, 4, 25-34. https://doi.org/10.1007/BF01414629
* Travert, J.-P., Taccone, F. and Bacchi, V. (2022). Modelling runoff for extreme rainfall events on large catchments using TELEMAC-2D. Proceedings of the XXVIIIth TELEMAC User Conference, Paris-Saclay, 131-139.
* USDA Soil Conservation Service (1986). Urban Hydrology for Small Watersheds. Technical Release 55, 2nd edition. Washington, D.C.
* Van Rijn, L. C. (1984a). Sediment transport, part I: bed load transport. Journal of Hydraulic Engineering, 110(10), 1431-1456.
* Van Rijn, L. C. (1984b). Sediment transport, part II: suspended load transport. Journal of Hydraulic Engineering, 110(11), 1613-1641.
* Zanaga, D. et al. (2022). ESA WorldCover 10 m 2021 v200. Zenodo. https://doi.org/10.5281/zenodo.7254221
