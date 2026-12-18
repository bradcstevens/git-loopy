"""Recorded installed Copilot responses; never connect to a live service."""

import json
import os
from pathlib import Path
import sys


if "--stdio" not in sys.argv:
    if "FIXTURE_SETTINGS_CLI" in os.environ:
        reader = os.environ["FIXTURE_SETTINGS_CLI"]
        os.execv(reader, [reader, *sys.argv[1:]])
    if "--version" in sys.argv:
        print("Copilot CLI 1.2.3")
    else:
        print('{"explore":{"model":"alpha-1","contextTier":"default"}}')
    sys.exit()

assert "--headless" in sys.argv and "--no-auto-update" in sys.argv
data = json.loads(Path(os.environ["FIXTURE_RESPONSES"]).read_text())["copilot-cli"]
protocol = data["protocol"]
results = {
    "connect": {"ok": True, "version": data["version"], "protocolVersion": protocol},
    "ping": {"message": "pong", "timestamp": 1, "protocolVersion": protocol},
    "status.get": {"version": data["version"], "protocolVersion": data.get("status_protocol", protocol)},
    "auth.getStatus": data["auth"],
    "models.list": {"models": data["models"]},
}
stream = sys.stdin.buffer
while header := stream.readline():
    length = int(header.removeprefix(b"Content-Length: "))
    assert stream.readline() == b"\r\n"
    request = json.loads(stream.read(length))
    method = request["method"]
    with Path(os.environ["FIXTURE_CALLS"]).open("a") as log:
        print(json.dumps({"harness": "copilot-cli", "method": method}), file=log)
    response = {"jsonrpc": "2.0", "id": request["id"]}
    if method == "connect" and data.get("legacy"):
        response["error"] = {"code": -32601, "message": "Unhandled method connect"}
    elif method == data.get("failure"):
        response["error"] = {"code": -32000, "message": "credential-canary"}
    else:
        response["result"] = results[method]
    raw = json.dumps(response).encode()
    sys.stdout.buffer.write(f"Content-Length: {len(raw)}\r\n\r\n".encode() + raw)
    sys.stdout.buffer.flush()
