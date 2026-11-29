import re
from typing import NamedTuple

from recompt.models import PlanNote, Requirement, Source, Step
from recompt.pkgmgr.names import is_safe_name, refused_message

OPTIONS = r"(?:\s+-\S+)*"
INSTALL = re.compile(
    rf"^(?:sudo\s+)?(?:(?P<apt>apt-get|apt){OPTIONS}\s+install|(?P<dnf>dnf|yum){OPTIONS}\s+install"
    rf"|(?P<pacman>pacman){OPTIONS}\s+-S[yud]*"
    r"|(?P<apk>apk)\s+add|(?P<brew>brew)\s+install|(?P<choco>choco)\s+install|(?P<winget>winget)\s+install)"
    r"(?=\s|$)(?P<rest>.*)$"
)
MANAGERS = ("apt", "dnf", "pacman", "apk", "brew", "choco", "winget")
APT_UPDATE = re.compile(rf"^(?:sudo\s+)?(?:apt-get|apt){OPTIONS}\s+update\b")
NOT_FOR_BUILDING = re.compile(
    r"\b(test|tests|check|lint|clippy|fmt|format|coverage|codecov|upload|deploy|publish)\b", re.I
)
SHELL_STOP = {"&&", "||", ";", "|"}


class Install(NamedTuple):
    manager: str
    packages: list[str]
    refused: list[str]


def parse_install(line: str) -> Install | None:
    match = INSTALL.match(line.strip())
    if not match:
        return None
    manager = next(m for m in MANAGERS if match.group(m))
    packages: list[str] = []
    refused: list[str] = []
    for token in match.group("rest").split():
        if token in SHELL_STOP:
            break
        if token.startswith("-") or token == "\\":
            continue
        (packages if is_safe_name(token, versioned=True) else refused).append(token)
    return Install(manager, packages, refused)


def refused_note(refused: list[str], origin: str) -> PlanNote:
    return PlanNote(kind="warning", message=refused_message(refused), sources=[origin])


CMAKE_DEFINE = re.compile(r"(?<![\w-])-D([A-Za-z_]\w*)=([^\s\"')]*)")
MACHINE_SPECIFIC_OPTIONS = {"CMAKE_BUILD_TYPE", "CMAKE_PREFIX_PATH"}


def cmake_options(script: str) -> list[str]:
    if "cmake" not in script.lower():
        return []
    options = []
    for name, value in CMAKE_DEFINE.findall(script):
        if not value or "$" in value or "{" in value or name in MACHINE_SPECIFIC_OPTIONS:
            continue
        option = f"-D{name}={value}"
        if option not in options:
            options.append(option)
    return options


CMAKE_GENERATOR = re.compile(r'(?<!\S)-G\s*(?:"([^"]+)"|(\S+))')
CMAKE_BUILD_DIR = re.compile(r'(?<!\S)-B\s*(?:"([^"]+)"|(\S+))')


def _fixed(match) -> str | None:
    if not match:
        return None
    value = match.group(1) or match.group(2)
    return None if "$" in value or "{" in value else value


def cmake_configure(script: str) -> tuple[str | None, str | None]:
    for line in join_continuations(script.splitlines()):
        if re.search(r"\bcmake\b", line) and re.search(r"(?<!\S)-S(?:\s|$)", line):
            return _fixed(CMAKE_GENERATOR.search(line)), _fixed(CMAKE_BUILD_DIR.search(line))
    return None, None


def join_continuations(lines: list[str]) -> list[str]:
    joined: list[str] = []
    pending = ""
    for raw in lines:
        line = raw.rstrip()
        if line.endswith("\\"):
            pending += line[:-1].strip() + " "
            continue
        joined.append(pending + line.strip() if pending else line)
        pending = ""
    if pending:
        joined.append(pending.strip())
    return joined


def process_script(
    lines: list[str],
    *,
    origin: str,
    shell: str,
    cwd: str,
    source: Source = Source.CI,
) -> tuple[list[Step], list[Requirement], list[PlanNote]]:
    requirements: list[Requirement] = []
    refused: list[str] = []
    kept: list[str] = []
    for raw in join_continuations(lines):
        line = raw.strip()
        if not line or line.startswith("#") or APT_UPDATE.match(line):
            continue
        parsed = parse_install(line)
        if parsed is None:
            kept.append(line)
            continue
        requirements += install_requirements(parsed, source, origin)
        refused += parsed.refused
    steps = []
    if kept:
        steps = [Step(kind="build", command="\n".join(kept), shell=shell, cwd=cwd, source=source, origin=origin)]
    notes = [refused_note(refused, origin)] if refused else []
    return steps, requirements, notes


def install_requirements(parsed: Install, source: Source, origin: str) -> list[Requirement]:
    return [Requirement(tool=p, source=source, origin=origin, manager=parsed.manager) for p in parsed.packages]
