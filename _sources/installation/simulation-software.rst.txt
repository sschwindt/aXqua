Simulation Software
===================

aXqua prepares and starts simulations, but the numerical codes are separate software that must be installed additionally. The plugin has one *Setup Wizard* for TELEMAC and one for OpenFOAM, which either enters an existing installation in the profile of the computer or installs the program. Set up TELEMAC first. OpenFOAM (including postprocessors) is optional and builds on TELEMAC.

.. note::
   On Windows, QGIS, the plugin and the aXqua program run in Windows. TELEMAC can run in one of two ways: inside the Windows Subsystem for Linux (WSL 2), described in this note, or as a Windows program built in your user folder, which needs no administrator and no WSL, in parallel or on one processor core (:ref:`TELEMAC built on Windows <setup-telemac-windows-native>`). OpenFOAM runs inside WSL only.

   An administrator of the computer sets up WSL once: ``wsl --install -d Ubuntu-24.04`` in a terminal with administrator rights, then a restart; then open *Ubuntu* from the Start menu and create a Linux user. Nothing after this step needs an administrator:

   * The *Setup Wizard* installs TELEMAC and OpenFOAM into the default distribution, into a folder of the Linux file system (a build in a Windows folder such as ``/mnt/c/...`` is slower by an order of magnitude). Missing system packages are installed as the root of the distribution, which needs no password and no administrator of Windows. At its end, the wizard enters the installation in the profile of the computer as an installation in WSL.
   * To use an existing installation, open *Linux* in the file dialog of *Select existing config file* (the folder ``\\wsl.localhost``), then the distribution, and select the environment script there.
   * ParaView and VisIt are Windows programs on Windows: install them from their websites (the ZIP of ParaView needs no administrator) and enter them in the profile.
   * The Bayesian calibration with HydroBayesCal is not yet available on Windows with TELEMAC inside WSL; building, running and validating a case are.

   This route has been tested with a stand-in for WSL only, not yet on a real Windows installation with WSL.

Installation wizards (short version)
------------------------------------

The wizards are opened on the *Configuration* tab, in the box *Simulation & postprocessing software* showing the operating system that the aXqua *Check* button detected. TELEMAC and OpenFOAM each have the button *Setup Wizard...*, ParaView and VisIt the button *Install ParaView and VisIt...* (:ref:`help-postprocessors`), and the compiler that TELEMAC needs for a graphics card the button *Install Compiler for the GPU...* (:ref:`Compiler for the GPU <install-gpu-compiler>`).

.. note::
    If the aXqua program *Check* identified existing TELEMAC, OpenFOAM or postprocessor software installation, the box states for each program where it is installed or that it was not found.

The first tab of the *Setup Wizard*, *Setup*, asks how aXqua is to find the program:

* *Select existing config file* is the choice for a program that is installed on this computer already. *Next* opens the tab *Existing installation*, which states which file to select: the **environment script** of the installation, which sets all variables the program requires (TELEMAC: :ref:`existing TELEMAC <setup-existing-telemac>`; OpenFOAM: :ref:`existing OpenFOAM <setup-existing-openfoam>`). Select it with *Browse...*, and aXqua checks whether the installation is usable for aXqua. *Use this installation* enters the script and the installation folder in the profile (:ref:`plugin-profile`).
* **Install <software-name>** is the choice for a computer without the program. The button *Next* reads *Install <software-name>...* and opens the installation wizard.

The check of an existing installation loads the environment script once and looks for every part of the installation that aXqua uses. It answers with one of three verdicts, and lists each part as *found* (dark green) or *missing* (bold dark purple) with what it is needed for:

* *... was found and the installation is valid and complete.*
* *... was found and the installation is valid, but some aXqua modules will not work:* the program runs, and the list names the aXqua modules that lack a part, for example the morphodynamics without GAIA in TELEMAC, or the fine sediment simulation without Olsen's sediDriftFoam2 in OpenFOAM. Everything else works, and the installation can be entered in the profile.
* *This is not a usable installation of ...:* the script does not set up the program, or a part that every simulation needs is missing. *Use this installation* stays disabled.

The warnings and errors of the check are explained in :ref:`axqua-environment-module-missing` and :ref:`axqua-environment-solver-incomplete`. The *Check* button of the profile on the *Configuration* tab reports the same for the programs the profile names.

.. figure:: ../img/gui-setup-wizard.png
   :alt: The tab Existing installation of the Setup Wizard of OpenFOAM
   :width: 70%

   The tab *Existing installation* of the OpenFOAM *Setup Wizard*, for an OpenFOAM of another release and without the sediment solvers. (1) The tab *Setup* with the choice between an existing installation and installing the program. (2) Which file to select. (3) The selected environment script. (4) The verdict and the parts of the installation. (5) *Use this installation* enters it in the profile.

The installation wizard has three intuitive tabs in which users make choices according to their needs:

