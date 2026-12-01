import sys
from pathlib import Path

import pytest
from detector_helpers import ctx, make_project

sys.path.insert(0, str(Path(__file__).parent / "fixtures"))

from readme_cases import CASES, PACKAGES  # noqa: E402

from recompt.detectors.readme import detect, select_sections
from recompt.llm.base import LLMUnavailable
from recompt.models import (
    DetectContext,
    ExtractedPackage,
    ExtractedPlan,
    ExtractedRequirement,
    ExtractedStep,
    Source,
)

README = """# Tool

Some intro text.

## Features

- fast

## Building

You need cmake.

```sh
# configure first
cmake -B build
cmake --build build
```

## Usage

Run `./build/tool`.

## License

MIT
"""


def test_selects_build_and_usage_sections_with_code_blocks(tmp_path):
    copy = make_project(tmp_path, {"README.md": README})
    sections = select_sections(copy)
    assert [s.heading for s in sections] == ["Building", "Usage"]
    assert "cmake --build build" in sections[0].text
    assert sections[0].file == "README.md"


def test_hash_comment_inside_code_block_is_not_a_heading(tmp_path):
    copy = make_project(tmp_path, {"README.md": README})
    building = select_sections(copy)[0]
    assert "# configure first" in building.text


def test_other_files_and_setext_headings(tmp_path):
    files = {
        "INSTALL.rst": "Installation\n============\n\n  make install\n\nHistory\n-------\n\nold\n",
        "docs/build-linux.md": "# Compile on Linux\n\n```\nmake\n```\n",
        "docs/other.md": "# Install\n\nignored file\n",
    }
    sections = select_sections(make_project(tmp_path, files))
    assert {(s.file, s.heading) for s in sections} == {
        ("INSTALL.rst", "Installation"),
        ("docs/build-linux.md", "Compile on Linux"),
    }


def test_getting_started_heading_is_selected(tmp_path):
    sections = select_sections(make_project(tmp_path, {"README.md": "# x\n\n## Getting Started\n\nnpm i\n"}))
    assert [s.heading for s in sections] == ["Getting Started"]


@pytest.mark.parametrize("heading", ["Dependencies", "Build requirements", "Prerequisites"])
def test_dependency_headings_are_selected(tmp_path, heading):
    sections = select_sections(make_project(tmp_path, {"README.md": f"# x\n\n## {heading}\n\nlibfoo\n"}))
    assert [s.heading for s in sections] == [heading]


def test_selected_section_keeps_its_nested_subsections(tmp_path):
    readme = (
        "# foo\n\n## Dependencies\n\n### Debian\n\napt install libfoo-dev\n\n### Fedora\n\ndnf install foo-devel\n\n"
        "## Building\n\n### On Linux\n\nmake\n\n## License\n\nMIT\n"
    )
    sections = select_sections(make_project(tmp_path, {"README.md": readme}))
    assert [s.heading for s in sections] == ["Dependencies", "Building"]
    assert "libfoo-dev" in sections[0].text and "foo-devel" in sections[0].text
    assert "make" in sections[1].text and "MIT" not in sections[1].text


def test_setext_level_two_ends_at_the_next_level_one_heading(tmp_path):
    readme = "Install\n=======\n\nmake\n\nLinux\n-----\n\napt install x\n\nLicense\n=======\n\nMIT\n"
    [section] = select_sections(make_project(tmp_path, {"INSTALL.rst": readme}))
    assert "apt install x" in section.text and "MIT" not in section.text


class FakeBackend:
    name = "fake"

    def __init__(self, plan=None, error=None):
        self.plan, self.error, self.seen, self.target = plan, error, None, None

    def extract_plan(self, sections, distro, manager):
        self.seen, self.target = sections, (distro, manager)
        if self.error:
            raise self.error
        return self.plan


PLAN = ExtractedPlan(
    requirements=[ExtractedRequirement(tool="cmake", min_version="3.20")],
    steps=[ExtractedStep(kind="build", command="cmake -B build && cmake --build build")],
)


