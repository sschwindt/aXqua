.. _engines-openfoam:

OpenFOAM
========

The OpenFOAM model of aXqua is a three-dimensional model of the water and the air above it (``interFoam``, volume of fluid), built from the same geodata as the TELEMAC model and started from its steady result (:ref:`warm-up-concept`, :ref:`help-hydraulics-openfoam`). Two pieces of software that are not part of OpenFOAM complete it: the stage-discharge outflow boundary of the German Federal Waterways Engineering and Research Institute (BAW), and the sediment transport solvers of Nils Reidar B. Olsen (NTNU). This page explains the model, how aXqua integrates both pieces, and with which releases of OpenFOAM they work.

.. _engines-openfoam-mesh:

A mesh that follows the riverbed
--------------------------------

A riverbed is a surface with one height at every point in plan. aXqua therefore writes the OpenFOAM mesh itself instead of cutting it out of a block with snappyHexMesh: columns of hexahedral cells stand on a regular grid in plan, rotated onto the axis of the reach, and their layers follow the bed and the water surface of the TELEMAC result. The bottom face of the lowest cell is the terrain, not a staircase, and neighboring columns share their corners exactly. The top of the mesh (the lid) lies a margin above the 2D water surface, so that most of the air above the river is never meshed.

.. _engines-openfoam-boundaries:

Inflow and outflow boundaries
-----------------------------

The inflow and outflow patches come from the same layer of liquid boundaries as the boundaries of TELEMAC, one patch per line, so the 2D and the 3D model take water in and out at the same places, and each inflow line has its own discharge.

* **Inflow.** The discharge enters as a mass flow of water (``flowRateInletVelocity``), and the water height at the inflow (``variableHeightFlowRate``) is a result of the run, not a second prescribed value, because a discharge and a depth together over-determine the inflow. The boundary condition copies the water fraction of the cells behind the inflow. Where a cell is more than 90 % full, pure water enters, and where it is less than 10 % full, pure air. Otherwise, a streak of air below the water surface would be let in again and again, and in a deep inflow it would grow until the water level there became unsteady. The earlier boundary condition ``variableHeightFlowRateInletVelocity`` let in less water than prescribed where the inflow section was only partly wet.
* **Outflow at a water level** (``openfoam.outflow_boundary: level``, the default). The downstream water level of the case becomes a hydrostatic pressure profile below that level and air at rest above it, the analogue of a prescribed elevation in TELEMAC. Above that level plus a margin (``openfoam.outlet_air_margin``, 0.25 m), the outflow faces are walls: an outlet that is open over its whole height lets an air current of several cubic meters per second loop through the model.
* **Outflow on a stage-discharge curve** (``openfoam.outflow_boundary: rating-curve``), with the boundary condition of the BAW described next.
* **Hydrograph.** In the model of a flood wave (:ref:`its use <hydraulics-openfoam-unsteady>`), the mass flow of each inflow patch is a table over time, and the solver interpolates linearly between its rows. The outflow is the stage-discharge curve described next whenever the case relates the level to the discharge (``outflow_condition: stage_discharge``), whatever ``openfoam.outflow_boundary`` says, because a level held fixed would dam the flood wave or draw it down.

.. _engines-openfoam-baw:

BAW stage-discharge outflow
---------------------------

A fixed water level at the outflow is right for a steady run at the discharge for which the level was measured. When the discharge in the model differs from that discharge, for example while the reach fills, during a flood wave, or in a calibration that changes the roughness, the level should follow the discharge as it does in the river. OpenFOAM has no boundary condition for this. The BAW published one as open source in its collection ``HydBCsForOF`` (`github.com/baw-de/HydBCsForOF <https://github.com/baw-de/HydBCsForOF>`_, Thorenz 2024): ``waterLevel_alpha_prgh`` sets the water level at an outlet of ``interFoam`` from the discharge that leaves through it.

**How it works.** In every time step, the boundary condition sums the outflow through its patch and interpolates the water level from a table of discharges and levels (mode ``ratingCurveTable``). Below that level, it prescribes the hydrostatic pressure (``p_rgh``) and water (``alpha.water``) where water enters; where water leaves, it lets the fields pass (zero gradient). The level therefore rises and falls with the outflow, and the reach upstream adjusts to it. The table is not extrapolated: a discharge outside its range stops the run.

