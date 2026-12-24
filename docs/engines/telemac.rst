.. _engines-telemac:

TELEMAC
=======

aXqua runs TELEMAC-2D for every river case and TELEMAC-3D where the vertical distribution of the velocity matters. The sequence of the runs is explained in :ref:`warm-up-concept`, the settings of a run in :ref:`help-hydraulics-telemac`. This page explains the numerical methods that aXqua selects in TELEMAC, the changes that aXqua makes to TELEMAC (the patched TELEMAC, installed by default), and the computation on a graphics processing unit (GPU). The extensions of aXqua are grouped in two sections: :ref:`engines-telemac-fv-extensions` and :ref:`engines-telemac-hydrology-extensions`.

.. _engines-telemac-fv:

Finite elements and finite volumes
----------------------------------

TELEMAC-2D solves the shallow-water equations with one of two methods:

* **Finite elements** (``hydrodynamics.finite_volumes: false``): the classical method of TELEMAC-2D. The equations are solved semi-implicitly in time, with a linear system per time step, and the advection of the velocity with the distributive scheme 14 (``SCHEME FOR ADVECTION OF VELOCITIES : 14``). Wetting and drying needs the tidal-flat keywords of TELEMAC, which aXqua writes.
* **Finite volumes** (``hydrodynamics.finite_volumes: true``): the method of ``EQUATIONS : 'SAINT-VENANT FV'``, explicit in time and conservative by construction. The water volume is conserved to the precision of the computer (the listing reports relative volume errors around 1e-15), and cells wet and dry without any special treatment, which is why aXqua does not write the tidal-flat keywords for them. The finite volumes suit reaches with shallow water over a rough bed, transcritical flow, and fronts that run over dry ground.

