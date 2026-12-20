# SPDX-License-Identifier: MIT
# Docker Guard - Sandboxed tool execution container
#
# Image layout: kikolib from PyPI (pinned, in site-packages; not runtimelib) and /app/guard/entrypoint.py.

FROM python:3.12-slim

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    git \
    && rm -rf /var/lib/apt/lists/*

# The shell and git tools run here, not on the host. The mounted workspace belongs to the host user: git would
# refuse it as "dubious ownership" when the uids differ.
RUN git config --system --add safe.directory '*'

# Create non-root user
RUN useradd -m -u 1000 -s /bin/bash guarduser

# Set up workspace
WORKDIR /workspace
RUN chown guarduser:guarduser /workspace
# Copy mode: the sync manifest lives in a volume of its own here, not in the workspace the agent can see and change.
RUN mkdir -p /var/lib/rex-copy && chown guarduser:guarduser /var/lib/rex-copy

# Guard code: pinned kikolib from PyPI (same pin as scripts/kikolib_wheel.py) + guard entrypoint
RUN pip install --no-cache-dir "kikolib==0.3.1"
COPY guard/entrypoint.py guard/wsstate.py /app/guard/
COPY ai_runtime_rex/core/tools/regex_guard.py /app/guard/regex_guard.py

RUN touch /app/guard/__init__.py

# Switch to non-root user
USER guarduser

# Environment (read-only rootfs: do not try to write .pyc files)
ENV PYTHONPATH=/app
ENV PYTHONDONTWRITEBYTECODE=1
ENV GUARD_WORKSPACE=/workspace

# Health check
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python3 -c "import kikolib.http; print('OK')" || exit 1

# Entrypoint
ENTRYPOINT ["python3", "-m", "guard.entrypoint"]
