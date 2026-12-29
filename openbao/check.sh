#!/usr/bin/env bash
# Exercise the workstation CLI image without the deploy environment or server.
set -euo pipefail

export BAO_ADDR='' BAO_TOKEN=''
compose=(docker compose --env-file /dev/null)
"${compose[@]}" build bao
image=$("${compose[@]}" config --images bao)

# Compose reuses an existing local tag, so it must match the bundled CLI.
docker run --rm --pull never --network none --entrypoint /bin/sh "$image" -ec '
    test "$(id -un)" = openbao
    bao version | grep -F "OpenBao v$1 "
    jq --version
    openssl version
    curl --version
' sh "${image##*:}"