def fedora(llm):
    return DetectContext(host_os="linux", llm=llm, distro="fedora", pkg_manager="dnf")


def test_backend_plan_becomes_prose_finding_needing_confirmation(tmp_path):
    backend = FakeBackend(plan=PLAN)
    [f] = detect(make_project(tmp_path, {"README.md": README}), ctx(llm=backend))
    assert f.detector == "readme"
    assert [s.heading for s in backend.seen] == ["Building", "Usage"]
    assert f.requirements[0].tool == "cmake" and f.requirements[0].source == Source.PROSE
    [step] = f.steps
    assert step.source == Source.PROSE
    assert step.needs_confirm is True
    assert step.shell == "sh"
    assert step.origin == "README.md"


def test_backend_is_told_the_build_distribution_and_manager(tmp_path):
    backend = FakeBackend(plan=PLAN)
    detect(make_project(tmp_path, {"README.md": README}), fedora(backend))
    assert backend.target == ("fedora", "dnf")


def test_packages_become_manager_tagged_prose_requirements(tmp_path):
    plan = ExtractedPlan(packages=[ExtractedPackage(manager="yum", name="qt6-qtbase-devel")])
    readme = README + "\n## Fedora dependencies\n\n    sudo dnf install qt6-qtbase-devel\n"
    [f] = detect(make_project(tmp_path, {"README.md": readme}), fedora(FakeBackend(plan=plan)))
    [req] = f.requirements
    assert (req.tool, req.manager, req.source, req.origin) == ("qt6-qtbase-devel", "dnf", Source.PROSE, "README.md")


def test_package_manager_comes_from_the_install_line_in_the_documents(tmp_path):
    readme = "# x\n\n## Dependencies\n\n    sudo apt-get update && sudo apt install -y libudev-dev\n"
    plan = ExtractedPlan(
        packages=[
            ExtractedPackage(manager="dnf", name="libudev-dev"),
            ExtractedPackage(manager="dnf", name="systemd-devel"),
        ]
    )
    [f] = detect(make_project(tmp_path, {"README.md": readme}), fedora(FakeBackend(plan=plan)))
    assert {(r.tool, r.manager) for r in f.requirements} == {("libudev-dev", "apt"), ("systemd-devel", None)}


def test_system_package_without_a_documented_install_line_becomes_an_untagged_requirement(tmp_path):
    readme = "# x\n\n## Dependencies\n\n* PySDL2\n\n    sudo apt install libsdl2-dev\n"
    plan = ExtractedPlan(
        packages=[
            ExtractedPackage(manager="pacman", name="PySDL2"),
            ExtractedPackage(manager="apt", name="libsdl2-dev"),
            ExtractedPackage(manager="npm", name="left-pad"),
        ]
    )
    [f] = detect(make_project(tmp_path, {"README.md": readme}), fedora(FakeBackend(plan=plan)))
    assert {(r.tool, r.manager) for r in f.requirements} == {
        ("PySDL2", None),
        ("libsdl2-dev", "apt"),
        ("left-pad", "npm"),
    }


def test_documented_install_lines_join_the_finding_even_when_the_model_leaves_them_out(tmp_path):
    files = {
        "README.md": "# x\n\n## Dependencies\n\n``sudo apt install libsdl2-dev``\n",
        "INSTALL.md": "# Install\n\n    $ sudo pacman -S sdl2\n",
    }
    plan = ExtractedPlan(packages=[ExtractedPackage(manager="apt", name="libsdl2-dev", file="README.md")])
    [f] = detect(make_project(tmp_path, files), fedora(FakeBackend(plan=plan)))
    assert sorted((r.tool, r.manager, r.origin) for r in f.requirements) == [
        ("libsdl2-dev", "apt", "README.md"),
        ("sdl2", "pacman", "INSTALL.md"),
    ]


