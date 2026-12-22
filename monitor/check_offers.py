"""Sends a phone alert (ntfy) when a watched offer closes or reopens."""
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
US_IP = "8.8.8.8"  # the feed uses it only to pick the country
UA = {
    "ios": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1",
    "android": "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Mobile Safari/537.36",
}
# (name in the feed, device). The feed holds only the top 10 offers per device.
WATCH = [("Swagbucks iOS CPE", "ios"), ("Cleanfox Android CPR", "android")]
FAILS_BEFORE_ALERT = 8


def feed(device, key):
    query = urllib.parse.urlencode(
        {"user_id": USER_ID, "api_key": key, "ip": US_IP, "user_agent": UA[device]})
    req = urllib.request.Request(FEED + "?" + query, headers={"User-Agent": UA[device]})
    with urllib.request.urlopen(req, timeout=30) as res:
        text = res.read().decode("utf-8").strip()
    text = re.sub(r"^[\w$.?]*\((.*)\);?$", r"\1", text, flags=re.S)
    names = [str(o.get("name", "")).strip().lower() for o in json.loads(text)]
    if not names:
        raise ValueError("empty feed")
    return names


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
    offers, first_run = state.setdefault("offers", {}), not state.get("offers")

    try:
        feeds = {d: feed(d, key) for d in {d for _, d in WATCH}}
        # An offer that is missing is checked twice more before it counts as closed.
        for _ in range(2):
            missing = {d for n, d in WATCH
                       if n.lower() not in feeds[d] and offers.get(n) != "closed"}
            if not missing:
                break
            time.sleep(RETRY_WAIT)
            for d in missing:
                feeds[d] = feeds[d] + feed(d, key)
    except Exception as err:  # never print the URL: it holds the key
        state["fails"] = state.get("fails", 0) + 1
        print("Feed error:", type(err).__name__, "in a row:", state["fails"])
        if state["fails"] == FAILS_BEFORE_ALERT:
            notify(topic, "المراقبة واقفة", "ما قدرتش نقرا العروض ديال AdBlue. شوف الـAPI key.", "warning")
        save(state)
        return 0
    state["fails"] = 0

    lines = []
    for name, device in WATCH:
        now = "open" if name.lower() in feeds[device] else "closed"
        before = offers.get(name)
        print(name, before, "->", now)
        lines.append(("✅ مفتوح: " if now == "open" else "⛔ مسدود: ") + name)
        if not first_run and before != now:
            if now == "closed":
                notify(topic, name + " تسد",
                       "ما بقاش باين فالعروض ديال أمريكا. تأكد من AdBlue وحبس الكومپاني فـCPAlead إلى طول.",
                       "no_entry", 4)
            else:
                notify(topic, name + " رجع", "العرض تفتح من جديد.", "white_check_mark")
        offers[name] = now
    if first_run:
        notify(topic, "المراقبة خدامة", "\n".join(lines), "eyes")
    save(state)
    return 0


def save(state):
    os.makedirs(os.path.dirname(STATE) or ".", exist_ok=True)
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(state, f)


if __name__ == "__main__":
    sys.exit(main())
