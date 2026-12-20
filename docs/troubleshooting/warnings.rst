Warning messages
================

A warning means that aXqua completed a step but found something that may affect the result. Warnings appear in the log files with the level ``WARNING`` (:doc:`tips-logfiles`). This page lists the most frequent warnings with their meaning and their remedy. The messages are quoted as they appear in the log, with ``...`` in place of the values of a particular case.

.. note::

   Unique codes for all warnings, which link each message to its explanation, are not yet available in this version.

Case file
---------

``deprecated config keys ..., still loaded but rename them``
    The case file uses entries of an older aXqua version. The case is read correctly. Run ``axqua migrate <case-file> --to-case`` to write a case file of the current type next to it.

``using the pre-rename artifact folder hydromate-case/``
    The case was built with an earlier version, in which the output folder had another name. aXqua continues to use the existing folder. Rename the folder to ``axqua-case`` when no job of this case is running.

``morphodynamics.enabled but no geodata.dem_target / dem_of_difference``
    The case couples GAIA, and no measured bed change is given to compare the computed one with. The simulation runs; its bed change cannot be checked against a survey. Enter a second terrain model or a DEM of difference where the reach has a reliable one (:ref:`case-morphodynamics`). A reach whose surveyed bed change is a measurement artifact needs none.

Preprocessing
-------------

``BAMG meshing failed (...); retrying with a coarser background metric grid``
    The mesh generator did not succeed with its first settings and repeats the meshing with adapted settings. If no error follows, the mesh is valid, and no action is required. If the meshing fails repeatedly, the difference between the edge lengths of neighboring mesh zones is too large. Increase the smallest edge length or enlarge the refinement zone.

``STABILITY RISK: inflow and outflow are resolved at different node spacings``
    The mesh is much finer at one open boundary than at the other, which can cause an unstable simulation. Assign the mesh zones at the inflow and at the outflow a similar edge length.

``STABILITY RISK: liquid boundaries have ... inflow and ... outflow nodes``
    No mesh nodes were found on an inflow or outflow line. Verify that the lines lie on the outline of the region of interest and that their type field contains ``inflow`` or ``outflow``.

``liquid_boundaries ... has no inflow/outflow type column; treating every line as inflow``
    The line layer has no attribute field that identifies inflow and outflow. Add the field ``Type (inflow/outflow)`` (:ref:`case-boundaries`).

``ground-truth data do not match; skipping HydroBayesCal setup``
    The model was built, but the measurement tables for the calibration were not written, because the field measurements could not be read or do not match their point layer. The reason follows in the same message. Correct the measurement files and repeat the preprocessing before starting a calibration.

``finite volumes accept only TURBULENCE MODEL 1 (constant viscosity) in TELEMAC as released``
    The finite volume method was selected together with another turbulence model, and the TELEMAC of the case was installed without aXqua's changes, whose finite volumes run every turbulence model. aXqua uses the constant viscosity model instead. Install TELEMAC again with the installer of aXqua, which applies the changes by default (:ref:`simulation-engines`), or select finite elements (:ref:`preprocessing-telemac-choices`).

``morphodynamics.enabled but neither bedload nor suspended_load is on``
    The morphodynamic simulation would not transport any sediment: no class is cohesive, which GAIA always transports in suspension, and neither transport mode is on. Enable at least one transport mode (:ref:`help-morphodynamics-telemac`).

Simulations
-----------

``fluxes did NOT reach the ... imbalance tolerance within the run``
    Inflow and outflow still differed at the end of the run, so that the flow is not steady. Increase ``hydrodynamics.duration`` and repeat the run. If the difference no longer decreases, verify the downstream water level and the wetting report (:ref:`hydraulics-dry-runs`).

``The flow of the lake has not settled, although inflow and outflow agree``
    In a lake or a reservoir, the water level at the outflow line holds the volume, so that inflow and outflow agree soon after the start. The large horizontal eddies need hours to develop, until the friction at the bed balances what the inflow drives. The message states by how much a run of twice the length would change the flow, as a share of its speed. Increase ``hydrodynamics.duration`` until this share is below 5 %.

