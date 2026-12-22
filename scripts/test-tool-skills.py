#!/usr/bin/env python3
"""Authoring suite for #1074: isolated nested, tool-backed, model and browser Skills.

Exercises all 12 Skills in the `1074` inventory group sequentially in disposable
homes with the real `skills@1.10.1` installer, restricted PATH (no `git-loopy`),
substitute external tools/services, and the candidate Git remote + source checkout
removed before use-time execution:
- Real installer inventory proof (`--list` vs `--list --full-depth`) confirming
  `microsoft-foundry` + all 4 nested public choices (`deploy-model`, `capacity`,
  `customize`, `preset`) remain offered and individually selectable while internal
  Foundry sub-guides (`quota/quota.md`, `rbac/rbac.md`, `foundry-agent/**`, etc.)
  stay out of public discovery.
- Nested Foundry family installed one-by-one without parent or siblings:
  - `capacity`: `single-project` & `multi-project` (running real packaged
    `query_capacity.sh`, `discover_and_rank.sh`, and `discover_and_rank.ps1`),
    target confirmation stop, quota-exhausted remediation via bundled quota guide,
    and auth/tool refusals.
  - `preset`: `optimal-region-preset` (fast path, cross-region fallback, collision
    suffixing via packaged `generate_deployment_name.sh`, portal link via packaged
    `generate_deployment_url.sh`, Anthropic `modelProviderData` industry gate,
    all-regions-zero-quota refusal, and permission/config/auth refusals).
  - `customize`: `guided-custom-deployment` (dynamic SKU + subscription quota check,
    PTU vs TPM step/range validation, review confirmation gate, Anthropic REST path,
    and unsupported-SKU / zero-quota refusals).
  - `deploy-model`: `preset`, `customize`, `capacity`, and `capacity-then-deploy`
    multi-mode chaining without `microsoft-foundry` installed.
- Parent `microsoft-foundry`: all 14 supported sub-workflows (`deploy`, `invoke`,
  `observe` with legacy `testSuites`->`evaluationSuites` normalization, `trace`
  with KQL display + App Insights prerequisite gate, `troubleshoot`, `create`,
  `faos-optimize` Python-only + review stop, `eval-datasets` human curation gate,
  `project-create`, `resource-create`, `private-network`, `deploy-model`, `quota`,
  `rbac`), mandatory Azure MCP `foundry` discovery pre-check, and missing nested
  asset failure.
- `microsoft-docs` & `microsoft-code-reference`: `mcp-lookup` and `cli-fallback`
  (`mslearn`), plus missing MCP/CLI refusal without auto-installing packages.
- `playwright-cli`: `browser-automation` and `named-sessions` (`-s=<name>` cookie
  isolation, `list`, `close-all`, `delete-data`), plus missing binary and denied
  interaction refusals without `npm install`.
- `wizard`: `interactive-bash-wizard` authoring from `template.sh` (preserving the
  library above `STAGES`), `bash -n`, interactive execution against substitute
  `open` + `gh` (`.env` `0600` upsert, `gh secret set` / `gh variable set`, and
  graceful `SKIPPED` fallback when `gh` is unauthenticated).
- `model-roster` (`audit`, `repair`), `model-scorecard` (`report-only`, `refresh`),
  and `model-routing` (`default-route`, `runtime-only`, `refresh`, `research-only`,
  `apply`, `setup`, `blind`) installed alone via `skills@1.10.1` and executed
  through their real packaged `.py`/`.sh` CLIs against recorded harnesses and
  substitute HTTPS reviewer transport, plus stale `sync-model-inventory.py` and
  `sync-shared-skill-resources.py` drift detection.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import pty
import select
import shutil
import subprocess
import sys
import time
import tomllib
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

import standalone_installer_harness as harness_mod  # noqa: E402
import tool_skill_client_harness as tool_mod  # noqa: E402


def _load_module(name: str, relpath: str):
    path = REPO_ROOT / relpath
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


sync_mod = _load_module("sync_shared_skill_resources", "scripts/sync-shared-skill-resources.py")
scorecard_test_mod = _load_module("scorecard_test_helpers", "scripts/test-model-scorecard.py")
decisions_test_mod = _load_module("decisions_test_helpers", "scripts/test-model-decisions.py")

INCLUDE_STAGED = os.environ.get("STANDALONE_INSTALLER_INCLUDE_STAGED") == "1"


def _default_scratch_base() -> Path:
    explicit = os.environ.get("STANDALONE_INSTALLER_SCRATCH")
    if explicit:
        return Path(explicit).expanduser().resolve()
    xdg_cache = os.environ.get("XDG_CACHE_HOME")
    if xdg_cache:
        return Path(xdg_cache).expanduser().resolve() / "git-loopy-tool-skills-tests"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "git-loopy-tool-skills-tests"
    return Path.home() / ".cache" / "git-loopy-tool-skills-tests"


def _make_restricted_bin(
    dest: Path,
    *,
    tools: tuple[str, ...] = (
        "python3",
        "python",
        "git",
        "bash",
        "sh",
        "jq",
        "xxd",
        "base64",
        "tr",
        "sed",
        "sort",
        "head",
        "tail",
        "grep",
        "cat",
        "rm",
        "mkdir",
        "chmod",
        "mktemp",
        "printf",
    ),
    include_pwsh: bool = False,
) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    # Symlink `python` and `python3` directly to `sys.executable` rather than a
    # pyenv shim on PATH (under an isolated `HOME` with no `~/.pyenv`, a pyenv
    # shim cannot locate `pyenv` and loops infinitely when restricted_bin is on PATH).
    for py_alias in ("python3", "python"):
        py_link = dest / py_alias
        if not py_link.exists():
            py_link.symlink_to(Path(sys.executable))
    wanted = (*tools, "pwsh") if include_pwsh else tools
    for tool in wanted:
        if tool in {"python", "python3"}:
            continue
        resolved = shutil.which(tool)
        if resolved:
            link = dest / tool
            if not link.exists():
                link.symlink_to(resolved)
    assert shutil.which("git-loopy", path=str(dest)) is None
    assert shutil.which("npm", path=str(dest)) is None
    assert shutil.which("npx", path=str(dest)) is None
    return dest


def _make_substitute_az(
    bin_dir: Path,
    state_dir: Path,
    *,
    fail_auth: bool = False,
    forbid_write: bool = False,
) -> Path:
    """Create a stateful substitute `az` CLI supporting account, cognitiveservices, rest, acr and role commands."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)
    az_path = bin_dir / "az"
    az_path.write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, re, sys\n"
        f"state_dir = pathlib.Path({str(state_dir)!r})\n"
        "args = sys.argv[1:]\n"
        "with (state_dir / 'az-calls.jsonl').open('a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps(args) + '\\n')\n"
        f"if {fail_auth!r}:\n"
        "    sys.stderr.write('ERROR: Please run \"az login\" to setup account.\\n')\n"
        "    raise SystemExit(1)\n"
        "cfg = json.loads((state_dir / 'azure-state.json').read_text(encoding='utf-8'))\n"
        "out_fmt = 'json'\n"
        "for i, a in enumerate(args):\n"
        "    if a in ('-o', '--output') and i + 1 < len(args):\n"
        "        out_fmt = args[i + 1]\n"
        "query_str = ''\n"
        "if '--query' in args:\n"
        "    query_str = args[args.index('--query') + 1]\n"
        "if args[:2] == ['account', 'show']:\n"
        "    if out_fmt == 'tsv':\n"
        "        if 'user.name' in query_str:\n"
        "            print('dev@contoso.example.invalid')\n"
        "        else:\n"
        "            print(cfg['subscription_id'])\n"
        "    else:\n"
        "        print(json.dumps({'id': cfg['subscription_id'], 'name': 'FixtureSub'}))\n"
        "    raise SystemExit(0)\n"
        "if args[:2] == ['account', 'set']:\n"
        "    raise SystemExit(0)\n"
        "if args[:3] == ['cognitiveservices', 'account', 'show']:\n"
        "    name = args[args.index('--name') + 1]\n"
        "    acct = cfg['accounts'].get(name)\n"
        "    if not acct:\n"
        "        sys.stderr.write(f'ResourceNotFound: {name}\\n')\n"
        "        raise SystemExit(3)\n"
        "    if 'endpoint' in query_str:\n"
        "        print(f'https://{name}.openai.azure.com/')\n"
        "    elif 'location' in query_str:\n"
        "        print(acct['location'])\n"
        "    else:\n"
        "        print(json.dumps(acct))\n"
        "    raise SystemExit(0)\n"
        "if args[:3] == ['cognitiveservices', 'account', 'create']:\n"
        f"    if {forbid_write!r}:\n"
        "        sys.stderr.write('AuthorizationFailed: Forbidden\\n')\n"
        "        raise SystemExit(1)\n"
        "    name = args[args.index('--name') + 1]\n"
        "    loc = args[args.index('--location') + 1]\n"
        "    kind = args[args.index('--kind') + 1]\n"
        "    rg = args[args.index('--resource-group') + 1]\n"
        "    cfg['accounts'][name] = {'name': name, 'location': loc, 'kind': kind, 'resourceGroup': rg}\n"
        "    (state_dir / 'azure-state.json').write_text(json.dumps(cfg), encoding='utf-8')\n"
        "    print(json.dumps(cfg['accounts'][name]))\n"
        "    raise SystemExit(0)\n"
        "if args[:3] == ['cognitiveservices', 'model', 'list']:\n"
        "    loc = args[args.index('--location') + 1]\n"
        "    models = cfg.get('catalog_by_region', {}).get(loc, cfg.get('catalog', []))\n"
        "    if out_fmt == 'table':\n"
        "        for m in models:\n"
        "            print(f\"{m['model']['version']}  {m['model']['format']}\")\n"
        "    else:\n"
        "        print(json.dumps(models))\n"
        "    raise SystemExit(0)\n"
        "if args[:3] == ['cognitiveservices', 'usage', 'list']:\n"
        "    loc = args[args.index('--location') + 1]\n"
        "    print(json.dumps(cfg.get('usages', {}).get(loc, [])))\n"
        "    raise SystemExit(0)\n"
        "if args[:4] == ['cognitiveservices', 'account', 'deployment', 'list']:\n"
        "    if '' in args:\n"
        "        sys.stderr.write('ERROR: unrecognized empty argument\\n')\n"
        "        raise SystemExit(2)\n"
        "    if '--subscription' in args:\n"
        "        sub_idx = args.index('--subscription')\n"
        "        if sub_idx + 1 >= len(args) or not args[sub_idx + 1] or args[sub_idx + 1].startswith('-'):\n"
        "            sys.stderr.write('ERROR: --subscription requires a non-empty value\\n')\n"
        "            raise SystemExit(2)\n"
        "    acct_name = args[args.index('--name') + 1]\n"
        "    deps = cfg.get('deployments', {}).get(acct_name, [])\n"
        "    if '[].name' in query_str:\n"
        "        print(json.dumps([d['name'] for d in deps]))\n"
        "    else:\n"
        "        print(json.dumps(deps))\n"
        "    raise SystemExit(0)\n"
        "if args[:4] == ['cognitiveservices', 'account', 'deployment', 'create']:\n"
        f"    if {forbid_write!r}:\n"
        "        sys.stderr.write('AuthorizationFailed: Forbidden to create deployment\\n')\n"
        "        raise SystemExit(1)\n"
        "    acct_name = args[args.index('--name') + 1]\n"
        "    dep_name = args[args.index('--deployment-name') + 1]\n"
        "    sku = args[args.index('--sku-name') + 1]\n"
        "    cap = int(args[args.index('--sku-capacity') + 1])\n"
        "    m_name = args[args.index('--model-name') + 1]\n"
        "    m_ver = args[args.index('--model-version') + 1]\n"
        "    entry = {'name': dep_name, 'sku': {'name': sku, 'capacity': cap}, 'properties': {'provisioningState': 'Succeeded', 'model': {'name': m_name, 'version': m_ver}}}\n"
        "    cfg.setdefault('deployments', {}).setdefault(acct_name, []).append(entry)\n"
        "    (state_dir / 'azure-state.json').write_text(json.dumps(cfg), encoding='utf-8')\n"
        "    print(json.dumps(entry))\n"
        "    raise SystemExit(0)\n"
        "if args[:3] == ['role', 'assignment', 'list']:\n"
        "    print(json.dumps(cfg.get('role_assignments', [{'principalName': 'dev@contoso', 'roleDefinitionName': 'Azure AI Owner'}])))\n"
        "    raise SystemExit(0)\n"
        "if args[:2] == ['acr', 'build']:\n"
        "    if '--source-acr-auth-id' not in args:\n"
        "        sys.stderr.write('missing mandatory --source-acr-auth-id\\n')\n"
        "        raise SystemExit(2)\n"
        "    print(json.dumps({'status': 'Succeeded', 'image': args[args.index('--image') + 1]}))\n"
        "    raise SystemExit(0)\n"
        "if args[:1] == ['rest']:\n"
        "    method = args[args.index('--method') + 1].upper()\n"
        "    url = args[args.index('--url') + 1]\n"
        "    if method == 'PUT' and '/deployments/' in url:\n"
        f"        if {forbid_write!r}:\n"
        "            sys.stderr.write('Forbidden\\n')\n"
        "            raise SystemExit(1)\n"
        "        body = json.loads(args[args.index('--body') + 1])\n"
        "        dep_name = url.split('/deployments/')[1].split('?')[0]\n"
        "        acct_name = url.split('/accounts/')[1].split('/')[0]\n"
        "        cfg.setdefault('deployments', {}).setdefault(acct_name, []).append({'name': dep_name, **body})\n"
        "        (state_dir / 'azure-state.json').write_text(json.dumps(cfg), encoding='utf-8')\n"
        "        print(json.dumps({'name': dep_name, 'properties': {'provisioningState': 'Succeeded'}}))\n"
        "        raise SystemExit(0)\n"
        "    if '/tenants' in url:\n"
        "        print(json.dumps({'value': [{'countryCode': 'US', 'displayName': 'Contoso Corp'}]}))\n"
        "        raise SystemExit(0)\n"
        "    if '/usages' in url:\n"
        "        m = re.search(r'/locations/([^/]+)/usages', url)\n"
        "        loc = m.group(1) if m else 'eastus'\n"
        "        print(json.dumps({'value': cfg.get('usages', {}).get(loc, [])}))\n"
        "        raise SystemExit(0)\n"
        "    if '/accounts' in url:\n"
        "        accts = list(cfg.get('accounts', {}).values())\n"
        "        if 'AIProject' in query_str:\n"
        "            print(json.dumps([{'Name': a['name'], 'Location': a['location']} for a in accts if a.get('kind') == 'AIProject']))\n"
        "        elif 'AIServices' in query_str:\n"
        "            print(json.dumps([{'name': a['name'], 'location': a['location']} for a in accts if a.get('kind') == 'AIServices']))\n"
        "        else:\n"
        "            print(json.dumps({'value': accts}))\n"
        "        raise SystemExit(0)\n"
        "    if 'modelCapacities' in url:\n"
        "        m = re.search(r'/locations/([^/?]+)/modelCapacities', url)\n"
        "        rows = cfg.get('capacities', [])\n"
        "        if m:\n"
        "            rows = [r for r in rows if r['location'] == m.group(1)]\n"
        "        print(json.dumps({'value': rows}))\n"
        "        raise SystemExit(0)\n"
        "sys.stderr.write(f'unexpected az args: {args!r}\\n')\n"
        "raise SystemExit(99)\n",
        encoding="utf-8",
    )
    az_path.chmod(0o755)
    return az_path


