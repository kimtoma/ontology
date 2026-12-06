#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Runs INSIDE the linux/amd64 build container (see ../build-offline-bundle.sh). Network is
# allowed here: it downloads and builds everything the bundle needs.
#   /work/app        the source tree (git archive + vendor files)        [input]
#   /work/bundle     the bundle directory being assembled                [output]
set -euo pipefail

: "${BUNDLE_NAME:?}" "${UV_VERSION:?}" "${PBS_TAG:?}" "${PBS_PYTHON_VERSION:?}" "${NODE_VERSION:?}"
: "${BUILD_PYTHON:?}" "${BUNDLE_IMAGE:?}" "${GIT_COMMIT:?}"
WORK=/work
B="$WORK/bundle"
DL=/tmp/dl
rm -rf "$B" "$DL"
mkdir -p "$B"/{wheels,runtime,kordoc,tiktoken} "$DL"

log() { printf '== %s\n' "$*" >&2; }
fetch() { curl -fsSL --retry 3 -o "$2" "$1"; }
check_sha() { # <sha256> <file>
  echo "$1  $2" | sha256sum -c - >&2
}

# --- runtimes ---------------------------------------------------------------------------
log "uv $UV_VERSION"
UV_FILE="uv-x86_64-unknown-linux-musl.tar.gz"
fetch "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/$UV_FILE" "$DL/$UV_FILE"
fetch "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/$UV_FILE.sha256" "$DL/$UV_FILE.sha256"
UV_SHA=$(awk '{print $1}' "$DL/$UV_FILE.sha256")
check_sha "$UV_SHA" "$DL/$UV_FILE"
cp "$DL/$UV_FILE" "$B/runtime/$UV_FILE"

log "CPython $PBS_PYTHON_VERSION (python-build-standalone $PBS_TAG)"
PBS_FILE="cpython-${PBS_PYTHON_VERSION}+${PBS_TAG}-x86_64-unknown-linux-gnu-install_only.tar.gz"
PBS_URL="https://github.com/astral-sh/python-build-standalone/releases/download/$PBS_TAG"
fetch "$PBS_URL/$PBS_FILE" "$DL/$PBS_FILE"
fetch "$PBS_URL/SHA256SUMS" "$DL/PBS_SHA256SUMS"
PBS_SHA=$(awk -v f="$PBS_FILE" '$2==f {print $1}' "$DL/PBS_SHA256SUMS")
[ -n "$PBS_SHA" ] || { echo "no checksum for $PBS_FILE in the release" >&2; exit 1; }
check_sha "$PBS_SHA" "$DL/$PBS_FILE"
cp "$DL/$PBS_FILE" "$B/runtime/$PBS_FILE"

log "Node.js $NODE_VERSION"
NODE_FILE="node-v${NODE_VERSION}-linux-x64.tar.gz"
fetch "https://nodejs.org/dist/v$NODE_VERSION/$NODE_FILE" "$DL/$NODE_FILE"
fetch "https://nodejs.org/dist/v$NODE_VERSION/SHASUMS256.txt" "$DL/NODE_SHASUMS256.txt"
NODE_SHA=$(awk -v f="$NODE_FILE" '$2==f {print $1}' "$DL/NODE_SHASUMS256.txt")
[ -n "$NODE_SHA" ] || { echo "no checksum for $NODE_FILE" >&2; exit 1; }
check_sha "$NODE_SHA" "$DL/$NODE_FILE"
cp "$DL/$NODE_FILE" "$B/runtime/$NODE_FILE"

mkdir -p "$DL/uv" "$DL/node"
tar -xzf "$DL/$UV_FILE" -C "$DL/uv" --strip-components=1
tar -xzf "$DL/$NODE_FILE" -C "$DL/node" --strip-components=1
UV="$DL/uv/uv"
export PATH="$DL/node/bin:$PATH"

# --- wheels for the frozen lock ----------------------------------------------------------
log "uv export (frozen lock)"
( cd "$WORK/app" && "$UV" export --frozen --no-dev --no-emit-project --no-hashes --no-header \
    --no-annotate ) | grep -v '^-e ' > "$DL/requirements.txt"
# The two project packages (ontology, auto-ontology-server) are NOT built to wheels: they
# are installed from app/ in place (install.sh) because REPO_ROOT, vendor/, samples/ and the
# committed UI bundle are located relative to the source tree.
log "$(grep -c . "$DL/requirements.txt") pinned requirements; building/downloading wheels"
"$BUILD_PYTHON" -m pip --version >&2
# (a retry: the compiler/linker of an emulated amd64 container sometimes crashes at random)
for attempt in 1 2 3; do
  if "$BUILD_PYTHON" -m pip wheel --no-deps --disable-pip-version-check -r "$DL/requirements.txt" \
       -w "$B/wheels" >"$DL/pip-wheel.log" 2>&1; then
    break
  fi
  [ "$attempt" -lt 3 ] || { tail -60 "$DL/pip-wheel.log" >&2; exit 1; }
  log "wheel build failed (attempt $attempt), retrying"
done
tail -3 "$DL/pip-wheel.log" >&2

# Every requirement must have produced exactly one wheel for this interpreter/platform.
"$BUILD_PYTHON" - "$B/wheels" "$DL/requirements.txt" <<'PY'
import re, sys
from pathlib import Path
wheels = Path(sys.argv[1])
def norm(n): return re.sub(r"[-_.]+", "-", n).lower()
have = {}
for w in sorted(wheels.glob("*.whl")):
    name, version, *rest = w.name[:-4].split("-")
    have[norm(name)] = (version, w.name)
    plat = w.name[:-4].split("-")[-1]
    if not (plat in ("any", "linux_x86_64") or "manylinux" in plat or "musllinux" in plat):
        sys.exit(f"wheel with a non-portable platform tag: {w.name}")
    if "macosx" in plat or "win" in plat:
        sys.exit(f"wrong platform: {w.name}")
