"""The external Skill catalog is pinned, acquirable, and provable offline (#337).

`bradcstevens/git-loopy-skills` is the source of record for git-loopy's workflow
Skill catalog, and `git_loopy/skill_source.json` records the exact revision this
repository stands behind. These guards hold three lines:

* the committed pin is *immutable* — a full commit SHA, never a branch or tag —
  so no maintenance or Release path can drift under a floating ref;
* one documented command acquires exactly that revision and refuses it with a
  distinct, named failure for a wrong revision, a dirty checkout, an invalid
  Skill layout, or missing licence/provenance material;
* none of it needs the live network. Acquisition is exercised against a real
  git remote built in ``tmp_path`` and served over ``file://``, so the normal
  Python suite proves the real fetch/checkout path without leaving the machine.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from dataclasses import replace
from importlib.resources import files
from pathlib import Path

import pytest

from git_loopy import skill_source
from git_loopy.skill_source import (
    LicensePin,
    SkillSourceAcquisitionError,
    SkillSourceError,
    SkillSourceLayoutError,
    SkillSourcePin,
    SkillSourcePinError,
    SkillSourceProvenanceError,
    SkillSourceRevisionError,
    acquire_skill_source,
    main,
    read_skill_source_pin,
    validate_skill_source,
)

pytestmark = pytest.mark.skipif(
    shutil.which("git") is None, reason="git is required to acquire a pinned revision"
)

_LICENSE = """MIT License

Copyright (c) 2026 Upstream Author

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software, to deal in the Software without restriction.
"""


#: The digest of the pristine licence every fixture upstream is built with, so
#: a pin keeps naming the *intended* notice even when a test then damages it.
_LICENSE_SHA256 = hashlib.sha256(_LICENSE.encode("utf-8")).hexdigest()


def _git(root: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=str(root),
        capture_output=True,
        text=True,
        check=True,
    )
    return completed.stdout.strip()


def _write_skill(skills_dir: Path, name: str, *, declared: str | None = None) -> None:
    skill = skills_dir / name
    skill.mkdir(parents=True, exist_ok=True)
    (skill / "SKILL.md").write_text(
        "---\n"
        f"name: {declared or name}\n"
        f"description: The {name} Skill, used when testing acquisition.\n"
        "---\n\n"
        f"# {name}\n",
        encoding="utf-8",
    )


def _build_upstream(root: Path, *, skills: tuple[str, ...] = ("tdd", "triage")) -> str:
    """A real upstream repository, served to the acquisition path over file://."""
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "--quiet", "-b", "main")
    _git(root, "config", "user.name", "Skill Source Test")
    _git(root, "config", "user.email", "skill-source-test@example.invalid")
    _git(root, "config", "commit.gpgsign", "false")
    (root / "LICENSE").write_text(_LICENSE, encoding="utf-8")
    (root / "README.md").write_text("# upstream catalog\n", encoding="utf-8")
    for name in skills:
        _write_skill(root / "skills", name)
    _git(root, "add", "-A")
    _git(root, "commit", "--quiet", "-m", "publish the catalog")
    return _git(root, "rev-parse", "HEAD")


def _pin_for(upstream: Path, revision: str) -> SkillSourcePin:
    return SkillSourcePin(
        schema_version=1,
        repository="example/upstream-skills",
        url=f"file://{upstream}",
        revision=revision,
        skills_directory="skills",
        license=LicensePin(
            spdx_id="MIT",
            path="LICENSE",
            sha256=_LICENSE_SHA256,
            required_text=("MIT License", "Copyright (c) 2026 Upstream Author"),
        ),
        provenance_paths=("README.md",),
    )


@pytest.fixture
def upstream(tmp_path: Path) -> tuple[Path, SkillSourcePin]:
    root = tmp_path / "upstream"
    revision = _build_upstream(root)
    return root, _pin_for(root, revision)


# ---------------------------------------------------------------------------
# The committed pin
# ---------------------------------------------------------------------------


def test_committed_pin_names_the_external_catalog_at_an_immutable_revision() -> None:
    pin = read_skill_source_pin()

    assert pin.repository == "bradcstevens/git-loopy-skills"
    assert pin.url == "https://github.com/bradcstevens/git-loopy-skills.git"
    assert len(pin.revision) == 40
    assert pin.revision == pin.revision.lower()
    assert pin.license.spdx_id == "MIT"
    assert pin.license.path == "LICENSE"
    assert pin.provenance_paths


