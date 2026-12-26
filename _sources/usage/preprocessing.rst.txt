.. _help-preprocessing:

Preprocessing
=============

Preprocessing converts the case description into the files that a simulation code reads. No simulation is started during preprocessing. Its result is a complete model that can be inspected before computing time is spent.

.. admonition:: Watch the first preprocessing workflow on YouTube
   :class: tip dropdown

   .. raw:: html

      <div class="video-embed">
        <iframe
          src="https://www.youtube.com/embed/2qWOA7l5xeg"
          title="TELEMAC 2D simulations with aXqua: dry start"
          loading="lazy"
          allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share"
          referrerpolicy="strict-origin-when-cross-origin"
          allowfullscreen>
        </iframe>
      </div>

   `Open the tutorial on YouTube <https://youtu.be/2qWOA7l5xeg>`_.



.. _preprocessing-workflow:

aXqua workflow
--------------

aXqua builds a model in five steps, each of which uses the result of the previous one:

#. **Terrain.** The digital elevation model is converted to the coordinate reference system of the case and cut to the region of interest.
#. **Mesh.** The region of interest is divided into triangles according to the mesh zones, and each mesh node receives its bed elevation from the terrain model and its roughness zone.
#. **Boundaries.** The nodes on the outline of the mesh are compared with the inflow and outflow lines. Nodes on a line become open boundaries, and all other outline nodes become closed walls.
#. **Simulation settings.** The control file of TELEMAC (the steering file) and the roughness table are written from the settings of the case file.
#. **Measurements.** The field measurements are compiled into the table that the calibration reads.

Because all files originate from one case file, they are consistent with each other. For example, the order of the boundary nodes in the boundary file always matches the mesh.

To start preprocessing in the plugin, select the case on the *Case Setup* tab and click *Build* on the *Preprocessing* tab. The table *Preprocessing checkup* on that tab then states for every simulation of the case whether the case file asks for it, whether it is built, and whether it has been run. In a terminal, the command is:

.. code-block:: text

   axqua <case-file>

.. figure:: ../img/gui-preprocessing.png
   :alt: The Preprocessing tab of the plugin
   :width: 70%

   The *Preprocessing* tab. (1) *Build* starts the preprocessing as a job. (2) The table *Preprocessing checkup* of the active case. (3) The job list, which is visible below every tab.

The model is written to the folder ``axqua-case/simulation/``. It consists of the mesh with bed elevations (``geometry.slf``), the boundary conditions (``boundaries.cli``), the roughness table (``friction.tbl``) and the steering file (``steady2d.cas``). The log file ``axqua.log`` in the same folder records every step with its duration.

.. _preprocessing-meshing:

Meshing
-------

The mesh is created **once** and then reused by all subsequent TELEMAC simulations of the case, including simulations with a varying discharge and 3D simulations, which use the same mesh in plan view. The only exception is the mesh convergence study, which deliberately creates several meshes of different resolution (:doc:`mesh-convergence`).

aXqua generates the triangular mesh with the open-source mesh generator `Gmsh <https://gmsh.info/>`_ (Geuzaine and Remacle 2009), which it controls directly, so that neither SALOME nor another graphical program is needed. Two properties of the mesh generation are relevant in practice:

* The edge lengths in the mesh zones are target values. The realized triangles deviate slightly from them, in particular at the transition between the channel and the floodplain, where the triangle size changes gradually.
* Two builds from identical inputs produce slightly different meshes, with differences of less than 1 % in the number of nodes. Both meshes are valid. A result should therefore always be reported together with the mesh on which it was computed, and the mesh file should be kept.

After meshing, aXqua assesses the mesh and writes a quality report into the log file. The report lists the angles and the elongation of the triangles, the size ratio of neighboring triangles and the **shortest edge**. The shortest edge matters most, because it limits the time step of the simulation: one very small triangle can slow down the entire computation.

