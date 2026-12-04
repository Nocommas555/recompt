import re
from pathlib import Path

from recompt.detectors.system_needs import BUILTIN_MODULES, TOOL_MODULES, find_package_needs
from recompt.models import Source, SystemNeed

ORIGIN = "configure output"
TOOL_PROGRAMS = {
    "pkgconfig": "pkg-config", "git": "git", "doxygen": "doxygen", "perl": "perl", "gettext": "msgfmt",
    "python": "python3", "python3": "python3", "pythoninterp": "python3",
}
CMAKE_NOT_FOUND = re.compile(r"Could NOT find (\w+)")
CMAKE_NO_CONFIG = re.compile(r'Could not find a package configuration file provided by "([^"]+)"')
PKGCONFIG_MISSING = re.compile(r"Package '([^']+)', required by '[^']*', not found|No package '([^']+)' found")
MESON_MISSING = re.compile(r'Dependency "([^"]+)" not found')
HEADER_MISSING = re.compile(r"^checking for ([\w./+-]+\.h(?:pp)?)\.\.\. no$")
CONFIGURE_ERROR = re.compile(r"^configure: error:")


def _need(kind: str, name: str, guess: bool = False) -> SystemNeed:
    return SystemNeed(kind=kind, name=name, guess=guess, source=Source.CONFIGURE, origin=ORIGIN)


def _cmake_not_found(name: str, base: Path) -> list[SystemNeed]:
    if name.lower() in TOOL_MODULES:
        program = TOOL_PROGRAMS.get(name.lower())
        return [_need("tool", program)] if program else []
    needs, own = find_package_needs(base, [name, "REQUIRED"], ORIGIN)
    needs = [n.model_copy(update={"source": Source.CONFIGURE, "origin": ORIGIN, "required": True}) for n in needs]
    if own or name.lower() in BUILTIN_MODULES:
        return needs
    return needs + [_need("pkgconfig", name.lower(), guess=True)]


def _headers(lines: list[str]) -> list[SystemNeed]:
    needs = []
    for i, line in enumerate(lines):
        match = HEADER_MISSING.match(line.strip())
        if match and any(CONFIGURE_ERROR.match(later.strip()) for later in lines[i + 1:]):
            needs.append(_need("header", match.group(1)))
    return needs


PROBE_ORIGIN = "CMake probe"
PROBE_DIR = "/tmp/recompt-probe"
PROBE_FILE = "/opt/recompt/probe.cmake"
PROBE_MIN_VERSION = (3, 24)
CMAKE_VERSION = re.compile(r"cmake version (\d+)\.(\d+)")
PROBE_CMAKE = f"""cmake_minimum_required(VERSION 3.24)
macro(recompt_probe method name)
  file(APPEND "{PROBE_DIR}/find_package.txt" "${{name}};${{ARGN}}\\n")
  set(_recompt_args ${{ARGN}})
  list(REMOVE_ITEM _recompt_args REQUIRED QUIET)
  find_package(${{name}} ${{_recompt_args}} QUIET BYPASS_PROVIDER)
  if(NOT ${{name}}_FOUND)
    set(${{name}}_FOUND TRUE)
  endif()
endmacro()
cmake_language(SET_DEPENDENCY_PROVIDER recompt_probe SUPPORTED_METHODS FIND_PACKAGE)
"""


def probe_supported(version_output: str) -> bool:
    match = CMAKE_VERSION.search(version_output)
    return bool(match) and (int(match.group(1)), int(match.group(2))) >= PROBE_MIN_VERSION


def probe_command(argv: list[str]) -> list[str]:
    command = list(argv)
    if "-B" in command and command.index("-B") + 1 < len(command):
        command[command.index("-B") + 1] = PROBE_DIR
    else:
        command[3:3] = ["-B", PROBE_DIR]
    return command + [f"-DCMAKE_PROJECT_TOP_LEVEL_INCLUDES={PROBE_FILE}"]


def probe_needs(recorded: str, base: Path) -> list[SystemNeed]:
    needs: list[SystemNeed] = []
    for line in recorded.splitlines():
        args = [a for a in line.split(";") if a]
        if not args:
            continue
        found, _ = find_package_needs(base, args, PROBE_ORIGIN)
        needs += [n.model_copy(update={"source": Source.CONFIGURE, "origin": PROBE_ORIGIN}) for n in found]
    unique: dict[tuple[str, str], SystemNeed] = {}
    for need in needs:
        unique.setdefault((need.kind, need.name), need)
    return list(unique.values())


def parse(output: str, base: Path) -> list[SystemNeed]:
    needs: list[SystemNeed] = []
    for match in CMAKE_NOT_FOUND.finditer(output):
        needs += _cmake_not_found(match.group(1), base)
    needs += [_need("cmake-config", m.group(1)) for m in CMAKE_NO_CONFIG.finditer(output)]
    needs += [_need("pkgconfig", m.group(1) or m.group(2)) for m in PKGCONFIG_MISSING.finditer(output)]
    needs += [_need("pkgconfig", m.group(1)) for m in MESON_MISSING.finditer(output)]
    needs += _headers(output.splitlines())
    unique: dict[tuple[str, str], SystemNeed] = {}
    for need in needs:
        unique.setdefault((need.kind, need.name), need)
    return list(unique.values())
