import pytest

from recompt.errors import NoPlanError
from recompt.models import Finding, PlanNote, Requirement, Source, Step, Target, WorkingCopy
from recompt.planner import build_plan

COPY = WorkingCopy(path="/nonexistent", in_place=True)


def s(kind, cmd, source, origin="x"):
    return Step(kind=kind, command=cmd, source=source, origin=origin)


def r(tool, source, version=None):
    return Requirement(tool=tool, min_version=version, source=source, origin="x")


RUST = Finding(
    detector="rust",
    ecosystem="rust",
    requirements=[r("cargo", Source.BUILD_FILE, "1.74")],
    steps=[s("build", ["cargo", "build", "--release"], Source.BUILD_FILE, "Cargo.toml")],
    targets=[Target(name="tool", expected_path="target/release/tool")],
)
CI = Finding(
    detector="github_actions",
    requirements=[r("libssl-dev", Source.CI), r("cargo", Source.CI)],
    steps=[
        Step(kind="install", command="apt-get install -y libssl-dev", source=Source.CI, as_root=True, cwd="/"),
        s("build", "cargo build --verbose", Source.CI, "ci.yml:build"),
    ],
    notes=[PlanNote(kind="skipped", message="CI step not needed to build: test")],
)
DOCKER = Finding(detector="dockerfile", requirements=[r("pkg-config", Source.DOCKERFILE)])


def plan(findings):
    return build_plan(findings, copy=COPY, host_os="linux")


PROSE = Finding(
    detector="readme",
    requirements=[r("qt6-tools", Source.PROSE)],
    steps=[
        s("setup", "./autogen.sh", Source.PROSE, "README.md"),
        s("build", "make", Source.PROSE, "README.md"),
        s("launch", "./tool", Source.PROSE, "README.md"),
    ],
)


def test_build_files_win_and_lower_sources_add_requirements_only():
    p = plan([RUST, CI, DOCKER])
    assert [st.command for st in p.steps] == [["cargo", "build", "--release"]]
    assert all(st.kind != "install" for st in p.steps)
    tools = {req.tool: req for req in p.requirements}
    assert set(tools) == {"cargo", "libssl-dev", "pkg-config"}
    assert tools["cargo"].source == Source.BUILD_FILE and tools["cargo"].min_version == "1.74"


def test_conflicting_lower_steps_are_noted_and_finding_notes_copied():
    p = plan([RUST, CI])
    conflict = [n for n in p.notes if n.kind == "conflict"]
    assert len(conflict) == 1
    assert "Cargo.toml" in conflict[0].sources and "ci.yml:build" in conflict[0].sources
    assert any(n.kind == "skipped" for n in p.notes)


def test_ci_cmake_options_are_added_to_the_configure_step():
    cmake = Finding(
        detector="cfamily",
        ecosystem="cfamily",
        steps=[
            s("build", ["cmake", "-S", ".", "-B", "build", "-DCMAKE_BUILD_TYPE=Release"], Source.BUILD_FILE),
            s("build", ["cmake", "--build", "build"], Source.BUILD_FILE),
        ],
    )
    ci = Finding(detector="github_actions", cmake_options=["-DBUILD_TESTING=OFF", "-DCMAKE_BUILD_TYPE=Debug"])
    p = plan([cmake, ci])
    assert p.steps[0].command == ["cmake", "-S", ".", "-B", "build", "-DCMAKE_BUILD_TYPE=Release", "-DBUILD_TESTING=OFF"]
    assert p.steps[1].command == ["cmake", "--build", "build"]
    assert any("1 CMake option" in n.message for n in p.notes)


def test_ci_generator_and_build_dir_are_applied_and_ninja_required():
    cmake = Finding(
        detector="cfamily",
        ecosystem="cfamily",
        steps=[
            s("build", ["cmake", "-S", ".", "-B", "build", "-DCMAKE_BUILD_TYPE=Release"], Source.BUILD_FILE),
            s("build", ["cmake", "--build", "build", "--config", "Release"], Source.BUILD_FILE),
        ],
    )
    ci = Finding(detector="github_actions", cmake_generator="Ninja", cmake_build_dir="build/release")
    p = plan([cmake, ci])
    assert p.steps[0].command == ["cmake", "-S", ".", "-B", "build/release", "-DCMAKE_BUILD_TYPE=Release", "-G", "Ninja"]
    assert p.steps[1].command == ["cmake", "--build", "build/release", "--config", "Release"]
    assert "ninja" in {r.tool for r in p.requirements}
    assert any("Ninja" in n.message for n in p.notes)


