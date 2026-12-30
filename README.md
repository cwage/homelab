# homelab

Infrastructure-as-code monorepo for a home network running on Proxmox VE, managed with OpenTofu (VM provisioning) and Ansible (host configuration). Everything runs in Docker containers — no local tool installs required beyond Docker and Make.

## Architecture

### Network and hosts

The LAN is `10.10.15.0/24` under the domain `lan.quietlife.net`. A couple of external Linode VPS instances live outside the LAN. See [docs/hardware.md](docs/hardware.md) for a full infrastructure diagram and hardware specs.

| Host | IP | Role |
|------|----|------|
| **pve1** | 10.10.15.18 | Proxmox VE hypervisor — runs all local VMs |
| **fw1** | 10.10.15.1 | OpenBSD firewall/router — pf, DHCP, Unbound (recursive DNS), WireGuard VPN |
| **dns1** | 10.10.15.15 | NSD authoritative DNS for `lan.quietlife.net` (NixOS) |
| **bao** | 10.10.15.16 | Secrets management (OpenBao, a HashiCorp Vault fork; NixOS) |
| **containers** | 10.10.15.11 | Docker host (NixOS) — [Traefik, Jellyfin, arr stack, Paperless, Immich](docs/services.md), GPU passthrough |
| **portanas** | 10.10.15.4 | Synology NAS — NFS storage backing media, documents, and [backups](backup/README.md) |
| **felix** | 45.56.113.70 | Linode VPS |
| **gaming1** | 45.56.118.89 | Linode VPS — LinuxGSM game servers |
| **xmpp1** | (see `tofu output xmpp1_ip`) | Linode VPS (NixOS) — [Prosody XMPP + coturn](docs/xmpp.md) for the JMP phone number |

### Two-layer IaC

```
OpenTofu (tofu/)              Ansible (ansible/)            NixOS (flake.nix, modules/)
─────────────────             ──────────────────            ───────────────────────────
Provisions VMs on Proxmox  →  Configures hosts: packages,  Declarative host config for
(cpu, memory, disk, network,  users, firewall rules, DNS,  Proxmox VMs (replaces Ansible
cloud-init, GPU passthrough)  services, Docker stacks       for NixOS hosts over time)
```

OpenTofu creates the VMs, Ansible configures everything that runs on them. NixOS configurations (built via a Dockerized Nix builder) are being introduced for Proxmox VMs, starting with a base template. All three stacks have Makefiles that run all commands inside Docker containers, so the workflow is the same regardless of what workstation you're on.

### Secrets and TLS

Secrets (API tokens, deploy keys, TLS certs) are stored in OpenBao and fetched via Ansible or openbao-agent. The LAN wildcard certificate has daily lego renewal on `containers`, with verification that Bao and Traefik serve the renewed certificate, plus independent expiry alerts on `bao`. Enablement requires the policy and deployment steps in [docs/tls-certificates.md](docs/tls-certificates.md); Proxmox certificate deployment remains manual. See also [docs/openbao.md](docs/openbao.md) and [docs/openbao-secrets.md](docs/openbao-secrets.md).

### Backups

On `containers`, [NixOS timers](modules/backups.nix) back up NAS shares to encrypted Backblaze B2 storage and a local USB drive. See [backup/README.md](backup/README.md) for the separate workstation tooling.

On the first of each month, `verify-b2-cryptcheck` checks the [configured shares](hosts/containers/configuration.nix). If only B2 nonce reads fail with `503 too_busy`, it retries those files after one minute and any remaining failures after another five minutes. Each retried file must match. Missing files, differences and other errors still fail the share and trigger the job's failure notification after the other shares finish.

## Repository layout

```
├── flake.nix         NixOS entry point — host definitions and image builds
├── hosts/            Per-host NixOS configurations
├── modules/          Shared NixOS modules (base config, openbao-agent, etc.)
├── nix/              Dockerized Nix builder for Proxmox VMA images
├── openbao/          Dockerized OpenBao CLI tooling (AppRole management)
├── ansible/          Host configuration for non-NixOS hosts (firewall, Proxmox, VPS, NAS, gaming)
│   ├── playbooks/    Per-host-group playbooks (firewall.yml, proxmox.yml, vps.yml, etc.)
│   ├── roles/        Reusable roles (openbsd_firewall, wireguard_server, etc.)
│   └── inventories/  Host definitions and group variables
├── tofu/             OpenTofu VM definitions for Proxmox
├── backup/           Workstation-level rclone shell (production scheduler is in modules/backups.nix)
├── lego/             Let's Encrypt certificate management (lego CLI)
├── docs/             Design notes, runbooks, and operational guides
└── scripts/          Repo-level utility scripts
```

