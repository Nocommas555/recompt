import re
from pathlib import Path

from recompt.detectors.ci_common import (
    APT_UPDATE,
    MANAGERS,
    install_requirements,
    join_continuations,
    parse_install,
    refused_note,
)
from recompt.detectors.common import root
from recompt.llm.base import DocSection, LLMUnavailable
from recompt.models import DetectContext, Finding, PlanNote, Requirement, Source, Step, WorkingCopy

ROOT_PREFIXES = ("readme", "install", "building")
WANTED = re.compile(
    r"build|install|compil|usage|getting started|quick ?start|dependenc|requirement|prerequisite", re.I
)
ATX = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
MANAGER_ALIASES = {"apt-get": "apt", "yum": "dnf"}
SETEXT = re.compile(r"^(=+|-+)\s*$")
FENCE = re.compile(r"^\s*(```|~~~)")
SEPARATORS = ("&&", "||", ";")
INLINE_CODE = re.compile(r"``(.+?)``|`([^`]+)`")


def _doc_files(base: Path) -> list[Path]:
    files = [p for p in sorted(base.iterdir()) if p.is_file() and p.name.lower().startswith(ROOT_PREFIXES)]
    docs = base / "docs"
    if docs.is_dir():
        files += [p for p in sorted(docs.glob("*.md")) if p.name.lower().startswith("build")]
    return files


def _trim(lines: list[str]) -> str:
    return "\n".join(lines).strip("\n").rstrip()


def _split(text: str) -> list[tuple[str, int, str, str]]:
    lines = text.splitlines()
    headings: list[tuple[int, int, int, str]] = []
    in_fence = False
    for i, line in enumerate(lines):
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        atx = ATX.match(line)
        if atx:
            headings.append((i, i + 1, len(atx.group(1)), atx.group(2)))
        elif i > 0 and SETEXT.match(line) and len(line.strip()) >= 3 and lines[i - 1].strip():
            if headings and headings[-1][0] == i - 1:
                continue
            level = 1 if line.strip().startswith("=") else 2
            headings.append((i - 1, i + 1, level, lines[i - 1].strip()))
    sections = []
    for n, (_, body_start, level, title) in enumerate(headings):
        end = next((h[0] for h in headings[n + 1:] if h[2] <= level), len(lines))
        intro_end = headings[n + 1][0] if n + 1 < len(headings) else len(lines)
        body, intro = (_trim(lines[body_start:e]) for e in (end, intro_end))
        sections.append((title, level, body, intro))
    return sections


def _is_title(n: int, sections: list[tuple[str, int, str, str]]) -> bool:
    level = sections[n][1]
    return (
        n == 0
        and sum(1 for s in sections if s[1] <= level) == 1
        and any(WANTED.search(s[0]) for s in sections[1:])
    )


def select_sections(copy: WorkingCopy) -> list[DocSection]:
    base = root(copy)
    result = []
    for path in _doc_files(base):
        rel = path.relative_to(base).as_posix()
        sections = _split(path.read_text(errors="ignore"))
        selected_level = None
        for n, (title, level, body, intro) in enumerate(sections):
            if selected_level is not None and level > selected_level:
                continue
            selected_level = None
            if not WANTED.search(title):
                continue
            if _is_title(n, sections):
                result.append(DocSection(file=rel, heading=title, text=intro))
                continue
            selected_level = level
            result.append(DocSection(file=rel, heading=title, text=body))
    return result


def _parts(line: str) -> list[tuple[str, str]]:
    parts: list[tuple[str, str]] = []
    separator, current, quote, i = "", "", None, 0
    while i < len(line):
        char = line[i]
        if quote:
            quote = None if char == quote else quote
        elif char in "'\"":
            quote = char
        else:
            found = next((s for s in SEPARATORS if line.startswith(s, i)), None)
            if found:
                parts.append((separator, current.strip()))
                separator, current, i = found, "", i + len(found)
                continue
        current += char
        i += 1
    parts.append((separator, current.strip()))
    return parts


def _join(parts: list[tuple[str, str]]) -> str:
    text = ""
    for separator, part in parts:
        if text:
            text += "; " if separator == ";" else f" {separator} "
        text += part
    return text


