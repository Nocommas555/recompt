import os
import re
from pathlib import Path

from recompt.pkgmgr.resolve import ANY_DEPTH
from recompt.detectors.system_needs import (
    BUILTIN_MODULES,
    TOOL_MODULES,
    VENDORED,
    find_package_needs,
    pkg_prefix_needs,
)
from recompt.models import Source, SystemNeed

ORIGIN = "configure output"
TOOL_PROGRAMS = {
    "pkgconfig": "pkg-config", "git": "git", "doxygen": "doxygen", "perl": "perl", "gettext": "msgfmt",
    "python": "python3", "python3": "python3", "pythoninterp": "python3",
}
# A line starting with "-- " is a CMake status message: CMake prints optional misses that way, and
# required ones as "CMake Error" text (indented "Could NOT find", "required packages were not found").
CMAKE_NOT_FOUND = re.compile(r"^(?!--)\s*Could NOT find (\w+)(?: \(missing: ([^)]*)\))?", re.M)
CMAKE_NO_CONFIG = re.compile(r'Could not find a package configuration file provided by "([^"]+)"')
PKGCONFIG_MISSING = re.compile(r"^(?!--).*?(?:Package '([^']+)', required by '[^']*', not found|No package '([^']+)' found)",
                               re.M)
CMAKE_PKG_REQUIRED = re.compile(r"The following required packages were not found:\n\s*\n((?:[ \t]+- .+\n?)+)")
CMAKE_PKG_ITEM = re.compile(r"^[ \t]+- ([^\s<>=!]+)", re.M)
MESON_MISSING = re.compile(r'Dependency "([^"]+)" not found')
PKGCONFIG_STATUS_MISSING = re.compile(r"^-- Could NOT find PkgConfig\b", re.M)
PKGCONFIG_TARGET_MISSING = re.compile(r"links to:\s+PkgConfig::(\w+)\s+but the target was not found")
FAILED_CHECK = re.compile(r"^checking .*\.\.\. no$")
HEADER_MISSING = re.compile(r"^checking for ([\w./+-]+\.h(?:pp)?)\.\.\. no$")
CONFIGURE_ERROR = re.compile(r"^configure: error:(.*)")
PYTHON_MODULES = {"python", "python3"}
PYTHON_DEVELOPMENT = re.compile(r"\bDevelopment\b|_INCLUDE_DIRS?\b|_LIBRAR(?:Y|IES)\b")


COMPILE_MISSING = re.compile(r"fatal error: (?:'([^']+)' file not found|(\S+): No such file or directory)")
BUILD_ORIGIN = "build output"


def missing_headers(output: str) -> list[str]:
    """Headers a compiler could not open, in order, once each; absolute and `..` paths are left out."""
    paths = [m.group(1) or m.group(2) for m in COMPILE_MISSING.finditer(output)]
    return [p for p in dict.fromkeys(paths) if not p.startswith("/") and ".." not in Path(p).parts]


def _project_files(base: Path) -> list[str]:
    files = []
    for folder, dirs, names in os.walk(base):
        dirs[:] = [d for d in dirs if d != ".git" and d.lower() not in VENDORED]
        rel = Path(folder).relative_to(base).as_posix()
        files += [f"/{rel}/{n}" if rel != "." else f"/{n}" for n in names]
    return files


def build_header_needs(paths: list[str], base: Path) -> list[SystemNeed]:
    """Required header needs for compiler misses the working copy (and its build folder) cannot provide."""
    files = _project_files(base) if paths else []
    return [SystemNeed(kind="header", name=p, path_suffixes=[ANY_DEPTH], source=Source.CONFIGURE, origin=BUILD_ORIGIN)
            for p in paths if not any(f.endswith("/" + p) for f in files)]


def _need(kind: str, name: str, guess: bool = False) -> SystemNeed:
    return SystemNeed(kind=kind, name=name, guess=guess, source=Source.CONFIGURE, origin=ORIGIN)


