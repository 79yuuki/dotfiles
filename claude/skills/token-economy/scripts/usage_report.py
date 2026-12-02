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

Per session it also reports what inflates the context: compactions, tool-result bytes, images,
and tool-list churn (deferred_tools_delta / mcp_instructions_delta attachments, which Claude Code
appends again each time an MCP server disconnects and reconnects).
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
# Checked 2026-12-02 on the platform pricing page; the plain family keys are fallbacks for older
# versions and are approximate. Update with references/assumptions.md.
PRICES = {"opus-5-5": (4.0, 20.0, 0.05), "sonnet-5-5": (2.0, 10.0, 0.05), "fable-5": (8.0, 40.0, 0.025),
          "haiku-5-5": (0.10, 0.50, 0.1), "opus": (5.0, 25.0, 0.1), "sonnet": (3.0, 15.0, 0.1),
          "haiku": (1.0, 5.0, 0.1), "fable": (8.0, 40.0, 0.025)}
HAIKU_TIER = 100_000  # Haiku 5.5 prompts above this pay 5x
FIELDS = ("calls", "input", "cw5m", "cw1h", "cread", "out", "think", "usd", "ctx_sum", "ctx_max", "big")
BIG_CTX = 200_000  # calls whose context exceeds the old standard window
TOOL_LIST_TYPES = ('"type":"deferred_tools_delta"', '"type":"mcp_instructions_delta"')


def price(model, ctx):
    key = max((k for k in PRICES if (model or "").startswith(k)), key=len, default=None)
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


def scan(root, since, until, home_enc):
    """Return (calls: message id -> record, sessions: session id -> stats)."""
    files = []
    for dirpath, _, names in os.walk(root):
        for n in names:
            if n.endswith(".jsonl"):
                p = os.path.join(dirpath, n)
                mt = os.path.getmtime(p)
                if since is None or dt.date.fromtimestamp(mt) >= since:
                    files.append((mt, p))
    files.sort()  # oldest first, so a copied message stays with the file that wrote it first
    calls = {}
    sessions = collections.defaultdict(collections.Counter)
    places = {}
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
        places.setdefault(sid, place)
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:  # shortcut: sizes below are JSON line lengths, not decoded text or tokens
                if '"type":"attachment"' in line:
                    if any(t in line for t in TOOL_LIST_TYPES):
                        st["tool_list_n"] += 1
                        st["tool_list_chars"] += len(line)
                    continue
                if '"tool_result"' in line:
                    st["tool_result_bytes"] += len(line)
                    st["images"] += line.count('"type":"image"')  # screenshots come back as tool results
                    continue
                if '"compact_boundary"' in line:
                    st["compactions"] += 1
                    continue
                if '"type":"user"' in line:
                    st["images"] += line.count('"type":"image"')
                    continue
                if '"usage"' not in line or '"assistant"' not in line:
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                m = d.get("message") or {}
                u, mid, ts = m.get("usage"), m.get("id"), d.get("timestamp")
                if d.get("type") != "assistant" or not u or not mid or not ts or m.get("model") == "<synthetic>":
                    continue
                day = dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone().date()
                if (since and day < since) or (until and day > until):
                    continue
                cc = u.get("cache_creation") or {}
                cw1h = cc.get("ephemeral_1h_input_tokens", 0) or 0
                cw_total = u.get("cache_creation_input_tokens", 0) or 0
                rec = {"day": day.isoformat(), "model": (m.get("model") or "?").replace("claude-", ""),
                       "kind": kind, "place": place, "role": role, "entry": d.get("entrypoint") or "?",
                       "session": sid, "input": u.get("input_tokens", 0) or 0, "cw1h": cw1h,
                       "cw5m": max(cw_total - cw1h, 0), "cread": u.get("cache_read_input_tokens", 0) or 0,
                       "out": u.get("output_tokens", 0) or 0,
                       "think": (u.get("output_tokens_details") or {}).get("thinking_tokens", 0) or 0}
                old = calls.get(mid)
                if old is None or rec["out"] >= old["out"]:
                    if old is not None:  # keep where the first copy was written
                        rec.update({k: old[k] for k in ("kind", "place", "role", "entry", "session")})
                    calls[mid] = rec
    for sid, place in places.items():
        sessions[sid]["place"] = place
    return calls, sessions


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
    head = keys + ["calls", "input", "cache_w", "cache_r", "output", "think", "ctx/call", ">200k", "usd"]
    out = ["\t".join(head)]
    for key, g in rows:
        out.append("\t".join(list(key) + [
            str(g["calls"]), human(g["input"]), human(g["cw5m"] + g["cw1h"]), human(g["cread"]),
            human(g["out"]), human(g["think"]), human(g["ctx_sum"] / max(g["calls"], 1)),
            f"{g['big'] / max(g['calls'], 1):.0%}", f"{g['usd']:.0f}"]))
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
                     "tool_result_mb": round(st.get("tool_result_bytes", 0) / 1e6, 1),
                     "images": st.get("images", 0), "tool_list_n": st.get("tool_list_n", 0),
                     "tool_list_mb": round(st.get("tool_list_chars", 0) / 1e6, 1),
                     "models": dict(models[sid]), "roles": dict(roles[sid])})
    return rows