def test_committed_pin_ships_inside_the_package() -> None:
    """A released artifact can always say which revision it installs."""
    assert skill_source.PIN_PATH.parent.name == "git_loopy"
    assert skill_source.PIN_PATH.is_file()
    # Resolved the way `init` resolves its other package data, so the pin is
    # readable from a checkout-free install rather than only from a source tree.
    packaged = Path(str(files("git_loopy") / "skill_source.json"))
    assert packaged.is_file()
    assert read_skill_source_pin(packaged).revision == read_skill_source_pin().revision


@pytest.mark.parametrize("directory", [None, "profiles", "catalog/profiles"])
def test_pin_optionally_names_a_profile_directory(
    tmp_path: Path, directory: str | None
) -> None:
    before = skill_source.PIN_PATH.read_bytes()
    raw = json.loads(before)
    raw["schema_version"] = 1
    raw.pop("profiles_directory")
    if directory is not None:
        raw["profiles_directory"] = directory
    path = tmp_path / "pin.json"
    path.write_text(json.dumps(raw), encoding="utf-8")

    pin = read_skill_source_pin(path)

    assert pin.profiles_directory == directory
    assert skill_source.PIN_PATH.read_bytes() == before


def test_schema_two_requires_a_profile_directory(tmp_path: Path) -> None:
    raw = json.loads(skill_source.PIN_PATH.read_text())
    assert raw["schema_version"] == 2
    assert raw.pop("profiles_directory") == "profiles"
    path = tmp_path / "pin.json"
    path.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(SkillSourcePinError, match="profiles_directory"):
        read_skill_source_pin(path)


# ---------------------------------------------------------------------------
# The architectural and provenance guidance the pin exists to make checkable
# ---------------------------------------------------------------------------


def _repo_root() -> Path | None:
    """First ancestor holding both ``docs/adr/`` and ``GLOSSARY.md`` (else None)."""
    for parent in Path(__file__).resolve().parents:
        if (parent / "docs" / "adr").is_dir() and (parent / "GLOSSARY.md").is_file():
            return parent
    return None


def _doc(relative: str) -> str:
    root = _repo_root()
    if root is None:  # pragma: no cover - installed wheel, no source checkout
        pytest.skip("no source checkout to read documentation from")
    path = root / relative
    assert path.is_file(), f"{relative} is missing"
    return path.read_text(encoding="utf-8")


def test_the_adr_states_the_source_of_record_and_its_validation() -> None:
    adr = _doc("docs/adr/0023-pinned-external-skill-catalog.md")

    assert "**Status:** accepted" in adr
    assert "bradcstevens/git-loopy-skills` is the source of record" in adr
    assert skill_source.ACQUIRE_COMMAND in adr


def test_the_adr_marks_the_vendored_fallback_as_superseded() -> None:
    """A reader must not follow the retired half as if it still held."""
    adr = _doc("docs/adr/0023-pinned-external-skill-catalog.md")

    assert "0025-installed-skill-catalog.md" in adr
    assert "Superseded in part" in adr
    assert "ships no vendored" in adr


def test_the_superseding_adr_states_where_the_catalog_is_installed() -> None:
    adr = _doc("docs/adr/0025-installed-skill-catalog.md")

    assert "**Status:** accepted" in adr
    assert "carries **no Skills**" in adr
    assert "<config-home>/git-loopy/skills/" in adr
    # The two moments an install happens, and the offline rule.
    assert "before it collects anything" in adr
    assert "refreshes the install from the pin" in adr
    assert "warning, not a failure" in adr


def test_the_operator_guidance_documents_the_one_command() -> None:
    guidance = _doc("docs/skill-catalog-source.md")

    assert skill_source.ACQUIRE_COMMAND in guidance
    assert "bradcstevens/git-loopy-skills" in guidance
    assert "adr/0023-pinned-external-skill-catalog.md" in guidance
    assert "adr/0025-installed-skill-catalog.md" in guidance
    for failure in ("Wrong revision", "Invalid Skill layout", "Missing licence"):
        assert failure in guidance


def test_the_operator_guidance_states_the_installed_location() -> None:
    """An operator can find the catalog that actually runs."""
    guidance = _doc("docs/skill-catalog-source.md")

    assert "git-loopy ships no Skills" in guidance
    assert "<config-home>/git-loopy/skills/" in guidance
    assert "`.copilot/skills/` is **not** read" in guidance


def test_the_notice_names_the_pinned_source_of_record() -> None:
    """Provenance points at the pin rather than repeating a revision beside it."""
    notice = _doc("git-loopy/python/git_loopy/THIRD_PARTY_LICENSES.txt")
    pin = read_skill_source_pin()

    assert "bradcstevens/git-loopy-skills" in notice
    assert "skill_source.json" in notice
    assert pin.revision not in notice, (
        "the notice must reference the pin, not copy the revision into a second "
        "place that can drift away from it"
    )


