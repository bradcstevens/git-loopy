"""Static contract for the unattended Promotion workflow (ADR-0052).

A Promotion happens at most a few times a year and never on a developer's
machine, so the only feedback loop that can see a fault in it before an operator
does is this one. Every assertion here stands for a way the workflow could be
green and still publish nothing.
"""

from __future__ import annotations

import os
import json
from pathlib import Path
import shutil
import subprocess
from typing import Any

import pytest
import yaml

from tests.release_fixtures import git

REPOSITORY_ROOT = Path(__file__).parents[3]
WORKFLOW_PATH = REPOSITORY_ROOT / ".github/workflows/release-promotion.yml"
PUBLICATION_TOKEN = "secrets.RELEASE_PUBLICATION_TOKEN"


@pytest.fixture(scope="module")
def workflow() -> dict[Any, Any]:
    if not WORKFLOW_PATH.is_file():
        pytest.skip(f"no source checkout: {WORKFLOW_PATH} is absent")
    document = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def _steps(workflow: dict[Any, Any]) -> list[dict[Any, Any]]:
    return workflow["jobs"]["promote"]["steps"]


def _run_text(workflow: dict[Any, Any]) -> str:
    return "\n".join(step["run"] for step in _steps(workflow) if "run" in step)


def test_a_closed_milestone_and_a_stable_trunk_are_the_two_promotion_triggers(
    workflow: dict[Any, Any],
) -> None:
    """`on: milestone` promotes; `on: push` retags; dispatch only moves a stage."""
    # PyYAML resolves the unquoted key `on` to the boolean True.
    triggers = workflow.get("on", workflow.get(True))
    assert {key: triggers[key] for key in ("milestone", "push")} == {
        "milestone": {"types": ["closed"]},
        "push": {"branches": ["main"]},
    }
    assert set(triggers) == {"milestone", "push", "workflow_dispatch"}
    assert "workflow_dispatch" not in workflow["jobs"]["promote"]["if"]


def test_the_operator_stage_advance_commits_a_forward_stage_and_tags_nothing(
    workflow: dict[Any, Any],
) -> None:
    """alpha -> beta -> rc is an operator's decision; a prerelease tag stays human."""
    triggers = workflow.get("on", workflow.get(True))
    stage_input = triggers["workflow_dispatch"]["inputs"]["stage"]
    assert stage_input["type"] == "choice"
    assert stage_input["options"] == ["beta", "rc"]

    job = workflow["jobs"]["advance-stage"]
    assert job["if"] == "github.event_name == 'workflow_dispatch'"
    assert "environment" not in job and "permissions" not in job
    run_text = "\n".join(step["run"] for step in job["steps"] if "run" in step)
    assert "--advance-stage \"$STAGE\"" in run_text
    assert 'git commit -aqm "$SUBJECT"' in run_text
    assert "git push origin HEAD:main" in run_text
    assert "git tag" not in run_text
    assert "steps.stage.outputs.advanced == 'true'" in [
        step.get("if") for step in job["steps"]
    ]


def test_a_promotion_waits_for_no_person(workflow: dict[Any, Any]) -> None:
    """The one consequence ADR-0052 took deliberately, pinned against re-entry.

    A protected `environment` is how a human approval would arrive here without
    ever using the word: the platform holds the job until a named reviewer
    releases it. `release-trust.json` confines credentials to exactly such an
    environment, so the mechanism is present in this repository and one key away
    from this workflow.
    """
    job = workflow["jobs"]["promote"]

    assert "environment" not in job
    assert not any("environment" in step for step in _steps(workflow))


def test_a_promotion_is_refused_before_it_mutates_anything_without_its_token(
    workflow: dict[Any, Any],
) -> None:
    """A tag pushed by `GITHUB_TOKEN` starts no run, so the token is load-bearing.

    Nothing may be committed or tagged before this is known, or a refusal leaves
    the trunk claiming a stable Release that was never published.
    """
    preflight, checkout = _steps(workflow)[:2]

    assert PUBLICATION_TOKEN in yaml.safe_dump(preflight)
    assert "if" not in preflight
    assert "exit 1" in preflight["run"]
    assert checkout["uses"].startswith("actions/checkout@")
    # Publication rides the same token: the checkout's remote is what every
    # later `git push` in this job authenticates as.
    assert PUBLICATION_TOKEN in checkout["with"]["token"]


def _smoke_preflight(workflow: dict[Any, Any]) -> dict[Any, Any]:
    return next(
        step for step in _steps(workflow)
        if "RELEASE_SMOKE_MAX_RUNS" in step.get("env", {})
    )


