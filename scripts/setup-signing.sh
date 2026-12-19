#!/usr/bin/env bash
# One-time setup of this fork's release signing key, from a terminal (no browser needed).
# Needs: git, python3 and the GitHub CLI (gh) signed in with `gh auth login`.
# Run from a clone of the repository:  bash scripts/setup-signing.sh
# The seed goes straight into the MINISIGN_SEED repository secret and is never printed or saved.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
command -v gh >/dev/null || { echo "Install the GitHub CLI first: https://cli.github.com" >&2; exit 1; }
gh auth status >/dev/null 2>&1 || { echo "Sign in first: gh auth login" >&2; exit 1; }

TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
PYTHONPATH=py_modules python3 -m allycompanion.minisign keygen --pub "$TMP/minisign.pub" \
  --comment "Ally Companion base release signing key" > "$TMP/seed"
gh secret set MINISIGN_SEED < "$TMP/seed"
echo "Stored MINISIGN_SEED in $(gh repo view --json nameWithOwner -q .nameWithOwner)."

cp "$TMP/minisign.pub" minisign.pub
python3 - "$TMP/minisign.pub" <<'PY'
import re, sys
pub = open(sys.argv[1]).read().strip()
text = open("install.sh").read()
new = re.sub(r'PUBKEY="[^"]*"', lambda m: f'PUBKEY="{pub}"', text, count=1)
assert new != text, "PUBKEY not found in install.sh"
open("install.sh", "w").write(new)
PY
git add minisign.pub install.sh
git commit -m "Use this fork's release signing key"
git push
echo "Done. Tag a release with: git tag v\$(python3 -c 'import json;print(json.load(open(\"package.json\"))[\"version\"])') && git push --tags"
