.. _simulation-engines:

Simulation engines
==================

aXqua computes with two simulation engines: TELEMAC for depth-averaged (2D) and three-dimensional (3D) shallow-water models, and OpenFOAM for three-dimensional models with a free water surface. Neither engine covers everything a river or catchment study needs as it is distributed. This subsection lists what aXqua adds to each engine or changes in it, why, and which setting controls it. The other subsections of Usage describe how a model is run; this one explains what happens inside it.

Most changes are made through the input files that aXqua writes for an unchanged engine, for example the Fortran routines that aXqua generates for TELEMAC. A few need a patched engine. These are marked as such in their heading.

.. _engines-telemac:

TELEMAC
-------

aXqua runs TELEMAC-2D for every river case and TELEMAC-3D where the vertical distribution of the velocity matters. The sequence of the runs is explained in :ref:`warm-up-concept`, the settings of a run in :ref:`help-hydraulics-telemac`.

.. _engines-telemac-fv:

Finite volumes in TELEMAC-2D
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

TELEMAC-2D solves the shallow-water equations with finite elements unless told otherwise. With ``hydrodynamics.finite_volumes: true``, aXqua writes the finite-volume kernel of TELEMAC-2D instead:

* ``FINITE VOLUME SCHEME : 5``, the HLLC Riemann solver (``hydrodynamics.finite_volume_scheme``), which computes the flux of water and momentum across every edge of a dual cell around each node.
* ``FINITE VOLUME SCHEME SPACE ORDER : 2`` (``hydrodynamics.fv_space_order``), a MUSCL reconstruction with slope limiters, which keeps the scheme from smearing out the velocity gradients the way a first-order scheme does.
* A time step that follows the desired Courant number (``hydrodynamics.desired_courant``), because the finite-volume kernel is explicit in time.

Finite volumes conserve the water volume to the precision of the computer (the listing reports relative volume errors around 1e-15), and they wet and dry cells without any special treatment, which is why aXqua does not write the tidal-flat keywords of the finite elements for them. They suit reaches with shallow water over a rough bed, transcritical flow and fronts that run over dry ground.

TELEMAC v9.1 as released limits the finite volumes in three ways that aXqua takes into account when it writes the steering file:

* Only turbulence model 1 (a constant eddy viscosity) is accepted. With TELEMAC as released, aXqua replaces a k-epsilon or Smagorinsky model selected for the case by model 1 with a warning and estimates the constant viscosity from the velocity and the depth of the reach (an Elder-type closure) unless ``hydrodynamics.velocity_diffusivity`` is given.
* Sources are accepted only as point sources, so the fixed-rate source regions of ``boundaries.internal_sources`` need finite elements. The exchange of ``gain_lose`` and the film infiltration of ``drying`` are computed by a Fortran routine of aXqua through TELEMAC's rain instead, which the finite volumes take: on the Isar example, the routine delivers its discharge in finite volumes and the relative volume error stays at 1e-15.
* Friction on the lateral boundaries (walls) is refused. aXqua leaves its keywords out with finite volumes, except for the patched TELEMAC described next.

**A new case computes with finite volumes**, on the processor cores in parallel (``hydrodynamics.finite_volumes: true`` in the case template, in ``axqua case new`` and in a case created in the plugin). A case file that does not name the setting computes with finite elements, as every case did before. The finite volumes are explicit in time: their time step follows the Courant number of the flow velocity plus the celerity of a surface wave, on the cells around each node, while the time step of the finite elements follows the flow velocity alone. On a shallow reach with a mesh of about 1 m, the finite volumes therefore take many more time steps for the same simulated time.