def test_the_notice_identifies_the_packaged_catalog_snapshot_and_both_mit_notices() -> None:
    """The packaged third-party notice names the Catalog snapshot and both MIT notices."""
    notice = _doc("git-loopy/python/git_loopy/THIRD_PARTY_LICENSES.txt")

    assert "Catalog snapshot" in notice
    assert "Copyright (c) 2026 Brad Stevens" in notice
    assert "https://github.com/mattpocock/skills" in notice
    assert "Copyright (c) 2026 Matt Pocock" in notice
    assert "vendor" not in notice.lower()


@pytest.mark.parametrize(
    "revision",
    ["main", "v1.0.0", "9f2222f", "9F2222F7520EEFEC43427C8370808C0A743A8BED", ""],
)
def test_a_pin_that_is_not_a_full_commit_sha_is_refused(
    tmp_path: Path, revision: str
) -> None:
    """No maintenance or Release path may rest on a floating ref."""
    raw = json.loads(skill_source.PIN_PATH.read_text(encoding="utf-8"))
    raw["revision"] = revision
    path = tmp_path / "skill_source.json"
    path.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(SkillSourcePinError) as excinfo:
        read_skill_source_pin(path)

    assert "40-character commit SHA" in str(excinfo.value) or "non-empty" in str(
        excinfo.value
    )


@pytest.mark.parametrize(
    ("mutation", "expected"),
    [
        ({"schema_version": 3}, "schema_version"),
        ({"url": "git@github.com:bradcstevens/git-loopy-skills.git"}, "https"),
        ({"skills_directory": "../skills"}, "relative path"),
        ({"profiles_directory": "../profiles"}, "profiles_directory"),
        ({"profiles_directory": "/profiles"}, "profiles_directory"),
        ({"profiles_directory": ""}, "profiles_directory"),
        ({"profiles_directory": None}, "profiles_directory"),
        ({"profiles_directory": []}, "profiles_directory"),
        (
            {
                "license": {
                    "spdx_id": "MIT",
                    "path": "/etc/passwd",
                    "sha256": "0" * 64,
                    "required_text": ["x"],
                }
            },
            "relative path",
        ),
        (
            {
                "license": {
                    "spdx_id": "MIT",
                    "path": "LICENSE",
                    "sha256": "0" * 64,
                    "required_text": [],
                }
            },
            "required_text",
        ),
        (
            {
                "license": {
                    "spdx_id": "MIT",
                    "path": "LICENSE",
                    "sha256": "not-a-digest",
                    "required_text": ["x"],
                }
            },
            "SHA-256 digest",
        ),
        ({"provenance_paths": []}, "provenance path"),
        ({"repository": ""}, "repository"),
    ],
)
def test_a_malformed_pin_is_refused_by_name(
    tmp_path: Path, mutation: dict[str, object], expected: str
) -> None:
    raw = json.loads(skill_source.PIN_PATH.read_text(encoding="utf-8"))
    raw.update(mutation)
    path = tmp_path / "skill_source.json"
    path.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(SkillSourcePinError) as excinfo:
        read_skill_source_pin(path)

    assert expected in str(excinfo.value)


def test_an_unreadable_or_unparsable_pin_is_refused(tmp_path: Path) -> None:
    missing = tmp_path / "absent.json"
    with pytest.raises(SkillSourcePinError, match="cannot read"):
        read_skill_source_pin(missing)

    malformed = tmp_path / "malformed.json"
    malformed.write_text("{not json", encoding="utf-8")
    with pytest.raises(SkillSourcePinError, match="malformed"):
        read_skill_source_pin(malformed)


# ---------------------------------------------------------------------------
# Acquisition — a real git fetch/checkout, over file://, with no live network
# ---------------------------------------------------------------------------


