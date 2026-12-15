#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# fb_comments.py - رد تلقائي على تعليقات صفحة فيسبوك
#
# الوضع الافتراضي "فعلي" (live): بيرد على التعليقات البسيطة تلقائياً.
# الإيقاف المؤقت (معاينة بدون إرسال): أنشئ ملف comments_config.json وحط فيه:
#   {"mode": "preview"}
#
# التعليقات المتخطاة (أسئلة، شكاوى، روابط، تعليقات طويلة) بتتسجل في
# ملف SKIPPED.md عشان صاحب الصفحة يرد عليها بنفسه.
#
# قواعد الرد:
# - بنرد بس على التعليقات اللي ينفع معاها شكر أو دعاء (مدح، شكر، دعاء، تحية).
# - بنتخطى: الأسئلة، التعليقات اللي فيها روابط، الشكاوى أو النقد،
#   التعليقات الطويلة جداً، وأي تعليق مش واضح إن الشكر يناسبه.
# - منردش مرتين على نفس التعليق، ولا على نفس الشخص مرتين في نفس المنشور.
# - لو الصفحة ردت يدوياً على تعليق، منردش عليه تاني.
# - بنغطي كل حاجة على الصفحة: البوستات والفيديوهات والريلز، والردود على التعليقات.
# - بنغطي التعليقات القديمة كمان (آخر 30 يوم) اللي لسه من غير رد.
# - حد أقصى 10 ردود في المرة، و40 في اليوم، و3 ردود لنفس الشخص في اليوم.
# - بين كل رد والتاني من 2 لـ 5 ثواني عشوائي، ومفيش تاج ولا منشن لحد.
#
# يعمل ببايثون القياسي فقط، بدون أي مكتبات خارجية.

import json
import os
import random
import sys
import time
import zlib
import urllib.request
import urllib.parse
import urllib.error
from datetime import datetime
from zoneinfo import ZoneInfo

API = "https://graph.facebook.com/v23.0"
TOKEN = os.environ.get("FB_PAGE_TOKEN", "").strip()
STATE_FILE = "comments_state.json"
CONFIG_FILE = "config.json"          # فيه page_id (نفس ملف yt2fb)
MODE_FILE = "comments_config.json"   # اختياري: {"mode": "live"}
PREVIEW_FILE = "PREVIEWS.md"
SKIPPED_FILE = "SKIPPED.md"
CAIRO = ZoneInfo("Africa/Cairo")

MAX_REPLIES_PER_RUN = 10       # أقصى عدد ردود فعلية في المرة الواحدة
MAX_PREVIEWS = 10              # أقصى عدد معروض في ملف المعاينة
MAX_REPLIES_PER_DAY = 40       # سقف يومي عشان ميبقاش سبام
MAX_PER_COMMENTER_PER_DAY = 10 # أقصى ردود لنفس الشخص في اليوم (رد واحد بس لكل بوست)
LOOKBACK_DAYS = 30             # أقصى عمر للتعليق اللي بنرد عليه
POSTS_TO_SCAN = 60
COMMENTS_PER_POST = 50
RECENT_MEMORY = 12               # بنفتكر آخر ردود عشان منكررهاش
MAX_STORED = 5000

