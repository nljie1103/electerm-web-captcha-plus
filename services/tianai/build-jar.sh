#!/bin/sh
# Rebuild runtime/tianai-service.jar reproducibly in a pinned Maven image.
#
#   services/tianai/build-jar.sh           rebuild, replace the JAR and SHA256SUMS
#   services/tianai/build-jar.sh --check   rebuild and require the committed digest
#
# The image digest pins Maven and the JDK; pom.xml pins every plugin and
# project.build.outputTimestamp fixes entry timestamps, so the same sources
# always produce the same bytes. Maven verifies dependency checksums (-C).
set -eu

image='maven:3.9.16-eclipse-temurin-21-noble@sha256:99e61abcff91a9b1333463bd8451fb18495d6eba9250ac66a338b518f8278320'
check=0
case "${1:-}" in
  '') ;;
  --check) check=1 ;;
  *) echo "usage: $0 [--check]" >&2; exit 2 ;;
esac

root=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT HUP INT TERM
cp -R "$root/services/tianai/pom.xml" "$root/services/tianai/src" "$work/"

docker run --rm -u "$(id -u):$(id -g)" -e HOME=/build -e MAVEN_CONFIG=/build/.m2 -v "$work:/build" -w /build "$image" \
  mvn -B -q -C -Dmaven.repo.local=/build/.m2 -DskipTests package

built="$work/target/tianai-service-1.0.0.jar"
digest=$(sha256sum "$built" | cut -d' ' -f1)
expected=$(cut -d' ' -f1 "$root/runtime/SHA256SUMS")
if [ "$check" = 1 ]; then
  if [ "$digest" != "$expected" ]; then
    echo "Tianai JAR is not reproducible: built $digest, committed $expected" >&2
    exit 1
  fi
  echo "Tianai JAR reproduced: $digest"
else
  cp "$built" "$root/runtime/tianai-service.jar"
  printf '%s  tianai-service.jar\n' "$digest" > "$root/runtime/SHA256SUMS"
  echo "Tianai JAR rebuilt: $digest"
fi