def _seed_live_root_candidate(root: Path, skills: tuple[str, ...] = ("tdd", "triage", "code-review", "to-tickets")) -> None:
    """Seed a disposable combined-checkout root with live `skills/`, `profiles/`, `LICENSE` and `README.md`."""
    dual_notice = (
        "MIT License\n\n"
        "Copyright (c) 2026 Brad Stevens\n\n"
        "The above copyright notice and this permission notice shall be included in all\n"
        "copies or substantial portions of the Software.\n\n"
        "Portions derived from https://github.com/mattpocock/skills\n"
        "Copyright (c) 2026 Matt Pocock\n"
    )
    (root / "docs" / "adr").mkdir(parents=True, exist_ok=True)
    (root / "GLOSSARY.md").write_text("# Glossary\n", encoding="utf-8")
    (root / "LICENSE").write_text(dual_notice, encoding="utf-8")
    all_names = sorted(set(skills) | {"tdd", "code-review", "diagnosing-bugs", "to-tickets", "setup-git-loopy-skills", "wayfinder"})
    for name in all_names:
        _write_skill(root / "skills", name)
        (root / "skills" / name / "LICENSE").write_text(dual_notice, encoding="utf-8")
    from git_loopy.labels import TRIAGE_ROLES

    rows = "\n".join(f"| `{spec.role}` | `{spec.name}` | meaning |" for spec in TRIAGE_ROLES)
    (root / "skills" / "setup-git-loopy-skills" / "triage-labels.md").write_text(
        "# Triage Labels\n\n| Role | Label | Meaning |\n| --- | --- | --- |\n" + rows + "\n",
        encoding="utf-8",
    )
    profiles = root / "profiles"
    profiles.mkdir(parents=True, exist_ok=True)
    for key in ("planning", "review", "implementation", "bugfix", "test", "docs", "chore"):
        if key == "planning":
            req = "  - to-tickets\n"
            access = "full"
        elif key == "review":
            req = "  - code-review\n"
            access = "read-only"
        elif key == "bugfix":
            req = "  - diagnosing-bugs\n  - tdd\n"
            access = "full"
        elif key in ("implementation", "test"):
            req = "  - tdd\n"
            access = "full"
        else:
            req = ""
            access = "full"
        req_block = f"\n{req}" if req else " []\n"
        (profiles / f"{key}.md").write_text(
            f"---\nrequired-skills:{req_block}permitted-skills: []\naccess: {access}\n---\n# {key}\n",
            encoding="utf-8",
        )
    (root / "README.md").write_text(
        "".join(f"| [`/{name}`](https://example.invalid/{name}) | doc |\n" for name in all_names),
        encoding="utf-8",
    )


