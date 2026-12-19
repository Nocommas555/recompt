from types import SimpleNamespace

import pytest
from fixtures import pkgmgr_output as rec

from recompt.models import Requirement, ResolvedNeed, Source, SystemNeed
from recompt.pkgmgr import apt, dnf, pacman
from recompt.pkgmgr.resolve import (
    WRAPPERS,
    check_names,
    choose,
    queries_for,
    resolve_needs,
    split_unknown,
)


def result(code=0, out="", err=""):
    return SimpleNamespace(returncode=code, stdout=out, stderr=err)


class FakeContainer:
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def capture(self, argv, **kw):
        self.calls.append((argv, kw))
        return self.answer(argv) or result(1)


def need(kind, name, **kw):
    return SystemNeed(kind=kind, name=name, origin=kw.pop("origin", "CMakeLists.txt"), **kw)


def by_name(resolved):
    return {r.need.name: r for r in resolved}


def apt_answer(search_output=rec.APT_SEARCH, index_code=0):
    def answer(argv):
        if argv == ["dpkg", "--print-architecture"]:
            return result(out="amd64\n")
        if argv == apt.ADAPTER.index_update:
            return result(index_code, err="index download failed" if index_code else "")
        if argv[:2] == ["sh", "-c"] and "apt-file" in argv[2]:
            return result(0 if search_output else 1, out=search_output)
        return None

    return answer


def test_apt_resolves_recorded_needs_in_one_search_with_the_container_architecture():
    box = FakeContainer(apt_answer())
    needs = [need("header", "libudev.h"), need("pkgconfig", "libudev"), need("tool", "lrelease", source=Source.PROSE)]
    resolved, warnings = resolve_needs(needs, box.capture, apt.ADAPTER)
    found = by_name(resolved)
    assert found["libudev.h"].package == "libudev-dev" and found["libudev"].package == "libudev-dev"
    lrelease = found["lrelease"]
    assert lrelease.package == "qt6-l10n-tools" and lrelease.rule == "highest number"
    assert lrelease.candidates == ["qttools5-dev-tools"] and "qtchooser" not in lrelease.candidates
    assert lrelease.need.source == Source.PROSE
    assert warnings == []
    argvs = [argv for argv, _ in box.calls]
    assert argvs.count(apt.ADAPTER.index_update) == 1
    [search] = [a for a in argvs if a[:2] == ["sh", "-c"] and " search " in a[2]]
    assert "-a amd64" in search[2]
    assert all(kw.get("root") for argv, kw in box.calls if argv != ["dpkg", "--print-architecture"])


def dnf_answer(argv):
    if argv == ["uname", "-m"]:
        return result(out="x86_64\n")
    if argv == dnf.ADAPTER.index_update:
        return result()
    if "--whatprovides" in argv:
        return result(out=rec.DNF_CAPABILITY_CMAKE if argv[-1] == "cmake(Qt6Charts)" else "")
    if "--file" in argv:
        files = argv[argv.index("--file") + 1]
        if "/lrelease" in files:
            return result(out=rec.DNF_FILES_TOOL)
        if "/libudev.h" in files:
            return result(out=rec.DNF_FILES_HEADER)
        return result(out="")
    return None


def test_dnf_uses_capabilities_first_then_file_lists():
    box = FakeContainer(dnf_answer)
    needs = [need("cmake-config", "Qt6Charts"), need("tool", "lrelease"), need("header", "libudev.h")]
    resolved, warnings = resolve_needs(needs, box.capture, dnf.ADAPTER)
    found = by_name(resolved)
    assert found["Qt6Charts"].package == "qt6-qtcharts-devel" and found["Qt6Charts"].rule == "only candidate"
    assert found["lrelease"].package == "qt6-linguist" and found["lrelease"].rule == "highest number"
    assert found["libudev.h"].package == "systemd-devel"
    file_searches = [argv for argv, _ in box.calls if "--file" in argv]
    assert not any("Qt6Charts" in a[a.index("--file") + 1] for a in file_searches)
    assert all("x86_64,noarch" in argv for argv, _ in box.calls if "repoquery" in argv)
    assert warnings == []


