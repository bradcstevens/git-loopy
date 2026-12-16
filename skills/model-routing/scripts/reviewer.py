#!/usr/bin/env python3
"""Configure the optional reviewer; status checks local readiness without a request."""

import argparse
import getpass
import http.client
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import uuid

MODEL = "Microsoft-Decision-1.1"
API_PATH = "/providers/microsoft/v1/systemone"
# Keep existing local model-fit settings usable without installing that skill.
SETTINGS = ("MODEL_FIT_ENDPOINT", "MODEL_FIT_DEPLOYMENT", "MODEL_FIT_API_KEY")


class Problem(Exception):
    """A diagnostic that contains no configuration or service response values."""


def config_dir():
    root = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    if not root.is_absolute():
        raise Problem("Use an absolute XDG_CONFIG_HOME outside source control.")
    directory = root / "git-loopy/model-fit"
    probe = directory.resolve()
    while not probe.exists():
        probe = probe.parent
    result = subprocess.run(["git", "-C", str(probe), "rev-parse", "--show-toplevel"],
                            capture_output=True)
    if result.returncode == 0:
        raise Problem("Choose a private configuration home outside source control.")
    return directory


def check_private(path, *, directory=False):
    info = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(info.st_mode) or info.st_uid != os.getuid():
        raise Problem("Use user-owned directories and regular settings files, not symlinks.")
    if info.st_mode & 0o077:
        raise Problem("Restrict the reviewer directory to 0700 and settings to 0600, then retry.")
    return info


def validated_settings(values):
    endpoint, deployment, key = (values.get(name, "") for name in SETTINGS)
    match = re.fullmatch(
        r"https://([a-z0-9][a-z0-9-]{0,62}\.services\.ai\.azure\.com)"
        rf"(?:{API_PATH})?/?", endpoint, re.ASCII | re.IGNORECASE,
    )
    if not match:
        raise Problem("Use the HTTPS Foundry resource endpoint, not a project URL. Run setup again.")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", deployment):
        raise Problem("Missing or malformed deployment name. Run setup in a private terminal.")
    if not re.fullmatch(r"[A-Za-z0-9._~+/=-]+", key):
        raise Problem("Missing or malformed API key. Run setup in a private terminal.")
    return match[1], deployment, key


def load_settings(path):
    check_private(path)
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        name, sep, value = line.partition("=")
        name = name.strip()
        if name not in SETTINGS:
            continue
        if not sep or name in values:
            raise Problem("Malformed or duplicate reviewer setting. Run setup again.")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[name] = value
    return validated_settings(values)


def readiness():
    directory = config_dir()
    if not directory.exists() or not (directory / ".env").exists():
        raise Problem("Reviewer is not configured. Run reviewer.py setup in your private terminal.")
    check_private(directory, directory=True)
    return load_settings(directory / ".env")


def unique_object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("duplicate key")
        result[name] = value
    return result


def checked_answers(data, questions):
    if not isinstance(data, dict) or str(data.get("model")).lower() != MODEL.lower():
        raise Problem("The response did not identify Microsoft-Decision-1.1. Check the deployment.")
    answers = data.get("answers")
    if not isinstance(answers, dict) or answers.keys() != questions.keys():
        raise Problem("Foundry returned missing or unexpected answers.")
    result = {}
    for name, answer in answers.items():
        options = questions[name]["criteria"]
        label = answer.get("choice") if isinstance(answer, dict) else None
        if not isinstance(label, str) or label not in options:
            raise Problem("Foundry returned an invalid choice.")
        probabilities = answer.get("probabilities")
        if (not isinstance(probabilities, dict) or probabilities.keys() != options.keys()
                or not all(type(p) in (float, int) and 0 <= p <= 1 for p in probabilities.values())
                or not math.isclose(sum(probabilities.values()), 1, abs_tol=0.01)):
            raise Problem("Foundry returned invalid choice probabilities.")
        result[name] = {"choice": label, "probabilities": probabilities}
    return result