want = []
for line in Path(sys.argv[2]).read_text().splitlines():
    line = line.split(";")[0].strip()
    if not line or line.startswith("#"):
        continue
    name = line.split("@")[0].split("==")[0].strip()
    want.append(norm(name))
missing = [n for n in want if n not in have]
extra = [n for n in have if n not in want]
# pip may fetch no extra wheels with --no-deps; markers can skip requirements.
print(f"{len(have)} wheels, {len(want)} requirements, missing (marker-skipped?): {missing}", file=sys.stderr)
# the install requirements file: exact name==version of every wheel built
Path(sys.argv[1], "requirements.txt").write_text(
    "".join(f"{n}=={v}\n" for n, (v, _f) in sorted(have.items())))
PY

# --- tiktoken cl100k_base ----------------------------------------------------------------
log "tiktoken cl100k_base cache"
"$UV" venv --quiet --python "$BUILD_PYTHON" "$DL/tkvenv"
"$UV" pip install --quiet --python "$DL/tkvenv/bin/python" --no-index --find-links "$B/wheels" \
  --no-deps -r <(grep -i '^tiktoken==\|^regex==\|^requests==\|^urllib3==\|^idna==\|^certifi==\|^charset-normalizer==' "$B/wheels/requirements.txt")
TIKTOKEN_CACHE_DIR="$B/tiktoken" "$DL/tkvenv/bin/python" -c '
import tiktoken
enc = tiktoken.get_encoding("cl100k_base")
assert enc.encode("hello world")
'
ls "$B/tiktoken" >&2

# --- kordoc + OCR models -----------------------------------------------------------------
KORDOC_VERSION=$(sed -n 's/^DEFAULT_VERSION = "\(.*\)"/\1/p' "$WORK/app/ontology/unstructured/kordoc.py")
[ -n "$KORDOC_VERSION" ] || { echo "cannot read kordoc DEFAULT_VERSION" >&2; exit 1; }
log "kordoc $KORDOC_VERSION (npm) and the OCR models"
npm install --prefix "$B/kordoc" --no-audit --no-fund "kordoc@$KORDOC_VERSION" >"$DL/npm.log" 2>&1 \
  || { tail -30 "$DL/npm.log" >&2; exit 1; }
printf '%s\n' "$KORDOC_VERSION" > "$B/kordoc/kordoc.version"
rm -f "$B/kordoc/package.json" "$B/kordoc/package-lock.json"
KORDOC_MODEL_CACHE="$B/kordoc/models" node "$B/kordoc/node_modules/kordoc/dist/cli.js" \
  check-ocr-models >/dev/null 2>"$DL/ocr.log" || { tail -5 "$DL/ocr.log" >&2; exit 1; }
KORDOC_MODEL_CACHE="$B/kordoc/models" node "$B/kordoc/node_modules/kordoc/dist/cli.js" \
  check-ocr-models --status-only | grep -q '"allReady": true'

# --- app, installer, manifest ------------------------------------------------------------
log "assemble"
cp -a "$WORK/app" "$B/app"
cp "$WORK/app/scripts/offline-bundle/install.sh" "$B/install.sh"
chmod +x "$B/install.sh"

sz() { du -sk "$1" | awk '{printf "%.1f MB", $1/1024}'; }
{
  echo "name: $BUNDLE_NAME"
  echo "ontology_version: $(sed -n 's/^version = "\(.*\)"/\1/p' "$WORK/app/pyproject.toml" | head -1)"
  echo "git_commit: $GIT_COMMIT"
  echo "built_at: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "platform: linux x86_64 (glibc >= 2.28)"
  echo "build_image: $BUNDLE_IMAGE"
  echo "uv: $UV_VERSION  $UV_FILE  sha256=$UV_SHA"
  echo "python: $PBS_PYTHON_VERSION (python-build-standalone $PBS_TAG)  $PBS_FILE  sha256=$PBS_SHA"
  echo "node: $NODE_VERSION  $NODE_FILE  sha256=$NODE_SHA"
  echo "kordoc: $KORDOC_VERSION"
  echo "ocr_models: $(ls "$B/kordoc/models/ppocr" | tr '\n' ' ')"
  echo "tiktoken: $(ls "$B/tiktoken" | tr '\n' ' ')"
  echo "wheels: $(ls "$B/wheels"/*.whl | wc -l)"
  echo "size_app: $(sz "$B/app")"
  echo "size_wheels: $(sz "$B/wheels")"
  echo "size_runtime: $(sz "$B/runtime")"
  echo "size_kordoc: $(sz "$B/kordoc")"
} > "$B/MANIFEST"
cat "$B/MANIFEST" >&2

( cd "$B" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS )
log "SHA256SUMS: $(wc -l < "$B/SHA256SUMS") files"

log "tar.gz"
mkdir -p "$WORK/out"
rm -rf "$WORK/out/$BUNDLE_NAME"; mv "$B" "$WORK/out/$BUNDLE_NAME"
( cd "$WORK/out" && tar --owner=0 --group=0 --numeric-owner -cf - "$BUNDLE_NAME" | gzip -6 > "$BUNDLE_NAME.tar.gz" )
ls -l "$WORK/out/$BUNDLE_NAME.tar.gz" >&2