def test_pacman_prefers_the_standard_path_when_other_rules_tie():
    def answer(argv):
        if argv == pacman.ADAPTER.index_update:
            return result()
        if argv[:2] == ["pacman", "-F"]:
            return result(out=rec.PACMAN_SEARCH_REGEX)
        return None

    box = FakeContainer(answer)
    [lrelease], _ = resolve_needs([need("tool", "lrelease")], box.capture, pacman.ADAPTER)
    assert (lrelease.package, lrelease.rule, lrelease.candidates) == ("qt5-tools", "standard path", ["qt6-tools"])


@pytest.mark.parametrize(
    "manager, kind, name, hits, package, rule",
    [
        ("apt", "pkgconfig", "libudev", {"libudev1": [None], "libudev-dev": [None]}, "libudev-dev",
         "development package"),
        ("dnf", "cmake-config", "SDL2", {"SDL2-devel": [None], "SDL3-devel": [None]}, "SDL2-devel", "version in name"),
        ("apt", "pkgconfig", "gtk+-3.0", {"libgtk-3-dev": [None], "libgtk-4-dev": [None]}, "libgtk-3-dev",
         "version in name"),
        ("pacman", "pkgconfig", "libudev", {"systemd-libs": [None], "systemd": [None]}, "systemd", "shortest name"),
        ("apt", "tool", "lrelease", {"qtchooser": ["/usr/bin/lrelease"], "qt6-l10n-tools": [None]}, "qt6-l10n-tools",
         "wrapper dropped"),
        ("apt", "pkgconfig", "x11", {"libx11-dev": [None]}, "libx11-dev", "only candidate"),
    ],
)
def test_choice_rules(manager, kind, name, hits, package, rule):
    picked, others, why = choose(need(kind, name), hits, manager)
    assert (picked, why) == (package, rule)
    assert set(others) == set(hits) - {package} - set(WRAPPERS)


def test_every_wrapper_has_a_reason_and_the_list_stays_short():
    assert 0 < len(WRAPPERS) < 10 and all(reason.strip() for reason in WRAPPERS.values())


def test_only_a_wrapper_found_leaves_the_need_unresolved():
    assert choose(need("tool", "lrelease"), {"qtchooser": ["/usr/bin/lrelease"]}, "apt") == (None, [], "wrapper dropped")


@pytest.mark.parametrize(
    "kind, name, extra, paths",
    [
        ("pkgconfig", "libudev", {}, ["/usr/lib/x86_64-linux-gnu/pkgconfig/libudev.pc", "/usr/share/pkgconfig/libudev.pc",
                                      "/usr/lib64/pkgconfig/libudev.pc"]),
        ("header", "libudev.h", {"path_suffixes": ["udev", "systemd"]},
         ["/usr/include/libudev.h", "/usr/include/systemd/libudev.h"]),
        ("library", "udev", {}, ["/usr/lib/x86_64-linux-gnu/libudev.so", "/usr/lib64/libudev.so"]),
        ("cmake-config", "Qt6Charts", {}, ["/usr/lib/x86_64-linux-gnu/cmake/Qt6Charts/Qt6ChartsConfig.cmake",
                                           "/usr/lib64/cmake/Qt6Charts/Qt6ChartsConfig.cmake",
                                           "/usr/lib/cmake/qt6charts/qt6charts-config.cmake"]),
        ("tool", "lrelease", {}, ["/usr/bin/lrelease", "/usr/lib/qt6/bin/lrelease",
                                  "/usr/lib/x86_64-linux-gnu/qt5/bin/lrelease"]),
    ],
)
def test_queries_match_the_standard_places(kind, name, extra, paths):
    queries = queries_for(need(kind, name, **extra))
    assert all(any(q.matches(p) for q in queries) for p in paths)


@pytest.mark.parametrize("path", ["/usr/include/foo/libudev.h", "/usr/share/doc/libudev.pc", "/usr/bin/lrelease6",
                                  "/opt/x/bin/lrelease", "/usr/lib/libudev.so.1"])
def test_queries_are_anchored(path):
    queries = [q for kind, name, extra in [("header", "libudev.h", {}), ("pkgconfig", "libudev", {}),
                                           ("tool", "lrelease", {}), ("library", "udev", {})]
               for q in queries_for(need(kind, name, **extra))]
    assert not any(q.matches(path) for q in queries)


