from recompt.errors import NoPlanError
from recompt.launch import resolve_launch
from recompt.detectors.system_needs import merge as merge_needs, with_pkg_config_program
from recompt.models import BuildPlan, Finding, PlanNote, Requirement, Source, Step, WorkingCopy

PRIORITY = [Source.BUILD_FILE, Source.CI, Source.DOCKERFILE, Source.PROSE]
DETECTOR_SOURCE = {
    "github_actions": Source.CI,
    "gitlab_ci": Source.CI,
    "dockerfile": Source.DOCKERFILE,
    "readme": Source.PROSE,
}
INTERPRETED = {"node", "python"}
COMPILED = {"rust", "go", "cfamily"}

def _source(finding: Finding) -> Source:
    return DETECTOR_SOURCE.get(finding.detector, Source.BUILD_FILE)


def _work(findings: list[Finding]) -> list[Step]:
    return [s for f in findings for s in f.steps if s.kind != "install"]


def _origins(steps: list[Step]) -> list[str]:
    return sorted({s.origin for s in steps})


def _requirements(groups: dict[Source, list[Finding]]) -> list[Requirement]:
    merged: dict[tuple[str, str | None], Requirement] = {}
    for source in PRIORITY:
        for req in (r for f in groups[source] for r in f.requirements):
            key = (req.tool, req.manager)
            kept = merged.get(key)
            if kept is None:
                merged[key] = req
            elif kept.min_version is None and req.min_version:
                merged[key] = kept.model_copy(update={"min_version": req.min_version})
    untagged = {tool for tool, manager in merged if manager is None}
    return [r for (tool, manager), r in merged.items() if manager is None or tool not in untagged]


def _split_foreign(requirements: list[Requirement], manager: str | None) -> tuple[list[Requirement], list[PlanNote]]:
    if manager is None:
        return requirements, []
    kept = [r for r in requirements if r.manager in (None, manager)]
    foreign: dict[str, list[Requirement]] = {}
    for req in requirements:
        if req.manager not in (None, manager):
            foreign.setdefault(req.manager, []).append(req)
    hints = [
        PlanNote(
            kind="hint",
            message=f"Packages for {other}, not installed because this build uses {manager}: "
            + ", ".join(r.tool for r in reqs),
            sources=sorted({r.origin for r in reqs}),
        )
        for other, reqs in foreign.items()
    ]
    return kept, hints


def _with_cmake_options(steps: list[Step], findings: list[Finding], notes: list[PlanNote]) -> list[Step]:
    options = []
    for f in findings:
        options += [o for o in f.cmake_options if o not in options]
    if not options:
        return steps
    result = []
    for step in steps:
        command = step.command
        if isinstance(command, list) and command[:2] == ["cmake", "-S"]:
            present = {tok.split("=", 1)[0] for tok in command if tok.startswith("-D")}
            added = [o for o in options if o.split("=", 1)[0] not in present]
            if added:
                step = step.model_copy(update={"command": [*command, *added]})
                notes.append(
                    PlanNote(
                        kind="warning",
                        message=f"Added {len(added)} CMake option(s) from CI: {' '.join(added)}",
                        sources=sorted({f.detector for f in findings if f.cmake_options}),
                    )
                )
        result.append(step)
    return result


DEFAULT_BUILD_DIR = "build"


def _with_cmake_layout(steps: list[Step], findings: list[Finding], notes: list[PlanNote]) -> tuple[list[Step], bool]:
    generator = next((f.cmake_generator for f in findings if f.cmake_generator), None)
    build_dir = next((f.cmake_build_dir for f in findings if f.cmake_build_dir), None)
    if not generator and not build_dir:
        return steps, False
    changed = False
    result = []
    for step in steps:
        command = step.command
        if isinstance(command, list) and command[:2] == ["cmake", "-S"]:
            command = list(command)
            if build_dir and "-B" in command and command[command.index("-B") + 1] == DEFAULT_BUILD_DIR:
                command[command.index("-B") + 1] = build_dir
            if generator and "-G" not in command:
                command += ["-G", generator]
        elif isinstance(command, list) and command[:3] == ["cmake", "--build", DEFAULT_BUILD_DIR] and build_dir:
            command = ["cmake", "--build", build_dir, *command[3:]]
        if command != step.command:
            changed = True
            step = step.model_copy(update={"command": command})
        result.append(step)
    if changed:
        parts = [p for p in (f"generator {generator}" if generator else "", f"build folder {build_dir}" if build_dir else "") if p]
        notes.append(PlanNote(kind="warning", message=f"Using the CI's CMake {' and '.join(parts)}"))
    return result, changed and bool(generator and generator.startswith("Ninja"))


