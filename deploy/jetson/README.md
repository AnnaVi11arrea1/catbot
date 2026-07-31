# Catbot from anywhere — Jetson setup for catbot.annavillarreal.com

Goal: when you're away from home, opening **https://catbot.annavillarreal.com**
on your phone gives you the real Catbot web UI — chat, the Jobs tab, and the
/monitor dashboard — served live from the LED Fuzzles PC, relayed through the
Orin Jetson Nano.

```
phone (anywhere) ──► Cloudflare ──► cloudflared tunnel (Jetson)
                                        │  (home LAN)
                                        ▼
                          https://192.168.1.7:8800  (LED Fuzzles / catbot)
```

The Jetson never stores anything; it just relays. Catbot keeps running only
on your PC, exactly like today.

## Before you start (on the PC — already done by Claude)

- `CATBOT_AUTH_TOKEN` in `catbot\.env` — **set a passphrase and restart
  catbot before you point the tunnel at it.** Without it, the whole internet
  could reach Catbot's API (which includes the gated PowerShell terminal).
  The web pages will prompt you for the passphrase once per browser.
- Check the PC's LAN IP is still `192.168.1.7` (`ipconfig`). Best: reserve
  that IP for the PC in your router's DHCP settings so it never moves.
- The PC must be awake for remote access to work: Settings → System → Power →
  never sleep when plugged in.

## On the Jetson (SSH in, ~10 minutes)

Since the site already answers through Cloudflare, you very likely already
run `cloudflared` on the Jetson. Check with:

```bash
systemctl status cloudflared    # or: ps aux | grep cloudflared
cloudflared tunnel list
```

### If cloudflared is already there (most likely)

Edit its config (usually `/etc/cloudflared/config.yml` or
`~/.cloudflared/config.yml`) and make the catbot hostname point at the PC:

```yaml
ingress:
  - hostname: catbot.annavillarreal.com
    service: https://192.168.1.7:8800
    originRequest:
      noTLSVerify: true        # catbot uses a self-signed certificate
  # ...keep any other hostnames you already have...
  - service: http_status:404
```

Then restart it:

```bash
sudo systemctl restart cloudflared
```

### If cloudflared is NOT set up yet

```bash
# install (ARM64 build for the Orin)
curl -L -o cloudflared https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-arm64
chmod +x cloudflared && sudo mv cloudflared /usr/local/bin/

cloudflared tunnel login                 # opens a Cloudflare auth page
cloudflared tunnel create catbot
cloudflared tunnel route dns catbot catbot.annavillarreal.com
```

Create `~/.cloudflared/config.yml` (use the `config.yml` file in this folder
as a template — fill in your tunnel's UUID), then install it as a service so
it survives reboots:

```bash
sudo cloudflared service install
sudo systemctl enable --now cloudflared
```

## Test it

1. On your phone, **turn Wi-Fi off** (so you're really outside the LAN).
2. Open https://catbot.annavillarreal.com — the chat UI should load.
3. First API call pops a "Catbot passphrase?" prompt → type your
   `CATBOT_AUTH_TOKEN`. It's remembered after that.
4. https://catbot.annavillarreal.com/monitor → live server dashboard
   (uptime, providers, agents, terminal state, pet state).
5. https://catbot.annavillarreal.com/jobs → the Job Scout tab.

## Monitoring (Sentry)

- The **server** (this PC) already reports errors + metrics + traces to your
  Sentry project — that works no matter where requests come from, so remote
  traffic through the Jetson is monitored automatically.
- For the **web UI itself** (JS errors in the browser, including on the
  Jetson-served domain): in Sentry create a second project, platform
  "Browser JavaScript", copy its DSN into `SENTRY_BROWSER_DSN` in
  `catbot\.env`, restart catbot. `web/auth.js` then loads the browser SDK on
  every page.
- Optional Jetson-side check: `sudo systemctl status cloudflared` shows the
  tunnel; Cloudflare's Zero Trust dashboard → Networks → Tunnels shows
  health/uptime of the relay itself.

## Notes

- Voice input on the remote page uses the browser's HTTPS mic permission —
  it works because Cloudflare gives the domain a real certificate.
- If the PC is asleep/off you'll get a Cloudflare 502 — that's the expected
  "catbot is napping" signal.
- Extra lock (recommended): Cloudflare Zero Trust → Access → add an
  application for catbot.annavillarreal.com requiring your email — then even
  the login page is gated before anyone reaches Catbot.
