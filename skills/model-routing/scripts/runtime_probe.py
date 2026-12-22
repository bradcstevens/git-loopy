#!/usr/bin/env python3
"""Use the selected checkout's actual readers and session boundary, without a client."""

import asyncio
import json
import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True
source, config_home, project, *mode = sys.argv[1:]
installed = mode == ["--installed"]
if not installed:
    sys.path.insert(0, str(Path(source) / "git-loopy/python"))

from git_loopy import cli, config, configcmd, settings
from git_loopy.session import IterationSession
from git_loopy.sinks import SinkFanout


class RecordedClient:
    async def create_session(self, **kwargs):
        self.request = {key: kwargs.get(key) for key in
                        ("model", "reasoning_effort", "context_tier")}
        return self

    async def disconnect(self):
        pass


async def requests(run, *, include_default=False):
    results = {}
    roles = (*config.TASK_TYPE_KEYS, None) if include_default else config.TASK_TYPE_KEYS
    for role in roles:
        resolved = config.resolve_iteration_model(run, [] if role is None else [f"task-type:{role}"])
        client = RecordedClient()
        async with IterationSession(
            client, config=run, event_log=None, sinks=SinkFanout(()),
            run_id=None, iter_num=1, model=resolved.model,
            reasoning_effort=resolved.reasoning_effort, context_tier=resolved.context_tier,
            working_directory=os.getcwd(),
        ):
            pass
        results[role] = dict(zip(("model", "effort", "context"), client.request.values()))
    return results


os.environ["XDG_CONFIG_HOME"] = config_home
warnings: list[str] = []
resolved = configcmd.resolve_effective_config(
    Path(project) if project else None, os.environ, warn=warnings.append)
global_ = configcmd.resolve_effective_config(None, os.environ, warn=warnings.append)
runs = {"global": global_.run, "project": resolved.run}
if not installed:
    recipe = settings.load_config_table(Path(source) / "git-loopy/config.toml")
    runs["recipe"] = cli.resolve_config(cli.build_parser().parse_args([]), {}, project={},
                                        global_=recipe, warn=warnings.append).run
readbacks = {scope: asyncio.run(requests(run, include_default=True)) for scope, run in runs.items()}
defaults = {scope: rows.pop(None) for scope, rows in readbacks.items()}
canonical = config.RunConfig(
    routing=dict(config.RECOMMENDED_ROUTING),
    context_tier=getattr(config, "RECOMMENDED_CONTEXT_TIER", config.DEFAULT_CONTEXT_TIER),
    route_policy=config.RoutePolicy.STATIC)
print(json.dumps({
    "sessions": readbacks["project"],
    "global": readbacks["global"],
    "recipe": readbacks.get("recipe", {}),
    "defaults": defaults,
    "canonical": asyncio.run(requests(canonical)),
    "fallback": {"model": global_.run.model, "effort": global_.run.reasoning_effort,
                 "context": global_.run.context_tier},
    "warnings": warnings,
    "source_module": config.__file__,
}))