**What aXqua writes.** With ``openfoam.outflow_boundary: rating-curve``, aXqua:

#. takes the stage-discharge relation of the case: ``boundaries.stage_discharge`` if that file has at least two discharges, otherwise a curve derived from the terrain cross section at the outflow, by the method of ``boundaries.rating_method``, at 0.1, 0.25, 0.5, 0.75, 1, 1.25, 1.5, 2 and 3 times the discharge of the case (written to ``rating-curve-openfoam.csv`` in the case folder). The range from 0.1 to 3 times covers what the outflow does while the run settles, because the boundary condition does not extrapolate;
#. writes ``waterLevel_alpha_prgh`` with ``mode ratingCurveTable`` and the table on ``alpha.water`` and ``p_rgh`` of every outflow patch; the velocity keeps ``pressureInletOutletVelocity`` and the turbulence fields ``inletOutlet``;
#. adds ``libs ("lib_BAW_public_BCs_v2412_20260813.so");`` to ``system/controlDict``, so that ``interFoam`` loads the library;
#. starts the run at the level that the curve gives for the discharge of the case, and places the walls above the outflow (the air margin) relative to that level.

Several outflow patches each use their own outflow with the same table. The boundary condition needs a free surface, so aXqua refuses it with ``openfoam.mode: rigid-lid``, and together with a fixed ``outlet_stage``. A fine-sediment case built from a case with the stage-discharge outflow uses the fixed level instead, because its surface does not move (:ref:`engines-openfoam-sediment`).

**How it is installed.** The OpenFOAM installation of aXqua (:ref:`install-openfoam`) downloads ``HydBCsForOF`` from GitHub at the fixed commit ``e6f9c31`` (the installer refuses a checkout of another commit or with changed sources), compiles it with ``wmake`` into the user folder of the installation (``FOAM_USER_LIBBIN``), and with *Run a short test at the end* runs ``interFoam`` with the boundary condition for a few time steps, which shows that the library can be loaded. The environment script ``shell-rc.sh`` of the installation puts that folder on the library path. The check of an existing installation (:ref:`existing OpenFOAM <setup-existing-openfoam>`) reports a missing library as *valid, but some aXqua modules will not work*.

**Verified** with OpenFOAM v2406 (2026-10-17) and v2606 (2026-12-14) on a copy of the Isar example: ``interFoam`` loaded the library, and the boundary condition raised the level at the outflow from 815.07 m at an outflow of 0.41 m³/s to 815.35 m at 2.46 m³/s while the reach filled. These are checks of the integration over a few seconds of flow, not validated results.

.. _engines-openfoam-rigid-lid:

The rigid lid
-------------

With ``openfoam.mode: rigid-lid``, the lid of the mesh is placed on the 2D water surface as a wall the water slides along. The model then contains water only, and ``interFoam`` runs as a single-phase model with gravity. On the Isar example, 300 s of flow take 832 time steps and 91 s on one core with cells five times the 2D channel size, against about 97,600 time steps in the two-phase model with 0.5 m cells. The water surface can no longer move, so the rigid lid cannot show a hydraulic jump, a standing wave or the superelevation in a bend. It is the way to a trustworthy two-phase run and the mesh of the fine sediment model, not a substitute for the free surface.

.. _engines-openfoam-sediment:

Olsen's sediment solvers
------------------------

Nils Reidar B. Olsen (Norwegian University of Science and Technology, NTNU) developed sediment transport solvers for OpenFOAM and publishes their source code on his website (`sediDriftFoam <https://www.pvv.ntnu.no/~nilsol/sediDriftFoam/>`_, `sediDriftFoam2 <https://www.pvv.ntnu.no/~nilsol/sediDriftFoam2/>`_). Cite his papers when you use them: Olsen et al. (2023) for ``sediDriftFoam`` and Olsen (2025) for ``sediDriftFoam2``.

**The solvers.** The OpenFOAM installation of aXqua compiles three solvers:

