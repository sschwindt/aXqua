.. _help-mesh-convergence:

Mesh convergence
================

Every numerical result depends to some degree on the mesh on which it was computed. A mesh convergence study measures this dependence: it repeats the same simulation on meshes of different resolution and compares the results. The study answers two questions. How large is the uncertainty of the results that stems from the mesh? And which is the coarsest, and therefore fastest, mesh that is accurate enough?

.. admonition:: Watch the mesh convergence study on YouTube
   :class: tip dropdown

   .. raw:: html

      <div class="video-embed">
        <iframe
          src="https://www.youtube.com/embed/5v8pTF9U4uM"
          title="aXqua Mesh Convergence: How Much Does the Cell Size Matter?"
          loading="lazy"
          allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share"
          referrerpolicy="strict-origin-when-cross-origin"
          allowfullscreen>
        </iframe>
      </div>

   `Open the tutorial on YouTube <https://youtu.be/5v8pTF9U4uM>`_.

Run the study after the first TELEMAC dry run has shown that the model works (:ref:`hydraulics-dry-runs`), and before the calibration.

.. _mesh-study-setup:

Mesh study setup
----------------

The study follows the procedure of Celik et al. (2008). It uses a sequence of four meshes. Between two successive meshes, all edge lengths differ by the **refinement ratio** of 1.3, which is the smallest ratio that Celik et al. (2008) recommend. Smaller ratios produce meshes that are so similar that their differences disappear in the numerical noise.

.. list-table::
   :header-rows: 1
   :widths: 30 30 40

   * - Mesh
     - Edge lengths
     - Role
   * - coarse
     - 1.3 times the case values
     - shows the trend
   * - baseline
     - the values of the case
     - the mesh of the case
   * - fine
     - case values divided by 1.3
     - used for the convergence criterion
   * - finest
     - case values divided by 1.69
     - used for the convergence criterion

Each mesh is run at the constant discharge of the case until the flow is steady. All runs start with a pre-wetted channel, to save the time for filling the reach (:ref:`case-initialization`). aXqua then reads the water depth and the flow velocity at fixed points and compares them between the meshes. A steady discharge does not make every part of the flow steady: eddies can form behind bars, and below the inflow the flow can oscillate because each mesh spreads the discharge over other boundary nodes. aXqua therefore takes the mean of each value over the second half of each run and reports how much it fluctuates in time. A change between two meshes that is not larger than this fluctuation cannot be settled by a finer mesh. The runs have to be long enough to be compared at all. The report states for each mesh how much of the inflow still filled or drained the reach over the last third of its run. Where this is more than 1 % (a fifth of the tolerance), the study is not converged whatever the meshes say: it starts no finer mesh and asks for a longer run (``hydrodynamics.duration``, or ``openfoam.end_time`` for OpenFOAM). For a lake or a reservoir that starts from a level water surface, the report also states by how much a run of twice the length would change the flow, and the limit for this is the tolerance of the study. After a longer duration is set, *Submit* computes only the meshes again whose runs were too short. The study needs no measurements: without them, the points are 40 positions along the channel centerline. When the case has measurement layers (:ref:`calibration-ground-truth`), their positions are used instead, because that is where the calibration will compare the model with the river; the measured values play no role in the study. No point lies close to the inflow or the outflow line, because the flow there reflects how each mesh prescribes the boundary rather than the river, and a model is never evaluated close to its boundaries. The points keep four flow adaptation lengths :math:`h/(2 c_f)` (Struiksma et al. 1985) from both lines, where :math:`h` is the water depth of the case and :math:`c_f = (\kappa / \ln(12 h / k_s))^2` the friction coefficient of the channel bed. On a 0.9 m deep gravel-bed reach with :math:`k_s` = 0.155 m, this is 190 m; there, the inflow changed the velocity from mesh to mesh by up to 0.75 m/s 15 m below the inflow line, and the effect faded within 150 to 200 m. On a short reach, the distance is limited to a quarter of the centerline. Measurement positions less than 15 mesh nodes from an inflow or outflow line are left out with a warning, as in the calibration (:ref:`calibration-ground-truth`); when this leaves fewer than three, the study uses the centerline. The verdict depends on where the points are: points in shallow water near bars and wet edges change more under refinement than points in the main channel.

