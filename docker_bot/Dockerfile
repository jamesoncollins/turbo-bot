FROM python:3.12-slim-bookworm

# Only bootstrap tools belong here. setup.sh installs the checked-out dependencies.
RUN apt-get update && apt-get install -y --no-install-recommends git curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
