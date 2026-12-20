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

const rows = skills.map((skill) => {
  const docs = `docs/${skill.name}.md`;
  const link = existsSync(join(repo, docs)) ? `[${skill.name}](${docs})` : skill.name;
  const invoke = skill.userInvoked ? `\`/${skill.name}\`` : "automatic";
  return `| ${link} | ${invoke} | ${summarise(skill.description)} |`;
});

const table = [
  "| Skill | Invoke | What it does |",
  "| --- | --- | --- |",
  ...rows,
].join("\n");

const readmePath = join(repo, "README.md");
const readme = readFileSync(readmePath, "utf8");
const startIndex = readme.indexOf(START);
const endIndex = readme.indexOf(END);
if (startIndex === -1 || endIndex === -1) {
  throw new Error(`README.md is missing the ${START} / ${END} markers`);
}

const updated =
  readme.slice(0, startIndex + START.length) + "\n\n" + table + "\n\n" + readme.slice(endIndex);

if (process.argv.includes("--check")) {
  if (updated !== readme) {
    console.error("README.md skill index is out of date. Run: node scripts/build-readme.mjs");
    process.exit(1);
  }
  console.log(`README.md skill index is up to date (${skills.length} skills).`);
} else {
  writeFileSync(readmePath, updated);
  console.log(`Wrote skill index to README.md (${skills.length} skills).`);
}
