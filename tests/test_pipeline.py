import pytest

from recompt.collect import Collected
from recompt.errors import BuildFailedError, CancelledError, NoPlanError, StepTimeoutError
from recompt.models import (
    BuildPlan,
    Finding,
    HostLibrary,
    InstallProposal,
    ProposedPackage,
    Requirement,
    ResolvedNeed,
    Source,
    Step,
    StepResult,
    SystemNeed,
    Target,
    WorkingCopy,
)
from recompt.pipeline import Pipeline, RunOptions
from recompt.pkgmgr import dnf
from recompt.runners.container import image_for


def st(kind, cmd, **kw):
    return Step(kind=kind, command=cmd, source=kw.pop("source", Source.BUILD_FILE), **kw)


class FakeUI:
    def __init__(self, approve=True, choice=None, interactive=True):
        self.events, self.approve, self.choice, self.interactive = [], approve, choice, interactive
        self.warnings, self.notices, self.reviewed = [], [], None

    def warn(self, msg):
        self.warnings.append(msg)

    def notice(self, msg):
        self.notices.append(msg)

    def show_plan(self, plan, proposals, resolved=()):
        self.events.append("show_plan")
        self.reviewed = (plan, list(proposals), list(resolved))

    def review(self, plan, proposals, resolved):
        self.events.append("review")
        self.reviewed = (plan, list(proposals), list(resolved))
        return self.approve

    def review_fallback(self, failed, steps):
        self.events.append("review_fallback")
        self.fallback_reviewed = (failed, list(steps))
        return self.approve_fallback

    approve_fallback = True

    def choose(self, prompt, options):
        self.events.append("choose")
        return self.choice or options[0]

    def step_started(self, step):
        pass

    def output(self, line):
        pass


class FakeRunner:
    def __init__(self, events, fail_on=None, raise_on=None):
        self.events, self.fail_on, self.raise_on, self.ran, self.warnings = events, fail_on, raise_on, [], []

    def start(self):
        self.events.append("start")

    def run(self, step):
        if self.raise_on and step.command == self.raise_on[0]:
            raise self.raise_on[1]
        self.ran.append(step)
        self.events.append(f"run:{step.kind}")
        code = 2 if step.command == self.fail_on else 0
        return StepResult(step=step, exit_code=code, output_tail="error: boom" if code else "")

    def set_path(self, path):
        self.events.append("set_path")
        self.path = path

    def kill(self):
        self.events.append("kill")

    def stop(self):
        self.events.append("stop")

    def commit(self, url, ref):
        self.events.append("commit")
        return "recompt/abc"

    def launch_command(self, tag, argv):
        return ["podman", "run", tag, *argv]


COMPILED = BuildPlan(
    project_kind="compiled",
    steps=[
        st("install", "apt-get install -y libssl-dev", as_root=True, source=Source.CI),
        st("build", ["cargo", "build", "--release"]),
    ],
    requirements=[Requirement(tool="cargo", source=Source.BUILD_FILE)],
    targets=[Target(name="tool", expected_path="target/release/tool")],
)
def pkgs(*names, source=Source.BUILD_FILE):
    return [ProposedPackage(name=n, source=source, origin="Cargo.toml") for n in names]


INSTALL = InstallProposal(manager="apt", packages=pkgs("x"), commands=[st("install", "apt-get install -y x", as_root=True)])


FEDORA = image_for({"ID": "fedora", "VERSION_ID": "41"})


def make(ui, plan=COMPILED, host_os="linux", proposals=(INSTALL,), runner_kw=None, copy=None, collected=None, llm=None,
         choice=FEDORA, contexts=None):
    events = ui.events
    runner = FakeRunner(events, **(runner_kw or {}))
    made = []

    def make_runner(**kw):
        events.append("make_runner")
        made.append(kw)
        return runner

    def detect(copy, ctx):
        events.append("detect")
        if contexts is not None:
            contexts.append(ctx)
        return []

    p = Pipeline(
        ui,
        host_os=host_os,
        llm=llm,
        choose_image=lambda: choice,
        resolve=lambda source, ref: events.append("resolve") or (copy or WorkingCopy(path="/w", in_place=False, url="u")),
        detect=detect,
        readme=lambda copy, ctx: [],
        build_plan=lambda findings, **kw: events.append("plan") or plan.model_copy(deep=True),
        propose=lambda reqs, host, **kw: events.append("propose") or list(proposals),
        missing=lambda reqs, host: [r for r in reqs],
        make_runner=make_runner,
        collect=lambda plan, workdir, started, host: events.append("collect") or (collected or Collected(programs=["/w/target/release/tool"])),
        run_id="r1",
        refresh_path=lambda current, host, *, home: f"{current}|refreshed for {host} in {home}",
        home="/home/me",
    )
    return p, runner, made


def opts(**kw):
    return RunOptions(source="https://example.org/r", **kw)


def make_with_host_check(ui, missing, **kw):
    checked = []

    def host_check(programs, workdir, capture, libraries, adapter):
        checked.append((programs, workdir, capture, libraries, adapter))
        if isinstance(missing, Exception):
            raise missing
        return missing, []

    p, runner, made = make(ui, **kw)
    runner.capture = lambda argv: None
    p.host_check = host_check
    p.host_libraries = lambda: {"libc.so.6"}
    return p, runner, checked


def test_stage_order_reviews_the_plan_after_start_and_before_any_step():
    ui = FakeUI()
    p, runner, _ = make(ui)
    result = p.run(opts())
    assert ui.events == [
        "resolve", "detect", "plan", "propose",
        "make_runner", "start", "review", "run:install", "run:build", "collect", "stop",
    ]
    assert [s.command for s in runner.ran] == ["apt-get install -y x", ["cargo", "build", "--release"]]
    assert result.status == "ok" and result.program_path == "/w/target/release/tool"
    assert len(result.completed_steps) == 2


def test_linux_image_is_picked_once_and_passed_to_detection_and_runner():
    ui, contexts = FakeUI(), []
    p, _, made = make(ui, contexts=contexts)
    p.run(opts())
    [ctx] = contexts
    assert (ctx.distro, ctx.pkg_manager) == ("fedora 41", "dnf")
    assert made[0]["image"] is FEDORA


@pytest.mark.parametrize("host_os, choice, manager", [("linux", FEDORA, "dnf"), ("macos", None, "brew"),
                                                      ("windows", None, "winget")])
