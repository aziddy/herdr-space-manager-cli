# How herdr-space-manager works

You close a Herdr space called **API rewrite**. It had a Codex conversation in one pane and a shell in another. An hour later you want it back.

Herdr can't help: it keeps no history of closed spaces, and closing one ends the programs inside it. So this tool writes down what is open **before** you close it, and uses those notes to rebuild the space afterwards.

## The whole idea

```mermaid
---
config:
  theme: base
  flowchart:
    wrappingWidth: 360
    nodeSpacing: 40
    rankSpacing: 38
    subGraphTitleMargin:
      top: 6
      bottom: 10
  themeVariables:
    textColor: "#0f172a"
    lineColor: "#64748b"
    edgeLabelBackground: "#f8fafc"
---
flowchart TB
    accTitle: What happens before, during and after closing a space
    accDescr: While a space is open, the recorder copies its layout, folders and agent sessions from Herdr Core into open.json every 3 minutes. When the space closes, Herdr Core forgets it, and the next check moves the notes into closed.jsonl. Reopening reads closed.jsonl and rebuilds the space in Herdr Core.

    subgraph before["1 · While it is open"]
        direction LR
        live["<b>Herdr Core</b><br/>runs API rewrite:<br/>Codex + a shell"]:::herdr
        rec["<b>Recorder</b><br/>checks every<br/>3 minutes"]:::tool
        open[("<b>open.json</b><br/>splits, folders,<br/>Codex session ID")]:::file
        live -->|read| rec -->|save| open
    end

    subgraph close["2 · You close it"]
        direction LR
        gone["<b>Herdr Core</b><br/>ends both programs<br/>and forgets the space"]:::lost
        notice["<b>Recorder</b><br/>sees it is missing<br/>from the layout"]:::tool
        closed[("<b>closed.jsonl</b><br/>the notes, plus<br/>the time it closed")]:::file
        gone -->|next check| notice -->|add an entry| closed
    end

    subgraph after["3 · You reopen it"]
        direction LR
        history[("<b>closed.jsonl</b><br/>the saved notes")]:::file
        pick["<b>herdr-space-manager</b><br/>you pick<br/>API rewrite"]:::tool
        back["<b>Herdr Core</b><br/>same splits, new shells,<br/>Codex resumed"]:::good
        history -->|read| pick -->|rebuild| back
    end

    before ==> close ==> after

    classDef herdr fill:#dbeafe,stroke:#2563eb,color:#172554
    classDef tool fill:#ede9fe,stroke:#7c3aed,color:#2e1065
    classDef file fill:#fef3c7,stroke:#b45309,color:#78350f
    classDef lost fill:#ffe4e6,stroke:#be123c,color:#881337
    classDef good fill:#ccfbf1,stroke:#0f766e,color:#134e4a,stroke-width:2px
    style before fill:#f8fafc,stroke:#94a3b8,color:#0f172a
    style close fill:#f8fafc,stroke:#94a3b8,color:#0f172a
    style after fill:#f8fafc,stroke:#94a3b8,color:#0f172a
```

In this diagram, blue is Herdr, purple is this tool, yellow is a file it saves, red is what you lose, and green is what you get back.

This has one consequence worth remembering: **nothing closed before the recorder was turned on can be recovered.** A space that opens and closes between two checks is missed too.

The notes can also be up to 3 minutes old when you close something. If you started Codex a minute ago and close the space now, the space comes back but that pane may be a plain shell. Running `herdr-space-manager record once` before you close it takes fresh notes.

## The parts

| Part | What it is |
| --- | --- |
| **Herdr Core** (`hc`) | Herdr's background program. It runs your terminals and keeps each machine's spaces, tabs and splits in one **layout document**, named `herdr-app`. The Herdr window draws what that document says. |
| **Recorder** | A small background copy of this tool. `record install` adds it to macOS as a [LaunchAgent](launchd-and-systemd.md), so it starts at login. |
| **`herdr-space-manager`** | The command you run. It shows the picker, reopens entries, and also does one check of its own each time. |
| **`open.json`** | The latest notes about everything open now. |
| **`closed.jsonl`** | The history: the newest 1,000 closes. |

Both files are in `~/.local/state/herdr-space-manager`. Only your macOS account can read them, and they include full agent command lines.

## What a check reads

A check asks the Core on this Mac for two things: the layout document of each connected machine, and the list of running terminals. Core already has an SSH connection to your other machines, so one recorder covers them all.

For each pane it saves the current folder. If an agent is running, it also saves the options it was started with and its **session ID**, which is what `codex resume` and `claude --resume` need. Core doesn't know that ID, so the tool runs a short Python script on the agent's machine to find it:

| Agent | Where the ID comes from |
| --- | --- |
| Claude Code | The file it keeps for each running process, `~/.claude/sessions/<process ID>.json` |
| Codex with `--no-daemon` | The conversation lock that its process holds in `~/.codex/thread-writer-locks` |
| Codex without it | The terminal title, matched against Codex's list of conversations. A shared Codex service holds the lock, so the process can't tell us |

