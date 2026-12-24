#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
event="${GITHUB_EVENT_NAME:?}"
ref="${GITHUB_REF:?}"
sha="${GITHUB_SHA:?}"
semver_tag=false
release_candidate=false
tagged_release=false

if [[ "$ref" == refs/tags/* ]] && bash "$script_dir/is_semver_tag.sh" "${ref#refs/tags/}"; then
  semver_tag=true
fi
if [[ "$ref" == refs/heads/automation/ffmpeg-sync/* ]]; then
  release_candidate=true
fi

# Release merges and sync promotions push main and its tag together. Defer
# the duplicate matrix only when the declared tag resolves to this commit.
if [[ "$event" == push && "$ref" == refs/heads/main ]]; then
  target_tag=""
  subject="$(git show -s --format=%s "$sha")"
  if [[ "$subject" =~ ^Release[[:space:]]([^[:space:]]+) ]]; then
    target_tag="${BASH_REMATCH[1]}"
  elif metadata="$(bash "$script_dir/parse_ffmpeg_sync_commit.sh" "$sha" 2>/dev/null)"; then
    target_tag="$(printf '%s\n' "$metadata" | sed -n 's/^target_tag=//p')"
  fi
  if bash "$script_dir/is_semver_tag.sh" "$target_tag"; then
    tagged_sha="$(git rev-parse -q --verify "refs/tags/${target_tag}^{commit}" 2>/dev/null || true)"
    if [[ "$tagged_sha" == "$sha" ]]; then
      tagged_release=true
    fi
  fi
fi

printf 'semver_tag=%s\n' "$semver_tag"
printf 'release_candidate=%s\n' "$release_candidate"
printf 'tagged_release=%s\n' "$tagged_release"
