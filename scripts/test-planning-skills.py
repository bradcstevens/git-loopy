#!/usr/bin/env python3
"""Authoring suite for #1073: isolated planning, setup, discovery and authoring Skills.

Exercises all 22 Skills in the `1073` inventory group sequentially in disposable
homes with the real `skills@1.10.1` installer, restricted PATH (no `git-loopy`),
substitute tracker/GitHub/GitLab CLIs, and the candidate Git remote deleted
before use-time execution:
- `setup-git-loopy-skills`: `github-tracker`, `gitlab-tracker`,
  `local-markdown-tracker`, `other-tracker`, unapproved draft refusal, legacy
  glossary migration & declined migration, custom role overrides, paginated label
  creation, re-run refresh preserving surrounding hand-owned `AGENTS.md` sections
  and `PRs as a request surface: yes.`, and missing seed template failure.
- `to-spec`: `remote-tracker` (Planner ready vs fallback when `git-loopy` /
  hook absent, `ready-for-human` only, never `ready-for-agent`), `local-scratch`,
  unconfirmed seam stop, unbounded deliberate load rejection, and missing tracker
  prerequisite failure.
- `to-tickets`: `remote-tracker` (numeric DB `.id` `/sub_issues` +
  `/dependencies/blocked_by`, stage before `ready-for-agent`, retry idempotency
  after partial failure), `local-markdown`, unapproved graph stop, cycle /
  self-edge / unknown-blocker / non-execution task-type / unapproved
  `parallel-safe` refusals.
- `triage`: `attention-queue`, `triage-item` (including `.out-of-scope/` vs
  already-implemented `wontfix` and inline packaged grilling/domain-modeling),
  `quick-override` (including `Spec:` / `PRD:` / `wayfinder:map` guard removing
  `ready-for-agent`), and `resume-session`.
- `wayfinder`: `chart-the-map` (approval gate, no-fog stop, create-then-wire)
  and `work-through-the-map` (claim-first, HITL stop, resolution + fog graduation
  + `/to-spec` handoff recommendation without auto-running it).
- `github-repo-setup`: `private-visibility`, `public-visibility`, mandatory
  visibility ask even when pre-specified, staged secret refusal, and remote SHA
  verification.
- `ask`, `chief-of-staff`, `codebase-design`, `improve-codebase-architecture`
  (`directed-scan` & `hotspot-scan`), `loop-me` (`named-workflow` &
  `discover-workflows`), `mermaid-diagrams`, `perfect-docs`, `prototype`
  (`logic-branch`, `ui-branch`, `direct-ticket`, `nested`), `research`
  (`direct-ticket`, `nested`), `retro`, `show-me`, `software-factory`, `teach`,
  `to-questionnaire`, `wait-what`, `writing-for-agents`.
- Shared-resource drift detection and regeneration preserving hand-owned guidance.
"""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

import planning_client_harness as plan_mod  # noqa: E402
import standalone_installer_harness as harness_mod  # noqa: E402


