.. _install-remote-ssh:

Installation over ssh without administrator rights
==================================================

This page installs aXqua on a remote Linux computer of the Debian family (Debian 12 or 13, Ubuntu 24.04, Linux Mint 22, or a newer release of them) through ``ssh``, for a user without administrator rights (no ``sudo``). Everything is installed into the home folder of that user. The page assumes that:

* QGIS 3.44 or newer is installed on the remote computer,
* an administrator has installed the system packages that aXqua and the simulation software require (compilers, MPI, graphics libraries; the lists are in :ref:`install-system-packages`), or can be asked to install them, and
* the ``ssh`` server of the remote computer allows X forwarding, so that the windows of programs on the remote computer open on the local screen.

Replace ``<user>`` and ``<host>`` with the user name and the name or IP address of the remote computer. Every block of commands is typed into the terminal of the ``ssh`` connection, unless the text says otherwise.

Connect with X forwarding
-------------------------

The local computer needs an X server to show the windows of the remote computer. A Linux desktop has one; macOS needs XQuartz, and Windows an X server such as VcXsrv or MobaXterm. Open a terminal on the local computer and connect:

.. code-block:: bash

   ssh -X <user>@<host>

The option ``-X`` forwards the windows of the remote programs to the local screen. ``-C`` additionally compresses the connection, which makes QGIS faster over a slow network (``ssh -XC <user>@<host>``). If QGIS windows do not open with ``-X``, try ``-Y`` (trusted forwarding). Check that forwarding works:

.. code-block:: bash

   echo $DISPLAY        # prints something like localhost:10.0

An empty line means that X forwarding is off: either the connection was opened without ``-X``, or the ``ssh`` server does not allow it (``X11Forwarding no``), which only the administrator can change. Without X forwarding, the backend and the simulation software can still be installed from the terminal, but QGIS and the plugin cannot be used.

Check the remote computer
-------------------------

The following checks show whether the remote computer is ready. None of them changes anything.

**QGIS and free space:**

.. code-block:: bash

   qgis --version       # QGIS 3.44 or newer
   df -h ~              # free space of the home folder, column Avail

The home folder needs a few GB for Miniforge and aXqua (several more for the Bayesian calibration, which installs PyTorch), about 2.5 GB for TELEMAC, and about 20 GB for OpenFOAM compiled from its source code. On a computer of an institution, the home folder may have a quota that is smaller than the free space of the disk; ``quota -s`` shows it where quotas are used.

**Graphics libraries of the mesh generator:** gmsh requires graphics libraries of the operating system, also when it meshes without a window. The following loop prints every library that is missing, and nothing when all of them are installed:

.. code-block:: bash

   for lib in libGLU.so.1 libGL.so.1 libXrender.so.1 libXcursor.so.1 libXfixes.so.3 libXext.so.6 libXft.so.2 libfontconfig.so.1 libXinerama.so.1 libgomp.so.1; do /sbin/ldconfig -p | grep -qF "$lib" || echo "missing: $lib"; done

``ldconfig`` is called with its folder ``/sbin`` because on Debian that folder is not on the search path of a user without administrator rights, and a plain ``ldconfig`` would report ``command not found``. If a library is missing, ask the administrator to install the graphics libraries of gmsh listed in :ref:`install-system-packages`.

Install the aXqua program (backend)
-----------------------------------

Without administrator rights, the package ``python3-venv`` cannot be installed, so the program goes into a Python environment of Miniforge in the home folder, which requires no administrator rights. If ``ls ~/miniforge3`` lists a folder, Miniforge is installed already: skip the lines ``curl`` and ``bash`` below and run the others.

.. code-block:: bash

   cd ~
   curl -L -O "https://github.com/conda-forge/miniforge/releases/latest/download/Miniforge3-$(uname)-$(uname -m).sh"
   bash "Miniforge3-$(uname)-$(uname -m).sh" -b -p ~/miniforge3
   ~/miniforge3/bin/conda init bash
   ~/miniforge3/bin/mamba shell init --shell bash --root-prefix ~/miniforge3
   ~/miniforge3/bin/conda config --set auto_activate_base false
   source ~/.bashrc

What the lines do:

* ``curl`` downloads the installer for the processor of the remote computer. Where ``curl`` is missing, ``wget`` with the same address does the same.
* ``bash ... -b -p ~/miniforge3`` installs Miniforge without questions into ``~/miniforge3``, and therefore does not set up the shell. The two ``init`` lines do that: ``conda init`` for ``conda activate``, and ``mamba shell init`` for ``mamba activate``. Without the second, ``mamba activate`` fails with ``Shell not initialized``, and the next ``pip install`` installs aXqua into the wrong environment.
* ``auto_activate_base false`` keeps a new terminal free of any environment, which QGIS requires (see below).

Then create the environment and install aXqua:

.. code-block:: bash

   mamba create -n axqua-env python=3.12
   mamba activate axqua-env
   pip install axqua
   axqua --version
   which axqua

After ``mamba activate``, the prompt begins with ``(axqua-env)``. ``which axqua`` prints ``/home/<user>/miniforge3/envs/axqua-env/bin/axqua``; a path without ``envs/axqua-env`` means that ``pip`` installed aXqua into another environment. For the Bayesian calibration, also run ``pip install "axqua[calibration]"`` (installing the CPU version of PyTorch first saves several GB, see :doc:`qgis-plugin`).

.. note::

   Where ``python3 -c "import ensurepip"`` prints no error, the package ``python3-venv`` is installed, and the route without Miniforge in :doc:`qgis-plugin` works as well. ``python3 -m venv --help`` is no test for the package: it also works without it, and only the creation of the environment fails.

Install the aXqua plugin
------------------------

QGIS of the operating system does not start correctly from a terminal in which a conda environment is active: its Python then reads the libraries of the environment, QGIS reports ``Couldn't load SIP module`` and disables Python, and with it every plugin. Leave the environment before QGIS is started:

.. code-block:: bash

   mamba deactivate
   echo $CONDA_PREFIX   # must print an empty line; otherwise, run mamba deactivate again
   qgis &

The QGIS window opens on the local screen. Install the plugin as described in :doc:`qgis-plugin`: *Plugins > Manage and Install Plugins*, search for **aXqua**, *Install Plugin*. QGIS installs plugins into the profile folder of QGIS in the home folder, so no administrator rights are required.

If the remote computer cannot reach the QGIS plugin repository, download the plugin ``axqua-qgis-<version>.zip`` of a `release on GitHub <https://github.com/sschwindt/aXqua/releases>`_ on the local computer, copy it to the remote computer with a terminal of the **local** computer, and select it with *Install from ZIP* in the same window of QGIS:

.. code-block:: bash

   scp axqua-qgis-<version>.zip <user>@<host>:~/

Then connect the plugin to the program: open the aXqua panel and click *Check* on the *Configuration* tab. The plugin finds the program in the conda environments of the home folder by itself. If it does not, enter the path that ``which axqua`` printed in *aXqua > Settings* and click *Test* (:ref:`find-the-axqua-path`).

Keep jobs running after the connection is closed
------------------------------------------------

A closed ``ssh`` connection ends QGIS and every program started in its terminal. What aXqua starts outlives the connection in one of two ways:

* **Jobs** started from the plugin, such as simulations and calibrations (:ref:`plugin-job-execution`), run as services of the user's service manager of systemd. Without further settings, systemd stops this service manager, and every job in it, about ten seconds after the last connection of the user is closed.
* **Installations**, and jobs with the launcher ``posix``, are detached programs. They outlive the connection unless the computer ends every program of a user at the logout.

**Lingering** keeps the service manager running, and every user can switch it on for their own account without administrator rights:

.. code-block:: bash

   loginctl enable-linger
   loginctl show-user "$USER" --property=Linger      # must print Linger=yes

With ``Linger=yes``, jobs started from the plugin outlive the connection. If ``enable-linger`` is refused, the administrator has restricted it. Then either ask the administrator to run ``loginctl enable-linger <user>``, or let aXqua run jobs as detached programs: set ``launcher`` in the ``jobs`` block of the profile to ``posix`` (:ref:`plugin-job-execution`), or type ``export AXQUA_LAUNCHER=posix`` in the terminal before ``qgis &``. If ``systemctl --user is-system-running`` prints ``Failed to connect to bus``, the computer has no service manager for users, and aXqua runs every job as a detached program without any setting.

**Test for detached programs:** The following lines start a program that waits for ten minutes, detached like an installation, and then close the connection:

.. code-block:: bash

   setsid sleep 600 > /dev/null 2>&1 < /dev/null &
   exit

After one minute, connect again with ``ssh <user>@<host>`` and check that the program still runs:

.. code-block:: bash

   pgrep -u "$USER" -f "sleep 600"      # prints a number

The program ends by itself after ten minutes. A number means that installations, jobs with the launcher ``posix``, and the screen sessions described below outlive the connection. No number means that the computer ends every program of the login at the logout (the setting ``KillUserProcesses`` of systemd). Programs of the service manager are exempt from this setting, so with ``Linger=yes``:

* jobs started from the plugin still outlive the connection, as long as the launcher is not ``posix``, and
* an installation outlives it only when it is started in a screen session that belongs to the service manager (see below), with ``axqua install start telemac --foreground``. An installation started from the wizard in QGIS ends with the connection.

Without lingering, nothing outlives the connection on such a computer: keep the connection open while a job or an installation runs, or ask the administrator.