def test_pushes_leave_smoke_requirements_at_the_exact_candidate_boundary(
    workflow: dict[Any, Any],
) -> None:
    preflight = _smoke_preflight(workflow)
    assert preflight["if"] == "github.event_name == 'milestone'"
    steps = _steps(workflow)
    writer = next(step for step in steps if "git commit" in step.get("run", ""))
    assert steps.index(preflight) < steps.index(writer)
    assert "6000" in preflight["run"]
    assert "secrets.RELEASE_SMOKE_TOKEN" in yaml.safe_dump(preflight)
    for name in (
        "REPOSITORY", "MAX_RUNS", "DEADLINE_SECONDS", "SPEND_LIMIT_PREMIUM_REQUESTS",
    ):
        assert f"vars.RELEASE_SMOKE_{name}" in yaml.safe_dump(preflight)


@pytest.fixture
def preflight_root(tmp_path: Path) -> Path:
    package = tmp_path / "git-loopy/python/git_loopy"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    shutil.copyfile(
        REPOSITORY_ROOT / "git-loopy/python/git_loopy/distribution_mode.py",
        package / "distribution_mode.py",
    )
    path = tmp_path / "git-loopy/conformance/release-trust.json"
    path.parent.mkdir(parents=True)
    policy = json.loads((REPOSITORY_ROOT / path.relative_to(tmp_path)).read_text(encoding="utf-8"))
    policy.pop("unavailable_proofs", None)
    path.write_text(json.dumps(policy), encoding="utf-8")
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.name", "Workflow proof")
    git(tmp_path, "config", "user.email", "proof@example.invalid")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "Would-be Promotion input")
    return tmp_path


def test_the_workflows_own_token_stays_read_only(workflow: dict[Any, Any]) -> None:
    assert workflow["permissions"] == {"contents": "read"}
    assert "permissions" not in workflow["jobs"]["promote"]


def _run_preflight(
    workflow: dict[Any, Any], overrides: dict[str, str], root: Path,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c",
         _steps(workflow)[0]["run"] + "\n" + _smoke_preflight(workflow)["run"]],
        cwd=root,
        env={
            **os.environ,
            "RELEASE_PUBLICATION_TOKEN": "publication-placeholder",
            "RELEASE_SMOKE_TOKEN": "smoke-placeholder",
            "RELEASE_SMOKE_REPOSITORY": "example/disposable-smoke",
            "RELEASE_SMOKE_MAX_RUNS": "2",
            "RELEASE_SMOKE_DEADLINE_SECONDS": "3600",
            "RELEASE_SMOKE_SPEND_LIMIT_PREMIUM_REQUESTS": "20",
            **overrides,
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )


@pytest.mark.parametrize(
    ("deadline", "spend"),
    [("3600", "20"), ("6000", "1"), ("0.1", "0.1")],
)
def test_preflight_accepts_valid_smoke_limits(
    workflow: dict[Any, Any], preflight_root: Path, deadline: str, spend: str
) -> None:
    result = _run_preflight(
        workflow,
        {
            "RELEASE_SMOKE_DEADLINE_SECONDS": deadline,
            "RELEASE_SMOKE_SPEND_LIMIT_PREMIUM_REQUESTS": spend,
        },
        preflight_root,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "setting",
    [
        "RELEASE_PUBLICATION_TOKEN",
        "RELEASE_SMOKE_TOKEN",
        "RELEASE_SMOKE_REPOSITORY",
        "RELEASE_SMOKE_MAX_RUNS",
        "RELEASE_SMOKE_DEADLINE_SECONDS",
        "RELEASE_SMOKE_SPEND_LIMIT_PREMIUM_REQUESTS",
    ],
)
def test_preflight_refuses_each_missing_input(
    workflow: dict[Any, Any], preflight_root: Path, setting: str
) -> None:
    result = _run_preflight(workflow, {setting: ""}, preflight_root)
    assert result.returncode == 1
    assert f"cannot finish without {setting}" in result.stderr
    assert "publication-placeholder" not in result.stdout + result.stderr
    assert "smoke-placeholder" not in result.stdout + result.stderr


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("RELEASE_SMOKE_MAX_RUNS", value)
        for value in ("0", "-1", "1.5", "abc")
    ]
    + [
        ("RELEASE_SMOKE_DEADLINE_SECONDS", value)
        for value in ("0", "0.0", "-1", "6000.1", "6001", "NaN", "inf", "abc")
    ]
    + [
        ("RELEASE_SMOKE_SPEND_LIMIT_PREMIUM_REQUESTS", value)
        for value in ("0", "0.0", "-1", "NaN", "inf", "abc")
    ],
)
def test_preflight_refuses_invalid_smoke_limits(
    workflow: dict[Any, Any], preflight_root: Path, setting: str, value: str
) -> None:
    result = _run_preflight(workflow, {setting: value}, preflight_root)
    assert result.returncode == 1
    assert f"{setting} must be" in result.stderr