On the Isar example (about 26,500 nodes, smallest triangle height 0.42 m, k-epsilon model), the time step of the finite volumes stays at 0.023 s for the whole run. A steady run over 6000 s of simulated time took 66 minutes on 8 processor cores of a laptop, against 7 minutes with finite elements on the same computer. Inflow and outflow balanced to 0.1 % after 3100 s (finite volumes) and 3900 s (finite elements) of simulated time. At the 25 calibration verticals that are wet in both runs, the velocities of the two methods differ by 0.07 m/s on average and by 0.25 m/s at most. The Isar example computes with finite volumes since aXqua 1.8.0. Its calibration with 12 such simulations took 11 hours on the same laptop and gave the same roughness values as with finite elements (0.28 m and 0.30 m). In its validation against the other flow situation, the mean differences between model and measurements differ from those of the finite elements by less than 0.01 m/s for the velocity and by 0.01 m for the water depth. The guide of the example explains how to run it with finite elements in less than an hour. On the GPU of the same laptop, the run took 61 minutes on one process (:ref:`Finite volumes on the GPU <engines-telemac-gpu>`).

.. _engines-telemac-fv-patched:

Turbulence models and wall friction in finite volumes (patched TELEMAC)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The patched TELEMAC of aXqua (branch ``axqua-fv``, based on TELEMAC v9.1.2) removes the first and the third limit:

* **All turbulence models in finite volumes.** The k-epsilon model in finite volumes comes from the development branch of TELEMAC (planned for its release 9.2) and was taken over unchanged. Elder's model, Smagorinsky's model, the mixing length model and the Spalart-Allmaras model were added to the finite-volume kernel by aXqua. The transport of k and epsilon uses the same MUSCL reconstruction as the water. On the test case of TELEMAC with a composed channel, the k-epsilon model in finite volumes reproduces the reference.
* **Wall friction in finite volumes.** The wall stress is the logarithmic law of the finite elements of TELEMAC-2D, applied to the momentum of every finite-volume cell on a wall. On a 200 m long, 4 m wide test channel, the water level rise caused by the wall friction differs by less than 0.4 cm between finite volumes and finite elements. aXqua recognizes the patched TELEMAC from its sources and then writes the wall friction keywords with finite volumes too.

The installer of aXqua applies these changes to TELEMAC v9.1.2 by default (:ref:`aXqua's changes to TELEMAC <install-telemac-axqua-changes>`). aXqua recognizes the patched TELEMAC from its sources and then writes the turbulence model of the case with finite volumes too (on the Isar example: k-epsilon); with TELEMAC as released, it writes model 1 as described above.

.. _engines-telemac-2d3d:

2D and 3D
~~~~~~~~~

A TELEMAC-3D run of aXqua always starts from the steady TELEMAC-2D result of the same case (:ref:`hydraulics-hotstarts`): the 3D mesh is the 2D mesh extruded into horizontal layers that follow the riverbed and the water surface (sigma layers), and the 2D water depth and velocity fill it at the start. The 3D run therefore only has to develop the vertical velocity profile, not fill the reach. The number of layers is checked with the vertical convergence study in the same way as the mesh with the mesh convergence study.

TELEMAC-3D of v9.1 computes only with finite elements. The patched TELEMAC adds a **multilayer finite-volume kernel for TELEMAC-3D** (keywords ``FINITE VOLUMES`` and ``DESIRED COURANT NUMBER``), written after Audusse, Bristeau, Perthame and Sainte-Marie (2011): the water column is cut into layers that exchange mass and momentum across their interfaces, and each layer is solved with the finite volumes of the 2D kernel, including the wall friction. On TELEMAC's test case gouttedo it reproduces the 2D finite volumes of the same order exactly, and a run on three processes equals the sequential run. It is hydrostatic and first order in space. Its numerical viscosity is therefore large wherever lateral shear matters, so a second-order reconstruction and the non-hydrostatic pressure correction come next. The patched TELEMAC also corrects a fault of TELEMAC-3D that affects the finite elements too: the friction on lateral boundaries (``TBORD``) took the velocity of another node than the wall node in parallel runs.

The 3D finite volumes are not yet available from aXqua: aXqua writes finite elements for every TELEMAC-3D run.

.. _engines-telemac-gpu:

Finite volumes on the GPU (patched TELEMAC)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The patched TELEMAC can compute the most expensive parts of a finite-volume time step on a graphics processor (GPU): the HLLC fluxes with the hydrostatic reconstruction, the MUSCL reconstruction with its time step limit, and the transport of tracers and of k and epsilon. On the Isar example with k-epsilon, these three parts take four fifths of the computing time of a step. The mesh, the reconstruction and the fluxes stay in the memory of the GPU from one step to the next, because copying them in each step would take longer than computing them. The rest of the step (diffusion, bed friction, the turbulence sources, the update of the water depth) stays on the processor for now.

