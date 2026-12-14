#!/usr/bin/env python3
"""Where Claude Code tokens went: aggregate ~/.claude/projects/**/*.jsonl without reading them into a chat.

  usage_report.py [--days 14 | --since YYYY-MM-DD] [--until YYYY-MM-DD] [--by day,model]
                  [--top 15] [--json] [--save FILE] [--baseline FILE] [--root DIR]
  usage_report.py --self-test

Read-only. Standard library only. Each API call is counted once by message.id (streaming writes
the same id several times; a resumed session copies old messages into a new file).

Dimensions for --by: day, model, kind, place, role, entry, session.
  kind  : bot / orca-worker / superset / tmp / other (from the project directory name)
  role  : main / sub (subagent) / workflow (subagent started inside a Workflow run)
  entry : the entrypoint Claude Code recorded (cli, orca, sdk-cli, sdk-ts ...)

usd is the API list-price equivalent (PRICES below). It is a proxy for comparing places and
days, not the subscription meter: how plan limits weigh each token type is not published.

Per session it also reports what inflates the context: compactions, tool-result size, images,
and tool-list churn (deferred_tools_delta / mcp_instructions_delta attachments, which Claude Code
appends again each time an MCP server disconnects and reconnects). Sizes are characters of JSON
text (Mch = million characters), not tokens. "rewrites" counts calls that wrote more than
100k tokens to the cache at once, which is what a cache miss on a long conversation looks like.
"""
import argparse
import collections
import datetime as dt
import json
import os
import re
import sys
import tempfile

# USD per MTok: (input, output, cache-read multiplier). Cache write 5m = 1.25x input, 1h = 2x.
# Checked 2026-12-14 on the platform pricing page (references/assumptions.md). Models not listed
# get usd 0 and are reported as unpriced; add them from the price page instead of guessing.
# opus-5 and fable-5-1 appear when a safeguard switches a conversation down from opus-5-5 / fable-5-2.
# After adding a model, its rows in a --baseline saved before still read usd 0, so the first comparison
# shows a jump that comes only from the new price.
PRICES = {"opus-5-5": (4.0, 20.0, 0.05), "sonnet-5-5": (2.0, 10.0, 0.05), "fable-5-2": (8.0, 40.0, 0.025),
          "haiku-5-5": (0.10, 0.50, 0.1), "opus-5": (5.0, 25.0, 0.1), "fable-5-1": (10.0, 50.0, 0.025)}
PRICE_ID = re.compile(r"(.+?)(?:-20\d\d(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))?(?:\[1m\])?")  # id, date, [1m]
HAIKU_TIER = 100_000  # Haiku 5.5 prompts above this pay 5x
FIELDS = ("calls", "input", "cw5m", "cw1h", "cread", "out", "think", "usd", "ctx_sum", "ctx_max", "big",
          "rewrites")
BIG_CTX = 200_000  # calls whose context exceeds the old standard window
REWRITE = 100_000
TOOL_LIST_TYPES = ("deferred_tools_delta", "mcp_instructions_delta")
AUX_MARKERS = ('"type":"attachment"', '"type":"user"', '"compact_boundary"')


def price_key(model):
    """The PRICES key for a model id, allowing only a date snapshot and a [1m] suffix after it,
    so that opus-5 does not price a later opus-5-6 as Opus 5."""
    m = PRICE_ID.fullmatch(model or "")
    return m and m.group(1) if m and m.group(1) in PRICES else None


def price(model, ctx):
    key = price_key(model)
    pin, pout, read = PRICES.get(key, (0.0, 0.0, 0.0))
    if key == "haiku-5-5" and ctx > HAIKU_TIER:
        pin, pout = pin * 5, pout * 5
    return pin, pout, read


def usd(r):
    pin, pout, read = price(r["model"], r["input"] + r["cw5m"] + r["cw1h"] + r["cread"])
    return (r["input"] * pin + r["cw5m"] * pin * 1.25 + r["cw1h"] * pin * 2 + r["cread"] * pin * read
            + r["out"] * pout) / 1e6


