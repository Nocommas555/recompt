from detector_helpers import ctx, make_project

from recompt.detectors.cfamily import detect
from recompt.detectors.system_needs import extract

FIND_LIBUDEV = """\
# Find the udev library, modelled on Dolphin's FindLIBUDEV.cmake
find_package(PkgConfig)
pkg_check_modules(PC_LIBUDEV QUIET libudev)
FIND_PATH(LIBUDEV_INCLUDE_DIR NAMES libudev.h HINTS ${PC_LIBUDEV_INCLUDEDIR} PATH_SUFFIXES udev systemd)
FIND_LIBRARY(LIBUDEV_LIBRARY NAMES udev libudev HINTS ${PC_LIBUDEV_LIBDIR})
"""


def needs(files, tmp_path):
    [f] = detect(make_project(tmp_path, files), ctx())
    return {(n.kind, n.name): n for n in f.system_needs}, f


def test_pkg_check_modules_gives_one_pkgconfig_need_per_module(tmp_path):
    cmake = (
        "project(x)\n"
        "pkg_check_modules(EVDEV REQUIRED IMPORTED_TARGET libevdev>=1.0 libudev)\n"
        "PKG_SEARCH_MODULE(SDL sdl2 SDL2)\n"
    )
    found, _ = needs({"CMakeLists.txt": cmake}, tmp_path)
    assert set(found) == {("pkgconfig", "libevdev"), ("pkgconfig", "libudev"), ("pkgconfig", "sdl2"),
                          ("pkgconfig", "SDL2")}
    assert found[("pkgconfig", "libevdev")].required and not found[("pkgconfig", "sdl2")].required
    assert found[("pkgconfig", "libudev")].origin == "CMakeLists.txt"


def test_own_find_module_gives_header_library_and_pkgconfig_needs(tmp_path):
    cmake = "project(dolphin)\nif(NOT ANDROID)\n  find_package(LIBUDEV REQUIRED)\nendif()\n"
    found, _ = needs({"CMakeLists.txt": cmake, "CMake/FindLIBUDEV.cmake": FIND_LIBUDEV}, tmp_path)
    assert set(found) == {("header", "libudev.h"), ("library", "udev"), ("pkgconfig", "libudev")}
    header = found[("header", "libudev.h")]
    assert header.path_suffixes == ["udev", "systemd"]
    assert all(n.required and n.in_if for n in found.values())
    assert header.origin == "CMake/FindLIBUDEV.cmake"


def test_config_package_with_components_needs_one_config_per_component(tmp_path):
    cmake = (
        "project(eglantine)\n"
        "find_package(Qt6 6.5 REQUIRED COMPONENTS Core Charts OPTIONAL_COMPONENTS Svg)\n"
        "find_package(SDL2 CONFIG)\n"
    )
    found, _ = needs({"CMakeLists.txt": cmake}, tmp_path)
    assert set(found) == {("cmake-config", n) for n in ("Qt6", "Qt6Core", "Qt6Charts", "Qt6Svg", "SDL2")}
    assert found[("cmake-config", "Qt6Charts")].required
    assert not found[("cmake-config", "Qt6Svg")].required
    assert not found[("cmake-config", "SDL2")].required


def test_names_after_required_are_components(tmp_path):
    found, _ = needs({"CMakeLists.txt": "find_package(Qt6 REQUIRED Widgets)\n"}, tmp_path)
    assert set(found) == {("cmake-config", "Qt6"), ("cmake-config", "Qt6Widgets")}


def test_variable_and_alternative_names_are_unresolved(tmp_path):
    cmake = "find_package(Qt${QT_VERSION_MAJOR} REQUIRED)\nfind_package(QT NAMES Qt6 Qt5 REQUIRED)\n"
    found, f = needs({"CMakeLists.txt": cmake}, tmp_path)
    assert found == {}
    [note] = [n for n in f.notes if "Qt${QT_VERSION_MAJOR}" in n.message]
    assert note.kind == "warning" and "QT" in note.message and note.sources == ["CMakeLists.txt"]