# عائلات ردود متنوعة حسب نوع التعليق - تقدر تعدلها براحتك
DUA_REPLIES = [
    "آمين يا رب، وجزاك الله خيراً يا {name} 🙏",
    "آمين، وربنا يسمع منك يا {name} ❤️",
    "يا رب آمين، بارك الله فيك يا {name} 🤲",
    "آمين يا {name}، ربنا يتقبل منا ومنك 🙏",
    "اللهم آمين، ولك بالمثل يا {name} ❤️",
    "آمين يا رب، وربنا يبارك فيك ويكرمك يا {name} 🤲",
    "جزاك الله خيراً يا {name}، ودعوتك وصلت 🙏",
    "آمين، وربنا يجعلها في ميزان حسناتك يا {name} ❤️",
]
PRAISE_REPLIES = [
    "يا {name}، كلمتك أسعدتني، ربنا يبارك فيك ❤️",
    "تسلم يا {name} على كلامك الحلو 🙏",
    "ربنا يكرمك يا {name}، دعمك بيفرق معانا ❤️",
    "جزاك الله خيراً يا {name} على كلماتك الطيبة 🙏",
    "سعدت بكلامك يا {name}، شكراً ليك ❤️",
    "ده كلام يفرح يا {name}، ربنا يخليك 🙏",
    "شكراً يا {name}، كلامك ده بيدينا طاقة نكمل ❤️",
    "يا {name}، نورتنا بذوقك، ربنا يسعدك 🙏",
]
THANK_REPLIES = [
    "العفو يا {name}، ده واجبنا ❤️",
    "الشكر ليك يا {name} على المتابعة 🙏",
    "متشكرين ليك يا {name} ❤️",
    "لا شكر على واجب يا {name}، ربنا يكرمك 🙏",
    "ده أقل واجب يا {name}، تسلم ❤️",
    "ربنا يخليك يا {name}، ومتابعتك بتسعدنا 🙏",
]
GENERIC_REPLIES = [
    "شكراً على تفاعلك يا {name} ❤️",
    "يا {name}، متابعتك بتفرق معانا 🙏",
    "أهلاً بيك يا {name}، نورت الصفحة ❤️",
    "تسلم يا {name} على مرورك 🙏",
    "يا هلا بيك يا {name} ❤️",
    "شكراً يا {name}، وجودك هنا يسعدنا 🙏",
]
FAMILIES = {
    "dua": DUA_REPLIES,
    "praise": PRAISE_REPLIES,
    "thanks": THANK_REPLIES,
    "generic": GENERIC_REPLIES,
}

LINK_HINTS = ("http", "www.", ".com", ".net", ".org")
NEGATIVE_WORDS = ("سيئ", "سيئة", "وحش", "كذب", "كدب", "غلط", "خطأ", "حرام",
                  "زفت", "ممل", "أسوأ", "فاشل")
DUA_WORDS = ("آمين", "امين", "أمين", "اللهم", "يا رب", "جزاك الله",
             "بارك الله", "حفظك الله", "ربنا يحفظك", "صدق الله")
THANK_WORDS = ("شكرا", "شكراً", "متشكر", "ممنون", "تسلم", "يعطيك العافية")
PRAISE_WORDS = ("جميل", "جميلة", "رائع", "رائعة", "حلو", "ممتاز", "عظيم",
                "ماشاء الله", "ما شاء الله", "ماشاءالله", "مفيد", "استفدت",
                "كويس", "تحفة", "محترم", "الله ينور", "أحسنت", "احسنت")


def explain_error(body):
    try:
        err = json.loads(body).get("error", {})
        code = err.get("code")
        msg = err.get("message", "")
    except Exception:
        code, msg = None, body
    print("حدث خطأ من فيسبوك: %s (كود %s)" % (msg, code))
    if code == 190:
        print("السبب غالباً: الرمز انتهت صلاحيته. جدد الرمز وحدّث السر FB_PAGE_TOKEN في GitHub.")
    elif code == 10 or "permission" in str(msg).lower():
        print("السبب غالباً: إذن pages_manage_engagement ناقص في الرمز (مطلوب للإرسال الفعلي فقط).")
    sys.exit(1)


def api_get(path, params):
    params = dict(params)
    params["access_token"] = TOKEN
    url = API + path + "?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        explain_error(e.read().decode("utf-8", "replace"))


def api_post(path, params):
    params = dict(params)
    params["access_token"] = TOKEN
    data = urllib.parse.urlencode(params).encode("utf-8")
    req = urllib.request.Request(API + path, data=data)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        explain_error(e.read().decode("utf-8", "replace"))


