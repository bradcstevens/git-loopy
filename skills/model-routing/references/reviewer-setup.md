# Optional reviewer setup

Read this guide only for `/model-routing setup` or reviewer readiness. Ordinary
research needs no reviewer account. Setup does not capture an inventory, rank
models, review profiles, apply routing, project skills or start calibration.

## Private terminal only

Tell the user to run the bundled command in their own private interactive
terminal. Do not collect endpoint, deployment or key through chat, command-line
arguments, environment exports, research inputs, reports or source control.
Do not run setup on their behalf or record the terminal session.

```sh
python3 "<installed-model-routing>/scripts/reviewer.py" setup
```

In Microsoft Foundry (`https://ai.azure.com`), open the deployment details for
**Microsoft-Decision-1.1**. If necessary, deploy that model first; provisioning
and service access are the user's responsibility. Copy the HTTPS resource
endpoint, deployment name and the API key for that resource. Use the resource
endpoint, not a project URL. The command accepts the SystemOne API suffix too.
Enter these values only at its prompts; key input is hidden. No package install
or sibling skill is required.

Before any service call, the command validates the input locally and asks for
explicit confirmation of **one billable setup sample**: a synthetic refund
ticket with billing/shipping choices. Only `y` or `yes` authorizes that request.
The synthetic ticket contains no repository, research or account data. The
resource key is used only for authentication. There is no automatic retry or redirect.
Decline, press Ctrl-C or end input to cancel.

Settings are saved only after a valid Microsoft-Decision-1.1 response identifies
the billing team. Failure, cancellation or a detected concurrent settings edit
leaves prior working settings intact. Do not retry a paid sample automatically;
each new attempt requires terminal confirmation.

## Storage and compatibility

The command retains the original local reviewer settings location:

```text
${XDG_CONFIG_HOME:-~/.config}/git-loopy/model-fit/.env
```

The directory is `0700`; the regular settings file is `0600`, owned by the
current user and outside Git. `XDG_CONFIG_HOME`, when set, must be absolute.
Symlinked settings or a symlinked reviewer directory are refused. Existing
insecure permissions are reported, not silently repaired. Correct them locally
before retrying. Do not place the private configuration home inside a checkout.

Existing `MODEL_FIT_ENDPOINT`, `MODEL_FIT_DEPLOYMENT` and `MODEL_FIT_API_KEY`
entries work without migration or the old skill. Setup replaces only those
entries and preserves unrelated lines. Rotation requests all three values
again; it never offers an old key for a new endpoint. Settings are read as data,
never sourced as shell code.

## Free local readiness

```sh
python3 "<installed-model-routing>/scripts/reviewer.py" status
```

Exit `0` reports local readiness. Exit `1` reports missing, invalid or unsafe
settings without displaying their values. Status makes **no network request
and incurs no charge**; it does not prove that the account, deployment or key
still works. It changes no file or permissions.

After setup, report only readiness or the sanitized failure and stop. Do not
copy settings into a decision or findings. Setup does not authorize a later
paid review: that is a separate operation with its own cost disclosure.