def _run_catalog_check(
    check: str, root: Path, pin: SkillSourcePin, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests import test_labels, test_prompt_metadata, test_skill_reference_routing

    monkeypatch.setattr(skill_source, "read_skill_source_pin", lambda: pin)
    monkeypatch.setattr(test_prompt_metadata, "_repo_root", lambda: root)
    monkeypatch.setattr(test_labels, "__file__", str(root / "git-loopy" / "python" / "tests" / "test_labels.py"))
    (root / "git-loopy" / "python" / "tests").mkdir(parents=True, exist_ok=True)
    (root / "docs" / "adr").mkdir(parents=True, exist_ok=True)
    if not (root / "GLOSSARY.md").exists():
        (root / "GLOSSARY.md").write_text("# Glossary\n", encoding="utf-8")
    if check == "routing":
        test_skill_reference_routing.test_every_documented_skill_exists_in_the_pinned_catalog(root)
    elif check == "labels":
        test_labels.test_the_template_setup_writes_into_a_consumer_repo_parses(
            root / "consumer"
        )
    else:
        assert check == "profiles"
        test_prompt_metadata.test_every_required_skill_exists_at_the_pinned_revision()


@pytest.mark.parametrize("check", ["routing", "labels", "profiles"])
def test_catalog_checks_fail_closed_when_live_root_inputs_are_missing_even_with_cached_acquisition(
    tmp_path: Path, upstream: tuple[Path, SkillSourcePin],
    monkeypatch: pytest.MonkeyPatch, check: str,
) -> None:
    """Missing authoritative root inputs fail closed and never skip or pass from `.git-loopy/skill-source` (#1076)."""
    from git_loopy.skill_candidate import CandidateCheckoutError

    _, pin = upstream
    # Even if an old cached acquisition exists at `.git-loopy/skill-source`, missing root `skills/` fails!
    acquire_skill_source(pin, tmp_path / skill_source.DEFAULT_CHECKOUT)

    with pytest.raises(CandidateCheckoutError, match="no Skill directory"):
        _run_catalog_check(check, tmp_path, pin, monkeypatch)


@pytest.mark.parametrize("check", ["routing", "labels", "profiles"])
@pytest.mark.parametrize(
    ("break_it", "expected"),
    [
        (lambda root: (root / "skills" / "tdd" / "SKILL.md").unlink(), "has no SKILL.md"),
        (lambda root: (root / "LICENSE").unlink(), "missing required LICENSE"),
        (lambda root: (root / "profiles" / "review.md").unlink(), "review.md \\[profile-set\\]"),
    ],
)
def test_catalog_checks_fail_on_broken_live_root_inputs(
    tmp_path: Path, upstream: tuple[Path, SkillSourcePin],
    monkeypatch: pytest.MonkeyPatch, check: str,
    break_it, expected: str,
) -> None:
    from git_loopy.skill_candidate import CandidateCheckoutError

    _, pin = upstream
    _seed_live_root_candidate(tmp_path)
    break_it(tmp_path)

    with pytest.raises(CandidateCheckoutError, match=expected):
        _run_catalog_check(check, tmp_path, pin, monkeypatch)


@pytest.mark.parametrize(
    ("extra_documented", "drop_documented", "failure"),
    [
        ((), (), None),
        (("absent-skill",), (), "documented in README.md but absent"),
        ((), ("tdd",), "front door's table"),
    ],
)
def test_catalog_routing_checks_both_directions_against_live_root_skills(
    tmp_path: Path, upstream: tuple[Path, SkillSourcePin],
    monkeypatch: pytest.MonkeyPatch,
    extra_documented: tuple[str, ...],
    drop_documented: tuple[str, ...],
    failure: str | None,
) -> None:
    _, pin = upstream
    _seed_live_root_candidate(tmp_path)
    names = [
        p.name for p in sorted((tmp_path / "skills").iterdir())
        if p.is_dir() and p.name not in drop_documented
    ] + list(extra_documented)
    (tmp_path / "README.md").write_text(
        "".join(f"| [`/{name}`](https://example.invalid/{name}) | doc |\n" for name in names),
        encoding="utf-8",
    )

    if failure is None:
        _run_catalog_check("routing", tmp_path, pin, monkeypatch)
    else:
        with pytest.raises(AssertionError, match=failure):
            _run_catalog_check("routing", tmp_path, pin, monkeypatch)


def test_acquisition_checks_out_exactly_the_pinned_revision(
    tmp_path: Path, upstream: tuple[Path, SkillSourcePin]
) -> None:
    _, pin = upstream
    destination = tmp_path / "checkout"

    acquire_skill_source(pin, destination)

    assert _git(destination, "rev-parse", "HEAD") == pin.revision
    checkout = validate_skill_source(pin, destination)
    assert checkout.revision == pin.revision
    assert checkout.skills == ("tdd", "triage")


def test_acquisition_is_idempotent(
    tmp_path: Path, upstream: tuple[Path, SkillSourcePin]
) -> None:
    _, pin = upstream
    destination = tmp_path / "checkout"

    acquire_skill_source(pin, destination)
    acquire_skill_source(pin, destination)

    assert validate_skill_source(pin, destination).revision == pin.revision


@pytest.mark.parametrize("profiles_pinned", [False, True])
def test_only_a_pin_naming_profiles_requires_them_to_validate_before_install(
    tmp_path: Path, upstream: tuple[Path, SkillSourcePin], profiles_pinned: bool
) -> None:
    from git_loopy.skill_install import (
        SkillInstallError,
        installed_catalog_dir,
        refresh_installed_catalog,
    )

    root, pin = upstream
    profiles = root / "profiles"
    profiles.mkdir()
    (profiles / "invalid.md").write_text("# Not a valid profile set\n", encoding="utf-8")
    _git(root, "add", "profiles")
    _git(root, "commit", "--quiet", "-m", "carry unconsumed profiles")
    pin = replace(
        pin,
        revision=_git(root, "rev-parse", "HEAD"),
        profiles_directory="profiles" if profiles_pinned else None,
    )
    env = {"XDG_CONFIG_HOME": str(tmp_path / "config")}

    if profiles_pinned:
        with pytest.raises(SkillInstallError, match="invalid Agent profiles"):
            refresh_installed_catalog(pin, env=env)
        assert not installed_catalog_dir(env).exists()
        assert not (installed_catalog_dir(env).parent / "profiles").exists()
        return

    outcome = refresh_installed_catalog(pin, env=env)

    assert outcome.action == "installed"
    assert outcome.catalog is not None
    assert outcome.catalog.skills == ("tdd", "triage")
    installed = installed_catalog_dir(env)
    assert not (installed.parent / "profiles").exists()
    assert sorted(path.name for path in installed.iterdir()) == ["tdd", "triage"]
    assert refresh_installed_catalog(pin, env=env).action == "current"


def test_acquisition_restores_a_locally_modified_checkout(
    tmp_path: Path, upstream: tuple[Path, SkillSourcePin]
) -> None:
    """Re-acquiring is how a maintainer gets back to provably pinned content."""
    _, pin = upstream
    destination = tmp_path / "checkout"
    acquire_skill_source(pin, destination)
    (destination / "skills" / "tdd" / "SKILL.md").write_text("tampered", encoding="utf-8")
    with pytest.raises(SkillSourceRevisionError, match="holds content"):
        validate_skill_source(pin, destination)

    acquire_skill_source(pin, destination)

    assert validate_skill_source(pin, destination).revision == pin.revision


def test_a_revision_the_upstream_does_not_have_fails_acquisition(
    tmp_path: Path, upstream: tuple[Path, SkillSourcePin]
) -> None:
    upstream_root, pin = upstream
    absent = _pin_for(upstream_root, "0" * 40)

    with pytest.raises(SkillSourceAcquisitionError, match="git fetch"):
        acquire_skill_source(absent, tmp_path / "checkout")


def test_a_non_empty_destination_that_is_not_an_acquisition_is_refused(
    tmp_path: Path, upstream: tuple[Path, SkillSourcePin]
) -> None:
    _, pin = upstream
    destination = tmp_path / "checkout"
    destination.mkdir()
    (destination / "notes.txt").write_text("mine", encoding="utf-8")

    with pytest.raises(SkillSourceAcquisitionError, match="was not created by this command"):
        acquire_skill_source(pin, destination)


def test_a_destination_that_is_a_file_is_refused(
    tmp_path: Path, upstream: tuple[Path, SkillSourcePin]
) -> None:
    _, pin = upstream
    destination = tmp_path / "checkout"
    destination.write_text("not a directory", encoding="utf-8")

    with pytest.raises(SkillSourceAcquisitionError, match="not a directory"):
        acquire_skill_source(pin, destination)


def test_an_unrelated_git_repository_is_never_force_checked_out_over(
    tmp_path: Path, upstream: tuple[Path, SkillSourcePin]
) -> None:
    """Acquisition forces a checkout, so it refuses work it does not own."""
    _, pin = upstream
    victim = tmp_path / "someones-work"
    victim.mkdir()
    _git(victim, "init", "--quiet")
    precious = victim / "in-progress.txt"
    precious.write_text("hours of uncommitted work", encoding="utf-8")

    with pytest.raises(SkillSourceAcquisitionError, match="was not created by this command"):
        acquire_skill_source(pin, victim)

    assert precious.read_text(encoding="utf-8") == "hours of uncommitted work"
    assert not (victim / "skills").exists()


def test_only_a_marked_acquisition_is_reused(
    tmp_path: Path, upstream: tuple[Path, SkillSourcePin]
) -> None:
    _, pin = upstream
    destination = tmp_path / "checkout"
    assert not skill_source.is_previous_acquisition(destination)

    acquire_skill_source(pin, destination)

    assert skill_source.is_previous_acquisition(destination)
    marker = destination / ".git" / "git-loopy-skill-source"
    assert marker.is_file()
    # The marker lives inside .git, so it never makes the checkout look dirty.
    assert validate_skill_source(pin, destination).revision == pin.revision


# ---------------------------------------------------------------------------
# Validation — one named failure per way an acquisition can be wrong
# ---------------------------------------------------------------------------


def test_a_checkout_at_another_revision_names_both_revisions(
    tmp_path: Path, upstream: tuple[Path, SkillSourcePin]
) -> None:
    upstream_root, pin = upstream
    destination = tmp_path / "checkout"
    acquire_skill_source(pin, destination)
    _write_skill(upstream_root / "skills", "handoff")
    _git(upstream_root, "add", "-A")
    _git(upstream_root, "commit", "--quiet", "-m", "add a Skill")
    moved = _pin_for(upstream_root, _git(upstream_root, "rev-parse", "HEAD"))
    acquire_skill_source(moved, destination)

    with pytest.raises(SkillSourceRevisionError) as excinfo:
        validate_skill_source(pin, destination)

    message = str(excinfo.value)
    assert moved.revision in message
    assert pin.revision in message
    assert skill_source.ACQUIRE_COMMAND in message


def test_a_directory_that_is_not_a_git_checkout_cannot_prove_its_revision(
    tmp_path: Path, upstream: tuple[Path, SkillSourcePin]
) -> None:
    _, pin = upstream
    destination = tmp_path / "checkout"
    (destination / "skills" / "tdd").mkdir(parents=True)

    with pytest.raises(SkillSourceRevisionError, match="not a git checkout"):
        validate_skill_source(pin, destination)


def test_an_absent_checkout_points_at_the_documented_command(
    tmp_path: Path, upstream: tuple[Path, SkillSourcePin]
) -> None:
    _, pin = upstream

    with pytest.raises(SkillSourceError) as excinfo:
        validate_skill_source(pin, tmp_path / "never-acquired")

    assert skill_source.ACQUIRE_COMMAND in str(excinfo.value)


@pytest.mark.parametrize(
    ("break_it", "expected"),
    [
        (lambda root: shutil.rmtree(root / "skills"), "no Skill directory"),
        (
            lambda root: (root / "skills" / "loose.md").write_text("x", encoding="utf-8"),
            "loose file",
        ),
        (
            lambda root: (root / "skills" / "empty").mkdir()
            or (root / "skills" / "empty" / "notes.md").write_text(
                "documentation, but no Skill\n", encoding="utf-8"
            ),
            "no SKILL.md",
        ),
        (
            lambda root: _write_skill(root / "skills", "renamed", declared="other-name"),
            "must match its directory",
        ),
        (
            lambda root: (root / "skills" / "broken" / "SKILL.md").parent.mkdir()
            or (root / "skills" / "broken" / "SKILL.md").write_text(
                "no frontmatter here\n", encoding="utf-8"
            ),
            "invalid Skill layout",
        ),
    ],
)
def test_an_invalid_skill_layout_is_refused_by_name(
    tmp_path: Path, break_it, expected: str
) -> None:
    upstream_root = tmp_path / "upstream"
    _build_upstream(upstream_root)
    break_it(upstream_root)
    _git(upstream_root, "add", "-A")
    _git(upstream_root, "commit", "--quiet", "-m", "break the layout")
    pin = _pin_for(upstream_root, _git(upstream_root, "rev-parse", "HEAD"))
    destination = tmp_path / "checkout"
    acquire_skill_source(pin, destination)

    with pytest.raises(SkillSourceLayoutError, match=expected):
        validate_skill_source(pin, destination)


def test_an_empty_skill_directory_tree_is_refused(tmp_path: Path) -> None:
    upstream_root = tmp_path / "upstream"
    _build_upstream(upstream_root)
    shutil.rmtree(upstream_root / "skills")
    (upstream_root / "skills").mkdir()
    (upstream_root / "skills" / ".keep").write_text("", encoding="utf-8")
    _git(upstream_root, "add", "-A", "-f")
    _git(upstream_root, "commit", "--quiet", "-m", "empty the catalog")
    pin = _pin_for(upstream_root, _git(upstream_root, "rev-parse", "HEAD"))
    destination = tmp_path / "checkout"
    acquire_skill_source(pin, destination)

    with pytest.raises(SkillSourceLayoutError, match="holds no Skills"):
        validate_skill_source(pin, destination)


@pytest.mark.parametrize(
    ("break_it", "expected"),
    [
        (lambda root: (root / "LICENSE").unlink(), "missing the licence"),
        (lambda root: (root / "LICENSE").write_text("   \n", encoding="utf-8"), "empty"),
        (
            lambda root: (root / "LICENSE").write_text(
                "All rights reserved.\n", encoding="utf-8"
            ),
            "not the pinned MIT notice",
        ),
        (lambda root: (root / "README.md").unlink(), "missing the provenance material"),
    ],
)
def test_missing_licence_or_provenance_material_is_refused_by_name(
    tmp_path: Path, break_it, expected: str
) -> None:
    upstream_root = tmp_path / "upstream"
    _build_upstream(upstream_root)
    break_it(upstream_root)
    _git(upstream_root, "add", "-A")
    _git(upstream_root, "commit", "--quiet", "-m", "drop the provenance")
    pin = _pin_for(upstream_root, _git(upstream_root, "rev-parse", "HEAD"))
    destination = tmp_path / "checkout"
    acquire_skill_source(pin, destination)

    with pytest.raises(SkillSourceProvenanceError, match=expected):
        validate_skill_source(pin, destination)


def test_a_licence_that_keeps_its_markers_but_not_its_text_fails_the_digest(
    tmp_path: Path,
) -> None:
    """Markers explain a failure; the digest is what actually decides."""
    upstream_root = tmp_path / "upstream"
    _build_upstream(upstream_root)
    truncated = "\n".join(_LICENSE.splitlines()[:3]) + "\n"
    assert "MIT License" in truncated and "Copyright (c) 2026 Upstream Author" in truncated
    (upstream_root / "LICENSE").write_text(truncated, encoding="utf-8")
    _git(upstream_root, "add", "-A")
    _git(upstream_root, "commit", "--quiet", "-m", "truncate the licence")
    pin = _pin_for(upstream_root, _git(upstream_root, "rev-parse", "HEAD"))
    destination = tmp_path / "checkout"
    acquire_skill_source(pin, destination)

    with pytest.raises(SkillSourceProvenanceError, match="has digest"):
        validate_skill_source(pin, destination)


@pytest.mark.parametrize(
    ("link", "target", "error", "expected"),
    [
        ("skills", "elsewhere", SkillSourceLayoutError, "the Skill directory"),
        ("LICENSE", "elsewhere/LICENSE", SkillSourceProvenanceError, "the licence"),
        ("README.md", "elsewhere/README.md", SkillSourceProvenanceError, "provenance"),
    ],
)
def test_a_symlink_out_of_the_checkout_is_refused(
    tmp_path: Path,
    link: str,
    target: str,
    error: type[Exception],
    expected: str,
) -> None:
    """A tracked symlink is committable content, so a clean checkout can lie."""
    outside = tmp_path / "outside"
    _write_skill(outside, "tdd")
    (outside / "LICENSE").write_text(_LICENSE, encoding="utf-8")
    (outside / "README.md").write_text("# elsewhere\n", encoding="utf-8")
    upstream_root = tmp_path / "upstream"
    _build_upstream(upstream_root)
    replaced = upstream_root / link
    if replaced.is_dir():
        shutil.rmtree(replaced)
    else:
        replaced.unlink()
    relative_outside = Path("..") / "outside"
    replaced.symlink_to(
        relative_outside if target == "elsewhere" else relative_outside / Path(target).name
    )
    _git(upstream_root, "add", "-A")
    _git(upstream_root, "commit", "--quiet", "-m", "point at the host")
    pin = _pin_for(upstream_root, _git(upstream_root, "rev-parse", "HEAD"))
    destination = tmp_path / "checkout"
    acquire_skill_source(pin, destination)

    with pytest.raises(error) as excinfo:
        validate_skill_source(pin, destination)

    assert "symlink" in str(excinfo.value)
    assert expected in str(excinfo.value)


def test_content_the_pinned_revision_ignores_still_fails_validation(
    tmp_path: Path,
) -> None:
    """A clean `git status` is not clean enough: ignored files are read too."""
    upstream_root = tmp_path / "upstream"
    _build_upstream(upstream_root)
    (upstream_root / ".gitignore").write_text("skills/smuggled/\n", encoding="utf-8")
    _git(upstream_root, "add", "-A")
    _git(upstream_root, "commit", "--quiet", "-m", "ignore a path")
    pin = _pin_for(upstream_root, _git(upstream_root, "rev-parse", "HEAD"))
    destination = tmp_path / "checkout"
    acquire_skill_source(pin, destination)
    assert validate_skill_source(pin, destination).skills == ("tdd", "triage")
    _write_skill(destination / "skills", "smuggled")

    with pytest.raises(SkillSourceRevisionError, match="holds content"):
        validate_skill_source(pin, destination)


# ---------------------------------------------------------------------------
# The one documented command
# ---------------------------------------------------------------------------


def _pin_file(tmp_path: Path, pin: SkillSourcePin) -> Path:
    path = tmp_path / "pin.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": pin.schema_version,
                "repository": pin.repository,
                "url": pin.url,
                "revision": pin.revision,
                "skills_directory": pin.skills_directory,
                "license": {
                    "spdx_id": pin.license.spdx_id,
                    "path": pin.license.path,
                    "sha256": pin.license.sha256,
                    "required_text": list(pin.license.required_text),
                },
                "provenance_paths": list(pin.provenance_paths),
            }
        ),
        encoding="utf-8",
    )
    return path


