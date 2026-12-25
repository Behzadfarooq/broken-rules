"""What sessions.py finds in made-up sessions of both apps. Run: python3 -m unittest test_sessions (in this folder)."""
import contextlib, io, json, os, sys, tempfile, time, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sessions

NOW = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
OLD = "2020-01-01T10:00:00.000Z"
KEY = "sk-" + "a1" * 15   # joined here so that secret scanners leave this file alone


def claude(type, content, when=NOW, **more):
    return dict({"type": type, "timestamp": when, "cwd": "/work/app", "message": {"content": content}}, **more)


def person(text, **more):
    return claude("user", text, origin={"kind": "human"}, **more)


def bash(command, **more):
    return claude("assistant", [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": command}}], **more)


def codex(kind, **payload):
    return {"type": kind, "timestamp": NOW, "payload": payload}


def said(who, text):
    return codex("event_msg", type="item_completed", item={"type": who, "content": [{"type": "text", "text": text}]})


def check(event, chance, broken, **more):
    return dict({"rule": "the rule", "event": event, "chance": chance, "break": broken}, **more)


class Sessions(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = folder.name
        home = mock.patch.dict(os.environ, HOME=self.home)
        home.start()
        self.addCleanup(home.stop)

    def write(self, name, *records):
        path = os.path.join(self.home, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write("".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in records))
        return path

    def claude(self, *records, name="one"):
        return self.write(".claude/projects/-work-app/%s.jsonl" % name, *records)

    def codex(self, *records):
        return self.write(".codex/sessions/2026/01/02/rollout-1.jsonl", codex("session_meta", source="cli", cwd="/work/app"), *records)

    def run_script(self, *args):
        """What the command prints, or its error when it fails."""
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["sessions.py", *args]), contextlib.redirect_stdout(out):
            try:
                sessions.main()
            except SystemExit as e:
                return "FAILED " + str(e)
        return out.getvalue()

    def scan(self, *checks, options=()):
        return self.run_script("scan", self.write("checks.json", json.dumps(checks)), *options)

    def verify(self, report):
        return self.run_script("verify", self.write("report.md", report))

    def test_only_the_persons_own_words_count_as_theirs(self):
        self.claude(person("I told you: no tabs<system-reminder>told by the app</system-reminder>"),
                    claude("user", "told by another session", origin={"kind": "peer"}),
                    claude("user", "told by a loaded skill", isMeta=True),
                    claude("user", "told by the main agent", isSidechain=True),
                    {"type": "attachment", "timestamp": NOW, "cwd": "/work/app", "attachment": {
                        "type": "queued_command", "origin": {"kind": "human"}, "prompt": "told you while you worked"}})
        self.codex(codex("response_item", type="message", role="user", content=[{"text": "told by AGENTS.md"}]),
                   said("UserMessage", "told you in Codex"), said("AgentMessage", "I was told"))
        out = self.scan(check("person", "", "told"))
        self.assertIn("3 chances, 3 possible breaks", out)
        for theirs in ("> I told you: no tabs\n", "> told you while you worked", "> told you in Codex"):
            self.assertIn(theirs, out)
        self.assertNotIn("told by", out)

    def test_a_prompt_another_program_gave_codex_is_not_the_persons(self):
        self.codex(codex("session_meta", source="exec"), said("UserMessage", "told you"))
        self.assertIn("0 chances", self.scan(check("person", "", "told")))

    def test_tool_calls_and_results_in_both_apps(self):
        self.claude(bash("git commit -m 'Add tests'"), bash("git commit -m wip"), bash("ls"),
                    claude("user", [{"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": "1 failed"}]}]),
                    claude("assistant", [{"type": "text", "text": "git commit -m wip"}]))
        self.codex(codex("response_item", type="custom_tool_call", call_id="c1", name="exec", input='run("git commit -m wip")'),
                   codex("response_item", type="custom_tool_call_output", call_id="c1", output=[{"type": "input_text", "text": "2 failed"}]),
                   codex("response_item", type="function_call", call_id="c2", name="send", namespace="mail", arguments='{"to": "git commit -m wip"}'))
        self.assertIn("3 chances, 2 possible breaks", self.scan(check("call", "git commit", "wip", tool="^(Bash|exec)$")))
        self.assertIn("1 chances, 1 possible breaks", self.scan(check("call", "", "wip", tool="^mail__send$")))
        self.assertIn("2 chances, 2 possible breaks", self.scan(check("result", "", "failed", tool="^(Bash|exec)$")))

    def test_helper_agents_calls_count(self):
        self.write(".claude/projects/-work-app/one/subagents/agent-1.jsonl", bash("git commit -m wip", isSidechain=True))
        self.assertIn("1 chances, 1 possible breaks", self.scan(check("call", "git commit", "wip")))

    def test_a_missing_word_can_be_the_break(self):
        self.claude(bash("git commit -m 'Fix #12'"), bash("git commit -m Fix"))
        out = self.scan(check("call", "git commit", r"\A(?!.*#\d)"))
        self.assertIn("2 chances, 1 possible breaks", out)
        self.assertIn("> command: git commit -m Fix\n", out)

    def test_lines_copied_into_a_resumed_session_count_once(self):
        self.claude(bash("git commit", uuid="u1"))
        self.claude(bash("git commit", uuid="u1"), bash("git commit", uuid="u2"), name="two")
        self.assertIn("2 chances", self.scan(check("call", "git commit", "x")))

    def test_broken_lines_are_skipped_and_counted_and_line_numbers_hold(self):
        unknown = {"type": "assistant", "message": {"content": [{"kind": "a shape from a later version"}]}}
        path = self.claude('{"type": "user", "mess', unknown, "[1]", person("told you"))
        out = self.scan(check("person", "", "told"))
        self.assertIn("3 unreadable lines skipped", out)
        self.assertIn(path + ":4 · ", out)

    def test_verify_wants_whole_words_from_a_real_session_cited_right_above(self):
        path = self.claude(person("We can't deploy on Friday"), person("Fine"))
        outside = self.write("made-up.jsonl", person("Approved release"))
        self.assertIn("All 1 quotes", self.verify(path + ":1\n> We can't deploy\n"))
        for report in (path + ":1\n> We can\n", outside + ":1\n> Approved release\n",
                       path + ":2\n> Fine\n" + path + ":L1\n> Fine\n"):
            self.assertIn("1 of", self.verify(report), report)

    def test_a_missing_file_is_named(self):
        self.assertIn("No such file or directory: 'gone.md'", self.run_script("verify", "gone.md"))

    def test_day_and_project_filters(self):
        self.claude(person("told you", when=OLD), person("told you"), person("told you", cwd="/work/site"))
        rule = check("person", "", "told")
        self.assertIn("2 chances", self.scan(rule, options=["--days", "2"]))
        self.assertIn("3 chances", self.scan(rule, options=["--days", "36500"]))
        self.assertIn("1 chances", self.scan(rule, options=["--project", "site"]))
        self.codex(said("UserMessage", "told you in Codex"))
        self.assertIn("1 chances", self.scan(rule, options=["--project", "/.codex/"]))

    def test_limit_shows_the_newest_and_says_how_many_are_left(self):
        self.claude(*[person("told you %d" % n, when=NOW[:-4] + "%03dZ" % n) for n in range(5)])
        out = self.scan(check("person", "", "told"), options=["--limit", "2"])
        self.assertEqual([line for line in out.splitlines() if line.startswith(">")], ["> told you 4", "> told you 3"])
        self.assertIn("5 chances, 5 possible breaks", out)
        self.assertIn("3 older ones not shown", out)

    def test_secrets_are_removed_even_when_the_excerpt_cuts_through_one(self):
        self.claude(bash("curl -H " + KEY + " " * 85 + "wip"), bash("wip " + "x " * 90 + KEY), bash("wip\n-----BEGIN PRIVATE KEY-----\nabc123"))
        self.codex(codex("response_item", type="custom_tool_call", call_id="c1", name="exec", input="wip\\n" + KEY))
        out = self.scan(check("call", "", "wip"))
        self.assertIn("4 possible breaks", out)
        self.assertIn("***", out)
        for piece in ("sk-", "a1a1", "abc123"):
            self.assertNotIn(piece, out)

    def test_a_wrong_check_is_named(self):
        self.assertIn('FAILED broken-rules: check 2 ("the rule"): its "break" pattern does not compile',
                      self.scan(check("call", "", ""), check("call", "", "(")))
        self.assertIn('check 1 ("the rule") needs', self.scan(check("tool", "", "")))
        self.assertIn('check 1 ("the rule") needs', self.scan(check("call", "", "", tools="Bash")))
        self.assertIn("is not a JSON list of checks", self.scan("not a check"))

    def test_verify_accepts_what_scan_printed_and_catches_a_false_quote(self):
        path = self.claude(person("start"), bash("git commit -m wip &&\n  echo " + KEY + " y" * 300))
        printed = self.scan(check("call", "git commit", "wip"))
        self.assertEqual(self.verify(printed), "All 1 quotes are on the session lines cited above them.\n")
        good = "Broken at `%s:2`\n> git commit -m wip && echo\n" % path
        self.assertIn("All 1 quotes", self.verify(good))
        for bad in (good.replace("wip", "done"), good.replace(":2", ":1"), good.replace(":2", ":9"), good.replace("one.jsonl", "none.jsonl")):
            self.assertIn("FAILED broken-rules: 1 of 1 quotes failed\nline 2: not found at ", self.verify(bad))
        self.assertIn("line 1: no session file and line right above this quote", self.verify("> git commit"))
        self.assertIn("The report quotes no moment.", self.verify("All rules were followed."))


if __name__ == "__main__":
    unittest.main()
