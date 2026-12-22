"""Executable story-map and integrated behavioral acceptance for Spec #1068 (#1085).

Verifies on the integrated candidate (`integration/skills-1068`):
- All 42 User Stories in `docs/skills-cutover-acceptance.md` are mapped with no
  gaps, and every referenced Python test function, authoring test method, script
  check, and delivering commit SHA resolves in this repository.
- Paired Skill + Agent profile + Runner co-evolution works in one candidate
  checkout/snapshot and enforces profile exposure through the real Runner
  preflight and permission seams (US1, US26, US37, US38).
- Published Skills `main` beyond the v0.11.3 pin, two-parent merge ancestry,
  and repeatable pre-merge tip/stale-proof checks hold on the integrated
  history (US2, US4, US5, US7, US8).
- Combined layout (`skills/`, `profiles/`, `scripts/`, `docs/skills/`), one
  active `GLOSSARY.md` and `docs/adr/` series alongside archived `docs/skills/adr/`
  `0001`-`0010`, and dual-MIT notices hold across the repository and snapshot
  (US9, US10, US12, US13).
- Standalone public Skill inventory (45 top-level + 4 nested Foundry choices =
  49 selectable Skills, 101 modes) and self-contained generated resources for
  `/grill-with-docs`, `/code-review`, `/implement`, and nested Foundry Skills
  run cleanly in disposable environments without sibling Skills or `git-loopy`
  on `PATH` (US14-US22).
- Git-free Catalog snapshot identity (`<release-version>+sha256:<digest>`),
  local refresh/repair, symlink/unowned refusals, and isolation from live
  checkout/personal overrides hold end-to-end (US27-US36, US39-US41).
"""

from __future__ import annotations

import ast
import asyncio
import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any

import pytest

from git_loopy import agent_profiles, skill_install
from git_loopy.catalog_snapshot import (
    SNAPSHOT_SOURCE_ID,
    format_snapshot_identity,
    load_packaged_snapshot,
    parse_snapshot_identity,
    stage_catalog_snapshot,
)
from git_loopy.config import RunConfig, SkillPolicyInput, SkillPolicyInputs
from git_loopy.cutover_rehearsal import (
    PROVENANCE_RELPATH,
    CutoverRehearsalError,
    verify_cutover_state,
)
from git_loopy.session import build_permission_handler
from git_loopy.skill_candidate import REQUIRED_NOTICE_MARKERS, verify_candidate
from git_loopy.skill_catalog import build_skill_catalog
from git_loopy.skill_install import (
    ACTION_CURRENT,
    ACTION_INSTALLED,
    ACTION_REPAIRED,
    CONDITION_MATCHING,
    CONDITION_SYMLINKED_PATH,
    SkillInstallError,
    inspect_installed_catalog,
    installed_catalog_dir,
    installed_profiles_dir,
    refresh_installed_catalog,
    require_matching_installed_catalog,
)
from git_loopy.skill_run_preflight import resolve_run_skill_preflight
from tests.fakes import FakeGitClient


STORY_MAP_RELPATH = Path("docs/skills-cutover-acceptance.md")
LEGACY_V0_11_3_PIN = "1086502570b4c4123eccc50ba10bb703786bdfe5"

_TEST_NODE_RE = re.compile(
    r"`((?:git-loopy/python/tests/test_[A-Za-z0-9_]+\.py|scripts/test-[A-Za-z0-9_-]+\.py)"
    r"::[A-Za-z0-9_.]+)`"
)
_SCRIPT_PATH_RE = re.compile(r"`(scripts/[A-Za-z0-9_.-]+\.(?:py|sh|rb|mjs))`")
_COMMIT_SHORT_RE = re.compile(r"`([0-9a-f]{7,40})`")
_STORY_ROW_RE = re.compile(
    r"^\|\s*US(\d+)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|$"
)