def classify(dirname, home_enc):
    """Project directory name -> (kind, place). The name is the cwd with non-alphanumerics as '-'."""
    rest = dirname[len(home_enc):] if dirname.startswith(home_enc) else dirname
    rest = rest.strip("-")
    for pattern, kind, label in ((r"^orca-bots-(.+)", "bot", "bot:{}"),
                                 (r"^orca-workspaces-(.+)", "orca-worker", "ws:{}")):
        m = re.match(pattern, rest)
        if m:
            return kind, label.format(m.group(1))
    if "superset" in rest:
        return "superset", rest
    if dirname.startswith(("-private-", "-tmp")):
        return "tmp", "tmp"
    return "other", rest or "home"


def local_day(ts):
    return dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone().date()


def period_start(days, today):
    return today - dt.timedelta(days=days - 1)  # N days including today


def call_record(d, day, kind, place, role, sid):
    """One API call from an assistant line, or None when it is not a billable call."""
    m = d.get("message") or {}
    u, mid = m.get("usage"), m.get("id")
    if not u or not mid or not day or m.get("model") == "<synthetic>":
        return None
    cc = u.get("cache_creation") or {}
    cw1h = int(cc.get("ephemeral_1h_input_tokens") or 0)
    cw_total = int(u.get("cache_creation_input_tokens") or 0)
    return {"id": mid, "day": day.isoformat(), "model": str(m.get("model") or "?").replace("claude-", ""),
            "kind": kind, "place": place, "role": role, "entry": d.get("entrypoint") or "?",
            "session": d.get("sessionId") or sid, "input": int(u.get("input_tokens") or 0),
            "cw1h": cw1h, "cw5m": max(cw_total - cw1h, 0), "cread": int(u.get("cache_read_input_tokens") or 0),
            "out": int(u.get("output_tokens") or 0),
            "think": int((u.get("output_tokens_details") or {}).get("thinking_tokens") or 0)}


def scan(root, since, until, home_enc):
    """Return (calls: message id -> record, sessions: session id -> stats, skipped line count)."""
    files = []
    for dirpath, _, names in os.walk(root):
        for n in names:
            if n.endswith(".jsonl"):
                p = os.path.join(dirpath, n)
                mt = os.path.getmtime(p)
                if since is None or dt.date.fromtimestamp(mt) >= since:
                    files.append((mt, p))
    files.sort()
    calls = {}
    sessions = collections.defaultdict(collections.Counter)
    home = {}  # session id -> (kind, place) of the file named after it
    skipped = 0

    def outside(day):
        return (since and day < since) or (until and day > until)

    for _, path in files:
        rel = os.path.relpath(path, root).split(os.sep)
        kind, place = classify(rel[0], home_enc)
        role, sid = "main", rel[-1][:-6]
        if "subagents" in rel:
            sid = rel[rel.index("subagents") - 1]
            role = "sub"
            try:
                with open(path[:-6] + ".meta.json") as fh:
                    if json.load(fh).get("inWorkflowRun"):
                        role = "workflow"
            except (OSError, ValueError):
                pass
        st = sessions[sid]
        home.setdefault(sid, (kind, place))
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                is_call = '"usage"' in line and '"type":"assistant"' in line
                if not is_call and not any(t in line for t in AUX_MARKERS):
                    continue  # cheap string test first; most lines need no parsing
                try:
                    d = json.loads(line)
                    day = local_day(d["timestamp"]) if d.get("timestamp") else None
                except (ValueError, TypeError, AttributeError, KeyError):
                    skipped += is_call
                    continue
                if day and outside(day):
                    continue
                kind_of = d.get("type")
                if kind_of == "assistant":
                    try:
                        rec = call_record(d, day, kind, place, role, sid)
                    except (ValueError, TypeError, AttributeError, OverflowError):
                        skipped += 1
                        continue
                    if rec is None:
                        continue
                    old = calls.get(rec["id"])
                    if old is None or rec["out"] > old["out"]:
                        calls[rec["id"]] = rec
                elif kind_of == "attachment":
                    if (d.get("attachment") or {}).get("type") in TOOL_LIST_TYPES:
                        st["tool_list_n"] += 1
                        st["tool_list_chars"] += len(line)
                elif kind_of == "system" and d.get("subtype") == "compact_boundary":
                    st["compactions"] += 1
                elif kind_of == "user":
                    content = (d.get("message") or {}).get("content")
                    blocks = content if isinstance(content, list) else []
                    for c in blocks:
                        if not isinstance(c, dict):
                            continue
                        inner = c.get("content") if c.get("type") == "tool_result" else None
                        if inner is not None:
                            st["tool_result_chars"] += len(json.dumps(inner, ensure_ascii=False))
                        # screenshots come back inside tool results
                        for x in [c] + (inner if isinstance(inner, list) else []):
                            st["images"] += isinstance(x, dict) and x.get("type") == "image"
    for rec in calls.values():  # a copied message belongs where its own session lives
        rec["kind"], rec["place"] = home.get(rec["session"], (rec["kind"], rec["place"]))
    for sid, (_, place) in home.items():
        sessions[sid]["place"] = place
    return calls, sessions, skipped


