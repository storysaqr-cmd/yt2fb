#!/usr/bin/env python3
# radar_news.py — يقرأ RSS من مصادر موثوقة وينشر أهم الأخبار على صفحة «رادار العالم».
# متغيرات البيئة المطلوبة:
#   FB_PAGE_TOKEN_RADAR  توكن صفحة رادار العالم (secret في GitHub)
#   RADAR_PAGE_ID        رقم الصفحة (افتراضي 1498307010035440)
#   RADAR_DRY_RUN=1      للتجربة: يطبع البوست من غير ما ينشر
import json, os, re, sys, time, html, unicodedata, difflib, urllib.request, urllib.parse, urllib.error
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta

GRAPH = "https://graph.facebook.com/v21.0"
PAGE_ID = os.environ.get("RADAR_PAGE_ID", "1498307010035440")
TOKEN = os.environ.get("FB_PAGE_TOKEN_RADAR", "")
DRY = os.environ.get("RADAR_DRY_RUN") == "1"
STATE_FILE = "radar_state.json"
try:
    from zoneinfo import ZoneInfo
    CAIRO = ZoneInfo("Africa/Cairo")
except Exception:
    CAIRO = timezone(timedelta(hours=2))       # مصر UTC+2
DAILY_CAP = 14                                 # أقصى عدد بوستات في اليوم
MIN_GAP_MIN = 25                               # أقل فاصل بين بوستين
KEEP_HOURS = 72                                # مدة الاحتفاظ بالعناوين لمنع التكرار

FEEDS = [
    # (اسم المصدر, اللينك, وزن الأهمية, لغة الفيد)
    ("BBC عربي",      "https://feeds.bbci.co.uk/arabic/rss.xml", 3, "ar"),
    ("الجزيرة",       "https://www.aljazeera.net/aljazeerarss/a7c186be-1baa-4bd4-9d80-a84db769f779/73d0e1b4-532f-45ef-b135-bfdff8b8cab9", 3, "ar"),
    ("فرانس 24",      "https://www.france24.com/ar/rss", 2, "ar"),
    ("آر تي عربي",    "https://arabic.rt.com/rss/", 2, "ar"),
    ("سبوتنيك عربي",  "https://arabic.sputniknews.com/export/rss2/archive/index.xml", 2, "ar"),
    ("CNN بالعربية",  "https://arabic.cnn.com/api/v1/rss/rss.xml", 2, "ar"),
    ("الحرة",         "https://alhurra.com/feed", 2, "ar"),
    ("BBC عالمي",     "https://feeds.bbci.co.uk/news/world/rss.xml", 2, "en"),
]

# كلمات الأهمية: الخبر لازم يلمس واحدة منها على الأقل
MAJOR = ["حرب","قصف","غارة","هجوم","انفجار","اشتباك","مقتل","جرحى","ضحايا","هدنة","وقف إطلاق",
         "زلزال","فيضان","إعصار","عاصفة","جفاف","حرائق","كارثة","تحذير",
         "انقلاب","استقالة","إقالة","انتخابات","احتجاجات","مظاهرات","عقوبات","قمة","اتفاق","معاهدة",
         "دولار","يورو","جنيه","ذهب","نفط","بترول","تضخم","فائدة","بورصة","اقتصاد","استثمار","بطالة",
         "وفاة","توفي","اغتيال","اعتقال","حكم","قضاء","محكمة","سجن",
         "مونديال","كأس","منتخب","الدوري","أولمبياد","مباراة","هدف","تأهل"]
SPORT = ["مونديال","كأس","منتخب","الدوري","أولمبياد","مباراة","هدف","تأهل","لاعب","انتقال"]

# دول عربية/مصر: نبرة مؤيدة ومتحفظة؛ غيرها: نبرة محايدة
ARAB = ["مصر","السعودية","الإمارات","قطر","الكويت","البحرين","عمان","الأردن","لبنان","سوريا","العراق",
        "فلسطين","غزة","الضفة","اليمن","السودان","ليبيا","تونس","الجزائر","المغرب","موريتانيا","الصومال",
        "جيبوتي","جزر القمر","عربي","عربية","عرب","القاهرة","الرياض","دبي","أبوظبي","الدوحة","بيروت",
        "دمشق","بغداد","القدس","صنعاء","الخرطوم","طرابلس","تونس العاصمة","الرباط","الجزائر العاصمة"]

