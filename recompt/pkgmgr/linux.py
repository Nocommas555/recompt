import re
import shlex
from dataclasses import dataclass
from typing import Callable

from recompt.models import InstallProposal, Requirement
from recompt.pkgmgr.names import is_safe_name, version_operator
from recompt.pkgmgr.toolchains import GO_ARCHIVE, RUSTUP, TOOLCHAINS, TOOLS_VENV, install_step

Argv = list[str]


@dataclass(frozen=True)
class PathQuery:
    dirs: tuple[str, ...]
    name: str
    prefix: bool = False

    def regex(self) -> str:
        dirs = "|".join(_segment_regex(d) for d in self.dirs)
        tail = r"[-.0-9A-Za-z]*" if self.prefix else ""
        return f"({dirs})/{re.escape(self.name)}{tail}$"

    def globs(self) -> list[str]:
        return [f"/{d}/{self.name}{'*' if self.prefix else ''}" for d in self.dirs]

    def matches(self, path: str) -> bool:
        return re.search("^/?" + self.regex(), path) is not None


def _segment_regex(directory: str) -> str:
    return "/".join("[^/]*".join(re.escape(part) for part in seg.split("*")) for seg in directory.split("/"))


@dataclass(frozen=True)
class Search:
    argv: Argv
    queries: tuple[PathQuery, ...]


@dataclass(frozen=True)
class Hit:
    package: str
    path: str | None = None


@dataclass(frozen=True)
class LinuxAdapter:
    name: str
    base_setup: str
    install_argv: Argv
    pypi_base: tuple[str, ...]
    index_update: Argv
    arch_command: Argv | None
    search_files: Callable[[list[PathQuery], str], list[Search]]
    parse_files: Callable[[str], list[Hit]]
    search_capability: Callable[[str, str, str], Argv | None]
    parse_names: Callable[[str], list[str]]
    check_name: Callable[[str], Argv]
    owner_of: Callable[[str], Argv]
    parse_owner: Callable[[str], str | None]
    index_note: str = ""
    version_ops: tuple[str, ...] = ()
    host_install: str = ""

    def accepts(self, name: str) -> bool:
        operator = version_operator(name)
        return is_safe_name(name, versioned=True) and (operator is None or operator in self.version_ops)

    def install(self, packages: list[str]) -> str:
        return shlex.join([*self.install_argv, *packages])

    def index_notice(self) -> str:
        return f"Downloading the {self.index_note} to look up system packages"


def unique(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))


def parse_name_lines(output: str) -> list[str]:
    return unique([line.strip() for line in output.splitlines() if line.strip()])


def propose(requirements: list[Requirement], adapter: LinuxAdapter) -> list[InstallProposal]:
    packages: list[str] = []
    refused: list[str] = []
    special: dict[str, InstallProposal] = {}

    def add(*names: str) -> None:
        packages.extend(n for n in names if n not in packages)

    pypi: list[str] = []
    for req in requirements:
        info = TOOLCHAINS.get(req.tool)
        if info is None and not adapter.accepts(req.tool):
            if req.tool not in refused:
                refused.append(req.tool)
        elif info is None:
            add(req.tool)
        elif info.pypi and req.min_version:
            add(*adapter.pypi_base)
            pypi.append(f"{info.pypi}>={req.min_version}")
        elif info.installer == "package":
            add(*info.names(adapter.name))
        elif info.installer == "rustup":
            special["rustup"] = InstallProposal(
                manager="rustup", packages=["rustup"], commands=[install_step(RUSTUP, as_root=True, shell="sh")]
            )
        elif info.installer == "go-archive":
            special["go-archive"] = InstallProposal(
                manager="go-archive", packages=["go"], commands=[install_step(GO_ARCHIVE, as_root=True, shell="sh")]
            )
        elif info.installer == "npm":
            add(*TOOLCHAINS["node"].names(adapter.name))
            npm = special.setdefault("npm", InstallProposal(manager="npm"))
            npm.packages.append(req.tool)
            npm.commands.append(install_step(["npm", "install", "-g", req.tool], as_root=True))

    proposals = []
    if packages:
        proposals.append(
            InstallProposal(
                manager=adapter.name,
                packages=packages,
                commands=[install_step(adapter.install(packages), as_root=True, shell="sh")],
            )
        )
    if pypi:
        command = f"python3 -m venv {TOOLS_VENV} && {TOOLS_VENV}/bin/pip install {shlex.join(pypi)}"
        proposals.append(
            InstallProposal(manager="pip", packages=pypi, commands=[install_step(command, as_root=True, shell="sh")])
        )
    if refused:
        proposals.append(InstallProposal(manager="report-only", packages=refused))
    return proposals + list(special.values())