def aggregate(calls, keys):
    groups = collections.defaultdict(lambda: dict.fromkeys(FIELDS, 0))
    for r in calls.values():
        g = groups[tuple(r[k] for k in keys)]
        ctx = r["input"] + r["cw5m"] + r["cw1h"] + r["cread"]
        g["calls"] += 1
        for f in ("input", "cw5m", "cw1h", "cread", "out", "think"):
            g[f] += r[f]
        g["usd"] += usd(r)
        g["ctx_sum"] += ctx
        g["ctx_max"] = max(g["ctx_max"], ctx)
        g["big"] += ctx > BIG_CTX
        g["rewrites"] += r["cw5m"] + r["cw1h"] > REWRITE
    return groups


def human(n):
    for unit, size in (("G", 1e9), ("M", 1e6), ("k", 1e3)):
        if abs(n) >= size:
            return f"{n / size:.1f}{unit}"
    return str(int(n))


def table(groups, keys, top=None):
    rows = sorted(groups.items(), key=lambda kv: kv[0] if keys[0] == "day" else -kv[1]["usd"])
    if top:
        rows = rows[:top]
    head = keys + ["calls", "input", "cache_w", "cache_r", "output", "think", "ctx/call", ">200k", "rewrites",
                   "usd"]
    out = ["\t".join(head)]
    for key, g in rows:
        out.append("\t".join(list(key) + [
            str(g["calls"]), human(g["input"]), human(g["cw5m"] + g["cw1h"]), human(g["cread"]),
            human(g["out"]), human(g["think"]), human(g["ctx_sum"] / max(g["calls"], 1)),
            f"{g['big'] / max(g['calls'], 1):.0%}", str(g["rewrites"]), f"{g['usd']:.0f}"]))
    return "\n".join(out)


def session_rows(calls, sessions, top):
    per = aggregate(calls, ["session"])
    models = collections.defaultdict(collections.Counter)
    roles = collections.defaultdict(collections.Counter)
    for r in calls.values():
        models[r["session"]][r["model"]] += 1
        roles[r["session"]][r["role"]] += 1
    rows = []
    for (sid,), g in sorted(per.items(), key=lambda kv: -kv[1]["usd"])[:top]:
        st = sessions.get(sid, {})
        rows.append({"session": sid, "place": st.get("place", "?"), "usd": round(g["usd"], 1),
                     "calls": g["calls"], "ctx_avg": int(g["ctx_sum"] / max(g["calls"], 1)),
                     "ctx_max": g["ctx_max"], "big_share": round(g["big"] / max(g["calls"], 1), 2),
                     "out": g["out"], "compactions": st.get("compactions", 0),
                     "rewrites": g["rewrites"], "tool_result_mch": round(st.get("tool_result_chars", 0) / 1e6, 1),
                     "images": st.get("images", 0), "tool_list_n": st.get("tool_list_n", 0),
                     "tool_list_mch": round(st.get("tool_list_chars", 0) / 1e6, 1),
                     "models": dict(models[sid]), "roles": dict(roles[sid])})
    return rows