.. figure:: ../img/gui-map-mesh.png
   :alt: Triangular mesh at an inflow line with elongated triangles in the channel

   The mesh of the example case ``example-isar`` at an inflow line. (1) The inflow line. (2) The triangles in the channel are up to four times longer than wide and follow the flow, so that fewer of them are needed. (3) The triangles of the floodplain have sides of nearly equal length.

OpenFOAM requires a three-dimensional mesh. aXqua derives it from the same region of interest in a separate step (:ref:`preprocessing-openfoam-choices`).

.. _preprocessing-checkup:

Pre-processing checkup
----------------------

Three checks show whether a case is complete and plausible before a simulation is started.

**Check the inputs before building.** The following command reads the case file, verifies that all input files exist and that TELEMAC can be reached, and then stops. It takes about one second.

.. code-block:: text

   axqua <case-file> --check

**Check what has been built.** aXqua reports for each code and each type of simulation whether it is available, whether the case requests it, and whether its files exist:

.. code-block:: text

   axqua status <case-file>

.. list-table::
   :header-rows: 1
   :widths: 20 80

   * - Column
     - Meaning
   * - ``implemented``
     - aXqua offers this type of simulation for this code (``yes``, ``no``, or ``n/a`` when the type does not exist for the code).
   * - ``configured``
     - The case file requests this type of simulation.
   * - ``built``
     - The input files of the simulation exist.
   * - ``run``
     - A result file exists.

The plugin uses the same information to enable and disable its tabs and buttons. aXqua also stores it in two text files in the case folder, whose names state whether the case uses a code (for example ``MODEL=TELEMAC_ENABLED`` and ``MODEL=OPENFOAM_DISABLED``).

**Read the log file of the build.** Verify three items in ``axqua-case/simulation/axqua.log``:

* the mesh quality report contains no warnings for the floodplain and a plausible shortest edge;
* nodes were assigned to every inflow and outflow line. A warning appears when the node spacing at the inflow and at the outflow differs by more than 10 %, which may cause an unstable simulation;
* the measurement points lie inside the model. The command ``axqua check-gt <case-file>`` additionally compares the elevations of the measurement points with the terrain model.

The final check is the first simulation itself, which shows whether inflow and outflow reach a balance (:ref:`hydraulics-dry-runs`).

**The hydrology checkup.** A case in hydrology mode (:ref:`hydrology-preprocessing`) gets a further check, shown in the box *Hydrology checkup* of the tab *Preprocessing* and run at the start of every build, where an error stops the build:

.. code-block:: text

   axqua hydrology check <case-file>

It reads the rain series and the weather series, checks the soil zones and their values against the texture classes of Rawls et al. (1983), and names a missing initial water content, a free outlet and the finite-element kernel. It then analyzes the terrain model. Every cell of the outline is opened as an exit and the terrain is flooded inwards from them (priority flood, Barnes et al. 2014), so that each cell drains along a path to the outline. Where a large area drains to a stretch of the outline that is a wall and not an outflow line, the outline does not follow the divide, and the water collected there would pond against the wall. The same flood fills the closed depressions of the terrain model to their spill level; the largest ones are named with their volume, because a depression keeps the rain until it is full. That is right for a pond and wrong where the terrain model blocks a culvert or the opening of a bridge.

.. _preprocessing-telemac-choices:

TELEMAC choices
---------------

Two choices of the ``hydrodynamics`` block affect how TELEMAC solves the flow equations. Both have defaults that are suited for most rivers, lakes and reservoirs.

**Numerical method.** A new case computes with finite volumes (``finite_volumes: true``), on the processor cores in parallel. They are more robust for flows that change between subcritical and supercritical conditions, for example at a hydraulic jump, and they conserve the water volume exactly, but they need many more time steps than the finite elements (:ref:`engines-telemac-fv`). With ``finite_volumes: false``, or in a case file that does not name the setting, TELEMAC uses finite elements, which the water temperature requires. With TELEMAC as released, the finite volumes accept only a constant turbulent viscosity; TELEMAC installed by aXqua runs every turbulence model with them (:ref:`aXqua's changes to TELEMAC <install-telemac-axqua-changes>`).

