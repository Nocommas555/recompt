import re
from dataclasses import dataclass, field
from pathlib import Path

from recompt.models import NeedKind, PlanNote, SystemNeed

VENDORED = {"externals", "external", "extern", "third_party", "thirdparty", "vendor", "3rdparty"}
MODULE_DIRS = ("cmake", "CMake")
OTHER_PLATFORMS = {"WIN32", "APPLE", "MSVC", "ANDROID", "IOS", "EMSCRIPTEN"}
PLATFORM_WORDS = OTHER_PLATFORMS | {"UNIX", "LINUX"}
TEST_WORD = re.compile(r"(?:^|_)TEST(?:S|ING)?(?:_|$)")
BRACKET_COMMENT = re.compile(r"#\[(=*)\[.*?\]\1\]", re.S)
TOOL_MODULES = {
    "threads", "pkgconfig", "openmp", "git", "python", "python3", "pythoninterp", "doxygen", "perl", "gettext",
}
BUILTIN_MODULES = {
    "alsa", "bzip2", "curl", "curses", "expat", "fontconfig", "freetype", "gif", "glew", "gtk2", "iconv", "icu",
    "intl", "jpeg", "liblzma", "libxml2", "libxslt", "openal", "opengl", "openssl", "png", "sdl", "sqlite3",
    "tiff", "vulkan", "x11", "zlib",
}
MESON_BUILTIN = {"threads", "dl", "m", "openmp", "boost", "python3"}
PKG_FLAGS = {"REQUIRED", "QUIET", "NO_CMAKE_PATH", "NO_CMAKE_ENVIRONMENT_PATH", "IMPORTED_TARGET", "GLOBAL"}
FIND_KEYWORDS = {
    "NAMES", "HINTS", "PATHS", "PATH_SUFFIXES", "DOC", "REQUIRED", "NO_DEFAULT_PATH", "NO_CACHE", "ENV",
    "NO_PACKAGE_ROOT_PATH", "NO_CMAKE_PATH", "NO_CMAKE_ENVIRONMENT_PATH", "NO_SYSTEM_ENVIRONMENT_PATH",
    "NO_CMAKE_SYSTEM_PATH", "CMAKE_FIND_ROOT_PATH_BOTH", "ONLY_CMAKE_FIND_ROOT_PATH", "NO_CMAKE_FIND_ROOT_PATH",
    "NAMES_PER_DIR", "VALIDATOR", "REGISTRY_VIEW",
}
PACKAGE_KEYWORDS = {
    "EXACT", "QUIET", "MODULE", "CONFIG", "NO_MODULE", "GLOBAL", "NO_POLICY_SCOPE", "BYPASS_PROVIDER",
    "HINTS", "PATHS", "PATH_SUFFIXES", "CONFIGS", "NAMES", "COMPONENTS", "OPTIONAL_COMPONENTS", "REQUIRED",
}
COMMAND = re.compile(r"\b([A-Za-z_]\w*)\s*\(")
MESON_DEPENDENCY = re.compile(r"\bdependency\s*\(\s*'([^']+)'")
MESON_SUBDIR = re.compile(r"\bsubdir\s*\(\s*'([^']+)'\s*\)")


@dataclass
class Call:
    name: str
    args: list[str]
    in_if: bool
    demoted: bool


@dataclass
class Context:
    base: Path
    skipped: set[Path]
    needs: list[SystemNeed]
    unresolved: list[str]
    pkg_calls: list[tuple[Call, str]] = field(default_factory=list)


def _strip_comments(text: str) -> str:
    text = BRACKET_COMMENT.sub(" ", text)
    lines = []
    for line in text.splitlines():
        quoted = False
        for i, char in enumerate(line):
            if char == '"':
                quoted = not quoted
            elif char == "#" and not quoted:
                line = line[:i]
                break
        lines.append(line)
    return "\n".join(lines)


def _raw_calls(text: str) -> list[tuple[str, str]]:
    text = _strip_comments(text)
    calls = []
    pos = 0
    while match := COMMAND.search(text, pos):
        depth, end, quoted = 1, match.end(), False
        while end < len(text) and depth:
            char = text[end]
            if char == '"' and text[end - 1] != "\\":
                quoted = not quoted
            elif not quoted:
                depth += {"(": 1, ")": -1}.get(char, 0)
            end += 1
        calls.append((match.group(1).lower(), text[match.end():end - 1]))
        pos = end
    return calls


def _demotes(condition: list[str]) -> bool:
    for i, word in enumerate(condition):
        negated = i > 0 and condition[i - 1].upper() == "NOT"
        if not negated and (word.upper() in OTHER_PLATFORMS or TEST_WORD.search(word.upper())):
            return True
    return False


