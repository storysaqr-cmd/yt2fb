#!/usr/bin/env python3
# radar_news.py — يقرأ RSS من مصادر موثوقة وينشر أهم الأخبار على صفحة «رادار العالم».
# متغيرات البيئة المطلوبة:
#   FB_PAGE_TOKEN_RADAR  توكن صفحة رادار العالم (secret في GitHub)
#   RADAR_PAGE_ID        رقم الصفحة (افتراضي 1498307010035440)
#   RADAR_DRY_RUN=1      للتجربة: يطبع البوست من غير ما ينشر
import json, os, re, sys, time, html, unicodedata, difflib, urllib.request, urllib.parse, urllib.error, uuid
from io import BytesIO
from PIL import Image, ImageDraw, ImageFont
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
DAILY_CAP = 40                                 # أقصى عدد بوستات في اليوم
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


def similar_recent(st, title, hours=6, char_jac=0.08, ratio=0.6):
    """هل الخبر ده شبه خبر اتنشر في آخر ساعات؟ (تكرار نفس الحدث بصياغة تانية)"""
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=hours)
    nt = norm(title)
    for entry in st.get("recent_posts", []):
        try:
            ts = datetime.fromisoformat(entry.get("ts", ""))
        except Exception:
            continue
        if ts < cutoff:
            continue
        old = norm(entry.get("title", ""))
        if not old:
            continue
        if difflib.SequenceMatcher(None, nt, old).ratio() >= ratio:
            return True
        if char_jaccard(nt, old) >= char_jac:
            return True
    return False


def char_jaccard(a, b, n=3):
    a = a.replace(" ", "")
    b = b.replace(" ", "")
    if len(a) < n or len(b) < n:
        return 0.0
    ga = {a[i:i+n] for i in range(len(a)-n+1)}
    gb = {b[i:i+n] for i in range(len(b)-n+1)}
    return len(ga & gb) / len(ga | gb)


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


def category(title):
    if any(w in title for w in SPORT):
        return "رياضة"
    if any(w in title for w in ["ذهب", "دولار", "يورو", "جنيه", "تضخم", "فائدة", "بورصة", "اقتصاد", "نفط", "بترول"]):
        return "اقتصاد"
    if any(w in title for w in ["طقس", "أمطار", "عاصفة", "إعصار", "حرارة", "برد", "ثلوج", "cyclone", "storm", "flood", "rain"]):
        return "طقس"
    if any(w in title for w in ["زلزال", "فيضان", "حريق", "حرائق", "كارثة"]):
        return "كوارث"
    if any(w in title for w in ["انتخابات", "رئيس", "وزير", "برلمان", "حكومة", "استقالة", "تصويت"]):
        return "سياسة"
    return "العالم"