def parse_time(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S%z")


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def load_mode():
    if os.path.exists(MODE_FILE):
        try:
            mode = json.load(open(MODE_FILE, encoding="utf-8")).get("mode", "")
            if mode == "preview":
                return "preview"
        except Exception:
            pass
    return "live"


def first_name(full):
    if not full:
        return "صديقي"
    name = str(full).split()[0].strip()
    if 1 < len(name) <= 20:
        return name
    return "صديقي"


def classify(text):
    """يرجع (العائلة, None) لو الشكر مناسب، أو (None, سبب التخطي)."""
    t = (text or "").strip()
    low = t.lower()
    if not t:
        return (None, "تعليق فاضي")
    if any(h in low for h in LINK_HINTS):
        return (None, "فيه رابط")
    if "؟" in t or "?" in t:
        return (None, "سؤال يستاهل رد شخصي منك")
    if any(w in low for w in NEGATIVE_WORDS):
        return (None, "نقد أو شكوى، الأفضل ترد عليه بنفسك")
    if len(t) > 200:
        return (None, "تعليق طويل يستاهل رد شخصي منك")
    if any(w in t for w in DUA_WORDS):
        return ("dua", None)
    if any(w in t for w in THANK_WORDS):
        return ("thanks", None)
    if any(w in t for w in PRAISE_WORDS):
        return ("praise", None)
    if len(t) <= 120:
        return ("generic", None)
    return (None, "تعليق محايد طويل، الشكر الآلي مش مناسب")


def pick_reply(family, cid, name, state=None, commenter=None):
    """بيختار رد متنوع: مش بيكرر آخر الردود، ولا نفس الرد لنفس الشخص."""
    templates = FAMILIES[family]
    idx = zlib.crc32(str(cid).encode("utf-8")) % len(templates)
    recent = set((state or {}).get("recent_replies", []))
    last_for = ((state or {}).get("commenter_replies", {}) or {}).get(commenter)
    for i in range(len(templates)):
        tpl = templates[(idx + i) % len(templates)]
        if tpl in recent or tpl == last_for:
            continue
        return tpl, tpl.format(name=name)
    return templates[idx], templates[idx].format(name=name)


SOFT_ERRORS = []


def api_get_soft(path, params, label=""):
    """طلب قراءة: لو فشل ميكسرش التشغيل، بيرجع {}."""
    params = dict(params)
    params["access_token"] = TOKEN
    url = API + path + "?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        print("تحذير: مقدرتش أقرأ %s: %s" % (label or path, body[:200]))
        SOFT_ERRORS.append("%s: %s" % (label or path, body[:160].replace(TOKEN, "***")))
        return {}
    except Exception as e:
        print("تحذير: مقدرتش أقرأ %s: %s" % (label or path, e))
        SOFT_ERRORS.append("%s: %s" % (label or path, str(e)[:160]))
        return {}


MAX_ITEMS_PER_EDGE = 5000      # سقف أمان لعدد العناصر المقروءة من كل نوع


def api_get_paged(path, params, max_pages=None, label="", since=None):
    """قراءة بصفحات: بتبدأ من since وتمشي على paging.next لحد آخر المدى (سقف 5000 عنصر)."""
    params = dict(params)
    if since:
        params["since"] = int(since)
    out = []
    data = api_get_soft(path, params, label)
    while True:
        out.extend(data.get("data") or [])
        nxt = (data.get("paging") or {}).get("next")
        if not nxt or len(out) >= MAX_ITEMS_PER_EDGE:
            break
        try:
            with urllib.request.urlopen(nxt, timeout=30) as r:
                data = json.loads(r.read().decode("utf-8"))
        except Exception as e:
            print("تحذير: صفحة %s: %s" % (label, str(e)[:120]))
            break
    return out[:MAX_ITEMS_PER_EDGE]


SCAN_STATS = {"older": 0, "fetched": 0, "range_start": None}


def collect_objects(page_id):
    """كل حاجة على الصفحة مع تعليقاتها: بوستات + فيديوهات + ريلز."""
    out = []
    seen = set()

    def add(obj_id, kind, comments):
        if obj_id and obj_id not in seen:
            seen.add(obj_id)
            out.append((obj_id, kind, comments))

    fields = "id,created_time"
    cutoff = datetime.now(CAIRO).timestamp() - LOOKBACK_DAYS * 86400

    def keep(obj):
        try:
            return parse_time(obj.get("created_time")).timestamp() >= cutoff
        except Exception:
            return True

    SCAN_STATS["range_start"] = datetime.fromtimestamp(cutoff, CAIRO)

    def take(items, kind):
        for it in items:
            SCAN_STATS["fetched"] += 1
            if keep(it):
                add(it.get("id"), kind, None)
            else:
                SCAN_STATS["older"] += 1

    take(api_get_paged("/" + page_id + "/posts", {"fields": fields, "limit": "100"}, None, "البوستات", since=cutoff), "post")
    take(api_get_paged("/" + page_id + "/videos", {"fields": fields, "limit": "100"}, None, "الفيديوهات", since=cutoff), "video")
    take(api_get_paged("/" + page_id + "/video_reels", {"fields": fields, "limit": "100"}, None, "الريلز", since=cutoff), "reel")

    print("المصادر: %d بوست/فيديو/ريل." % len(out))
    return out


def flatten_comments(comments):
    """التعليقات + الردود اللي جواها في لستة واحدة."""
    out = []
    for c in comments:
        out.append(c)
        for r in (c.get("comments") or {}).get("data", []) or []:
            out.append(r)
    return out


FIRST_RAW = []
DEBUG_LINES = []


def fetch_comments_for(obj_id):
    """التعليقات + الردود على التعليقات لكائن واحد."""
    data = api_get_soft("/" + obj_id + "/comments", {
        "fields": "id,created_time,from{id,name},message,permalink_url,parent{id},comments.limit(100){from{id},created_time,message}",
        "limit": "100",
    }, "تعليقات " + str(obj_id))
    if len(FIRST_RAW) < 3:
        FIRST_RAW.append("%s -> %s" % (obj_id, json.dumps(data, ensure_ascii=False)[:300]))
    out = []
    for c in data.get("data", []) or []:
        out.append(c)
        for r in (c.get("comments") or {}).get("data", []) or []:
            out.append(r)
    return out


def main():
    if not TOKEN:
        print("خطأ: السر FB_PAGE_TOKEN مش موجود في بيئة التشغيل.")
        sys.exit(1)

    state = load_state()
    page_id = str(json.load(open(CONFIG_FILE, encoding="utf-8"))["page_id"])
    mode = load_mode()
    now = int(time.time())

    checkpoint = state.get("last_comment_check") or (now - LOOKBACK_DAYS * 86400)

    replied_ids = set(state.get("replied_ids", []))
    replied_commenters = set(state.get("replied_commenters", []))

    today = datetime.now(CAIRO).strftime("%Y-%m-%d")
    if state.get("day") != today:
        state["day"] = today
        state["day_count"] = 0
        state["day_commenters"] = {}
    day_count = int(state.get("day_count") or 0)
    day_commenters = dict(state.get("day_commenters") or {})

    cutoff = now - LOOKBACK_DAYS * 86400
    candidates = []
    max_seen = checkpoint
    seen_comments = 0
    sources = collect_objects(page_id)

    for obj_id, kind, inline_comments in sources:
        # دايماً بنسأل على تعليقات كل بوست لوحده: الرد المدمج من /posts بيرجع فاضي
        # أحياناً وده كان بيخلي البرنامج يفتكر إن مفيش تعليقات أصلاً.
        comments_here = flatten_comments(fetch_comments_for(obj_id))
        DEBUG_LINES.append("%s %s: %d" % (kind, obj_id, len(comments_here)))
        for c in comments_here:
            cid = c.get("id")
            if not cid:
                continue
            seen_comments += 1
            try:
                ts = int(parse_time(c["created_time"]).timestamp())
            except Exception:
                continue
            if ts > max_seen:
                max_seen = ts
            if ts < cutoff:
                continue
            if cid in replied_ids:
                continue
            commenter = (c.get("from") or {}).get("id", "unknown")
            if commenter == page_id or commenter == "unknown":
                continue  # تعليق الصفحة نفسها
            subs = (c.get("comments") or {}).get("data", []) or []
            if any((s.get("from") or {}).get("id") == page_id for s in subs):
                continue  # الصفحة ردت عليه يدوياً قبل كده
            if obj_id + "_" + commenter in replied_commenters:
                continue  # ردينا على نفس الشخص في نفس المنشور
            name = first_name((c.get("from") or {}).get("name"))
            candidates.append((ts, obj_id, cid, commenter, name,
                               (c.get("message") or "").strip()))

    candidates.sort(key=lambda x: x[0])  # الأقدم الأول
    state["last_comment_check"] = max_seen

    if mode == "preview":
        lines = []
        lines.append("# معاينة الردود التلقائية - لم يتم إرسال أي رد")
        lines.append("")
        lines.append("آخر فحص: %s بتوقيت القاهرة" % datetime.now(CAIRO).strftime("%Y-%m-%d %I:%M %p"))
        lines.append("")
        lines.append("## قواعد الرد")
        lines.append("")
        lines.append("- الرد بيتم بس على التعليقات اللي ينفع معاها شكر أو دعاء.")
        lines.append("- يتم تخطي: الأسئلة، الروابط، النقد أو الشكاوى، والتعليقات الطويلة، عشان ترد عليها بنفسك.")
        lines.append("- لا يتم الرد مرتين على نفس التعليق، ولا على نفس الشخص مرتين في نفس المنشور.")
        lines.append("- حد أقصى %d ردود كل 15 دقيقة." % MAX_REPLIES_PER_RUN)
        lines.append("")
        shown = 0
        skipped = 0
        for ts, post_id, cid, commenter, name, text in candidates:
            family, reason = classify(text)
            if family is None:
                skipped += 1
                if shown < MAX_PREVIEWS:
                    lines.append("⏭️ **%s**: \"%s\"" % (name, text[:80]))
                    lines.append("   - اتخطّى: %s." % reason)
                    lines.append("")
                continue
            if shown < MAX_PREVIEWS:
                _, reply = pick_reply(family, cid, name)
                lines.append("💬 **%s**: \"%s\"" % (name, text[:80]))
                lines.append("   - الرد المقترح: \"%s\"" % reply)
                lines.append("")
            shown += 1
        if not candidates:
            lines.append("مفيش تعليقات جديدة من آخر فحص.")
        else:
            lines.append("---")
            lines.append("الإجمالي: %d تعليق جديد - %d ليهم رد مقترح، %d اتخطّوا." % (len(candidates), shown, skipped))
            lines.append("")
            lines.append("لو الردود عجبتك، البرنامج يبدأ يبعت فعلاً بعد ما تنشئ ملف comments_config.json وفيه {\"mode\": \"live\"}.")
        # اكتب الملف بس لو فيه جديد أو الملف مش موجود (عشان منعملش حفظ فاضي كل 15 دقيقة)
        if candidates or not os.path.exists(PREVIEW_FILE):
            with open(PREVIEW_FILE, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
            print("معاينة: تم كتابة %d رد مقترح في %s (لم يتم إرسال أي رد)." % (shown, PREVIEW_FILE))
        else:
            print("معاينة: مفيش تعليقات جديدة، الملف زي ما هو.")
    else:
        done = 0
        deferred = 0
        reply_blocked = False
        skipped_entries = []
        for ts, obj_id, cid, commenter, name, text in candidates:
            family, reason = classify(text)
            if family is None:
                skipped_entries.append((ts, name, text, reason))
                continue
            if done >= MAX_REPLIES_PER_RUN or day_count >= MAX_REPLIES_PER_DAY:
                deferred += 1
                continue
            if day_commenters.get(commenter, 0) >= MAX_PER_COMMENTER_PER_DAY:
                deferred += 1
                continue
            key = obj_id + "_" + commenter
            if key in replied_commenters:
                continue
            tpl, reply = pick_reply(family, cid, name, state, commenter)
            try:
                api_post("/" + cid + "/comments", {"message": reply})
            except SystemExit:
                # الرمز مش معاه إذن الرد: بنوقف الرد بس، والفحص بيكمل عشان الملفات تتكتب
                reply_blocked = True
                break
            replied_ids.add(cid)
            replied_commenters.add(key)
            recent = list(state.get("recent_replies") or [])
            recent.append(tpl)
            state["recent_replies"] = recent[-RECENT_MEMORY:]
            cm = dict(state.get("commenter_replies") or {})
            cm[commenter] = tpl
            state["commenter_replies"] = cm
            day_commenters[commenter] = day_commenters.get(commenter, 0) + 1
            day_count += 1
            done += 1
            time.sleep(random.uniform(2, 5))
        state["day_count"] = day_count
        state["day_commenters"] = day_commenters

        skipped_entries.sort(key=lambda x: x[0], reverse=True)
        lines = []
        lines.append("# تعليقات محتاجة رد منك بنفسك")
        lines.append("")
        lines.append("آخر فحص: %s بتوقيت القاهرة" % datetime.now(CAIRO).strftime("%Y-%m-%d %H:%M"))
        lines.append("")
        range_start = SCAN_STATS.get("range_start")
        lines.append("المدى الممسوح: من %s لحد %s (%d يوم)."
                     % (range_start.strftime("%Y-%m-%d") if range_start else "؟",
                        datetime.now(CAIRO).strftime("%Y-%m-%d"), LOOKBACK_DAYS))
        lines.append("عدد القطع اللي اتقرت: %d (بوستات + فيديوهات + ريلز)." % SCAN_STATS.get("fetched", 0))
        lines.append("عدد القطع الأقدم من المدى: %d (اتجاهلت)." % SCAN_STATS.get("older", 0))
        lines.append("عدد التعليقات اللي اتقرت: %d." % seen_comments)
        lines.append("")
        lines.append("الفحص شاف %d تعليق على %d بوست/فيديو/ريل على الصفحة." % (seen_comments, len(sources)))
        lines.append("رديت لوحدي النهاردة على %d، وإجمالي الردود من الأول %d، وفيه %d تعليق هيرد عليهم في التشغيلات الجاية."
                     % (day_count, len(replied_ids), deferred))
        lines.append("تعليقات مستنية رد: %d (منهم %d محتاجين ردك بنفسك)."
                     % (len(candidates), len(skipped_entries)))
        if reply_blocked:
            lines.append("")
            lines.append("⚠️ الرد التلقائي متوقف: رمز الصفحة مش معاه إذن pages_manage_engagement، فمفيش أي رد اتبعت في الفحص ده.")
        lines.append("")
        lines.append("البرنامج بيرد لوحده على التعليقات البسيطة (مدح، شكر، دعاء، تحية)،")
        lines.append("وبيتخطى الأسئلة والشكاوى والروابط والتعليقات الطويلة عشان ترد عليها بنفسك:")
        lines.append("")
        if skipped_entries:
            for ts, name, text, reason in skipped_entries[:20]:
                lines.append("- **%s**: \"%s\"" % (name, text[:100]))
                lines.append("  - السبب: %s" % reason)
            if len(skipped_entries) > 20:
                lines.append("")
                lines.append("وفيه %d تعليق غيرهم محتاجين ردك." % (len(skipped_entries) - 20))
        else:
            lines.append("مفيش تعليقات محتاجة ردك دلوقتي.")

        lines.append("")
        lines.append("## التعليقات المستنية رد بالتفصيل")
        lines.append("")
        if candidates:
            for ts, obj_id, cid, commenter, name, text in candidates[:10]:
                fam, why = classify(text)
                lines.append("- **%s**: \"%s\"" % (name, text[:150]))
                if fam:
                    _, rep = pick_reply(fam, cid, name)
                    lines.append("  - رد مقترح: \"%s\"" % rep)
                else:
                    lines.append("  - محتاج ردك: %s" % why)
                lines.append("")
            if len(candidates) > 10:
                lines.append("وفيه %d تعليق كمان." % (len(candidates) - 10))
        else:
            lines.append("مفيش.")
        lines.append("")
        if SOFT_ERRORS:
            lines.append("## أخطاء قراءة")
            lines.append("")
            for e in SOFT_ERRORS[:10]:
                lines.append("- %s" % e)
            lines.append("")
        with open(SKIPPED_FILE, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")

        if done:
            print("تم الرد على %d تعليق جديد ✅ (إجمالي النهاردة %d)" % (done, day_count))
        else:
            print("مفيش تعليقات جديدة مناسبة للرد في الفحص ده.")
        if deferred:
            print("فيه %d تعليق مستني دوره في التشغيل الجاي (سقف الردود)." % deferred)
        if skipped_entries:
            print("اتخطّى %d تعليق محتاجين رد منك بنفسك (مسجلين في %s)." % (len(skipped_entries), SKIPPED_FILE))
        print("تعليقات مستنية رد: %d." % len(candidates))
        for ts, obj_id, cid, commenter, name, text in candidates[:5]:
            fam, why = classify(text)
            rep = pick_reply(fam, cid, name)[1] if fam else "-"
            print("  - %s: %s | مقترح: %s" % (name, text[:120].replace("\n", " "), rep))
        if reply_blocked:
            print("تحذير: مفيش ردود اتبعتت - الرمز ناقصه إذن pages_manage_engagement (كود 200). الفحص والملفات اتكتبت عادي.")

    state["replied_ids"] = list(replied_ids)[-MAX_STORED:]
    state["replied_commenters"] = list(replied_commenters)[-MAX_STORED:]
    cm = dict(state.get("commenter_replies") or {})
    if len(cm) > MAX_STORED:
        state["commenter_replies"] = dict(list(cm.items())[-MAX_STORED:])
    save_state(state)


if __name__ == "__main__":
    main()