**A new case computes with finite volumes**, on the processor cores in parallel (``hydrodynamics.finite_volumes: true`` in the case template, in ``axqua case new`` and in a case created in the plugin). A case file that does not name the setting computes with finite elements, as every case did before. Three functions still need finite elements: the water temperature (:ref:`hydraulics-temperature`), the fixed-rate source regions of ``boundaries.internal_sources`` (TELEMAC's finite volumes accept only point sources), and TELEMAC-3D (:ref:`engines-telemac-2d3d`). The exchange of ``gain_lose`` and the film infiltration of ``drying`` work with both methods, because a Fortran routine of aXqua passes them to TELEMAC as rain, which the finite volumes take: on the Isar example, the routine delivers its discharge in finite volumes and the relative volume error stays at 1e-15.

With finite volumes, aXqua writes these keywords (the setting of the case in brackets):

.. list-table::
   :header-rows: 1
   :widths: 46 54

   * - Keyword
     - Meaning
   * - ``EQUATIONS : 'SAINT-VENANT FV'``
     - the finite-volume kernel of TELEMAC-2D
   * - ``FINITE VOLUME SCHEME : 5`` (``hydrodynamics.finite_volume_scheme``)
     - the HLLC Riemann solver
   * - ``FINITE VOLUME SCHEME SPACE ORDER : 2`` (``hydrodynamics.fv_space_order``)
     - the MUSCL reconstruction with slope limiters
   * - ``VARIABLE TIME-STEP : YES`` and ``DESIRED COURANT NUMBER : 0.7`` (``hydrodynamics.desired_courant``)
     - the time step follows the Courant number
   * - ``TURBULENCE MODEL`` (``hydrodynamics.turbulence_model``, chosen from the mesh and the depth by default)
     - any model with the patched TELEMAC; model 1 with TELEMAC as released
   * - ``LAW OF FRICTION ON LATERAL BOUNDARIES : 4`` and ``ROUGHNESS COEFFICIENT OF BOUNDARIES : 0.03`` (``friction.boundary_law``, ``friction.boundary_coefficient``)
     - the wall friction, with the patched TELEMAC only

All other keywords of the finite volumes keep the defaults of TELEMAC, which are explained in the next section.

**Computing time.** The finite volumes are explicit in time: their time step follows the Courant number of the flow velocity plus the celerity of a surface wave, on the cells around each node, while the time step of the finite elements follows the flow velocity alone. On a shallow reach with a mesh of about 1 m, the finite volumes therefore take many more time steps for the same simulated time.

On the Isar example (about 26,500 nodes, smallest triangle height 0.42 m, k-epsilon model), the time step of the finite volumes stays at 0.023 s for the whole run. A steady run over 6000 s of simulated time took 66 minutes on 8 processor cores of a laptop, against 7 minutes with finite elements on the same computer. Inflow and outflow balanced to 0.1 % after 3100 s (finite volumes) and 3900 s (finite elements) of simulated time. At the 25 calibration verticals that are wet in both runs, the velocities of the two methods differ by 0.07 m/s on average and by 0.25 m/s at most. The Isar example computes with finite volumes since aXqua 1.8.0. Its calibration with 12 such simulations took 11 hours on the same laptop and gave the same roughness values as with finite elements (0.28 m and 0.30 m). In its validation against the other flow situation, the mean differences between model and measurements differ from those of the finite elements by less than 0.01 m/s for the velocity and by 0.01 m for the water depth. The guide of the example explains how to run it with finite elements in less than an hour. With its GPU, the same laptop took 61 minutes on one process (:ref:`engines-telemac-gpu`).

.. _engines-telemac-fv-scheme:

The finite-volume scheme
------------------------

This section describes what TELEMAC-2D computes in one time step of the finite volumes, with the keywords that control each part. aXqua writes the scheme and the space order and leaves the other keywords at the defaults of TELEMAC.

**Dual cells.** The finite volumes of TELEMAC are vertex-centered: the unknowns (the water depth :math:`h` and the discharges per unit width :math:`hu` and :math:`hv`) belong to the nodes of the triangular mesh, and each node owns a dual cell. The dual cell is bounded by the lines that join the centers of gravity of the triangles around the node with the midpoints of their edges. The flux across the common boundary of two dual cells is computed once per edge of the mesh (TELEMAC calls an edge a segment) from the states on both sides. For this reason, the mesh that aXqua writes serves both methods unchanged.

**Fluxes: the HLLC Riemann solver.** ``FINITE VOLUME SCHEME : 5`` computes the flux of water and momentum across each edge with the HLLC solver (Toro et al. 1994). It approximates the waves that leave the edge by a slow and a fast surface wave and, between them, the contact wave, across which the velocity along the edge and any tracer change. Keeping the contact wave matters in a river, where the velocity parallel to an edge often changes across it, for instance between the channel and a bank. TELEMAC offers further schemes (0 Roe, 1 kinetic, 3 Zokagoa, 4 Tchamen, 6 WAF); aXqua uses HLLC, which is also the only scheme with kernels for GPUs (:ref:`engines-telemac-gpu`).

**Hydrostatic reconstruction.** A bed that changes between two neighbor nodes exerts a pressure force that a flux computed from the two depths alone would not balance: water at rest over an uneven bed would start to move. The hydrostatic reconstruction compares the water levels on both sides of an edge and reconstructs the depths there relative to the higher of the two bed elevations, which keeps a lake at rest exactly at rest and keeps every depth positive. ``OPTION OF THE HYDROSTATIC RECONSTRUCTION`` selects the method: 1 (the default, used for river cases) after Audusse et al. (2004), and 2 after Chen and Noelle (2017), which aXqua writes in the hydrology mode (:ref:`engines-telemac-hydrology`).

**Second order in space: the MUSCL reconstruction.** A first-order scheme takes the state of each dual cell as constant, which smears velocity gradients over several cells. With ``FINITE VOLUME SCHEME SPACE ORDER : 2``, the states on both sides of an edge are extrapolated from the nodes with the gradients of the solution (MUSCL reconstruction, extrapolation coefficient 1/3), and a slope limiter keeps this extrapolation from creating new maxima or minima, which would make the scheme oscillate. The limiter is chosen per variable: ``FLUX LIMITOR FOR H PLUS Z`` for the water level (default 1), ``FLUX LIMITOR FOR U AND V`` for the velocity (default 2), and ``FLUX LIMITOR FOR TRACERS`` for tracers (default 2). The options are 1 minmod (the most diffusive and the most robust), 2 van Albada, 3 monotonized central, and 4 generalized minmod with the parameter 2.

**Time step.** The finite volumes are explicit in time, so the time step must satisfy the condition of Courant, Friedrichs and Lewy. With ``VARIABLE TIME-STEP : YES``, TELEMAC computes the time step anew in every step as the smallest value over all nodes of

.. math::

   \Delta t = C \, \frac{d}{\sqrt{g h} + |\mathbf{u}|}, \qquad d = \frac{A}{L},

where :math:`C` is ``DESIRED COURANT NUMBER`` (``hydrodynamics.desired_courant``; TELEMAC's default is 1), :math:`A` the area of the dual cell, :math:`L` the length of its boundary, :math:`g` the gravitational acceleration, :math:`h` the water depth and :math:`\mathbf{u}` the velocity. ``TIME STEP`` is then only the first and the largest time step. In a parallel run, all processes take the smallest time step of all of them. Diffusion adds a second condition, that of Fourier, from the viscosity and the size of the cells: with a turbulence model, the eddy viscosity often decides the time step in the wake of a structure. For Elder's model, the largest eigenvalue of its viscosity tensor is used, and for the Spalart-Allmaras model the diffusivity of its variable, :math:`1.5(\nu + \tilde\nu)`, which can exceed the eddy viscosity.

**Courant number.** A case that does not set ``hydrodynamics.desired_courant`` runs the finite volumes at 0.7 and the finite elements at 0.3. TELEMAC's user manual recommends 0.9 for the finite volumes, and 0.7 keeps a margin below it. Because the time step is proportional to the Courant number, 0.7 takes 2.3 times fewer time steps than 0.3: on the Inn reach KB15 (128,000 nodes, 16 processes), the time step was 0.0057 s at 0.3 and 0.017 s at 0.9. Until version 1.8.1, aXqua wrote 0.3 for both kernels; a case that names its value keeps it.

**Order in time.** ``FINITE VOLUME SCHEME TIME ORDER`` is 1 by default (explicit Euler), and aXqua leaves it there. A second order in time (2, a Newmark scheme with ``NEWMARK TIME INTEGRATION COEFFICIENT``) is available in TELEMAC; it halves the time step from the second step on.

**Diffusion and sources.** The viscous and turbulent diffusion of the velocity is computed with ``FINITE VOLUME SCHEME FOR VELOCITY DIFFUSION : 1`` (explicit P1 finite elements on the same mesh, the default; 2 and 3 are two-point fluxes). The bed friction is treated semi-implicitly, cell by cell, which keeps a thin film of water on a rough bed stable. The wall friction of the patched TELEMAC is treated in the same way (:ref:`engines-telemac-fv-wall`).

.. _engines-telemac-2d3d:

2D and 3D
---------

A TELEMAC-3D run of aXqua always starts from the steady TELEMAC-2D result of the same case (:ref:`hydraulics-hotstarts`): the 3D mesh is the 2D mesh extruded into horizontal layers that follow the riverbed and the water surface (sigma layers), and the 2D water depth and velocity fill it at the start. The 3D run therefore only has to develop the vertical velocity profile, not fill the reach. The number of layers is checked with the vertical convergence study in the same way as the mesh with the mesh convergence study.

TELEMAC-3D of v9.1 computes only with finite elements, and aXqua writes finite elements for every TELEMAC-3D run. The multilayer finite volumes of the branch of aXqua are described in :ref:`engines-telemac-fv-3d`.

.. _engines-telemac-layers:

**Layers of different temperature.** In a lake or a reservoir, TELEMAC-3D can compute the temperature together with the flow (:ref:`how to use it <hydraulics-layers>`). The temperature is then a tracer that acts on the flow through the density of the water: water is heaviest at 4 °C, and the pressure at a depth follows from the weight of the water above it. aXqua writes these settings for such a run:

* **Fully implicit time steps** (``IMPLICITATION FOR DEPTH`` and ``IMPLICITATION FOR VELOCITIES`` of 1). In a reservoir at rest, a water body with cold water below warm water has to stay at rest. With the value 0.6, false currents of more than 1 m/s developed from the shoreline in a test. With the value 1, the currents stayed below 0.03 m/s everywhere and at 0.0015 m/s on average.
* **Mixing length with damping** over the depth (``VERTICAL TURBULENCE MODEL : 2``, ``DAMPING FUNCTION : 3``). Turbulence has to lift the heavy water to mix it with the light water. The damping function of Munk and Anderson reduces the mixing accordingly. Where the inflow brings fine sediment, aXqua uses the k-epsilon model instead (see below).
* **Hydrostatic pressure** and 17 planes over the depth (``stratification.levels``).
* **Time step** from the fastest signal that the mesh has to follow: the flow, the currents of the wind, and the internal waves at the boundary between the warm and the cold water.
* **Wind** from the weather table, with the drag coefficient of Wu (1982) (``COEFFICIENT OF WIND INFLUENCE FORMULA : 2``), on water deeper than ``heat.wind_min_depth``.

**Checked** with TELEMAC v9.1 (2026-12-21) in a pool of 40 m by 9 m, 2 m deep. With one temperature and a wind of 8 m/s, the water surface tilted until its slope balanced the push of the wind (factor 1.04; theory 1 to 1.5, depending on the friction at the bed). With 1 m of water of 20 °C above water of 10 °C and a wind of 6 m/s, the boundary between the layers tilted by 0.29 m in its first swing and swung back every 1080 s. Theory without friction gives 0.30 m and 920 s for a sharp boundary; the boundary of the test is 0.2 m thick, which slows the swing.

.. _engines-telemac-turbid-water:

**Turbid water.** Where the inflow brings fine sediment (a cohesive class of GAIA, :ref:`how to use it <hydraulics-turbid-water>`), the sediment makes the water heavier: when TELEMAC-3D is coupled with GAIA, it adds :math:`(\rho_s - \rho_0) C / (\rho_0 \rho_s)` to the relative density, with the concentration :math:`C` and the density of the grains :math:`\rho_s` (routine ``drsurr.f``). The sediment is TELEMAC's second tracer, after the temperature. aXqua then uses the k-epsilon model in both directions instead of the mixing length, because turbid water that flows along the bed makes its own turbulence at its upper edge, and a mixing length over the depth does not see it.

**Checked** with TELEMAC v9.1 (2026-12-21) in the flume of TELEMAC's example ``turbidity-t3d``: 1000 m long, 10 m wide, a slope of 0.2 %, 1.5 m deep at the dam, 17 planes; 2 m³/s with 50 kg/m³ of silt that settles at 0.1 mm/s. With k-epsilon, the inflow dives below the clear water 739 m from the inflow, where the water is 0.97 m deep, after 40 minutes, and the water at the surface flows back toward that place at 0.08 to 0.13 m/s, as observed in reservoirs. With the mixing length, it dives only at 815 m, 1.12 m deep, and the whole depth flows toward the dam. The relation :math:`h_p = K (q^2/g')^{1/3}` for the depth at the plunge point, with the discharge per meter of width :math:`q` and the reduced gravity :math:`g'`, gives 0.66 to 0.81 m, 580 to 656 m from the inflow, with :math:`K` from 1.3 (Singh and Shah 1971) to 1.6 (Farrell and Stefan 1988); the documentation of the example reports 700 m. TELEMAC's example as published, run with the same criterion for the plunge point, dives at 706 m, 0.90 m deep, after 40 minutes, with water at the surface flowing back at up to 0.13 m/s. It differs from the flume that aXqua builds in its mesh (about 1 m instead of 2 m), its 30 planes instead of 17, the method of characteristics for the velocities, and steps of 0.5 s; which of these moves the plunge point of aXqua's flume 35 m toward the dam has not been tested. Afterwards the plunge point moves toward the dam (833 m after 100 minutes), because the closed flume fills with turbid water from below. The sediment that entered equals what left, settled and stayed in the water within 0.2 %. In water at rest, k-epsilon lets the boundary between two layers of temperature spread 1.7 times as fast as the mixing length, so a run without fine sediment keeps the mixing length.

Two routines that aXqua generates add the heat that enters at the surface and the light that warms the water below it, with the same equations as the 2D simulation, and the height from which an outlet takes its water. TELEMAC compiles them at the start of the run.

.. _engines-telemac-fv-extensions:

Finite volumes (FV) extensions
------------------------------

aXqua extends the finite volumes of TELEMAC. The first part below explains how the extensions reach a computer (the patched TELEMAC); each further part describes one extension: every turbulence model, the wall friction, multilayer finite volumes for TELEMAC-3D, and the computation on graphics processing units (GPUs).

.. _engines-telemac-fv-patched:

TELEMAC as released and the patched TELEMAC
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

TELEMAC v9.1 as released limits its finite volumes in two ways that matter for a river:

* **Only turbulence model 1** (a constant eddy viscosity) is accepted. TELEMAC stops with ``TURBULENCE MODEL NOT TAKEN INTO ACCOUNT`` otherwise. With TELEMAC as released, aXqua replaces a k-epsilon or Smagorinsky model selected for the case by model 1 with a warning, and estimates the constant viscosity from the velocity and the depth of the reach (an Elder-type closure) unless ``hydrodynamics.velocity_diffusivity`` is given.
* **Friction on the lateral boundaries (walls) is refused** with ``WALL FRICTION NOT TAKEN INTO ACCOUNT``. With TELEMAC as released, aXqua leaves the wall friction keywords out in finite volumes.

**The patched TELEMAC of aXqua** removes both limits. It is TELEMAC v9.1.2 with the changes of the branch ``axqua-fv``, which aXqua ships as one file (``axqua-fv-v9.1.2.patch``, under the GPL-3.0 license of TELEMAC) and which the installer applies by default (:ref:`aXqua's changes to TELEMAC <install-telemac-axqua-changes>`). The patch contains, in this order:

#. The k-epsilon model in finite volumes from the development branch of TELEMAC (planned for its release 9.2), with four corrections of the same branch: memory accesses beyond the arrays and divisions by zero of the Roe scheme on dry cells, the boundary conditions and the dimensions of the k-epsilon sources, the assembly of the tracer fluxes at the boundary in parallel runs and the reductions of the mass balance, and a cleanup of the allocations of the finite volumes.
#. Elder's model, Smagorinsky's model, the mixing length model and the Spalart-Allmaras model in finite volumes, written by aXqua (:ref:`engines-telemac-fv-turbulence`).
#. The kernels for GPUs (:ref:`engines-telemac-gpu`).
#. The wall friction in finite volumes (:ref:`engines-telemac-fv-wall`).
#. A correction of TELEMAC-3D that also concerns the finite elements: the friction on lateral boundaries (``TBORD``) took the velocity of another node than the wall node in parallel runs, so that the wall friction of TELEMAC-3D depended on the partition of the mesh. It now takes the wall node, and a parallel run equals the sequential one.
#. A correction of the tracer transport of the finite volumes in parallel runs (``FLUX_TRAC``): the limiter term of an edge on the interface between two parts of the mesh was counted twice. Because k and epsilon are transported like tracers, this correction also concerns the k-epsilon model.

**How aXqua recognizes the patched TELEMAC.** aXqua reads the source file ``sources/telemac2d/telemac2d_fv.F`` of the installation that a run uses, without starting TELEMAC. If the file contains the mark of the wall friction of the patch and lacks the refusal of TELEMAC as released, aXqua writes the turbulence model of the case and the wall friction keywords with finite volumes. Otherwise, for example for a TELEMAC built elsewhere or with missing sources, it writes model 1 and no wall friction, as for TELEMAC as released. The listing of a run therefore never stops because of a keyword that the installation cannot handle.

.. _engines-telemac-fv-turbulence:

Turbulence models in finite volumes
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

A depth-averaged model never resolves eddies smaller than the depth: they are three-dimensional, and the turbulence that the bed generates is always modeled. By default, aXqua chooses the model from the size of the channel cells and the depth (:ref:`help-hydraulics-telemac`): k-epsilon on meshes coarser than about one depth, Smagorinsky's model (depth-averaged large-eddy simulation) on finer meshes, and a constant viscosity in the hydrology mode. ``hydrodynamics.turbulence_model`` selects a model explicitly. In the patched TELEMAC, every model of TELEMAC-2D works with finite volumes:

.. list-table::
   :header-rows: 1
   :widths: 22 78

   * - Model
     - What the finite volumes compute
   * - 1, constant viscosity
     - The viscosity of ``VELOCITY DIFFUSIVITY`` everywhere (TELEMAC as released accepts only this model).
   * - 2, Elder
     - A viscosity tensor along and across the flow, proportional to the friction velocity and the depth (``NON-DIMENSIONAL DISPERSION COEFFICIENTS``, 6 and 0.6 by default). The tensor is diffused with the explicit P1 scheme, the only one of the three diffusion schemes that handles a tensor, and the time step follows its largest eigenvalue.
   * - 3, k-epsilon
     - Transport equations for the turbulent kinetic energy :math:`k` and its dissipation :math:`\varepsilon`, with the production at the bed after Rastogi and Rodi. See below.
   * - 4, Smagorinsky
     - A viscosity from the resolved velocity gradients and the cell size. aXqua adds the turbulence generated at the bed through a Fortran routine of the case (depth-averaged large-eddy simulation, Hinterberger et al. 2007).
   * - 5, mixing length
     - A viscosity from the mixing length and the velocity gradients.
   * - 6, Spalart-Allmaras
     - A transport equation for the modified viscosity :math:`\tilde\nu`, with its length scale taken from the distance to the walls of the plan.

**k-epsilon in finite volumes.** In every time step, :math:`h k` and :math:`h \varepsilon` are first transported like tracers: their advection uses the upwind fluxes of the water across the edges (``FLUX_TRAC``) with the same MUSCL reconstruction, and their diffusion the finite-volume diffusion of the tracers. The sources follow: the production from the velocity gradients and from the bed, and the dissipation. The dissipation is treated implicitly, with the factor :math:`\varepsilon / k` for :math:`k` and :math:`C_2 \varepsilon / k` for :math:`\varepsilon`, so that neither can become negative however large the time step. The explicit production of :math:`\varepsilon` is limited in the same spirit. On the test case of TELEMAC with a compound channel, the k-epsilon model in finite volumes reproduces the reference. In addition, aXqua resets k and epsilon at nodes shallower than ``hydrodynamics.keps_shallow_depth`` (0.02 m) and limits the turbulent length scale to ``hydrodynamics.keps_length_limit`` depths, through a Fortran routine of the case that TELEMAC calls in both methods, because the model diverged at nodes that wet and dry otherwise.

**Spalart-Allmaras in finite volumes.** :math:`h \tilde\nu` is transported in the same way as k and epsilon, with an implicit destruction term. The time step also respects the diffusion of :math:`\tilde\nu` (see the time step above).

.. _engines-telemac-fv-wall:

Wall friction in finite volumes
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The banks of a river and the side walls of a structure slow the flow down. In a depth-averaged model, this friction is an additional stress on the cells along the walls, which matters most in narrow channels, fishways and flumes. TELEMAC-2D computes it with a wall function (the wall model): it does not resolve the boundary layer at the wall, but assumes a logarithmic velocity profile between the wall and the first node and takes the wall shear stress from it.

**The wall model.** For every boundary node on a wall, TELEMAC computes the ratio of the friction velocity :math:`u_*` to the velocity :math:`|\mathbf{u}|` along the wall, which is the same law for both methods:

* **Rough walls** (the default ``TURBULENCE REGIME FOR SOLID BOUNDARIES : 2``): :math:`u_*/|\mathbf{u}| = \sqrt{C_f/2}`, where the friction coefficient :math:`C_f` of the wall follows from ``LAW OF FRICTION ON LATERAL BOUNDARIES`` and ``ROUGHNESS COEFFICIENT OF BOUNDARIES``. aXqua writes law 4 (Nikuradse) with an equivalent sand roughness of 0.03 m (``friction.boundary_law``, ``friction.boundary_coefficient``).
* **Smooth walls** (regime 1): the logarithmic law :math:`u_*/|\mathbf{u}| = 1 / (5.5 + \ln(y^+)/\kappa)`, with :math:`y^+ = y u_* / \nu`, the distance :math:`y` of the first node from the wall, and the Karman constant :math:`\kappa`, solved by iteration.

**In finite volumes (patched TELEMAC).** The wall shear stress :math:`\tau_w/\rho = (u_*/|\mathbf{u}|)^2 \, |\mathbf{u}| \, \mathbf{u}` acts on the wall face of the dual cell of each wall node, whose length is that of the boundary normal of the node. Integrated over the depth and divided by the area of the cell, it becomes a momentum source like the bed friction, and it is treated semi-implicitly in the same way, so that it cannot reverse the flow in a cell however large the time step. The length of the wall face is complete in each part of a parallel run, so the wall friction needs no exchange between processes, and a parallel run equals the sequential one. A wall boundary with the code for adherence (velocity zero, ``2 0 0`` in the boundary file) remains a no-slip wall, as in the finite elements; aXqua writes walls with the logarithmic code ``2 2 2``.

**Verification.** On a 200 m long and 4 m wide test channel, the rise of the water level that the wall friction causes differs by less than 0.4 cm between finite volumes and finite elements.

.. _engines-telemac-fv-sediment:

Suspended sediment in finite volumes
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

GAIA computes the erosion and the settling of the suspended sediment, and TELEMAC-2D transports the sediment with the flow. In the finite volumes, TELEMAC applies the settling with the concentration at the start of the time step. Where the water is shallower than the distance that the sediment settles in one step, more is deposited than the water contains, and the concentration grows from step to step until the run stops. This concerns the thin water of a storm on a field and the edges of a river. For every run with suspended sediment in the finite volumes, in a river as in a catchment, aXqua corrects this. The correction applies erosion and settling in implicit form, lets sediment settle down to dry ground, and gives the bed what the water loses.

The correction is a patch of aXqua (``axqua-sediment-v9.1.2.patch``, under the GPL-3.0 license of TELEMAC). It is independent of the patch for the finite volumes above and of the installer scripts: ``axqua install telemac`` applies it to the source code before the scripts compile TELEMAC (:ref:`aXqua's changes to TELEMAC <install-telemac-axqua-changes>`). A TELEMAC that was installed in another way, or before aXqua 1.9.0, needs no new installation. aXqua reads from the compiled program whether it has the correction. If not, the build of the case writes the two routines ``init_trac.f`` and ``fv_balance.f`` into the folder ``user_fortran`` of the case, copied from your own TELEMAC with the same additional lines. The results are the same. The reasons and the test are described in :ref:`Suspended sediment in thin water <hydrology-sediment-coupling>`.

.. _engines-telemac-fv-3d:

Multilayer finite volumes in TELEMAC-3D
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The branch ``axqua-fv`` of aXqua adds a **multilayer finite-volume kernel for TELEMAC-3D** (keywords ``FINITE VOLUMES`` and ``DESIRED COURANT NUMBER``), written after Audusse, Bristeau, Perthame and Sainte-Marie (2011): the water column is cut into layers that exchange mass and momentum across their interfaces, and each layer is solved with the finite volumes of the 2D kernel, including the wall friction. On TELEMAC's test case gouttedo, it reproduces the 2D finite volumes of the same order exactly, and a run on three processes equals the sequential run. It is hydrostatic and first order in space. Its numerical viscosity is therefore large wherever lateral shear matters, so a second-order reconstruction and the non-hydrostatic pressure correction come next. This kernel is not part of the patch that the installer applies.

The 3D finite volumes are not yet available from aXqua: aXqua writes finite elements for every TELEMAC-3D run.

.. _engines-telemac-gpu:

Finite volumes on GPUs
~~~~~~~~~~~~~~~~~~~~~~

The patched TELEMAC can compute the most expensive parts of a finite-volume time step on a graphics processing unit (GPU). This section explains what runs there, how to install and select it, and what was measured.

**What runs on a GPU.** Three kernels replace the routines of the processor:

* the HLLC fluxes with the hydrostatic reconstruction of Audusse et al. (2004), computed per edge;
* the MUSCL reconstruction with its limiters and its time step limit;
* the transport of tracers and of k and epsilon (``FLUX_TRAC``).

On the Isar example with k-epsilon, these three parts take four fifths of the computing time of a time step. The kernels loop over the edges instead of the triangles, so that every edge is one independent task for a GPU. The mesh, the reconstruction and the fluxes stay in GPU memory from one step to the next, because copying them in each step would take longer than computing them: only the water depth and the velocity go to GPU memory in each step, and only what the processor needs afterwards comes back. The rest of the step (diffusion, bed and wall friction, the turbulence sources, the update of the water depth) stays on the processor for now.

**One source code for NVIDIA and AMD.** The kernels are written with OpenMP offloading, so one source code compiles for NVIDIA GPUs (with nvfortran of the NVIDIA HPC SDK) and for AMD GPUs (with amdflang of AMD). Compiled without OpenMP, the same code runs on the processor, which is how it is tested with any compiler. Neither compiler needs administrator rights: both can be unpacked into a folder of the user, which the wizard *Compiler for the GPU* does (:ref:`Compiler for the GPU <install-gpu-compiler>`). The installation for GPUs is a second build of the patched TELEMAC beside the one for the processor, with its own environment script (``configs/pysource.<system>-gpu.sh``), which the installer of aXqua makes when it finds a graphics card and its compiler (:ref:`TELEMAC for the graphics card <install-telemac-gpu>`).

**When the kernels switch themselves on.** At the start of a run, the kernels check three conditions and write their decision into the listing (lines beginning with ``FV_GPU:``):

#. **A GPU is found** by OpenMP. Otherwise the original routines of the processor run, and the listing says nothing.
#. **The scheme is HLLC with the first hydrostatic reconstruction** (``FINITE VOLUME SCHEME : 5``, ``OPTION OF THE HYDROSTATIC RECONSTRUCTION : 1``). The kernels share their arrays in GPU memory, and only the flux kernel of this scheme exists: with the fluxes on the processor, the other kernels would read the fluxes of the previous step. Otherwise the listing says ``THE KERNELS NEED THE HLLC SCHEME (5) AND HYDROSTATIC RECONSTRUCTION 1: OFF``.
#. **The run has one process.** A run on several processes splits the mesh into parts that exchange the values at their common edges in every step, and the copies kept in GPU memory would miss that exchange. Otherwise the listing says ``... PROCESSES, THE KERNELS RUN ON ONE PROCESS ONLY: OFF``.

When all three hold, the listing says ``FV_GPU: FINITE VOLUME KERNELS ON 1 GRAPHICS PROCESSOR(S)``. Two environment variables change the decision, for testing: ``AXQUA_FV_GPU=0`` switches the kernels off, and ``AXQUA_FV_GPU=host`` runs them on the processor even where a GPU is found (with nvfortran, ``OMP_TARGET_OFFLOAD=DISABLED`` is needed as well, which the listing says).

**To compute a case on a GPU:**

#. Install TELEMAC with the installer of aXqua on a computer with an NVIDIA or AMD graphics card and its compiler: the installation enters the environment script of the build for GPUs in the profile of the computer as ``telemac_gpu``. For a TELEMAC built otherwise, bind its script there by hand (:doc:`../installation/plugin-setup`), or set ``telemac.gpu_pysource`` or the environment variable ``AXQUA_TELEMAC_GPU_PYSOURCE``.
#. Set ``telemac.device: gpu`` and ``hydrodynamics.finite_volumes: true`` in the case.

Every TELEMAC run of the case then uses the installation for GPUs. A run of TELEMAC-2D in finite volumes with the HLLC scheme computes on one process with the kernels on a GPU, whatever number of processes the job or the profile names. Every other run (finite elements, TELEMAC-3D, the hydrology mode with its second hydrostatic reconstruction) keeps the processes of the job and computes on the processor cores of the same installation. The calibration with HydroBayesCal receives the same installation and the same number of processes. Jobs that compute on a GPU take turns, because two runs on one GPU share its memory.

**Measurements** on a laptop with an NVIDIA RTX 3060 Laptop GPU and 8 processor cores:

.. list-table::
   :header-rows: 1

   * - Case
     - Processor
     - GPU
   * - Isar example in finite volumes, k-epsilon, 26,546 nodes, one process, time per step
     - 52 ms (gfortran), 35 ms (nvfortran)
     - 12.2 ms
   * - Isar example in finite volumes, constant viscosity, 300 s of flow through aXqua
     - 324.8 s on one process, 131.8 s on 8 processes
     - 107.5 s on one process
   * - Isar example in finite volumes, k-epsilon, steady run over 6000 s through aXqua
     - 66 min on 8 processes
     - 61 min on one process

Results computed on a GPU equal those of a run on one processor core: after 625 s of the Isar example with k-epsilon, a run on a GPU and a run on the processor with the same installation differ by 4e-7 m/s on average (root mean square), and a run on a GPU and a run with the installation for the processor, which is built with another compiler, by 5e-5 m/s. A run on 8 processes differs from a run on one process in any case, by 5 mm/s on average and up to 0.2 m/s at a few nodes on this example while the reach fills, because the finite volumes of TELEMAC treat the edges between the parts of the mesh slightly differently. After the 6000 s of a steady run, a run on a GPU (one process) and a run on 8 processes differ by 0.07 m/s on average at the calibration verticals of the example, as much as finite volumes and finite elements, and the run on a GPU had not yet balanced inflow and outflow to 0.1 %. Calibrate and validate a case with the same device and the same number of processes, and give a run on a GPU a longer duration. On a mesh of this size, a GPU on one process is somewhat faster than all cores of the laptop together. The gain grows with the number of nodes and with the share of the time step that runs on a GPU.

The kernels for GPUs are not yet available as a tested feature: they have been checked on one NVIDIA GPU, and for AMD GPUs only the compilation has been checked, because no AMD GPU was at hand.

.. _engines-telemac-hydrology-extensions:

Hydrology / Green-Ampt extensions
---------------------------------

In the hydrology mode, aXqua chooses three settings of TELEMAC-2D that differ from a river case and replaces the Green-Ampt infiltration of TELEMAC with a routine of its own.

.. _engines-telemac-hydrology:

Hydrology mode
~~~~~~~~~~~~~~

In the hydrology mode (:ref:`help-hydrology`), TELEMAC-2D computes the runoff of rain over a catchment or a field. Three choices of aXqua differ from a river case, each found on a synthetic V-shaped catchment:

* **Finite volumes with the second hydrostatic reconstruction** (``OPTION OF THE HYDROSTATIC RECONSTRUCTION : 2``, after Chen and Noelle). The first reconstruction fails where the water is shallower than the step of the terrain between two nodes, which is the rule for a film of rain on a slope. With finite elements, 13 % of the rain was still standing as a film on the slopes 30 minutes after the storm, against 0.5 % with these finite volumes.
* **An outlet at normal depth** (:ref:`hydrology-outlet`). A free outflow either ponds the water (finite volumes) or stops the run (finite elements) unless the flow at the outlet is supercritical, so aXqua prescribes a stage-discharge relation at each outlet, computed from the terrain cross section and the slope upstream.
* **An isotropic mesh**, without the stretching along a channel axis that a river mesh has.

Wind is applied through TELEMAC's own wind keywords. Evaporation is computed by aXqua (FAO-56) and taken from the surface water in the infiltration routine described next.

.. _engines-telemac-greenampt:

Green-Ampt infiltration
~~~~~~~~~~~~~~~~~~~~~~~

TELEMAC has included one Green-Ampt model since release 8.4 (``RAINFALL-RUNOFF MODEL : 3``, the integral form of Travert et al., 2022; first implemented by Broich et al., 2022), with two shortcomings for a rain event: the rain intensity is a constant in the source code, and water standing on the ground after the rain no longer infiltrates. aXqua therefore generates its own infiltration routine (``user_fortran/runoff_greenampt.f``) with TELEMAC's interface, which TELEMAC compiles with the case:

* **Three solutions of the Green-Ampt equation** (``hydrology.green_ampt``): ``sadeghi`` (default), after de Vos et al. (2024), with the explicit solution of Sadeghi et al. (2024) after ponding; ``exact``, the implicit Green-Ampt equation solved exactly; and ``travert``, TELEMAC's own. Under constant rain the default infiltrates 1.4 to 4 % less than the exact solution.
* **Rain and evaporation from a time series** (a file of the case), not a constant.
* **Infiltration of ponded water** after the rain, as long as water stands on the ground.
* **Soil properties per node**: the saturated hydraulic conductivity, the suction at the wetting front times the deficit of water content, and the deficit itself are stored as variables of the geometry file, so every soil zone has its own.
* **A correction for TELEMAC's sub-iterations.** TELEMAC calls the source routine once per sub-iteration of a time step. The routine computes the infiltration from the state at the start of the step and books it once, when the step changes, so that the infiltration is not counted several times.
* **A water balance** of rain, infiltration and evaporation in the listing, which aXqua compares with TELEMAC's own final balance.

The routine and the Python reference of aXqua agree to four digits on a closed flat basin, with finite elements and finite volumes and on four processes.

.. rubric:: References

* Audusse, E., Bouchut, F., Bristeau, M.-O., Klein, R. and Perthame, B. (2004). A fast and stable well-balanced scheme with hydrostatic reconstruction for shallow water flows. SIAM Journal on Scientific Computing, 25(6), 2050-2065.
* Audusse, E., Bristeau, M.-O., Perthame, B. and Sainte-Marie, J. (2011). A multilayer Saint-Venant system with mass exchanges for shallow water flows. Derivation and numerical validation. ESAIM: Mathematical Modelling and Numerical Analysis, 45(1), 169-200.
* Broich, K., Obermaier, T., Alcamo, L. and Disse, M. (2022). TELEMAC as a hydrodynamic rainfall-runoff model: New extension using the Green-Ampt-infiltration. Proceedings of the XXVIIIth TELEMAC User Conference, Paris-Saclay, 143-145. https://hdl.handle.net/20.500.11970/110848
* Chen, G. and Noelle, S. (2017). A new hydrostatic reconstruction scheme based on subcell reconstructions. SIAM Journal on Numerical Analysis, 55(2), 758-784.
* De Vos, L. F., Broich, K., Wirthensohn, M. and Rüther, N. (2024). Revised implementation of the Green-Ampt infiltration method in TELEMAC-2D. Proceedings of the XXXth TELEMAC User Conference, Chambéry. https://hdl.handle.net/20.500.11970/114347
* Farrell, G. J. and Stefan, H. G. (1988). Mathematical modeling of plunging reservoir flows. Journal of Hydraulic Research, 26(5). https://doi.org/10.1080/00221688809499191
* Hinterberger, C., Fröhlich, J. and Rodi, W. (2007). Three-dimensional and depth-averaged large-eddy simulations of some shallow water flows. Journal of Hydraulic Engineering, 133(8), 857-872.
* Singh, B. and Shah, C. R. (1971). Plunging phenomenon of density currents in reservoirs. La Houille Blanche, 1971(1), 59-64. https://doi.org/10.1051/lhb/1971005
* Toro, E. F., Spruce, M. and Speares, W. (1994). Restoration of the contact surface in the HLL-Riemann solver. Shock Waves, 4(1), 25-34.

The full references of Travert et al. (2022) and Sadeghi et al. (2024) are in :ref:`help-hydrology`.
