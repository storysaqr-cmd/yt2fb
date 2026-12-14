#!/usr/bin/env python3
"""yt2fb: يراقب قناتك على يوتيوب وينشر الفيديوهات الجديدة على صفحتك في فيسبوك (فوري أو مجدول).
بدون مكتبات خارجية. بايثون 3.8 أو أحدث.

الأوامر:
  python yt2fb.py check      (أو: فحص)  فحص الإعدادات والتوكن
  python yt2fb.py run        (أو: تشغيل)  ينشر الفيديوهات الجديدة فقط
  python yt2fb.py run --dry  (أو: تشغيل --تجربة)  تجربة بدون نشر فعلي
  python yt2fb.py latest     (أو: اخر)  ينشر آخر فيديو مرة واحدة (للتجربة الأولى)
"""
import json, os, random, re, sys, time, urllib.request, urllib.parse, urllib.error
import xml.etree.ElementTree as ET

HERE = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "config.json")
STATE = os.path.join(HERE, "state.json")
GRAPH = "https://graph.facebook.com/v21.0"
NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
      "media": "http://search.yahoo.com/mrss/"}


def load_json(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def fetch_videos(channel_id):
    url = "https://www.youtube.com/feeds/videos.xml?channel_id=" + channel_id
    with urllib.request.urlopen(url, timeout=30) as r:
        root = ET.fromstring(r.read())
    out = []
    for e in root.findall("a:entry", NS):
        out.append({
            "id": e.find("yt:videoId", NS).text,
            "title": e.find("a:title", NS).text,
            "published": e.find("a:published", NS).text,
        })
    return out  # الأحدث أولا


def graph_post(page_id, token, message, link, publish_at=None):
    data = {"message": message, "link": link, "access_token": token}
    if publish_at:
        data["published"] = "false"
        data["scheduled_publish_time"] = str(int(publish_at))
    req = urllib.request.Request(
        "%s/%s/feed" % (GRAPH, page_id),
        data=urllib.parse.urlencode(data).encode(), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise SystemExit("خطأ من فيسبوك: " + e.read().decode("utf-8", "ignore"))



def visibility_from_player(html, video_id):
    """Inspect YouTube's own player status; absence of explicit flags is not public."""
    match = re.search(r"\bytInitialPlayerResponse\s*=\s*", html)
    if not match:
        return "unknown"
    data = json.JSONDecoder().raw_decode(html[match.end():])[0]
    details = data.get("videoDetails", {})
    play = data.get("playabilityStatus", {})
    micro = data.get("microformat", {}).get("playerMicroformatRenderer", {})
    if details.get("videoId") != video_id:
        return "unknown"
    if details.get("isPrivate") is True:
        return "private"
    if micro.get("isUnlisted") is True:
        return "unlisted"
    broadcast = micro.get("liveBroadcastDetails", {})
    if (details.get("isUpcoming") is True or details.get("isLive") is True
            or play.get("status") == "LIVE_STREAM_OFFLINE"
            or broadcast.get("isLiveNow") is True
            or (broadcast.get("startTimestamp") and not broadcast.get("endTimestamp"))
            or (details.get("isLiveContent") is True and not broadcast.get("endTimestamp"))):
        return "premiere/live"
    if (play.get("status") == "OK" and details.get("isPrivate") is False
            and micro.get("isUnlisted") is False):
        return "public"
    return "unknown"


def read_visibility(video_id):
    url = "https://www.youtube.com/watch?" + urllib.parse.urlencode({"v": video_id, "hl": "en"})
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return visibility_from_player(r.read().decode("utf-8", "replace"), video_id)
    except (OSError, ValueError, TypeError, AttributeError):
        return "unknown"


def log_decision(video_id, visibility, decision):
    print(f"video={video_id} | YouTube={visibility} | القرار={decision}", flush=True)


def save_state(state):
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)
    os.replace(tmp, STATE)


def pick_hook(text):
    """سطر الهوك اللي البوست بيبدأ بيه: أول جملة فيها رقم من وصف الفيديو (زي ما اتقرر)،
    ولو مفيش جملة فيها رقم بياخد أول جملة. بترجع (الهوك، باقي النص من غير جملة الهوك)."""
    text = " ".join(text.split())
    sents = [x.strip() for x in re.split(r"(?<=[.!؟?])\s+", text) if x.strip()]
    if not sents:
        return "", text
    num = re.compile(r"[0-9\u0660-\u0669]")
    hook = next((x for x in sents if num.search(x)), sents[0])
    rest = text.replace(hook, "", 1).strip()
    return hook, rest


def fetch_summary(video_id, max_lines=2):
    """هوك (سؤال/رقم) + باقي أول فقرة من وصف الفيديو + الهاشتاجات زي ما هي."""
    url = "https://www.youtube.com/watch?v=" + video_id
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"})
        with urllib.request.urlopen(req, timeout=20) as r:
            html = r.read().decode("utf-8", "ignore")
    except Exception as e:
        print("   تحذير: تعذر قراءة وصف الفيديو:", video_id, e)
        return "", "", ""
    m = re.search(r'attributedDescription":\{"content":"(.*?)","commandRuns"', html, re.S)
    desc = ""
    if m:
        try:
            desc = json.loads('"' + m.group(1) + '"')
        except Exception:
            desc = m.group(1)
    if not desc:
        m2 = re.search(r'"shortDescription":"(.*?)","', html, re.S)
        if m2:
            try:
                desc = json.loads('"' + m2.group(1) + '"')
            except Exception:
                desc = m2.group(1)
    paras = [p.strip() for p in re.split(r"\n\s*\n", desc) if p.strip()]
    body = ""
    for p in paras:
        if p.startswith("#"):
            break
        if "http" in p or p.rstrip().endswith(":") or p.startswith("تابعنا"):
            continue
        body = " ".join(p.split())
        break
    hook, rest = pick_hook(body)
    summary = rest
    if len(summary) > 260:
        cut = summary[:260].rsplit(" ", 1)[0]
        summary = cut.rstrip("،,.") + "…"
    if len(hook) > 180:
        hook = hook[:180].rsplit(" ", 1)[0].rstrip("،,.") + "…"
    hashtags = " ".join(re.findall(r"#[^\s#]+", desc))
    return hook, summary, hashtags


def build_message(cfg, v):
    # قالب واحد ثابت (أول قالب في config.json) - مفيش اختيار عشوائي
    t = cfg["templates"][0]
    hook, summary, hashtags = fetch_summary(v["id"])
    hook = (cfg.get("hooks") or {}).get(v["id"]) or hook
    if not hook:
        hook = v["title"]
    msg = t.format(title=v["title"], hook=hook, summary=summary, hashtags=hashtags)
    return re.sub(r"\n{3,}", "\n\n", msg).strip()


def post_video(cfg, v, dry):
    link = "https://www.youtube.com/watch?v=" + v["id"]
    delay = int(cfg.get("delay_minutes", 0))
    when = None
    if delay >= 10:  # فيسبوك يشترط 10 دقائق على الأقل
        when = time.time() + delay * 60
    msg = build_message(cfg, v)
    print(("[تجربة] " if dry else "") + "نشر:", v["title"], "|", link,
          "| مجدول بعد %d دقيقة" % delay if when else "| فوري")
    if dry:
        print("   النص:", msg)
        return
    res = graph_post(cfg["page_id"], cfg["page_access_token"], msg, link, when)
    print("   تم. رقم البوست:", res.get("id"))
def main():
    if len(sys.argv) > 2 and sys.argv[1] == "visibility":
        for vid in sys.argv[2:]:
            status = read_visibility(vid)
            log_decision(vid, status, "مؤهل للنشر (فحص فقط)" if status == "public" else "مستني")
        return
    alias = {"فحص": "check", "تشغيل": "run", "اخر": "latest", "آخر": "latest"}
    if len(sys.argv) < 2:
        print(__doc__)
        return
    cmd = alias.get(sys.argv[1], sys.argv[1])
    if cmd not in ("check", "run", "latest"):
        print(__doc__)
        return
    dry = "--dry" in sys.argv or "--تجربة" in sys.argv
    cfg = load_json(CONFIG, None)
    if not cfg:
        raise SystemExit("ملف config.json مش موجود. انسخ config.example.json إلى config.json وعدّله.")
    token = os.environ.get("FB_PAGE_TOKEN")
    if token:
        cfg["page_access_token"] = token
    state = load_json(STATE, None)
    try:
        videos = fetch_videos(cfg["youtube_channel_id"])
    except (OSError, ET.ParseError):
        if cmd != "run" or state is None:
            raise
        print("تعذر قراءة RSS؛ هنعيد فحص الفيديوهات المستنية بس.", flush=True)
        videos = []
    if cmd == "check":
        print("القناة شغالة. آخر فيديو:", videos[0]["title"] if videos else "لا يوجد")
        url = "%s/%s?fields=name&access_token=%s" % (GRAPH, cfg["page_id"], cfg["page_access_token"])
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                print("الصفحة شغالة:", json.load(r).get("name"))
        except urllib.error.HTTPError as e:
            print("مشكلة في التوكن أو رقم الصفحة:", e.read().decode("utf-8", "ignore"))
        return
    if state is None:
        if cmd == "run":
            if not dry:
                save_state({"seen": [v["id"] for v in videos], "waiting": {}})
            print("أول تشغيل: تسجيل الموجود من غير نشر.")
            return
        state = {"seen": [], "waiting": {}}
    waiting = state.setdefault("waiting", {})
    if cmd == "latest":
        videos = videos[:1]
    candidates = {vid: item["video"] for vid, item in waiting.items()} if cmd == "run" else {}
    candidates.update({v["id"]: v for v in reversed(videos)})
    for vid, v in candidates.items():
        if vid in state["seen"] or vid == "xmHact7cijo":
            continue
        status = read_visibility(vid)
        if waiting.get(vid, {}).get("blocked"):
            log_decision(vid, status, "راجع النشر قبل أي إعادة محاولة")
            continue
        if status != "public":
            log_decision(vid, status, "مستني")
            waiting[vid] = {"video": v, "status": status, "decision": "مستني"}
            if not dry:
                save_state(state)
            continue
        log_decision(vid, status, "نشر (تجربة فقط)" if dry else "نشر")
        try:
            post_video(cfg, v, dry)
        except (OSError, SystemExit, ValueError):
            waiting[vid] = {"video": v, "status": status, "decision": "راجع النشر قبل أي إعادة محاولة", "blocked": True}
            if not dry:
                save_state(state)
            print(f"video={vid} | نتيجة إرسال فيسبوك غير مؤكدة؛ مطلوب تحقق قبل محاولة تانية.", flush=True)
            continue
        if not dry:
            state["seen"].append(vid)
            waiting.pop(vid, None)
            save_state(state)
        time.sleep(2)


if __name__ == "__main__":
    main()