def test_build_manager_reaches_the_planner_and_the_proposal(host_os, choice, manager):
    ui, seen = FakeUI(), {}
    p, _, _ = make(ui, host_os=host_os, choice=choice)
    p.build_plan = lambda findings, **kw: seen.setdefault("plan", kw["manager"]) and COMPILED.model_copy(deep=True)
    p.propose = lambda reqs, host, **kw: seen.setdefault("propose", kw["manager"]) and []
    p.run(opts(preview=True))
    assert seen == {"plan": manager, "propose": manager}


def test_runner_gets_the_ui_command_logger():
    ui = FakeUI()
    ui.log_command = lambda text: None
    p, _, made = make(ui)
    p.run(opts())
    assert made[0]["log_command"] is ui.log_command


@pytest.mark.parametrize("host_os, distro, manager", [("macos", "macos", "brew"), ("windows", "windows", "winget")])
def test_macos_and_windows_context_names_the_host_manager(host_os, distro, manager):
    ui, contexts = FakeUI(), []
    p, _, _ = make(ui, host_os=host_os, contexts=contexts, choice=None)
    p.run(opts(yes=True))
    assert (contexts[0].distro, contexts[0].pkg_manager) == (distro, manager)


def test_preview_stops_after_plan_without_runner():
    ui = FakeUI()
    p, _, made = make(ui)
    result = p.run(opts(preview=True))
    assert ui.events == ["resolve", "detect", "plan", "propose", "show_plan"]
    assert made == [] and result.status == "ok"


@pytest.mark.parametrize("host_os", ["linux", "macos", "windows"])
def test_host_installs_are_covered_by_the_one_review(host_os):
    ui = FakeUI()
    p, runner, _ = make(ui, host_os=host_os, choice=FEDORA if host_os == "linux" else None)
    p.run(opts())
    assert ui.events.count("review") == 1
    assert ui.events.index("start") < ui.events.index("review") < ui.events.index("run:install")
    assert runner.ran[0].command == "apt-get install -y x"


