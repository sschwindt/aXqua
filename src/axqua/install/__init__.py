"""Installing the simulation programs: TELEMAC, OpenFOAM, ParaView and VisIt.

aXqua does not include installers of its own. It runs the published installer scripts
(:data:`axqua.install.recipes.REPOSITORY`) at the version it was tested with, and adds
what an installation started by a click needs: it detects the operating system
(:mod:`.host`), says beforehand what will happen and what is missing (:mod:`.recipes`),
runs the installation as a process that outlives the window that started it, and enters
the result in the profile of this computer (:mod:`.runner`).

``axqua install`` is the command (:mod:`axqua.installcli`); the installation wizards of
the QGIS plugin call it.
"""

#: The version of TELEMAC that an installation builds, on Linux (passed to the installer
#: scripts, whose own default is older) and in Windows itself. v9.1.2 is the bugfix
#: release of 2026-10-01 after v9.1.1, with which aXqua was developed and tested (the
#: user's order of 2026-12-09); the scripts build both the same way.
TELEMAC_TAG = "v9.1.2"
