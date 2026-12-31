"""Regression tests for the release-cut workflow shell.

Each test executes the real `run:` script extracted from
.github/workflows/release-cut.yml against fake uv/gh/git executables, so the
workflow's failure paths are proven without network or credentials.
"""

import json
import os
import re
import stat
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "release-cut.yml"
FakeToolSetting = str | int | list[str]

TAGGER_SUBJECT_RE = re.compile(
    r"^chore\(release\):\s*(v[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.]+)?)$"
)

FAKE_TOOL = r"""#!__PYTHON__
import json
import os
import sys
from pathlib import Path


def main() -> None:
    tool = Path(sys.argv[0]).name
    args = sys.argv[1:]
    log_path = Path(os.environ["FAKE_TOOL_LOG"])
    with log_path.open("a", encoding="utf-8") as log:
        log.write(json.dumps([tool, *args]) + "\n")
    config = json.loads(Path(os.environ["FAKE_TOOL_CONFIG"]).read_text())
    if tool == "uv":
        handle_uv(args, config)
    elif tool == "gh":
        handle_gh(args, config)
    elif tool == "git":
        handle_git(args, config)
    else:
        raise SystemExit(f"unknown fake tool {tool}")


def handle_uv(args, config):
    if "--print" in args:
        sys.stdout.write(config.get("uv_print_stdout", ""))
        sys.stderr.write(config.get("uv_print_stderr", ""))
        raise SystemExit(config.get("uv_print_exit", 0))
    raise SystemExit(config.get("uv_cut_exit", 0))


def handle_gh(args, config):
    if args[:2] == ["api", "users/app[bot]"]:
        sys.stdout.write("12345\n")
    raise SystemExit(0)


def handle_git(args, config):
    if args[:2] == ["fetch", "origin"] and len(args) == 3 and args[2] == "main":
        sys.stderr.write(config.get("git_fetch_stderr", ""))
        raise SystemExit(config.get("git_fetch_exit", 0))
    if args[:2] == ["ls-remote", "--exit-code"]:
        handle_ls_remote(args, config)
    if args[:2] == ["rev-parse", "-q"]:
        tags = config.get("local_tags", [])
        raise SystemExit(0 if args[-1] in tags else 1)
    raise SystemExit(0)


def handle_ls_remote(args, config):
    if "release/next" in args:
        raise SystemExit(0 if config.get("release_next_exists", False) else 2)
    poll_file = Path(os.environ["FAKE_TOOL_POLLS"])
    polls = int(poll_file.read_text()) if poll_file.exists() else 0
    polls += 1
    poll_file.write_text(str(polls))
    absent_polls = config.get("health_tag_absent_polls", 0)
    if polls <= absent_polls or not config.get("health_tag_present", True):
        raise SystemExit(2)
    raise SystemExit(0)


if __name__ == "__main__":
    main()
"""


def _default_config(**overrides: FakeToolSetting) -> dict[str, FakeToolSetting]:
    config: dict[str, FakeToolSetting] = {
        "uv_print_stdout": "1.2.5\n",
        "uv_print_stderr": "",
        "uv_print_exit": 0,
        "uv_cut_exit": 0,
        "local_tags": ["v1.2.4"],
        "release_next_exists": False,
        "health_tag_present": True,
        "health_tag_absent_polls": 0,
        "git_fetch_exit": 0,
        "git_fetch_stderr": "",
    }
    config.update(overrides)
    return config


def _workflow_path() -> Path:
    override = os.environ.get("RELEASE_CUT_WORKFLOW_FILE")
    return Path(override) if override else DEFAULT_WORKFLOW


def _step_run(step_id: str) -> str:
    workflow = yaml.safe_load(_workflow_path().read_text(encoding="utf-8"))
    for step in workflow["jobs"]["cut"]["steps"]:
        if step.get("id") == step_id:
            return step["run"]
    raise AssertionError(f"step id {step_id!r} not found in {_workflow_path()}")


@dataclass(frozen=True)
class WorkflowRun:
    returncode: int
    stdout: str
    stderr: str
    github_output: str
    calls: list[list[str]]


