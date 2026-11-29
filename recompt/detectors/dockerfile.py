import re

from recompt.detectors.ci_common import install_requirements, parse_install, refused_note
from recompt.detectors.common import root
from recompt.models import DetectContext, Finding, PlanNote, Source, WorkingCopy

ORIGIN = "Dockerfile"


def _instructions(text: str) -> list[str]:
    joined = re.sub(r"\\\s*\n", " ", text)
    return [line.strip() for line in joined.splitlines() if line.strip() and not line.strip().startswith("#")]


def detect(copy: WorkingCopy, ctx: DetectContext) -> list[Finding]:
    path = root(copy) / ORIGIN
    if not path.exists():
        return []
    finding = Finding(detector="dockerfile")
    refused: list[str] = []
    for line in _instructions(path.read_text()):
        keyword, _, body = line.partition(" ")
        keyword = keyword.upper()
        if keyword == "RUN":
            for piece in re.split(r"&&|;", body):
                parsed = parse_install(piece)
                if parsed:
                    finding.requirements += install_requirements(parsed, Source.DOCKERFILE, ORIGIN)
                    refused += parsed.refused
        elif keyword == "EXPOSE":
            finding.notes.append(
                PlanNote(
                    kind="warning",
                    message=f"Dockerfile exposes port(s) {body.strip()}; recompt does not map ports",
                    sources=[ORIGIN],
                )
            )
    if refused:
        finding.notes.append(refused_note(refused, ORIGIN))
    return [finding]
