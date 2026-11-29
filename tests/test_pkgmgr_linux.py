import re
import shlex

import pytest
from fixtures import pkgmgr_output as rec

from recompt import deps
from recompt.models import Requirement, Source
from recompt.pkgmgr import apt, dnf, pacman
from recompt.pkgmgr.linux import Hit, PathQuery
from recompt.pkgmgr.linux_adapters import ADAPTERS
from recompt.runners.container import ImageChoice

HEADER = PathQuery(("usr/include", "usr/include/*"), "libudev.h")
PC = PathQuery(("usr/lib*/pkgconfig", "usr/lib/*/pkgconfig", "usr/share/pkgconfig"), "libudev.pc")
TOOL = PathQuery(("usr/bin", "usr/lib*/qt*/bin", "usr/lib/*/qt*/bin"), "lrelease", prefix=True)


def reqs(*tools):
    return [Requirement(tool=t, source=Source.BUILD_FILE) for t in tools]


# --- path queries ---


@pytest.mark.parametrize("path", ["/usr/include/libudev.h", "usr/include/systemd/libudev.h"])
def test_header_query_matches_header_paths(path):
    assert HEADER.matches(path)


@pytest.mark.parametrize("path", ["/usr/include/libudev.hpp", "/opt/include/libudev.h", "/usr/include/a/b/libudev.h"])
def test_header_query_is_anchored(path):
    assert not HEADER.matches(path)


def test_prefix_query_matches_suffixed_tools():
    assert TOOL.matches("/usr/bin/lrelease-qt6") and TOOL.matches("/usr/lib/qt6/bin/lrelease")
    assert not TOOL.matches("/usr/bin/xlrelease")


def test_globs_for_dnf():
    assert PC.globs() == ["/usr/lib*/pkgconfig/libudev.pc", "/usr/lib/*/pkgconfig/libudev.pc",
                          "/usr/share/pkgconfig/libudev.pc"]
    assert TOOL.globs() == ["/usr/bin/lrelease*", "/usr/lib*/qt*/bin/lrelease*", "/usr/lib/*/qt*/bin/lrelease*"]


def test_regex_escapes_dots_and_odd_names():
    q = PathQuery(("usr/include",), "c++/v1.h")
    assert q.matches("/usr/include/c++/v1.h") and not q.matches("/usr/include/cxx/v1xh")


@pytest.mark.parametrize("name, path", [
    ("gtk+-3.0.pc", "/usr/lib/x86_64-linux-gnu/pkgconfig/gtk+-3.0.pc"),
    ("libstdc++.so", "/usr/lib/x86_64-linux-gnu/libstdc++.so"),
])
def test_plus_and_dash_names_match_in_posix_ere_and_perl(name, path):
    import subprocess

    q = PathQuery(("usr/lib/*/pkgconfig", "usr/lib/*"), name)
    pattern = "^/" + q.regex()
    ere = subprocess.run(["grep", "-E", "-x", "-c", pattern], input=path + "\n", capture_output=True, text=True)
    perl = subprocess.run(["grep", "-P", "-x", "-c", pattern], input=path + "\n", capture_output=True, text=True)
    assert (ere.stdout.strip(), perl.stdout.strip()) == ("1", "1")
    assert q.matches(path)


# --- apt ---


def test_apt_one_search_for_all_queries_with_arch_and_pattern_file():
    [search] = apt.ADAPTER.search_files([HEADER, PC, TOOL], "amd64")
    assert search.queries == (HEADER, PC, TOOL)
    assert search.argv[:2] == ["sh", "-c"]
    script = search.argv[2]
    assert "apt-file -a amd64 search -x -f /tmp/recompt-patterns" in script
    printed = shlex.split(script.split(">")[0])[2:]
    assert printed == ["^/" + q.regex() for q in (HEADER, PC, TOOL)]


def test_apt_patterns_match_the_recorded_hits():
    hits = apt.parse_files(rec.APT_SEARCH)
    assert Hit("libudev-dev", "/usr/include/libudev.h") in hits
    for hit in hits:
        assert any(re.search(p, hit.path) for p in ["^/" + q.regex() for q in (HEADER, PC, TOOL)])


def test_apt_parse_files_recorded_output():
    hits = apt.parse_files(rec.APT_SEARCH)
    assert [h.package for h in hits if TOOL.matches(h.path)] == [
        "qt6-l10n-tools", "qtchooser", "qttools5-dev-tools", "qttools5-dev-tools",
    ]
    assert apt.parse_files("") == []