def test_missing_build_step_of_compiled_project_is_filled_from_next_source():
    c = Finding(detector="cfamily", ecosystem="cfamily", steps=[s("setup", "./bootstrap", Source.BUILD_FILE)])
    ci = Finding(detector="github_actions", steps=[s("build", "make", Source.CI, "ci.yml:b")])
    p = plan([c, ci])
    assert [st.command for st in p.steps] == ["./bootstrap", "make"]
    assert any(n.kind == "warning" and "ci.yml:b" in n.sources for n in p.notes)


def test_interpreted_project_is_not_filled_with_ci_build_steps():
    node = Finding(
        detector="node",
        ecosystem="node",
        requirements=[r("node", Source.BUILD_FILE)],
        steps=[s("setup", ["npm", "ci"], Source.BUILD_FILE)],
    )
    ci = Finding(detector="github_actions", steps=[s("build", "npm install --ignore-scripts", Source.CI, "ci.yml:b")])
    p = plan([node, ci])
    assert [st.command for st in p.steps] == [["npm", "ci"]]
    assert any(n.kind == "conflict" for n in p.notes)


@pytest.mark.parametrize("higher", [RUST, CI], ids=["build_file", "ci"])
def test_prose_setup_and_build_steps_become_fallback_steps_when_a_higher_source_has_steps(higher):
    p = plan([higher, PROSE])
    assert all(st.source != Source.PROSE for st in p.steps)
    assert [st.command for st in p.fallback_steps] == ["./autogen.sh", "make"]
    assert any(n.kind == "warning" and "fallback" in n.message and "README.md" in n.sources for n in p.notes)
    assert not any(n.kind == "conflict" and Source.PROSE.value in n.message for n in p.notes)
    assert "qt6-tools" in {req.tool for req in p.requirements}


def test_ignored_prose_launch_steps_are_noted():
    p = plan([RUST, PROSE])
    assert any(n.kind == "conflict" and "launch" in n.message and "README.md" in n.sources for n in p.notes)
    assert "./tool" not in [st.command for st in p.steps + p.fallback_steps]


def test_prose_steps_are_the_plan_steps_when_no_other_source_has_steps():
    p = plan([DOCKER, PROSE])
    assert [st.command for st in p.steps] == ["./autogen.sh", "make", "./tool"]
    assert p.fallback_steps == []


def test_prose_is_never_the_donor_of_a_missing_build_step():
    c = Finding(detector="cfamily", ecosystem="cfamily", steps=[s("setup", "./bootstrap", Source.BUILD_FILE)])
    p = plan([c, PROSE])
    assert [st.command for st in p.steps] == ["./bootstrap"]
    assert [st.command for st in p.fallback_steps] == ["./autogen.sh", "make"]


def test_no_steps_anywhere_is_no_plan_error_with_notes():
    readme = Finding(detector="readme", notes=[PlanNote(kind="warning", message="no LLM")])
    with pytest.raises(NoPlanError) as exc:
        plan([DOCKER, readme])
    assert "no LLM" in exc.value.message


@pytest.mark.parametrize(
    "eco, kind",
    [("node", "interpreted"), ("python", "interpreted"), ("rust", "compiled"), ("go", "compiled"), ("cfamily", "compiled")],
)
def test_project_kind_by_ecosystem(eco, kind):
    f = Finding(detector=eco, ecosystem=eco, steps=[s("build", "x", Source.BUILD_FILE)])
    assert plan([f]).project_kind == kind


@pytest.mark.parametrize(
    "kinds, expected",
    [(["build"], "compiled"), (["setup", "launch"], "interpreted"), (["setup"], "interpreted")],
)
def test_project_kind_for_ci_or_prose_only(kinds, expected):
    f = Finding(detector="github_actions", steps=[s(k, f"cmd-{k}", Source.CI) for k in kinds])
    assert plan([f]).project_kind == expected


def tagged(tool, manager, source=Source.CI, origin="ci.yml:b"):
    return Requirement(tool=tool, source=source, origin=origin, manager=manager)


def test_requirements_merge_on_tool_and_manager():
    ci = Finding(detector="github_actions", requirements=[tagged("cmake", "apt"), tagged("cmake", "brew")])
    p = plan([RUST, ci])
    assert {(q.tool, q.manager) for q in p.requirements} >= {("cmake", "apt"), ("cmake", "brew")}