# عناوين تتخطى فورًا: بيع/إعلان/سب
BLOCK = ["للبيع","اشتري الآن","اشتري","خصم","تخفيضات","كوبون","عرض خاص","إعلان ممول","اعلان ممول",
         "مساحة إعلانية","للإعلان","رعاية","اشترك الآن","مطلوب للعمل","وظيفة شاغرة","توظيف",
         "كلب","حقير","غبي","تافه","لعنة","قذر","خنزير","حمار","شرموط","عرص","يا ابن"]


def norm(t):
    t = unicodedata.normalize("NFKD", t or "")
    t = re.sub(r"[\u064B-\u0652]", "", t)          # التشكيل
    t = re.sub(r"[^\w\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip().lower()


def fetch(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": "radar-news-bot/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def parse_rss(raw):
    items = []
    try:
        root = ET.fromstring(raw)
    except Exception:
        return items
    for it in root.iter():
        tag = it.tag.split("}")[-1]
        if tag not in ("item", "entry"):
            continue
        d = {}
        for ch in it:
            k = ch.tag.split("}")[-1]
            if k in ("title", "link", "pubDate", "updated", "published", "description", "summary"):
                if k == "link" and (ch.text or "").strip() == "":
                    d["link"] = ch.attrib.get("href", "")
                elif k not in d:
                    d[k] = (ch.text or "").strip()
        title = html.unescape(re.sub(r"<[^>]+>", "", d.get("title", ""))).strip()
        if not title:
            continue
        items.append({"title": title,
                      "link": d.get("link", ""),
                      "date": d.get("pubDate") or d.get("published") or d.get("updated") or ""})
    return items


def load_state():
    try:
        return json.load(open(STATE_FILE, encoding="utf-8"))
    except Exception:
        return {"seen": [], "posted_today": {}, "last_post": ""}


def save_state(st):
    json.dump(st, open(STATE_FILE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def seen_before(st, title):
    n = norm(title)
    for s in st["seen"]:
        if difflib.SequenceMatcher(None, n, norm(s)).ratio() > 0.62:
            return True
    return False


def region(text):
    return "arab" if any(w in text for w in ARAB) else "world"


def compose(item, source, is_sport):
    title = item["title"]
    # العنوان جاي من المصدر زي ما هو، من غير تعليق
    tag = "#رياضة" if is_sport else "#أخبار"
    lines = [title, "", f"المصدر: {source}", "", f"{tag} #رادار_العالم"]
    return "\n".join(lines)


def clean_link(u):
    """بنشيل باراميترات التتبع من لينك المصدر."""
    u = (u or "").strip()
    if not u:
        return ""
    p = urllib.parse.urlsplit(u)
    drop = ("utm_", "at_", "fbclid", "gclid", "ref")
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query)
         if not (k.startswith(drop[0]) or k.startswith(drop[1]) or k in drop[2:])]
    return urllib.parse.urlunsplit((p.scheme, p.netloc, p.path, urllib.parse.urlencode(q), ""))


def resolve_page_token(tok):
    """التوكن المخزن ممكن يكون توكن مستخدم — بنحوّله لتوكن الصفحة قبل النشر."""
    try:
        q = urllib.parse.urlencode({"fields": "access_token", "access_token": tok})
        req = urllib.request.Request(f"{GRAPH}/{PAGE_ID}?{q}",
                                     headers={"User-Agent": "radar-news-bot/1.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            pt = json.load(r).get("access_token") or ""
        if pt:
            return pt
    except Exception as e:
        print("page token lookup failed:", str(e)[:200])
    return tok


def page_words(limit=25):
    """كلمات آخر بوستات الصفحة — لمنع تكرار خبر نزل أصلًا (يدوي أو تلقائي)."""
    try:
        q = urllib.parse.urlencode({"fields": "message", "limit": limit, "access_token": TOKEN})
        with urllib.request.urlopen(f"{GRAPH}/{PAGE_ID}/feed?{q}", timeout=30) as r:
            data = json.load(r).get("data", [])
        return [p.get("message", "") for p in data if p.get("message")]
    except Exception as e:
        print("page feed read failed:", str(e)[:150])
        return []


def words_of(t):
    return {w for w in norm(t).split() if len(w) > 3}


def already_on_page(title, recent):
    tw = words_of(title)
    if not tw:
        return False
    for r in recent:
        rw = words_of(r)
        if rw and len(tw & rw) / len(tw) >= 0.7:
            return True
    return False


def post_to_page(message, link=""):
    """البوست نص بس، ولينك المصدر بيتحط في أول كومنت (الوصول أهم)."""
    if DRY:
        print("DRY RUN — كان هينشر:\n" + message + ("\n\nأول كومنت: " + clean_link(link) if link else ""))
        return "dry-run"
    if not TOKEN:
        print("خطأ: مفيش توكن FB_PAGE_TOKEN_RADAR")
        sys.exit(1)
    fields = {"message": message, "access_token": TOKEN}
    req = urllib.request.Request(f"{GRAPH}/{PAGE_ID}/feed",
                                 data=urllib.parse.urlencode(fields).encode(), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            pid = json.load(r).get("id", "")
    except urllib.error.HTTPError as e:
        print("facebook error:", e.read().decode("utf-8", "ignore")[:400])
        sys.exit(1)
    if link and pid:
        try:
            cdata = urllib.parse.urlencode({"message": "المصدر: " + clean_link(link),
                                            "access_token": TOKEN}).encode()
            req2 = urllib.request.Request(f"{GRAPH}/{pid}/comments", data=cdata, method="POST")
            urllib.request.urlopen(req2, timeout=30).read()
        except Exception as e:
            print("comment failed:", str(e)[:200])
    return pid


def main():
    global TOKEN
    if TOKEN and not DRY:
        TOKEN = resolve_page_token(TOKEN)
    st = load_state()
    now = datetime.now(timezone.utc)
    today = datetime.now(CAIRO).strftime("%Y-%m-%d")

    # الفاصل الزمني بين البوستات
    if st.get("last_post"):
        try:
            last = datetime.fromisoformat(st["last_post"])
            if (now - last) < timedelta(minutes=MIN_GAP_MIN):
                print("لسه فاضل وقت على البوست الجاي")
                return
        except Exception:
            pass

    posted_today = st.get("posted_today", {}).get(today, 0)
    if posted_today >= DAILY_CAP:
        print("وصلنا سقف اليوم:", posted_today)
        return

    cands = []
    pending = st.setdefault("pending", [])
    for name, url, weight, lang in FEEDS:
        try:
            items = parse_rss(fetch(url))
        except Exception as e:
            print("feed failed:", name, e)
            continue
        print("feed ok:", name, len(items))
        for it in items[:40]:
            t = it["title"]
            if lang != "ar":
                if not seen_before(st, t) and t not in pending:
                    pending.append(t)
                continue
            if any(w in t for w in BLOCK):
                print("skipped (blocked words):", t[:60])
                continue
            if not any(w in t for w in MAJOR):
                continue
            if seen_before(st, t):
                continue
            score = weight * 2
            if any(w in t for w in ["حرب","قصف","زلزال","انقلاب","اغتيال","كارثة","مونديال"]):
                score += 3
            cands.append((score, name, it))

    if not cands:
        print("مفيش خبر جديد يستاهل")
        return

    cands.sort(key=lambda x: -x[0])
    recent = page_words() if TOKEN else []
    for score, source, item in cands:
        if already_on_page(item["title"], recent):
            print("نزل على الصفحة قبل كده، اتخطى:", item["title"][:60])
            continue
        break
    else:
        print("كل الأخبار الجديدة موجودة على الصفحة بالفعل")
        return
    is_sport = any(w in item["title"] for w in SPORT)
    msg = compose(item, source, is_sport)
    post_id = post_to_page(msg, item.get("link", ""))

    st["pending"] = pending[-300:]
    st.setdefault("seen", []).append(item["title"])
    st["seen"] = st["seen"][-400:]
    st.setdefault("posted_today", {})[today] = posted_today + 1
    st["last_post"] = now.isoformat()
    save_state(st)
    print("posted:", post_id, "|", item["title"][:80])


if __name__ == "__main__":
    main()