def test_apt_owner_parsing_drops_the_arch_suffix():
    assert apt.parse_owner(rec.APT_OWNER) == "libudev-dev"
    assert apt.parse_owner(rec.APT_OWNER_LIB) == "libudev1"
    assert apt.parse_owner(rec.APT_OWNER_MISSING) is None


def test_apt_owner_skips_diversion_lines():
    output = (
        "diversion by glx-diversions from: /usr/lib/x86_64-linux-gnu/libGL.so.1\n"
        "diversion by glx-diversions to: /usr/lib/mesa-diverted/x86_64-linux-gnu/libGL.so.1\n"
        "libgl1:amd64, libgl1-mesa-glx:amd64: /usr/lib/x86_64-linux-gnu/libGL.so.1\n"
    )
    assert apt.parse_owner(output) == "libgl1"
    assert apt.parse_owner("diversion by x from: /usr/lib/a.so\n") is None
    assert apt.parse_owner(rec.APT_OWNER_DIVERTED_ONLY) is None


@pytest.mark.parametrize("adapter", [apt.ADAPTER, dnf.ADAPTER, pacman.ADAPTER], ids=["apt", "dnf", "pacman"])
def test_no_queries_means_no_search(adapter):
    assert adapter.search_files([], "x86_64") == []


def test_apt_has_no_capability_search():
    assert apt.ADAPTER.search_capability("pkgconfig", "libudev", "amd64") is None


# --- dnf ---


def test_dnf_search_is_one_repoquery_per_query_with_comma_lists():
    searches = dnf.ADAPTER.search_files([HEADER, TOOL], "x86_64")
    assert [s.queries for s in searches] == [(HEADER,), (TOOL,)]
    argv = searches[1].argv
    assert argv[:4] == ["dnf", "-q", "--setopt=optional_metadata_types=filelists", "repoquery"]
    assert argv[argv.index("--arch") + 1] == "x86_64,noarch"
    assert argv.count("--arch") == 1 and argv.count("--file") == 1
    assert argv[argv.index("--file") + 1] == ",".join(TOOL.globs())
    assert argv[argv.index("--queryformat") + 1] == "%{name}\\n"


def test_dnf_parse_recorded_output():
    assert dnf.parse_files(rec.DNF_FILES_TOOL) == [Hit(n) for n in ("qt-devel", "qt3-devel", "qt5-linguist", "qt6-linguist")]
    assert dnf.parse_files("") == []


@pytest.mark.parametrize("kind, name, selector", [("pkgconfig", "libudev", "pkgconfig(libudev)"),
                                                  ("cmake-config", "Qt6Charts", "cmake(Qt6Charts)")])
def test_dnf_capability_queries(kind, name, selector):
    argv = dnf.ADAPTER.search_capability(kind, name, "x86_64")
    assert argv[-2:] == ["--whatprovides", selector]
    assert dnf.ADAPTER.parse_names(rec.DNF_CAPABILITY_CMAKE) == ["qt6-qtcharts-devel"]


def test_dnf_capability_none_for_other_kinds():
    assert dnf.ADAPTER.search_capability("header", "libudev.h", "x86_64") is None


def test_dnf_owner():
    assert dnf.ADAPTER.owner_of("/usr/include/libudev.h")[:4] == ["rpm", "-qf", "--queryformat", "%{NAME}\\n"]
    assert dnf.parse_owner(rec.DNF_OWNER) == "systemd-devel"
    assert dnf.parse_owner("") is None


def test_dnf_default_query_format_is_why_the_name_format_is_passed():
    assert dnf.parse_files(rec.DNF_REPOQUERY_DEFAULT_FORMAT) != [Hit("systemd-devel")]
    assert "--queryformat" in dnf.ADAPTER.search_files([HEADER], "x86_64")[0].argv


def test_dnf_owner_unowned_file_is_none():
    assert dnf.parse_owner(rec.DNF_OWNER_UNOWNED) is None
    assert dnf.parse_owner("error: file /nope: No such file or directory\n") is None


# --- pacman ---


def test_pacman_search_per_query_with_anchored_regex():
    [search] = pacman.ADAPTER.search_files([HEADER], "x86_64")
    assert search.argv == ["pacman", "-F", "-x", "^" + HEADER.regex()]


def test_pacman_parses_owned_by_form():
    hits = pacman.parse_files(rec.PACMAN_SEARCH_REGEX)
    assert hits[0] == Hit("qt5-tools", "/usr/bin/lrelease")
    assert Hit("qt6-tools", "/usr/lib/qt6/bin/lrelease") in hits
    assert all(TOOL.matches(h.path) for h in hits)


