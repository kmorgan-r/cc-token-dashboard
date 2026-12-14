"""Compact a Claude Code cloud session's list_events pages into a gradeable trace.

usage: python3 -I quality/trace.py meta PAGE...   -> first_id / has_more / session per page file
       python3 -I quality/trace.py trace PAGE...  -> one line per event, oldest first, deduped
       python3 -I quality/trace.py stats PAGE...  -> one JSON object of counts
PAGE is a file holding list_events output (wrapper tags ok). Exit 2 = API format changed.
"""
import json
import re
import sys

KINDS = ("user", "assistant", "result")


def load(path):
    with open(path, encoding="utf-8") as f:
        s = f.read()
    m = re.search(r'(\{"ccr".*\})', s, re.S) or re.search(r"(\{.*\})", s, re.S)
    d = json.loads(m.group(1))
    d = d.get("ccr", d)
    if "data" not in d and "has_more" in d:  # kinds filter left this page empty
        d["data"] = []
    return d


def cut(x, n):
    x = " ".join(str(x).split())
    return x if len(x) <= n else x[:n] + "...(+%d)" % (len(x) - n)


def blocks(msg):
    c = msg.get("content")
    if isinstance(c, str):
        return [{"type": "text", "text": c}]
    return [b for b in (c or []) if isinstance(b, dict)]


def kind_of(ev):
    return next((k for k in KINDS if k in ev), None)


def body_of(ev, kind):
    return ev[kind].get("internal_anthropic_catchall", ev[kind])


def has_payload(body, kind):
    """False when the event's fields moved: list_events with kinds keeps such events anyway."""
    if kind == "result":
        return "num_turns" in body or "total_cost_usd" in body
    return isinstance(body.get("message"), dict)


def events(pages):
    seen, evs = set(), []
    for d in pages:
        for e in d["data"]:
            k = kind_of(e)
            key = (e[k].get("uuid") if k else None) or json.dumps(e, sort_keys=True)
            if key not in seen:
                seen.add(key)
                evs.append(e)
    evs.sort(key=lambda e: e.get("created_at") or "")
    return evs


def user_label(body):
    ok = (body.get("origin") or {}).get("kind")
    if ok == "peer":
        return "PEER"
    if body.get("isSynthetic") or ok == "task-notification":
        return "SYS"
    return "USER"


def lines(ev):
    kind = kind_of(ev)
    if not kind:
        return
    body = body_of(ev, kind)
    ts = (body.get("timestamp") or ev.get("created_at") or "")[11:19]
    sub = "  [sub]" if body.get("parent_tool_use_id") else ""
    if kind == "result":
        u = body.get("usage") or {}
        yield ("%s RESULT turns=%s cost=$%s dur=%ss denials=%d err=%s out_tok=%s" % (
            ts, body.get("num_turns"), body.get("total_cost_usd"),
            round((body.get("duration_ms") or 0) / 1000),
            len(body.get("permission_denials") or []), body.get("is_error"),
            u.get("output_tokens")))
        return
    label = user_label(body) if kind == "user" else "AI"
    for b in blocks(body.get("message") or {}):
        t = b.get("type")
        if t == "text":
            yield "%s%s %s: %s" % (ts, sub, label, cut(b.get("text"), 700 if kind == "user" else 400))
        elif t == "thinking":
            yield "%s%s THINK: %s" % (ts, sub, cut(b.get("thinking"), 250))
        elif t == "tool_use":
            yield "%s%s CALL %s: %s" % (ts, sub, b.get("name"), cut(json.dumps(b.get("input")), 260))
        elif t == "tool_result":
            c = b.get("content")
            if isinstance(c, list):
                c = " ".join(x.get("text", "") for x in c if isinstance(x, dict))
            err = b.get("is_error")
            yield "%s%s   -> %s: %s" % (ts, sub, "ERROR" if err else "ok", cut(c, 400 if err else 220))


def session_id(evs):
    """CLI uuid from assistant/result events; web-UI user events carry the remote id."""
    ids = [(k, body_of(e, k).get("session_id")) for e in evs for k in [kind_of(e)] if k]
    for k, v in ids:
        if k != "user" and v:
            return v
    return next((v for _, v in ids if v and not v.startswith("session_")), None)


def stats(evs):
    s = {"session_id": None, "events": len(evs), "parsed": 0, "user_turns": 0,
         "peer_turns": 0, "tool_calls": 0, "tool_errors": 0, "cost_usd": None,
         "last_event_at": evs[-1].get("created_at") if evs else None}
    s["session_id"] = session_id(evs)
    for e in evs:
        kind = kind_of(e)
        if not kind:
            continue
        body = body_of(e, kind)
        if not has_payload(body, kind):
            continue
        s["parsed"] += 1
        bl = blocks(body.get("message") or {})
        s["tool_calls"] += sum(b.get("type") == "tool_use" for b in bl)
        s["tool_errors"] += sum(b.get("type") == "tool_result" and bool(b.get("is_error")) for b in bl)
        if kind == "user" and any(b.get("type") == "text" for b in bl):
            lab = user_label(body)
            if lab == "PEER":
                s["peer_turns"] += 1
            elif lab == "USER" and not body.get("parent_tool_use_id"):
                s["user_turns"] += 1
        if kind == "result":
            s["cost_usd"] = body.get("total_cost_usd")  # evs sorted, so last result wins
    return s


def main(argv):
    if len(argv) < 2 or argv[0] not in ("meta", "trace", "stats"):
        print("usage: trace.py meta|trace|stats PAGE...", file=sys.stderr)
        return 1
    mode, paths = argv[0], argv[1:]
    pages = [load(p) for p in paths]
    if mode == "meta":
        for p, d in zip(paths, pages):
            sid = session_id(d["data"])
            print(json.dumps({"file": p, "session": sid, "events": len(d["data"]),
                              "has_more": d.get("has_more"), "first_id": d.get("first_id")}))
        return 0
    evs = events(pages)
    st = stats(evs)
    seen = {kind_of(e) for e in evs} - {None}
    lost = sorted(k for k in seen if not any(kind_of(e) == k and has_payload(body_of(e, k), k) for e in evs))
    if evs and (st["parsed"] == 0 or lost):  # e.g. no parseable user events would mean 0 user turns
        print("PARSE FAILURE: %d events, %d parsed%s - session API format may have changed"
              % (st["events"], st["parsed"], "".join(", no %s event parsed" % k for k in lost)), file=sys.stderr)
        return 2
    if mode == "stats":
        print(json.dumps(st))
    else:
        for e in evs:
            for ln in lines(e):
                print(ln)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
