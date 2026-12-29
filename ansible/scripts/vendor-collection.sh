#!/usr/bin/env bash
# Fetch on the workstation. Only the reviewed Git tree enters the offline builder.
set -euo pipefail
if [[ ! ${COLLECTION:-} =~ ^[a-z0-9_]+\.[a-z0-9_]+$ || ! ${VERSION:-} =~ ^[0-9]+\.[0-9]+\.[0-9]+$ || ! ${COMMIT:-} =~ ^[0-9a-f]{40}$ ]]; then
    echo 'Expected COLLECTION=namespace.name VERSION=x.y.z COMMIT=<full reviewed commit SHA>' >&2
    exit 2
fi

# Ship runtime files and licenses, leaving upstream CI, test keys and example
# credentials out of the controller. Review this list when adopting new plugins.
paths=(galaxy.yml README.md meta)
case "$COLLECTION" in
    ansible.posix) paths+=(COPYING PSF-license.txt plugins) ;;
    community.general)
        paths+=(COPYING LICENSES REUSE.toml plugins/become/doas.py
                plugins/modules/archive.py plugins/doc_fragments/_attributes.py
                plugins/module_utils/_deps.py)
        ;;
    community.hashi_vault)
        paths+=(LICENSE LICENSES plugins/lookup/vault_kv2_get.py
                plugins/doc_fragments plugins/module_utils plugins/plugin_utils)
        ;;
    community.openwrt) paths+=(LICENSES REUSE.toml plugins roles) ;;
    *) echo "Review the runtime files for $COLLECTION before adding it" >&2; exit 2 ;;
esac

cache=".cache/vendor/$COLLECTION.git"
git init --quiet --bare "$cache"
git -C "$cache" fetch --depth=1 --no-tags "git@github.com:ansible-collections/$COLLECTION.git" "refs/tags/$VERSION"
if [[ $(git -C "$cache" rev-parse 'FETCH_HEAD^{commit}') != "$COMMIT" ]]; then
    echo "Tag $VERSION does not match the reviewed commit for $COLLECTION" >&2
    exit 1
fi

# Root in a rootless container maps to the workstation user.
user="$(id -u):$(id -g)"
if docker info --format '{{json .SecurityOptions}}' | grep -q 'name=rootless'; then
    user=0:0
fi
mkdir -p vendor/collections
git -C "$cache" archive --format=tar "$COMMIT" -- "${paths[@]}" |
    docker compose --env-file /dev/null -f docker-compose.check.yml run --build --rm -T --user "$user" vendor "$COLLECTION" "$VERSION" "$COMMIT"