@pytest.mark.parametrize("publication_token", ["publication-placeholder", ""])
@pytest.mark.parametrize("smoke_input", ["", "not-a-valid-limit"])
def test_a_milestone_declaration_needs_no_smoke_inputs_but_still_needs_publication_token(
    workflow: dict[Any, Any], preflight_root: Path, publication_token: str,
    smoke_input: str,
) -> None:
    path = preflight_root / "git-loopy/conformance/release-trust.json"
    policy = json.loads(path.read_text(encoding="utf-8"))
    policy["unavailable_proofs"] = [
        {"kind": "release-smoke", "reason": "Not yet commissioned", "issue": 756}
    ]
    path.write_text(json.dumps(policy), encoding="utf-8")
    git(preflight_root, "commit", "-aqm", "Declare unavailable smoke")
    result = _run_preflight(
        workflow,
        {
            "RELEASE_PUBLICATION_TOKEN": publication_token,
            "RELEASE_SMOKE_TOKEN": smoke_input,
            "RELEASE_SMOKE_REPOSITORY": smoke_input,
            "RELEASE_SMOKE_MAX_RUNS": smoke_input,
            "RELEASE_SMOKE_DEADLINE_SECONDS": smoke_input,
            "RELEASE_SMOKE_SPEND_LIMIT_PREMIUM_REQUESTS": smoke_input,
        },
        preflight_root,
    )
    assert result.returncode == (0 if publication_token else 1), result.stderr


@pytest.mark.parametrize("defect", ["unknown", "malformed", "missing", "uncommitted", "artifact-bearing"])
def test_a_milestone_cannot_skip_smoke_on_an_invalid_or_uncommitted_policy(
    workflow: dict[Any, Any], preflight_root: Path, defect: str,
) -> None:
    path = preflight_root / "git-loopy/conformance/release-trust.json"
    policy = json.loads(path.read_text(encoding="utf-8"))
    policy["unavailable_proofs"] = [
        {"kind": "release-smoke", "reason": "Not yet commissioned", "issue": 756}
    ]
    if defect == "unknown":
        policy["unavailable_proofs"][0]["kind"] = "other-proof"
    elif defect == "malformed":
        policy["unavailable_proofs"][0].pop("issue")
    elif defect == "artifact-bearing":
        policy["distribution_mode"] = "artifact-bearing"
    path.write_text(json.dumps(policy), encoding="utf-8")
    if defect == "missing":
        path.unlink()
    if defect != "uncommitted":
        git(preflight_root, "commit", "-aqm", "Invalid policy input")

    result = _run_preflight(workflow, {}, preflight_root)

    assert result.returncode != 0


def test_all_installation_verdicts_are_uploaded_alongside_smoke_evidence(
    workflow: dict[Any, Any],
) -> None:
    upload = next(
        step for step in _steps(workflow)
        if step.get("uses", "").startswith("actions/upload-artifact@")
    )
    assert upload["if"] == "always()"
    assert upload["with"]["path"] == "${{ runner.temp }}/promotion"
    publish = next(
        step for step in _steps(workflow)
        if "git_loopy.release_promotion" in step.get("run", "")
    )
    assert '--workspace "$RUNNER_TEMP/promotion"' in publish["run"]


def test_a_promotion_commits_and_tags_with_a_committer_git_will_accept(
    workflow: dict[Any, Any],
) -> None:
    """A GitHub runner configures no identity, and both `git` verbs refuse then.

    The identity is set before the first step that writes an object rather than
    beside one of them, because a push that carries an already-committed stable
    Release tags without committing and would otherwise reach `git tag -a` with
    none.
    """
    steps = _steps(workflow)
    identity = next(
        index
        for index, step in enumerate(steps)
        if "git config user.name" in step.get("run", "")
    )
    writers = [
        index
        for index, step in enumerate(steps)
        if "git commit" in step.get("run", "") or "git tag" in step.get("run", "")
    ]

    assert writers, "the Promotion workflow writes no commit or tag"
    assert identity < min(writers)
    assert "git config user.email" in steps[identity]["run"]