def report(calls, sessions, keys, top, baseline=None):
    groups = aggregate(calls, keys)
    total = aggregate(calls, [])[()] if calls else dict.fromkeys(FIELDS, 0)
    data = {"keys": keys, "total": total,
            "groups": [dict(zip(keys, k), **g) for k, g in groups.items()],
            "sessions": session_rows(calls, sessions, top)}
    if baseline:
        prev = {tuple(g.get(k) for k in keys): g for g in baseline.get("groups", [])}
        for g in data["groups"]:
            p = prev.get(tuple(g[k] for k in keys))
            g["usd_prev"] = round(p["usd"], 1) if p else None
    return data, groups, total


def print_text(data, groups, total, keys, top):
    print(f"total: calls={total['calls']} input={human(total['input'])} "
          f"cache_w={human(total['cw5m'] + total['cw1h'])} cache_r={human(total['cread'])} "
          f"out={human(total['out'])} (think {human(total['think'])}) usd~{total['usd']:.0f}\n")
    print(table(groups, keys, None if keys[0] == "day" else top))
    if any("usd_prev" in g for g in data["groups"]):
        print("\nchange vs baseline (usd now / before):")
        for g in sorted(data["groups"], key=lambda g: -g["usd"])[:top]:
            prev = g["usd_prev"]
            print("\t".join(str(g[k]) for k in keys), f"{g['usd']:.0f}", "new" if prev is None else f"{prev:.0f}")
    print("\ntop sessions:")
    for s in data["sessions"]:
        print(f"{s['session'][:8]}\t{s['place'][:40]}\tusd~{s['usd']:.0f}\tcalls={s['calls']}\t"
              f"ctx avg/max={human(s['ctx_avg'])}/{human(s['ctx_max'])}\t>200k={s['big_share']:.0%}\t"
              f"compact={s['compactions']}\ttool_result={s['tool_result_mb']}MB\timages={s['images']}\t"
              f"tool_list={s['tool_list_n']}x/{s['tool_list_mb']}MB\t{s['models']}\t{s['roles']}")


