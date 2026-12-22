"""Validate live Skills, profiles, notices and compatibility contracts offline in one checkout (#633, #1076).

Proves sequentially in disposable workspaces with zero network, Node, Ruby or
external repository acquisition:
- Defaulting ``python -m git_loopy.skill_candidate`` / ``verify_candidate()`` to
  the live combined checkout proves public layout, canonical names, referenced
  Skills, setup label vocabulary, dual-MIT notices (both root ``LICENSE`` and
  every Skill's ``LICENSE``), and the complete seven-profile contract without
  modifying ``skill_source.json``, working files, Config or the active
  installation.
- ``validate_snapshot_inputs()`` validates Git-free root inputs (``skills/``,
  ``profiles/``, ``LICENSE``) for ``#1077``'s Python build and extracted source
  archives without ``.git`` metadata.
- Disposable candidate mutations prove that unsafe paths/symlinks, wrong
  canonical names, loose files, missing references, altered or missing notices,
  invalid profiles (access, Planner ``to-tickets``, Reviewer ``read-only`` +
  ``code-review``, outside-Run exposure), and missing authoritative inputs all
  fail closed by name — even when an old cached copy sits at
  ``.git-loopy/skill-source`` or in the installed catalog.
- Live edits to ``skills/`` or ``profiles/`` are immediately visible to offline
  validation while an already built/installed Runner continues resolving only
  its managed installation.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from git_loopy import agent_profiles, session as session_module, skill_catalog
from git_loopy.skill_candidate import (
    CONTRACT_AGENT_PROFILE,
    CONTRACT_LABEL_VOCABULARY,
    CONTRACT_LICENSE_NOTICE,
    CONTRACT_SKILL_LAYOUT,
    CONTRACT_SKILL_REFERENCE,
    VERIFY_COMMAND,
    CandidateCheckoutError,
    main,
    validate_snapshot_inputs,
    verify_candidate,
)
from tests.profile_fixtures import seed_profile_install

_DECOY_CACHED_CHECKOUT = Path(".git-loopy") / "skill-source"


DUAL_MIT_NOTICE = (
    "MIT License\n\n"
    "Copyright (c) 2026 Brad Stevens\n\n"
    "The above copyright notice and this permission notice shall be included in all\n"
    "copies or substantial portions of the Software.\n\n"
    "---\n\n"
    "Portions of this repository are derived from https://github.com/mattpocock/skills,\n"
    "distributed under the MIT License.\n\n"
    "MIT License\n\n"
    "Copyright (c) 2026 Matt Pocock\n\n"
    "The above copyright notice and this permission notice shall be included in all\n"
    "copies or substantial portions of the Software.\n"
)


def _snapshot_tree(root: Path) -> dict[str, tuple[object, ...]]:
    if not root.exists() and not root.is_symlink():
        return {}
    entries: dict[str, tuple[object, ...]] = {}

    def record(path: Path) -> None:
        rel = "." if path == root else path.relative_to(root).as_posix()
        st = path.lstat()
        if path.is_symlink():
            entries[rel] = ("L", os.readlink(path), st.st_ino, st.st_mtime_ns)
        elif path.is_dir():
            entries[rel] = ("D", st.st_ino, st.st_mtime_ns)
        else:
            entries[rel] = ("F", hashlib.sha256(path.read_bytes()).hexdigest(), st.st_ino, st.st_mtime_ns)

    record(root)
    if root.is_dir() and not root.is_symlink():
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames.sort()
            filenames.sort()
            base = Path(dirpath)
            for name in (*dirnames, *filenames):
                record(base / name)
    return entries


def _write_skill(
    skills: Path,
    name: str,
    *,
    declared: str | None = None,
    notice: str | None = DUAL_MIT_NOTICE,
) -> Path:
    skill = skills / name
    skill.mkdir(parents=True, exist_ok=True)
    (skill / "SKILL.md").write_text(
        f"---\nname: {declared or name}\ndescription: The {name} Skill.\n---\n\n# {name}\n",
        encoding="utf-8",
    )
    if notice is not None:
        (skill / "LICENSE").write_text(notice, encoding="utf-8")
    return skill


def _write_profiles(checkout: Path) -> Path:
    profiles = checkout / "profiles"
    profiles.mkdir(parents=True, exist_ok=True)
    for key in ("planning", "review", "implementation", "test", "docs", "chore", "bugfix"):
        access = "read-only" if key == "review" else "full"
        if key == "planning":
            required = "to-tickets"
        elif key == "review":
            required = "code-review"
        else:
            required = "tdd"
        (profiles / f"{key}.md").write_text(
            f"---\nrequired-skills:\n  - {required}\n"
            f"permitted-skills: []\naccess: {access}\n---\n# Role\n",
            encoding="utf-8",
        )
    return profiles


def _repo_root() -> Path:
    for parent in Path(__file__).resolve().parents:
        if (parent / "docs" / "adr").is_dir() and (parent / "GLOSSARY.md").is_file():
            return parent
    raise AssertionError("repo root not found")


def _front_door_skills(repo_root: Path) -> set[str]:
    import re

    text = (repo_root / "README.md").read_text(encoding="utf-8")
    return set(re.findall(r"\|\s*\[`/([a-z0-9-]+)`\]", text))


def _write_triage_template(skills: Path, *, omit: str | None = None) -> None:
    from git_loopy.labels import TRIAGE_ROLES

    rows = [
        f"| `{spec.role}` | `{spec.name}` | meaning |"
        for spec in TRIAGE_ROLES
        if spec.name != omit
    ]
    skill = skills / "setup-git-loopy-skills"
    skill.mkdir(parents=True, exist_ok=True)
    if not (skill / "SKILL.md").is_file():
        _write_skill(skills, "setup-git-loopy-skills")
    (skill / "triage-labels.md").write_text(
        "# Triage Labels\n\n"
        "| Label in git-loopy/skills | Label in our tracker | Meaning |\n"
        "| --- | --- | --- |\n" + "\n".join(rows) + "\n",
        encoding="utf-8",
    )


def _satisfying_checkout(tmp_path: Path, repo: Path, *, name: str = "candidate") -> Path:
    checkout = tmp_path / name
    checkout.mkdir(parents=True, exist_ok=True)
    (checkout / "LICENSE").write_text(DUAL_MIT_NOTICE, encoding="utf-8")
    skills = checkout / "skills"
    for skill_name in {"code-review", "tdd", "to-tickets"} | _front_door_skills(repo):
        _write_skill(skills, skill_name)
    _write_triage_template(skills)
    _write_profiles(checkout)
    return checkout


def test_an_absent_path_fails_with_an_actionable_message(tmp_path: Path) -> None:
    missing = tmp_path / "no-such-checkout"
    (tmp_path / "README.md").write_text(
        "| [`/code-review`](https://example.invalid/code-review) | review |\n",
        encoding="utf-8",
    )

    with pytest.raises(CandidateCheckoutError) as raised:
        verify_candidate(missing, repo_root=tmp_path)

    message = str(raised.value)
    assert str(missing) in message
    assert "does not exist" in message
    assert "network" in message


def test_a_directory_that_is_not_a_skills_checkout_names_why(
    tmp_path: Path,
) -> None:
    unrelated = tmp_path / "notes"
    unrelated.mkdir()
    (unrelated / "README.md").write_text(
        "| [`/code-review`](https://example.invalid/code-review) | review |\n",
        encoding="utf-8",
    )

    with pytest.raises(CandidateCheckoutError) as raised:
        verify_candidate(unrelated, repo_root=unrelated)

    message = str(raised.value)
    assert "not a Skills checkout" in message
    assert "skills" in message


def test_live_combined_checkout_passes_default_offline_checks_without_mutating_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Default invocation validates the combined checkout offline with zero Node/Ruby/network/writes."""
    repo = _repo_root()
    xdg = tmp_path / "isolated-xdg"
    home = tmp_path / "isolated-home"
    home.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    monkeypatch.setenv("HOME", str(home))
    # Remove Node and Ruby from PATH to prove Python Integration needs neither.
    python_bin = str(Path(os.sys.executable).parent)
    monkeypatch.setenv("PATH", python_bin)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError(f"unexpected subprocess: {a}")),
    )

    managed = seed_profile_install(os.environ, ("tdd", "code-review", "diagnosing-bugs"))
    (xdg / "git-loopy" / "config.toml").write_text('route_policy = "static"\n', encoding="utf-8")
    xdg_before = _snapshot_tree(xdg)
    home_before = _snapshot_tree(home)

    monkeypatch.chdir(repo)
    code = main([])
    captured = capsys.readouterr()

    assert code == 0, captured.err
    for proof in ("Skill layout", "License notices", "Agent profiles", "Skill references", "Label vocabulary"):
        assert proof in captured.out
    assert captured.err == ""

    # Snapshot inputs API returns all 45 top-level and 49 selectable Skills on the live root.
    inputs = validate_snapshot_inputs(repo)
    assert len(inputs.top_level_skills) == 45
    assert len(inputs.selectable_skills) == 49
    for nested in ("deploy-model", "capacity", "customize", "preset"):
        assert nested in inputs.selectable_skills
        assert nested not in inputs.top_level_skills

    # Nothing mutated Config, managed installation, or personal home.
    assert _snapshot_tree(xdg) == xdg_before
    assert _snapshot_tree(home) == home_before
    assert managed.root.is_dir()


