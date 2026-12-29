#!/usr/bin/env bash
# Runs in a disposable, network-isolated container with the deploy image's collections.
set -euo pipefail
export PATH="/opt/venv/bin:$PATH"

ansible --version
python -B -m unittest discover -s tests -p 'test_vendor.py' -v

# Syntax checks do not evaluate lookups or load become plugins. Load their
# documentation explicitly to check resolution and requires_ansible metadata,
# without executing plugins or contacting OpenBao/SSH targets.
check_plugins() {
    local plugin_type=$1
    local docs
    shift
    # ansible-doc only warns (exit 0) for missing plugins. Check its JSON too.
    # Preserve loader errors instead of masking them with a JSON traceback.
    docs=$(ansible-doc --json --type "$plugin_type" "$@") || return
    python -c '
import json
import sys

docs = json.load(sys.stdin)
missing = [name for name in sys.argv[1:] if not docs.get(name)]
if missing:
    sys.exit("Missing plugins: " + ", ".join(missing))
' "$@" <<< "$docs"
}

check_plugins module ansible.posix.authorized_key ansible.posix.mount
# The gaming archive tasks are dynamically included, so syntax checks miss
# this redirect from ansible-core to community.general.archive.
check_plugins module ansible.builtin.archive
check_plugins module community.openwrt.copy community.openwrt.service community.openwrt.uci
check_plugins become community.general.doas
check_plugins lookup community.hashi_vault.vault_kv2_get

ansible-playbook --syntax-check playbooks/*.yml

# Exercise template evaluation too: Core upgrades can pass syntax checks while
# changing lookup/templating behavior. This play uses only local fixture data.
ansible-playbook -i localhost, tests/runtime.yml
