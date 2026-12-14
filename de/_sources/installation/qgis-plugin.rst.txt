QGIS plugin
===========

The QGIS plugin represents the user interface (**frontend**) and it requires the **aXqua program** (**backend**) that runs tasks as separate processes next to QGIS. So both frontend and backend are required:

* The plugin frontend alone has nothing to pass work to and requires the backend.
* Install in the order below.
* The plugin only looks for the program when a task is started, so it may be installed second.


Install QGIS
------------

* Download from `qgis.org <https://qgis.org/download/>`_. **QGIS 3.44 or newer** is required, QGIS 4 included. What else the computer needs is listed in :doc:`requirements`.
* Follow the installer instructions.

Install the aXqua plugin (QGIS)
-------------------------------

.. admonition:: Watch this Tutorial on YouTube
   :class: tip dropdown

   .. raw:: html

      <div class="video-embed">
        <iframe
          src="https://www.youtube.com/embed/C3fWplQX5VE"
          title="Installing aXqua: QGIS Plugin and Python Backend"
          loading="lazy"
          allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share"
          referrerpolicy="strict-origin-when-cross-origin"
          allowfullscreen>
        </iframe>
      </div>

   `Open the tutorial on YouTube <https://youtu.be/C3fWplQX5VE>`_.

Open **QGIS**, then:

* Go to *Plugins > Manage and Install Plugins*.
* Search for **aXqua**, click *Install Plugin*.

The plugin is published in the official `QGIS plugin repository <https://plugins.qgis.org/plugins/axqua/>`_, so QGIS reports when a new version is available. Each `release on GitHub <https://github.com/sschwindt/aXqua/releases>`_ includes the plugin as a ``.zip`` file as well, which *Install from ZIP* in the same window installs on a computer without access to the repository.

Install the aXqua program (backend)
-----------------------------------

The aXqua program is published on `PyPI <https://pypi.org/project/axqua/>`_, the package index of Python, and requires Python 3.10 or newer. ``pip`` installs it into a Python environment of its own, which keeps QGIS and aXqua updatable independently of each other. The recommended route is an environment from `Miniforge <https://github.com/conda-forge/miniforge>`_:

* Install Miniforge following the instructions on its website.
* Open **terminal** (on Windows, the *Miniforge Prompt*) and enter:

.. code-block:: bash

   mamba create -n axqua-env python=3.12
   mamba activate axqua-env
   pip install axqua
   axqua --version

``axqua --version`` printing a version (for example, ``axqua 1.0.1``) confirms the installation. ``pip`` also installs the packages that aXqua requires (``numpy``, ``pandas``, ``scipy``, ``pyyaml``, ``pyproj``, ``shapely``, ``geopandas``, ``rasterio``, ``gmsh``, ``openpyxl``, ``matplotlib``), all of them from PyPI, which takes less than a minute on a fast internet connection.

* **Bayesian calibration** requires the optional package HydroBayesCal: ``pip install "axqua[calibration]"``.

**Without Miniforge.** On Linux and macOS, a Python 3.10 or newer that is already installed works as well (``python3 --version`` shows the version). The module ``venv`` of Python creates the environment:

.. code-block:: bash

   python3 -m venv ~/axqua-env
   source ~/axqua-env/bin/activate
   pip install axqua
   axqua --version

On Debian, Ubuntu and Linux Mint, ``venv`` requires the package ``python3-venv`` (``sudo apt-get install python3-venv``, which needs administrator rights; Miniforge does not). The program is then ``~/axqua-env/bin/axqua``.

.. note::

   **Linux computers without a desktop.** The mesh generator gmsh requires graphics libraries of the operating system, also when it meshes without a window. A computer with a desktop has them. On a server or in WSL, the error ``libGLU.so.1: cannot open shared object file`` at the first meshing means that they are missing. On Debian, Ubuntu and Linux Mint, an administrator installs them with the command below (:ref:`install-system-packages`). Inside WSL, ``sudo`` asks for the password of the Linux user created when WSL was set up, not for a Windows administrator.

   .. code-block:: bash

      sudo apt-get update
      sudo apt-get install --no-install-recommends libglu1-mesa libgl1 libxrender1 libxcursor1 libxfixes3 libxext6 libxft2 libfontconfig1 libxinerama1 libgomp1

