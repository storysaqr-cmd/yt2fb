#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# fb_insights.py v2 - أرقام صفحة غزوات: مشاهدات + متابعين جدد + تفاعل لكل نوع بوست
# v2 (2026-12-09): المتركات القديمة (page_impressions*) بقت invalid في 2026.
# بنستخدم: page_media_view / page_total_media_view_unique / page_daily_follows /
# page_post_engagements / page_views_total / page_fans + post_media_view لكل بوست.
import json, os, sys, time, urllib.request, urllib.parse, urllib.error
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

API = "https://graph.facebook.com/v23.0"
TOKEN = (os.environ.get("FB_PAGE_TOKEN") or "").strip()
CAIRO = ZoneInfo("Africa/Cairo")
PAGE = json.load(open("config.json", encoding="utf-8"))["page_id"]
ERRORS = []
AR_DAYS = {0: "الاتنين", 1: "التلات", 2: "الأربع", 3: "الخميس", 4: "الجمعة", 5: "السبت", 6: "الحد"}


def get(path, params=None, retries=2):
    p = dict(params or {})
    p["access_token"] = TOKEN
    url = API + path + ("?" + urllib.parse.urlencode(p) if p else "")
    for _ in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=45) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            if e.code == 429 or "reduce the amount" in body:
                time.sleep(20)
                continue
            ERRORS.append("%s %s %s" % (path, e.code, body[:160].replace(TOKEN, "***")))
            return {}
        except Exception as e:
            ERRORS.append("%s %s" % (path, str(e)[:120]))
            time.sleep(2)
    return {}


def day_series(metric, preset="last_28d"):
    """يرجع [(تاريخ, قيمة)] يوم بيوم لمترک واحد."""
    ins = get("/%s/insights" % PAGE, {"metric": metric, "period": "day", "date_preset": preset})
    out = []
    for item in ins.get("data") or []:
        for v in item.get("values") or []:
            val = v.get("value")
            if isinstance(val, (int, float)):
                out.append((str(v.get("end_time") or "")[:10], val))
    return out


def fetch_posts(days=14, max_pages=5):
    out, pages = [], 0
    data = get("/%s/posts" % PAGE, {
        "fields": "id,created_time,message,permalink_url,status_type,"
                  "attachments{media_type,type},"
                  "reactions.summary(total_count),comments.summary(total_count),shares",
        "limit": "100"})
    cutoff = datetime.now(CAIRO) - timedelta(days=days)
    while True:
        batch = data.get("data") or []
        out.extend(batch)
        pages += 1
        oldest = batch[-1]["created_time"] if batch else None
        if not oldest or pages >= max_pages:
            break
        try:
            if datetime.strptime(oldest, "%Y-%m-%dT%H:%M:%S%z") < cutoff:
                break
        except Exception:
            pass
        nxt = (data.get("paging") or {}).get("next")
        if not nxt:
            break
        try:
            with urllib.request.urlopen(nxt, timeout=45) as r:
                data = json.loads(r.read().decode("utf-8"))
        except Exception as e:
            ERRORS.append("posts page %s" % str(e)[:100])
            break
    return out


def kind_of(p):
    at = (p.get("attachments") or {}).get("data") or [{}]
    mt = (at[0].get("media_type") or "").lower()
    st = (p.get("status_type") or "").lower()
    if mt == "video" or st == "added_video":
        return "فيديو/ريل"
    if mt in ("photo", "album"):
        return "صورة/ألبوم"
    if mt == "share" or st == "shared_story":
        return "شير/لينك"
    return "نص"


def score(p):
    rx = ((p.get("reactions") or {}).get("summary") or {}).get("total_count", 0) or 0
    cm = ((p.get("comments") or {}).get("summary") or {}).get("total_count", 0) or 0
    sh = (p.get("shares") or {}).get("count", 0) or 0
    return rx + 2 * cm + 3 * sh, rx, cm, sh


