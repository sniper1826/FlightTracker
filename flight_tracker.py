#!/usr/bin/env python3
"""Email me when a flight price drops below a threshold.

Prices come from Google Flights through SerpApi (https://serpapi.com).

Setup:
    pip install requests

    export SERPAPI_KEY="your_serpapi_key"
    export SMTP_USER="you@gmail.com"
    export SMTP_PASSWORD="your_16_char_app_password"
    export ALERT_TO="you@gmail.com"        # optional, defaults to SMTP_USER
    export SMTP_HOST="smtp.gmail.com"      # optional
    export SMTP_PORT="587"                 # optional (587 STARTTLS, 465 SSL)

Examples:
    python flight_tracker.py --test-email
    python flight_tracker.py --from DEL --to BOM --date 2027-02-10 --threshold 5000
    python flight_tracker.py --from DEL --to BOM --date 2027-02-10 \\
        --return-date 2027-02-17 --threshold 10000 --every 6
"""

import argparse
import json
import logging
import os
import smtplib
import ssl
import sys
import time
from datetime import date, datetime
from email.message import EmailMessage
from pathlib import Path

import requests

API_URL = "https://serpapi.com/search.json"
STATE_FILE = Path(__file__).with_name("flight_tracker_state.json")

log = logging.getLogger("flight_tracker")


def iso_date(text):
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise argparse.ArgumentTypeError(f"use YYYY-MM-DD, got {text!r}")


def parse_args():
    p = argparse.ArgumentParser(description="Flight price email alerts")
    p.add_argument("--from", dest="origin", help="departure airport code, e.g. DEL")
    p.add_argument("--to", dest="destination", help="arrival airport code, e.g. BOM")
    p.add_argument("--date", type=iso_date, help="outbound date, YYYY-MM-DD")
    p.add_argument("--return-date", type=iso_date, help="omit for one-way")
    p.add_argument("--threshold", type=float, help="alert below this total price")
    p.add_argument("--currency", default="INR")
    p.add_argument("--adults", type=int, default=1)
    p.add_argument("--every", type=float, metavar="HOURS",
                   help="keep running and check every N hours")
    p.add_argument("--test-email", action="store_true",
                   help="send a test email and exit")
    args = p.parse_args()

    if not args.test_email:
        if not all([args.origin, args.destination, args.date, args.threshold]):
            p.error("--from, --to, --date and --threshold are required")
        args.origin = args.origin.upper()
        args.destination = args.destination.upper()
        if args.return_date and args.return_date < args.date:
            p.error("--return-date is before --date")
        if args.every is not None and args.every < 1:
            p.error("--every must be at least 1 hour (protects your API quota)")
    return args


def require_env(name):
    value = os.environ.get(name)
    if not value:
        sys.exit(f"Missing environment variable: {name}")
    return value


def send_email(subject, body):
    user = require_env("SMTP_USER")
    password = require_env("SMTP_PASSWORD")
    host = os.environ.get("SMTP_HOST", "smtp.gmail.com")
    port = int(os.environ.get("SMTP_PORT", "587"))

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = user
    msg["To"] = os.environ.get("ALERT_TO") or user
    msg.set_content(body)

    context = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(host, port, context=context, timeout=30) as server:
            server.login(user, password)
            server.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=30) as server:
            server.starttls(context=context)
            server.login(user, password)
            server.send_message(msg)


def find_cheapest(args):
    """Return (cheapest_flight_or_None, google_flights_url)."""
    params = {
        "engine": "google_flights",
        "api_key": require_env("SERPAPI_KEY"),
        "departure_id": args.origin,
        "arrival_id": args.destination,
        "outbound_date": args.date,
        "type": 1 if args.return_date else 2,  # 1 = round trip, 2 = one way
        "currency": args.currency,
        "adults": args.adults,
        "hl": "en",
    }
    if args.return_date:
        params["return_date"] = args.return_date

    try:
        response = requests.get(API_URL, params=params, timeout=60)
        data = response.json()
    except requests.RequestException as exc:
        # Don't log the exception text: it can contain the URL with your API key.
        raise RuntimeError(f"Request failed ({type(exc).__name__})") from None

    if not response.ok or "error" in data:
        raise RuntimeError(data.get("error", f"HTTP {response.status_code}"))

    offers = data.get("best_flights", []) + data.get("other_flights", [])
    priced = [o for o in offers if o.get("price") is not None]
    url = data.get("search_metadata", {}).get("google_flights_url", "")
    return min(priced, key=lambda o: o["price"], default=None), url


def describe(offer):
    lines = []
    for leg in offer.get("flights", []):
        dep, arr = leg["departure_airport"], leg["arrival_airport"]
        lines.append(
            f"{leg.get('airline', '?')} {leg.get('flight_number', '')}: "
            f"{dep['id']} {dep.get('time', '')} -> {arr['id']} {arr.get('time', '')}"
        )
    minutes = offer.get("total_duration")
    if minutes:
        lines.append(f"Duration: {minutes // 60}h {minutes % 60}m")
    return "\n".join(lines)


def load_state():
    try:
        return json.loads(STATE_FILE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def check(args):
    offer, url = find_cheapest(args)
    if offer is None:
        log.warning("No priced flights found")
        return

    price = offer["price"]
    route = f"{args.origin} -> {args.destination}"
    log.info("%s on %s: cheapest %s %s (target below %s)",
             route, args.date, args.currency, price, args.threshold)

    # One entry per search, so you can track several routes.
    key = "|".join(map(str, [args.origin, args.destination, args.date,
                             args.return_date, args.adults, args.currency,
                             args.threshold]))
    state = load_state()
    last_alert = state.get(key)

    if price >= args.threshold:
        # Price went back up, so the next drop should alert again.
        if state.pop(key, None) is not None:
            STATE_FILE.write_text(json.dumps(state, indent=2))
        return

    if last_alert is not None and price >= last_alert:
        log.info("Already alerted at %s, not emailing again", last_alert)
        return

    trip = f"Outbound: {args.date}"
    if args.return_date:
        trip += f"\nReturn: {args.return_date} (price covers the round trip; "\
                "flights below are outbound only)"

    send_email(
        f"Flight alert: {route} now {args.currency} {price:,}",
        f"The price is below your threshold of {args.currency} "
        f"{args.threshold:,.0f}.\n\n"
        f"Route: {route}\n{trip}\nAdults: {args.adults}\n"
        f"Price: {args.currency} {price:,}\n\n"
        f"{describe(offer)}\n\nBook or verify: {url}\n\n"
        f"Checked: {datetime.now():%Y-%m-%d %H:%M}",
    )
    log.info("Alert email sent")

    # Saved only after a successful send, so failed emails are retried.
    state[key] = price
    STATE_FILE.write_text(json.dumps(state, indent=2))


def main():
    args = parse_args()
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")

    if args.test_email:
        send_email("Flight tracker test", "Your email settings work.")
        log.info("Test email sent")
        return

    while True:
        try:
            check(args)
        except (RuntimeError, OSError, smtplib.SMTPException) as exc:
            log.error("Check failed: %s", exc)
            if not args.every:
                sys.exit(1)
        if not args.every:
            break
        time.sleep(args.every * 3600)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log.info("Stopped")