``The lake does not reach a steady state`` or ``the water level rises ... and the flow does not become steady``
    Every outflow line takes a given discharge, and their sum differs from the discharge of the inflow lines. No line holds the water level, so it rises or falls during the whole run, and a longer run does not change this. For a steady flow, correct the column ``Target flow`` of the lines, or let one line hold the water level (:ref:`outlets of a dam <case-discharge-outlets>`). The filling or emptying of a lake is an unsteady process: its result is the water level over time, not the state at the end. When the level falls so far that the inflow line becomes shallow, the finite element method can become unstable there. Use the finite volume method for such a run (:ref:`preprocessing-telemac-choices`).

``no hotstart end time; extend the run or relax abs_tolerance``
    The difference between inflow and outflow did not remain small for long enough. The hotstart file, which the calibration requires, was therefore not written. Increase ``hydrodynamics.duration``.

``GRACJG: EXCEEDING MAXIMUM ITERATIONS`` (in the TELEMAC listing)
    A linear solver of TELEMAC did not reach its accuracy within the allowed number of iterations. During the filling of a dry reach, this message is common and harmless, provided that it disappears once the reach is filled. If it persists until the end of the run, the result should not be used.

``boundaries.cli was built without tracers; ... liquid row(s) now prescribe the tracers``
    The case was built without GAIA's suspended classes or the water temperature, which were switched on afterwards for the unsteady run. Its boundary file declared the inflow a wall for tracers, so that no suspended sediment or heat could have entered the model. aXqua changes the tracer code of the inflow and outflow rows in ``boundaries.cli`` and keeps everything else of the file. No action is required.

``no 2D result at ...: the OpenFOAM case will use a flat lid and a cold start``
    The OpenFOAM model is built without a TELEMAC warm-up, which increases its computing time considerably. Run the steady TELEMAC simulation first (:ref:`warm-up-concept`).

``checkMesh flagged marginal faces (the mesh is still runnable)``
    The mesh check of OpenFOAM found a small number of cells of low quality, typically at steps in the terrain. The simulation can be run. If it becomes unstable, increase the cell size or smooth the terrain at the reported locations.

Check of a case
---------------

The check of a case (*Check* on the *Case Setup* tab, *Save* in the case settings, or ``axqua check <case-file>``) reports the following warnings. The plugin shows each of them as an orange triangle next to the setting concerned.

.. _axqua-config-no-solver:

``the case names no simulation program, so nothing can be built or run``
    The case file contains neither a ``telemac`` nor an ``openfoam`` block. Add the block of the program to use, for example with the switch *Simulate with TELEMAC* on the page *TELEMAC* of the case settings.

.. _axqua-config-incomplete:

``no discharge is set, so the steady simulation has no inflow``
    The case can be saved, but the next step of the workflow needs this setting. Enter the discharge on the page *Liquid boundaries* of the case settings (:ref:`case-boundaries`).

.. _axqua-config-discharge-conflict:

``The files of the validation situation 'High flow' show different discharges; the last one in the table was saved.``
    A validation situation has one discharge, and the table *Measurement files* of the case settings shows it in every row of the situation. Where the rows still show different values, the last one in the table was saved. Enter the discharge of the situation in one of its rows; the other rows follow (:ref:`validation situation <validation-setup>`).

Hydrology checkup
-----------------

The hydrology checkup of a case in hydrology mode reports the following warnings (:doc:`../usage/hydrology-simulations`). A warning does not stop the build.

.. _axqua-hydrology-rainfall-intense:

``The rain peaks at ... mm/h``
    More than 150 mm/h is held by a cloudburst for minutes only. The usual cause is a series of depths per interval that is read as intensities: set ``hydrology.rainfall_units`` to ``mm``.

.. _axqua-hydrology-rainfall-gaps:

``The rain record has no value for ... intervals``
    Rows of the rain series are empty, or hold -999, which is how the DWD marks a missing measurement. aXqua keeps their intervals and takes them as dry, so that no rain is invented, but rain that fell in a gap is missing from the simulation. Fill the gaps from a neighboring gauge or a radar product, or make sure the event lies outside them.

.. _axqua-hydrology-reanalysis-rain:

``The rain comes from a reanalysis (ERA5)``
    The rain was downloaded from Open-Meteo. A reanalysis spreads a storm over cells of 10 to 30 km and an hour and underestimates short intensities. Use gauge or radar data of the national meteorological agency where they exist, or a design storm.

.. _axqua-hydrology-weather-alignment:

