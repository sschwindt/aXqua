"""Tabs generated from axqua's capability matrix, not from a hardcoded list.

``axqua case-status --json`` reports, per solver, every capability on three axes -
*implemented*, *configured*, *built/run*. Those **are** the tabs, and driving the UI from
them buys three things a hardcoded tab set cannot:

* a capability that is ``n/a`` for the chosen solver is **hidden**. OpenFOAM's free
  surface is inherently three-dimensional and transient, so a "Steady 2D" tab under
  OpenFOAM is not a missing feature but a category error, and showing it disabled would
  invite the user to go looking for the switch that turns it on;
* a capability that is ``no`` - not implemented *yet* - is **shown, disabled, with the
  reason**. That distinction is the entire reason the marker files report three values
  rather than two, and it is the difference between "axqua cannot do this" and
  "axqua cannot do this *here*";
* adding a capability or a whole solver to axqua surfaces in the plugin **with no
  plugin change**, which is the point of the registry.

Actions enable from ``configured``/``built``/``run`` rather than from the plugin's own
guess about what a case has done - so the button that submits a 3D run is live exactly
when a 2D result exists for it to hotstart from.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: Display order and titles. A capability absent from here still gets a tab (titled from
#: its own name), because the whole point is that axqua may grow one we have never
#: heard of.
TITLES = {
    "steady2d": "Steady 2D",
    "unsteady2d": "Unsteady 2D",
    "steady3d": "Steady 3D",
    "unsteady3d": "Unsteady 3D",
    "free_surface_3d": "Free surface (VOF)",
    "morphodynamics": "Morphodynamics",
    "mesh_convergence": "Mesh convergence",
    "vertical_convergence": "Vertical convergence",
    "calibration": "Calibration (BAL)",
    "gain_lose": "Gain-lose reach",
    "hydrology": "Hydrology (rainfall-runoff)",
    "water_temperature": "Water temperature",
}

ORDER = list(TITLES)

#: Which job kind a tab submits. Kept here rather than derived, because it is a UI
#: decision: several kinds may share a capability, and the tab picks the usual one.
PRIMARY_KIND = {
    "steady2d": "steady",
    "unsteady2d": "unsteady",
    "steady3d": "steady-3d",
    "unsteady3d": "unsteady",
    "free_surface_3d": "openfoam-run",
    "mesh_convergence": "mesh-convergence",
    "vertical_convergence": "vertical-convergence",
    "calibration": "calibration",
    "hydrology": "hydrology",
}

#: The kind that *builds* what the tab then runs, where the two differ.
BUILD_KIND = {
    "steady2d": "preprocessing",
    "unsteady2d": "unsteady",
    "steady3d": "build-3d",
    "unsteady3d": "build-3d",
    "free_surface_3d": "openfoam-build",
    # a hydrology case is built by the same build as any TELEMAC case
    "hydrology": "preprocessing",
}

#: Where one solver does something else under the name of a capability than the others.
#: Morphodynamics is the coupled simulation with GAIA for TELEMAC, which is part of the
#: hydraulic runs, and a simulation of its own for OpenFOAM: fine sediment over a bed
#: that stays in place. Looked up before the tables above, by (solver, capability).
BY_SOLVER = {
    ("openfoam", "morphodynamics"): {
        "title": "Fine sediment over a fixed bed",
        "kind": "openfoam-sediment",
        "build": "openfoam-sediment-build",
    },
    # the free-surface model with an inflow that follows the hydrograph of the case
    ("openfoam", "unsteady3d"): {
        "title": "Unsteady (hydrograph)",
        "kind": "openfoam-unsteady",
        "build": "openfoam-unsteady-build",
        "options": {},
        "configure": ("This case does not ask for a hydrograph in OpenFOAM yet. Switch on "
                      "Simulate a hydrograph with OpenFOAM in the case settings, on the "
                      "page OpenFOAM, choose the part of the hydrograph, and run the "
                      "unsteady 2D simulation of TELEMAC first."),
    },
    # the layers of warm and cold water, below the water surface of the 2D result
    ("openfoam", "water_temperature"): {
        "title": "Water temperature in three dimensions",
        "kind": "openfoam-temperature",
        "build": "openfoam-temperature-build",
        "configure": ("This case does not ask for the water temperature in OpenFOAM yet. "
                      "Switch on Simulate the water temperature with OpenFOAM in the case "
                      "settings, on the page OpenFOAM, and give the weather under Water "
                      "temperature on the page Hydraulic simulation. Run the steady 2D "
                      "simulation first."),
    },
    # the study of the OpenFOAM model is a kind of its own (it builds every level)
    ("openfoam", "mesh_convergence"): {
        "title": "Mesh convergence of the OpenFOAM model",
        "kind": "openfoam-mesh-convergence",
    },
    # at the discharges of the calibration situations, under a rigid lid that follows
    # TELEMAC results, which the job runs first
    ("openfoam", "calibration"): {
        "title": "Calibration of the OpenFOAM model (BAL)",
        "kind": "openfoam-calibration",
    },
}

#: Options a tab always sends with its run, because they are what makes the kind run
#: this capability and not its sibling. The unsteady kind runs in 2D unless told
#: otherwise, so the Unsteady 3D tab is that kind with the switch set. It used to be a
#: tab that said "no job kind" while the check box that did its job sat on another tab.
FIXED_OPTIONS = {"unsteady3d": {"mode_3d": True}}

NOT_IMPLEMENTED_REASON = (
    "axqua does not implement this for {solver} yet. It is a gap in axqua, not "
    "a limitation of your case.")
NOT_CONFIGURED_REASON = (
    "This case does not ask for {title} yet. Add the relevant block to the case file "
    "(see the annotated template) and refresh.")
#: A capability axqua implements without a job kind has no ``--kind`` the runner could
#: be given. Saying so is the honest answer; the alternative - which this used to do -
#: is an enabled tab with two buttons that cannot do anything. None of today's
#: capabilities is in that position any more (see :data:`PART_OF` and
#: :data:`FIXED_OPTIONS`), and a future one still gets this text rather than dead buttons.
NO_JOB_KIND_REASON = "{title} with {solver} cannot be started from the plugin yet."

#: What a TELEMAC capability that is set up in the case settings says while it is not,
#: in place of :data:`NOT_CONFIGURED_REASON`.
HOW_TO_CONFIGURE = {
    "hydrology": ("This case is not in hydrology mode. Switch on Hydrology mode in Case "
                  "settings, on the page Mesh configuration or Hydrology, and build the "
                  "case on the tab Preprocessing."),
    "calibration": ("A calibration needs measurements and something to vary. Select the "
                    "measurement files in the case settings, on the page Calibration and "
                    "validation, and click Calibration parameters... to see which "
                    "roughness zones and which other parameters the calibration varies."),
}
#: Why a case in hydrology mode does not offer a capability, in place of the advice to add a block: the block may well be in the case file, and the mode is what rules it out.
NOT_IN_HYDROLOGY_MODE = {
    "steady2d": ("A case in hydrology mode is driven by its rain and has no steady "
                 "simulation; its run is on the sub-tab Hydrology."),
    "unsteady2d": ("A case in hydrology mode runs the hydrographs of its inflow lines in "
                   "its hydrology run, on the sub-tab Hydrology."),
    "unsteady3d": ("A case in hydrology mode runs the hydrographs of its inflow lines in "
                   "its hydrology run, on the sub-tab Hydrology."),
    "steady3d": ("TELEMAC-3D starts from a steady 2D result, which a case in hydrology "
                 "mode does not have."),
    "vertical_convergence": ("TELEMAC-3D starts from a steady 2D result, which a case in "
                             "hydrology mode does not have."),
    "mesh_convergence": ("The mesh convergence study compares steady simulations, which a "
                         "case in hydrology mode does not have. The documentation, section "
                         "Hydrology, describes how to check its mesh instead."),
    "calibration": ("The calibration is not yet available for a case in hydrology mode. "
                    "The documentation, section Hydrology, describes how to compare its "
                    "hydrograph with a measured one."),
}


#: Capabilities that are not simulations of their own. They are switched on in the case
#: file and are then built and run with another capability's jobs, so "there is no job
#: kind, run it from a Python driver" is the wrong thing to tell the user: with the block
#: in the case file it has already run, as part of the steady simulation.
PART_OF = {
    "gain_lose": (
        "The exchange with a porous body is part of the hydraulic model and not a "
        "simulation of its own. With the block gain_lose in the case file, it is built "
        "and run together with the Steady 2D simulation. There is nothing to submit on "
        "this tab."),
    "water_temperature": (
        "The flow of the unsteady simulation transports the water temperature, which is not "
        "a simulation of its own. With the water temperature switched on in the case "
        "settings, it is built and run with the Unsteady 2D simulation. There is nothing to "
        "submit on this tab."),
    "morphodynamics": (
        "Sediment transport and bed change are computed together with the flow and "
        "not in a simulation of their own. With the block morphodynamics in the case "
        "file, the steady and the unsteady simulations run coupled with GAIA. There "
        "is nothing to submit on this tab."),
}

#: :data:`PART_OF` for a case in hydrology mode, whose one run carries what is coupled.
PART_OF_HYDROLOGY = {
    "morphodynamics": (
        "Sediment transport is computed together with the runoff, in the hydrology run "
        "on the sub-tab Hydrology. Its Sediment transport wizard sets up the soil and "
        "the transport formula. There is nothing to submit on this tab."),
}


@dataclass
class CapabilityView:
    """One capability, as the UI needs to see it."""

    name: str
    solver: str
    implemented: str            # yes | no | n/a
    configured: bool | None = None
    built: bool | None = None
    run: bool | None = None
    #: Whether the case is in hydrology mode, which rules out the capabilities of :data:`NOT_IN_HYDROLOGY_MODE`.
    hydrology_mode: bool = False

    @property
    def own(self) -> dict:
        """What this solver does differently under the name of the capability."""
        return BY_SOLVER.get((self.solver, self.name), {})

    @property
    def part_of(self) -> str:
        """The explanation of a capability that is run with another one's jobs."""
        if self.own:
            return ""
        if self.hydrology_mode and self.name in PART_OF_HYDROLOGY:
            return PART_OF_HYDROLOGY[self.name]
        return PART_OF.get(self.name, "")

    @property
    def title(self) -> str:
        return self.own.get("title") or TITLES.get(
            self.name, self.name.replace("_", " ").capitalize())

    @property
    def visible(self) -> bool:
        """Hidden only for a category error."""
        return self.implemented != "n/a"

    @property
    def submittable(self) -> bool:
        """Is there a job kind behind this capability at all?

        Not every capability axqua implements is exposed as a job. Without a kind the
        runner has nothing to be asked for, so the tab can only explain itself.
        """
        return bool(self.submit_kind or self.build_kind)

    @property
    def enabled(self) -> bool:
        return self.implemented == "yes" and self.submittable

    @property
    def can_submit(self) -> bool:
        """A run needs the case to ask for it. Whether the *build* exists is a separate
        question, answered by :attr:`needs_build`."""
        return self.enabled and bool(self.configured)

    @property
    def needs_build(self) -> bool:
        return self.can_submit and self.built is False

    @property
    def has_results(self) -> bool:
        return bool(self.run)

    @property
    def reason(self) -> str:
        """Why an action is unavailable - shown, never left to be guessed."""
        if self.implemented == "no":
            return NOT_IMPLEMENTED_REASON.format(solver=self.solver)
        if self.part_of:
            return self.part_of
        if not self.submittable:
            # Before "not configured": configuring it would not help.
            return NO_JOB_KIND_REASON.format(title=self.title, solver=self.solver)
        if not self.configured:
            # the mode is TELEMAC's; another solver's box keeps its own advice
            if (self.hydrology_mode and self.solver == "telemac"
                    and self.name in NOT_IN_HYDROLOGY_MODE):
                return NOT_IN_HYDROLOGY_MODE[self.name]
            # these texts describe TELEMAC too: its mode and its roughness zones
            own = (HOW_TO_CONFIGURE.get(self.name) if self.solver == "telemac"
                   else self.own.get("configure"))
            return own or NOT_CONFIGURED_REASON.format(title=self.title)
        return ""

    @property
    def state_text(self) -> str:
        if self.implemented != "yes":
            return "not available"
        if not self.submittable and not self.part_of:
            return "not available yet"
        marks = [name for name, flag in (("configured", self.configured),
                                         ("built", self.built), ("run", self.run))
                 if flag]
        return ", ".join(marks) if marks else "not set up"

    @property
    def submit_kind(self) -> str | None:
        return self.own.get("kind") or PRIMARY_KIND.get(self.name)

    @property
    def build_kind(self) -> str | None:
        return self.own.get("build") or BUILD_KIND.get(self.name)

    @property
    def fixed_options(self) -> dict:
        """What this tab adds to every run it submits (see :data:`FIXED_OPTIONS`)."""
        return dict(self.own.get("options", FIXED_OPTIONS.get(self.name, {})))