def ask(settings, state, questions):
    host, deployment, key = settings
    body = json.dumps({"model": deployment, "state": state, "questions": questions}).encode()
    connection = http.client.HTTPSConnection(host, timeout=30)
    try:
        connection.request("POST", API_PATH, body,
                           {"api-key": key, "Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            hint = {
                401: "Run setup with the key for this resource.",
                403: "Check key authentication and resource access.",
                404: "Check the resource endpoint and deployment name.",
                429: "Wait for capacity before retrying.",
            }.get(response.status, "Check the deployment and request before retrying.")
            raise Problem(f"Foundry returned HTTP {response.status}. {hint}")
        data = json.loads(response.read(1024 * 1024), object_pairs_hook=unique_object)
    except (OSError, http.client.HTTPException) as error:
        raise Problem("Could not reach Foundry. Check network access and the endpoint.") from error
    except (ValueError, RecursionError) as error:
        raise Problem("Invalid JSON response from Foundry.") from error
    finally:
        connection.close()
    return checked_answers(data, questions)


def snapshot(directory):
    """Track file metadata as well as bytes so rotation respects concurrent edits."""
    if not directory.exists() and not directory.is_symlink():
        return None, None, None
    info = check_private(directory, directory=True)
    identity = (info.st_dev, info.st_ino, info.st_mode, info.st_uid)
    target = directory / ".env"
    if not target.exists() and not target.is_symlink():
        return identity, None, None
    info = check_private(target)
    version = (info.st_dev, info.st_ino, info.st_mode, info.st_uid,
               info.st_mtime_ns, info.st_ctime_ns, info.st_size)
    return identity, version, target.read_bytes()


def setup(directory):
    if not all(stream.isatty() for stream in (sys.stdin, sys.stdout, sys.stderr)):
        raise Problem("Run setup in your own private interactive terminal. Never paste keys into chat.")
    target = directory / ".env"
    before = snapshot(directory)
    previous = before[2]
    preserved = "" if previous is None else "".join(
        line + "\n" for line in previous.decode("utf-8").splitlines()
        if line.partition("=")[0].strip() not in SETTINGS
    )
    print("Configure the Microsoft-Decision-1.1 deployment in Foundry.")
    print("Enter values only in this private terminal. The API key input is hidden.")
    values = dict(zip(SETTINGS, (
        input("Resource endpoint: ").strip(),
        input("Deployment name: ").strip(),
        getpass.getpass("API key: ", stream=sys.stdout).strip(),
    )))
    settings = validated_settings(values)
    print("Setup sends one synthetic refund ticket (one billable request).")
    print("Only a successful sample saves settings. This does not start calibration or review.")
    if input("Run the sample and save on success? [y/N] ").strip().lower() not in ("y", "yes"):
        raise Problem("Setup cancelled. No settings saved.")
    sample = ask(settings, "The ticket is about a refund.", {
        "team": {"type": "choice", "instructions": "Which team handles this request?",
                 "criteria": {"billing": "Payments and refunds.", "shipping": "Deliveries."}},
    })
    if sample["team"]["choice"] != "billing":
        raise Problem("The setup sample did not identify the billing team. No settings saved.")
    if snapshot(directory) != before:
        raise Problem("Settings changed during setup. No settings saved; retry setup.")
    if before[0] is None:
        directory.mkdir(mode=0o700, parents=True)
        before = snapshot(directory)
    staged = directory / (".setup-" + uuid.uuid4().hex)
    try:
        with os.fdopen(os.open(staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600),
                       "w", encoding="utf-8") as stream:
            stream.write(preserved)
            for name in SETTINGS:
                stream.write(f"{name}='{values[name]}'\n")
        if snapshot(directory) != before:
            raise Problem("Settings changed during setup. No settings saved; retry setup.")
        staged.replace(target)
    finally:
        staged.unlink(missing_ok=True)
    print("Ready. Private reviewer settings saved. Setup ends here.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("status", "setup"))
    args = parser.parse_args(argv)
    try:
        directory = config_dir()
        if args.command == "setup":
            setup(directory)
        else:
            readiness()
            print("Ready (local settings only; no request or charge).")
        return 0
    except Problem as error:
        print(f"model-routing: {error}", file=sys.stderr)
    except (UnicodeError, ValueError):
        print("model-routing: invalid settings encoding. Run setup in your private terminal.", file=sys.stderr)
    except OSError as error:
        print(f"model-routing: local operation failed (errno {error.errno}); check paths and permissions.",
              file=sys.stderr)
    except (KeyboardInterrupt, EOFError):
        print("model-routing: cancelled. No settings saved.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
