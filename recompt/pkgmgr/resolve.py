import re
from typing import Callable

from recompt.models import Requirement, ResolvedNeed, SystemNeed
from recompt.pkgmgr.linux import LinuxAdapter, PathQuery
from recompt.pkgmgr.toolchains import TOOLCHAINS
from recompt.runners.container import INDEX_TIMEOUT

Capture = Callable[..., object]
Hits = dict[str, list[str | None]]

WRAPPERS = {
    "qtchooser": "only chooses which installed Qt version's tools to run; it does not contain the tools",
}
DEV_KINDS = {"pkgconfig", "header", "library", "cmake-config"}
DEV_SUFFIXES = ("-dev", "-devel")
NO_MATCH = 1

PKGCONFIG_DIRS = ("usr/lib*/pkgconfig", "usr/lib/*/pkgconfig", "usr/share/pkgconfig")
LIBRARY_DIRS = ("usr/lib*", "usr/lib/*")
CMAKE_DIRS = ("usr/lib*/cmake/*", "usr/lib/*/cmake/*", "usr/share/cmake/*")
TOOL_DIRS = ("usr/bin", "usr/lib*/*/bin", "usr/lib/*/*/bin")
CMAKE_NAME = re.compile(r"^[A-Z][A-Za-z0-9_]*$")
ANY_DEPTH = "**"
NAME_ONLY_RULES = {"shortest name", "first by name"}


def queries_for(need: SystemNeed) -> list[PathQuery]:
    if need.kind == "pkgconfig":
        names = [need.name, f"lib{need.name}"] if need.guess else [need.name]
        return [PathQuery(PKGCONFIG_DIRS, f"{n}.pc") for n in names]
    if need.kind == "header" and ANY_DEPTH in need.path_suffixes:
        return [PathQuery(("usr/include",), need.name, any_depth=True)]
    if need.kind == "header":
        return [PathQuery(("usr/include", *(f"usr/include/{s}" for s in need.path_suffixes)), need.name)]
    if need.kind == "library":
        return [PathQuery(LIBRARY_DIRS, f"lib{need.name}.so")]
    if need.kind == "cmake-config":
        return [PathQuery(CMAKE_DIRS, f"{need.name}Config.cmake"),
                PathQuery(CMAKE_DIRS, f"{need.name.lower()}-config.cmake")]
    return [PathQuery(TOOL_DIRS, need.name)]


def _version(name: str) -> str | None:
    found = re.search(r"\d+", name)
    return found.group(0) if found else None


def _highest_number(package: str) -> int:
    return max((int(n) for n in re.findall(r"\d+", package)), default=-1)


def _standard(paths: list[str | None], need: SystemNeed) -> bool:
    first = queries_for(need)[0]
    standard = PathQuery(first.dirs[:1], first.name, first.prefix)
    return any(p is not None and standard.matches(p) for p in paths)


def choose(need: SystemNeed, hits: Hits, manager: str) -> tuple[str | None, list[str], str]:
    candidates = list(hits)
    if len(candidates) == 1 and candidates[0] not in WRAPPERS:
        return candidates[0], [], "only candidate"
    rules: list[tuple[str, Callable[[list[str]], list[str]]]] = [
        ("wrapper dropped", lambda c: [p for p in c if p not in WRAPPERS]),
    ]
    if need.kind in DEV_KINDS and manager != "pacman":
        rules.append(("development package", lambda c: [p for p in c if p.endswith(DEV_SUFFIXES)]))
    version = _version(need.name)
    if version:
        number = re.compile(rf"(?<!\d){version}(?!\d)")
        rules.append(("version in name", lambda c: [p for p in c if number.search(p)]))
    rules.append(("standard path", lambda c: [p for p in c if _standard(hits[p], need)]))
    rules.append(("highest number", lambda c: [p for p in c if _highest_number(p) == max(map(_highest_number, c))]))
    rules.append(("shortest name", lambda c: [p for p in c if len(p) == min(map(len, c))]))
    rules.append(("first by name", lambda c: sorted(c)[:1]))

    for rule, narrow in rules:
        narrowed = narrow(candidates)
        if rule == "wrapper dropped" and not narrowed:
            return None, [], rule
        if narrowed:
            candidates = narrowed
        if len(candidates) == 1:
            picked = candidates[0]
            return picked, [p for p in hits if p != picked and p not in WRAPPERS], rule
    raise AssertionError("the last rule always leaves one candidate")


