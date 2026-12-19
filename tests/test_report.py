from recompt.models import (
    BuildPlan,
    InstallProposal,
    PlanNote,
    ProposedPackage,
    Requirement,
    ResolvedNeed,
    RunResult,
    Source,
    Step,
    StepResult,
    SystemNeed,
)
from recompt.report import RunLog, format_plan, format_result


def st(kind, cmd, source=Source.BUILD_FILE, origin="Cargo.toml"):
    return Step(kind=kind, command=cmd, source=source, origin=origin)


PLAN = BuildPlan(
    project_kind="compiled",
    steps=[st("build", ["cargo", "build", "--release"]), st("build", "make docs", Source.PROSE, "README.md")],
    notes=[
        PlanNote(kind="conflict", message="Using steps from build_file; ignored 2 step(s) from ci"),
        PlanNote(kind="warning", message="Dockerfile exposes port(s) 8080; recompt does not map ports"),
    ],
)


def pkg(name, source=Source.BUILD_FILE, origin="CMakeLists.txt"):
    return ProposedPackage(name=name, source=source, origin=origin)


def test_plan_shows_each_step_source_notes_and_installs():
    text = format_plan(PLAN, [InstallProposal(manager="apt", packages=[pkg("cmake"), pkg("pkg-config")])])
    assert "cargo build --release" in text and "Cargo.toml" in text
    assert "make docs" in text and "README.md" in text
    assert "ignored 2 step(s) from ci" in text
    assert "8080" in text
    assert "apt:" in text and "cmake" in text and "pkg-config" in text


def lines_with(text, word):
    return [line for line in text.splitlines() if word in line]


def test_prose_items_are_marked_as_read_by_the_llm():
    proposals = [InstallProposal(manager="apt", packages=[pkg("cmake"), pkg("qttools5-dev", Source.PROSE, "README.md")])]
    text = format_plan(PLAN, proposals)
    [step] = lines_with(text, "make docs")
    assert "LLM" in step
    [prose_pkg] = lines_with(text, "qttools5-dev")
    assert "README.md" in prose_pkg and "LLM" in prose_pkg
    [build_pkg] = lines_with(text, "cmake")
    assert "CMakeLists.txt" in build_pkg and "LLM" not in build_pkg


def test_system_needs_show_picks_alternatives_rules_unresolved_and_optional():
    udev = SystemNeed(kind="header", name="libudev.h", origin="CMakeLists.txt")
    sdl = SystemNeed(kind="pkgconfig", name="sdl2", required=False, origin="CMakeLists.txt")
    zip_need = SystemNeed(kind="tool", name="zipcmp", origin="CMakeLists.txt")
    resolved = [
        ResolvedNeed(need=udev, package="systemd-devel", candidates=["libudev-devel"], rule="shortest name"),
        ResolvedNeed(need=sdl, rule="optional, not searched"),
        ResolvedNeed(need=zip_need, rule="no package found"),
    ]
    text = format_plan(PLAN, [], resolved)
    [pick] = lines_with(text, "libudev.h")
    assert "systemd-devel" in pick and "libudev-devel" in pick and "shortest name" in pick
    [optional] = lines_with(text, "sdl2")
    assert "optional" in optional
    [missing] = lines_with(text, "zipcmp")
    assert "no package" in missing


def test_refused_and_report_only_packages_and_hints_are_shown():
    plan = PLAN.model_copy(update={"notes": [PlanNote(kind="hint", message="Packages for apt, not installed: libfoo-dev")]})
    report = InstallProposal(manager="report-only", packages=[pkg("x;id", Source.CI, "ci.yml")])
    text = format_plan(plan, [report])
    assert "x;id" in text and "not installed" in text.lower()
    assert "Packages for apt" in text


def test_result_ok_program_and_launch():
    assert "/w/target/release/tool" in format_result(RunResult(status="ok", program_path="/w/target/release/tool"))
    assert "npm start" in format_result(RunResult(status="ok", launch_command="cd /w && npm start"))


def test_result_failure_shows_step_output_and_missing():
    result = RunResult(
        status="build_failed",
        failed_step=st("build", ["make"]),
        error_output="cc: error: no input files",
        missing=[Requirement(tool="libfoo", source=Source.BUILD_FILE)],
        log_path="/logs/run.log",
    )
    text = format_result(result)
    assert "make" in text and "no input files" in text and "libfoo" in text and "/logs/run.log" in text


