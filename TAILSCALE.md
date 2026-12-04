# Reaching the backends from the phone: Tailscale

Both Android apps talk to a backend on your computer: CAPME over HTTPS on port 8443, the garage notebook over plain
HTTP on port 8000. Tailscale gives the phone and the computer a private network between your own devices, so neither
backend has to be exposed to the internet or the local Wi-Fi. This page is the whole path, in order. Tailscale's own
steps are linked rather than repeated.

Without a phone you need none of this: the desk works on `127.0.0.1` (INSTALL.md, section 3, self-signed certificate),
and the replay site needs no backend at all.

## 1. Install Tailscale on both devices

- Computer: [tailscale.com/download](https://tailscale.com/download), then `sudo tailscale up`.
- Phone: the Tailscale app from Google Play. Log in with **the same account** as the computer.

Both should now be listed in the [admin console](https://login.tailscale.com/admin/machines) and in `tailscale status`.

## 2. Turn on MagicDNS and HTTPS certificates (CAPME only)

CAPME's phone app needs a certificate it trusts, and `tailscale cert` issues one only when both are on. In the admin
console, on the [DNS page](https://login.tailscale.com/admin/dns):

- **MagicDNS**: on by default for tailnets created after October 2022; enable it otherwise.
- **HTTPS Certificates**: select **Enable HTTPS**. This is off by default.

Tailscale's guide: [Enabling HTTPS](https://tailscale.com/docs/how-to/set-up-https-certificates). Certificates are
issued by Let's Encrypt, so the machine name (`<machine>.<tailnet>.ts.net`) appears in public certificate
transparency logs. The name is visible; the machine is still reachable only from your tailnet.

## 3. Find the computer's name and address

```bash
tailscale status          # this machine's name, first line
tailscale ip -4           # its Tailscale IPv4 address, 100.x.y.z
```

The full name is `<machine>.<tailnet>.ts.net`; the tailnet part is on the admin console's DNS page.

## 4. Issue CAPME's certificate

```bash
mkdir -p ~/.config/capme/tls && cd ~/.config/capme/tls
sudo tailscale cert <machine>.<tailnet>.ts.net        # writes <machine>.<tailnet>.ts.net.crt and .key here
sudo chown "$USER" <machine>.<tailnet>.ts.net.*
cd -
```

Point the secrets file at them (INSTALL.md, section 2):

```bash
CAPME_TLS_CERT=/home/<you>/.config/capme/tls/<machine>.<tailnet>.ts.net.crt
CAPME_TLS_KEY=/home/<you>/.config/capme/tls/<machine>.<tailnet>.ts.net.key
```

Keep them outside the repository. **The certificate expires after 90 days.** Renew it by running the same
`tailscale cert` command again, then restart the backend (`scripts/start_backend.sh`).

## 5. Start the backends on the Tailscale address

**CAPME.** With no `CAPME_BIND_ADDRESS`, it listens on the machine's Tailscale address already:

```bash
scripts/start_backend.sh
scripts/start_backend.sh status       # the log names the address it listens on
```

**Garage notebook.** Pass the Tailscale address. It speaks plain HTTP and has no login, which is acceptable only on
a network of your own devices; the tailnet is one:

```bash
cd apps/garage-notebook
NOTEBOOK_ADMIN_TOKEN=<16 or more characters> scripts/serve_live.sh "$(tailscale ip -4)" 8000
```

Do not bind either one to `0.0.0.0`: that exposes it on every network the computer joins, including public Wi-Fi.

## 6. Connect from the phone

Check with the phone's browser first, with Tailscale on:

- CAPME: `https://<machine>.<tailnet>.ts.net:8443/` shows the desk page with no certificate warning.
- Garage notebook: `http://<tailscale address>:8000/docs` shows the API docs.

Then, in the apps:

| App | Server address | Also needs |
|---|---|---|
| CAPME | `https://<machine>.<tailnet>.ts.net:8443` (the name, not the 100.x address: the certificate is for the name) | the bearer token |
| Garage notebook | `http://<tailscale address>:8000` | the microphone permission |

The APKs: build them (USAGE.md) or download them from the repository's GitHub Releases.

## 7. Optional: Ollama on another machine

`tev1` needs about 6.5 GiB RAM. If that machine is on the tailnet, point CAPME at it; `start_backend.sh` then raises
the classifier timeouts for the network:

```bash
OLLAMA_HOST=http://<gpu-machine>:11434 scripts/start_backend.sh
```

Ollama must listen on an address the tailnet reaches (`OLLAMA_HOST=0.0.0.0` in the Ollama service on that machine,
with its firewall allowing only the tailnet). The classifier sends no API key.

## 8. Troubleshooting

| Symptom | Fix |
|---|---|
| The phone cannot connect, but it did before | Android puts Tailscale to sleep. Open the Tailscale app once, or turn off battery optimization for it |
| Certificate warning or "hostname mismatch" | use the `.ts.net` name, not the 100.x address; check that the certificate is for this machine's name |
| Worked for months, then fails | the certificate expired: run `tailscale cert` again and restart (section 4) |
| `tailscale cert` refuses | HTTPS Certificates is not enabled (section 2) |
| Nothing answers at all | the computer is asleep or offline; `tailscale status` on the computer, and `tailscale ping <phone>` |
| The backend listens on `127.0.0.1` | Tailscale was down when it started: `sudo tailscale up`, then restart the backend |
| `tev1` timeouts with remote Ollama | set `OLLAMA_HOST` before starting, so the longer timeouts apply (section 7) |
