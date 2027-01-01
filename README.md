# Kalfa Yolu

**English** · [Türkçe](README.tr.md)

**Short, AI-free practice generated from the code your AI wrote. Works with any LLM, no git or test suite needed.**

> **İsim nereden geliyor?** Zanaatta *kalfa*, çıraklığı geride bırakmış ama henüz usta olmamış kişidir;
> işi izleyerek değil, kendi eliyle yaparak öğrenir. *Kalfa Yolu*, çıraklıktan ustalığa giden bu yolun adı.
> Buradaki kalfa yazılım değil, sensin: agent işi yapar, sen de elini sıcak tutarsın.

AI assistants get the work done, but the person watching gets less practice. Kalfa Yolu quietly collects what
your AI does for you and turns it into short practice:

- **Code** it wrote: functions are broken in small ways later, and you fix them by hand.
- **Setups** it did (installing a server, writing a config, wiring up Docker): you learn each step first, then
  review it with fill-in-the-blank, ordering and "why" questions.

```
AI writes code → captured in the background (MCP / hook / paste)
               → inject a bug or remove the body → you solve it
               → your version is compared with the original on the same inputs → review schedule
```

- **Any LLM.** Claude Code, Claude Desktop, Cursor, Windsurf and other MCP clients capture code automatically.
  For a chat in the browser, paste the answer into `kalfayolu add`.
- **No git, no test suite.** The original function is the reference: your version and the original run on the
  same inputs and the results are compared.
- **No LLM needed for practice.** Exercises are generated from the syntax tree.
- **Local.** No network calls. Everything is stored in `~/.kalfayolu`.
- **No runtime dependencies.** Python 3.10+.

Output is in English by default. For Turkish output and labs: `export KALFAYOLU_LANG=tr`

## Install

```bash
pipx install git+https://github.com/osmanuygar/kalfayolu
kalfayolu install     # Claude Code: adds the hook and registers the MCP server
```

`kalfayolu install` leaves your other settings alone, backs up `settings.json` the first time it changes it,
and is safe to run again. `--dry-run` shows what it would change; `--no-hook` / `--no-mcp` skip a part. Without
the `claude` command it prints the MCP settings to paste into other clients. `kalfayolu uninstall` removes both
again (`--purge` also deletes your data).

## Collecting code

Pick one or more; they all feed the same pool.

**MCP (any MCP client, in the background).** The server tells the agent to send every Python function it writes
to `kalfayolu_capture`. `kalfayolu install` registers it with Claude Code; by hand:

```bash
claude mcp add kalfayolu -s user -- kalfayolu mcp
```

For other clients, add a stdio server with the command `kalfayolu mcp`.

**Claude Code hook (no agent cooperation needed).** `kalfayolu install` adds it; by hand, in
`~/.claude/settings.json`:

```json
{"hooks": {"PostToolUse": [{"matcher": "Write|Edit|MultiEdit|Bash",
                            "hooks": [{"type": "command", "command": "kalfayolu hook"}]}]}}
```

Only the Python functions the agent actually edited are stored. Shell commands and config files written in the
same session are recorded as a setup, but a session only shows up as one if it really installed or configured
something (package managers, Docker, systemctl, config files...). Routine commands such as `ls`, `git status` or
`pytest` are left out. The hook never prints and never fails.

**Paste (ChatGPT, Gemini or any chat).** Paste the whole answer. ```` ```python ```` blocks become code
exercises; ```` ```bash ```` and config blocks (YAML, TOML, nginx, Dockerfile...) become a setup, and the sentence
before each block is kept as its reason:

```bash
pbpaste | kalfayolu add -            # or just: kalfayolu add, then paste and press Ctrl-D
kalfayolu add utils.py --name utils  # a file; the same --name updates it later
```

## Usage