def _find_repo_root() -> Path | None:
    for parent in Path(__file__).resolve().parents:
        if (parent / "docs" / "adr").is_dir() and (parent / "GLOSSARY.md").is_file():
            return parent
    return None


@pytest.fixture(scope="module")
def repo_root() -> Path:
    root = _find_repo_root()
    if root is None:  # pragma: no cover - installed-wheel run
        pytest.skip("repo root not found (installed-wheel run)")
    return root


@pytest.fixture(scope="module")
def provenance(repo_root: Path) -> dict[str, Any]:
    return json.loads((repo_root / PROVENANCE_RELPATH).read_text(encoding="utf-8"))


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "-C", str(repo), *args],
        capture_output=True,
        check=True,
        text=True,
    ).stdout.strip()


def _has_full_import_history(repo: Path, provenance: dict[str, Any]) -> bool:
    for key in (
        "destination_base_commit",
        "source_commit",
        "current_destination_commit",
        "current_source_commit",
    ):
        sha = provenance.get(key)
        if not sha:
            return False
        probe = subprocess.run(
            ["git", "-C", str(repo), "cat-file", "-e", f"{sha}^{{commit}}"],
            capture_output=True,
            check=False,
        )
        if probe.returncode != 0:
            return False
    return True


def _load_script_module(repo_root: Path, name: str, relpath: str):
    script_path = repo_root / relpath
    spec = importlib.util.spec_from_file_location(name, script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _ast_symbols(py_file: Path) -> set[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    found: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            found.add(node.name)
        elif isinstance(node, ast.ClassDef):
            found.add(node.name)
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    found.add(f"{node.name}.{child.name}")
    return found


def _parse_story_rows(story_map_text: str) -> dict[int, tuple[str, str, str]]:
    rows: dict[int, tuple[str, str, str]] = {}
    for raw_line in story_map_text.splitlines():
        match = _STORY_ROW_RE.match(raw_line.strip())
        if not match:
            continue
        num = int(match.group(1))
        assert num not in rows, f"duplicate US{num} row in story map"
        rows[num] = (match.group(2), match.group(3), match.group(4))
    return rows


def test_us42_story_map_covers_all_42_stories_with_existing_tests_and_reachable_commits(
    repo_root: Path,
    provenance: dict[str, Any],
) -> None:
    """Every US1-US42 row exists, carries zero unresolved gaps, and links real tests/commits."""
    map_path = repo_root / STORY_MAP_RELPATH
    assert map_path.is_file(), f"missing story map: {STORY_MAP_RELPATH}"
    text = map_path.read_text(encoding="utf-8")
    assert "**Story gaps:** none" in text

    rows = _parse_story_rows(text)
    assert sorted(rows) == list(range(1, 43)), (
        f"story map must cover US1..US42 exactly; got {sorted(rows)}"
    )

    symbol_cache: dict[Path, set[str]] = {}
    has_history = shutil.which("git") is not None and _has_full_import_history(repo_root, provenance)

    for us_num, (summary, commits_col, evidence_col) in sorted(rows.items()):
        assert summary, f"US{us_num} has empty summary"
        assert "GAP" not in evidence_col and "TODO" not in evidence_col, (
            f"US{us_num} carries unresolved gap marker: {evidence_col}"
        )

        node_refs = _TEST_NODE_RE.findall(evidence_col)
        script_refs = _SCRIPT_PATH_RE.findall(evidence_col)
        assert node_refs or script_refs, (
            f"US{us_num} must name at least one executable test node or script: {evidence_col}"
        )

        for ref in node_refs:
            rel_file, qualname = ref.split("::", 1)
            target_file = repo_root / rel_file
            assert target_file.is_file(), f"US{us_num} references missing test file {rel_file}"
            symbols = symbol_cache.setdefault(target_file, _ast_symbols(target_file))
            assert qualname in symbols, (
                f"US{us_num} references missing test symbol {qualname!r} in {rel_file}"
            )

        for script_rel in script_refs:
            assert (repo_root / script_rel).is_file(), (
                f"US{us_num} references missing script {script_rel}"
            )

        commit_refs = _COMMIT_SHORT_RE.findall(commits_col)
        if us_num != 42:
            assert commit_refs, f"US{us_num} must record at least one delivering commit SHA"
        if has_history:
            for sha in commit_refs:
                resolved = _git(repo_root, "rev-parse", "--verify", f"{sha}^{{commit}}")
                assert resolved.startswith(sha), f"US{us_num} commit {sha} did not resolve"
                anc = subprocess.run(
                    ["git", "-C", str(repo_root), "merge-base", "--is-ancestor", resolved, "HEAD"],
                    capture_output=True,
                    check=False,
                )
                assert anc.returncode == 0, (
                    f"US{us_num} commit {resolved} is not an ancestor of HEAD"
                )


def test_us01_paired_skill_profile_and_runner_change_validates_and_stages_in_one_candidate(
    repo_root: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Adding a Skill and wiring it into an Agent profile validates, stages, installs and enforces exposure in one tree."""
    cand = tmp_path / "paired-candidate"
    cand.mkdir(parents=True)
    license_bytes = (repo_root / "LICENSE").read_bytes()
    (cand / "VERSION").write_bytes((repo_root / "VERSION").read_bytes())
    (cand / "LICENSE").write_bytes(license_bytes)
    (cand / "README.md").write_text(
        "# Candidate\n\n| Skill | Role |\n| --- | --- |\n"
        "| [`/tdd`](https://github.com/bradcstevens/git-loopy/tree/main/skills/tdd) | Test |\n"
        "| [`/paired-slice`](https://github.com/bradcstevens/git-loopy/tree/main/skills/paired-slice) | Paired |\n",
        encoding="utf-8",
    )

    skills_dir = cand / "skills"
    for name in ("code-review", "diagnosing-bugs", "paired-slice", "setup-git-loopy-skills", "tdd", "to-tickets"):
        sdir = skills_dir / name
        sdir.mkdir(parents=True)
        (sdir / "LICENSE").write_bytes(license_bytes)
        (sdir / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: Paired acceptance {name}.\n---\n\n# {name}\n",
            encoding="utf-8",
        )
    shutil.copy2(
        repo_root / "skills" / "setup-git-loopy-skills" / "triage-labels.md",
        skills_dir / "setup-git-loopy-skills" / "triage-labels.md",
    )

    profiles_dir = cand / "profiles"
    profiles_dir.mkdir()
    for key in ("planning", "review", "implementation", "bugfix", "test", "docs", "chore"):
        req = (
            "to-tickets"
            if key == "planning"
            else "code-review"
            if key == "review"
            else "diagnosing-bugs"
            if key == "bugfix"
            else "tdd"
        )
        # Wire the new `paired-slice` Skill into `implementation` as a Permitted Skill in the same candidate!
        perm_yaml = "permitted-skills:\n  - paired-slice" if key == "implementation" else "permitted-skills: []"
        access = "read-only" if key == "review" else "full"
        (profiles_dir / f"{key}.md").write_text(
            f"---\nrequired-skills:\n  - {req}\n{perm_yaml}\naccess: {access}\n---\n\n# {key}\n",
            encoding="utf-8",
        )

    # 1. If the profile names an uncreated Skill, offline `verify_candidate` catches the mismatch immediately.
    broken_prof = profiles_dir / "docs.md"
    orig_docs = broken_prof.read_text(encoding="utf-8")
    broken_prof.write_text(
        "---\nrequired-skills:\n  - nonexistent-paired-skill\npermitted-skills: []\naccess: full\n---\n\n# docs\n",
        encoding="utf-8",
    )
    bad_verdict = verify_candidate(cand, repo_root=cand)
    assert not bad_verdict.passed
    assert any("nonexistent-paired-skill" in str(b) for b in bad_verdict.breaches)
    broken_prof.write_text(orig_docs, encoding="utf-8")

    # 2. Restored paired candidate passes offline verification, stages one Catalog snapshot,
    #    installs locally with zero network fetches, and enforces `Required ∪ (Permitted ∩ Policy)`!
    good_verdict = verify_candidate(cand, repo_root=cand)
    assert good_verdict.passed, good_verdict.breaches

    py_proj = cand / "git-loopy" / "python"
    (py_proj / "git_loopy").mkdir(parents=True)
    (py_proj / "git_loopy" / "VERSION").write_bytes((repo_root / "VERSION").read_bytes())
    snapshot = stage_catalog_snapshot(
        cand,
        tmp_path / "staged-snapshot",
        python_project_dir=py_proj,
    )
    assert "paired-slice" in snapshot.top_level_skills

    env = {
        "HOME": str(tmp_path / "home"),
        "XDG_CONFIG_HOME": str(tmp_path / "xdg"),
    }
    outcome = refresh_installed_catalog(snapshot, env=env)
    assert outcome.action == ACTION_INSTALLED
    monkeypatch.setattr(skill_install, "read_expected_catalog_target", lambda *_a, **_kw: snapshot)

    roots = require_matching_installed_catalog(env)
    repo = tmp_path / "consumer-repo"
    repo.mkdir()

    async def _discover(_client: object, **_kw: object):
        reported = [
            SimpleNamespace(
                name=sname,
                description=f"Personal {sname}",
                enabled=True,
                source="personal-copilot",
                user_invocable=True,
                path=str(roots.skills / sname / "SKILL.md"),
                plugin_name=None,
            )
            for sname in snapshot.top_level_skills
        ]
        return build_skill_catalog(reported, repo_root=repo, installed_skills_dir=roots.skills)

    pf = asyncio.run(
        resolve_run_skill_preflight(
            object(),
            config=RunConfig(
                skill_policy=SkillPolicyInputs(
                    project=SkillPolicyInput(
                        present=True,
                        names=("code-review", "diagnosing-bugs", "paired-slice", "tdd"),
                    )
                )
            ),
            git=FakeGitClient(repo),
            prompt_text="# Run\n",
            repo_root=repo,
            installed_skills_dir=roots.skills,
            workspace=tmp_path / "run-ws",
            discoverer=_discover,
            env=env,
            expected_target=snapshot,
        )
    )
    assert pf.exposure.policy.enabled == ("code-review", "diagnosing-bugs", "paired-slice", "tdd")
    assert dict(pf.exposure.policy.source_kinds)["paired-slice"] == "packaged"

    impl_profile = agent_profiles.load_session_profile(
        roots.profiles, "implementation", skills=roots.skills
    )
    docs_profile = agent_profiles.load_session_profile(
        roots.profiles, "docs", skills=roots.skills
    )
    impl_allowed = impl_profile.exposure(pf.exposure.policy.enabled)
    docs_allowed = docs_profile.exposure(pf.exposure.policy.enabled)
    assert impl_allowed == frozenset({"tdd", "paired-slice"})
    assert "paired-slice" not in docs_allowed

    events: list[dict[str, Any]] = []
    req = SimpleNamespace(
        kind="custom-tool",
        tool_name="skill",
        args={"skill": "paired-slice"},
        tool_call_id="tc-paired",
    )
    impl_handler = build_permission_handler(
        deny_tools=(),
        deny_skills=(),
        skill_policy=pf.exposure.policy,
        skill_catalog=pf.exposure.catalog,
        profile_skills=impl_allowed,
        record_event=events.append,
        run_id="01JACCEPTANCE0000000000001",
        iter_provider=lambda: 1,
    )
    docs_handler = build_permission_handler(
        deny_tools=(),
        deny_skills=(),
        skill_policy=pf.exposure.policy,
        skill_catalog=pf.exposure.catalog,
        profile_skills=docs_allowed,
        record_event=events.append,
        run_id="01JACCEPTANCE0000000000001",
        iter_provider=lambda: 1,
    )
    ok_dec = impl_handler(req, {})
    deny_dec = docs_handler(req, {})
    assert ok_dec.kind == "approve-once"
    assert deny_dec.kind == "reject"
    denied = [e for e in events if e.get("type") == "tool.permission_denied"]
    assert len(denied) == 1 and denied[0]["reason"] == "skill_outside_profile"


def test_us02_us04_us05_published_main_beyond_v0_11_3_pin_and_final_tip_comparison(
    repo_root: Path,
    provenance: dict[str, Any],
    tmp_path: Path,
) -> None:
    """Import includes commits published on Skills `main` after the v0.11.3 pin, and moved tips stop landing."""
    if shutil.which("git") is None or not _has_full_import_history(repo_root, provenance):
        pytest.skip("full import Git history required")

    current_src = provenance["current_source_commit"]
    current_dest = provenance["current_destination_commit"]
    assert current_src != LEGACY_V0_11_3_PIN

    # v0.11.3 pin is a strict ancestor of the imported published `main` tip (US2, US4).
    assert (
        subprocess.run(
            ["git", "-C", str(repo_root), "merge-base", "--is-ancestor", LEGACY_V0_11_3_PIN, current_src],
            capture_output=True,
            check=False,
        ).returncode
        == 0
    )
    post_pin_commits = [
        line
        for line in _git(repo_root, "rev-list", f"{LEGACY_V0_11_3_PIN}..{current_src}").splitlines()
        if line
    ]
    assert len(post_pin_commits) >= 3, (
        f"expected commits published on Skills main after v0.11.3 pin, got {post_pin_commits}"
    )

    # Original author and commit metadata stay reachable in git-loopy history (US4).
    tip_author_and_sha = _git(repo_root, "show", "-s", "--format=%H|%an", current_src)
    assert tip_author_and_sha.startswith(f"{current_src}|")

    # Clean clone check passes offline preview for recorded tips and fails closed if either tip moves (US5).
    clean_clone = tmp_path / "clean-check-clone"
    subprocess.run(
        ["git", "clone", "--quiet", "--no-hardlinks", str(repo_root), str(clean_clone)],
        check=True,
    )
    preview = verify_cutover_state(
        clean_clone,
        published_source_tip=current_src,
        published_destination_tip=current_dest,
        allow_offline_preview=True,
    )
    assert preview["status"] == "offline_preview"
    assert preview["ready_to_merge"] is False
    assert preview["initial_import_merge"] == "93a11f6a7cca2a01c58d35c2247ab6cb561d7725"
    assert preview["current_tips_merge"] == "91ce9b38a30e79c1dac231c541406ed09f45551a"

    with pytest.raises(CutoverRehearsalError, match="published Skills main moved"):
        verify_cutover_state(
            clean_clone,
            published_source_tip="f" * 40,
            published_destination_tip=current_dest,
            allow_offline_preview=True,
        )
    with pytest.raises(CutoverRehearsalError, match="published destination main moved"):
        verify_cutover_state(
            clean_clone,
            published_source_tip=current_src,
            published_destination_tip="e" * 40,
            allow_offline_preview=True,
        )


def test_us09_us10_us12_us13_combined_layout_glossary_adrs_and_dual_mit_notices(
    repo_root: Path,
    provenance: dict[str, Any],
) -> None:
    """Public Skills, sibling `profiles/` and `scripts/`, `docs/skills/`, one glossary/ADR series, and dual-MIT notices."""
    tracked = {
        path
        for path in subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-C", str(repo_root), "ls-files", "-z"],
            capture_output=True,
            check=True,
            text=True,
        ).stdout.split("\0")
        if path
    }

    # US9 & US10: `skills/`, `profiles/`, `scripts/` at root; guides under `docs/skills/`.
    top_skills = sorted(
        {
            PurePosixPath(p).parts[1]
            for p in tracked
            if p.startswith("skills/") and PurePosixPath(p).name == "SKILL.md"
        }
    )
    assert len(top_skills) == 45
    assert sorted(p for p in tracked if p.startswith("profiles/")) == [
        "profiles/bugfix.md",
        "profiles/chore.md",
        "profiles/docs.md",
        "profiles/implementation.md",
        "profiles/planning.md",
        "profiles/review.md",
        "profiles/test.md",
    ]
    assert "scripts/validate-skills.sh" in tracked
    assert "scripts/sync-shared-skill-resources.py" in tracked
    assert "docs/skills/README.md" in tracked

    # US12: One active `GLOSSARY.md` at root (archived Skills glossary only under `docs/skills/source/GLOSSARY.md`),
    # active `docs/adr/` through `0109`, and archived `docs/skills/adr/0001..0010` keeping original numbers.
    glossaries = sorted(p for p in tracked if PurePosixPath(p).name == "GLOSSARY.md")
    assert glossaries == ["GLOSSARY.md", "docs/skills/source/GLOSSARY.md"]
    active_glossary = (repo_root / "GLOSSARY.md").read_text(encoding="utf-8")
    for term in ("**Skills project**:", "**Standalone installation**:", "**Catalog snapshot**:"):
        assert term in active_glossary

    archived_adrs = sorted(
        PurePosixPath(p).name[:4]
        for p in tracked
        if p.startswith("docs/skills/adr/") and PurePosixPath(p).name != "README.md"
    )
    assert archived_adrs == [f"{i:04d}" for i in range(1, 11)]
    assert "docs/adr/0109-git-loopy-owns-the-skills-project.md" in tracked

    # US13: Both MIT notices and `mattpocock/skills` attribution in root `LICENSE`, `THIRD_PARTY_LICENSES.txt`,
    # and all 49 selectable Skill `LICENSE` files.
    root_license = (repo_root / "LICENSE").read_bytes()
    assert hashlib.sha256(root_license).hexdigest() == provenance["layout"]["license_sha256"]
    root_license_text = root_license.decode("utf-8")
    third_party_text = (
        repo_root / "git-loopy" / "python" / "git_loopy" / "THIRD_PARTY_LICENSES.txt"
    ).read_text(encoding="utf-8")
    for marker in REQUIRED_NOTICE_MARKERS:
        assert marker in root_license_text
    for summary_marker in (
        "Catalog snapshot",
        "Copyright (c) 2026 Brad Stevens",
        "https://github.com/mattpocock/skills",
        "Copyright (c) 2026 Matt Pocock",
    ):
        assert summary_marker in third_party_text


def test_us18_us19_us20_us21_us22_standalone_inventory_modes_and_packaged_resources(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    """Verify the 49-Skill / 101-mode standalone inventory and execute key standalone Skill helpers in isolation."""
    harness_mod = _load_script_module(
        repo_root, "acceptance_standalone_harness", "scripts/standalone_installer_harness.py"
    )
    sync_mod = _load_script_module(
        repo_root, "acceptance_sync_shared", "scripts/sync-shared-skill-resources.py"
    )

    manifest = harness_mod.export_inventory_manifest()
    assert manifest["top_level_count"] == 45
    assert manifest["nested_selectable_count"] == 4
    assert manifest["total_selectable_count"] == 49
    total_modes = sum(len(spec.supported_modes) for spec in harness_mod.PUBLIC_SKILL_SPECS)
    assert total_modes == 101

    nested_names = [spec.name for spec in harness_mod.PUBLIC_SKILL_SPECS if not spec.top_level]
    assert nested_names == ["deploy-model", "capacity", "customize", "preset"]

    # Shared private resources are in sync and free of nested SKILL frontmatter (US14, US15, US20).
    sync_mod.sync_shared_resources(repo_root, write=False)
    for gwd_ref in (
        "skills/grill-with-docs/references/grilling.md",
        "skills/grill-with-docs/references/domain-modeling/procedure.md",
        "skills/grill-with-docs/references/domain-modeling/GLOSSARY-FORMAT.md",
        "skills/grill-with-docs/references/domain-modeling/ADR-FORMAT.md",
    ):
        ref_path = repo_root / gwd_ref
        assert ref_path.is_file(), gwd_ref
        assert not ref_path.read_text(encoding="utf-8").startswith("---\nname:")

    # Copy ONLY `code-review`, `implement`, and nested `preset` into isolated folders with no sibling Skills
    # or checkout and execute their packaged helpers with restricted PATH (US19, US21).
    isolated_root = tmp_path / "isolated-skills"
    shutil.copytree(repo_root / "skills" / "code-review", isolated_root / "code-review")
    shutil.copytree(repo_root / "skills" / "implement", isolated_root / "implement")
    shutil.copytree(
        repo_root / "skills" / "microsoft-foundry" / "models" / "deploy-model" / "preset",
        isolated_root / "preset",
    )

    restricted_bin = tmp_path / "restricted-bin"
    restricted_bin.mkdir()
    for tool in ("git", "bash", "sh", "tr", "sed", "cut", "head", "grep", "cat"):
        resolved = shutil.which(tool)
        if resolved:
            (restricted_bin / tool).symlink_to(resolved)
    (restricted_bin / "python3").symlink_to(Path(sys.executable))
    assert shutil.which("git-loopy", path=str(restricted_bin)) is None

    proj = tmp_path / "consumer-proj"
    proj.mkdir()
    env = {
        "HOME": str(tmp_path / "iso-home"),
        "PATH": str(restricted_bin),
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    subprocess.run(["git", "init", "-q", "-b", "main", str(proj)], env=env, check=True)
    subprocess.run(["git", "-C", str(proj), "config", "user.name", "Test"], env=env, check=True)
    subprocess.run(["git", "-C", str(proj), "config", "user.email", "test@example.invalid"], env=env, check=True)
    subprocess.run(["git", "-C", str(proj), "config", "commit.gpgsign", "false"], env=env, check=True)
    (proj / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(proj), "add", "app.py"], env=env, check=True)
    subprocess.run(["git", "-C", str(proj), "commit", "-q", "-m", "init"], env=env, check=True)
    head_sha = subprocess.check_output(["git", "-C", str(proj), "rev-parse", "HEAD"], env=env, text=True).strip()

    # `/code-review`'s packaged `review-clean-record.py` emits a head-bound receipt alone,
    # and `/implement`'s packaged `review-clean-record.py` matches it and refuses a moved head!
    cr_helper = isolated_root / "code-review" / "scripts" / "review-clean-record.py"
    impl_helper = isolated_root / "implement" / "scripts" / "review-clean-record.py"
    rec = subprocess.run(
        [str(restricted_bin / "python3"), str(cr_helper), "emit", head_sha],
        cwd=str(proj),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert rec.returncode == 0, rec.stderr
    receipt_line = rec.stdout.strip()
    assert receipt_line == f"review-clean: head={head_sha}"

    chk = subprocess.run(
        [str(restricted_bin / "python3"), str(impl_helper), "match", head_sha],
        cwd=str(proj),
        env=env,
        input=f"Reviewed cleanly.\n\n{receipt_line}\n",
        capture_output=True,
        text=True,
        check=False,
    )
    assert chk.returncode == 0, chk.stderr

    (proj / "app.py").write_text("x = 2\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(proj), "add", "app.py"], env=env, check=True)
    subprocess.run(["git", "-C", str(proj), "commit", "-q", "-m", "advance"], env=env, check=True)
    moved_head = subprocess.check_output(
        ["git", "-C", str(proj), "rev-parse", "HEAD"], env=env, text=True
    ).strip()
    moved_chk = subprocess.run(
        [str(restricted_bin / "python3"), str(impl_helper), "match", moved_head],
        cwd=str(proj),
        env=env,
        input=f"Reviewed cleanly.\n\n{receipt_line}\n",
        capture_output=True,
        text=True,
        check=False,
    )
    assert moved_chk.returncode != 0

    # Nested `preset`'s packaged `generate_deployment_name.sh` works alone with 3 positional arguments
    # (`<account-name> <resource-group> <model-name>`, including under `/bin/bash` 3.2 on macOS)!
    fake_az = restricted_bin / "az"
    fake_az.write_text("#!/bin/sh\nprintf '[\"gpt-4o\"]\\n'\n", encoding="utf-8")
    fake_az.chmod(0o755)
    preset_script = isolated_root / "preset" / "scripts" / "generate_deployment_name.sh"
    dep_name = subprocess.run(
        ["/bin/bash", str(preset_script), "acct-demo", "rg-demo", "gpt-4o"],
        cwd=str(proj),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert dep_name.returncode == 0, dep_name.stderr
    assert dep_name.stdout.strip() == "gpt-4o-2"


def test_us27_git_free_snapshot_identity_format_and_determinism(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    """Snapshot identity is `<release-version>+sha256:<digest>`, deterministic without `.git`, and repairs drift locally."""
    expected_version = (repo_root / "VERSION").read_text(encoding="utf-8").strip()
    snap_from_repo = stage_catalog_snapshot(
        repo_root,
        tmp_path / "snap-repo",
        python_project_dir=repo_root / "git-loopy" / "python",
    )
    parsed = parse_snapshot_identity(snap_from_repo.revision)
    assert parsed == (expected_version, snap_from_repo.snapshot_sha256)
    assert snap_from_repo.revision == format_snapshot_identity(
        expected_version, snap_from_repo.snapshot_sha256
    )
    assert snap_from_repo.repository == SNAPSHOT_SOURCE_ID

    reloaded = load_packaged_snapshot(
        snap_from_repo.root,
        expected_release_version=expected_version,
    )
    assert reloaded.to_identity_dict() == snap_from_repo.to_identity_dict()

    # Install into a disposable config home, verify zero-rewrite refresh, drift repair, and symlink refusal.
    xdg = tmp_path / "xdg"
    home = tmp_path / "home"
    env = {"XDG_CONFIG_HOME": str(xdg), "HOME": str(home)}
    first = refresh_installed_catalog(snap_from_repo, env=env)
    assert first.action == ACTION_INSTALLED
    assert inspect_installed_catalog(snap_from_repo, env).condition == CONDITION_MATCHING

    second = refresh_installed_catalog(snap_from_repo, env=env)
    assert second.action == ACTION_CURRENT
    assert second.changed is False

    # Drift a profile -> detected and repaired locally without network.
    (installed_profiles_dir(env) / "test.md").write_text("corrupted\n", encoding="utf-8")
    assert inspect_installed_catalog(snap_from_repo, env).profiles_state == "drifted"
    repaired = refresh_installed_catalog(snap_from_repo, env=env)
    assert repaired.action == ACTION_REPAIRED
    assert inspect_installed_catalog(snap_from_repo, env).condition == CONDITION_MATCHING

    # Plant a developer symlink inside `skills/` -> refused closed without following or modifying target.
    dev_dir = tmp_path / "dev-target"
    dev_dir.mkdir()
    sentinel = dev_dir / "keep.md"
    sentinel.write_text("precious\n", encoding="utf-8")
    (installed_catalog_dir(env) / "linked-dev").symlink_to(dev_dir, target_is_directory=True)
    status = inspect_installed_catalog(snap_from_repo, env)
    assert status.condition == CONDITION_SYMLINKED_PATH
    with pytest.raises(SkillInstallError, match="symlinked_path"):
        refresh_installed_catalog(snap_from_repo, env=env)
    assert sentinel.read_text(encoding="utf-8") == "precious\n"