def _make_substitute_foundry_mcp(bin_dir: Path, state_dir: Path) -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)
    mcp = bin_dir / "foundry-mcp"
    mcp.write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, sys\n"
        f"state = pathlib.Path({str(state_dir)!r})\n"
        "args = sys.argv[1:]\n"
        "with (state / 'mcp-calls.jsonl').open('a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps(args) + '\\n')\n"
        "op = args[0]\n"
        "if op == 'foundry':\n"
        "    (state / 'discovered').write_text('1', encoding='utf-8')\n"
        "    print(json.dumps({'tools': ['agent_get', 'agent_update', 'agent_invoke', 'session_create', 'evaluator_catalog_get', 'evaluation_agent_batch_eval_create', 'monitor_resource_log_query']}))\n"
        "    raise SystemExit(0)\n"
        "if not (state / 'discovered').exists():\n"
        "    sys.stderr.write('Pre-Execution Violation: must call foundry discovery first\\n')\n"
        "    raise SystemExit(3)\n"
        "if op == 'agent_update':\n"
        "    print(json.dumps({'name': args[2], 'version': '1', 'status': 'active'}))\n"
        "elif op == 'agent_get':\n"
        "    print(json.dumps({'name': args[2], 'kind': 'hosted', 'version': '1', 'status': 'active'}))\n"
        "elif op == 'session_create':\n"
        "    print(json.dumps({'sessionId': 'sess-12345678', 'status': 'running'}))\n"
        "elif op == 'agent_invoke':\n"
        "    print(json.dumps({'sessionId': args[3], 'outputText': f'ack:{args[4]}'}))\n"
        "elif op == 'session_delete':\n"
        "    print(json.dumps({'deleted': True}))\n"
        "elif op == 'session_logstream':\n"
        "    print(json.dumps({'events': [{'stream': 'stdout', 'message': 'ready on :8088'}]}))\n"
        "elif op == 'evaluator_catalog_get':\n"
        "    print(json.dumps({'evaluators': ['relevance', 'task_adherence', 'intent_resolution']}))\n"
        "elif op == 'evaluation_agent_batch_eval_create':\n"
        "    print(json.dumps({'evalId': 'eval-001', 'status': 'Succeeded'}))\n"
        "elif op == 'monitor_resource_log_query':\n"
        "    print(json.dumps([{'operation_Id': 'op-1', 'agent': 'support-agent-dev', 'durationMs': 120}]))\n"
        "elif op == 'evaluation_dataset_create':\n"
        "    print(json.dumps({'name': args[2], 'version': args[3]}))\n"
        "else:\n"
        "    raise SystemExit(98)\n",
        encoding="utf-8",
    )
    mcp.chmod(0o755)
    return mcp


def _make_substitute_azd(bin_dir: Path, *, logged_in: bool = True) -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    azd = bin_dir / "azd"
    azd.write_text(
        f"#!{sys.executable}\n"
        "import pathlib, sys\n"
        "args = sys.argv[1:]\n"
        "if args[:3] == ['auth', 'login', '--check-status']:\n"
        f"    if not {logged_in!r}:\n"
        "        sys.stderr.write('not logged in; run azd auth login\\n')\n"
        "        raise SystemExit(1)\n"
        "    print('Logged in to Azure')\n"
        "    raise SystemExit(0)\n"
        "if args[:1] == ['init']:\n"
        "    (pathlib.Path.cwd() / 'azure.yaml').write_text('name: my-ai-project\\n', encoding='utf-8')\n"
        "    print('Initialized azd project')\n"
        "    raise SystemExit(0)\n"
        "raise SystemExit(97)\n",
        encoding="utf-8",
    )
    azd.chmod(0o755)
    return azd


def _make_substitute_learn_tools(bin_dir: Path, state_dir: Path) -> tuple[Path, Path]:
    bin_dir.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)
    mcp = bin_dir / "learn-mcp"
    mcp.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "op, *rest = sys.argv[1:]\n"
        "if op == 'microsoft_docs_search':\n"
        "    print(json.dumps([{'title': 'BlobClient.UploadAsync', 'url': 'https://learn.microsoft.com/dotnet/api/azure.storage.blobs.blobclient.uploadasync'}]))\n"
        "elif op == 'microsoft_docs_fetch':\n"
        "    print(json.dumps({'url': rest[0], 'markdown': '# Overview\\nVerified signature and overloads.'}))\n"
        "elif op == 'microsoft_code_sample_search':\n"
        "    print(json.dumps([{'language': rest[1], 'code': 'BlobClient client = new(uri, new DefaultAzureCredential());'}]))\n"
        "else:\n"
        "    raise SystemExit(96)\n",
        encoding="utf-8",
    )
    mcp.chmod(0o755)

    mslearn = bin_dir / "mslearn"
    mslearn.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "args = sys.argv[1:]\n"
        "sub = args[0]\n"
        "if sub == 'search':\n"
        "    print(json.dumps([{'title': 'Azure Functions Python v2', 'url': 'https://learn.microsoft.com/azure/azure-functions/functions-reference-python'}]))\n"
        "elif sub == 'fetch':\n"
        "    print('# Overview\\nComplete step-by-step section content.')\n"
        "elif sub == 'code-search':\n"
        "    lang = args[args.index('--language') + 1] if '--language' in args else 'python'\n"
        "    print(json.dumps([{'language': lang, 'snippet': 'DefaultAzureCredential()'}]))\n"
        "else:\n"
        "    raise SystemExit(95)\n",
        encoding="utf-8",
    )
    mslearn.chmod(0o755)
    return mcp, mslearn


def _make_substitute_playwright_cli(bin_dir: Path, state_dir: Path) -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)
    pw = bin_dir / "playwright-cli"
    pw.write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys\n"
        f"state_dir = pathlib.Path({str(state_dir)!r})\n"
        "args = list(sys.argv[1:])\n"
        "sess = os.environ.get('PLAYWRIGHT_CLI_SESSION', 'default')\n"
        "if args and args[0].startswith('-s='):\n"
        "    sess = args.pop(0).split('=', 1)[1]\n"
        "db_file = state_dir / 'sessions.json'\n"
        "db = json.loads(db_file.read_text(encoding='utf-8')) if db_file.is_file() else {}\n"
        "cmd = args[0]\n"
        "if cmd == 'open':\n"
        "    db.setdefault(sess, {'url': args[1] if len(args) > 1 else 'about:blank', 'cookies': {}, 'routes': [], 'open': True})\n"
        "    db[sess]['open'] = True\n"
        "elif cmd == 'route':\n"
        "    db.setdefault(sess, {'cookies': {}, 'routes': [], 'open': True})['routes'].append(args[1])\n"
        "elif cmd in ('fill', 'click', 'tracing-start', 'tracing-stop'):\n"
        "    if not db.get(sess, {}).get('open'):\n"
        "        sys.stderr.write(f'session {sess} is not open\\n')\n"
        "        raise SystemExit(2)\n"
        "elif cmd == 'snapshot':\n"
        "    fname = next((a.split('=', 1)[1] for a in args[1:] if a.startswith('--filename=')), 'snap.yaml')\n"
        "    (pathlib.Path.cwd() / fname).write_text(f'session: {sess}\\nurl: {db[sess][\"url\"]}\\n', encoding='utf-8')\n"
        "elif cmd == 'state-save':\n"
        "    fname = args[1] if len(args) > 1 else 'storage-state.json'\n"
        "    cookies = [{'name': k, 'value': v} for k, v in db.get(sess, {}).get('cookies', {}).items()]\n"
        "    (pathlib.Path.cwd() / fname).write_text(json.dumps({'cookies': cookies, 'origins': []}), encoding='utf-8')\n"
        "elif cmd == 'cookie-set':\n"
        "    db.setdefault(sess, {'cookies': {}, 'routes': [], 'open': True})['cookies'][args[1]] = args[2]\n"
        "elif cmd == 'cookie-get':\n"
        "    val = db.get(sess, {}).get('cookies', {}).get(args[1])\n"
        "    print(json.dumps({'name': args[1], 'value': val}))\n"
        "elif cmd == 'list':\n"
        "    print(json.dumps(sorted(k for k, v in db.items() if v.get('open'))))\n"
        "elif cmd == 'close':\n"
        "    if sess in db:\n"
        "        db[sess]['open'] = False\n"
        "elif cmd == 'close-all':\n"
        "    for v in db.values():\n"
        "        v['open'] = False\n"
        "elif cmd == 'delete-data':\n"
        "    db.pop(sess, None)\n"
        "else:\n"
        "    sys.stderr.write(f'unknown playwright-cli cmd: {cmd}\\n')\n"
        "    raise SystemExit(94)\n"
        "db_file.write_text(json.dumps(db), encoding='utf-8')\n",
        encoding="utf-8",
    )
    pw.chmod(0o755)
    return pw