#. *Settings*: Installation folder and installer choices. Every folder and file is selected in a dialog, so nothing has to be typed. Details on software-specific settings are provided below on this page.
#. *Check*: aXqua examines the computer and lists the commands that it is about to run, expected duration, and everything that is not in order. An orange triangle marks a warning, with which the installation can be started. A dark red triangle marks an error. To proceed with the installation:
    * Do what the box under *REQUIRED USER ACTIONS in TERMINAL:* asks for.
    * Then click *Install* at the bottom left.
#. *Installation*: Run and show the current step and the end of the installation log. The installation is a process of its own: the wizard and QGIS can be closed while it runs. The *Configuration* tab reports that an installation is running, and the wizard shows it again when it is reopened.

The tabs can be visited in any order, and *Back* and *Next* at the bottom of the wizard walk through them. Changed settings are checked again when the *Check* tab is opened.

At the end, aXqua verifies that the installer produced the program, enters the program and its installation folder in the computer profile (:ref:`plugin-profile`), and starts it once. After a successful installation, the button *Cancel the installation* turns dark gray-green and reads *Installation complete*; a click closes the wizard. No further configuration is required.

In the box *Simulation & postprocessing software*, the path of a program that was found is written in dark green, and *Not found on this computer.* in bold dark purple. For a program that was found, the *Setup Wizard* fills in its environment script and selects *Select existing config file*. Choosing *Install <software-name>* for a program that is installed already first asks *Software already installed. Continue with re-installation?* *No* returns to the *Configuration* tab. *Yes* opens the wizard, whose *Settings* tab then starts with the setting *Existing installation*:

* *Remove the existing installation and install it again in its folder* deletes the earlier installation before the new one is built. aXqua removes only an installation that one of its installers made: the subfolder ``telemac-mascaret`` of TELEMAC, a folder of the OpenFOAM installer, or the VisIt folders of the postprocessors.
* *Continue in the existing folder* keeps what is downloaded and built and repeats the remaining steps. The OpenFOAM installer refuses to continue a folder that another version of it started; the *Check* tab says so before anything runs.
* *Install it again in a new folder* leaves the existing installation untouched.

For OpenFOAM, choosing another *OpenFOAM version* than that of the existing installation changes these choices, because the folder of an installation is named for its release. The new release is always installed into its own folder (``openfoam-sediment-v2606`` beside ``openfoam-sediment-v2406``). *Remove the existing installation (v2406) and install v2606 in its own folder* remains the default: it deletes the old installation first, so that the computer does not keep an installation that is no longer used. *Keep the existing installation (v2406) and install v2606 beside it* leaves both. Continuing is not possible for another release and cannot be selected. In a terminal, ``--reinstall replace --replaces <folder of the old installation>`` does the same as the default.

.. note::
    The wizards run installer scripts of the `installer repository <https://github.com/Ecohydraulics/numerical-software-installers>`_, in the version with which this version of aXqua was tested. The OpenFOAM installer of that repository is shipped with aXqua, together with the source code of Olsen's sediment solvers, so that installing OpenFOAM does not depend on the website where Nils Reidar Olsen publishes them (the repo was unreachable with the error HTTP 502 in October 2026). The scripts exist for Debian 12 and 13, Ubuntu 24.04 and Linux Mint 22, and those of OpenFOAM and the postprocessors also for Ubuntu 22.04 (:ref:`install-requirements`). A newer release of Debian, Ubuntu or Linux Mint, such as Debian 14 or Ubuntu 26.04, uses the scripts of the newest of these releases of its family, and the *Check* tab says so (:ref:`axqua-install-newer-system`). For another system that is built on one of these, select the base system under *Further settings* on the *Settings* tab.


.. _install-user-rights:

User rights
-----------

**System packages and administrator rights:** Compilers and numerical libraries are packages of the operating system. In an installation for *Me only* (the default), installing the missing ones is the only step that requires administrator rights; the complete list of what needs an administrator, on Linux and on Windows, and the package lists themselves are in :ref:`install-requirements`. The *Check* tab compares the packages of the installer with the computer, states how many are missing, and shows one ``apt-get`` command that installs only the missing ones, in a box below the heading *REQUIRED USER ACTIONS in TERMINAL:*, both in dark purple. Inside WSL, the command runs as the root of the distribution, which needs no password. The command can be run in two ways:

* *Run fixes* runs the command. On a desktop, the password dialog of the desktop asks for the password; otherwise a terminal window opens and asks for it. The password does not pass through the plugin. aXqua then checks the computer again and repeats the fixes as long as they make progress.
* *Copy the command* places the command in the clipboard, to be pasted into a terminal. On a computer that is managed by an institution, send the command to the administrator.