The kernels are written with OpenMP offloading, so one source code compiles for NVIDIA GPUs (with nvfortran of the NVIDIA HPC SDK) and for AMD GPUs (with amdflang of AMD). They need no administrator rights: both compilers can be unpacked into a folder of the user, which the wizard *Compiler for the GPU* does (:ref:`Compiler for the GPU <install-gpu-compiler>`). The installation for the GPU is a second build of the patched TELEMAC beside the one for the processor, with its own environment script (``configs/pysource.<system>-gpu.sh``), which the installer of aXqua makes when it finds a graphics card and its compiler (:ref:`TELEMAC for the graphics card <install-telemac-gpu>`).

The kernels compute on one process only. A run on several processes splits the mesh into parts that exchange the values at their common edges in every step, and the copies kept on the GPU would miss that exchange, so the kernels switch themselves off in a parallel run. They also need the HLLC scheme (``FINITE VOLUME SCHEME : 5``) and the first hydrostatic reconstruction, because the kernels share their arrays on the GPU and only the flux kernel of that scheme exists. Every other run computes on the processor as before.

To compute a case on the GPU:

#. Install TELEMAC with the installer of aXqua on a computer with an NVIDIA or AMD graphics card and its compiler: the installation enters the environment script of the build for the GPU in the profile of the computer as ``telemac_gpu``. For a TELEMAC built otherwise, bind its script there by hand (:doc:`../installation/plugin-setup`), or set ``telemac.gpu_pysource`` or the environment variable ``AXQUA_TELEMAC_GPU_PYSOURCE``.
#. Set ``telemac.device: gpu`` and ``hydrodynamics.finite_volumes: true`` in the case.

Every TELEMAC run of the case then uses the installation for the GPU. A run of TELEMAC-2D in finite volumes with the HLLC scheme computes on one process with the kernels on the GPU, whatever number of processes the job or the profile names. Every other run (finite elements, TELEMAC-3D, the hydrology mode with its second hydrostatic reconstruction) keeps the processes of the job and computes on the processor cores of the same installation. The calibration with HydroBayesCal receives the same installation and the same number of processes. Jobs that compute on the GPU take turns, because two runs on one GPU share its memory.

Measured on a laptop with an NVIDIA RTX 3060 Laptop GPU and 8 processor cores:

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

The results of the GPU equal those of a run on one processor core: after 625 s of the Isar example with k-epsilon, the GPU and the processor of the same installation differ by 4e-7 m/s on average (root mean square), and the GPU and the installation for the processor, which is built with another compiler, by 5e-5 m/s. A run on 8 processes differs from a run on one process in any case, by 5 mm/s on average and up to 0.2 m/s at a few nodes on this example while the reach fills, because the finite volumes of TELEMAC treat the edges between the parts of the mesh slightly differently. After the 6000 s of a steady run, the run on the GPU (one process) and the run on 8 processes differ by 0.07 m/s on average at the calibration verticals of the example, as much as finite volumes and finite elements, and the run on the GPU had not yet balanced inflow and outflow to 0.1 %. Calibrate and validate a case with the same device and the same number of processes, and give a run on the GPU a longer duration. On a mesh of this size the GPU on one process is somewhat faster than all cores of the laptop together. The gain grows with the number of nodes and with the share of the time step that runs on the GPU.

The GPU kernels are not yet available as a tested feature: they have been checked on one NVIDIA GPU, and for AMD GPUs only the compilation has been checked, because no AMD GPU was at hand.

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

TELEMAC has carried one Green-Ampt model since release 8.4 (``RAINFALL-RUNOFF MODEL : 3``, the integral form of Travert et al., 2022; first implemented by Broich et al., 2022), with two shortcomings for a rain event: the rain intensity is a constant in the source code, and water standing on the ground after the rain no longer infiltrates. aXqua therefore generates its own infiltration routine (``user_fortran/runoff_greenampt.f``) with TELEMAC's interface, which TELEMAC compiles with the case:

