#!/bin/sh
# SPDX-License-Identifier: MIT
# Runs inside a plain Linux container with NO network (see ../verify-offline-bundle.sh):
# installs the bundle, then exercises the offline pieces. Prints "RESULT ..." lines.
set -eu
BUNDLE=/bundle           # the unpacked bundle (read-only)
SAMPLE=/sample           # a directory with sample documents
PREFIX=${PREFIX:-/opt/ontology}
export LC_ALL=C.UTF-8 2>/dev/null || true

now() { date +%s; }
t0=$(now)
echo "RESULT network: $(getent hosts pypi.org >/dev/null 2>&1 && echo REACHABLE || echo none)"
"$BUNDLE/install.sh" --prefix "$PREFIX" > /tmp/install.log 2>&1 || { cat /tmp/install.log; echo "RESULT install: FAIL"; exit 1; }
tail -25 /tmp/install.log
echo "RESULT install: ok ($(( $(now) - t0 )) s)"
ONTO="$PREFIX/bin/onto"

echo "RESULT version: $("$ONTO" version)"

"$ONTO" doctor --skip-models > /tmp/doctor.txt 2>&1 || true
cat /tmp/doctor.txt
for check in tokenizer node kordoc "ocr models"; do
  line=$(grep "^$check " /tmp/doctor.txt || true)
  case "$line" in
    *" OK "*) echo "RESULT doctor $check: OK" ;;
    *) echo "RESULT doctor $check: NOT OK ($line)"; exit 1 ;;
  esac
done
grep -q '^postgres .*FAIL' /tmp/doctor.txt && echo "RESULT doctor postgres: FAIL as expected (no database here)"

"$PREFIX/bin/onto-python" - <<'PY'
import os, socket
from ontology.unstructured import chunker

def deny(*a, **k):
    raise AssertionError("network access attempted")
socket.socket.connect = deny  # any attempt to download the tokenizer fails loudly
text = "계약은 서면으로 체결한다. " * 200 + "Payment is due within 30 days. " * 200
n = chunker.count_tokens(text)
assert n > 500, n
print(f"RESULT tokenizer: counted {n} tokens, cache dir {os.environ['TIKTOKEN_CACHE_DIR']}")
PY

cp "$SAMPLE"/* /tmp/ 2>/dev/null || true
for doc in "$SAMPLE"/*; do
  name=$(basename "$doc")
  t=$(now)
  out=$("$PREFIX/bin/onto-python" - "$doc" <<'PY'
import sys
from pathlib import Path
from ontology.config import Settings
from ontology.unstructured import kordoc
engine = kordoc.resolve_engine(Settings.from_env().home)
data = kordoc.parse_json(engine, Path(sys.argv[1]))
md = data.get("markdown", "")
assert len(md.strip()) > 50, "no text extracted"
print(len(md), data.get("pageCount"), md.strip().splitlines()[0][:60])
PY
  ) || { echo "RESULT kordoc $name: FAIL"; exit 1; }
  echo "RESULT kordoc $name: ok chars/pages/first-line = $out ($(( $(now) - t )) s)"
done
echo "RESULT offline-pieces: PASS ($(( $(now) - t0 )) s total)"
