.. _install-requirements:

Requirements
============

This page lists what a computer needs before aXqua and its simulation software are installed, on Linux and on Windows, and which steps need an administrator. Everything that is not named here as a step of an administrator is installed by the user into the home folder, without administrator rights.

.. list-table:: What runs where
   :header-rows: 1
   :widths: 28 36 36

   * - Part
     - Linux
     - Windows
   * - QGIS 3.44 or newer, with the aXqua plugin
     - QGIS of the distribution or of `qgis.org <https://qgis.org/download/>`_
     - QGIS of `qgis.org <https://qgis.org/download/>`_
   * - aXqua program (Python 3.10 or newer)
     - a Python environment in the home folder (:doc:`qgis-plugin`)
     - a Miniforge environment in the user folder
   * - TELEMAC v9.1.2
     - Debian 12 and 13, Ubuntu 24.04, Linux Mint 22 and their newer releases
     - inside WSL 2, or built in Windows itself
   * - OpenFOAM v2406 or v2606 (optional)
     - Debian 12 and 13, Ubuntu 22.04, Ubuntu 24.04, Linux Mint 22 and their newer releases
     - inside WSL 2 only
   * - ParaView and VisIt (optional)
     - installed by a wizard
     - Windows programs from their websites
   * - Compiler for the graphics card (optional)
     - installed by a wizard into the home folder
     - not tested on Windows

Hardware
--------

* **Processor:** 64-bit x86 (Intel or AMD). The OpenFOAM installer and the VisIt builds exist for this architecture only. The example cases of aXqua run on a laptop with 16 GB of memory; larger meshes need proportionally more memory.
* **Memory for compiling:** about 2 GB per compiling process. The wizards choose the number of processes from the memory of the computer (*Processes for compiling*).
* **Free disk space**, measured on Linux:

  .. list-table::
     :header-rows: 1
     :widths: 50 50

     * - Installation
       - Space
     * - Python environment of aXqua with the calibration (HydroBayesCal, PyTorch for the processor)
       - about 3 GB
     * - TELEMAC with the input files of its example cases (the default)
       - about 2.5 GB, 5 GB with all example files
     * - Olsen's solvers and the outflow boundary of the BAW on an existing OpenFOAM
       - about 0.3 GB
     * - OpenFOAM compiled from its source code
       - at least 15 GB free during the build, 20 GB recommended
     * - OpenFOAM for the graphics card
       - about 25 GB in addition
     * - VisIt 3.5.0
       - 2 GB (a download of 600 MB)
     * - Compiler for the graphics card
       - NVIDIA HPC SDK 6.2 GB (driver 580 or newer) or 14.6 GB (driver 525 to 579), AMD amdflang 2.4 GB

* **Graphics card (optional):** an NVIDIA card with a driver of version 525 or newer, or an AMD card of the families that AMD's amdflang supports (:ref:`Compiler for the GPU <install-gpu-compiler>`). aXqua computes on the processor cores unless a case says otherwise; a graphics card is never required.

Linux
-----

**Distributions.** The installation wizards run the installer scripts for three base systems. Which programs a base system gets:

.. list-table::
   :header-rows: 1
   :widths: 34 22 22 22

   * - Base system
     - TELEMAC
     - OpenFOAM
     - ParaView and VisIt
   * - Debian 12
     - yes
     - yes
     - yes
   * - Debian 13
     - yes
     - yes
     - yes (the VisIt build of Debian 12)
   * - Ubuntu 24.04 and Linux Mint 22
     - yes
     - yes
     - yes
   * - Ubuntu 22.04
     - no installer script
     - yes
     - yes

Debian 13 is a base system of its own: it uses the installer scripts of Debian 12, which serve both releases, and the VisIt build of Debian 12, because VisIt publishes none for Debian 13. On Debian 13.8, every installation was tested in December 2026: TELEMAC v9.1.2 with the changes of aXqua (its example case gouttedo on two processes gave the reference result), Olsen's solvers and the outflow boundary of the BAW on the OpenFOAM v2406 package of OpenCFD with the short test, and VisIt, which drew a picture without a window. A newer release of Debian, Ubuntu or Linux Mint, such as Debian 14, Ubuntu 26.04 or Linux Mint 23, uses the scripts of the newest of these base systems of its family, and the *Check* tab of the wizard says so (:ref:`axqua-install-newer-system`). The package lists have been checked against Ubuntu 26.04. Another distribution built on one of these selects its base system under *Further settings* on the *Settings* tab. Distributions outside the Debian family (Fedora, openSUSE, Arch) have no installer scripts: there, aXqua uses an existing installation of TELEMAC or OpenFOAM (:ref:`existing TELEMAC <setup-existing-telemac>`, :ref:`existing OpenFOAM <setup-existing-openfoam>`).

**What needs an administrator on Linux** (the complete list):

