#!/usr/bin/env bash
# The bundled Java runtime (scripts/install-runtime.js): the verified download
# for this machine's architecture, the manifest check, idempotence, and the
# replacement of a runtime that lost its execute bit, was changed or has no
# usable record. A damaged service file is a matter of the release.
set -euo pipefail
cd "$(dirname "$0")/../.."
export TIANAI_ALLOW_SYSTEM_JAVA=
java=.runtime/jre/bin/java
npm run setup
node scripts/check-runtime.js
test -f .runtime/jre.manifest.json
# A second run keeps the installed runtime as it is.
before=$(stat -c %i "$java")
grep -q 'Java runtime ready' <<<"$(npm run setup)"
test "$(stat -c %i "$java")" = "$before"
# What BaoTa's permission reset does: detected, and replaced from the
# verified archive by the next setup, never repaired in place.
chmod 600 "$java"
if node scripts/check-runtime.js; then
  echo 'check-runtime accepted a Java without its execute bit' >&2
  exit 1
fi
npm run setup
node scripts/check-runtime.js
test "$(stat -c %a "$java")" = 755
# A changed file of the same size fails the integrity check.
release=.runtime/jre/release
printf '%s' "$(tr 'A-Za-z' 'B-ZAb-za' < "$release")" > "$release.tmp"
truncate -s "$(stat -c %s "$release")" "$release.tmp"
mv "$release.tmp" "$release"
if node scripts/check-runtime.js; then
  echo 'check-runtime accepted a changed runtime' >&2
  exit 1
fi
npm run setup
node scripts/check-runtime.js
# A record that names no files proves nothing.
echo '{"version":1,"files":{}}' > .runtime/jre.manifest.json
code=0
node scripts/check-runtime.js || code=$?
test "$code" = 1
npm run setup
node scripts/check-runtime.js
# Another Java runtime does not bring the service file back: both say so with a
# status of their own, and the runtime stays as it is.
sums=$(mktemp)
cp -p runtime/SHA256SUMS "$sums"
trap 'cp -p "$sums" runtime/SHA256SUMS; rm -f "$sums"' EXIT
: > runtime/SHA256SUMS
before=$(stat -c %i "$java")
code=0
node scripts/check-runtime.js || code=$?
test "$code" = 2
code=0
npm run setup || code=$?
test "$code" = 65
test "$(stat -c %i "$java")" = "$before"
cp -p "$sums" runtime/SHA256SUMS
node scripts/check-runtime.js
echo 'Bundled Java runtime: install, integrity and replacement verified'
