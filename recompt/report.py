import shlex
from pathlib import Path

from recompt.models import BuildPlan, InstallProposal, ResolvedNeed, RunResult, Source, Step, StepResult
from recompt.source import strip_credentials


def command_text(command) -> str:
    return command if isinstance(command, str) else shlex.join(command)


LLM_MARK = "read by the LLM from the documents"


def _from(origin: str, source: Source) -> str:
    where = origin or source.value
    return f"(from {where}, {LLM_MARK})" if source == Source.PROSE else f"(from {where})"


def _needs(plan: BuildPlan, resolved: list[ResolvedNeed]) -> list[str]:
    if not resolved:
        return [f"  {n.kind} {n.name}   (looked up in the build container) {_from(n.origin, n.source)}"
                for n in plan.system_needs]
    lines = []
    for r in resolved:
        need = f"  {r.need.kind} {r.need.name}"
        where = _from(r.need.origin, r.need.source)
        if r.package:
            others = f"; other candidates: {', '.join(r.candidates)}" if r.candidates else ""
            lines.append(f"{need} -> {r.package}   (rule: {r.rule}{others}) {where}")
        elif not r.need.required:
            lines.append(f"{need}: optional, not installed {where}")
        else:
            lines.append(f"{need}: no package found {where}")
    return lines


def _step_lines(steps: list[Step]) -> list[str]:
    lines = []
    for step in steps:
        first, *rest = command_text(step.command).splitlines() or [""]
        lines.append(f"  {step.kind:7} {first}   {_from(step.origin, step.source)}")
        lines += [f"          {more}" for more in rest]
    return lines


def _output_lines(text: str | None) -> list[str]:
    return [f"  {line}" for line in (text or "").splitlines()]


def format_plan(plan: BuildPlan, proposals: list[InstallProposal], resolved: list[ResolvedNeed] = ()) -> str:
    lines = [f"Plan ({plan.project_kind} project):", *_step_lines(plan.steps)]
    if plan.fallback_steps:
        lines.append("Fallback steps (used only if the main steps fail):")
        lines += _step_lines(plan.fallback_steps)
    for target in plan.targets:
        lines.append(f"  target  {target.name}" + (f" -> {target.expected_path}" if target.expected_path else ""))
    installs = [p for p in proposals if p.packages and p.manager != "report-only"]
    if installs:
        lines.append("Packages to install:")
        for p in installs:
            lines.append(f"  {p.manager}:")
            lines += [f"    {pkg.name}   {_from(pkg.origin, pkg.source)}" for pkg in p.packages]
    needs = _needs(plan, list(resolved))
    if needs:
        lines.append("System needs:")
        lines += needs
    report = [pkg for p in proposals if p.manager == "report-only" for pkg in p.packages]
    if report:
        lines.append("Not installed automatically (refused name or no installer):")
        lines += [f"  {pkg.name}   {_from(pkg.origin, pkg.source)}" for pkg in report]
    if plan.notes:
        lines.append("Notes:")
        lines += [f"  {n.kind}: {n.message}" for n in plan.notes]
    return "\n".join(lines)


def format_fallback_review(failed: StepResult, steps: list[Step]) -> str:
    return "\n".join([
        f"The main step failed (exit code {failed.exit_code}): {command_text(failed.step.command)}  "
        f"{_from(failed.step.origin, failed.step.source)}",
        "Last output:", *_output_lines(failed.output_tail),
        "Fallback steps from the documents:", *_step_lines(steps),
    ])


def format_result(result: RunResult) -> str:
    lines = []
    primary = result.primary_failure if result.fallback_used else None
    if primary and result.main_rerun and result.status == "ok":
        lines.append(f"The main step failed first: {command_text(primary.step.command)}; after the fallback steps "
                     f"from the documents, the main steps passed when run again")
    elif primary and result.main_rerun:
        lines.append(f"The main step failed first: {command_text(primary.step.command)}  (from {primary.step.origin})")
        lines += ["Its last output:", *_output_lines(primary.output_tail)]
        lines.append("The fallback steps from the documents ran; then the main steps were run again and failed:")
    elif primary and result.status == "ok":
        lines.append(f"Built with the fallback steps from the documents; the main step failed first: "
                     f"{command_text(primary.step.command)}")
    elif primary:
        lines.append(f"The main step failed first: {command_text(primary.step.command)}  (from {primary.step.origin})")
        lines += ["Its last output:", *_output_lines(primary.output_tail)]
        lines.append("Then the fallback steps from the documents failed:")
    if result.status == "ok":
        if result.program_path:
            lines.append(f"Built program: {result.program_path}")
        if result.launch_command:
            lines.append(f"Launch with: {result.launch_command}")
    else:
        if result.failed_step:
            lines.append(f"Failed step: {command_text(result.failed_step.command)}  (from {result.failed_step.origin})")
        if result.error_output:
            lines += ["Last output:", *[f"  {line}" for line in result.error_output.splitlines()]]
        if result.completed_steps:
            lines.append(f"Completed steps: {len(result.completed_steps)}")
    if result.configure_rounds:
        lines.append("Installed after configure errors:")
        lines += [f"  round {n}: {', '.join(names)}" for n, names in enumerate(result.configure_rounds, 1)]
    if result.build_rounds:
        lines.append("Installed after compile errors:")
        lines += [f"  round {n}: {', '.join(names)}" for n, names in enumerate(result.build_rounds, 1)]
    if result.missing:
        label = "Would have been installed" if result.status == "no_plan" else "Missing"
        lines.append(f"{label}: " + ", ".join(r.tool for r in result.missing))
    if result.log_path:
        lines.append(f"Log: {result.log_path}")
    return "\n".join(lines)


class RunLog:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._file = self.path.open("a", encoding="utf-8")

    def _write(self, text: str) -> None:
        self._file.write(strip_credentials(text) + "\n")
        self._file.flush()

    def command(self, step: Step) -> None:
        self._write(f"$ {command_text(step.command)}")

    def line(self, text: str) -> None:
        self._write(text)

    def shell(self, command: str) -> None:
        self._write(f"$ {command}")

    def close(self) -> None:
        self._file.close()