``The rain has no date, the weather does``
    A design storm, or a rain table in seconds, has no calendar time, while the weather series has dates, for example from an event the data wizard downloaded before. The weather is then applied from the start of the rain, with its wind and the evaporation of its own days. Set ``hydrology.rainfall_start`` to the date and time the rain is meant to start in the weather series, or remove the weather series when it belongs to another event.

.. _axqua-hydrology-weather-gaps:

``The weather series has no value for ... readings of ...``
    Cells of the weather series are empty, or hold -999, which is how the DWD marks a missing measurement. aXqua interpolates each of them in time between the readings before and after it, and the wind direction as an angle, because wind, radiation, temperature and humidity change gradually, and a value of -999 would otherwise enter the wind and the evaporation as if it had been measured. Over a gap of a few hours the interpolation misses the course of the day: fill longer gaps from a neighboring station, or make sure the event lies outside them.

.. _axqua-hydrology-weather-short:

``The weather ends at ... s, the run at ... s``
    After the end of the weather series there is no wind and no evaporation. Extend the series to the end of the run.

.. _axqua-hydrology-wind-strong:

``The wind reaches ... m/s at 10 m``
    Above 40 m/s, check the unit: m/s, not km/h.

.. _axqua-hydrology-evaporation-high:

``Evaporation reaches ... mm/h``
    Open water rarely evaporates more than 1.5 mm in an hour. Check the unit of ``et0`` or ``evaporation``: mm/h, not mm/day.

.. _axqua-hydrology-soil-texture-mismatch:

``Soil zone ... is ... with Ks = ... mm/h; Rawls et al. (1983) give ...``
    The conductivity of a zone differs by more than a factor of ten from the mean of its texture class. That can be right for a measured soil; often it is a unit: Ks is in mm/h, and 1 cm/h is 10 mm/h, 1e-6 m/s is 3.6 mm/h.

.. _axqua-hydrology-initial-moisture-default:

``No initial water content is given``
    The soil starts at an effective saturation of ``initial_saturation`` (0.3). The runoff of a storm depends strongly on the water content at the start: give a measured value, the ERA5-Land value of the event (data wizard), or ``theta_i`` per zone.

.. _axqua-hydrology-closed-catchment:

``The case has no outflow line: all rain stays in the catchment``
    Right for a closed depression; otherwise draw an outflow line on the outline across the outlet of the catchment (page *Liquid boundaries* of the case settings).

.. _axqua-hydrology-free-outlet:

``A free outlet holds only where the flow leaves supercritical``
    A free outlet prescribes nothing. At a slower outlet the water fills up into a pond, or the finite-element kernel becomes unstable, and the finite-volume kernel lets water in wherever the velocity at the outflow line points into the domain. Use ``normal_depth`` unless the outlet is steep and smooth, and ``overfall`` at the lower edge of a field over which the terrain falls away (:ref:`hydrology-outlet`).

.. _axqua-hydrology-river-without-outlet:

``Water flows into the catchment through an inflow line, but every outflow line is free or an overfall``
    The case has a river that flows through the catchment: an inflow line brings a discharge into the model. A free outflow line or an overfall holds no level, so the river leaves the model as over a brink, and its water level drops toward the outflow line far more than in nature. Give the outflow line of the river its own outlet in the column ``Outlet`` of the liquid boundaries: ``normal_depth``, or ``elevation`` where the river flows into a lake or a larger river. The other outflow lines, for example the edges of a field, keep the outlet of the case (:ref:`hydrology-outlet`).

.. _axqua-hydrology-sediment-undecided:

``The case does not transport sediment``
    The case in hydrology mode has no block ``morphodynamics``, so the hydrology run computes water only. The runoff of a catchment transports soil, and how much of it reaches the outlet or a river is often the question of the study, so aXqua strongly recommends sediment transport in the hydrology mode. Open the *Sediment transport wizard...* on the sub-tab *Simulations > Hydrology*, which recommends a setup for the soil and the slope of the catchment (:ref:`hydrology-sediment`). To keep the case hydraulic only, untick *Transport sediment* in the wizard and save: the case then says ``enabled: false`` and the checkup no longer asks.

.. _axqua-hydrology-sediment-out-of-range:

``A class of ... mm is coarser than the 2 mm ...`` or ``... is finer than the gravel and coarse sand ...``
    The bed-load formula does not fit the grain size of a sediment class: van Rijn (1984) derived his formula for sand of 0.2 to 2 mm, Meyer-Peter and Müller (1948) theirs for gravel and coarse sand. Choose the formula the message names, or let the *Sediment transport wizard...* recommend one (:ref:`hydrology-sediment`).