If the fixes do not solve the problem, for instance because the same packages remain missing, the button *Report issue* appears. It opens a window with a report of the computer, the command, and what the check found, in which your home folder is written as ``~``. The report can be read and changed before it is sent: *Open on GitHub* opens a new issue in the `issue tracker <https://github.com/sschwindt/aXqua/issues>`_ (a free GitHub account is required), *Send by e-mail* opens the mail program with the report (no account is required), and *Copy report* places it in the clipboard. A failed installation offers the same button on the *Installation* tab, with the end of the installation log in the report.

**For me only, or for all users:** The first setting of each wizard, *Install for*, decides who can use the program:

* *Me only* (the default) installs into a folder in your home folder: ``~/opt`` for TELEMAC, ``~/.local/openfoam-sediment-v2406`` (or ``-v2606``) for OpenFOAM, and ``~/.local/axqua-postprocessors`` for VisIt. The installation itself requires no administrator rights; only missing system packages do, as described above.
* *All users of this computer* installs into a folder below ``/opt``: ``/opt/telemac``, ``/opt/openfoam-sediment-v2406`` (or ``-v2606``), or ``/opt/axqua-postprocessors``. The build still runs under your user account, because the installers refuse to compile as the administrator. The password of an administrator is asked twice: before the build, to create the folder for you, and at its end, to hand the folder over to the administrator, readable for every user and writable for nobody else. The aXqua of every other user finds the programs in these folders without any entry in their profile. Changing the folder later, for example to add the example cases of TELEMAC, again requires an administrator.

On the desktop, the password dialog of the desktop asks for the password. In a terminal, ``axqua install start openfoam --for-all-users --foreground`` lets ``sudo`` ask for it; a detached installation without a desktop cannot ask and stops before it builds anything.

Click *Check again* afterwards. The installation itself runs with the rights of the ordinary user and writes into the installation folder only.

**From a terminal.** Each wizard corresponds to one command, ``axqua install``, which does the same without QGIS (:doc:`../automation/terminal-syntax`).


.. _install-telemac:

TELEMAC
-------

`TELEMAC <http://www.opentelemac.org/>`_ solves the depth-averaged (2D) and 3D flows, coupled with a large variety of modules for purposes like sediment transport (Gaia), water quality analysis (WAQTEL), wave propagation (ARTEMIS and TOMAWAC). Its sediment transport module GAIA is part of the same installation. The wizard installs TELEMAC v9.1.2, the bugfix release of v9.1.1, with which aXqua was developed and tested.

Click *Setup Wizard...* in the row of TELEMAC on the *Configuration* tab, and select *Install TELEMAC*. The installation wizard is available on Debian 12 and 13, Ubuntu 24.04 and Linux Mint 22 and their newer releases, and on Windows (:ref:`TELEMAC built on Windows <setup-telemac-windows-native>`). On Linux, its *Settings* tab has these settings besides *Install for*:

.. list-table::
   :header-rows: 1
   :widths: 26 74

   * - Setting
     - Meaning
   * - *Installation folder*
     - TELEMAC is installed in the subfolder ``telemac-mascaret`` of this folder. The default is the folder ``opt`` in the home folder. If the subfolder exists already, the installer keeps its source code and builds TELEMAC in it again.
   * - *TELEMAC version*
     - Leave the field empty for v9.1.2.
   * - *Example cases of TELEMAC*
     - TELEMAC is distributed with about 830 example cases. Their steering files are always installed with the source code. The setting selects how many of their large files are downloaded in addition. *Input files of examples only* (the default) downloads what a run of an example reads, which is mainly its mesh: about 360 files and 460 MB. *Everything* also downloads the reference results, with which TELEMAC validates itself, and the manuals: 1,500 files and 1.65 GB, which takes about one hour. *Steering files only* downloads none of the large example files. aXqua itself requires none of these files.
   * - *SALOME archive*
     - Optional. A downloaded archive of SALOME, which is then installed next to TELEMAC. aXqua uses `Gmsh <https://gmsh.info/>`_ (Geuzaine and Remacle 2009) and does not require SALOME, because it generates the mesh and the input files itself.
   * - *Build for the GPU*
     - *When a graphics card and its compiler are found* (the default) builds TELEMAC a second time for an NVIDIA or AMD graphics card, if the computer has one that can compute and a compiler for it, and otherwise says why not. *Yes* stops the installation when this build is not possible. *No* builds TELEMAC for the processor cores only.
   * - *NVIDIA HPC SDK* and *AMD amdflang*
     - Optional. The folder of the compiler for the graphics card, when it is not in one of the folders aXqua searches: ``~/opt/nvidia/hpc_sdk``, ``~/nvidia/hpc_sdk`` and ``/opt/nvidia/hpc_sdk`` for NVIDIA, ``~/opt/amd`` and ``/opt/rocm`` for AMD.
   * - *Install TELEMAC as released, without aXqua's changes*
     - Off by default. When ticked, TELEMAC is installed exactly as released: its finite volumes then accept only a constant turbulent viscosity and no wall friction, and there is no build for GPUs.