def test_only_the_milestone_event_reads_a_milestone(workflow: dict[Any, Any]) -> None:
    """Prereleases consult no milestone at any point, in either trigger's path."""
    readers = [
        step
        for step in _steps(workflow)
        if "github.event.milestone" in yaml.safe_dump(step)
    ]

    assert readers, "no step reads the closed milestone that triggered a Promotion"
    for step in readers:
        assert step["if"] == "github.event_name == 'milestone'"
    # The publication step reaches its own decision from the trunk and the tags,
    # so it runs under either trigger and asks no tracker anything.
    publish = next(
        step
        for step in _steps(workflow)
        if "git_loopy.release_promotion" in step.get("run", "")
    )
    assert "if" not in publish
    assert "milestone" not in publish["run"]


def test_a_promoted_line_is_committed_in_the_words_the_runner_uses(
    workflow: dict[Any, Any],
) -> None:
    """One authority words a Release-line commit, and it is not this file."""
    commit = next(step for step in _steps(workflow) if "git commit" in step.get("run", ""))

    assert commit["if"] == "steps.milestone.outputs.promoted == 'true'"
    assert commit["env"]["SUBJECT"] == "${{ steps.milestone.outputs.subject }}"
    assert "$SUBJECT" in commit["run"]
    assert "chore(release)" not in commit["run"]
    assert 'git add -- "$NOTES_PATH" "$FRAGMENT_PATH"' in commit["run"]
    assert commit["env"]["NOTES_PATH"] == "${{ steps.milestone.outputs.notes_path }}"
    assert (
        commit["env"]["FRAGMENT_PATH"]
        == "${{ steps.milestone.outputs.fragment_path }}"
    )


def test_a_stable_release_is_published_from_either_trigger_and_a_prerelease_never_is(
    workflow: dict[Any, Any],
) -> None:
    run_text = _run_text(workflow)
    publish = next(
        step
        for step in _steps(workflow)
        if "git_loopy.release_promotion" in step.get("run", "")
    )

    assert "python -m git_loopy.release_version" in run_text.replace("\n", " ")
    assert "--promote-milestone" in run_text
    assert "--publish-untagged-stable" in publish["run"]
    assert "--distribution-mode source-only" in publish["run"]
    # The workflow does not compose a second tag. Publication pushes the proved
    # object, and only a stable commit the entry itself selects.
    assert "git tag" not in publish["run"]
    assert "git push origin" not in publish["run"]
    assert "git push origin HEAD:main" in run_text


def test_every_stable_release_the_trunk_carries_is_published_not_just_its_head(
    workflow: dict[Any, Any],
) -> None:
    """A Run pushes once per Iteration and lands a Release commit per issue.

    So the value at the pushed head can be the prerelease advance that
    *followed* a committed Promotion, and a workflow reading `VERSION` alone
    would drop that stable Release. The composed entry walks the untagged
    stable commits itself; the workflow does not reimplement that walk.
    """
    publish = next(
        step
        for step in _steps(workflow)
        if "git_loopy.release_promotion" in step.get("run", "")
    )

    assert "--publish-untagged-stable" in publish["run"]
    assert "tr -d '\\r\\n' < VERSION" not in _run_text(workflow)
    assert "git show" not in publish["run"]


def test_no_tag_becomes_public_until_the_smoke_has_proved_that_exact_commit(
    workflow: dict[Any, Any],
) -> None:
    """The workflow enters the composed entry. It does not tag around it.

    Proof, smoke, and publication are one command, so a step cannot rehearse
    and then push a tag the smoke never saw
    ([ADR-0059](https://github.com/bradcstevens/git-loopy/blob/9d33e78b8aba97ae16ee5a133aae1fca78905ed0/docs/adr/0059-verify-the-promoted-snapshot-before-publishing-an-immutable-tag.md)).
    """
    publish = next(
        step
        for step in _steps(workflow)
        if "git_loopy.release_promotion" in step.get("run", "")
    )
    run = publish["run"]

    assert "python -m git_loopy.release_promotion" in run
    assert "--distribution-mode source-only" in run
    assert "--publish-untagged-stable" in run
    assert "git_loopy.release_rehearsal" not in run
    assert "git tag" not in run
    assert publish["shell"] == "bash"
    assert publish["env"]["GH_TOKEN"] == "${{ secrets.RELEASE_PUBLICATION_TOKEN }}"
    assert publish["env"]["GIT_LOOPY_SMOKE_TOKEN"] == "${{ secrets.RELEASE_SMOKE_TOKEN }}"
    assert "environment" not in workflow["jobs"]["promote"]
