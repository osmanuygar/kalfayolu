# Changelog

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow
[semantic versioning](https://semver.org/) (before 1.0, a minor version may break things).

## [Unreleased]

### Added
- `kalfayolu install`: connects to Claude Code in one step (adds the hook, registers the MCP server). It merges
  into your settings, backs them up once, refuses to touch invalid JSON, is safe to rerun and has `--dry-run`.
- `kalfayolu uninstall` (with `--purge` to delete data) and `kalfayolu clean` (leftover exercise folders and
  the 0.1 database backup).

### Changed
- CI runs ruff and mypy; the code now passes both. Errors raised while handling another error keep
  their cause (`raise ... from`).

## [0.3.0] - 2027-01-01

### Added
- An operating-system sandbox around AI-written code: `sandbox-exec` on macOS, bubblewrap on Linux. It tests
  itself before first use; `KALFAYOLU_SANDBOX=auto|required|off`; `kalfayolu report` shows which is active (#2).
- CI on Ubuntu (Python 3.10–3.14, with bubblewrap), macOS and Windows (#5).
- A Turkish README (#3), this changelog and a security policy.

### Changed
- **Breaking:** on a system without an OS sandbox (Windows), AI code is not run unless you set
  `KALFAYOLU_SANDBOX=off` (#4).
- `kalfayolu next` warns when no OS sandbox is active (#4).
- The code that runs inside the sandbox now lives in its own file, `kalfayolu/_harness.py`.

### Fixed
- `kalfayolu add a b c` stopped after the first file when that file held only a setup.
- Output no longer crashes on a console that isn't UTF-8, such as a Windows console printing "✔" (#5).
- A missing sandbox in `required` mode marked every function as ungradable, permanently (#4).
- A syntax error in captured code ended the run with no result instead of being reported (#5).

### Security
- Windows: `_winapi` could be reached from captured code. A blanket rule allowed any private module at
  runtime, `_winapi` is loaded at startup, and `importlib.import_module()` raises no audit event.
  `CreateProcess` is refused and dangerous modules can't be imported in any way (#4, #5).
- The static check could be bypassed with `operator.attrgetter`, `typing.get_type_hints` (which evaluates
  text) and module chains such as `shlex.sys.modules` (#4).
- Non-ASCII paths (e.g. "ü") silently turned the macOS sandbox off (#4).
- `/opt/homebrew/var` and `/usr/local/var` were readable inside the macOS sandbox (#4).

## [0.2.0] - 2026-12-23

### Added
- Capture code from any LLM, without git: the MCP tool `kalfayolu_capture`, a Claude Code hook and
  `kalfayolu add` for pasted answers (#1).
- Grading without a test suite: your function is compared with the original on generated inputs (#1).
- Setups: learn installs and configuration an AI did for you, then review them (`kalfayolu setup`) (#1).

### Removed
- **Breaking:** `kalfayolu init` and `kalfayolu scan`. A 0.1 database is kept as `kalfayolu-v1.db` (#1).

### Security
- Captured code could escape a name denylist and read every environment variable; it now runs behind an
  import allowlist, a runtime audit hook, an empty environment and resource limits (#1).
- Secret masking was quadratic (ReDoS) and missed several formats; terminal escape sequences in stored text
  are stripped (#1).

## [0.1.0] - 2026-12-23

First release: exercises from functions in agent-signed git commits, graded by the project's tests.

[Unreleased]: https://github.com/osmanuygar/kalfayolu/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/osmanuygar/kalfayolu/compare/c6531a6...v0.3.0
[0.2.0]: https://github.com/osmanuygar/kalfayolu/compare/aa59491...c6531a6
[0.1.0]: https://github.com/osmanuygar/kalfayolu/commit/aa59491
