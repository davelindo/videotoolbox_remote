#!/usr/bin/env bash
set -euo pipefail

arch="${1:-}"
case "$arch" in
  amd64|arm64) ;;
  *)
    echo "Usage: $0 amd64|arm64" >&2
    exit 2
    ;;
esac

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
inputs=(
  "$repo_root/docker/ci/Dockerfile"
  "$repo_root/scripts/ci_apt_install.sh"
  "$repo_root/scripts/ci-apt/noble-${arch}.list"
)

for input in "${inputs[@]}"; do
  if [[ ! -r "$input" ]]; then
    echo "Missing CI image input: $input" >&2
    exit 1
  fi
done

hash_cmd() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum
  else
    shasum -a 256
  fi
}

digest="$(cat "${inputs[@]}" | hash_cmd | awk '{print substr($1, 1, 16)}')"
printf 'img-%s\n' "$digest"
