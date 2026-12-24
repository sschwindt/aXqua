# aXqua's changes to TELEMAC

`axqua-fv-v9.1.2.patch` changes TELEMAC v9.1.2 (https://gitlab.pam-retd.fr/otm/telemac-mascaret, tag `v9.1.2`) for aXqua:

- finite volumes of TELEMAC-2D with every turbulence model (constant viscosity, Elder, k-epsilon, Smagorinsky, mixing length, Spalart-Allmaras), with five k-epsilon commits of TELEMAC's main branch backported;
- wall friction (`LAW OF FRICTION ON LATERAL BOUNDARIES`) in the finite volumes of TELEMAC-2D, which every TELEMAC release refuses;
- the finite-volume kernels of TELEMAC-2D on the GPU (`sources/telemac2d/fv_gpu.f`, OpenMP offload, NVIDIA and AMD) and the build of TELEMAC with nvfortran and amdflang;
- TBORD of TELEMAC-3D taking the speed at the wall node, so that parallel runs equal sequential ones.
- FLUX_TRAC of TELEMAC-2D adding the limiter term of the second node of a subdomain interface edge once, not twice (parallel runs of the finite volumes with tracers, k and epsilon).

The header of the patch names the commits it was made from. `axqua install telemac` hands this file to the TELEMAC installer of the repository `Ecohydraulics/numerical-software-installers` (option `--fv-patch`), which carries the same file in its folder `telemac-axqua`; TELEMAC built in Windows itself applies it after the download of the sources. `--stock` installs TELEMAC as released.

`axqua-sediment-v9.1.2.patch` is a change of its own, independent of the one above (either fits without the other, in any order) and of the installer scripts:

- erosion and settling of GAIA's suspended classes in the finite volumes of TELEMAC-2D in implicit form (`INIT_TRAC`, new routine `AXQ_SETTLING_FV`): as released, a class that settles through more than the water depth in one time step makes the concentration negative and growing;
- the bed receives what the water loses (`FV_BALANCE`).

`axqua install telemac` applies it in a step of its own (`axqua.install.telemac_source`), before the scripts compile TELEMAC. It is written by `scripts/build_telemac_sediment_patch.py` from `axqua.solvers.telemac.gaia_coupling`, never by hand: aXqua inserts the same lines into the folder of a case whose TELEMAC was compiled without them.

TELEMAC is free software under the GNU General Public License, version 3 (GPL-3.0); these patches are changes to TELEMAC and are distributed under the same license. aXqua neither imports nor links TELEMAC: it runs the programs built from it as separate programs.
