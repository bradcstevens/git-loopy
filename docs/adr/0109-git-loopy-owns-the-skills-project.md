# git-loopy owns the Skills project

**Status:** accepted; cutover implemented in [#1068](https://github.com/bradcstevens/git-loopy/issues/1068) (final rehearsal and story acceptance in [#1084](https://github.com/bradcstevens/git-loopy/issues/1084) and [#1085](https://github.com/bradcstevens/git-loopy/issues/1085)). Originally recorded at `af5e9076` before the history-preserving import and snapshot cutover landed; the future-tense text below is preserved as the decision record written for that cutover. Pre-cutover Releases (`v0.11.3` and earlier) retain their original external-pin behavior.

`bradcstevens/git-loopy` will be the sole place to maintain the **Skills project**.
Today a change to a Skill and the Runner that uses it crosses two repositories.
The author must publish the Skill, prove that revision against git-loopy, then
move the pin here. A mirror would keep that split. One source lets us review
and prove both halves in one pull request.

## One history-preserving pull request

Import the published `main` of
[`bradcstevens/git-loopy-skills`](https://github.com/bradcstevens/git-loopy-skills),
including the Skills, seven Agent profiles, tools, tests, documentation and
license notices. The Runner's current pin selects what it installs, not where
development stopped. Unpublished work in a maintainer's checkout stays there,
untouched.

Record the exact source commit and keep it as an ancestor of `git-loopy`'s
`main`. A snapshot import, squash or rebase would lose the original commit
identities. Prepare the move in as many commits as needed, but switch the
source, consumers, checks and guidance together. Compare the recorded commit
with the published tip immediately before merging. If the tip has changed,
stop, reconcile the difference and repeat the proofs.

## What lives where

`skills/<name>/` at the repository root is one public Skill with its own
resources. Nested resources stay with their parent. `profiles/` holds the
Runner profiles, `scripts/` the maintainer tools and `docs/skills/` the
guides. Reconcile the root README and contributor instructions rather than
replacing them. Retain both MIT notices, including the attribution to
`mattpocock/skills`.

Keep one active `GLOSSARY.md` and one series of new decisions in `docs/adr/`.
Reconcile the live vocabulary and archive the former project's records as
Skills history, with their original numbers.

Interactive agent definitions are opt-in, outside automatic discovery. They
are not Runner profiles. Keep `upstream-sync` out of the public Skills and
its workflow inactive. Retain git-loopy's existing completion hooks rather
than enabling the imported ones. They still try the personal helper first,
then `skills/setup-git-loopy-skills/scripts/chain.sh` in the checkout.

## One Skill works on its own

For a **Standalone installation**, the agent client takes the Skill directly
from `bradcstevens/git-loopy` on `main`, without a Runner or a wait for a Release.
Developer links may target that client, never git-loopy's managed installation.

Every name offered for individual installation must work in every supported
mode with only that Skill installed. This includes a nested Skill if the
installer offers it separately.

For example, `/grill-with-docs` must conduct the interview and record decisions
without requiring `/grilling` or `/domain-modeling`. `/code-review` must not
reach into a sibling Skill for a required helper. A suggestion for a separate
next task is fine. External tools, permissions and project configuration are
still real prerequisites.

Maintain each shared procedure or helper once. Generate private resources
inside the Skills that need them, commit the results and check for drift.
Generating them only during the Python build would break installation from
Git. These resources do not register, install or enable additional Skills.

## The Runner installs what it was built with

Each new Python Runner Release takes the Skills and Agent profiles from the
same reviewed source tree as the Runner. It does not select an earlier commit
in a second review. A Run still reads the verified **installed catalog** and
the profiles installed beside it. Editing `skills/tdd/` or installing a newer
`/tdd` interactively cannot change what that Run uses. Skill policy and profile
access do not change.

The Python build takes one **Catalog snapshot** from the public Skills, profiles
and notices. Setup and repair use that snapshot without fetching a catalog
from Git. Identify it by Release version and a digest of those contents. A
source archive has no Git history, and a commit cannot record its own SHA.
The snapshot is build output, not a second editable source or a fallback.
Developers can check live edits, but must rebuild to change the snapshot.

On the first refresh after upgrade, validate and stage the Skills and profiles
together before replacing a recognized managed installation and its record.
Leave saved policies, personal installs and the old private checkout alone.
Stop with recovery guidance on ambiguous ownership or links to a development
tree. Never run with mixed versions or fall back to an unverified installation.

## What must pass before cutover

The Python path owns these Release inputs. Its offline checks must prove
the catalog and profile contracts against the tree under review without
acquiring a second repository. Skill contributors and CI also run the full
authoring suite. Requiring Node and Ruby with Psych on every Integration
host would make unrelated work depend on the authoring toolchain.

Before the switch, prove both ways of using the Skills:

- Install the whole public set without maintenance-only material, then test
  each selectable Skill in isolation, including its required resources. Use
  substitutes for external services in CI.
- Install the Python Runner from a source archive with no `.git`. Remove the
  build tree and disallow catalog fetches. Prove clean setup, upgrade from a
  managed installation, repair of drift, and refusal of developer links or
  an invalid snapshot. A checkout alone cannot prove what a user receives.

At cutover this replaces the external source and pin in
[ADR-0023](0023-pinned-external-skill-catalog.md) and the publication order in
[ADR-0064](0064-a-paired-skill-change-is-published-proved-then-pinned.md).
It reverses the decision not to ship Skills in
[ADR-0025](0025-installed-skill-catalog.md), not the separation between the
installation and the working copy. Update the [Wrapper contract](../wrapper-contract.md)
sections 17.1 and 18.4 in the same change: replace the external revision proof,
not the source precedence or the profile checks of
[ADR-0086](0086-agent-profiles-are-markdown-beside-the-skills-proved-and-installed-with-the-catalog.md).

## What stays behind

Leave `bradcstevens/git-loopy-skills` completely unchanged. Do not archive
it, post a notice or maintain a mirror there. Released versions still fetch
commits from it, and historical links still name it. Its open issues stay
there unchanged: no transfer, re-creation, proxy tickets or closure. Moving
Git history does not move the backlog.