@pytest.mark.parametrize("host_os", ["macos", "windows"])
def test_host_runner_gets_the_refreshed_path_after_the_installs_and_before_the_build(host_os, monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin")
    ui = FakeUI()
    p, runner, _ = make(ui, host_os=host_os, choice=None)
    p.run(opts())
    assert ui.events.index("run:install") < ui.events.index("set_path") < ui.events.index("run:build")
    assert runner.path == f"/usr/bin|refreshed for {host_os} in /home/me"


def test_no_install_step_leaves_the_host_path_unchanged():
    ui = FakeUI()
    p, _, _ = make(ui, host_os="macos", choice=None, proposals=())
    p.run(opts())
    assert "set_path" not in ui.events


def test_container_runs_and_linux_host_builds_do_not_refresh_the_path():
    ui = FakeUI()
    p, _, _ = make(ui)
    p.run(opts())
    p, _, _ = make(ui)
    p.run(opts(host_build=True))
    assert "set_path" not in ui.events


def test_a_failed_install_step_does_not_refresh_the_path():
    ui = FakeUI()
    p, _, _ = make(ui, host_os="macos", choice=None, runner_kw={"fail_on": "apt-get install -y x"})
    with pytest.raises(BuildFailedError):
        p.run(opts())
    assert "set_path" not in ui.events


CARGO = ["cargo", "build", "--release"]
README_STEPS = [st("build", "./autogen.sh", source=Source.PROSE, origin="README.md"),
                st("build", "make", source=Source.PROSE, origin="README.md")]
WITH_FALLBACK = COMPILED.model_copy(update={"fallback_steps": README_STEPS})


def ran(runner):
    return [s.command for s in runner.ran if s.kind == "build"]


def test_failed_main_step_is_reviewed_and_the_fallback_steps_run_once():
    ui = FakeUI()
    p, runner, _ = make(ui, plan=WITH_FALLBACK, runner_kw={"fail_on": CARGO})
    result = p.run(opts())
    assert ran(runner) == [CARGO, "./autogen.sh", "make"]
    failed, steps = ui.fallback_reviewed
    assert failed.step.command == CARGO and failed.exit_code == 2 and "boom" in failed.output_tail
    assert [s.command for s in steps] == ["./autogen.sh", "make"]
    assert result.status == "ok" and result.fallback_used and result.primary_failure.step.command == CARGO
    assert result.failed_step is None and result.prompts_asked == 0 and not result.main_rerun


SUBMODULES = "git submodule update --init --recursive"
SETUP_ONLY_FALLBACK = COMPILED.model_copy(update={"fallback_steps": [
    st("setup", SUBMODULES, source=Source.PROSE, origin="README.md")]})


def fail_main_times(runner, times):
    original, failures = runner.run, {"left": times}

    def run(step):
        result = original(step)
        if step.command == CARGO and failures["left"]:
            failures["left"] -= 1
            return result.model_copy(update={"exit_code": 2, "output_tail": "error: submodule missing"})
        return result

    runner.run = run


def test_a_fallback_without_a_build_step_runs_the_main_steps_again_and_their_result_counts():
    ui = FakeUI()
    p, runner, _ = make(ui, plan=SETUP_ONLY_FALLBACK)
    fail_main_times(runner, 1)
    result = p.run(opts())
    assert [s.command for s in runner.ran if s.kind in ("setup", "build")] == [CARGO, SUBMODULES, CARGO]
    assert result.status == "ok" and result.fallback_used and result.main_rerun
    assert result.primary_failure.step.command == CARGO and result.failed_step is None


def test_a_failed_rerun_after_a_setup_only_fallback_is_exit_1_and_does_not_fall_back_again():
    ui = FakeUI()
    p, runner, _ = make(ui, plan=SETUP_ONLY_FALLBACK)
    fail_main_times(runner, 2)
    with pytest.raises(BuildFailedError) as exc:
        p.run(opts())
    result = exc.value.result
    assert exc.value.exit_code == 1 and ui.events.count("review_fallback") == 1
    assert [s.command for s in runner.ran if s.kind in ("setup", "build")] == [CARGO, SUBMODULES, CARGO]
    assert result.fallback_used and result.main_rerun and result.failed_step.command == CARGO
    assert "submodule missing" in result.error_output


def test_the_rerun_after_a_setup_only_fallback_does_not_repeat_the_package_installs():
    ui = FakeUI()
    p, runner, _ = make(ui, plan=SETUP_ONLY_FALLBACK)
    fail_main_times(runner, 1)
    p.run(opts())
    assert len([s for s in runner.ran if s.kind == "install"]) == 1


def test_yes_approves_the_fallback_without_asking():
    ui = FakeUI(interactive=False)
    p, runner, _ = make(ui, plan=WITH_FALLBACK, runner_kw={"fail_on": CARGO})
    result = p.run(opts(yes=True))
    assert "review_fallback" not in ui.events and ran(runner) == [CARGO, "./autogen.sh", "make"]
    assert result.fallback_used and any("fallback" in n.lower() for n in ui.notices)


def test_declined_fallback_is_exit_1_with_the_first_failure_and_runs_no_fallback_step():
    ui = FakeUI()
    ui.approve_fallback = False
    p, runner, _ = make(ui, plan=WITH_FALLBACK, runner_kw={"fail_on": CARGO})
    with pytest.raises(BuildFailedError) as exc:
        p.run(opts())
    assert exc.value.exit_code == 1 and ran(runner) == [CARGO]
    assert exc.value.result.failed_step.command == CARGO and not exc.value.result.fallback_used


@pytest.mark.parametrize("error", [StepTimeoutError("slow"), CancelledError("ctrl-c")])
def test_timeout_and_ctrl_c_never_start_the_fallback(error):
    ui = FakeUI()
    p, runner, _ = make(ui, plan=WITH_FALLBACK, runner_kw={"raise_on": (CARGO, error)})
    with pytest.raises(type(error)):
        p.run(opts())
    assert "review_fallback" not in ui.events and ran(runner) == []


def test_a_failed_fallback_reports_both_failures_and_does_not_fall_back_again():
    ui = FakeUI()
    p, runner, _ = make(ui, plan=WITH_FALLBACK, runner_kw={"fail_on": "make"})
    runner.fail_on = None
    original = runner.run

    def run(step):
        result = original(step)
        if step.command in (CARGO, "make"):
            return result.model_copy(update={"exit_code": 2, "output_tail": f"{step.command} broke"})
        return result

    runner.run = run
    with pytest.raises(BuildFailedError) as exc:
        p.run(opts())
    result = exc.value.result
    assert ui.events.count("review_fallback") == 1 and ran(runner) == [CARGO, "./autogen.sh", "make"]
    assert result.fallback_used and result.primary_failure.step.command == CARGO
    assert result.failed_step.command == "make" and "make broke" in result.error_output


def test_without_fallback_steps_the_first_failure_stands():
    ui = FakeUI()
    p, runner, _ = make(ui, runner_kw={"fail_on": CARGO})
    with pytest.raises(BuildFailedError) as exc:
        p.run(opts())
    assert "review_fallback" not in ui.events and exc.value.result.primary_failure is None


def test_a_failed_install_step_does_not_start_the_fallback():
    ui = FakeUI()
    p, _, _ = make(ui, plan=WITH_FALLBACK, runner_kw={"fail_on": "apt-get install -y x"})
    with pytest.raises(BuildFailedError):
        p.run(opts())
    assert "review_fallback" not in ui.events


def test_fallback_configure_steps_go_through_the_configure_loop():
    ui = FakeUI()
    p, holder, _ = make_configuring(ui, [(1, MISSING["zlib"])])
    plan = BuildPlan(project_kind="compiled", steps=[st("build", ["make", "-f", "ci.mk"])],
                     fallback_steps=[CONFIGURE.model_copy(update={"source": Source.PROSE}), CMAKE_BUILD])
    p.build_plan = lambda findings, **kw: plan.model_copy(deep=True)
    original = p.make_runner

    def make_runner(**kw):
        runner = original(**kw)
        runner.fail_on = ["make", "-f", "ci.mk"]
        return runner

    p.make_runner = make_runner
    result = p.run(opts())
    assert result.fallback_used and result.configure_rounds == [["zlib1g-dev"]]
    assert holder["runner"].configures == 2


def test_the_review_lists_the_fallback_steps():
    ui = FakeUI()
    p, _, _ = make(ui, plan=WITH_FALLBACK)
    p.run(opts())
    reviewed_plan, _, _ = ui.reviewed
    assert [s.command for s in reviewed_plan.fallback_steps] == ["./autogen.sh", "make"]
    assert "review_fallback" not in ui.events


def test_yes_approves_without_asking_and_still_shows_the_plan():
    ui = FakeUI(approve=False, interactive=False)
    p, runner, _ = make(ui, host_os="windows", choice=None)
    result = p.run(opts(yes=True))
    assert "review" not in ui.events and "show_plan" in ui.events
    assert ui.events.index("start") < ui.events.index("show_plan") < ui.events.index("run:install")
    assert runner.ran[0].command == "apt-get install -y x"
    assert result.prompts_asked == 0


def test_declined_review_stops_with_exit_5_runs_no_plan_step_and_removes_the_container():
    ui = FakeUI(approve=False)
    p, runner, _ = make(ui)
    with pytest.raises(NoPlanError) as exc:
        p.run(opts())
    assert runner.ran == []
    assert ui.events[-2:] == ["review", "stop"]
    assert exc.value.exit_code == 5 and exc.value.result.status == "no_plan"
    assert [r.tool for r in exc.value.result.missing] == ["x"]
    assert exc.value.result.prompts_asked == 0


def test_no_terminal_and_no_yes_stops_with_exit_5_before_anything_runs():
    ui = FakeUI(interactive=False)
    p, _, made = make(ui)
    with pytest.raises(NoPlanError) as exc:
        p.run(opts())
    assert ui.events == [] and made == []
    assert "--yes" in exc.value.message


def test_preview_without_a_terminal_still_shows_the_plan():
    ui = FakeUI(interactive=False)
    p, _, made = make(ui)
    result = p.run(opts(preview=True))
    assert ui.events[-1] == "show_plan" and made == [] and result.status == "ok"


def test_report_only_is_warned_and_run_continues():
    ui = FakeUI()
    report = InstallProposal(manager="report-only", packages=pkgs("libfoo"))
    p, _, _ = make(ui, host_os="macos", proposals=(report,), choice=None)
    result = p.run(opts())
    assert result.status == "ok"
    assert any("libfoo" in w for w in ui.warnings)
    assert [r.tool for r in result.missing] == ["libfoo"]


def test_build_failure_records_failed_step_and_stops_runner():
    ui = FakeUI()
    p, _, _ = make(ui, runner_kw={"fail_on": ["cargo", "build", "--release"]})
    with pytest.raises(BuildFailedError) as exc:
        p.run(opts())
    r = exc.value.result
    assert r.status == "build_failed"
    assert r.failed_step.command == ["cargo", "build", "--release"]
    assert "boom" in r.error_output
    assert [s.kind for s in r.completed_steps] == ["install"]
    assert ui.events[-1] == "stop"


@pytest.mark.parametrize("error, status", [(StepTimeoutError("slow"), "timeout"), (CancelledError("stop"), "cancelled")])
def test_timeout_and_cancel_kill_then_stop(error, status):
    ui = FakeUI()
    p, _, _ = make(ui, runner_kw={"raise_on": (["cargo", "build", "--release"], error)})
    with pytest.raises(type(error)) as exc:
        p.run(opts())
    assert ui.events[-2:] == ["kill", "stop"]
    assert exc.value.result.status == status
    assert [s.kind for s in exc.value.result.completed_steps] == ["install"]


def test_several_targets_ask_and_count_prompt():
    ui = FakeUI(choice="b")
    plan = COMPILED.model_copy(update={"targets": [Target(name="a"), Target(name="b")]})
    p, _, _ = make(ui, plan=plan)
    result = p.run(opts())
    assert "choose" in ui.events and result.prompts_asked == 1


def test_several_found_programs_ask_which():
    ui = FakeUI(choice="/w/bin/b")
    p, _, _ = make(ui, collected=Collected(programs=["/w/bin/a", "/w/bin/b"]))
    result = p.run(opts())
    assert result.program_path == "/w/bin/b" and result.prompts_asked == 1


def test_prose_steps_are_reviewed_with_the_rest_of_the_plan():
    plan = BuildPlan(project_kind="compiled", steps=[st("build", "make", source=Source.PROSE)])
    ui = FakeUI()
    p, runner, _ = make(ui, plan=plan, proposals=())
    p.run(opts())
    assert ui.events.count("review") == 1 and [s.command for s in runner.ran] == ["make"]
    assert ui.reviewed[0].steps[0].source == Source.PROSE
    ui = FakeUI(approve=False)
    p, runner, made = make(ui, plan=plan, proposals=())
    with pytest.raises(NoPlanError):
        p.run(opts())
    assert runner.ran == []


def test_local_folder_warns_output_written_in_place():
    ui = FakeUI()
    p, _, _ = make(ui, copy=WorkingCopy(path="/home/me/proj", in_place=True))
    p.run(opts())
    assert any("/home/me/proj" in w for w in ui.warnings)


def test_interpreted_in_container_commits_and_returns_launch_command():
    ui = FakeUI()
    plan = BuildPlan(
        project_kind="interpreted",
        steps=[st("setup", ["npm", "ci"]), st("launch", ["npm", "start"])],
    )
    p, runner, _ = make(ui, plan=plan, proposals=(), collected=Collected(launch=["npm", "start"]))
    result = p.run(opts())
    assert [s.kind for s in runner.ran] == ["setup"]
    assert "commit" in ui.events
    assert result.launch_command == "podman run recompt/abc npm start"


def test_linux_host_build_reports_missing_and_runs_no_installs():
    ui = FakeUI()
    p, runner, made = make(ui)
    p.run(opts(host_build=True))
    assert made[0]["host_build"] is True
    assert all(s.kind != "install" for s in runner.ran)
    assert any("cargo" in w for w in ui.warnings)


def test_claude_backend_gets_notice_before_sending():
    class Claude:
        name = "claude"
        model = "m"

        def extract_plan(self, sections, distro, manager):
            return ("plan", distro, manager)

    ui = FakeUI()
    seen = {}
    p, _, _ = make(ui, llm=Claude())
    p.detect = lambda copy, ctx: seen.setdefault("llm", ctx.llm) and []
    p.run(opts(preview=True))
    assert seen["llm"].extract_plan([], "fedora", "dnf") == ("plan", "fedora", "dnf")
    assert ui.notices and "Claude" in ui.notices[0]


def test_documents_are_read_on_every_run_and_join_the_other_findings():
    ui = FakeUI()
    build = Finding(detector="rust", steps=[st("build", ["cargo", "build"])])
    prose = Finding(detector="readme", steps=[st("build", "make", source=Source.PROSE)])
    seen = {}
    p, _, _ = make(ui, contexts=[])
    p.detect = lambda copy, ctx: ui.events.append("detect") or [build]
    p.readme = lambda copy, ctx: ui.events.append("readme") or seen.setdefault("ctx", ctx) and [prose]
    p.build_plan = lambda findings, **kw: (ui.events.append("plan"), seen.setdefault("findings", findings))[0] or COMPILED
    p.run(opts(preview=True))
    assert ui.events[:4] == ["resolve", "detect", "readme", "plan"]
    assert seen["findings"] == [build, prose]
    assert (seen["ctx"].distro, seen["ctx"].pkg_manager) == (FEDORA.distro, "dnf")


def test_container_build_checks_host_libraries_before_stop_and_warns_with_the_image_manager():
    ui = FakeUI()
    missing = [HostLibrary(name="libQt6Charts.so.6", package="qt6-qtcharts"),
               HostLibrary(name="libgone.so.2", package=None)]
    p, runner, checked = make_with_host_check(ui, missing)
    stopped_before_check = []
    p.host_check = (lambda inner: lambda *a: stopped_before_check.append("stop" in ui.events) or inner(*a))(p.host_check)
    result = p.run(opts())
    assert checked[0][0] == ["/w/target/release/tool"] and checked[0][1] == "/w"
    assert checked[0][2] is runner.capture and checked[0][3] == {"libc.so.6"}
    assert checked[0][4].name == "dnf"
    assert stopped_before_check == [False]
    assert result.status == "ok" and result.missing_host_libraries == missing
    warning = next(w for w in ui.warnings if "libQt6Charts.so.6" in w)
    assert "sudo dnf install qt6-qtcharts" in warning and "No dnf package" in warning and "libgone.so.2" in warning
    assert "apt" not in warning


def test_host_library_advice_lists_names_only_after_the_ubuntu_fallback():
    ui = FakeUI()
    p, _, _ = make_with_host_check(ui, [HostLibrary(name="libx.so.1", package="libx1"),
                                        HostLibrary(name="libgone.so.2", package=None)],
                                   choice=image_for({"ID": "opensuse-tumbleweed"}))
    p.run(opts())
    warning = next(w for w in ui.warnings if "libx.so.1" in w)
    assert "libgone.so.2" in warning and "own package manager" in warning
    assert "sudo" not in warning and "libx1" not in warning


@pytest.mark.parametrize("error", [StepTimeoutError("too slow"), CancelledError("stopped")])
def test_host_library_check_that_is_stopped_leaves_the_build_ok_with_a_warning(error):
    ui = FakeUI()
    p, _, _ = make_with_host_check(ui, error)
    result = p.run(opts())
    assert result.status == "ok" and result.program_path == "/w/target/release/tool"
    assert any("host library check" in w for w in ui.warnings)


def test_host_library_check_skipped_for_host_build_and_interpreted_projects():
    ui = FakeUI()
    p, _, checked = make_with_host_check(ui, [HostLibrary(name="x.so", package="x")])
    p.run(opts(host_build=True))
    plan = BuildPlan(project_kind="interpreted", steps=[st("launch", ["npm", "start"])])
    p2, _, checked2 = make_with_host_check(FakeUI(), [], plan=plan, proposals=(), collected=Collected(launch=["npm", "start"]))
    p2.run(opts())
    assert checked == [] and checked2 == []


def test_no_ldconfig_on_host_skips_host_library_check_with_warning():
    ui = FakeUI()
    p, _, checked = make_with_host_check(ui, [])
    p.host_libraries = lambda: None
    result = p.run(opts())
    assert checked == [] and result.status == "ok"
    assert any("ldconfig" in w for w in ui.warnings)


UDEV = SystemNeed(kind="header", name="libudev.h", origin="CMakeLists.txt")
SDL = SystemNeed(kind="pkgconfig", name="sdl2", required=False, origin="CMakeLists.txt")


def make_resolving(ui, requirements, proposals, resolved, known=None, **kw):
    plan = COMPILED.model_copy(update={"requirements": requirements, "system_needs": [UDEV, SDL]})
    p, runner, made = make(ui, plan=plan, proposals=proposals, **kw)
    runner.capture = lambda argv, **kwargs: None
    p.host_check = lambda *args: ([], [])
    seen = {}

    def check_names(names, capture, adapter):
        seen["checked"] = (list(names), adapter.name)
        good = [n for n in names if n in (known or names)]
        return good, [n for n in names if n not in good]

    def resolve_needs(needs, capture, adapter):
        seen["needs"] = (list(needs), adapter.name, "start" in ui.events)
        return resolved, ["No package found for these build needs: thing"]

    p.check_names, p.resolve_needs = check_names, resolve_needs
    p.propose = lambda reqs, host, **k: seen.setdefault("proposed", [r.tool for r in reqs]) and list(proposals)
    return p, runner, seen


def test_container_run_resolves_needs_after_start_and_installs_the_required_packages():
    ui = FakeUI()
    reqs = [Requirement(tool="cargo", source=Source.BUILD_FILE),
            Requirement(tool="libx11-devel", source=Source.CI, manager="dnf"),
            Requirement(tool="bogus-devel", source=Source.CI, manager="dnf")]
    proposal = InstallProposal(manager="dnf", packages=pkgs("gcc", "libx11-devel", "bogus-devel"),
                               commands=[st("install", "dnf install old", as_root=True)])
    resolved = [ResolvedNeed(need=UDEV, package="systemd-devel", rule="only candidate"),
                ResolvedNeed(need=SDL, rule="optional, not searched")]
    p, runner, seen = make_resolving(ui, reqs, (proposal,), resolved, known=["libx11-devel"])
    result = p.run(opts())
    assert seen["checked"] == (["libx11-devel", "bogus-devel"], "dnf")
    assert seen["needs"] == ([UDEV, SDL], "dnf", True)
    [install] = [s for s in runner.ran if s.kind == "install"]
    assert install.command == dnf.ADAPTER.install(["gcc", "libx11-devel", "systemd-devel"]) and install.as_root
    assert result.status == "ok" and result.resolved_needs == resolved
    assert any("bogus-devel" in w and "dnf" in w for w in ui.warnings)
    assert any("No package found" in w for w in ui.warnings)
    assert ui.events.index("review") < ui.events.index("run:install")
    _, proposals, reviewed_needs = ui.reviewed
    assert reviewed_needs == resolved
    [dnf_proposal] = [pr for pr in proposals if pr.manager == "dnf"]
    by_name = {pkg.name: pkg for pkg in dnf_proposal.packages}
    assert set(by_name) == {"gcc", "libx11-devel", "systemd-devel"}
    assert (by_name["systemd-devel"].source, by_name["systemd-devel"].origin) == (Source.BUILD_FILE, "CMakeLists.txt")


def test_declined_review_lists_the_resolved_packages_as_not_installed():
    ui = FakeUI(approve=False)
    resolved = [ResolvedNeed(need=UDEV, package="systemd-devel", rule="only candidate")]
    p, runner, _ = make_resolving(ui, [Requirement(tool="cargo", source=Source.BUILD_FILE)], (INSTALL,), resolved)
    with pytest.raises(NoPlanError) as exc:
        p.run(opts())
    assert runner.ran == []
    assert {r.tool for r in exc.value.result.missing} == {"x", "systemd-devel"}


def test_unknown_requirement_names_become_needs_and_are_not_proposed_as_packages():
    ui = FakeUI()
    reqs = [Requirement(tool="cargo", source=Source.BUILD_FILE),
            Requirement(tool="lrelease", source=Source.PROSE, origin="README.md")]
    resolved = [ResolvedNeed(need=SystemNeed(kind="tool", name="lrelease", source=Source.PROSE), package="qt6-linguist",
                             rule="highest number")]
    p, runner, seen = make_resolving(ui, reqs, (), resolved)
    p.run(opts())
    assert seen["proposed"] == ["cargo"]
    names = [n.name for n in seen["needs"][0]]
    assert names == ["libudev.h", "sdl2", "lrelease"]
    [install] = [s for s in runner.ran if s.kind == "install"]
    assert install.command == dnf.ADAPTER.install(["qt6-linguist"])


def test_host_build_and_runners_without_capture_do_not_resolve():
    ui = FakeUI()
    p, runner, seen = make_resolving(ui, [Requirement(tool="lrelease", source=Source.PROSE)], (INSTALL,), [])
    p.run(opts(host_build=True))
    p2, runner2, seen2 = make_resolving(FakeUI(), [Requirement(tool="x", source=Source.CI, manager="dnf")], (INSTALL,), [])
    del runner2.capture
    p2.run(opts())
    assert "needs" not in seen and "checked" not in seen2 and "needs" not in seen2
    assert [s.command for s in runner2.ran if s.kind == "install"] == ["apt-get install -y x"]


CONFIGURE = st("build", ["cmake", "-S", ".", "-B", "build"])
CMAKE_BUILD = st("build", ["cmake", "--build", "build"])
MISSING = {
    "zlib": "CMake Error at CMakeLists.txt:3 (find_package):\n  Could NOT find ZLIB (missing: ZLIB_LIBRARY ZLIB_INCLUDE_DIR)",
    "sdl2": "--   Package 'sdl2', required by 'virtual:world', not found\n"
            "CMake Error at /usr/share/cmake-3.28/Modules/FindPkgConfig.cmake:619 (message):\n"
            "  The following required packages were not found:\n\n   - sdl2>=2.0\n",
    "udev": 'meson.build:2:0: ERROR: Dependency "libudev" not found, tried pkgconfig and cmake',
    "png": "  Could NOT find PNG (missing: PNG_LIBRARY PNG_PNG_INCLUDE_DIR)",
}
PACKAGES = {"zlib": "zlib1g-dev", "sdl2": "libsdl2-dev", "libudev": "libudev-dev", "png": "libpng-dev"}


class ConfigureRunner(FakeRunner):
    """Plays one scripted (exit code, output) per configure attempt through on_output."""

    def __init__(self, events, attempts, on_output):
        super().__init__(events)
        self.attempts, self.on_output, self.configures = list(attempts), on_output, 0
        self.capture = lambda argv, **kwargs: None

    def run(self, step):
        if step.command != CONFIGURE.command:
            return super().run(step)
        self.ran.append(step)
        self.events.append("run:configure")
        self.configures += 1
        code, text = self.attempts.pop(0) if self.attempts else (0, "-- Configuring done")
        for line in text.splitlines():
            self.on_output(line)
        return StepResult(step=step, exit_code=code, output_tail=text[-200:])


def make_configuring(ui, attempts, packages=PACKAGES, host_os="linux"):
    plan = BuildPlan(project_kind="compiled", steps=[CONFIGURE, CMAKE_BUILD])
    p, _, _ = make(ui, plan=plan, proposals=(), host_os=host_os, choice=FEDORA if host_os == "linux" else None)
    holder, searched = {}, []

    def make_runner(**kw):
        ui.events.append("make_runner")
        holder["runner"] = ConfigureRunner(ui.events, attempts, kw["on_output"])
        if host_os != "linux":
            del holder["runner"].capture
        return holder["runner"]

    def resolve_needs(needs, capture, adapter):
        searched.append([(n.kind, n.name, n.source) for n in needs])
        found = []
        for need in needs:
            package = next((pkg for key, pkg in packages.items() if key in need.name.lower()), None)
            found.append(ResolvedNeed(need=need, package=package, rule="test rule" if package else "no package found"))
        return found, []

    p.make_runner, p.resolve_needs = make_runner, resolve_needs
    p.host_check = lambda *args: ([], [])
    return p, holder, searched


def installs(runner):
    return [s.command for s in runner.ran if s.kind == "install"]


def no_header(path):
    return f"src/a.cpp:1:10: fatal error: {path}: No such file or directory\ncompilation terminated.\n"


class BuildRunner(ConfigureRunner):
    """Configure passes; plays one scripted (exit code, output) per build attempt."""

    def __init__(self, events, builds, on_output):
        super().__init__(events, [], on_output)
        self.builds, self.compiles = list(builds), 0

    def run(self, step):
        if step.command != CMAKE_BUILD.command:
            return super().run(step)
        self.ran.append(step)
        self.events.append("run:compile")
        self.compiles += 1
        code, text = self.builds.pop(0) if self.builds else (0, "[100%] Built target app")
        for line in text.splitlines():
            self.on_output(line)
        return StepResult(step=step, exit_code=code, output_tail=text[-200:])


HEADER_PACKAGES = {"qplatformnativeinterface": "qt6-base-private-dev", "zlib.h": "zlib1g-dev", "png.h": "libpng-dev",
                   "tiff.h": "libtiff-dev"}


def make_building(ui, builds, rule="highest number", copy=None):
    plan = BuildPlan(project_kind="compiled", steps=[CONFIGURE, CMAKE_BUILD])
    p, _, _ = make(ui, plan=plan, proposals=(), copy=copy)
    holder, searched = {}, []

    def make_runner(**kw):
        holder["runner"] = BuildRunner(ui.events, builds, kw["on_output"])
        return holder["runner"]

    def resolve_needs(needs, capture, adapter):
        searched.append([(n.kind, n.name, n.path_suffixes) for n in needs])
        found = []
        for need in needs:
            package = next((pkg for key, pkg in HEADER_PACKAGES.items() if key in need.name), None)
            found.append(ResolvedNeed(need=need, package=package, rule=rule if package else "not found"))
        return found, []

    p.make_runner, p.resolve_needs = make_runner, resolve_needs
    p.host_check = lambda *args: ([], [])
    return p, holder, searched


QPA = "qpa/qplatformnativeinterface.h"


def test_a_missing_header_at_compile_time_is_installed_in_a_build_round_and_the_build_runs_again():
    ui = FakeUI()
    p, holder, searched = make_building(ui, [(2, no_header(QPA))])
    result = p.run(opts())
    runner = holder["runner"]
    assert searched == [[("header", QPA, ["**"])]]
    assert installs(runner) == [dnf.ADAPTER.install(["qt6-base-private-dev"])]
    assert runner.compiles == 2 and result.status == "ok"
    assert result.build_rounds == [["qt6-base-private-dev"]] and result.configure_rounds == []
    assert any(n.startswith("Build round 1: installing qt6-base-private-dev") for n in ui.notices)


def test_all_missing_headers_of_one_compile_go_into_one_round():
    ui = FakeUI()
    p, holder, _ = make_building(ui, [(2, no_header("zlib.h") + no_header("png.h"))])
    result = p.run(opts())
    assert result.build_rounds == [["zlib1g-dev", "libpng-dev"]] and holder["runner"].compiles == 2


def test_the_same_header_missing_after_its_round_stops_the_loop_with_a_warning():
    ui = FakeUI()
    p, holder, _ = make_building(ui, [(2, no_header(QPA)), (2, no_header(QPA))])
    with pytest.raises(BuildFailedError) as exc:
        p.run(opts())
    assert exc.value.exit_code == 1 and holder["runner"].compiles == 2
    assert exc.value.result.build_rounds == [["qt6-base-private-dev"]]
    assert any(QPA in w and "still" in w for w in ui.warnings)


def test_build_rounds_stop_at_two():
    ui = FakeUI()
    p, holder, _ = make_building(ui, [(2, no_header("zlib.h")), (2, no_header("png.h")), (2, no_header("tiff.h"))])
    with pytest.raises(BuildFailedError):
        p.run(opts())
    assert holder["runner"].compiles == 3 and len(installs(holder["runner"])) == 2


def test_a_package_picked_only_by_name_order_is_reported_not_installed():
    ui = FakeUI()
    p, holder, _ = make_building(ui, [(2, no_header(QPA))], rule="first by name")
    with pytest.raises(BuildFailedError):
        p.run(opts())
    assert installs(holder["runner"]) == [] and holder["runner"].compiles == 1
    assert any(QPA in w for w in ui.warnings)


def test_a_header_the_working_copy_provides_is_reported_not_searched(tmp_path):
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "config.h").write_text("")
    ui = FakeUI()
    copy = WorkingCopy(path=str(tmp_path), in_place=False, url="u")
    p, holder, searched = make_building(ui, [(2, no_header("config.h"))], copy=copy)
    with pytest.raises(BuildFailedError):
        p.run(opts())
    assert searched == [] and installs(holder["runner"]) == []
    assert any("config.h" in w for w in ui.warnings)


