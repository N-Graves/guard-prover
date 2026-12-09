# guard-prover

[![CI](https://github.com/N-Graves/guard-prover/actions/workflows/ci.yml/badge.svg)](https://github.com/N-Graves/guard-prover/actions/workflows/ci.yml)

Proves that a test actually guards the code it claims to. It removes the guard, checks the test fails, puts the file back byte for byte, and checks it again.

A test that passes whether or not the guard exists proves nothing. Doing this by hand has gone wrong in a few ways:

- `git checkout` threw away an uncommitted fix along with the probe;
- a crash such as a `NameError` was counted as "red";
- a stale `__pycache__` made a correctly restored suite look broken;
- a prover that was killed left a guard disabled.

This tool does each step the same way every time.

Plain Python 3.12, standard library only.

## Quick start

Needs Python 3 and nothing else: standard library only, no install step.

```bash
git clone https://github.com/N-Graves/guard-prover.git
cd guard-prover
python3 guard_prover.py --help
```

Copy `guard_prover.py` anywhere on your PATH if you want to run it from other folders.

## Use

```
python3 guard_prover.py run probes.json [--json]
```

Exit code 0 means every probe is `RED`. Exit 1 means at least one probe isn't. Exit 3 means a file could not be restored; the tool stops at once and prints where the backup is.

## Probe file

```json
{"probes": [{
  "name": "clamp guards negatives",
  "file": "src/mod.py",
  "anchor": "    if x < 0:\n        return 0\n",
  "replacement": "",
  "test_cmd": ["./.venv/bin/pytest", "-q", "tests/test_mod.py"],
  "cwd": ".",
  "expect_failing_tests": ["test_clamp_negative"],
  "timeout_s": 300
}]}
```

- Each probe needs either `replacement` (exact text) or `action`: `delete-line`, `comment-out`, `force-true` or `force-false`. For the actions, `anchor` identifies the line or the condition to change.
- `cwd` and a relative `file` are resolved against the probe file's own folder.
- `env` (optional) adds environment variables for the test run.
- `runner` (optional) is `pytest`, `vitest`, `node` or `exit-code`. If it's left out, the tool works it out from `test_cmd`.

## What it does for each probe

1. Runs the tests unchanged. If they fail, the result is `BASELINE BROKEN` and the probe is skipped.
2. Requires the anchor to occur exactly once. Otherwise the result is `ANCHOR N MATCHES` and the file is left untouched.
3. Saves the file's exact bytes, mode and mtime, in memory and in a `<file>.guard-prover-backup-<pid>` file next to it. Then it applies the change.
4. Runs the tests with `PYTHONDONTWRITEBYTECODE=1`, clears the file's `__pycache__` entries before and after, and applies a per-run timeout. Results are read from a JUnit report: pytest `--junitxml`, vitest `--reporter=junit`, or `node --test --test-reporter=junit`. ANSI codes are stripped.
5. Classifies the result:

| Result | Meaning |
|---|---|
| `RED` | Tests failed because of test failures, including the expected ones if you named them. |
| `GREEN - DECORATIVE` | Tests passed, so the test doesn't guard this line. |
| `CRASHED` | No report was produced, there was a collection/import/`NameError`/`SyntaxError`/`ReferenceError`, or the failures aren't the expected ones. A crash is not red. |
| `TIMED OUT` | The run hit its timeout. |

6. Restores the saved bytes in a `finally`. It does the same on SIGINT and SIGTERM, and kills the running tests too. Then it re-hashes the file. If the hash doesn't match the original, it stops everything and names the backup.

It never calls `git checkout`, `git restore` or `git stash`.

## Its own tests

```
bash scripts/setup-dev.sh   # .venv with pytest, vitest for its fixture
bash scripts/test.sh        # 13 tests: pytest, vitest and node:test fixtures
python3 guard_prover.py run selftest/probes.json   # guard-prover proving its own guards
```

The fixtures cover a real guard (`RED`), a decorative test, a `NameError` probe (`CRASHED`), an anchor that matches more than once (refused, file untouched), a SIGTERM partway through a run (file restored), and a deliberately corrupted restore (caught).

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md) for how to report a problem or send a change, and [SECURITY.md](SECURITY.md) for reporting a vulnerability privately. Changes are listed in [CHANGELOG.md](CHANGELOG.md).
