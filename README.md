# herdr-space-manager

List the [Herdr](https://herdr.dev) spaces and tabs you've closed, on every machine, and reopen them with their splits, folders and AI sessions.

This is for the Herdr desktop app and its `herdr-core` (`hc`), not the older `herdr` terminal multiplexer. It is the Herdr counterpart of [cmux-ws-manager](https://github.com/aziddy/cmux-workspace-manager-CLI).

```
  Closed spaces and tabs                                                                      3
────────────────────────────────────────────────────────────────────────────────────────────────
▸   1  Dec 26 15:48   API rewrite                         ~/code/api-server
                                                          this Mac  2 tabs  2T  2AI
    2  Dec 26 15:44   docs-site › deploy                  ~/code/docs-site
                                                          mac-mini  tab  1T  1AI
    3  ~Dec 26 09:10  scraper                             ~/code/scraper
                                                          ubuntu-pc  1 tab  1T  1AI?
 ↑↓ move  ⏎ reopen  d delete  / search  r refresh  ? keys  q quit
```

## Turn on the recorder first

Herdr keeps no history of closed spaces, and closing one ends its programs. This tool can only list what it saw open beforehand, so **history starts when you run**:

```sh
herdr-space-manager record install
```

This adds a LaunchAgent that checks every 3 minutes and starts at login. It covers this Mac and every machine connected in Herdr (`hc machine ls`), except temporary ones. It never starts Herdr Core, and does nothing while Core is stopped.

| Command | What it does |
| --- | --- |
| `record status` | Whether it is running, and what it knows about each machine |
| `record install` | Turn it on. Run it again after updating this tool |
| `record uninstall` | Turn it off and keep the history |
| `record once` | Check now |

Every other command also checks once, so the list is current even with the recorder off.

A close is rebuilt from the last check before it, so up to 3 minutes of changes can be missing: a tab you just opened, an agent you just started or a folder you just moved to. A space opened and closed between two checks is missed entirely. Run `record once` before closing something you just set up. To check more or less often, change `INTERVAL` near the top of the script and run `record install` again.

## Install

You need macOS, Herdr with Core 0.1.23 or later, and `python3` on each machine whose agents you want back. There is nothing to build:

```sh
ln -s "$PWD/herdr-space-manager" ~/.local/bin/herdr-space-manager
```

## Use

```sh
herdr-space-manager                    # the picker
herdr-space-manager --no-interactive   # a plain list, also used when piped
herdr-space-manager --all              # every recorded close, with IDs
herdr-space-manager show 1             # panes, folders and exact resume commands
herdr-space-manager reopen 1           # bring it back and switch to it
herdr-space-manager reopen 1 --plain   # same layout, but shells only
herdr-space-manager reopen 1 --no-focus
herdr-space-manager delete 1           # forget it and its earlier closes
```

Use an ID such as `c3685` in place of the number when something else might close in between.

In a row, `T` counts terminals that come back as shells, `AI` counts agents that can be resumed, and `view` counts panes such as file previews.

- `AI?` means at least one session is a best guess. `show` says which.
- `~` before a time means the close was noticed after a gap in checking, so it happened some time earlier. Without it, the time can still be up to about 3 minutes late.
- `more agents in c3685` means an earlier close of the same space saved more. Run `reopen c3685` to use that one.

## What comes back

- Tabs, names, split sizes and mod panes, on the machine they came from.
- A shell in each terminal's last folder. If that folder is gone, the shell opens in the space's folder or your home folder.
- Codex and Claude Code conversations, resumed by typing the command into that shell, so the shell is still there when the agent exits.
- A closed tab returns to its place in its space. If the space is closed too, the tab gets a new space.

**Agents get their original options back, including `--yolo` and `--dangerously-skip-permissions`.** Run `show` first to see the exact commands. Prompts, `fork`, `--worktree` and similar options are dropped so that nothing runs again. An option this tool doesn't recognize is left out, and `show` names it.

An agent is **not** resumed when its folder is gone, or when its session is already running somewhere else. You get a shell and the reason instead.

## What doesn't

- Scrollback, unsent drafts and other programs such as dev servers and editors.
- The space's color. Herdr forgets it on close and has no command to set it.
- Panes you closed one at a time before the last one. Only the panes still open at the last check are saved with the space or tab. If an agent had exited but its pane was still open, `show` prints its resume command.
- Some Codex sessions started without `--no-daemon`. Codex's shared service hides which conversation a pane shows, so the tool matches the terminal title and gives up if two conversations share it.

After a Mac restart, spaces stay open but lose their agents. That is a different job: see `herdr-recover-local` in [herdr-gui-configs-az](https://github.com/aziddy/herdr-gui-configs-az).

## How it works

For a walkthrough with diagrams, see [docs/how-it-works.md](docs/how-it-works.md). For how macOS keeps the recorder running, and how that compares with Linux, see [docs/launchd-and-systemd.md](docs/launchd-and-systemd.md).

Each machine's Core keeps its spaces in a document called `herdr-app`. The recorder reads that document and the terminal list, and remembers each pane's folder, agent, options and session. When a space or tab disappears from a document it could read, that becomes a history entry. An offline machine never counts as a close, and neither does a pane moved to another tab.

Session IDs come from Claude's `~/.claude/sessions` and Codex's thread locks, read on the machine where the agent runs.

Reopening starts the shells, then adds the saved layout to the document. Core rejects the write if anyone else changed the layout meanwhile, and the tool tries again from the new one. If it can't save, it ends the shells it started. The previous layout is kept first, in `layout-backups`.

That document is not a published format. If its structure ever looks unfamiliar, the tool refuses to write.

## Files

Everything is in `~/.local/state/herdr-space-manager`, readable only by you: `closed.jsonl` (the newest 1,000 closes), `open.json`, `heartbeat.json`, `recorder.log` and the 20 newest `layout-backups`. These include folder names, conversation titles and full agent command lines, so treat them as private.

## License

[LGPL-3.0-or-later](COPYING.LESSER)