def _without_installs(command: str, origin: str) -> tuple[str, list[Requirement], list[str]]:
    kept: list[str] = []
    requirements: list[Requirement] = []
    refused: list[str] = []
    for line in join_continuations(command.splitlines()):
        parts = []
        for separator, part in _parts(line):
            if not part or APT_UPDATE.match(part):
                continue
            parsed = parse_install(part)
            if parsed is None:
                parts.append((separator, part))
                continue
            requirements += install_requirements(parsed, Source.PROSE, origin)
            refused += parsed.refused
        if parts:
            kept.append(_join(parts))
    return "\n".join(kept), requirements, refused


def _code_lines(text: str) -> list[str]:
    block: list[str] = []
    spans: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if FENCE.match(line):
            in_fence = not in_fence
        elif in_fence or line.startswith(("    ", "\t")):
            block.append(line.strip())
        else:
            spans += [m.group(1) or m.group(2) for m in INLINE_CODE.finditer(line)]
    return join_continuations(block) + spans


def _documented_installs(sections: list[DocSection]) -> tuple[list[tuple[str, str, str]], dict[str, list[str]]]:
    found: list[tuple[str, str, str]] = []
    refused: dict[str, list[str]] = {}
    for section in sections:
        for line in _code_lines(section.text):
            for _, part in _parts(line.removeprefix("$ ")):
                parsed = parse_install(part)
                if parsed is None:
                    continue
                refused.setdefault(section.file, []).extend(parsed.refused)
                for name in parsed.packages:
                    if (name, parsed.manager) not in {(n, m) for n, m, _ in found}:
                        found.append((name, parsed.manager, section.file))
    return found, refused


def _documented_managers(sections: list[DocSection]) -> dict[str, set[str]]:
    managers: dict[str, set[str]] = {}
    for section in sections:
        lines = join_continuations(section.text.splitlines()) + _code_lines(section.text)
        for line in lines:
            for _, part in _parts(line.strip().removeprefix("$ ")):
                parsed = parse_install(part)
                for name in parsed.packages if parsed else []:
                    managers.setdefault(name, set()).add(parsed.manager)
    return managers


def _manager(name: str, extracted: str, documented: dict[str, set[str]]) -> str | None:
    extracted = extracted.strip().lower()
    extracted = MANAGER_ALIASES.get(extracted, extracted)
    found = documented.get(name, set())
    if not found:
        return None if extracted in MANAGERS else extracted
    return next(iter(found)) if len(found) == 1 and extracted not in found else extracted


def detect(copy: WorkingCopy, ctx: DetectContext) -> list[Finding]:
    sections = select_sections(copy)
    if not sections:
        return []
    files = sorted({s.file for s in sections})
    finding = Finding(detector="readme")
    if ctx.llm is None:
        finding.notes.append(
            PlanNote(kind="warning", message="No LLM backend is available, so the documents were skipped", sources=files)
        )
        return [finding]
    try:
        plan = ctx.llm.extract_plan(sections, ctx.distro, ctx.pkg_manager)
    except LLMUnavailable as exc:
        finding.notes.append(PlanNote(kind="unavailable", message=f"Documents not read: {exc}", sources=files))
        return [finding]

    def origin(item) -> str:
        return item.file if item.file in files else sections[0].file

    finding.requirements = [
        Requirement(tool=r.tool, min_version=r.min_version, source=Source.PROSE, origin=origin(r))
        for r in plan.requirements
    ]
    installs, refused = _documented_installs(sections)
    documented = _documented_managers(sections)
    finding.requirements += [
        Requirement(tool=p.name, manager=_manager(p.name, p.manager, documented), source=Source.PROSE, origin=origin(p))
        for p in plan.packages
    ]
    tagged = {(r.tool, r.manager) for r in finding.requirements}
    finding.requirements += [
        Requirement(tool=name, manager=manager, source=Source.PROSE, origin=file)
        for name, manager, file in installs
        if (name, manager) not in tagged
    ]
    for s in plan.steps:
        command, step_installs, bad = _without_installs(s.command, origin(s))
        finding.requirements += step_installs
        refused.setdefault(origin(s), []).extend(bad)
        if command:
            finding.steps.append(
                Step(
                    kind=s.kind,
                    command=command,
                    shell=s.shell,
                    cwd=s.cwd,
                    source=Source.PROSE,
                    origin=origin(s),
                    needs_confirm=True,
                )
            )
    finding.notes += [refused_note(names, file) for file, names in refused.items() if names]
    return [finding]
