import re
import shlex
from dataclasses import dataclass
from typing import Callable

from recompt.models import InstallProposal, ProposedPackage, Requirement
from recompt.pkgmgr.names import is_safe_name, version_operator
from recompt.pkgmgr.toolchains import GO_ARCHIVE, RUSTUP, TOOLCHAINS, TOOLS_VENV, install_step

Argv = list[str]


@dataclass(frozen=True)
class PathQuery:
    dirs: tuple[str, ...]
    name: str
    prefix: bool = False
    any_depth: bool = False

    def regex(self) -> str:
        dirs = "|".join(_segment_regex(d) for d in self.dirs)
        tail = r"[-.0-9A-Za-z]*" if self.prefix else ""
        between = "(/[^/]+)*" if self.any_depth else ""
        return f"({dirs}){between}/{re.escape(self.name)}{tail}$"

    def globs(self) -> list[str]:
        star = "*" if self.prefix else ""
        deeper = [f"/{d}/*/{self.name}{star}" for d in self.dirs] if self.any_depth else []
        return [f"/{d}/{self.name}{star}" for d in self.dirs] + deeper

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
    packages: list[ProposedPackage] = []
    refused: list[ProposedPackage] = []
    special: dict[str, InstallProposal] = {}

    def add(found: list[ProposedPackage], req: Requirement, *names: str) -> None:
        found.extend(ProposedPackage.of(n, req) for n in names if n not in [p.name for p in found])

    pypi: list[ProposedPackage] = []
    for req in requirements:
        info = TOOLCHAINS.get(req.tool)
        if info is None and not adapter.accepts(req.tool):
            add(refused, req, req.tool)
        elif info is None:
            add(packages, req, req.tool)
        elif info.pypi and req.min_version:
            add(packages, req, *adapter.pypi_base)
            add(pypi, req, f"{info.pypi}>={req.min_version}")
        elif info.installer == "package":
            add(packages, req, *info.names(adapter.name))
        elif info.installer == "rustup":
            special["rustup"] = InstallProposal(
                manager="rustup", packages=[ProposedPackage.of("rustup", req)],
                commands=[install_step(RUSTUP, as_root=True, shell="sh")],
            )
        elif info.installer == "go-archive":
            special["go-archive"] = InstallProposal(
                manager="go-archive", packages=[ProposedPackage.of("go", req)],
                commands=[install_step(GO_ARCHIVE, as_root=True, shell="sh")],
            )
        elif info.installer == "npm":
            add(packages, req, *TOOLCHAINS["node"].names(adapter.name))
            npm = special.setdefault("npm", InstallProposal(manager="npm"))
            npm.packages.append(ProposedPackage.of(req.tool, req))
            npm.commands.append(install_step(["npm", "install", "-g", req.tool], as_root=True))

    proposals = []
    if packages:
        names = [p.name for p in packages]
        proposals.append(
            InstallProposal(
                manager=adapter.name,
                packages=packages,
                commands=[install_step(adapter.install(names), as_root=True, shell="sh")],
            )
        )
    if pypi:
        specs = shlex.join(p.name for p in pypi)
        command = f"python3 -m venv {TOOLS_VENV} && {TOOLS_VENV}/bin/pip install {specs}"
        proposals.append(
            InstallProposal(manager="pip", packages=pypi, commands=[install_step(command, as_root=True, shell="sh")])
        )
    if refused:
        proposals.append(InstallProposal(manager="report-only", packages=refused))
    return proposals + list(special.values())
