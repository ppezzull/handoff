# handoff

A Claude Code skill to start a long session over without losing the thread:
save where you are to a file in `/tmp`, let the session clear itself, and
resume from that file automatically.

## Why

Long sessions get slow and expensive. `/clear` fixes that, but it drops the
conversation: what was asked, what was decided, what was in progress. Doing the
handoff by hand means typing the same three things every time. With this skill
you ask once and the rest happens by itself.

## How it works

1. You write `use the handoff` (or ask to save the current state to `/tmp`).
   Claude writes `/tmp/<folder>-handoff-<date>.md`: goal, state, pending tasks,
   next steps, key files and commands, decisions and constraints.
2. When its reply ends, the session runs `/clear` by itself and sends
   `continue from <file>`.
3. The new session loads the file and goes on from its next steps.

Nothing happens unless you ask. Background subagents keep running across the
`/clear` and report back to the new session.

## Install

```bash
npx skills add ppezzull/handoff
```

The skill alone is enough to write and read the file. The automatic `/clear`
and resume need three hooks, so install them once:

```bash
bash ~/.agents/skills/handoff/install.sh
```

The installer is idempotent and edits `~/.claude/settings.json` (a backup is
left beside it as `settings.json.bak-handoff`). Sessions that are already open
need a restart to load the hooks.

### Other ways to get the files

Copy the skill into your project:

```bash
cp -r .claude/skills/ your-project/.claude/skills/
```

Or add it as a git submodule:

```bash
git submodule add https://github.com/ppezzull/handoff.git .claude/skills/handoff
```

## Use

| You say | What happens |
|---|---|
| `use the handoff` | File written, then clear and resume |
| `save the current state to /tmp, do not clear` | A `<folder>-status-<date>.md` file, nothing else |
| `continue from /tmp/<file>` | Claude reads that file and continues |

## What's included

| File | Purpose |
|---|---|
| `skills/handoff/SKILL.md` | Agent-facing instructions: file name, what goes in it, how to resume |
| `skills/handoff/handoff.py` | The hooks: proposes, triggers the clear, loads the file after it |
| `skills/handoff/install.sh` | Adds the hooks to `~/.claude/settings.json` |

The three hooks:

| Hook | What it does |
|---|---|
| `UserPromptSubmit` | Above the size threshold, asks Claude to propose a handoff (off by default) |
| `Stop` | If a handoff file was written during the turn, waits for the turn to really end, then sends `/clear` and `continue from <file>` to the session's tmux pane |
| `SessionStart` (matcher `clear`) | Loads the latest handoff file of the folder into the new session |

## Configure

| Variable | Default | What it changes |
|---|---|---|
| `HANDOFF_MB` | `15000` | Transcript size, in MB, from which Claude proposes a handoff on its own. The default means never: you ask |
| `HANDOFF_STEP_MB` | `5` | How many MB between one proposal and the next, if you said no |
| `HANDOFF_TTL_HOURS` | `24` | How long a file is still loaded after a `/clear` |

## Limits

- The automatic clear and resume work **inside tmux** only: they are keys sent
  to the session's pane. Outside tmux the file is still saved and you do the
  rest by hand. To see which pane would be touched:
  `python3 <skill dir>/handoff.py --find-tui`
- If the session is still busy after its reply (queued messages), it is not
  interrupted: do it by hand, or write the file again to retry.
- The file is tied to the folder by name, not by path: two folders with the
  same name see each other's files.
- `/tmp` is wiped on reboot: the handoff is meant to cross a `/clear`, it is
  not a backup.

## Requirements

- Claude Code with hooks and skills
- tmux, for the automatic clear and resume
- Python 3

## License

MIT