def make_card(title, section):
    """Original branded editorial card; no third-party image rights involved."""
    width = height = 1080
    im = Image.new("RGB", (width, height))
    px = im.load()
    for y in range(height):
        for x in range(width):
            r = ((x-width/2)/(width*.8))**2 + ((y-height*.53)/(height*.8))**2
            glow = max(0.0, 1.0-r) ** 2
            px[x, y] = (int(7+2*glow), int(13+35*glow), int(20+16*glow))
    draw = ImageDraw.Draw(im, "RGBA")
    for x in range(60, width, 120):
        draw.line((x, 205, x, 875), fill=(82,127,115,20), width=1)
    for y in range(230, 880, 110):
        draw.line((55, y, width-55, y), fill=(82,127,115,20), width=1)
    cx, cy = width//2, 575
    for radius in (115, 205, 300, 395):
        draw.ellipse((cx-radius,cy-radius,cx+radius,cy+radius), outline=(64,167,129,55), width=2)
    draw.arc((cx-395,cy-395,cx+395,cy+395), 205, 300, fill=(235,174,55,170), width=5)
    draw.line((cx,cy,cx+340,cy-240), fill=(82,213,148,55), width=3)
    draw.rectangle((0,0,width,170), fill=(155,17,43,245))
    draw.ellipse((66,62,98,94), fill=(238,177,54,255))
    font_path = "/usr/share/fonts/truetype/noto/NotoSansArabic-Bold.ttf"
    font_reg = "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf"
    brand = ImageFont.truetype(font_path, 38)
    draw.text((width-65, 55), "رادار العالم", font=brand, fill="white", anchor="ra", direction="rtl", language="ar")
    label = ImageFont.truetype(font_path, 30)
    draw.rounded_rectangle((70,198,width-70,270), radius=18, fill=(238,177,54,255))
    draw.text((width//2,207), section, font=label, fill=(8,14,20,255), anchor="ma", direction="rtl", language="ar")
    max_width=900
    words=title.split(); lines=[]; line=""
    for word in words:
        candidate=(line+" "+word).strip()
        test=ImageFont.truetype(font_path,62)
        box=draw.textbbox((0,0),candidate,font=test,direction="rtl",language="ar")
        if box[2]-box[0] <= max_width or not line:
            line=candidate
        else:
            lines.append(line); line=word
    if line: lines.append(line)
    size=62 if len(lines)<=3 else 50
    font=ImageFont.truetype(font_path,size)
    heights=[draw.textbbox((0,0),t,font=font,direction="rtl",language="ar")[3] for t in lines]
    total=sum(heights)+22*(len(lines)-1)
    y=340+max(0,(490-total)//2)
    for text,hh in zip(lines,heights):
        draw.text((width//2,y),text,font=font,fill=(250,250,248,255),anchor="ma",direction="rtl",language="ar",stroke_width=1,stroke_fill=(5,10,14,255))
        y+=hh+22
    draw.line((60,920,width-60,920),fill=(238,177,54,230),width=4)
    footer=ImageFont.truetype(font_reg,26)
    draw.text((width-65,960),"رادار العالم",font=footer,fill=(204,214,220,255),anchor="ra",direction="rtl",language="ar")
    out=BytesIO(); im.save(out,format="JPEG",quality=90,optimize=True)
    return out.getvalue()


def post_to_page(message, link="", title=""):
    """Publish an original branded image with its caption.

    المصدر مكتوب في نص البوست نفسه؛ التعليق بلينك المصدر محاولة إضافية ولو فشلت (توكن من غير
    pages_manage_engagement) البوست بينزل عادي — عشان كده الفوتر مش بيوعد بحاجة.
    """
    if DRY:
        print("DRY RUN — كان هينشر بصورة: \n" + message)
        return "dry-run"
    if not TOKEN:
        print("خطأ: مفيش توكن FB_PAGE_TOKEN_RADAR")
        sys.exit(1)
    image = make_card(title or message.splitlines()[0], category(title or message))
    boundary = uuid.uuid4().hex
    fields = {"caption": message, "access_token": TOKEN}
    parts=[]
    for key,value in fields.items():
        parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (boundary,key,value)).encode("utf-8"))
    parts.append(("--%s\r\nContent-Disposition: form-data; name=\"source\"; filename=\"radar-card.jpg\"\r\nContent-Type: image/jpeg\r\n\r\n" % boundary).encode("utf-8"))
    parts.append(image); parts.append(("\r\n--%s--\r\n" % boundary).encode())
    req=urllib.request.Request(f"{GRAPH}/{PAGE_ID}/photos",data=b"".join(parts),method="POST",headers={"Content-Type":"multipart/form-data; boundary="+boundary})
    post_id=""
    for attempt in (1,2):
        try:
            with urllib.request.urlopen(req,timeout=120) as r:
                result=json.load(r)
            post_id=result.get("post_id") or result.get("id") or ""
            if not post_id:
                print("facebook image response missing id:",json.dumps(result,ensure_ascii=False)[:400]);sys.exit(1)
            break
        except urllib.error.HTTPError as e:
            body=e.read().decode("utf-8","ignore")
            print("facebook error:",body[:500])
            transient=False
            try:
                err=json.loads(body).get("error",{})
                transient=bool(err.get("is_transient")) or err.get("code")==2
            except Exception:
                pass
            if attempt==1 and transient:
                print("facebook transient error - one retry in 15 minutes")
                time.sleep(900)
                continue
            sys.exit(1)
    if link:
        try:
            data=urllib.parse.urlencode({"message":"المصدر: "+clean_link(link),"access_token":TOKEN}).encode()
            req2=urllib.request.Request(f"{GRAPH}/{post_id}/comments",data=data,method="POST")
            urllib.request.urlopen(req2,timeout=30).read()
        except Exception as e:
            print("source comment skipped (best effort, needs pages_manage_engagement):",str(e)[:200])
    return post_id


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
        if similar_recent(st, item["title"]):
            print("شبه خبر اتنشر قريب، اتخطى:", item["title"][:60])
            st.setdefault("seen", []).append(item["title"])
            st["seen"] = st["seen"][-400:]
            continue
        break
    else:
        print("كل الأخبار الجديدة موجودة على الصفحة بالفعل")
        return
    is_sport = any(w in item["title"] for w in SPORT)
    msg = compose(item, source, is_sport)
    st["pending"] = pending[-300:]
    st.setdefault("seen", []).append(item["title"])
    st["seen"] = st["seen"][-400:]
    st.setdefault("posted_today", {})[today] = posted_today + 1
    st["last_post"] = now.isoformat()
    st.setdefault("recent_posts", []).append({"title": item["title"], "ts": now.isoformat()})
    st["recent_posts"] = [r for r in st["recent_posts"] if (now - datetime.fromisoformat(r["ts"])) < timedelta(hours=24)][-80:]
    # الحالة بتتحفظ قبل النشر: لو النشر فشل أو الحفظ اللي بعده ضاع، الخبر مش هينشر تاني
    if not DRY:
        save_state(st)
    print("state saved before publish")
    post_id = post_to_page(msg, item.get("link", ""), item["title"])
    if not DRY:
        save_state(st)
    print("posted:", post_id, "|", item["title"][:80])


if __name__ == "__main__":
    main()