.. tip::

   HydroBayesCal installs PyTorch, which on Linux comes with the GPU libraries of NVIDIA (several gigabytes). The calibration does not require a GPU. Installing the CPU version of PyTorch first saves that space:

   .. code-block:: bash

      pip install torch --index-url https://download.pytorch.org/whl/cpu
      pip install "axqua[calibration]"

.. warning::

   Installing aXqua into the Python that ships with QGIS is possible but not recommended. ``pip`` may replace packages such as ``numpy`` that QGIS itself uses, and QGIS may then fail to start. The plugin runs the aXqua program as a separate process, so the program does not have to be in the Python of QGIS.

   For the same reason, a script that uses the aXqua library does not run in the Python console of QGIS: ``import axqua`` there finds nothing (``No module named 'axqua'``) or the plugin, whose folder has the same name. A Python script that uses aXqua, such as the scripts of the example cases, runs in a terminal with the aXqua environment activated (on Windows the Anaconda or Miniforge Prompt): ``conda activate axqua-env``, then ``python <script>.py``.

Upgrade the backend
-------------------

To **upgrade** aXqua, and HydroBayesCal where Bayesian calibration is used, to the newest versions:

.. code-block:: bash

   mamba activate axqua-env               # or: source ~/axqua-env/bin/activate
   pip install --upgrade axqua
   pip install --upgrade hydrobayescal
   axqua --version

*Check* on the *Configuration* tab of the plugin then reports the new version. The plugin and the program are released together under the same version number, so upgrade the program also after an update of the plugin in QGIS. ``pip install axqua==<version>`` installs one particular version, for instance the version with which an earlier result was computed; the `release history on PyPI <https://pypi.org/project/axqua/#history>`_ lists all versions.

.. _install-from-source:

Install from the source code (development)
------------------------------------------

Developers of aXqua, and users who need a change that is not released yet, install the program from a copy of the repository instead. This route requires Git.


.. note::

   **Installing Git**

   Git is a version control system used to clone repositories, track changes, and keep local files synchronized with a remote repository.

   .. tab-set::

      .. tab-item:: Linux

         Open a terminal and install Git using the package manager. On **Debian, Ubuntu, or Linux Mint:**

         .. code-block:: bash

            sudo apt-get update
            sudo apt-get install git

         On **Fedora:**

         .. code-block:: bash

            sudo dnf install git

         For other distributions, see the `Git installation instructions for Linux <https://git-scm.com/install/linux>`_.

      .. tab-item:: Windows

         Download and run the `Git for Windows installer <https://git-scm.com/install/windows>`_. The installer includes Git Bash, a terminal for running Git commands. After installation, open Git Bash from the Start menu. PowerShell or Command Prompt users reopen the interface, so that it recognizes the newly installed Git executable.

      .. tab-item:: macOS

         Open Terminal and install Apple's Command Line Tools, which include Git:

         .. code-block:: bash

            xcode-select --install

         Follow the installation dialog to complete the setup. Alternatively, use `Homebrew <https://brew.sh/>`_ to install Git with:

         .. code-block:: bash

            brew install git

   **Verify the `git` installation**

   In terminal, PowerShell, or Git Bash, run:

   .. code-block:: console

      git --version

   A Git version number confirms that the installation is available. For detailed installation instructions and tutorials on cloning repositories, updating files, pushing changes, and collaborating with branches, see the `hydro-informatics.com Git tutorials <https://hydro-informatics.com/git/>`_.

With Git available, open **terminal** and enter:

.. code-block:: bash

   git clone https://github.com/sschwindt/aXqua.git
   cd aXqua
   mamba env create -f environment.yml
   mamba activate axqua-env
   pip install -e .
   axqua --version

``pip install -e .`` installs the program so that it runs from the copy, and ``git pull`` in the ``aXqua`` folder updates it. Repeat ``pip install -e .`` after an update, so that the version that the plugin reads is current. The copy also holds what the published package leaves out: the commented case template ``cases/case-template/``, the scripts in ``scripts/``, and the sources of this documentation.


Connect the plugin to the aXqua program
---------------------------------------

Back in **QGIS**:

* Open the aXqua panel from the toolbar and click *Check* on the *Configuration* tab.
* The plugin looks in four places, in this order: the path in *aXqua > Settings*, the variable ``AXQUA_EXE``, the system search path, and the conda environments of this computer (Miniforge, Miniconda, Anaconda), an environment whose name contains *axqua* first. The last one matters on Windows, where QGIS never has an environment on its search path.
* **Found**: the panel reports the version and where it came from. Nothing else to do.
* **Not found**: enter the path from :ref:`find-the-axqua-path` in *Settings*, then click *Test*.

*Test* reports the version that the path answers with, so a wrong path is caught here and not when a simulation is started.

On Windows, select the file ``axqua.exe`` in the folder ``Scripts`` of the environment. Never install aXqua into the Python of QGIS itself: it lacks the programs for meshes and rasters, and installing them there can break QGIS; *Test* says so when the path points there. The plugin starts aXqua without the Python settings of QGIS, so the two Python installations do not interfere.

.. figure:: ../img/gui-settings.png
   :alt: The settings of the plugin with the path of the aXqua program

   The dialog *aXqua > Settings* with a correctly entered path. (1) The full path of the program, ending in ``envs/axqua-env/bin/axqua``; the button *...* opens a file dialog instead. (2) *Test* reports the version that this path answers with.

.. _find-the-axqua-path:

Find the path of the installed program
--------------------------------------

If the plugin does not automatically identify the full path of the ``axqua`` program backend find it via **terminal**; activate the environment and ask the system where the program is:

.. code-block:: bash

   mamba activate axqua-env
   which axqua          # Linux, macOS
   where axqua          # Windows

What it prints is the path to enter in the plugin:

=========  ====================================================================
Linux      ``/home/<user>/miniforge3/envs/axqua-env/bin/axqua``
macOS      ``/Users/<user>/miniforge3/envs/axqua-env/bin/axqua``
Windows    ``C:\Users\<user>\miniforge3\envs\axqua-env\Scripts\axqua.exe``
=========  ====================================================================

.. warning::

   * If the above commands do not print anything, the environment is not active, or ``pip install axqua`` did not run in it.
   * To find an environment without activating it, ``mamba env list`` prints every environment with its folder. The program is then ``<folder>/bin/axqua`` (Linux, macOS) or ``<folder>\Scripts\axqua.exe`` (Windows).
   * An environment created with ``venv`` is the folder named in ``python3 -m venv``; the program is ``<folder>/bin/axqua``, for instance ``/home/<user>/axqua-env/bin/axqua``.

.. important::

   This section only explains the very basic installation of the aXqua QGIS plugin (aka the **frontend**) and the required code behind the scenes (aka the **backend**). The next sections explain the installation of :doc:`simulation-software` (TELEMAC and OpenFOAM), :doc:`plugin-setup`, and the installation of :doc:`postprocessors` (ParaView and Visit DAV).

aXqua panel layout
------------------

After successful configuration, the panel shows tabs that follow the workflow: *Configuration*, *Case Setup*, *Preprocessing*, *Simulations* (with the sub-tabs *Baseline (Telemac)*, *OpenFOAM*, *Mesh convergence*, *Morphodynamics*, and *Hydrology*), *Calibration & validation*, *Postprocessing*, *Batch-processing*. *Help* at the top right opens the documentation at the section of the tab that is showing, and *Clean Up* left of it frees disk space (:ref:`help-cleanup`). Help opens a copy of the documentation built on this computer if there is one (``bash docs/i18n/build_i18n.sh`` in a copy of the repository installed as in :ref:`install-from-source`, :doc:`../code/build-docs`), because it describes the installed version, and otherwise the published documentation at `axqua.eu <https://axqua.eu>`_. It opens the English pages, the language of the plugin. *Documentation language* in *aXqua > Settings* opens the German or French pages instead (machine-translated), or those of the language of QGIS. A browser installed as a snap or Flatpak package (Firefox on Ubuntu, for example) cannot open files outside of the home folder; for a copy outside of it, Help opens the published documentation. The job list below the tabs is visible from every tab.

.. figure:: ../img/gui-qgis-window.png
   :alt: The aXqua panel in the QGIS window
   :width: 100%

   The aXqua panel in QGIS. (1) The panel with its tabs, the button *Help* and the job list. (2) The map of QGIS, here with the result of a steady simulation in the map style *Water depth with streamlines* (:ref:`help-postprocessing-qgis`). (3) Every function of aXqua is a button on one of the tabs.
