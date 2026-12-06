#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Acceptance test of the offline bundle, with no network at all:
#   1. a plain RHEL 8 compatible container started with `--network none` installs the
#      bundle and runs `onto version`, `onto doctor`, the tokenizer and kordoc (HWP + PDF);
#   2. a pgvector container on a Docker network created with `--internal` (no route out)
#      and the installed bundle: `onto setup`, `onto up`, /health 200, /ui/ 200, migrations
#      at the current version.
# Needs Docker (linux/amd64 emulation on Apple Silicon: slow). Creates and removes its own
# containers, network and volume.
set -euo pipefail

usage() {
  cat <<'USAGE'
Usage: scripts/verify-offline-bundle.sh [BUNDLE.tar.gz] [--image IMAGE]
  BUNDLE.tar.gz   default: the newest dist/ontology-*-linux-x86_64.tar.gz
  --image IMAGE   the plain Linux image to install into (default rockylinux:8, glibc 2.28)
USAGE
}

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
IMAGE="rockylinux:8"
PGIMAGE="pgvector/pgvector:pg17"
BUNDLE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --image) IMAGE=$2; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) BUNDLE=$1; shift ;;
  esac
done
[ -n "$BUNDLE" ] || BUNDLE=$(ls -t "$ROOT"/dist/ontology-*-linux-x86_64.tar.gz | head -1)
[ -f "$BUNDLE" ] || { echo "bundle not found" >&2; exit 1; }
BUNDLE=$(cd "$(dirname "$BUNDLE")" && pwd)/$(basename "$BUNDLE")

RUN=ontology-verify-$$
NET="$RUN-net"; VOL="$RUN-opt"; DB="$RUN-db"
WORK=$(mktemp -d "$ROOT/dist/.verify.XXXXXX")   # under the repo: Docker Desktop shares it
cleanup() {
  docker rm -f "$DB" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  docker volume rm "$VOL" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT

echo "== unpack $(basename "$BUNDLE") ($(du -h "$BUNDLE" | cut -f1))"
tar -xzf "$BUNDLE" -C "$WORK"
DIR=$(ls -d "$WORK"/ontology-*-linux-x86_64)
echo "unpacked size: $(du -sh "$DIR" | cut -f1)"
mkdir -p "$WORK/sample"
cp "$ROOT/samples/quickstart/documents/계약관리규정.pdf" "$ROOT/samples/quickstart/documents/사업수행계획서.hwp" "$WORK/sample/"
cp "$ROOT/samples/quickstart/documents/청구수납규정.docx" "$WORK/sample/"
VERIFY="$ROOT/scripts/offline-bundle"

start=$(date +%s)
echo "== 1/2 install and offline pieces ($IMAGE, --network none)"
docker run --rm --network none --platform linux/amd64 \
  -v "$DIR:/bundle:ro" -v "$WORK/sample:/sample:ro" -v "$VERIFY:/verify:ro" -v "$VOL:/opt/ontology" \
  "$IMAGE" sh /verify/verify-inner.sh | tee "$WORK/part1.log"
grep -q '^RESULT offline-pieces: PASS' "$WORK/part1.log"
mid=$(date +%s)

echo "== 2/2 service against pgvector on an --internal network"
docker network create --internal "$NET" >/dev/null
docker run -d --rm --name "$DB" --network "$NET" --platform linux/amd64 \
  -e POSTGRES_USER=ontology -e POSTGRES_PASSWORD=ontology -e POSTGRES_DB=ontology "$PGIMAGE" >/dev/null
for _ in $(seq 1 90); do
  docker exec "$DB" pg_isready -U ontology -d ontology >/dev/null 2>&1 && break
  sleep 2
done
docker exec "$DB" pg_isready -U ontology -d ontology >/dev/null
docker run --rm --network "$NET" --platform linux/amd64 -e POSTGRES_HOST="$DB" \
  -v "$VERIFY:/verify:ro" -v "$VOL:/opt/ontology" \
  "$IMAGE" sh /verify/verify-service.sh | tee "$WORK/part2.log"
grep -q '^RESULT service: PASS' "$WORK/part2.log"
end=$(date +%s)

echo
echo "== summary"
grep '^RESULT' "$WORK/part1.log" "$WORK/part2.log" | sed 's/^[^:]*://'
echo "RESULT sizes: bundle $(du -h "$BUNDLE" | cut -f1), unpacked $(du -sh "$DIR" | cut -f1)"
echo "RESULT timings: install+pieces $((mid - start)) s, service $((end - mid)) s"
echo "OFFLINE BUNDLE VERIFIED"