* **Three solutions of the Green-Ampt equation** (``hydrology.green_ampt``): ``sadeghi`` (default), after de Vos et al. (2024), with the explicit solution of Sadeghi et al. (2024) after ponding; ``exact``, the implicit Green-Ampt equation solved exactly; and ``travert``, TELEMAC's own. Under constant rain the default infiltrates 1.4 to 4 % less than the exact solution.
* **Rain and evaporation from a time series** (a file of the case), not a constant.
* **Infiltration of ponded water** after the rain, as long as water stands on the ground.
* **Soil properties per node**: the saturated hydraulic conductivity, the suction at the wetting front times the deficit of water content, and the deficit itself are stored as variables of the geometry file, so every soil zone has its own.
* **A correction for TELEMAC's sub-iterations.** TELEMAC calls the source routine once per sub-iteration of a time step. The routine computes the infiltration from the state at the start of the step and books it once, when the step changes, so that the infiltration is not counted several times.
* **A water balance** of rain, infiltration and evaporation in the listing, which aXqua compares with TELEMAC's own final balance.

The routine and the Python reference of aXqua agree to four digits on a closed flat basin, with finite elements and finite volumes and on four processes.

.. _engines-openfoam:

OpenFOAM
--------

The OpenFOAM model of aXqua is a three-dimensional model of the water and the air above it (``interFoam``, volume of fluid), built from the same geodata as the TELEMAC model and started from its steady result (:ref:`warm-up-concept`, :ref:`help-hydraulics-openfoam`).

.. _engines-openfoam-mesh:

A mesh that follows the riverbed
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

A riverbed is a surface with one height at every point in plan. aXqua therefore writes the OpenFOAM mesh itself instead of cutting it out of a block with snappyHexMesh: columns of hexahedral cells stand on a regular grid in plan, rotated onto the axis of the reach, and their layers follow the bed and the water surface of the TELEMAC result. The bottom face of the lowest cell is the terrain, not a staircase, and neighboring columns share their corners exactly. The top of the mesh (the lid) lies a margin above the 2D water surface, so that most of the air above the river is never meshed.

.. _engines-openfoam-boundaries:

Inflow and outflow boundaries
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The inflow and outflow patches come from the same layer of liquid boundaries as the boundaries of TELEMAC, one patch per line, so the 2D and the 3D model take water in and out at the same places, and each inflow line carries its own discharge.

* **Inflow.** The discharge enters as a mass flow of water (``flowRateInletVelocity``), and the water height at the inflow (``variableHeightFlowRate``) is a result of the run, not a second prescribed value, because a discharge and a depth together over-determine the inflow. The earlier boundary condition ``variableHeightFlowRateInletVelocity`` let in less water than prescribed where the inflow section was only partly wet.
* **Outflow at a water level.** The downstream water level of the case becomes a hydrostatic pressure profile below that level and air at rest above it, the analogue of a prescribed elevation in TELEMAC. Above that level plus a margin (``openfoam.outlet_air_margin``, 0.25 m), the outflow faces are walls: an outlet that is open over its whole height lets an air current of several cubic meters per second loop through the model.
* **Outflow on a stage-discharge curve** (``openfoam.outflow_boundary: rating-curve``). The boundary condition of the German Federal Waterways Engineering and Research Institute (BAW, Thorenz, 2024) adjusts the water level at the outlet to the discharge that leaves the model, from a table of discharges and levels. aXqua writes that table from the rating curve of the case and extends it from 0.1 to 3 times the discharge, because the boundary condition does not extrapolate. The OpenFOAM installation of aXqua compiles the library of the BAW.

.. _engines-openfoam-rigid-lid:

The rigid lid
~~~~~~~~~~~~~

With ``openfoam.mode: rigid-lid``, the lid of the mesh is placed on the 2D water surface as a wall the water slides along. The model then contains water only, and ``interFoam`` runs as a single-phase model with gravity. On the Isar example, 300 s of flow take 832 time steps and 91 s on one core with cells five times the 2D channel size, against about 97,600 time steps in the two-phase model with 0.5 m cells. The water surface can no longer move, so the rigid lid cannot show a hydraulic jump, a standing wave or the superelevation in a bend. It is the way to a trustworthy two-phase run and the mesh of the fine sediment model, not a substitute for the free surface.