def test_one_command_acquires_and_validates_the_pinned_revision(
    tmp_path: Path,
    upstream: tuple[Path, SkillSourcePin],
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, pin = upstream
    destination = tmp_path / "checkout"

    code = main(
        ["--pin", str(_pin_file(tmp_path, pin)), "--into", str(destination)]
    )

    assert code == 0
    out = capsys.readouterr().out
    assert f"acquired {pin.repository} @ {pin.revision}" in out
    assert "2 Skills, licence MIT (LICENSE)" in out


def test_the_command_revalidates_an_existing_checkout_offline(
    tmp_path: Path,
    upstream: tuple[Path, SkillSourcePin],
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, pin = upstream
    destination = tmp_path / "checkout"
    acquire_skill_source(pin, destination)
    pin_file = _pin_file(tmp_path, pin)
    shutil.rmtree(tmp_path / "upstream")

    code = main(["--pin", str(pin_file), "--into", str(destination), "--offline"])

    assert code == 0
    assert f"validated {pin.repository} @ {pin.revision}" in capsys.readouterr().out


def test_the_command_reports_a_failure_and_exits_non_zero(
    tmp_path: Path,
    upstream: tuple[Path, SkillSourcePin],
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, pin = upstream

    code = main(
        [
            "--pin",
            str(_pin_file(tmp_path, pin)),
            "--into",
            str(tmp_path / "never-acquired"),
            "--offline",
        ]
    )

    assert code == 1
    assert "Skill source validation failed" in capsys.readouterr().err
