"""
DOOMSDAY ALERT - District checker

What it does:
  1. Opens the District page for Avengers: Doomsday (Chennai).
  2. Reads the list of theatres that have shows on TARGET_DATE.
  3. Compares with the theatres it has already seen (saved in state_district.json).
  4. Sends an iPhone alert (via ntfy) for every NEW theatre, with its first show time.

Usage:
  python check_district.py                       normal run
  python check_district.py --file district.html  test using a saved page (no internet needed)
  python check_district.py --dry-run             print alerts instead of sending them
  python check_district.py --test                send one test alert to your iPhone
"""

import argparse
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

# ---------------- SETTINGS ----------------
TARGET_DATE = "2026-12-17"  # opening day

# One entry per language/format version of the movie on District.
# To watch another version (e.g. English), add another line with its link.
SOURCES = [
    {
        "label": "Tamil",
        "url": "https://www.district.in/movies/avengers-doomsday-movie-tickets-in-chennai-MV176735?frmtid=chjP5dFQh1",
    },
    {
        "label": "English",
        "url": "https://www.district.in/movies/avengers-doomsday-movie-tickets-in-chennai-MV176735?frmtid=Mm5dpqTqJz",
    },
]

STATE_FILE = "state_district.json"
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "PASTE-YOUR-TOPIC-HERE")
USER_AGENT = "DoomsdayAlert/1.0 (personal use)"
IST = timezone(timedelta(hours=5, minutes=30))
# ------------------------------------------


def now_text():
    return datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST")


def fetch_html(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def parse_theatres(html):
    """Return {theatre_id: info} for theatres with shows on TARGET_DATE."""
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        raise ValueError("Page data not found (site layout changed, or we were blocked).")
    data = json.loads(m.group(1))
    by_key = data["props"]["pageProps"]["data"]["serverState"]["movieSessions"]
    block = next(iter(by_key.values()))

    addresses = {}
    for group in ("nearbyCinemas", "farCinemas"):
        for c in block.get("pageData", {}).get(group, []):
            addresses[str(c["id"])] = c.get("cinemaInfo", {}).get("address", "")

    theatres = {}
    for entry in block.get("arrangedSessions", []):
        shows = [s for s in entry.get("sessions", []) if s.get("showDate") == TARGET_DATE]
        if not shows:
            continue
        shows.sort(key=lambda s: s["showTimeISO"])
        tid = str(entry["entityCode"])
        theatres[tid] = {
            "name": entry["entityName"],
            "address": addresses.get(tid, ""),
            "first_show": shows[0]["showTimeText"],
            "show_count": len(shows),
            "shows_with_seats": sum(1 for s in shows if (s.get("avail") or 0) > 0),
            "url": "https://www.district.in" + entry.get("entityUrl", ""),
        }
    return theatres


def send_alert(title, body, click_url=None, dry_run=False):
    if dry_run:
        print(f"\n[DRY RUN] {title}\n{body}\n")
        return
    if NTFY_TOPIC.startswith("PASTE"):
        sys.exit("Set your ntfy topic first (see instructions).")
    headers = {
        "Title": title,
        "Priority": "high",
        "Tags": "rotating_light",
        "User-Agent": USER_AGENT,
    }
    if click_url:
        headers["Click"] = click_url
    req = urllib.request.Request(
        f"https://ntfy.sh/{NTFY_TOPIC}",
        data=body.encode("utf-8"),
        headers=headers,
        method="POST",
    )
    urllib.request.urlopen(req, timeout=20).close()


def build_body(label, t):
    return (
        f"Movie: Avengers: Doomsday ({label})\n"
        f"Theatre: {t['name']}\n"
        f"Location: {t['address'] or 'Chennai'}\n"
        f"Status: Bookings OPEN for {TARGET_DATE} ({t['show_count']} shows)\n"
        f"First show: {t['first_show']}\n"
        f"Detected: {now_text()}\n"
        f"Link: {t['url']}"
    )


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    return {"seen": {}}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", help="read this saved HTML file instead of the website")
    ap.add_argument("--dry-run", action="store_true", help="print alerts, don't send or save")
    ap.add_argument("--test", action="store_true", help="send one test alert and stop")
    args = ap.parse_args()

    if args.test:
        try:
            send_alert("DOOMSDAY ALERT test", f"Test alert sent at {now_text()}")
            print("Test alert sent. Check your iPhone now.")
        except Exception as e:
            print(f"FAILED to send test alert: {e}")
            sys.exit(1)
        return

    state = load_state()
    problems = 0
    sources = SOURCES[:1] if args.file else SOURCES

    for src in sources:
        label = src["label"]
        try:
            if args.file:
                with open(args.file, encoding="utf-8", errors="ignore") as f:
                    html = f.read()
            else:
                html = fetch_html(src["url"])
            theatres = parse_theatres(html)
        except Exception as e:
            print(f"[{label}] ERROR: {e}")
            problems += 1
            continue

        if not theatres:
            # Looks like a glitch rather than a real "no theatres" - don't touch the memory.
            print(f"[{label}] 0 theatres found for {TARGET_DATE}; ignoring this run.")
            problems += 1
            continue

        print(f"[{label}] {len(theatres)} theatres have shows on {TARGET_DATE}.")

        # Is this the first time we are looking at this language version?
        label_known = any(k.startswith(label + "|") for k in state["seen"])

        if not label_known:
            # First look: remember what is already open and send ONE summary.
            names = "\n".join(f"- {t['name']} (first show {t['first_show']})" for t in theatres.values())
            try:
                send_alert(
                    f"DOOMSDAY ALERT is watching ({label})",
                    f"{label} version: {len(theatres)} Chennai theatres already open for {TARGET_DATE}:\n{names}\n\n"
                    "You will be alerted when a NEW theatre opens.",
                    dry_run=args.dry_run,
                )
                for tid, t in theatres.items():
                    state["seen"][f"{label}|{tid}"] = {"name": t["name"], "first_seen": now_text()}
                print(f"[{label}] Summary sent and {len(theatres)} theatres remembered.")
            except Exception as e:
                # Nothing is remembered, so this is retried on the next run.
                print(f"[{label}] Could not send summary: {e}")
                problems += 1
            continue

        new = {tid: t for tid, t in theatres.items() if f"{label}|{tid}" not in state["seen"]}
        for tid, t in new.items():
            try:
                send_alert(
                    f"DOOMSDAY ALERT: new theatre open! ({label})",
                    build_body(label, t),
                    click_url=t["url"],
                    dry_run=args.dry_run,
                )
                state["seen"][f"{label}|{tid}"] = {"name": t["name"], "first_seen": now_text()}
                print(f"[{label}] ALERT sent: {t['name']}")
            except Exception as e:
                # Not marked as seen, so we try again on the next run.
                print(f"[{label}] Could not send alert for {t['name']}: {e}")
                problems += 1

        if not new:
            print(f"[{label}] Nothing new.")

    if not args.dry_run:
        save_state(state)
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