The following options can be changed:

.. list-table::
   :header-rows: 1
   :widths: 26 14 60

   * - Option
     - Default
     - Meaning
   * - ``tolerance``
     - 0.05
     - Accepted uncertainty of the results due to the mesh (5 %).
   * - ``refinement_ratio``
     - 1.3
     - Ratio of the edge lengths of two successive meshes.
   * - ``n_coarser``, ``n_finer``
     - 1, 2
     - Number of meshes coarser and finer than the baseline.
   * - ``auto_extend``
     - off
     - Add finer meshes automatically until the criterion is met.
   * - ``ncsize``
     - from the case
     - Number of processor cores.

**Turbulence model.** The automatic selection of the turbulence model depends on the cell size (:ref:`preprocessing-telemac-choices`). To keep the meshes comparable, the study uses the turbulence model of the baseline mesh on all meshes. With the k-epsilon model, which aXqua selects where the cells are larger than the water depth, the eddy viscosity does not depend on the cell size, so that the differences between the meshes stem from the mesh alone. The report indicates for each mesh whether its cells are fine enough for the Smagorinsky model of large eddy simulation, which aXqua would select there. Its eddy viscosity scales with the cell size, so that its results change with every refinement by design. If the recommended mesh falls into another range than the baseline, set ``hydrodynamics.turbulence_model`` to the model named in the report and repeat the study.

**Lower limit of the cell size.** A mesh cannot be refined without limit. When the cells become smaller than the roughness length :math:`k_s` of the bed, the mesh starts to resolve individual roughness elements whose effect is already contained in the roughness coefficient. The report marks such meshes.

.. _mesh-study-catchment:

**A catchment in the hydrology mode.** A storm has no steady state, so a case in the :ref:`hydrology mode <help-hydrology>` runs its hydrology run on every mesh instead: the same rain, soil and run length, without pre-wetting. The meshes are compared on three quantities: the runoff volume through each outflow line of the liquid-boundary layer over the whole run, the peak discharge through each outflow line at the listing printouts (every minute of simulated time on every mesh), and the highest water depth over all printouts at 20 points on the runoff paths of the case's own hydrology run (nodes where the water was at least 2 cm deep at some time), at least 15 mesh nodes from a liquid line. The study therefore needs the hydrology run of the case first. TELEMAC numbers its boundaries from the south-westernmost node of the outline, which may lie on another stretch of it on another mesh, so each boundary of a mesh counts for the outflow line of the layer nearest to it. The workbook lists the runoff of each line on the sheet *values at the lines*. A case with :ref:`sediment transport <hydrology-sediment>` keeps it in every run of the study, and the meshes are then compared on two more quantities: the soil erosion, which is the mass eroded into suspension over the run, and the sediment yield, which is the mass that left the catchment in suspension and as bed load. Erosion depends on the bed shear stress and therefore more strongly on the mesh than the runoff, so it often decides which cell size is needed. The turbulence model, the roughness length and the share of water that still fills the reach play no role for a catchment. The mesh of the hydrology mode is isotropic, and the study scales all of its edge lengths, including the ``Max Edge Length (m)`` of the mesh zones, by the refinement ratio.

The study of the example field (5.6 ha, a storm of 42 mm in 7 hours, :ref:`Example cases <help-example-case>`) shows why both have to be compared:

.. list-table::
   :header-rows: 1
   :widths: 40 15 15 15 15

   * - Edge length of the cells
     - 2.6 m
     - 2.0 m
     - 1.54 m
     - 1.18 m
   * - Triangles
     - 19,406
     - 32,576
     - 54,955
     - 92,574
   * - Runoff volume [m³]
     - 1,479
     - 1,478
     - 1,478
     - 1,476
   * - Peak discharge [m³/s]
     - 0.123
     - 0.123
     - 0.123
     - 0.123
   * - Soil erosion [kg]
     - 234
     - 400
     - 138
     - 449
   * - Sediment yield [kg]
     - 52
     - 90
     - 57
     - 103
   * - Computing time on 8 processor cores [min]
     - 12
     - 27
     - 70
     - 173