def test_git_free_copy_validates_identically_for_1077_build_inputs(
    tmp_path: Path,
) -> None:
    """#1077 handoff: an extracted source tree with no `.git` produces identical SnapshotInputs."""
    repo = _repo_root()
    git_free = tmp_path / "git-loopy-archive"
    git_free.mkdir()
    shutil.copy2(repo / "LICENSE", git_free / "LICENSE")
    shutil.copy2(repo / "README.md", git_free / "README.md")
    shutil.copytree(repo / "skills", git_free / "skills")
    shutil.copytree(repo / "profiles", git_free / "profiles")
    assert not (git_free / ".git").exists()

    live_inputs = validate_snapshot_inputs(repo)
    archive_inputs = validate_snapshot_inputs(git_free)

    assert archive_inputs.top_level_skills == live_inputs.top_level_skills
    assert archive_inputs.selectable_skills == live_inputs.selectable_skills
    assert verify_candidate(git_free, repo_root=git_free).passed is True


def test_a_required_skill_that_is_only_a_symlink_is_refused_in_both_layout_and_profiles(
    tmp_path: Path,
) -> None:
    """A symlink is not the Skill. The check must not follow it out of the checkout."""
    checkout = tmp_path / "candidate"
    checkout.mkdir()
    (checkout / "LICENSE").write_text(DUAL_MIT_NOTICE, encoding="utf-8")
    skills = checkout / "skills"
    outside = tmp_path / "outside-skill"
    outside.mkdir()
    (outside / "SKILL.md").write_text(
        "---\nname: tdd\ndescription: Not in the checkout.\n---\n",
        encoding="utf-8",
    )
    _write_skill(skills, "code-review")
    _write_skill(skills, "to-tickets")
    _write_triage_template(skills)
    tdd = skills / "tdd"
    tdd.mkdir()
    (tdd / "LICENSE").write_text(DUAL_MIT_NOTICE, encoding="utf-8")
    (tdd / "SKILL.md").symlink_to(outside / "SKILL.md")
    _write_profiles(checkout)
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "README.md").write_text(
        "| [`/code-review`](https://example.invalid/code-review) | review |\n",
        encoding="utf-8",
    )

    verdict = verify_candidate(checkout, repo_root=repo)

    assert any(
        b.contract == CONTRACT_SKILL_LAYOUT and "skills/tdd/SKILL.md is a symlink" in b.subject
        for b in verdict.breaches
    ), verdict.breaches
    assert any(
        b.contract == CONTRACT_AGENT_PROFILE and "'tdd'" in b.subject
        for b in verdict.breaches
    ), verdict.breaches


