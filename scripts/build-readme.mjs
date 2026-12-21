#!/usr/bin/env node
// Regenerates the skill index in README.md between the skills markers.
// Run with --check to fail instead of writing (used by CI).

import { readFileSync, writeFileSync, existsSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const repo = join(dirname(fileURLToPath(import.meta.url)), "..");
const START = "<!-- skills:start -->";
const END = "<!-- skills:end -->";
const SKILLS_README_REL = "docs/skills/README.md";
const ROOT_README_REL = "README.md";

// The description doubles as the agent's trigger text, so it can run long.
// The index only needs the lead sentence.
function summarise(description) {
  const text = description.trim().replace(/\s*\n\s*/g, " ");
  const stop = text.search(/\.\s|\. *$/);
  const lead = stop === -1 ? text : text.slice(0, stop + 1);
  return lead.replace(/\|/g, "\\|").trim();
}

const index = spawnSync("ruby", [join(repo, "scripts", "lint-skills.rb"), "--readme-index"], {
  cwd: repo,
  encoding: "utf8",
});
if (index.error || index.status !== 0) {
  console.error(index.stderr?.trim() || `Could not read the skill index with Ruby and Psych: ${index.error || index.signal}`);
  process.exit(index.status || 2);
}
const skills = JSON.parse(index.stdout).sort((a, b) => a.name.localeCompare(b.name));

const combinedLayout = existsSync(join(repo, SKILLS_README_REL));
const readmeRel = combinedLayout ? SKILLS_README_REL : ROOT_README_REL;
const readmePath = join(repo, readmeRel);
const readme = readFileSync(readmePath, "utf8");
const startIndex = readme.indexOf(START);
const endIndex = readme.indexOf(END);
if (startIndex === -1 || endIndex === -1) {
  throw new Error(`${readmeRel} is missing the ${START} / ${END} markers`);
}
if (combinedLayout && existsSync(join(repo, ROOT_README_REL))) {
  const rootReadme = readFileSync(join(repo, ROOT_README_REL), "utf8");
  if (rootReadme.includes(START) || rootReadme.includes(END)) {
    throw new Error(
      `${ROOT_README_REL} must not carry ${START} / ${END} when ${SKILLS_README_REL} owns the generated index`,
    );
  }
}

const rows = skills.map((skill) => {
  const docFsPath = combinedLayout
    ? join(repo, "docs", "skills", `${skill.name}.md`)
    : join(repo, "docs", `${skill.name}.md`);
  const docHref = combinedLayout ? `./${skill.name}.md` : `docs/${skill.name}.md`;
  const link = existsSync(docFsPath) ? `[${skill.name}](${docHref})` : skill.name;
  const invoke = skill.userInvoked ? `\`/${skill.name}\`` : "automatic";
  return `| ${link} | ${invoke} | ${summarise(skill.description)} |`;
});

const table = [
  "| Skill | Invoke | What it does |",
  "| --- | --- | --- |",
  ...rows,
].join("\n");

const updated =
  readme.slice(0, startIndex + START.length) + "\n\n" + table + "\n\n" + readme.slice(endIndex);

if (process.argv.includes("--check")) {
  if (updated !== readme) {
    console.error(`${readmeRel} skill index is out of date. Run: node scripts/build-readme.mjs`);
    process.exit(1);
  }
  console.log(`${readmeRel} skill index is up to date (${skills.length} skills).`);
} else {
  writeFileSync(readmePath, updated);
  console.log(`Wrote skill index to ${readmeRel} (${skills.length} skills).`);
}