def _project_kind(primary: list[Finding], steps: list[Step]) -> str:
    ecosystem = next((f.ecosystem for f in primary if f.ecosystem), None)
    if ecosystem in INTERPRETED:
        return "interpreted"
    if ecosystem in COMPILED:
        return "compiled"
    kinds = {s.kind for s in steps}
    if "launch" in kinds:
        return "interpreted"
    return "compiled" if "build" in kinds else "interpreted"


def build_plan(
    findings: list[Finding],
    *,
    copy: WorkingCopy,
    host_os: str,
    manager: str | None = None,
) -> BuildPlan:
    groups: dict[Source, list[Finding]] = {s: [] for s in PRIORITY}
    for f in findings:
        groups[_source(f)].append(f)
    notes = [n for f in findings for n in f.notes]

    ranked = [s for s in PRIORITY if _work(groups[s])]
    if not ranked:
        detail = "; ".join(n.message for n in notes)
        raise NoPlanError("No build instructions found" + (f" ({detail})" if detail else ""))

    primary_source, others = ranked[0], ranked[1:]
    fallback: list[Step] = []
    if primary_source != Source.PROSE and Source.PROSE in others:
        others = [src for src in others if src != Source.PROSE]
        fallback = [s for s in _work(groups[Source.PROSE]) if s.kind in ("setup", "build")]
        if fallback:
            notes.append(
                PlanNote(
                    kind="warning",
                    message=f"{len(fallback)} step(s) from documents kept as fallback steps, "
                    f"used only if the steps from {primary_source.value} fail",
                    sources=_origins(fallback),
                )
            )
        launches = [s for s in _work(groups[Source.PROSE]) if s.kind == "launch"]
        if launches:
            notes.append(
                PlanNote(
                    kind="conflict",
                    message=f"Using steps from {primary_source.value}; ignored {len(launches)} launch step(s) "
                    "from documents",
                    sources=_origins(launches),
                )
            )
    primary = groups[primary_source]
    steps = _work(primary)

    primary_ecosystem = next((f.ecosystem for f in primary if f.ecosystem), None)
    if primary_ecosystem not in INTERPRETED and not any(s.kind == "build" for s in steps):
        donor = next((src for src in others if any(s.kind == "build" for s in _work(groups[src]))), None)
        if donor is not None:
            filled = [s for s in _work(groups[donor]) if s.kind == "build"]
            steps += filled
            notes.append(
                PlanNote(
                    kind="warning",
                    message=f"No build step in {', '.join(_origins(_work(primary)))}; using build steps from {donor.value}",
                    sources=_origins(filled),
                )
            )
            others = [src for src in others if src != donor]

    for src in others:
        ignored = _work(groups[src])
        notes.append(
            PlanNote(
                kind="conflict",
                message=f"Using steps from {primary_source.value}; ignored {len(ignored)} step(s) from {src.value}",
                sources=_origins(_work(primary)) + _origins(ignored),
            )
        )

    steps = _with_cmake_options(steps, findings, notes)
    steps, needs_ninja = _with_cmake_layout(steps, findings, notes)
    kind = _project_kind(primary, steps)
    if kind == "interpreted" and not any(s.kind == "launch" for s in steps):
        ecosystem = next((f.ecosystem for f in primary if f.ecosystem), None)
        command = resolve_launch(copy, ecosystem, host_os)
        if command:
            steps.append(Step(kind="launch", command=command, source=primary_source, origin="launch resolver"))

    requirements, hints = _split_foreign(_requirements(groups), manager)
    notes += hints
    if needs_ninja and not any(r.tool == "ninja" for r in requirements):
        requirements.append(Requirement(tool="ninja", source=Source.CI, origin="CI CMake generator"))

    return BuildPlan(
        project_kind=kind,
        steps=steps,
        requirements=requirements,
        targets=[t for f in primary for t in f.targets],
        notes=notes,
        system_needs=with_pkg_config_program(merge_needs([n for f in findings for n in f.system_needs])),
        fallback_steps=fallback,
    )
