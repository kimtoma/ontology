#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Build the offline install bundle for Linux x86_64:
#   dist/ontology-<version>-linux-x86_64.tar.gz
# Needs git, tar and Docker (it runs the build in a linux/amd64 container; on Apple Silicon
# that is emulated and takes a while). The BUILD downloads from the internet (PyPI, GitHub,
# npm, nodejs.org); the bundle's INSTALL needs no network.
set -euo pipefail

usage() {
  cat <<'USAGE'
Usage: scripts/build-offline-bundle.sh [--out DIR] [--allow-dirty] [--help]

  --out DIR       where the bundle is written (default: <repo>/dist)
  --allow-dirty   build even with uncommitted changes (the bundle holds HEAD only; the
                  MANIFEST then says so)
  --help          this text

Output: <DIR>/ontology-<version>-linux-x86_64.tar.gz, holding app/ (git archive of HEAD plus
the vendor/auto-ontology files), wheels/ (the whole frozen lock, built for cp312 linux x86_64),
runtime/ (uv, CPython 3.12, Node.js), kordoc/ (npm package + OCR models), tiktoken/,
install.sh, MANIFEST and SHA256SUMS. Pins: scripts/offline-bundle/pins.env.
USAGE
}

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
OUT="$ROOT/dist"
ALLOW_DIRTY=0
while [ $# -gt 0 ]; do
  case "$1" in
    --out) [ $# -ge 2 ] || { echo "--out needs a directory" >&2; exit 2; }; OUT=$2; shift 2 ;;
    --allow-dirty) ALLOW_DIRTY=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

cd "$ROOT"
for tool in git tar docker; do
  command -v "$tool" >/dev/null || { echo "$tool not found" >&2; exit 4; }
done
docker info >/dev/null 2>&1 || { echo "Docker is not running" >&2; exit 4; }

if [ -n "$(git status --porcelain --ignore-submodules=none)" ]; then
  if [ "$ALLOW_DIRTY" -ne 1 ]; then
    echo "the working tree is not clean; commit first or pass --allow-dirty" >&2
    git status --short >&2
    exit 1
  fi
  echo "warning: building HEAD with uncommitted changes left out" >&2
fi
if ! git -C vendor/auto-ontology rev-parse --git-dir >/dev/null 2>&1; then
  echo "vendor/auto-ontology is not checked out: git submodule update --init" >&2
  exit 1
fi

# shellcheck source=offline-bundle/pins.env
. "$ROOT/scripts/offline-bundle/pins.env"
VERSION=$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml | head -1)
[ -n "$VERSION" ] || { echo "cannot read the version from pyproject.toml" >&2; exit 1; }
BUNDLE_NAME="ontology-$VERSION-linux-x86_64"
GIT_COMMIT=$(git rev-parse HEAD)
[ "$ALLOW_DIRTY" -eq 1 ] && [ -n "$(git status --porcelain)" ] && GIT_COMMIT="$GIT_COMMIT (dirty tree, HEAD only)"

# staged next to the output: Docker Desktop shares /Users, not every temp directory
mkdir -p "$OUT"
STAGE=$(mktemp -d "$OUT/.stage.XXXXXX")
cleanup() { docker run --rm -v "$STAGE:/work" --entrypoint rm "$BUNDLE_IMAGE" -rf /work/bundle /work/out /work/app 2>/dev/null || true; rm -rf "$STAGE"; }
trap cleanup EXIT

mkdir -p "$STAGE/app" "$OUT"
echo "== source tree"
git archive HEAD | tar -x -C "$STAGE/app"
# the submodule: its pinned commit (git archive of the parent leaves it empty)
git -C vendor/auto-ontology archive HEAD | tar -x -C "$STAGE/app/vendor/auto-ontology"
rm -rf "$STAGE/app/ui/node_modules" "$STAGE/app/.git"
[ -f "$STAGE/app/vendor/auto-ontology/pyproject.toml" ] || { echo "vendor files missing" >&2; exit 1; }

echo "== build container ($BUNDLE_IMAGE)"
start=$(date +%s)
docker run --rm --platform linux/amd64 \
  -v "$STAGE:/work" \
  -e BUNDLE_NAME="$BUNDLE_NAME" -e GIT_COMMIT="$GIT_COMMIT" \
  -e BUNDLE_IMAGE="$BUNDLE_IMAGE" -e BUILD_PYTHON="$BUILD_PYTHON" \
  -e UV_VERSION="$UV_VERSION" -e PBS_TAG="$PBS_TAG" -e PBS_PYTHON_VERSION="$PBS_PYTHON_VERSION" \
  -e NODE_VERSION="$NODE_VERSION" \
  "$BUNDLE_IMAGE" bash /work/app/scripts/offline-bundle/inner-build.sh

mv "$STAGE/out/$BUNDLE_NAME.tar.gz" "$OUT/$BUNDLE_NAME.tar.gz"
( cd "$OUT" && sha256sum "$BUNDLE_NAME.tar.gz" > "$BUNDLE_NAME.tar.gz.sha256" 2>/dev/null \
  || shasum -a 256 "$BUNDLE_NAME.tar.gz" > "$BUNDLE_NAME.tar.gz.sha256" )
echo "== done in $(( $(date +%s) - start )) s: $OUT/$BUNDLE_NAME.tar.gz ($(du -h "$OUT/$BUNDLE_NAME.tar.gz" | cut -f1))"