@dataclass
class CutSandbox:
    root: Path
    config_path: Path
    log_path: Path
    polls_path: Path
    github_output: Path

    def configure(self, **config: FakeToolSetting) -> None:
        self.config_path.write_text(json.dumps(_default_config(**config)), encoding="utf-8")

    def run_step(self, step_id: str, extra_env: dict[str, str] | None = None) -> WorkflowRun:
        script = _step_run(step_id)
        env = self._base_env()
        env.update(extra_env or {})
        result = subprocess.run(
            ["bash", "-c", script],
            cwd=self.root,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return WorkflowRun(
            returncode=result.returncode,
            stdout=result.stdout,
            stderr=result.stderr,
            github_output=self.github_output.read_text(encoding="utf-8"),
            calls=self._read_calls(),
        )

    def _base_env(self) -> dict[str, str]:
        env = os.environ.copy()
        env.update(
            {
                "PATH": f"{self.root / 'bin'}{os.pathsep}{env['PATH']}",
                "FAKE_TOOL_CONFIG": str(self.config_path),
                "FAKE_TOOL_LOG": str(self.log_path),
                "FAKE_TOOL_POLLS": str(self.polls_path),
                "GITHUB_OUTPUT": str(self.github_output),
                "APP_TOKEN": "test-token",
                "APP_SLUG": "app",
                "GH_TOKEN": "test-token",
                "GITHUB_REPOSITORY": "dmenezesgabriel/claude-acc-manager",
                "CAM_APP_ID": "client-id",
                "CAM_APP_KEY": "private-key",
                "RELEASE_TAG_WAIT_SECONDS": "0",
                "RELEASE_TAG_RETRY_DELAY": "0",
            }
        )
        return env

    def _read_calls(self) -> list[list[str]]:
        if not self.log_path.exists():
            return []
        lines = self.log_path.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line.strip()]


def _install_fake_tools(bin_dir: Path) -> None:
    bin_dir.mkdir()
    for name in ("uv", "gh", "git"):
        path = bin_dir / name
        path.write_text(FAKE_TOOL.replace("__PYTHON__", sys.executable), encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)


@pytest.fixture
def sandbox(tmp_path: Path) -> CutSandbox:
    bin_dir = tmp_path / "bin"
    _install_fake_tools(bin_dir)
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "1.2.4"\n', encoding="utf-8")
    config_path = tmp_path / "config.json"
    log_path = tmp_path / "calls.jsonl"
    polls_path = tmp_path / "tag_polls.txt"
    github_output = tmp_path / "github_output"
    github_output.write_text("", encoding="utf-8")
    config_path.write_text(json.dumps(_default_config()), encoding="utf-8")
    return CutSandbox(tmp_path, config_path, log_path, polls_path, github_output)


def _calls_for(run: WorkflowRun, tool: str) -> list[list[str]]:
    return [call for call in run.calls if call[0] == tool]


@pytest.mark.parametrize(
    "extra_env",
    [
        pytest.param({"CAM_APP_ID": ""}, id="missing-client-id"),
        pytest.param({"CAM_APP_KEY": ""}, id="missing-key"),
    ],
)
def test_missing_app_credentials_fail_the_preflight(
    sandbox: CutSandbox, extra_env: dict[str, str]
) -> None:
    # arrange
    sandbox.configure()

    # act
    run = sandbox.run_step("preflight", extra_env=extra_env)

    # assert
    combined = run.stdout + run.stderr
    assert run.returncode != 0
    assert "::error::" in combined
    assert "CAM_RELEASE_CLIENT_ID" in combined
    assert "CAM_RELEASE_APP_PRIVATE_KEY" in combined


def test_semantic_release_failure_is_nonzero_and_shows_stderr(sandbox: CutSandbox) -> None:
    # arrange
    sandbox.configure(
        uv_print_exit=1,
        uv_print_stdout="",
        uv_print_stderr="semantic-release exploded\n",
    )

    # act
    run = sandbox.run_step("cut")

    # assert
    assert run.returncode != 0
    assert "semantic-release exploded" in run.stderr
    assert "nothing to release" not in run.stdout