def test_failed_configure_is_read_resolved_reviewed_installed_and_run_again():
    ui = FakeUI()
    p, holder, searched = make_configuring(ui, [(1, MISSING["zlib"])])
    result = p.run(opts())
    runner = holder["runner"]
    assert searched == [[("pkgconfig", "zlib", Source.CONFIGURE)]]
    assert installs(runner) == [dnf.ADAPTER.install(["zlib1g-dev"])]
    assert runner.configures == 2 and runner.ran[-1].command == CMAKE_BUILD.command
    assert ui.events.count("review") == 2
    second_plan, proposals, resolved = ui.reviewed
    assert [s.command for s in second_plan.steps] == [CONFIGURE.command]
    assert [pkg.name for pr in proposals for pkg in pr.packages] == ["zlib1g-dev"]
    assert [pkg.source for pr in proposals for pkg in pr.packages] == [Source.CONFIGURE]
    assert [r.package for r in resolved] == ["zlib1g-dev"]
    assert result.status == "ok" and result.configure_rounds == [["zlib1g-dev"]]
    assert result.prompts_asked == 0


def test_yes_approves_the_second_review():
    ui = FakeUI(approve=False, interactive=False)
    p, holder, _ = make_configuring(ui, [(1, MISSING["sdl2"])])
    result = p.run(opts(yes=True))
    assert "review" not in ui.events and result.status == "ok"
    assert installs(holder["runner"]) == [dnf.ADAPTER.install(["libsdl2-dev"])]