For the runoff, the coarsest mesh would do: the volume through a single outflow line changes by 4 % at most from one mesh to the next. The sediment yield has not settled on any of the meshes and does not even change in one direction. The reason is the soil of the example, which hardly erodes: the part of the shear stress that acts on the grains exceeds the critical shear stress on less than 1 % of the field, where the water collects in a few flow paths and at the edges. On each mesh, the water takes a slightly different way through the furrows, and this decides whether a path erodes. A finer mesh does not remedy this, because the terrain model with its cells of 1 m does not show the furrows more precisely. Such a result says that the model can locate where soil may erode, but that its sediment mass is uncertain by a factor of two, whatever the mesh. Measure the sediment yield then, and calibrate the soil with it (:ref:`calibration of the sediment <hydrology-calibration-sediment>`).

.. _mesh-study-run:

Run mesh convergence study
--------------------------

In the plugin, go to the tab *Simulations*, sub-tab *Mesh convergence*, select the simulation program (*TELEMAC* or *OpenFOAM*), set the options and click *Submit*. In a terminal:

.. code-block:: text

   axqua submit <case-file> --kind mesh-convergence
   axqua submit <case-file> --kind mesh-convergence --option tolerance=0.05 --option auto_extend=true
   axqua submit <case-file> --kind openfoam-mesh-convergence

.. figure:: ../img/gui-mesh-convergence.png
   :alt: The sub-tab Mesh convergence of the plugin
   :width: 70%

   The sub-tab *Mesh convergence* of the tab *Simulations*. (1) The simulation program whose mesh is studied, TELEMAC or OpenFOAM. (2) The options of the study. (3) *Submit* starts the study as a job. (4) *Load results* adds the results to the map.

Plan sufficient time and disk space:

* **Time.** Each mesh requires its own preprocessing and its own simulation. With every refinement step, the number of cells grows and the time step shrinks, so that the computing time roughly doubles from one mesh to the next finer one. The finest mesh dominates the total time. A study typically takes several times as long as the dry run of the case.
* **Disk space.** Each mesh has its own folder with its model and its results. For fine meshes, a single result file can reach several hundred megabytes.

**With OpenFOAM.** The study of the OpenFOAM model refines the plan spacing of its lattice (``openfoam.cell_size``, or the spacing that ``openfoam.cell_size_factor`` derives from the TELEMAC mesh) with the same refinement ratio of 1.3, one coarser and two finer than the baseline, and keeps the number of vertical layers. Each mesh is built from the same steady 2D TELEMAC result (the warm-up, :ref:`warm-up-concept`) and run to ``openfoam.end_time``. The water depth and the depth-averaged velocity of each column are compared at the same points as in the TELEMAC study, so that the grid convergence index of both models means the same. Where the model is a part of the reach, the points lie in this part (:ref:`a part of the reach <preprocessing-openfoam-part>`). The checks of the TELEMAC turbulence model and of the bed roughness do not apply to the OpenFOAM meshes and are not made. Each mesh of a three-dimensional model is expensive: the finest of the four meshes has about 2.9 times as many columns as the baseline, and its time step is about 1.7 times shorter. The study writes into ``axqua-case/postprocessing/openfoam-mesh-convergence/``.

**Vertical convergence with TELEMAC-3D.** A 3D model uses the horizontal mesh of the 2D model unless the case sets ``mesh.size_scale_3d`` (*Factor on all edge lengths in 3D* on the page *Mesh configuration* of the case settings). A 3D run costs much more per horizontal cell than a 2D run, because of the vertical dimension and a time step that the layer thickness limits, so the 3D model often gets a coarser mesh than the 2D model, for example the second-finest mesh of the study above where the 2D model uses the finest. aXqua then builds this mesh in ``axqua-case/simulation-3d/`` and interpolates the steady 2D result of the case onto it, which the 3D runs start from; the build, the runs and the study of the 3D model all use it. The box *Vertical convergence* of the same sub-tab (``axqua submit <case-file> --kind vertical-convergence``) examines the number of vertical levels on that mesh. It needs the steady 2D result, from whose median wetted depth it sizes the layers, and runs the non-hydrostatic 3D model with three or four different numbers of levels, each from a uniform depth until the reach has drained to steady flow. The 3D flow does not become fully steady near bars and wet edges, so aXqua compares the mean over the second half of each run and reports how much the values at the points fluctuate in time. A change between two numbers of levels that is not larger than this fluctuation cannot be settled by more levels. TELEMAC-3D computes the bed friction from the velocity in the lowest layer, so each refinement also changes the bed friction, and layers thinner than the roughness height :math:`k_s` lie inside the roughness. The study writes into ``axqua-case/postprocessing/vertical-convergence/``, with the same workbook, figure and text report as the horizontal study. It is expensive: the time step shrinks with the layer thickness, and on a 0.9 m deep reach with 47,000 nodes the run with seven levels took 9 hours on 16 cores.

