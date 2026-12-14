#!/usr/bin/env python3
# radar_reel.py — ريل خبري عمودي لصفحة «رادار العالم».
# متغيرات البيئة:
#   FB_PAGE_TOKEN_RADAR  توكن صفحة رادار العالم (secret)
#   RADAR_PAGE_ID        رقم الصفحة (افتراضي 1498307010035440)
#   RADAR_DRY_RUN=1      يبني الريل ويسيبه في /tmp من غير نشر
#   RADAR_VOICE          صوت التعليق (افتراضي ar-EG-ShakirNeural)
import asyncio, difflib, html, json, os, re, subprocess, sys, tempfile, unicodedata
import urllib.error, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from io import BytesIO
from PIL import Image, ImageDraw, ImageFilter, ImageFont

GRAPH = "https://graph.facebook.com/v21.0"
PAGE_ID = os.environ.get("RADAR_PAGE_ID", "1498307010035440")
TOKEN = os.environ.get("FB_PAGE_TOKEN_RADAR", "")
DRY = os.environ.get("RADAR_DRY_RUN") == "1"
VOICE = os.environ.get("RADAR_VOICE", "ar-EG-ShakirNeural")
STATE_FILE = "radar_reel_state.json"

W, H = 1080, 1920
FONT_BOLD = "/usr/share/fonts/truetype/noto/NotoSansArabic-Bold.ttf"
FONT_REG = "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf"
FONT_NAME = "Noto Sans Arabic"

MIN_GAP_MIN = 90          # أقل فاصل بين ريلين
DAILY_CAP = 12
MIN_DUR = 25.0
MAX_DUR = 40.0
WORDS_FOR_NARRATION = 46  # عدد كلمات التعليق المستهدف

FEEDS = [
    ("بي بي سي عربي", "https://feeds.bbci.co.uk/arabic/rss.xml", 1.0, "ar"),
    ("الجزيرة", "https://www.aljazeera.net/aljazeerarss/a7c186be-1baa-4bd4-9d80-a84db769f779/73d0e1b4-532f-45ef-b135-bfdff8b8cab9", 1.0, "ar"),
    ("فرانس ٢٤", "https://www.france24.com/ar/rss", 1.0, "ar"),
    ("آر تي عربي", "https://arabic.rt.com/rss/", 0.9, "ar"),
    ("سبوتنيك عربي", "https://sputnikarabic.ae/export/rss2/archive/index.xml", 0.8, "ar"),
    ("سي إن إن بالعربية", "https://arabic.cnn.com/api/v1/rss/rss.xml", 1.0, "ar"),
    ("الحرة", "https://www.alhurra.com/api/zrqite_oq", 0.9, "ar"),
]

MAJOR = ["حرب", "قصف", "غارة", "هجوم", "انفجار", "اشتباك", "مقتل", "جرحى", "ضحايا", "هدنة",
         "وقف إطلاق", "زلزال", "فيضان", "حرائق", "انقلاب", "اغتيال", "كارثة", "أزمة", "عقوبات",
         "اتفاق", "انتخابات", "رئيس", "وزير", "قمة", "احتجاج", "إعصار", "جفاف", "مجاعة", "لاجئين"]
BLOCK = ["للبيع", "اشتري الآن", "خصم", "تخفيضات", "كوبون", "عرض خاص", "إعلان ممول",
         "اشترك الآن", "حمّل التطبيق", "مسلسل", "الحلقة", "بث مباشر"]


