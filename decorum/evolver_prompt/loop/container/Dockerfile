# The proposer's container image (02 EA-48; 06 WE4.7, decision 15). It holds both coding-agent CLIs (Claude Code and
# the Codex CLI, `proposer.cli`, owner decision O-6), Node for check.sh, git and Python 3 (render_session.py), and the
# tools of the CLI's sandbox (the fallback below level `container`). It holds no project file and no key: the host mounts the workspace and passes the allow-listed
# environment at `docker run` (loop/proposer.py `container_command`).
#
#   docker build -t <proposer.container_image> decorum/evolver_prompt/loop/container
#
# The same image runs the egress forwarder (egress_forwarder.js) and the egress probe (egress_probe.js), whose code
# the host passes with `node -e`; nothing is copied in.
FROM node:22-bookworm-slim

ARG CLAUDE_CODE_VERSION=2.1.333
ARG CODEX_VERSION=0.170.0

RUN apt-get update \
 && apt-get install -y --no-install-recommends git python3 ca-certificates bubblewrap socat \
 && rm -rf /var/lib/apt/lists/* \
 && npm install -g "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" "@openai/codex@${CODEX_VERSION}" \
 && npm cache clean --force

# The host always passes --user <uid>:<gid>, -w /work and the whole command; no entrypoint wraps it.
ENTRYPOINT []
WORKDIR /work
USER node