A title match is a best guess and shows as `AI?` in the list. If two conversations in that folder have the same title, the tool doesn't guess. A Codex process that holds several locks also gets `AI?`: the tool picks the one matching the title, or else the most recently used.

The script runs when an agent is new or has finished another turn, not on every check. Missing and guessed IDs are tried again on the next check.

## How it decides something closed

A space missing from the notes isn't proof that you closed it. The machine might be offline, or you might have moved its panes. Each check goes through these questions for every machine:

```mermaid
---
config:
  theme: base
  flowchart:
    wrappingWidth: 360
    nodeSpacing: 34
    rankSpacing: 40
  themeVariables:
    textColor: "#0f172a"
    lineColor: "#64748b"
    edgeLabelBackground: "#f8fafc"
---
flowchart TB
    accTitle: How a check decides whether a space or tab was closed
    accDescr: If the layout cannot be read, nothing is recorded. If the space or tab is still there, the notes are updated. If it is missing but its panes are in another tab, they were moved. Only if the panes are gone as well is it recorded as closed.

    q1{"Could we read this<br/>machine's layout?"}:::ask
    q2{"Is the space or tab<br/>still in it?"}:::ask
    q3{"Are its panes now in<br/>another tab or space?"}:::ask
    offline["<b>Offline or unreadable</b><br/>Keep the old notes,<br/>record nothing"]:::wait
    still["<b>Still open</b><br/>Update the notes"]:::fine
    moved["<b>Moved</b><br/>Record nothing"]:::fine
    closed["<b>Closed</b><br/>Add it to the history"]:::closed

    q1 -->|No| offline
    q1 -->|Yes| q2
    q2 -->|Yes| still
    q2 -->|No| q3
    q3 -->|Yes| moved
    q3 -->|No| closed

    classDef ask fill:#ede9fe,stroke:#7c3aed,color:#2e1065
    classDef wait fill:#fef3c7,stroke:#b45309,color:#78350f
    classDef fine fill:#dbeafe,stroke:#2563eb,color:#172554
    classDef closed fill:#ffe4e6,stroke:#be123c,color:#881337,stroke-width:2px
```

If only some panes moved, the entry keeps just the ones that went away.

When a machine comes back online, or the recorder starts again after being off, the next check compares against the old notes. Closes from the gap are still found, but the exact time is unknown, so the list shows `~` before it.

## What reopening rebuilds

The old programs are gone, so reopening can't bring back the same terminals. It starts new ones and puts them where the old ones were.

```mermaid
---
config:
  theme: base
  flowchart:
    wrappingWidth: 360
    nodeSpacing: 26
    rankSpacing: 44
    subGraphTitleMargin:
      top: 6
      bottom: 10
  themeVariables:
    textColor: "#0f172a"
    lineColor: "#64748b"
    edgeLabelBackground: "#f8fafc"
---
flowchart LR
    accTitle: Which parts of a space are reused and which are new
    accDescr: The saved space, its tab and its pane sizes come back unchanged. Terminals t82 and t88 have ended, so new terminals t101 and t102 take their places, one with the Codex conversation resumed and one as an empty shell.

    subgraph saved["Saved in closed.jsonl"]
        direction TB
        s1["Space · API rewrite"]:::kept --> t1["Tab · main"]:::kept
        t1 --> p1["Pane · ¾ width"]:::kept --> x1["Terminal t82<br/>Codex, ended"]:::lost
        t1 --> p2["Pane · ¼ width"]:::kept --> x2["Terminal t88<br/>shell, ended"]:::lost
    end

    subgraph now["Back in Herdr"]
        direction TB
        s2["Space · API rewrite"]:::kept --> t2["Tab · main"]:::kept
        t2 --> p3["Pane · ¾ width"]:::kept --> x3["Terminal t101<br/>Codex, same conversation"]:::fresh
        t2 --> p4["Pane · ¼ width"]:::kept --> x4["Terminal t102<br/>empty shell, same folder"]:::fresh
    end

    saved ==>|reopen| now

    classDef kept fill:#dbeafe,stroke:#2563eb,color:#172554
    classDef lost fill:#ffe4e6,stroke:#be123c,color:#881337,stroke-dasharray:5 4
    classDef fresh fill:#ccfbf1,stroke:#0f766e,color:#134e4a,stroke-width:2px
    style saved fill:#f8fafc,stroke:#94a3b8,color:#0f172a
    style now fill:#f8fafc,stroke:#94a3b8,color:#0f172a
```

Blue parts come back as they were. Red terminals ended with the close, and green ones replace them. Scrollback, unsent drafts and programs such as dev servers don't come back.

## Reopening, step by step

Your Herdr window or another program can change a machine's layout at any moment. The tool must add the space without undoing anyone else's change, so it asks Core to save **only if the layout is still the version it just read**.

