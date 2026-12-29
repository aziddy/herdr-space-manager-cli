# AGENTS.md

These instructions apply to the entire repository.

## Overview

`herdr-space-manager` is a single-file Python CLI for macOS that records closed Herdr spaces and tabs and reopens them. It targets Herdr.app and `herdr-core` (`hc`), **not** the `herdr` TUI. It uses only the standard library and must run on the system `/usr/bin/python3` (3.9).

- `herdr-space-manager`: executable and all application logic
- `tests/test_herdr_space_manager.py`: checks with a fake Core socket and a temporary HOME
- `README.md`: user-facing behavior and limits. Update it with any change in behavior

Do not add a package manager, dependency or build step unless asked.

## Conventions

- Four-space indentation, compact functions, plain dictionaries between steps.
- Talk to Core over its socket (`Core`), never through `hc`: any `hc` command starts a stopped Core.
- `PROBE` runs as `python3 -c` on every machine, Linux included. It must stay self-contained.
- Pass subprocess arguments as lists. Text typed into a terminal must go through `shlex.quote`.
- Saved files, layouts and terminal facts are untrusted and may change shape. Skip a bad record; don't fail the list.
- Don't print session files, prompts or event payloads.

## Invariants

- A failed read, offline machine or unfamiliar layout is never a close. A pane that still has a place in the layout was moved, not closed.
- Closes are written before the state they were compared with, so a crash can repeat work but not lose it.
- `check_layout` guards every read and write of the `herdr-app` document. Every write uses the version just read, starts from the current layout, and is backed up first.
- After a failed write, end only shells this run started, and only once the layout is known not to contain them.
- An agent is resumed only in its original folder, and only if its session is not in use. If that can't be checked, leave a shell.
- Original agent options are restored, permission-skipping ones included. That is the owner's decision. Bare words are never restored: a prompt would run again.
- `--help` and usage errors touch neither Core nor the state folder.
- Nothing installs the recorder except `record install`.

## Validation

```sh
/usr/bin/python3 -m unittest discover -s tests -v
git diff --check
```

For recorder or reopen changes, also test live with a **scratch space** that you create and close yourself, on this Mac and on a connected Linux machine. Use `reopen --no-focus` so the person's window doesn't move, and never close or edit their spaces.
