import os
import time
import uuid

import pytest

from recompt import hostlibs
from recompt.models import SystemNeed
from recompt.pkgmgr.linux import PathQuery
from recompt.pkgmgr.resolve import resolve_needs
from recompt.pkgmgr.linux_adapters import ADAPTERS
from recompt.runners import make_runner
from recompt.runners.container import INDEX_TIMEOUT, ImageChoice

pytestmark = [pytest.mark.integration, pytest.mark.container]

HEADER = PathQuery(("usr/include", "usr/include/*"), "libudev.h")
PC = PathQuery(("usr/lib*/pkgconfig", "usr/lib/*/pkgconfig", "usr/share/pkgconfig"), "libudev.pc")
TOOL = PathQuery(("usr/bin", "usr/lib*/qt*/bin", "usr/lib/*/qt*/bin"), "lrelease", prefix=True)
INDEX_DIRS = {"apt": "/var/lib/apt/lists", "dnf": "/var/cache/libdnf5", "pacman": "/var/lib/pacman/sync"}
IMAGES = [("apt", "ubuntu:noble"), ("dnf", "fedora:latest"), ("pacman", "archlinux:latest")]


def start_runner(workdir, manager, image):
    choice = ImageChoice(f"docker.io/library/{image}", image, manager, True)
    runner = make_runner(host_os="linux", host_build=False, workdir=workdir, timeout=900, on_output=print,
                         run_id=uuid.uuid4().hex[:8], env=dict(os.environ), image=choice)
    runner.start()
    return runner


def architecture(runner, adapter):
    if adapter.arch_command is None:
        return "x86_64"
    return runner.capture(adapter.arch_command).stdout.strip()


def packages_by_query(runner, adapter, arch):
    found = {}
    for search in adapter.search_files([HEADER, PC, TOOL], arch):
        result = runner.capture(search.argv, root=True)
        for hit in adapter.parse_files(result.stdout):
            for query in search.queries:
                if hit.path is None or query.matches(hit.path):
                    found.setdefault(query.name, []).append(hit.package)
    return found


@pytest.mark.parametrize("manager, image", IMAGES, ids=[m for m, _ in IMAGES])
def test_adapter_commands_work_in_the_real_image(tmp_path, manager, image):
    adapter = ADAPTERS[manager]
    started = time.monotonic()
    runner = start_runner(tmp_path, manager, image)
    try:
        index = runner.capture(adapter.index_update, root=True, timeout=INDEX_TIMEOUT, notice=adapter.index_notice())
        assert index.returncode == 0, index.stderr
        size = runner.capture(["du", "-sh", INDEX_DIRS[manager]], root=True).stdout.split()[0]

        found = packages_by_query(runner, adapter, architecture(runner, adapter))
        assert {"libudev.h", "libudev.pc", "lrelease"} <= set(found), found

        package = found["libudev.h"][0]
        assert runner.capture(adapter.check_name(package), root=True).returncode == 0
        install = runner.capture(["sh", "-c", adapter.install([package])], root=True, timeout=INDEX_TIMEOUT)
        assert install.returncode == 0, install.stderr

        [path] = [p for p in ("/usr/include/libudev.h", "/usr/include/systemd/libudev.h")
                  if runner.capture(["test", "-e", p]).returncode == 0]
        owner = runner.capture(adapter.owner_of(path), root=True)
        assert adapter.parse_owner(owner.stdout) == package
    finally:
        runner.stop()
    print(f"{manager}: {time.monotonic() - started:.0f} s, index {size}, header from {package}, found {found}")


LIVE_NEEDS = [
    SystemNeed(kind="header", name="libudev.h", path_suffixes=["udev", "systemd"]),
    SystemNeed(kind="pkgconfig", name="libudev"),
    SystemNeed(kind="tool", name="lrelease"),
    SystemNeed(kind="cmake-config", name="Qt6Charts"),
    SystemNeed(kind="pkgconfig", name="zlib", guess=True),
]


@pytest.mark.parametrize("manager, image", IMAGES, ids=[m for m, _ in IMAGES])
def test_resolver_finds_packages_for_real_needs(tmp_path, manager, image):
    adapter = ADAPTERS[manager]
    runner = start_runner(tmp_path, manager, image)
    try:
        resolved, warnings = resolve_needs(LIVE_NEEDS, runner.capture, adapter)
        picked = {r.need.name: r.package for r in resolved}
        assert all(picked.values()), (picked, warnings)
        install = runner.capture(["sh", "-c", adapter.install(sorted(set(picked.values())))], root=True,
                                 timeout=INDEX_TIMEOUT)
        assert install.returncode == 0, install.stderr
    finally:
        runner.stop()
    print(f"{manager}: {[(r.need.name, r.package, r.rule, r.candidates) for r in resolved]}")


LIBC_OWNER = {"apt": "libc6", "dnf": "glibc", "pacman": "glibc"}


@pytest.mark.parametrize("manager, image", IMAGES, ids=[m for m, _ in IMAGES])
def test_host_library_owners_are_found_in_the_real_image(tmp_path, manager, image):
    adapter = ADAPTERS[manager]
    runner = start_runner(tmp_path, manager, image)
    try:
        assert runner.capture(["cp", "/usr/bin/ls", "/src/ls"]).returncode == 0
        missing, warnings = hostlibs.check([str(tmp_path / "ls")], tmp_path, runner.capture, set(), adapter)
    finally:
        runner.stop()
    assert warnings == []
    owners = {lib.name: lib.package for lib in missing}
    assert owners.get("libc.so.6") == LIBC_OWNER[manager], owners
    print(f"{manager}: {owners}")
