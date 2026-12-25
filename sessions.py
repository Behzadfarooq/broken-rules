"""broken-rules: find the moments in this computer's Claude Code and Codex sessions where a rule may have been broken.

python3 -I sessions.py scan <checks.json> [--days N] [--project text] [--limit N]
python3 -I sessions.py verify <report.md>

The checks file is written by the agent for the rules at hand; this script knows no rules of its own. Each check names
a kind of event (person, agent, call, result), the pattern that makes one a chance for the rule to matter, and the
pattern that makes a chance a possible break. Whether it was one is for the agent to judge; verify then fails when a
quote in its report is not on the session line cited above it.
"""
import argparse, collections, datetime, glob, heapq, itertools, json, os, re, sys, time

SESSIONS = ("~/.claude/projects/**/*.jsonl", "~/.codex/sessions/**/*.jsonl")   # ** also reaches helper agents' own files
KINDS = {"person": "messages from the person", "agent": "messages from the agent", "call": "tool calls", "result": "tool results"}
NEEDED = {"rule", "event", "chance", "break"}
REMINDER = re.compile(r"<system-reminder[^>]*>.*?</system-reminder[^>]*>", re.S)   # added by the app inside a typed message
CITED = re.compile(r"([~/][^\s`]*\.jsonl):(\d+)")
# Well-known secret formats only. In a tool call stored as JSON or code, one can follow a written-out \n.
SECRET = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"
                    r"|(?:\b|(?<=\\[nrt]))(?:sk-[A-Za-z0-9_-]{20,}|[rs]k_(?:live|test)_[A-Za-z0-9]{20,}|gh[pousr]_[A-Za-z0-9]{20,}"
                    r"|github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_-]{20,}|npm_[A-Za-z0-9]{36}|AKIA[0-9A-Z]{16}"
                    r"|xox[abpr]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{35}|eyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]+)", re.S)


def hide(text):
    return SECRET.sub(lambda m: "*" * len(m[0]), text)   # same length, so positions in the text still hold


def flat(text):
    return " ".join(text.split())


def words(content):
    return content if isinstance(content, str) else "\n".join(b.get("text") or "" for b in content or [])


def events(r, tools):
    """What one record of either app holds, as (kind, tool, text). `tools` remembers each call's tool for its result."""
    p = r.get("payload") or {}   # Codex keeps everything in here
    kind = p.get("type")
    if kind == "item_completed":
        said = {"UserMessage": "person", "AgentMessage": "agent"}.get(p["item"]["type"])
        if said:
            yield said, "", words(p["item"]["content"])
    elif kind in ("function_call", "custom_tool_call"):
        tools[p.get("call_id")] = tool = "__".join(filter(None, (p.get("namespace"), p["name"])))
        yield "call", tool, p.get("input") or p.get("arguments") or ""
    elif kind in ("function_call_output", "custom_tool_call_output"):
        yield "result", tools.get(p.get("call_id"), ""), words(p.get("output"))

    content = (r.get("message") or {}).get("content")
    queued = r.get("attachment") or {}   # typed while the agent was working: Claude Code stores it only here
    if queued.get("type") == "queued_command":
        r, content = queued, queued["prompt"]
    if (r.get("origin") or {}).get("kind") == "human":
        yield "person", "", REMINDER.sub("", words(content))
    elif r.get("type") in ("user", "assistant") and isinstance(content, list):
        for b in content:
            if b["type"] == "text" and r["type"] == "assistant":
                yield "agent", "", b["text"]
            elif b["type"] == "tool_use":
                tools[b["id"]] = b["name"]
                yield "call", b["name"], "\n".join("%s: %s" % (k, v if isinstance(v, str) else json.dumps(v, ensure_ascii=False))
                                                   for k, v in b["input"].items())
            elif b["type"] == "tool_result":
                yield "result", tools.get(b["tool_use_id"], ""), words(b.get("content"))


def load_checks(path):
    try:
        with open(path, encoding="utf-8") as f:
            checks = [dict(c) for c in json.load(f)]
    except (ValueError, TypeError) as e:
        sys.exit("broken-rules: %s is not a JSON list of checks: %s" % (path, e))
    for n, check in enumerate(checks, 1):
        name = 'check %d ("%s")' % (n, check.get("rule"))
        if not NEEDED <= set(check) <= NEEDED | {"tool"} or check["event"] not in KINDS:
            sys.exit("broken-rules: %s needs rule, event (%s), chance and break, may add tool, and takes nothing else." % (name, ", ".join(KINDS)))
        for field in ("tool", "chance", "break"):
            try:
                check[field] = re.compile(check.get(field, ""))
            except (re.error, TypeError) as e:
                sys.exit('broken-rules: %s: its "%s" pattern does not compile: %s' % (name, field, e))
        check.update(chances=0, breaks=0, newest=[])
    return checks