def split_unknown(requirements: list[Requirement]) -> tuple[list[Requirement], list[SystemNeed]]:
    kept, needs = [], []
    for req in requirements:
        if req.manager is not None or req.tool in TOOLCHAINS:
            kept.append(req)
            continue
        kind = "cmake-config" if CMAKE_NAME.match(req.tool) else "tool"
        needs.append(SystemNeed(kind=kind, name=req.tool, source=req.source, origin=req.origin))
    return kept, needs


def check_names(names: list[str], capture: Capture, adapter: LinuxAdapter) -> tuple[list[str], list[str]]:
    known, unknown = [], []
    for name in dict.fromkeys(names):
        found = capture(adapter.check_name(name), root=True)
        (known if found.returncode == 0 else unknown).append(name)
    return known, unknown


def _architecture(capture: Capture, adapter: LinuxAdapter) -> str:
    if adapter.arch_command is None:
        return "x86_64"
    return capture(adapter.arch_command).stdout.strip() or "x86_64"


def _failed(done) -> bool:
    return done.returncode != 0 and not (done.returncode == NO_MATCH and not done.stdout.strip())


def _add(hits: dict[int, Hits], index: int, package: str, path: str | None) -> None:
    paths = hits.setdefault(index, {}).setdefault(package, [])
    if path not in paths:
        paths.append(path)


def _search(needs: list[SystemNeed], capture: Capture, adapter: LinuxAdapter, arch: str,
            warnings: list[str]) -> dict[int, Hits]:
    hits: dict[int, Hits] = {}
    pending = []
    for i, need in enumerate(needs):
        argv = adapter.search_capability(need.kind, need.name, arch)
        if argv is not None:
            done = capture(argv, root=True)
            if _failed(done):
                warnings.append(f"Package search failed for {need.name}: {done.stderr.strip()}")
            for package in adapter.parse_names(done.stdout):
                _add(hits, i, package, None)
        if i not in hits:
            pending.append(i)

    owners: dict[PathQuery, list[int]] = {}
    for i in pending:
        for query in queries_for(needs[i]):
            owners.setdefault(query, []).append(i)
    for search in adapter.search_files(list(owners), arch):
        done = capture(search.argv, root=True)
        if _failed(done):
            warnings.append(f"Package file search failed: {done.stderr.strip()}")
            continue
        for hit in adapter.parse_files(done.stdout):
            for query in search.queries:
                if hit.path is None or query.matches(hit.path):
                    for i in owners[query]:
                        _add(hits, i, hit.package, hit.path)
    return hits


def resolve_needs(needs: list[SystemNeed], capture: Capture, adapter: LinuxAdapter) -> tuple[list[ResolvedNeed], list[str]]:
    required = [n for n in needs if n.required]
    resolved = {id(n): ResolvedNeed(need=n, rule="optional, not searched") for n in needs if not n.required}
    warnings: list[str] = []
    if required:
        index = capture(adapter.index_update, root=True, timeout=INDEX_TIMEOUT, notice=adapter.index_notice())
        if index.returncode != 0:
            warnings.append(f"Cannot download the package index, so system needs stay unresolved: "
                            f"{index.stderr.strip()}")
            resolved |= {id(n): ResolvedNeed(need=n, rule="index unavailable") for n in required}
        else:
            hits = _search(required, capture, adapter, _architecture(capture, adapter), warnings)
            for i, need in enumerate(required):
                if not hits.get(i):
                    resolved[id(need)] = ResolvedNeed(need=need, rule="not found")
                    continue
                package, others, rule = choose(need, hits[i], adapter.name)
                resolved[id(need)] = ResolvedNeed(need=need, package=package, candidates=others,
                                                  rule=rule if package else "not found")
            missing = [n.name for n in required if resolved[id(n)].package is None]
            if missing:
                warnings.append("No package found for these build needs; the configure step may fail: "
                                + ", ".join(missing))
    return [resolved[id(n)] for n in needs], warnings