def _cmake_not_found(name: str, missing: str, base: Path) -> list[SystemNeed]:
    if name.lower() in TOOL_MODULES:
        program = TOOL_PROGRAMS.get(name.lower())
        needs = [_need("tool", program)] if program else []
        if name.lower() in PYTHON_MODULES and PYTHON_DEVELOPMENT.search(missing):
            needs.append(_need("pkgconfig", "python3"))
        return needs
    needs, own = find_package_needs(base, [name, "REQUIRED"], ORIGIN)
    needs = [n.model_copy(update={"source": Source.CONFIGURE, "origin": ORIGIN, "required": True}) for n in needs]
    if own or name.lower() in BUILTIN_MODULES:
        return needs
    return needs + [_need("pkgconfig", name.lower(), guess=True)]


CMAKE_MESSAGE = re.compile(r"^CMake (Error|Warning|Deprecation Warning)\b", re.M)


def _in_cmake_error(output: str, at: int) -> bool:
    """CMake prints an optional config-mode miss under `CMake Warning`, a required one under `CMake Error`."""
    heading = None
    for heading in CMAKE_MESSAGE.finditer(output, 0, at):
        pass
    return heading is None or heading.group(1) == "Error"


def _headers(lines: list[str]) -> list[SystemNeed]:
    """A failed header check is a need when it is the last failed check before `configure: error:`,
    or when the error text names the header; earlier failed checks are usually optional."""
    lines = [line.strip() for line in lines]
    error = next((i for i, line in enumerate(lines) if CONFIGURE_ERROR.match(line)), None)
    if error is None:
        return []
    message = CONFIGURE_ERROR.match(lines[error]).group(1).lower()
    failed = [i for i in range(error) if FAILED_CHECK.match(lines[i])]
    needs = []
    for i in range(error):
        match = HEADER_MISSING.match(lines[i])
        if not match:
            continue
        stem = match.group(1).rsplit("/", 1)[-1].split(".", 1)[0].lower()
        if i == failed[-1] or re.search(rf"\b{re.escape(stem)}\b", message):
            needs.append(_need("header", match.group(1)))
    return needs


PROBE_ORIGIN = "CMake probe"
PROBE_DIR = "/tmp/recompt-probe"
PROBE_FILE = "/opt/recompt/probe.cmake"
PROBE_MIN_VERSION = (3, 24)
CMAKE_VERSION = re.compile(r"cmake version (\d+)\.(\d+)")
PROBE_CMAKE = f"""cmake_minimum_required(VERSION 3.24)
macro(recompt_probe method name)
  set(_recompt_args ${{ARGN}})
  list(REMOVE_ITEM _recompt_args REQUIRED QUIET)
  find_package(${{name}} ${{_recompt_args}} QUIET BYPASS_PROVIDER)
  if(NOT ${{name}}_FOUND)
    file(APPEND "{PROBE_DIR}/find_package.txt" "${{name}};${{ARGN}}\\n")
    set(_recompt_given ${{ARGN}})
    list(FIND _recompt_given REQUIRED _recompt_at)
    if(NOT _recompt_at EQUAL -1)
      set(${{name}}_FOUND TRUE)
    endif()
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
        needs += _cmake_not_found(match.group(1), match.group(2) or "", base)
    needs += [_need("cmake-config", m.group(1)) for m in CMAKE_NO_CONFIG.finditer(output)
              if _in_cmake_error(output, m.start())]
    for block in CMAKE_PKG_REQUIRED.finditer(output):
        needs += [_need("pkgconfig", m.group(1)) for m in CMAKE_PKG_ITEM.finditer(block.group(1))]
    needs += [_need("pkgconfig", m.group(1) or m.group(2)) for m in PKGCONFIG_MISSING.finditer(output)]
    needs += [_need("pkgconfig", m.group(1)) for m in MESON_MISSING.finditer(output)]
    needs += _headers(output.splitlines())
    for match in PKGCONFIG_TARGET_MISSING.finditer(output):
        needs += [n.model_copy(update={"source": Source.CONFIGURE, "origin": ORIGIN})
                  for n in pkg_prefix_needs(base, match.group(1))]
    if needs and PKGCONFIG_STATUS_MISSING.search(output):
        needs.append(_need("tool", "pkg-config"))
    unique: dict[tuple[str, str], SystemNeed] = {}
    for need in needs:
        unique.setdefault((need.kind, need.name), need)
    return list(unique.values())