.. _axqua-hydrology-soil-sediment-classes:

``Soil zone ... is ... % of a kind the sediment classes do not have``
    The case's sediment classes are all non-cohesive (or all cohesive), and a soil zone is made largely of the other kind, so its silt and clay erode like sand (or its sand like clay). That happens when the classes were set up for one soil and the soil table describes several. Set them up for the soil zones (*Sediment transport wizard...*, choice *The soil zones of the case*, or ``axqua hydrology sediment <case> --soil zones``): where the zones fall under different rules, both a cohesive and a non-cohesive class are set up (:ref:`soil zones <hydrology-soil-sediment>`).

.. _axqua-hydrology-soil-sediment-unused:

``The soil table gives sediment columns ..., but the case transports no sediment``
    The columns of the soil table that describe what a zone can lose to erosion (``sand``, ``silt``, ``clay``, ``fraction_<n>``, ``layer_thickness`` and the cohesive parameters) are read only with sediment transport. Switch it on, or leave the columns out.

.. _axqua-hydrology-finite-elements:

``The finite-element kernel lets thin films drain slowly``
    TELEMAC validates rainfall-runoff with its finite-volume kernel and the hydrostatic reconstruction of Chen and Noelle (``hydrology.kernel: finite-volumes``).

.. _axqua-hydrology-drain-short:

``The run ends ... s after the rain``
    Water from the far end of the catchment does not reach the outlet before the end of the run, so the recession of the hydrograph is cut off. Raise ``hydrology.drain_time``.

.. _axqua-hydrology-large-mesh:

``The mesh will have about ... elements``
    More than two million triangles take long to compute. Raise ``mesh.default_size`` or the edge lengths of the mesh zones, and refine where it matters.

.. _axqua-hydrology-flow-across-wall:

``... % of the catchment drains across the outline where it is a wall``
    The outline does not follow the drainage divide there: the terrain slopes out of the domain under a wall, and the water collected upslope ponds against it. Make those stretches outflow lines, or move the outline to the divide (:ref:`hydrology-outlet`).

.. _axqua-hydrology-depressions:

``The terrain holds ... closed depressions``
    A depression keeps the rain until it is full. That is right for a pond and wrong where the terrain model blocks a culvert or the opening of a bridge: cut those openings into the terrain model, for example as a structure (:ref:`case-geodata`).

.. _axqua-hydrology-terrain-unreadable:

``The terrain model could not be analyzed``
    The terrain analysis of the checkup failed, usually because the terrain model does not cover the outline. The build itself names the problem in more detail.

Profile of this computer
------------------------

The check of the profile (*Check* on the *Configuration* tab, or ``axqua profile check``) and the check of an existing installation in the *Setup Wizard* (``axqua profile inspect``) report the following warnings. The plugin shows each of them as an orange triangle next to the entry concerned. A click on the triangle opens the message. A warning does not prevent saving the profile.

.. _axqua-environment-solver-unbound:

``no environment script is set for ..., so simulations with it cannot be started``
    The profile does not state where TELEMAC or OpenFOAM is installed. Select the installation folder or the environment script of the installation in the profile editor (:ref:`solver-bindings`). Leave both entries empty if the program is not used on this computer.

``the installation folder of ... holds several environment scripts`` or ``no environment script of ... was found in the installation folder``
    The profile names the installation folder of a simulation code and no environment script, and aXqua cannot determine the script from the folder. A TELEMAC installation can contain one environment script per compiler configuration. Select the environment script itself in the profile editor.

.. _axqua-environment-installation-missing:

``the installation folder of ... does not exist``
    The profile names a folder that is not on this computer, for example because the program was moved or removed. Select the folder again in the profile editor, or clear the entry. A program whose environment script or program file is entered in the profile keeps working.

.. _axqua-environment-installation-mismatch:

``the environment script of ... is not in the installation folder entered for it`` or ``the program of ... is not in the installation folder entered for it``
    The two entries of a program point to different installations. aXqua uses the environment script or the program file, and the folder has no effect. Select the folder to which the file belongs, or clear the folder.

.. _axqua-config-unknown-entry:

``this version of aXqua does not know the entry ...; it is kept as it is and not used``
    The profile contains an entry that the installed version of aXqua does not know. If a newer version of aXqua or of the plugin wrote the entry, update aXqua, and the entry takes effect. If the entry is a typing error in a profile that was edited by hand, the message names the entry that is probably meant. Correct the name in the profile file. The remaining entries of the profile are used in either case, and saving the profile keeps the entry.

.. _axqua-environment-ambient:

``the variables of ... were already set before its environment script ran``
    The terminal or QGIS session already contained the settings of the simulation program before aXqua loaded the environment script, typically because a system-wide startup file loads them. A job does not inherit these settings. Verify that the environment script of the profile alone sets up the installation, in particular if several versions of the program are installed.

.. _axqua-environment-too-many-processes:

``... processes are requested for ..., but this computer has ... logical cores``
    More processes than processor cores slow a simulation down. Reduce the number of processor cores in the profile.

.. _axqua-environment-openfoam-version:

``this is OpenFOAM ...; aXqua writes input files for v2406 or v2606``
    The environment script belongs to another OpenFOAM release. aXqua writes its input files for the releases v2406 and v2606 of OpenCFD, and other releases may reject them (:ref:`engines-openfoam-releases`). Enter the environment script of OpenFOAM v2406 or v2606 in the profile.

.. _axqua-environment-module-missing:

``... has no ..., so ... will not work``
    The installation works, but a part of it that one aXqua module needs is missing, for example GAIA or TELEMAC-3D in a TELEMAC build, or Olsen's sediDriftFoam2 or the stage-discharge outflow boundary of the BAW in an OpenFOAM installation. Every other module works. The message names the module that does not. If it is needed, build TELEMAC with the missing module, or install OpenFOAM with the *Setup Wizard* (*Install OpenFOAM*), which compiles the sediment solvers and the outflow boundary and enters its ``shell-rc.sh`` in the profile (:ref:`install-openfoam`).

.. _axqua-environment-gpu-build-for-cpu:

``this OpenFOAM is a build for the GPU (...), bound as the installation that runs on processor cores``
    The profile names an OpenFOAM that was compiled for the graphics card (its ``WM_COMPILER`` is ``Nvidia-gpu`` or ``Amd-gpu``) as the installation for runs on the processor cores. The build for GPUs belongs in the entry ``openfoam_gpu`` of the profile and runs one process only, so a run on several cores, the calibration and the validation need an OpenFOAM v2406 or v2606 under ``openfoam``. Runs on GPUs are not yet available as a tested feature.

.. _axqua-environment-unusual-script:

``... is not named like an environment script of ...``
    The selected file does not have the name of an environment script: ``pysource.<configuration>.sh`` in the folder ``configs`` of TELEMAC, ``etc/bashrc`` of OpenFOAM, or ``shell-rc.sh`` of the OpenFOAM installation of aXqua. aXqua still loads it and reports what it finds. Verify that the file is the script that sets up the installation and not, for example, a script of another program.

Installation of the simulation software
---------------------------------------

The *Check* tab of an installation wizard, the *Installation* tab of a finished installation, and ``axqua install plan`` report the following warnings. An installation can be started with a warning.

.. _axqua-install-packages-missing:

``... of ... system packages are not installed``
    The installation requires packages of the operating system that are missing. The message lists only the missing ones and gives the one ``apt-get`` command that installs them, which requires administrator rights. Click *Run fixes* in the wizard, or *Copy the command* and run it in a terminal or send it to an administrator, then click *Check again* (:ref:`User rights <install-user-rights>`). The complete package lists are in :ref:`install-system-packages`.

    With an OpenFOAM that is installed already (v2406 or v2606), the listed packages are the ones for compiling OpenFOAM itself, which this installation does not do. It compiles only Olsen's solvers and the library of the BAW, which need the commands ``git``, ``gcc``, ``g++``, ``make``, ``flex``, ``bison``, ``cmake`` and ``mpirun`` (the packages ``build-essential``, ``flex``, ``bison``, ``cmake``, ``git``, ``openmpi-bin`` and ``libopenmpi-dev``). The installer checks these commands before it builds anything and stops with ``Missing ...`` if one is absent, so the installation can be started with this warning.

.. _axqua-install-newer-system:

``... is newer than the releases the installers were written for, so the installer of ... is used``
    The operating system is a newer release of Debian, Ubuntu or Linux Mint than the installer scripts were written for, for example Debian 14, Ubuntu 26.04 or Linux Mint 23. aXqua then uses the installer of the newest release of the same family: the one of Debian 13 for Debian and Linux Mint Debian Edition, and the one of Ubuntu 24.04 for Ubuntu and Linux Mint. The installer scripts check no release themselves, and the package lists of the scripts were compared with Ubuntu 26.04 (December 2026): the only package these releases no longer offer and the TELEMAC installation names is ParMETIS, which TELEMAC does not use, so the *Check* tab mentions it in a note. On Ubuntu 26.04 and Debian testing, VisIt's build lacks the library ``libxml2.so.2``, which aXqua adds to VisIt's own folder during the installation, without changing the system. It takes the library from the latest security update of Ubuntu 24.04 or Debian 12. The installations themselves were not tested on these releases. If one stops with an error, *Report issue* on the *Installation* tab sends the end of its log.

.. _axqua-install-packages-unavailable:

``the package sources of this system do not offer: ...``
    The operating system does not know a package that the installer names, typically because the system is older or newer than the one the installer was written for. The installation may still work if another package provides the same files. Otherwise an administrator has to add a package source.

.. _axqua-install-packages-unknown:

``the list of system packages could not be read from the installer``
    aXqua reads the list of required packages from the installer script and did not find it in this version of the script. The installation can be started. It stops with a message of its own if a package is missing.

.. _axqua-install-little-space:

``... GiB are free in ...; the installation needs about ... GiB``
    The drive of the installation folder may be too small. Select a folder on a drive with more free space on the *Settings* tab of the wizard.

.. _axqua-install-folder-in-home:

``... is inside your home folder, which other users usually cannot open``
    An installation for all users was given a folder inside your home folder. Other user accounts usually have no access to a home folder, so they could not run the programs. Select a folder outside of it, such as ``/opt/openfoam-sediment-v2406``.

.. _axqua-install-folder-exists:

``... exists already`` or ``... holds an installation of this installer, which is continued``
    The installation folder contains an earlier installation. The installer continues with it: it keeps what is downloaded and builds the program again. Select another folder to leave the earlier installation untouched.

.. _axqua-install-compiles-openfoam:

``no OpenFOAM ... was found on this computer, so it is compiled from its source code``
    No OpenFOAM of the selected release (v2406 or v2606) was found. Compiling OpenFOAM takes several hours and about 20 GB. If that release is installed, select its file ``etc/bashrc`` on the *Settings* tab of the wizard. A packaged OpenFOAM of OpenCFD (``openfoam2406-default`` or ``openfoam2606-default``), which an administrator installs in a few minutes, avoids the compilation (:ref:`install-openfoam`).

.. _axqua-install-paraview-missing:

``ParaView is not installed``
    The wizards use the ParaView package of the operating system, and it is not installed. VisIt is installed all the same. Install the system packages listed on the *Check* tab, or enter another ParaView in the profile editor (:ref:`install-paraview`).

.. _axqua-install-visit-missing:

``VisIt was not installed, so it was not entered in the profile``
    OpenFOAM and the sediment solvers are installed and entered in the profile, but the installer did not leave VisIt where aXqua expects it. The simulation software works without VisIt. Install VisIt alone with the wizard for ParaView and VisIt on the *Configuration* tab, or with ``axqua install start postprocessors`` (:ref:`install-visit`).

.. _axqua-install-step-incomplete:

``'Download the input files of the example cases' did not complete``
    TELEMAC is installed and works, but the input files of its example cases were not downloaded completely. The message quotes the last lines of the installation log. The usual cause is the download server of TELEMAC, which refuses further requests for a while after many downloads from one network (``Rate limit exceeded``, ``error: 429``). Repeat the download later with the command that the message names, ``axqua install telemac-examples <folder>``. It fetches only the files that are still missing.

.. _axqua-install-not-bound:

``the installation could not be entered in the profile``
    The program is installed, but the profile of the computer could not be written, typically because the existing profile contains an error, or because another installation was writing the profile at the same moment and did not finish. The message lists the entries. Open the profile editor on the *Configuration* tab, correct the profile, and enter them there (:ref:`plugin-profile`).

Simulation software
-------------------

``NOTE: already present in the ambient environment``
    The variables of a simulation code were already set in the terminal before aXqua read the environment script. A job does not inherit the settings of a terminal. Verify that the solver binding names the correct environment script (:ref:`solver-bindings`). Otherwise, a simulation may work in the terminal and fail as a job.