def _load_sync_module():
    path = REPO_ROOT / "scripts" / "sync-shared-skill-resources.py"
    spec = importlib.util.spec_from_file_location("sync_shared_skill_resources", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


sync_mod = _load_sync_module()
INCLUDE_STAGED = os.environ.get("STANDALONE_INSTALLER_INCLUDE_STAGED") == "1"


def _default_scratch_base() -> Path:
    explicit = os.environ.get("STANDALONE_INSTALLER_SCRATCH")
    if explicit:
        return Path(explicit).expanduser().resolve()
    xdg_cache = os.environ.get("XDG_CACHE_HOME")
    if xdg_cache:
        return Path(xdg_cache).expanduser().resolve() / "git-loopy-planning-tests"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "git-loopy-planning-tests"
    return Path.home() / ".cache" / "git-loopy-planning-tests"


def _make_restricted_bin(dest: Path) -> str:
    dest.mkdir(parents=True, exist_ok=True)
    for tool in ("python3", "git", "bash", "sh", "grep", "cat"):
        resolved = shutil.which(tool)
        if resolved:
            link = dest / tool
            if not link.exists():
                link.symlink_to(resolved)
    assert shutil.which("git-loopy", path=str(dest)) is None
    return str(dest)


def _init_git_repo(path: Path, env: dict[str, str], *, branch: str = "main") -> str:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", branch, str(path)], env=env, check=True)
    for k, v in (
        ("user.name", "Planning Test"),
        ("user.email", "planning@example.invalid"),
        ("commit.gpgsign", "false"),
    ):
        subprocess.run(["git", "-C", str(path), "config", k, v], env=env, check=True)
    (path / "README.md").write_text("# Fixture\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(path), "add", "README.md"], env=env, check=True)
    subprocess.run(["git", "-C", str(path), "commit", "-q", "-m", "initial"], env=env, check=True)
    return subprocess.run(
        ["git", "-C", str(path), "rev-parse", "HEAD"], env=env, capture_output=True, text=True, check=True
    ).stdout.strip()


def _make_substitute_gh(
    bin_dir: Path,
    state_dir: Path,
    *,
    fail_auth: bool = False,
    fail_edge_once: bool = False,
) -> Path:
    """Create a stateful substitute `gh` CLI backing issues, database `.id`, `/sub_issues`, `/dependencies/blocked_by`, labels and repo creation."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)
    gh_path = bin_dir / "gh"
    gh_path.write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, re, subprocess, sys\n"
        f"state = pathlib.Path({str(state_dir)!r})\n"
        "args = sys.argv[1:]\n"
        "with (state / 'gh-calls.jsonl').open('a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps(args) + '\\n')\n"
        f"if {fail_auth!r}:\n"
        "    sys.stderr.write('gh: authentication required\\n')\n"
        "    raise SystemExit(4)\n"
        "issues_f = state / 'issues.json'\n"
        "issues = json.loads(issues_f.read_text(encoding='utf-8')) if issues_f.is_file() else {}\n"
        "labels_f = state / 'labels.json'\n"
        "labels = json.loads(labels_f.read_text(encoding='utf-8')) if labels_f.is_file() else ['existing-keep']\n"
        "if args[:2] == ['auth', 'status']:\n"
        "    print('Logged in to github.com as fixture-owner')\n"
        "    raise SystemExit(0)\n"
        "if args[:2] == ['repo', 'view']:\n"
        "    print(json.dumps({'nameWithOwner': 'fixture-owner/repo'}))\n"
        "    raise SystemExit(0)\n"
        "if args[:2] == ['repo', 'create']:\n"
        "    bare = os.environ['SUBSTITUTE_BARE_REMOTE']\n"
        "    src = next(a.split('=', 1)[1] for a in args if a.startswith('--source='))\n"
        "    rem = next(a.split('=', 1)[1] for a in args if a.startswith('--remote='))\n"
        "    subprocess.run(['git', 'init', '-q', '--bare', bare], check=True)\n"
        "    rems = subprocess.check_output(['git', '-C', src, 'remote'], text=True).split()\n"
        "    if rem not in rems:\n"
        "        subprocess.run(['git', '-C', src, 'remote', 'add', rem, bare], check=True)\n"
        "    print('https://github.example.invalid/' + args[2])\n"
        "    raise SystemExit(0)\n"
        "if args[:2] == ['label', 'create']:\n"
        "    name = args[2]\n"
        "    if name not in labels:\n"
        "        labels.append(name)\n"
        "        labels_f.write_text(json.dumps(labels), encoding='utf-8')\n"
        "    print(f'created-label:{name}')\n"
        "    raise SystemExit(0)\n"
        "if args[:1] == ['api']:\n"
        "    if args[1:3] == ['user', '--jq']:\n"
        "        print('fixture-owner')\n"
        "        raise SystemExit(0)\n"
        "    if '--paginate' in args and 'labels' in ' '.join(args):\n"
        "        for l in labels:\n"
        "            print(l)\n"
        "        raise SystemExit(0)\n"
        "    if '--paginate' in args and 'pulls' in ' '.join(args):\n"
        "        prs_f = state / 'pulls.json'\n"
        "        print(prs_f.read_text(encoding='utf-8') if prs_f.is_file() else '[]')\n"
        "        raise SystemExit(0)\n"
        "    m_commit = re.search(r'repos/[^/]+/[^/]+/commits/([^\\s]+)', ' '.join(args))\n"
        "    if m_commit:\n"
        "        bare = os.environ['SUBSTITUTE_BARE_REMOTE']\n"
        "        sha = subprocess.check_output(['git', '-C', bare, 'rev-parse', m_commit.group(1)], text=True).strip()\n"
        "        print(sha)\n"
        "        raise SystemExit(0)\n"
        "    m_id = re.search(r'repos/[^/]+/[^/]+/issues/(\\d+)$', args[1])\n"
        "    if m_id and '--jq' in args:\n"
        "        num = m_id.group(1)\n"
        "        print(issues[num]['db_id'])\n"
        "        raise SystemExit(0)\n"
        "    if args[1:3] == ['--method', 'POST']:\n"
        "        endpoint = args[3]\n"
        "        field = args[args.index('-F') + 1]\n"
        "        m_sub = re.search(r'issues/(\\d+)/sub_issues$', endpoint)\n"
        "        if m_sub:\n"
        "            parent = m_sub.group(1)\n"
        "            child_db = int(field.split('=', 1)[1])\n"
        "            child_num = next(k for k, v in issues.items() if v['db_id'] == child_db)\n"
        "            subs = issues[parent].setdefault('sub_issues', [])\n"
        "            if int(child_num) not in subs:\n"
        "                subs.append(int(child_num))\n"
        "            issues_f.write_text(json.dumps(issues), encoding='utf-8')\n"
        "            print('{}')\n"
        "            raise SystemExit(0)\n"
        "        m_dep = re.search(r'issues/(\\d+)/dependencies/blocked_by$', endpoint)\n"
        "        if m_dep:\n"
        f"            if {fail_edge_once!r} and not (state / 'failed-once').exists():\n"
        "                (state / 'failed-once').write_text('1', encoding='utf-8')\n"
        "                sys.stderr.write('gh: transient 502 on blocked_by\\n')\n"
        "                raise SystemExit(1)\n"
        "            child = m_dep.group(1)\n"
        "            blk_db = int(field.split('=', 1)[1])\n"
        "            blk_num = next(k for k, v in issues.items() if v['db_id'] == blk_db)\n"
        "            deps = issues[child].setdefault('blocked_by', [])\n"
        "            if int(blk_num) not in deps:\n"
        "                deps.append(int(blk_num))\n"
        "            issues_f.write_text(json.dumps(issues), encoding='utf-8')\n"
        "            print('{}')\n"
        "            raise SystemExit(0)\n"
        "    m_get_sub = re.search(r'issues/(\\d+)/sub_issues$', args[1])\n"
        "    if m_get_sub:\n"
        "        p = m_get_sub.group(1)\n"
        "        print(json.dumps([{'number': n} for n in issues[p].get('sub_issues', [])]))\n"
        "        raise SystemExit(0)\n"
        "    m_get_dep = re.search(r'issues/(\\d+)/dependencies/blocked_by$', args[1])\n"
        "    if m_get_dep:\n"
        "        c = m_get_dep.group(1)\n"
        "        print(json.dumps([{'number': n} for n in issues[c].get('blocked_by', [])]))\n"
        "        raise SystemExit(0)\n"
        "if args[:2] == ['issue', 'create']:\n"
        "    title = args[args.index('--title') + 1]\n"
        "    body = pathlib.Path(args[args.index('--body-file') + 1]).read_text(encoding='utf-8') if '--body-file' in args else args[args.index('--body') + 1]\n"
        "    lbls = [args[i + 1] for i, a in enumerate(args) if a == '--label']\n"
        "    num = str(max([int(k) for k in issues] + [0]) + 1)\n"
        "    issues[num] = {'number': int(num), 'db_id': 90000 + int(num), 'title': title, 'body': body, 'state': 'OPEN', 'labels': [{'name': l} for l in lbls], 'comments': []}\n"
        "    issues_f.write_text(json.dumps(issues), encoding='utf-8')\n"
        "    print(f'https://github.example.invalid/fixture/repo/issues/{num}')\n"
        "    raise SystemExit(0)\n"
        "if args[:2] == ['issue', 'view']:\n"
        "    print(json.dumps(issues[args[2]]))\n"
        "    raise SystemExit(0)\n"
        "if args[:2] == ['issue', 'list']:\n"
        "    print(json.dumps([v for v in issues.values() if v.get('state', 'OPEN') == 'OPEN']))\n"
        "    raise SystemExit(0)\n"
        "if args[:2] == ['issue', 'comment']:\n"
        "    num = args[2]\n"
        "    body = pathlib.Path(args[args.index('--body-file') + 1]).read_text(encoding='utf-8') if '--body-file' in args else args[args.index('--body') + 1]\n"
        "    issues[num].setdefault('comments', []).append({'body': body})\n"
        "    issues_f.write_text(json.dumps(issues), encoding='utf-8')\n"
        "    print('ok')\n"
        "    raise SystemExit(0)\n"
        "if args[:2] == ['issue', 'edit']:\n"
        "    num = args[2]\n"
        "    cur = [x['name'] for x in issues[num].get('labels', [])]\n"
        "    for i, a in enumerate(args):\n"
        "        if a == '--add-label' and args[i + 1] not in cur:\n"
        "            cur.append(args[i + 1])\n"
        "        if a == '--remove-label' and args[i + 1] in cur:\n"
        "            cur.remove(args[i + 1])\n"
        "    issues[num]['labels'] = [{'name': l} for l in cur]\n"
        "    issues_f.write_text(json.dumps(issues), encoding='utf-8')\n"
        "    print('ok')\n"
        "    raise SystemExit(0)\n"
        "if args[:2] == ['issue', 'close']:\n"
        "    issues[args[2]]['state'] = 'CLOSED'\n"
        "    issues_f.write_text(json.dumps(issues), encoding='utf-8')\n"
        "    print('ok')\n"
        "    raise SystemExit(0)\n"
        "sys.stderr.write(f'unexpected gh args: {args!r}\\n')\n"
        "raise SystemExit(99)\n",
        encoding="utf-8",
    )
    gh_path.chmod(0o755)
    return gh_path


def _make_substitute_glab(bin_dir: Path, state_dir: Path, *, include_jq: bool = True) -> tuple[Path, Path]:
    bin_dir.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)
    if include_jq:
        jq_shim = bin_dir / "jq"
        jq_shim.write_text(
            f"#!{sys.executable}\n"
            "import json, sys\n"
            "data = json.load(sys.stdin)\n"
            "for item in data:\n"
            "    print(item['name'])\n",
            encoding="utf-8",
        )
        jq_shim.chmod(0o755)
    glab_path = bin_dir / "glab"
    glab_path.write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, sys\n"
        f"state = pathlib.Path({str(state_dir)!r})\n"
        "args = sys.argv[1:]\n"
        "labels_f = state / 'labels.json'\n"
        "labels = json.loads(labels_f.read_text(encoding='utf-8')) if labels_f.is_file() else ['needs-triage']\n"
        "if args[:2] == ['repo', 'view']:\n"
        "    print(json.dumps({'path_with_namespace': 'group/proj'}))\n"
        "    raise SystemExit(0)\n"
        "if args[:2] == ['api', '--paginate']:\n"
        "    print(json.dumps([{'name': l} for l in labels]))\n"
        "    raise SystemExit(0)\n"
        "if args[:2] == ['label', 'create']:\n"
        "    name = args[args.index('--name') + 1]\n"
        "    if name not in labels:\n"
        "        labels.append(name)\n"
        "        labels_f.write_text(json.dumps(labels), encoding='utf-8')\n"
        "    print(f'created-label:{name}')\n"
        "    raise SystemExit(0)\n"
        "raise SystemExit(99)\n",
        encoding="utf-8",
    )
    glab_path.chmod(0o755)
    return glab_path, state_dir / "labels.json"


class PlanningSetupAuthoringStandaloneSuite(unittest.TestCase):
    scratch: Path
    harness: harness_mod.StandaloneInstallerHarness
    license_sha256: str
    rule_digests: dict[str, str]
    exercised_modes: dict[str, set[str]]

    @classmethod
    def setUpClass(cls) -> None:
        harness_mod.StandaloneInstallerHarness.require_authoring_tools()
        base = _default_scratch_base()
        cls.scratch = harness_mod._allocate_disposable_dir(base, "planning-suite-")
        try:
            cls.harness = harness_mod.StandaloneInstallerHarness(cls.scratch / "harness")
            provenance = json.loads(
                (REPO_ROOT / "docs/skills/import-provenance.json").read_text(encoding="utf-8")
            )
            cls.license_sha256 = provenance["layout"]["license_sha256"]
            manifest = sync_mod.export_manifest(REPO_ROOT)
            cls.rule_digests = {}
            for rule in manifest["rules"]:
                for target in rule["targets"]:
                    cls.rule_digests[target] = rule["sha256"]
            cls.exercised_modes = {}
        except Exception:
            shutil.rmtree(cls.scratch, ignore_errors=True)
            raise

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.scratch, ignore_errors=True)

    def _record_mode(self, skill_name: str, *modes: str) -> None:
        self.exercised_modes.setdefault(skill_name, set()).update(modes)
        harness_mod.record_coverage_ledger(
            suite="test-planning-skills",
            skill_name=skill_name,
            modes=modes,
        )

    def _case_dir(self, prefix: str) -> Path:
        path = harness_mod._allocate_disposable_dir(self.scratch, f"{prefix}-")
        self.addCleanup(shutil.rmtree, path, True)
        return path

    def _isolated_env(self, home: Path, restricted_path: str, extra: dict[str, str] | None = None) -> dict[str, str]:
        env = harness_mod.build_isolated_env(
            home,
            npm_cache=self.harness.npm_cache,
            feed_config=self.harness.feed_config,
            path_override=restricted_path,
            extra_env=extra,
        )
        env["GIT_ALLOW_PROTOCOL"] = "file"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return env

    def _skill_digests(self, skill_name: str) -> dict[str, str]:
        prefix = f"skills/{skill_name}/"
        return {
            target[len(prefix) :]: digest
            for target, digest in self.rule_digests.items()
            if target.startswith(prefix)
        }

    def _install_single_skill_ephemeral(
        self, workspace: Path, skill_name: str, *, source_repo: Path = REPO_ROOT
    ) -> tuple[harness_mod.InstalledSkillResult, Path]:
        ephemeral = harness_mod.materialize_candidate_git_remote(
            source_repo,
            workspace / f"ephemeral-{skill_name}.git",
            include_staged=(INCLUDE_STAGED if source_repo == REPO_ROOT else False),
        )
        installed = self.harness.install(
            ephemeral.url,
            client_root=workspace / f"client-{skill_name}",
            skills=(skill_name,),
            scope="global",
            agent="github-copilot",
            via_npx=True,
        )
        # Remove the ephemeral Git remote BEFORE any use-time execution!
        shutil.rmtree(ephemeral.repo_path)
        self.assertFalse(ephemeral.repo_path.exists())

        skill_dir = harness_mod.verify_isolated_skill_package(
            installed,
            skill_name,
            expected_license_sha256=self.license_sha256,
        )
        visible = self.harness.copilot_visible_skills(
            home=installed.client_home,
            cwd=installed.project_dir,
        )
        self.assertEqual(
            [entry["name"] for entry in visible],
            [skill_name],
            f"private resources under {skill_name} must not register extra Skills: {visible}",
        )
        return installed, skill_dir

    def test_01_setup_git_loopy_skills_all_modes_refresh_hand_guidance_and_approval_boundaries(self) -> None:
        case = self._case_dir("setup-alone")
        installed, skill_dir = self._install_single_skill_ephemeral(case, "setup-git-loopy-skills")
        restricted_path = _make_restricted_bin(case / "restricted-bin")
        env = self._isolated_env(installed.client_home, restricted_path)

        old_path = os.environ.get("PATH", "")
        try:
            os.environ["PATH"] = restricted_path

            # Mode 1: `github-tracker` — unapproved draft writes NOTHING; approved draft writes seeds,
            # creates missing configured labels (preserving existing), migrates legacy glossary,
            # updates `## Agent skills` in-place while preserving surrounding hand-owned `AGENTS.md` sections,
            # never installs sibling Skills or hooks, and re-run refresh preserves `PRs as a request surface: yes.`!
            gh_repo = case / "gh-repo"
            _init_git_repo(gh_repo, env)
            subprocess.run(["git", "-C", str(gh_repo), "remote", "add", "origin", "https://github.com/fixture-owner/repo.git"], env=env, check=True)
            hand_owned_before = (
                "# Project Guidance\n\n"
                "## Feedback loops\n\nRun `pytest` before committing.\n\n"
                "## Agent skills\n\nOld stale block.\n\n"
                "## Repository workflow\n\nHand-owned contributor release workflow that MUST survive refresh.\n"
            )
            (gh_repo / "AGENTS.md").write_text(hand_owned_before, encoding="utf-8")
            legacy_glossary_name = "CONT" + "EXT.md"
            (gh_repo / legacy_glossary_name).write_text("# Domain\n\n**Order**:\nCustomer purchase.\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(gh_repo), "add", "AGENTS.md", legacy_glossary_name], env=env, check=True)
            subprocess.run(["git", "-C", str(gh_repo), "commit", "-q", "-m", "docs: add hand guidance and legacy glossary"], env=env, check=True)

            gh_state = case / "gh-state"
            gh_bin = _make_substitute_gh(case / "gh-bin", gh_state)

            unapproved = plan_mod.run_setup_workflow(
                skill_dir=skill_dir,
                project_dir=gh_repo,
                mode="github-tracker",
                approve_draft=False,
                tracker_bin=gh_bin,
                env=env,
            )
            self.assertEqual(unapproved.refusal_reason, "awaiting-draft-approval")
            self.assertFalse((gh_repo / "docs/agents/issue-tracker.md").exists())
            self.assertEqual((gh_repo / "AGENTS.md").read_text(encoding="utf-8"), hand_owned_before)

            approved_gh = plan_mod.run_setup_workflow(
                skill_dir=skill_dir,
                project_dir=gh_repo,
                mode="github-tracker",
                approve_draft=True,
                role_overrides={"needs-triage": "bug:triage"},
                tracker_bin=gh_bin,
                env=env,
            )
            self.assertEqual(approved_gh.instruction_file, "AGENTS.md")
            self.assertFalse(approved_gh.chain_ready)
            self.assertFalse((gh_repo / ".github/hooks/git-loopy-chain.json").exists())
            self.assertIn("to-spec", approved_gh.missing_consumer_skills)
            self.assertEqual(installed.installed_names, ("setup-git-loopy-skills",))
            self.assertEqual(approved_gh.migrated_legacy_paths, [(legacy_glossary_name, "GLOSSARY.md")])
            self.assertTrue((gh_repo / "GLOSSARY.md").is_file())
            self.assertFalse((gh_repo / legacy_glossary_name).exists())
            self.assertIn("bug:triage", approved_gh.created_labels)
            self.assertIn("task-type:implementation", approved_gh.created_labels)

            agents_after = (gh_repo / "AGENTS.md").read_text(encoding="utf-8")
            self.assertEqual(agents_after.count("## Agent skills"), 1)
            self.assertIn("## Feedback loops\n\nRun `pytest` before committing.", agents_after)
            self.assertIn("## Repository workflow\n\nHand-owned contributor release workflow that MUST survive refresh.", agents_after)

            # Flip `PRs as a request surface: yes.` locally, then re-run setup refresh -> preserves customization AND hand-owned sections!
            tracker_doc = gh_repo / "docs/agents/issue-tracker.md"
            tracker_doc.write_text(
                tracker_doc.read_text(encoding="utf-8").replace(
                    "**PRs as a request surface: no.**", "**PRs as a request surface: yes.**"
                ),
                encoding="utf-8",
            )
            refreshed_gh = plan_mod.run_setup_workflow(
                skill_dir=skill_dir,
                project_dir=gh_repo,
                mode="github-tracker",
                approve_draft=True,
                role_overrides={"needs-triage": "bug:triage"},
                tracker_bin=gh_bin,
                env=env,
            )
            self.assertEqual(refreshed_gh.created_labels, [], "second refresh must not recreate existing labels")
            self.assertIn("**PRs as a request surface: yes.**", tracker_doc.read_text(encoding="utf-8"))
            self.assertEqual((gh_repo / "AGENTS.md").read_text(encoding="utf-8"), agents_after)
            self._record_mode("setup-git-loopy-skills", "github-tracker")

            # Mode 2: `gitlab-tracker` (prefers `.github/copilot-instructions.md` when present, creates labels via `glab`, adds `pr` MR note).
            gl_repo = case / "gl-repo"
            _init_git_repo(gl_repo, env)
            subprocess.run(["git", "-C", str(gl_repo), "remote", "add", "origin", "https://gitlab.com/group/proj.git"], env=env, check=True)
            (gl_repo / ".github").mkdir(parents=True)
            (gl_repo / ".github/copilot-instructions.md").write_text("# Copilot Rules\n\nKeep commits small.\n", encoding="utf-8")
            glab_bin, glab_labels = _make_substitute_glab(case / "glab-bin", case / "glab-state")
            gl_out = plan_mod.run_setup_workflow(
                skill_dir=skill_dir,
                project_dir=gl_repo,
                mode="gitlab-tracker",
                approve_draft=True,
                tracker_bin=glab_bin,
                env=env,
            )
            self.assertEqual(gl_out.instruction_file, ".github/copilot-instructions.md")
            self.assertIn("Write merge request (MR) descriptions with the `pr` skill.", (gl_repo / ".github/copilot-instructions.md").read_text(encoding="utf-8"))
            self.assertIn("Keep commits small.", (gl_repo / ".github/copilot-instructions.md").read_text(encoding="utf-8"))
            saved_gl_labels = json.loads(glab_labels.read_text(encoding="utf-8"))
            self.assertIn("ready-for-agent", saved_gl_labels)
            self.assertFalse((gl_repo / "GLOSSARY.md").exists(), "setup must not create empty GLOSSARY.md")
            # Also prove missing `jq` tool prerequisite on GitLab label sync reports a clear failure!
            glab_no_jq, _ = _make_substitute_glab(case / "glab-no-jq-bin", case / "glab-no-jq-state", include_jq=False)
            with self.assertRaisesRegex(plan_mod.PlanningClientError, "label-publication-failed:.*jq"):
                plan_mod.run_setup_workflow(
                    skill_dir=skill_dir,
                    project_dir=gl_repo,
                    mode="gitlab-tracker",
                    approve_draft=True,
                    tracker_bin=glab_no_jq,
                    env=env,
                )
            self._record_mode("setup-git-loopy-skills", "gitlab-tracker")

            # Mode 3: `local-markdown-tracker` (declined legacy migration records legacy path in `domain.md`).
            local_repo = case / "local-repo"
            _init_git_repo(local_repo, env)
            (local_repo / legacy_glossary_name).write_text("# Legacy\n", encoding="utf-8")
            local_out = plan_mod.run_setup_workflow(
                skill_dir=skill_dir,
                project_dir=local_repo,
                mode="local-markdown-tracker",
                approve_draft=True,
                approve_legacy_migration=False,
                env=env,
            )
            self.assertEqual(local_out.declined_legacy_paths, [legacy_glossary_name])
            self.assertIn(legacy_glossary_name, (local_repo / "docs/agents/domain.md").read_text(encoding="utf-8"))
            self.assertIn(".scratch/<feature-slug>/", (local_repo / "docs/agents/issue-tracker.md").read_text(encoding="utf-8"))
            self._record_mode("setup-git-loopy-skills", "local-markdown-tracker")

            # Mode 4: `other-tracker` (validates required operations and records unsupported native operations).
            other_repo = case / "other-repo"
            _init_git_repo(other_repo, env)
            with self.assertRaisesRegex(plan_mod.PlanningClientError, "incomplete-other-tracker-operations"):
                plan_mod.run_setup_workflow(
                    skill_dir=skill_dir,
                    project_dir=other_repo,
                    mode="other-tracker",
                    approve_draft=True,
                    other_tracker_prose="Use Jira only to read issues.",
                    env=env,
                )
            other_out = plan_mod.run_setup_workflow(
                skill_dir=skill_dir,
                project_dir=other_repo,
                mode="other-tracker",
                approve_draft=True,
                other_tracker_prose="Linear CLI supports read, create, comment, state/label, parent, blocking and frontier queries.",
                other_unsupported_ops=("native-sub-issue-reordering",),
                env=env,
            )
            self.assertEqual(other_out.unsupported_operations, ["native-sub-issue-reordering"])
            self._record_mode("setup-git-loopy-skills", "other-tracker")

            # Negative check: removing a packaged seed template fails closed!
            seed_file = skill_dir / "issue-tracker-local.md"
            saved_seed = seed_file.read_bytes()
            seed_file.unlink()
            try:
                with self.assertRaisesRegex(plan_mod.PlanningClientError, "missing-packaged-resource:setup-git-loopy-skills/issue-tracker-local.md"):
                    plan_mod.run_setup_workflow(
                        skill_dir=skill_dir,
                        project_dir=local_repo,
                        mode="local-markdown-tracker",
                        approve_draft=True,
                        env=env,
                    )
            finally:
                seed_file.write_bytes(saved_seed)
        finally:
            os.environ["PATH"] = old_path

    def test_02_to_spec_and_to_tickets_isolated_modes_custom_labels_native_edges_and_refusals(self) -> None:
        case = self._case_dir("planning-pair")
        restricted_path = _make_restricted_bin(case / "restricted-bin")

        # Install `to-spec` alone in Client A, and `to-tickets` alone in Client B!
        spec_inst, spec_dir = self._install_single_skill_ephemeral(case / "spec-ws", "to-spec")
        tkt_inst, tkt_dir = self._install_single_skill_ephemeral(case / "tkt-ws", "to-tickets")
        self.assertFalse((spec_inst.installed_root / "to-tickets").exists())
        self.assertFalse((tkt_inst.installed_root / "to-spec").exists())

        env = self._isolated_env(spec_inst.client_home, restricted_path)
        old_path = os.environ.get("PATH", "")
        try:
            os.environ["PATH"] = restricted_path

            # Missing tracker config refuses cleanly without installing `setup-git-loopy-skills`!
            bare_proj = case / "bare-proj"
            _init_git_repo(bare_proj, env)
            with self.assertRaisesRegex(plan_mod.PlanningClientError, "missing-prerequisite:project-issue-tracker-config"):
                plan_mod.run_to_spec_workflow(
                    skill_dir=spec_dir,
                    project_dir=bare_proj,
                    mode="local-scratch",
                    feature_name="Orders",
                    feature_slug="orders",
                    problem="P",
                    solution="S",
                    user_stories=("As a buyer, I want orders, so that I can purchase.",),
                    implementation_decisions=("Keep Order module deep.",),
                    testing_decisions=("Test public Order API.",),
                    out_of_scope=("Refunds.",),
                    proposed_seam="OrderService.place()",
                    confirm_seams=True,
                    planner_probe_env=env,
                )

            # Configure disposable project with custom role mappings (`human-review` & `agent-ready`).
            proj = case / "configured-proj"
            _init_git_repo(proj, env)
            (proj / "docs/agents").mkdir(parents=True)
            (proj / "docs/agents/issue-tracker.md").write_text("# Issue tracker: GitHub\n", encoding="utf-8")
            (proj / "docs/agents/domain.md").write_text("# Domain Docs\n", encoding="utf-8")
            (proj / "docs/agents/triage-labels.md").write_text(
                "| Label in git-loopy/skills | Label in our tracker | Meaning |\n"
                "| --- | --- | --- |\n"
                "| `needs-triage` | `needs-triage` | m |\n"
                "| `needs-info` | `needs-info` | m |\n"
                "| `ready-for-agent` | `agent-ready` | m |\n"
                "| `ready-for-human` | `human-review` | m |\n"
                "| `wontfix` | `wontfix` | m |\n",
                encoding="utf-8",
            )

            # Unconfirmed seams stop before writing!
            unconfirmed = plan_mod.run_to_spec_workflow(
                skill_dir=spec_dir,
                project_dir=proj,
                mode="local-scratch",
                feature_name="Saved Filters",
                feature_slug="saved-filters",
                problem="Repeated searches.",
                solution="Persist named filters.",
                user_stories=("As a user, I want saved filters, so that I reuse queries.",),
                implementation_decisions=("Store per user.",),
                testing_decisions=("Test filter API.",),
                out_of_scope=("Sharing.",),
                proposed_seam="FilterStore",
                confirm_seams=False,
                planner_probe_env=env,
            )
            self.assertEqual(unconfirmed.refusal_reason, "awaiting-seam-confirmation")

            # Unbounded deliberate host load is rejected!
            with self.assertRaisesRegex(plan_mod.PlanningClientError, "unbounded-deliberate-load-criterion-rejected"):
                plan_mod.run_to_spec_workflow(
                    skill_dir=spec_dir,
                    project_dir=proj,
                    mode="local-scratch",
                    feature_name="Saved Filters",
                    feature_slug="saved-filters",
                    problem="P",
                    solution="S",
                    user_stories=("As a user, I want speed, so that it scales.",),
                    implementation_decisions=("D",),
                    testing_decisions=("T",),
                    out_of_scope=("O",),
                    proposed_seam="FilterStore",
                    confirm_seams=True,
                    deliberate_load_criterion="Run unbounded stress loop for 4 hours",
                    planner_probe_env=env,
                )

            # `to-spec` Mode 1: `local-scratch` (writes `.scratch/saved-filters/spec.md` with `human-review`, recommends `/to-tickets` without running it!).
            local_spec = plan_mod.run_to_spec_workflow(
                skill_dir=spec_dir,
                project_dir=proj,
                mode="local-scratch",
                feature_name="Saved Filters",
                feature_slug="saved-filters",
                problem="Repeated searches.",
                solution="Persist named filters.",
                user_stories=("As a user, I want saved filters, so that I reuse queries.",),
                implementation_decisions=("Store per user.",),
                testing_decisions=("Test filter API.",),
                out_of_scope=("Sharing.",),
                proposed_seam="FilterStore",
                confirm_seams=True,
                deliberate_load_criterion="Clamp with `taskpolicy -c utility <command>` at <= 2x logical CPUs for <= 5 minutes; pgrep/PID cleanup.",
                planner_probe_env=env,
            )
            self.assertEqual(local_spec.spec_identifier, ".scratch/saved-filters/spec.md")
            self.assertEqual(local_spec.applied_role, "human-review")
            self.assertEqual(local_spec.handoff_kind, "to-tickets-skill")
            self.assertEqual(local_spec.missing_handoff_deps, ["to-tickets"])
            self.assertFalse((proj / ".scratch/saved-filters/issues").exists(), "to-spec must not auto-run to-tickets")
            self._record_mode("to-spec", "local-scratch")

            # `to-spec` Mode 2: `remote-tracker` (with substitute `gh`; first without `git-loopy` -> `/to-tickets <url>`,
            # then with hook + substitute `git-loopy` -> `git-loopy plan <url>`).
            gh_state = case / "spec-gh-state"
            gh_bin = _make_substitute_gh(case / "spec-gh-bin", gh_state)
            remote_spec_fallback = plan_mod.run_to_spec_workflow(
                skill_dir=spec_dir,
                project_dir=proj,
                mode="remote-tracker",
                feature_name="Saved Filters",
                feature_slug="saved-filters",
                problem="Repeated searches.",
                solution="Persist named filters.",
                user_stories=("As a user, I want saved filters, so that I reuse queries.",),
                implementation_decisions=("Store per user.",),
                testing_decisions=("Test filter API.",),
                out_of_scope=("Sharing.",),
                proposed_seam="FilterStore",
                confirm_seams=True,
                tracker_bin=gh_bin,
                planner_probe_env=env,
            )
            self.assertEqual(remote_spec_fallback.applied_role, "human-review")
            self.assertEqual(remote_spec_fallback.handoff_kind, "to-tickets-skill")
            self.assertTrue(remote_spec_fallback.handoff_command.startswith("/to-tickets https://"))

            # Enable Planner readiness probe (hook file + dummy `git-loopy` in a separate probe-only bin dir).
            (proj / ".github/hooks").mkdir(parents=True)
            (proj / ".github/hooks/git-loopy-chain.json").write_text("{}\n", encoding="utf-8")
            planner_bin_dir = case / "planner-probe-bin"
            planner_bin_dir.mkdir()
            fake_gl = planner_bin_dir / "git-loopy"
            fake_gl.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fake_gl.chmod(0o755)
            probe_env_with_planner = {**env, "PATH": f"{planner_bin_dir}{os.pathsep}{restricted_path}"}
            remote_spec_planner = plan_mod.run_to_spec_workflow(
                skill_dir=spec_dir,
                project_dir=proj,
                mode="remote-tracker",
                feature_name="Saved Filters V2",
                feature_slug="saved-filters-v2",
                problem="Repeated searches.",
                solution="Persist named filters.",
                user_stories=("As a user, I want saved filters, so that I reuse queries.",),
                implementation_decisions=("Store per user.",),
                testing_decisions=("Test filter API.",),
                out_of_scope=("Sharing.",),
                proposed_seam="FilterStore",
                confirm_seams=True,
                tracker_bin=gh_bin,
                planner_probe_env=probe_env_with_planner,
            )
            self.assertEqual(remote_spec_planner.handoff_kind, "planner-cli")
            self.assertTrue(remote_spec_planner.handoff_command.startswith("git-loopy plan https://"))
            self._record_mode("to-spec", "remote-tracker")

            # Now exercise `to-tickets` ALONE in Client B (`os.environ['PATH']` still has NO `git-loopy`!).
            drafts = (
                plan_mod.TicketDraft(
                    slug="save-filter",
                    title="Save a filter",
                    what_to_build="Persist a named search filter.",
                    criteria=("Filter persists across sessions.",),
                    blocked_by_slugs=(),
                    task_type="task-type:implementation",
                ),
                plan_mod.TicketDraft(
                    slug="rename-filter",
                    title="Rename a saved filter",
                    what_to_build="Allow renaming an existing saved filter.",
                    criteria=("Renamed title is returned on read.",),
                    blocked_by_slugs=("save-filter",),
                    task_type="task-type:implementation",
                    parallel_safe=True,
                ),
            )

            # Graph validation refusals: cycle, non-execution task-type (`task-type:planning`), unapproved `parallel-safe`, unapproved graph.
            cyclic = (
                plan_mod.TicketDraft("a", "A", "W", ("C",), ("b",)),
                plan_mod.TicketDraft("b", "B", "W", ("C",), ("a",)),
            )
            with self.assertRaisesRegex(plan_mod.PlanningClientError, "cycle-in-ticket-graph"):
                plan_mod.run_to_tickets_workflow(
                    skill_dir=tkt_dir, project_dir=proj, mode="local-markdown", feature_slug="saved-filters", drafts=cyclic, approve_graph=True
                )
            bad_type = (plan_mod.TicketDraft("a", "A", "W", ("C",), (), task_type="task-type:planning"),)
            with self.assertRaisesRegex(plan_mod.PlanningClientError, "invalid-execution-task-type:task-type:planning"):
                plan_mod.run_to_tickets_workflow(
                    skill_dir=tkt_dir, project_dir=proj, mode="local-markdown", feature_slug="saved-filters", drafts=bad_type, approve_graph=True
                )
            with self.assertRaisesRegex(plan_mod.PlanningClientError, "unapproved-parallel-safe:rename-filter"):
                plan_mod.run_to_tickets_workflow(
                    skill_dir=tkt_dir, project_dir=proj, mode="local-markdown", feature_slug="saved-filters", drafts=drafts, approve_graph=True, approve_parallel_safe=False
                )
            unapproved_tkt = plan_mod.run_to_tickets_workflow(
                skill_dir=tkt_dir, project_dir=proj, mode="local-markdown", feature_slug="saved-filters", drafts=drafts, approve_graph=False, approve_parallel_safe=True
            )
            self.assertEqual(unapproved_tkt.refusal_reason, "awaiting-graph-approval")

            # `to-tickets` Mode 1: `local-markdown`
            local_tkt = plan_mod.run_to_tickets_workflow(
                skill_dir=tkt_dir,
                project_dir=proj,
                mode="local-markdown",
                feature_slug="saved-filters",
                drafts=drafts,
                approve_graph=True,
                approve_parallel_safe=True,
                parent_spec=".scratch/saved-filters/spec.md",
            )
            self.assertEqual(local_tkt.frontier, [".scratch/saved-filters/issues/01-save-filter.md"])
            self.assertTrue(local_tkt.recorded_on_spec)
            t2_text = (proj / ".scratch/saved-filters/issues/02-rename-filter.md").read_text(encoding="utf-8")
            self.assertIn("**Status:** agent-ready", t2_text)
            self.assertIn("**Parallel safe:** yes", t2_text)
            self.assertIn(".scratch/saved-filters/issues/01-save-filter.md", t2_text)
            self._record_mode("to-tickets", "local-markdown")

            # `to-tickets` Mode 2: `remote-tracker` — test partial failure + idempotent retry without duplicate creation!
            flaky_gh = _make_substitute_gh(case / "flaky-gh-bin", gh_state, fail_edge_once=True)
            with self.assertRaisesRegex(plan_mod.PlanningClientError, "partial-graph-edge-failed") as partial_err:
                plan_mod.run_to_tickets_workflow(
                    skill_dir=tkt_dir,
                    project_dir=proj,
                    mode="remote-tracker",
                    feature_slug="saved-filters",
                    drafts=drafts,
                    approve_graph=True,
                    approve_parallel_safe=True,
                    parent_spec=remote_spec_fallback.spec_identifier,
                    tracker_bin=flaky_gh,
                    env=env,
                )
            partial_json = str(partial_err.exception).split("partial-graph-edge-failed:", 1)[1].rsplit(":gh:", 1)[0]
            already_created = json.loads(partial_json)
            self.assertEqual(set(already_created.keys()), {"save-filter", "rename-filter"})
            # Neither staged issue should have `agent-ready` yet because edge wiring failed before final role application!
            issues_mid = json.loads((gh_state / "issues.json").read_text(encoding="utf-8"))
            for created_num in already_created.values():
                mid_lbls = [x["name"] for x in issues_mid[created_num]["labels"]]
                self.assertNotIn("agent-ready", mid_lbls)

            # Resume from `already_created` -> wires missing edge, verifies sub_issues & blocked_by, applies `agent-ready` + `task-type:` + `parallel-safe`, keeps parent spec OPEN!
            resumed_remote = plan_mod.run_to_tickets_workflow(
                skill_dir=tkt_dir,
                project_dir=proj,
                mode="remote-tracker",
                feature_slug="saved-filters",
                drafts=drafts,
                approve_graph=True,
                approve_parallel_safe=True,
                parent_spec=remote_spec_fallback.spec_identifier,
                existing_published_ids=already_created,
                tracker_bin=flaky_gh,
                env=env,
            )
            self.assertEqual(resumed_remote.published_ids, already_created, "retry must reuse existing issue IDs without creating duplicates")
            self.assertEqual(resumed_remote.frontier, [already_created["save-filter"]])
            self.assertTrue(resumed_remote.recorded_on_spec)
            issues_final = json.loads((gh_state / "issues.json").read_text(encoding="utf-8"))
            self.assertEqual(issues_final["1"]["state"], "OPEN", "parent spec must stay OPEN")
            t2_lbls = [x["name"] for x in issues_final[already_created["rename-filter"]]["labels"]]
            self.assertIn("agent-ready", t2_lbls)
            self.assertIn("task-type:implementation", t2_lbls)
            self.assertIn("parallel-safe", t2_lbls)
            self._record_mode("to-tickets", "remote-tracker")
        finally:
            os.environ["PATH"] = old_path

    def test_03_triage_and_wayfinder_isolated_modes_packaged_references_and_planning_guards(self) -> None:
        case = self._case_dir("triage-wayfinder")
        restricted_path = _make_restricted_bin(case / "restricted-bin")

        triage_inst, triage_dir = self._install_single_skill_ephemeral(case / "triage-ws", "triage")
        wf_inst, wf_dir = self._install_single_skill_ephemeral(case / "wf-ws", "wayfinder")
        for absent in ("grilling", "domain-modeling", "research", "prototype", "to-spec"):
            self.assertFalse((triage_inst.installed_root / absent).exists())
            self.assertFalse((wf_inst.installed_root / absent).exists())

        env = self._isolated_env(triage_inst.client_home, restricted_path)
        old_path = os.environ.get("PATH", "")
        try:
            os.environ["PATH"] = restricted_path

            proj = case / "triage-proj"
            _init_git_repo(proj, env)
            (proj / "docs/agents").mkdir(parents=True)
            shutil.copy2(REPO_ROOT / "skills/setup-git-loopy-skills/issue-tracker-local.md", proj / "docs/agents/issue-tracker.md")
            shutil.copy2(REPO_ROOT / "skills/setup-git-loopy-skills/triage-labels.md", proj / "docs/agents/triage-labels.md")
            shutil.copy2(REPO_ROOT / "skills/setup-git-loopy-skills/domain.md", proj / "docs/agents/domain.md")

            gh_state = case / "triage-gh"
            gh_bin = _make_substitute_gh(case / "triage-gh-bin", gh_state)
            (gh_state / "issues.json").write_text(
                json.dumps(
                    {
                        "10": {"number": 10, "db_id": 90010, "title": "Crash on empty cart", "body": "Steps...", "state": "OPEN", "labels": [], "comments": []},
                        "11": {"number": 11, "db_id": 90011, "title": "Add dark theme", "body": "Want night mode", "state": "OPEN", "labels": [{"name": "needs-triage"}], "comments": []},
                        "12": {
                            "number": 12,
                            "db_id": 90012,
                            "title": "Slow export",
                            "body": "Export hangs",
                            "state": "OPEN",
                            "labels": [{"name": "needs-info"}],
                            "comments": [{"body": "> *This was generated by AI during triage.*\n\n## Triage Notes\nNeed row count."}, {"body": "10,000 rows in CSV."}],
                        },
                        "13": {"number": 13, "db_id": 90013, "title": "Spec: Billing v2", "body": "Spec", "state": "OPEN", "labels": [{"name": "ready-for-agent"}], "comments": []},
                    }
                ),
                encoding="utf-8",
            )
            triage_digests = self._skill_digests("triage")

            # Mode 1: `attention-queue`
            q_out = plan_mod.run_triage_workflow(
                skill_dir=triage_dir, project_dir=proj, mode="attention-queue", tracker_bin=gh_bin, expected_digests=triage_digests, env=env
            )
            self.assertEqual(q_out.buckets["unlabeled"], [10])
            self.assertEqual(q_out.buckets["needs-triage"], [11])
            self.assertEqual(q_out.buckets["needs-info-replied"], [12])
            self._record_mode("triage", "attention-queue")

            # Mode 2: `triage-item` — stops without maintainer direction; with direction, updates GLOSSARY inline via packaged domain-modeling,
            # writes `.out-of-scope/dark-mode.md` on rejected enhancement, and does NOT write `.out-of-scope/` on already-implemented!
            wait_dir = plan_mod.run_triage_workflow(
                skill_dir=triage_dir, project_dir=proj, mode="triage-item", issue_number=10, tracker_bin=gh_bin, expected_digests=triage_digests, env=env
            )
            self.assertEqual(wait_dir.refusal_reason, "awaiting-maintainer-direction")

            ready_item = plan_mod.run_triage_workflow(
                skill_dir=triage_dir,
                project_dir=proj,
                mode="triage-item",
                issue_number=10,
                maintainer_decision=("bug", "ready-for-agent"),
                grill_term=("Cart", "A customer's active item selection before checkout."),
                tracker_bin=gh_bin,
                expected_digests=triage_digests,
                env=env,
            )
            self.assertEqual(ready_item.applied_state, "ready-for-agent")
            self.assertTrue(ready_item.glossary_updated)
            self.assertIn("> *This was generated by AI during triage.*", ready_item.posted_comment)
            self.assertIn("**Cart**:", (proj / "GLOSSARY.md").read_text(encoding="utf-8"))

            rej_enh = plan_mod.run_triage_workflow(
                skill_dir=triage_dir,
                project_dir=proj,
                mode="triage-item",
                issue_number=11,
                maintainer_decision=("enhancement", "wontfix"),
                wontfix_reason_kind="rejected-enhancement",
                out_of_scope_slug="dark-mode",
                tracker_bin=gh_bin,
                expected_digests=triage_digests,
                env=env,
            )
            self.assertTrue(rej_enh.closed_issue)
            self.assertEqual(rej_enh.out_of_scope_file, ".out-of-scope/dark-mode.md")
            self.assertTrue((proj / ".out-of-scope/dark-mode.md").is_file())
            self._record_mode("triage", "triage-item")

            # Mode 3: `quick-override` — refuses to put `Spec:` on `ready-for-agent` and strips existing `ready-for-agent`!
            spec_guard = plan_mod.run_triage_workflow(
                skill_dir=triage_dir,
                project_dir=proj,
                mode="quick-override",
                issue_number=13,
                maintainer_decision=("enhancement", "ready-for-agent"),
                tracker_bin=gh_bin,
                expected_digests=triage_digests,
                env=env,
            )
            self.assertEqual(spec_guard.refusal_reason, "planning-document-never-agent-ready")
            self.assertEqual(spec_guard.removed_labels, ["ready-for-agent"])
            self._record_mode("triage", "quick-override")

            # Mode 4: `resume-session`
            resumed = plan_mod.run_triage_workflow(
                skill_dir=triage_dir,
                project_dir=proj,
                mode="resume-session",
                issue_number=12,
                maintainer_decision=("bug", "ready-for-human"),
                tracker_bin=gh_bin,
                expected_digests=triage_digests,
                env=env,
            )
            self.assertEqual(resumed.applied_state, "ready-for-human")
            self._record_mode("triage", "resume-session")

            # Wayfinder ALONE (`chart-the-map` & `work-through-the-map`) using packaged grilling/domain/research/prototype references!
            wf_digests = self._skill_digests("wayfinder")
            no_fog = plan_mod.run_wayfinder_workflow(
                skill_dir=wf_dir, project_dir=proj, mode="chart-the-map", effort_slug="ledger", expected_digests=wf_digests
            )
            self.assertEqual(no_fog.refusal_reason, "no-fog-skip-map")

            unapproved_map = plan_mod.run_wayfinder_workflow(
                skill_dir=wf_dir,
                project_dir=proj,
                mode="chart-the-map",
                effort_slug="ledger",
                expected_digests=wf_digests,
                approve_chart=False,
                initial_questions=(("currency-unit", "Store minor units or decimals", "grilling", ()),),
                fog_items=("Cross-currency settlement timing",),
            )
            self.assertEqual(unapproved_map.refusal_reason, "awaiting-map-approval")

            charted = plan_mod.run_wayfinder_workflow(
                skill_dir=wf_dir,
                project_dir=proj,
                mode="chart-the-map",
                effort_slug="ledger",
                expected_digests=wf_digests,
                approve_chart=True,
                initial_questions=(
                    ("currency-unit", "Store minor units or decimals", "grilling", ()),
                    ("rounding-rule", "Bankers rounding at line or invoice", "prototype", ("currency-unit",)),
                ),
                fog_items=("Cross-currency settlement timing",),
            )
            self.assertEqual(charted.frontier, [".scratch/ledger/issues/01-currency-unit.md"])
            self._record_mode("wayfinder", "chart-the-map")

            # `work-through-the-map`: HITL ticket without human answer claims then stops without self-answering!
            hitl_stop = plan_mod.run_wayfinder_workflow(
                skill_dir=wf_dir, project_dir=proj, mode="work-through-the-map", effort_slug="ledger", expected_digests=wf_digests, human_answer=None
            )
            self.assertEqual(hitl_stop.refusal_reason, "awaiting-human-decision-exchange")
            # Reset back to open to run with human answer:
            t1_path = proj / ".scratch/ledger/issues/01-currency-unit.md"
            t1_path.write_text(t1_path.read_text(encoding="utf-8").replace("Status: claimed", "Status: open"), encoding="utf-8")

            step1 = plan_mod.run_wayfinder_workflow(
                skill_dir=wf_dir,
                project_dir=proj,
                mode="work-through-the-map",
                effort_slug="ledger",
                expected_digests=wf_digests,
                human_answer="Store integer minor units per ISO-4217 exponent.",
                graduated_question=("fx-cutoff", "Lock FX rate at authorization or capture", "grilling"),
            )
            self.assertEqual(step1.resolved_ticket, ".scratch/ledger/issues/01-currency-unit.md")
            self.assertIn(".scratch/ledger/issues/02-rounding-rule.md", step1.frontier)
            self.assertIn(".scratch/ledger/issues/03-fx-cutoff.md", step1.frontier)
            map_body = (proj / ".scratch/ledger/map.md").read_text(encoding="utf-8")
            self.assertIn("[Store minor units or decimals](.scratch/ledger/issues/01-currency-unit.md)", map_body)
            self._record_mode("wayfinder", "work-through-the-map")
        finally:
            os.environ["PATH"] = old_path

    def test_04_github_repo_setup_private_and_public_visibility_mandatory_ask_and_secret_guard(self) -> None:
        case = self._case_dir("gh-repo-setup")
        installed, skill_dir = self._install_single_skill_ephemeral(case, "github-repo-setup")
        restricted_path = _make_restricted_bin(case / "restricted-bin")
        env = self._isolated_env(installed.client_home, restricted_path)
        gh_bin = _make_substitute_gh(case / "gh-bin", case / "gh-state")

        old_path = os.environ.get("PATH", "")
        try:
            os.environ["PATH"] = restricted_path

            # Mandatory visibility question stops when omitted!
            proj_priv = case / "Orders-Service"
            proj_priv.mkdir()
            ask_stop = plan_mod.run_github_repo_setup_workflow(
                skill_dir=skill_dir,
                project_dir=proj_priv,
                mode="private-visibility",
                explicit_visibility_answer=None,
                tracker_bin=gh_bin,
                remote_bare_repo=case / "priv.git",
                env=env,
            )
            self.assertEqual(ask_stop.refusal_reason, "awaiting-explicit-visibility-choice")

            # Staged secret stops before committing/pushing!
            proj_sec = case / "Secret-Probe"
            proj_sec.mkdir()
            sec_stop = plan_mod.run_github_repo_setup_workflow(
                skill_dir=skill_dir,
                project_dir=proj_sec,
                mode="private-visibility",
                explicit_visibility_answer="private",
                staged_secret_text="API_KEY=sk-1234567890abcdef\n",
                tracker_bin=gh_bin,
                remote_bare_repo=case / "sec.git",
                env=env,
            )
            self.assertEqual(sec_stop.refusal_reason, "credential-exposure-in-staged-diff")
            self.assertFalse((case / "sec.git").exists())

            # Private visibility full scaffold + publish + remote SHA verification (preserving unrelated unstaged note).
            (proj_priv / "scratch_local.txt").write_text("do not commit\n", encoding="utf-8")
            priv_out = plan_mod.run_github_repo_setup_workflow(
                skill_dir=skill_dir,
                project_dir=proj_priv,
                mode="private-visibility",
                explicit_visibility_answer="private",
                tracker_bin=gh_bin,
                remote_bare_repo=case / "priv.git",
                env=env,
            )
            self.assertEqual(priv_out.repo_name, "Orders-Service")
            self.assertEqual(priv_out.published_sha, priv_out.remote_sha)
            self.assertIn("?? scratch_local.txt", subprocess.check_output(["git", "-C", str(proj_priv), "status", "--porcelain=v1"], env=env, text=True))
            self._record_mode("github-repo-setup", "private-visibility")

            # Public visibility with deferred license.
            proj_pub = case / "Public-Widget"
            proj_pub.mkdir()
            pub_out = plan_mod.run_github_repo_setup_workflow(
                skill_dir=skill_dir,
                project_dir=proj_pub,
                mode="public-visibility",
                explicit_visibility_answer="public",
                license_choice="defer",
                tracker_bin=gh_bin,
                remote_bare_repo=case / "pub.git",
                env=env,
            )
            self.assertEqual(pub_out.visibility, "public")
            self.assertFalse((proj_pub / "LICENSE").exists())
            self.assertEqual(pub_out.published_sha, pub_out.remote_sha)
            self._record_mode("github-repo-setup", "public-visibility")
        finally:
            os.environ["PATH"] = old_path

    def test_05_architecture_loop_prototype_research_retro_and_chief_of_staff_isolated(self) -> None:
        case = self._case_dir("arch-research-coord")
        restricted_path = _make_restricted_bin(case / "restricted-bin")
        gh_state = case / "gh-state"
        gh_bin = _make_substitute_gh(case / "gh-bin", gh_state)
        (gh_state / "issues.json").write_text(
            json.dumps(
                {
                    "21": {"number": 21, "db_id": 90021, "title": "Prototype state", "body": "Q", "state": "OPEN", "labels": [], "comments": []},
                    "22": {"number": 22, "db_id": 90022, "title": "Research rate limits", "body": "Q", "state": "OPEN", "labels": [], "comments": []},
                }
            ),
            encoding="utf-8",
        )

        # Pre-install all 6 Skills in this test before restricting PATH (`npx` requires host PATH).
        ica_inst, ica_dir = self._install_single_skill_ephemeral(case / "ica-ws", "improve-codebase-architecture")
        _, lm_dir = self._install_single_skill_ephemeral(case / "lm-ws", "loop-me")
        _, proto_dir = self._install_single_skill_ephemeral(case / "proto-ws", "prototype")
        _, res_dir = self._install_single_skill_ephemeral(case / "res-ws", "research")
        retro_inst, retro_dir = self._install_single_skill_ephemeral(case / "retro-ws", "retro")
        _, cos_dir = self._install_single_skill_ephemeral(case / "cos-ws", "chief-of-staff")

        old_path = os.environ.get("PATH", "")
        try:
            os.environ["PATH"] = restricted_path

            # 1) `improve-codebase-architecture` alone (`directed-scan` & `hotspot-scan`)
            env = self._isolated_env(ica_inst.client_home, restricted_path)
            arch_repo = case / "arch-repo"
            _init_git_repo(arch_repo, env)
            (arch_repo / "src").mkdir()
            (arch_repo / "src/orders.py").write_text("def a(): return 1\n", encoding="utf-8")
            (arch_repo / "src/rare.py").write_text("def b(): return 2\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(arch_repo), "add", "-A"], env=env, check=True)
            subprocess.run(["git", "-C", str(arch_repo), "commit", "-q", "-m", "c1"], env=env, check=True)
            (arch_repo / "src/orders.py").write_text("def a(): return 10\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(arch_repo), "commit", "-q", "-am", "c2 hotspot"], env=env, check=True)

            ica_digests = self._skill_digests("improve-codebase-architecture")
            directed = plan_mod.run_improve_architecture_workflow(
                skill_dir=ica_dir,
                project_dir=arch_repo,
                mode="directed-scan",
                target_module="src/rare.py",
                report_dir=case / "reports",
                expected_digests=ica_digests,
                env=env,
            )
            self.assertTrue(directed["stopped_for_selection"])
            self.assertEqual(directed["scanned_focus"], "src/rare.py")
            self._record_mode("improve-codebase-architecture", "directed-scan")

            hotspot = plan_mod.run_improve_architecture_workflow(
                skill_dir=ica_dir,
                project_dir=arch_repo,
                mode="hotspot-scan",
                report_dir=case / "reports",
                expected_digests=ica_digests,
                picked_candidate="Order intake",
                new_glossary_term=("Intake", "Entry module validating incoming orders."),
                rejected_adr_reason=("keep-split-intake", "Regulatory audit requires separate process boundary.", True),
                env=env,
            )
            self.assertEqual(hotspot["scanned_focus"], "src/orders.py")
            self.assertEqual(hotspot["adr_written"], "docs/adr/0001-keep-split-intake.md")
            self._record_mode("improve-codebase-architecture", "hotspot-scan")

            # 2) `loop-me` alone (`discover-workflows` & `named-workflow`)
            lm_digest = self.rule_digests["skills/loop-me/references/grilling.md"]
            lm_wait = plan_mod.run_loop_me_workflow(
                skill_dir=lm_dir, workspace_dir=case / "lm-space", mode="discover-workflows", expected_grilling_sha256=lm_digest
            )
            self.assertEqual(lm_wait["refusal_reason"], "awaiting-human-grilling-answers")
            lm_disc = plan_mod.run_loop_me_workflow(
                skill_dir=lm_dir,
                workspace_dir=case / "lm-space",
                mode="discover-workflows",
                expected_grilling_sha256=lm_digest,
                human_answers=("New customer escalation email arrives",),
            )
            self.assertEqual(lm_disc["spec_written"], "workflows/morning-inbox-triage.md")
            lm_named = plan_mod.run_loop_me_workflow(
                skill_dir=lm_dir,
                workspace_dir=case / "lm-space",
                mode="named-workflow",
                workflow_slug="weekly-release-audit",
                expected_grilling_sha256=lm_digest,
                human_answers=("Friday 16:00 tag check",),
            )
            self.assertEqual(lm_named["spec_written"], "workflows/weekly-release-audit.md")
            self._record_mode("loop-me", "discover-workflows", "named-workflow")

            # 3) `prototype` alone (`logic-branch`, `ui-branch`, `nested`, `direct-ticket`)
            proto_repo = case / "proto-repo"
            _init_git_repo(proto_repo, env)
            for p_mode in ("logic-branch", "ui-branch", "nested"):
                p_out = plan_mod.run_prototype_workflow(
                    skill_dir=proto_dir, project_dir=proto_repo, mode=p_mode, question=f"Test {p_mode}", env=env
                )
                self.assertEqual(p_out["tracker_writes"], [])
                self._record_mode("prototype", p_mode)
            p_direct = plan_mod.run_prototype_workflow(
                skill_dir=proto_dir, project_dir=proto_repo, mode="direct-ticket", question="Direct state check", resolved=True, ticket_number=21, tracker_bin=gh_bin, env=env
            )
            self.assertEqual(p_direct["tracker_writes"], ["comment", "close"])
            self._record_mode("prototype", "direct-ticket")

            # 4) `research` alone (`nested` & `direct-ticket`)
            res_repo = case / "res-repo"
            _init_git_repo(res_repo, env)
            primary_doc = case / "official-spec.md"
            primary_doc.write_text("MAX_BATCH_ITEMS = 500 per request.\n", encoding="utf-8")
            r_nested = plan_mod.run_research_workflow(
                skill_dir=res_dir, project_dir=res_repo, mode="nested", question="Batch limit?", primary_source_file=primary_doc, env=env
            )
            self.assertEqual(r_nested["tracker_writes"], [])
            r_direct = plan_mod.run_research_workflow(
                skill_dir=res_dir, project_dir=res_repo, mode="direct-ticket", question="Batch limit?", primary_source_file=primary_doc, answered=True, ticket_number=22, tracker_bin=gh_bin, env=env
            )
            self.assertEqual(r_direct["tracker_writes"], ["commit", "comment", "close"])
            self.assertEqual(r_direct["optional_successor"], "/to-spec")
            self._record_mode("research", "nested", "direct-ticket")

            # 5) `retro` alone (refuses unreadable/missing session log instead of substituting newest log!)
            cop_home = retro_inst.client_home / ".copilot"
            (cop_home / "session-state/newer-other-session").mkdir(parents=True)
            (cop_home / "session-state/newer-other-session/events.jsonl").write_text('{"tool":"bash"}\n', encoding="utf-8")
            retro_digests = self._skill_digests("retro")
            miss_retro = plan_mod.run_retro_workflow(
                skill_dir=retro_dir, project_dir=res_repo, copilot_home=cop_home, session_id="target-missing-sess", expected_digests=retro_digests
            )
            self.assertEqual(miss_retro["refusal_reason"], "unreadable-session-log:target-missing-sess")

            (cop_home / "session-state/target-sess").mkdir(parents=True)
            (cop_home / "session-state/target-sess/events.jsonl").write_text(
                "\n".join(json.dumps({"tool": "grep"}) for _ in range(6)) + "\n",
                encoding="utf-8",
            )
            ok_retro = plan_mod.run_retro_workflow(
                skill_dir=retro_dir, project_dir=res_repo, copilot_home=cop_home, session_id="target-sess", expected_digests=retro_digests
            )
            self.assertIsNone(ok_retro["refusal_reason"])
            self.assertGreaterEqual(len(ok_retro["candidates"]), 2)
            self._record_mode("retro", "session-retrospective")

            # 6) `chief-of-staff` alone (wiki location agreement gate, dated commit-cited wiki, packaged retro sampling!)
            cos_digests = self._skill_digests("chief-of-staff")
            cos_wait = plan_mod.run_chief_of_staff_workflow(
                skill_dir=cos_dir,
                project_dir=res_repo,
                copilot_home=cop_home,
                wiki_dir=None,
                agreed_wiki_dir=None,
                subagent_session_id="target-sess",
                commit_ref="fixture/repo@abc1234",
                expected_digests=cos_digests,
            )
            self.assertEqual(cos_wait["refusal_reason"], "awaiting-wiki-location-agreement")
            cos_ok = plan_mod.run_chief_of_staff_workflow(
                skill_dir=cos_dir,
                project_dir=res_repo,
                copilot_home=cop_home,
                wiki_dir=None,
                agreed_wiki_dir=case / "agreed-wiki",
                subagent_session_id="target-sess",
                commit_ref="fixture/repo@abc1234",
                expected_digests=cos_digests,
            )
            self.assertTrue(cos_ok["wiki_updated"])
            self.assertEqual(cos_ok["retro_status"], "sampled")
            self._record_mode("chief-of-staff", "delegate-and-remember")
        finally:
            os.environ["PATH"] = old_path

    def test_06_remaining_discovery_teaching_questionnaire_and_authoring_skills_isolated(self) -> None:
        case = self._case_dir("authoring-and-guidance")
        restricted_path = _make_restricted_bin(case / "restricted-bin")

        # Pre-install all 10 Skills in this test before restricting PATH (`npx` requires host PATH).
        _, ask_dir = self._install_single_skill_ephemeral(case / "ask-ws", "ask")
        _, teach_dir = self._install_single_skill_ephemeral(case / "teach-ws", "teach")
        _, tq_dir = self._install_single_skill_ephemeral(case / "tq-ws", "to-questionnaire")
        guidance_dirs = {
            sname: self._install_single_skill_ephemeral(case / f"{sname}-ws", sname)[1]
            for sname in (
                "codebase-design",
                "mermaid-diagrams",
                "perfect-docs",
                "show-me",
                "software-factory",
                "wait-what",
                "writing-for-agents",
            )
        }

        old_path = os.environ.get("PATH", "")
        try:
            os.environ["PATH"] = restricted_path

            # `ask` alone
            ask_proj = case / "ask-proj"
            ask_proj.mkdir()
            ask_out = plan_mod.run_ask_workflow(skill_dir=ask_dir, project_dir=ask_proj, goal="foggy-effort")
            self.assertEqual(ask_out["recommended"], "/wayfinder")
            self.assertFalse(ask_out["executed_recommended"])
            self.assertFalse(ask_out["target_installed"])
            self.assertEqual(ask_out["missing_prerequisites"], ["docs/agents/issue-tracker.md"])
            self._record_mode("ask", "workflow-selection")

            # `teach` alone
            t_space = case / "teach-space"
            self.assertEqual(
                plan_mod.run_teach_workflow(skill_dir=teach_dir, workspace_dir=t_space, topic="Rust", mission_why=None)["refusal_reason"],
                "awaiting-mission-clarification",
            )
            t_out = plan_mod.run_teach_workflow(
                skill_dir=teach_dir, workspace_dir=t_space, topic="Rust", mission_why="Ship reliable CLI tools at work."
            )
            self.assertEqual(t_out["lesson_path"], "lessons/0001-ownership-borrowing.html")
            self._record_mode("teach", "teaching-workspace")

            # `to-questionnaire` alone
            tq_space = case / "tq-space"
            self.assertEqual(
                plan_mod.run_to_questionnaire_workflow(skill_dir=tq_dir, workspace_dir=tq_space, slug="sso", recipient=None, needed_decisions=())["refusal_reason"],
                "awaiting-send-interview",
            )
            tq_out = plan_mod.run_to_questionnaire_workflow(
                skill_dir=tq_dir, workspace_dir=tq_space, slug="sso", recipient="Identity Team Lead", needed_decisions=("Which SAML claims identify tenant roles?",)
            )
            self.assertEqual(tq_out["output_path"], "to-questionnaire-sso.md")
            self._record_mode("to-questionnaire", "discovery-questionnaire")

            # Guidance, diagramming, visual & authoring Skills installed one at a time!
            sample_proj = case / "sample-proj"
            (sample_proj / "docs").mkdir(parents=True)
            (sample_proj / "docs/reference.md").write_text("# Reference\n\n## createLedger\n", encoding="utf-8")
            (sample_proj / "GLOSSARY.md").write_text("# Glossary\n\n**Ledger**:\nAppend-only journal.\n", encoding="utf-8")

            for sname, sdir in guidance_dirs.items():
                # Prove each guidance/authoring Skill fails closed when a packaged reference/topic file is removed!
                required_subfile = {
                    "codebase-design": "DEEPENING.md",
                    "mermaid-diagrams": "references/sequence-diagrams.md",
                    "perfect-docs": "reference.md",
                    "software-factory": "RUNNERS.md",
                    "writing-for-agents": "SKILL-MECHANICS.md",
                }.get(sname)
                if required_subfile is not None:
                    sub_path = sdir / required_subfile
                    saved_bytes = sub_path.read_bytes()
                    sub_path.unlink()
                    try:
                        with self.assertRaisesRegex(plan_mod.PlanningClientError, f"missing-packaged-resource:{sname}/"):
                            plan_mod.run_guidance_and_visual_skills(skill_name=sname, skill_dir=sdir, project_dir=sample_proj)
                    finally:
                        sub_path.write_bytes(saved_bytes)
                res = plan_mod.run_guidance_and_visual_skills(skill_name=sname, skill_dir=sdir, project_dir=sample_proj)
                self._record_mode(sname, str(res["mode"]))
        finally:
            os.environ["PATH"] = old_path

    def test_07_every_1073_skill_and_mode_covered_and_drift_regenerates_without_touching_hand_guidance(self) -> None:
        expected_1073 = {
            spec.name: set(spec.supported_modes)
            for spec in harness_mod.PUBLIC_SKILL_SPECS
            if spec.isolation_group == "1073"
        }
        self.assertEqual(len(expected_1073), 22)
        self.assertEqual(set(self.exercised_modes.keys()), set(expected_1073.keys()))
        for name, modes in expected_1073.items():
            self.assertEqual(
                self.exercised_modes[name],
                modes,
                f"Skill {name} mode coverage mismatch",
            )

        # Prove shared-resource drift detection (stale + missing generated resources) and `--write` regeneration
        # without overwriting unrelated contributor guidance in `AGENTS.md` or `docs/`!
        case = self._case_dir("drift-regen-1073")
        candidate = case / "candidate"
        candidate.mkdir()
        sync_mod.copy_minimal_shared_resource_candidate(REPO_ROOT, candidate)
        hand_agents = "# Contributor Guidance\n\nHand-written contributor workflow that regeneration never touches.\n"
        (candidate / "AGENTS.md").write_text(hand_agents, encoding="utf-8")

        sync_mod.sync_shared_resources(candidate, write=False)

        # Introduce stale content in `triage` and delete `chief-of-staff` retro projection:
        stale_target = candidate / "skills/triage/references/grilling.md"
        stale_target.write_text(stale_target.read_text(encoding="utf-8") + "\nstale manual edit\n", encoding="utf-8")
        missing_target = candidate / "skills/chief-of-staff/references/retro/procedure.md"
        missing_target.unlink()

        with self.assertRaises(sync_mod.SharedResourceDriftError) as ctx:
            sync_mod.sync_shared_resources(candidate, write=False)
        err_msg = str(ctx.exception)
        self.assertIn("skills/triage/references/grilling.md", err_msg)
        self.assertIn("skills/chief-of-staff/references/retro/procedure.md", err_msg)

        updated = sync_mod.sync_shared_resources(candidate, write=True)
        self.assertEqual(
            updated,
            [
                "skills/chief-of-staff/references/retro/procedure.md",
                "skills/triage/references/grilling.md",
            ],
        )
        self.assertEqual(sync_mod.sync_shared_resources(candidate, write=True), [])
        sync_mod.sync_shared_resources(candidate, write=False)
        self.assertEqual((candidate / "AGENTS.md").read_text(encoding="utf-8"), hand_agents)


def main(argv: list[str] | None = None) -> int:
    program = unittest.main(module=__name__, argv=[sys.argv[0], *(argv or sys.argv[1:])], exit=False, verbosity=2)
    return 0 if program.result.wasSuccessful() and not program.result.skipped else 1


if __name__ == "__main__":
    raise SystemExit(main())
