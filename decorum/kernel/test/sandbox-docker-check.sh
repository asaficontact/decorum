#!/usr/bin/env bash
# Q-M1-5, second half: the sandbox's hostile-input tests inside a task image (W1.4).
#
# Runs decorum/kernel/test/sandbox.test.ts with the Node build the Pier adapter installs (24.21.0, official
# linux tarball under /opt/decorum/node, as base_forum/pier_adapter/decorum_pier/agent.py does) on a Debian
# task-image base (spike-rule-sandbox.md appendix A). Not part of the default suite (it needs Docker and the
# network for the first build); run it by hand:
#
#   bash decorum/kernel/test/sandbox-docker-check.sh            # glibc (debian:bookworm-slim)
#   bash decorum/kernel/test/sandbox-docker-check.sh alpine     # musl (alpine:3.20, unofficial musl build)
#
# The repository is mounted read-only; the container is capped at 1 GB of memory and runs the tests one at a
# time (the allocation test runs in its own child process with a 128 MB heap).
set -euo pipefail

NODE_VERSION=24.21.0
VARIANT="${1:-debian}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
TAG="decorum-sandbox-check-${VARIANT}:${NODE_VERSION}"

command -v docker >/dev/null || { echo "sandbox-docker-check: docker is not installed" >&2; exit 2; }
docker info >/dev/null 2>&1 || { echo "sandbox-docker-check: the Docker daemon is not reachable" >&2; exit 2; }

ARCH_CASE='arch=$(uname -m); case $arch in x86_64) a=x64;; aarch64|arm64) a=arm64;; esac'
case "$VARIANT" in
  debian)
    DOCKERFILE="FROM debian:bookworm-slim
SHELL [\"/bin/bash\", \"-o\", \"pipefail\", \"-c\"]
RUN apt-get -o Acquire::Retries=3 update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends ca-certificates curl xz-utils >/dev/null
RUN $ARCH_CASE; mkdir -p /opt/decorum/node && curl -fsSL https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-\$a.tar.xz | tar -xJ -C /opt/decorum/node --strip-components=1"
    ;;
  alpine)
    DOCKERFILE="FROM alpine:3.20
RUN apk add --no-cache curl xz libstdc++ ca-certificates >/dev/null
RUN $ARCH_CASE; mkdir -p /opt/decorum/node && curl -fsSL https://unofficial-builds.nodejs.org/download/release/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-\$a-musl.tar.xz | tar -xJ -C /opt/decorum/node --strip-components=1"
    ;;
  *) echo "sandbox-docker-check: unknown variant '$VARIANT' (debian | alpine)" >&2; exit 2 ;;
esac

if ! docker image inspect "$TAG" >/dev/null 2>&1; then
  echo "sandbox-docker-check: building $TAG" >&2
  printf '%s\n' "$DOCKERFILE" | docker build -q -t "$TAG" - >/dev/null
fi

docker run --rm --memory=1g --network=none -v "$ROOT:/repo:ro" -w /repo/decorum/kernel "$TAG" \
  /opt/decorum/node/bin/node --test --test-concurrency=1 --test-reporter=spec test/sandbox.test.ts
