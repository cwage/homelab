# Wireless access point (wap)

`wap` is a GL.iNet GL-MT6000 ("Flint 2") running vanilla OpenWrt as a dumb access
point at `10.10.15.2`. It bridges Wi-Fi onto the LAN and does nothing else: fw1
stays the gateway, DHCP server and resolver.

It replaced a Netgear R7800 that was never under configuration management.

## How it is managed

| What | Where |
|------|-------|
| Playbook | `ansible/playbooks/wap.yml` |
| Role | `ansible/roles/openwrt_ap` |
| Host and radio data | `ansible/inventories/hosts.yml` (`openwrt_aps`), `ansible/inventories/group_vars/openwrt_aps.yml` |
| Wi-Fi SSID and passphrase | OpenBao, `kv/infra/wifi` |
| Address | DHCP reservation `host wap` in `ansible/roles/openbsd_firewall/templates/dhcpd.conf.j2` |
| DNS | `wap` A record in `hosts/dns1/configuration.nix` |

```bash
make ansible-wap-check        # dry run with diffs
make ansible-wap              # apply
```

OpenWrt has no Python, so the role uses the `community.openwrt` collection, whose
modules run as ucode on the device. Ansible connects as `root` with the deploy
key; OpenWrt has no `deploy` user.

The role manages:

- **SSH access.** `/etc/dropbear/authorized_keys` is replaced with exactly the keys
  listed in `openwrt_ap_authorized_key_files`, and password logins over SSH are
  turned off. The LuCI web UI still takes the root password.
- **Identity.** Hostname and timezone.
- **Dumb AP behaviour.** The LAN bridge is a DHCP client, and the unit's own DHCP
  server and IPv6 router advertisements are off.
- **Wi-Fi.** Country code, channel and width per radio, SSID, WPA2 passphrase.

It sets individual options rather than replacing whole config files, so an option
added by hand that the role does not know about is left alone.

Not managed yet: the WAN port (unused, still a DHCP client in the `wan` zone),
the firewall service (irrelevant with nothing on WAN), packages, and firmware
upgrades.

### Wi-Fi credentials

Stored once, by hand, on a machine with a write-capable token:

```bash
bao kv put kv/infra/wifi ssid="<network name>" passphrase=-
```

`passphrase=-` reads the value from the terminal instead of the command line, so
it stays out of shell history: type it, press Enter, then Ctrl-D. The role trims
the trailing newline.

To use different names or passphrases per band, add any of `ssid_2g`, `ssid_5g`,
`passphrase_2g`, `passphrase_5g`. A band without an override uses `ssid` and
`passphrase`.

The passphrase task runs with `no_log`, so a dry run reports whether it would
change but shows no diff for it.

## Bootstrapping a fresh unit

A unit has to be flashed and made safe by hand before Ansible can reach it.
Bench-tested 2026-12-26 with OpenWrt 25.12.7.

**Do not plug a LAN port into the house network until step 5.** Stock firmware
and fresh OpenWrt both run a DHCP server on the LAN ports.

1. **Download and verify** `openwrt-<version>-mediatek-filogic-glinet_gl-mt6000-squashfs-sysupgrade.bin`
   from `https://downloads.openwrt.org/releases/<version>/targets/mediatek/filogic/`
   against the `sha256sums` file in the same directory. Fetch the
   `squashfs-factory.bin` too, for recovery.
2. **Bench it.** Cable a laptop straight to a LAN port, leave WAN empty. The
   laptop takes its default route and DNS from the unit, which has no uplink; on
   NetworkManager, set `ipv4.never-default yes ipv4.ignore-auto-dns yes` (and the
   `ipv6.` equivalents) on the wired profile first, and undo it afterwards.
3. **Flash from the stock UI** at `http://192.168.8.1`: upload the sysupgrade
   image on the firmware upgrade page with "keep settings" off. It reboots into
   OpenWrt at `192.168.1.1` with no root password and Wi-Fi disabled.
4. **Bootstrap over SSH** (`ssh root@192.168.1.1`):
   - `passwd` to set a root password.
   - Append the Ansible deploy key, from the repo root on the laptop:
     `ssh root@192.168.1.1 "tee -a /etc/dropbear/authorized_keys" < ansible/keys/deploy.pub`
   - Make it a DHCP client that serves nothing, then reboot:
     `uci set network.lan.proto='dhcp'; uci -q delete network.lan.ipaddr; uci -q delete network.lan.netmask; uci -q delete network.lan.ip6assign; uci set dhcp.lan.ignore='1'; uci set dhcp.lan.dhcpv6='disabled'; uci set dhcp.lan.ra='disabled'; uci commit`
   - After that reboot the unit stops answering the bench laptop entirely. That
     is expected; move on.
5. **Move it to the house network** on a LAN port (not WAN). It takes a lease
   under the hostname `OpenWrt`; with a reservation for its MAC already deployed
   to fw1 it comes up on its final address.
6. **Hand over to Ansible:**

```bash
make ansible-refresh-known-hosts
make ansible-wap-check
make ansible-wap
```

For a second unit, add it to `openwrt_aps` in the inventory, give it a DHCP
reservation and DNS record, and add its address to the `refresh-known-hosts`
list in `ansible/Makefile`.

## Recovery

If a flash or a config change leaves the unit unreachable, GL.iNet's U-Boot web
recovery still works (see <https://docs.gl-inet.com/router/en/4/faq/debrick/>):

1. Power off. Cable a laptop to **LAN 2, 3 or 4, not LAN 1**.
2. Hold Reset while powering on; release when the LED flashes blue six times and
   then turns solid white.
3. Give the laptop static `192.168.1.2/24`, turn off any VPN, browse to
   `http://192.168.1.1` and upload firmware.

This path has not been exercised here. Which OpenWrt image U-Boot accepts
(expected: `squashfs-factory.bin`) is unconfirmed; GL.iNet's stock firmware is
the known-good fallback.

For a bad config short of that, OpenWrt's failsafe mode (press Reset repeatedly
during early boot) gives a root shell at `192.168.1.1` without applying the
saved configuration.

## Coverage notes

Measured 2026-12-26 from the AP's side, with `cwastro` (Raspberry Pi, onboard
antenna) on the deck. It associates on 2.4 GHz.

| Condition | Signal at the AP | Loss over 300 pings of 1400 bytes | Link rate |
|-----------|------------------|-----------------------------------|-----------|
| Deck-side window open | -75 dBm | 0% | 14-22 Mbit/s |
| Deck-side window closed | -81 to -82 dBm | 12% | 6-14 Mbit/s |

- 2.4 GHz already transmits at the 30 dBm limit. The weak direction is the
  client's uplink through the brick, so more AP power would not help; a second
  node near the deck-side wall, or a better antenna on the client, would.
- 5 GHz transmit limits reported by the device (`iw phy phy1 channels`):
  23 dBm on channels 36-48, 24 dBm on 52-144 (DFS), 30 dBm on 149-165.
- hostapd may bring 5 GHz up with primary channel 40 instead of the configured
  36. It swaps primary and secondary within the same 80 MHz block to avoid a
  neighbour's beacons; the log line is "Switch own primary and secondary
  channel".

## Useful commands on the device

```bash
ubus call system board        # model and OpenWrt release
wifi status                   # radio and interface state
iw dev                        # interfaces, channels, tx power
iw dev phy0-ap0 station dump  # connected clients with signal strength
logread -e hostapd            # association and authentication log
uci show wireless             # current Wi-Fi config (includes the passphrase)
```
