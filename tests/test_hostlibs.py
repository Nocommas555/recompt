from types import SimpleNamespace

import pytest

from recompt.hostlibs import check, parse_ldconfig, parse_ldconfig_paths
from recompt.models import HostLibrary
from recompt.pkgmgr import apt, dnf, pacman

READELF = """
Dynamic section at offset 0x2d1b8 contains 30 entries:
  Tag        Type                         Name/Value
 0x0000000000000001 (NEEDED)             Shared library: [libQt6Charts.so.6]
 0x0000000000000001 (NEEDED)             Shared library: [libQt6Core.so.6]
 0x0000000000000001 (NEEDED)             Shared library: [libc.so.6]
 0x000000000000000c (INIT)               0x6000
"""

LDCONFIG = """3 libs found in cache `/etc/ld.so.cache'
\tlibQt6Core.so.6 (libc6,x86-64) => /lib/x86_64-linux-gnu/libQt6Core.so.6
\tlibc.so.6 (libc6,x86-64, OS ABI: Linux 3.2.0) => /lib/x86_64-linux-gnu/libc.so.6
\tlibz.so.1 (libc6,x86-64) => /lib/x86_64-linux-gnu/libz.so.1
"""


def result(code=0, out="", err=""):
    return SimpleNamespace(returncode=code, stdout=out, stderr=err)


def fake_capture(responses):
    calls = []

    def capture(argv):
        calls.append(argv)
        for prefix, value in responses.items():
            if tuple(argv[: len(prefix)]) == prefix:
                return value
        return result(1)

    capture.calls = calls
    return capture


def test_ldconfig_listing_gives_library_names():
    assert parse_ldconfig(LDCONFIG) == {"libQt6Core.so.6", "libc.so.6", "libz.so.1"}


CONTAINER_LDCONFIG = (
    "2 libs found in cache `/etc/ld.so.cache'\n"
    "\tlibQt6Charts.so.6 (libc6,x86-64) => /usr/lib/x86_64-linux-gnu/libQt6Charts.so.6\n"
    "\tlibc.so.6 (libc6,x86-64) => /lib/x86_64-linux-gnu/libc.so.6\n"
)
CHARTS = "/usr/lib/x86_64-linux-gnu/libQt6Charts.so.6"


def test_ldconfig_listing_gives_library_paths():
    assert parse_ldconfig_paths(CONTAINER_LDCONFIG) == {"libQt6Charts.so.6": CHARTS,
                                                        "libc.so.6": "/lib/x86_64-linux-gnu/libc.so.6"}


@pytest.mark.parametrize(
    "adapter, owner_argv, owner_out, package",
    [
        (apt.ADAPTER, ["dpkg-query", "-S", CHARTS], f"libqt6charts6:amd64: {CHARTS}\n", "libqt6charts6"),
        (dnf.ADAPTER, ["rpm", "-qf", "--queryformat", "%{NAME}\\n", CHARTS], "qt6-qtcharts\n", "qt6-qtcharts"),
        (pacman.ADAPTER, ["pacman", "-Qoq", CHARTS], "qt6-charts\n", "qt6-charts"),
    ],
)
def test_missing_library_is_reported_with_its_container_package(tmp_path, adapter, owner_argv, owner_out, package):
    program = tmp_path / "build/release/bin/eglantine"
    capture = fake_capture({
        ("readelf", "-d"): result(out=READELF),
        ("ldconfig", "-p"): result(out=CONTAINER_LDCONFIG),
        tuple(owner_argv): result(out=owner_out),
    })
    missing, warnings = check([str(program)], tmp_path, capture, parse_ldconfig(LDCONFIG), adapter)
    assert missing == [HostLibrary(name="libQt6Charts.so.6", package=package)]
    assert warnings == []
    assert capture.calls == [["readelf", "-d", "/src/build/release/bin/eglantine"], ["ldconfig", "-p"], owner_argv]


def test_owner_lookup_retries_under_usr_for_merged_usr_systems(tmp_path):
    readelf = " 0x0000000000000001 (NEEDED)             Shared library: [libc.so.6]\n"
    capture = fake_capture({
        ("readelf", "-d"): result(out=readelf),
        ("ldconfig", "-p"): result(out=CONTAINER_LDCONFIG),
        ("dpkg-query", "-S", "/lib/x86_64-linux-gnu/libc.so.6"): result(1, err="no path found"),
        ("dpkg-query", "-S", "/usr/lib/x86_64-linux-gnu/libc.so.6"):
            result(out="libc6:amd64: /usr/lib/x86_64-linux-gnu/libc.so.6\n"),
    })
    missing, _ = check([str(tmp_path / "app")], tmp_path, capture, set(), apt.ADAPTER)
    assert missing == [HostLibrary(name="libc.so.6", package="libc6")]


def test_all_libraries_present_on_host_reports_nothing(tmp_path):
    capture = fake_capture({("readelf", "-d"): result(out=READELF)})
    host = parse_ldconfig(LDCONFIG) | {"libQt6Charts.so.6"}
    assert check([str(tmp_path / "app")], tmp_path, capture, host, apt.ADAPTER) == ([], [])
    assert capture.calls == [["readelf", "-d", "/src/app"]]


def test_library_in_origin_runpath_inside_the_working_copy_counts_as_present(tmp_path):
    (tmp_path / "out/lib").mkdir(parents=True)
    (tmp_path / "out/lib/libown.so.1").write_bytes(b"")
    readelf = (" 0x0000000000000001 (NEEDED)             Shared library: [libown.so.1]\n"
               " 0x000000000000001d (RUNPATH)            Library runpath: [$ORIGIN/../lib:/opt/recompt/x]\n")
    capture = fake_capture({("readelf", "-d"): result(out=readelf)})
    assert check([str(tmp_path / "out/bin/app")], tmp_path, capture, set(), apt.ADAPTER) == ([], [])


def test_missing_library_without_owning_package_is_listed_by_name(tmp_path):
    readelf = " 0x0000000000000001 (NEEDED)             Shared library: [libgone.so.2]\n"
    capture = fake_capture({("readelf", "-d"): result(out=readelf), ("ldconfig", "-p"): result(out=CONTAINER_LDCONFIG)})
    missing, _ = check([str(tmp_path / "app")], tmp_path, capture, set(), apt.ADAPTER)
    assert missing == [HostLibrary(name="libgone.so.2", package=None)]


def test_no_readelf_in_container_skips_the_check_with_a_warning(tmp_path):
    capture = fake_capture({("readelf", "-d"): result(127, err="executable file not found")})
    missing, warnings = check([str(tmp_path / "app")], tmp_path, capture, set(), apt.ADAPTER)
    assert missing == []
    assert len(warnings) == 1 and "readelf" in warnings[0]


def test_non_elf_program_is_skipped_silently(tmp_path):
    capture = fake_capture({("readelf", "-d"): result(1, err="readelf: Error: Not an ELF file")})
    assert check([str(tmp_path / "run.sh")], tmp_path, capture, set(), apt.ADAPTER) == ([], [])