def test_configure_rounds_are_listed_in_the_result():
    result = RunResult(status="ok", program_path="/w/t", configure_rounds=[["zlib1g-dev"], ["libsdl2-dev", "libpng-dev"]])
    text = format_result(result)
    assert "round 1: zlib1g-dev" in text and "round 2: libsdl2-dev, libpng-dev" in text


def test_build_rounds_are_listed_apart_from_configure_rounds():
    result = RunResult(status="ok", program_path="/w/t", build_rounds=[["qt6-base-private-dev"]])
    text = format_result(result)
    assert "Installed after compile errors:" in text and "round 1: qt6-base-private-dev" in text
    assert "configure errors" not in text


README_MAKE = st("build", "make", Source.PROSE, "README.md")


def test_plan_lists_fallback_steps_as_used_only_if_the_main_steps_fail():
    text = format_plan(PLAN.model_copy(update={"fallback_steps": [README_MAKE]}), [])
    heading = text.index("used only if the main steps fail")
    [fallback] = [line for line in text.splitlines()[text[:heading].count("\n") + 1:] if line.strip().startswith("build")]
    assert "make" in fallback and "README.md" in fallback and "LLM" in fallback


def test_plan_without_fallback_steps_has_no_fallback_section():
    assert "used only if" not in format_plan(PLAN, [])


def test_result_built_by_the_fallback_names_the_main_failure():
    primary = StepResult(step=st("build", ["cmake", "--build", "build"]), exit_code=2, output_tail="ld: cannot find -lfoo")
    result = RunResult(status="ok", program_path="/w/t", fallback_used=True, primary_failure=primary)
    text = format_result(result)
    assert "fallback" in text.lower() and "cmake --build build" in text and "/w/t" in text


def test_a_failed_fallback_shows_both_failures():
    primary = StepResult(step=st("build", ["cmake", "--build", "build"]), exit_code=2, output_tail="ld: cannot find -lfoo")
    result = RunResult(status="build_failed", fallback_used=True, primary_failure=primary,
                       failed_step=README_MAKE, error_output="make: *** No rule to make target")
    text = format_result(result)
    assert "cmake --build build" in text and "cannot find -lfoo" in text
    assert "make" in text and "No rule to make target" in text


def test_a_passed_rerun_after_a_setup_only_fallback_says_the_main_steps_built_it():
    primary = StepResult(step=st("build", ["cmake", "-S", ".", "-B", "build"]), exit_code=1, output_tail="no submodule")
    result = RunResult(status="ok", program_path="/w/t", fallback_used=True, main_rerun=True, primary_failure=primary)
    text = format_result(result)
    assert "Built with the fallback steps" not in text
    assert "main steps passed when run again" in text and "cmake -S . -B build" in text and "/w/t" in text


def test_a_failed_rerun_after_a_setup_only_fallback_does_not_blame_the_fallback_steps():
    primary = StepResult(step=st("build", ["cmake", "-S", ".", "-B", "build"]), exit_code=1, output_tail="no submodule")
    result = RunResult(status="build_failed", fallback_used=True, main_rerun=True, primary_failure=primary,
                       failed_step=primary.step, error_output="Could NOT find LIBEVDEV")
    text = format_result(result)
    assert "fallback steps from the documents failed" not in text
    assert "main steps were run again and failed" in text and "Could NOT find LIBEVDEV" in text


def test_a_declined_fallback_shows_the_failure_once():
    primary = StepResult(step=st("build", ["make"]), exit_code=2, output_tail="boom")
    result = RunResult(status="build_failed", primary_failure=primary, failed_step=primary.step, error_output="boom")
    assert format_result(result).count("boom") == 1


def test_declined_plan_result_lists_the_packages_that_would_have_been_installed():
    result = RunResult(status="no_plan", missing=[Requirement(tool="libfoo-dev", source=Source.BUILD_FILE)])
    text = format_result(result)
    assert "would have been installed" in text.lower() and "libfoo-dev" in text


def test_log_has_every_command_and_no_credentials(tmp_path):
    path = tmp_path / "run.log"
    log = RunLog(path)
    log.command(st("build", ["git", "clone", "https://user:secret@example.org/r.git"]))
    log.command(st("build", "make all"))
    log.line("fetching https://bob:pw@example.org/x")
    log.shell("apt-file -a amd64 search -x -f /tmp/recompt-patterns")
    log.close()
    text = path.read_text()
    assert "$ git clone https://example.org/r.git" in text
    assert "$ make all" in text
    assert "$ apt-file -a amd64 search -x -f /tmp/recompt-patterns" in text
    assert "secret" not in text and "pw@" not in text
