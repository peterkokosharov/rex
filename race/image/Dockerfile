# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
#
# One box image for all runtimes: Claude Code (npm), goose (release binary), rex (this repository's HEAD).
# Build with `python3 race.py build` (it writes rex.tar and rex-commit.txt here first).
# Nothing in here observes the agents: usage logging, memory sampling and snapshots happen on the host.
FROM docker.io/library/python:3.12-slim

# Pinned versions (change here, rebuild, and record the change in the report notes).
ARG CLAUDE_CODE_VERSION=2.1.333
ARG GOOSE_VERSION=v1.61.1
ARG NODE_VERSION=v22.23.5

RUN apt-get update \
 && apt-get install -y --no-install-recommends git curl ca-certificates xz-utils bzip2 procps coreutils \
    libdbus-1-3 libxcb1 \
 && rm -rf /var/lib/apt/lists/*

# Node (Claude Code needs >= 22; Debian ships 20) from nodejs.org, then the Claude Code CLI from npm
RUN case "$(uname -m)" in x86_64) A=x64 ;; aarch64) A=arm64 ;; *) echo "unsupported arch" >&2; exit 1 ;; esac \
 && curl -fsSL "https://nodejs.org/dist/${NODE_VERSION}/node-${NODE_VERSION}-linux-${A}.tar.xz" \
    | tar -xJ -C /usr/local --strip-components=1 \
 && node --version \
 && npm install -g "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" && npm cache clean --force

# goose CLI binary
RUN case "$(uname -m)" in x86_64) G=x86_64 ;; aarch64) G=aarch64 ;; *) echo "unsupported arch" >&2; exit 1 ;; esac \
 && curl -fsSL -o /tmp/goose.tar.gz \
      "https://github.com/aaif-goose/goose/releases/download/${GOOSE_VERSION}/goose-${G}-unknown-linux-gnu.tar.gz" \
 && mkdir -p /tmp/goose && tar -xzf /tmp/goose.tar.gz -C /tmp/goose \
 && find /tmp/goose -type f -name goose -exec install -m 0755 {} /usr/local/bin/goose \; \
 && rm -rf /tmp/goose /tmp/goose.tar.gz && goose --version

# rex at a fixed commit (rex.tar = git archive of this repository, commit in rex-commit.txt)
COPY rex.tar rex-commit.txt /opt/rex/
RUN cd /opt/rex && tar -xf rex.tar && rm rex.tar \
 && pip install --no-cache-dir "kikolib>=0.3.1,<0.4" "py-vision-free>=1.0.1,<2"
ENV PYTHONPATH=/opt/rex

# rex settings: a pre_tool hook that allows (non-interactive rex cannot ask; the box is throwaway)
COPY allow.py config.yaml /opt/rex-config/
RUN mkdir -p /work && useradd -m -u 1000 dev && chown dev /work

USER dev
WORKDIR /work
# The model endpoint (ANTHROPIC_BASE_URL, OPENAI_HOST, rex --base-url) is set per call by the harness.
ENV HOME=/home/dev \
    DISABLE_AUTOUPDATER=1 \
    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 \
    ANTHROPIC_AUTH_TOKEN=sk-dummy-key \
    GOOSE_PROVIDER=openai \
    OPENAI_BASE_PATH=v1/chat/completions \
    OPENAI_API_KEY=sk-dummy-key \
    GOOSE_MODE=auto \
    GOOSE_DISABLE_KEYRING=1 \
    GOOSE_TELEMETRY_ENABLED=false \
    GOOSE_CLI_MIN_PRIORITY=0.0 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
CMD ["sleep", "infinity"]