| Command | What it does |
|---|---|
| `kalfayolu next` | Prepare the next exercise |
| `kalfayolu next --kind fix` | Find and fix an injected bug |
| `kalfayolu next --kind write` | Rewrite a function body from scratch |
| `kalfayolu next --hard` | Don't reveal where the bug is |
| `kalfayolu check` | Compare your solution with the original |
| `kalfayolu hint` | Get a gradual hint (the result counts as assisted) |
| `kalfayolu giveup` | Show the solution and ask again tomorrow |
| `kalfayolu setup [id]` | Learn a recorded setup, later review it |
| `kalfayolu setup <id> --steps` | Just list the recorded steps |
| `kalfayolu lab [id]` | Practice incident analysis |
| `kalfayolu report` | Skill map, confidence gap and functions that can't be graded |
| `kalfayolu status --quiet` | One line when something is due (put it in your shell prompt) |
| `kalfayolu install` / `uninstall` | Connect to Claude Code (hook + MCP server), or disconnect |
| `kalfayolu clean` | Delete folders of closed exercises and old backups |

Functions come back after 1, 3, 7, 16, 35 and 90 days, with a different kind of bug when one is available.

## How grading works

For each function, inputs are generated from its type hints, defaults and the constants in its body; examples
the agent sends with `kalfayolu_capture` are used first. Inputs the original rejects with a `TypeError` are
dropped, and so are results that aren't repeatable. A bug only becomes an exercise if these inputs reveal it.
Your solution passes when it gives the same result (or raises the same exception type) on every input, so an
equivalent solution written differently passes too.

Only definitions are executed: top-level calls and `if __name__ == "__main__":` blocks are skipped.

## Security

Code written by an AI is treated as untrusted: an agent can be steered by a prompt injection into capturing
something harmful, and that code runs later, outside the agent's own permission system. So it is locked down
in four layers:

1. **Static check before anything runs.** Only pure standard-library modules may be imported (`math`, `re`,
   `json`, `datetime`, `decimal`, `dataclasses`, `collections`, `os.path`...). Reflection is refused: `getattr`,
   `eval`, `exec`, `open`, `__class__`, `__subclasses__`, `__globals__` and similar, indirect forms such as
   `operator.attrgetter` and `typing.get_type_hints` (which evaluates text), reaching other modules through an
   allowed one (`shlex.sys`, `random._os`), and text that names Python internals. Functions that don't pass are
   listed in `kalfayolu report` and never run.