**Turbulence model.** A depth-averaged model cannot resolve eddies smaller than the water depth. These eddies are three-dimensional, and in a river most of them are generated at the bed. What a fine mesh can resolve are horizontal eddies from the size of the depth upward, for example in the shear layer at the edge of a gravel bar. With ``turbulence_model: auto``, aXqua therefore compares the size of the channel cells with the water depth:

* Where the cells are larger than the depth, no eddy is resolved, and aXqua selects the k-epsilon model. In TELEMAC, this model includes the turbulence generated at the bed, and its eddy viscosity does not depend on the cell size. On a bed that wets and dries, TELEMAC computes the eddy viscosity of this model also at nodes with almost no water, where it can grow without bound and destabilize the run. The same holds where the run starts: it begins without turbulence, and the turbulent kinetic energy can grow far faster than its dissipation follows. aXqua therefore writes a Fortran routine into ``user_fortran/`` that resets the turbulence at nodes shallower than 2 cm (``keps_shallow_depth``), as TELEMAC's other turbulence models do, and keeps the turbulent length scale below the water depth (``keps_length_limit``). In a steady river flow, the length scale is far below the depth, so that the limit does not change the result.
* Where the cells are no larger than the depth (``les_depth_ratio``, default 1), the mesh resolves the horizontal eddies, and the k-epsilon model would damp them. aXqua then selects the Smagorinsky model for large eddy simulation, whose eddy viscosity scales with the cell size. Because TELEMAC's Smagorinsky model lacks the turbulence generated at the bed, aXqua adds it as an eddy viscosity :math:`\alpha u_* h` (``les_bed_coefficient``, default :math:`\alpha = 0.0667`) through a Fortran routine that it writes into ``user_fortran/`` of the model folder (Hinterberger et al. 2007).

The cell size is the filter width of TELEMAC's Smagorinsky model, the square root of twice the area of the channel triangles. The water depth is the median depth of the wetted nodes of the steady result of the case. Before the first steady run, aXqua estimates it from normal flow at the case discharge through cross-sections along the centerline, which underestimates the depth where the outflow level holds the water up; ``turbulence_length_scale`` sets the depth explicitly. The Spalart-Allmaras model is never selected automatically: TELEMAC's two-dimensional version has no turbulence from the bed and takes its length scale from the distance to the banks, which suits a flume no wider than about ten depths, but not a river. A number or a name selects a particular TELEMAC model instead.

Hinterberger, C., Fröhlich, J., and Rodi, W. (2007). "Three-dimensional and depth-averaged large-eddy simulations of some shallow water flows." *Journal of Hydraulic Engineering*, 133(8), 857-872.

**Exchange with a porous body.** Some rivers lose water into a gravel bar and regain it further downstream. A depth-averaged model has no subsurface flow, so that aXqua represents this exchange by withdrawing water where it infiltrates and adding the same amount where it returns. The ``gain_lose`` block activates this function. ``zone`` names a polygon layer of the porous body, and ``conductivity`` is its hydraulic conductivity in m/s. Without this block, aXqua models no exchange, also if the liquid boundary layer contains internal exchange lines (``int-...``). The build log then names these lines.

.. code-block:: yaml

   gain_lose:
     enabled: true
     zone: user-sources/geodata/porous-body.gpkg
     conductivity: 3.0e-4

The locations of infiltration and return follow from the water levels of the channel at both ends of the porous body and therefore do not have to be drawn. The hydraulic conductivity of a riverbed varies over several orders of magnitude and should be calibrated (:doc:`calibration-validation`).

Structures that are never overtopped, such as walls and buildings, are represented in the TELEMAC model by a raised bed: aXqua lifts the bed at such structures to the crest elevation plus 2 m (``structures.solid_freeboard_2d``). With ``structures.solid_mode: cut``, their footprint is removed from the mesh instead.

.. _preprocessing-bridges:

**Bridges and culverts in TELEMAC.** A depth-averaged model has one water depth and one velocity per location, so it cannot contain a deck with water below and above it. aXqua therefore represents a bridge by what it does to the flow averaged over the depth (:ref:`how to draw a bridge <case-bridges>`):

