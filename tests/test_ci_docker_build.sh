#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd "${script_dir}/.." && pwd)"

tag_amd64="$(bash "${repo_root}/scripts/ci_image_tag.sh" amd64)"
tag_arm64="$(bash "${repo_root}/scripts/ci_image_tag.sh" arm64)"
[[ "${tag_amd64}" =~ ^img-[0-9a-f]{16}$ ]] || { echo "invalid amd64 image tag: ${tag_amd64}" >&2; exit 1; }
[[ "${tag_arm64}" =~ ^img-[0-9a-f]{16}$ ]] || { echo "invalid arm64 image tag: ${tag_arm64}" >&2; exit 1; }
[[ "${tag_amd64}" != "${tag_arm64}" ]] || { echo "amd64 and arm64 tags should differ by apt source list" >&2; exit 1; }

if bash "${repo_root}/scripts/ci_image_tag.sh" invalid >/dev/null 2>&1; then
  echo "expected invalid arch to fail" >&2
  exit 1
fi

python3 - "${repo_root}" <<'PY'
from pathlib import Path
import re
import sys

root = Path(sys.argv[1])

plex_df = (root / "vaapi-driver/docker/Dockerfile.plex").read_text()
plex_ignore = (root / "vaapi-driver/docker/Dockerfile.plex.dockerignore").read_text()
ci_df = (root / "docker/ci/Dockerfile").read_text()
ci_ignore = (root / "docker/ci/Dockerfile.dockerignore").read_text()
root_ignore = (root / ".dockerignore").read_text()
ci_yml = (root / ".github/workflows/ci.yml").read_text()
makefile = (root / "Makefile").read_text()

assert ".git" in root_ignore.splitlines(), "root .dockerignore must exclude .git"
assert "COPY . ." not in plex_df, "Dockerfile.plex must not copy the full repository"
assert "--mount=type=cache,target=/var/cache/apt" in plex_df, "Dockerfile.plex must cache apt archives"
assert "-G Ninja" in plex_df, "Dockerfile.plex should build with Ninja"

# Every source copied into Dockerfile.plex must exist in the repo and be permitted
# by Dockerfile.plex.dockerignore.
allowed_entries = [line[1:] for line in plex_ignore.splitlines() if line.startswith("!")]
assert plex_ignore.splitlines()[0].startswith("#") or "*" in plex_ignore.splitlines()
assert "*" in plex_ignore.splitlines(), "Dockerfile.plex.dockerignore should be a strict allowlist"

def is_allowed(rel_path):
    for pattern in allowed_entries:
        if pattern == rel_path:
            return True
        if pattern.endswith("/**"):
            prefix = pattern[:-3]
            if rel_path == prefix or rel_path.startswith(prefix + "/"):
                return True
    return False

for line in plex_df.splitlines():
    stripped = line.strip()
    if stripped.startswith("COPY ") and "--from=" not in stripped:
        tokens = [t for t in stripped.split()[1:] if not t.startswith("--")]
        for src in tokens[:-1]:
            assert (root / src).exists(), f"Dockerfile.plex COPY source missing: {src}"
            assert is_allowed(src), f"Dockerfile.plex COPY source excluded by .dockerignore: {src}"

for mount_src in re.findall(r"source=([^,\s]+)", plex_df):
    assert (root / mount_src).exists(), f"Dockerfile.plex bind mount missing: {mount_src}"
    assert is_allowed(mount_src), f"Dockerfile.plex bind mount excluded by .dockerignore: {mount_src}"

for target in ("AS base", "AS ci-ffmpeg", "AS ci-vaapi", "AS ci-obs"):
    assert target in ci_df, f"missing CI image target: {target}"
assert "--mount=type=cache,target=/var/cache/apt" in ci_df
assert "-DSVT_AV1_LTO=OFF" in ci_df
assert "-DBUILD_APPS=OFF" in ci_df
assert "-DBUILD_SHARED_LIBS=OFF" in ci_df
assert "svt_av1_enc_init_handle" in ci_df, "ci-ffmpeg image should link-probe static SvtAv1Enc"
assert "!docker/ci/Dockerfile" in ci_ignore
assert "!scripts/ci_apt_install.sh" in ci_ignore

assert "--disable-doc" in ci_yml, "CI FFmpeg configure flags should disable unused doc builds"
assert "CCACHE_COMPILERCHECK=content" in ci_yml
assert "CCACHE_DISABLE=1" in makefile, "Makefile should bypass ccache during FFmpeg configure probes"
assert "swiftpm-macos-arm64-" in ci_yml and "swiftpm-macos-x86_64-" in ci_yml
assert "toolchain_windows" in ci_yml and "toolchain_macos" in ci_yml
assert "plex-docker:" in ci_yml

print("ok: Docker caching, CI container image, and compiler cache wiring")
PY