def test_declined_second_review_keeps_the_configure_failure_as_exit_1():
    ui = FakeUI()
    p, holder, _ = make_configuring(ui, [(1, MISSING["zlib"])])
    ui.approve = True

    def review(plan, proposals, resolved):
        ui.events.append("review")
        return ui.events.count("review") == 1

    ui.review = review
    with pytest.raises(BuildFailedError) as exc:
        p.run(opts())
    assert exc.value.exit_code == 1
    assert installs(holder["runner"]) == [] and holder["runner"].configures == 1
    assert exc.value.result.failed_step.command == CONFIGURE.command
    assert [r.tool for r in exc.value.result.missing] == ["zlib1g-dev"]


def test_at_most_three_rounds():
    ui = FakeUI()
    attempts = [(1, MISSING[key]) for key in ("zlib", "sdl2", "udev", "png")]
    p, holder, _ = make_configuring(ui, attempts)
    with pytest.raises(BuildFailedError) as exc:
        p.run(opts())
    assert holder["runner"].configures == 4
    assert len(installs(holder["runner"])) == 3
    assert exc.value.result.configure_rounds == [["zlib1g-dev"], ["libsdl2-dev"], ["libudev-dev"]]


def test_a_round_that_finds_nothing_new_ends_the_loop():
    ui = FakeUI()
    p, holder, searched = make_configuring(ui, [(1, MISSING["zlib"]), (1, MISSING["zlib"])])
    with pytest.raises(BuildFailedError):
        p.run(opts())
    assert holder["runner"].configures == 2 and len(searched) == 1