* **Abutments** raise the bed to their top. The flow narrows between them, and water above the top flows over them like over a broad-crested weir.
* **The deck** acts as soon as the water touches its underside. It then causes a head loss

  .. math::

     \Delta H = K \, \frac{U^2}{2g}, \qquad K = \frac{f}{C^2} \, \frac{t}{h} \left( \frac{h}{h-t} \right)^2,

  where :math:`h` is the water depth, :math:`t` the height of the deck that stands in the water, :math:`U` the depth-averaged velocity, :math:`g` the gravitational acceleration and :math:`C` the discharge coefficient of the opening. The factor :math:`f` grows from 0 to 1 while the water rises above the underside, by at most 1.6 times the thickness of the deck, so that the loss begins without a jump. Once the water stands above the top, :math:`t` stays at the thickness of the deck, and the loss coefficient becomes smaller the deeper the deck is submerged.
* **A pier** acts with its drag force :math:`F = \tfrac{1}{2} \rho \, C_D \, D \, h \, U^2`, where :math:`\rho` is the density of water, :math:`C_D` the drag coefficient of its shape and :math:`D` its width. The mesh does not have to resolve the pier.
* **A culvert drawn as a line** joins the nodes of the mesh around its two ends. TELEMAC takes the discharge out at the inlet and adds it at the outlet. The discharge follows from the water levels at both ends, for free surface flow and for a full culvert (Bodhaine, 1968), for example for a full culvert with a submerged outlet

  .. math::

     Q = A \sqrt{\frac{2 g \, \Delta h}{1 / C^2 + 2 g L n^2 / R^{4/3}}},

  where :math:`A` is the area of the cross section, :math:`\Delta h` the difference of the water levels, :math:`L` the length, :math:`n` the Manning coefficient of the walls and :math:`R` the hydraulic radius. A pipe is computed as a rectangle with the same height, the same area and the same friction loss in a full pipe. The velocity at the outlet is not transferred to the river, so the result does not show the jet behind a culvert.

Four coefficients can be changed, for all structures in the block ``structures`` or for one feature in the column ``Coefficient`` of the layer:

.. list-table::
   :header-rows: 1
   :widths: 34 14 52

   * - Setting
     - Default
     - Meaning
   * - ``structures.deck_coefficient``
     - 0.8
     - Discharge coefficient :math:`C` of the opening under a deck and of a culvert. 0.7 to 0.9 in HEC-RAS for bridges, where 0.8 is the typical value (USACE, 2026). A smaller value causes a higher water level upstream.
   * - ``structures.abutment_coefficient``
     - 1.0
     - Discharge over an abutment relative to an ideal broad-crested weir. 1 adds no loss at the crest.
   * - ``structures.pier_drag``
     - from the shape
     - Drag coefficient of the piers: 1.2 for a circular pier, 1.33 for semicircular ends and 2.0 for a square pier (USACE, 2026).
   * - ``structures.culvert_manning``
     - 0.013
     - Manning coefficient :math:`n` of the walls of a culvert drawn as a line: 0.013 for concrete, 0.024 for corrugated metal.

How far these values can be trusted: the head loss of the deck reproduces the largest loss coefficients of the three-dimensional simulations by Collecutt et al. (2022) for three deck heights within 5 %, and in a straight test flume, TELEMAC added the head loss of a one-dimensional calculation within 7 % where the whole deck stood in the water and within 4 mm where half of it did, with finite elements and with finite volumes. Cells of 1.5 m and 3 m gave the same loss within 2 %. The force of a pier was up to 28 % too high with cells larger than the pier. In a model of the Inn River, a bridge drawn for this test (one pier of 2 m width) raised the water level by 1 to 2 cm directly upstream of the pier and by at most 1 mm at a distance of 100 m, as long as the water stayed below the deck. In a flood with 0.14 m of water above the deck, the rise was 0.35 m directly upstream of the bridge and 0.03 m at a distance of 300 m. When water flows over the deck and the abutments at high depth, the weir equation of HEC-RAS gives an upstream energy level that is 0.1 to 0.4 m higher than this formula. A culvert of 1.5 m by 1 m through an embankment conveyed 96 to 100 % of the discharge that the equation gives for the water levels 6 to 10 m away, with cells of 0.8 m, 1.5 m and 3 m and in TELEMAC-3D. Use a bridge or a culvert in TELEMAC to compute the water levels of a reach. The flow at the bridge itself, its scour and the forces on it need a model that resolves the structure.

