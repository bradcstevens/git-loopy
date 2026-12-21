# Model skills: selection and migration

Choose by the result you need:

- [model-roster](./model-roster.md): what the pinned harness can run.
- [model-scorecard](./model-scorecard.md): what verified evidence recommends.
- [model-routing](./model-routing.md): what settings to enforce.

For all three writes in one invocation, use
[`/model-routing refresh`](./model-routing.md#refresh-the-roster-scorecard-and-runtime-together).
It repairs the roster, publishes the scorecard and applies runtime-only routing,
in that order. The individual commands stay independent.

See the maintained [selection, migration, scope and cost
tables](../../skills/model-scorecard/references/modes.md) for all modes and the
replacements for the retired names. Each skill bundles this guide and its
required commands, installs independently, and starts nothing when installed
or read. No unpublished reviewer or mandatory skill order is required.

Old generated personas are retired. If you installed the old skills separately,
remove only the old managed entries after installing the replacement. Preserve
customized agents, handwritten content, historical reports and private reviewer
settings. Repository history retains the old procedures; do not restore them as
an active dependency.

Maintainers: the [offline acceptance story map](./model-skills-acceptance.md)
provides a command for each of #199's 28 stories. Missing prepared readers or
skipped examples do not count as accepted behavior.