def test_install_lines_in_steps_are_dropped_and_their_packages_kept(tmp_path):
    plan = ExtractedPlan(
        steps=[
            ExtractedStep(kind="setup", command="sudo apt-get update && sudo apt-get install -y libudev-dev qttools5-dev"),
            ExtractedStep(kind="setup", command="sudo dnf install systemd-devel\n./autogen.sh"),
            ExtractedStep(kind="build", command="make"),
        ]
    )
    [f] = detect(make_project(tmp_path, {"README.md": README}), fedora(FakeBackend(plan=plan)))
    assert [s.command for s in f.steps] == ["./autogen.sh", "make"]
    assert {(r.tool, r.manager) for r in f.requirements} == {
        ("libudev-dev", "apt"),
        ("qttools5-dev", "apt"),
        ("systemd-devel", "dnf"),
    }


def test_refused_package_names_in_install_lines_give_a_warning(tmp_path):
    plan = ExtractedPlan(steps=[ExtractedStep(kind="setup", command="sudo apt install -y 'x;rm -rf /'")])
    [f] = detect(make_project(tmp_path, {"README.md": README}), fedora(FakeBackend(plan=plan)))
    assert f.steps == []
    assert any(n.kind == "warning" for n in f.notes)


def test_each_item_origin_is_the_file_of_its_section(tmp_path):
    files = {"README.md": README, "INSTALL.md": "# Install\n\napt install libfoo-dev\n"}
    plan = ExtractedPlan(
        requirements=[ExtractedRequirement(tool="cmake", file="README.md")],
        packages=[ExtractedPackage(manager="apt", name="libfoo-dev", file="INSTALL.md")],
        steps=[
            ExtractedStep(kind="build", command="make", file="README.md"),
            ExtractedStep(kind="launch", command="./tool", file="not-a-section.md"),
        ],
    )
    copy = make_project(tmp_path, files)
    [f] = detect(copy, fedora(FakeBackend(plan=plan)))
    assert select_sections(copy)[0].file == "INSTALL.md"
    assert {r.tool: r.origin for r in f.requirements} == {"cmake": "README.md", "libfoo-dev": "INSTALL.md"}
    assert [s.origin for s in f.steps] == ["README.md", "INSTALL.md"]


def test_unavailable_backend_gives_note_and_no_steps(tmp_path):
    backend = FakeBackend(error=LLMUnavailable("rate limited"))
    [f] = detect(make_project(tmp_path, {"README.md": README}), ctx(llm=backend))
    assert f.steps == []
    assert any(n.kind == "unavailable" and "rate limited" in n.message for n in f.notes)


def test_no_backend_gives_warning_and_documents_are_skipped(tmp_path):
    [f] = detect(make_project(tmp_path, {"README.md": README}), ctx(llm=None))
    assert f.steps == [] and f.requirements == []
    assert any(n.kind == "warning" and "skipped" in n.message and "README.md" in n.sources for n in f.notes)


def test_no_build_sections_gives_no_finding(tmp_path):
    assert detect(make_project(tmp_path, {"README.md": "# x\n\nhello\n"}), ctx(llm=FakeBackend(plan=PLAN))) == []


def tags(finding):
    return {(r.tool, r.manager) for r in finding.requirements}


@pytest.mark.parametrize("case", sorted(PACKAGES))
def test_live_fixture_packages_are_read_from_the_documents_without_the_model(tmp_path, case):
    copy = make_project(tmp_path, {"README.md": CASES[case][0]})
    [f] = detect(copy, fedora(FakeBackend(plan=ExtractedPlan())))
    assert tags(f) == set(PACKAGES[case].items())


def test_install_lines_in_running_prose_are_not_read_as_packages(tmp_path):
    readme = (
        "# x\n\n## Building\n\nsudo apt install cmake and then run make\n\n"
        "Or use `sudo apt install ninja-build` instead.\n\n```sh\nsudo apt install g++\n```\n"
    )
    [f] = detect(make_project(tmp_path, {"README.md": readme}), fedora(FakeBackend(plan=ExtractedPlan())))
    assert tags(f) == {("ninja-build", "apt"), ("g++", "apt")}


