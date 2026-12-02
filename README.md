# Juniper Ops Dashboard

A self-hosted web app that logs into one or more Juniper (Junos) switches
over SSH, runs a fixed set of six `show` commands, and displays the results
on a dashboard with history graphs. A background scheduler re-checks every
registered switch once a day at **9:00 AM**, and can send email alerts and a
daily summary — all configured from the browser, no config files to edit.

## What it checks

Exactly six commands per switch, nothing else:

- `show system uptime`
- `show chassis alarms`
- `show ntp status`
- `show ntp associations`
- `show chassis hardware`
- `show bgp summary`

## Features

- **Dashboard per switch** — stat tiles, graphs (NTP stratum, NTP offset,
  BGP established/down, alarm count over time), an active-alarms panel, and
  NTP/BGP/hardware tables. **Viewable by anyone, no login required.**
- **Admin login** gates every action that changes something: adding or
  removing a switch, Execute Now, email settings, and Manage Commands (see
  below). The admin account is a single random username/password generated
  automatically on first startup — see "Admin login" below.
- **Execute Now** button (admin only) for an on-demand check, independent
  of the daily schedule
- **Manage Commands** (admin only) — add extra `show` commands that run
  against every switch alongside the 6 built-in ones. There's no custom
  chart or parser for these; output shows as raw text in a "Custom Command
  Output" panel on each switch's dashboard (visible to everyone, same as
  the rest of the dashboard). The admin page suggests related commands
  (`show chassis environment`, `show bgp neighbor`, `show route summary`,
  etc.) as one-click adds.
- **Email notifications** (admin only to configure), set up entirely from
  the UI (`Email Settings` in the top nav): SMTP host/port/security/
  credentials, a Send Test Email button, and two independent toggles —
  - an **alert email** the moment a check finds an active chassis alarm, an
    unsynchronized NTP state, or a down BGP peer
  - a **daily summary email** after the 9:00 AM run, covering every switch
    in one table, plus the full output of any custom commands for each
    switch (same text the dashboard shows)
- **Load Sample Data** button (admin only) — seeds a demo switch with 14
  days of simulated history (including a couple of simulated "incident
  days") so the dashboard and graphs are fully populated without needing a
  real device. Demo switches are badged `DEMO`, never make a real network
  connection, and can be removed like any other switch.

## Prerequisites

- Python 3.10+
- `git`
- Network access from this machine to the Junos device(s) on SSH (port 22)
- Linux or macOS (Windows users: use WSL)

## 1. Clone the repo

```bash
git clone https://github.com/siranjeevi93/juniper-ops-dashboard.git
cd juniper-ops-dashboard
```

## 2. Create a virtual environment and install dependencies

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

## 3. Run it (quick test / foreground)

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8001
```

Open `http://<this-machine-ip>:8001/switches` — this works right away with
no login, showing an empty (or sample) dashboard. To add a switch, manage
commands, or configure email, click **Admin Login** and see "Admin login"
below for the generated credentials. Once logged in, either:

- fill in a real switch's name/IP/port/username/password and submit — it
  connects immediately and runs the first check, or
- click **Load Sample Data** to see the dashboard populated right away with
  a simulated switch.

App data (SQLite database + the encryption key used for stored passwords)
is written to `~/.juniper_ops_dashboard` by default. Set `JOPS_HOME` before
starting the app to use a different location:

```bash
export JOPS_HOME=/opt/juniper-ops-dashboard/data
```

Press `Ctrl+C` to stop. This foreground mode is fine for trying it out, but
won't survive a reboot or a closed terminal — use the systemd setup below
for a real deployment.

## 4. Run it persistently (Linux, systemd)

```bash
sudo mkdir -p /opt/juniper-ops-dashboard
sudo cp -r app requirements.txt venv /opt/juniper-ops-dashboard/
sudo chown -R $(whoami):$(whoami) /opt/juniper-ops-dashboard
```

Edit `juniper-ops-dashboard.service` and set:
- `User=` to the Linux user that should run the app
- `WorkingDirectory=` / `ExecStart=` / `Environment="JOPS_HOME=..."` to
  match wherever you copied the app (defaults assume
  `/opt/juniper-ops-dashboard`)
- the `--port` if `8001` is already in use on this host

Then install and start it:

```bash
sudo cp juniper-ops-dashboard.service /etc/systemd/system/juniper-ops-dashboard.service
sudo systemctl daemon-reload
sudo systemctl enable --now juniper-ops-dashboard
sudo systemctl status juniper-ops-dashboard
```

Check logs any time with:

```bash
journalctl -u juniper-ops-dashboard -f
```

## 5. Firewall

```bash
sudo ufw allow 8001/tcp
```

## Admin login

A single admin username and password are generated automatically the first
time the app starts — there's nothing to set up. Retrieve them from
whichever server you deployed to:

```bash
cat $JOPS_HOME/admin_credentials.txt
# or, if running under systemd:
journalctl -u juniper-ops-dashboard | grep "Generated admin credentials"
```

(`$JOPS_HOME` defaults to `~/.juniper_ops_dashboard`, or wherever you set it
per the instructions above.) The password is only ever shown this one time
— it's stored as a salted hash afterward, not in plaintext. If you lose it,
generate a new one:

```bash
source venv/bin/activate   # or wherever your venv lives
python -m app.reset_admin
```

Logging in opens a 12-hour session (cookie-based). **Logout** is in the top
nav once you're in.

## Setting up email notifications

Open **Email Settings** in the top nav and fill in your SMTP provider's
host, port, security mode (STARTTLS/SSL/None), username/password, a from
address, and one or more comma-separated recipient addresses. Click **Send
Test Email** to confirm it works, then tick whichever of "send alert email"
/ "send daily summary email" you want. Settings are stored immediately —
there's nothing to restart.

## Updating to a newer version

```bash
cd juniper-ops-dashboard
git pull
source venv/bin/activate
pip install -r requirements.txt
sudo systemctl restart juniper-ops-dashboard   # if running under systemd
```

## Security notes

- The switch list and every switch's dashboard are **public by design** —
  viewable by anyone who can reach the HTTP port, no login required. Admin
  login is required for anything that changes state (add/remove a switch,
  Execute Now, email settings, Manage Commands). If even read-only
  visibility is too much for your environment, put the whole app behind a
  reverse proxy or VPN instead of exposing it directly.
- The admin session cookie is signed with a secret key generated on first
  run and stored in `$JOPS_HOME/session_secret.key`. Treat it like any
  other credential file — if it leaks, forged sessions become possible.
- Switch passwords and the SMTP password are encrypted at rest (Fernet/AES)
  using a key generated on first run and stored in `$JOPS_HOME/secret.key`
  with `0600` permissions. The admin password itself is never stored in
  plaintext — only a salted PBKDF2 hash, in the database. Protect
  `$JOPS_HOME` like any other credential store, and back it up (losing
  `secret.key` makes stored switch/SMTP passwords unrecoverable; losing the
  whole directory loses history too, and the admin account along with it —
  `python -m app.reset_admin` recreates one).
- Nothing in this repo sends switch, SMTP, or admin credentials anywhere
  except the switch itself and the SMTP server you configured.
