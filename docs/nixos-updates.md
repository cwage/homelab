# Keeping the NixOS hosts up to date

How updates reach `dns1`, `bao`, `containers`, and `xmpp1`, what to do when
the weekly PRs arrive, and how to back out. Built under
[#298](https://github.com/cwage/homelab/issues/298); the tooling lives in
`modules/nixos-staleness.nix`, `modules/renovate.nix`, `renovate.json`,
`nix/deploy.sh`, and `.github/workflows/checks.yml`.

## The model in one paragraph

nixpkgs cuts a release branch every May and November (`nixos-YY.05`,
`nixos-YY.11`), supported for about seven months, so roughly one month of
overlap with its successor. Security and bug fixes are backported to the
release branch continuously; the branch head is the security feed. A host
runs exactly the nixpkgs commit recorded in `flake.lock`, forever, until
someone moves the lock and redeploys. So "am I patched" reduces to "how far
behind the branch head is my lock, and is it deployed". Two operations cover
everything: moving the lock within a branch (the weekly refresh, the analogue
of `apt upgrade`) and changing the branch in `flake.nix` (twice a year, the
analogue of `dist-upgrade`, e.g. [#299](https://github.com/cwage/homelab/pull/299)).

## The weekly loop

Every Monday between 06:00 and 06:30 Central, the timer on `containers`
starts Renovate. The repo allows new updates before 08:00 Central on Monday.
Expect these PRs when updates are available.

- **`chore(deps): refresh flake.lock`** — refresh the inputs at their existing
  refs even if the ordinary update queue is full.
- **`chore(deps): update tooling images`** — minor and patch updates for
  Dockerfile base images.
- **`chore(deps): update container images`** — minor and patch updates for
  the Compose stack and the lego certificate renewal image on `containers`.
- Actions and Ansible updates. [Collection PRs](../ansible/README.md#refreshing-a-collection)
  also need a reviewed vendor refresh.

Request major upgrades on the [dependency dashboard](#the-dependency-dashboard)
when ready to review them. Compose retains intermediate majors for staged
migrations such as Postgres. Actions and collections target the newest major
of each dependency. Review intervening release notes before skipping versions.

CI (`checks` workflow) builds all four host toplevels on every lock or
host/module PR, and runs trufflehog on everything. Green CI on a lock PR means
every host evaluates and builds against it; it does not mean the services
behave. That check happens at deploy time.

**Master is what gets deployed.** The order is: merge, `git checkout master && git pull`, deploy.

### Deploying a lock refresh

1. Merge the PR (CI green is the signal; the diff is just lock revs).
2. From an up-to-date master, one host at a time:

   ```bash
   make nix-deploy-host HOST=containers
   make nix-deploy-host HOST=bao
   make nix-deploy-host HOST=xmpp1 TARGET=xmpp.quietlife.net
   make nix-deploy-host HOST=dns1
   ```

   Each builds in the nix container, copies the closure to the host, then
   prints two things and **waits for `y`**:

   - **Package changes** (`nix store diff-closures`): what versions move. A
     `linux` line means a kernel bump: the switch succeeds but the new kernel
     only runs after a reboot, so plan one.
   - **Activation dry run** (`switch-to-configuration dry-activate`): units
     that would restart, reload, or stop. This lists only changes to existing
     units; new units don't appear, so read the closure diff for additions.
     A restart of `nsd` on dns1 or `prosody` on xmpp1 means pick your moment.

   `NOCONFIRM=1` skips the prompt. If the host already runs the built path
   the script says so and exits.

3. Check the host does what it should, then move to the next one.

Order is a judgement call. `containers` first is a reasonable default (most
moving parts, least critical), `dns1` last (everything depends on it, and it
changes least).

### Updating local tools

Tooling PRs take effect on the workstation and in CI. No host deployment is
needed. The root TruffleHog target builds the current Dockerfile before each
scan. Use the Make targets for OpenBao and Nix so Compose gets the matching
image tags from the Dockerfiles. The OpenBao check builds the CLI, verifies
its version and runs the tools as `openbao` with networking disabled.

The Nix Makefile derives `NIX_IMAGE_VERSION` from `nix/Dockerfile` for both
the image tag and the Compose volume. The volume contains the Nix executable,
so reusing it across versions would hide the upgraded binary. The first
build for each version populates a fresh store. Older volumes remain on disk
and can be reused when switching back. The Nix check verifies the actual
version before building the hosts.

Run the relevant checks from the repo root after pulling an update.

```bash
make openbao-check
make nix-check
make trufflehog
```

### Deploying a container image bump

The compose file on `containers` is a symlink into the nix store
(`/opt/stacks/docker-compose.yml`), so a merged image PR is not on the host
until the nix config is deployed:

```bash
make nix-deploy-host HOST=containers
ssh -i ansible/keys/deploy deploy@containers 'cd /opt/stacks && docker compose pull && docker compose up -d'
```

Check the running image versions after rollout. A Nix switch alone can leave
Compose running the old images ([#337](https://github.com/cwage/homelab/issues/337)).

The [wildcard renewal job](tls-certificates.md#automated-renewal-and-live-checks)
on `containers` uses the pin in `lego/docker-compose.yml` after a Nix deploy.
The workstation recovery commands use the same pin from the local checkout.

### Deploying from the branch instead

`nix/deploy.sh` builds whatever is checked out, so for a change you want to
see on a real host before merging (a channel migration, a module rewrite):

```bash
gh pr checkout <n>
make nix-deploy-host HOST=containers
```

Verify, merge, then `git checkout master && git pull` (a bare `git pull` on the
PR branch pulls the branch, not master). The host ends up on master's closure either way. Don't
leave a host on a branch that never merges; the next master deploy shows a
confusing diff. For a routine lock refresh, merge first: CI already built the
exact closure you're about to deploy.

## Distrusting a CA

When a CA is compromised faster than nixpkgs can ship a new `nss-cacert`,
set `security.pki.caCertificateBlacklist` in `modules/base.nix` so every
host distrusts the affected roots on the next deploy. This
only covers things that read the system bundle (curl, nix, renovate, lego,
prosody, Python/Go tools). Browsers already use CRLSets/OneCRL, and Docker
images carry their own bundles and are fixed only when upstream rebuilds them.

To check whether a host still trusts a chain, use the test hostnames the
advisory publishes, e.g. for the October 2026 eMudhra incident:

```bash
ssh -i ansible/keys/deploy deploy@containers 'curl -sI https://dv-g3b-emudhra.we-have-a-problem.com/ >/dev/null && echo TRUSTED || echo blocked'
```

**Backing it out.** Remove redundant entries in the same PR as the lock
bump. In the built system's `/etc/ssl/certs/ca-bundle.crt`, verify each
affected root is either absent or explicitly rejected for server authentication.
For the eMudhra incident, NSS 3.131.1 removed `emSign ECC Root CA - G3`.
Keeping that missing root on the local blacklist breaks the build. The
NixOS 26.11 CA module blocks `Comodo AAA Services root`, so its label
still appears in the bundle with `serverAuth` under `Rejected for`.

## Rolling back

Every switch keeps the previous generation in the system profile and the
GRUB menu. If a host misbehaves after a deploy:

```bash
ssh -i ansible/keys/deploy deploy@<host> sudo -n nixos-rebuild switch --rollback
```

That flips back in seconds: same atomic switch, nothing to fetch. If the host
won't come up cleanly, pick the previous generation from the boot menu. To see
what's there:

```bash
ssh -i ansible/keys/deploy deploy@<host> sudo -n nix-env -p /nix/var/nix/profiles/system --list-generations
```

The durable fix is then a revert of the offending PR (or a real fix) and a
redeploy. Master being ahead of a host in the meantime is fine; the next
deploy simply shows the diff again.

Deploys are per host and sequential, so a bad deploy on one host is contained:
roll it back and don't proceed to the others.

## The dependency dashboard

Renovate maintains [#307](https://github.com/cwage/homelab/issues/307).
Tick a single **Pending Approval** entry to request a major update on the
next run. Approval only requests a PR. Merges and deployments stay manual.
Use **Rebase** to refresh a stale PR and **Ignored** to reconsider a closed
update. Existing PRs can still occupy slots after an approval rule changes.

**Rate-Limited** means Renovate reached one of its own limits. The service
sets `prConcurrentLimit = 10` and branches inherit that cap. The repo sets
`prHourlyLimit` to zero, which only removes the hourly limit. Dashboard
requests can bypass the caps. Avoid the bulk checkboxes. In September 2026
ten requested updates opened alongside five routine PRs, blocking lock
refreshes ([#370](https://github.com/cwage/homelab/issues/370)).

Grouping reduces the number of PRs and priority orders pending updates.
Neither opens a slot in a full queue. The rule for the Nix manager's
`lockFileMaintenance` on the root `flake.nix` sets both concurrent limits
to zero for that refresh alone. Release changes in `flake.nix` still use
the normal queue. The exception keeps the Monday schedule.

### Verifying a queue change

Renovate reads `renovate.json` from master on each run. Changes to that file
take effect after merge without a host deploy. To validate the repo config
with the pinned Renovate version, run this from the repo root in the Nix builder.

```bash
nix shell --inputs-from . nixpkgs#renovate --command renovate-config-validator --no-global --strict renovate.json
```

1. Let the scheduled run process a full queue without ticking a box. Confirm
   the dashboard shows the current nixpkgs ref and drops an already merged
   release bump. If an input moved, look for `renovate/lock-file-maintenance-flake`
   and verify the `nix-build` job builds dns1, bao, containers and xmpp1.
   Unchanged inputs need no PR.
2. If the dashboard still shows old inputs, check the service journal locally.
   A successful service exit can include a skipped repository. Look for
   external host errors, API rate errors or lock update failures before
   changing limits. Keep private log lines out of GitHub.
3. To unblock one refresh manually, tick only **refresh flake.lock**.
   This bypasses limits, so it cannot verify normal scheduled behavior.

The last 50 journal lines usually include the repository result.

```bash
ssh -i ansible/keys/deploy deploy@containers journalctl -u renovate -n 50 --no-pager
```

If needed, start an extra run after selecting the desired dashboard entry.

```bash
ssh -i ansible/keys/deploy deploy@containers sudo -n systemctl start renovate.service
```

## The staleness nag

`nixos-staleness-check.timer` runs weekly on every host. The nixpkgs commit
date and the release branch's EOL are baked into the generation at build
time; the check compares them to the clock and, if the deployed nixpkgs is
older than 30 days or the release is within 30 days of EOL, exits non-zero
and posts its summary to ntfy through the `notify-failure@` hook. Only deploying
a build from a newer lock resets the clock; redeploying the same lock does not,
since the date is the nixpkgs commit date, not the build date. This is the
piece that catches a merged refresh that never got deployed, which a Nix
host would otherwise never mention.

To see what it thinks right now:

```bash
ssh -i ansible/keys/deploy deploy@<host> sudo -n systemctl start nixos-staleness-check.service
ssh -i ansible/keys/deploy deploy@<host> journalctl -u nixos-staleness-check -n 5 --no-pager
```

## Twice a year: moving to the next release

When the nag starts reporting EOL, or when the next `nixos-YY.MM` branch has
been out a few weeks: change the `nixpkgs.url` ref in `flake.nix`, run
`nix flake update` in the nix container, and treat it as a PR like any other,
expecting module renames and option changes that CI will surface. The lock
refresh PRs from Renovate follow whatever ref `flake.nix` names.
[#299](https://github.com/cwage/homelab/pull/299) is the worked example
(24.11 → 26.05).

## What is deliberately not automated

- **Deploys.** Manual, per host, with a prompt. dns1 is a single point of
  failure and kernel bumps need a reboot; a human choosing the moment is the
  feature.
- **Auto-merge.** CI proves it builds, not that it works.
- **`system.autoUpgrade`, deploy-rs, colmena.** More machinery than four
  hosts justify.
- **CVE scanners.** For a stable-branch user, lock age is the metric.

## Renovate itself

Self-hosted via nixpkgs `services.renovate` on `containers`
(`modules/renovate.nix`). Authenticates with a fine-grained GitHub PAT scoped
to this repo, stored at `kv/infra/renovate` and delivered by openbao-agent to
`/etc/secrets/renovate/token` (policy in [openbao.md](openbao.md)). PRs it
opens appear as cwage and trigger CI like any other. Moving the repo to
Forgejo later is `homelab.renovate.platform = "gitea"` plus an `endpoint`.
`.github/dependabot.yml` keeps only the terraform ecosystem; everything else
is Renovate's.