## Getting started

### Prerequisites

- Docker and Docker Compose
- GNU Make
- SSH access to the target hosts (deploy key in `ansible/keys/`)

### First-time setup

```bash
# Clone the repo
git clone git@github.com:cwage/homelab.git && cd homelab

# Create root .env from the example and fill in your credentials
cp .env.example .env
# Edit .env — at minimum set BAO_ADDR and BAO_TOKEN (required for Ansible
# to fetch secrets from OpenBao). See docs/openbao-secrets.md for token setup.
# Proxmox API credentials are also defined here (required for OpenTofu).

# Ansible setup
cd ansible
make init          # sets UID/GID in .env for Docker user mapping
make build         # build the controller with vendored collections
make ping          # test connectivity to all hosts
cd ..

# OpenTofu setup (if provisioning VMs)
cd tofu
make build         # builds the Tofu Docker image
make plan          # preview what Tofu would do
cd ..
```

### Day-to-day workflow

All operations go through Make targets at the repo root. The root Makefile delegates to component Makefiles:

```bash
make ansible-<target>     # runs target in ansible/Makefile
make tofu-<target>        # runs target in tofu/Makefile
```

Use `make ansible-help` and `make tofu-help` to list all available targets.

All `ansible-*` (except `ansible-check` and `ansible-vendor`) and `tofu-*` targets run an OpenBao token preflight first
(`bin/bao-token-status --check-min-ttl=1d`), so an expired/expiring `BAO_TOKEN`
fails immediately with a clear message instead of a cryptic 403 partway through
a playbook or provider call. Bypass with `SKIP_BAO_PREFLIGHT=1` (e.g. for
targets that don't touch OpenBao, or when bao itself is down).

## Make targets

### Ansible (host configuration)

```bash
make ansible-build            # rebuild the controller with vendored collections
make ansible-check            # check the bundle, plugins, syntax and fixtures without credentials
make ansible-vendor COLLECTION=community.openwrt VERSION=1.13.0 COMMIT=86a886f90e357740f0caf0ef4108fc2022020e7c  # refresh one reviewed release
make ansible-ping             # test connectivity to all hosts
make ansible-firewall         # apply firewall config (pf, DHCP, Unbound, WireGuard)
make ansible-firewall-check   # dry-run firewall
make ansible-wap              # apply OpenWrt access point config (Wi-Fi, SSH keys, dumb AP settings)
make ansible-wap-check        # dry-run access point config
make ansible-proxmox          # configure Proxmox host (users, NFS mounts)
make ansible-felix            # configure Linode VPS
make ansible-felix-check      # dry-run VPS config
make ansible-gaming           # provision game servers
make ansible-all              # apply all standard playbooks (use sparingly)
make ansible-check-all        # dry-run all standard playbooks
make ansible-run PLAY=playbooks/firewall.yml LIMIT=fw1 OPTS="--check --diff"
```

Ansible installs the [selected runtime files](ansible/README.md#refreshing-a-collection)
from `ansible/vendor/` offline during the image build.
The base image, Debian packages and Python dependencies still need a cache or
network access. Renovate proposes changes to the pins in `ansible/requirements.yml`
and the runtime in `ansible/requirements.txt`. Refresh the affected archives on
collection PRs, run `make ansible-check` before merging and rebuild the deploy
image after pulling either kind of update.
See [Ansible validation](ansible/README.md#validation-and-collection-updates)
for the checks and their limits.

### OpenTofu (VM provisioning)

```bash
make tofu-plan       # show what Tofu would change
make tofu-apply      # apply changes (create/modify VMs)
make tofu-shell      # interactive shell in Tofu container
```

### NixOS (Proxmox image builder and host deployment)

The Nix Makefile reads the version from `nix/Dockerfile` and selects a
matching builder image and store volume. A version bump starts with a cold
cache and preserves the previous volume. See [tooling updates](docs/nixos-updates.md#updating-local-tools).

```bash
make nix-build      # build the Nix Docker image
make nix-template   # build NixOS Proxmox VMA template image (outputs to nix/output/)
make nix-check      # certificate and B2 cryptcheck lint/type checks/tests + all host builds
make nix-deploy     # upload VMA to Proxmox, restore as VMID 9001, convert to template
make nix-deploy-host HOST=<name> [TARGET=<ip>] [NOCONFIRM=1]  # build, copy, show closure diff + dry-activate, confirm, switch
make nix-shell      # interactive shell in Nix container
make nix-clean      # remove Docker resources and build output
```

### OpenBao (secrets management CLI)

```bash
make openbao-check                                       # build the CLI image and test it without a server or credentials
make openbao-approle-enable                              # enable AppRole auth + create nixos-host policy (one-time)
make openbao-approle-create-role NAME=dns1 IP=10.10.15.15  # create CIDR-bound role for a NixOS host
make openbao-approle-show-role NAME=dns1                 # show role_id for a host
make openbao-approle-list                                # list all AppRole roles
make openbao-shell                                       # interactive bao CLI shell
```

### OpenBao token status (workstation)

```bash
make bao-token-status                        # human-readable token state (TTL, policies, expiry)
bin/bao-token-status                         # same, direct invocation
bin/bao-token-status --check-min-ttl=1d      # silent pass/fail for scripts (exit 0/1)
make bao-preflight                           # the check ansible-*/tofu-* targets run automatically
```

`bao-token-status` reads `BAO_ADDR`/`BAO_TOKEN` from the environment or the
root `.env`, calls `auth/token/lookup-self`, and reports TTL and expiry
without ever printing the token. Renewal itself stays a deliberate manual
step — see [docs/openbao-secrets.md](docs/openbao-secrets.md). Requires
`curl` and `jq` on the host (runs natively, no container).

### Security scanning

```bash
make trufflehog              # scan entire repo for leaked secrets
make ansible-trufflehog      # scan ansible/ tree only
make tofu-trufflehog         # scan tofu/ tree only
make install-precommit-hook  # install trufflehog pre-commit hook
```

## Secrets and local state

- Root `.env` (gitignored): OpenBao credentials (BAO_ADDR, BAO_TOKEN) and Proxmox API credentials — shared by both Ansible and OpenTofu via `--env-file`
- Ansible deploy keys: `ansible/keys/` (gitignored)
- Tofu state: stored on NAS via NFS (not in git — see `TOFU_STATE_PATH` in `.env`)

## Documentation

| Document | Description |
|----------|-------------|
| [docs/services.md](docs/services.md) | Container services inventory, URLs, and deployment |
| [docs/hardware.md](docs/hardware.md) | Physical and virtual hardware specs |
| [docs/tls-certificates.md](docs/tls-certificates.md) | Wildcard cert lifecycle: Let's Encrypt → OpenBao → Traefik/Proxmox |
| [docs/adding-vm.md](docs/adding-vm.md) | Step-by-step guide to adding a new VM |
| [docs/dns.md](docs/dns.md) | DNS setup: internal (NSD + Unbound) and external (Cloudflare) |
| [docs/wap.md](docs/wap.md) | Wireless access point: OpenWrt management, bootstrap, recovery |
| [docs/openbao.md](docs/openbao.md) | OpenBao operations: deploy, unseal, certs, backups |
| [docs/openbao-secrets.md](docs/openbao-secrets.md) | KV secrets structure, policies, token management |
| [docs/gpu-passthrough.md](docs/gpu-passthrough.md) | GPU passthrough setup on Proxmox |
| [docs/pve-templates.md](docs/pve-templates.md) | Proxmox VM templates: NixOS (9001) and Debian (9000) — what's baked in, how to build, which to use |
| [docs/gaming-servers.md](docs/gaming-servers.md) | Game server provisioning and operations |
| [backup/README.md](backup/README.md) | NAS → Backblaze B2 backup system |
| [ansible/README.md](ansible/README.md) | Ansible-specific setup and workflow |
| [ansible/roles/wireguard_server/README.md](ansible/roles/wireguard_server/README.md) | WireGuard VPN setup and client configuration |
| [docs/nixos-migration.md](docs/nixos-migration.md) | NixOS migration: pipeline, AppRole secrets, per-host walkthrough |
| [docs/nixos-updates.md](docs/nixos-updates.md) | Keeping NixOS hosts current: weekly Renovate PRs, deploy prompts, rollback, staleness nag |
| [tofu/README.md](tofu/README.md) | OpenTofu-specific setup and workflow |
