#!/usr/bin/env python3
"""drip: ينشر فيديو واحد قديم من drip_queue.json على صفحة فيسبوك كل تشغيل (كل ساعتين)."""
import json, os, sys
import yt2fb

QUEUE = os.path.join(yt2fb.HERE, "drip_queue.json")


def main():
    q = yt2fb.load_json(QUEUE, [])
    if not q:
        print("الطابور فاضي.")
        return
    cfg = yt2fb.load_json(yt2fb.CONFIG, None)
    if not cfg:
        raise SystemExit("config.json مش موجود")
    token = os.environ.get("FB_PAGE_TOKEN")
    if token:
        cfg["page_access_token"] = token
    v = q[0]
    yt2fb.post_video(cfg, v, False)
    json.dump(q[1:], open(QUEUE, "w"), ensure_ascii=False, indent=1)
    print("تبقى في الطابور:", len(q) - 1)


if __name__ == "__main__":
    main()