def main():
    if not TOKEN:
        print("no token"); sys.exit(1)

    page = get("/%s" % PAGE, {"fields": "name,followers_count,fan_count"})
    views = dict(day_series("page_media_view"))
    uniq = dict(day_series("page_total_media_view_unique"))
    follows = dict(day_series("page_daily_follows"))
    follows_u = dict(day_series("page_daily_follows_unique"))
    engage = dict(day_series("page_post_engagements"))
    pviews = dict(day_series("page_views_total"))
    fans = dict(day_series("page_fans"))

    daily = []
    for d in sorted(set(views) | set(follows) | set(engage) | set(pviews)):
        daily.append({"date": d, "views": views.get(d), "unique_viewers": uniq.get(d),
                      "new_follows": follows.get(d), "new_follows_unique": follows_u.get(d),
                      "engagements": engage.get(d), "page_views": pviews.get(d),
                      "fans": fans.get(d)})

    posts = fetch_posts()
    rows = []
    for p in posts:
        ct = p.get("created_time")
        if not ct:
            continue
        try:
            dt = datetime.strptime(ct, "%Y-%m-%dT%H:%M:%S%z").astimezone(CAIRO)
        except Exception:
            continue
        s, rx, cm, sh = score(p)
        ins = get("/%s/insights" % p["id"], {"metric": "post_media_view", "period": "lifetime"})
        pv = None
        for item in ins.get("data") or []:
            for v in item.get("values") or []:
                if isinstance(v.get("value"), (int, float)):
                    pv = v["value"]
        rows.append({"dt": dt, "id": p.get("id"), "kind": kind_of(p), "score": s,
                     "reactions": rx, "comments": cm, "shares": sh, "views": pv,
                     "text": (p.get("message") or "").replace("\n", " ")[:90],
                     "permalink": p.get("permalink_url") or ""})

    def avg(xs):
        xs = [x for x in xs if x is not None]
        return round(sum(xs) / float(len(xs)), 2) if xs else None

    by_kind = {}
    for r in rows:
        by_kind.setdefault(r["kind"], []).append(r)
    kinds = sorted(({"kind": k, "posts": len(v), "avg_engagement": avg([r["score"] for r in v]),
                     "avg_views": avg([r["views"] for r in v]),
                     "avg_shares": avg([r["shares"] for r in v])}
                    for k, v in by_kind.items()),
                   key=lambda x: -(x["avg_views"] or 0))
    by_hour, by_day = {}, {}
    for r in rows:
        by_hour.setdefault(r["dt"].hour, []).append(r["score"])
        by_day.setdefault(r["dt"].weekday(), []).append(r["score"])
    hours = sorted(((h, avg(v), len(v)) for h, v in by_hour.items()), key=lambda x: (-x[1], -x[2]))[:6]
    days = sorted(((d, avg(v), len(v)) for d, v in by_day.items()), key=lambda x: (-x[1], -x[2]))
    top = sorted(rows, key=lambda r: -(r["views"] or 0))[:5]

    out = {"generated": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
           "followers_count": page.get("followers_count"), "fan_count": page.get("fan_count"),
           "window_days": 14, "posts_analysed": len(rows),
           "daily": daily, "by_kind": kinds,
           "best_hours": [{"hour": h, "avg_engagement": a, "posts": n} for h, a, n in hours],
           "best_days": [{"weekday": AR_DAYS[d], "avg_engagement": a, "posts": n} for d, a, n in days],
           "top_posts": [{"views": r["views"], "engagement": r["score"], "kind": r["kind"],
                          "when": r["dt"].strftime("%Y-%m-%d %H:%M"), "text": r["text"],
                          "permalink": r["permalink"]} for r in top],
           "posts": [{"when": r["dt"].strftime("%Y-%m-%d %H:%M"), "kind": r["kind"],
                      "views": r["views"], "engagement": r["score"], "reactions": r["reactions"],
                      "comments": r["comments"], "shares": r["shares"], "text": r["text"]} for r in rows],
           "errors": ERRORS[:12]}
    json.dump(out, open("INSIGHTS.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    L = ["# أرقام صفحة غزوات", "",
         "آخر تحديث: %s" % datetime.now(CAIRO).strftime("%Y-%m-%d %H:%M بتوقيت القاهرة"), "",
         "- المتابعين: %s" % (page.get("followers_count") or "مش معروف"),
         "- بوستات آخر ١٤ يوم: %d" % len(rows), ""]
    if daily:
        L += ["## آخر ١٤ يوم يوم بيوم", "", "| اليوم | مشاهدات | مشاهدين | متابعين جداد | تفاعل |", "|---|---|---|---|---|"]
        for d in daily[-14:]:
            L.append("| %s | %s | %s | %s | %s |" % (d["date"], d["views"] if d["views"] is not None else "-",
                                                     d["unique_viewers"] if d["unique_viewers"] is not None else "-",
                                                     d["new_follows"] if d["new_follows"] is not None else "-",
                                                     d["engagements"] if d["engagements"] is not None else "-"))
        L.append("")
    if kinds:
        L += ["## نوع البوست", "", "| النوع | بوستات | متوسط مشاهدات | متوسط تفاعل | متوسط شير |", "|---|---|---|---|---|"]
        for k in kinds:
            L.append("| %s | %d | %s | %s | %s |" % (k["kind"], k["posts"], k["avg_views"], k["avg_engagement"], k["avg_shares"]))
        L.append("")
    if hours:
        L += ["## أحسن ساعات", ""] + ["- **%02d:00** — متوسط تفاعل %s على %d بوست" % (h, a, n) for h, a, n in hours] + [""]
    if days:
        L += ["## أحسن أيام", ""] + ["- **%s** — متوسط تفاعل %s على %d بوست" % (AR_DAYS[d], a, n) for d, a, n in days[:5]] + [""]
    if top:
        L += ["## أعلى ٥ بوستات بالمشاهدات", ""]
        for r in top:
            L.append("- %s — %s مشاهدة، تفاعل %s — %s" % (r["dt"].strftime("%Y-%m-%d %H:%M"), r["views"], r["score"], r["text"][:60]))
        L.append("")
    if ERRORS:
        L += ["## متركات فشلت", ""] + ["- `%s`" % e.split(" ")[0] + " → " + " ".join(e.split(" ")[1:])[:120] for e in ERRORS[:6]] + [""]
    open("INSIGHTS.md", "w", encoding="utf-8").write("\n".join(L) + "\n")
    print("done: %d posts, %d days, %d kinds, %d errors" % (len(rows), len(daily), len(kinds), len(ERRORS)))


if __name__ == "__main__":
    main()
