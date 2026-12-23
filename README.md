# Kalfa Yolu

**Short, AI-free practice generated from the code your agents wrote, graded by your own tests.**

> **İsim nereden geliyor?** Zanaatta *kalfa*, çıraklığı geride bırakmış ama henüz usta olmamış kişidir;
> işi izleyerek değil, kendi eliyle yaparak öğrenir. *Kalfa Yolu*, çıraklıktan ustalığa giden bu yolun adı.
> Buradaki kalfa yazılım değil, sensin: agent işi yapar, sen de elini sıcak tutarsın.

Coding agents get the work done, but the person watching gets less practice. Kalfa Yolu takes functions
your agents recently committed, breaks them in small ways, and asks you to fix them by hand.

```
git history → agent commits → functions → inject a bug / remove the body
            → do the tests catch it? → you solve it → tests run on a clean copy → review schedule
```

- **No LLM needed.** Code exercises are generated from the syntax tree and graded by your test suite.
- **Local.** No network calls. Everything is stored in `~/.kalfayolu`.
- **No runtime dependencies.** Python 3.10+ and git.
- **Your repository is never modified.** You work in a copy.

Output is in English by default. For Turkish output and labs: `export KALFAYOLU_LANG=tr`

## Install

```bash
git clone https://github.com/osmanuygar/kalfayolu
pipx install ./kalfayolu
kalfayolu init ~/my-project
```

`init` registers the repository and scans the last 90 days. Agent commits are recognized by their trailers
(for example `Co-Authored-By: Claude`). If you don't use trailers, scan everything:

```bash
kalfayolu scan --all
```

A `.venv` or `venv` in the project is used automatically. Otherwise, pass a test command with absolute paths:

```bash
kalfayolu init ~/my-project --test-cmd "/path/to/python -m pytest -q -x"
```

> `next` and `check` run the project's test suite on your machine. Only add repositories you trust.

## Usage

| Command | What it does |
|---|---|
| `kalfayolu next` | Prepare the next exercise |
| `kalfayolu next --kind fix` | Find and fix an injected bug |
| `kalfayolu next --kind write` | Rewrite a function body from scratch |
| `kalfayolu next --hard` | Don't reveal where the bug is |
| `kalfayolu check` | Test your solution on a clean copy |
| `kalfayolu hint` | Get a gradual hint (the result counts as assisted) |
| `kalfayolu giveup` | Show the solution and ask again tomorrow |
| `kalfayolu lab [id]` | Practice incident analysis |
| `kalfayolu report` | Skill map, confidence gap and functions your tests don't protect |

Functions come back after 1, 3, 7, 16, 35 and 90 days, with a different kind of bug when one is available.

## Incident labs

Collect evidence, write your own theory, then choose the root cause and the first action. Three fictional
scenarios are included:

- `clickhouse-stuck-mutation`: updates are not being applied
- `kafka-rebalance-loop`: lag grows while consumers look healthy
- `trino-small-files`: the same query gets slower every week

To write your own, copy a file from `kalfayolu/labs/en/` to `~/.kalfayolu/labs/` and change its `id`.

## Connect an agent (optional)

Kalfa Yolu includes an MCP server:

```bash
claude mcp add kalfayolu -s user -- kalfayolu mcp
```

The agent can start an exercise, read your summary and, with your approval, turn a real incident into a lab.
The MCP tools never return a solution. Not reading the exercise files is only an instruction to the agent, not
a technical barrier, so don't open an agent in the exercise folder.

Passwords, tokens, emails and IP addresses are masked in labs added this way. The filter is basic: read the
file before you share it.

## Does it work?

That is not proven yet, so the tool lets you check. About 20% of functions go to a control group that you never
practice. After 21 days, `kalfayolu next --probe` draws from both groups and `kalfayolu report` compares them.
If practiced functions don't do better, the tool isn't helping you. Don't draw conclusions from small numbers.

## Limitations

- Code exercises support Python only, and only committed code.
- Functions without effective tests can't become exercises. The report lists the ones it finds.
- Injected bugs are small: boundaries, boolean logic, arithmetic, guards and loops. They don't cover design mistakes.

## Related work

- [How AI Impacts Skill Formation](https://arxiv.org/abs/2601.20245) (Shen & Tamkin, 2026)
- [learning-opportunities](https://github.com/DrCatHicks/learning-opportunities)
- [teachback](https://github.com/pedroven/teachback)

## Development

```bash
pip install -e . pytest mcp
python -m pytest
```

## License

[MIT](LICENSE)
