.. _help-workflows:

Workflow Templates
==================

The section :doc:`../usage/index` describes what each function of aXqua does. This section describes the order in which to use the functions for a given task, for example a flood simulation of a river reach for which no measurements exist yet. Each workflow template leads from the first geodata layer to a model whose results can be defended, and it can be left at any step: a project that needs water depths at one discharge ends with the steady simulation, and another one continues to floods, water temperature or sediment transport.

Choose the workflow that fits the water body:

.. list-table::
   :header-rows: 1
   :widths: 8 34 58

   * -
     - Workflow
     - Water body
   * - I
     - :doc:`river`
     - River reaches without considerable concrete structures and without pressurized flow.
   * - II
     - :doc:`structures`
     - Rivers and channels with prominent concrete structures or pressurized flow, where the flow at the structure is the question.
   * - III
     - :doc:`reservoir`
     - Reservoirs and lakes whose water cannot be waded, surveyed from a boat, with layers of warm and cold water and turbid inflows in 3D. Estuaries, with the tide and the salt of the sea, are not yet available.
   * - IV
     - :doc:`catchment`
     - Fields, slopes and catchments whose runoff comes from the rain that falls on them: infiltration, runoff and soil erosion of single storms.
   * - V
     - :doc:`ecohydraulics`
     - Rivers, structures and reservoirs that were simulated with workflow I, II or III: habitat of fish, stranding during hydropeaking, the way upstream, and restoration measures.

.. _workflow-window:

**In the plugin.** In the menu of QGIS, *Plugins > aXqua > Workflows* lists the workflows. An entry opens the window *Workflow* for the active case. On the left, the window lists the steps with their state; on the right, it explains the selected step, and its button opens the tab, the page of the case settings or the window in which the step is done. The window can stay open next to the panel while you work: when a job of the case ends, the window and the tabs read the case again.

.. figure:: ../img/gui-workflow.png
   :alt: The window Workflow with the steps of the river simulations, most of them done, and the explanation of the step that is running

   The window *Workflow* during the simulation of the surveyed flow. (1) The goals, which add steps to the workflow. (2) The steps with their states. (3) The explanation of the selected step. (4) The button that opens the place in aXqua where the step is done.

.. list-table::
   :header-rows: 1
   :widths: 20 80

   * - State
     - Meaning
   * - done
     - aXqua found the files of the finished step in the case, or you marked the step as done. A step finished in a terminal counts as well.
   * - next
     - The step to do next.
   * - open
     - The step can be done now.
   * - waiting
     - The step builds on another step that is not done yet. The window names it.
   * - running, queued
     - A job of the case does the step now, or the job waits for another one. Below the text of the step, the window shows the progress of the job.
   * - failed
     - The last job of the step failed. Select it in the job list and click *View logs* for the reason.
   * - not needed
     - The step prepares a survey, and measurements are available already. Or the step needs measurements, and nothing can be measured.
   * - skipped
     - You decided that the case does not need the step.

The choices at the top of the window adapt the workflow to the project. *Measurements are available already* removes the steps that prepare a survey. *Nothing can be measured* is offered by workflows II and III, for a structure or a reservoir that is only planned, and by workflow IV, for a catchment without any measured runoff, and removes the survey, the calibration and the validation. The check boxes under *Goals* add what is to be simulated beyond steady hydraulics. The workflow only guides: no tab or button of aXqua is locked because a step is open. The choices are stored next to the results of the case, in ``axqua-case/workflow-<case>.json``.

**In a terminal.** The same workflows are available without QGIS:

.. code-block:: text

   axqua workflow list
   axqua workflow start <case-file> --workflow river --goals unsteady
   axqua workflow status <case-file>
   axqua workflow set <case-file> --data-at-hand yes --skip survey-plan

``status`` lists the steps with their states and the name of each step in brackets. ``set`` changes the choices: ``--goals``, ``--data-at-hand``, ``--no-data``, ``--done`` and ``--undone`` for the steps that leave no file behind, and ``--skip`` and ``--unskip``.

.. toctree::
   :maxdepth: 2

   river
   structures
   reservoir
   catchment
   ecohydraulics
