#!/bin/sh
# Commit every change and push to GitHub main automatically.
set -e
cd "$(dirname "$0")/.."
git add -A
if git diff --cached --quiet; then echo "no changes"; exit 0; fi
git commit -m "${1:-chore: update}"
# post-commit hook also pushes; explicit push as fallback
git push origin main 2>/dev/null || git push --set-upstream origin main