def report(calls, sessions, keys, top, baseline=None):
    groups = aggregate(calls, keys)
    total = aggregate(calls, [])[()] if calls else dict.fromkeys(FIELDS, 0)
    unpriced = collections.Counter(r["model"] for r in calls.values() if price_key(r["model"]) is None)
    data = {"keys": keys, "total": total, "unpriced": dict(unpriced),
            "groups": [dict(zip(keys, k), **g) for k, g in groups.items()],
            "sessions": session_rows(calls, sessions, top)}
    if baseline:
        if baseline.get("keys") != keys:
            raise SystemExit(f"--baseline is grouped by {baseline.get('keys')}, not {keys}; use the same --by")
        prev = {tuple(g.get(k) for k in keys): g["usd"] for g in baseline.get("groups", [])}
        now = {k: g["usd"] for k, g in groups.items()}
        rows = [list(k) + [round(now.get(k, 0.0), 1), round(prev[k], 1) if k in prev else None]
                for k in set(prev) | set(now)]  # groups that vanished show 0 now
        data["changes"] = sorted(rows, key=lambda r: -abs(r[-2] - (r[-1] or 0)))
    return data, groups, total


def print_text(data, groups, total, keys, top):
    print(f"total: calls={total['calls']} input={human(total['input'])} "
          f"cache_w={human(total['cw5m'] + total['cw1h'])} cache_r={human(total['cread'])} "
          f"out={human(total['out'])} (think {human(total['think'])}) usd~{total['usd']:.0f}\n")
    print(table(groups, keys, None if keys[0] == "day" else top))
    if data["unpriced"]:
        print(f"\nunpriced models (usd counted as 0): {data['unpriced']}")
    if "changes" in data:
        print("\nchange vs baseline, largest first (usd now / before):")
        for row in data["changes"][:top]:
            prev = row[-1]
            print("\t".join(str(x) for x in row[:-2]), f"{row[-2]:.0f}", "new" if prev is None else f"{prev:.0f}")
    print("\ntop sessions:")
    for s in data["sessions"]:
        print(f"{s['session'][:8]}\t{s['place'][:40]}\tusd~{s['usd']:.0f}\tcalls={s['calls']}\t"
              f"ctx avg/max={human(s['ctx_avg'])}/{human(s['ctx_max'])}\t>200k={s['big_share']:.0%}\t"
              f"rewrites={s['rewrites']}\tcompact={s['compactions']}\ttool_result={s['tool_result_mch']}Mch\t"
              f"images={s['images']}\ttool_list={s['tool_list_n']}x/{s['tool_list_mch']}Mch\t{s['models']}\t{s['roles']}")