* ``sediDriftFoam`` (Olsen et al. 2023): suspended particles in a water current, computed with the steady flow of ``simpleFoam`` and one more equation for the concentration of one grain size, which is transported by the flow and settles with its fall velocity.
* ``sediDriftFoam2`` (Olsen 2025): the same flow and concentration with the exchange of grains between the water and the bed, and an adaptive grid whose bed and water surface move, for computing local scour. aXqua uses this solver, with the bed and the surface held in place.
* ``sediDriftFoam2Rating``: a variant of ``sediDriftFoam2`` written for the installer, which sets the water level at the outflow from a stage-discharge table. It is experimental, runs on one process only, and is installed but not used by aXqua (see below).

**How the sources reach the computer.** Olsen's website is the only place where the sources are published, without versions, and it answered every request with the error HTTP 502 for weeks in October 2026, which stopped every installation of OpenFOAM at this step. aXqua therefore ships the 20 source files as published (the folder ``olsen-sources`` of the OpenFOAM installer in the aXqua package, snapshot of 2026-10-05, under the GPL-3.0-or-later license of the solvers). Each file is pinned by its SHA-256 checksum, and the installer checks it before it copies the file; it downloads a file from Olsen's website only when the file is missing from the package. On 2026-12-14, the website was reachable again and its files were identical to the shipped ones. Installing the solvers therefore works without access to his website.

**The one change to Olsen's code.** OpenFOAM v2406 and later releases changed one call of the SIMPLE loop (``simple.loop(runTime)`` became ``simple.loop()``). The installer applies this change to all three solvers before it compiles them, and refuses a source file whose checksum it does not know instead of guessing where the change goes.

**How aXqua uses sediDriftFoam2: fine sediment over a bed that stays in place.** aXqua computes the transport of one fine grain size (silt or fine sand) over a bed that neither rises nor falls, and the water surface stays where the 2D result puts it (*Simulations > Morphodynamics* with the simulation program *OpenFOAM*, :ref:`help-morphodynamics-openfoam`). The solver's own moving mesh is not usable on a natural reach, because it lowers a bed point until the water is ten bottom cells deep, spreads the points of every vertical evenly after each bed change, and treats the ends of the model like those of a laboratory flume. aXqua therefore sets the number of iterations before the first bed change (``initialIterations``) beyond the end of the run. The result is the sediment budget of the bed: the concentration at the bed, the rate at which grains settle onto it, the rate at which the flow picks them up, and their difference per bed area.

What aXqua writes and checks for the solver:

* **The rigid-lid mesh, checked against the solver's assumptions.** The solver checks nothing itself. aXqua verifies the patches of the bed and the surface (``bedWall`` and ``freeSurface``), the columns of hexahedra, and the neighbors of every bed face before the run.
* **A first cell center above every bed face.** The solver takes the logarithm of the height of the first cell center above the bed face. On a sloping or twisted bed face this height can be zero or negative, and the run then ends with a floating point error without any message (54 of 2721 bed faces of the Isar example). aXqua gives the bottom layer one thickness everywhere and makes it as thick as the worst bed face needs.
* **The sediment** (``constant/sedimentProperties``): the grain size (``fine_sediment.grain_size``), the fall velocity (given, or computed after Ferguson and Church 2004 for natural grains), one roughness for the bed, and the pick-up formula (``sedimentFormula``: 0 the reference concentration of van Rijn, 1 his bed load formula, 2 none). With the roughness of each zone, the residuals stopped decreasing; with one value, the same as in the shear stress on the grains, the run converges in about 400 iterations.
* **A steady concentration.** The concentration equation is solved as a steady equation in every iteration, instead of being marched in small time steps, which a moving bed needs and a fixed one does not.
* **A sediment budget that closes.** aXqua books settling and pick-up exactly as the solver does and closes the budget of inflow, outflow, settling and pick-up to 0.01 to 0.35 % on the example.
* **Pick-up as a choice** (``fine_sediment.pick_up``): ``off`` treats the bed as a sink for fines over gravel; ``suspended`` and ``bedload`` assume a bed made of the fine sediment itself.
* **One process.** Olsen's solvers walk through the points of the mesh in the order of their numbers, which a mesh divided among processes does not keep, so aXqua runs them on one process.