def self_test():
    with tempfile.TemporaryDirectory() as root:
        home = "-Users-x"

        def write(rel, lines):
            path = os.path.join(root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as fh:  # compact separators, as Claude Code writes
                fh.write("\n".join(json.dumps(x, separators=(",", ":")) for x in lines) + "\n")

        def asst(mid, model, out, cread=0, cw=0, cw1h=0, ts="2026-11-27T03:00:00Z"):
            return {"type": "assistant", "timestamp": ts, "entrypoint": "orca", "message": {
                "id": mid, "model": model, "usage": {
                    "input_tokens": 10, "output_tokens": out, "cache_read_input_tokens": cread,
                    "cache_creation_input_tokens": cw, "cache_creation": {"ephemeral_1h_input_tokens": cw1h},
                    "output_tokens_details": {"thinking_tokens": out // 2}}}}

        write(f"{home}--orca-bots-alpha/s1.jsonl", [
            asst("m1", "claude-opus-5-5", 10, cread=300_000), asst("m1", "claude-opus-5-5", 40, cread=300_000),
            asst("m2", "claude-opus-5-5", 5, cw=1000, cw1h=1000),
            {"type": "attachment", "attachment": {"type": "deferred_tools_delta", "addedNames": ["a"]}},
            {"type": "attachment", "attachment": {"type": "hook_success"}},
            {"type": "user", "message": {"content": [{"type": "image"}, {"type": "text", "text": "x"}]}},
            {"type": "system", "subtype": "compact_boundary"},
            {"type": "user", "message": {"content": [{"type": "tool_result", "content": [{"type": "image"}]}]}},
            asst("m0", "<synthetic>", 99), asst("old", "claude-opus-5-5", 1, ts="2026-10-01T00:00:00Z")])
        write(f"{home}-orca-workspaces-repo-wt/s2.jsonl", [asst("m3", "claude-sonnet-5-5", 7)])
        write(f"{home}-orca-workspaces-repo-wt/s2/subagents/agent-a.jsonl",
              [asst("m4", "claude-haiku-5-5", 3, cread=200_000)])
        with open(os.path.join(root, f"{home}-orca-workspaces-repo-wt/s2/subagents/agent-a.meta.json"), "w") as fh:
            json.dump({"inWorkflowRun": True}, fh)
        early = dt.datetime(2026, 11, 2).timestamp()  # written before the copy in s3, after --since
        os.utime(os.path.join(root, f"{home}--orca-bots-alpha/s1.jsonl"), (early, early))
        write(f"{home}-superset-worktrees-x/s3.jsonl", [asst("m1", "claude-opus-5-5", 40, cread=300_000)])

        calls, sessions = scan(root, dt.date(2026, 11, 1), None, home)
        assert set(calls) == {"m1", "m2", "m3", "m4"}, calls.keys()  # dedup, synthetic and date filter
        assert calls["m1"]["out"] == 40 and calls["m1"]["place"] == "bot:alpha", calls["m1"]
        assert calls["m2"]["cw1h"] == 1000 and calls["m2"]["cw5m"] == 0
        assert calls["m3"]["kind"] == "orca-worker" and calls["m3"]["role"] == "main"
        assert calls["m4"]["role"] == "workflow" and calls["m4"]["session"] == "s2"
        s1 = sessions["s1"]
        assert (s1["compactions"], s1["images"], s1["tool_list_n"]) == (1, 2, 1), s1
        assert s1["tool_result_bytes"] > 50 and s1["place"] == "bot:alpha"
        assert abs(usd(calls["m1"]) - (10 * 4 + 300_000 * 4 * 0.05 + 40 * 20) / 1e6) < 1e-12
        assert abs(usd(calls["m4"]) - (10 * 0.5 + 200_000 * 0.5 * 0.1 + 3 * 2.5) / 1e6) < 1e-12  # haiku tier
        assert price("opus-4-8", 0) == PRICES["opus"] and price("fable-5-2", 0) == PRICES["fable-5"]
        data, groups, total = report(calls, sessions, ["kind", "model"], 5)
        assert total["calls"] == 4 and total["big"] == 2, total  # m1 and m4 exceed 200k
        row = next(s for s in data["sessions"] if s["session"] == "s1")
        assert row["tool_list_n"] == 1 and row["images"] == 2, row
        again, _, _ = report(calls, sessions, ["kind", "model"], 5, baseline=json.loads(json.dumps(data)))
        assert all(g["usd_prev"] == round(g["usd"], 1) for g in again["groups"])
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
    since = args.since or dt.date.today() - dt.timedelta(days=args.days)
    home_enc = re.sub(r"[^A-Za-z0-9]", "-", os.path.expanduser("~"))
    calls, sessions = scan(args.root, since, args.until, home_enc)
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
