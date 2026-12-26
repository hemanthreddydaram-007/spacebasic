# SpaceBasic Meal Auto-Booker (Mess Conquers / DHR AutoBook)

Automated daily hostel meal booking system for **SpaceBasic**, backed by **Supabase**, **Fernet encryption** (`cryptography`), a **Streamlit** registration/status portal, and a **GitHub Actions** runner.

---

## Repository Structure

```text
spacebasic/
├── .github/
│   └── workflows/
│       └── book.yml        # GitHub Actions runner executing python main.py
├── app.py                  # Streamlit portal ("Mess Conquers") for signup, prefs & pause/resume
├── main.py                 # Batch booking engine calling SpaceBasic API + Gmail SMTP alerts
├── security.py             # Fernet (AES-128-CBC + HMAC) encrypt/decrypt helpers
├── index.html              # Static wrapper embedding https://autobook.streamlit.app/?embed=true
├── requirements.txt        # Python dependencies (with bumped security floor versions)
└── README.md
```

---

## How It Works

1. **Registration (`app.py`):** Students register in the Streamlit UI using either:
   - **Option A (Password):** SpaceBasic login email + password (used by `main.py` to fetch a fresh JWT from `POST /authenticate/email`).
   - **Option B (Token / Magic Link):** SpaceBasic User ID, alert email, and a Bearer token or auth URL (query params `token`, `jwt`, or `auth` are extracted automatically).
   - Secrets are encrypted via `security.encrypt_value` (Fernet) and upserted into the Supabase `users` table along with `lunch_preference`, `dinner_preference` (`Non Veg` / `Eggetarian` / `Veg`), and per-day `skip_days`.
2. **Status & Vacation Toggle (`app.py`):** Users look up their profile by SpaceBasic User ID or login email and toggle `is_active` between active and paused.
3. **Daily Booking Runner (`main.py`):**
   - Computes tomorrow's date in **IST (UTC+5:30)**.
   - Fetches all rows in Supabase `users` where `is_active = True`.
   - Authenticates (decrypting password or Bearer token) and books **Breakfast (Veg)**, **Lunch (configured preference, default `Non Veg`)**, and **Dinner (configured preference, default `Non Veg`)** unless skipped for that weekday.
   - Calls `GET https://api.spacebasic.com/api/v3/messmanager/mealsmenu` and classifies items as `non veg`, `eggetarian`, or `veg`, falling back to `veg` (then the first slot item) if the preferred diet is unavailable.
   - Submits RSVP via `POST https://api.spacebasic.com/api/v3/messmanager/rsvpmeal` (`status: "1"`, `isSpecial: 0`).
   - On authentication failure, optionally emails the user via Gmail SMTP (`smtp.gmail.com:465`) and sets `is_active = False` in Supabase until credentials are refreshed.
4. **CI Execution (`.github/workflows/book.yml`):** Pins `actions/checkout` and `actions/setup-python` to immutable commit SHAs on Python 3.10 and runs `python main.py`.

---

## Environment Variables & Secrets

| Variable | Used By | Required | Description |
|---|---|---|---|
| `SUPABASE_URL` | `app.py`, `main.py` | Yes | Supabase project URL |
| `SUPABASE_KEY` | `app.py`, `main.py` | Yes | Supabase API key |
| `SECRET_KEY` or `ENCRYPTION_KEY` | `security.py` | Yes | Valid base64-encoded 32-byte Fernet key |
| `ALERT_SENDER_EMAIL` | `main.py` | Optional | Gmail address used for expiry alerts |
| `ALERT_SENDER_PASSWORD` | `main.py` | Optional | Gmail app password for SMTP SSL (`465`) |

> For `app.py`, values can be provided via environment variables or `.streamlit/secrets.toml` (gitignored). `main.py` reads strictly from environment variables (injected via GitHub Actions Secrets in `book.yml`).

Generate a Fernet key if needed:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

---

## Supabase `users` Table Columns

No SQL schema file is included in the repository. Code in `app.py` and `main.py` references these columns on `users`:

- `id`
- `name`
- `tenant_id` (defaults to `"143"`)
- `auth_type` (`"password"` or `"token"`)
- `email` (conflict key for password accounts)
- `password` (Fernet-encrypted)
- `spacebasic_id` (conflict key for token accounts)
- `auth_token` (Fernet-encrypted)
- `notification_email`
- `lunch_preference`
- `dinner_preference`
- `skip_days` (JSON object mapping lowercase weekday -> list of lowercase meal names)
- `is_active` (boolean)

---

## Running Locally

```bash
pip install -r requirements.txt

# Launch the Streamlit portal
streamlit run app.py

# Run one booking pass for tomorrow (IST)
python main.py
```

---

## Known Notes & Limitations

- **Manual-only GitHub Actions trigger:** `.github/workflows/book.yml` only configures `workflow_dispatch:` (no `schedule:` cron trigger), even though `app.py` displays *"Daily execution window triggers automatically at 08:00 AM IST."* Add a `schedule:` trigger (e.g., `30 2 * * *` UTC) or invoke it via an external scheduler for unattended daily runs.
- **Broken video link in `index.html`:** The `<video>` tag references `Screen%20Recording%202026-08-08%20151423.mp4`, which was deleted in commit `820cc34` (still present in git history, contributing to the ~9.4 MB repo size).
- **Mismatched Streamlit URLs:** `index.html` embeds `https://autobook.streamlit.app/?embed=true`, while expiry emails in `main.py` link to `https://messconquers.streamlit.app`.
- **Unauthenticated profile lookup/toggle:** `app.py` allows querying user records and toggling `is_active` using only a SpaceBasic User ID or email with no login verification; restrict exposure or add auth if deploying publicly.
- **JWT decoding:** `extract_user_id` in `main.py` decodes tokens with `verify_signature=False` purely to read `uid`/`sub`/`userId` when `spacebasic_id` is absent.
