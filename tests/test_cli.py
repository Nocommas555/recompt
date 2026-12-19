import io
import tempfile
from pathlib import Path

import pytest

from recompt import errors
from recompt.cli import TerminalUI, main, parse_args
from recompt.models import BuildPlan, InstallProposal, ProposedPackage, RunResult, Source, Step, StepResult


def ui(tty=True, answers=()):
    answers = list(answers)
    out, err = io.StringIO(), io.StringIO()
    t = TerminalUI(out=out, err=err, is_tty=lambda: tty, ask=lambda prompt: answers.pop(0), log=None)
    return t, out, err


PLAN = BuildPlan(project_kind="compiled", steps=[Step(kind="build", command="make", source=Source.PROSE, origin="README.md")])
BREW = [InstallProposal(manager="brew", packages=[ProposedPackage(name="cmake", source=Source.BUILD_FILE, origin="x")])]


def test_review_shows_the_whole_plan_and_asks_once_default_no():
    t, out, _ = ui(answers=[""])
    assert t.review(PLAN, BREW, []) is False
    text = out.getvalue()
    assert "make" in text and "cmake" in text and "LLM" in text
    t, _, _ = ui(answers=["yes"])
    assert t.review(PLAN, BREW, []) is True


def test_review_without_a_terminal_is_declined():
    t, _, err = ui(tty=False)
    assert t.interactive is False
    assert t.review(PLAN, BREW, []) is False
    assert "--yes" in err.getvalue()
    assert ui(tty=True)[0].interactive is True


FAILED = StepResult(step=Step(kind="build", command=["cmake", "--build", "build"], source=Source.CI, origin="ci.yml"),
                    exit_code=2, output_tail="ld: cannot find -lfoo")
FALLBACK = [Step(kind="build", command="./autogen.sh && make", source=Source.PROSE, origin="README.md")]


def test_fallback_review_shows_the_failure_and_the_document_steps_and_asks_default_no():
    t, out, _ = ui(answers=[""])
    assert t.review_fallback(FAILED, FALLBACK) is False
    text = out.getvalue()
    assert "cmake --build build" in text and "cannot find -lfoo" in text
    [step] = [line for line in text.splitlines() if "autogen" in line]
    assert "README.md" in step and "LLM" in step
    t, _, _ = ui(answers=["y"])
    assert t.review_fallback(FAILED, FALLBACK) is True


def test_fallback_review_without_a_terminal_is_declined():
    t, _, _ = ui(tty=False)
    assert t.review_fallback(FAILED, FALLBACK) is False


def test_yes_help_says_it_approves_the_plan_review(capsys):
    with pytest.raises(SystemExit):
        parse_args(["--help"])
    assert "approve the plan review" in " ".join(capsys.readouterr().out.split())


def test_choose_by_number_and_first_without_terminal():
    t, _, _ = ui(answers=["2"])
    assert t.choose("Which?", ["a", "b"]) == "b"
    t, _, err = ui(tty=False)
    assert t.choose("Which?", ["a", "b"]) == "a"
    assert "a" in err.getvalue()


def test_arguments_are_parsed():
    a = parse_args(["https://x/r", "--ref", "v1", "--preview", "--host-build", "--timeout", "60", "--llm", "ollama", "--yes"])
    assert (a.source, a.ref, a.preview, a.host_build, a.timeout, a.llm, a.yes) == (
        "https://x/r", "v1", True, True, 60, "ollama", True,
    )
    d = parse_args(["."])
    assert (d.ref, d.preview, d.host_build, d.timeout, d.llm, d.yes) == (None, False, False, None, None, False)


class FakePipeline:
    def __init__(self, behaviour):
        self.behaviour, self.opts = behaviour, None

    def run(self, opts):
        self.opts = opts
        return self.behaviour()


def run_main(behaviour, argv=("https://x/r",)):
    out, err = io.StringIO(), io.StringIO()
    made = {}

    def make_pipeline(ui, host_os, llm):
        made["p"] = FakePipeline(behaviour)
        return made["p"]

    log_dir = Path(tempfile.mkdtemp())
    code = main(list(argv), make_pipeline=make_pipeline, out=out, err=err, is_tty=lambda: False, log_dir=log_dir)
    return code, out.getvalue() + err.getvalue(), made["p"]


def test_success_exits_zero_and_passes_options():
    code, text, p = run_main(lambda: RunResult(status="ok", program_path="/w/tool"), ["src", "--timeout", "5"])
    assert code == 0 and "/w/tool" in text
    assert p.opts.source == "src" and p.opts.timeout == 5


def test_default_timeout_comes_from_config():
    _, _, p = run_main(lambda: RunResult(status="ok", program_path="/w/tool"))
    assert p.opts.timeout == 1800


@pytest.mark.parametrize(
    "cls, code",
    [
        (errors.BuildFailedError, 1),
        (errors.InvalidInputError, 2),
        (errors.DepsMissingError, 3),
        (errors.NoRunnableOutputError, 4),
        (errors.NoPlanError, 5),
        (errors.StepTimeoutError, 6),
        (errors.CancelledError, 130),
    ],
)
def test_each_error_maps_to_its_exit_code(cls, code):
    def fail():
        exc = cls("went wrong")
        exc.result = RunResult(status="build_failed")
        raise exc

    got, text, _ = run_main(fail)
    assert got == code and "went wrong" in text


def test_ctrl_c_outside_a_step_exits_130():
    def interrupt():
        raise KeyboardInterrupt

    code, text, _ = run_main(interrupt)
    assert code == 130 and "Cancelled" in text


def test_help_exits_cleanly():
    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
