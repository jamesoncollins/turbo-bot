#!/usr/bin/env bash
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

# No revision means a full container startup. Compare commits on hot updates.
previous=${1:-}
changed() {
    [[ -z "$previous" ]] || ! git diff --quiet "$previous" HEAD -- "$1"
}

if changed pkglist; then
    mapfile -t packages < <(awk '{sub(/#.*/, ""); for (i=1; i<=NF; i++) print $i}' pkglist)
    if (( ${#packages[@]} )); then
        apt-get update
        DEBIAN_FRONTEND=noninteractive apt-get install -y "${packages[@]}"
    fi
fi

if changed requirements.txt; then
    python3 -m pip install -r requirements.txt
fi