The installation downloads the source code of TELEMAC and compiles it for parallel computation with the system libraries MPI, MUMPS, METIS and MED. It requires about 2.5 GB of free space with the input files of the example cases and about 5 GB with everything. On a workstation with 32 processor cores, the installation with the default setting took 11 minutes, of which the input files of the example cases took 7 minutes.

The large files of the example cases are stored separately from the source code, and the download server delivers them one at a time when all of them are requested. For this reason, the default setting requests only the files that a run reads. aXqua determines these files from TELEMAC itself: the keyword dictionaries of TELEMAC state for every file whether a run reads or writes it. The missing files can be downloaded at any time afterwards: ``axqua install telemac-examples <folder>`` downloads the input files that are still missing, and ``git lfs pull`` in the folder ``telemac-mascaret`` downloads everything.

The result is the file ``telemac-mascaret/configs/pysource.<system>.sh`` in the installation folder. This file is the **environment script** of TELEMAC: it sets all variables that TELEMAC requires. The wizard enters it in the profile as the solver binding of TELEMAC (:ref:`solver-bindings`).

.. _install-telemac-axqua-changes:

**aXqua's changes to TELEMAC.** Before it compiles TELEMAC, the installation applies aXqua's changes to TELEMAC v9.1.2. They come with aXqua as two files under the GPL-3.0 license of TELEMAC, and both concern the finite volumes of TELEMAC-2D. With ``axqua-fv-v9.1.2.patch``, they run every turbulence model and wall friction, and they can compute on a graphics card (:ref:`simulation-engines`). With ``axqua-sediment-v9.1.2.patch``, suspended sediment stays stable in shallow water (:ref:`why this is needed <hydrology-sediment-coupling>`). aXqua applies the second file itself before the installer scripts start, so it does not depend on them. To add it to an installation that exists, install TELEMAC again into the same folder: the source code is kept, corrected and compiled again. This is optional, because aXqua otherwise corrects every simulation that needs it in the folder of the case. Another TELEMAC version is installed as released. **TELEMAC computes on the processor cores, in parallel, by default.** A new case computes with finite volumes (``hydrodynamics.finite_volumes: true``), and it computes on the graphics card only when it says ``telemac.device: gpu`` and a build for the graphics card exists. The wizard says the same on its *Check* tab.

.. _install-telemac-gpu:

**TELEMAC for the graphics card.** When the computer has an NVIDIA or AMD graphics card that can compute and a compiler for it, the installation builds TELEMAC a second time, after the build for the processor cores: with ``nvfortran`` of the NVIDIA HPC SDK for an NVIDIA card, or with AMD's ``amdflang`` for an AMD card. This build lies in ``telemac-mascaret/builds/<configuration>-gpu``, and its environment script ``telemac-mascaret/configs/pysource.<system>-gpu.sh`` is entered in the profile as ``telemac_gpu``. It took 5 minutes on a laptop with an NVIDIA RTX 3060 and 4 of its processor cores. If this build fails, the build for the processor cores is kept and the wizard reports the build for the graphics card as incomplete. Without a compiler, the *Check* tab says so and names the wizard *Compiler for the GPU*, which installs the compiler and then adds the build for the graphics card to the installation of TELEMAC. In a terminal, ``axqua install start telemac --gpu-only`` adds it to an installation that exists. The AMD compiler brings no MPI, so a build for an AMD card computes every run on one process; it has been compiled but not yet run on an AMD card.

.. _install-gpu-compiler:

**Compiler for the GPU.** The button *Install Compiler for the GPU...* on the *Configuration* tab opens a wizard that installs the compiler for the graphics card of the computer into a folder of your own. It first detects the graphics card:

