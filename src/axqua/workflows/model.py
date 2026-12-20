"""What a workflow is made of: phases, steps, and what a step asks the user to do."""

from __future__ import annotations

from dataclasses import dataclass, field

from axqua.core.errors import ConfigError


class WorkflowError(ConfigError):
    """A workflow, a step or a choice that does not exist or cannot be set."""


#: What a step can open in the plugin: a tab (``section`` or ``section-sub``), the page of the case settings with a block, a window, or nothing (work outside of the computer).
ACTION_KINDS = ("tab", "settings", "window", "none")


@dataclass(frozen=True)
class Action:
    """The button of a step."""

    kind: str = "none"
    target: str = ""
    label: str = ""

    def as_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "target": self.target, "label": self.label}


@dataclass(frozen=True)
class Step:
    """One step of a workflow.

    ``text`` is what the plugin shows, with the names of buttons and tabs between single asterisks. ``done`` names the test of :data:`axqua.workflows.state.TESTS` that recognizes the finished step in the files of the case; a step without one is finished when the user says so. ``jobs`` are the kinds of jobs that do the step, so the plugin can show that it is running. ``needs`` are the steps it builds on. A step with ``before_data`` prepares a survey, so it is not needed where measurements are at hand. A step with ``needs_data`` is pointless where nothing can be measured, because the structure is only planned.
    """

    key: str
    title: str
    text: str
    action: Action = field(default_factory=Action)
    done: str = ""
    needs: tuple[str, ...] = ()
    before_data: bool = False
    needs_data: bool = False
    optional: bool = False
    jobs: tuple[str, ...] = ()


@dataclass(frozen=True)
class Phase:
    """Steps that belong together. A phase that is a ``goal`` counts only where the user chose it."""

    key: str
    title: str
    text: str
    steps: tuple[Step, ...]
    goal: bool = False


@dataclass(frozen=True)
class Workflow:
    """A workflow for one kind of water body."""

    key: str
    numeral: str
    title: str
    summary: str
    #: When to choose this workflow, and which one to choose otherwise.
    fits: str = ""
    phases: tuple[Phase, ...] = ()
    #: Whether the water body may only be planned, so that nothing can be measured in it.
    plannable: bool = False

    @property
    def available(self) -> bool:
        """A workflow without steps is announced, and not yet available."""
        return bool(self.phases)

    @property
    def page(self) -> str:
        """The page of the documentation that describes the workflow."""
        return f"workflows/{self.key}" if self.available else "workflows/index"

    @property
    def steps(self) -> tuple[Step, ...]:
        return tuple(step for phase in self.phases for step in phase.steps)

    @property
    def goals(self) -> tuple[Phase, ...]:
        return tuple(phase for phase in self.phases if phase.goal)

    def step(self, key: str) -> Step:
        for step in self.steps:
            if step.key == key:
                return step
        raise WorkflowError(f"the workflow {self.title!r} has no step {key!r}", subject=key, remedy="Its steps: " + ", ".join(step.key for step in self.steps))

    def label(self, step: Step | None = None) -> str:
        """The label in the documentation of the workflow, or of one of its steps."""
        return f"workflow-{self.key}-{step.key}" if step is not None else f"help-workflow-{self.key}"

    def as_dict(self) -> dict:
        return {"key": self.key, "numeral": self.numeral, "title": self.title, "summary": self.summary, "fits": self.fits, "available": self.available, "page": self.page, "plannable": self.plannable,
                "label": self.label() if self.available else "help-workflows",
                "goals": [{"key": phase.key, "title": phase.title, "text": phase.text} for phase in self.goals]}