def test_plain_text_install_line_still_gives_the_manager_of_a_package_the_model_reported(tmp_path):
    readme = "# x\n\n## Dependencies\n\nsudo apt install libudev-dev and then run make\n"
    plan = ExtractedPlan(packages=[ExtractedPackage(manager="dnf", name="libudev-dev")])
    [f] = detect(make_project(tmp_path, {"README.md": readme}), fedora(FakeBackend(plan=plan)))
    assert tags(f) == {("libudev-dev", "apt")}


@pytest.mark.parametrize("separator", [";", "||"])
def test_install_after_an_update_joined_by_other_separators_is_kept(tmp_path, separator):
    readme = f"# x\n\n## Building\n\n    sudo apt update {separator} sudo apt install -y libudev-dev\n"
    plan = ExtractedPlan(
        steps=[ExtractedStep(kind="setup", command=f"sudo apt update {separator} sudo apt install -y libfoo-dev; ./autogen.sh")]
    )
    [f] = detect(make_project(tmp_path, {"README.md": readme}), fedora(FakeBackend(plan=plan)))
    assert tags(f) == {("libudev-dev", "apt"), ("libfoo-dev", "apt")}
    assert [s.command for s in f.steps] == ["./autogen.sh"]


def test_kept_step_parts_keep_their_separators(tmp_path):
    plan = ExtractedPlan(steps=[ExtractedStep(kind="build", command="sudo apt install -y x && make; make install || true")])
    [f] = detect(make_project(tmp_path, {"README.md": README}), fedora(FakeBackend(plan=plan)))
    assert [s.command for s in f.steps] == ["make; make install || true"]


def test_title_heading_does_not_swallow_the_document_when_wanted_sections_follow(tmp_path):
    readme = "# Build Tools\n\nA tool.\n\n## License\n\nMIT\n\n## Building\n\n### Linux\n\nmake\n"
    sections = select_sections(make_project(tmp_path, {"README.md": readme}))
    assert [s.heading for s in sections] == ["Build Tools", "Building"]
    assert sections[0].text == "A tool."
    assert "make" in sections[1].text
    assert not any("MIT" in s.text for s in sections)


def test_only_title_heading_wanted_keeps_its_subsections(tmp_path):
    readme = "# Building\n\n## Linux\n\nmake\n\n## Windows\n\nnmake\n"
    [section] = select_sections(make_project(tmp_path, {"docs/build.md": readme, "README.md": "# x\n"}))
    assert "make" in section.text and "nmake" in section.text


def test_refused_names_are_reported_with_the_file_they_came_from(tmp_path):
    files = {"README.md": README, "INSTALL.md": "# Install\n\n    sudo apt install libfoo$(id) libbar-dev\n"}
    plan = ExtractedPlan(steps=[ExtractedStep(kind="setup", command="sudo dnf install a$(b)", file="INSTALL.md")])
    [f] = detect(make_project(tmp_path, files), fedora(FakeBackend(plan=plan)))
    assert ("libbar-dev", "apt") in tags(f)
    refused = [n for n in f.notes if "refused" in n.message]
    assert len(refused) == 1 and refused[0].sources == ["INSTALL.md"]
    assert "libfoo$(id)" in refused[0].message and "a$(b)" in refused[0].message


@pytest.mark.parametrize("manager", ["APT", " Apt ", "Apt-Get"])
def test_model_manager_names_are_normalized(tmp_path, manager):
    readme = "# x\n\n## Building\n\n    sudo apt install libfoo-dev\n"
    plan = ExtractedPlan(packages=[ExtractedPackage(manager=manager, name="libfoo-dev"), ExtractedPackage(manager=manager, name="x")])
    [f] = detect(make_project(tmp_path, {"README.md": readme}), fedora(FakeBackend(plan=plan)))
    assert tags(f) == {("libfoo-dev", "apt"), ("x", None)}
