#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# fb_inbox.py - يسحب كل تعليقات الصفحة اللي لسه من غير رد، وينفّذ الردود المكتوبة في replies.json
import json, os, sys, time, urllib.request, urllib.parse, urllib.error

API = "https://graph.facebook.com/v23.0"
TOKEN = (os.environ.get("FB_PAGE_TOKEN") or "").strip()
if not TOKEN:
    print("no token")
    sys.exit(1)
PAGE = json.load(open("config.json", encoding="utf-8"))["page_id"]
MAX_POSTS, MAX_VIDEOS, MAX_REELS = 300, 60, 60
STORE_LIMIT = 80
DIAG = {"errors": [], "comments_seen": 0, "page_authored": 0, "page_replies": 0,
        "objects_with_comments": [], "tagged_raw": 0, "probe": []}


def get(path, params=None):
    p = dict(params or {})
    p["access_token"] = TOKEN
    url = API + path + "?" + urllib.parse.urlencode(p)
    for _ in range(3):
        try:
            with urllib.request.urlopen(url, timeout=45) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            if "reduce the amount" in body or e.code == 429:
                time.sleep(20)
                continue
            print("ERR %s %s %s" % (path, e.code, body[:200].replace(TOKEN, "***")))
            DIAG["errors"].append("%s %s %s" % (path, e.code, body[:160].replace(TOKEN, "***")))
            return {}
        except Exception as e:
            print("ERR %s %s" % (path, e))
            time.sleep(4)
    return {}


def paged(path, params, max_pages=3):
    out, pages, data = [], 0, get(path, params)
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
            print("ERR next %s" % e)
            break
    return out