**Why not sediDriftFoam2Rating.** This variant moves the water surface at the outflow toward the level of a stage-discharge table while the bed may move as well. It is a research extension: it runs on one process, needs Olsen's mesh topology (vertical columns, the outflow sharing the downstream edge of the surface), and has not been validated. The installer documents the checks that should come first (``docs/RATING_CURVE.md`` of the installer). Because aXqua keeps the bed and the surface of a sediment simulation in place, it does not set up this solver. For an outflow that follows a stage-discharge curve in the free-surface model, aXqua uses the boundary condition of the BAW (:ref:`engines-openfoam-baw`).

.. _engines-openfoam-temperature:

Water temperature in three dimensions
-------------------------------------

The model of the water temperature (:ref:`its use <hydraulics-openfoam-temperature>`) runs ``buoyantBoussinesqPimpleFoam``, which is part of every OpenFOAM installation. The solver computes the flow and the temperature together. Warm water is lighter than cold water, and the difference drives a flow of its own: the solver takes it into account in the weight of the water and treats the water as incompressible otherwise (the Boussinesq approximation). The mesh is that of the rigid lid (:ref:`engines-openfoam-rigid-lid`), so the water surface does not move.

* **Density.** The solver knows a density that falls evenly with the temperature. aXqua chooses the line that meets the density of fresh water (McCutcheon et al. 1993) at the lowest and the highest temperature of the inflow. Water is heaviest at 4 °C, which no straight line shows, so the build warns when the inflow is colder than 6 °C.
* **Water surface.** The sun, the radiation of the sky, the evaporation and the contact with the air heat or cool the uppermost cells, with the formulas of the 2D simulation (:ref:`hydraulics-temperature`). ``heat.surface_light_share`` of the sunlight (0.4) is absorbed at the surface. The rest fades with the depth :math:`d` as :math:`e^{-k d}`, where :math:`k` is ``heat.light_extinction``, and what reaches the bed heats the lowest cell.
* **Wind.** The wind pushes the water with the force of TELEMAC-3D, the formula of Wu (1982): the density of the air (1.3 kg/m³) times the square of the wind speed at 10 m times a drag coefficient that grows with the wind from 0.0008 to at most 0.0025. The force acts on the uppermost cells. The water surface itself cannot tilt under the lid; the pressure at the lid takes its place.
* **Shade.** The sky view and the hours of sun of every column come from the same surface model as in the 2D simulation.
* **Inflow and outflow.** Both have a given discharge. At an outflow with one pressure over its whole height, the heavier cold water would leave first.
* **Turbulence.** Layers of warm above cold water damp the turbulence between them, which keeps them apart. OpenFOAM has a term for this (``buoyancyTurbSource``), but in release v2406 its sign is reversed for incompressible flow, so that stable layers create turbulence. aXqua writes the term itself.
* **Time step.** The Courant number is at most 2. With 0.9, the fronts of the lock exchange below moved 6 % faster and the run took twice as long. Where the water hardly moves, the Courant number alone allows long time steps, and the solver then lets internal waves grow until they mix the layers: in a closed pool at rest, with a boundary 0.5 m thick between water of 10 and 20 °C, the water reached 2 cm/s and was mixed over its whole depth within an hour. The build therefore also limits the time step to half of :math:`1/N`, where :math:`N = \sqrt{g \beta \Delta T / (2 \Delta z)}` is the buoyancy frequency of the sharpest layers the mesh can hold: the whole span :math:`\Delta T` of the temperatures of the inflow and of the start (at least 2 °C) between two of the thinnest cells :math:`\Delta z`. The log of the build states the limit. With it, the same pool stayed at rest (2 mm/s).
* **Start.** With a table of the temperatures over the depth (``heat.start_profile``), every cell starts with the temperature at its height, and the run begins at once. Without one, the flow develops for the time the water needs to pass through the model, at the temperatures of the beginning.

