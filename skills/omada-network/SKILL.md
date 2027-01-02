---
name: omada-network
description: Diagnose and change the network of a TP-Link Omada site with the omada-network MCP server. Use for an Internet outage or slowness at a site, a service that cannot be reached from outside (port forwarding, NAT), or giving a device a fixed IP address (DHCP reservation).
---

# Omada network

How to use the tools of the `omada-network` server for three common jobs. The
tools of the `omada` server (WAN status, events, clients) complete them when
that server is connected; without it, say what could not be checked.

Tool names can carry a prefix added by the client or a gateway: go by their
ending.

## Always

- **Read, then conclude.** Give the facts read (tool and value) apart from what
  you deduce from them.
- **An operation can be missing.** `HTTP 404` or `HTTP 405` means that this
  controller version does not have it, not that the setting is empty. Use the
  other tool given below, or say that it could not be read.
- **Start small.** Ask for 24 hours of events first, more only if needed: a
  long period keeps the server busy and it stops answering for a while.
- **Before a change**, show the current value, the new one, and what it can
  cut, then wait for a clear yes to that change. A question or a request for a
  diagnosis is not a yes. Some changes do not take `confirm`: ask all the same.
- **One change at a time**, then read the setting again and compare.
- **Keep the old value** in your answer, so that the user can put it back.
- **Do not copy an answer into a change as is.** Send only the arguments of the
  tool: a read also returns fields the change does not take (`id`, `site`,
  `netName`...). Never send back a value shown as `<hidden>`: tell the user
  that the change has to be made in the controller.
- If the tool for the change is not listed, changes are off or not allowed for
  this client. Give the exact values to enter in the controller instead of
  looking for a way around.

## Internet down or slow

Reads only. If you reach this server through the Internet connection of the
site, that connection works right now: look for a past or partial outage.

1. `get_wan_status` (omada): for each WAN port, `status` (link),
   `internetState` (Internet reached), `ip`, `latency`, `loss`.
2. `get_internet`: how each WAN connects (`wanPortIpv4Setting`) and its DNS
   servers. With several WANs, also `get_internet_load_balance`; it is empty
   with a single one.
3. `summarize_events` (omada), then `summarize_alerts` (omada), 24 hours, with
   `exclude: ["DHCP"]`. Look for the WAN, the gateway, a restart. The
   controller only keeps the kinds of events turned on in its settings: no
   line about the WAN does not prove that there was no outage.
4. If names do not resolve but addresses answer: `get_dns_proxy`,
   `list_lan_dns`, and the DNS servers given to the devices, in
   `dhcpSettingsVO` of `get_interface_lan_network`. A DNS server on the local
   network that is off looks like an Internet outage.

| Seen | Likely cause | Next |
|---|---|---|
| no link on the WAN port | cable, or the box or modem is off | check on site |
| link, no IP address | the box or the provider gives none (DHCP, PPPoE) | restart the box, then the provider |
| link and address, Internet not reached | outage beyond the gateway | test from the box itself |
| Internet reached, high `loss` or `latency` | line quality or saturation | compare at another time, find the busy client |
| all good on the WAN | DNS, Wi-Fi or a single device | step 4, then the client concerned |

Do not change a WAN setting to "try": it can cut the site off for good, this
server included.

## A service cannot be reached from outside

1. `get_port_forwarding_list`: find the rule by its port. Check `status` (on),
   `externalPort`, `forwardIp`, `forwardPort`, `protocol` (0 all, 1 TCP, 2 UDP),
   `from` (1: only `limitedAddresses`), and that `interfaceWanPortId` is the
   WAN in use. Look for a second rule on the same external port.
2. `get_wan_status` (omada): the `ip` of the WAN. A private one
   (`10.x`, `172.16.x` to `172.31.x`, `192.168.x`) or `100.64.x` to `100.127.x`
   means that another router is in front, the box or the provider: the port
   must be forwarded there too, to the address of the gateway. With `100.x`,
   it often cannot be.
3. The target: `list_clients` (omada) shows whether a device is connected at
   `forwardIp`. A device without a fixed address may have moved: see below.
4. `list_oto_nats` and `get_upnp_setting`: another rule can take the port.
5. Test from outside the site (a phone on mobile data): many networks do not
   answer on their public address from inside.

**Add or change a rule** (`create_port_forwarding`, `modify_port_forwarding`)

- First say that the port will be open to the whole Internet, and offer the
  safer way: a VPN, or `from: 1` with the allowed addresses.
- Advise against exposing an administration page (router, controller, NAS,
  cameras), remote desktop or file sharing.
- `dMZ` stays `false`: `true` forwards every port to the device.
- Give the single protocol that is needed rather than 0.
- `modify_port_forwarding` replaces the rule: send every field, changed only
  where asked. To close a port, `status: false` keeps the rule; prefer it to
  `delete_port_forwarding`.

## A fixed address for a device

1. `list_clients` (omada): the MAC address and the current IP. Without that
   server, ask for the MAC address. Several devices with a close name: ask
   which one.
2. `get_dhcp_reservation_grid` with `searchKey`: once with the MAC address, once
   with the wanted IP. Either may already be reserved.
3. `get_interface_lan_network`: the network, its `id` (the `netId` to send), its
   range in `gatewaySubnet`. The address must be in it, and be neither that of
   the gateway nor one in use in `list_clients`. A device set by hand, or off,
   does not show there: ask the user when in doubt.
4. Show MAC address, name, network, old and new IP, then once agreed
   `create_dhcp_reservation` with `mac` (`AA-BB-CC-DD-EE-FF`), `netId`, `ip`,
   `description`, `status: true`. If one exists for this MAC address, use
   `modify_dhcp_reservation`. The reservation read can hold settings this
   tool does not take, such as `exportToIpMacBinding`: say that they could be reset, and
   compare them afterwards.
5. Read the reservation again. The device takes the address when it renews its
   lease: reconnecting it is quicker, and cuts it for a moment.

Leave `confirmConflict` out: it overrides a conflict the controller found.
Report the conflict instead.

Then list what used the old address (port forwarding with the same
`forwardIp`, DNS entries of `list_lan_dns`), and offer to update it, as
separate changes.
