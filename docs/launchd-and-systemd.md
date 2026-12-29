# How the recorder keeps running: launchd, and how Linux does it

You restart your Mac and log in. The `herdr-space-manager` recorder is already running, though you never opened it. What started it?

**`launchd` did.** It is the macOS program that starts and looks after background programs. Most Linux systems use `systemd` for the same job.

## From power on to the recorder

`launchd` is the first program macOS runs, so it has process ID 1. It starts background programs in two rounds: some while the Mac boots, and more when someone logs in.

```mermaid
---
config:
  theme: base
  flowchart:
    wrappingWidth: 360
    nodeSpacing: 34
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
    accTitle: When launchd starts background programs
    accDescr: At power on, macOS starts launchd, which starts LaunchDaemons before anyone logs in. After you log in, launchd starts your LaunchAgents. The recorder is one of them.

    subgraph boot["1 · The Mac starts, nobody is logged in"]
        direction LR
        power(["Power on"]):::you
        first["<b>launchd</b><br/>first program,<br/>process ID 1"]:::manager
        daemons["<b>LaunchDaemons</b><br/>work for the whole Mac,<br/>usually as root"]:::system
        power --> first -->|starts| daemons
    end

    subgraph login["2 · You log in"]
        direction LR
        you(["You log in"]):::you
        second["<b>launchd</b><br/>the same<br/>program"]:::manager
        agents["<b>LaunchAgents</b><br/>work for you, as you,<br/>including the recorder"]:::mine
        you --> second -->|starts| agents
    end

    boot ==> login

    classDef you fill:#f1f5f9,stroke:#475569,color:#0f172a
    classDef manager fill:#dbeafe,stroke:#2563eb,color:#172554
    classDef system fill:#fef3c7,stroke:#b45309,color:#78350f
    classDef mine fill:#ccfbf1,stroke:#0f766e,color:#134e4a,stroke-width:2px
    style boot fill:#f8fafc,stroke:#94a3b8,color:#0f172a
    style login fill:#f8fafc,stroke:#94a3b8,color:#0f172a
```

In every diagram here, blue is the manager, yellow belongs to the whole computer, and green belongs to you.

## LaunchAgent or LaunchDaemon?

Both are background programs run by `launchd`. The difference is who they work for.

| | LaunchAgent | LaunchDaemon |
| --- | --- | --- |
| **Starts** | When you log in | When the Mac boots |
| **Stops** | When you log out | When the Mac shuts down |
| **Runs as** | You | `root`, unless its settings name another user |
| **Settings file goes in** | `~/Library/LaunchAgents` for you, `/Library/LaunchAgents` for every user | `/Library/LaunchDaemons` |
| **Needs an administrator to install** | Not in your own folder | Yes |
| **Good for** | Things that use your files and apps | Things needed with nobody logged in, such as a VPN or database |

Apple's own are in the matching folders under `/System/Library`.

**The recorder is a LaunchAgent** because everything it uses is yours: your Herdr, your Claude and Codex sessions, and a history file in your home folder. A LaunchDaemon would normally run as `root`, which is far more access than it needs.

## What `record install` sets up

`launchd` learns about a program from a **plist**, a small settings file. `herdr-space-manager record install` writes one, and also makes a copy of the script for `launchd` to run:

```mermaid
---
config:
  theme: base
  flowchart:
    wrappingWidth: 360
    nodeSpacing: 34
    rankSpacing: 46
  themeVariables:
    textColor: "#0f172a"
    lineColor: "#64748b"
    edgeLabelBackground: "#f8fafc"
---
flowchart TB
    accTitle: The files record install creates and how launchd uses them
    accDescr: record install copies the script out of the repo and writes a plist. launchd reads the plist and starts the recorder from the copied script. The recorder saves history and errors in its state folder.

    repo["<b>herdr-space-manager</b><br/>the script, in the repo"]:::source
    copy[("<b>recorder.py</b><br/>a copy of the script")]:::file
    plist[("<b>…recorder.plist</b><br/>what to run, and when")]:::file
    launchd["<b>launchd</b>"]:::manager
    running["<b>The recorder</b><br/>checks every 3 minutes"]:::mine
    state[("<b>History and errors</b><br/>~/.local/state/<br/>herdr-space-manager")]:::file

    repo -->|"record install copies it"| copy
    repo -->|"record install writes it"| plist
    plist -->|"is read by"| launchd
    launchd -->|"starts and restarts"| running
    copy -->|"is the code for"| running
    running -->|"saves"| state

    classDef source fill:#ede9fe,stroke:#7c3aed,color:#2e1065
    classDef file fill:#f1f5f9,stroke:#475569,color:#0f172a
    classDef manager fill:#dbeafe,stroke:#2563eb,color:#172554
    classDef mine fill:#ccfbf1,stroke:#0f766e,color:#134e4a,stroke-width:2px
```