#. Installing QGIS, unless it is installed already.
#. Installing the system packages that a wizard lists as missing, with one ``apt-get`` command per wizard (:ref:`install-system-packages`). The wizard computes which packages are missing and shows only those.
#. Only for an installation for *All users of this computer*: two steps of each installation, before and after the build, ask for the password (:ref:`User rights <install-user-rights>`). *Me only*, the default, needs no administrator.
#. Optionally, a packaged OpenFOAM of OpenCFD, which saves the hours of compiling OpenFOAM: ``openfoam2406-default`` or ``openfoam2606-default`` from the repository of OpenCFD (`installation instructions of OpenCFD <https://develop.openfoam.com/Development/openfoam/-/wikis/precompiled/debian>`_).
#. Optionally, the driver of the graphics card. aXqua never installs a driver.

Everything else (the aXqua program, TELEMAC, Olsen's solvers, the outflow boundary of the BAW, VisIt, the compiler for the graphics card) is installed into the home folder by the user. A computer without administrator rights at all is described in :doc:`remote-ssh`.

Windows
-------

**System.** Windows 10 (version 2004 or newer) or Windows 11, 64-bit. QGIS, the plugin and the aXqua program run in Windows. The aXqua program goes into a Python environment of `Miniforge <https://github.com/conda-forge/miniforge>`_, which installs without administrator rights for the user alone. The build of TELEMAC in Windows itself takes its compilers from the same Miniforge, so this route needs aXqua installed with Miniforge.

**TELEMAC** runs in one of two ways:

* **Built in Windows itself**, in the user folder, without an administrator and without WSL (:ref:`TELEMAC built on Windows <setup-telemac-windows-native>`). The wizard downloads the compilers (a few hundred MB) and, for parallel runs, MS-MPI and METIS into the installation folder; nothing is registered in Windows.
* **Inside WSL 2** (Windows Subsystem for Linux), like on Linux.

**OpenFOAM runs inside WSL 2 only.** **ParaView and VisIt** are Windows programs on Windows: install them from their websites (the ZIP archive of ParaView needs no administrator) and enter them in the profile (:doc:`postprocessors`).

**What needs an administrator on Windows** (the complete list):

#. Installing QGIS with its installer.
#. Setting up WSL 2 once, which only OpenFOAM and TELEMAC inside WSL need: ``wsl --install -d Ubuntu-24.04`` in a terminal with administrator rights, then a restart, then *Ubuntu* from the Start menu to create a Linux user.
#. Optionally, the driver of the graphics card.

The system packages inside WSL are on the *Windows* tab of :ref:`install-system-packages`.

.. _install-system-packages:

System packages for administrators
----------------------------------

The packages below are those of the installer scripts in the version with which this release of aXqua was tested. The *Check* tab of each wizard compares them with the computer and shows one command with **only the missing packages** below *REQUIRED USER ACTIONS in TERMINAL:*. *Run fixes* runs that command with the password dialog of the desktop, and *Copy the command* copies it, for example to send it to an administrator. The commands below install the complete lists, for an administrator who prepares a computer in advance.

.. tab-set::

   .. tab-item:: Linux

      On a computer with a desktop, most of the libraries are installed already.

      **The aXqua program.** ``pip`` installs everything aXqua needs into its Python environment. Three packages of the operating system are needed in particular cases only:

      * ``python3-venv``, for an environment made with ``python3 -m venv`` instead of Miniforge.
      * ``git``, for installing aXqua from its source code.
      * the graphics libraries of the mesh generator gmsh, on a computer without a desktop (a server, WSL), where the first meshing otherwise stops with ``libGLU.so.1: cannot open shared object file``:

      .. packages: gmsh

      .. code-block:: bash

         sudo apt-get update
         sudo apt-get install --no-install-recommends libglu1-mesa libgl1 libxrender1 libxcursor1 libxfixes3 libxext6 libxft2 libfontconfig1 libxinerama1 libgomp1

      **TELEMAC** (compilers, MPI, MED, METIS, MUMPS and the Python of the TELEMAC scripts). Debian 12 and Debian 13 use the same installer script and the same list:

      .. tab-set::

         .. tab-item:: Debian 12 and 13

            .. packages: telemac-debian12

            .. code-block:: bash

               sudo apt-get update
               sudo apt-get install git git-lfs build-essential gfortran g++ make m4 python3 python3-dev python3-venv python3-pip python3-numpy python3-scipy python3-matplotlib python3-mpi4py python3-h5py cmake openmpi-bin libopenmpi-dev libhdf5-dev hdf5-tools libmedc-dev libmed-dev libmedimport-dev libmed-tools libmetis-dev libmumps-dev libscalapack-openmpi-dev libblas-dev liblapack-dev wget curl

         .. tab-item:: Ubuntu 24.04 and Linux Mint 22

            .. packages: telemac-ubuntu24

            .. code-block:: bash

               sudo apt-get update
               sudo apt-get install git git-lfs build-essential gfortran g++ make m4 python3 python3-dev python3-venv python3-pip python3-numpy python3-scipy python3-matplotlib python3-mpi4py python3-h5py cmake file openmpi-bin libopenmpi-dev libhdf5-openmpi-dev libmedc-dev libmed-dev libmedimport-dev libmed-tools libmetis-dev libmumps-dev libscalapack-openmpi-dev libblas-dev liblapack-dev wget curl

      SALOME, which aXqua does not need, has a list of about 90 packages of its own; the wizard adds it only when a SALOME archive is selected. The build of TELEMAC for a graphics card needs no further package: its compiler goes into the home folder (:ref:`Compiler for the GPU <install-gpu-compiler>`).

      **OpenFOAM compiled from its source code** (OpenFOAM, its third-party libraries, Olsen's solvers and the outflow boundary of the BAW):

      .. packages: openfoam-build

      .. code-block:: bash

         sudo apt-get update
         sudo apt-get install --no-install-recommends build-essential autoconf autotools-dev cmake gawk gnuplot flex bison libfl-dev git wget ca-certificates libreadline-dev libncurses-dev zlib1g-dev libopenmpi-dev openmpi-bin libscotch-dev libptscotch-dev libfftw3-dev libboost-system-dev libboost-thread-dev libcgal-dev libgmp-dev libmpfr-dev libmpc-dev libmetis-dev

      **OpenFOAM that is installed already** (a package of OpenCFD or an earlier build): only Olsen's solvers and the library of the BAW are compiled. The installer then checks for ``git``, ``gcc``, ``g++``, ``make``, ``flex``, ``bison``, ``cmake`` and ``mpirun``, which these packages provide:

      .. code-block:: bash

         sudo apt-get update
         sudo apt-get install --no-install-recommends build-essential flex bison cmake git openmpi-bin libopenmpi-dev

      The *Check* tab still lists the packages of the compilation of OpenFOAM in this case and says that most of them are not needed.

      **ParaView and VisIt** (ParaView of the distribution, and the libraries the VisIt build needs):

      .. packages: postprocessors

      .. code-block:: bash

         sudo apt-get update
         sudo apt-get install --no-install-recommends paraview libsm6 libice6 fontconfig libfreetype6 libxrender1 libxcb-render0 libxcb-render-util0 libxcb-shape0 libxcb-randr0 libxcb-xfixes0 libxcb-xkb1 libxcb-sync1 libxcb-shm0 libxcb-icccm4 libxcb-keysyms1 libxcb-image0 libxcb-util1 libxcb-cursor0 libxkbcommon0 libxkbcommon-x11-0 libx11-6 libx11-xcb1 libxext6 libxfixes3 libxi6 libegl1 libgl1 libxml2 cpio

      VisIt's own install script unpacks its archive with ``cpio``, which a full installation of Debian or Ubuntu has and a minimal one (a server, a container) may lack. With *ParaView only*, the package ``paraview`` alone is needed. On Ubuntu 26.04, ``libxml2`` is called ``libxml2-16`` and lacks the library ``libxml2.so.2`` that the VisIt build of Ubuntu 24.04 needs; aXqua adds that library to the folder of VisIt itself, without an administrator.

      **A packaged OpenFOAM** (optional, instead of compiling OpenFOAM), after adding the repository of OpenCFD as its instructions describe (OpenCFD publishes the packages for Debian 12 and 13 and for Ubuntu 22.04 and 24.04):

      .. code-block:: bash

         sudo apt-get install openfoam2406-default    # or: openfoam2606-default

   .. tab-item:: Windows

      Windows itself needs no system package for aXqua: the aXqua program, TELEMAC built in Windows and its compilers are installed into the user folder (:ref:`TELEMAC built on Windows <setup-telemac-windows-native>`). The wizard downloads the compilers from conda-forge, and for parallel runs MS-MPI and METIS, into the installation folder; nothing is registered in Windows. The administrator steps of Windows are listed in the section Windows above.

      **Inside WSL 2**, the distribution is Ubuntu 24.04 (``wsl --install -d Ubuntu-24.04``), so OpenFOAM and TELEMAC inside WSL need the packages of Ubuntu 24.04 on the *Linux* tab. They are installed as the root of the distribution, which needs neither a password nor an administrator of Windows: *Run fixes* in the wizard does it. By hand, open a root shell of the distribution in a terminal of Windows and enter the ``apt-get`` commands of the *Linux* tab without ``sudo``:

      .. code-block:: powershell

         wsl -d Ubuntu-24.04 -u root

      **ParaView and VisIt** are Windows programs on Windows: install them from their websites (the ZIP archive of ParaView needs no administrator) and enter them in the profile (:doc:`postprocessors`).