def test_disposable_mutations_reject_unsafe_paths_wrong_names_notices_and_profiles(
    tmp_path: Path,
) -> None:
    repo = _repo_root()

    # 1. Unsafe resource symlink inside a Skill package -> fails closed without altering target.
    c_symlink = _satisfying_checkout(tmp_path, repo, name="c-symlink")
    outside_secret = tmp_path / "outside-secret.txt"
    outside_secret.write_text("keep-safe\n", encoding="utf-8")
    (c_symlink / "skills" / "tdd" / "escaped.txt").symlink_to(outside_secret)
    v_symlink = verify_candidate(c_symlink, repo_root=repo)
    assert not v_symlink.passed
    assert any(
        b.contract == CONTRACT_SKILL_LAYOUT and "skills/tdd/escaped.txt is a symlink" in b.subject
        for b in v_symlink.breaches
    )
    with pytest.raises(CandidateCheckoutError, match="is a symlink"):
        validate_snapshot_inputs(c_symlink)
    assert outside_secret.read_text(encoding="utf-8") == "keep-safe\n"

    # 2. Root symlink -> fails closed immediately.
    linked_root = tmp_path / "linked-checkout"
    linked_root.symlink_to(c_symlink, target_is_directory=True)
    with pytest.raises(CandidateCheckoutError, match="root path is a symlink"):
        verify_candidate(linked_root, repo_root=repo)
    with pytest.raises(CandidateCheckoutError, match="root path is a symlink"):
        validate_snapshot_inputs(linked_root)

    # 3. Wrong canonical Skill name (top-level and nested) and loose file under skills/.
    c_name = _satisfying_checkout(tmp_path, repo, name="c-name")
    _write_skill(c_name / "skills", "wrong-dir", declared="mismatched-name")
    nested = c_name / "skills" / "microsoft-foundry" / "models" / "deploy-model"
    nested.mkdir(parents=True, exist_ok=True)
    (nested / "SKILL.md").write_text(
        "---\nname: not-deploy-model\ndescription: Nested wrong name.\n---\n\n# Bad\n",
        encoding="utf-8",
    )
    (nested / "LICENSE").write_text(DUAL_MIT_NOTICE, encoding="utf-8")
    (c_name / "skills" / "stray.txt").write_text("not a skill dir\n", encoding="utf-8")
    v_name = verify_candidate(c_name, repo_root=repo)
    assert not v_name.passed
    subjects = [b.subject for b in v_name.breaches if b.contract == CONTRACT_SKILL_LAYOUT]
    assert any("wrong-dir" in s and "mismatched-name" in s for s in subjects), subjects
    assert any("deploy-model" in s and "not-deploy-model" in s for s in subjects), subjects
    assert any("skills/stray.txt is a loose file" in s for s in subjects), subjects

    # 4. Maintenance-only upstream-sync leaked into public skills/ -> rejected.
    c_upstream = _satisfying_checkout(tmp_path, repo, name="c-upstream")
    _write_skill(c_upstream / "skills", "upstream-sync")
    v_upstream = verify_candidate(c_upstream, repo_root=repo)
    assert any(
        b.contract == CONTRACT_SKILL_LAYOUT and "upstream-sync" in b.subject
        for b in v_upstream.breaches
    )

    # 5. Altered root LICENSE (missing mattpocock attribution) or drifted per-Skill LICENSE.
    c_notice = _satisfying_checkout(tmp_path, repo, name="c-notice")
    (c_notice / "LICENSE").write_text(
        "MIT License\nCopyright (c) 2026 Brad Stevens\n"
        "The above copyright notice and this permission notice shall be included in all\n",
        encoding="utf-8",
    )
    v_notice = verify_candidate(c_notice, repo_root=repo)
    assert any(
        b.contract == CONTRACT_LICENSE_NOTICE and "mattpocock/skills" in b.subject
        for b in v_notice.breaches
    ), v_notice.breaches
    with pytest.raises(CandidateCheckoutError, match="mattpocock/skills"):
        validate_snapshot_inputs(c_notice)

    c_skill_notice = _satisfying_checkout(tmp_path, repo, name="c-skill-notice")
    (c_skill_notice / "skills" / "tdd" / "LICENSE").write_text(
        DUAL_MIT_NOTICE + "\nextra drift line\n",
        encoding="utf-8",
    )
    v_skill_notice = verify_candidate(c_skill_notice, repo_root=repo)
    assert any(
        b.contract == CONTRACT_LICENSE_NOTICE and "skills/tdd/LICENSE differs from root LICENSE" in b.subject
        for b in v_skill_notice.breaches
    ), v_skill_notice.breaches

    # 6. Invalid profiles: execution profile read-only, Planner missing to-tickets, outside-Run Skill exposed.
    c_prof = _satisfying_checkout(tmp_path, repo, name="c-prof")
    _write_skill(c_prof / "skills", "next")
    (c_prof / "profiles" / "implementation.md").write_text(
        "---\nrequired-skills:\n  - tdd\npermitted-skills:\n  - next\naccess: read-only\n---\n# Impl\n",
        encoding="utf-8",
    )
    (c_prof / "profiles" / "planning.md").write_text(
        "---\nrequired-skills:\n  - tdd\npermitted-skills: []\naccess: full\n---\n# Plan\n",
        encoding="utf-8",
    )
    v_prof = verify_candidate(c_prof, repo_root=repo)
    prof_msgs = [b.subject for b in v_prof.breaches if b.contract == CONTRACT_AGENT_PROFILE]
    assert any("planning.md" in m and "to-tickets" in m for m in prof_msgs), prof_msgs
    assert any("implementation.md" in m and "full access" in m for m in prof_msgs), prof_msgs