def test_a_build_output_header_matches_at_any_depth_under_usr_include_only():
    [query] = queries_for(need("header", "qpa/qplatformnativeinterface.h", path_suffixes=["**"]))
    assert query.matches("/usr/include/x86_64-linux-gnu/qt6/QtGui/6.4.2/QtGui/qpa/qplatformnativeinterface.h")
    assert query.matches("/usr/include/qpa/qplatformnativeinterface.h")
    assert not query.matches("/usr/share/qt6/qpa/qplatformnativeinterface.h")
    assert not query.matches("/usr/include/x/myqpa/qplatformnativeinterface.h")
    assert all(g.startswith("/usr/include/") and g.endswith("/qpa/qplatformnativeinterface.h") for g in query.globs())


def test_guessed_builtin_module_searches_both_pc_names():
    queries = queries_for(need("pkgconfig", "zlib", guess=True))
    assert any(q.matches("/usr/lib/x86_64-linux-gnu/pkgconfig/zlib.pc") for q in queries)
    assert any(q.matches("/usr/lib64/pkgconfig/libzlib.pc") for q in queries)


def test_missing_and_optional_needs():
    box = FakeContainer(apt_answer(search_output=""))
    needs = [need("header", "nothere.h"), need("pkgconfig", "sdl2", required=False)]
    resolved, warnings = resolve_needs(needs, box.capture, apt.ADAPTER)
    found = by_name(resolved)
    assert found["nothere.h"] == ResolvedNeed(need=needs[0], package=None, rule="not found")
    assert found["sdl2"].package is None and found["sdl2"].rule == "optional, not searched"
    assert len(warnings) == 1 and "nothere.h" in warnings[0] and "sdl2" not in warnings[0]


def test_optional_needs_only_means_no_index_download():
    box = FakeContainer(apt_answer())
    resolved, warnings = resolve_needs([need("pkgconfig", "sdl2", required=False)], box.capture, apt.ADAPTER)
    assert box.calls == [] and resolved[0].package is None and warnings == []


def test_index_update_failure_leaves_needs_unresolved_with_a_warning():
    box = FakeContainer(apt_answer(index_code=100))
    resolved, warnings = resolve_needs([need("header", "libudev.h")], box.capture, apt.ADAPTER)
    assert resolved[0].package is None and resolved[0].rule == "index unavailable"
    assert len(warnings) == 1 and "index download failed" in warnings[0]
    assert not any(argv[:2] == ["sh", "-c"] and " search " in argv[2] for argv, _ in box.calls)


def test_failed_search_command_is_a_warning():
    def answer(argv):
        if argv == pacman.ADAPTER.index_update:
            return result()
        if argv[:2] == ["pacman", "-F"]:
            return result(2, err="database broken")
        return None

    resolved, warnings = resolve_needs([need("tool", "lrelease")], FakeContainer(answer).capture, pacman.ADAPTER)
    assert resolved[0].package is None
    assert any("database broken" in w for w in warnings)


def test_unknown_requirement_names_become_needs():
    reqs = [
        Requirement(tool="cmake", source=Source.BUILD_FILE),
        Requirement(tool="lrelease", source=Source.PROSE, origin="README.md"),
        Requirement(tool="Qt6", source=Source.PROSE, origin="README.md"),
        Requirement(tool="libudev-dev", source=Source.CI, manager="apt"),
    ]
    kept, needs = split_unknown(reqs)
    assert [r.tool for r in kept] == ["cmake", "libudev-dev"]
    assert [(n.kind, n.name, n.source, n.origin) for n in needs] == [
        ("tool", "lrelease", Source.PROSE, "README.md"), ("cmake-config", "Qt6", Source.PROSE, "README.md"),
    ]
    assert all(n.required for n in needs)


def test_pass_through_names_are_checked_once_each():
    def answer(argv):
        return result(0 if argv == ["apt-cache", "show", "libudev-dev"] else 100)

    box = FakeContainer(answer)
    known, unknown = check_names(["libudev-dev", "no-such-pkg", "libudev-dev"], box.capture, apt.ADAPTER)
    assert (known, unknown) == (["libudev-dev"], ["no-such-pkg"])
    assert len(box.calls) == 2