* An **NVIDIA** card with NVIDIA's driver gets the NVIDIA HPC SDK 25.11: with a driver from version 580 on, the build with CUDA 13.0 (a download of 6.2 GB); with a driver from version 525 to 579, the build with several CUDA versions (14.6 GB).
* An **AMD** card with the ``amdgpu`` driver and its compute part ``/dev/kfd`` gets AMD's ``amdflang`` (drop 23.2.1, 2.4 GB) for the family of the card: gfx103X, gfx110X, gfx1150, gfx1151, gfx120X, gfx90a, gfx94X or gfx950. AMD calls this drop pre-production software.
* A card without a driver that can compute (for example NVIDIA's card with the open ``nouveau`` driver), an older NVIDIA driver, an AMD card of another family, an Intel graphics unit or no graphics card at all: the wizard says so and installs nothing. The driver of a graphics card is installed by an administrator; aXqua never installs or changes it.

Its *Settings* tab has two settings. *Installation folder* (default ``~/opt``) receives the compiler in its subfolder ``nvidia/hpc_sdk`` or ``amd``, for you alone; the wizard does not install for all users. *I accept the license of the compiler* must be ticked before anything is downloaded: NVIDIA's `license of the HPC SDK <https://docs.nvidia.com/hpc-sdk/eula/index.html>`_, or AMD's `notice on its drops of amdflang <https://repo.radeon.com/rocm/misc/flang/README.txt>`_. The wizard downloads the archive, checks it against its published MD5 sum, installs it (NVIDIA's own installer runs without questions) and removes the archive. The download and the installation need about 30 GB (NVIDIA) or 18 GB (AMD) of free space at once. When a compiler is found already, nothing is downloaded. Afterwards, a TELEMAC installed with aXqua's changes is built for the graphics card as well. In a terminal, the same installation is ``axqua install start gpu-compiler --accept-license``.

If the installation fails, the wizard shows the last lines of the installation log and the location of the complete log. After the cause is corrected, start the wizard again with the same folder. The installer continues with what is already downloaded.

A manual installation is described in the `TELEMAC installation tutorial <https://hydro-informatics.com/get-started/install-telemac-autoinstaller.html>`_.

.. _setup-existing-telemac:

**Use an existing installation of TELEMAC.** Click *Setup Wizard...* in the row of TELEMAC, select *Select existing config file* and click *Next*. Select the environment script of the installation, which is in the folder ``configs`` of TELEMAC and whose name starts with ``pysource.`` and ends with ``.sh``:

.. code-block:: text

   <installation folder>/telemac-mascaret/configs/pysource.<configuration>.sh

for example ``/opt/telemac/telemac-mascaret/configs/pysource.debian12.sh``. A TELEMAC installation has one such script per configuration of its build; select the one of the build you use. A file whose name contains ``template`` is an example and sets up nothing. The check looks for TELEMAC-2D, which every simulation needs, and for TELEMAC-3D (3D simulations and the vertical convergence study), GAIA (morphodynamics, also in the hydrology mode), parallel runs (``partel`` and an MPI launcher) and the Fortran compiler of the build (user Fortran, which the Green-Ampt infiltration of the hydrology mode and the gain-lose exchange compile). The same script can be entered by hand in the profile editor (:ref:`solver-bindings`).

.. _setup-telemac-windows-native:

**TELEMAC built on Windows, without WSL.** On a Windows computer where WSL cannot be set up, for example without administrator rights, the *Setup Wizard* compiles TELEMAC as a Windows program in your user folder. Nothing of this needs administrator rights. aXqua's changes to TELEMAC are applied here as well (:ref:`aXqua's changes to TELEMAC <install-telemac-axqua-changes>`); the build for the graphics card is made on Linux and inside WSL only. The default build (MPI) runs a simulation on several cores; the one-core build runs every simulation on one processor core. What was tested on Windows 11 without administrator rights:

* The wizard built TELEMAC v9.1.1 with TELEMAC-2D on one core in about 15 minutes, and a steady simulation of the Isar example case started on that build and was cancelled from the job list.
* A one-core build prepared by hand from the same version of the source code (a first direct download had failed) ran the steady simulation of the Isar example case to its end in 58 minutes.
* A parallel build prepared by hand with the commands that the wizard now runs for *parallel runs (MPI)* gave the same results on one and on four processes for TELEMAC's reference cases of TELEMAC-2D and TELEMAC-3D, and on one and two processes for TELEMAC-3D with GAIA. aXqua ran a short steady simulation of the Isar example case on it with four processes from a terminal.
* The *Setup Wizard* built TELEMAC-2D with GAIA for *parallel runs (MPI)* in 16 minutes, of which the download of the compilers took 4 minutes and the compilation 9 minutes. No dialog of the firewall or of a security program appeared. A steady simulation of the Isar example case started from QGIS with four processes took 23 minutes, against 58 minutes on one core, and its result holds the whole mesh. A second one, cancelled from QGIS, left no process of TELEMAC or MS-MPI behind.
* With *All modules, also TELEMAC-3D*, the parallel build compiled TELEMAC-3D in 12 minutes.

A 3D simulation through aXqua, the hydrology mode and the calibration with HydroBayesCal have not been tested on Windows yet.

Click *Setup Wizard...* in the row of TELEMAC on the *Configuration* tab, and select *Install TELEMAC*. When aXqua already knows a TELEMAC on this computer, it asks whether to install it again: answer *Yes*, and keep *Install it again in a new folder* on the *Settings* tab to leave the existing TELEMAC as it is. On Windows, the *Settings* tab then has the setting *Build TELEMAC*:

* *In Windows itself: parallel runs (MPI), no administrator* is the default on a computer without WSL. It also downloads MS-MPI 10.1.3 of Microsoft and METIS 5.1.0.3 into the installation folder, checks that they are the files aXqua was tested with, and compiles METIS. Nothing is installed in Windows itself and no service is registered. Before TELEMAC is compiled, MS-MPI runs a short test on two processes. If a firewall or security program asks about ``mpiexec`` or ``smpd``, allow them for private networks; if the test fails, use the one-core build.
* *In Windows itself: one processor core, no administrator* needs neither MS-MPI nor METIS.
* *Inside WSL: parallel runs; WSL must be set up by an administrator* is offered when WSL is set up, and is then the default (see the note at the top of this page).

Built in Windows itself, TELEMAC has these settings:

.. list-table::
   :header-rows: 1
   :widths: 26 74

   * - Setting
     - Meaning
   * - *Installation folder*
     - The default is ``opt\telemac`` in your user folder, and a new folder next to the existing one when TELEMAC is installed again. The source code and the build go into its subfolder ``telemac-mascaret``, the compilers into its subfolder ``telemac-build``, and for the parallel build MS-MPI and METIS into ``msmpi`` and ``metis``. The path must not contain spaces.
   * - *Modules*
     - *TELEMAC-2D with GAIA* (the default) is the build that was tested with aXqua on Windows. *All modules, also TELEMAC-3D* takes longer to compile; TELEMAC-3D ran TELEMAC's reference cases on Windows, but not yet a simulation of aXqua.
   * - *TELEMAC version*
     - Leave the field empty for v9.1.2.

In a new folder, the *Check* tab lists five steps for the one-core build and seven for the parallel build:

#. *Download the compilers (conda-forge)*: a conda environment with the GNU compilers for Windows (MinGW-w64), CMake, Make and Git, a download of several hundred MB. It is created with the conda of the installation that aXqua runs from, so for this route aXqua must be installed in a conda environment (Miniforge, Miniconda or Anaconda), as :doc:`qgis-plugin` describes.
#. *Download the source code of TELEMAC* with Git, without the large files of TELEMAC's own example cases.
#. Parallel build only: *Prepare MS-MPI* downloads MS-MPI, makes the files the GNU Fortran compiler needs of it, and runs the test on two processes.
#. Parallel build only: *Compile METIS*, the library that TELEMAC's program PARTEL uses to divide the mesh among the processes.
#. *Configure the build* with CMake and MinGW Makefiles, without MED and MUMPS, and without MPI for the one-core build.
#. *Compile TELEMAC*. TELEMAC-2D took 10 minutes with 8 processes on the test computer; all modules with MPI took 12 minutes. The number of processes that compile TELEMAC has nothing to do with the number of processes a simulation runs on.
#. *Write the environment script* ``telemac-mascaret\configs\pysource.win.bat`` (``pysource.win-mpi.bat`` for the parallel build). It only sets variables and changes nothing on the computer. aXqua then enters it in the profile, as at the end of every installation, unless *Enter the installation in the profile of this computer* is cleared (``--no-bind`` in a terminal). The *Configuration* tab then shows it in the row of TELEMAC.

The installation goes on when the wizard or QGIS is closed. After QGIS is opened again, the button in the row of TELEMAC reads *Show the installation...* and opens the wizard on its *Installation* tab. In a terminal, ``axqua install status telemac --tail 20`` shows the step and the last lines of the log. The log, ``install.log`` in ``%LOCALAPPDATA%\axqua\installs\<installation>``, gives the start and the duration of each step.

When the server of TELEMAC does not answer (it returned the error HTTP 504 on 9 November 2026), the installation stops at *Download the source code of TELEMAC*. The parallel build can also stop at *Prepare MS-MPI*, which downloads from the same server, when the source code was downloaded before. Start it again later with the same *Installation folder*. The plan then has fewer steps: the compilers are kept when their Fortran compiler is found in ``telemac-build``, so *Download the source code of TELEMAC* may be the first step; a source code that was downloaded completely is kept, and so are MS-MPI files that passed their check and a compiled METIS. A ``telemac-mascaret`` folder that holds other files than an incomplete download is not written into: move it aside or select another folder. In a terminal (the *Anaconda Prompt* or *Miniforge Prompt*), ``axqua install start telemac --native`` does the same as the wizard (add ``--one-core`` for the one-core build); give it the folder of the first attempt with ``--folder``.

aXqua runs the Python scripts of TELEMAC with the Python of the aXqua environment. The environment script is entered in the profile at the end of the installation unless that was cleared; the row of TELEMAC on the *Configuration* tab shows it, and so does ``axqua profile show --json`` in a terminal. The check of the profile (*Check* on the *Configuration* tab, ``axqua profile check --json``) lists findings only, not the script. For the one-core build, one finding is that parallel runs are not available. A job then runs on one core: a number of processes that comes from the case or the computer profile becomes 1, with a warning in the message bar of QGIS and at the top of the log of the job. A number above 1 that is asked for with the job (*MPI processes* in the plugin, ``--np`` in a terminal) is refused before the job starts, because TELEMAC would stop with the error *Parallel inconsistency*. With the parallel build, the number of processes is used as for any TELEMAC with MPI, and TELEMAC starts the processes with ``mpiexec``. Cancelling a job ends TELEMAC and every process it started. A TELEMAC built on Windows by hand is entered with *Select existing config file* and its ``configs\pysource.<configuration>.bat``.

.. _install-openfoam:

OpenFOAM
--------

`OpenFOAM <https://www.openfoam.com/>`_ enables a better resolution of flow in 3D, which is particularly important for the simulation of hydraulic structures such as weirs or vertical slot fishways. aXqua is designed to function with **OpenFOAM v2406** (the default) **or v2606** as distributed by OpenCFD (``openfoam.com``, :ref:`engines-openfoam-releases`), which are compatible with the sediment transport solvers **sediDriftFoam** (`Olsen et al. 2023 <https://doi.org/10.2166/hydro.2023.309>`_) and **sediDriftFoam2** (`Olsen 2025 <https://doi.org/10.2166/hydro.2025.059>`_). The releases of the OpenFOAM Foundation (``openfoam.org``) use different file formats and do not read the input files that aXqua writes.

.. important::

   Install TELEMAC also when OpenFOAM is the code of interest. aXqua starts every OpenFOAM simulation from the result of a short TELEMAC run, which is called the warm-up (:ref:`warm-up-concept`). Without it, OpenFOAM has to fill a dry riverbed with water on its own, which multiplies the computing time.

Click *Setup Wizard...* in the row of OpenFOAM on the *Configuration* tab, and select *Install OpenFOAM*. The installation wizard is available on Debian 12 and 13, Ubuntu 22.04, Ubuntu 24.04 and Linux Mint 22 and their newer releases, on computers with an x86-64 processor. It installs the following components into one folder:

* **OpenFOAM v2406 or v2606**, unless an installation of the selected release exists already (see the settings below).
* The sediment transport solvers **sediDriftFoam** (`Olsen et al. 2023 <https://doi.org/10.2166/hydro.2023.309>`_) and **sediDriftFoam2** (`Olsen 2025 <https://doi.org/10.2166/hydro.2025.059>`_), and a variant of the latter with a stage-discharge outflow, ``sediDriftFoam2Rating``, which the installer marks as not validated.
* The **stage-discharge outflow boundary** of the Federal Waterways Engineering and Research Institute (BAW) for the solver ``interFoam`` (`Thorenz 2024 <https://doi.org/10.3929/ethz-b-000675949>`_).
* The postprocessors **ParaView** and **VisIt** (:ref:`help-postprocessors`), unless they are deselected.

.. list-table::
   :header-rows: 1
   :widths: 26 74

   * - Setting
     - Meaning
   * - *Installation folder*
     - A folder that does not exist yet, or an empty one. The installer installs into a new folder or continues an installation of its own, and refuses any other folder. *Browse...* therefore selects the folder in which the installation folder is created: a selected folder that is not empty gets the new folder ``openfoam-sediment-v2406`` (or ``-v2606``) inside it, while an empty folder and an earlier installation of the wizard are used as they are. The folder dialog of Windows selects only folders that exist; a new folder can be typed into the field directly.
   * - *OpenFOAM version*
     - The release of OpenCFD: *v2406 (the release aXqua was measured with)*, the default, or *v2606 (the latest release)*. Olsen's solvers and the outflow boundary of the BAW are built against this release, and the installation folder and the existing OpenFOAM below follow the choice. The row is missing with an aXqua older than 1.8.1, which installs v2406. In a terminal: ``--openfoam-version v2606``. When OpenFOAM is installed again with another release, see *Existing installation* above.
   * - *Existing OpenFOAM*
     - *Use the OpenFOAM that is installed on this computer* builds the solvers on an existing installation of the selected release, which takes a few minutes. aXqua enters the installation that it found. Select the file ``etc/bashrc`` of another one with *Browse...*; it must be of the selected release. *Compile OpenFOAM from its source code (several hours)* is the choice for a computer without OpenFOAM. It requires about 20 GB of free space.
   * - *Use the GPU*
     - Whether OpenFOAM is also built for an NVIDIA graphics card. The wizard checks and installs nothing until this question is answered. *No* is the default: OpenFOAM computes on the processor cores. *Yes* also builds OpenFOAM's GPU branch with Olsen's solvers and the outflow boundary of the BAW into the folder ``gpu`` of the installation folder, which takes several hours more and about 25 GB (see below).
   * - *NVIDIA HPC SDK*
     - Shown with *Use the GPU: Yes*. The folder of the NVIDIA HPC SDK, which you install yourself into a folder of your own. aXqua installs nothing of NVIDIA, neither the SDK nor a driver of the graphics card.
   * - *Processes for compiling*
     - The number of processor cores used for compiling. Each process requires about 2 GB of memory.
   * - *Postprocessors*
     - *ParaView and VisIt* is the default and the recommended choice, because aXqua renders its predefined three-dimensional figures with VisIt. *ParaView only* leaves VisIt out, which saves a download of 600 MB. *None* installs neither program, for a computer on which both are installed already. A program that was left out can be installed at any time afterwards (:ref:`help-postprocessors`).
   * - *Download the example case of the sediment solver*
     - Adds the example case that is published with sediDriftFoam.
   * - *Run a short test at the end*
     - Runs ``interFoam`` for a few time steps with the outflow boundary of the BAW, which verifies that the compiled library can be loaded.

.. figure:: ../img/gui-install-wizard.png
   :alt: The Settings tab of the OpenFOAM installation wizard
   :width: 70%

   The *Settings* tab of the OpenFOAM wizard. (1) For whom the program is installed: for you alone, or for all users of the computer. (2) The installation folder. (3) The existing OpenFOAM on which the solvers are built, or the choice to compile it. (4) The selection of the postprocessors. (5) *Next* leads to the tab *Check*.

A packaged OpenFOAM saves the hours of compilation. OpenCFD provides packages for Debian and Ubuntu (``openfoam2406-default`` and ``openfoam2606-default``). An administrator installs them according to the `installation instructions of OpenCFD <https://develop.openfoam.com/Development/openfoam/-/wikis/precompiled/debian>`_, which creates the file ``/usr/lib/openfoam/openfoam2406/etc/bashrc`` (or ``openfoam2606``). The wizard finds these installations by itself.

The result is the file ``shell-rc.sh`` in the installation folder. It is the **environment script** of this installation: it loads the OpenFOAM of the selected release and adds the compiled solvers and the boundary library. The wizard enters it in the profile as the solver binding of OpenFOAM, and enters the selected postprocessors. No existing OpenFOAM installation and no startup file of the user account is changed.

.. _install-openfoam-gpu:

**OpenFOAM for the graphics card.** With *Use the GPU: Yes*, the wizard adds a second build after the one for the processor cores: OpenFOAM's GPU branch (``feature-gpu-interFoam``, release v2606), compiled with ``nvc++`` of the NVIDIA HPC SDK, together with Olsen's solvers and the outflow boundary of the BAW, so that both also work on the graphics card. Its environment script ``gpu/shell-rc.sh`` is entered in the profile as ``openfoam_gpu``. If this build fails, the installation for the processor cores is kept and the wizard reports the build for GPUs as incomplete. Every case still computes on the processor cores until it says ``openfoam.device: gpu`` (:ref:`preprocessing-openfoam-choices`). The NVIDIA HPC SDK goes into a folder of your own, where the wizard *Compiler for the GPU* installs it (:ref:`Compiler for the GPU <install-gpu-compiler>`); the driver of the graphics card is installed by an administrator, never by aXqua. In a terminal, the same installation is ``axqua install start openfoam --gpu --nvhpc <folder of the SDK>``. Runs on the graphics card are not yet available as a tested function: neither the build nor a run has been made on a real computer yet.

.. _setup-existing-openfoam:

**Use an existing installation of OpenFOAM.** Click *Setup Wizard...* in the row of OpenFOAM, select *Select existing config file* and click *Next*. Select one of two environment scripts:

* ``<installation folder>/shell-rc.sh`` of an OpenFOAM installation that the wizard made, for example ``~/.local/openfoam-sediment-v2406/shell-rc.sh``. This is the recommended choice, because it also sets up the sediment solvers and the outflow boundary of the BAW.
* ``<OpenFOAM folder>/etc/bashrc`` of an OpenFOAM v2406 or v2606, a file without an ending, for example ``/usr/lib/openfoam/openfoam2406/etc/bashrc`` of the package of OpenCFD.

The check looks for the solvers that every aXqua simulation uses (``interFoam``, ``checkMesh``, ``decomposePar``, ``reconstructPar``), and for the release (v2406 or v2606), Olsen's ``sediDriftFoam2`` (the fine sediment simulation) and the stage-discharge outflow boundary of the BAW (an outflow on a rating curve). An OpenFOAM without the sediment solvers, or of another release, is reported as valid with the modules that will not work: the free-surface simulations run with it. To add the sediment solvers to an OpenFOAM v2406 or v2606, select *Install OpenFOAM*, its release, and *Use the OpenFOAM that is installed on this computer*, which compiles only the solvers and the boundary library.

.. note::

   aXqua sets up simulations with the sediment transport solver sediDriftFoam2, for fine sediment over a bed that stays in place (*Simulations > Morphodynamics* with the simulation program *OpenFOAM*, :ref:`help-morphodynamics-openfoam`), and OpenFOAM simulations with the stage-discharge outflow boundary of the BAW (``openfoam.outflow_boundary: rating-curve``, :ref:`preprocessing-openfoam-choices`). The variant ``sediDriftFoam2Rating``, which moves the bed and the water surface, is installed but not set up by aXqua, because aXqua keeps the bed and the surface of a sediment simulation in place.

.. rubric:: References

Geuzaine, C., Remacle, J.-F., 2009. Gmsh: A 3-D finite element mesh generator with built-in pre- and post-processing facilities. International Journal for Numerical Methods in Engineering 79, 1309–1331. https://doi.org/10.1002/nme.2579
