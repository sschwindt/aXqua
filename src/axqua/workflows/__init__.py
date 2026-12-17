"""Guided workflows: from the first layer to a validated model, step by step.

A workflow is a list of steps for one kind of water body (:mod:`.catalog`). It computes nothing of its own: every step names a function of aXqua that exists, says why it is needed, and where the plugin offers it. How far a case has come is read from the case and its files (:mod:`.state`), so that a step done in a terminal counts like one done in the plugin.

The package reads no geodata and imports no numerical library, because the plugin asks for the state of a workflow after every change of a case.
"""

from __future__ import annotations

from axqua.workflows.catalog import WORKFLOWS, get
from axqua.workflows.model import Action, Phase, Step, Workflow, WorkflowError

__all__ = ["Action", "Phase", "Step", "WORKFLOWS", "Workflow", "WorkflowError", "get"]