def test_variable_components_are_unresolved_and_fixed_ones_kept(tmp_path):
    cmake = "find_package(Qt6 REQUIRED COMPONENTS Core ${YUZU_QT_COMPONENTS})\n"
    found, f = needs({"CMakeLists.txt": cmake}, tmp_path)
    assert set(found) == {("cmake-config", "Qt6"), ("cmake-config", "Qt6Core")}
    assert any("Qt6 ${YUZU_QT_COMPONENTS}" in n.message for n in f.notes)


def test_repeated_calls_give_one_need_and_required_wins(tmp_path):
    cmake = ("find_package(LIBUDEV)\nfind_package(LIBUDEV REQUIRED)\n"
             "pkg_check_modules(A liba)\npkg_check_modules(A REQUIRED liba)\n")
    found, f = needs({"CMakeLists.txt": cmake, "CMake/FindLIBUDEV.cmake": FIND_LIBUDEV}, tmp_path)
    assert len(f.system_needs) == len(found) == 4
    assert all(n.required for n in found.values())


def test_builtin_find_modules_are_guessed_and_tool_modules_skipped(tmp_path):
    cmake = ("find_package(ZLIB REQUIRED)\nfind_package(Threads REQUIRED)\nfind_package(PkgConfig)\n"
             "find_package(Gettext)\n")
    found, _ = needs({"CMakeLists.txt": cmake}, tmp_path)
    assert set(found) == {("pkgconfig", "zlib")}
    assert found[("pkgconfig", "zlib")].guess and found[("pkgconfig", "zlib")].required


def test_other_platform_and_test_blocks_demote_to_optional(tmp_path):
    cmake = (
        "if(WIN32)\n  find_package(WinThing REQUIRED)\n"
        "elseif(UNIX)\n  pkg_check_modules(X11 REQUIRED x11)\nendif()\n"
        "IF(BUILD_TESTING)\n  find_package(GTest REQUIRED CONFIG)\nENDIF()\n"
        "if(NOT APPLE)\n  pkg_check_modules(UDEV REQUIRED libudev)\nendif()\n"
        "pkg_check_modules(TOP REQUIRED libevdev)\n"
    )
    found, _ = needs({"CMakeLists.txt": cmake}, tmp_path)
    assert not found[("cmake-config", "WinThing")].required
    assert not found[("cmake-config", "GTest")].required
    assert found[("pkgconfig", "x11")].required and found[("pkgconfig", "libudev")].required
    assert all(found[k].in_if for k in [("pkgconfig", "x11"), ("pkgconfig", "libudev")])
    assert not found[("pkgconfig", "libevdev")].in_if


def test_else_of_negated_platform_block_is_demoted(tmp_path):
    cmake = (
        "if(NOT WIN32)\n  pkg_check_modules(X11 REQUIRED x11)\n"
        "else()\n  find_package(WinThing REQUIRED)\nendif()\n"
        "if(WIN32)\n  find_package(WinOnly REQUIRED)\n"
        "else()\n  pkg_check_modules(UDEV REQUIRED libudev)\nendif()\n"
    )
    found, _ = needs({"CMakeLists.txt": cmake}, tmp_path)
    assert found[("pkgconfig", "x11")].required
    assert not found[("cmake-config", "WinThing")].required
    assert not found[("cmake-config", "WinOnly")].required
    assert found[("pkgconfig", "libudev")].required


def test_words_that_only_contain_test_do_not_demote(tmp_path):
    cmake = (
        "if(USE_LATEST_API)\n  pkg_check_modules(A REQUIRED liba)\nendif()\n"
        "if(ENABLE_ATTESTATION)\n  pkg_check_modules(B REQUIRED libb)\nendif()\n"
        "if(BUILD_TESTS)\n  pkg_check_modules(C REQUIRED libc)\nendif()\n"
        "if(MYLIB_ENABLE_TESTS)\n  pkg_check_modules(D REQUIRED libd)\nendif()\n"
        "if(TEST)\n  pkg_check_modules(E REQUIRED libe)\nendif()\n"
    )
    found, _ = needs({"CMakeLists.txt": cmake}, tmp_path)
    assert found[("pkgconfig", "liba")].required and found[("pkgconfig", "libb")].required
    assert not any(found[("pkgconfig", n)].required for n in ("libc", "libd", "libe"))