def _selects_this_platform(condition: list[str]) -> bool:
    words = [w.upper() for w in condition]
    return (
        bool(words)
        and all(w in PLATFORM_WORDS or w in ("NOT", "AND") for w in words)
        and any(w in PLATFORM_WORDS for w in words)
        and not _demotes(condition)
    )


@dataclass
class Branch:
    demoted: bool
    platform_taken: bool


def cmake_calls(text: str, *, in_if: bool = False, demoted: bool = False) -> list[Call]:
    stack: list[Branch] = []
    calls = []
    for name, body in _raw_calls(text):
        args = [a.strip('"') for a in body.split()]
        if name == "if":
            stack.append(Branch(_demotes(args), _selects_this_platform(args)))
        elif name == "elseif" and stack:
            taken = stack[-1].platform_taken
            stack[-1] = Branch(taken or _demotes(args), taken or _selects_this_platform(args))
        elif name == "else" and stack:
            stack[-1] = Branch(stack[-1].platform_taken, stack[-1].platform_taken)
        elif name == "endif" and stack:
            stack.pop()
        else:
            calls.append(Call(name, args, in_if or bool(stack), demoted or any(b.demoted for b in stack)))
    return calls


def _need(kind: NeedKind, name: str, call: Call, required: bool, origin: str, **extra) -> SystemNeed:
    return SystemNeed(kind=kind, name=name, required=required and not call.demoted, in_if=call.in_if,
                      origin=origin, **extra)


def _values_after(args: list[str], keyword: str, stop: set[str]) -> list[str]:
    if keyword not in args:
        return []
    values = []
    for arg in args[args.index(keyword) + 1:]:
        if arg in stop:
            break
        values.append(arg)
    return values


def _pkg_modules(call: Call, required: bool, origin: str) -> list[SystemNeed]:
    required = required or "REQUIRED" in call.args
    modules = [a for a in call.args[1:] if a not in PKG_FLAGS]
    return [_need("pkgconfig", re.split(r"[<>=]", m)[0], call, required, origin) for m in modules if "$" not in m]


def _first_name(args: list[str]) -> str | None:
    names = _values_after(args, "NAMES", FIND_KEYWORDS) if "NAMES" in args else args[1:2]
    names = [n for n in names if "$" not in n and n not in FIND_KEYWORDS]
    return names[0] if names else None


def _find_module(ctx: Context, call: Call, path: Path, required: bool) -> None:
    origin = path.relative_to(ctx.base).as_posix()
    for inner in cmake_calls(path.read_text(errors="ignore"), in_if=call.in_if, demoted=call.demoted):
        if inner.name in ("pkg_check_modules", "pkg_search_module"):
            ctx.needs += _pkg_modules(inner, required, origin)
            ctx.pkg_calls.append((inner, origin))
        elif inner.name == "find_path" and (name := _first_name(inner.args)):
            suffixes = _values_after(inner.args, "PATH_SUFFIXES", FIND_KEYWORDS)
            ctx.needs.append(_need("header", name, inner, required, origin, path_suffixes=suffixes))
        elif inner.name == "find_library" and (name := _first_name(inner.args)):
            ctx.needs.append(_need("library", name, inner, required, origin))


def _own_module(ctx: Context, name: str) -> Path | None:
    for folder in MODULE_DIRS:
        path = ctx.base / folder / f"Find{name}.cmake"
        if path.is_file():
            return path
    return None


def _find_package(ctx: Context, call: Call, origin: str) -> None:
    name, args = call.args[0] if call.args else "", call.args[1:]
    if not name or "$" in name or "NAMES" in args:
        ctx.unresolved.append(name + (" (NAMES " + " ".join(_values_after(args, "NAMES", PACKAGE_KEYWORDS)) + ")"
                                      if "NAMES" in args else ""))
        return
    required = "REQUIRED" in args
    module = _own_module(ctx, name)
    if module is not None:
        _find_module(ctx, call, module, required)
        return
    if name.lower() in TOOL_MODULES:
        return
    if name.lower() in BUILTIN_MODULES:
        ctx.needs.append(_need("pkgconfig", name.lower(), call, required, origin, guess=True))
        return
    ctx.needs.append(_need("cmake-config", name, call, required, origin))
    components = _values_after(args, "COMPONENTS", PACKAGE_KEYWORDS) + _values_after(args, "REQUIRED", PACKAGE_KEYWORDS)
    optional = _values_after(args, "OPTIONAL_COMPONENTS", PACKAGE_KEYWORDS)
    for comps, comp_required in ((components, required), (optional, False)):
        for comp in dict.fromkeys(c for c in comps if not c[0].isdigit()):
            if "$" in comp:
                ctx.unresolved.append(f"{name} {comp}")
            else:
                ctx.needs.append(_need("cmake-config", name + comp, call, comp_required, origin))