The study can be interrupted. When it is started again, the meshes that are already complete are reused. This holds only for a mesh that was run with the same inputs as the case has now, such as the discharge, the terrain and the roughness, or the rain and the soil of a catchment. The other meshes are run again, and the log names the inputs that have changed. A study from before aXqua 1.9.0 did not record its inputs. Its meshes are reused with a warning: if an input has changed since, delete the folders of these meshes. If a refined mesh cannot be created or its simulation fails, the study ends and reports the meshes that were completed. This marks the practical limit of refinement for the case. If this happens with the mesh that is coarser than that of the case, the study goes on without it. The report names every mesh that was left out and the reason, and it needs at least three completed meshes.

.. _mesh-study-report:

Study report
------------

The study writes its results into the folder ``axqua-case/postprocessing/mesh-convergence/``. The central file is the workbook ``mesh-convergence.xlsx``, and ``mesh-convergence.txt`` contains the same report as text. The sheet *values at the points* of the workbook lists the water depth and the flow velocity at every measurement point on every mesh, and the figure ``mesh-convergence.png`` draws them: the value at each point, the mean over all points against the cell size, and the change from one mesh to the next against the tolerance. The mean can change little while single points change a lot, so look at both. The script ``mesh_convergence_study.py`` of a case folder runs the same study and writes into ``axqua-case/mesh-convergence/`` instead. The file ``README.md`` in the same folder explains all other files.

The workbook lists for each mesh the number of cells, the computing time and the following quantities:

* the **relative change** of water depth and flow velocity compared with the next coarser mesh;
* the **grid convergence index** (GCI) of the finest three meshes. The GCI estimates, in percent, how far the result of a mesh is from the result of an infinitely fine mesh. It is the measure of the uncertainty that stems from the mesh;
* the checks of the turbulence model and of the lower limit of the cell size described above.

The study is passed when the GCI of the finest meshes is below the tolerance. The default tolerance of 5 % corresponds to common engineering accuracy (Celik et al. 2008). The GCI is only meaningful when the results approach a limit regularly with refinement. aXqua verifies this condition. If it is not met, the relative change between the two finest meshes is used as the criterion instead, and the report says so.

**Recommended cell size.** The report recommends the coarsest mesh whose results lie within the tolerance, and states how much faster this mesh is than the finest one. To adopt it, set ``mesh.size_scale`` in the case file to the ratio of the recommended and the baseline edge length, which scales the edge lengths of all mesh zones, and repeat the preprocessing.

**Interpretation.** The purpose of the study is not to find a mesh on which the results no longer change. Such mesh independence is practically not attainable for a model of a natural water body. Each refinement resolves more detail of the terrain, shifts the edge of the water and changes the conditions under which the turbulence model is valid, so that the results keep changing slightly. The purpose is to select a mesh whose remaining uncertainty is known and small in comparison with the uncertainty of the field measurements, at a computing time that the subsequent calibration with its many simulations can afford.

Keep the selected mesh for all following steps. The calibration compensates a part of the mesh error through the calibrated parameters. Parameters that were calibrated on one mesh are therefore not valid on another one.

Reference
~~~~~~~~~

Celik, I. B., Ghia, U., Roache, P. J., Freitas, C. J., Coleman, H., and Raad, P. E. (2008). "Procedure for estimation and reporting of uncertainty due to discretization in CFD applications." *ASME Journal of Fluids Engineering*, 130(7), 078001.

Struiksma, N., Olesen, K. W., Flokstra, C., and De Vriend, H. J. (1985). "Bed deformation in curved alluvial channels." *Journal of Hydraulic Research*, 23(1), 57-79.