def test_missing_authoritative_inputs_never_skip_or_pass_from_cached_or_installed_copies(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Even with a populated installed catalog and `.git-loopy/skill-source`, missing root inputs fail."""
    xdg = tmp_path / "xdg"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    seed_profile_install(os.environ, ("tdd", "code-review", "diagnosing-bugs", "to-tickets"))

    broken_repo = tmp_path / "broken-repo"
    (broken_repo / "docs" / "adr").mkdir(parents=True)
    (broken_repo / "GLOSSARY.md").write_text("# Glossary\n", encoding="utf-8")
    (broken_repo / "LICENSE").write_text(DUAL_MIT_NOTICE, encoding="utf-8")
    (broken_repo / "README.md").write_text(
        "| [`/tdd`](https://example.invalid/tdd) | tdd |\n",
        encoding="utf-8",
    )
    # Seed a decoy cached copy at `.git-loopy/skill-source`!
    cached = broken_repo / _DECOY_CACHED_CHECKOUT
    _write_skill(cached / "skills", "tdd")
    _write_skill(cached / "skills", "code-review")
    _write_skill(cached / "skills", "to-tickets")
    _write_profiles(cached)
    (cached / "LICENSE").write_text(DUAL_MIT_NOTICE, encoding="utf-8")

    # Root `skills/` is absent -> must fail closed, never consult cached or installed copy.
    with pytest.raises(CandidateCheckoutError, match="no Skill directory"):
        verify_candidate(broken_repo, repo_root=broken_repo)
    with pytest.raises(CandidateCheckoutError, match="no Skill directory"):
        validate_snapshot_inputs(broken_repo)

    # Root `README.md` missing -> front-door reference check fails closed rather than skipping.
    valid_candidate = _satisfying_checkout(tmp_path, _repo_root(), name="valid-cand")
    (broken_repo / "README.md").unlink()
    with pytest.raises(CandidateCheckoutError, match="README.md cannot be read"):
        verify_candidate(valid_candidate, repo_root=broken_repo)


def test_live_edit_is_visible_to_validation_while_already_built_runner_ignores_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Editing `skills/` or `profiles/` changes validation immediately, never an already installed Runner."""
    repo = _repo_root()
    xdg = tmp_path / "xdg"
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    monkeypatch.setenv("HOME", str(home))

    # 1. Seed an already installed Runner's managed catalog + profiles.
    managed = seed_profile_install(os.environ, ("tdd", "code-review", "diagnosing-bugs", "to-tickets"))
    assert managed.profile_root is not None
    (managed.root / "tdd" / "SKILL.md").write_text(
        "---\nname: tdd\ndescription: Released snapshot TDD.\n---\n\n# Released TDD\n",
        encoding="utf-8",
    )
    managed_before = _snapshot_tree(xdg)

    # 2. Create a disposable combined checkout and edit `skills/tdd/SKILL.md` + `profiles/review.md` live.
    live_checkout = _satisfying_checkout(tmp_path, repo, name="live-checkout")
    assert verify_candidate(live_checkout, repo_root=repo).passed is True

    # Valid live edit to description is accepted by validation, yet invisible to the installed Runner.
    (live_checkout / "skills" / "tdd" / "SKILL.md").write_text(
        "---\nname: tdd\ndescription: Unrebuilt live checkout edit.\n---\n\n# Edited Live TDD\n",
        encoding="utf-8",
    )
    assert verify_candidate(live_checkout, repo_root=repo).passed is True

    # Invalid live edit (breaking canonical name and review access) fails validation immediately...
    (live_checkout / "skills" / "tdd" / "SKILL.md").write_text(
        "---\nname: broken-live-tdd\ndescription: Broken live edit.\n---\n",
        encoding="utf-8",
    )
    (live_checkout / "profiles" / "review.md").write_text(
        "---\nrequired-skills:\n  - code-review\npermitted-skills: []\naccess: full\n---\n# Bad review\n",
        encoding="utf-8",
    )
    verdict = verify_candidate(live_checkout, repo_root=repo)
    assert verdict.passed is False
    assert any(b.contract == CONTRACT_SKILL_LAYOUT and "broken-live-tdd" in b.subject for b in verdict.breaches)
    assert any(b.contract == CONTRACT_AGENT_PROFILE and "review.md [review]" in b.subject for b in verdict.breaches)

    # ...while the already built/installed Runner pointed at `live_checkout` still resolves ONLY
    # its managed installation and ignores the live checkout's `skills/` and `profiles/`!
    dirs = session_module._skill_directories(str(live_checkout))
    assert [Path(os.path.abspath(d)).resolve() for d in dirs] == [managed.root.resolve()]
    catalog = skill_catalog.build_skill_catalog(
        [
            SimpleNamespace(
                name="tdd",
                description="Ambient personal copy",
                enabled=True,
                source="personal-copilot",
                user_invocable=True,
                path=str(live_checkout / "skills" / "tdd" / "SKILL.md"),
                plugin_name=None,
            )
        ],
        repo_root=live_checkout,
        installed_skills_dir=managed.root,
    )
    assert catalog.winners["tdd"].source_kind == "packaged"
    assert catalog.winners["tdd"].description == "Released snapshot TDD."
    assert catalog.winners["tdd"].path == managed.root / "tdd" / "SKILL.md"
    loaded_review = agent_profiles.load_session_profile(
        managed.profile_root, "review", skills=managed.root
    )
    assert loaded_review.access == "read-only"
    assert _snapshot_tree(xdg) == managed_before


def test_a_candidate_missing_a_required_skill_names_that_skill(tmp_path: Path) -> None:
    checkout = tmp_path / "candidate"
    checkout.mkdir()
    (checkout / "LICENSE").write_text(DUAL_MIT_NOTICE, encoding="utf-8")
    _write_skill(checkout / "skills", "code-review")
    _write_skill(checkout / "skills", "to-tickets")
    _write_triage_template(checkout / "skills")
    _write_profiles(checkout)
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "README.md").write_text(
        "| [`/code-review`](https://github.com/bradcstevens/git-loopy-skills/tree/main/skills/code-review) | review |\n",
        encoding="utf-8",
    )

    verdict = verify_candidate(checkout, repo_root=repo)

    assert verdict.passed is False
    absent = [
        breach
        for breach in verdict.breaches
        if breach.contract == CONTRACT_AGENT_PROFILE and "'tdd'" in breach.subject
    ]
    assert absent, f"expected the Required Skill tdd to be named, got {verdict.breaches}"
    assert "required-skills 'tdd'" in str(absent[0])


