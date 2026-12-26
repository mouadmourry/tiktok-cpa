"""Sends a phone alert (ntfy) when a watched offer closes, reopens or changes its payout."""
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

FEED = os.environ.get("FEED_URL", "https://dtvpp42hfuyb2.cloudfront.net/public/offers/feed.php")
NTFY = os.environ.get("NTFY_URL", "https://ntfy.sh")
STATE = os.environ.get("STATE_FILE", "state/state.json")
RETRY_WAIT = float(os.environ.get("RETRY_WAIT", "20"))
USER_ID = "491700"
# One public IP per country: the feed uses it only to pick the country.
IPS = {"US": "8.8.8.8", "GB": "212.58.244.70", "FR": "80.67.169.12",
       "AT": "195.3.96.67", "IE": "134.226.1.1"}
UA = {
    "ios": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1",
    "android": "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Mobile Safari/537.36",
}
# (label, offer id, device, country). The feed holds only the top 10 offers per device and country.
# Cleanfox iOS US and DE are left out: they rank below the top 10, so the feed never lists them.
WATCH = [
    ("Swagbucks iOS US", "f0J6oZS9JFyjyCk", "ios", "US"),
    ("Reco Social iOS US", "f0J6oZRVNBvhbjY", "ios", "US"),
    ("Cleanfox Android US", "f0J6oZOsla5Q0Nq", "android", "US"),
    ("Cleanfox Android GB", "f0J864UM7xpwEfZ", "android", "GB"),
    ("Cleanfox Android FR", "f0J863STMunKluF", "android", "FR"),
    ("Cleanfox Android AT", "f0J866VU13QgUrS", "android", "AT"),
    ("Cleanfox Android IE", "f0J866ViVsL3bYg", "android", "IE"),
    ("Cleanfox iOS GB", "f0J864UFZg8wLDs", "ios", "GB"),
    ("Cleanfox iOS AT", "f0J866VOQUIm9VJ", "ios", "AT"),
    ("Cleanfox iOS IE", "f0J866VZi396Rgb", "ios", "IE"),
    ("Cleanfox iOS FR", "f0J863SNEzfzPV4", "ios", "FR"),
]
FAILS_BEFORE_ALERT = 8


def feed(device, country, key):
    query = urllib.parse.urlencode(
        {"user_id": USER_ID, "api_key": key, "ip": IPS[country], "user_agent": UA[device]})
    req = urllib.request.Request(FEED + "?" + query, headers={"User-Agent": UA[device]})
    with urllib.request.urlopen(req, timeout=30) as res:
        text = res.read().decode("utf-8").strip()
    text = re.sub(r"^[\w$.?]*\((.*)\);?$", r"\1", text, flags=re.S)
    rows = json.loads(text)
    offers = {str(o.get("id", "")): dollars(o.get("payout")) for o in rows}
    if not offers:
        raise ValueError("empty feed")
    # Whole numbers with at least one of 100 or more mean the feed counts in cents.
    known = [p for p in offers.values() if p is not None]
    if known and max(known) >= 100 and all(p == int(p) for p in known):
        offers = {i: None if p is None else p / 100 for i, p in offers.items()}
    return offers


def dollars(raw):
    """Payout as a dollar amount, or None when it can't be read."""
    try:
        return round(float(str(raw).replace("$", "").replace(",", "")), 2)
    except ValueError:
        return None


def notify(topic, title, message, tag, priority=3):
    body = json.dumps({"topic": topic, "title": title, "message": message,
                       "tags": [tag], "priority": priority}).encode("utf-8")
    req = urllib.request.Request(NTFY, data=body, headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=30).read()


def main():
    key = os.environ.get("ADBLUE_API_KEY", "").strip()
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not key or not topic:
        print("Secrets ADBLUE_API_KEY / NTFY_TOPIC are not set yet. Nothing to do.")
        return 0
    try:
        with open(STATE, encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    offers = state.setdefault("offers", {})
    new_watch = any(w[0] not in offers for w in WATCH) or "payouts" not in state
    payouts = state.setdefault("payouts", {})

    try:
        feeds = {(d, c): feed(d, c, key) for d, c in {(d, c) for _, _, d, c in WATCH}}
        # An offer that is missing is checked twice more before it counts as closed.
        for _ in range(2):
            missing = {(d, c) for n, i, d, c in WATCH
                       if i not in feeds[d, c] and offers.get(n) != "closed"}
            if not missing:
                break
            time.sleep(RETRY_WAIT)
            for d, c in missing:
                feeds[d, c] = {**feeds[d, c], **feed(d, c, key)}
    except Exception as err:  # never print the URL: it holds the key
        state["fails"] = state.get("fails", 0) + 1
        print("Feed error:", type(err).__name__, "in a row:", state["fails"])
        if state["fails"] == FAILS_BEFORE_ALERT:
            notify(topic, "المراقبة واقفة", "ما قدرتش نقرا العروض ديال AdBlue. شوف الـAPI key.", "warning")
        save(state)
        return 0
    state["fails"] = 0

    lines = []
    for name, offer_id, device, country in WATCH:
        now = "open" if offer_id in feeds[device, country] else "closed"
        before = offers.get(name)
        print(name, before, "->", now)
        pay, old = feeds[device, country].get(offer_id), payouts.get(name)
        lines.append(("✅ " if now == "open" else "⛔ مسدود: ") + name + ("" if pay is None else ": $%.2f" % pay))
        if before is not None and before != now:
            if now == "closed":
                notify(topic, name + " تسد",
                       "ما بقاش باين فالعروض ديال " + country + ". تأكد من AdBlue وحيد هاد الدولة من CPAlead إلى طول.",
                       "no_entry", 4)
            else:
                notify(topic, name + " رجع", "العرض تفتح من جديد.", "white_check_mark")
        offers[name] = now
        if pay is not None:
            if old is not None and abs(pay - old) >= 0.01:  # the public log never shows amounts
                up = pay > old
                notify(topic, name + (": الـpayout طلع" if up else ": الـpayout هبط"),
                       "كان $%.2f ودابا $%.2f. %s" % (old, pay, "مزيان ليك." if up else "شوف الـbid ديالك فـCPAlead."),
                       "chart_with_upwards_trend" if up else "chart_with_downwards_trend", 3 if up else 4)
            payouts[name] = pay
    if new_watch:
        notify(topic, "المراقبة خدامة", "\n".join(lines), "eyes")
    save(state)
    return 0


def save(state):
    os.makedirs(os.path.dirname(STATE) or ".", exist_ok=True)
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(state, f)


if __name__ == "__main__":
    sys.exit(main())
