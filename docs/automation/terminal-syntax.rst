Terminal syntax
===============

The QGIS plugin and the terminal use the same program. A simulation that is started from a terminal therefore produces the same files as one that is started from the plugin, and both appear in the job list of the other.

.. important::

   A terminal shows neither the input layers nor the results. Open the geodata in QGIS before the first run to verify that the layers fit together (:ref:`case-geodata`), and inspect the results of each step on a map before the next step is started. A model can run without any error message and still be wrong, for example because an inflow line lies at the wrong place.

Open a terminal
---------------

On **Linux**, open a terminal and activate the Python environment in which aXqua is installed:

.. code-block:: bash

   mamba activate axqua-env
   axqua --version

On **Windows**, open the *Miniforge Prompt* from the start menu and enter the same two commands. If the simulation software is installed in the Windows Subsystem for Linux, open the terminal of the Linux distribution instead and proceed as on Linux.

Commands
--------

A command consists of the program name, an action and, for most actions, the case file:

.. code-block:: text

   axqua <action> <case-file> [options]

Setting up the computer (:doc:`../installation/plugin-setup`):

.. list-table::
   :header-rows: 1
   :widths: 44 56

   * - Command
     - Function
   * - ``axqua profile init``
     - Create the profile of the computer from the software that is found on it.
   * - ``axqua profile check``
     - Verify the profile, including whether TELEMAC and OpenFOAM can be started.
   * - ``axqua profile show``
     - Print the profile in use.
   * - ``axqua profile locate telemac <folder>``
     - Print the environment script that aXqua finds in the installation folder of TELEMAC. The other programs are ``openfoam``, ``paraview`` and ``visit``. Enter the folder in the block ``installations`` of the profile.

Installing the simulation software (:doc:`../installation/simulation-software`):

.. list-table::
   :header-rows: 1
   :widths: 44 56

   * - Command
     - Function
   * - ``axqua install``
     - Show the detected operating system and, for TELEMAC, OpenFOAM and the postprocessors, where each is installed.
   * - ``axqua install plan telemac``
     - Show what the installation would do, which system packages are missing, and the command that installs them. Nothing is changed. The other programs are ``openfoam`` and ``postprocessors``.
   * - ``axqua install start telemac``
     - Start the installation as a process of its own and enter the result in the profile. Add ``--foreground`` to follow the installation in the terminal. ``--folder`` selects the installation folder. For ``openfoam`` and ``postprocessors``, ``--no-visit`` leaves VisIt out. For ``openfoam``, ``--openfoam-version v2606`` selects the release of OpenFOAM (v2406 by default, :ref:`engines-openfoam-releases`). ``--reinstall replace`` removes an earlier installation in the folder first; with ``--replaces <folder>`` it removes the earlier installation in that folder instead, for example an OpenFOAM of another release.
   * - ``axqua install status telemac --tail 20``
     - Show the state of the installation and the last lines of its log.
   * - ``axqua install cancel telemac``
     - Stop the installation. What is already downloaded and built is kept.
   * - ``axqua install telemac-examples <folder>``
     - Download the input files of the example cases of an installed TELEMAC that are still missing. ``<folder>`` is the folder ``telemac-mascaret`` of the installation.

Preparing and checking a case:

.. list-table::
   :header-rows: 1
   :widths: 44 56

   * - Command
     - Function
   * - ``axqua check <case-file>``
     - Report everything in the case file that is not in order: missing files, unknown or impossible settings, and settings that are still empty. The command lists all problems at once.
   * - ``axqua <case-file> --check``
     - Check the case file, the input files and the simulation software, and stop at the first problem.
   * - ``axqua case new <case-file>``
     - Create a case file with the entries that every case has.
   * - ``axqua example list``
     - List the example cases with their size (:ref:`Example case <help-example-case>`).
   * - ``axqua example get <name> --folder <folder>``
     - Download the example case ``<name>`` into ``<folder>``: the case file, the input data and a guide. The name may be left out while there is only one example.
   * - ``axqua <case-file>``
     - Run the preprocessing and write the TELEMAC model.
   * - ``axqua <case-file> --dry-run``
     - Run the preprocessing and start TELEMAC once, to verify that it accepts the model.
   * - ``axqua surface <case-file>``
     - Convert CAD files into the terrain and the layers of a case.
   * - ``axqua status <case-file>``
     - Show which simulations are configured, built and run.
   * - ``axqua openfoam <case-file> --check``
     - Show the number of cells of the OpenFOAM mesh without building it.
   * - ``axqua targets <case-file>``
     - Create the workbook for field measurements.
   * - ``axqua survey plan <case-file>``
     - Plan a field survey in the flow field of the steady run and write the folder ``survey-plan`` with the layers, maps and factsheets (:ref:`survey planner <help-survey-planner>`). ``--kinds ground,airborne,kayak,boat,temperature,sediment`` selects the kinds of survey, ``--date`` and ``--start`` set the survey day and the start time, and ``--offline`` plans without looking up weather and network coverage. ``axqua survey init`` creates the layer of the access points, ``axqua survey info`` shows the settings and what the plan would use, and ``axqua survey conditions`` shows daylight, weather and network coverage.
   * - ``axqua survey surface <case-file> --field <layer>``
     - Convert the surface velocities of a drone or kayak survey into calibration points at 0.6 of the water depth (:ref:`surface velocity <help-surface-velocity>`). ``--verticals`` names a file with velocity profiles measured in the water, ``--points`` the largest number of points.
   * - ``axqua roughness <case-file> --grain-size <mm>``
     - Estimate the bed roughness from a grain size, with an allowance for ripples, dunes or steps (:ref:`roughness estimate <help-roughness-estimate>`). ``--apply`` enters the value for all roughness zones. Without a case file, the command only computes.
   * - ``axqua eco habitat <case-file>``
     - Evaluate the habitat of fish over the simulated discharges (:doc:`../usage/ecohydraulics`). ``axqua eco stranding`` finds pools that are cut off and evaluates an event, ``axqua eco passage`` looks for the way upstream (``--result`` names a single result, for example of OpenFOAM), ``axqua eco event`` writes the hydrograph of a hydropeaking event (``--base``, ``--peak``, ``--rise``, ``--hold``, ``--fall``), ``axqua eco variant`` writes the case of a restored river (``--name``, ``--measures``), and ``axqua eco compare`` compares it with the river before. ``axqua eco layer`` creates an empty layer to draw in, and ``axqua eco info`` lists the life stages, the fish and the simulated discharges.
   * - ``axqua workflow status <case-file>``
     - Show the steps of the guided workflow of a case, which are done, and which one is next (:ref:`workflow templates <help-workflows>`). ``axqua workflow list`` lists the workflows, ``axqua workflow start <case-file> --workflow river`` chooses one, and ``axqua workflow set <case-file>`` changes the goals and skips steps. ``--data-at-hand yes`` removes the steps that prepare a survey, and ``--no-data yes`` the survey, the calibration and the validation of a structure that is only planned.
   * - ``axqua check-gt <case-file>``
     - Compare the elevations of the measurement points with the terrain model.
   * - ``axqua postproc <case-file>``
     - Render the predefined figures with VisIt.

Results for ParaView and VisIt (:doc:`../usage/postprocessing`):

.. list-table::
   :header-rows: 1
   :widths: 44 56

   * - Command
     - Function
   * - ``axqua export <case-file> --list``
     - List the TELEMAC results of the case with their time steps, and state which of them are exported.
   * - ``axqua export <case-file>``
     - Convert the TELEMAC results of the case into files that ParaView (``.pvd``) and VisIt (``.visit``) open. ``--result r2d.slf`` selects one result, and ``--frames last`` only its last time step.
   * - ``axqua export <result.slf> --geometry <geometry.slf>``
     - Convert one result file without a case. The geometry file of the model provides the exact node coordinates.

Tools for input data:

.. list-table::
   :header-rows: 1
   :widths: 44 56

   * - Command
     - Function
   * - ``axqua clip <raster> -b <polygon> -o <output>``
     - Cut a raster, for example a DEM, to a polygon.
   * - ``axqua rating -o <output.csv> ...``
     - Estimate a rating curve from channel width, bed slope and roughness.
   * - ``axqua migrate <old-file> --to-case``
     - Write a case file of the current type (``.axq-case``) next to a case file of an older aXqua version.

Disk space and documentation:

.. list-table::
   :header-rows: 1
   :widths: 44 56

   * - Command
     - Function
   * - ``axqua cleanup <case-file>``
     - List the files of a case that nothing needs any more, by category and with their size. Nothing is removed (:ref:`help-cleanup`).
   * - ``axqua cleanup <case-file> --remove <id> ...``
     - Remove the listed items with these identifiers. ``--category <key>`` removes all items of a category, ``--keep every:10`` keeps every tenth time step of a result instead of the last one only.
   * - ``axqua structures <case-file>``
     - Create the GeoPackage for structures, bridges and culverts with its two empty layers (:ref:`how to draw them <case-bridges>`). An existing file keeps what was drawn.
   * - ``axqua part <case-file>``
     - Draw an outline around the structures for an OpenFOAM model of :ref:`a part of the reach <preprocessing-openfoam-part>`, and list where the water of the steady 2D result crosses it. ``--upstream`` and ``--downstream`` set the distances in meters, and ``--show`` evaluates the outline that the case names already.
   * - ``axqua blender <case-file> <model.blend>``
     - Read a Blender model and write its objects as the geometry of the case. ``--apply`` enters them in the case file (:ref:`how to prepare the model <case-blender>`).
   * - ``axqua docs``
     - Name the copy of this documentation built on this computer, which *Help* in the plugin opens, and the published address.

Running simulations as jobs (:doc:`batch-headless`):

.. list-table::
   :header-rows: 1
   :widths: 44 56

   * - Command
     - Function
   * - ``axqua submit <case-file> --kind <kind>``
     - Start a simulation as a job and print its ID.
   * - ``axqua submit <case-file> --kind discharge-series``
     - Simulate the discharges of the block ``ecohydraulics`` until each is steady (:ref:`eco-discharges`). ``--option discharges=[2,5,10]`` names others.
   * - ``axqua submit <case-file> --kind validation``
     - Run the calibrated model for the validation situation of the case and compare it with the validation data (:ref:`validation run <validation-run>`). ``axqua validation <case-file>`` lists the validation situations, the inflows of the model and the results of earlier validations.
   * - ``axqua list``
     - List all jobs.
   * - ``axqua status <job-id>``
     - Show the state and the progress of a job.
   * - ``axqua logs <job-id> --follow``
     - Show the log of a job while it runs.
   * - ``axqua cancel <job-id>``
     - Stop a job and all processes that it started.

Each command explains its options with ``--help``, for example ``axqua submit --help``.

Options for scripts
-------------------

With the option ``--json``, every command prints its result as one JSON document, which other programs can read reliably. If a command fails, its exit code indicates the cause, so that a script can react without reading the message:

.. list-table::
   :header-rows: 1
   :widths: 20 80

   * - Exit code
     - Cause
   * - 0
     - Success
   * - 2
     - Error in the case file
   * - 3
     - Error in the geodata
   * - 4
     - Simulation software not reachable
   * - 5
     - The simulation failed
   * - 6
     - The mesh could not be created
   * - 1
     - Any other error
   * - 130
     - Cancelled by the user

Scripts in the case folder
--------------------------

The template folder `cases/case-template/ <https://github.com/sschwindt/aXqua/tree/main/cases/case-template>`_ of the repository contains one Python script per working step, for example ``preprocessing.py``, ``initial_run.py`` and ``mesh_convergence_study.py``. They perform the same steps as the commands above and run in the foreground, so that the output of the simulation code appears directly in the terminal. Settings that apply to one step only are listed at the top of each script. The scripts are part of a copy of the repository (:ref:`install-from-source`), not of the installed program.

.. code-block:: bash

   cd cases/my-reach
   python preprocessing.py
   python initial_run.py
