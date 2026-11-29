import re

from recompt.models import InstallProposal, Requirement
from recompt.pkgmgr import linux
from recompt.pkgmgr.linux import Hit, PathQuery, Search

OWNED = re.compile(r"^(?P<path>\S+) is owned by (?:[^/\s]+/)?(?P<pkg>\S+) \S+")
HEADER = re.compile(r"^(?:[^/\s]+/)(?P<pkg>\S+) \S+")


def search_files(queries: list[PathQuery], arch: str) -> list[Search]:
    return [Search(["pacman", "-F", "-x", "^" + q.regex()], (q,)) for q in queries]


def _absolute(path: str) -> str:
    return path if path.startswith("/") else "/" + path


def parse_files(output: str) -> list[Hit]:
    hits: list[Hit] = []
    current: str | None = None
    for line in output.splitlines():
        if line.startswith((" ", "\t")):
            if current and line.strip():
                hits.append(Hit(current, _absolute(line.strip())))
            continue
        owned = OWNED.match(line)
        if owned:
            hits.append(Hit(owned["pkg"], _absolute(owned["path"])))
            current = None
            continue
        header = HEADER.match(line)
        current = header["pkg"] if header else None
    return hits


def parse_owner(output: str) -> str | None:
    names = [n for n in linux.parse_name_lines(output) if not n.startswith(("warning:", "error:"))]
    return names[0] if names else None


ADAPTER = linux.LinuxAdapter(
    name="pacman",
    base_setup="pacman -Syu --noconfirm --needed base-devel git curl",
    install_argv=["pacman", "-S", "--noconfirm", "--needed"],
    pypi_base=("python",),
    index_update=["pacman", "-Fy", "--noconfirm"],
    arch_command=None,
    search_files=search_files,
    parse_files=parse_files,
    search_capability=lambda kind, name, arch: None,
    parse_names=linux.parse_name_lines,
    check_name=lambda package: ["pacman", "-Si", package],
    owner_of=lambda path: ["pacman", "-Qoq", path],
    parse_owner=parse_owner,
    index_note="pacman file database (about 50 MB)",
    host_install="sudo pacman -S",
)


def propose(requirements: list[Requirement]) -> list[InstallProposal]:
    return linux.propose(requirements, ADAPTER)