| File | Full path |
| --- | --- |
| The plist | `~/Library/LaunchAgents/com.aziddy.herdr-space-manager.recorder.plist` |
| The copy | `~/Library/Application Support/herdr-space-manager/recorder.py` |

**Why a copy?** macOS protects folders such as Documents, and can stop a background program from reading a script there. The copy is outside those folders. It also means that editing the script in the repo doesn't change the running recorder until you run `record install` again.

These are the settings in the plist that matter:

| Setting | Value | What it does |
| --- | --- | --- |
| `Label` | `com.aziddy.herdr-space-manager.recorder` | The name `launchd` knows it by |
| `ProgramArguments` | `/usr/bin/python3 …/recorder.py record run` | The command to run |
| `RunAtLoad` | `true` | Start as soon as `launchd` loads this file, which happens at login |
| `KeepAlive` | `true` | Start it again whenever it exits, for any reason |
| `ThrottleInterval` | `10` | Wait at least 10 seconds between starts |
| `ProcessType` | `Background` | Let macOS give it less CPU and disk time than the apps you're using |
| `StandardErrorPath` | `…/recorder.log` | Where to write its errors |

The 3 minutes between checks isn't in this list. `launchd` only keeps the recorder running, and the recorder does its own waiting.

## Stopping it

`KeepAlive` has a side effect: if you quit the recorder in Activity Monitor or with `kill`, `launchd` starts it again.

```mermaid
---
config:
  theme: base
  flowchart:
    wrappingWidth: 360
    nodeSpacing: 60
    rankSpacing: 58
  themeVariables:
    textColor: "#0f172a"
    lineColor: "#64748b"
    edgeLabelBackground: "#f8fafc"
---
flowchart TB
    accTitle: What stops the recorder, and what brings it back
    accDescr: If the recorder crashes or is killed, launchd starts it again after a short wait. If you log out it stops until you log in again. Only record uninstall removes it.

    running["<b>Running</b>"]:::mine
    waiting["<b>Restarting</b><br/>at least 10 seconds<br/>between starts"]:::wait
    out["<b>Stopped for now</b><br/>its files are still there"]:::wait
    removed["<b>Removed</b><br/>its files are deleted,<br/>your history is kept"]:::gone

    running -->|"crashes or is killed"| waiting
    waiting -->|"launchd starts it"| running
    running -->|"you log out"| out
    out -->|"you log in"| running
    running -->|"record uninstall"| removed

    classDef mine fill:#ccfbf1,stroke:#0f766e,color:#134e4a,stroke-width:2px
    classDef wait fill:#f1f5f9,stroke:#475569,color:#0f172a
    classDef gone fill:#ffe4e6,stroke:#be123c,color:#881337,stroke-width:2px
```

So use `herdr-space-manager record uninstall` to turn it off. macOS can also block it: System Settings has a list of background items under Login Items, where the recorder may appear as `python3`.

## The same idea on Linux

On most Linux systems, `systemd` is process ID 1 and does this job. The main difference is how it handles your own programs. On a Mac, one `launchd` runs everything. On Linux, the main `systemd` starts a **second `systemd` for each user**, normally when they log in, and that one runs the user's programs.

