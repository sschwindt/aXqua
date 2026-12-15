.. _simulation-engines:

Simulation Engines
==================

aXqua computes with two simulation engines: TELEMAC for depth-averaged (2D) and three-dimensional (3D) shallow-water models, and OpenFOAM for three-dimensional models with a free water surface. Neither engine covers everything a river or catchment study needs as it is distributed. This section explains the numerical methods that aXqua selects in each engine, what aXqua adds to each engine or changes in it, why, and which setting controls it. The section :doc:`../usage/index` describes how a model is run; this one explains what happens inside it.

Most changes are made through the input files that aXqua writes for an unchanged engine, for example the Fortran routines that aXqua generates for TELEMAC. A few need a patched engine, which the installation wizards of aXqua install by default (:doc:`../installation/simulation-software`):

* :doc:`telemac`: finite elements and finite volumes in TELEMAC-2D, the finite-volume scheme in detail, 2D and 3D, the finite volumes (FV) extensions (the patched TELEMAC, every turbulence model, wall friction, multilayer finite volumes for TELEMAC-3D, and finite volumes on graphics processing units, GPUs), and the hydrology / Green-Ampt extensions.
* :doc:`openfoam`: the mesh that follows the riverbed, the inflow and outflow boundaries with the BAW stage-discharge outflow, the rigid lid, the sediment solvers of Nils Reidar B. Olsen, the supported releases of OpenFOAM, and OpenFOAM on GPUs.

.. toctree::
   :maxdepth: 2
   :hidden:

   telemac
   openfoam
