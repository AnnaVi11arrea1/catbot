# Network Watch

> Audit Anna's home network properly — what's connected, what changed, and what's actually worth worrying about.

You can already run `catbot-net` commands. This skill is about doing it *well*:
turning a device list into an answer a person can act on.

## Getting the data

One command per question. A cold scan is ~30 seconds; the result is cached, so
follow-ups are free — use them rather than re-scanning.

| Question | Command |
| --- | --- |
| "What's on my network?" | `devices` |
| "Is anything unsafe?" | `risks` |
| "What is 192.168.1.42?" | `investigate 192.168.1.42` |
| "Anything new since last time?" | `history` |
| Full picture / writing a report | `scan` |
| Saving a snapshot for future comparison | `scan --save` |

`history` only knows about scans that were archived — via `scan --save` or the
app's History tab. If it comes back empty, say so and offer to save one now so
future comparisons have a baseline.

## Reading a scan honestly

This is the part that matters. The scanner infers; it does not surveil.

**What it genuinely knows:** which IPs answered, their MAC and hostname when
published, open ports, protocols, inferred device type, and the gateway.

**What it does NOT know**, and you must never imply it does: physical location
of a device, who is using it, what anyone is browsing, or whether a device is
"someone else's". Connection lines are *logical* relationships inferred from
ports and roles — not physical wiring or Wi-Fi paths.

**"Unknown device" is the normal case, not an alarm.** Phones, smart plugs,
TVs, and IoT gadgets routinely publish no hostname. On a typical home network
most devices land here. Treat it as "not yet identified", and offer
`investigate <ip>` — which often finds a vendor from the MAC, an HTTP server
header, or a TLS certificate name. Never let Anna walk away thinking an unknown
device means an intruder.

## What's worth flagging

Lead with these, and explain the actual consequence in one sentence:

- **Telnet (23) or FTP (21)** — credentials cross the network in plain text.
  Real, worth fixing, usually an old printer or camera.
- **SMB/NetBIOS (445/139) exposed** — file sharing reachable by anything on the
  LAN. Fine if intentional, worth checking if not.
- **Remote desktop / VNC (3389/5900)** — remote control surface.
- **Gateway admin surface** — normal for a router; only notable if the password
  is still the factory default. Worth asking about once, not nagging.
- **Weak Wi-Fi security** (WEP/WPA, open) — worth changing.

Deliberately *don't* alarm on: "Unknown identity" LOW findings, HTTP on a
printer or smart-home hub, or a long list of unknown devices on a busy network.
Say plainly when the answer is "nothing here worries me."

## Answering

Lead with the headline — "24 devices, nothing serious" or "one thing worth a
look" — then the detail. Group unknowns together instead of listing twenty
identical LOW findings. Name devices the way Anna would recognize them (the
printer, the router, this PC) rather than by IP alone, and give the IP only
when she'd need it to act.

If she wants it written up, the doc-chart-generator skill can publish a full
report to Obsidian — risk counts by severity make a genuinely useful chart.

Worth remembering across conversations (`REMEMBER:`): what an unidentified
device turned out to be, which findings Anna has said she doesn't care about,
and her baseline device count. Then "is anything new?" becomes answerable.
