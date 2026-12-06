#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Install Ontology from the offline bundle (Linux x86_64, glibc >= 2.28). NO network is
# used: every dependency comes from this directory. Safe to run again over the same prefix
# (upgrade): the app, the Python environment and the runtimes are replaced, the home
# (database, uploads, exports, kordoc, caches) and your ontology.env are kept.
set -euo pipefail

usage() {
  cat <<'USAGE'
Usage: ./install.sh [--prefix DIR] [--home DIR] [--help]

  --prefix DIR   install location (default /opt/ontology)
  --home DIR     data directory = ONTOLOGY_HOME (default <prefix>/home); kept on upgrade

Installs <prefix>/{app,venv,runtime,bin/onto} and prints the next steps.
USAGE
}

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
PREFIX=/opt/ontology
HOME_DIR=""
while [ $# -gt 0 ]; do
  case "$1" in
    --prefix) [ $# -ge 2 ] || { echo "--prefix needs a directory" >&2; exit 2; }; PREFIX=$2; shift 2 ;;
    --home) [ $# -ge 2 ] || { echo "--home needs a directory" >&2; exit 2; }; HOME_DIR=$2; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

# Anything that tries to reach an index or the network must fail loudly.
export UV_OFFLINE=1 PIP_NO_INDEX=1 KORDOC_OFFLINE=1 UV_NO_PROGRESS=1
export UV_PYTHON_DOWNLOADS=never
unset UV_INDEX_URL UV_EXTRA_INDEX_URL PIP_INDEX_URL PIP_EXTRA_INDEX_URL

[ "$(uname -s)" = Linux ] && [ "$(uname -m)" = x86_64 ] || {
  echo "this bundle is for Linux x86_64 (this host: $(uname -s) $(uname -m))" >&2; exit 1; }
for tool in sha256sum tar gzip; do
  command -v "$tool" >/dev/null || { echo "$tool is required (install it from your OS repositories)" >&2; exit 1; }
done
GLIBC=$( (getconf GNU_LIBC_VERSION 2>/dev/null || true) | awk '{print $2}')
if [ -n "$GLIBC" ]; then
  if [ "$(printf '%s\n2.28\n' "$GLIBC" | sort -V | head -1)" != "2.28" ]; then
    echo "glibc $GLIBC is older than 2.28 (needs RHEL 8+/Ubuntu 20.04+)" >&2; exit 1
  fi
else
  echo "warning: could not detect the glibc version (this bundle needs >= 2.28)" >&2
fi

mkdir -p "$PREFIX"
PREFIX=$(cd "$PREFIX" && pwd)
[ -n "$HOME_DIR" ] || HOME_DIR="$PREFIX/home"
mkdir -p "$HOME_DIR"
HOME_DIR=$(cd "$HOME_DIR" && pwd)

step() { printf '\n== %s\n' "$*"; }

step "verifying SHA256SUMS"
( cd "$HERE" && sha256sum --quiet -c SHA256SUMS ) || { echo "the bundle is damaged or incomplete (SHA256SUMS does not match); copy it again" >&2; exit 1; }
echo "ok: $(wc -l < "$HERE/SHA256SUMS") files"
sed -n '1,4p' "$HERE/MANIFEST"

mfield() { sed -n "s/^$1: *//p" "$HERE/MANIFEST" | head -1; }
PY_TAR=$(ls "$HERE"/runtime/cpython-*.tar.gz)
NODE_TAR=$(ls "$HERE"/runtime/node-*.tar.gz)
UV_TAR=$(ls "$HERE"/runtime/uv-*.tar.gz)

step "runtime -> $PREFIX/runtime"
RT="$PREFIX/runtime"
rm -rf "$RT.new"; mkdir -p "$RT.new/python" "$RT.new/node" "$RT.new/bin"
tar -xzf "$PY_TAR" -C "$RT.new/python" --strip-components=1
tar -xzf "$NODE_TAR" -C "$RT.new/node" --strip-components=1
tar -xzf "$UV_TAR" -C "$RT.new/bin" --strip-components=1 --wildcards '*/uv'
rm -rf "$RT"; mv "$RT.new" "$RT"
"$RT/python/bin/python3" --version
"$RT/node/bin/node" --version
"$RT/bin/uv" --version

step "application -> $PREFIX/app"
rm -rf "$PREFIX/app.new"; cp -a "$HERE/app" "$PREFIX/app.new"
rm -rf "$PREFIX/app"; mv "$PREFIX/app.new" "$PREFIX/app"

step "Python environment -> $PREFIX/venv (from wheels/, no index)"
rm -rf "$PREFIX/venv"
"$RT/bin/uv" venv --quiet --python "$RT/python/bin/python3" "$PREFIX/venv"
"$RT/bin/uv" pip install --quiet --python "$PREFIX/venv/bin/python" --offline --no-index \
  --find-links "$HERE/wheels" --no-deps --compile-bytecode -r "$HERE/wheels/requirements.txt"
# The two project packages run from app/ (as an editable install does): the code finds
# vendor/, samples/ and the web UI bundle relative to the source tree.
SITE=$("$PREFIX/venv/bin/python" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')
printf '%s\n%s\n' "$PREFIX/app" "$PREFIX/app/vendor/auto-ontology" > "$SITE/ontology-app.pth"
dist_info() { # <name> <dir-name> <pyproject>
  version=$(sed -n 's/^version = "\(.*\)"/\1/p' "$3" | head -1)
  d="$SITE/$2-$version.dist-info"
  mkdir -p "$d"
  printf 'Metadata-Version: 2.1\nName: %s\nVersion: %s\n' "$1" "$version" > "$d/METADATA"
  printf 'offline-bundle\n' > "$d/INSTALLER"
  printf 'Wheel-Version: 1.0\nGenerator: offline-bundle\nRoot-Is-Purelib: true\nTag: py3-none-any\n' > "$d/WHEEL"
  : > "$d/RECORD"
}
dist_info ontology ontology "$PREFIX/app/pyproject.toml"
dist_info auto-ontology-server auto_ontology_server "$PREFIX/app/vendor/auto-ontology/pyproject.toml"
"$RT/bin/uv" pip check --python "$PREFIX/venv/bin/python" >/dev/null 2>&1 \
  || { echo "the installed environment is inconsistent:" >&2; "$RT/bin/uv" pip check --python "$PREFIX/venv/bin/python" >&2 || true; exit 1; }

step "kordoc, OCR models and tokenizer -> $HOME_DIR"
KD="$HOME_DIR/kordoc"
mkdir -p "$KD" "$HOME_DIR/tiktoken"
if [ "$(cat "$KD/kordoc.version" 2>/dev/null || true)" = "$(cat "$HERE/kordoc/kordoc.version")" ] \
   && [ -f "$KD/node_modules/kordoc/dist/cli.js" ]; then
  echo "kordoc $(cat "$KD/kordoc.version") already in place"
else
  rm -rf "$KD/node_modules"
  cp -a "$HERE/kordoc/node_modules" "$KD/node_modules"
  cp "$HERE/kordoc/kordoc.version" "$KD/kordoc.version"
  echo "kordoc $(cat "$KD/kordoc.version") installed"
fi
mkdir -p "$KD/models"
cp -an "$HERE/kordoc/models/." "$KD/models/"
cp -an "$HERE/tiktoken/." "$HOME_DIR/tiktoken/"
mkdir -p "$HOME_DIR/exports"

step "launcher -> $PREFIX/bin/onto"
mkdir -p "$PREFIX/bin"
cat > "$PREFIX/bin/onto.new" <<LAUNCHER
#!/bin/sh
# Generated by the Ontology offline install. Defaults below can be overridden from the shell.
PREFIX="$PREFIX"
export ONTOLOGY_ENV_FILE="\${ONTOLOGY_ENV_FILE:-\$PREFIX/ontology.env}"
export ONTOLOGY_HOME="\${ONTOLOGY_HOME:-$HOME_DIR}"
export ONTOLOGY_EXPORTS_DIR="\${ONTOLOGY_EXPORTS_DIR:-\$ONTOLOGY_HOME/exports}"
export KORDOC_NODE="\${KORDOC_NODE:-\$PREFIX/runtime/node/bin/node}"
export KORDOC_MODEL_CACHE="\${KORDOC_MODEL_CACHE:-\$ONTOLOGY_HOME/kordoc/models}"
export KORDOC_OFFLINE=1 UV_OFFLINE=1 PIP_NO_INDEX=1
PATH="\$PREFIX/runtime/node/bin:\$PATH"; export PATH
exec "\$PREFIX/venv/bin/python" -m ontology "\$@"
LAUNCHER
# the same environment for the bundled Python (scripts, diagnostics): onto-python -c '...'
sed 's|^exec .*|exec "$PREFIX/venv/bin/python" "$@"|' "$PREFIX/bin/onto.new" > "$PREFIX/bin/onto-python.new"
chmod 755 "$PREFIX/bin/onto.new" "$PREFIX/bin/onto-python.new"
mv "$PREFIX/bin/onto.new" "$PREFIX/bin/onto"; mv "$PREFIX/bin/onto-python.new" "$PREFIX/bin/onto-python"
ln -sf onto "$PREFIX/bin/ontology"

step "configuration template -> $PREFIX/.env.example-offline"
cat > "$PREFIX/.env.example-offline" <<'ENVEX'
# Ontology settings for an offline server. Copy to ontology.env next to this file (the
# `onto` launcher reads <prefix>/ontology.env) and edit. Precedence: shell > this file.
# Never put this file in version control: it holds the database password.
# Every variable is documented in app/.env.example.

# --- PostgreSQL 17 with the pgvector extension (yours, on the internal network) ---
POSTGRES_HOST=db.internal.example
POSTGRES_PORT=5432
POSTGRES_USER=ontology
POSTGRES_PASSWORD=
# Catalog database; source databases are named ontology_src_<source>. The role needs
# CREATEDB (or create both databases and `CREATE EXTENSION vector` yourself).
POSTGRES_DATABASE=ontology

# --- Chat model: any OpenAI-compatible server on the internal network (vLLM, ...) ---
ONTOLOGY_CHAT_PROVIDER=openai
ONTOLOGY_OPENAI_BASE_URL=http://llm.internal.example:8000/v1
ONTOLOGY_OPENAI_API_KEY=
ONTOLOGY_OPENAI_CHAT_MODEL=
# --- Embeddings: an OpenAI-compatible endpoint (1024 dimensions expected, e.g. bge-m3) ---
ONTOLOGY_EMBED_PROVIDER=openai
ONTOLOGY_OPENAI_EMBED_MODEL=
# Ollama instead: ONTOLOGY_CHAT_PROVIDER=ollama / ONTOLOGY_EMBED_PROVIDER=ollama and
# ONTOLOGY_OLLAMA_ENDPOINT=http://ollama.internal.example:11434/v1
# (the claude / codex providers need internet access and a CLI login: not for this setup)

# --- Service ---
ONTOLOGY_PORT=7800
# The service listens on 127.0.0.1 only: publish it through your reverse proxy / gateway
# (docs/ARCHITECTURE.md "Public deployment behind a gateway").
# Accounts (sign-in); the first admin: `onto user create you@example.com --admin`.
# ONTOLOGY_AUTH=accounts
# ONTOLOGY_PUBLIC_URL=https://ontology.example.com
# Single sign-on (OIDC / SAML) variables, when your build has them: see the sign-in section
# of docs/GUIDE.md and app/.env.example.

# --- Document engine (set by the `onto` launcher; override only when you must) ---
# KORDOC_NODE=<prefix>/runtime/node/bin/node
# KORDOC_MODEL_CACHE=<home>/kordoc/models
ENVEX

step "checks (offline)"
"$PREFIX/bin/onto" version
"$PREFIX/bin/onto" doctor --skip-models || echo "(doctor reported problems above: expected until Postgres and the model server are configured)"

cat <<NEXT

Installed: $PREFIX   (home: $HOME_DIR)

Next steps
  1. cp $PREFIX/.env.example-offline $PREFIX/ontology.env   and edit it
     (Postgres DSN variables, OpenAI-compatible chat and embedding endpoints).
  2. $PREFIX/bin/onto doctor          every check with its remedy
  3. $PREFIX/bin/onto up              start the service (http://127.0.0.1:7800/ui/)
  4. Upgrade: run ./install.sh of a newer bundle with the same --prefix/--home.
Optional: add $PREFIX/bin to PATH.
NEXT
