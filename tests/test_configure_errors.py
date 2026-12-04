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


OPTIONAL_THEN_UNRELATED = (
    "-- Could NOT find Doxygen (missing: DOXYGEN_EXECUTABLE)\n"
    "-- Checking for module 'gtk+-3.0'\n"
    "--   Package 'gtk+-3.0', required by 'virtual:world', not found\n"
    "--   No package 'cairo' found\n"
    "-- Could NOT find PNG (missing: PNG_LIBRARY PNG_PNG_INCLUDE_DIR)\n"
    "CMake Error at CMakeLists.txt:9 (message):\n"
    "  Unsupported compiler\n"
)


def test_a_config_file_miss_under_a_cmake_warning_is_optional(tmp_path):
    output = (
        "CMake Warning at CMakeLists.txt:5 (find_package):\n"
        '  Could not find a package configuration file provided by "KF6Crash" with\n'
        "  any of the following names:\n"
        "\n"
        "CMake Error at CMakeLists.txt:9 (message):\n"
        "  Unsupported compiler\n"
    )
    assert parse(output, tmp_path) == []


def test_status_lines_of_optional_packages_are_not_needs(tmp_path):
    assert parse(OPTIONAL_THEN_UNRELATED, tmp_path) == []


def test_required_pkg_config_modules_are_read_from_cmakes_required_list(tmp_path):
    output = (
        "--   Package 'gtk+-3.0', required by 'virtual:world', not found\n"
        "--   Package 'sdl2', required by 'virtual:world', not found\n"
        "CMake Error at /usr/share/cmake-3.28/Modules/FindPkgConfig.cmake:619 (message):\n"
        "  The following required packages were not found:\n"
        "\n"
        "   - sdl2>=2.0\n"
        "   - glib-2.0 >= 2.56\n"
        "\n"
        "Call Stack (most recent call first):\n"
        "  CMakeLists.txt:4 (pkg_check_modules)\n"
    )
    assert [(n.kind, n.name) for n in parse(output, tmp_path)] == [("pkgconfig", "sdl2"), ("pkgconfig", "glib-2.0")]


def test_only_the_header_the_configure_error_is_about_is_a_need(tmp_path):
    output = (
        "checking for X11/Xlib.h... no\n"
        "checking for libintl.h... no\n"
        "checking for zlib.h... no\n"
        "configure: error: zlib.h is required\n"
    )
    assert kinds(parse(output, tmp_path)) == {("header", "zlib.h")}


def test_a_header_named_by_the_error_counts_after_other_checks(tmp_path):
    output = "checking for zlib.h... no\nchecking for inflate in -lz... no\nconfigure: error: zlib not found\n"
    assert kinds(parse(output, tmp_path)) == {("header", "zlib.h")}


def test_python_without_its_development_part_also_needs_the_python3_pc_file(tmp_path):
    output = "  Could NOT find Python3 (missing: Python3_INCLUDE_DIRS Python3_LIBRARIES Development Development.Module)\n"
    assert kinds(parse(output, tmp_path)) == {("tool", "python3"), ("pkgconfig", "python3")}


def test_python_without_its_interpreter_needs_only_the_program(tmp_path):
    output = "  Could NOT find Python3 (missing: Python3_EXECUTABLE Interpreter)\n"
    assert kinds(parse(output, tmp_path)) == {("tool", "python3")}


def _provider_body() -> str:
    return PROBE_CMAKE.split("macro(", 1)[1].split("endmacro()", 1)[0]


def test_probe_records_a_call_only_when_the_package_was_not_found():
    body = _provider_body()
    lookup = body.index("BYPASS_PROVIDER")
    check = body.index("if(NOT ${name}_FOUND)")
    record = body.index("find_package.txt")
    assert lookup < check < record


def test_probe_pretends_found_only_for_required_calls():
    body = _provider_body()
    assert body.index("list(FIND _recompt_given REQUIRED") < body.index("set(${name}_FOUND TRUE)")
    assert "IN_LIST" not in body


def test_output_without_a_missing_package_gives_nothing(tmp_path):
    assert parse("CMake Error at CMakeLists.txt:9 (message):\n  Unsupported compiler\n", tmp_path) == []
