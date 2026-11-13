import os
import sys
import json
import re
import datetime
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import requests
import jwt as pyjwt
from supabase import create_client, Client
from security import decrypt_value

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

if not SUPABASE_URL or not SUPABASE_KEY:
    print("[FATAL] Supabase credentials missing from environment.")
    sys.exit(1)

supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)
BASE_URL = "https://api.spacebasic.com"

ALERT_SENDER_EMAIL = os.getenv("ALERT_SENDER_EMAIL")
ALERT_SENDER_PASSWORD = os.getenv("ALERT_SENDER_PASSWORD")

# Explicit IST Timezone (UTC + 5:30)
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


def send_expiration_notification(recipient_email, user_identifier):
    if not ALERT_SENDER_EMAIL or not ALERT_SENDER_PASSWORD:
        print(f"[ALERT WARNING] Alert sender credentials missing. Skipping email to {recipient_email}.")
        return

    subject = "⚠️ MessConquers: SpaceBasic Session Expired / Authentication Failed"
    body = (
        f"Hi Hunter,\n\n"
        f"Your SpaceBasic session link or credentials for [{user_identifier}] have expired or failed.\n\n"
        f"Automated daily meal bookings are currently PAUSED for your account.\n\n"
        f"Please update your link or credentials to reactivate bookings:\n"
        f"https://messconquers.streamlit.app\n\n"
        f"— MessConquers Automated Bot"
    )

    msg = MIMEMultipart()
    msg["From"] = ALERT_SENDER_EMAIL
    msg["To"] = recipient_email
    msg["Subject"] = subject
    msg.attach(MIMEText(body, "plain"))

    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=10) as server:
            server.login(ALERT_SENDER_EMAIL, ALERT_SENDER_PASSWORD)
            server.sendmail(ALERT_SENDER_EMAIL, recipient_email, msg.as_string())
        print(f"[{user_identifier}] Alert email sent to {recipient_email}.")
    except Exception as e:
        print(f"[{user_identifier}] Failed to dispatch alert email: {e}")


def get_target_date_info():
    # Always calculate tomorrow's date strictly in IST (UTC+5:30)
    now_ist = datetime.datetime.now(IST)
    target_dt = now_ist + datetime.timedelta(days=1)
    return target_dt.strftime("%Y-%m-%d"), target_dt.strftime("%A").lower().strip()


def extract_user_id(token, fallback_val=None):
    try:
        decoded = pyjwt.decode(token, options={"verify_signature": False}, algorithms=["HS256", "RS256"])
        uid = decoded.get("uid") or decoded.get("sub") or decoded.get("userId")
        if uid:
            return str(uid)
    except Exception:
        pass
    return str(fallback_val) if fallback_val else ""


def resolve_authentication(user):
    auth_type = user.get("auth_type", "password")

    if auth_type == "token" and user.get("auth_token"):
        raw_token = decrypt_value(user["auth_token"]).strip()
        if not raw_token:
            raise Exception("Decrypted token was empty.")
        return raw_token.replace("Bearer ", "").strip()

    if user.get("password") and user.get("email"):
        raw_password = decrypt_value(user["password"]).strip()
        login_url = f"{BASE_URL}/authenticate/email"
        payload = {"username": user["email"].strip(), "password": raw_password}
        clean_headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/plain, */*",
            "Origin": "https://web.spacebasic.com",
            "Referer": "https://web.spacebasic.com/",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        }
        resp = requests.post(login_url, json=payload, headers=clean_headers, timeout=20)
        if resp.status_code in (200, 201):
            data = resp.json()
            token = data.get("jwt") or data.get("accessToken")
            if token:
                return token.replace("Bearer ", "").strip()
        raise Exception(f"Login failed: HTTP {resp.status_code} - {resp.text}")

    raise Exception("No valid authentication record found.")


def normalize_text(text: str) -> str:
    """Normalizes hyphens, underscores, parentheses, and extra spaces."""
    cleaned = re.sub(r"[-_()/\[\]]+", " ", str(text or "").lower())
    return " ".join(cleaned.split())


def classify_meal_diet(meal_obj: dict) -> str:
    """
    Classifies a SpaceBasic meal item into strictly one of:
    'non veg', 'eggetarian', or 'veg'.
    """
    raw_fields = " ".join([
        str(meal_obj.get("mealName") or ""),
        str(meal_obj.get("mealType") or ""),
        str(meal_obj.get("foodType") or ""),
        str(meal_obj.get("category") or ""),
        str(meal_obj.get("description") or "")
    ])
    norm = normalize_text(raw_fields)

    # Check Non-Veg first so 'non veg' is never misclassified as 'veg'
    if "non veg" in norm or "nonveg" in norm or "chicken" in norm or "mutton" in norm or "fish" in norm:
        return "non veg"

    # Check Eggetarian / Egg second
    if "egg" in norm or "eggetarian" in norm:
        return "eggetarian"

    # Otherwise it is Veg
    return "veg"


def get_day_skips(raw_skips, day_name: str) -> set:
    """Safely extracts skipped meals for day_name regardless of dict/string casing."""
    if not raw_skips:
        return set()

    if isinstance(raw_skips, str):
        try:
            raw_skips = json.loads(raw_skips)
        except Exception:
            return set()

    if not isinstance(raw_skips, dict):
        return set()

    day_key = day_name.lower().strip()
    for k, v in raw_skips.items():
        if str(k).lower().strip() == day_key:
            if isinstance(v, list):
                return {str(item).lower().strip() for item in v}
            elif isinstance(v, str):
                return {s.lower().strip() for s in v.split(",") if s.strip()}
    return set()


def fetch_menu_and_book(session, token, user_id, tenant_id, date_str, meal_type, preference):
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/plain, */*",
        "Origin": "https://web.spacebasic.com",
        "Referer": "https://web.spacebasic.com/",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    }

    menu_url = f"{BASE_URL}/api/v3/messmanager/mealsmenu?userId={user_id}&tenantId={tenant_id}&mealDate={date_str}"
    menu_resp = session.get(menu_url, headers=headers, timeout=20)
    if menu_resp.status_code != 200:
        return False, f"HTTP {menu_resp.status_code} on menu fetch"

    meals_list = menu_resp.json().get("result", {}).get("meals", [])
    if not meals_list:
        return False, f"Menu not uploaded yet for {date_str}"

    meal_slot_clean = meal_type.strip().lower()
    pref_norm = normalize_text(preference)
    if "non" in pref_norm:
        desired_diet = "non veg"
    elif "egg" in pref_norm:
        desired_diet = "eggetarian"
    else:
        desired_diet = "veg"

    # Filter meals belonging to this slot (Breakfast / Lunch / Dinner)
    slot_meals = []
    for meal in meals_list:
        m_name = normalize_text(meal.get("mealName") or "")
        if meal_slot_clean in m_name:
            slot_meals.append((meal, classify_meal_diet(meal)))

    if not slot_meals:
        return False, f"No {meal_type} slot found in menu"

    # 1. Exact diet match (e.g., Non Veg == Non Veg)
    target_meal_id = None
    matched_diet = None
    for meal, diet in slot_meals:
        if diet == desired_diet:
            target_meal_id = meal.get("mealId")
            matched_diet = diet
            break

    # 2. Smart fallback ONLY if the college is not serving that option today
    # (e.g., pure Veg day on Tuesday, or no separate Egg counter today)
    if not target_meal_id:
        for meal, diet in slot_meals:
            if diet == "veg":
                target_meal_id = meal.get("mealId")
                matched_diet = "veg (fallback - preferred diet not on menu today)"
                break
        if not target_meal_id:
            target_meal_id = slot_meals[0][0].get("mealId")
            matched_diet = slot_meals[0][1]

    if not target_meal_id:
        return False, f"No matching mealId for {meal_type} ({preference})"

    rsvp_url = f"{BASE_URL}/api/v3/messmanager/rsvpmeal"
    payload = {
        "mealId": target_meal_id,
        "userId": str(user_id),
        "status": "1",
        "createdBy": str(user_id),
        "isSpecial": 0
    }
    rsvp_resp = session.post(rsvp_url, json=payload, headers=headers, timeout=20)
    return rsvp_resp.status_code in (200, 201), f"Booked [{matched_diet}] - {rsvp_resp.text}"


