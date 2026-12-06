#!/bin/sh
# SPDX-License-Identifier: MIT
# Runs inside the NO-ROUTE container after verify-inner.sh: starts the service against a
# pgvector container on the same internal Docker network, checks /health, /ui/ and the
# migration version. $POSTGRES_HOST is the database container's name.
set -eu
PREFIX=${PREFIX:-/opt/ontology}
ONTO="$PREFIX/bin/onto"
cat > "$PREFIX/ontology.env" <<ENV
POSTGRES_HOST=${POSTGRES_HOST}
POSTGRES_PORT=5432
POSTGRES_USER=ontology
POSTGRES_PASSWORD=ontology
POSTGRES_DATABASE=ontology
ONTOLOGY_CHAT_PROVIDER=openai
ONTOLOGY_EMBED_PROVIDER=openai
ONTOLOGY_OPENAI_BASE_URL=http://llm.invalid:8000/v1
ONTOLOGY_OPENAI_CHAT_MODEL=m
ONTOLOGY_OPENAI_EMBED_MODEL=e
ONTOLOGY_PORT=7800
ENV
echo "RESULT route-out: $(getent hosts pypi.org >/dev/null 2>&1 && echo REACHABLE || echo none)"
"$ONTO" doctor --skip-models > /tmp/doctor2.txt 2>&1 || true
cat /tmp/doctor2.txt
grep '^postgres ' /tmp/doctor2.txt | grep -q ' OK ' || { echo "RESULT postgres: FAIL"; exit 1; }
"$ONTO" setup --skip-models > /tmp/setup.log 2>&1 || { cat /tmp/setup.log; echo "RESULT setup: FAIL"; exit 1; }
cat /tmp/setup.log
"$ONTO" up > /tmp/up.log 2>&1 || { cat /tmp/up.log; tail -50 "$PREFIX/home"/logs/*.log 2>/dev/null; echo "RESULT up: FAIL"; exit 1; }
tail -8 /tmp/up.log
code() { "$PREFIX/bin/onto-python" -c '
import sys, urllib.request
try:
    r = urllib.request.urlopen(sys.argv[1], timeout=20); print(r.status)
except Exception as e:
    print(getattr(e, "code", e))' "$1"; }
H=$(code http://127.0.0.1:7800/health)
U=$(code http://127.0.0.1:7800/ui/)
echo "RESULT /health: $H"
echo "RESULT /ui/: $U"
"$ONTO" doctor --skip-models > /tmp/doctor3.txt 2>&1 || true
grep '^alembic ' /tmp/doctor3.txt | tee /tmp/alembic.txt || true
grep -q ' OK ' /tmp/alembic.txt || { cat /tmp/doctor3.txt; false; } || { echo "RESULT migrations: FAIL (alembic not at head)"; exit 1; }
echo "RESULT alembic: $(cat /tmp/alembic.txt)"
"$PREFIX/bin/onto-python" - <<'PY'
import os, sqlite3
from ontology.store.db import MIGRATIONS
db = "/opt/ontology/home/ontology.db"
got = sqlite3.connect(db).execute("select max(version) from schema_version").fetchone()[0]
want = MIGRATIONS[-1][0]
assert got == want, (got, want)
print(f"RESULT store schema: v{got} (current v{want})")
PY
"$ONTO" down > /tmp/down.log 2>&1 || true
[ "$H" = 200 ] && [ "$U" = 200 ] || { echo "RESULT service: FAIL"; exit 1; }
echo "RESULT service: PASS"
