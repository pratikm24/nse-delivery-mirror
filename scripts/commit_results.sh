#!/usr/bin/env bash
# Save this job's data files to main and rebuild the Pine script from the LATEST repo.
# The two F&O jobs both write fno-rs/FnO_RS.pine. A run starts from the repo as it was when it was
# scheduled, so another job may have saved in between. Each try fetches the latest main, puts this
# job's data files on top, rebuilds the script and pushes; on a clash it waits and tries again.
# Usage: scripts/commit_results.sh "commit message" data_file...
set -u
msg="$1"; shift
git config user.name  "fno-rs-bot"
git config user.email "fno-rs-bot@users.noreply.github.com"
keep=$(mktemp -d)
for f in "$@"; do [ -e "$f" ] && mkdir -p "$keep/$(dirname "$f")" && cp "$f" "$keep/$f"; done
for i in 1 2 3 4 5; do
  git fetch -q origin main && git reset -q --hard origin/main
  for f in "$@"; do [ -e "$keep/$f" ] && cp "$keep/$f" "$f"; done
  python scripts/make_pine.py
  git add "$@" fno-rs/FnO_RS.pine
  if git diff --cached --quiet; then echo "No change."; exit 0; fi
  git commit -q -m "$msg"
  if git push -q origin HEAD:main; then echo "Saved (try $i)."; exit 0; fi
  echo "Save clashed with another job; retrying in $((i * 15))s"
  sleep $((i * 15))
done
echo "Could not save after 5 tries."
exit 1