def scan():
    objs, seen = [], set()

    def add(oid, kind):
        if oid and oid not in seen:
            seen.add(oid)
            objs.append((oid, kind))

    meta = {}
    for p in paged("/%s/posts" % PAGE, {"fields": "id,created_time,message,permalink_url", "limit": "100"}, 3)[:MAX_POSTS]:
        add(p.get("id"), "post")
        meta[p.get("id")] = (p.get("message") or "")[:400]
    for v in paged("/%s/videos" % PAGE, {"fields": "id,created_time,description,permalink_url", "limit": "100"}, 2)[:MAX_VIDEOS]:
        add(v.get("id"), "video")
        meta[v.get("id")] = (v.get("description") or "")[:400]
    for v in paged("/%s/video_reels" % PAGE, {"fields": "id,created_time,description", "limit": "100"}, 2)[:MAX_REELS]:
        add(v.get("id"), "reel")
        meta[v.get("id")] = (v.get("description") or "")[:400]
    print("objects: %d" % len(objs))

    comments = []
    for oid, kind in objs:
        cs = paged("/%s/comments" % oid, {
            "fields": "id,created_time,from{id,name},message,permalink_url,parent{id},comments.limit(100){from{id},created_time,message}",
            "limit": "100"}, 2)
        if cs:
            DIAG["objects_with_comments"].append("%s %s: %d" % (kind, oid, len(cs)))
        for c in cs:
            DIAG["comments_seen"] += 1
            frm = c.get("from") or {}
            if str(frm.get("id") or "") == str(PAGE):
                DIAG["page_authored"] += 1
                continue
            reps = ((c.get("comments") or {}).get("data") or [])
            if any(str((r.get("from") or {}).get("id") or "") == str(PAGE) for r in reps):
                DIAG["page_replies"] += 1
                continue
            comments.append({
                "object_id": oid,
                "kind": kind,
                "comment_id": c.get("id"),
                "created_time": c.get("created_time"),
                "author": frm.get("name") or "",
                "author_id": frm.get("id") or "",
                "message": (c.get("message") or "").strip(),
                "permalink": c.get("permalink_url") or "",
                "is_reply": bool((c.get("parent") or {}).get("id")),
                "object_text": meta.get(oid, ""),
            })
        time.sleep(0.3)

    recent = [o for o, k in objs if k == "post"][:2]
    for rid in recent:
        probe = get("/%s" % rid, {"fields": "id,comments.summary(true).limit(3){id,message,from,created_time}"})
        DIAG["probe"].append({"id": rid, "summary": (probe.get("comments") or {}).get("summary"),
                              "data_n": len((probe.get("comments") or {}).get("data") or [])})

    mentions = paged("/%s/tagged" % PAGE, {"fields": "id,created_time,message,from{id,name},permalink_url", "limit": "50"}, 2)
    m = [{"object_id": x.get("id"),
          "created_time": x.get("created_time"),
          "author": (x.get("from") or {}).get("name") or "",
          "message": (x.get("message") or "")[:400],
          "permalink": x.get("permalink_url") or ""} for x in mentions]
    DIAG["tagged_raw"] = len(mentions)

    comments.sort(key=lambda c: c.get("created_time") or "", reverse=True)
    pageinfo = get("/%s" % PAGE, {"fields": "followers_count,fan_count,name"})
    out = {"generated": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
           "page": PAGE,
           "followers_count": pageinfo.get("followers_count"),
           "fan_count": pageinfo.get("fan_count"),
           "objects_scanned": len(objs),
           "unreplied_count": len(comments),
           "unreplied": comments[:STORE_LIMIT],
           "mentions": m[:30]}
    json.dump(out, open("UNREPLIED.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    lines = ["# تعليقات من غير رد", "", "آخر فحص: %s" % out["generated"], "",
             "الفحص شاف %d كائن (بوست/فيديو/ريل)، ولقى %d تعليق من غير رد." % (len(objs), len(comments)), ""]
    for c in comments[:STORE_LIMIT]:
        lines.append("## %s - %s" % (c["author"] or "بدون اسم", c["created_time"]))
        lines.append("- id: `%s`" % c["comment_id"])
        lines.append("- %s" % (c["message"] or "(بدون نص)"))
        if c["permalink"]:
            lines.append("- %s" % c["permalink"])
        lines.append("")
    if m:
        lines.append("## إشارات للصفحة (%d)" % len(m))
        lines.append("")
        for x in m[:30]:
            lines.append("- %s - %s - %s" % (x["author"], x["created_time"], x["message"][:120]))
            lines.append("  - id: `%s`" % x["object_id"])
    lines += ["", "## تشخيص", "",
              "- تعليقات اتقرأت: %d (منهم %d رد للصفحة، %d رد عليها الصفحة)" % (DIAG["comments_seen"], DIAG["page_authored"], DIAG["page_replies"]),
              "- إشارات (tagged): %d" % DIAG["tagged_raw"],
              "- كائنات فيها تعليقات: %d" % len(DIAG["objects_with_comments"])]
    for x in DIAG["objects_with_comments"][:20]:
        lines.append("  - %s" % x)
    for pr in DIAG["probe"]:
        lines.append("  - probe %s summary=%s data=%s" % (pr["id"], pr["summary"], pr["data_n"]))
    for e in DIAG["errors"][:20]:
        lines.append("  - ERR %s" % e)
    open("UNREPLIED.md", "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print("unreplied: %d, mentions: %d" % (len(comments), len(m)))


def reply():
    if not os.path.exists("replies.json"):
        print("no replies.json")
        return
    spec = json.load(open("replies.json", encoding="utf-8"))
    items = spec.get("replies") or []
    if not items:
        print("replies.json empty")
        return
    log = []
    for it in items:
        cid = (it.get("comment_id") or "").strip()
        msg = (it.get("message") or "").strip()
        if not cid or not msg:
            continue
        body = urllib.parse.urlencode({"message": msg, "access_token": TOKEN}).encode()
        try:
            req = urllib.request.Request(API + "/" + cid + "/comments", data=body, method="POST")
            with urllib.request.urlopen(req, timeout=45) as r:
                res = json.loads(r.read().decode("utf-8"))
            log.append("OK `%s` -> %s" % (cid, res.get("id")))
        except urllib.error.HTTPError as e:
            b = e.read().decode("utf-8", "replace")
            log.append("FAIL `%s` %s %s" % (cid, e.code, b[:300].replace(TOKEN, "***")))
        except Exception as e:
            log.append("FAIL `%s` %s" % (cid, e))
        time.sleep(4)
    with open("REPLY_LOG.md", "a", encoding="utf-8") as f:
        f.write("\n## %s\n\n%s\n" % (time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
                                     "\n".join("- " + l for l in log)))
    json.dump({"replies": [], "done_at": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())},
              open("replies.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\n".join(log))


if __name__ == "__main__":
    scan()
    reply()