```mermaid
---
config:
  theme: base
  flowchart:
    wrappingWidth: 360
    nodeSpacing: 30
    rankSpacing: 46
    subGraphTitleMargin:
      top: 6
      bottom: 10
  themeVariables:
    textColor: "#0f172a"
    lineColor: "#64748b"
    edgeLabelBackground: "#f8fafc"
---
flowchart LR
    accTitle: How macOS and Linux run background programs
    accDescr: On macOS, launchd runs both LaunchDaemons and LaunchAgents directly. On Linux, the main systemd runs system services and starts a separate systemd for each user, which runs that user's services.

    subgraph mac["macOS"]
        direction TB
        launchd["<b>launchd</b><br/>process ID 1"]:::manager
        daemon["<b>LaunchDaemon</b><br/>whole Mac"]:::system
        agent["<b>LaunchAgent</b><br/>yours"]:::mine
        launchd --> daemon
        launchd --> agent
    end

    subgraph linux["Linux"]
        direction TB
        systemd["<b>systemd</b><br/>process ID 1"]:::manager
        service["<b>System service</b><br/>whole computer"]:::system
        manager["<b>systemd --user</b><br/>one for each user"]:::manager
        user["<b>User service</b><br/>yours"]:::mine
        systemd --> service
        systemd --> manager --> user
    end

    mac ~~~ linux

    classDef manager fill:#dbeafe,stroke:#2563eb,color:#172554
    classDef system fill:#fef3c7,stroke:#b45309,color:#78350f
    classDef mine fill:#ccfbf1,stroke:#0f766e,color:#134e4a,stroke-width:2px
    style mac fill:#f8fafc,stroke:#94a3b8,color:#0f172a
    style linux fill:#f8fafc,stroke:#94a3b8,color:#0f172a
```

### Matching terms

| | macOS `launchd` | Linux `systemd` |
| --- | --- | --- |
| **For the whole computer** | LaunchDaemon | System service |
| **For one user** | LaunchAgent | User service |
| **Settings file** | `.plist`, written in XML | `.service` unit, plain text |
| **Your settings folder** | `~/Library/LaunchAgents` | `~/.config/systemd/user` |
| **Whole-computer folder** | `/Library/LaunchDaemons` | `/etc/systemd/system` |
| **Start automatically** | `RunAtLoad` | `WantedBy=`, then `systemctl enable` |
| **Restart when it exits** | `KeepAlive` | `Restart=always` |
| **Wait between restarts** | `ThrottleInterval` | `RestartSec=` |
| **Run on a schedule** | `StartInterval` or `StartCalendarInterval` | A separate `.timer` file |
| **Command** | `launchctl` | `systemctl` |

These are close matches, not exact ones. For example, `ThrottleInterval` counts from the last **start**, while `RestartSec` counts from when the program **stopped**.

### Differences that can surprise you

- **Running without a login:** a LaunchAgent always waits for you to log in. A Linux user service normally does too, but `loginctl enable-linger` makes your services start at boot and keep running after you log out.
- **Programs that keep crashing:** `launchd` slows the restarts down but keeps trying. By default, `systemd` gives up after 5 starts within 10 seconds, and you have to start the service again yourself.
- **Logs:** `systemd` collects each service's output, and `journalctl` shows it. `launchd` writes output only to the files named in the plist.
- **Order:** a `systemd` service can say it must start after another one. `launchd` has no such setting, so a program must cope when something it needs isn't ready. The recorder does this: if Herdr isn't running, it tries again at the next check.

### What the recorder would look like on Linux

This is only a comparison. **`record install` works on macOS only**, and your Linux machines don't need it, because the recorder on your Mac reads them through Herdr.

```ini
# ~/.config/systemd/user/herdr-space-recorder.service
[Unit]
Description=Herdr space recorder

[Service]
# Like ProgramArguments. %h is your home folder.
ExecStart=/usr/bin/python3 %h/.local/share/herdr-space-manager/recorder.py record run
# Like KeepAlive
Restart=always
# Like ThrottleInterval
RestartSec=10

[Install]
# Like RunAtLoad, once you run "systemctl --user enable"
WantedBy=default.target
```

## Commands side by side

For the recorder, use the `herdr-space-manager record` commands. These are the general ones underneath, where `LABEL` and `NAME` stand for the service you mean:

| To | macOS | Linux |
| --- | --- | --- |
| See its state | `launchctl print gui/$(id -u)/LABEL` | `systemctl --user status NAME` |
| Turn it on | `launchctl bootstrap gui/$(id -u) FILE.plist` | `systemctl --user enable --now NAME` |
| Turn it off | `launchctl bootout gui/$(id -u)/LABEL` | `systemctl --user disable --now NAME` |
| Restart it | `launchctl kickstart -k gui/$(id -u)/LABEL` | `systemctl --user restart NAME` |
| Read its output | Open the file named in the plist | `journalctl --user -u NAME` |

`gui/$(id -u)` means "my login session". After `bootout`, a LaunchAgent comes back at your next login if its plist is still in the folder.

On your own computer, `man launchd.plist` and `man systemd.service` list every setting. For what the recorder does once it's running, see [How herdr-space-manager works](how-it-works.md).