Two limits apply to the solvers. In finite volumes, TELEMAC has no drag term, so that aXqua adds the loss to the bed friction. A simulation of sediment transport with GAIA then overestimates the bed shear stress at the bridge, and the build warns about it; finite elements do not have this limit. In TELEMAC-3D, the deck and the piers act with the same force as in 2D, concentrated at the height of the deck, so that the water passes below and above it. In the test flume, this added 0.05 m of head loss with 6 and with 12 planes, as in 2D. The 3D result shows where the water passes, but the velocities directly at the deck depend on the number of planes.

.. _preprocessing-openfoam-choices:

OpenFOAM choices
----------------

The ``openfoam`` block activates and controls the three-dimensional model. Its mesh consists of columns of box-shaped cells that follow the riverbed at the bottom. The top of the mesh, which is called the lid, lies shortly above the water surface of the TELEMAC warm-up (:ref:`warm-up-concept`), so that the mesh contains little air.

.. code-block:: yaml

   openfoam:
     mode: vof              # vof | rigid-lid
     cell_size: 0.5         # [m] horizontal cell size
     n_layers: 14           # number of cells over the height
     n_processors: 16
     end_time: 300          # [s] simulated time

``mode`` is the most important choice:

``vof`` (volume of fluid)
    Water and air are both simulated, and the position of the water surface is a result. This mode answers questions about the shape of the water surface, for example at a weir or in a bend. It is the most expensive type of simulation in aXqua.
``rigid-lid``
    The lid is placed exactly on the water surface of the TELEMAC warm-up, and only water is simulated. The water surface cannot move. A coarse run of this type takes minutes where a ``vof`` run takes hours to days. It is suited for detecting errors in the mesh, the boundaries and the roughness before a ``vof`` run is started. It is not applicable where the water surface drops in steps, for example in a fishway with pools. aXqua detects this situation and refuses to build such a model.

Instead of ``cell_size``, the entry ``cell_size_factor`` sets the horizontal cell size as a multiple of the channel edge length of the TELEMAC mesh. To obtain the number of cells without building the model, use:

.. code-block:: text

   axqua openfoam <case-file> --check

To build the OpenFOAM model in the plugin, click *Build* in the box *Free surface (VOF)* on the sub-tab *OpenFOAM* of the tab *Simulations*. The build reports the time step that the simulation will use and the resulting number of time steps, which indicates the computing time. The TELEMAC warm-up is active by default (``openfoam.pre_run.enabled``). With ``openfoam.pre_run.dimension: 3d``, the warm-up continues with a TELEMAC-3D run, so that the OpenFOAM model also starts with a vertical velocity distribution. This option requires a water depth of several horizontal cell sizes and is skipped with a message in shallow reaches.

**Inflow and outflow.** The OpenFOAM model takes the water in and out at the same lines as the TELEMAC model. A face at the edge of the lattice belongs to a line when it lies within ``openfoam.boundary_tolerance`` of it, by default 1.5 times the cell size of the lattice, so each line has to cross the channel at the edge of the wetted area. At each inflow line, the discharge of that line enters the model, and the water level there is a result of the flow. At the outflow, the model holds the water level that the TELEMAC model prescribes there (``boundaries.outflow_condition``), or ``openfoam.outlet_stage`` where the case sets one. Above this level plus ``outlet_air_margin`` (0.25 m by default), the outflow is a closed wall, so that air enters and leaves the model only through its top. An outflow that is open over its whole height lets air circulate through the model, which in a fishway finally drew water back in through the outflow. On the Isar example with 2 m cells, the wall changed the water levels at the inflows and the outflow by 2 mm at most, and the flow velocity in the columns of the mesh no more than it varies within one run over 100 s.