def self_test():
    with tempfile.TemporaryDirectory() as root:
        home = "-Users-x"

        def write(rel, lines, mtime=None):
            path = os.path.join(root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as fh:  # compact separators, as Claude Code writes
                fh.write("\n".join(x if isinstance(x, str) else json.dumps(x, separators=(",", ":"))
                                   for x in lines) + "\n")
            if mtime:
                os.utime(path, (mtime, mtime))

        def asst(mid, model, out, cread=0, cw=0, cw1h=0, ts="2026-11-27T03:00:00Z", **extra):
            return {"type": "assistant", "timestamp": ts, "entrypoint": "orca", **extra, "message": {
                "id": mid, "model": model, "usage": {
                    "input_tokens": 10, "output_tokens": out, "cache_read_input_tokens": cread,
                    "cache_creation_input_tokens": cw, "cache_creation": {"ephemeral_1h_input_tokens": cw1h},
                    "output_tokens_details": {"thinking_tokens": out // 2}}}}

        ts = "2026-11-27T03:00:00Z"
        old = "2026-10-01T00:00:00Z"
        m10 = asst("m10", "claude-opus-5-5", 2)  # a tool input that mentions other record types
        m10["message"]["content"] = [{"type": "tool_use", "input": {"tool_result": 1, "t": '"type":"user"'}}]
        # the copy in s3 is scanned first (older mtime) but m1 still belongs to s1 through its sessionId
        write(f"{home}-superset-worktrees-x/s3.jsonl",
              [asst("m1", "claude-opus-5-5", 40, cread=300_000, sessionId="s1")], dt.datetime(2026, 11, 2).timestamp())
        write(f"{home}--orca-bots-alpha/s1.jsonl", [
            asst("m1", "claude-opus-5-5", 40, cread=300_000), asst("m1", "claude-opus-5-5", 10, cread=300_000),
            asst("m2", "claude-opus-5-5", 5, cw=1500, cw1h=1000),
            asst("m8", "claude-opus-5-5", 1, cw=REWRITE + 1, cw1h=REWRITE + 1),  # a 1h-TTL miss
            asst("m9", "claude-opus-5-5", 10), asst("m9", "claude-opus-5-5", 30), m10,
            {"type": "attachment", "timestamp": ts, "attachment": {"type": "deferred_tools_delta"}},
            {"type": "attachment", "timestamp": ts, "attachment": {"type": "hook_success"}},
            {"type": "user", "timestamp": ts, "message": {"content": [{"type": "image"}]}},
            {"type": "user", "toolUseResult": {"timestamp": ts}, "timestamp": old,  # out of range
             "message": {"content": [{"type": "image"}]}},
            {"type": "system", "subtype": "compact_boundary", "timestamp": ts},
            {"type": "user", "timestamp": ts, "message": {"content": [
                {"type": "tool_result", "content": [{"type": "image"}]}]}},
            asst("m0", "<synthetic>", 99), asst("old", "claude-opus-5-5", 1, ts=old),
            asst("bad1", "claude-opus-5-5", 1, ts="garbage"), "{not json",
            {"type": "assistant", "timestamp": ts, "message": {"id": "bad2", "model": "x", "usage": "oops"}},
            '{"type":"assistant","timestamp":"%s","message":{"id":"bad3","usage":{"input_tokens":1e309}}}' % ts])
        write(f"{home}-orca-workspaces-repo-wt/s2.jsonl",
              [asst("m3", "claude-sonnet-5-5", 7), asst("m7", "claude-opus-4-8", 1)])
        write(f"{home}-orca-workspaces-repo-wt/s2/subagents/agent-a.jsonl", [
            asst("m4", "claude-haiku-5-5", 3, cread=99_990), asst("m6", "claude-haiku-5-5", 3, cread=99_991),
            dict(asst("m3", "claude-sonnet-5-5", 9), entrypoint="cli"),  # a larger copy from elsewhere wins whole
            asst("m11", "claude-fable-5-2", 2, cread=1000)])
        with open(os.path.join(root, f"{home}-orca-workspaces-repo-wt/s2/subagents/agent-a.meta.json"), "w") as fh:
            json.dump({"inWorkflowRun": True}, fh)

        calls, sessions, skipped = scan(root, dt.date(2026, 11, 1), None, home)
        assert set(calls) == {"m1", "m2", "m3", "m4", "m6", "m7", "m8", "m9", "m10", "m11"}, calls.keys()
        assert skipped == 3, skipped
        assert calls["m9"]["out"] == 30
        assert calls["m1"]["out"] == 40 and calls["m1"]["session"] == "s1", calls["m1"]
        assert calls["m1"]["place"] == "bot:alpha" and calls["m1"]["kind"] == "bot", calls["m1"]
        assert (calls["m2"]["cw1h"], calls["m2"]["cw5m"]) == (1000, 500)
        assert (calls["m3"]["out"], calls["m3"]["role"], calls["m3"]["entry"]) == (9, "workflow", "cli"), calls["m3"]
        assert calls["m3"]["kind"] == "orca-worker"
        assert calls["m4"]["role"] == "workflow" and calls["m4"]["session"] == "s2"
        s1 = sessions["s1"]
        assert (s1["compactions"], s1["images"], s1["tool_list_n"]) == (1, 2, 1), s1
        assert s1["tool_result_chars"] == len(json.dumps([{"type": "image"}])) and s1["place"] == "bot:alpha"
        # prices written out from the price page, not from PRICES
        assert abs(usd(calls["m1"]) - (10 * 4 + 300_000 * 0.20 + 40 * 20) / 1e6) < 1e-12
        assert abs(usd(calls["m2"]) - (10 * 4 + 500 * 5 + 1000 * 8 + 5 * 20) / 1e6) < 1e-12
        assert abs(usd(calls["m3"]) - (10 * 2 + 9 * 10) / 1e6) < 1e-12
        assert abs(usd(calls["m11"]) - (10 * 8 + 1000 * 0.20 + 2 * 40) / 1e6) < 1e-12
        assert abs(usd(calls["m4"]) - (10 * 0.10 + 99_990 * 0.01 + 3 * 0.50) / 1e6) < 1e-12  # exactly 100k
        assert abs(usd(calls["m6"]) - (10 * 0.50 + 99_991 * 0.05 + 3 * 2.50) / 1e6) < 1e-12  # above 100k
        assert usd(calls["m7"]) == 0 and price_key("opus-5-6") is None and price_key("fable-5") is None
        assert price_key("opus-5-5") == "opus-5-5" and price_key("opus-5-20260101") == "opus-5"
        assert price_key("fable-5-2[1m]") == "fable-5-2" and price_key("opus-5-5-20261201[1m]") == "opus-5-5"
        assert price_key("opus-5-5[foo]") is None and price_key("opus-5-99999999") is None
        assert price_key("opus-5-20999999") is None and price_key("opus-5-20261231") == "opus-5"
        one = {"input": 10, "cw5m": 100, "cw1h": 300, "cread": 1000, "out": 2}
        assert abs(usd(dict(one, model="opus-5")) - (10 * 5 + 100 * 6.25 + 300 * 10 + 1000 * 0.50 + 2 * 25) / 1e6) < 1e-12
        assert abs(usd(dict(one, model="fable-5-1")) - (10 * 10 + 100 * 12.5 + 300 * 20 + 1000 * 0.25 + 2 * 50) / 1e6) < 1e-12

        data, groups, total = report(calls, sessions, ["kind", "model"], 5)
        assert total["calls"] == 10 and total["big"] == 1 and total["rewrites"] == 1, total
        assert data["unpriced"] == {"opus-4-8": 1}, data["unpriced"]
        row = next(r for r in data["sessions"] if r["session"] == "s1")
        assert (row["tool_list_n"], row["images"], row["rewrites"]) == (1, 2, 1), row
        base = json.loads(json.dumps(data))
        base["groups"] = [g for g in base["groups"] if g["model"] != "sonnet-5-5"]  # sonnet is new now
        for g in base["groups"]:
            if g["kind"] == "bot":
                g["usd"] = 999.0
        base["groups"].append({"kind": "gone", "model": "x", "usd": 5.0})
        changes = {tuple(r[:2]): r[2:] for r in report(calls, sessions, ["kind", "model"], 5, base)[0]["changes"]}
        assert changes[("gone", "x")] == [0.0, 5.0], changes
        assert changes[("bot", "opus-5-5")][1] == 999.0 and changes[("orca-worker", "sonnet-5-5")][1] is None
        try:
            report(calls, sessions, ["model"], 5, base)
            raise AssertionError("a baseline grouped differently must be refused")
        except SystemExit:
            pass
        assert not scan(root, dt.date(2026, 11, 1), dt.date(2026, 11, 26), home)[0]  # --until
        assert period_start(14, dt.date(2026, 12, 2)) == dt.date(2026, 11, 19)
        assert classify("-Users-x", home) == ("other", "home")
        assert classify("-private-tmp-a", home)[0] == "tmp"
    print("self-test ok")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=os.path.expanduser("~/.claude/projects"))
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--since", type=dt.date.fromisoformat)
    ap.add_argument("--until", type=dt.date.fromisoformat)
    ap.add_argument("--by", default="day,model")
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--save", help="also write the JSON report here (for the next --baseline)")
    ap.add_argument("--baseline", help="a JSON report saved earlier, to compare usd per group")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    keys = [k.strip() for k in args.by.split(",") if k.strip()]
    bad = set(keys) - {"day", "model", "kind", "place", "role", "entry", "session"}
    if bad or not keys:
        ap.error(f"--by needs fields from day, model, kind, place, role, entry, session: {args.by}")
    since = args.since or period_start(args.days, dt.date.today())
    home_enc = re.sub(r"[^A-Za-z0-9]", "-", os.path.expanduser("~"))
    calls, sessions, skipped = scan(args.root, since, args.until, home_enc)
    if skipped:
        print(f"skipped {skipped} assistant lines that did not parse", file=sys.stderr)
    baseline = None
    if args.baseline:
        with open(args.baseline) as fh:
            baseline = json.load(fh)
    data, groups, total = report(calls, sessions, keys, args.top, baseline)
    data["since"], data["until"] = since.isoformat(), args.until.isoformat() if args.until else None
    if args.save:
        with open(args.save, "w") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1, default=str)
    if args.json:
        json.dump(data, sys.stdout, ensure_ascii=False, indent=1, default=str)
        print()
    else:
        print_text(data, groups, total, keys, args.top)


if __name__ == "__main__":
    sys.exit(main())
