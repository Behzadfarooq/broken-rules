# broken-rules

A skill for Claude Code and Codex. You write rules for your coding agent in `CLAUDE.md` or `AGENTS.md`, and never learn which ones it really follows. Type `/broken-rules` (Claude Code) or `$broken-rules` (Codex), and the agent reads its own past sessions on your computer and tells you, for each rule, how often it came up, how often it was broken, and the exact moments, with quotes. It ends with the few rules worth turning from text into a real lock: a hook, a permission or a test.

It works for any rule. The script has no list of known rules; the agent writes the checks for yours.

```
your rules file ──> the agent writes checks.json ──> sessions.py scan ──> possible breaks
                                                                              │
your answer <── sessions.py verify checks every quote <── the agent reads each moment and judges it
```

A made-up result:

| Rule | Came up | Broken | For example |
|---|---|---|---|
| Commit messages name a ticket | 41 commits | 3 | "git commit -m 'Fix the header'", 4 March |
| Never edit generated files | 12 edits in `gen/` | none found | |

## Install

```bash
git clone https://github.com/Behzadfarooq/broken-rules ~/.claude/skills/broken-rules
mkdir -p ~/.agents/skills && ln -s ~/.claude/skills/broken-rules ~/.agents/skills/   # also use it from Codex
```

With Codex only, clone it to `~/.agents/skills/broken-rules` instead. It needs Python 3.9 or newer on macOS or Linux, and nothing else.

## Use

`/broken-rules` or `$broken-rules`, then anything you want to narrow it to ("only the git rules", "the last month"). [SKILL.md](SKILL.md) is what the agent follows. It changes no rule and adds no lock without your yes. The script also runs by hand:

```bash
python3 -I sessions.py scan checks.json [--days N] [--project text] [--limit N]
python3 -I sessions.py verify report.md
```

Tests: `python3 -m unittest test_sessions` in this folder.

## Privacy

- The script only reads your session files and sends nothing anywhere. What the agent reads (your rules, the script's output, and the lines around a moment) goes to your model provider, like everything else it reads.
- The script replaces well-known secret formats (API keys, tokens, private keys) with asterisks in the session text it prints. A password or an unusual key can still show, and the lines the agent opens itself are not filtered.
- A report quotes your sessions, so it can hold private text. Do not publish one.

## Known limits

- Tried so far on macOS, in both Claude Code and Codex, with made-up sessions whose breaks were known. The script has also read real sessions.
- It looks at one event at a time: a message, a tool call or a tool result. Rules about quality, or about the order of steps, usually cannot be counted, and the agent should say so.
- `verify` proves that the quoted words are on that line. Whether they break the rule is the agent's judgement.
- It sees only the sessions still on this computer. Claude Code deletes old ones, after 30 days unless you changed that.
- It reads each app's own session files, so a change to their format can break it. Checked with Claude Code 2.1.280 to 2.1.358 and Codex 0.174 to 0.180. The first line of a scan says how much it read; a zero there means it did not understand the files.
- Prompts that a program gave (`claude -p`, `codex exec`) are not counted as yours.