def find_package_needs(base: Path, args: list[str], origin: str) -> tuple[list[SystemNeed], bool]:
    """Needs for one find_package(<args>) call; the flag says whether the project's own Find module was used."""
    ctx = Context(base=base, skipped=set(), needs=[], unresolved=[])
    _find_package(ctx, Call(name="find_package", args=args, in_if=False, demoted=False), origin)
    own = bool(args) and _own_module(ctx, args[0]) is not None
    return ctx.needs, own


def _readable(ctx: Context, folder: Path) -> bool:
    resolved, base = folder.resolve(), ctx.base.resolve()
    if not folder.is_dir() or resolved in ctx.skipped or not resolved.is_relative_to(base):
        return False
    parts = resolved.relative_to(base).parts
    return not any(p.lower() in VENDORED for p in parts)


def _cmake_file(ctx: Context, folder: Path, seen: set[Path]) -> None:
    path = folder / "CMakeLists.txt"
    if not path.is_file() or path in seen:
        return
    seen.add(path)
    origin = path.relative_to(ctx.base).as_posix()
    for call in cmake_calls(path.read_text(errors="ignore")):
        if call.name in ("pkg_check_modules", "pkg_search_module"):
            ctx.needs += _pkg_modules(call, False, origin)
            ctx.pkg_calls.append((call, origin))
        elif call.name == "find_package":
            _find_package(ctx, call, origin)
        elif call.name == "add_subdirectory" and call.args and "$" not in call.args[0]:
            sub = folder / call.args[0]
            if _readable(ctx, sub):
                _cmake_file(ctx, sub, seen)


def _meson_file(ctx: Context, folder: Path, seen: set[Path]) -> None:
    path = folder / "meson.build"
    if not path.is_file() or path in seen:
        return
    seen.add(path)
    origin = path.relative_to(ctx.base).as_posix()
    text = _strip_comments(path.read_text(errors="ignore"))
    for name, body in _raw_calls(text):
        if name != "dependency":
            continue
        match = MESON_DEPENDENCY.match(f"dependency({body})")
        if not match or match.group(1) in MESON_BUILTIN:
            continue
        setting = re.search(r"\brequired\s*:\s*([^,]+)", body)
        required = setting is None or setting.group(1).strip() == "true"
        ctx.needs.append(SystemNeed(kind="pkgconfig", name=match.group(1), required=required, origin=origin))
    for sub in MESON_SUBDIR.findall(text):
        if _readable(ctx, folder / sub):
            _meson_file(ctx, folder / sub, seen)


def _submodules(base: Path) -> set[Path]:
    gitmodules = base / ".gitmodules"
    if not gitmodules.is_file():
        return set()
    paths = re.findall(r"^\s*path\s*=\s*(.+?)\s*$", gitmodules.read_text(errors="ignore"), re.M)
    return {(base / p).resolve() for p in paths}


def merge(needs: list[SystemNeed]) -> list[SystemNeed]:
    merged: dict[tuple[str, str], SystemNeed] = {}
    for need in needs:
        key = (need.kind, need.name)
        kept = merged.get(key)
        if kept is None:
            merged[key] = need
        elif need.required and not kept.required:
            merged[key] = kept.model_copy(update={"required": True})
    return list(merged.values())


def pkg_prefix_needs(base: Path, prefix: str) -> list[SystemNeed]:
    """Required needs for the modules of the project's pkg_check_modules/pkg_search_module calls with this prefix."""
    ctx = Context(base, _submodules(base), [], [])
    _cmake_file(ctx, base, set())
    return merge([n for call, origin in ctx.pkg_calls if call.args and call.args[0] == prefix
                  for n in _pkg_modules(call, True, origin)])


def with_pkg_config_program(needs: list[SystemNeed]) -> list[SystemNeed]:
    """A `.pc` lookup from pkg_check_modules, Meson or a configure error runs the pkg-config program;
    guessed `.pc` files of CMake's built-in Find modules do not."""
    modules = [n for n in needs if n.kind == "pkgconfig" and not n.guess]
    if not modules:
        return needs
    program = SystemNeed(kind="tool", name="pkg-config", source=modules[0].source, origin=modules[0].origin)
    return merge(needs + [program])


def extract(base: Path, build_file: str) -> tuple[list[SystemNeed], list[PlanNote]]:
    ctx = Context(base, _submodules(base), [], [])
    if build_file == "CMakeLists.txt":
        _cmake_file(ctx, base, set())
    elif build_file == "meson.build":
        _meson_file(ctx, base, set())
    notes = []
    if ctx.unresolved:
        notes.append(PlanNote(
            kind="warning",
            message="Cannot read these find_package names without running CMake: " + ", ".join(ctx.unresolved),
            sources=[build_file],
        ))
    return merge(ctx.needs), notes