.. _preprocessing-openfoam-part:

**A part of the reach.** OpenFOAM does not have to compute the whole reach of the TELEMAC model. ``openfoam.roi`` (*Outline of the OpenFOAM model* on the page *OpenFOAM*) names a layer with one polygon, and the OpenFOAM model ends at its edge. The button *Around structures* beside the setting draws this polygon (in the terminal: ``axqua part <case-file>``). It cuts the model area across the channel above and below the structures of the case, at a distance of 20 water depths or twice the width of the flow, whichever is larger, and moves the cuts further away where they would go through an eddy. The button needs the steady 2D result and the channel centerline. The layer can be changed in QGIS afterwards. When the button is clicked again, the changed outline is first copied into a file with the date in its name.

Such a part has no inflow and outflow lines of its own in the case. The build finds them in the 2D result: it follows the edge of the polygon and adds up the discharge of the 2D result across it. Each stretch at which water enters becomes an inflow with its discharge, and each stretch at which water leaves becomes an outflow with the water level of the 2D result there. Stretches with less than 1 % of the discharge are closed walls. The build lists what it found and writes the lines as ``part-boundaries.gpkg`` into the folder of the OpenFOAM model, so that they can be checked in QGIS. The 2D result is read again at every build, so the part follows a new discharge by itself, and a side channel that the polygon crosses gets its own share of the water.

On a reach of the Isar River with a discharge of 2.4 m³/s, such a part was computed around a made-up bridge pier (71,700 cells, 0.5 m in plan, 14 layers). In the first 20 s, the part gave off 16 % of the inflow from its storage; after 120 s, it was 0.5 %. The first seconds therefore say nothing about the flow. At the end, the water level was on average 2.4 cm above that of the TELEMAC result with which the part started, and the velocity 0.05 m/s below it, at a mean water depth of 0.29 m and a mean velocity of 0.74 m/s.

Two messages of the build mean that the polygon should be moved. If inflow and outflow lie side by side, the edge goes through an eddy, where the water levels of the 2D result say little about the direction of the flow. If the inflows and the outflows differ by more than 5 %, the 2D simulation is not steady at this place, or water seeps into the ground inside the part. Where measured or calculated boundary values are known, ``openfoam.liquid_boundaries`` names a layer with own lines (the same columns as in :ref:`case-boundaries`) and ``openfoam.outlet_stage`` the water level at the outflow. A part works for the simulations of the water surface, of the fine sediment and of the water temperature; for the temperature, all inflow lines of the case must have the same temperature. It is not yet available for a hydrograph. The mesh convergence study, the calibration and the validation of a part use only the measurement points that the OpenFOAM model covers and that keep at least 15 node distances of the 2D mesh from its inflow and outflow. Where fewer than three points remain, the mesh convergence study compares points along the centerline of the part instead.

.. _preprocessing-openfoam-bridges:

**Bridges and culverts in OpenFOAM.** The bridge deck, the roof of a culvert, the piers and the abutments are read from the same layer as for TELEMAC (:ref:`bridges and culverts <case-bridges>`). In the OpenFOAM mesh, the deck is a gap. The layers of cells are placed so that one lies exactly below the underside of the deck and one exactly above its top, and the cells between the two are removed. The sides of the gap are walls. Whether the water passes below the deck with a free surface, fills the opening and flows under pressure, or also flows over the deck is then a result of the simulation, and no discharge coefficient is needed. Piers and abutments end at the top of the deck, so that water can flow over them as well.

The warm-up decides what the mesh contains at a deck. Where the lid lies below the underside, the water does not reach the deck, and the build states the distance between the two. Where the lid lies between underside and top, the deck closes the opening up to the lid, and water cannot flow over it. Where the lid lies above the deck, the mesh has cells below and above it, and the lid is raised to at least ``freeboard`` above the deck. Let the warm-up therefore compute the highest discharge of the study, and draw the bridge before the TELEMAC model is built. The layers are shared between the opening, the deck and the water above it in proportion to their heights, with at least three below and three above. Select ``n_layers`` large enough for at least eight layers in the opening, and cells that divide each opening between two piers into at least eight columns.

