from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


class Source(str, Enum):
    BUILD_FILE = "build_file"
    CI = "ci"
    DOCKERFILE = "dockerfile"
    PROSE = "prose"
    CONFIGURE = "configure"


HostOS = Literal["linux", "macos", "windows"]
Shell = Literal["exec", "sh", "bash", "pwsh", "cmd"]
StepKind = Literal["install", "setup", "build", "launch"]
PkgManager = Literal["apt", "dnf", "pacman", "brew", "winget"]
NeedKind = Literal["pkgconfig", "header", "library", "cmake-config", "tool"]


class Requirement(BaseModel):
    tool: str
    min_version: str | None = None
    source: Source
    origin: str = ""
    manager: str | None = None


class SystemNeed(BaseModel):
    kind: NeedKind
    name: str
    path_suffixes: list[str] = Field(default_factory=list)
    required: bool = True
    in_if: bool = False
    guess: bool = False
    source: Source = Source.BUILD_FILE
    origin: str = ""


class ProposedPackage(BaseModel):
    name: str
    source: Source
    origin: str = ""

    @classmethod
    def of(cls, name: str, req: "Requirement") -> "ProposedPackage":
        return cls(name=name, source=req.source, origin=req.origin)


class ResolvedNeed(BaseModel):
    need: SystemNeed
    package: str | None = None
    candidates: list[str] = Field(default_factory=list)
    rule: str = ""


class Step(BaseModel):
    kind: StepKind
    command: list[str] | str
    shell: Shell = "exec"
    cwd: str = "."
    as_root: bool = False
    source: Source
    origin: str = ""


class Target(BaseModel):
    name: str
    expected_path: str | None = None


class PlanNote(BaseModel):
    kind: Literal["conflict", "skipped", "unavailable", "warning", "hint"]
    message: str
    sources: list[str] = Field(default_factory=list)


class Finding(BaseModel):
    detector: str
    ecosystem: str | None = None
    requirements: list[Requirement] = Field(default_factory=list)
    steps: list[Step] = Field(default_factory=list)
    targets: list[Target] = Field(default_factory=list)
    notes: list[PlanNote] = Field(default_factory=list)
    system_needs: list[SystemNeed] = Field(default_factory=list)
    cmake_options: list[str] = Field(default_factory=list)
    cmake_generator: str | None = None
    cmake_build_dir: str | None = None


class WorkingCopy(BaseModel):
    path: str
    in_place: bool
    url: str | None = None
    ref: str | None = None


class DetectContext(BaseModel):
    host_os: HostOS
    llm: Any | None = None
    distro: str = ""
    pkg_manager: PkgManager | None = None


class StepResult(BaseModel):
    step: Step
    exit_code: int
    output_tail: str = ""
    duration_s: float = 0.0


class ExtractedRequirement(BaseModel):
    tool: str
    min_version: str | None = None
    file: str = ""


class ExtractedStep(BaseModel):
    kind: Literal["setup", "build", "launch"]
    command: str
    shell: Literal["sh", "bash", "pwsh", "cmd"] = "sh"
    cwd: str = "."
    file: str = ""


class ExtractedPackage(BaseModel):
    manager: str
    name: str
    file: str = ""


class ExtractedPlan(BaseModel):
    requirements: list[ExtractedRequirement] = Field(default_factory=list)
    packages: list[ExtractedPackage] = Field(default_factory=list)
    steps: list[ExtractedStep] = Field(default_factory=list)


class BuildPlan(BaseModel):
    project_kind: Literal["compiled", "interpreted"]
    steps: list[Step] = Field(default_factory=list)
    requirements: list[Requirement] = Field(default_factory=list)
    targets: list[Target] = Field(default_factory=list)
    notes: list[PlanNote] = Field(default_factory=list)
    system_needs: list[SystemNeed] = Field(default_factory=list)
    fallback_steps: list[Step] = Field(default_factory=list)


class InstallProposal(BaseModel):
    manager: Literal["apt", "dnf", "pacman", "brew", "winget", "rustup", "go-archive", "npm", "pip", "report-only"]
    packages: list[ProposedPackage] = Field(default_factory=list)
    commands: list[Step] = Field(default_factory=list)

    @property
    def names(self) -> list[str]:
        return [p.name for p in self.packages]


class HostLibrary(BaseModel):
    name: str
    package: str | None = None


class RunResult(BaseModel):
    status: Literal[
        "ok",
        "build_failed",
        "invalid_input",
        "deps_missing",
        "no_runnable_output",
        "no_plan",
        "timeout",
        "cancelled",
    ]
    program_path: str | None = None
    launch_command: str | None = None
    configure_rounds: list[list[str]] = Field(default_factory=list)
    build_rounds: list[list[str]] = Field(default_factory=list)
    completed_steps: list[Step] = Field(default_factory=list)
    failed_step: Step | None = None
    error_output: str | None = None
    missing: list[Requirement] = Field(default_factory=list)
    missing_host_libraries: list[HostLibrary] = Field(default_factory=list)
    resolved_needs: list[ResolvedNeed] = Field(default_factory=list)
    fallback_used: bool = False
    primary_failure: StepResult | None = None
    main_rerun: bool = False
    prompts_asked: int = 0
    log_path: str = ""