# ---------- نصوص ----------
def norm(t):
    t = unicodedata.normalize("NFKD", t or "")
    t = re.sub(r"[\u064B-\u0652]", "", t)
    t = re.sub(r"[^\w\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip().lower()


def char_jaccard(a, b, n=3):
    a, b = a.replace(" ", ""), b.replace(" ", "")
    if len(a) < n or len(b) < n:
        return 0.0
    ga = {a[i:i + n] for i in range(len(a) - n + 1)}
    gb = {b[i:i + n] for i in range(len(b) - n + 1)}
    return len(ga & gb) / len(ga | gb)


def seen_before(st, title):
    n = norm(title)
    for s in st.get("seen", []):
        if difflib.SequenceMatcher(None, n, norm(s)).ratio() > 0.6:
            return True
    return False


def similar_recent(st, title, hours=6):
    now = datetime.now(timezone.utc)
    nt = norm(title)
    for e in st.get("recent_posts", []):
        try:
            ts = datetime.fromisoformat(e.get("ts", ""))
        except Exception:
            continue
        if now - ts > timedelta(hours=hours):
            continue
        old = norm(e.get("title", ""))
        if not old:
            continue
        if difflib.SequenceMatcher(None, nt, old).ratio() >= 0.6 or char_jaccard(nt, old) >= 0.08:
            return True
    return False


# ---------- RSS ----------
def fetch(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": "radar-reel-bot/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def parse_rss(raw):
    items = []
    try:
        root = ET.fromstring(raw)
    except Exception:
        return items
    for it in root.iter():
        if it.tag.split("}")[-1] not in ("item", "entry"):
            continue
        d = {}
        for ch in it:
            k = ch.tag.split("}")[-1]
            if k in ("title", "link", "pubDate", "updated", "published", "description", "summary", "content"):
                if k == "link" and not (ch.text or "").strip():
                    d["link"] = ch.attrib.get("href", "")
                elif k not in d:
                    d[k] = (ch.text or "").strip()
        title = html.unescape(re.sub(r"<[^>]+>", "", d.get("title", ""))).strip()
        if not title:
            continue
        desc = html.unescape(re.sub(r"<[^>]+>", " ", d.get("description") or d.get("summary") or d.get("content") or ""))
        desc = re.sub(r"\s+", " ", desc).strip()
        items.append({"title": title, "link": d.get("link", ""), "desc": desc,
                      "date": d.get("pubDate") or d.get("published") or d.get("updated") or ""})
    return items


def pick_story(st):
    # منع تكرار خبر اتنشر كبوست صورة على نفس الصفحة في آخر ٦ ساعات
    try:
        photo = json.load(open("radar_state.json", encoding="utf-8"))
        for e in photo.get("recent_posts", []):
            st.setdefault("recent_posts", []).append(e)
    except Exception:
        pass
    cands = []
    for name, url, weight, lang in FEEDS:
        try:
            items = parse_rss(fetch(url))
        except Exception as e:
            print("feed failed:", name, e)
            continue
        print("feed ok:", name, len(items))
        for it in items[:40]:
            t = it["title"]
            if any(w in t for w in BLOCK):
                continue
            if not any(w in t for w in MAJOR):
                continue
            if seen_before(st, t) or similar_recent(st, t):
                continue
            score = weight * 2
            if any(w in t for w in ["زلزال", "حرب", "قصف", "انفجار", "اغتيال", "كارثة", "انقلاب"]):
                score += 3
            cands.append((score, name, it))
    if not cands:
        return None, None
    cands.sort(key=lambda x: -x[0])
    return cands[0][1], cands[0][2]


def narration_text(item):
    title = item["title"].strip()
    desc = item.get("desc", "").strip()
    words = (title + ". " + desc).split()
    if len(words) > WORDS_FOR_NARRATION:
        words = words[:WORDS_FOR_NARRATION]
    text = " ".join(words).strip()
    if not text.endswith("."):
        text += "."
    return text


# ---------- الصورة ----------
def make_art(source):
    """خلفية عمودية بهوية رادار العالم، من غير نص الخبر (النص بيتحرق بـlibass)."""
    im = Image.new("RGB", (W, H), (7, 13, 20))
    px = im.load()
    for y in range(0, H, 2):
        for x in range(0, W, 2):
            r = ((x - W / 2) / (W * 0.85)) ** 2 + ((y - H * 0.5) / (H * 0.85)) ** 2
            glow = max(0.0, 1.0 - r) ** 2
            c = (int(7 + 3 * glow), int(13 + 38 * glow), int(20 + 18 * glow))
            px[x, y] = c
            if x + 1 < W:
                px[x + 1, y] = c
            if y + 1 < H:
                px[x, y + 1] = c
                if x + 1 < W:
                    px[x + 1, y + 1] = c
    im = im.filter(ImageFilter.GaussianBlur(1.2))
    draw = ImageDraw.Draw(im, "RGBA")
    for x in range(60, W, 120):
        draw.line((x, 210, x, H - 210), fill=(82, 127, 115, 26), width=1)
    for y in range(240, H - 200, 110):
        draw.line((55, y, W - 55, y), fill=(82, 127, 115, 26), width=1)
    cx, cy = W // 2, int(H * 0.42)
    for radius in (150, 260, 380, 500):
        draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), outline=(64, 167, 129, 45), width=2)
    draw.arc((cx - 500, cy - 500, cx + 500, cy + 500), 200, 300, fill=(235, 174, 55, 150), width=6)
    draw.rectangle((0, 0, W, 170), fill=(155, 17, 43, 245))
    draw.ellipse((66, 62, 98, 94), fill=(238, 177, 54, 255))
    font = ImageFont.truetype(FONT_BOLD, 44)
    draw.text((W - 70, 58), "رادار العالم", font=font, fill="white", anchor="ra", direction="rtl", language="ar")
    draw.rectangle((0, H - 215, W, H), fill=(5, 10, 14, 235))
    f_src = ImageFont.truetype(FONT_BOLD, 40)
    f_brand = ImageFont.truetype(FONT_REG, 32)
    f_disc = ImageFont.truetype(FONT_REG, 26)
    draw.text((W - 70, H - 178), "المصدر: " + source, font=f_src, fill=(232, 240, 246),
              anchor="ra", direction="rtl", language="ar")
    draw.text((70, H - 178), "رادار العالم", font=f_brand, fill=(238, 177, 54),
              anchor="la", direction="rtl", language="ar")
    draw.text((W // 2, H - 100), "تعليق صوتي ومونتاج بالذكاء الاصطناعي", font=f_disc,
              fill=(150, 170, 185), anchor="ma", direction="rtl", language="ar")
    return im


def write_ass(path, headline, source, end_ts):
    head = headline.replace("\n", " ").replace(",", "،")
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Head,%s,86,&H00FFFFFF,&H00FFFFFF,&H00101010,&H8C0A0E12,-1,0,0,0,100,100,0,0,4,14,0,5,64,64,0,1
Style: Meta,%s,44,&H00E6EEF4,&H00FFFFFF,&H00101010,&H00000000,0,0,0,0,100,100,0,0,1,3,0,2,64,64,150,1
Style: Disc,%s,32,&H0098AEBE,&H00FFFFFF,&H00101010,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,64,64,70,1
""" % (FONT_NAME, FONT_NAME, FONT_NAME)
    events = f"""Dialogue: 0,0:00:00.30,{end_ts},Head,,0,0,0,,{{\\an5\\pos(540,900)\\fad(250,0)}}{head}
"""
    open(path, "w", encoding="utf-8").write(header + "\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n" + events)


# ---------- الصوت ----------
def tts(text, out_mp3, rate="+0%"):
    import edge_tts

    async def go():
        await edge_tts.Communicate(text, VOICE, rate=rate).save(out_mp3)

    asyncio.run(go())


def audio_duration(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                          "-of", "default=noprint_wrappers=1:nokey=1", path],
                         capture_output=True, text=True).stdout.strip()
    return float(out or 0)


def build_audio(voice_mp3, out_m4a, dur):
    # موسيقى هادية متولّدة محليًا (مفيش حقوق طرف تالت)
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-i", voice_mp3,
        "-f", "lavfi", "-t", f"{dur:.2f}", "-i", "sine=frequency=196:sample_rate=44100",
        "-f", "lavfi", "-t", f"{dur:.2f}", "-i", "sine=frequency=294:sample_rate=44100",
        "-filter_complex",
        "[1:a]volume=0.05[a1];[2:a]volume=0.03[a2];"
        f"[0:a]aresample=44100,apad=whole_dur={dur:.2f}[v];"
        "[v][a1][a2]amix=inputs=3:duration=longest:normalize=0,"
        f"afade=t=in:st=0:d=1.0,afade=t=out:st={max(0.0, dur - 1.5):.2f}:d=1.5,"
        "alimiter=limit=0.95[a]",
        "-map", "[a]", "-c:a", "aac", "-b:a", "128k", out_m4a,
    ]
    subprocess.run(cmd, check=True)


# ---------- الفيديو ----------
def build_video(art_png, ass_path, audio_m4a, out_mp4, dur):
    frames = int(dur * 30)
    vf = ("zoompan=z='min(1.0+0.0004*on,1.05)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
          f":d={frames}:s={W}x{H}:fps=30,ass={ass_path}")
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-loop", "1", "-framerate", "30", "-i", art_png,
        "-i", audio_m4a,
        "-vf", vf,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
        "-c:a", "copy", "-t", f"{dur:.2f}", "-movflags", "+faststart", out_mp4,
    ]
    subprocess.run(cmd, check=True)


# ---------- النشر ----------
def resolve_page_token(tok):
    try:
        q = urllib.parse.urlencode({"fields": "access_token", "access_token": tok})
        with urllib.request.urlopen(f"{GRAPH}/{PAGE_ID}?{q}", timeout=30) as r:
            return json.load(r).get("access_token") or tok
    except Exception:
        return tok


def post_reel(video_path, description):
    token = resolve_page_token(TOKEN)
    body = urllib.parse.urlencode({"upload_phase": "start", "access_token": token}).encode()
    req = urllib.request.Request(f"{GRAPH}/{PAGE_ID}/video_reels", data=body, method="POST")
    with urllib.request.urlopen(req, timeout=60) as r:
        start = json.load(r)
    vid, up = start.get("video_id"), start.get("upload_url")
    if not vid or not up:
        raise RuntimeError("start failed: %s" % start)
    print("START ok, video_id:", vid)
    data = open(video_path, "rb").read()
    req = urllib.request.Request(up, data=data, method="POST",
                                headers={"Authorization": "OAuth " + token,
                                         "offset": "0",
                                         "file_size": str(len(data)),
                                         "Content-Type": "video/mp4"})
    with urllib.request.urlopen(req, timeout=600) as r:
        print("UPLOAD:", r.read().decode("utf-8", "ignore")[:200])
    for _ in range(20):
        qs = urllib.parse.urlencode({"fields": "status", "access_token": token})
        try:
            with urllib.request.urlopen(f"{GRAPH}/{vid}?{qs}", timeout=30) as r:
                st = json.load(r).get("status", {})
            vs = st.get("video_status", "")
            print("STATUS:", vs)
            if vs in ("ready", "upload_complete"):
                break
            if vs in ("upload_failed", "error", "expired"):
                raise RuntimeError("video rejected: %s" % json.dumps(st, ensure_ascii=False)[:300])
        except urllib.error.HTTPError as e:
            print("status check error:", e.read().decode("utf-8", "ignore")[:200])
        time.sleep(10)
    body = urllib.parse.urlencode({"upload_phase": "finish", "video_id": vid,
                                   "video_state": "PUBLISHED", "description": description,
                                   "access_token": token}).encode()
    req = urllib.request.Request(f"{GRAPH}/{PAGE_ID}/video_reels", data=body, method="POST")
    with urllib.request.urlopen(req, timeout=120) as r:
        fin = json.load(r)
    print("FINISH:", fin)
    return vid


# ---------- الحالة ----------
def load_state():
    try:
        return json.load(open(STATE_FILE, encoding="utf-8"))
    except Exception:
        return {"seen": [], "recent_posts": [], "last_post": "", "posted_today": {}}


def save_state(st):
    json.dump(st, open(STATE_FILE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def main():
    st = load_state()
    now = datetime.now(timezone.utc)
    if st.get("last_post"):
        try:
            if now - datetime.fromisoformat(st["last_post"]) < timedelta(minutes=MIN_GAP_MIN):
                print("لسه فاضل وقت على الريل الجاي")
                return
        except Exception:
            pass
    today = now.strftime("%Y-%m-%d")
    if st.get("posted_today", {}).get(today, 0) >= DAILY_CAP:
        print("وصلنا سقف اليوم")
        return

    source, item = pick_story(st)
    if not item:
        print("مفيش خبر جديد يصلح لريل")
        return
    print("story:", item["title"][:90])

    work = tempfile.mkdtemp(prefix="reel-")
    art = os.path.join(work, "art.png")
    make_art(source).save(art)

    text = narration_text(item)
    voice = os.path.join(work, "voice.mp3")
    tts(text, voice)
    vdur = audio_duration(voice)
    print("voice duration:", round(vdur, 2), "text words:", len(text.split()))
    if vdur > MAX_DUR - 2:
        tts(text, voice, rate="+12%")
        vdur = audio_duration(voice)
        print("re-tts faster:", round(vdur, 2))
    dur = max(MIN_DUR, min(MAX_DUR, vdur + 1.6))
    end_ts = "0:%02d:%05.2f" % (int(dur) // 60, dur % 60)

    ass = os.path.join(work, "subs.ass")
    write_ass(ass, item["title"], source, end_ts)
    mixed = os.path.join(work, "audio.m4a")
    build_audio(voice, mixed, dur)
    out = os.environ.get("RADAR_REEL_OUT") or os.path.join(work, "reel.mp4")
    build_video(art, ass, mixed, out, dur)
    print("reel built:", out, "duration:", round(audio_duration(out), 2), "bytes:", os.path.getsize(out))

    desc = (item["title"] + "\n\nالمصدر: " + source +
            "\n\nتعليق صوتي ومونتاج بالذكاء الاصطناعي.\n#أخبار #رادار_العالم")
    if DRY:
        print("DRY RUN — مش هنشر. الوصف:\n" + desc)
        return

    st.setdefault("seen", []).append(item["title"])
    st["seen"] = st["seen"][-300:]
    st.setdefault("recent_posts", []).append({"title": item["title"], "ts": now.isoformat()})
    st["recent_posts"] = [r for r in st["recent_posts"]
                          if now - datetime.fromisoformat(r["ts"]) < timedelta(hours=24)][-60:]
    st.setdefault("posted_today", {})[today] = st["posted_today"].get(today, 0) + 1
    st["last_post"] = now.isoformat()
    save_state(st)          # قبل النشر: لو النشر فشل مش هيتكرر
    print("state saved before publish")

    vid = post_reel(out, desc)
    save_state(st)
    print("published reel:", vid, "https://www.facebook.com/reel/%s/" % vid)


if __name__ == "__main__":
    main()