def test_bracket_comments_are_ignored(tmp_path):
    cmake = (
        "#[[\nfind_package(OldLib REQUIRED)\nmessage(\"unbalanced (\")\n]]\n"
        "#[=[ find_package(Other REQUIRED) ]=]\n"
        "pkg_check_modules(A REQUIRED liba)\n"
    )
    found, _ = needs({"CMakeLists.txt": cmake}, tmp_path)
    assert set(found) == {("pkgconfig", "liba")}


def test_subdirectories_outside_the_project_are_not_read(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "CMakeLists.txt").write_text("pkg_check_modules(B REQUIRED libb)\n")
    proj = tmp_path / "proj"
    (proj / "src").mkdir(parents=True)
    (proj / "CMakeLists.txt").write_text(
        f"add_subdirectory({outside} out)\nadd_subdirectory(../outside up)\nadd_subdirectory(src)\n"
    )
    (proj / "src" / "CMakeLists.txt").write_text("pkg_check_modules(A REQUIRED liba)\n")
    found, _ = extract(proj, "CMakeLists.txt")
    assert {(n.kind, n.name) for n in found} == {("pkgconfig", "liba")}


def test_subdirectories_are_read_but_vendored_and_submodules_are_not(tmp_path):
    files = {
        "CMakeLists.txt": "add_subdirectory(src)\nadd_subdirectory(Externals/fmt)\nadd_subdirectory(deps/imgui)\n"
                          "add_subdirectory(${GEN_DIR})\n",
        "src/CMakeLists.txt": "add_subdirectory(core)\n",
        "src/core/CMakeLists.txt": "pkg_check_modules(A REQUIRED liba)\n",
        "Externals/fmt/CMakeLists.txt": "pkg_check_modules(B REQUIRED libb)\n",
        "deps/imgui/CMakeLists.txt": "pkg_check_modules(C REQUIRED libc)\n",
        ".gitmodules": '[submodule "imgui"]\n\tpath = deps/imgui\n\turl = https://example.org/imgui\n',
    }
    found, _ = needs(files, tmp_path)
    assert set(found) == {("pkgconfig", "liba")}
    assert found[("pkgconfig", "liba")].origin == "src/core/CMakeLists.txt"


def test_commented_calls_are_ignored(tmp_path):
    cmake = "# find_package(Foo REQUIRED)\npkg_check_modules(A REQUIRED liba) # pkg_check_modules(B REQUIRED libb)\n"
    found, _ = needs({"CMakeLists.txt": cmake}, tmp_path)
    assert set(found) == {("pkgconfig", "liba")}


def test_meson_dependencies(tmp_path):
    files = {
        "meson.build": "project('x', 'c')\n"
                       "udev = dependency('libudev')\n"
                       "sdl = dependency('sdl2', required: false)\n"
                       "evdev = dependency('libevdev', version: '>=1.0', required: true)\n"
                       "thr = dependency('threads')\n"
                       "subdir('src')\n",
        "src/meson.build": "x11 = dependency('x11', required: get_option('x11'))\n",
    }
    found, _ = needs(files, tmp_path)
    assert set(found) == {("pkgconfig", n) for n in ("libudev", "sdl2", "libevdev", "x11")}
    assert found[("pkgconfig", "libudev")].required and found[("pkgconfig", "libevdev")].required
    assert not found[("pkgconfig", "sdl2")].required and not found[("pkgconfig", "x11")].required
    assert found[("pkgconfig", "x11")].origin == "src/meson.build"


def test_projects_without_cmake_or_meson_have_no_needs(tmp_path):
    [f] = detect(make_project(tmp_path, {"Makefile": "all:\n"}), ctx())
    assert f.system_needs == []