The resolved deck was compared with the bridge routine of TELEMAC in a straight test flume with a deck that is 10 m long and 0.8 m thick, with its underside 2.0 m above the bed. The OpenFOAM model had cells of 0.25 m and 22 layers, and the same flume without the deck was subtracted. With a water level of 3.0 m and a discharge of 4 m²/s per meter of width, the deck added 0.067 m of head loss in OpenFOAM and 0.051 to 0.053 m in TELEMAC-2D. With a water level of 3.8 m and 6 m²/s, which is 1 m of water over the deck, it added 0.055 m in OpenFOAM (± 0.003 m over time) and 0.061 to 0.063 m in TELEMAC-2D. The two programs thus differ by about 1.5 cm or less, in both directions. For the head loss of a simple deck, the bridge routine of TELEMAC is sufficient; OpenFOAM is worth its computing time where the velocities and pressures at the structure are the question.

Two kinds of structures remain outside the mesh. A culvert that is drawn as a line is left out with a warning; draw a culvert that is wider than a few cells as two walls and a roof instead. The fine sediment simulation needs water columns without gaps, so it is not yet available where the water touches a deck.

**Outflow with a stage-discharge relation.** By default, the outflow holds one water level for the whole run, the level that the outflow condition gives at the discharge of the case. With ``openfoam.outflow_boundary: rating-curve``, the outflow follows a stage-discharge relation instead: at every time step, it holds the water level that the relation gives for the discharge that actually leaves the model. This is the boundary condition ``waterLevel_alpha_prgh`` of the Federal Waterways Engineering and Research Institute (BAW; `Thorenz 2024 <https://doi.org/10.3929/ethz-b-000675949>`_), which the OpenFOAM installation of aXqua builds (:ref:`install-openfoam`). The relation is the table ``boundaries.stage_discharge`` where it has at least two discharges. Otherwise, aXqua derives one from the terrain at the outflow line with ``boundaries.rating_method``, for nine discharges between 0.1 and 3 times the discharge of the case, and writes it as ``rating-curve-openfoam.csv`` into the folder of the OpenFOAM model; the boundary condition does not extrapolate beyond the table. The run starts at the level of the relation at the discharge of the case, and the outflow is walled from ``outlet_air_margin`` above that level. The option requires a free surface (``mode: vof``) and cannot be combined with ``outlet_stage``. Where a model has several outflow lines, each follows the same relation with its own discharge. In the case settings, the option is *Outflow boundary* on the page *OpenFOAM*. On the Isar example with cells of 2.7 m, the case was built with the relation of the cross section at the outflow, and interFoam loaded the boundary condition and ran through both stages.

**Computing time.** The time step of a ``vof`` run is chosen by OpenFOAM from two limits: the Courant number at the water surface (``max_courant``, 0.9 by default) and the Courant number of the flow in all cells, which is the same number unless ``max_flow_courant`` sets a larger one. In a shallow river, the cells that reach the second limit first are air cells next to the waterline, where the cells are a few centimeters thick. Air needs no accuracy, so a value of 3 is reasonable; the water surface keeps its own limit. Each time step solves the pressure several times. ``pressure_correctors`` (3 by default) and ``non_orthogonal_correctors`` (2 by default) set how often, and values of 2 and 1 reduce the cost of a step by about 40 %. The following settings were used for the Isar example and gave the same result as the defaults in a comparison over 40 s of simulated time:

.. code-block:: yaml

   openfoam:
     max_courant: 0.9
     max_flow_courant: 3.0
     pressure_correctors: 2
     non_orthogonal_correctors: 1