def test_manager_tagged_copy_of_an_untagged_tool_is_dropped():
    build = RUST.model_copy(update={"requirements": [
        Requirement(tool="cmake", min_version="3.25", source=Source.BUILD_FILE, origin="CMakeLists.txt"),
    ]})
    ci = Finding(detector="github_actions", requirements=[tagged("cmake", "apt"), tagged("libx11-dev", "apt")])
    p = build_plan([build, ci], copy=COPY, host_os="linux", manager="apt")
    assert sorted((q.tool, q.manager, q.min_version) for q in p.requirements) == [
        ("cmake", None, "3.25"), ("libx11-dev", "apt", None),
    ]


def test_packages_for_another_manager_become_hint_notes():
    ci = Finding(
        detector="github_actions",
        requirements=[tagged("libudev-dev", "apt"), tagged("libx11-dev", "apt"), tagged("systemd-devel", "dnf")],
    )
    docker = Finding(detector="dockerfile", requirements=[tagged("musl-dev", "apk", Source.DOCKERFILE, "Dockerfile")])
    p = build_plan([RUST, ci, docker], copy=COPY, host_os="linux", manager="dnf")
    assert {(q.tool, q.manager) for q in p.requirements} == {("cargo", None), ("systemd-devel", "dnf")}
    hints = [n for n in p.notes if n.kind == "hint"]
    assert len(hints) == 2
    apt_hint = next(n for n in hints if "apt" in n.message)
    assert "libudev-dev" in apt_hint.message and "libx11-dev" in apt_hint.message
    assert apt_hint.sources == ["ci.yml:b"]
    assert any("musl-dev" in n.message and n.sources == ["Dockerfile"] for n in hints)


def test_without_a_manager_tagged_requirements_are_kept():
    ci = Finding(detector="github_actions", requirements=[tagged("libudev-dev", "apt")])
    p = plan([RUST, ci])
    assert "libudev-dev" in {q.tool for q in p.requirements}
    assert not any(n.kind == "hint" for n in p.notes)


def test_system_needs_merge_on_kind_and_name_and_required_wins():
    from recompt.models import SystemNeed

    build = RUST.model_copy(update={"system_needs": [
        SystemNeed(kind="pkgconfig", name="libudev", required=False, origin="CMakeLists.txt"),
        SystemNeed(kind="header", name="libudev.h", origin="CMakeLists.txt"),
    ]})
    prose = Finding(detector="readme", system_needs=[SystemNeed(kind="pkgconfig", name="libudev", source=Source.PROSE)])
    p = plan([build, prose])
    found = {(n.kind, n.name): n for n in p.system_needs}
    assert set(found) == {("pkgconfig", "libudev"), ("header", "libudev.h"), ("tool", "pkg-config")}
    assert found[("pkgconfig", "libudev")].required


def needs_of(system_needs):
    from recompt.models import SystemNeed

    build = RUST.model_copy(update={"system_needs": [SystemNeed(**n) for n in system_needs]})
    return {(n.kind, n.name): n for n in plan([build]).system_needs}


def test_a_pkg_config_module_need_adds_one_required_pkg_config_program_need():
    found = needs_of([{"kind": "pkgconfig", "name": "libevdev", "required": False, "origin": "CMake/FindLIBEVDEV.cmake"},
                      {"kind": "pkgconfig", "name": "libudev", "origin": "CMakeLists.txt"}])
    tool = found[("tool", "pkg-config")]
    assert tool.required and not tool.guess and tool.origin == "CMake/FindLIBEVDEV.cmake"
    assert len([k for k in found if k == ("tool", "pkg-config")]) == 1


def test_guessed_pc_files_of_cmake_builtin_modules_do_not_add_the_pkg_config_program():
    found = needs_of([{"kind": "pkgconfig", "name": "zlib", "guess": True}, {"kind": "header", "name": "zlib.h"}])
    assert ("tool", "pkg-config") not in found


def test_a_plan_without_pkg_config_needs_gets_no_pkg_config_program():
    assert ("tool", "pkg-config") not in needs_of([{"kind": "cmake-config", "name": "Qt6"}])


def test_targets_come_from_the_primary_source_and_several_are_returned():
    f = RUST.model_copy(update={"targets": [Target(name="a"), Target(name="b")]})
    assert [t.name for t in plan([f, CI]).targets] == ["a", "b"]
