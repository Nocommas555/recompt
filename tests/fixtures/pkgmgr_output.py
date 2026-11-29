"""Output recorded from real containers on 2026-11-26 (ubuntu:noble, fedora:latest = Fedora 45 / dnf5 5.4.6,
archlinux:latest). Only the lines the parsers read are kept; nothing was edited."""

APT_SEARCH = """\
libudev-dev: /usr/include/libudev.h
libudev-dev: /usr/lib/x86_64-linux-gnu/pkgconfig/libudev.pc
qt6-l10n-tools: /usr/lib/qt6/bin/lrelease
qtchooser: /usr/bin/lrelease
qttools5-dev-tools: /usr/lib/qt5/bin/lrelease
qttools5-dev-tools: /usr/lib/x86_64-linux-gnu/qt5/bin/lrelease
"""
APT_OWNER = "libudev-dev:amd64: /usr/include/libudev.h\n"
APT_OWNER_LIB = "libudev1:amd64: /usr/lib/x86_64-linux-gnu/libudev.so.1\n"
APT_OWNER_MISSING = "dpkg-query: no path found matching pattern /usr/include/no_such_header_xyz.h\n"
APT_OWNER_DIVERTED_ONLY = """\
local diversion from: /usr/bin/man
local diversion to: /usr/bin/man.REAL
diversion by libc6 from: /lib64/ld-linux-x86-64.so.2
diversion by libc6 to: /lib64/ld-linux-x86-64.so.2.usr-is-merged
"""

DNF_FILES_TOOL = "qt-devel\nqt3-devel\nqt5-linguist\nqt6-linguist\n"
DNF_FILES_HEADER = "systemd-devel\n"
DNF_CAPABILITY_CMAKE = "qt6-qtcharts-devel\n"
DNF_OWNER = "systemd-devel\n"
DNF_OWNER_UNOWNED = "file /etc/hostname is not owned by any package\n"
DNF_REPOQUERY_DEFAULT_FORMAT = "systemd-devel-0:262-3.fc45.x86_64\nsystemd-devel-0:262.1-1.fc45.x86_64\n"

PACMAN_SEARCH_REGEX = """\
usr/bin/lrelease is owned by extra/qt5-tools 5.15.19+kde+r3-2
usr/bin/lrelease-qt5 is owned by extra/qt5-tools 5.15.19+kde+r3-2
usr/bin/lrelease6 is owned by extra/qt6-tools 6.12.1-1
usr/lib/qt6/bin/lrelease is owned by extra/qt6-tools 6.12.1-1
"""
PACMAN_SEARCH_PLAIN = """\
core/coreutils 9.12-3 [installed]
    usr/bin/ls
extra/9base 6-9
    opt/plan9/bin/ls
"""
PACMAN_OWNER_Q = (
    "warning: database file for 'core' does not exist (use '-Sy' to download)\n"
    "systemd-libs\n"
)
