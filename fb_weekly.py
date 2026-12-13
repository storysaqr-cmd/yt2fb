#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fb_weekly.py — أرقام أسبوعية لصفحة غزوات (قراءة فقط).

بيقرأ:
  - عدد متابعين الصفحة
  - كل بوست/ريل اتنشر في آخر ٧ أيام + تفاعله (ريأكشنز/كومنتات/شير)
  - المشاهدات والمشاهدين لكل بوست لو الـAPI سامح (أسماء المتركسات الجديدة:
    views = post_media_view / page_media_view
    viewers = post_total_media_view_unique / page_total_media_view_unique)
  - متركسات الصفحة الأسبوعية (media view / unique viewers / engagements / page views)

الأسماء القديمة (page_impressions* / post_impressions*) بقت invalid من ٢٠٢٥ وترجع #100،
فمش بنستخدمها هنا خالص.

مبيكتبش أي حاجة على الصفحة. بيطلع ملفين بس: WEEKLY_METRICS.json و WEEKLY_METRICS.md
"""

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

GRAPH_VERSION = os.environ.get("GRAPH_VERSION", "v23.0").strip()
API = "https://graph.facebook.com/" + GRAPH_VERSION
TOKEN = (os.environ.get("FB_PAGE_TOKEN") or "").strip()
PAGE_ID = os.environ.get("PAGE_ID", "1448230888369030").strip()
CAIRO = ZoneInfo("Africa/Cairo")
DAYS = int(os.environ.get("DAYS", "7"))

ERRORS = []          # كل الأخطاء اللي حصلت (بدون توكن)
PERMISSION_HINTS = []
RATE_LIMITED = False

# أسماء متركسات البوست الجديدة (views / viewers)
POST_METRICS = ["post_media_view", "post_total_media_view_unique", "post_clicks"]
# متركسات الصفحة الأسبوعية
PAGE_METRICS = [
    "page_media_view",
    "page_total_media_view_unique",
    "page_post_engagements",
    "page_views_total",
    "page_follows",
    "page_daily_unfollows_unique",
]
RATE_CODES = {4, 17, 32, 613, 80000, 80004, 80006}
PERMISSION_CODES = {10, 200, 803}


def redact(text):
    if TOKEN and TOKEN in text:
        text = text.replace(TOKEN, "***")
    return text


def api_get(path, params=None, retries=3):
    """GET على Graph API. بيرجع (data, error_text)."""
    global RATE_LIMITED
    p = dict(params or {})
    p["access_token"] = TOKEN
    url = API + path + ("?" + urllib.parse.urlencode(p) if p else "")
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                return json.loads(r.read().decode("utf-8")), None
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            code = None
            msg = body
            try:
                err = json.loads(body).get("error") or {}
                code = err.get("code")
                msg = "%s %s %s" % (
                    err.get("code"),
                    err.get("error_subcode") or "",
                    (err.get("message") or "")[:300],
                )
            except Exception:
                msg = body[:300]
            if code in RATE_CODES or "reduce the amount" in body:
                RATE_LIMITED = True
                if attempt < retries - 1:
                    time.sleep(20)
                    continue
            if code in PERMISSION_CODES:
                PERMISSION_HINTS.append(redact("%s -> %s" % (path, msg)))
            return None, redact("%s -> HTTP %s %s" % (path, e.code, msg))
        except Exception as e:  # noqa: BLE001
            if attempt < retries - 1:
                time.sleep(3)
                continue
            return None, redact("%s -> %s" % (path, str(e)[:200]))
    return None, redact("%s -> failed" % path)


def fetch_posts(since_ts, max_pages=30):
    """كل بوستات آخر الفترة مع تفاعلها (بدون insights)."""
    fields = (
        "id,created_time,message,permalink_url,status_type,"
        "attachments{media_type,type,url},"
        "reactions.summary(total_count).limit(0),"
        "comments.summary(total_count).limit(0),shares"
    )
    out = []
    data, err = api_get(
        "/%s/posts" % PAGE_ID,
        {"fields": fields, "limit": "100", "since": str(since_ts)},
    )
    if err:
        ERRORS.append(err)
        return out
    pages = 0
    while True:
        batch = (data or {}).get("data") or []
        out.extend(batch)
        pages += 1
        nxt = ((data or {}).get("paging") or {}).get("next")
        if not nxt or pages >= max_pages:
            break
        try:
            with urllib.request.urlopen(nxt, timeout=60) as r:
                data = json.loads(r.read().decode("utf-8"))
        except Exception as e:  # noqa: BLE001
            ERRORS.append(redact("posts paging -> %s" % str(e)[:150]))
            break
    return out


def kind_of(post):
    att = ((post.get("attachments") or {}).get("data") or [{}])[0]
    mt = (att.get("media_type") or "").lower()
    st = (post.get("status_type") or "").lower()
    if mt == "video" or st == "added_video":
        return "video/reel"
    if mt in ("photo", "album"):
        return "photo"
    if mt == "share" or st == "shared_story":
        return "link"
    return "text"


def to_num(value):
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, dict):
        summary = value.get("summary")
        if isinstance(summary, dict) and isinstance(summary.get("total_count"), (int, float)):
            return summary["total_count"]
        if isinstance(value.get("count"), (int, float)):
            return value["count"]
        if isinstance(value.get("total_count"), (int, float)):
            return value["total_count"]
        total = 0
        found = False
        for v in value.values():
            if isinstance(v, (int, float)):
                total += v
                found = True
        return total if found else None
    return None


def last_value(insights_json, metric):
    """آخر قيمة رقمية لمتركس من رد الـinsights."""
    for item in (insights_json or {}).get("data") or []:
        if item.get("name") != metric:
            continue
        values = item.get("values") or []
        for v in reversed(values):
            n = to_num(v.get("value"))
            if n is not None:
                return n
    return None


def sum_values(insights_json, metric):
    for item in (insights_json or {}).get("data") or []:
        if item.get("name") != metric:
            continue
        total = 0
        found = False
        for v in item.get("values") or []:
            n = to_num(v.get("value"))
            if n is not None:
                total += n
                found = True
        return total if found else None
    return None


def page_insights():
    """متركسات الصفحة للأسبوع. بترجع (dict, errors, raw_debug)."""
    got = {}
    errs = {}
    debug = {}
    for metric in PAGE_METRICS:
        data, err = api_get(
            "/%s/insights" % PAGE_ID,
            {"metric": metric, "period": "day", "date_preset": "last_7d"},
        )
        if err:
            errs[metric] = err
            debug[metric] = err[:160]
            continue
        items = (data or {}).get("data") or []
        if not items:
            errs[metric] = "empty response (data: [])"
            debug[metric] = "data_len=0 keys=%s" % ",".join(sorted((data or {}).keys()))
            continue
        if metric in ("page_follows",):
            got[metric] = last_value(data, metric)
        else:
            got[metric] = sum_values(data, metric)
        debug[metric] = "ok: %d values, last=%s" % (
            len(items[0].get("values") or []),
            json.dumps((items[0].get("values") or [])[-1:], ensure_ascii=False)[:60],
        )
    return got, errs, debug


def deep_probe():
    """لو كل الإنسايتس رجعت فاضية: نتأكد إن الفاضي ده بسبب الصلاحية مش بسبب الفترة.

    بنجرب نفس المتركس على نوافذ مختلفة (٩٠ يوم / شهر) — من غير أي محاولة
    للالتفاف على الصلاحيات. بنسجل طول الرد وبس، مفيش أي توكن في المخرجات.
    """
    out = {}
    now = datetime.now(CAIRO)
    probes = [
        ("page_follows/last_90d", {"metric": "page_follows", "period": "day", "date_preset": "last_90d"}),
        ("page_post_engagements/last_28d", {"metric": "page_post_engagements", "period": "day", "date_preset": "last_28d"}),
        (
            "page_follows/60d_window",
            {
                "metric": "page_follows",
                "period": "day",
                "since": str(int((now - timedelta(days=60)).timestamp())),
                "until": str(int((now - timedelta(days=30)).timestamp())),
            },
        ),
    ]
    for label, params in probes:
        data, err = api_get("/%s/insights" % PAGE_ID, params, retries=2)
        if err:
            out[label] = "error: %s" % err[:160]
            continue
        items = (data or {}).get("data") or []
        out[label] = "data_len=%d" % len(items)
        time.sleep(0.3)
    # هل الـendpoint نفسه بيرفض؟ بنجرب قراءة حقل عادي معروف إنه شغال
    check, cerr = api_get("/%s" % PAGE_ID, {"fields": "followers_count"})
    out["control_followers_count"] = (
        "ok: %s" % (check or {}).get("followers_count") if not cerr else "error: %s" % cerr[:160]
    )
    return out


def post_insights(post_id, budget):
    """مشاهدات/مشاهدين للبوست. بيرجع (views, viewers, err)."""
    global RATE_LIMITED
    if RATE_LIMITED or budget["left"] <= 0:
        return None, None, "skipped: rate limit"
    budget["left"] -= 1
    data, err = api_get(
        "/%s/insights" % post_id,
        {"metric": ",".join(POST_METRICS), "period": "lifetime"},
        retries=2,
    )
    if err:
        if RATE_LIMITED:
            return None, None, "rate limited"
        return None, None, err[:200]
    if not (data or {}).get("data"):
        return None, None, "empty response"
    views = last_value(data, "post_media_view")
    viewers = last_value(data, "post_total_media_view_unique")
    if views is None and viewers is None:
        return None, None, "no views/viewers values"
    return views, viewers, None


def main():
    if not TOKEN:
        print("no FB_PAGE_TOKEN in env")
        sys.exit(1)

    now = datetime.now(CAIRO)
    since = now - timedelta(days=DAYS)
    since_ts = int(since.timestamp())

    page, page_err = api_get(
        "/%s" % PAGE_ID,
        {"fields": "id,name,link,followers_count,fan_count"},
    )
    if page_err:
        ERRORS.append(page_err)
        page = {}

    raw_posts = fetch_posts(since_ts)
    rows = []
    for p in raw_posts:
        ct = p.get("created_time")
        if not ct:
            continue
        try:
            dt = datetime.strptime(ct, "%Y-%m-%dT%H:%M:%S%z").astimezone(CAIRO)
        except Exception:  # noqa: BLE001
            continue
        if dt < since:
            continue
        reactions = to_num((p.get("reactions") or {}).get("summary", {}).get("total_count")) or 0
        comments = to_num((p.get("comments") or {}).get("summary", {}).get("total_count")) or 0
        shares = to_num((p.get("shares") or {}).get("count")) or 0
        rows.append(
            {
                "id": p.get("id"),
                "when": dt.strftime("%Y-%m-%d %H:%M"),
                "kind": kind_of(p),
                "text": (p.get("message") or "").replace("\n", " ").strip()[:80],
                "link": p.get("permalink_url") or "",
                "reactions": reactions,
                "comments": comments,
                "shares": shares,
                "engagement": reactions + comments + shares,
                "views": None,
                "viewers": None,
                "insights_note": None,
            }
        )
    rows.sort(key=lambda r: r["when"], reverse=True)

    budget = {"left": 400}
    for row in rows:
        views, viewers, err = post_insights(row["id"], budget)
        row["views"] = views
        row["viewers"] = viewers
        if err:
            row["insights_note"] = err
        time.sleep(0.25)

    page_metrics, page_metric_errors, page_debug = page_insights()
    diagnostics = {}
    if not page_metrics:
        diagnostics = deep_probe()

    views_rows = [r for r in rows if r["views"] is not None]
    viewers_rows = [r for r in rows if r["viewers"] is not None]
    insights_ok = bool(views_rows or viewers_rows)

    totals = {
        "posts": len(rows),
        "reactions": sum(r["reactions"] for r in rows),
        "comments": sum(r["comments"] for r in rows),
        "shares": sum(r["shares"] for r in rows),
    }
    totals["engagement"] = totals["reactions"] + totals["comments"] + totals["shares"]

    by_kind = {}
    for r in rows:
        k = by_kind.setdefault(r["kind"], {"posts": 0, "engagement": 0, "shares": 0, "views": 0, "views_n": 0})
        k["posts"] += 1
        k["engagement"] += r["engagement"]
        k["shares"] += r["shares"]
        if r["views"] is not None:
            k["views"] += r["views"]
            k["views_n"] += 1

    top5 = sorted(rows, key=lambda r: (r["engagement"], r["views"] or 0), reverse=True)[:5]

    if insights_ok:
        verdict = "مشاهدات البوستات: متاحة"
    elif PERMISSION_HINTS or any("permission" in (e or "").lower() for e in page_metric_errors.values()):
        verdict = "مشاهدات البوستات: مش متاحة — التوكن مالوش صلاحية قراءة الإنسايتس"
    else:
        verdict = "مشاهدات البوستات: مش متاحة — الـAPI رجّع رد فاضي/خطأ"

    result = {
        "generated_at": now.strftime("%Y-%m-%d %H:%M"),
        "timezone": "Africa/Cairo",
        "graph_version": GRAPH_VERSION,
        "page": {
            "id": page.get("id") or PAGE_ID,
            "name": page.get("name"),
            "followers_count": page.get("followers_count"),
            "fan_count": page.get("fan_count"),
            "link": page.get("link"),
        },
        "window": {
            "days": DAYS,
            "from": since.strftime("%Y-%m-%d %H:%M"),
            "to": now.strftime("%Y-%m-%d %H:%M"),
        },
        "page_metrics_7d": page_metrics,
        "page_metric_errors": page_metric_errors,
        "page_metric_debug": page_debug,
        "diagnostics": diagnostics,
        "totals_7d": totals,
        "by_kind": by_kind,
        "insights_available": insights_ok,
        "insights_verdict": verdict,
        "posts_with_views": len(views_rows),
        "posts_with_viewers": len(viewers_rows),
        "top5": top5,
        "rows": rows,
        "permission_hints": PERMISSION_HINTS[:10],
        "rate_limited": RATE_LIMITED,
        "errors": ERRORS[:20],
    }

    with open("WEEKLY_METRICS.json", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)

    # ---------- تقرير مقروء ----------
    def num(x):
        return "-" if x is None else str(x)

    L = []
    L.append("# أرقام أسبوعية — صفحة غزوات")
    L.append("")
    L.append("تاريخ القياس: %s (بتوقيت القاهرة) — آخر %d يوم (%s → %s)"
             % (now.strftime("%Y-%m-%d %H:%M"), DAYS, since.strftime("%Y-%m-%d"), now.strftime("%Y-%m-%d")))
    L.append("")
    L.append("- الصفحة: %s (id %s)" % (page.get("name") or "?", PAGE_ID))
    L.append("- المتابعين: %s" % num(page.get("followers_count")))
    L.append("- نسخة الـAPI: %s" % GRAPH_VERSION)
    L.append("- البوستات/الريلز في الفترة: %d" % totals["posts"])
    L.append("")
    L.append("## إجمالي آخر %d يوم" % DAYS)
    L.append("")
    L.append("| المتركس | القيمة |")
    L.append("|---|---|")
    L.append("| تفاعل كلي (ريأكشنز + كومنتات + شير) | %d |" % totals["engagement"])
    L.append("| ريأكشنز | %d |" % totals["reactions"])
    L.append("| كومنتات | %d |" % totals["comments"])
    L.append("| شير | %d |" % totals["shares"])
    L.append("| مشاهدات الصفحة (page_media_view) | %s |" % num(page_metrics.get("page_media_view")))
    L.append("| مشاهدين الصفحة (page_total_media_view_unique) | %s |" % num(page_metrics.get("page_total_media_view_unique")))
    L.append("| تفاعل الصفحة (page_post_engagements) | %s |" % num(page_metrics.get("page_post_engagements")))
    L.append("| زيارات بروفايل الصفحة (page_views_total) | %s |" % num(page_metrics.get("page_views_total")))
    L.append("| متابعين (page_follows) | %s |" % num(page_metrics.get("page_follows")))
    L.append("")
    L.append("## حالة قراءة الإنسايتس")
    L.append("")
    L.append("- %s" % verdict)
    L.append("- بوستات رجّعت مشاهدات: %d من %d" % (len(views_rows), totals["posts"]))
    L.append("- بوستات رجّعت مشاهدين: %d من %d" % (len(viewers_rows), totals["posts"]))
    if page_metric_errors:
        L.append("")
        L.append("متركسات الصفحة اللي فشلت:")
        for k, v in page_metric_errors.items():
            L.append("- `%s` → %s" % (k, v))
    if diagnostics:
        L.append("")
        L.append("تشخيص (نوافذ زمنية مختلفة، نفس التوكن):")
        for k, v in diagnostics.items():
            L.append("- `%s` → %s" % (k, v))
    if PERMISSION_HINTS:
        L.append("")
        L.append("أخطاء صلاحيات:")
        for h in PERMISSION_HINTS[:5]:
            L.append("- %s" % h)
    L.append("")
    L.append("## أعلى ٥ بوستات بالتفاعل")
    L.append("")
    L.append("| # | التاريخ | النوع | تفاعل | ريأكشنز | كومنتات | شير | مشاهدات | مشاهدين | لينك |")
    L.append("|---|---|---|---|---|---|---|---|---|---|")
    for i, r in enumerate(top5, 1):
        L.append("| %d | %s | %s | %d | %d | %d | %d | %s | %s | %s |"
                 % (i, r["when"], r["kind"], r["engagement"], r["reactions"], r["comments"],
                    r["shares"], num(r["views"]), num(r["viewers"]), r["link"]))
    L.append("")
    L.append("## تفاعل كل بوست في الفترة")
    L.append("")
    L.append("| التاريخ | النوع | أول ٦٠ حرف | تفاعل | ريأكشنز | كومنتات | شير | مشاهدات | مشاهدين | لينك |")
    L.append("|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        text = (r["text"] or "").replace("|", "/")[:60]
        L.append("| %s | %s | %s | %d | %d | %d | %d | %s | %s | %s |"
                 % (r["when"], r["kind"], text, r["engagement"], r["reactions"], r["comments"],
                    r["shares"], num(r["views"]), num(r["viewers"]), r["link"]))
    L.append("")
    L.append("## تفصيل بالنوع")
    L.append("")
    L.append("| النوع | بوستات | تفاعل | متوسط تفاعل | شير | مشاهدات |")
    L.append("|---|---|---|---|---|---|")
    for k, a in sorted(by_kind.items(), key=lambda kv: -kv[1]["posts"]):
        avg = (a["engagement"] / a["posts"]) if a["posts"] else 0
        L.append("| %s | %d | %d | %.2f | %d | %s |"
                 % (k, a["posts"], a["engagement"], avg, a["shares"], a["views"] or "-"))
    if ERRORS:
        L.append("")
        L.append("## أخطاء الـAPI")
        L.append("")
        seen = set()
        for e in ERRORS:
            key = (e or "").split(" -> ")[0]
            if key in seen:
                continue
            seen.add(key)
            L.append("- %s" % e[:200])
    L.append("")

    with open("WEEKLY_METRICS.md", "w", encoding="utf-8") as f:
        f.write("\n".join(L))

    print("posts:", totals["posts"], "engagement:", totals["engagement"],
          "followers:", page.get("followers_count"), "insights:", insights_ok)
    print("verdict:", verdict)


if __name__ == "__main__":
    main()