@dataclass
class SolverView:
    name: str
    enabled: bool
    env_ok: bool | None
    env_detail: str = ""
    capabilities: list[CapabilityView] = field(default_factory=list)

    def capability(self, name: str) -> CapabilityView | None:
        return next((c for c in self.capabilities if c.name == name), None)

    @property
    def visible_capabilities(self) -> list[CapabilityView]:
        by_name = {c.name: c for c in self.capabilities}
        ordered = [by_name.pop(n) for n in ORDER if n in by_name]
        # Anything axqua knows about that this plugin does not goes on the end,
        # rather than being dropped - that is what "no plugin change" means in practice.
        return [c for c in ordered + list(by_name.values()) if c.visible]


@dataclass
class CaseView:
    """The whole ``case-status --json`` document, as views."""

    case_dir: str = ""
    solvers: list[SolverView] = field(default_factory=list)
    #: How this case's results are drawn, from its own file: ``wet_depth`` and
    #: ``velocity_scale_max``. Properties of the reach, so they travel with it
    #: rather than living in the plugin's per-install settings.
    display: dict = field(default_factory=dict)

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "CaseView":
        solvers = []
        hydrology = any(c.get("capability") == "hydrology" and c.get("configured")
                        for entry in payload.get("solvers") or []
                        for c in entry.get("capabilities") or [])
        for entry in payload.get("solvers") or []:
            name = str(entry.get("solver") or "")
            solvers.append(SolverView(
                name=name,
                enabled=bool(entry.get("enabled")),
                env_ok=entry.get("env_ok"),
                env_detail=str(entry.get("env_detail") or ""),
                capabilities=[
                    CapabilityView(
                        name=str(c.get("capability") or ""),
                        solver=name,
                        implemented=str(c.get("implemented") or "no"),
                        configured=c.get("configured"),
                        built=c.get("built"),
                        run=c.get("run"),
                        hydrology_mode=hydrology,
                    )
                    for c in (entry.get("capabilities") or [])
                ],
            ))
        return cls(case_dir=str(payload.get("case_dir") or ""), solvers=solvers,
                   display=dict(payload.get("display") or {}))

    def solver(self, name: str) -> SolverView | None:
        return next((s for s in self.solvers if s.name == name), None)

    @property
    def enabled_solvers(self) -> list[SolverView]:
        """Only the solvers this case declares.

        A case with no ``openfoam:`` block should not grow an OpenFOAM tab; the marker
        filename already reflects the case rather than the machine, and the UI follows
        the same rule.
        """
        return [s for s in self.solvers if s.enabled]
