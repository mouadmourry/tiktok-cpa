"""Watches AdBlue offers, alerts the phone (ntfy), and pauses / restarts the matching CPAlead campaigns.

An offer has to stay closed for GRACE minutes before anything happens. Then the alert is sent and,
when every offer of a campaign in AUTO is closed, the campaign is paused. It is started again on the
first check that sees an offer open, and only if this script paused it.
"""
import json
import os
import re
import sys
import time
import urllib.error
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
    "desktop": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "android": "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Mobile Safari/537.36",
}
# (label, offer id, device, country). The feed holds only the top 10 offers per device and country.
# Cleanfox iOS US and DE are left out: they rank below the top 10, so the feed never lists them.
WATCH = [
    ("Swagbucks iOS US", "f0J6oZS9JFyjyCk", "ios", "US"),
    ("Reco 1 Game iOS US", "f0J8il7NqdePywT", "ios", "US"),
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
# Campaigns this script may pause and start: id -> (label, the watched offers behind it).
# Every offer of the campaign must be in WATCH, or an open one could be missed.
# Cleanfox iOS (5547706) is left out for that reason: its US and DE offers are not in the feed.
AUTO = {
    5547623: ("Cleanfox Android", ["Cleanfox Android US", "Cleanfox Android GB", "Cleanfox Android FR",
                                   "Cleanfox Android AT", "Cleanfox Android IE"]),
    5543018: ("Swagbucks iOS US", ["Swagbucks iOS US"]),
    5547725: ("Reco Social iOS US", ["Reco 1 Game iOS US"]),
}
# Only printed in the log, to see whether the feed lists them.
PROBE = [("TikTok iOS US", "f0J824FAvxljDjE", "ios", "US"),
         ("Cleanfox iOS US", "f0J6oZNN18Dw6r1", "ios", "US"),
         ("Avast Desktop US", "f0J6oYeNdk64MCA", "desktop", "US"),
         ("Avast Desktop GB", "f0J6oYeFcivesXY", "desktop", "GB")]
CPALEAD = os.environ.get("CPALEAD_URL", "https://www.cpalead.com") + "/api/v1/advertiser/campaigns/"
GRACE = 45 * 60
SLACK = 3 * 60  # checks run every 15 minutes, give or take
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


class ApiError(Exception):
    pass


def cpalead(token, method, path, headers=None):
    """One CPAlead API call. Returns (data, etag). The token and the reply body never reach the log."""
    req = urllib.request.Request(CPALEAD + path, method=method, headers={
        "Authorization": "Bearer " + token, "Accept": "application/json",
        "User-Agent": "offer-monitor/1.0", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            return json.loads(res.read().decode("utf-8"))["data"], res.headers.get("ETag")
    except urllib.error.HTTPError as err:
        try:
            code = str(json.loads(err.read().decode("utf-8"))["error"]["code"])[:60]
        except Exception:
            code = ""
        raise ApiError(("%s %s" % (err.code, code)).strip()) from None
    except Exception as err:
        raise ApiError(type(err).__name__) from None


def action(token, cid, name, now, headers=None):
    key = "offer-monitor-%s-%s-%d" % (name, cid, now)
    return cpalead(token, "POST", "%s/actions/%s" % (cid, name), {"Idempotency-Key": key, **(headers or {})})[0]


def pause(token, cid, now):
    """True when this call paused the campaign, False when it was not running anyway."""
    if cpalead(token, "GET", str(cid))[0]["state"].get("desired_state") != "active":
        return False
    if action(token, cid, "pause", now)["state"].get("desired_state") != "paused":
        raise ApiError("still active after pause")
    return True


def start(token, cid, now):
    """True when this call started the campaign, False when the owner had already started it."""
    if cpalead(token, "GET", str(cid))[0]["state"].get("desired_state") == "active":
        return False
    preview, etag = cpalead(token, "GET", "%s/launch-preview" % cid)
    if dollars(preview.get("charge_now")) != 0:  # never pay to restart; None counts as unknown
        raise ApiError("launch fee")
    if not etag:
        raise ApiError("no ETag")
    done = action(token, cid, "start", now, {"If-Match": etag, "X-Max-Launch-Fee": "0.00"})
    if done["state"].get("desired_state") != "active":
        raise ApiError("still paused after start")
    return True


def tell(*args):
    """An alert that must not stop the run: a campaign may just have been paused or started."""
    try:
        notify(*args)
    except Exception as err:
        print("Alert not sent:", type(err).__name__)


def automate(token, topic, state, offers, closed, now):
    """Pauses and starts the AUTO campaigns."""
    auto = state.setdefault("auto", {})
    if now - state.get("auto_checked", 0) >= 24 * 3600:  # first run, then once a day
        try:
            for cid in AUTO:
                cpalead(token, "GET", str(cid))
        except ApiError as err:
            print("CPAlead check failed:", err)
            state["auto_ready"] = False
            if state.get("auto_error") != str(err):
                tell(topic, "التوقيف الأوتوماتيكي ما خدامش", "CPAlead رجعات: %s. شوف الـtoken فـGitHub." % err, "warning", 4)
                state["auto_error"] = str(err)
            return
        state["auto_checked"] = now
        state.pop("auto_error", None)
        if not state.get("auto_ready"):
            tell(topic, "التوقيف الأوتوماتيكي خدام",
                 "كيراقب: " + "، ".join(label for label, _ in AUTO.values()), "robot")
        state["auto_ready"] = True
    for cid, (label, names) in AUTO.items():
        mine = auto.setdefault(str(cid), {})
        any_open = any(offers.get(n) == "open" for n in names)
        due = not any_open and all(ripe(closed.get(n), now) for n in names)
        try:
            if any_open:
                mine.pop("handled", None)
                if mine.get("paused"):
                    started = start(token, cid, now)
                    mine.pop("paused")
                    save(state)
                    print(label, "started" if started else "was already running")
                    if started:
                        tell(topic, "▶️ " + label + " رجعات", "العرض تحل، والكومباني خدامة دابا فـCPAlead.", "white_check_mark")
            elif due and not mine.get("paused") and not mine.get("handled"):
                if pause(token, cid, now):
                    mine["paused"] = True
                    save(state)
                    print(label, "paused")
                    tell(topic, "⏸️ " + label + " وقفات",
                           "العرض مسدود من 45 دقيقة. غادي نرجعها منين يتحل.", "no_entry", 4)
                else:
                    print(label, "was not running, left alone")
                mine["handled"] = True
            mine.pop("error", None)
        except (ApiError, KeyError, TypeError, AttributeError) as err:
            print(label, "CPAlead error:", err)
            if mine.get("error") != str(err):  # one alert per problem; tried again on the next check
                tell(topic, label + ": خاصك تشوفها",
                     "ما قدرتش %s (%s). ديرها بيدك فـCPAlead." % ("نرجعها" if any_open else "نوقفها", err), "warning", 5)
                mine["error"] = str(err)


def ripe(entry, now):
    """Closed for the whole grace time, and seen closed on at least three checks."""
    return bool(entry) and now - entry["since"] >= GRACE - SLACK and entry["checks"] >= 3


def main():
    key = os.environ.get("ADBLUE_API_KEY", "").strip()
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    token = os.environ.get("CPALEAD_TOKEN", "").strip()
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
    closed = state.setdefault("closed", {})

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

    clock = time.time()
    for name, offer_id, device, country in PROBE:
        try:
            if (device, country) not in feeds:
                feeds[device, country] = feed(device, country, key)
            print("probe", name, "listed" if offer_id in feeds[device, country] else "not listed")
        except Exception as err:  # only a log line, never a reason to stop
            print("probe", name, "failed:", type(err).__name__)
    single = {names[0] for _, names in AUTO.values() if len(names) == 1} \
        if token and state.get("auto_ready") else set()
    lines = []
    for name, offer_id, device, country in WATCH:
        now = "open" if offer_id in feeds[device, country] else "closed"
        before = offers.get(name)
        print(name, before, "->", now)
        pay, old = feeds[device, country].get(offer_id), payouts.get(name)
        lines.append(("✅ " if now == "open" else "⛔ مسدود: ") + name + ("" if pay is None else ": $%.2f" % pay))
        if now == "closed":
            entry = closed.setdefault(name, {"since": clock, "checks": 0, "told": before is None})
            entry["checks"] += 1
            if ripe(entry, clock) and not entry["told"]:
                entry["told"] = True
                if name not in single:  # those get the pause alert instead
                    notify(topic, name + " تسد",
                           "مسدود من 45 دقيقة. شوف AdBlue، وحيد " + country + " من CPAlead إلى طول.",
                           "no_entry", 4)
        else:
            entry = closed.pop(name, None)
            if entry and entry["told"] and name not in single:
                notify(topic, name + " رجع", "العرض تحل من جديد.", "white_check_mark")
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
    if token:
        automate(token, topic, state, offers, closed, clock)
    else:
        print("CPALEAD_TOKEN is not set: campaigns are not paused automatically.")
    save(state)
    return 0


def save(state):
    os.makedirs(os.path.dirname(STATE) or ".", exist_ok=True)
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(state, f)


if __name__ == "__main__":
    sys.exit(main())
