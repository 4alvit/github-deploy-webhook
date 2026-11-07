#!/usr/bin/env bash
# Install one checksum-pinned OSS scanner into an explicit writable directory.
set -euo pipefail
if [ "$#" -ne 1 ]; then
  echo 'Usage: bash scripts/install-security-tools.sh DIRECTORY' >&2
  exit 2
fi
case "$(uname -s)-$(uname -m)" in
  Linux-x86_64) platform=Linux-64bit; digest=2ae6fe3ee734b7fdf11335663e18c75ea12dccc76062f09f164a3b0f8be4371a ;;
  Linux-aarch64) platform=Linux-ARM64; digest=b94ce1976bbf3c15b514b605ee88be7c6d94a29be2302847ff01cb794d47aad5 ;;
  Darwin-arm64) platform=macOS-ARM64; digest=1caada5e0e2091909357c7525d3aa76f4b660b13821bc143b190c7483e31cc11 ;;
  Darwin-x86_64) platform=macOS-64bit; digest=472816f6888dda689d075c30254d4210b4d1035acf365aa72332f584c2f60485 ;;
  *) echo 'Unsupported platform; install Trivy 0.74.0 from its verified official release.' >&2; exit 2 ;;
esac
mkdir -p "$1"
archive=$(mktemp)
trap 'rm -f "$archive"' EXIT
curl --proto '=https' --proto-redir '=https' --fail --silent --show-error --location \
  "https://github.com/aquasecurity/trivy/releases/download/v0.74.0/trivy_0.74.0_${platform}.tar.gz" \
  --output "$archive"
printf '%s  %s\n' "$digest" "$archive" | shasum -a 256 --check --strict
tar -xzf "$archive" -C "$1" trivy
"$1/trivy" --version
