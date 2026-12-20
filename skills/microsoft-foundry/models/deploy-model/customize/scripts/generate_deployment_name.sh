#!/bin/bash
# Generated from `skills/microsoft-foundry/models/deploy-model/scripts/generate_deployment_name.sh` by `scripts/sync-shared-skill-resources.py`; do not edit directly.
# Generate a unique Azure OpenAI deployment name inside an AI Services account.
# Checks existing deployments with `az cognitiveservices account deployment list`
# and appends -2, -3, ... when the base model name is already taken.
#
# Usage:
#   ./generate_deployment_name.sh <account-name> <resource-group> <model-name> [subscription-id]

set -euo pipefail

ACCOUNT_NAME="${1:?Usage: $0 <account-name> <resource-group> <model-name> [subscription-id]}"
RESOURCE_GROUP="${2:?Usage: $0 <account-name> <resource-group> <model-name> [subscription-id]}"
MODEL_NAME="${3:?Usage: $0 <account-name> <resource-group> <model-name> [subscription-id]}"
SUBSCRIPTION_ID="${4:-}"

if ! [[ "$MODEL_NAME" =~ ^[A-Za-z0-9._-]{2,60}$ ]]; then
  echo "Error: Invalid base model name '$MODEL_NAME' for deployment naming." >&2
  exit 1
fi

SUB_ARGS=()
if [ -n "$SUBSCRIPTION_ID" ]; then
  SUB_ARGS=(--subscription "$SUBSCRIPTION_ID")
fi

EXISTING_JSON=$(az cognitiveservices account deployment list \
  --name "$ACCOUNT_NAME" \
  --resource-group "$RESOURCE_GROUP" \
  "${SUB_ARGS[@]}" \
  --query "[].name" \
  -o json)

python3 - "$MODEL_NAME" "$EXISTING_JSON" <<'PY'
import json
import sys

base = sys.argv[1]
existing = set(json.loads(sys.argv[2]) or [])
if base not in existing:
    print(base)
    raise SystemExit(0)
suffix = 2
while f"{base}-{suffix}" in existing:
    suffix += 1
print(f"{base}-{suffix}")
PY
