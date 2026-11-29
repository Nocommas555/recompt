import posixpath
import re
import shutil
import subprocess
from pathlib import Path
from typing import Callable

from recompt.models import HostLibrary
from recompt.pkgmgr.linux import LinuxAdapter

MOUNT = "/src"
NOT_FOUND_CODES = (126, 127)
NEEDED = re.compile(r"\(NEEDED\)\s+Shared library: \[(.+?)\]")
SEARCH_PATH = re.compile(r"\((?:RUNPATH|RPATH)\)\s+Library r(?:un)?path: \[(.+?)\]")
LDCONFIG_FALLBACKS = ("/sbin/ldconfig", "/usr/sbin/ldconfig")

Capture = Callable[[list[str]], object]


def parse_ldconfig(text: str) -> set[str]:
    return {line.split()[0] for line in text.splitlines() if line.startswith(("\t", " ")) and line.strip()}


def host_library_names() -> set[str] | None:
    ldconfig = shutil.which("ldconfig") or next((p for p in LDCONFIG_FALLBACKS if Path(p).exists()), None)
    if ldconfig is None:
        return None
    done = subprocess.run([ldconfig, "-p"], capture_output=True, text=True)
    return parse_ldconfig(done.stdout) if done.returncode == 0 else None


def _host_folder(folder: str, origin: str, workdir: Path) -> Path | None:
    folder = posixpath.normpath(folder.replace("${ORIGIN}", origin).replace("$ORIGIN", origin))
    if folder == MOUNT:
        return workdir
    if folder.startswith(MOUNT + "/"):
        return workdir / folder[len(MOUNT) + 1:]
    return None


def parse_ldconfig_paths(text: str) -> dict[str, str]:
    paths: dict[str, str] = {}
    for line in text.splitlines():
        name, arrow, path = line.strip().partition(" => ")
        if arrow and line.startswith(("\t", " ")):
            paths.setdefault(name.split()[0], path.strip())
    return paths


def _owners(names: list[str], capture: Capture, adapter: LinuxAdapter) -> dict[str, str | None]:
    listing = capture(["ldconfig", "-p"])
    paths = parse_ldconfig_paths(listing.stdout) if listing.returncode == 0 else {}
    owners: dict[str, str | None] = {}
    for name in names:
        owners[name] = None
        if name not in paths:
            continue
        path = paths[name]
        for candidate in (path, "/usr" + path) if not path.startswith("/usr/") else (path,):
            found = capture(adapter.owner_of(candidate))
            owners[name] = adapter.parse_owner(found.stdout) if found.returncode == 0 else None
            if owners[name]:
                break
    return owners


def check(
    programs: list[str], workdir: Path | str, capture: Capture, host_libraries: set[str], adapter: LinuxAdapter
) -> tuple[list[HostLibrary], list[str]]:
    workdir = Path(workdir)
    missing: list[str] = []
    for program in programs:
        inside = posixpath.join(MOUNT, Path(program).relative_to(workdir).as_posix())
        dynamic = capture(["readelf", "-d", inside])
        if dynamic.returncode in NOT_FOUND_CODES:
            return [], ["readelf is not available in the build container, so the host library check was skipped"]
        if dynamic.returncode != 0:
            continue
        origin = posixpath.dirname(inside)
        folders = [
            host for paths in SEARCH_PATH.findall(dynamic.stdout) for folder in paths.split(":")
            if (host := _host_folder(folder, origin, workdir)) is not None
        ]
        for name in NEEDED.findall(dynamic.stdout):
            if name in host_libraries or name in missing or any((f / name).exists() for f in folders):
                continue
            missing.append(name)
    if not missing:
        return [], []
    owners = _owners(missing, capture, adapter)
    return [HostLibrary(name=name, package=owners[name]) for name in missing], []
