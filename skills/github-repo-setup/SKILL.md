---
name: github-repo-setup
description: Scaffold a project and publish its initial GitHub repository.
model: claude-sonnet-5.5
effort: medium
context: 200K
disable-model-invocation: true
---

# GitHub Repository Setup

## 1. Inspect the project

Set `project_root` to the requested project directory.
Otherwise, use the current Git root, or the current directory for a non-Git project.
Set `repo_name` to that directory's basename, preserving spelling and case.
If GitHub rejects that name, request a folder rename instead of substituting another repository name.
Run project commands from `project_root`.

Read applicable repository instructions and existing project files.
Inspect Git status, branches, remotes, history, and author identity when Git already exists.
Resolve conflicts, detached HEAD, or ambiguous project boundaries with the user before editing.

Run `gh auth status` and `gh api user --jq .login` for the intended host.
Record the host as `host` and the active login as `login`.
Use that login as `owner`, unless the user explicitly requests an organization.
Keep the active account unchanged.
Request authentication from the user if no valid login exists.

**Done when:** You recorded the root, folder-derived name, account, owner, and intended publication scope.

## 2. Collect publication choices

**Always ask the user: "Should this repository be private or public?"**
Ask on every invocation, including reruns and requests that already specify visibility.
Wait for an explicit `private` or `public` answer before editing or publishing.
Record that exact answer as `visibility`.

Check existing remotes and whether `owner/repo_name` already exists.
Show any existing destination's URL and visibility.
Ask the user to approve destination reuse.
Reuse only destinations whose host, owner, name, and visibility match the selected choices.
Treat a visibility mismatch as a blocker requiring separate approval.
Record the approved remote as `remote`, using `origin` for a new remote.
Resolve conflicting remote URLs with the user before changing them.

Preserve an existing license.
If no license exists, ask which license to add, including a "no license yet" option.
Ask the user to approve copyright attribution before adding a license.

Check account and organization restrictions before creation.
Report unsupported visibility or insufficient permissions as blockers requiring human action.
Keep the selected account, owner, name, and visibility when reporting a blocker.

**Done when:** The user chose visibility, approved any destination reuse, and selected a license or deferred licensing.

## 3. Create the scaffold

Create missing files.
Make scoped additions to existing files while preserving user edits and repository conventions.

| File | Content |
| --- | --- |
| `README.md` | Purpose, current status, setup, usage, and actual validation commands. Mark template placeholders clearly. |
| `.gitignore` | Platform files, local settings, credentials, dependencies, caches, and generated output. Keep example configuration and dependency lockfiles trackable. |
| `.editorconfig` | Shared formatting defaults consistent with the project. |
| `.gitattributes` | Consistent text handling and line endings. |
| `LICENSE` | The selected standard license with approved attribution. Omit only when the user defers licensing. |
| `CONTRIBUTING.md` | Branch workflow, validation, and pull request expectations. |
| `SECURITY.md` | Private reporting instructions with approved contacts or clearly marked placeholders. |
| `.github/ISSUE_TEMPLATE/` | Bug and feature templates. Direct vulnerability reports to `SECURITY.md`. |
| `.github/pull_request_template.md` | Summary, validation evidence, and related issues. |
| `.github/CODEOWNERS` | Maintainers with write access. |

Keep empty projects stack-neutral.
Document only commands and capabilities the project actually supports.

**Done when:** All listed files exist, except an explicitly deferred license, and their content matches the project.

## 4. Check and commit

Initialize Git with `git init --initial-branch=main` only for a project without Git.
Preserve an existing repository's branch and history.
Record the prepared branch as `branch`.
Request missing Git author details before committing.
Use repository-local settings for any approved identity changes.

Run the project's relevant existing checks.
For scaffold-only changes, check YAML syntax, ignore rules, and whitespace.
Use existing tools and preserve configured package feeds.
Check that ignore rules exclude secrets while retaining example configuration and lockfiles.

Stage intended paths explicitly.
Inspect the full staged diff and every commit the initial push would publish for credentials or unintended content.
Stop for suspected credential exposure and request remediation before publication.
Run `git diff --cached --check`.
Create a focused commit with a descriptive message, or retain an existing commit when no changes need committing.

**Done when:** The commit contains only intended content, current checks pass, and unrelated changes remain outside the commit.

## 5. Create the remote and push

Bind API writes and Git pushes to the recorded account with command-scoped credentials.
Use `gh auth token --hostname "$host" --user "$login"` only to supply authentication through the command environment.
Keep credentials out of files and command output.
Recheck the authenticated login before publication.

For a new destination, run:

```bash
gh repo create "$owner/$repo_name" "--$visibility" --source="$project_root" --remote="$remote"
```

Create the destination without additional remote commits.
For approved reuse, preserve existing remote history and settings.
Add the approved remote URL only when no matching local remote exists.

Push the prepared branch with `git push --set-upstream "$remote" "$branch"`.
Use normal fast-forward pushes.
On rejection, preserve history and report the blocker with the required human action.
For a new repository, set the published branch as the default branch.
Enable automatic deletion of merged branches for a new repository.
Follow existing pull request requirements when reusing a repository.

**Done when:** GitHub accepts the prepared branch under the exact owner, folder-derived name, and selected visibility.

## 6. Check publication

Compare local `HEAD` with the branch SHA read directly from GitHub.
Check the repository URL, owner, name, visibility, and default branch.
Check GitHub license detection when adding a license, and check CODEOWNERS errors.
Inspect the final worktree for remaining changes.

Report the URL, authenticated account, visibility, published branch, commit SHA, validation results, and remaining unrelated changes.

**Done when:** GitHub's branch SHA matches local `HEAD`, repository settings match the selected choices, and you reported the result.
