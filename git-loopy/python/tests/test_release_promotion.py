"""The composed Promotion: rehearse, prove installation, apply policy, publish.

ADR-0094 requires the exact stable commit to pass its Installation proof and
either its real-host smoke or a committed Unavailable proof declaration. Tests drive
that production entry against a real scratch history and a doubled Release
host. The smoke reaches live services, so it is doubled here at the same
boundary the workflow calls; evidence is still confirmed by the real
``confirm_smoke_evidence``.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from git_loopy.gate import AgentsMdGateRunner
from git_loopy.release_installation import (
    EVIDENCE_SCHEMA as INSTALLATION_SCHEMA,
    REQUIRED_OBSERVATIONS,
    _expected_snapshot_identity_from_archive,
)
from git_loopy.release_publication import release_title
from git_loopy.release_promotion import (
    ReleasePromotionError,
    main,
    promote_candidate,
    publish_untagged_stable,
    untagged_stable_commits,
)
from git_loopy.release_rehearsal import SOURCE_ONLY, stable_commit_promotion
from git_loopy.release_smoke import EVIDENCE_SCHEMA, EXECUTION_HOSTS, PASSED
from tests.fakes import FakeReleaseService
from tests.release_fixtures import (
    AGENTS_MD,
    REOPEN_WALK_CASES,
    ReopenWalkCase,
    commit_release_version,
    git,
    trunk_repository as _trunk_repository,
    write_release_metadata,
)
from tests.test_release_publication import _remote_refs, remote_git


GATE_RUNNER = AgentsMdGateRunner(timeout_seconds=120.0)
VERSION = "0.11.0"
TAG = f"v{VERSION}"


def trunk_repository(
    root: Path, version: str, *, agents_md: str = AGENTS_MD,
    distribution_mode: str = SOURCE_ONLY, unavailable: bool = False,
) -> Path:
    trunk = _trunk_repository(
        root, version, agents_md=agents_md, distribution_mode=distribution_mode,
    )
    if not unavailable:
        path = trunk / "git-loopy/conformance/release-trust.json"
        policy = json.loads(path.read_text(encoding="utf-8"))
        policy.pop("unavailable_proofs", None)
        path.write_text(json.dumps(policy), encoding="utf-8")
        _commit_policy_before_release(trunk)
    return trunk


@pytest.mark.parametrize("case", REOPEN_WALK_CASES)
def test_the_promotion_walk_keeps_only_unwithdrawn_candidates_in_order(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    case: ReopenWalkCase,
) -> None:
    trunk = trunk_repository(tmp_path / "trunk", "0.11.3")
    commits = case.commit_history(trunk)

    assert untagged_stable_commits(trunk) == tuple(
        commits[name] for name in case.remaining
    )
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("landing", ["--ff-only", "--no-ff", "--squash"])
def test_a_reopen_and_repromotion_must_land_on_first_parent_history(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], landing: str
) -> None:
    trunk = trunk_repository(tmp_path / "trunk", "0.11.3")
    original = git(trunk, "rev-parse", "HEAD")
    git(trunk, "checkout", "-qb", "repair")
    commit_release_version(trunk, "0.11.3-rc.1")
    repromotion = commit_release_version(trunk, "0.11.3")
    git(trunk, "checkout", "-q", "main")
    git(trunk, "merge", landing, "repair", "-m", "Integrate repair")
    if landing == "--squash":
        git(trunk, "commit", "-qm", "Squashed repair")

    expected = repromotion if landing == "--ff-only" else original
    assert untagged_stable_commits(trunk) == (expected,)
    assert capsys.readouterr().err == ""


def test_a_merged_stable_commit_buried_under_a_different_target_remains_a_candidate(
    tmp_path: Path,
) -> None:
    trunk = trunk_repository(tmp_path / "trunk", "0.11.3-alpha.1")
    git(trunk, "checkout", "-qb", "release")
    stable = commit_release_version(trunk, "0.11.3")
    commit_release_version(trunk, "0.12.0-alpha.1")
    git(trunk, "checkout", "-q", "main")
    git(trunk, "merge", "--no-ff", "release", "-m", "Integrate release")

    assert untagged_stable_commits(trunk) == (stable,)


def test_a_reopen_does_not_withdraw_a_stable_commit_a_public_tag_reaches(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    trunk = trunk_repository(tmp_path / "trunk", "0.11.3")
    published = git(trunk, "rev-parse", "HEAD")
    git(trunk, "tag", "-a", "v0.11.3", "-m", "Published")
    tag_object = git(trunk, "rev-parse", "refs/tags/v0.11.3")
    commit_release_version(trunk, "0.11.3-rc.1")
    repromotion = commit_release_version(trunk, "0.11.3")
    remote, checkout = _remote_checkout_from_trunk(trunk, tmp_path)
    git(checkout, "fetch", str(trunk), "refs/tags/v0.11.3:refs/tags/v0.11.3")
    service = FakeReleaseService()

    assert untagged_stable_commits(checkout) == (repromotion,)
    assert published not in capsys.readouterr().err
    with pytest.raises(ReleasePromotionError, match="already a public tag"):
        publish_untagged_stable(
            checkout, workspace_root=tmp_path / "work", gate_runner=GATE_RUNNER,
            release_service=service, smoke_for=lambda workspace: RecordingSmoke(),
            installation_for=lambda workspace: RecordingInstallation(),
        )
    assert service.create_calls == []
    assert git(trunk, "rev-parse", "refs/tags/v0.11.3") == tag_object
    assert not any(ref.startswith("refs/tags/") for ref in _remote_refs(remote))


class RecordingSmoke:
    """Writes evidence the real confirmation will accept, and records the proof."""

    def __init__(
        self,
        *,
        verdict: str = PASSED,
        hosts: tuple[str, ...] | None = None,
        proof: str | None = None,
        exit_code: int | None = None,
    ) -> None:
        self.verdict = verdict
        self.hosts = hosts if hosts is not None else EXECUTION_HOSTS
        self.proof_override = proof
        self.proofs: list[str] = []
        self.exit_code = exit_code if exit_code is not None else (0 if verdict == PASSED else 1)

    def prove(self, publication_input, *, evidence_output: Path) -> int:
        self.proofs.append(publication_input.proof)
        evidence = {
            "schema": EVIDENCE_SCHEMA,
            "verdict": self.verdict,
            "candidate": {"proof": self.proof_override or publication_input.proof},
            "execution_hosts": list(self.hosts),
        }
        evidence["evidence_digest"] = hashlib.sha256(
            json.dumps(evidence, sort_keys=True).encode("utf-8")
        ).hexdigest()
        evidence_output.parent.mkdir(parents=True, exist_ok=True)
        evidence_output.write_text(json.dumps(evidence), encoding="utf-8")
        return self.exit_code


class RecordingInstallation(RecordingSmoke):
    """Write Installation evidence without installing or reaching a service."""

    def prove(self, publication_input, *, evidence_output: Path) -> int:
        self.proofs.append(publication_input.proof)
        payload = publication_input.payload()
        evidence = {
            "schema": INSTALLATION_SCHEMA,
            "verdict": self.verdict,
            "candidate": {
                "version": payload["version"],
                "tag": payload["tag"],
                "commit": payload["commit"],
                "tree": payload["tree"],
                "tag_object": payload["tag_object"],
                "archive_digest": payload["archive_digest"],
                "proof": self.proof_override or publication_input.proof,
            },
            "catalog_snapshot": _expected_snapshot_identity_from_archive(
                publication_input.archive_path, publication_input.version
            ),
            "observations": [
                {"name": name, "status": "observed", "detail": name, "host": None}
                for name in REQUIRED_OBSERVATIONS
            ],
            "residue": [],
            "diagnostics": [],
        }
        evidence["evidence_digest"] = hashlib.sha256(
            json.dumps(evidence, sort_keys=True).encode("utf-8")
        ).hexdigest()
        evidence_output.parent.mkdir(parents=True, exist_ok=True)
        evidence_output.write_text(json.dumps(evidence), encoding="utf-8")
        return self.exit_code


def test_a_proved_stable_commit_is_published_only_after_its_smoke_passes(
    tmp_path: Path,
) -> None:
    """The public tag is the rehearsed tag object, and the Release matches it."""
    trunk = trunk_repository(tmp_path / "trunk", VERSION)
    remote, checkout = _remote_checkout_from_trunk(trunk, tmp_path)
    smoke = RecordingSmoke()
    installation = RecordingInstallation()
    service = FakeReleaseService()
    workspace = tmp_path / "candidate"
    evidence = tmp_path / "evidence.json"

    outcome = promote_candidate(
        checkout,
        stable_commit_promotion(),
        workspace=workspace,
        archive_output=tmp_path / "git-loopy-source.tar",
        evidence_output=evidence,
        gate_runner=GATE_RUNNER,
        release_service=service,
        smoke=smoke,
        installation=installation,
        distribution_mode=SOURCE_ONLY,
    )

    proved_tag = git(workspace, "rev-parse", f"refs/tags/{TAG}")
    assert outcome.tag == TAG
    assert outcome.tag_created is True
    assert outcome.release_created is True
    assert smoke.proofs == [json.loads(evidence.read_text(encoding="utf-8"))["candidate"]["proof"]]
    assert installation.proofs == smoke.proofs
    refs = _remote_refs(remote)
    assert refs[f"refs/tags/{TAG}"] == proved_tag
    assert remote_git(remote, "rev-parse", f"refs/tags/{TAG}^{{commit}}") == git(
        workspace, "rev-parse", f"refs/tags/{TAG}^{{commit}}"
    )
    published = service.releases[TAG]
    assert published.name == release_title(VERSION)
    assert published.prerelease is False
    assert published.draft is False
    assert published.assets == ()
    notes = git(workspace, "show", f"refs/tags/{TAG}^{{commit}}:docs/releases/v{VERSION}.md")
    assert published.body.strip() == notes.strip()


@pytest.mark.parametrize("configured", [False, True])
def test_a_declaration_publishes_on_installation_proof_without_running_smoke(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch, configured: bool,
) -> None:
    for name in (
        "TOKEN", "REPOSITORY", "MAX_RUNS", "DEADLINE_SECONDS",
        "SPEND_LIMIT_PREMIUM_REQUESTS",
    ):
        monkeypatch.setenv(f"GIT_LOOPY_SMOKE_{name}", "configured" if configured else "")
    trunk = trunk_repository(tmp_path / "trunk", VERSION, unavailable=True)
    policy = json.loads(
        (trunk / "git-loopy/conformance/release-trust.json").read_text(encoding="utf-8")
    )
    remote, checkout = _remote_checkout_from_trunk(trunk, tmp_path)
    smoke = RecordingSmoke(verdict="blocked")
    installation = RecordingInstallation()
    evidence = tmp_path / "evidence.json"

    outcome = promote_candidate(
        checkout, stable_commit_promotion(),
        workspace=tmp_path / "candidate",
        archive_output=tmp_path / "archive.tar",
        evidence_output=evidence,
        gate_runner=GATE_RUNNER,
        release_service=FakeReleaseService(),
        smoke=smoke,
        installation=installation,
    )

    assert outcome.tag_created is True
    assert f"refs/tags/{TAG}" in _remote_refs(remote)
    assert smoke.proofs == []
    assert not evidence.exists()
    assert len(installation.proofs) == 1
    recorded = json.loads(evidence.with_suffix(".promotion.json").read_text(encoding="utf-8"))
    assert recorded["candidate"]["proof"] == installation.proofs[0]
    assert recorded["unavailable_proofs"] == policy["unavailable_proofs"]
    warning = capsys.readouterr().err
    assert policy["unavailable_proofs"][0]["reason"] in warning
    if configured:
        assert "::warning::" in warning
        assert "inputs are configured" in warning
        assert "declares the smoke unavailable" in warning
        assert any("inputs are configured" in item for item in recorded["warnings"])
    else:
        assert recorded["warnings"] == []


@pytest.mark.parametrize("unavailable", [False, True])
@pytest.mark.parametrize(
    "installation",
    [
        RecordingInstallation(verdict="failed"),
        RecordingInstallation(verdict="blocked"),
        RecordingInstallation(verdict="inconclusive"),
        RecordingInstallation(proof="a-different-candidate"),
        RecordingInstallation(exit_code=1),
        RecordingSmoke(),
    ],
    ids=["failed", "blocked", "inconclusive", "borrowed", "exit-disagrees", "smoke-is-not-installation"],
)
def test_an_installation_that_does_not_prove_the_candidate_never_publishes(
    tmp_path: Path, unavailable: bool, installation: RecordingInstallation,
) -> None:
    trunk = trunk_repository(tmp_path / "trunk", VERSION, unavailable=unavailable)
    remote, checkout = _remote_checkout_from_trunk(trunk, tmp_path)
    smoke = RecordingSmoke()
    service = FakeReleaseService()
    evidence = tmp_path / "evidence.json"

    with pytest.raises(ReleasePromotionError, match="was not published"):
        promote_candidate(
            checkout, stable_commit_promotion(),
            workspace=tmp_path / "candidate",
            archive_output=tmp_path / "archive.tar",
            evidence_output=evidence,
            gate_runner=GATE_RUNNER,
            release_service=service,
            smoke=smoke,
            installation=installation,
        )

    assert smoke.proofs == []
    assert service.create_calls == []
    assert f"refs/tags/{TAG}" not in _remote_refs(remote)
    assert evidence.with_suffix(".installation.json").is_file()


@pytest.mark.parametrize("candidate_declares", [False, True])
def test_only_the_candidates_declaration_selects_the_proof_not_the_later_trunk(
    tmp_path: Path, candidate_declares: bool,
) -> None:
    trunk = trunk_repository(tmp_path / "trunk", VERSION, unavailable=candidate_declares)
    candidate = git(trunk, "rev-parse", "HEAD")
    path = trunk / "git-loopy/conformance/release-trust.json"
    policy = json.loads(path.read_text(encoding="utf-8"))
    if candidate_declares:
        policy.pop("unavailable_proofs")
    else:
        policy["unavailable_proofs"] = [
            {"kind": "release-smoke", "reason": "Only the later trunk declares this", "issue": 756}
        ]
    path.write_text(json.dumps(policy), encoding="utf-8")
    git(trunk, "add", ".")
    git(trunk, "commit", "-qm", "Change policy after the stable candidate")
    remote, checkout = _remote_checkout_from_trunk(trunk, tmp_path)
    service = FakeReleaseService()
    smoke = RecordingSmoke(verdict="blocked")

    def promote():
        return promote_candidate(
            checkout, stable_commit_promotion(commit=candidate),
            workspace=tmp_path / "candidate",
            archive_output=tmp_path / "archive.tar",
            evidence_output=tmp_path / "evidence.json",
            gate_runner=GATE_RUNNER,
            release_service=service,
            smoke=smoke,
            installation=RecordingInstallation(),
        )

    if candidate_declares:
        assert promote().commit == candidate
        assert smoke.proofs == []
        assert f"refs/tags/{TAG}" in _remote_refs(remote)
    else:
        with pytest.raises(ReleasePromotionError, match="release smoke did not pass"):
            promote()
        assert len(smoke.proofs) == 1
        assert service.create_calls == []
        assert f"refs/tags/{TAG}" not in _remote_refs(remote)


@pytest.mark.parametrize("smoke_passes", [True, False])
def test_after_reopen_publication_keeps_order_and_stops_at_the_first_refusal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], smoke_passes: bool
) -> None:
    trunk = trunk_repository(
        tmp_path / "trunk", "0.11.3",
        agents_md=AGENTS_MD.replace("test -s VERSION", "false"),
    )
    # Repair on the prerelease line, then promote the corrected snapshot.
    (trunk / "AGENTS.md").write_text(AGENTS_MD, encoding="utf-8")
    commit_release_version(trunk, "0.11.3-rc.1")
    first = commit_release_version(trunk, "0.11.3")
    second = commit_release_version(trunk, "0.12.0")
    commit_release_version(trunk, "0.13.0-alpha.1")
    remote, checkout = _remote_checkout_from_trunk(trunk, tmp_path)
    service = FakeReleaseService()
    smoke = RecordingSmoke(verdict=PASSED if smoke_passes else "failed")

    def publish():
        return publish_untagged_stable(
            checkout,
            workspace_root=tmp_path / "work",
            gate_runner=GATE_RUNNER,
            release_service=service,
            smoke_for=lambda workspace: smoke,
            installation_for=lambda workspace: RecordingInstallation(),
        )

    if smoke_passes:
        outcomes = publish()
        assert [(outcome.tag, outcome.commit) for outcome in outcomes] == [
            ("v0.11.3", first), ("v0.12.0", second)
        ]
        assert remote_git(remote, "rev-parse", "v0.11.3^{commit}") == first
        assert remote_git(remote, "rev-parse", "v0.12.0^{commit}") == second
    else:
        with pytest.raises(ReleasePromotionError, match="v0.11.3 was not published"):
            publish()
        assert len(smoke.proofs) == 1
        assert service.create_calls == []
        assert not any(ref.startswith("refs/tags/") for ref in _remote_refs(remote))
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    "smoke",
    [
        RecordingSmoke(verdict="blocked", exit_code=2),
        RecordingSmoke(verdict="failed"),
        RecordingSmoke(verdict="inconclusive", exit_code=3),
        RecordingSmoke(hosts=("local",)),
        RecordingSmoke(proof="not-this-candidate"),
    ],
    ids=["blocked", "failed", "inconclusive", "skipped-host", "other-proof"],
)
def test_a_smoke_that_does_not_prove_this_candidate_publishes_nothing(
    tmp_path: Path, smoke: RecordingSmoke
) -> None:
    """Missing, failed, or borrowed proof is a refusal, not a tag."""
    trunk = trunk_repository(tmp_path / "trunk", VERSION)
    remote, checkout = _remote_checkout_from_trunk(trunk, tmp_path)
    service = FakeReleaseService()

    with pytest.raises(ReleasePromotionError, match="was not published"):
        promote_candidate(
            checkout,
            stable_commit_promotion(),
            workspace=tmp_path / "candidate",
            archive_output=tmp_path / "git-loopy-source.tar",
            evidence_output=tmp_path / "evidence.json",
            gate_runner=GATE_RUNNER,
            release_service=service,
            smoke=smoke,
            installation=RecordingInstallation(),
            distribution_mode=SOURCE_ONLY,
        )

    assert f"refs/tags/{TAG}" not in _remote_refs(remote)
    assert service.create_calls == []
    assert service.releases == {}


def test_an_unreadable_release_host_refuses_before_any_tag_is_pushed(
    tmp_path: Path,
) -> None:
    """A host that cannot be read is not a reason to expose the tag anyway."""
    trunk = trunk_repository(tmp_path / "trunk", VERSION)
    remote, checkout = _remote_checkout_from_trunk(trunk, tmp_path)
    service = FakeReleaseService(fail_view="release host is down")

    with pytest.raises(ReleasePromotionError, match="could not say whether"):
        promote_candidate(
            checkout,
            stable_commit_promotion(),
            workspace=tmp_path / "candidate",
            archive_output=tmp_path / "git-loopy-source.tar",
            evidence_output=tmp_path / "evidence.json",
            gate_runner=GATE_RUNNER,
            release_service=service,
            smoke=RecordingSmoke(),
            installation=RecordingInstallation(),
            distribution_mode=SOURCE_ONLY,
        )

    assert f"refs/tags/{TAG}" not in _remote_refs(remote)
    assert service.create_calls == []


def test_a_reopen_withdraws_the_old_stable_commit_not_its_repromotion(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    trunk = trunk_repository(tmp_path / "trunk", "0.11.3")
    for version in ("0.11.3-rc.1", "0.11.3"):
        write_release_metadata(trunk, version)
        git(trunk, "add", ".")
        git(trunk, "commit", "-qm", f"Declare {version}")
    candidate = git(trunk, "rev-parse", "HEAD")

    assert untagged_stable_commits(trunk) == (candidate,)
    assert capsys.readouterr().err == ""


def test_a_reopen_nobody_re_promotes_publishes_nothing_and_names_the_withdrawn(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    trunk = trunk_repository(tmp_path / "trunk", "0.11.3")
    withdrawn = git(trunk, "rev-parse", "HEAD")
    commit_release_version(trunk, "0.12.0-alpha.1")
    also_withdrawn = commit_release_version(trunk, "0.11.3")
    write_release_metadata(trunk, "0.11.3-rc.1")
    git(trunk, "add", ".")
    git(trunk, "commit", "-qm", "Reopen 0.11.3")

    assert untagged_stable_commits(trunk) == ()
    assert capsys.readouterr().err == ""
    assert main(
        [
            "--repository-root", str(trunk),
            "--workspace", str(tmp_path / "w"),
            "--archive-output", str(tmp_path / "a.tar"),
            "--evidence-output", str(tmp_path / "e.json"),
            "--distribution-mode", SOURCE_ONLY,
            "--publish-untagged-stable",
        ]
    ) == 0
    output = capsys.readouterr()
    assert output.out == "no untagged stable Release on the trunk; nothing to publish\n"
    assert output.err.count(f"stable commit {withdrawn} ") == 1
    assert output.err.count(f"stable commit {also_withdrawn} ") == 1
    assert not (tmp_path / "w").exists()
    assert git(trunk, "tag", "--list") == ""


@pytest.mark.parametrize("trigger", ["--publish-untagged-stable", "--stable-commit"])
def test_a_promotion_command_names_withdrawals_once_before_a_refusal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], trigger: str,
) -> None:
    trunk = trunk_repository(tmp_path / "trunk", "0.11.3")
    withdrawn = git(trunk, "rev-parse", "HEAD")
    commit_release_version(trunk, "0.11.3-rc.1")
    (trunk / "git-loopy/conformance/event-schema.json").write_text(
        '{"contract_version": "99.0"}\n', encoding="utf-8"
    )
    commit_release_version(trunk, "0.11.3")

    status = main([
        "--repository-root", str(trunk),
        "--workspace", str(tmp_path / "work"),
        "--archive-output", str(tmp_path / "source.tar"),
        "--evidence-output", str(tmp_path / "evidence.json"),
        "--distribution-mode", SOURCE_ONLY,
        trigger,
    ])

    output = capsys.readouterr()
    assert status == 1
    assert output.out == ""
    assert output.err.count(f"stable commit {withdrawn} ") == 1
    assert "no other Conformance fixture" in output.err
    assert git(trunk, "tag", "--list") == ""


def test_a_later_stable_value_of_the_same_version_withdraws_nothing(
    tmp_path: Path,
) -> None:
    trunk = trunk_repository(tmp_path / "trunk", "0.11.3")
    first = git(trunk, "rev-parse", "HEAD")
    (trunk / "VERSION").write_text("0.11.3", encoding="utf-8")
    git(trunk, "commit", "-aqm", "Restore stable VERSION")
    second = git(trunk, "rev-parse", "HEAD")

    assert untagged_stable_commits(trunk) == (first, second)


def test_a_stable_commit_buried_under_a_later_prerelease_is_still_the_candidate(
    tmp_path: Path,
) -> None:
    """Inspecting only the head would drop the stable Release the trunk promised."""
    trunk = trunk_repository(tmp_path / "trunk", VERSION)
    stable = git(trunk, "rev-parse", "HEAD")
    from tests.release_fixtures import write_release_metadata

    write_release_metadata(trunk, "0.12.0-alpha.1")
    (trunk / "docs/releases/v0.12.0-alpha.1.md").write_text(
        "# git-loopy 0.12.0-alpha.1\n\nLater advance.\n", encoding="utf-8"
    )
    git(trunk, "add", ".")
    git(trunk, "commit", "-qm", "chore(release): advance Release line to 0.12.0-alpha.1")
    assert git(trunk, "rev-parse", "HEAD") != stable

    assert untagged_stable_commits(trunk) == (stable,)


def test_the_buried_stable_commit_is_what_gets_published_not_the_head(
    tmp_path: Path,
) -> None:
    """Both triggers share this walk: a later prerelease must not hide the stable one."""
    trunk = trunk_repository(tmp_path / "trunk", VERSION)
    stable = git(trunk, "rev-parse", "HEAD")
    from tests.release_fixtures import write_release_metadata

    write_release_metadata(trunk, "0.12.0-alpha.1")
    (trunk / "docs/releases/v0.12.0-alpha.1.md").write_text(
        "# git-loopy 0.12.0-alpha.1\n\nLater advance.\n", encoding="utf-8"
    )
    git(trunk, "add", ".")
    git(trunk, "commit", "-qm", "chore(release): advance Release line to 0.12.0-alpha.1")
    remote, checkout = _remote_checkout_from_trunk(trunk, tmp_path)
    service = FakeReleaseService()

    outcomes = publish_untagged_stable(
        checkout,
        workspace_root=tmp_path / "work",
        gate_runner=GATE_RUNNER,
        release_service=service,
        smoke_for=lambda _workspace: RecordingSmoke(),
        installation_for=lambda _workspace: RecordingInstallation(),
    )

    assert [outcome.tag for outcome in outcomes] == [TAG]
    assert outcomes[0].commit == stable
    assert remote_git(remote, "rev-parse", f"refs/tags/{TAG}^{{commit}}") == stable
    assert "v0.12.0-alpha.1" not in _remote_refs(remote)


def test_an_archive_rewritten_after_the_smoke_publishes_nothing(tmp_path: Path) -> None:
    """Changed content invalidates the proof. The smoke cannot be borrowed for it."""
    trunk = trunk_repository(tmp_path / "trunk", VERSION)
    remote, checkout = _remote_checkout_from_trunk(trunk, tmp_path)
    archive = tmp_path / "git-loopy-source.tar"

    class _RewritingSmoke(RecordingSmoke):
        def prove(self, publication_input, *, evidence_output: Path) -> int:
            code = super().prove(publication_input, evidence_output=evidence_output)
            archive.write_bytes(b"not the proved archive")
            return code

    with pytest.raises(ReleasePromotionError, match="candidate changed after it was proved"):
        promote_candidate(
            checkout,
            stable_commit_promotion(),
            workspace=tmp_path / "candidate",
            archive_output=archive,
            evidence_output=tmp_path / "evidence.json",
            gate_runner=GATE_RUNNER,
            release_service=FakeReleaseService(),
            smoke=_RewritingSmoke(),
            installation=RecordingInstallation(),
            distribution_mode=SOURCE_ONLY,
        )

    assert f"refs/tags/{TAG}" not in _remote_refs(remote)


def test_a_retry_of_the_same_proved_snapshot_publishes_nothing_again(
    tmp_path: Path,
) -> None:
    trunk = trunk_repository(tmp_path / "trunk", VERSION)
    remote, checkout = _remote_checkout_from_trunk(trunk, tmp_path)
    service = FakeReleaseService()
    kwargs = dict(
        gate_runner=GATE_RUNNER,
        release_service=service,
        smoke=RecordingSmoke(),
        installation=RecordingInstallation(),
        distribution_mode=SOURCE_ONLY,
    )
    first = promote_candidate(
        checkout,
        stable_commit_promotion(),
        workspace=tmp_path / "first",
        archive_output=tmp_path / "first.tar",
        evidence_output=tmp_path / "first.json",
        **kwargs,
    )
    tag_object = _remote_refs(remote)[f"refs/tags/{TAG}"]
    service.create_calls.clear()

    second = promote_candidate(
        checkout,
        stable_commit_promotion(),
        workspace=tmp_path / "second",
        archive_output=tmp_path / "second.tar",
        evidence_output=tmp_path / "second.json",
        **kwargs,
    )

    assert second.already_published is True
    assert second.commit == first.commit
    assert _remote_refs(remote)[f"refs/tags/{TAG}"] == tag_object
    assert service.create_calls == []


def test_a_release_write_whose_response_was_lost_is_resolved_by_readback(
    tmp_path: Path,
) -> None:
    """An unanswered create is not failure and not a second tag."""
    trunk = trunk_repository(tmp_path / "trunk", VERSION)
    remote, checkout = _remote_checkout_from_trunk(trunk, tmp_path)
    service = FakeReleaseService(fail_create="response lost", create_lands=True)

    outcome = promote_candidate(
        checkout,
        stable_commit_promotion(),
        workspace=tmp_path / "candidate",
        archive_output=tmp_path / "git-loopy-source.tar",
        evidence_output=tmp_path / "evidence.json",
        gate_runner=GATE_RUNNER,
        release_service=service,
        smoke=RecordingSmoke(),
        installation=RecordingInstallation(),
        distribution_mode=SOURCE_ONLY,
    )

    assert outcome.release_created is True
    assert _remote_refs(remote)[f"refs/tags/{TAG}"]
    assert service.releases[TAG].name == release_title(VERSION)
    assert service.releases[TAG].assets == ()


def test_a_promotion_that_is_not_source_only_is_refused_before_it_rehearses(
    tmp_path: Path,
) -> None:
    service = FakeReleaseService()

    with pytest.raises(ReleasePromotionError, match="source-only"):
        promote_candidate(
            tmp_path,
            stable_commit_promotion(commit="abc"),
            workspace=tmp_path / "candidate",
            archive_output=tmp_path / "archive.tar",
            evidence_output=tmp_path / "evidence.json",
            gate_runner=GATE_RUNNER,
            release_service=service,
            smoke=RecordingSmoke(),
            installation=RecordingInstallation(),
            distribution_mode="artifact-bearing",
        )

    assert service.create_calls == []
    assert not (tmp_path / "candidate").exists()


def test_missing_smoke_credentials_refuse_before_any_tag_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing inputs cannot authorize the undeclared path."""
    trunk = trunk_repository(tmp_path / "trunk", VERSION)
    from types import SimpleNamespace

    def installation_main(argv):
        publication = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
        return RecordingInstallation().prove(
            SimpleNamespace(
                proof=publication["proof"],
                version=publication["version"],
                archive_path=Path(publication["archive_path"]),
                payload=lambda: publication,
            ),
            evidence_output=Path(argv[5]),
        )

    monkeypatch.setattr("git_loopy.release_installation.main", installation_main)
    for name in (
        "GIT_LOOPY_SMOKE_TOKEN",
        "GIT_LOOPY_SMOKE_REPOSITORY",
        "GIT_LOOPY_SMOKE_MAX_RUNS",
        "GIT_LOOPY_SMOKE_DEADLINE_SECONDS",
        "GIT_LOOPY_SMOKE_SPEND_LIMIT_PREMIUM_REQUESTS",
        "GH_TOKEN",
        "GITHUB_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)

    code = main(
        [
            "--repository-root",
            str(trunk),
            "--workspace",
            str(tmp_path / "work"),
            "--archive-output",
            str(tmp_path / "archive.tar"),
            "--evidence-output",
            str(tmp_path / "evidence.json"),
            "--distribution-mode",
            "source-only",
            "--publish-untagged-stable",
        ]
    )

    assert code == 1
    assert git(trunk, "tag", "--list") == ""
    evidence = tmp_path / "work" / f"evidence-{git(trunk, 'rev-parse', 'HEAD')}.json"
    # The stable commit is not HEAD: the fixture's last commit is the stable one,
    # so the evidence path uses that commit.
    assert evidence.is_file()
    assert json.loads(evidence.read_text(encoding="utf-8"))["verdict"] == "blocked"


@pytest.mark.parametrize(
    ("defect", "diagnostic"),
    [
        ("unknown", "unknown kind"),
        ("malformed", "unavailable_proofs"),
        ("invalid-json", "cannot read trust policy"),
        ("invalid-utf8", "cannot read trust policy"),
        ("missing", "trust policy must be committed"),
        ("artifact-bearing", "Inconsistent distribution mode"),
    ],
)
def test_a_committed_policy_refusal_precedes_smoke_and_publication(
    tmp_path: Path, defect: str, diagnostic: str,
) -> None:
    trunk = trunk_repository(tmp_path / "trunk", VERSION, unavailable=True)
    policy_path = trunk / "git-loopy/conformance/release-trust.json"
    document = json.loads(policy_path.read_text(encoding="utf-8"))
    if defect == "unknown":
        document["unavailable_proofs"][0]["kind"] = "unknown-proof"
    elif defect == "malformed":
        document["unavailable_proofs"][0].pop("issue")
    elif defect == "artifact-bearing":
        document["distribution_mode"] = "artifact-bearing"
    policy_path.write_text(json.dumps(document), encoding="utf-8")
    if defect == "invalid-json":
        policy_path.write_bytes(b"{")
    elif defect == "invalid-utf8":
        policy_path.write_bytes(b"\xff")
    elif defect == "missing":
        policy_path.unlink()
    _commit_policy_before_release(trunk)
    remote, checkout = _remote_checkout_from_trunk(trunk, tmp_path)
    service = FakeReleaseService()
    smoke = RecordingSmoke()

    with pytest.raises(ReleasePromotionError, match=diagnostic):
        promote_candidate(
            checkout,
            stable_commit_promotion(),
            workspace=tmp_path / "candidate",
            archive_output=tmp_path / "archive.tar",
            evidence_output=tmp_path / "evidence.json",
            gate_runner=GATE_RUNNER,
            release_service=service,
            smoke=smoke,
            installation=RecordingInstallation(),
            distribution_mode=SOURCE_ONLY,
        )

    assert smoke.proofs == []
    assert service.create_calls == []
    assert service.releases == {}
    assert f"refs/tags/{TAG}" not in _remote_refs(remote)


def _commit_policy_before_release(trunk: Path) -> None:
    """A policy edit precedes the Release commit, which may only move versions."""
    path = trunk / "git-loopy/conformance/release-trust.json"
    content = path.read_bytes() if path.exists() else None
    release_commit = git(trunk, "rev-parse", "HEAD")
    git(trunk, "reset", "--hard", "HEAD^")
    if content is None:
        path.unlink()
    else:
        path.write_bytes(content)
    git(trunk, "add", ".")
    git(trunk, "commit", "--amend", "--no-edit", "-q")
    git(trunk, "cherry-pick", release_commit)


def _remote_checkout_from_trunk(trunk: Path, tmp_path: Path) -> tuple[Path, Path]:
    """A bare remote carrying ``trunk``, and a checkout that publishes to it."""
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    checkout = tmp_path / "publication"
    git(tmp_path, "clone", "-q", "--no-tags", str(trunk), str(checkout))
    git(checkout, "remote", "remove", "origin")
    git(checkout, "remote", "add", "origin", str(remote))
    git(checkout, "config", "user.name", "Release Promotion")
    git(checkout, "config", "user.email", "release-promotion@example.invalid")
    git(checkout, "push", "-q", "origin", "HEAD:refs/heads/main")
    return remote, checkout