.. _engines-openfoam-sediment:

Fine sediment with Olsen's solver
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The sediment transport of the OpenFOAM model is the solver ``sediDriftFoam2`` of Nils Reidar B. Olsen (`documentation <https://www.pvv.ntnu.no/~nilsol/sediDriftFoam/>`_): the steady flow of ``simpleFoam`` and the concentration of one grain size, settling with its fall velocity and picked up from the bed (:ref:`help-morphodynamics-openfoam`). aXqua uses it for **fine sediment over a bed that stays in place**: neither the bed nor the water surface moves. The solver's own moving mesh is not usable on a natural reach, because it lowers a bed point until the water is ten bottom cells deep, spreads the points of every vertical evenly after each bed change, and treats the ends of the model like those of a laboratory flume. What aXqua changes or checks:

* **The rigid-lid mesh, checked against the solver's assumptions.** The solver checks nothing itself. aXqua verifies the patches of the bed and the surface, the columns of cells, and the neighbors of every bed face before the run.
* **A first cell center above every bed face.** The solver takes the logarithm of the height of the first cell center above the bed face. On a sloping or twisted bed face this height can be zero or negative, and the run then ends with a floating point error without any message (54 of 2721 bed faces of the Isar example). aXqua gives the bottom layer one thickness everywhere and makes it as thick as the worst bed face needs.
* **One roughness for the bed.** With the roughness of each zone, the residuals stopped decreasing; with one value, the same as in the shear stress on the grains, the run converges in about 400 iterations.
* **A steady concentration.** The concentration equation is solved as a steady equation in every iteration, instead of being marched in small time steps, which a moving bed needs and a fixed one does not.
* **A sediment budget that closes.** aXqua books settling and pick-up exactly as the solver does and closes the budget of inflow, outflow, settling and pick-up to 0.01 to 0.35 % on the example.
* **Pick-up as a choice** (``fine_sediment.pick_up``): ``off`` treats the bed as a sink for fines over gravel; ``suspended`` and ``bedload`` assume a bed made of the fine sediment itself.

.. _engines-openfoam-gpu:

interFoam on the GPU
~~~~~~~~~~~~~~~~~~~~

OpenFOAM's GPU branch can run ``interFoam`` on an NVIDIA or AMD GPU (``openfoam.device: gpu``, the installation ``openfoam_gpu`` in the profile), with the library of the BAW and Olsen's solvers compiled for it. This is not yet available as a tested feature: it has not been run on a GPU yet.

References
~~~~~~~~~~

* Audusse, E., Bristeau, M.-O., Perthame, B. and Sainte-Marie, J. (2011). A multilayer Saint-Venant system with mass exchanges for shallow water flows. Derivation and numerical validation. ESAIM: Mathematical Modelling and Numerical Analysis, 45(1), 169-200.
* Broich, K., Obermaier, T., Alcamo, L. and Disse, M. (2022). TELEMAC as a hydrodynamic rainfall-runoff model: New extension using the Green-Ampt-infiltration. Proceedings of the XXVIIIth TELEMAC User Conference, Paris-Saclay, 143-145. https://hdl.handle.net/20.500.11970/110848
* Chen, G. and Noelle, S. (2017). A new hydrostatic reconstruction scheme based on subcell reconstructions. SIAM Journal on Numerical Analysis, 55(2), 758-784.
* De Vos, L. F., Broich, K., Wirthensohn, M. and Rüther, N. (2024). Revised implementation of the Green-Ampt infiltration method in TELEMAC-2D. Proceedings of the XXXth TELEMAC User Conference, Chambéry. https://hdl.handle.net/20.500.11970/114347
* Thorenz, C. (2024). Boundary conditions for hydraulic structures modelling with OpenFOAM. 10th International Symposium on Hydraulic Structures, Zurich. https://doi.org/10.3929/ethz-b-000675949

The full references of Travert et al. (2022) and Sadeghi et al. (2024) are in :ref:`help-hydrology`.