```mermaid
---
config:
  theme: base
  themeVariables:
    textColor: "#0f172a"
    lineColor: "#64748b"
    actorBkg: "#f1f5f9"
    actorBorder: "#475569"
    actorTextColor: "#0f172a"
    actorLineColor: "#94a3b8"
    signalColor: "#475569"
    signalTextColor: "#0f172a"
    labelBoxBkgColor: "#fef3c7"
    labelBoxBorderColor: "#b45309"
    labelTextColor: "#78350f"
    loopTextColor: "#0f172a"
    noteBkgColor: "#ffffff"
    noteBorderColor: "#94a3b8"
    noteTextColor: "#0f172a"
---
sequenceDiagram
    accTitle: The steps of reopening a space
    accDescr: The tool starts new shells, reads the layout, backs it up and asks Core to save the new version. If someone else changed the layout first, Core refuses and the tool tries again from the newer layout. Then it shows the space and types each agent's resume command.

    participant you as You
    participant tool as herdr-space-manager
    participant core as Herdr Core
    participant win as Herdr window

    rect rgb(219, 234, 254)
        Note over you,core: 1 · Start new terminals
        you->>tool: Reopen API rewrite
        tool->>core: Start a shell in each saved folder
        core-->>tool: New terminals t101 and t102
    end

    rect rgb(254, 243, 199)
        Note over tool,core: 2 · Put the layout back (up to 3 tries)
        tool->>core: Read the layout
        core-->>tool: Version 548
        tool->>tool: Back it up, add API rewrite
        tool->>core: Save, if it is still version 548
        alt Nobody else changed it
            core-->>tool: Saved as version 549
        else Someone changed it first
            core-->>tool: Refused, so read it again
        end
    end

    rect rgb(204, 251, 241)
        Note over you,win: 3 · Show it and resume the agents
        core-->>win: The layout changed, so draw it
        tool->>win: Switch to API rewrite
        tool->>core: Type "codex … resume" into t101
        core-->>tool: Codex is running
        tool-->>you: What happened in each pane
    end
```

If the layout can't be saved, the tool ends the shells it just started and leaves the layout alone. It also refuses to write when the document's structure looks unfamiliar, because Herdr doesn't publish that format and could change it.

The resume command is typed into a normal shell. When you quit the agent, or if it fails to start, the shell is still there.

## When an agent is resumed

An agent may come back with options such as `--yolo`, which lets it act without asking. Two copies of one conversation could also overwrite each other. So the tool checks before it types anything:

```mermaid
---
config:
  theme: base
  flowchart:
    wrappingWidth: 360
    nodeSpacing: 34
    rankSpacing: 38
  themeVariables:
    textColor: "#0f172a"
    lineColor: "#64748b"
    edgeLabelBackground: "#f8fafc"
---
flowchart TB
    accTitle: Whether a saved agent is resumed
    accDescr: The agent is resumed only if its session ID is known, its original folder still exists and its conversation is not already open somewhere. Otherwise the pane opens as a plain shell with the reason.

    a{"Do we know its<br/>session ID?"}:::ask
    b{"Does its folder<br/>still exist?"}:::ask
    c{"Is the conversation<br/>open somewhere else?"}:::ask
    go["<b>Resume it</b><br/>with its original options"]:::good
    shell["<b>Open a plain shell</b><br/>and tell you why"]:::plain

    a -->|Yes| b -->|Yes| c -->|No| go
    a -->|No| shell
    b -->|No| shell
    c -->|"Yes, or can't tell"| shell

    classDef ask fill:#ede9fe,stroke:#7c3aed,color:#2e1065
    classDef good fill:#ccfbf1,stroke:#0f766e,color:#134e4a,stroke-width:2px
    classDef plain fill:#fef3c7,stroke:#b45309,color:#78350f,stroke-width:2px
    linkStyle 0,1,2 stroke:#0d9488,stroke-width:2px
    linkStyle 3,4,5 stroke:#b45309,stroke-width:2px
```

Options are restored, but your original prompt is not, because it would run a second time. For example:

| | Command |
| --- | --- |
| You ran | `codex --yolo --no-daemon "fix the login bug"` |
| Typed on reopen | `codex --yolo --no-daemon resume 01a2b417-…` |

`herdr-space-manager show <n>` prints the exact commands before you reopen anything. `reopen <n> --plain` skips agents and gives you shells only.

## Where this is in the code

Everything is in the [`herdr-space-manager`](../herdr-space-manager) file.

| Job | Functions |
| --- | --- |
| One check | `sync_once`, `look` |
| Finding session IDs | `find_sessions`, and `PROBE`, the script that runs on each machine |
| Deciding what closed | `closes`, `without` |
| Reopening | `reopen`, `start_shells`, `write_layout`, `place` |
| Resuming agents | `resume_plan`, `saved_flags`, `resume_agent` |
| Refusing unfamiliar layouts | `check_layout` |

For commands and installation, see the [README](../README.md).