**Verified** with OpenFOAM v2406 (2026-12-19 and 2026-12-21) in four tests. In a pool of 40 m by 4 m by 1 m in the sun, the heat of the surface, of the flow and in the water balance within 0.6 %. In a basin of the same length and depth whose left half was filled with water of 22 °C and whose right half with 10 °C, the warm water moved over the cold water with 0.058 m/s; theory without friction gives 0.069 m/s (Benjamin 1968). With the reversed term of OpenFOAM, the water stopped after 6 m. In a pool of 40 m by 9 m, 2 m deep, with one temperature and a wind of 8 m/s, the pressure along the pool balanced the push of the wind (factor 1.3; theory 1 to 1.5). In the same pool with 1 m of water of 20 °C above water of 10 °C and a wind of 6 m/s, the boundary between the layers tilted by 0.27 m in its first swing and swung back every 1100 s; TELEMAC-3D gave 0.29 m and 1080 s for the same pool (:ref:`its check <engines-telemac-layers>`). Under the wind, OpenFOAM mixed the upper layer with the lower one faster than TELEMAC-3D (17.7 against 19.9 °C at the top after 1.5 hours): the two programs use different models of the turbulence, and these tests do not say which is closer to a lake. They are checks of the model and not a validation on a river or a lake.

.. _engines-openfoam-releases:

OpenFOAM releases
-----------------

aXqua writes its cases for the OpenFOAM of OpenCFD (``openfoam.com``). The releases of the OpenFOAM Foundation (``openfoam.org``) use different file formats and do not read them. Two releases of OpenCFD are supported:

.. list-table::
   :header-rows: 1
   :widths: 16 84

   * - Release
     - Status
   * - v2406
     - The default. aXqua was developed and measured with it, and every result on these pages comes from it.
   * - v2606
     - The latest release (June 2026). Olsen's three solvers and the library of the BAW compile against it without a change beyond the one of v2406, the short test of the BAW passes, and on a copy of the Isar example the two-phase model with the outflow of the BAW and the fine sediment model ran (800 iterations of ``sediDriftFoam2``, sediment budget closed to 0.4 %). Checked on 2026-12-14 with the packages of OpenCFD for Ubuntu 24.04. The compilation of v2606 from its source code has not been run yet; its archives are pinned by their checksums like those of v2406.

The installation wizard asks for the release (*OpenFOAM version*), and in a terminal ``axqua install start openfoam --openfoam-version v2606`` selects it. An existing OpenFOAM decides the release by itself: the solvers are compiled for the release of the OpenFOAM that the installation reuses. The default folder names the release (``~/.local/openfoam-sediment-v2406`` or ``~/.local/openfoam-sediment-v2606``), so both can be installed side by side. Installing another release over an existing installation removes the old one by default and installs the new release into its own folder; keeping both is a choice of the wizard (:ref:`install-openfoam`). The check of an existing installation (:ref:`existing OpenFOAM <setup-existing-openfoam>`) reports another release than these two as *valid, but some aXqua modules will not work*.

.. _engines-openfoam-gpu:

interFoam on GPUs
-----------------

OpenFOAM's GPU branch can run ``interFoam`` on an NVIDIA GPU (``openfoam.device: gpu``, the installation ``openfoam_gpu`` in the profile), with the library of the BAW and Olsen's solvers compiled for it (:ref:`OpenFOAM for the graphics card <install-openfoam-gpu>`). This is not yet available as a tested feature: it has not been run on a GPU yet.

.. rubric:: References

* Ferguson, R. I. and Church, M. (2004). A simple universal equation for grain settling velocity. Journal of Sedimentary Research, 74(6), 933-937.
* Olsen, N. R. B. (2025). Adaptive grid algorithms for computing local scour with OpenFOAM. Journal of Hydroinformatics, 27(11), 1771-1783. https://doi.org/10.2166/hydro.2025.059
* Olsen, N. R. B., Kadia, S., Pummer, E. and Hillebrand, G. (2023). An OpenFOAM solver for computing suspended particles in water currents. Journal of Hydroinformatics, 25(5), 1949-1959. https://doi.org/10.2166/hydro.2023.309
* Thorenz, C. (2024). Boundary conditions for hydraulic structures modelling with OpenFOAM. 10th International Symposium on Hydraulic Structures, Zurich. https://doi.org/10.3929/ethz-b-000675949