def test_needs_without_a_package_end_the_loop_without_a_review():
    ui = FakeUI()
    p, holder, searched = make_configuring(ui, [(1, MISSING["zlib"])], packages={})
    with pytest.raises(BuildFailedError):
        p.run(opts())
    assert len(searched) == 1 and ui.events.count("review") == 1 and installs(holder["runner"]) == []


def test_a_failed_non_configure_step_does_not_start_the_loop():
    ui = FakeUI()
    p, holder, searched = make_configuring(ui, [])
    original = ConfigureRunner.run

    def failing_build(self, step):
        if step.command == CMAKE_BUILD.command:
            self.on_output(MISSING["zlib"])
            return StepResult(step=step, exit_code=2, output_tail="x")
        return original(self, step)

    ConfigureRunner.run = failing_build
    try:
        with pytest.raises(BuildFailedError):
            p.run(opts())
    finally:
        ConfigureRunner.run = original
    assert searched == []


def test_host_runs_have_no_configure_loop():
    ui = FakeUI()
    p, holder, searched = make_configuring(ui, [(1, MISSING["zlib"])], host_os="macos")
    with pytest.raises(BuildFailedError):
        p.run(opts())
    assert searched == [] and holder["runner"].configures == 1


class Captured:
    def __init__(self, returncode=0, stdout=""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, ""


def probing(runner, version="cmake version 3.28.3", recorded=()):
    """Makes the runner's capture answer like a container with CMake and the probe."""
    runner.captured, recorded = [], list(recorded)

    def capture(argv, **kwargs):
        runner.captured.append(argv)
        runner.events.append("capture:" + argv[0])
        if argv[:2] == ["cmake", "--version"]:
            return Captured(0, version)
        if argv[0] == "cat":
            return Captured(0, recorded.pop(0) if recorded else "")
        return Captured(0, "")

    runner.capture = capture


def make_probing(ui, attempts, recorded, version="cmake version 3.28.3", plan_needs=()):
    p, holder, searched = make_configuring(ui, attempts)
    plan = BuildPlan(project_kind="compiled", steps=[CONFIGURE, CMAKE_BUILD], system_needs=list(plan_needs))
    p.build_plan = lambda findings, **kw: plan.model_copy(deep=True)
    original = p.make_runner

    def make_runner(**kw):
        runner = original(**kw)
        probing(runner, version, recorded)
        return runner

    p.make_runner = make_runner
    return p, holder, searched


def test_cmake_probe_runs_before_the_first_configure_and_its_needs_are_installed_first():
    ui = FakeUI()
    p, holder, searched = make_probing(ui, [], ["ZLIB;REQUIRED\nPNG;REQUIRED"])
    result = p.run(opts())
    runner = holder["runner"]
    probe = next(argv for argv in runner.captured if "-DCMAKE_PROJECT_TOP_LEVEL_INCLUDES=/opt/recompt/probe.cmake" in argv)
    assert probe[:5] == ["cmake", "-S", ".", "-B", "/tmp/recompt-probe"]
    assert searched[0] == [("pkgconfig", "zlib", Source.CONFIGURE), ("pkgconfig", "png", Source.CONFIGURE)]
    assert installs(runner) == [dnf.ADAPTER.install(["zlib1g-dev", "libpng-dev"])]
    assert ui.events.index("capture:cmake") < ui.events.index("run:install") < ui.events.index("run:configure")
    assert runner.configures == 1 and result.configure_rounds == [["zlib1g-dev", "libpng-dev"]]


def test_probe_runs_again_before_each_rerun_and_finds_what_an_early_stop_hid():
    ui = FakeUI()
    p, holder, searched = make_probing(ui, [(1, MISSING["sdl2"])], ["ZLIB;REQUIRED", "ZLIB;REQUIRED\nPNG;REQUIRED"])
    p.run(opts())
    assert searched == [
        [("pkgconfig", "zlib", Source.CONFIGURE)],
        [("pkgconfig", "png", Source.CONFIGURE), ("pkgconfig", "sdl2", Source.CONFIGURE)],
    ]
    assert holder["runner"].configures == 2


def test_needs_the_plan_already_had_are_not_searched_again():
    ui = FakeUI()
    known = SystemNeed(kind="pkgconfig", name="zlib", origin="CMakeLists.txt")
    p, _, searched = make_probing(ui, [], ["ZLIB;REQUIRED"], plan_needs=[known])
    p.resolve_needs_calls = searched
    p.run(opts())
    assert [n for call in searched for n in call if n[1] == "zlib" and n[2] == Source.CONFIGURE] == []


def test_an_optional_plan_need_that_configure_shows_as_required_gets_a_round():
    ui = FakeUI()
    optional = SystemNeed(kind="pkgconfig", name="png", required=False, origin="CMakeLists.txt")
    p, holder, _ = make_probing(ui, [(1, MISSING["png"])], [], plan_needs=[optional])
    result = p.run(opts())
    assert installs(holder["runner"]) == [dnf.ADAPTER.install(["libpng-dev"])]
    assert holder["runner"].configures == 2 and result.configure_rounds == [["libpng-dev"]]


def test_an_optional_probe_need_that_configure_shows_as_required_gets_a_round():
    ui = FakeUI()
    p, holder, _ = make_probing(ui, [(1, MISSING["png"])], ["PNG", "PNG"])
    result = p.run(opts())
    assert installs(holder["runner"]) == [dnf.ADAPTER.install(["libpng-dev"])]
    assert result.configure_rounds == [["libpng-dev"]]


def _timing_out_probe(p):
    original = p.make_runner

    def make_runner(**kw):
        runner = original(**kw)
        capture = runner.capture

        def timing_out(argv, **kwargs):
            if any(a.startswith("-DCMAKE_PROJECT_TOP_LEVEL_INCLUDES") for a in argv):
                runner.captured.append(argv)
                raise StepTimeoutError("The CMake probe ran out of time")
            return capture(argv, **kwargs)

        runner.capture = timing_out
        return runner

    p.make_runner = make_runner


def test_probe_timeout_ends_the_run_as_a_timeout_and_uses_no_removed_container():
    ui = FakeUI()
    p, holder, _ = make_probing(ui, [], ["ZLIB;REQUIRED"])
    _timing_out_probe(p)
    with pytest.raises(StepTimeoutError) as exc:
        p.run(opts())
    runner = holder["runner"]
    assert exc.value.result.status == "timeout"
    assert not any(argv[0] in ("cat", "rm") for argv in runner.captured)
    assert runner.configures == 0 and "kill" in ui.events


def test_declined_probe_round_still_runs_the_configure_and_lists_the_package_as_missing():
    ui = FakeUI()
    p, holder, _ = make_probing(ui, [], ["ZLIB;REQUIRED"])

    def review(plan, proposals, resolved):
        ui.events.append("review")
        return ui.events.count("review") == 1

    ui.review = review
    result = p.run(opts())
    assert installs(holder["runner"]) == [] and holder["runner"].configures == 1
    assert result.status == "ok" and [r.tool for r in result.missing] == ["zlib1g-dev"]


def test_a_failed_install_round_stops_the_run_at_the_install_step():
    ui = FakeUI()
    p, holder, _ = make_configuring(ui, [(1, MISSING["zlib"])])
    original = p.make_runner

    def make_runner(**kw):
        runner = original(**kw)
        runner.fail_on = dnf.ADAPTER.install(["zlib1g-dev"])
        return runner

    p.make_runner = make_runner
    with pytest.raises(BuildFailedError) as exc:
        p.run(opts())
    assert exc.value.result.failed_step.command == dnf.ADAPTER.install(["zlib1g-dev"])
    assert holder["runner"].configures == 1


def test_old_cmake_skips_the_probe_with_a_notice():
    ui = FakeUI()
    p, holder, searched = make_probing(ui, [], ["ZLIB;REQUIRED"], version="cmake version 3.22.1")
    p.run(opts())
    assert not any("-DCMAKE_PROJECT_TOP_LEVEL_INCLUDES=/opt/recompt/probe.cmake" in a for a in holder["runner"].captured)
    assert any("3.24" in n for n in ui.notices)
    assert searched == []


def test_shell_script_configure_steps_are_not_probed():
    ui = FakeUI()
    p, holder, _ = make_probing(ui, [], ["ZLIB;REQUIRED"])
    script = st("build", "mkdir -p build && cmake -S . -B build")
    p.build_plan = lambda findings, **kw: BuildPlan(project_kind="compiled", steps=[script])
    p.run(opts())
    assert not any(a[:1] == ["cmake"] and "-S" in a for a in holder["runner"].captured)


@pytest.mark.parametrize("command", [
    ["cmake", "-S", ".", "-B", "build", "-G", "Ninja"],
    "mkdir build && cd build\ncmake .. -B . -DX=1",
    ["meson", "setup", "build"],
    "./configure --prefix=/usr",
    "cmake -DCMAKE_BUILD_TYPE=Release ..",
    "mkdir -p build && cd build && cmake ..",
    "cmake -Bbuild -S.",
    "cmake -G Ninja -S . -B build",
    "cd build; cmake -DX=1 ..",
    "meson build",
    "meson setup --buildtype=release build",
    "../configure --prefix=/usr",
    "sh ./configure",
    "./autogen.sh && ./configure",
    "cmake -S . -B build && cmake --build build",
])
def test_configure_steps_are_recognised(command):
    from recompt.pipeline import is_configure

    assert is_configure(st("build", command))


@pytest.mark.parametrize("command", [
    ["cmake", "--build", "build"],
    ["make", "-j4"],
    "ninja -C build",
    "cmake --build build --parallel",
    "cmake --install build",
    "cmake -E make_directory build",
    "cmake -P script.cmake",
    "meson compile -C build",
    "meson test -C build",
    "meson install -C build",
    "meson configure build -Dx=y",
    "make configure",
    "echo ./configure",
])
def test_other_steps_are_not_configure_steps(command):
    from recompt.pipeline import is_configure

    assert not is_configure(st("build", command))
