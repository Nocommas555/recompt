import os
import re
import shlex
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from recompt import collect as collect_mod
from recompt import configure_errors, deps, errors, hostlibs, planner, runners, source
from recompt.detectors import detect_all
from recompt.detectors import readme as readme_detector
from recompt.models import (
    BuildPlan,
    DetectContext,
    InstallProposal,
    ProposedPackage,
    Requirement,
    ResolvedNeed,
    RunResult,
    Source,
    Step,
    StepResult,
)
from recompt.detectors.system_needs import merge as merge_needs
from recompt.pkgmgr import resolve
from recompt.pkgmgr.linux_adapters import ADAPTERS as LINUX_ADAPTERS
from recompt.pkgmgr.toolchains import install_step

STATUS = {
    errors.BuildFailedError: "build_failed",
    errors.InvalidInputError: "invalid_input",
    errors.DepsMissingError: "deps_missing",
    errors.NoRunnableOutputError: "no_runnable_output",
    errors.NoPlanError: "no_plan",
    errors.StepTimeoutError: "timeout",
    errors.CancelledError: "cancelled",
}


@dataclass
class RunOptions:
    source: str
    ref: str | None = None
    preview: bool = False
    host_build: bool = False
    timeout: int = 1800
    yes: bool = False


class UI(Protocol):
    interactive: bool

    def warn(self, msg: str) -> None: ...
    def notice(self, msg: str) -> None: ...
    def show_plan(self, plan: BuildPlan, proposals: list[InstallProposal], resolved: list[ResolvedNeed] = ()) -> None: ...
    def review(self, plan: BuildPlan, proposals: list[InstallProposal], resolved: list[ResolvedNeed]) -> bool: ...
    def review_fallback(self, failed: StepResult, steps: list[Step]) -> bool: ...
    def choose(self, prompt: str, options: list[str]) -> str: ...
    def step_started(self, step: Step) -> None: ...
    def output(self, line: str) -> None: ...


class NoticingBackend:
    def __init__(self, backend, ui: UI):
        self.backend, self.ui = backend, ui
        self.name, self.model = backend.name, backend.model

    def extract_plan(self, sections, distro, manager):
        self.ui.notice(f"Sending {len(sections)} README section(s) to the Claude API ({self.model})")
        return self.backend.extract_plan(sections, distro, manager)


def _as_text(command) -> str:
    return command if isinstance(command, str) else shlex.join(command)


def _requirement(pkg: ProposedPackage) -> Requirement:
    return Requirement(tool=pkg.name, source=pkg.source, origin=pkg.origin)


MAX_CONFIGURE_ROUNDS = 3
MAX_BUILD_ROUNDS = 2
_SEGMENT = r"[^\n;&|]*"  # the rest of one shell command, up to the next separator
_MESON_OTHER = "compile|test|install|configure|dist|introspect|subprojects|wrap|init|rewrite|devenv|env2mfile|format|help"
CONFIGURE_LINE = re.compile(
    r"(?:^|&&|\|\||;)\s*(?:"
    rf"cmake\b(?!{_SEGMENT}--(?:build|install)\b)(?!{_SEGMENT}\s-[EP]\b)(?={_SEGMENT}(?:\s-[SB]|\s\.\.?(?:\s|$|[;&|])))"
    rf"|meson\s+(?:setup\b|(?!(?:{_MESON_OTHER})\b)[^-\s])"
    r"|(?:(?:ba)?sh\s+)?(?:\.{1,2}/|\S+/)configure\b"
    r")",
    re.M,
)


def is_configure(step: Step) -> bool:
    return bool(CONFIGURE_LINE.search(_as_text(step.command)))


