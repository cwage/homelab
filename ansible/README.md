# ansible — host configuration

Ansible roles and playbooks for configuring all homelab hosts: Proxmox hypervisor, OpenBSD firewall, DNS server, Docker container host, NAS, and VPS instances. All operations run inside Docker containers.

## Setup

Ansible reads credentials from the root `.env` file (shared with OpenTofu). See the root [README](../README.md) getting-started section for initial `.env` setup.

```bash
make init          # set UID/GID in .env for Docker user mapping
make build         # build the controller with vendored collections
make ping          # test connectivity to all hosts
```

### SSH keys

Two separate key directories:

- **`keys/`** — Deploy key for Ansible automation (`keys/deploy` private, `keys/deploy.pub` public). The private key is gitignored.
- **`inventories/keys/`** — User SSH public keys deployed to hosts via the `users` role.

## Common commands

```bash
make ping                     # test connectivity
make firewall                 # configure fw1 (pf, DHCP, Unbound, WireGuard)
make firewall-check           # dry-run firewall
make wap                      # configure the OpenWrt access point
make wap-check                # dry-run access point
make containers               # configure containers host (Docker, GPU, certs, stacks)
make proxmox                  # configure pve1 (users, NFS mounts)
make felix                    # configure VPS
make gaming                   # provision game servers
make all                      # apply all standard playbooks (use sparingly)
make run PLAY=playbooks/firewall.yml LIMIT=fw1 OPTS="--check --diff"
make adhoc HOSTS=pve1 MODULE=shell ARGS='uptime'
make sh                       # interactive shell in Ansible container
```

Run `make help` for the full list.

## Validation and collection updates

From the repo root:

```bash
make ansible-check             # same collection and syntax checks as CI
make ansible-build             # rebuild the local deploy controller
```

