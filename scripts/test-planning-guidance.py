#!/usr/bin/env python3
"""Offline contracts for the independently installed planning Skills."""

from pathlib import Path
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


def emit_fixture(destination):
    """Render a simulated approved local graph from the published ticket template."""
    destination = Path(destination).resolve()
    if not destination.is_relative_to(Path.cwd().resolve()):
        raise ValueError("fixture destination must be inside the current checkout")
    docs = destination / "docs/agents"
    docs.mkdir(parents=True, exist_ok=True)
    seeds = ROOT / "skills/setup-git-loopy-skills"
    for source, target in (
        ("issue-tracker-local.md", "issue-tracker.md"),
        ("triage-labels.md", "triage-labels.md"),
        ("domain.md", "domain.md"),
    ):
        shutil.copyfile(seeds / source, docs / target)
    (destination / "AGENTS.md").write_text(
        "## Agent skills\n\n"
        "### Issue tracker\n\nLocal markdown. See `docs/agents/issue-tracker.md`.\n\n"
        "### Triage labels\n\nDefault roles. See `docs/agents/triage-labels.md`.\n\n"
        "### Domain docs\n\nSingle-context. See `docs/agents/domain.md`.\n"
    )
    (destination / "GLOSSARY.md").write_text(
        "# Domain glossary\n\n## Saved filter\n\n"
        "A named search that its owner can use again.\n"
    )
    spec_id = ".scratch/planning-smoke/spec.md"
    spec = destination / spec_id
    spec.parent.mkdir(parents=True, exist_ok=True)
    spec.write_text(
        "# Spec: saved filters\n\nStatus: ready-for-human\n\n"
        "## Problem Statement\n\nUsers repeat the same search.\n\n"
        "## Solution\n\nSave one filter, then allow renaming it.\n\n"
        "## User Stories\n\n1. Save a filter.\n2. Rename a saved filter.\n\n"
        "## Implementation Decisions\n\nPersist filters per user.\n\n"
        "## Testing Decisions\n\nVerify saving and renaming through the public API.\n\n"
        "## Out of Scope\n\nSharing filters.\n\n"
        "## Further Notes\n\nThe human approved the API test seam.\n",
        encoding="utf-8",
    )
    template = (ROOT / "skills/to-tickets/SKILL.md").read_text().split(
        "<local-ticket-template>\n", 1
    )[1].split("</local-ticket-template>", 1)[0].strip()
    graph = {
        "tracker": "local-markdown", "spec": spec_id, "tickets": [], "edges": [],
        "domain_docs": ["GLOSSARY.md"],
        "confirmations": [
            "tracker-and-config-preview", "shared-understanding",
            "test-seam", "ticket-graph",
        ],
    }
    for number, slug, title in (
        ("01", "save-filter", "Save a filter"),
        ("02", "rename-filter", "Rename a saved filter"),
    ):
        identity = f".scratch/planning-smoke/issues/{number}-{slug}.md"
        blockers = [graph["tickets"][0]["id"]] if graph["tickets"] else []
        blocked_by = f"{blockers[0]} (Save a filter)" if blockers else "None (can start immediately)"
        replacements = {
            "<NN>": number, "<Ticket title>": title,
            "<repository-relative spec path, or omit if none>": spec_id,
            "the end-to-end behaviour this ticket makes work, from the user's perspective, not a layer-by-layer implementation list.": title + " through the public API.",
            'repository-relative paths and titles, or "None (can start immediately)".': blocked_by,
            "<configured triage role>": "ready-for-agent",
            "<one configured task-type label>": "task-type:implementation",
            "<yes only with explicit human approval; otherwise no>": "no",
            "Acceptance criterion 1": title + " succeeds for the owning user.",
            "Acceptance criterion 2": "A different user cannot modify the filter.",
        }
        rendered = template
        for source, target in replacements.items():
            rendered = rendered.replace(source, target)
        path = destination / identity
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rendered + "\n", encoding="utf-8")
        graph["tickets"].append({
            "id": identity, "title": title, "parent": spec_id,
            "labels": ["ready-for-agent", "task-type:implementation"],
            "blocked_by": blockers, "parallel_safe": False,
        })
        graph["edges"].extend({"blocker": blocker, "dependent": identity} for blocker in blockers)
    graph["frontier"] = [graph["tickets"][0]["id"]]
    with spec.open("a", encoding="utf-8") as stream:
        stream.write("\n## Comments\n\nApproved graph:\n\n" + json.dumps(graph, indent=2) + "\n")
    (destination / "planning-graph.json").write_text(json.dumps(graph, indent=2) + "\n")
    return graph