def test_semantic_release_garbage_output_is_nonzero(sandbox: CutSandbox) -> None:
    # arrange
    sandbox.configure(uv_print_stdout="not a version\n", uv_print_exit=0)

    # act
    run = sandbox.run_step("cut")

    # assert
    assert run.returncode != 0
    assert "semantic-release produced no version" in run.stdout
    assert "not a version" in run.stdout


def test_untagged_version_on_main_fails_even_when_next_is_higher(sandbox: CutSandbox) -> None:
    # arrange
    sandbox.configure(
        health_tag_present=False,
        uv_print_stdout="1.3.0\n",
        local_tags=[],
    )

    # act
    run = sandbox.run_step("cut")

    # assert
    assert run.returncode != 0
    assert "version 1.2.4 on main has no tag v1.2.4 on origin" in run.stdout
    assert not _calls_for(run, "uv"), "health check must run before semantic-release"
    assert not any("push" in call for call in _calls_for(run, "git"))


def test_tag_appearing_during_bounded_wait_passes(sandbox: CutSandbox) -> None:
    # arrange
    sandbox.configure(
        health_tag_present=True,
        health_tag_absent_polls=2,
        uv_print_stdout="1.2.4\n",
        uv_print_stderr="No release will be made, 1.2.4 has already been released!\n",
        local_tags=["v1.2.4"],
    )

    # act
    run = sandbox.run_step(
        "cut",
        extra_env={"RELEASE_TAG_WAIT_SECONDS": "5", "RELEASE_TAG_RETRY_DELAY": "0"},
    )

    # assert
    assert run.returncode == 0
    assert "nothing to release" in run.stdout
    assert int(sandbox.polls_path.read_text(encoding="utf-8")) == 3
    assert not any("push" in call for call in _calls_for(run, "git"))


def test_tagged_and_nothing_bumpable_is_green_without_cut(sandbox: CutSandbox) -> None:
    # arrange
    sandbox.configure(
        health_tag_present=True,
        uv_print_stdout="1.2.4\n",
        uv_print_stderr="No release will be made, 1.2.4 has already been released!\n",
        local_tags=["v1.2.4"],
    )

    # act
    run = sandbox.run_step("cut")

    # assert
    assert run.returncode == 0
    assert "nothing to release (next=1.2.4; current=1.2.4)" in run.stdout
    assert run.github_output == "next=\n"
    assert not any("--no-tag" in call for call in _calls_for(run, "uv"))
    assert not any("push" in call for call in _calls_for(run, "git"))


def test_tagged_and_bumpable_proceeds_to_cut(sandbox: CutSandbox) -> None:
    # arrange
    sandbox.configure(
        health_tag_present=True,
        uv_print_stdout="1.3.0\n",
        local_tags=["v1.2.4"],
    )

    # act
    run = sandbox.run_step("cut")

    # assert
    assert run.returncode == 0
    assert run.github_output == "next=1.3.0\n"
    uv_calls = _calls_for(run, "uv")
    assert any("--print" in call for call in uv_calls)
    assert any("--no-tag" in call for call in uv_calls)
    push_calls = [call for call in _calls_for(run, "git") if "push" in call]
    assert len(push_calls) == 2
    assert _calls_for(run, "gh")


def test_fetch_failure_is_not_hidden(sandbox: CutSandbox) -> None:
    # arrange
    sandbox.configure(
        git_fetch_exit=128,
        git_fetch_stderr="fatal: unable to access origin\n",
    )

    # act
    run = sandbox.run_step("cut")

    # assert
    assert run.returncode != 0
    assert "fatal: unable to access origin" in run.stderr
    assert not _calls_for(run, "uv")


def test_release_commit_subject_matches_upstream_tagger_regex() -> None:
    # arrange
    with (REPO_ROOT / "pyproject.toml").open("rb") as file:
        config = tomllib.load(file)
    template = config["tool"]["semantic_release"]["commit_message"]

    # act
    subject = template.format(version="1.2.4")

    # assert
    match = TAGGER_SUBJECT_RE.fullmatch(subject)
    assert match is not None
    assert match.group(1) == "v1.2.4"
