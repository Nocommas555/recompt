from pathlib import Path

import pytest

from recompt.configure_errors import (
    PROBE_CMAKE,
    PROBE_DIR,
    PROBE_FILE,
    parse,
    probe_command,
    probe_needs,
    probe_supported,
)
from recompt.models import Source

LOGS = Path(__file__).parent / "fixtures" / "configure"
DOLPHIN = LOGS / "projects" / "dolphin_libudev"


def log(name: str) -> str:
    return (LOGS / f"{name}.log").read_text()


def kinds(needs) -> set[tuple[str, str]]:
    return {(n.kind, n.name) for n in needs}


def test_dolphin_libudev_failure_reads_the_projects_own_find_module():
    needs = parse(log("dolphin_libudev"), DOLPHIN)
    assert kinds(needs) == {("header", "libudev.h"), ("library", "udev")}
    assert all(n.required and n.source == Source.CONFIGURE and n.origin == "configure output" for n in needs)


def test_could_not_find_without_an_own_module_guesses_a_config_file_and_a_pc_file(tmp_path):
    assert kinds(parse(log("dolphin_libudev"), tmp_path)) == {("cmake-config", "LIBUDEV"), ("pkgconfig", "libudev")}


def test_could_not_find_a_cmake_builtin_module_guesses_its_pc_file(tmp_path):
    assert kinds(parse(log("cmake_zlib"), tmp_path)) == {("pkgconfig", "zlib")}


@pytest.mark.parametrize(
    "name, expected",
    [
        ("cmake_config", {("cmake-config", "Qt6")}),
        ("cmake_pkgconfig", {("pkgconfig", "sdl2")}),
        ("meson_dep", {("pkgconfig", "libudev")}),
        ("autotools_pkg", {("pkgconfig", "libudev")}),
        ("autotools_header", {("header", "zlib.h")}),
        ("cmake_pkgconfig_tool", {("tool", "pkg-config")}),
    ],
)
def test_recorded_failures_give_their_missing_package(tmp_path, name, expected):
    assert kinds(parse(log(name), tmp_path)) == expected


@pytest.mark.parametrize("module, program", [("Git", "git"), ("Doxygen", "doxygen"), ("Python3", "python3")])
def test_tool_modules_that_are_not_found_become_tool_needs(tmp_path, module, program):
    output = f"  Could NOT find {module} (missing: {module.upper()}_EXECUTABLE)\n"
    assert kinds(parse(output, tmp_path)) == {("tool", program)}


def test_threads_not_found_is_not_a_package(tmp_path):
    assert parse("  Could NOT find Threads (missing: Threads_FOUND)\n", tmp_path) == []


def test_old_pkg_config_wording_is_read(tmp_path):
    output = "checking for UDEV... no\nconfigure: error: Package requirements (libudev) were not met:\n\nNo package 'libudev' found\n"
    assert kinds(parse(output, tmp_path)) == {("pkgconfig", "libudev")}


def test_a_header_check_that_fails_without_an_error_is_not_a_need(tmp_path):
    output = "checking for zlib.h... no\nchecking for stdio.h... yes\nconfigure: creating ./config.status\n"
    assert parse(output, tmp_path) == []


def test_component_config_files_and_duplicates(tmp_path):
    output = (
        '  Could not find a package configuration file provided by "Qt6Charts"\n'
        '  Could not find a package configuration file provided by "Qt6Charts"\n'
        "--   Package 'sdl2', required by 'virtual:world', not found\n"
        "  Package 'sdl2', required by 'virtual:world', not found\n"
    )
    assert [(n.kind, n.name) for n in parse(output, tmp_path)] == [("cmake-config", "Qt6Charts"), ("pkgconfig", "sdl2")]


def test_probe_records_become_needs_by_the_static_find_package_rules():
    recorded = "Qt6;REQUIRED;COMPONENTS;Widgets;Charts\nZLIB\nLIBUDEV;REQUIRED\n\nThreads;REQUIRED\n"
    needs = probe_needs(recorded, DOLPHIN)
    assert [(n.kind, n.name, n.required) for n in needs] == [
        ("cmake-config", "Qt6", True),
        ("cmake-config", "Qt6Widgets", True),
        ("cmake-config", "Qt6Charts", True),
        ("pkgconfig", "zlib", False),
        ("header", "libudev.h", True),
        ("library", "udev", True),
    ]
    assert all(n.source == Source.CONFIGURE and n.origin == "CMake probe" for n in needs)


def test_probe_command_writes_into_the_scratch_folder_with_the_provider():
    argv = ["cmake", "-S", ".", "-B", "build/release", "-G", "Ninja", "-DX=1"]
    assert probe_command(argv) == [
        "cmake", "-S", ".", "-B", PROBE_DIR, "-G", "Ninja", "-DX=1", f"-DCMAKE_PROJECT_TOP_LEVEL_INCLUDES={PROBE_FILE}",
    ]
    assert probe_command(["cmake", "-S", "src"])[3:5] == ["-B", PROBE_DIR]


def test_probe_provider_records_every_call_and_never_stops_on_a_missing_package():
    assert "SET_DEPENDENCY_PROVIDER" in PROBE_CMAKE and "BYPASS_PROVIDER" in PROBE_CMAKE
    assert "_FOUND TRUE" in PROBE_CMAKE and f"{PROBE_DIR}/find_package.txt" in PROBE_CMAKE


@pytest.mark.parametrize("text, supported", [
    ("cmake version 3.28.3\n\nCMake suite maintained", True),
    ("cmake version 3.24.0", True),
    ("cmake version 3.22.1", False),
    ("cmake version 4.4.5", True),
    ("sh: cmake: not found", False),
])
def test_probe_needs_cmake_3_24(text, supported):
    assert probe_supported(text) is supported


def test_output_without_a_missing_package_gives_nothing(tmp_path):
    assert parse("CMake Error at CMakeLists.txt:9 (message):\n  Unsupported compiler\n", tmp_path) == []