2. **A locked-down process.** Each run is a fresh Python process with a [runtime audit hook](https://peps.python.org/pep-0578/)
   that refuses file writes, reading files outside Python's own library, network, subprocesses and other
   side effects, even if something slipped past the static check. Only the allowed modules and a short list of
   their pure C helpers can be imported while the code runs, so low-level modules such as `_ctypes`,
   `_posixsubprocess` or `_winapi` stay out of reach.
3. **An operating-system sandbox.** The kernel enforces this layer, so it holds even if both Python-level
   checks were bypassed. On macOS, `sandbox-exec` denies network, running other programs, writing files and
   reading your home folder, `/private/var`, `/private/etc`, Homebrew's data (`/opt/homebrew/var`) and other
   private places; only Python and the
   temporary work folder can be read. On Linux, [bubblewrap](https://github.com/containers/bubblewrap)
   (`apt install bubblewrap`) runs the code with no network and an almost empty filesystem: just Python, the
   system libraries and the work folder, read-only. Your home folder, `/root` and `/etc` simply don't exist
   inside it. Bubblewrap can't forbid starting another program, but such a program stays in the same empty
   box, and the audit hook and process limits already refuse it.

   Before first use the sandbox tests itself (Python must start, and a file outside the work folder must be
   unreadable). `kalfayolu report` shows which one is active. `KALFAYOLU_SANDBOX=auto` (default) uses one when
   it works and falls back to the other layers otherwise; `required` refuses to run AI code without one;
   `off` turns it off. If the sandbox stops working, `kalfayolu next` warns you. Windows has no OS sandbox
   (and no resource limits) here yet, so AI code is not run there unless you set `KALFAYOLU_SANDBOX=off`.
4. **No secrets to read.** The process gets an empty environment (no tokens, keys or `HOME`), a temporary
   working folder, a time limit per call and per run, and on Unix resource limits (CPU, no file writes, no new
   processes, memory where the OS supports it). The code's own output is discarded, so it can't fake a result.

Recorded text is also handled carefully:

- Passwords, tokens and keys are masked in setups and labs (`--password x`, `-u user:pass`, `mysql -p...`,
  `Bearer ...`, URLs with credentials, private key blocks, GitHub/Anthropic/OpenAI/Slack/Google/AWS key formats).
  Every value in a `.env` file is hidden, and files such as `credentials.json`, `id_rsa`, `*.pem`, `*.key`,
  `.npmrc` or `~/.kube/config` are never recorded. Commands that print secrets (`env`, `printenv`) are skipped,
  and only the last line of a command's output is kept.
- Terminal control sequences are stripped from everything Kalfa Yolu prints, so stored text can't rewrite
  your screen or write to your clipboard.
- Input sizes are capped (code 200 KB, pasted text 1 MB, labs 100 KB, MCP messages 2 MB), and every pattern
  that scans untrusted text runs in linear time.
- `~/.kalfayolu` is kept private to your user (`0700`).

No filter is perfect. Check what was recorded (`kalfayolu setup <id> --steps`) before you share anything, and
don't capture code you wouldn't run yourself. Kalfa Yolu has no third-party runtime dependencies.

Found a way around any of this? Please report it privately: see [SECURITY.md](SECURITY.md).

## Setups: learning what the AI set up for you

When an agent installs or configures something you don't know, Kalfa Yolu records it and helps you learn it.

1. **Learn.** `kalfayolu setup <id>` goes through the steps. For each one you first write what you think it does,
   then you see the reason and a common mistake. Guessing first makes the answer stick better than just reading.
2. **Review.** From the next day on, the same setup comes back with a few questions: fill in a blanked part of a
   command or config line, put steps in order, choose why a step was needed. Answers are compared with what was
   recorded; nothing is generated at practice time. Reviews follow the same 1, 3, 7, 16, 35, 90-day schedule.

The reasons come from the agent: through MCP it records the steps with `kalfayolu_capture_setup`, with a short
why for each, after you agree. A setup recorded only by the hook has no reasons; you still get the walkthrough,
fill-in-the-blank and ordering questions, and it tells you to look up what you can't explain.

Passwords, tokens and keys are masked, and credential files are never recorded (see [Security](#security)).

## Incident labs

Collect evidence, write your own theory, then choose the root cause and the first action. Three fictional
scenarios are included:

- `clickhouse-stuck-mutation`: updates are not being applied
- `kafka-rebalance-loop`: lag grows while consumers look healthy
- `trino-small-files`: the same query gets slower every week

To write your own, copy a file from `kalfayolu/labs/en/` to `~/.kalfayolu/labs/` and change its `id`.

## What the agent can do

Through MCP the agent can store code, record a setup with your agreement, start an exercise, read your summary and, with your approval, turn a real
incident into a lab. The MCP tools never return a solution. Not reading the exercise files is only an
instruction to the agent, not a technical barrier, so don't open an agent in the exercise folder.

Passwords, tokens, emails and IP addresses are masked in labs added this way. The filter is basic: read the
file before you share it.

## Does it work?

That is not proven yet, so the tool lets you check. About 20% of functions go to a control group that you never
practice. After 21 days, `kalfayolu next --probe` draws from both groups and `kalfayolu report` compares them.
If practiced functions don't do better, the tool isn't helping you. Don't draw conclusions from small numbers.

## Limitations

- Setup questions are only as good as what was recorded: without the agent's reasons there are no "why"
  questions, and a blank may have another correct answer that isn't accepted.
- Code exercises support Python only, and only top-level functions (not methods or async functions).
- A function needs inputs that can be built from literals: numbers, strings, lists, dicts, sets, tuples and
  `None`. Functions that take your own classes need examples, or they can't be graded.
- Code exercises only use functions built on the standard library's pure modules; code that needs third-party
  packages (`numpy`, `requests`...) or touches files or the network is not run.
- Injected bugs are small: boundaries, boolean logic, arithmetic, guards and loops. They don't cover design mistakes.
- Generated inputs are not a full test suite: a solution that differs only on inputs nobody tried can pass.

## Related work

- [How AI Impacts Skill Formation](https://arxiv.org/abs/2601.20245) (Shen & Tamkin, 2026)
- [learning-opportunities](https://github.com/DrCatHicks/learning-opportunities)
- [teachback](https://github.com/pedroven/teachback)

## Development

```bash
pip install -e . pytest mcp
python -m pytest
```

CI also runs the linter and the type checker; run them before you push:

```bash
pip install ruff==0.17.8 mypy==2.5.0
ruff check .
mypy
```

## License

[MIT](LICENSE)