def test_pacman_parses_two_line_form():
    assert pacman.parse_files(rec.PACMAN_SEARCH_PLAIN) == [
        Hit("coreutils", "/usr/bin/ls"), Hit("9base", "/opt/plan9/bin/ls"),
    ]


def test_pacman_owner_ignores_warnings():
    assert pacman.parse_owner(rec.PACMAN_OWNER_Q) == "systemd-libs"
    assert pacman.parse_owner("error: No package owns /x\n") is None


# --- templates and proposals per manager ---


@pytest.mark.parametrize("manager, start", [
    ("apt", "apt-get install -y --no-install-recommends "),
    ("dnf", "dnf -y --setopt=install_weak_deps=False install "),
    ("pacman", "pacman -S --noconfirm --needed "),
])
def test_install_command_per_manager_is_quoted(manager, start):
    command = ADAPTERS[manager].install(["libfoo", "g++"])
    assert command.startswith(start) and shlex.split(command)[-2:] == ["libfoo", "g++"]


@pytest.mark.parametrize("manager, expected", [
    ("apt", {"cmake", "build-essential", "pkg-config", "ninja-build"}),
    ("dnf", {"cmake", "gcc", "gcc-c++", "make", "pkgconf-pkg-config", "ninja-build"}),
    ("pacman", {"cmake", "base-devel", "pkgconf", "ninja"}),
])
def test_toolchain_names_per_manager(manager, expected):
    [p] = deps.propose(reqs("cmake", "c-compiler", "pkg-config", "ninja"), "linux", manager=manager)
    assert p.manager == manager and set(p.packages) == expected


def test_pypi_base_per_manager():
    versioned = [Requirement(tool="cmake", min_version="3.31", source=Source.BUILD_FILE)]
    found = {p.manager: p for p in deps.propose(versioned, "linux", manager="pacman")}
    assert found["pacman"].packages == ["python"] and found["pip"].packages == ["cmake>=3.31"]


def test_linux_default_manager_is_apt():
    [p] = deps.propose(reqs("cmake"), "linux")
    assert p.manager == "apt"


def test_dnf_and_pacman_refuse_unsafe_names_too():
    for manager in ("dnf", "pacman"):
        found = {p.manager: p for p in deps.propose(reqs("libfoo", "x;id"), "linux", manager=manager)}
        assert found[manager].packages == ["libfoo"] and found["report-only"].packages == ["x;id"]


@pytest.mark.parametrize("manager, installed, refused", [
    ("apt", ["libfoo=1.2"], ["libbar>=2"]),
    ("dnf", [], ["libfoo=1.2", "libbar>=2"]),
    ("pacman", [], ["libfoo=1.2", "libbar>=2"]),
])
def test_version_suffix_only_where_the_install_command_accepts_it(manager, installed, refused):
    found = {p.manager: p for p in deps.propose(reqs("zlib", "libfoo=1.2", "libbar>=2"), "linux", manager=manager)}
    assert found[manager].packages == ["zlib", *installed]
    assert found["report-only"].packages == refused


@pytest.mark.parametrize("manager, words", [
    ("apt", ["apt-get update", "build-essential"]),
    ("dnf", ["dnf -y", "gcc-c++"]),
    ("pacman", ["pacman -Syu", "base-devel"]),
])
def test_container_base_setup_follows_the_manager(manager, words):
    from recompt.runners import make_runner
    from recompt.runners.container import Runtime

    choice = ImageChoice("docker.io/library/x:1", "x 1", manager, True)
    r = make_runner(host_os="linux", host_build=False, workdir="/w", timeout=1, on_output=lambda _: None,
                    run_id="r", env={}, image=choice, detect=lambda: Runtime("podman", True), uid=1, gid=1)
    assert all(w in r.base_setup for w in words)
    assert "safe.directory" in r.base_setup


@pytest.mark.parametrize("manager, size", [("apt", "410 MB"), ("dnf", "250 MB"), ("pacman", "50 MB")])
def test_index_notice_names_the_download_and_its_size(manager, size):
    assert ADAPTERS[manager].index_notice().startswith("Downloading the ") and size in ADAPTERS[manager].index_notice()


def test_index_update_and_check_name_templates():
    assert apt.ADAPTER.index_update[-1].endswith("apt-file update")
    assert dnf.ADAPTER.index_update == ["dnf", "-q", "--setopt=optional_metadata_types=filelists", "makecache"]
    assert pacman.ADAPTER.index_update == ["pacman", "-Fy", "--noconfirm"]
    assert [ADAPTERS[m].check_name("x") for m in ("apt", "dnf", "pacman")] == [
        ["apt-cache", "show", "x"], ["dnf", "-q", "info", "x"], ["pacman", "-Si", "x"],
    ]