**Running on the graphics card.** With ``openfoam.device: gpu``, interFoam runs as one process on an NVIDIA graphics card instead of ``n_processors`` processor cores. This uses a second OpenFOAM installation that is compiled for the graphics card together with Olsen's solvers and the BAW stage-discharge outflow, so that both work on the graphics card as well. The installation wizard of OpenFOAM builds it with *Use the GPU: Yes* and enters it as ``openfoam_gpu`` in the profile of the computer (:ref:`OpenFOAM for the graphics card <install-openfoam-gpu>`). ``openfoam.device: cpu`` is the default. The option applies to ``interFoam`` in both modes, to the fine sediment simulation and to the mesh convergence study. The calibration and the validation always run on the processor cores. This function is not yet available: the installation for the graphics card has not been built and no case has run on it yet.

**Sharpness of the water surface.** In a shallow river, the water surface of a ``vof`` run spreads over several cells. The layers of the mesh follow the bed, and the surface crosses them wherever the bed slopes. On the Isar example with 1 m cells and 14 layers, about a third of the water was in completely filled cells, and the transition from water to air was about as high as the water was deep. The setting ``interface_compression`` (1 by default) sets how strongly OpenFOAM keeps the surface together. With 2, the transition on the Isar example was half as high with 2 m cells and a quarter as high with 1 m cells, and the run needed about a third more time steps. With 1 m cells, the averages over the reach hardly changed: where the water was deeper than 5 cm, the water depth changed by 3 mm and the depth-averaged velocity by less than 0.01 m/s on average, and the water levels at the inflows and the outflow changed by less than 5 mm. Column by column, however, the depth-averaged velocity changed by 0.09 m/s (root mean square), five times as much as it varied within one run over 100 s, and the mean bed shear stress rose from 8.7 to 9.7 Pa. Local velocities and bed shear stresses of a ``vof`` run in a shallow reach thus depend on this setting; which value gives the more accurate ones has not been tested against measurements. Traces of water in a smeared surface also leave the model with the air through its top. aXqua reports this loss after each run as a share of the discharge and includes it in the discharge balance. On the Isar example with 1 m cells, the loss was 0.8 % of the discharge with compression 1 and 1.3 to 1.6 % with compression 2.

The simulated time a model needs to reach a steady state depends on how much water the reach has to store or release before inflow and outflow agree. A 3D model has a different resistance than the 2D model it starts from, and the difference in stored water drains slowly through pools and side channels. On the Isar example, the model with 2 m cells needed about 3000 s of simulated time until the outflow exceeded the inflow by less than 1 %.

.. rubric:: References

Barnes, R., Lehman, C., Mulla, D., 2014. Priority-flood: An optimal depression-filling and watershed-labeling algorithm for digital elevation models. Computers & Geosciences 62, 117–127.

Bodhaine, G.L., 1968. Measurement of peak discharge at culverts by indirect methods. Techniques of Water-Resources Investigations of the United States Geological Survey, Book 3, Chapter A3. https://doi.org/10.3133/twri03A3

Collecutt, G., Baeumer, U., Gao, S., Syme, B., 2022. Bridge deck afflux modelling – Benchmarking of CFD and SWE codes to real-world data. Hydrology and Water Resources Symposium (HWRS 2022). ISBN 978-1-925627-64-0

Geuzaine, C., Remacle, J.-F., 2009. Gmsh: A 3-D finite element mesh generator with built-in pre- and post-processing facilities. International Journal for Numerical Methods in Engineering 79, 1309–1331. https://doi.org/10.1002/nme.2579

Rawls, W. J., Brakensiek, D. L., Miller, N., 1983. Green-Ampt infiltration parameters from soils data. Journal of Hydraulic Engineering 109(1), 62–70.

USACE, 2026. HEC-RAS 1D Technical Reference Manual: Modeling Bridges. U.S. Army Corps of Engineers, Hydrologic Engineering Center, Davis, California. https://www.hec.usace.army.mil/confluence/rasdocs/ras1dtechref (accessed 19 December 2026)

Thorenz, C., 2024. Boundary conditions for hydraulic structures modelling with OpenFOAM. 10th International Symposium on Hydraulic Structures, Zurich. https://doi.org/10.3929/ethz-b-000675949
