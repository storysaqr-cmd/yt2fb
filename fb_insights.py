#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# fb_insights.py - أحسن أوقات النشر على صفحة غزوات من أرقام الصفحة نفسها
import json, os, sys, time, urllib.request, urllib.parse, urllib.error
from datetime import datetime
from zoneinfo import ZoneInfo

API = "https://graph.facebook.com/v23.0"
TOKEN = (os.environ.get("FB_PAGE_TOKEN") or "").strip()
CAIRO = ZoneInfo("Africa/Cairo")
PAGE = json.load(open("config.json", encoding="utf-8"))["page_id"]
ERRORS = []
AR_DAYS = {0: "الاتنين", 1: "التلات", 2: "الأربع", 3: "الخميس", 4: "الجمعة", 5: "السبت", 6: "الحد"}


def get(path, params=None):
    p = dict(params or {})
    p["access_token"] = TOKEN
    url = API + path + "?" + urllib.parse.urlencode(p)
    for _ in range(2):
        try:
            with urllib.request.urlopen(url, timeout=45) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            if "reduce the amount" in body or e.code == 429:
                time.sleep(20)
                continue
            ERRORS.append("%s %s %s" % (path, e.code, body[:180].replace(TOKEN, "***")))
            return {}
        except Exception as e:
            ERRORS.append("%s %s" % (path, str(e)[:120]))
            time.sleep(3)
    return {}


def fetch_posts(max_pages=3):
    out, pages = [], 0
    data = get("/%s/posts" % PAGE, {
        "fields": "id,created_time,message,permalink_url,reactions.summary(total_count),comments.summary(total_count),shares",
        "limit": "100"})
    while True:
        out.extend(data.get("data") or [])
        nxt = (data.get("paging") or {}).get("next")
        pages += 1
        if not nxt or pages >= max_pages:
            break
        try:
            with urllib.request.urlopen(nxt, timeout=45) as r:
                data = json.loads(r.read().decode("utf-8"))
        except Exception as e:
            ERRORS.append("posts page %s" % str(e)[:100])
            break
    return out


def score(p):
    rx = ((p.get("reactions") or {}).get("summary") or {}).get("total_count", 0) or 0
    cm = ((p.get("comments") or {}).get("summary") or {}).get("total_count", 0) or 0
    sh = (p.get("shares") or {}).get("count", 0) or 0
    return rx + 2 * cm + 3 * sh


def main():
    if not TOKEN:
        print("no token")
        sys.exit(1)

    page = get("/%s" % PAGE, {"fields": "name,followers_count,fan_count"})
    posts = fetch_posts()
    print("posts: %d" % len(posts))

    rows = []
    for p in posts:
        ct = p.get("created_time")
        if not ct:
            continue
        try:
            dt = datetime.strptime(ct, "%Y-%m-%dT%H:%M:%S%z").astimezone(CAIRO)
        except Exception:
            continue
        rows.append({"dt": dt, "score": score(p), "id": p.get("id"),
                     "permalink": p.get("permalink_url") or "",
                     "text": (p.get("message") or "")[:80]})

    by_hour, by_day = {}, {}
    for r in rows:
        by_hour.setdefault(r["dt"].hour, []).append(r["score"])
        by_day.setdefault(r["dt"].weekday(), []).append(r["score"])

    def avg(xs):
        return round(sum(xs) / float(len(xs)), 2) if xs else 0

    hours = sorted(((h, avg(v), len(v)) for h, v in by_hour.items()), key=lambda x: (-x[1], -x[2]))
    days = sorted(((d, avg(v), len(v)) for d, v in by_day.items()), key=lambda x: (-x[1], -x[2]))

    reach = []
    for metric in ("page_post_engagements", "page_impressions", "page_impressions_unique",
                   "page_engaged_users", "page_views_total", "page_fans"):
        ins = get("/%s/insights" % PAGE, {"metric": metric, "period": "day",
                                          "date_preset": "last_28d"})
        for item in ins.get("data") or []:
            vals = (item.get("values") or [])
            total = sum((v.get("value") or 0) for v in vals if isinstance(v.get("value"), (int, float)))
            if vals:
                reach.append((item.get("name") or metric, total, len(vals)))

    out = {"generated": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
           "followers_count": page.get("followers_count"),
           "fan_count": page.get("fan_count"),
           "posts_analysed": len(rows),
           "best_hours": [{"hour": h, "avg_engagement": a, "posts": n} for h, a, n in hours[:6]],
           "best_days": [{"weekday": AR_DAYS[d], "avg_engagement": a, "posts": n} for d, a, n in days[:7]],
           "page_insights": [{"metric": m, "total": t, "days": d} for m, t, d in reach],
           "errors": ERRORS[:8]}
    json.dump(out, open("INSIGHTS.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    L = ["# أحسن أوقات النشر على صفحة غزوات", "",
         "آخر تحديث: %s" % datetime.now(CAIRO).strftime("%Y-%m-%d %H:%M بتوقيت القاهرة"), "",
         "المتابعين: %s" % (page.get("followers_count") or "مش معروف"),
         "البوستات اللي اتحللت: %d" % len(rows),
         "طريقة الحساب: تفاعل كل بوست = اللايكات + ضعف الكومنتات + ٣ أضعاف الشير، وبعدها متوسط لكل ساعة ولكل يوم.", ""]
    if hours:
        L.append("## أحسن ساعات النشر")
        L.append("")
        for h, a, n in hours[:5]:
            L.append("- **%02d:00** — متوسط تفاعل %.1f على %d بوست" % (h, a, n))
        L.append("")
    top_avg = hours[0][1] if hours else 0
    if top_avg < 5:
        L.append("خد بالك: التفاعل لكل بوست لسه صغير (حوالي %.1f في المتوسط)، فالفرق بين الساعات ممكن يكون صدفة مش قاعدة ثابتة. النتيجة تبقى أوضح لما التفاعل يزيد." % top_avg)
        L.append("")
    if days:
        L.append("## أحسن أيام الأسبوع")
        L.append("")
        for d, a, n in days[:4]:
            L.append("- **%s** — متوسط تفاعل %.1f على %d بوست" % (AR_DAYS[d], a, n))
        L.append("")
    if reach:
        L.append("## أرقام الصفحة (آخر ٢٨ يوم)")
        L.append("")
        names = {"page_post_engagements": "تفاعل مع البوستات",
                 "page_impressions_unique": "وصول (أشخاص شافوا الصفحة)",
                 "page_engaged_users": "ناس تفاعلوا"}
        for m, t, d in reach:
            L.append("- %s: %d" % (names.get(m, m), t))
        L.append("")
    if ERRORS:
        L.append("أرقام الوصول من فيسبوك (reach) مش متاحة للتوكن الحالي، فالحساب كله مبني على تفاعل البوستات نفسها.")
        L.append("")
    open("INSIGHTS.md", "w", encoding="utf-8").write("\n".join(L) + "\n")
    print("done: %d posts, %d hours, %d days" % (len(rows), len(hours), len(days)))


if __name__ == "__main__":
    main()