`requirements.yml` pins every collection to an exact version. Renovate's
`ansible-galaxy` manager parses those pins and checks numeric `X.Y.Z` tags
on the same `ansible-collections/<name>` GitHub repositories used by the
vendor script. This keeps a Galaxy outage from aborting the entire Renovate
run. Minor and patch updates share a weekly PR. Major updates wait for
[dashboard approval](https://github.com/cwage/homelab/issues/307).

Renovate proposes pins only. [Refresh the reviewed archives and manifest](#refreshing-a-collection)
on the same PR before merging.
The image build checks those pins against `vendor/manifest.json`, verifies
each archive's SHA-256 and embedded identity and installs the local archives
with networking disabled. CI and deployment use the image's copy in
`/opt/ansible/collections`. An old workstation `collections/` directory is
outside the search path. The base image, Debian packages and Python runtime
still require network access on a cold build.

`requirements.txt` separately pins the controller runtime (Ansible Core 2.21.4
and `hvac`), also tracked by Renovate. The Dockerfile uses Debian trixie for
Python 3.13. Core 2.21 supports controller Python 3.12–3.14 and target Python
3.9–3.14; the firewall and NAS roles use raw SSH commands without remote Python.
See the [Core support matrix](https://docs.ansible.com/projects/ansible/latest/reference_appendices/release_and_maintenance.html#ansible-core-support-matrix).

Core's X.Y releases can introduce breaking changes even though Renovate calls
them minor updates. Review the relevant
[porting guides](https://docs.ansible.com/projects/ansible/latest/porting_guides/core_porting_guides.html),
particularly the stricter conditionals and templating introduced in 2.19.
Renovate keeps Core patch updates separate from X.Y upgrades.

The collection pins remain separate. Review each collection upgrade independently.
`community.general` 13.x requires Core 2.18+ and `community.hashi_vault` 7.x
requires Core 2.17+. After merging a runtime prerequisite, request a rebase on
the collection PRs so CI tests them against the new runtime.

`make ansible-check` builds from the same Dockerfile as the deploy container,
checks the installed versions and paths, exercises rejection of broken bundles,
checks the modules, lookup and become plugins used here, and syntax-checks all playbooks.
It checks the firewall's `doas` prompt and pipelining defaults, renders firewall
templates with fixture data and creates and reads a gzip tarball using the
gaming role's archive module. The OpenBao KV v2 lookup runs against a mock
`hvac` client to check the request options, returned data and handling of
denied or missing paths. These checks run inside the isolated container.
Unsupported `requires_ansible` metadata fails the check. It bypasses the
OpenBao preflight and needs no `.env`, SSH key, or running homelab. The check
runs with networking disabled and mounts the playbooks, roles, tests, host
inventory, vendor inputs and validation configuration read-only.

These checks leave host tasks, live OpenBao authentication and secret reads,
dynamic task includes and host-specific variables untested.
Relevant host dry runs and manual review are still needed before deploying an update.

After pulling runtime or collection changes, rebuild the deploy image with
`make ansible-build`. The legacy `make ansible-galaxy` target also rebuilds
the controller. The disposable CI image is separate from the deploy image.

### Refreshing a collection

These archives contain the runtime files selected in
[`scripts/vendor-collection.sh`](scripts/vendor-collection.sh), along with
upstream metadata, READMEs and licenses. The selection excludes upstream test
credentials and unrelated examples. It includes the POSIX and OpenWrt plugins,
OpenWrt roles, the `community.general.doas` become plugin, the
`community.general.archive` module used by `ansible.builtin.archive`, and the
`community.hashi_vault.vault_kv2_get` lookup with its supporting code. When
adding another plugin, check the file list, update the plugin checks and
refresh its archive even if the version stays the same.

Only maintainers updating the bundle need this step. Review the release and
the changes since the previous pin in the upstream `ansible-collections`
GitHub repository. Check the tag signature and underlying commit against the
release PR or maintainer announcement. For an unsigned tag, verify the commit
and corroborate its identity independently. Stop on any discrepancy.

Set the reviewed version in `requirements.yml` or use the Renovate branch
that already proposes it. From the repo root, supply the matching tag and full
reviewed commit ID. This example rebuilds the OpenWrt collection.

```bash
make ansible-vendor COLLECTION=community.openwrt VERSION=1.13.0 COMMIT=86a886f90e357740f0caf0ef4108fc2022020e7c
```

The helper fetches the tag over SSH into an ignored bare Git cache and checks
that it resolves to the supplied commit. It streams a Git archive to an offline
container running the pinned controller. The container checks upstream metadata,
builds a collection with `ansible-galaxy collection build` and records the
repository, commit, version, builder version and archive SHA-256 in the manifest.
It rejects newly declared collection dependencies for explicit review.
Git credentials and deployment secrets stay outside the container.

The reduced `community.general` 13.x bundle omits the OpenNebula inventory
plugin and [its inventory filtering dependency](https://github.com/ansible-collections/community.general/pull/12302).
The builder removes only the reviewed `community.library_inventory_filtering_v1 >=1.0.0`
declaration from the temporary source metadata. It rejects other constraints
and additional dependencies. It also stops if the selected plugins include an
inventory plugin or reference the library. The installer still rejects any
archive with collection dependencies.

For a version bump, remove the superseded archive from `vendor/collections/`
after reviewing the replacement. Repeat for each changed pin. Check license
files and review the archive contents alongside the manifest. Archive timestamps
can change the digest on a rebuild. The recorded checksum protects the reviewed
bytes during installation. Run `make ansible-check` and include the pins,
manifest and archive changes together in the PR.

## Inventory

Hosts and groups defined in `inventories/hosts.yml`. Group variables in `inventories/group_vars/`, host-specific overrides in `inventories/host_vars/`.

| Group | Hosts | Playbook |
|-------|-------|----------|
| `proxmox` | pve1 | `playbooks/proxmox.yml` |
| `openbsd_firewalls` | fw1 | `playbooks/firewall.yml` |
| `openwrt_aps` | wap | `playbooks/wap.yml` |
| `linode_vps` | felix | `playbooks/vps.yml` |
| `gaming_servers` | gaming1 | `playbooks/gaming.yml` |

`portanas` (Synology NAS) is a standalone host managed via `playbooks/nas.yml`.

## Roles

| Role | Description |
|------|-------------|
| `users` | System users, SSH keys, sudo, home directories |
| `openbsd_firewall` | pf, dhcpd, unbound, resolv.conf (OpenBSD, raw module) |
| `wireguard_server` | WireGuard VPN on OpenBSD |
| `openwrt_ap` | OpenWrt dumb access point: SSH keys, identity, Wi-Fi (`community.openwrt`, no Python) |
| `gpu_passthrough` | VFIO/IOMMU on Proxmox for PCI passthrough |
| `dns_client` | /etc/resolv.conf configuration |
| `packages` | System packages from variable list |
| `custom_packages` | Custom .deb packages (tinyfugue) |
| `nfs_mounts` | Client-side NFS mount configuration |
| `synology_nfs` | Manage NFS shares on Synology DSM via SSH |
| `proxmox_certs` | Deploy wildcard TLS cert to Proxmox |
| `nginx` | Install nginx, manage www-data group |
| `hostname` | Set hostname and /etc/hosts |
| `system` | Hostname, /etc/hosts, SSH socket config |
| `gaming_server` | LinuxGSM game server management |
| `pve_template` | Build Proxmox VM templates |

## Docker workflow

The Ansible container runs with `network_mode: host` so it can reach LAN hosts directly. It mounts the repo at `/work` and passes through OpenBao credentials from the root `.env` via `--env-file`.

```bash
make build            # rebuild the container image
make version          # show Ansible version in container
make sh               # interactive shell for debugging
```

## Secret scanning

```bash
make trufflehog       # scan ansible/ tree for leaked secrets
```

## OpenBSD notes

The `openbsd_firewall` and `wireguard_server` roles use `ansible.builtin.raw` exclusively — Python is deliberately not installed on the firewall for hardening. Configs are validated before deployment (`pfctl -nf`, `dhcpd -n`, `nsd-checkconf`) and services are reloaded via handlers.
