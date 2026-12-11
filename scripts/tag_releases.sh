#!/usr/bin/env bash
# Recreate missing <module>/vX.Y.Z tags from "release(<module>): vX.Y.Z" commits, then push them.
#   ./scripts/tag_releases.sh            # create missing tags locally
#   ./scripts/tag_releases.sh --push     # ...and push them to origin
set -euo pipefail
cd "$(dirname "$0")/.."
git log --format='%H %s' | grep -E ' release\([a-z_]+\): v[0-9]+\.[0-9]+\.[0-9]+$' | while read -r sha subject; do
  module="$(sed -E 's/^release\(([a-z_]+)\).*/\1/' <<<"$subject")"
  version="$(sed -E 's/.*: v//' <<<"$subject")"
  tag="${module}/v${version}"
  git rev-parse -q --verify "refs/tags/$tag" >/dev/null || { git tag -a "$tag" "$sha" -m "$module v$version"; echo "created $tag"; }
done
# modules first released without a release commit
[[ -n "$(git tag -l ingestion/v1.0.0)" ]] || git tag -a ingestion/v1.0.0 "$(git log --format=%H -1 -- app/ingestion/CHANGELOG.md)" -m "ingestion v1.0.0"
[[ "${1:-}" == "--push" ]] && git push origin --tags
git tag -l '*/v*'
