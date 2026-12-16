# Flight Tracker

Emails you when a flight price drops below a threshold you set.

Prices come from Google Flights via [SerpApi](https://serpapi.com). The script
searches a route once, or keeps checking every few hours with `--every`, and
sends an email the first time the cheapest total fare falls under your
threshold. It re-alerts only when the price drops again after going back up.

## Requirements

- Python 3.7+ (uses `date.fromisoformat`)
- A SerpApi account and API key
- An email account for sending alerts (Gmail app password works out of the box)

## Install

```bash
python -m venv venv
venv\Scripts\activate        # Windows
pip install -r requirements.txt
```

## Configure

The script reads everything from environment variables:

| Variable       | Required | Purpose                                              |
|---------------|----------|------------------------------------------------------|
| `SERPAPI_KEY` | yes      | Your SerpApi API key                                 |
| `SMTP_USER`   | yes      | Sender email, e.g. `you@gmail.com`                   |
| `SMTP_PASSWORD` | yes    | Email password or 16-char Gmail app password         |
| `ALERT_TO`    | no       | Recipient; defaults to `SMTP_USER`                  |
| `SMTP_HOST`   | no       | Defaults to `smtp.gmail.com`                         |
| `SMTP_PORT`   | no       | Defaults to `587` (STARTTLS). `465` switches to SSL |

PowerShell:

```powershell
$env:SERPAPI_KEY  = "your_serpapi_key"
$env:SMTP_USER    = "you@gmail.com"
$env:SMTP_PASSWORD = "your_16_char_app_password"
$env:ALERT_TO     = "you@gmail.com"   # optional
```

bash:

```bash
export SERPAPI_KEY="your_serpapi_key"
export SMTP_USER="you@gmail.com"
export SMTP_PASSWORD="your_16_char_app_password"
export ALERT_TO="you@gmail.com"       # optional
```

For Gmail, the password must be an [app password](https://support.google.com/accounts/answer/185833),
not your normal login password.

## Usage

Send a test email to verify SMTP settings, then exit:

```bash
python flight_tracker.py --test-email
```

Single check of a one-way route:

```bash
python flight_tracker.py --from DEL --to BOM --date 2027-02-10 --threshold 5000
```

Round trip, checked every 6 hours until stopped:

```bash
python flight_tracker.py --from DEL --to BOM --date 2027-02-10 `
    --return-date 2027-02-17 --threshold 10000 --every 6
```

### Options

| Flag          | Meaning                                            |
|---------------|----------------------------------------------------|
| `--from`      | Departure airport code (IATA), e.g. `DEL`          |
| `--to`        | Arrival airport code (IATA), e.g. `BOM`            |
| `--date`      | Outbound date, `YYYY-MM-DD` (required)             |
| `--return-date` | Return date; omit for one-way                    |
| `--threshold` | Alert when the total price drops below this       |
| `--currency`  | Defaults to `INR`                                  |
| `--adults`    | Number of adults, defaults to 1                    |
| `--every`     | Keep running and re-check every N hours (min 1)    |
| `--test-email` | Send a test email and exit                        |

`--from`, `--to`, `--date` and `--threshold` are required unless you pass
`--test-email`.

## How alerting works

Each search (route, dates, passengers, currency, threshold) gets its own entry
in `flight_tracker_state.json` next to the script. That file records the price
you were last emailed about:

- If the price is at or above your threshold, nothing is sent and the state
  entry is cleared, so the next drop alerts again.
- If the price is below the threshold but not lower than the last alerted
  price, no repeat email is sent.
- The state entry is written only after the email succeeds, so a failed send is
  retried on the next check.

Running several routes with `--every` needs one process per route, since each
process holds one set of arguments.

## Notes

- One SerpApi search is used per check. Watch your plan's search quota when
  using small `--every` intervals.
- The round-trip price covers the whole journey, but the flight details in the
  email describe the outbound leg only; use the included Google Flights link to
  verify before booking.
- Transient errors (network, SMTP, API) are logged and skipped in watch mode;
  a one-shot check exits with an error instead.
