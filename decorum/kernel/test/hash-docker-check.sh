#!/usr/bin/env bash
# Q-M3-2, the Linux half: the committed hash vectors of contracts/layouts.md 4.6 (a file with CR LF line endings, a
# file name in decomposed Unicode) and the fixture version folders hash to their committed values on Linux too.
#
# Runs the one Q-M3-2 test of decorum/kernel/test/hash.test.ts that needs no reference implementation (no python in
# the image) with the Node build the Pier adapter installs (24.21.0 under /opt/decorum/node) on a Debian task-image
# base: the image of sandbox-docker-check.sh, built here when missing. Not part of the default suite (it needs Docker
# and, for the first build, the network); run it by hand:
#
#   bash decorum/kernel/test/hash-docker-check.sh
#
# The repository is mounted read-only; the test writes its trees under the container's /tmp.
set -euo pipefail

NODE_VERSION=24.21.0
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
TAG="decorum-sandbox-check-debian:${NODE_VERSION}"

command -v docker >/dev/null || { echo "hash-docker-check: docker is not installed" >&2; exit 2; }
docker info >/dev/null 2>&1 || { echo "hash-docker-check: the Docker daemon is not reachable" >&2; exit 2; }
if ! docker image inspect "$TAG" >/dev/null 2>&1; then
  echo "hash-docker-check: $TAG is missing; building it with sandbox-docker-check.sh's Dockerfile" >&2
  printf '%s\n' "FROM debian:bookworm-slim
SHELL [\"/bin/bash\", \"-o\", \"pipefail\", \"-c\"]
RUN apt-get -o Acquire::Retries=3 update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends ca-certificates curl xz-utils >/dev/null
RUN arch=\$(uname -m); case \$arch in x86_64) a=x64;; aarch64|arm64) a=arm64;; esac; mkdir -p /opt/decorum/node && curl -fsSL https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-\$a.tar.xz | tar -xJ -C /opt/decorum/node --strip-components=1" \
    | docker build -q -t "$TAG" - >/dev/null
fi

docker run --rm --memory=1g --network=none -v "$ROOT:/repo:ro" -w /repo/decorum/kernel "$TAG" \
  /opt/decorum/node/bin/node --test --test-reporter=spec --test-name-pattern='^Q-M3-2: the committed vectors' test/hash.test.ts