def test_disposable_local_only_skill_and_maintainer_scratch_are_excluded_and_match_git_free_archive_snapshot(
    tmp_path: Path,
) -> None:
    """Synthetic decoy `skills/azure-mcaps-resource-deployment` + maintainer scratch stay out of snapshots without Git."""
    from git_loopy.catalog_snapshot import stage_catalog_snapshot
    from git_loopy.source_release import write_source_archive

    repo = _repo_root()
    license_bytes = (repo / "LICENSE").read_bytes()

    # 1. Create a disposable Git checkout with 5 tracked public Skills, 7 profiles, and `.gitignore`.
    checkout = tmp_path / "disposable-checkout"
    checkout.mkdir()
    (checkout / "VERSION").write_text("0.11.3\n", encoding="utf-8")
    (checkout / "LICENSE").write_bytes(license_bytes)
    (checkout / ".gitignore").write_bytes((repo / ".gitignore").read_bytes())
    (checkout / "README.md").write_text(
        "# git-loopy\n\n| Skill | Purpose |\n| --- | --- |\n"
        "| [`/tdd`](skills/tdd/SKILL.md) | TDD |\n"
        "| [`/code-review`](skills/code-review/SKILL.md) | Review |\n",
        encoding="utf-8",
    )
    for name in ("code-review", "diagnosing-bugs", "setup-git-loopy-skills", "tdd", "to-tickets"):
        _write_skill(checkout / "skills", name, notice=license_bytes.decode("utf-8"))
    _write_triage_template(checkout / "skills")
    _write_profiles(checkout)
    (checkout / "git-loopy" / "python" / "git_loopy").mkdir(parents=True)
    (checkout / "git-loopy" / "python" / "git_loopy" / "VERSION").write_text("0.11.3\n", encoding="utf-8")

    subprocess.run(["git", "-C", str(checkout), "init", "-q", "-b", "main"], check=True)
    subprocess.run(["git", "-C", str(checkout), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(checkout), "config", "user.email", "test@git-loopy.invalid"], check=True)
    subprocess.run(["git", "-C", str(checkout), "config", "commit.gpgsign", "false"], check=True)
    subprocess.run(["git", "-C", str(checkout), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(checkout), "commit", "-qm", "initial tracked tree"], check=True)
    head_sha = subprocess.check_output(
        ["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True
    ).strip()

    # 2. Export the exact `write_source_archive` tarball (Git-free, contains only tracked files).
    tar_path = tmp_path / "archive.tar"
    write_source_archive(checkout, head_sha, "0.11.3", tar_path)
    archive_extract = tmp_path / "archive-extracted"
    archive_extract.mkdir()
    import tarfile

    with tarfile.open(tar_path) as tf:
        tf.extractall(archive_extract, filter="data")
    archive_tree = archive_extract / "git-loopy-0.11.3"
    assert not (archive_tree / ".git").exists()

    # 3. Plant synthetic, structurally valid decoy private material inside `checkout` (and in a
    #    second Git-free copy!) — NEVER touching real host files:
    #    - `skills/azure-mcaps-resource-deployment/SKILL.md` + `scripts/private_helper.sh` + `references/guide.md`
    #    - maintainer scratch files (`git-loopy.env`, `.scratch/notes.md`, `.references/ref.md`, `skills/debug.log`, `profiles/WAYFINDER-MAP.md`)
    for target_root in (checkout,):
        decoy_skill = target_root / "skills" / "azure-mcaps-resource-deployment"
        (decoy_skill / "scripts").mkdir(parents=True)
        (decoy_skill / "references").mkdir(parents=True)
        (decoy_skill / "LICENSE").write_bytes(license_bytes)
        (decoy_skill / "scripts" / "private_helper.sh").write_text(
            "#!/usr/bin/env bash\necho 'synthetic decoy private helper'\n", encoding="utf-8"
        )
        (decoy_skill / "scripts" / "private_helper.sh").chmod(0o755)
        (decoy_skill / "references" / "guide.md").write_text("# Synthetic decoy guide\n", encoding="utf-8")
        (decoy_skill / "SKILL.md").write_text(
            "---\nname: azure-mcaps-resource-deployment\n"
            "description: Synthetic decoy local-only Skill.\n---\n\n"
            "See [guide](./references/guide.md) and `scripts/private_helper.sh`.\n",
            encoding="utf-8",
        )
        (target_root / "git-loopy.env").write_text("# synthetic shell env\n", encoding="utf-8")
        (target_root / "skills" / "git-loopy.env").write_text("# stray env\n", encoding="utf-8")
        (target_root / "skills" / "debug.log").write_text("synthetic log\n", encoding="utf-8")
        (target_root / "skills" / ".scratch").mkdir()
        (target_root / "skills" / ".scratch" / "scratch.md").write_text("# scratch\n", encoding="utf-8")
        (target_root / "skills" / "tdd" / ".references").mkdir()
        (target_root / "skills" / "tdd" / ".references" / "local.md").write_text("# local\n", encoding="utf-8")
        (target_root / "profiles" / "WAYFINDER-MAP.md").write_text("# map\n", encoding="utf-8")
        (target_root / "profiles" / "trace.log").write_text("log\n", encoding="utf-8")

    # Confirm `.gitignore` actually ignores the planted decoy in `checkout` (`git status` stays clean!).
    dirty = subprocess.check_output(
        ["git", "-C", str(checkout), "status", "--porcelain=v1"], text=True
    ).strip()
    assert dirty == "", f"synthetic decoy paths were not git-ignored: {dirty}"

    # Also copy `checkout` WITHOUT `.git` so we prove Git-free directory builds exclude them identically!
    git_free_with_decoy = tmp_path / "git-free-with-decoy"
    shutil.copytree(checkout, git_free_with_decoy, ignore=shutil.ignore_patterns(".git"))
    assert not (git_free_with_decoy / ".git").exists()

    for candidate_root in (checkout, git_free_with_decoy):
        verdict = verify_candidate(candidate_root, repo_root=candidate_root)
        assert verdict.passed, verdict.breaches
        inputs = validate_snapshot_inputs(candidate_root)
        assert "azure-mcaps-resource-deployment" not in inputs.top_level_skills
        assert "azure-mcaps-resource-deployment" not in inputs.selectable_skills

    snap_from_checkout = stage_catalog_snapshot(checkout, tmp_path / "snap-checkout")
    snap_from_git_free_decoy = stage_catalog_snapshot(
        git_free_with_decoy, tmp_path / "snap-git-free-decoy"
    )
    snap_from_archive = stage_catalog_snapshot(archive_tree, tmp_path / "snap-archive")

    assert snap_from_checkout.to_manifest_dict() == snap_from_archive.to_manifest_dict()
    assert snap_from_git_free_decoy.to_manifest_dict() == snap_from_archive.to_manifest_dict()
    staged_paths = {entry.path for entry in snap_from_checkout.files}
    assert not any("azure-mcaps-resource-deployment" in p for p in staged_paths)
    assert not any(
        token in p
        for p in staged_paths
        for token in (".scratch", ".references", "git-loopy.env", "WAYFINDER-MAP.md", ".log")
    )

    # Referencing the local-only Skill from a profile fails closed rather than treating it as public!
    bad_profile_cand = tmp_path / "bad-profile-cand"
    shutil.copytree(git_free_with_decoy, bad_profile_cand)
    (bad_profile_cand / "profiles" / "implementation.md").write_text(
        "---\nrequired-skills:\n  - tdd\npermitted-skills:\n  - azure-mcaps-resource-deployment\naccess: full\n---\n# Impl\n",
        encoding="utf-8",
    )
    bad_verdict = verify_candidate(bad_profile_cand, repo_root=bad_profile_cand)
    assert not bad_verdict.passed
    assert any(
        b.contract == CONTRACT_AGENT_PROFILE and "local-only" in b.subject
        for b in bad_verdict.breaches
    )



def test_a_broken_skill_reference_names_the_reference_that_does_not_resolve(
    tmp_path: Path,
) -> None:
    """A front-door Skill the candidate dropped is a dead route, not a skip."""
    checkout = tmp_path / "candidate"
    checkout.mkdir()
    (checkout / "LICENSE").write_text(DUAL_MIT_NOTICE, encoding="utf-8")
    skills = checkout / "skills"
    for name in ("code-review", "tdd", "to-tickets"):
        _write_skill(skills, name)
    _write_triage_template(skills)
    _write_profiles(checkout)

    verdict = verify_candidate(checkout, repo_root=_repo_root())

    broken = [
        breach
        for breach in verdict.breaches
        if breach.contract == CONTRACT_SKILL_REFERENCE and breach.subject == "grill-me"
    ]
    assert broken, (
        f"expected the Skill reference grill-me to be named, got {verdict.breaches}"
    )
    assert "Skill reference does not resolve: grill-me" in str(broken[0])
    assert all(breach.contract != CONTRACT_AGENT_PROFILE for breach in verdict.breaches)


def test_a_dropped_provisioned_label_names_that_label(tmp_path: Path) -> None:
    """Omitting a default-named row must not hide behind the canonical fallback."""
    repo = _repo_root()
    checkout = _satisfying_checkout(tmp_path, repo)
    _write_triage_template(checkout / "skills", omit="ready-for-agent")

    verdict = verify_candidate(checkout, repo_root=repo)

    dropped = [
        breach
        for breach in verdict.breaches
        if breach.contract == CONTRACT_LABEL_VOCABULARY
        and breach.subject == "ready-for-agent"
    ]
    assert dropped, (
        "expected the Label vocabulary to name ready-for-agent, "
        f"got {verdict.breaches}"
    )
    assert "Label vocabulary stopped providing: ready-for-agent" in str(dropped[0])
    assert all(
        breach.contract == CONTRACT_LABEL_VOCABULARY for breach in verdict.breaches
    )


def _git(root: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def test_a_satisfying_candidate_passes_without_modifying_the_checkout(
    tmp_path: Path,
) -> None:
    repo = _repo_root()
    checkout = _satisfying_checkout(tmp_path, repo)
    status_before = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=repo,
        check=True,
        capture_output=True,
    ).stdout

    verdict = verify_candidate(checkout, repo_root=repo)

    assert verdict.passed is True
    assert verdict.breaches == ()
    status_after = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=repo,
        check=True,
        capture_output=True,
    ).stdout
    assert status_after == status_before


