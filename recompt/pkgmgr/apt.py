import shlex

from recompt.models import InstallProposal, Requirement
from recompt.pkgmgr import linux
from recompt.pkgmgr.linux import Hit, PathQuery, Search

APT_INSTALL = ["apt-get", "install", "-y", "--no-install-recommends"]
PATTERN_FILE = "/tmp/recompt-patterns"


def search_files(queries: list[PathQuery], arch: str) -> list[Search]:
    if not queries:
        return []
    patterns = ["^/" + q.regex() for q in queries]
    script = (
        f"printf '%s\\n' {shlex.join(patterns)} > {PATTERN_FILE} && "
        f"apt-file -a {shlex.quote(arch)} search -x -f {PATTERN_FILE}"
    )
    return [Search(["sh", "-c", script], tuple(queries))]


def parse_files(output: str) -> list[Hit]:
    hits = []
    for line in output.splitlines():
        package, sep, path = line.partition(": ")
        if sep and path.startswith("/"):
            hits.append(Hit(package.strip(), path.strip()))
    return hits


def parse_owner(output: str) -> str | None:
    for line in output.splitlines():
        owners, sep, _ = line.partition(": /")
        if sep and not line.startswith(("diversion by ", "local diversion ")):
            return owners.split(",")[0].strip().split(":")[0]
    return None


ADAPTER = linux.LinuxAdapter(
    name="apt",
    base_setup="apt-get update && apt-get install -y --no-install-recommends ca-certificates git curl build-essential",
    install_argv=APT_INSTALL,
    pypi_base=("python3", "python3-venv"),
    index_update=["sh", "-c", "apt-get install -y --no-install-recommends apt-file && apt-file update"],
    arch_command=["dpkg", "--print-architecture"],
    search_files=search_files,
    parse_files=parse_files,
    search_capability=lambda kind, name, arch: None,
    parse_names=linux.parse_name_lines,
    check_name=lambda package: ["apt-cache", "show", package],
    owner_of=lambda path: ["dpkg-query", "-S", path],
    parse_owner=parse_owner,
    index_note="apt-file index (about 410 MB)",
    version_ops=("=",),
    host_install="sudo apt install",
)


def propose(requirements: list[Requirement]) -> list[InstallProposal]:
    return linux.propose(requirements, ADAPTER)
