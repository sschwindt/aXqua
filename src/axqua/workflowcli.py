"""``axqua workflow``: the guided workflows and how far a case has come in its own.

``axqua workflow list`` shows the workflows. ``axqua workflow start <case-file> --workflow river`` chooses one for a case, ``axqua workflow status <case-file>`` shows its steps with their states and names the next one, and ``axqua workflow set <case-file>`` changes the choices: the goals, whether measurements are at hand or impossible, and the steps to mark as done or to skip (:mod:`axqua.workflows`). The window *Workflows* of the QGIS plugin is filled from these answers.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from axqua.jobcli import _common, _setup_logging, emit, fail, parse_args

ACTIONS = ("list", "start", "status", "set")
MARKS = {"done": "[x]", "open": "[ ]", "waiting": "[.]", "skipped": "[-]", "unneeded": "[-]"}


def _words(text: str) -> list[str]:
    return [word.strip() for word in str(text).split(",") if word.strip()]


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="axqua workflow",
        description="Follow a guided workflow from the first layer to a validated model. Which steps are done is read from the files of the case.")
    p.add_argument("action", choices=ACTIONS, help="list: the workflows; start: choose one for a case; status: the steps of a case and the next one; set: change the goals, mark steps as done or skip them")
    p.add_argument("case", type=Path, nargs="?", default=None, help="the case file (not for list)")
    p.add_argument("--workflow", default=None, help="the workflow, by its name or its roman numeral")
    p.add_argument("--data-at-hand", choices=("yes", "no"), default=None, help="whether measurements for the calibration are available already; the steps that prepare a survey are then not needed")
    p.add_argument("--no-data", choices=("yes", "no"), default=None, help="whether nothing can be measured because the structure is only planned; the survey, the calibration and the validation are then not needed")
    p.add_argument("--goals", default=None, help="what to simulate beyond steady hydraulics, separated by commas, e.g. unsteady,temperature,morphodynamics; empty for none")
    p.add_argument("--done", default="", help="steps to mark as done, separated by commas (only steps that aXqua cannot recognize by their files)")
    p.add_argument("--undone", default="", help="steps to mark as not done")
    p.add_argument("--skip", default="", help="steps the case does not need")
    p.add_argument("--unskip", default="", help="steps to take up again")
    return _common(p)


def _status_lines(data: dict) -> list[str]:
    workflow = data["workflow"]
    if workflow is None:
        return ["no workflow is chosen for this case; choose one with: axqua workflow start <case-file> --workflow river"]
    lines = [f"{workflow['numeral']}. {workflow['title']}: {data['done']} of {data['total']} steps done"]
    if data.get("advice"):
        lines.append(f"note: {data['advice'].replace('*', '')}")
    unneeded = "not needed, nothing can be measured" if data["choices"]["no_data"] else "not needed, measurements are at hand"
    for phase in data["phases"]:
        if not phase["active"]:
            lines.append(f"{phase['title']}: not chosen (--goals {phase['key']})")
            continue
        lines.append(f"{phase['title']}:")
        for step in phase["steps"]:
            note = {"waiting": "after: " + ", ".join(step["waits_for"]), "skipped": "skipped", "unneeded": unneeded}.get(step["state"], "")
            note = "; ".join(text for text in ("optional" if step["optional"] else "", note) if text)
            lines.append(f"  {MARKS[step['state']]} {step['title']} [{step['key']}]" + (f" ({note})" if note else "") + (" <- next" if step["key"] == data["next"] else ""))
    return lines


def run_workflow(argv: list[str]) -> int:
    args = parse_args(_parser(), argv, "workflow")
    _setup_logging(args)
    command = f"workflow {args.action}"
    try:
        from axqua.workflows import WORKFLOWS, WorkflowError, state

        if args.action == "list":
            data = {"workflows": [workflow.as_dict() for workflow in WORKFLOWS]}
            lines = [f"{w['numeral']:>3}. {w['title']} ({w['key']})" + ("" if w["available"] else ": not yet available") for w in data["workflows"]]
            return emit(command, data, as_json=args.as_json, lines=lines)
        if args.case is None:
            raise WorkflowError(f"'axqua workflow {args.action}' needs a case file", subject="case")
        from axqua.config import load_config

        case = args.case.expanduser().resolve()
        cfg = load_config(case)
        choices = state.read_choices(cfg, case)
        if args.action == "start" and args.workflow is None:
            raise WorkflowError("name the workflow to start", subject="workflow", remedy="For example: --workflow river")
        if args.action != "status":
            at_hand, no_data = (None if answer is None else answer == "yes" for answer in (args.data_at_hand, args.no_data))
            choices = state.change(choices, workflow=args.workflow, data_at_hand=at_hand, no_data=no_data, goals=None if args.goals is None else _words(args.goals),
                                   done=_words(args.done), undone=_words(args.undone), skip=_words(args.skip), unskip=_words(args.unskip))
            if no_data and choices.no_data and not state.nothing_to_measure(cfg, choices):
                raise WorkflowError("the case settings name measurement files, so the survey and the calibration stay part of the workflow", subject="no_data",
                                    remedy="Remove the files from the page 'Calibration and validation' of the case settings if they belong to another reach.")
            state.write_choices(cfg, case, choices)
        data = state.status(cfg, case, choices)
        if args.action == "start":
            from axqua.workflows.advice import advise

            data["advice"] = advise(cfg, choices.workflow)
        return emit(command, data, as_json=args.as_json, lines=_status_lines(data))
    except BaseException as exc:  # noqa: BLE001
        return fail(command, exc, as_json=args.as_json, verbose=args.verbose)


__all__ = ["ACTIONS", "run_workflow"]