def process_user(user, date_str, day_name):
    ident = user.get("spacebasic_id") or user.get("email")
    alert_email = user.get("notification_email") or user.get("email")
    row_id = user.get("id")

    print(f"\n--- Processing User Profile: {ident} ---")

    try:
        token = resolve_authentication(user)
    except Exception as auth_err:
        print(f"[{ident}] Authentication error: {auth_err}")

        if alert_email and "@" in alert_email:
            send_expiration_notification(alert_email, str(ident))

        try:
            if row_id is not None:
                supabase.table("users").update({"is_active": False}).eq("id", row_id).execute()
            elif user.get("spacebasic_id"):
                supabase.table("users").update({"is_active": False}).eq("spacebasic_id", user["spacebasic_id"]).execute()
            elif user.get("email"):
                supabase.table("users").update({"is_active": False}).eq("email", user["email"]).execute()
            print(f"[{ident}] Deactivated in Supabase until refreshed.")
        except Exception as db_e:
            print(f"[{ident}] DB pause error: {db_e}")
        return

    tenant_id = user.get("tenant_id", "143")
    uid = user.get("spacebasic_id") or extract_user_id(token)
    if not uid:
        print(f"[{ident}] Could not extract SpaceBasic User ID from token or database.")
        return

    day_skips = get_day_skips(user.get("skip_days"), day_name)
    if day_skips:
        print(f"[{ident}] Configured skips for {day_name.capitalize()}: {sorted(list(day_skips))}")

    meals_plan = [
        ("Breakfast", "Veg"),
        ("Lunch", user.get("lunch_preference") or "Non Veg"),
        ("Dinner", user.get("dinner_preference") or "Non Veg")
    ]

    session = requests.Session()
    for meal_type, pref in meals_plan:
        if meal_type.lower().strip() in day_skips:
            print(f"[{ident}] Skipping {meal_type} on {day_name.capitalize()} per skip preferences.")
            continue

        try:
            success, msg = fetch_menu_and_book(session, token, uid, tenant_id, date_str, meal_type, pref)
            if success:
                print(f"[{ident}] SUCCESS: {meal_type} (Pref: {pref}) -> {msg}")
            else:
                print(f"[{ident}] FAILED: {meal_type} -> {msg}")
        except Exception as net_err:
            print(f"[{ident}] Network exception during {meal_type}: {net_err}")


def main():
    date_str, day_name = get_target_date_info()
    print(f"[START] Processing bookings for: {date_str} ({day_name.capitalize()})")

    try:
        res = supabase.table("users").select("*").eq("is_active", True).execute()
        active_users = res.data or []
    except Exception as db_err:
        print(f"[FATAL] Could not retrieve users from Supabase: {db_err}")
        sys.exit(1)

    print(f"[ROSTER] Found {len(active_users)} active profiles.")
    for user in active_users:
        process_user(user, date_str, day_name)
    print("\n[COMPLETE] Daily run finished.")


if __name__ == "__main__":
    main()
