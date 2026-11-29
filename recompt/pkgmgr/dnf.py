from recompt.models import InstallProposal, Requirement
from recompt.pkgmgr import linux
from recompt.pkgmgr.linux import Hit, PathQuery, Search
from recompt.pkgmgr.names import is_safe_name

FILELISTS = "--setopt=optional_metadata_types=filelists"
CAPABILITY = {"pkgconfig": "pkgconfig({})", "cmake-config": "cmake({})"}


def _repoquery(arch: str, *selector: str) -> list[str]:
    return ["dnf", "-q", FILELISTS, "repoquery", "--arch", f"{arch},noarch", "--queryformat", "%{name}\\n", *selector]


def search_files(queries: list[PathQuery], arch: str) -> list[Search]:
    return [Search(_repoquery(arch, "--file", ",".join(q.globs())), (q,)) for q in queries]


def parse_files(output: str) -> list[Hit]:
    return [Hit(name) for name in linux.parse_name_lines(output)]


def search_capability(kind: str, name: str, arch: str) -> list[str] | None:
    template = CAPABILITY.get(kind)
    return _repoquery(arch, "--whatprovides", template.format(name)) if template else None


def parse_owner(output: str) -> str | None:
    names = [n for n in linux.parse_name_lines(output) if is_safe_name(n)]
    return names[0] if names else None


ADAPTER = linux.LinuxAdapter(
    name="dnf",
    base_setup="dnf -y --setopt=install_weak_deps=False install ca-certificates git curl gcc gcc-c++ make",
    install_argv=["dnf", "-y", "--setopt=install_weak_deps=False", "install"],
    pypi_base=("python3",),
    index_update=["dnf", "-q", FILELISTS, "makecache"],
    arch_command=["uname", "-m"],
    search_files=search_files,
    parse_files=parse_files,
    search_capability=search_capability,
    parse_names=linux.parse_name_lines,
    check_name=lambda package: ["dnf", "-q", "info", package],
    owner_of=lambda path: ["rpm", "-qf", "--queryformat", "%{NAME}\\n", path],
    parse_owner=parse_owner,
    index_note="dnf file lists (about 90 to 250 MB)",
    host_install="sudo dnf install",
)


def propose(requirements: list[Requirement]) -> list[InstallProposal]:
    return linux.propose(requirements, ADAPTER)