def test_a_working_clone_is_judged_as_it_stands_including_uncommitted_edits(
    tmp_path: Path,
) -> None:
    """No commit, push, or publish is required. HEAD is not the subject."""
    repo = _repo_root()
    checkout = _satisfying_checkout(tmp_path, repo)
    tdd = checkout / "skills" / "tdd"
    tdd_skill = (tdd / "SKILL.md").read_text(encoding="utf-8")
    tdd_license = (tdd / "LICENSE").read_text(encoding="utf-8")
    shutil.rmtree(tdd)
    _git(checkout, "init", "--quiet", "-b", "main")
    _git(checkout, "config", "user.name", "Candidate Test")
    _git(checkout, "config", "user.email", "candidate-test@example.invalid")
    _git(checkout, "config", "commit.gpgsign", "false")
    _git(checkout, "add", "-A")
    _git(checkout, "commit", "--quiet", "-m", "catalog without tdd")
    tdd.mkdir()
    (tdd / "SKILL.md").write_text(tdd_skill, encoding="utf-8")
    (tdd / "LICENSE").write_text(tdd_license, encoding="utf-8")
    assert _git(checkout, "status", "--porcelain") != ""

    verdict = verify_candidate(checkout, repo_root=repo)

    assert verdict.passed is True
    assert verdict.breaches == ()