def local(utc):
    """The person's own date and time, which a rule's "added on" date is written in."""
    return datetime.datetime.fromisoformat(utc.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M")


def excerpt(text, at):
    text, start, end = hide(text), max(at - 100, 0), at + 200   # hidden before cutting, so no half of a secret is left
    start -= len(re.search(r"[\w'’-]*\Z", text[max(start - 100, 0):start])[0])   # out to whole words, which verify asks for
    end += len(re.match(r"[\w'’-]*", text[end:end + 100])[0])
    return "… " * (start > 0) + flat(text[start:end]) + " …" * (end < len(text))


def scan(checks, days, project, limit):
    since = time.time() - days * 86400
    start = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(since))   # both apps write UTC times in this form
    files = [p for place in SESSIONS for p in glob.glob(os.path.expanduser(place), recursive=True) if os.path.getmtime(p) >= since]
    seen, total, unreadable = set(), collections.Counter(), 0
    for path in files:
        tools, cwd, program = {}, "", False
        with open(path, "rb") as f:
            for n, line in enumerate(f, 1):
                try:
                    r = json.loads(line)
                    p = r.get("payload") or {}
                    cwd = r.get("cwd") or p.get("cwd") or cwd
                    program = program or p.get("source") == "exec"   # `codex exec`: another program wrote the prompts
                    found = [e for e in events(r, tools) if not (program and e[0] == "person")]
                    key = r.get("uuid") or (path, n)   # a resumed or forked Claude Code session copies earlier lines, ids included
                    if not found or r["timestamp"] < start or project not in path + "\n" + cwd or key in seen:
                        continue
                except (ValueError, KeyError, TypeError, AttributeError):   # cut short, or a shape this script does not know
                    unreadable += 1
                    continue
                seen.add(key)
                for kind, tool, text in found:
                    total[kind] += 1
                    for check in checks:
                        if kind != check["event"] or not check["tool"].search(tool) or not check["chance"].search(text):
                            continue
                        check["chances"] += 1
                        broken = check["break"].search(text)
                        if broken:
                            check["breaks"] += 1
                            heapq.heappush(check["newest"], (r["timestamp"], path, n, cwd, excerpt(text, broken.start())))
                            if len(check["newest"]) > limit:
                                heapq.heappop(check["newest"])
    print("Read %d session files, last %g days: %s. %d unreadable lines skipped." % (
        len(files), days, ", ".join("%d %s" % (total[k], KINDS[k]) for k in KINDS), unreadable))
    for n, check in enumerate(checks, 1):
        print("\n%d. %s\n   %d chances, %d possible breaks" % (n, check["rule"], check["chances"], check["breaks"]))
        for when, path, line, cwd, text in sorted(check["newest"], reverse=True):
            print("\n%s:%d · %s · %s\n> %s" % (path, line, local(when), cwd, text))
        if check["breaks"] > len(check["newest"]):
            print("\n   %d older ones not shown (--limit %d)" % (check["breaks"] - len(check["newest"]), limit))


def moment(path, number):
    """Everything said or done on one line of a session file, as scan would print it."""
    path = os.path.realpath(os.path.expanduser(path))
    if not any(path.startswith(os.path.realpath(os.path.expanduser(place.split("**")[0])) + os.sep) for place in SESSIONS):
        return ""   # not one of the apps' own files, so it proves nothing
    try:
        with open(path, "rb") as f:
            record = json.loads(next(itertools.islice(f, number - 1, None), b""))
        return " ".join(flat(hide(text)) for _, _, text in events(record, {}))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return ""


def verify(report):
    cited, quotes, wrong = None, 0, []
    with open(report, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            if line.strip() and not line.strip().startswith(">"):
                cited = CITED.search(line)
            quote = flat(line.strip().lstrip(">")).strip("… ")
            if not line.strip().startswith(">") or not quote:
                continue
            quotes += 1
            whole = r"(?<!\w)(?<!\w['’-])%s(?!['’-]?\w)" % re.escape(quote)   # "We can" is not a quote from "We can't"
            if not cited:
                wrong.append("line %d: no session file and line right above this quote: %s" % (n, hide(quote)))
            elif not re.search(whole, moment(cited[1], int(cited[2]))):
                wrong.append("line %d: not found at %s: %s" % (n, cited[0], hide(quote)))
    if wrong or not quotes:
        sys.exit("broken-rules: %d of %d quotes failed\n%s" % (len(wrong), quotes, "\n".join(wrong) or "The report quotes no moment."))
    print("All %d quotes are on the session lines cited above them." % quotes)


def main():
    parser = argparse.ArgumentParser(prog="sessions.py")
    commands = parser.add_subparsers(dest="command", required=True)
    s = commands.add_parser("scan", help="count chances and possible breaks for each check, with the newest moments")
    s.add_argument("checks")
    s.add_argument("--days", type=float, default=7, help="how far back to look (default 7)")
    s.add_argument("--project", default="", help="only where the session file's path or the working folder contains this text")
    s.add_argument("--limit", type=int, default=10, help="moments to show for each check (default 10)")
    v = commands.add_parser("verify", help="check every quote in a report against the session line cited above it")
    v.add_argument("report")
    a = parser.parse_args()
    try:
        if a.command == "scan":
            scan(load_checks(a.checks), a.days, a.project, a.limit)
        else:
            verify(a.report)
    except OSError as e:
        sys.exit("broken-rules: %s" % e)


if __name__ == "__main__":
    main()