class Pipeline:
    def __init__(
        self,
        ui: UI,
        *,
        host_os: str,
        llm=None,
        resolve=None,
        detect=detect_all,
        readme=readme_detector.detect,
        build_plan=planner.build_plan,
        propose=deps.propose,
        missing=deps.missing,
        make_runner=runners.make_runner,
        collect=collect_mod.collect,
        host_check=hostlibs.check,
        host_libraries=hostlibs.host_library_names,
        clock=time.time,
        run_id: str | None = None,
        choose_image=runners.host_image,
        resolve_needs=resolve.resolve_needs,
        check_names=resolve.check_names,
        refresh_path=deps.refresh_path,
        home: str | None = None,
    ):
        self.refresh_path = refresh_path
        self.home = home or str(Path.home())
        self.resolve_needs = resolve_needs
        self.check_names = check_names
        self.ui = ui
        self.host_os = host_os
        self.choose_image = choose_image
        self.image = None
        self.llm = NoticingBackend(llm, ui) if llm is not None and llm.name == "claude" else llm
        self.resolve = resolve or (lambda value, ref: source.resolve(value, ref))
        self.detect = detect
        self.readme = readme
        self.build_plan = build_plan
        self.propose = propose
        self.missing = missing
        self.make_runner = make_runner
        self.collect = collect
        self.host_check = host_check
        self.host_libraries = host_libraries
        self.clock = clock
        self.run_id = run_id or uuid.uuid4().hex[:8]
        self.result = RunResult(status="ok")
        self._captured: list[str] | None = None
        self._installed: set[str] = set()
        self._failure: StepResult | None = None

    def run(self, opts: RunOptions) -> RunResult:
        try:
            return self._run(opts)
        except errors.RecomptError as exc:
            self.result.status = STATUS.get(type(exc), "build_failed")
            exc.result = self.result
            raise

    def _choose(self, prompt: str, options: list[str]) -> str:
        self.result.prompts_asked += 1
        return self.ui.choose(prompt, options)

    def _dependencies(self, plan: BuildPlan, opts: RunOptions) -> list[Step]:
        if self.host_os == "linux" and opts.host_build:
            absent = self.missing(plan.requirements, self.host_os)
            if absent:
                self.result.missing = absent
                self.ui.warn("Not installed on this machine (recompt does not install on the host with --host-build): "
                             + ", ".join(r.tool for r in absent))
            return []

        proposals = self._proposals
        report = [pkg for p in proposals if p.manager == "report-only" for pkg in p.packages]
        if report:
            self.result.missing = [_requirement(pkg) for pkg in report]
            self.ui.warn("Cannot be installed automatically, install them yourself if the build needs them: "
                         + ", ".join(pkg.name for pkg in report))
        return deps.install_steps([p for p in proposals if p.manager != "report-only"], approved=True)

    def _check_host_libraries(self, runner, program: str, workdir: str) -> None:
        libraries = self.host_libraries()
        if libraries is None:
            self.ui.warn("ldconfig is not available on this machine, so the host library check was skipped")
            return
        adapter = LINUX_ADAPTERS[self.image.manager]
        try:
            missing, warnings = self.host_check([program], workdir, runner.capture, libraries, adapter)
        except (errors.StepTimeoutError, errors.CancelledError) as exc:
            self.ui.warn(f"The host library check was stopped ({exc}); the program was built but not checked")
            return
        for warning in warnings:
            self.ui.warn(warning)
        if not missing:
            return
        self.result.missing_host_libraries = missing
        packages = [lib.package for lib in missing if lib.package]
        unowned = [lib.name for lib in missing if not lib.package]
        message = ("The program needs shared libraries that are not installed on this machine: "
                   + ", ".join(lib.name for lib in missing))
        if not self.image.matches_host:
            message += (f"\n  The build used the {self.image.distro} image, not your distribution,"
                        " so install these libraries with your own package manager")
            self.ui.warn(message)
            return
        if packages:
            message += f"\n  Install them with: {adapter.host_install} " + " ".join(dict.fromkeys(packages))
        if unowned:
            message += f"\n  No {adapter.name} package in the build container provides: " + ", ".join(unowned)
        self.ui.warn(message)

    def _container_installs(self, plan: BuildPlan, runner) -> list[Step] | None:
        adapter = LINUX_ADAPTERS[self.image.manager]
        passed = [r.tool for r in plan.requirements if r.manager == adapter.name]
        if not passed and not plan.system_needs:
            return None
        unknown: list[str] = []
        if passed:
            _, unknown = self.check_names(passed, runner.capture, adapter)
            if unknown:
                self.ui.warn(f"Not {adapter.name} packages in the build container, so not installed: "
                             + ", ".join(unknown))
        added: list[ProposedPackage] = []
        if plan.system_needs:
            resolved, warnings = self.resolve_needs(plan.system_needs, runner.capture, adapter)
            self.result.resolved_needs = resolved
            for warning in warnings:
                self.ui.warn(warning)
            added = [ProposedPackage(name=r.package, source=r.need.source, origin=r.need.origin)
                     for r in resolved if r.package and r.need.required]
        proposals = [p for p in self._proposals if p.manager != adapter.name]
        own = [pkg for p in self._proposals if p.manager == adapter.name for pkg in p.packages]
        packages: dict[str, ProposedPackage] = {}
        for pkg in own + added:
            if pkg.name not in unknown:
                packages.setdefault(pkg.name, pkg)
        if packages:
            command = install_step(adapter.install(list(packages)), as_root=True, shell="sh")
            proposals.insert(0, InstallProposal(manager=adapter.name, packages=list(packages.values()), commands=[command]))
        self._proposals = proposals
        return deps.install_steps([p for p in proposals if p.manager != "report-only"], approved=True)

    def _context(self) -> DetectContext:
        if self.host_os != "linux":
            manager = "brew" if self.host_os == "macos" else "winget"
            return DetectContext(host_os=self.host_os, llm=self.llm, distro=self.host_os, pkg_manager=manager)
        self.image = self.choose_image()
        return DetectContext(host_os=self.host_os, llm=self.llm, distro=self.image.distro,
                             pkg_manager=self.image.manager)

    def _output(self, line: str) -> None:
        self.ui.output(line)
        if self._captured is not None:
            self._captured.append(line)

    def _execute(self, step: Step, runner, capture: bool = False) -> tuple[StepResult, str]:
        self.ui.step_started(step)
        self._captured = [] if capture else None
        try:
            result = runner.run(step)
            return result, "\n".join(self._captured or [])
        finally:
            self._captured = None

    def _fail(self, step: Step, result: StepResult) -> None:
        self._failure = result
        self.result.failed_step = step
        self.result.error_output = result.output_tail
        raise errors.BuildFailedError(f"Step failed with exit code {result.exit_code}: {_as_text(step.command)}")

    def _run_step(self, step: Step, runner) -> None:
        result, _ = self._execute(step, runner)
        if result.exit_code != 0:
            self._fail(step, result)
        self.result.completed_steps.append(step)

    def _round_packages(self, needs: list, seen: set, runner, adapter) -> tuple[list, list[ResolvedNeed]]:
        """`seen` holds needs already handled as required; an optional need stays open, so a later
        configure error that shows it is required still gets a round."""
        fresh: dict[tuple[str, str], object] = {}
        for need in needs:
            key = (need.kind, need.name)
            if key not in seen and (key not in fresh or need.required):
                fresh[key] = need
        needs = list(fresh.values())
        seen.update(key for key, need in fresh.items() if need.required)
        if not needs:
            return [], []
        resolved, warnings = self.resolve_needs(needs, runner.capture, adapter)
        for warning in warnings:
            self.ui.warn(warning)
        found = [r for r in resolved if r.package and r.need.required and r.package not in self._installed]
        packages = list({r.package: ProposedPackage(name=r.package, source=r.need.source, origin=r.need.origin)
                         for r in found}.values())
        return packages, found

    def _probe_ready(self, step: Step, runner) -> bool:
        command = step.command
        if not (isinstance(command, list) and command[:2] == ["cmake", "-S"]):
            return False
        version = runner.capture(["cmake", "--version"])
        if version is not None and configure_errors.probe_supported(version.stdout):
            return True
        self.ui.notice("CMake older than 3.24 (or not found), so the CMake probe is skipped")
        return False

    def _probe(self, step: Step, runner, base: Path, timeout: int) -> list:
        directory, provider = configure_errors.PROBE_DIR, configure_errors.PROBE_FILE
        write = f"rm -rf {directory} && mkdir -p {directory} && printf '%s' {shlex.quote(configure_errors.PROBE_CMAKE)} > {provider}"
        runner.capture(["sh", "-c", write])
        # A timeout here ends the run: capture() has already removed the container.
        runner.capture(configure_errors.probe_command(step.command), timeout=timeout,
                       notice="Running the CMake probe to list find_package calls")
        recorded = runner.capture(["cat", f"{directory}/find_package.txt"])
        runner.capture(["rm", "-rf", directory])
        return configure_errors.probe_needs(recorded.stdout if recorded is not None else "", base)

    def _run_configure(self, step: Step, runner, plan: BuildPlan, opts: RunOptions, base: Path) -> None:
        adapter = LINUX_ADAPTERS[self.image.manager]
        seen = {(n.kind, n.name) for n in plan.system_needs if n.required}
        probe = self._probe_ready(step, runner)
        result = output = None
        rounds = 0
        while True:
            needs = self._probe(step, runner, base, opts.timeout) if probe else []
            if result is not None:
                needs += configure_errors.parse(output, base)
            packages, found = self._round_packages(needs, seen, runner, adapter)
            if packages and rounds < MAX_CONFIGURE_ROUNDS:
                if not self._install_round(step, plan, opts, packages, found, adapter, runner):
                    if result is not None:
                        break
                else:
                    rounds += 1
            elif result is not None:
                break
            result, output = self._execute(step, runner, capture=True)
            if result.exit_code == 0 or rounds >= MAX_CONFIGURE_ROUNDS:
                break
        if result.exit_code != 0:
            self._fail(step, result)
        self.result.completed_steps.append(step)

    def _run_build(self, step: Step, runner, plan: BuildPlan, opts: RunOptions, base: Path) -> None:
        """Compile, and after a failure install the packages of headers the compiler could not open (11.24)."""
        adapter = LINUX_ADAPTERS[self.image.manager]
        seen: set = set()
        tried: set[str] = set()
        rounds = 0
        while True:
            result, output = self._execute(step, runner, capture=True)
            if result.exit_code == 0 or rounds >= MAX_BUILD_ROUNDS:
                break
            paths = configure_errors.missing_headers(output)
            if not paths:
                break
            if paths[0] in tried:
                self.ui.warn(f"The header {paths[0]} is still missing after its package was installed")
                break
            needs = configure_errors.build_header_needs(paths, base)
            provided = [p for p in paths if p not in {n.name for n in needs}]
            if provided:
                self.ui.warn("The project should provide these missing headers itself: " + ", ".join(provided))
            packages, found = self._round_packages(needs, seen, runner, adapter)
            guessed = [r for r in found if r.rule in resolve.NAME_ONLY_RULES]
            if guessed:
                self.ui.warn("Not installed, because no package clearly owns these headers: "
                             + ", ".join(f"{r.need.name} ({r.package}?)" for r in guessed))
                found = [r for r in found if r not in guessed]
                packages = [p for p in packages if p.name in {r.package for r in found}]
            if not packages or not self._install_round(step, plan, opts, packages, found, adapter, runner,
                                                       rounds=self.result.build_rounds, label="Build"):
                break
            tried.update(r.need.name for r in found)
            rounds += 1
        if result.exit_code != 0:
            self._fail(step, result)
        self.result.completed_steps.append(step)

    def _install_round(self, step, plan, opts, packages, found, adapter, runner, rounds=None, label="Configure") -> bool:
        rounds = self.result.configure_rounds if rounds is None else rounds
        names = [p.name for p in packages]
        command = install_step(adapter.install(names), as_root=True, shell="sh")
        proposal = InstallProposal(manager=adapter.name, packages=packages, commands=[command])
        second = BuildPlan(project_kind=plan.project_kind, steps=[step])
        if opts.yes:
            self.ui.show_plan(second, [proposal], found)
        elif not self.ui.review(second, [proposal], found):
            self.result.missing += [_requirement(p) for p in packages]
            return False
        self.ui.notice(f"{label} round {len(rounds) + 1}: installing {', '.join(names)}")
        rounds.append(names)
        self._installed.update(names)
        self._run_step(command, runner)
        return True

    def _run_work(self, steps: list[Step], runner, plan: BuildPlan, opts: RunOptions, base: Path, loop: bool) -> None:
        self._failure = None
        for step in steps:
            if loop and is_configure(step):
                self._run_configure(step, runner, plan, opts, base)
            elif loop and step.kind == "build":
                self._run_build(step, runner, plan, opts, base)
            else:
                self._run_step(step, runner)

    def _fall_back(self, exc: errors.BuildFailedError, runner, plan: BuildPlan, work: list[Step], opts: RunOptions,
                   base: Path, loop: bool) -> None:
        """Runs the documents' steps once after a failed setup or build step; a timeout or Ctrl-C never gets here.
        Steps without a build step have built nothing, so the main steps run once more after them."""
        failed = self._failure
        if not plan.fallback_steps or failed is None or failed.step.kind not in ("setup", "build"):
            raise exc
        self.result.primary_failure = failed
        if opts.yes:
            self.ui.notice("The main steps failed; running the fallback steps from the documents (--yes)")
        elif not self.ui.review_fallback(failed, plan.fallback_steps):
            raise exc
        self.result.fallback_used = True
        self.result.failed_step = self.result.error_output = None
        self._run_work(plan.fallback_steps, runner, plan, opts, base, loop)
        if not any(step.kind == "build" for step in plan.fallback_steps):
            self.result.main_rerun = True
            self._run_work(work, runner, plan, opts, base, loop)

    def _review(self, plan: BuildPlan, opts: RunOptions) -> None:
        resolved = self.result.resolved_needs
        if opts.yes:
            self.ui.show_plan(plan, self._proposals, resolved)
            return
        if self.ui.review(plan, self._proposals, resolved):
            return
        declined = [pkg for p in self._proposals if p.manager != "report-only" for pkg in p.packages]
        self.result.missing += [_requirement(pkg) for pkg in declined]
        raise errors.NoPlanError("The plan was not approved, so nothing was installed or built")

    def _run(self, opts: RunOptions) -> RunResult:
        if not opts.preview and not opts.yes and not self.ui.interactive:
            raise errors.NoPlanError("The plan needs your approval: run recompt in a terminal, or pass --yes to approve it")
        copy = self.resolve(opts.source, opts.ref)
        if copy.in_place:
            self.ui.warn(f"Building in place: build output is written into {copy.path}")
        ctx = self._context()
        findings = self.detect(copy, ctx)
        findings += self.readme(copy, ctx)
        plan = self.build_plan(findings, copy=copy, host_os=self.host_os, manager=ctx.pkg_manager)
        in_container = self.host_os == "linux" and not opts.host_build
        if in_container:
            plan.requirements, extra = resolve.split_unknown(plan.requirements)
            plan.system_needs = merge_needs(plan.system_needs + extra)
        if len(plan.targets) > 1:
            chosen = self._choose("Several programs can be built. Which one?", [t.name for t in plan.targets])
            plan.targets = [t for t in plan.targets if t.name == chosen]

        skip_proposals = self.host_os == "linux" and opts.host_build
        self._proposals = [] if skip_proposals else self.propose(plan.requirements, self.host_os, manager=ctx.pkg_manager)
        if opts.preview:
            self.ui.show_plan(plan, self._proposals)
            return self.result

        install = self._dependencies(plan, opts)
        work = [s for s in plan.steps if s.kind in ("setup", "build")]

        env = dict(os.environ)
        runner = self.make_runner(
            host_os=self.host_os, host_build=opts.host_build, workdir=copy.path, timeout=opts.timeout,
            on_output=self._output, run_id=self.run_id, env=env, image=self.image,
            log_command=getattr(self.ui, "log_command", None),
        )
        started = self.clock()
        try:
            runner.start()
            for warning in getattr(runner, "warnings", []):
                self.ui.warn(warning)
            loop = in_container and hasattr(runner, "capture")
            if loop:
                install = self._container_installs(plan, runner) or install
            self._review(plan, opts)
            self._installed = {pkg.name for p in self._proposals for pkg in p.packages}
            for step in install:
                self._run_step(step, runner)
            if install and not in_container:
                runner.set_path(self.refresh_path(env.get("PATH", ""), self.host_os, home=self.home))
            try:
                self._run_work(work, runner, plan, opts, Path(copy.path), loop)
            except errors.BuildFailedError as exc:
                self._fall_back(exc, runner, plan, work, opts, Path(copy.path), loop)

            collected = self.collect(plan, copy.path, started, self.host_os)
            if collected.launch is not None:
                if hasattr(runner, "commit"):
                    tag = runner.commit(copy.url, copy.ref)
                    self.result.launch_command = _as_text(runner.launch_command(tag, collected.launch))
                else:
                    self.result.launch_command = f"cd {shlex.quote(copy.path)} && {_as_text(collected.launch)}"
            else:
                programs = collected.programs
                self.result.program_path = (
                    programs[0] if len(programs) == 1 else self._choose("Several programs were built. Which one?", programs)
                )
                if self.host_os == "linux" and not opts.host_build and hasattr(runner, "capture"):
                    self._check_host_libraries(runner, self.result.program_path, copy.path)
            return self.result
        except (errors.StepTimeoutError, errors.CancelledError, KeyboardInterrupt):
            runner.kill()
            raise
        finally:
            runner.stop()