**Terminal commands in a screen session:** A command typed in the terminal runs only as long as the connection, for example a script of a case (``python run_Bayes_cal.py``) or an installation followed with ``--foreground``. The program ``screen`` keeps a terminal session running on the remote computer after the connection is closed: the session is sent to the background and fetched again later, also from a new connection. Check whether ``screen`` is installed:

.. code-block:: bash

   command -v screen    # prints a path when screen is installed

If it prints nothing, install ``screen`` from conda-forge into an environment of its own, which requires no administrator rights, and link the program into the folder ``~/.local/bin``:

.. code-block:: bash

   mamba create -n screen -c conda-forge screen
   mkdir -p ~/.local/bin
   ln -s ~/miniforge3/envs/screen/bin/screen ~/.local/bin/screen

At the login, Debian, Ubuntu and Linux Mint put ``~/.local/bin`` on the search path when the folder exists, so connect again: ``command -v screen`` then prints ``/home/<user>/.local/bin/screen``. If it still prints nothing, add the folder to the search path once with ``echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc`` and connect again.

The ``screen`` of the operating system keeps its sessions in ``/run/screen`` and the one of conda-forge in ``~/.screen``, so neither of them sees the sessions of the other. Always use the same one.

.. list-table::
   :header-rows: 1
   :widths: 32 68

   * - Command or keys
     - Function
   * - ``screen -S axqua``
     - Start a new session with the name ``axqua``. In the session, activate the environment (``mamba activate axqua-env``) and start the command.
   * - ``systemd-run --user --scope screen -S axqua``
     - The same, for a computer on which the test above printed no number. With ``Linger=yes``, the session then belongs to the service manager and outlives the connection.
   * - :kbd:`Ctrl+A`, then :kbd:`D`
     - Send the session to the background (detach). The command continues, and the connection can be closed.
   * - ``screen -ls``
     - List the sessions, for example ``2425030.axqua (Detached)``. The number before the name is the id of the session.
   * - ``screen -r axqua``
     - Fetch the session again (reattach), by its name or by its id (``screen -r 2425030``).
   * - ``screen -d -r axqua``
     - Fetch a session that is still listed as ``(Attached)``, for example after the connection broke off. A plain ``screen -r`` refuses such a session with ``There is no screen to be resumed``.
   * - :kbd:`Ctrl+A`, then :kbd:`Esc`
     - Scroll through earlier output with the arrow keys. :kbd:`Esc` returns to the command.
   * - ``exit``
     - End the session, typed in the session after the command has finished.

A screen session does not keep two things running. QGIS shows its windows on the local screen only through the connection, so it ends with the connection also in a screen session; start it again after connecting again. The jobs started from the plugin run outside the session, so for them lingering decides, as described above.

Install the simulation software
-------------------------------

Open the *Setup Wizard...* of TELEMAC on the *Configuration* tab, as described in :doc:`simulation-software`, with two rules for a computer without administrator rights:

* Keep *Install for* at *Me only*. *All users of this computer* requires the password of an administrator.
* On the *Check* tab, the box *REQUIRED USER ACTIONS in TERMINAL:* must be empty. If it lists missing packages, do not click *Run fixes*, which asks for a password that you do not have. Click *Copy the command* instead, send the command to the administrator, and click *Check again* after the administrator has installed the packages.

Then click *Install*. The installation is a process of its own, so QGIS and the ``ssh`` connection can be closed while it runs, where the test for detached programs above printed a number. Where it printed none, install from the terminal in a screen session of the service manager instead (see above). To see its progress, connect again, start QGIS and open the wizard again. OpenFOAM and the postprocessors are installed in the same way.

The same installation without QGIS, for example over ``ssh`` without X forwarding, is one command per program (:doc:`../automation/terminal-syntax`). Where the test for detached programs above printed a number, the installation runs on after the connection is closed. To follow it with ``--foreground`` beyond the connection, type the commands in a screen session; where the test printed no number, start that session with ``systemd-run --user --scope`` and type ``axqua install start telemac --foreground`` in it (see above). Start QGIS afterwards from a new connection, or type ``mamba deactivate`` first:

.. code-block:: bash

   mamba activate axqua-env
   axqua install                              # what is installed where
   axqua install plan telemac                 # missing system packages and the command for the administrator
   axqua install start telemac                # installs for this user only, as a detached program
   axqua install status telemac --tail 20     # progress, also after connecting again

Check the installation
----------------------

Click *Check* on the *Configuration* tab. The box *Simulation & postprocessing software* now shows the installation folders in the home folder in dark green, and the profile of the computer names them (:doc:`plugin-setup`). The Isar example tests the whole chain in a few minutes (:ref:`Example case <help-example-case>`):

.. code-block:: bash

   mamba activate axqua-env
   axqua example get example-isar --folder ~/axqua-examples

Its guide ``README.md`` explains every step from the build to the result in QGIS.