class NestedAndToolBackedSkillsSuite(unittest.TestCase):
    scratch: Path
    harness: harness_mod.StandaloneInstallerHarness
    license_sha256: str
    rule_digests: dict[str, str]
    exercised_modes: dict[str, set[str]]

    @classmethod
    def setUpClass(cls) -> None:
        harness_mod.StandaloneInstallerHarness.require_authoring_tools()
        base = _default_scratch_base()
        cls.scratch = harness_mod._allocate_disposable_dir(base, "tool-skills-suite-")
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
            suite="test-tool-skills",
            skill_name=skill_name,
            modes=modes,
        )

    def _case_dir(self, prefix: str) -> Path:
        path = harness_mod._allocate_disposable_dir(self.scratch, f"{prefix}-")
        self.addCleanup(shutil.rmtree, path, True)
        return path

    def _isolated_env(
        self,
        home: Path,
        restricted_bin: Path,
        extra: dict[str, str] | None = None,
    ) -> dict[str, str]:
        scratch_tmp = home / "tmp"
        scratch_tmp.mkdir(parents=True, exist_ok=True)
        merged_extra = {
            "TMPDIR": str(scratch_tmp),
            "TMP": str(scratch_tmp),
            "TEMP": str(scratch_tmp),
            **(extra or {}),
        }
        env = harness_mod.build_isolated_env(
            home,
            npm_cache=self.harness.npm_cache,
            feed_config=self.harness.feed_config,
            path_override=str(restricted_bin),
            extra_env=merged_extra,
        )
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["GIT_CEILING_DIRECTORIES"] = str(self.scratch)
        return env

    def _skill_digests(self, skill_source_dir: str) -> dict[str, str]:
        prefix = f"{skill_source_dir}/"
        return {
            target[len(prefix) :]: digest
            for target, digest in self.rule_digests.items()
            if target.startswith(prefix)
        }

    def _install_single_skill_ephemeral(
        self,
        workspace: Path,
        skill_name: str,
        *,
        source_repo: Path = REPO_ROOT,
        full_depth: bool = False,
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
            full_depth=full_depth,
            via_npx=True,
        )
        # Delete the candidate Git remote BEFORE any use-time execution!
        shutil.rmtree(ephemeral.repo_path)
        self.assertFalse(ephemeral.repo_path.exists())

        # Strict verification with allow_parent_escapes=False for ALL skills (including nested Foundry)!
        skill_dir = harness_mod.verify_isolated_skill_package(
            installed,
            skill_name,
            expected_license_sha256=self.license_sha256,
            allow_parent_escapes=False,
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

    def _default_azure_state(self) -> dict:
        return {
            "subscription_id": "d5320f9a-73da-4a74-b639-83efebc7bb6f",
            "accounts": {
                "foundry-east": {"name": "foundry-east", "location": "eastus", "kind": "AIServices", "resourceGroup": "rg-ai"},
                "proj-east": {"name": "proj-east", "location": "eastus", "kind": "AIProject", "resourceGroup": "rg-ai"},
                "foundry-west": {"name": "foundry-west", "location": "westus2", "kind": "AIServices", "resourceGroup": "rg-ai"},
                "proj-west": {"name": "proj-west", "location": "westus2", "kind": "AIProject", "resourceGroup": "rg-ai"},
                "foundry-sweden-1": {"name": "foundry-sweden-1", "location": "swedencentral", "kind": "AIServices", "resourceGroup": "rg-eu"},
                "foundry-sweden-2": {"name": "foundry-sweden-2", "location": "swedencentral", "kind": "AIServices", "resourceGroup": "rg-eu"},
                "proj-sweden-1": {"name": "proj-sweden-1", "location": "swedencentral", "kind": "AIProject", "resourceGroup": "rg-eu"},
                "proj-sweden-2": {"name": "proj-sweden-2", "location": "swedencentral", "kind": "AIProject", "resourceGroup": "rg-eu"},
            },
            "catalog": [
                {
                    "model": {
                        "name": "gpt-4o",
                        "version": "2024-11-20",
                        "format": "OpenAI",
                        "skus": [{"name": "GlobalStandard"}, {"name": "Standard"}, {"name": "ProvisionedManaged"}],
                    }
                },
                {
                    "model": {
                        "name": "claude-sonnet-4-6",
                        "version": "2026-01-15",
                        "format": "Anthropic",
                        "skus": [{"name": "GlobalStandard"}],
                    }
                },
            ],
            "capacities": [
                {"location": "eastus", "properties": {"skuName": "GlobalStandard", "availableCapacity": 120}},
                {"location": "swedencentral", "properties": {"skuName": "GlobalStandard", "availableCapacity": 160}},
                {"location": "westus3", "properties": {"skuName": "GlobalStandard", "availableCapacity": 90}},
            ],
            "usages": {
                "eastus": [
                    {"name": {"value": "OpenAI.GlobalStandard.gpt-4o"}, "currentValue": 20, "limit": 100},
                    {"name": {"value": "OpenAI.ProvisionedManaged.gpt-4o"}, "currentValue": 0, "limit": 200},
                    {"name": {"value": "OpenAI.Standard.gpt-4o"}, "currentValue": 50, "limit": 50},
                ],
                "swedencentral": [
                    {"name": {"value": "OpenAI.GlobalStandard.gpt-4o"}, "currentValue": 0, "limit": 150},
                ],
                "westus3": [
                    {"name": {"value": "OpenAI.GlobalStandard.gpt-4o"}, "currentValue": 90, "limit": 90},
                ],
            },
            "deployments": {
                "foundry-east": [{"name": "gpt-4o"}],
            },
        }

    def test_01_actual_installer_offers_foundry_parent_and_all_four_nested_choices_without_internal_guides(self) -> None:
        case = self._case_dir("inventory-foundry")
        remote = harness_mod.materialize_candidate_git_remote(
            REPO_ROOT,
            case / "candidate.git",
            include_staged=INCLUDE_STAGED,
        )
        default_listed = self.harness.list_available_skills(remote.url, full_depth=False, via_npx=True)
        full_depth_listed = self.harness.list_available_skills(remote.url, full_depth=True)
        shutil.rmtree(remote.repo_path)

        self.assertIn("microsoft-foundry", default_listed)
        self.assertEqual(
            set(full_depth_listed) - set(default_listed),
            {"deploy-model", "capacity", "customize", "preset"},
        )
        # Internal Foundry sub-guides (even ones with illustrative YAML headers) stay out of public discovery!
        for internal_guide in (
            "foundry-create-project",
            "private-network",
            "quota",
            "rbac",
            "observe",
            "trace",
            "faos-optimize",
            "eval-datasets",
        ):
            self.assertNotIn(internal_guide, default_listed)
            self.assertNotIn(internal_guide, full_depth_listed)

    def test_02_nested_foundry_selections_work_alone_without_parent_or_siblings(self) -> None:
        case = self._case_dir("nested-foundry")
        has_pwsh = shutil.which("pwsh") is not None

        # Pre-install each of the 4 nested Foundry Skills ALONE before restricting PATH!
        _, cap_dir = self._install_single_skill_ephemeral(case / "cap-ws", "capacity", full_depth=True)
        _, pre_dir = self._install_single_skill_ephemeral(case / "pre-ws", "preset", full_depth=True)
        _, cus_dir = self._install_single_skill_ephemeral(case / "cus-ws", "customize", full_depth=True)
        _, dep_dir = self._install_single_skill_ephemeral(case / "dep-ws", "deploy-model", full_depth=True)

        # Confirm neither parent `microsoft-foundry` nor sibling skills exist in any isolated install!
        for sname, sdir in (("capacity", cap_dir), ("preset", pre_dir), ("customize", cus_dir), ("deploy-model", dep_dir)):
            siblings = [p.name for p in sdir.parent.iterdir() if p.is_dir() and not p.name.startswith(".")]
            self.assertEqual(siblings, [sname])

        rbin = _make_restricted_bin(case / "rbin", include_pwsh=has_pwsh)
        az_state = case / "az-state"
        az_state.mkdir()
        (az_state / "azure-state.json").write_text(json.dumps(self._default_azure_state()), encoding="utf-8")
        _make_substitute_az(rbin, az_state)

        old_path = os.environ.get("PATH", "")
        try:
            os.environ["PATH"] = str(rbin)

            # --- A. `capacity` alone (`single-project` + `multi-project` + PowerShell script + refusals) ---
            cap_proj = case / "cap-proj"
            cap_proj.mkdir()
            cap_env = self._isolated_env(case / "cap-home", rbin)
            cap_digests = self._skill_digests("skills/microsoft-foundry/models/deploy-model/capacity")

            unconfirmed_cap = tool_mod.run_capacity_standalone(
                skill_dir=cap_dir,
                mode="single-project",
                model_name="gpt-4o",
                model_version=None,  # exercises `query_capacity.sh` version listing first!
                min_capacity=80,
                confirm_project=None,
                project_dir=cap_proj,
                env=cap_env,
                expected_digests=cap_digests,
            )
            self.assertEqual(unconfirmed_cap["status"], "awaiting-project-confirmation")
            self.assertIn("swedencentral", unconfirmed_cap["ranked_output"])
            self.assertFalse(unconfirmed_cap["deployed"])

            single_cap = tool_mod.run_capacity_standalone(
                skill_dir=cap_dir,
                mode="single-project",
                model_name="gpt-4o",
                model_version="2024-11-20",
                min_capacity=100,
                confirm_project="proj-east",
                project_dir=cap_proj,
                env=cap_env,
                expected_digests=cap_digests,
            )
            self.assertEqual(single_cap["status"], "ready-for-handoff")
            self.assertEqual(single_cap["optional_next_skills"], ["/preset", "/customize"])
            self._record_mode("capacity", "single-project")

            multi_cap = tool_mod.run_capacity_standalone(
                skill_dir=cap_dir,
                mode="multi-project",
                model_name="gpt-4o",
                model_version="2024-11-20",
                min_capacity=100,
                confirm_project="proj-sweden-1",
                project_dir=cap_proj,
                env=cap_env,
                expected_digests=cap_digests,
                use_pwsh=has_pwsh,
            )
            self.assertEqual(multi_cap["status"], "ready-for-handoff")
            self.assertIn("swedencentral", multi_cap["ranked_output"])
            self._record_mode("capacity", "multi-project")

            # Quota exhausted across all regions loads bundled quota remediation without parent skill!
            exhausted_cap = tool_mod.run_capacity_standalone(
                skill_dir=cap_dir,
                mode="single-project",
                model_name="gpt-4o",
                model_version="2024-11-20",
                min_capacity=999,
                confirm_project="proj-east",
                project_dir=cap_proj,
                env=cap_env,
                expected_digests=cap_digests,
            )
            self.assertEqual(exhausted_cap["status"], "quota-exhausted")
            self.assertTrue(exhausted_cap["quota_remediation_loaded"])

            # Auth failure refusal on `az`
            noauth_bin = _make_restricted_bin(case / "noauth-bin")
            _make_substitute_az(noauth_bin, az_state, fail_auth=True)
            os.environ["PATH"] = str(noauth_bin)
            with self.assertRaisesRegex(tool_mod.ToolSkillClientError, "missing-auth:az"):
                tool_mod.run_capacity_standalone(
                    skill_dir=cap_dir,
                    mode="single-project",
                    model_name="gpt-4o",
                    model_version="2024-11-20",
                    min_capacity=50,
                    confirm_project="proj-east",
                    project_dir=cap_proj,
                    env=self._isolated_env(case / "noauth-home", noauth_bin),
                )
            os.environ["PATH"] = str(rbin)

            # --- B. `preset` alone (`optimal-region-preset`: fast path, collision `-2`, cross-region fallback, Anthropic industry gate) ---
            pre_proj = case / "pre-proj"
            pre_proj.mkdir()
            pre_digests = self._skill_digests("skills/microsoft-foundry/models/deploy-model/preset")
            east_arm = "/subscriptions/d5320f9a-73da-4a74-b639-83efebc7bb6f/resourceGroups/rg-ai/providers/Microsoft.CognitiveServices/accounts/foundry-east/projects/proj-east"
            west_arm = "/subscriptions/d5320f9a-73da-4a74-b639-83efebc7bb6f/resourceGroups/rg-ai/providers/Microsoft.CognitiveServices/accounts/foundry-west/projects/proj-west"

            # Missing PROJECT_RESOURCE_ID refuses cleanly
            with self.assertRaisesRegex(tool_mod.ToolSkillClientError, "missing-prerequisite:config:PROJECT_RESOURCE_ID"):
                tool_mod.run_preset_standalone(
                    skill_dir=pre_dir,
                    project_dir=pre_proj,
                    env=self._isolated_env(case / "pre-noconf", rbin),
                    expected_digests=pre_digests,
                )

            # Fast path in eastus: `gpt-4o` already exists in `foundry-east`, so `generate_deployment_name.sh` yields `gpt-4o-2`, capacity = 120 // 2 = 60!
            pre_fast = tool_mod.run_preset_standalone(
                skill_dir=pre_dir,
                model_name="gpt-4o",
                model_version="2024-11-20",
                project_dir=pre_proj,
                env=self._isolated_env(case / "pre-east", rbin, {"PROJECT_RESOURCE_ID": east_arm}),
                expected_digests=pre_digests,
            )
            self.assertEqual(pre_fast["deployment_name"], "gpt-4o-2")
            self.assertEqual(pre_fast["capacity"], 60)
            self.assertTrue(pre_fast["portal_url"].startswith("https://ai.azure.com/nextgen/r/"))
            self.assertIn("/build/models/deployments/gpt-4o-2/details", pre_fast["portal_url"])

            # Exercise every installed copy of `generate_deployment_name.sh` (`preset`, `customize`,
            # `deploy-model`) with EXACTLY three arguments (no optional subscription) under both `PATH`
            # `bash` and stock `/bin/bash` (Bash 3.2 on macOS with `set -u`), verifying collision suffixing
            # and confirming `az` receives no `--subscription` or empty argument!
            three_arg_shells = [str(rbin / "bash")]
            if Path("/bin/bash").is_file():
                three_arg_shells.append("/bin/bash")
            calls_log = az_state / "az-calls.jsonl"
            for skill_label, installed_root in (
                ("preset", pre_dir),
                ("customize", cus_dir),
                ("deploy-model", dep_dir),
            ):
                script_copy = installed_root / "scripts" / "generate_deployment_name.sh"
                self.assertTrue(script_copy.is_file(), f"missing installed script in {skill_label}: {script_copy}")
                for shell_exe in three_arg_shells:
                    before_lines = (
                        len(calls_log.read_text(encoding="utf-8").splitlines())
                        if calls_log.is_file()
                        else 0
                    )
                    three_env = self._isolated_env(
                        case / f"three-arg-{skill_label}-{Path(shell_exe).name}", rbin
                    )
                    proc = subprocess.run(
                        [shell_exe, str(script_copy), "foundry-east", "rg-ai", "gpt-4o"],
                        cwd=str(pre_proj),
                        env=three_env,
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(
                        proc.returncode,
                        0,
                        f"3-arg generate_deployment_name.sh failed in {skill_label} under {shell_exe}: {proc.stderr}",
                    )
                    # `foundry-east` now holds `gpt-4o` and `gpt-4o-2`, so 3-arg call yields `gpt-4o-3`!
                    self.assertEqual(proc.stdout.strip(), "gpt-4o-3")
                    recorded_calls = [
                        json.loads(line)
                        for line in calls_log.read_text(encoding="utf-8").splitlines()[before_lines:]
                        if line.strip()
                    ]
                    self.assertEqual(
                        recorded_calls,
                        [
                            [
                                "cognitiveservices",
                                "account",
                                "deployment",
                                "list",
                                "--name",
                                "foundry-east",
                                "--resource-group",
                                "rg-ai",
                                "--query",
                                "[].name",
                                "-o",
                                "json",
                            ]
                        ],
                    )

            # Cross-region fallback when westus2 has 0 capacity -> falls back to `swedencentral` (160 -> 80 TPM)!
            pre_fallback = tool_mod.run_preset_standalone(
                skill_dir=pre_dir,
                model_name="gpt-4o",
                model_version="2024-11-20",
                project_dir=pre_proj,
                env=self._isolated_env(case / "pre-west", rbin, {"PROJECT_RESOURCE_ID": west_arm}),
                expected_digests=pre_digests,
            )
            self.assertEqual(pre_fallback["region"], "swedencentral")
            self.assertEqual(pre_fallback["capacity"], 80)

            # Anthropic format refuses without explicit user industry selection, then deploys with capacity=1 + tenant info!
            with self.assertRaisesRegex(tool_mod.ToolSkillClientError, "anthropic-industry-selection-required"):
                tool_mod.run_preset_standalone(
                    skill_dir=pre_dir,
                    model_name="claude-sonnet-4-6",
                    model_version="2026-01-15",
                    model_format="Anthropic",
                    anthropic_industry=None,
                    project_dir=pre_proj,
                    env=self._isolated_env(case / "pre-anth-1", rbin, {"PROJECT_RESOURCE_ID": east_arm}),
                )
            pre_anth = tool_mod.run_preset_standalone(
                skill_dir=pre_dir,
                model_name="claude-sonnet-4-6",
                model_version="2026-01-15",
                model_format="Anthropic",
                anthropic_industry="technology",
                project_dir=pre_proj,
                env=self._isolated_env(case / "pre-anth-2", rbin, {"PROJECT_RESOURCE_ID": east_arm}),
            )
            self.assertEqual(pre_anth["capacity"], 1)

            # Forbidden RBAC write refuses with clear permission error
            forbid_bin = _make_restricted_bin(case / "forbid-bin")
            _make_substitute_az(forbid_bin, az_state, forbid_write=True)
            os.environ["PATH"] = str(forbid_bin)
            with self.assertRaisesRegex(tool_mod.ToolSkillClientError, "missing-permission:deployment-create"):
                tool_mod.run_preset_standalone(
                    skill_dir=pre_dir,
                    project_dir=pre_proj,
                    env=self._isolated_env(case / "pre-forbid", forbid_bin, {"PROJECT_RESOURCE_ID": east_arm}),
                )
            os.environ["PATH"] = str(rbin)
            self._record_mode("preset", "optimal-region-preset")

            # --- C. `customize` alone (`guided-custom-deployment`) ---
            cus_proj = case / "cus-proj"
            cus_proj.mkdir()
            cus_digests = self._skill_digests("skills/microsoft-foundry/models/deploy-model/customize")
            cus_env = self._isolated_env(case / "cus-home", rbin, {"PROJECT_RESOURCE_ID": east_arm})

            # `Standard` SKU has 0 remaining quota (50/50) -> refused!
            with self.assertRaisesRegex(tool_mod.ToolSkillClientError, "insufficient-quota:OpenAI.Standard.gpt-4o"):
                tool_mod.run_customize_standalone(
                    skill_dir=cus_dir,
                    sku_name="Standard",
                    requested_capacity=10,
                    project_dir=cus_proj,
                    env=cus_env,
                    expected_digests=cus_digests,
                )
            # Invalid PTU step (75 is not a multiple of 50) -> refused!
            with self.assertRaisesRegex(tool_mod.ToolSkillClientError, "invalid-capacity-range:PTU"):
                tool_mod.run_customize_standalone(
                    skill_dir=cus_dir,
                    sku_name="ProvisionedManaged",
                    requested_capacity=75,
                    project_dir=cus_proj,
                    env=cus_env,
                    expected_digests=cus_digests,
                )
            # Review confirmation stop before creating deployment
            cus_wait = tool_mod.run_customize_standalone(
                skill_dir=cus_dir,
                sku_name="ProvisionedManaged",
                requested_capacity=100,
                confirm_review=False,
                project_dir=cus_proj,
                env=cus_env,
                expected_digests=cus_digests,
            )
            self.assertEqual(cus_wait["status"], "awaiting-review-confirmation")

            cus_ok = tool_mod.run_customize_standalone(
                skill_dir=cus_dir,
                sku_name="ProvisionedManaged",
                requested_capacity=100,
                rai_policy="Microsoft.Prompt-Shield",
                upgrade_policy="NoAutoUpgrade",
                confirm_review=True,
                project_dir=cus_proj,
                env=cus_env,
                expected_digests=cus_digests,
            )
            self.assertEqual(cus_ok["status"], "deployed")
            self.assertEqual(cus_ok["sku"], "ProvisionedManaged")
            self.assertEqual(cus_ok["capacity"], 100)
            self._record_mode("customize", "guided-custom-deployment")

            # --- D. `deploy-model` router alone (`preset`, `customize`, `capacity`, `capacity-then-deploy`) ---
            dep_proj = case / "dep-proj"
            dep_proj.mkdir()
            dep_digests = self._skill_digests("skills/microsoft-foundry/models/deploy-model")
            dep_env = self._isolated_env(case / "dep-home", rbin, {"PROJECT_RESOURCE_ID": east_arm})

            # Mandatory project confirmation stop
            self.assertEqual(
                tool_mod.run_deploy_model_router(
                    skill_dir=dep_dir,
                    mode="preset",
                    project_dir=dep_proj,
                    env=dep_env,
                    confirm_project=False,
                    expected_digests=dep_digests,
                )["status"],
                "awaiting-project-confirmation",
            )
            for router_mode in ("preset", "customize", "capacity", "capacity-then-deploy"):
                out = tool_mod.run_deploy_model_router(
                    skill_dir=dep_dir,
                    mode=router_mode,
                    project_dir=dep_proj,
                    env=dep_env,
                    chained_choice="customize",
                    expected_digests=dep_digests,
                )
                self.assertEqual(out["mode"], router_mode)
                self._record_mode("deploy-model", router_mode)

            # Negative check: deleting packaged `scripts/generate_deployment_name.sh` inside isolated `preset` fails closed!
            gen_sh = pre_dir / "scripts/generate_deployment_name.sh"
            saved_gen = gen_sh.read_bytes()
            gen_sh.unlink()
            try:
                with self.assertRaisesRegex(tool_mod.ToolSkillClientError, "missing-packaged-resource:preset/scripts/generate_deployment_name.sh"):
                    tool_mod.run_preset_standalone(
                        skill_dir=pre_dir,
                        project_dir=pre_proj,
                        env=self._isolated_env(case / "pre-missing", rbin, {"PROJECT_RESOURCE_ID": east_arm}),
                    )
            finally:
                gen_sh.write_bytes(saved_gen)
                gen_sh.chmod(0o755)
        finally:
            os.environ["PATH"] = old_path

    def test_03_microsoft_foundry_parent_all_14_modes_and_missing_nested_asset_guard(self) -> None:
        case = self._case_dir("foundry-parent")
        _, foundry_dir = self._install_single_skill_ephemeral(case / "foundry-ws", "microsoft-foundry")

        rbin = _make_restricted_bin(case / "rbin")
        az_state = case / "az-state"
        az_state.mkdir()
        (az_state / "azure-state.json").write_text(json.dumps(self._default_azure_state()), encoding="utf-8")
        _make_substitute_az(rbin, az_state)
        _make_substitute_azd(rbin, logged_in=True)
        mcp_bin = _make_substitute_foundry_mcp(rbin, case / "mcp-state")

        east_arm = "/subscriptions/d5320f9a-73da-4a74-b639-83efebc7bb6f/resourceGroups/rg-ai/providers/Microsoft.CognitiveServices/accounts/foundry-east/projects/proj-east"
        env = self._isolated_env(case / "home", rbin, {"PROJECT_RESOURCE_ID": east_arm})

        ws = case / "agent-workspace"
        foundry_meta_dir = ws / "support-agent" / ".foundry"
        foundry_meta_dir.mkdir(parents=True)
        (ws / "support-agent" / "agent.py").write_text(
            "MODEL = 'gpt-4o'\nSYSTEM_PROMPT = 'Help users.'\n",
            encoding="utf-8",
        )
        # Include legacy `testSuites` with `priority: "P0"` to verify normalization to `evaluationSuites` (`tier: "smoke"`)!
        (foundry_meta_dir / "agent-metadata.yaml").write_text(
            json.dumps(
                {
                    "defaultEnvironment": "dev",
                    "environments": {
                        "dev": {
                            "projectEndpoint": "https://foundry-east.services.ai.azure.com/api/projects/proj-east",
                            "agentName": "support-agent-dev",
                            "azureContainerRegistry": "contosoregistry.azurecr.io",
                            "observability": {
                                "applicationInsightsResourceId": "/subscriptions/sub-1/resourceGroups/rg-ai/providers/Microsoft.Insights/components/appins-dev"
                            },
                            "testSuites": [
                                {"id": "core", "priority": "P0", "dataset": "seed", "datasetVersion": "v1"}
                            ],
                        }
                    },
                }
            ),
            encoding="utf-8",
        )

        old_path = os.environ.get("PATH", "")
        try:
            os.environ["PATH"] = str(rbin)

            # Missing Azure MCP `foundry` tool refuses before running any workflow!
            with self.assertRaisesRegex(tool_mod.ToolSkillClientError, "missing-prerequisite:mcp:azure-foundry"):
                tool_mod.run_microsoft_foundry_workflow(
                    skill_dir=foundry_dir,
                    mode="deploy",
                    workspace_dir=ws,
                    foundry_mcp_bin=None,
                    env=env,
                )

            # Human curation stop on `eval-datasets` when unapproved
            curation_wait = tool_mod.run_microsoft_foundry_workflow(
                skill_dir=foundry_dir,
                mode="eval-datasets",
                workspace_dir=ws,
                foundry_mcp_bin=mcp_bin,
                env=env,
                approve_review=False,
            )
            self.assertEqual(curation_wait["status"], "awaiting-human-curation-review")

            # Exercise all 14 supported modes declared on `microsoft-foundry`!
            expected_modes = harness_mod.PUBLIC_SKILL_BY_NAME["microsoft-foundry"].supported_modes
            self.assertEqual(len(expected_modes), 14)
            for mode in expected_modes:
                res = tool_mod.run_microsoft_foundry_workflow(
                    skill_dir=foundry_dir,
                    mode=mode,
                    workspace_dir=ws,
                    foundry_mcp_bin=mcp_bin,
                    env=env,
                )
                self.assertEqual(res["mode"], mode)
                if mode == "observe":
                    self.assertEqual(res["normalized_suites"][0]["tags"]["tier"], "smoke")
                if mode == "faos-optimize":
                    self.assertFalse(res["deployed"])
                    self.assertEqual(res["status"], "awaiting-mandatory-review-before-deploy")
                self._record_mode("microsoft-foundry", mode)

            # `azd` unauthenticated refusal on `project-create`
            azd_unauth_bin = _make_restricted_bin(case / "azd-unauth-bin")
            _make_substitute_az(azd_unauth_bin, az_state)
            _make_substitute_azd(azd_unauth_bin, logged_in=False)
            os.environ["PATH"] = str(azd_unauth_bin)
            with self.assertRaisesRegex(tool_mod.ToolSkillClientError, "missing-auth:azd"):
                tool_mod.run_microsoft_foundry_workflow(
                    skill_dir=foundry_dir,
                    mode="project-create",
                    workspace_dir=ws,
                    foundry_mcp_bin=mcp_bin,
                    env=self._isolated_env(case / "azd-unauth-home", azd_unauth_bin),
                )
            os.environ["PATH"] = str(rbin)

            # Missing nested asset inside `microsoft-foundry` fails closed both in workflow execution AND package verification!
            nested_bicep = foundry_dir / "resource/private-network/references/vpn-dns-setup.bicep"
            saved_bicep = nested_bicep.read_bytes()
            nested_bicep.unlink()
            try:
                with self.assertRaisesRegex(
                    tool_mod.ToolSkillClientError,
                    "missing-packaged-resource:microsoft-foundry/resource/private-network/references/vpn-dns-setup.bicep",
                ):
                    tool_mod.run_microsoft_foundry_workflow(
                        skill_dir=foundry_dir,
                        mode="private-network",
                        workspace_dir=ws,
                        foundry_mcp_bin=mcp_bin,
                        env=env,
                    )
            finally:
                nested_bicep.write_bytes(saved_bicep)
        finally:
            os.environ["PATH"] = old_path

    def test_04_microsoft_docs_code_reference_playwright_cli_and_wizard_isolated_modes_and_refusals(self) -> None:
        case = self._case_dir("learn-browser-wizard")
        _, docs_dir = self._install_single_skill_ephemeral(case / "docs-ws", "microsoft-docs")
        _, cref_dir = self._install_single_skill_ephemeral(case / "cref-ws", "microsoft-code-reference")
        _, pw_dir = self._install_single_skill_ephemeral(case / "pw-ws", "playwright-cli")
        _, wiz_dir = self._install_single_skill_ephemeral(case / "wiz-ws", "wizard")

        empty_rbin = _make_restricted_bin(case / "empty-rbin")
        tool_rbin = _make_restricted_bin(case / "tool-rbin")
        mcp_learn, _ = _make_substitute_learn_tools(tool_rbin, case / "learn-state")
        _make_substitute_playwright_cli(tool_rbin, case / "pw-state")

        # Substitute `open` and `gh` for `wizard` execution
        open_log = case / "opened-urls.log"
        open_shim = tool_rbin / "open"
        open_shim.write_text(
            f"#!{sys.executable}\n"
            "import pathlib, sys\n"
            f"pathlib.Path({str(open_log)!r}).open('a', encoding='utf-8').write(sys.argv[1] + '\\n')\n",
            encoding="utf-8",
        )
        open_shim.chmod(0o755)

        gh_secrets_file = case / "gh-secrets.json"
        gh_shim = tool_rbin / "gh"
        gh_shim.write_text(
            f"#!{sys.executable}\n"
            "import json, os, pathlib, sys\n"
            f"store = pathlib.Path({str(gh_secrets_file)!r})\n"
            "args = sys.argv[1:]\n"
            "if os.environ.get('WIZARD_GH_UNAUTH') == '1':\n"
            "    raise SystemExit(4)\n"
            "if args[:2] == ['auth', 'status']:\n"
            "    raise SystemExit(0)\n"
            "data = json.loads(store.read_text(encoding='utf-8')) if store.is_file() else {'secrets': {}, 'vars': {}}\n"
            "if args[:2] == ['secret', 'set']:\n"
            "    data['secrets'][args[2]] = sys.stdin.read()\n"
            "    store.write_text(json.dumps(data), encoding='utf-8')\n"
            "    raise SystemExit(0)\n"
            "if args[:2] == ['variable', 'set']:\n"
            "    data['vars'][args[2]] = args[args.index('--body') + 1]\n"
            "    store.write_text(json.dumps(data), encoding='utf-8')\n"
            "    raise SystemExit(0)\n"
            "raise SystemExit(93)\n",
            encoding="utf-8",
        )
        gh_shim.chmod(0o755)

        old_path = os.environ.get("PATH", "")
        try:
            # 1. `microsoft-docs` & `microsoft-code-reference`
            proj = case / "proj"
            proj.mkdir()
            os.environ["PATH"] = str(empty_rbin)
            empty_env = self._isolated_env(case / "empty-home", empty_rbin)

            # Refusals when MCP and `mslearn` CLI are both unavailable (never auto-installs!)
            for sname, sdir in (("microsoft-docs", docs_dir), ("microsoft-code-reference", cref_dir)):
                with self.assertRaisesRegex(tool_mod.ToolSkillClientError, "missing-prerequisite:mcp:microsoft-learn-mcp"):
                    tool_mod.run_microsoft_learn_workflow(
                        skill_dir=sdir,
                        skill_name=sname,
                        mode="mcp-lookup",
                        query="Azure Functions timeout",
                        mcp_driver=None,
                        project_dir=proj,
                        env=empty_env,
                    )
                with self.assertRaisesRegex(tool_mod.ToolSkillClientError, "missing-prerequisite:tool:mslearn"):
                    tool_mod.run_microsoft_learn_workflow(
                        skill_dir=sdir,
                        skill_name=sname,
                        mode="cli-fallback",
                        query="Azure Functions timeout",
                        project_dir=proj,
                        env=empty_env,
                    )

            os.environ["PATH"] = str(tool_rbin)
            tool_env = self._isolated_env(case / "tool-home", tool_rbin)
            for sname, sdir in (("microsoft-docs", docs_dir), ("microsoft-code-reference", cref_dir)):
                mcp_res = tool_mod.run_microsoft_learn_workflow(
                    skill_dir=sdir,
                    skill_name=sname,
                    mode="mcp-lookup",
                    query="BlobClient UploadAsync Azure.Storage.Blobs",
                    language="csharp",
                    mcp_driver=mcp_learn,
                    project_dir=proj,
                    env=tool_env,
                )
                self.assertEqual(mcp_res["transport"], "mcp")
                self.assertIn("fetched_page", mcp_res)
                if sname == "microsoft-code-reference":
                    self.assertEqual(mcp_res["code_samples"][0]["language"], "csharp")
                self._record_mode(sname, "mcp-lookup")

                cli_res = tool_mod.run_microsoft_learn_workflow(
                    skill_dir=sdir,
                    skill_name=sname,
                    mode="cli-fallback",
                    query="Azure Functions Python v2",
                    language="python",
                    project_dir=proj,
                    env=tool_env,
                )
                self.assertEqual(cli_res["transport"], "mslearn-cli")
                self.assertIn("# Overview", cli_res["fetched_markdown"])
                if sname == "microsoft-code-reference":
                    self.assertEqual(cli_res["code_samples"][0]["language"], "python")
                self._record_mode(sname, "cli-fallback")

            # 2. `playwright-cli` (`browser-automation` + `named-sessions` + missing tool & permission refusals)
            pw_proj = case / "pw-proj"
            pw_proj.mkdir()
            os.environ["PATH"] = str(empty_rbin)
            with self.assertRaisesRegex(tool_mod.ToolSkillClientError, "missing-prerequisite:tool:playwright-cli"):
                tool_mod.run_playwright_cli_workflow(
                    skill_dir=pw_dir,
                    mode="browser-automation",
                    url="https://app.example.invalid",
                    project_dir=pw_proj,
                    env=empty_env,
                )

            os.environ["PATH"] = str(tool_rbin)
            with self.assertRaisesRegex(tool_mod.ToolSkillClientError, "missing-permission:browser-interaction-denied"):
                tool_mod.run_playwright_cli_workflow(
                    skill_dir=pw_dir,
                    mode="browser-automation",
                    url="https://app.example.invalid",
                    project_dir=pw_proj,
                    env=tool_env,
                    allow_interaction=False,
                )

            auto_res = tool_mod.run_playwright_cli_workflow(
                skill_dir=pw_dir,
                mode="browser-automation",
                url="https://app.example.invalid",
                project_dir=pw_proj,
                env=tool_env,
            )
            self.assertIn("session: default", auto_res["snapshot"])
            self._record_mode("playwright-cli", "browser-automation")

            sess_res = tool_mod.run_playwright_cli_workflow(
                skill_dir=pw_dir,
                mode="named-sessions",
                url="https://app.example.invalid",
                project_dir=pw_proj,
                env=tool_env,
                session_names=("auth-flow", "anon-flow"),
            )
            self.assertEqual(sess_res["sessions_listed"], ["anon-flow", "auth-flow"])
            self.assertEqual(
                sess_res["session_cookies"],
                {"auth-flow": "tok-auth-flow", "anon-flow": "tok-anon-flow"},
            )
            self._record_mode("playwright-cli", "named-sessions")

            # Removing a packaged `playwright-cli` reference guide fails closed!
            mock_ref = pw_dir / "references/request-mocking.md"
            saved_mock = mock_ref.read_bytes()
            mock_ref.unlink()
            try:
                with self.assertRaisesRegex(tool_mod.ToolSkillClientError, "missing-packaged-resource:playwright-cli/references/request-mocking.md"):
                    tool_mod.run_playwright_cli_workflow(
                        skill_dir=pw_dir,
                        mode="browser-automation",
                        url="https://app.example.invalid",
                        project_dir=pw_proj,
                        env=tool_env,
                    )
            finally:
                mock_ref.write_bytes(saved_mock)

            # 3. `wizard` (`interactive-bash-wizard`: stage confirmation stop, `.env` 0600 upsert, `gh` secret/var + unauth fallback)
            wiz_proj = case / "wiz-proj"
            (wiz_proj / ".github/workflows").mkdir(parents=True)
            (wiz_proj / ".env.example").write_text("SERVICE_ENDPOINT=\nSERVICE_API_KEY=\n", encoding="utf-8")
            (wiz_proj / ".github/workflows/deploy.yml").write_text(
                "env:\n  ENDPOINT: ${{ vars.SERVICE_ENDPOINT }}\n  KEY: ${{ secrets.SERVICE_API_KEY }}\n",
                encoding="utf-8",
            )

            wiz_wait = tool_mod.run_wizard_workflow(
                skill_dir=wiz_dir,
                project_dir=wiz_proj,
                env=tool_env,
                confirm_stages=False,
                execute_script=False,
            )
            self.assertEqual(wiz_wait["status"], "awaiting-stage-confirmation")

            wiz_env = self._isolated_env(
                case / "wiz-home",
                tool_rbin,
                {"ENV_FILE": str(wiz_proj / ".env")},
            )
            wiz_ok = tool_mod.run_wizard_workflow(
                skill_dir=wiz_dir,
                project_dir=wiz_proj,
                env=wiz_env,
                confirm_stages=True,
                execute_script=True,
                user_inputs=("", "https://api.example.invalid", "y", "sec_live_12345"),
            )
            self.assertEqual(wiz_ok["env_mode"], 0o600)
            self.assertIn("SERVICE_ENDPOINT='https://api.example.invalid'", wiz_ok["env_written"])
            self.assertIn("SERVICE_API_KEY='sec_live_12345'", wiz_ok["env_written"])
            stored_gh = json.loads(gh_secrets_file.read_text(encoding="utf-8"))
            self.assertEqual(stored_gh["secrets"]["SERVICE_API_KEY"], "sec_live_12345")
            self.assertEqual(stored_gh["vars"]["SERVICE_ENDPOINT"], "https://api.example.invalid")
            self.assertIn("https://portal.example.invalid/settings", open_log.read_text(encoding="utf-8"))

            # Also verify graceful `SKIPPED` summary when `gh` is unauthenticated!
            unauth_wiz_env = self._isolated_env(
                case / "wiz-unauth-home",
                tool_rbin,
                {"ENV_FILE": str(wiz_proj / ".env.unauth"), "WIZARD_GH_UNAUTH": "1"},
            )
            wiz_unauth = tool_mod.run_wizard_workflow(
                skill_dir=wiz_dir,
                project_dir=wiz_proj,
                env=unauth_wiz_env,
                confirm_stages=True,
                execute_script=True,
                user_inputs=("", "https://api2.example.invalid", "y", "sec_fallback_99"),
            )
            self.assertIn("skipped GitHub secret SERVICE_API_KEY", wiz_unauth["stdout"])
            self._record_mode("wizard", "interactive-bash-wizard")
        finally:
            os.environ["PATH"] = old_path

    def test_05_model_roster_scorecard_and_routing_installed_alone_cover_every_mode_and_refusal(self) -> None:
        case = self._case_dir("model-family")
        # Install each of the 3 model-family Skills ALONE in separate client homes via `skills@1.10.1`!
        _, roster_dir = self._install_single_skill_ephemeral(case / "roster-ws", "model-roster")
        _, card_dir = self._install_single_skill_ephemeral(case / "card-ws", "model-scorecard")
        _, routing_dir = self._install_single_skill_ephemeral(case / "routing-ws", "model-routing")

        # Shared disposable harness fixture with recorded `copilot-cli` and `sdk` RPC responses (zero live calls).
        capture = scorecard_test_mod.InventoryCommand()
        capture.setUp()
        self.addCleanup(capture.doCleanups)
        for hname in ("copilot-cli", "sdk"):
            capture.responses[hname]["models"] = [
                capture.model("alpha-1", supportedReasoningEfforts=["high"]),
                capture.model("beta-2", supportedReasoningEfforts=["high"]),
                capture.model("gamma-3", supportedReasoningEfforts=["low"]),
            ]

        # ------------------------------------------------------------------
        # A. `model-roster` installed alone (`audit` + `repair` + auth/prereq refusals)
        # ------------------------------------------------------------------
        roster_src = case / "roster-source"
        subprocess.run(["git", "init", "-q", str(roster_src)], check=True)
        py_proj = roster_src / "git-loopy/python"
        (py_proj / ".venv/bin").mkdir(parents=True)
        (py_proj / ".venv/bin/python").symlink_to(sys.executable)
        (py_proj / "pyproject.toml").write_text("[project]\nname = 'fixture'\nversion = '0.0.0'\n", encoding="utf-8")
        pkg = py_proj / "git_loopy"
        pkg.mkdir()
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        (pkg / "static_route.py").write_text(
            "from types import SimpleNamespace\n"
            "class HarnessModel:\n"
            "    @classmethod\n"
            "    def from_model_info(cls, info):\n"
            "        policy = getattr(info, 'policy', None)\n"
            "        efforts = getattr(info, 'supported_reasoning_efforts', None)\n"
            "        billing = getattr(info, 'billing', None)\n"
            "        prices = getattr(billing, 'token_prices', None) if billing else None\n"
            "        long = getattr(prices, 'long_context', None) if prices is not None else None\n"
            "        return SimpleNamespace(\n"
            "            model=str(info.id), eligible=getattr(policy, 'state', None) != 'disabled',\n"
            "            effort_configurable=efforts is not None, efforts=frozenset(efforts or ()),\n"
            "            context_tiers=frozenset(['default', 'long_context'] if long is not None else ['default']))\n",
            encoding="utf-8",
        )
        (capture.root / "copilot/client.py").write_text(
            "from types import SimpleNamespace\n"
            "def convert(value):\n"
            "    if isinstance(value, dict):\n"
            "        names = {'supportedReasoningEfforts': 'supported_reasoning_efforts',\n"
            "                 'tokenPrices': 'token_prices', 'longContext': 'long_context'}\n"
            "        return SimpleNamespace(**{names.get(k, k): convert(v) for k, v in value.items()})\n"
            "    return value\n"
            "class ModelInfo:\n"
            "    from_dict = staticmethod(convert)\n",
            encoding="utf-8",
        )
        roster_fixture = roster_src / "git-loopy/conformance/model-roster.json"
        roster_fixture.parent.mkdir(parents=True)
        baseline_roster = {
            "schema_version": 5,
            "contract_version": "1.18",
            "cli_version": "4.5.5",  # deliberate pin drift -> repaired to 4.5.6!
            "roster": {"alpha-1": ["high"], "beta-2": ["high"], "gamma-3": ["low"]},
            "context_tiers": {
                "alpha-1": ["default", "long_context"],
                "beta-2": ["default", "long_context"],
                "gamma-3": ["default", "long_context"],
            },
        }
        roster_fixture.write_text(json.dumps(baseline_roster, sort_keys=True), encoding="utf-8")
        roster_adr = roster_src / "docs/adr/0019-roster-derived-from-the-pinned-harness.md"
        roster_adr.parent.mkdir(parents=True)
        roster_adr.write_text(
            "# Roster provenance\n\n## Upgrade record: SDK 1.2.2\n\n"
            'Captured CLI `4.5.5` from authenticated `models.list`.\n',
            encoding="utf-8",
        )
        (pkg / "config.py").write_text(
            'REASONING_EFFORT_ORDER = ("none", "minimal", "low", "medium", "high", "xhigh", "max")\n'
            'MODEL_ROSTER_CLI_VERSION = "4.5.5"\n'
            f'MODEL_REASONING_EFFORTS = { {k: frozenset(v) for k, v in baseline_roster["roster"].items()}!r}\n'
            f'MODEL_CONTEXT_TIERS = { {k: frozenset(v) for k, v in baseline_roster["context_tiers"].items()}!r}\n',
            encoding="utf-8",
        )
        (roster_src / "git-loopy/config.toml").write_text('context_tier = "default"\n', encoding="utf-8")

        capture.fixture.write_text(json.dumps(capture.responses), encoding="utf-8")
        roster_env = {
            **capture.env,
            "PYTHONDONTWRITEBYTECODE": "1",
            "GIT_CEILING_DIRECTORIES": str(self.scratch),
        }

        # Missing `--source` prerequisite refuses before capture
        bad_src = subprocess.run(
            [sys.executable, "-B", str(roster_dir / "scripts/audit.py"), "audit", "--source", str(case / "nonexistent")],
            cwd=str(case),
            env=roster_env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(bad_src.returncode, 2)

        # `audit` mode detects drift without mutating files
        before_bytes = roster_fixture.read_bytes()
        audit_proc = subprocess.run(
            [sys.executable, "-B", str(roster_dir / "scripts/audit.py"), "audit", "--source", str(roster_src)],
            cwd=str(case),
            env=roster_env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(json.loads(audit_proc.stdout)["status"], "drift")
        self.assertEqual(roster_fixture.read_bytes(), before_bytes)
        self._record_mode("model-roster", "audit")

        # `repair` mode previews then applies with `--apply`, and second check is clean
        repair_proc = subprocess.run(
            [sys.executable, "-B", str(roster_dir / "scripts/audit.py"), "repair", "--source", str(roster_src), "--apply"],
            cwd=str(case),
            env=roster_env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(json.loads(repair_proc.stdout)["status"], "repaired")
        verify_clean = subprocess.run(
            [sys.executable, "-B", str(roster_dir / "scripts/audit.py"), "audit", "--source", str(roster_src)],
            cwd=str(case),
            env=roster_env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(json.loads(verify_clean.stdout)["status"], "clean")
        self._record_mode("model-roster", "repair")

        # ------------------------------------------------------------------
        # B. `model-scorecard` installed alone (`report-only` + `refresh`)
        # ------------------------------------------------------------------
        skills_catalog = case / "catalog"
        subprocess.run(["git", "init", "-q", str(skills_catalog)], check=True)
        shutil.copytree(REPO_ROOT / "skills/model-scorecard", skills_catalog / "skills/model-scorecard")
        shutil.copytree(REPO_ROOT / "skills/model-roster", skills_catalog / "skills/model-roster")
        plan_skill = skills_catalog / "skills/plan/SKILL.md"
        plan_skill.parent.mkdir(parents=True)
        plan_skill.write_text("---\nname: plan\ndescription: Plan work.\n---\n", encoding="utf-8")
        base_profiles = json.loads((REPO_ROOT / "skills/model-scorecard/profiles.json").read_text(encoding="utf-8"))
        test_profiles = {
            **base_profiles,
            "skills": {
                "plan": "git-loopy:planning",
                "model-scorecard": "git-loopy:chore",
                "model-roster": "git-loopy:chore",
            },
        }
        (skills_catalog / "skills/model-scorecard/profiles.json").write_text(
            json.dumps(test_profiles), encoding="utf-8"
        )

        recorded_dir = case / "recorded-scorecard"
        recorded_dir.mkdir(mode=0o700)
        models_spec = scorecard_test_mod.listing(
            ("alpha-1", ["high"], "enabled"),
            ("beta-2", ["high"], "enabled"),
            ("gamma-3", ["low"], "enabled"),
        )
        lb_data = {
            "models": [
                scorecard_test_mod.row("Alpha 1 (high)", 53),
                scorecard_test_mod.row("Beta 2 (high)", 51, creator="Vendor B"),
                scorecard_test_mod.row("Gamma 3 (low)", 35, creator="Vendor C"),
                scorecard_test_mod.row("Delta 4 (high)", 40),
                scorecard_test_mod.row("Epsilon 5 (high)", 41),
            ],
            "page": "https://example.invalid/leaderboard",
            "captured_at": "fixture",
            "verification": {"current_models": 5, "rows_matched": 5, "conflicts": 0},
            "browser": {
                "source": "browser",
                "status": "completed",
                "page": "https://example.invalid/leaderboard",
                "captured_at": "2026-12-15T12:00:00+00:00",
                "rows": [
                    {"name": name, "cells": [ii, "$0.50", "100", "5.00", "10.00"]}
                    for name, ii in (
                        ("Alpha 1 (high)", "53"),
                        ("Beta 2 (high)", "51"),
                        ("Gamma 3 (low)", "35"),
                        ("Delta 4 (high)", "40"),
                        ("Epsilon 5 (high)", "41"),
                    )
                ],
            },
        }
        (recorded_dir / "leaderboard.json").write_text(json.dumps(lb_data), encoding="utf-8")
        (recorded_dir / "models-copilot.json").write_text(
            json.dumps(scorecard_test_mod.observation("copilot-cli", models_spec)), encoding="utf-8"
        )
        (recorded_dir / "models-git-loopy.json").write_text(
            json.dumps(scorecard_test_mod.observation("sdk", models_spec)), encoding="utf-8"
        )
        (recorded_dir / "working-sets.json").write_text(json.dumps({"roles": {}}), encoding="utf-8")
        role_constraints = {
            "schema_version": 1,
            "source": "Recorded fixture role constraints",
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "roles": {
                role: {
                    "allowed": [
                        {"model": m["id"], "effort": eff, "context": tier}
                        for m in models_spec["models"]
                        for eff in m["efforts"]
                        for tier in ("default", "long_context")
                    ]
                }
                for role in test_profiles["roles"]
            },
        }
        (recorded_dir / "role-constraints.json").write_text(json.dumps(role_constraints), encoding="utf-8")

        cop_home = case / "copilot-home"
        cop_home.mkdir(mode=0o700)
        (cop_home / "settings.json").write_text(
            json.dumps(
                {
                    "model": "alpha-1",
                    "subagents": {
                        "agents": {
                            "explore": {
                                "model": "alpha-1",
                                "effortLevel": "high",
                                "contextTier": "default",
                                "modelPolicy": "required",
                            }
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        card_env = {
            **roster_env,
            "COPILOT_HOME": str(cop_home),
            "TMPDIR": str(case),
        }

        # Reject `--main-model auto`
        bad_main = subprocess.run(
            [
                "bash",
                str(card_dir / "scripts/build.sh"),
                "report-only",
                "--git-loopy",
                str(roster_src),
                "--skills-repo",
                str(skills_catalog),
                "--main-model",
                "auto",
                "--run-dir",
                str(recorded_dir),
            ],
            cwd=str(case),
            env=card_env,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(bad_main.returncode, 0)

        plan_before = plan_skill.read_bytes()
        preview_out = case / "scorecard-preview-out"
        rep_only = subprocess.run(
            [
                "bash",
                str(card_dir / "scripts/build.sh"),
                "report-only",
                "--git-loopy",
                str(roster_src),
                "--skills-repo",
                str(skills_catalog),
                "--main-model",
                "alpha-1",
                "--run-dir",
                str(recorded_dir),
                "--output-dir",
                str(preview_out),
            ],
            cwd=str(case),
            env=card_env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(rep_only.returncode, 0, rep_only.stdout + rep_only.stderr)
        self.assertIn("report-only", rep_only.stdout)
        self.assertEqual(plan_skill.read_bytes(), plan_before, "report-only must not touch catalog skills")
        self._record_mode("model-scorecard", "report-only")

        refresh_out = case / "scorecard-refresh-out"
        ref_card = subprocess.run(
            [
                "bash",
                str(card_dir / "scripts/build.sh"),
                "--git-loopy",
                str(roster_src),
                "--skills-repo",
                str(skills_catalog),
                "--main-model",
                "alpha-1",
                "--run-dir",
                str(recorded_dir),
                "--output-dir",
                str(refresh_out),
            ],
            cwd=str(case),
            env=card_env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(ref_card.returncode, 0, ref_card.stdout + ref_card.stderr)
        self.assertIn("runtime settings and active sessions unchanged", ref_card.stdout)
        self.assertIn("model: alpha-1", plan_skill.read_text(encoding="utf-8"))
        self._record_mode("model-scorecard", "refresh")

        # ------------------------------------------------------------------
        # C. `model-routing` installed alone (`setup`, `research-only`, `blind`,
        #    `runtime-only`, `apply`, `default-route`, `refresh`)
        # ------------------------------------------------------------------
        # Prepare substitute HTTPS reviewer transport via `sitecustomize.py` in a dedicated dir
        https_shim_dir = case / "https-shim"
        https_shim_dir.mkdir()
        reviewer_resp = https_shim_dir / "reviewer-response.json"
        reviewer_calls = https_shim_dir / "reviewer-calls.jsonl"
        reviewer_resp.write_text(
            json.dumps(
                {
                    "mode": "setup",
                    "status": 200,
                    "body": {
                        "model": "Microsoft-Decision-1.1",
                        "answers": {
                            "team": {
                                "choice": "billing",
                                "probabilities": {"billing": 0.9, "shipping": 0.1},
                            }
                        },
                    },
                }
            ),
            encoding="utf-8",
        )
        # Only intercept `http.client.HTTPSConnection` when `ROUTING_HTTPS_MODE` is set!
        (https_shim_dir / "sitecustomize.py").write_text(
            "import http.client, json, os\n"
            "from pathlib import Path\n"
            "if os.environ.get('ROUTING_HTTPS_MODE') == '1':\n"
            "    shim = Path(os.environ['ROUTING_HTTPS_SHIM'])\n"
            "    class FakeHTTPS:\n"
            "        def __init__(self, host, timeout=30):\n"
            "            self.host = host\n"
            "        def request(self, method, path, body, headers):\n"
            "            self.body = json.loads(body)\n"
            "            with (shim / 'reviewer-calls.jsonl').open('a', encoding='utf-8') as f:\n"
            "                f.write(json.dumps({'host': self.host, 'path': path}) + '\\n')\n"
            "        def getresponse(self):\n"
            "            cfg = json.loads((shim / 'reviewer-response.json').read_text(encoding='utf-8'))\n"
            "            if cfg.get('mode') == 'review':\n"
            "                ans = {}\n"
            "                for k, q in self.body['questions'].items():\n"
            "                    opts = list(q['criteria'].keys())\n"
            "                    pick = opts[0]\n"
            "                    ans[k] = {'choice': pick, 'probabilities': {o: (1.0 if o == pick else 0.0) for o in opts}}\n"
            "                payload = {'model': 'Microsoft-Decision-1.1', 'answers': ans}\n"
            "            else:\n"
            "                payload = cfg['body']\n"
            "            return type('Resp', (), {'status': cfg['status'], 'read': lambda self, n=None: json.dumps(payload).encode()})()\n"
            "        def close(self):\n"
            "            pass\n"
            "    http.client.HTTPSConnection = FakeHTTPS\n",
            encoding="utf-8",
        )

        settings_cli_shim = case / "settings-cli-shim"
        settings_cli_shim.write_text(
            f"#!{sys.executable}\n"
            "import json, os, pathlib, sys\n"
            "if '--version' in sys.argv:\n"
            "    print('Copilot CLI 1.2.3')\n"
            "    raise SystemExit(0)\n"
            "if 'config' in sys.argv and 'subagents.agents' in sys.argv:\n"
            "    cop = pathlib.Path(os.environ['COPILOT_HOME']) / 'settings.json'\n"
            "    data = json.loads(cop.read_text(encoding='utf-8')) if cop.is_file() else {}\n"
            "    print(json.dumps(data.get('subagents', {}).get('agents', {})))\n"
            "    raise SystemExit(0)\n"
            "raise SystemExit(1)\n",
            encoding="utf-8",
        )
        settings_cli_shim.chmod(0o755)

        xdg_cfg = case / "private-xdg"
        xdg_cfg.mkdir(mode=0o700)
        routing_env = {
            **card_env,
            "HOME": str(xdg_cfg),
            "XDG_CONFIG_HOME": str(xdg_cfg),
            "PYTHONPATH": f"{https_shim_dir}{os.pathsep}{capture.root}",
            "ROUTING_HTTPS_SHIM": str(https_shim_dir),
            "ROUTING_HTTPS_MODE": "1",
            "FIXTURE_SETTINGS_CLI": str(settings_cli_shim),
        }

        # 1) `setup` mode via interactive PTY against substitute HTTPS (status fails before setup, passes after!)
        st_before = subprocess.run(
            [sys.executable, "-B", str(routing_dir / "scripts/reviewer.py"), "status"],
            cwd=str(case),
            env=routing_env,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(st_before.returncode, 0)

        master, slave = pty.openpty()
        proc = subprocess.Popen(
            [sys.executable, "-B", str(routing_dir / "scripts/reviewer.py"), "setup"],
            cwd=str(case),
            env=routing_env,
            stdin=slave,
            stdout=slave,
            stderr=slave,
        )
        os.close(slave)
        buf = b""
        deadline = time.monotonic() + 10
        try:
            for prompt_marker, reply in (
                (b"Resource endpoint:", b"https://fixture.services.ai.azure.com/\n"),
                (b"Deployment name:", b"fixture-deploy\n"),
                (b"API key:", b"synthetic-key-1074\n"),
                (b"[y/N]", b"yes\n"),
            ):
                while prompt_marker not in buf:
                    if time.monotonic() > deadline:
                        self.fail(f"PTY timeout waiting for {prompt_marker!r}: {buf!r}")
                    if select.select([master], [], [], 0.1)[0]:
                        buf += os.read(master, 65536)
                os.write(master, reply)
            proc.wait(timeout=5)
        finally:
            os.close(master)
        self.assertEqual(proc.returncode, 0)
        st_after = subprocess.run(
            [sys.executable, "-B", str(routing_dir / "scripts/reviewer.py"), "status"],
            cwd=str(case),
            env=routing_env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(st_after.returncode, 0)
        self._record_mode("model-routing", "setup")

        # Copy actual `git-loopy/python/git_loopy` + `git-loopy/config.toml` + `docs/adr` + `profiles`
        # into a disposable source repo so `apply.py` and `route.py` run real readers and session boundaries!
        real_src = case / "real-loopy-src"
        subprocess.run(["git", "init", "-q", str(real_src)], check=True)
        shutil.copytree(
            REPO_ROOT / "git-loopy/python/git_loopy",
            real_src / "git-loopy/python/git_loopy",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        venv_py = REPO_ROOT / "git-loopy/python/.venv/bin/python"
        self.assertTrue(venv_py.is_file(), f"missing prepared worktree venv python: {venv_py}")
        (real_src / "git-loopy/python/.venv/bin").mkdir(parents=True)
        (real_src / "git-loopy/python/.venv/bin/python").symlink_to(venv_py)
        shutil.copy2(REPO_ROOT / "git-loopy/python/pyproject.toml", real_src / "git-loopy/python/pyproject.toml")
        shutil.copy2(REPO_ROOT / "git-loopy/config.toml", real_src / "git-loopy/config.toml")
        shutil.copytree(REPO_ROOT / "docs/adr", real_src / "docs/adr")
        shutil.copytree(REPO_ROOT / "profiles", real_src / "profiles")
        shutil.copy2(roster_fixture, real_src / "git-loopy/conformance/model-roster.json") if (real_src / "git-loopy/conformance").is_dir() else None
        (real_src / "git-loopy/conformance").mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / "git-loopy/conformance/model-roster.json", real_src / "git-loopy/conformance/model-roster.json")

        # Set up matching models (`gpt-6.1-sol` + `claude-opus-5.5`) in recorded harnesses
        builtin_names = sorted(decisions_test_mod.guard.BUILTINS)
        builtin_flags: list[str] = []
        for hname, bin_path in (("copilot-cli", capture.cli), ("sdk", capture.pinned)):
            capture.responses[hname]["models"] = [
                capture.model("gpt-6.1-sol", supportedReasoningEfforts=["none", "low", "medium", "high", "xhigh", "max"]),
                capture.model("claude-opus-5.5", supportedReasoningEfforts=["none", "low", "medium", "high", "xhigh", "max"]),
            ]
            bfile = case / f"{hname}-builtins.json"
            bfile.write_text(
                json.dumps(
                    {
                        "harness": hname,
                        "cli_version": capture.responses[hname]["version"],
                        "cli_sha256": hashlib.sha256(bin_path.read_bytes()).hexdigest(),
                        "source": "Recorded shipped built-ins",
                        "names": builtin_names,
                    }
                ),
                encoding="utf-8",
            )
            builtin_flags.extend(["--builtin-agents", str(bfile)])

        cap_res = capture.run_inventory("--require-builtin-agents", *builtin_flags)
        self.assertEqual(cap_res.returncode, 0, cap_res.stderr)
        observations = json.loads(capture.output.read_text(encoding="utf-8"))["observations"]

        now_iso = datetime.now(timezone.utc).isoformat()
        src_hashes = {
            str(p.relative_to(real_src)): hashlib.sha256(p.read_bytes()).hexdigest()
            for base in (real_src / "git-loopy/python/git_loopy", real_src / "docs/adr", real_src / "profiles")
            for p in base.rglob("*")
            if p.is_file()
        }
        src_hashes["git-loopy/config.toml"] = hashlib.sha256(
            (real_src / "git-loopy/config.toml").read_bytes()
        ).hexdigest()

        # Configure initial Copilot settings and global git-loopy config for readback verification
        (cop_home / "settings.json").write_text(
            json.dumps(
                {
                    "model": "gpt-6.1-sol",
                    "autoUpdate": False,
                    "subagents": {
                        "agents": {
                            name: {
                                "model": "claude-opus-5.5" if name == "code-review" else "gpt-6.1-sol",
                                "effortLevel": "medium",
                                "contextTier": "default",
                                "modelPolicy": "required",
                            }
                            for name in builtin_names
                        }
                    },
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        global_toml = xdg_cfg / "git-loopy/config.toml"
        global_toml.parent.mkdir(parents=True, exist_ok=True)
        global_toml.write_text(
            'route_policy = "static"\ncontext_tier = "default"\nmodel = "gpt-6.1-sol"\nreasoning_effort = "high"\n'
            + "".join(
                f'\n[routing.{r}]\nmodel = "{"claude-opus-5.5" if r == "review" else "gpt-6.1-sol"}"\neffort = "medium"\n'
                for r in sorted(decisions_test_mod.guard.TASK_TYPES)
            ),
            encoding="utf-8",
        )

        # Build valid recorded research input for `research.py` / `apply.py` / `route.py`
        base_manifest = decisions_test_mod.manifest()
        base_manifest.pop("inventory")
        for s_entry in base_manifest["sources"].values():
            s_entry["accessed_at"] = now_iso
            s_entry["snapshot_date"] = None
        meas_template = {
            "effort": "high",
            "workload": "synthetic repair",
            "metric": "success",
            "value": 0.82,
            "unit": "fraction",
            "sample_count": 20,
            "confidence_interval": None,
            "harness": "synthetic-harness",
            "evaluator": "synthetic-evaluator",
            "estimated": False,
            "url": "https://example.com/eval",
            "excerpt": "Recorded benchmark.",
        }
        base_manifest["evidence"] = {
            "sol-a": {
                "model": "gpt-6.1-sol",
                "source": "aa",
                "kind": "evaluation",
                "lineage": "exp-sol-a",
                "finding": "Measured repair accuracy.",
                "public_summary": "Harness A, high effort, repair workload: 16 of 20 completed.",
                "measurement": {**meas_template, "variant": "gpt-6.1-sol"},
            },
            "sol-b": {
                "model": "gpt-6.1-sol",
                "source": "benchlm",
                "kind": "evaluation",
                "lineage": "exp-sol-b",
                "finding": "Independent terminal benchmark.",
                "public_summary": "Harness B, high effort, repair workload: 17 of 20 completed.",
                "measurement": {**meas_template, "variant": "gpt-6.1-sol"},
            },
            "opus-a": {
                "model": "claude-opus-5.5",
                "source": "aa",
                "kind": "evaluation",
                "lineage": "exp-opus-a",
                "finding": "Measured review precision.",
                "public_summary": "Harness A, high effort, review workload: 18 of 20 completed.",
                "measurement": {**meas_template, "variant": "claude-opus-5.5"},
            },
            "opus-b": {
                "model": "claude-opus-5.5",
                "source": "benchlm",
                "kind": "evaluation",
                "lineage": "exp-opus-b",
                "finding": "Independent review benchmark.",
                "public_summary": "Harness B, high effort, review workload: 17 of 20 completed.",
                "measurement": {**meas_template, "variant": "claude-opus-5.5"},
            },
        }
        base_manifest["profiles"] = {
            "impl": {
                "model": "gpt-6.1-sol",
                "effort": "high",
                "context": "default",
                "evidence": ["sol-a", "sol-b"],
                "rationale": "Consistent repair performance.",
                "confidence": "medium",
                "review_task": "Execute bounded coding tasks and report verification.",
            },
            "rev": {
                "model": "claude-opus-5.5",
                "effort": "high",
                "context": "default",
                "evidence": ["opus-a", "opus-b"],
                "rationale": "Vendor-independent code review.",
                "confidence": "medium",
                "review_task": "Audit code changes independently for defects.",
            },
        }
        base_manifest["copilot"] = {
            r: ("rev" if r == "code-review" else "impl") for r in builtin_names
        }
        base_manifest["git_loopy"] = {
            r: ("rev" if r == "review" else "impl") for r in decisions_test_mod.guard.TASK_TYPES
        }
        constraints_map = {}
        current_map = {}
        for ns in ("copilot", "git_loopy"):
            for r, prof_key in base_manifest[ns].items():
                chosen_model = "claude-opus-5.5" if prof_key == "rev" else "gpt-6.1-sol"
                constraints_map[f"{ns}:{r}"] = {
                    "allowed": [{"model": chosen_model, "effort": "high", "context": "default"}],
                    "work": "Run commands" if r == "task" else ("Author tests" if r == "test" else "Role contract"),
                    "access": "Recorded role access",
                    "escalation": "Below max escalation rung",
                    "context": "Default tier",
                    "need_tokens": 5000,
                    "context_usage": "Fits comfortably in default tier",
                    "diversity": None,
                    "diversity_notes": "Vendor separation satisfied",
                }
                current_map[f"{ns}:{r}"] = {
                    "model": chosen_model,
                    "effort": "medium",
                    "context": "default",
                    "source": "Effective settings",
                    "observed_at": now_iso,
                }
        base_manifest.update(
            {
                "routing_version": 1,
                "observations": observations,
                "target_scope": "runtime-only",
                "review": {"status": "not-requested"},
                "runtime": {
                    "observed_at": now_iso,
                    "source_files": src_hashes,
                    "context_mode": "run-wide",
                    "static_recipe": {
                        "observed_at": now_iso,
                        "source": "Recorded config.py and ADR constraints",
                        "source_files": {
                            p: d for p, d in src_hashes.items() if p.endswith("/config.py") or p.startswith("docs/adr/")
                        },
                        "reserved_efforts": ["max"],
                        "excluded_models": {r: (["gpt-5.6-sol"] if r == "review" else []) for r in base_manifest["git_loopy"]},
                        "distinct_vendors": [["review", r] for r in base_manifest["git_loopy"] if r != "review"],
                    },
                    "notes": "Recorded runtime contract.",
                },
                "model_families": {
                    "gpt-6.1-sol": {"family": "sol", "vendor": "openai", "source": "Recorded vendor"},
                    "claude-opus-5.5": {"family": "opus", "vendor": "anthropic", "source": "Recorded vendor"},
                },
                "actors": {},
                "constraints": constraints_map,
                "current": current_map,
                "findings": {
                    "conflicts": "None.",
                    "uncertainty": "Synthetic fixture.",
                    "review_disposition": "Not requested.",
                },
            }
        )

        # 2) `research-only` mode (writes private decision, touches zero managed targets)
        res_input = xdg_cfg / "research-input.json"
        res_input.write_text(json.dumps(base_manifest), encoding="utf-8")
        res_run = xdg_cfg / "run-research-only"
        ro_proc = subprocess.run(
            [
                sys.executable,
                "-B",
                str(routing_dir / "scripts/research.py"),
                "research-only",
                "--input",
                str(res_input),
                "--run-dir",
                str(res_run),
                "--source",
                str(real_src),
                "--skills-repo",
                str(skills_catalog),
            ],
            cwd=str(case),
            env=routing_env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(ro_proc.returncode, 0)
        self.assertEqual(json.loads((res_run / "decision.json").read_text(encoding="utf-8"))["status"], "research-complete")
        self._record_mode("model-routing", "research-only")

        # 3) `blind` mode (`research-only --blind` + `reconcile` against substitute HTTPS reviewer)
        reviewer_resp.write_text(json.dumps({"mode": "review", "status": 200}), encoding="utf-8")
        blind_run = xdg_cfg / "run-blind"
        blind_proc = subprocess.run(
            [
                sys.executable,
                "-B",
                str(routing_dir / "scripts/research.py"),
                "research-only",
                "--blind",
                "--input",
                str(res_input),
                "--run-dir",
                str(blind_run),
                "--source",
                str(real_src),
                "--skills-repo",
                str(skills_catalog),
            ],
            cwd=str(case),
            env=routing_env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(blind_proc.returncode, 0)
        reconcile_in = xdg_cfg / "reconcile.json"
        reconcile_in.write_text(
            json.dumps(
                {
                    "profiles": {
                        "impl": {"action": "retain", "evidence": ["sol-a", "sol-b"], "reason": "Original benchmarks hold."},
                        "rev": {"action": "retain", "evidence": ["opus-a", "opus-b"], "reason": "Original review benchmarks hold."},
                    }
                }
            ),
            encoding="utf-8",
        )
        rec_proc = subprocess.run(
            [
                sys.executable,
                "-B",
                str(routing_dir / "scripts/research.py"),
                "reconcile",
                "--input",
                str(reconcile_in),
                "--run-dir",
                str(blind_run),
            ],
            cwd=str(case),
            env=routing_env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(rec_proc.returncode, 0)
        self.assertTrue((blind_run / "decision.json").is_file())
        self.assertGreaterEqual(len(reviewer_calls.read_text(encoding="utf-8").splitlines()), 3)
        self._record_mode("model-routing", "blind")

        # 4) `apply` + `runtime-only`: pass the prepared worktree `.venv/bin/python` directly (preserving venv path!)
        runtime_py_shim = venv_py

        # Scope mismatch refusal (`full` requested against `runtime-only` decision)
        scope_mismatch = subprocess.run(
            [
                sys.executable,
                "-B",
                str(routing_dir / "scripts/apply.py"),
                str(res_run),
                "--scope",
                "full",
                "--skills-repo",
                str(skills_catalog),
                "--source",
                str(real_src),
                "--copilot-home",
                str(cop_home),
                "--config-home",
                str(xdg_cfg),
                "--runtime-python",
                str(runtime_py_shim),
            ],
            cwd=str(case),
            env=routing_env,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(scope_mismatch.returncode, 0)

        # Preview then `--write` apply for `runtime-only`!
        apply_preview = subprocess.run(
            [
                sys.executable,
                "-B",
                str(routing_dir / "scripts/apply.py"),
                str(res_run),
                "--scope",
                "runtime-only",
                "--source",
                str(real_src),
                "--copilot-home",
                str(cop_home),
                "--config-home",
                str(xdg_cfg),
                "--runtime-python",
                str(runtime_py_shim),
            ],
            cwd=str(case),
            env=routing_env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(apply_preview.returncode, 0, apply_preview.stdout + apply_preview.stderr)
        self.assertIn("planned", apply_preview.stdout)
        apply_write = subprocess.run(
            [
                sys.executable,
                "-B",
                str(routing_dir / "scripts/apply.py"),
                str(res_run),
                "--scope",
                "runtime-only",
                "--source",
                str(real_src),
                "--copilot-home",
                str(cop_home),
                "--config-home",
                str(xdg_cfg),
                "--runtime-python",
                str(runtime_py_shim),
                "--write",
            ],
            cwd=str(case),
            env=routing_env,
            capture_output=True,
            text=True,
        )
        assert apply_write.returncode == 0, apply_write.stdout + apply_write.stderr
        assert "applied" in apply_write.stdout
        self._record_mode("model-routing", "apply", "runtime-only")

        # 4b) `routing_version == 2` (`research-only` + `apply --write`): proves measured
        # run-wide default (`max` allowed independently of the 7 task routes) updates
        # top-level `model` and `reasoning_effort` in both Config scopes and verifies unlabeled session requests!
        v2_hashes = {
            str(p.relative_to(real_src)): hashlib.sha256(p.read_bytes()).hexdigest()
            for base in (real_src / "git-loopy/python/git_loopy", real_src / "docs/adr", real_src / "profiles")
            for p in base.rglob("*")
            if p.is_file()
        }
        v2_hashes["git-loopy/config.toml"] = hashlib.sha256(
            (real_src / "git-loopy/config.toml").read_bytes()
        ).hexdigest()
        v2_manifest = json.loads(json.dumps(base_manifest))
        v2_manifest["routing_version"] = 2
        v2_manifest["runtime"]["source_files"] = v2_hashes
        v2_manifest["runtime"]["static_recipe"]["source_files"] = {
            p: d for p, d in v2_hashes.items() if p.endswith("/config.py") or p.startswith("docs/adr/")
        }
        for k in v2_manifest["current"]:
            v2_manifest["current"][k]["effort"] = "high"
        recipe_toml = tomllib.loads((real_src / "git-loopy/config.toml").read_text(encoding="utf-8"))
        global_toml_data = tomllib.loads(global_toml.read_text(encoding="utf-8"))
        v2_manifest["current"]["run_default"] = {
            "observed_at": now_iso,
            "source": "Effective settings",
            "global": {
                "model": global_toml_data["model"],
                "effort": global_toml_data["reasoning_effort"],
                "context": global_toml_data["context_tier"],
            },
            "project": {
                "model": global_toml_data["model"],
                "effort": global_toml_data["reasoning_effort"],
                "context": global_toml_data["context_tier"],
            },
            "recipe": {
                "model": recipe_toml["model"],
                "effort": recipe_toml["reasoning_effort"],
                "context": recipe_toml["context_tier"],
            },
        }
        v2_manifest["evidence"]["opus-ii-max"] = {
            "model": "claude-opus-5.5",
            "source": "aa",
            "kind": "evaluation",
            "lineage": "exp-opus-ii",
            "finding": "Highest measured Intelligence Index at max effort.",
            "public_summary": "Artificial Analysis Intelligence Index at max effort: 58.5.",
            "measurement": {
                **meas_template,
                "variant": "claude-opus-5.5 (max)",
                "effort": "max",
                "workload": "Artificial Analysis suite",
                "metric": "Artificial Analysis Intelligence Index",
                "value": 58.5,
                "unit": "index",
            },
        }
        v2_input = xdg_cfg / "v2-research-input.json"
        v2_input.write_text(json.dumps(v2_manifest), encoding="utf-8")
        v2_run = xdg_cfg / "run-v2-default"
        v2_res_proc = subprocess.run(
            [
                sys.executable,
                "-B",
                str(routing_dir / "scripts/research.py"),
                "research-only",
                "--input",
                str(v2_input),
                "--run-dir",
                str(v2_run),
                "--source",
                str(real_src),
                "--skills-repo",
                str(skills_catalog),
            ],
            cwd=str(case),
            env=routing_env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(v2_res_proc.returncode, 0, v2_res_proc.stdout + v2_res_proc.stderr)
        v2_decision = json.loads((v2_run / "decision.json").read_text(encoding="utf-8"))
        self.assertEqual(v2_decision["profiles"]["run_default"]["model"], "claude-opus-5.5")
        self.assertEqual(v2_decision["profiles"]["run_default"]["effort"], "max")

        v2_apply_proc = subprocess.run(
            [
                sys.executable,
                "-B",
                str(routing_dir / "scripts/apply.py"),
                str(v2_run),
                "--scope",
                "runtime-only",
                "--source",
                str(real_src),
                "--copilot-home",
                str(cop_home),
                "--config-home",
                str(xdg_cfg),
                "--runtime-python",
                str(runtime_py_shim),
                "--write",
            ],
            cwd=str(case),
            env=routing_env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(v2_apply_proc.returncode, 0, v2_apply_proc.stdout + v2_apply_proc.stderr)
        for cfg_file in (global_toml, real_src / "git-loopy/config.toml"):
            updated_cfg = tomllib.loads(cfg_file.read_text(encoding="utf-8"))
            self.assertEqual(updated_cfg["model"], "claude-opus-5.5")
            self.assertEqual(updated_cfg["reasoning_effort"], "max")

        # 5) `default-route` (ordinary composed `route.py` full scope preview)
        # Recompute hashes after `apply --write` updated `real_src`, and map `plan` skill in `skills_catalog`
        post_hashes = {
            str(p.relative_to(real_src)): hashlib.sha256(p.read_bytes()).hexdigest()
            for base in (real_src / "git-loopy/python/git_loopy", real_src / "docs/adr", real_src / "profiles")
            for p in base.rglob("*")
            if p.is_file()
        }
        post_hashes["git-loopy/config.toml"] = hashlib.sha256(
            (real_src / "git-loopy/config.toml").read_bytes()
        ).hexdigest()
        # Ensure `skill-headers.json` in `skills_catalog` knows `gpt-6.1-sol` and `claude-opus-5.5`
        full_manifest = json.loads(json.dumps(base_manifest))
        full_manifest["target_scope"] = "full"
        full_manifest["runtime"]["source_files"] = post_hashes
        full_manifest["runtime"]["static_recipe"]["source_files"] = {
            p: d for p, d in post_hashes.items() if p.endswith("/config.py") or p.startswith("docs/adr/")
        }
        for k in full_manifest["current"]:
            full_manifest["current"][k]["effort"] = "high"
        full_input = xdg_cfg / "full-route-input.json"
        full_input.write_text(json.dumps(full_manifest), encoding="utf-8")
        full_run = xdg_cfg / "run-default-route"
        route_proc = subprocess.run(
            [
                sys.executable,
                "-B",
                str(routing_dir / "scripts/route.py"),
                "--input",
                str(full_input),
                "--run-dir",
                str(full_run),
                "--scope",
                "full",
                "--source",
                str(real_src),
                "--skills-repo",
                str(skills_catalog),
                "--copilot-home",
                str(cop_home),
                "--config-home",
                str(xdg_cfg),
                "--runtime-python",
                str(runtime_py_shim),
            ],
            cwd=str(case),
            env=routing_env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(route_proc.returncode, 0, route_proc.stdout + route_proc.stderr)
        self.assertTrue((full_run / "apply-plan.json").is_file())
        self._record_mode("model-routing", "default-route")

        # 6) `refresh` mode (`prepare_refresh.py` coordinating roster plan + scorecard preview + runtime baseline)
        # Provide `uv` shim + `runtime_python` profile reader shim for `prepare_refresh.py`
        uv_bin = case / "uv-bin"
        uv_bin.mkdir()
        uv_shim = uv_bin / "uv"
        uv_shim.write_text(
            '#!/bin/sh\n[ "$1" = run ] && [ "$2" = --project ] && [ "$4" = --no-sync ] || exit 97\n'
            'shift 4\nexec "$@"\n',
            encoding="utf-8",
        )
        uv_shim.chmod(0o755)
        prof_roles = {
            k: {"access": "read-only" if k == "review" else "full", "required": [], "permitted": []}
            for k in decisions_test_mod.guard.TASK_TYPES
        }
        # Provide dummy reader files on `roster_src` and substitute runtime reader on `refresh_runtime_py`
        for reader_rel in ("cli.py", "session.py", "agent_profiles.py", "settings.py", "configcmd.py"):
            (roster_src / "git-loopy/python/git_loopy" / reader_rel).touch()
        sessions_map = {
            k: {"model": "beta-2", "effort": "high", "context": "default"}
            for k in decisions_test_mod.guard.TASK_TYPES
        }
        refresh_runtime_py = case / "refresh-runtime-py"
        default_choice = {"model": "beta-2", "effort": "high", "context": "default"}
        refresh_defaults = {scope: default_choice for scope in ("global", "project", "recipe")}
        refresh_runtime_py.write_text(
            f"#!{sys.executable}\n"
            "import json, sys\n"
            "args = sys.argv[1:]\n"
            "if any('profile_evidence.py' in a for a in args):\n"
            "    label = 'installed' if '--installed' in args else 'source'\n"
            f"    print(json.dumps({{'reader': label, 'revision': 'a'*40, 'origin': 'matching-install', 'installation': {{'skills': 'matching', 'profiles': 'matching'}}, 'roles': {prof_roles!r}}}))\n"
            "    raise SystemExit(0)\n"
            "defaults_out = {k: v for k, v in " + repr(refresh_defaults) + ".items() if ('--installed' not in args or k != 'recipe')}\n"
            f"print(json.dumps({{'sessions': {sessions_map!r}, 'defaults': defaults_out}}))\n",
            encoding="utf-8",
        )
        refresh_runtime_py.chmod(0o755)
        for hname in ("copilot-cli", "sdk"):
            capture.responses[hname]["models"] = [
                capture.model("alpha-1", supportedReasoningEfforts=["high"]),
                capture.model("beta-2", supportedReasoningEfforts=["high"]),
                capture.model("gamma-3", supportedReasoningEfforts=["low"]),
            ]
        capture.fixture.write_text(json.dumps(capture.responses), encoding="utf-8")
        ref_builtins = case / "refresh-builtins.json"
        ref_builtins.write_text(
            json.dumps(
                {
                    "harness": "copilot-cli",
                    "cli_version": capture.responses["copilot-cli"]["version"],
                    "cli_sha256": hashlib.sha256(capture.cli.read_bytes()).hexdigest(),
                    "source": "Recorded built-ins",
                    "names": ["explore"],
                }
            ),
            encoding="utf-8",
        )
        (cop_home / "settings.json").write_text(
            json.dumps(
                {
                    "model": "alpha-1",
                    "subagents": {
                        "agents": {
                            "explore": {
                                "model": "alpha-1",
                                "effortLevel": "high",
                                "contextTier": "default",
                                "modelPolicy": "required",
                            }
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        # Stub `measure_context.py` inside the disposable `skills_catalog` so `prepare_refresh` never scans real `~/.copilot` session logs!
        (skills_catalog / "skills/model-scorecard/scripts/measure_context.py").write_text(
            "import json, sys\nfrom pathlib import Path\n"
            "Path(sys.argv[sys.argv.index('--out') + 1]).write_text('{\"roles\": {}}', encoding='utf-8')\n",
            encoding="utf-8",
        )
        lb_html = case / "leaderboard.html"
        lb_html.write_text(scorecard_test_mod.Capture().page(lb_data["models"]), encoding="utf-8")
        swe_html = case / "swebench.html"
        swe_html.write_text(
            '<script type="application/json" id="leaderboard-data">'
            + json.dumps(
                [
                    {
                        "name": "Verified",
                        "results": [
                            {
                                "model_display": "Alpha 1",
                                "agent": "mini-SWE-agent",
                                "reasoning_effort": "high",
                                "checked": True,
                                "date": "2026-12-01",
                                "resolved": 73.2,
                            }
                        ],
                    }
                ]
            )
            + "</script>",
            encoding="utf-8",
        )
        guide_html = case / "guidance.html"
        guide_html.write_text(
            "<table><thead><tr><th>Model</th><th>Task area</th></tr></thead>"
            "<tr><td>Alpha 1</td><td>Reasoning</td></tr></table>",
            encoding="utf-8",
        )
        browser_ev = case / "browser-ev.json"
        browser_ev.write_text(
            json.dumps({**lb_data["browser"], "page": lb_html.as_uri()}),
            encoding="utf-8",
        )
        prep_env = {
            **routing_env,
            "ROUTING_HTTPS_MODE": "0",
            "PATH": f"{uv_bin}{os.pathsep}{capture.bin}{os.pathsep}{os.environ['PATH']}",
        }
        prep_run = xdg_cfg / "refresh-prep-run"
        prep_proc = subprocess.run(
            [
                sys.executable,
                "-B",
                str(routing_dir / "scripts/prepare_refresh.py"),
                "--source",
                str(roster_src),
                "--skills-repo",
                str(skills_catalog),
                "--main-model",
                "alpha-1",
                "--copilot-home",
                str(cop_home),
                "--config-home",
                str(xdg_cfg),
                "--runtime-python",
                str(refresh_runtime_py),
                "--run-dir",
                str(prep_run),
                "--builtin-agents",
                str(ref_builtins),
                "--role-constraints",
                str(recorded_dir / "role-constraints.json"),
                "--leaderboard-url",
                lb_html.as_uri(),
                "--swebench-url",
                swe_html.as_uri(),
                "--guidance-url",
                guide_html.as_uri(),
                "--browser-evidence",
                str(browser_ev),
            ],
            cwd=str(case),
            env=prep_env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(prep_proc.returncode, 0, prep_proc.stdout + prep_proc.stderr)
        self.assertIn("Refresh prepared", prep_proc.stdout)
        self.assertTrue((prep_run / "roster-plan.json").is_file())
        self.assertTrue((prep_run / "scorecard/scorecard.md").is_file())
        self._record_mode("model-routing", "refresh")

    def test_06_every_1074_skill_and_mode_covered_and_both_resource_sync_guards_catch_drift(self) -> None:
        expected_1074 = {
            spec.name: set(spec.supported_modes)
            for spec in harness_mod.PUBLIC_SKILL_SPECS
            if spec.isolation_group == "1074"
        }
        self.assertEqual(len(expected_1074), 12)
        self.assertEqual(set(self.exercised_modes.keys()), set(expected_1074.keys()))
        for name, modes in expected_1074.items():
            self.assertEqual(
                self.exercised_modes[name],
                modes,
                f"Skill {name} mode coverage mismatch",
            )

        # 1. Verify `sync-shared-skill-resources.py` catches missing nested Foundry assets AND stale shared scripts/guides!
        case = self._case_dir("drift-checks-1074")
        cand = case / "shared-cand"
        cand.mkdir()
        sync_mod.copy_minimal_shared_resource_candidate(REPO_ROOT, cand)
        sync_mod.sync_shared_resources(cand, write=False)

        stale_script = cand / "skills/microsoft-foundry/models/deploy-model/preset/scripts/generate_deployment_name.sh"
        stale_script.write_text("#!/bin/bash\necho stale\n", encoding="utf-8")
        missing_quota = cand / "skills/microsoft-foundry/models/deploy-model/capacity/references/quota/quota.md"
        missing_quota.unlink()

        with self.assertRaises(sync_mod.SharedResourceDriftError) as ctx:
            sync_mod.sync_shared_resources(cand, write=False)
        msg = str(ctx.exception)
        self.assertIn("preset/scripts/generate_deployment_name.sh", msg)
        self.assertIn("capacity/references/quota/quota.md", msg)

        repaired = sync_mod.sync_shared_resources(cand, write=True)
        self.assertEqual(
            repaired,
            [
                "skills/microsoft-foundry/models/deploy-model/capacity/references/quota/quota.md",
                "skills/microsoft-foundry/models/deploy-model/preset/scripts/generate_deployment_name.sh",
            ],
        )
        sync_mod.sync_shared_resources(cand, write=False)

        # 2. Verify `sync-model-inventory.py --check` catches stale shared helpers across `model-roster`, `model-scorecard`, `model-routing`!
        model_cand = case / "model-cand"
        for mname in ("model-roster", "model-scorecard", "model-routing"):
            shutil.copytree(REPO_ROOT / "skills" / mname, model_cand / "skills" / mname)
        shutil.copy2(REPO_ROOT / "scripts/sync-model-inventory.py", (model_cand / "scripts").mkdir(parents=True) or (model_cand / "scripts/sync-model-inventory.py"))
        inv_script = model_cand / "scripts/sync-model-inventory.py"
        self.assertEqual(subprocess.run([sys.executable, "-B", str(inv_script), "--check"], capture_output=True).returncode, 0)
        (model_cand / "skills/model-roster/scripts/list_models.py").write_text("# drifted helper\n", encoding="utf-8")
        bad_inv = subprocess.run([sys.executable, "-B", str(inv_script), "--check"], capture_output=True, text=True)
        self.assertEqual(bad_inv.returncode, 1)
        self.assertIn("skills/model-roster/scripts/list_models.py", bad_inv.stdout)
        self.assertEqual(subprocess.run([sys.executable, "-B", str(inv_script), "--write"], capture_output=True).returncode, 0)
        self.assertEqual(subprocess.run([sys.executable, "-B", str(inv_script), "--check"], capture_output=True).returncode, 0)


def main(argv: list[str] | None = None) -> int:
    program = unittest.main(module=__name__, argv=[sys.argv[0], *(argv or sys.argv[1:])], exit=False, verbosity=2)
    return 0 if program.result.wasSuccessful() and not program.result.skipped else 1


if __name__ == "__main__":
    raise SystemExit(main())