def test_the_check_reaches_no_network(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def _refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError(f"candidate check must not spawn a process: {args}")

    monkeypatch.setattr(subprocess, "run", _refuse)
    repo = _repo_root()
    checkout = _satisfying_checkout(tmp_path, repo)

    verdict = verify_candidate(checkout, repo_root=repo)

    assert verdict.passed is True


def test_the_operator_command_finds_the_repo_it_is_run_from(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = _repo_root()
    checkout = _satisfying_checkout(tmp_path, repo)
    monkeypatch.chdir(repo)

    code = main([str(checkout)])

    captured = capsys.readouterr()
    assert code == 0
    assert "not a promise about the pin" in captured.out


def test_an_operator_can_judge_a_named_checkout(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _repo_root()
    checkout = _satisfying_checkout(tmp_path, repo)

    code = main([str(checkout), "--repo-root", str(repo)])

    captured = capsys.readouterr()
    assert code == 0
    assert "not a promise about the pin" in captured.out
    assert captured.err == ""


def test_the_operator_command_names_a_broken_contract(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    checkout = tmp_path / "candidate"
    checkout.mkdir()
    (checkout / "LICENSE").write_text(DUAL_MIT_NOTICE, encoding="utf-8")
    _write_skill(checkout / "skills", "code-review")
    _write_skill(checkout / "skills", "to-tickets")
    _write_triage_template(checkout / "skills")
    _write_profiles(checkout)
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "README.md").write_text(
        "| [`/code-review`](https://github.com/bradcstevens/git-loopy-skills/tree/main/skills/code-review) | review |\n",
        encoding="utf-8",
    )

    code = main([str(checkout), "--repo-root", str(repo)])

    captured = capsys.readouterr()
    assert code == 1
    assert "required-skills 'tdd'" in captured.err
    assert captured.out == ""


def test_the_operator_command_names_a_missing_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "missing"
    (tmp_path / "README.md").write_text(
        "| [`/code-review`](https://example.invalid/code-review) | review |\n",
        encoding="utf-8",
    )

    code = main([str(missing), "--repo-root", str(tmp_path)])

    captured = capsys.readouterr()
    assert code == 1
    assert "does not exist" in captured.err
    assert "network" in captured.err


def test_the_operator_command_is_documented_with_snapshot_inputs_and_rebuild() -> None:
    guidance = (_repo_root() / "docs" / "skill-catalog-source.md").read_text(
        encoding="utf-8"
    )

    assert VERIFY_COMMAND in guidance
    assert "uncommitted" in guidance
    assert "profiles/" in guidance
    assert "Rebuild to update an installed Runner" in guidance
    assert "python -m git_loopy.skill_source" in guidance and "retired" in guidance


def test_the_candidate_command_reports_a_valid_profile_set_without_modifying_files(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _repo_root()
    checkout = _satisfying_checkout(tmp_path, repo)
    before = _snapshot_tree(checkout)

    code = main([str(checkout), "--repo-root", str(repo)])

    captured = capsys.readouterr()
    assert code == 0
    assert "Agent profiles" in captured.out
    assert captured.err == ""
    assert _snapshot_tree(checkout) == before


def test_the_candidate_command_reports_every_profile_breach(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _repo_root()
    checkout = _satisfying_checkout(tmp_path, repo)
    profiles = _write_profiles(checkout)
    (profiles / "docs.md").unlink()
    (profiles / "review.md").write_text(
        "---\nmodel: forbidden\naccess: full\n---\n", encoding="utf-8"
    )

    code = main([str(checkout), "--repo-root", str(repo)])

    captured = capsys.readouterr()
    assert code == 1
    for diagnostic in (
        "docs.md [profile-set]",
        "review.md [frontmatter-key]",
        "review.md [review]",
        "review.md [body]",
    ):
        assert diagnostic in captured.err
    assert captured.out == ""


@pytest.mark.parametrize("kind", ["file", "dangling-symlink"])
def test_a_candidate_cannot_hide_invalid_profiles_behind_an_unusable_root(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    repo = _repo_root()
    checkout = _satisfying_checkout(tmp_path, repo)
    profiles = checkout / "profiles"
    for path in profiles.iterdir():
        path.unlink()
    profiles.rmdir()
    if kind == "file":
        profiles.write_text("not profiles\n", encoding="utf-8")
    else:
        profiles.symlink_to(checkout / "absent")

    code = main([str(checkout), "--repo-root", str(repo)])

    captured = capsys.readouterr()
    assert code == 1
    assert "profiles [" in captured.err


def test_a_candidate_without_profiles_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _repo_root()
    checkout = _satisfying_checkout(tmp_path, repo)
    for path in (checkout / "profiles").iterdir():
        path.unlink()
    (checkout / "profiles").rmdir()

    assert main([str(checkout), "--repo-root", str(repo)]) == 1

    assert "expected a profile directory" in capsys.readouterr().err