class PlanningGuidanceTests(unittest.TestCase):
    def _agent_path(self, name: str) -> Path:
        candidate = ROOT / "agents" / f"{name}.agent.md"
        if candidate.is_file():
            return candidate
        return ROOT / ".github/agents" / f"{name}.agent.md"

    def _docs_dir(self) -> Path:
        candidate = ROOT / "docs/skills"
        return candidate if (candidate / "to-spec.md").is_file() else ROOT / "docs"

    def test_wayfinder_persona_reports_the_unresolved_frontier(self):
        persona = self._agent_path("wayfinder").read_text(encoding="utf-8")
        finish = " ".join(persona.split("## Before you finish", 1)[1].split())
        self.assertIn("report the frontier and what still blocks it, then stop", finish)
        self.assertNotIn('Skill tool with "next"', finish)

    def skill(self, name):
        return (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")

    def test_grilling_loads_both_skills_and_records_without_routing(self):
        text = self.skill("grill-with-docs")
        self.assertIn("references/grilling.md", text)
        self.assertIn("references/domain-modeling/procedure.md", text)
        self.assertIn("Do not require or\ninstall `/grilling` or `/domain-modeling`.", text)
        self.assertNotIn('Call the Skill tool twice, for "grilling" and "domain-modeling".', text)
        self.assertIn("## Record the decision", text)
        self.assertIn("GLOSSARY.md", text)
        self.assertIn("**Never answer your own grilling questions.**", text)
        self.assertNotIn('Call the Skill tool with "next"', text)
        grill_me = self.skill("grill-me")
        self.assertIn("references/grilling.md", grill_me)
        self.assertNotIn('Call the Skill tool with "grilling".', grill_me)

    def test_spec_is_a_durable_planning_document_before_decomposition(self):
        text = self.skill("to-spec")
        publication = text.split("3. Write the spec", 1)[1].split("\n\n", 1)[0]
        self.assertIn("`ready-for-human`", publication)
        self.assertIn("Never apply `ready-for-agent`", publication)
        self.assertIn("disable-model-invocation: true", text)
        self.assertIn("## Record the specification", text)
        self.assertIn("gh issue comment <spec-issue>", text)
        self.assertLess(text.index("## Record the specification"), text.index("## Decomposition handoff"))
        self.assertIn("git-loopy plan <spec>", text)
        self.assertIn("human invoke `/to-tickets` here", text)
        self.assertNotIn('Call the Skill tool with "to-tickets"', text)
        agent = self._agent_path("to-spec").read_text(encoding="utf-8")
        self.assertIn("`ready-for-human`", agent)
        self.assertNotIn('Call the Skill tool with "to-spec"', agent)
        self.assertNotIn("pinned to high", agent)

    def test_ticket_graph_and_label_rules_have_one_owner(self):
        text = self.skill("to-tickets")
        for rule in (
            "sub-issue", "/sub_issues", "dependencies/blocked_by",
            "exactly one `task-type:` label", "`ready-for-agent`",
            "Decide independently whether to add the configured `parallel-safe` marker",
            "Work the **frontier**", "Do NOT close or modify any parent issue",
        ):
            with self.subTest(rule=rule):
                self.assertEqual(text.count(rule), 1, rule)
        self.assertIn("Omit this section when blockers were set as native edges.", text)
        self.assertIn("disable-model-invocation: true", text)
        self.assertIn("## 6. Record the decomposition", text)
        self.assertIn("**Only record once the whole approved graph is durable.**", text)
        self.assertIn("gh issue comment <spec-issue>", text)
        self.assertNotIn('Call the Skill tool with "next"', text)
        self.assertNotIn("with `/implement`", text)
        self.assertNotIn("gh issue close <spec-issue>", text)

    def test_synced_pages_keep_upstream_guidance_and_local_entry_points(self):
        docs_dir = self._docs_dir()
        for name in ("grill-with-docs", "to-spec", "to-tickets"):
            with self.subTest(skill=name):
                page = (docs_dir / f"{name}.md").read_text(encoding="utf-8")
                self.assertTrue(page.startswith("Quickstart:\n"))
                self.assertIn(f"--skill={name}", page)
                self.assertIn(f"/tree/main/skills/{name})", page)
                self.assertIn("## Common questions", page)
                self.assertNotIn("aihero.dev/skills-", page)
                for target in re.findall(r"\]\(([^)]+)\)", page):
                    if target.startswith(("./", "../")):
                        if target.startswith(("../skills/", "../../skills/")):
                            resolved = (docs_dir / target)
                            if not resolved.is_file() and target.startswith("../skills/"):
                                resolved = ROOT / target[len("../") :]
                            self.assertTrue(resolved.is_file(), target)
                        else:
                            self.assertRegex(target, r"^\./[^/]+\.md$")
                            self.assertTrue((docs_dir / target).is_file(), target)
                self.assertNotIn("CONTEXT-MAP.md", page)
                self.assertNotIn("\u2014", page)
                self.assertNotIn("\u2014", self.skill(name))
        agent = self._agent_path("to-spec").read_text(encoding="utf-8")
        self.assertNotIn("\u2014", agent)

    def test_setup_preview_and_downstream_inputs_match(self):
        setup = self.skill("setup-git-loopy-skills")
        for rule in (
            "discover-skills.py", "available-skills", "contains `SKILL.md`",
            "Planning without `/triage` still needs roles",
            "Wait for approval of the draft", "destination is absent",
            "If migration is declined", "preserve existing remotes",
            "does not install skills", "read back",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule.lower(), " ".join(setup.lower().split()))
        self.assertIn("`.github/copilot-instructions.md` when it already exists", setup)
        for skill in ("to-spec", "to-tickets", "triage", "wayfinder"):
            with self.subTest(skill=skill):
                self.assertIn("docs/agents/issue-tracker.md", self.skill(skill))
                self.assertNotIn("/setup-matt-pocock-skills", self.skill(skill))
        domain = self.skill("domain-modeling")
        self.assertIn("docs/agents/domain.md", domain)
        self.assertIn("legacy names whose migration was declined", domain)
        self.assertIn("rather\nthan creating a second glossary", domain)

    def test_installed_discovery_in_a_consumer_without_source_skills(self):
        helper = ROOT / "skills/setup-git-loopy-skills/discover-skills.py"
        with tempfile.TemporaryDirectory(dir=ROOT, prefix=".planning-fixture-") as directory:
            fixture = Path(directory)
            consumer = fixture / "consumer"
            consumer.mkdir()
            installed = fixture / "installed"
            copied_helper = installed / "setup-git-loopy-skills/discover-skills.py"
            copied_helper.parent.mkdir(parents=True)
            shutil.copyfile(helper, copied_helper)
            locations = {
                "to-spec": installed / "to-spec",
                "to-tickets": consumer / ".github/skills/to-tickets",
                "grilling": fixture / "copilot/skills/grilling",
                "domain-modeling": fixture / "home/.agents/skills/domain-modeling",
                "wayfinder": consumer / ".agents/skills/wayfinder",
            }
            for name, folder in locations.items():
                folder.mkdir(parents=True)
                (folder / "SKILL.md").write_text(f"---\nname: {name}\n---\n")
            (installed / "triage").mkdir()  # A bare directory is not installed.
            env = {
                **os.environ, "HOME": str(fixture / "home"),
                "COPILOT_HOME": str(fixture / "copilot"),
            }
            result = subprocess.run(
                [sys.executable, str(copied_helper)], cwd=consumer, env=env,
                check=True, capture_output=True, text=True,
            )
            found = json.loads(result.stdout)
            self.assertEqual(set(found), set(locations))
            for name, folder in locations.items():
                self.assertEqual(found[name], [str((folder / "SKILL.md").resolve())])
            self.assertFalse((consumer / "skills").exists())
            self.assertFalse((fixture / "home/.copilot").exists())

    def test_symlinked_setup_discovers_install_siblings_not_source_siblings(self):
        helper = ROOT / "skills/setup-git-loopy-skills/discover-skills.py"
        with tempfile.TemporaryDirectory(dir=ROOT, prefix=".symlink-fixture-") as directory:
            fixture = Path(directory)
            consumer = fixture / "consumer"
            consumer.mkdir()
            source = fixture / "source/skills"
            setup = source / "setup-git-loopy-skills"
            setup.mkdir(parents=True)
            shutil.copyfile(helper, setup / "discover-skills.py")
            (setup / "SKILL.md").write_text("---\nname: setup-git-loopy-skills\n---\n")
            uninstalled = source / "to-tickets"
            uninstalled.mkdir()
            (uninstalled / "SKILL.md").write_text("---\nname: to-tickets\n---\n")
            installed = fixture / "installed"
            installed.mkdir()
            (installed / "setup-git-loopy-skills").symlink_to(setup, target_is_directory=True)
            (installed / "triage").mkdir()
            (installed / "triage/SKILL.md").write_text("---\nname: triage\n---\n")
            invoked = installed / "setup-git-loopy-skills/discover-skills.py"
            result = subprocess.run(
                [sys.executable, os.path.relpath(invoked, consumer)],
                cwd=consumer, env={
                    **os.environ, "HOME": str(fixture / "home"),
                    "COPILOT_HOME": str(fixture / "copilot"),
                }, check=True, capture_output=True, text=True,
            )
            found = json.loads(result.stdout)
            self.assertEqual(set(found), {"setup-git-loopy-skills", "triage"})

    def test_label_publication_is_paginated_preserves_existing_and_stops_on_failure(self):
        seed = (ROOT / "skills/setup-git-loopy-skills/triage-labels.md").read_text()
        blocks = re.findall(r"```bash\n(.*?)\n```", seed, re.S)
        # Shell functions intercept every tracker call; no live CLI can run.
        with tempfile.TemporaryDirectory(dir=ROOT, prefix=".labels-fixture-") as directory:
            root = Path(directory)
            for cli, block in (("gh", blocks[1]), ("glab", blocks[2])):
                for failure in (False, True):
                    with self.subTest(cli=cli, listing_failure=failure):
                        log = root / "created"
                        log.write_text("")
                        listing = '[{"name":"custom-ready"}]' if cli == "glab" else "custom-ready"
                        stub = f"""
{cli}() {{
  if [ "$1" = api ]; then
    case " $* " in *" --paginate "*) ;; *) return 98 ;; esac
    if [ "$FAIL_LIST" = yes ]; then return 7; fi
    printf '%s\\n' '{listing}'
  elif [ "$1" = label ] && [ "$2" = create ]; then
    printf '%s\\n' "$*" >> "$LABEL_LOG"
  else
    return 99
  fi
}}
"""
                        result = subprocess.run(
                            [shutil.which("bash"), "--noprofile", "--norc", "-c",
                             stub + "\nconfigured_labels=(custom-ready task-type:docs)\n" + block],
                            cwd=root, env={
                                **os.environ, "LABEL_LOG": str(log),
                                "FAIL_LIST": "yes" if failure else "no",
                            }, capture_output=True, text=True,
                        )
                        if failure:
                            self.assertNotEqual(result.returncode, 0)
                            self.assertEqual(log.read_text(), "")
                        else:
                            self.assertEqual(result.returncode, 0, result.stderr)
                            writes = log.read_text().splitlines()
                            self.assertEqual(len(writes), 1)
                            self.assertIn("task-type:docs", writes[0])
                            self.assertNotIn("custom-ready", writes[0])

    def test_local_identity_and_native_edge_contracts_are_consumable(self):
        local = (ROOT / "skills/setup-git-loopy-skills/issue-tracker-local.md").read_text()
        for rule in ("repository-relative", "not repository-global", "`Status:` line records `open`"):
            self.assertIn(rule, local)
        tickets = self.skill("to-tickets")
        for rule in (
            "issue numbers and node IDs are not database IDs",
            "no cycles, unknown blockers, or self-edges",
            "explicitly approves", "blocker-to-dependent edge", "initial frontier",
            "Partial graphs", "resume from those IDs",
            "authentication", "git-loopy Planner or runner support",
            "Stage tickets without an executable triage role",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, tickets)

    def test_emitted_local_graph_keeps_real_paths_and_approved_edges(self):
        with tempfile.TemporaryDirectory(dir=ROOT, prefix=".graph-fixture-") as directory:
            root = Path(directory)
            graph = emit_fixture(root)
            self.assertEqual(len(graph["tickets"]), 2)
            self.assertEqual(graph["edges"], [{
                "blocker": graph["tickets"][0]["id"],
                "dependent": graph["tickets"][1]["id"],
            }])
            self.assertEqual(graph["frontier"], [graph["tickets"][0]["id"]])
            self.assertIn("ticket-graph", graph["confirmations"])
            for path in graph["domain_docs"]:
                self.assertTrue((root / path).is_file())
            self.assertEqual(json.loads((root / "planning-graph.json").read_text()), graph)
            for ticket in graph["tickets"]:
                body = (root / ticket["id"]).read_text()
                self.assertIn(f"**Parent:** {graph['spec']}", body)
                self.assertIn("## Acceptance criteria", body)
                self.assertIn("**Status:** ready-for-agent", body)
                self.assertNotRegex(body, r"<[^>]+>")
                for blocker in ticket["blocked_by"]:
                    self.assertTrue((root / blocker).is_file())
                    self.assertIn(blocker, body)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--emit-fixture":
        print(json.dumps(emit_fixture(sys.argv[2]), indent=2))
    else:
        unittest.main()
