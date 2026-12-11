# claude-session-switcher

[![CI](https://github.com/leonardo-bolanos/claude-session-switcher/actions/workflows/ci.yml/badge.svg)](https://github.com/leonardo-bolanos/claude-session-switcher/actions/workflows/ci.yml)
![macOS](https://img.shields.io/badge/macOS-iTerm2-black)
![Python](https://img.shields.io/badge/python-3.7%2B-blue)
![dependencies](https://img.shields.io/badge/dependencies-none-brightgreen)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**One panel for every Claude Code session you have open, and one keystroke to jump to the iTerm2
window that holds it.**

*[Léeme en español](README.es.md)*

Run a dozen Claude Code sessions at once — one per repo, three in the same repo — and you lose
track of which is in which tab, and which one you left half-finished. `ccl` lists them all with
what each was doing, and `Enter` takes you to its window.

![ccl in action](demo.svg)

Every row shows the branch, model, `effort` level, how full its context is and the last prompt you
typed, so you can tell sessions apart without opening them. The table adds the model Haiku thinks
each one should be using. The number on the left is stable: type
it and you jump.

```bash
ccl        # interactive panel
ccl -w     # jump straight to the session that's been waiting on you longest
```

## Why it exists

Claude Code has no built-in way to see all your interactive sessions:

| Alternative | Why it doesn't work |
|---|---|
| `claude agents` (official panel) | Only shows **background** agents. Your terminal sessions aren't there |
| Desktop app, parallel sessions | Real, and good — but it only sees the sessions **it** opened, in its own panes |
| Session managers (cmux, Clave, Claude Squad…) | They own the sessions: you start them inside their terminal, app or worktrees |
| Mobile dashboard | Requested in issue [#35607](https://github.com/anthropics/claude-code/issues/35607), **closed as "not planned"** |

The pattern is the same everywhere: to be seen, a session has to have been started *by* the thing
that shows it. `ccl` goes the other way — it finds the sessions **you** already started, wherever
you started them, and moves your focus to the real iTerm2 window. It doesn't ask you to move
house.

The only source that sees all of them is `claude agents --json`, which has no interface. `ccl` is
that source, with an interface, plus the jump to the right window.

## Requirements

- **macOS** and **iTerm2 or Terminal.app** — the window jump uses AppleScript, and both are
  supported. **tmux is supported** on top of iTerm2 (optional). Sessions in any other terminal
  (VS Code, Ghostty, Warp…) are still listed with everything, but marked ⚠: they can't be jumped
  to, because those apps expose no way to address a tab.
- **Linux / WSL** — there's no AppleScript, so the jump goes through **tmux**: run `ccl` and your
  Claude sessions inside tmux, and `Enter` switches the tmux client to that session
  (`tmux switch-client`). With Windows Terminal (`wt.exe` on the PATH, which is the default on
  WSL2) a session that lives in another tab is brought to the front, or opened in a new tab with
  `tmux attach` if there's none. Sessions outside tmux are listed but marked ⚠: `ccl` only jumps
  to tmux sessions there. Verified on WSL2 (Ubuntu) with Windows Terminal.
- **Python 3.7+** (for `datetime.fromisoformat`). No external dependencies.
- **Claude Code** v2.1.139 or newer (when `claude agents` landed).

## Install

```bash
brew install leonardo-bolanos/tap/ccl
```

Or, since it's one file with no dependencies, download it and make it executable:

```bash
mkdir -p ~/.local/bin
curl -fsSL -o ~/.local/bin/ccl https://raw.githubusercontent.com/leonardo-bolanos/claude-session-switcher/master/ccl
chmod +x ~/.local/bin/ccl
```

Then make sure `~/.local/bin` is on your `PATH`. No clone, no installer, nothing else to install.

Deliberately **not** a `curl | sh`: this way you can read the file before you give it permission
to run. It's ~2,000 lines of Python and every subprocess it launches is in plain sight.

<details>
<summary>From a clone — to contribute, or to keep it current with <code>git pull</code></summary>

```bash
git clone https://github.com/leonardo-bolanos/claude-session-switcher.git
cd claude-session-switcher
./install.sh
```

The installer symlinks `~/.local/bin/ccl` and prints the shell function to add to your `.zshrc`
or `.bashrc`. **It does not touch your shell config on its own.** By hand it's one line:

```bash
ln -sf "$PWD/ccl" ~/.local/bin/ccl        # make sure ~/.local/bin is on your PATH
```

</details>

## Usage

```bash
ccl              # interactive panel
ccl --list       # one-shot static listing (handy in scripts)
ccl 7            # jump straight to session number 7
ccl -w           # jump to the session that's been waiting on you longest
ccl -w2          # same, the second one in the WAITING queue
ccl --table      # one line per session, in columns
ccl --projects   # grouped by project, with a tab per project (also -p)
ccl --recent     # the ones that died with your terminal — resume them
ccl --recent --list   # just look at them, nothing is touched
ccl --save       # before resetting your terminal: remember what's open, and where
ccl --restore    # after: bring them back to their windows and desktops
ccl --saved      # the panel, with the saved ones that aren't back yet in grey
ccl --version    # print the version
```

### Panel keys

| Key | Action |
|---|---|
| `↑` `↓` | Move selection |
| `PgUp` `PgDn` | Half a page |
| `Enter` | Open that session (focuses its iTerm window and tab) |
| `1` `2` … | Type the session number; `⌫` corrects, `Enter` confirms |
| `⌥1` … `⌥9` | Jump to the 1st, 2nd … **WAITING** session, no confirmation |
| `Ctrl-N` | Write **your own note** on this session (`←` `→` `Home` `End` move the cursor) |
| `Ctrl-P` | **Pause** this session: it's waiting on someone else, not on you (cleared automatically when you write to it again) |
| `Ctrl-T` | Toggle the **table view**: one line per session, in columns |
| `Ctrl-E` | Choose which **columns** the table shows (it's remembered) |
| `Ctrl-G` | Group **by project** instead of by state |
| `←` `→` | In the project view, switch **tabs**: All, then one per project |
| `Shift-←` `Shift-→` | Move the current tab — or **drag** it with the mouse |
| `Ctrl-O` | Show the sessions you can **resume** — the ones that died with their terminal |
| click | Select that session · on a tab, go to it |
| double click | Open it, same as `Enter` |
| wheel | Move the selection |
| any letter | **Filter** by name, repo, project, branch, account or note |
| `Ctrl-R` | Force a refresh |
| `?` | **Help** with every shortcut |
| `esc` | Clears the filter; with no filter, quits |
| `q` | Quit (unless you're filtering — then it's just text) |

The interface is in **English by default**, and in Spanish if your locale says so. Force it either
way with `CCL_LANG=en` / `CCL_LANG=es`.

The panel **refreshes itself** and **does not close when you jump**: you land back on the list
with a confirmation of where you went.

### Views

`Ctrl-T` swaps the two-line list above for **one line per session, in columns**, with the state as
a column instead of a group header — roughly twice as many fit on screen. `ccl --table` starts
that way.

![the table view](table.svg)

`Ctrl-G` groups by **project** instead of by state, in either view: every session of
`support_agent` together, each project with a summary of what's working and what's waiting. A
tab bar shows up under the header — `←` `→` move from *All* to one project at a time, or click
the one you want.
`ccl --projects` starts that way.

```
  22 sessions · 4 active · 7 projects
‹  emaus 3 │ Luna 1 │ NewCariAI 4 │ support_agent 7 │ system 1

  WORKING (2)
[17] deepseek price change                6m ago ⚡2
```

`PAUSED` is a mark of your own (`Ctrl-P`) for the sessions waiting on someone else: they leave the
WAITING queue, so `⌥1`…`⌥9` and `ccl -w` skip them.

<details>
<summary><b>Jumping to whichever session is waiting on you</b> — including a global shortcut</summary>

`-w` jumps to the Nth session in the **WAITING** group, in the same order the panel paints them
(most recent activity first). It needs no TTY and no panel, so it's meant to hang off a **global
shortcut**. With Hammerspoon:

```lua
-- ⌃⌘1 … ⌃⌘9 : jump to the 1st, 2nd … waiting session, from any app
local ccl = os.getenv("HOME") .. "/.local/bin/ccl"
for n = 1, 9 do
  hs.hotkey.bind({ "ctrl", "cmd" }, tostring(n), function()
    if not hs.fs.attributes(ccl) then
      hs.alert.show("ccl not found at " .. ccl)
      return
    end
    hs.task.new(ccl, nil, { "-w" .. n }):start()
  end)
end
```

`⌃⌘` rather than plain `⌘` because `⌘1..9` already switches tabs in iTerm2, in your browser and
in half a dozen other apps; stealing it everywhere isn't worth it.

**No need to wrap it in a login shell.** A launcher starts the process with launchd's minimal
PATH (`/usr/bin:/bin:/usr/sbin:/sbin`), where `claude` is not — under npm-with-nvm it lives in
`~/.nvm/versions/node/<version>/bin`, a path that also changes when you upgrade Node. `ccl`
finds it on its own in the usual places (see `CLAUDE_EXTRA` in the script), so `hs.task` works
as-is; `zsh -ic` cost ~0.7 s per keypress.

Inside the panel, `⌥1` … `⌥9` do the same thing. `⌥1..9` always counts over the **full list,
ignoring the active filter**: the key means "get me out of here, to the one waiting on me", and
if it counted over filtered rows the same number would lead to different sessions depending on
what you'd typed.

**For `⌥` to reach the program** set **Left Option key: `Esc+`** in iTerm2 (Settings → Profiles →
Keys). Without that, `⌥1` produces a symbol (`¡`) and the panel treats it as filter text.
`⌘1..9` can't be used at all: iTerm2 keeps it for tab switching and it never reaches `ccl` — if
you'd rather have it, map `⌘N` → *Send Escape Sequence* `N` and it works the same, at the cost
of losing tab switching.

</details>

<details>
<summary><b>Back to the same Space</b> — optional, needs Hammerspoon</summary>

When `ccl` resumes a dead session or attaches a detached tmux one, the new window would normally
land wherever macOS feels like. If [Hammerspoon](https://www.hammerspoon.org) is installed, `ccl`
remembers which Space (desktop) each session lived in and puts it back there.

**It never moves a window.** `hs.spaces.moveWindowToSpace` has been broken since macOS 15 — it
returns `true` and does nothing — and the only workaround left, dragging the thumbnail in Mission
Control, drops iTerm windows into fullscreen instead. So `ccl` does the opposite: it switches to
the target Space *first*, and the new window is born there. No dragging, no Mission Control.

Two details that took measuring:

- **The cursor is moved to the target screen first.** iTerm creates the window on the display the
  mouse is on, not the one whose Space is active — without this the window appears on the wrong
  monitor every time.
- **It creates a window, not a tab.** A tab joins the current window, which may be on another
  desktop entirely.

The Space is **learned by using `ccl`**: after a successful jump, the window is in front, so the
active Space is that session's. It's stored per session ID as an *ordinal* (desktop 1..N in
`allScreens()` order), because raw Space IDs change across reboots.

Without Hammerspoon nothing breaks — the tab just opens wherever it opens.

</details>

<details>
<summary><b>Sessions inside tmux</b> — found, focused, and re-attached</summary>

If you run Claude Code inside a tmux pane, its TTY belongs to tmux, not to iTerm — so `ccl` used
to show it with the red ⚠, unable to find it. Now it maps them:

- **Attached session** → `Enter` selects the pane inside tmux *and* focuses the iTerm window where
  that tmux client lives. The bridge is the client's TTY, which *is* an iTerm one.
- **Detached session** (iTerm died, tmux kept running) → `Enter` opens a new iTerm tab and
  `tmux attach`es it, with the right pane already selected.

That second case is why tmux is worth it: **the sessions survive the terminal**. If iTerm crashes,
nothing is lost — one keystroke puts them back on screen, still running, instead of having to
resume them from disk.

It costs two `tmux` calls (~11 ms) per refresh, and nothing at all if tmux isn't installed or no
server is running.

</details>

<details>
<summary><b>When iTerm crashes</b> — getting your sessions back</summary>

Claude Code sessions die with their terminal. So when iTerm goes down, `claude agents --json`
stops reporting them and `ccl` shows an empty panel **exactly when you need it most** — measured
during one real crash: 20 sessions gone, and the registry returned `[]` even for the two
processes that were somehow still alive.

But the conversation is on disk, in `~/.claude/projects/`, and `claude --resume` can bring it
back. `ccl --recent` reads those transcripts and lists what you can resume — repo, branch, model,
your note and the last prompt, so you can tell them apart:

```
  RECOVERABLE (6)

[ 1] Verify iPhone 17 USB connection    movil-cari    11h ago
     ✎ new phone · develop · opus-5 · "…"
```

`Enter` opens a new iTerm tab, cds into the session's directory and runs `claude --resume`. One
key per session. Everything else in the panel works the same: filtering, the table view, and your
notes — those are stored per session ID, so they survive the session dying.

Two things worth knowing:

- **It works even when `claude` itself doesn't answer.** If the registry is unreachable, `ccl`
  assumes nothing is running and lists everything. Failing there would mean failing exactly in
  the scenario the feature exists for.
- **Live sessions are filtered out using that same registry**, so if it's stale you may see one
  that's actually running. Resuming it opens a second tab on the same conversation — the last
  prompt shown is usually enough to recognise the ones you still have open.

If you'd rather not lose them at all, run Claude Code inside tmux: the sessions survive the
terminal, and `ccl` gains tmux support one day ([TODO.md](TODO.md)).

</details>

<details>
<summary><b>Resetting your terminal</b> — save the open sessions, bring them back after</summary>

Before restarting iTerm or the Terminal, save what's open:

```bash
ccl --save
# Saved 24 sessions in 7 windows across 6 desktops → ~/.claude/ccl-snapshot.json
```

After the reset, bring them back:

```bash
ccl --restore --list   # look at the plan first; nothing is opened
ccl --restore
```

Each window comes back **with its tabs, in their order, on the desktop it was on**, and every
tab runs `claude --resume` in its own directory. It walks the desktops once, in order.

Things it takes care of, because they're the ones that hurt:

- **Sessions still running are skipped.** Restoring twice, or without having reset anything,
  never opens the same conversation twice.
- **Saving with nothing open does nothing.** The most likely moment to type `--save` by mistake
  is right *after* the reset; it won't overwrite the good snapshot with an empty one. The previous
  one is kept as `ccl-snapshot.json.prev` too.
- **Each session resumes with its own account** (`CLAUDE_CONFIG_DIR`), if you use more than one.
- Sessions whose directory no longer exists are skipped and listed.

The desktop of every window is read at save time, so it works even for sessions you never jumped
to with `ccl` — this needs Hammerspoon. Without it, windows open wherever you are.

To bring them back one at a time instead, `ccl --saved` opens the usual panel with the saved
sessions that **aren't back yet** in grey, in a NOT BACK YET group at the bottom. `Enter` on one
resumes it in its desktop, and as each comes back it moves out of the grey group on its own. It
only appears with that command: otherwise every session you close on purpose after a `--save`
would stay greyed out forever.

Two limits: everything comes back in **iTerm2**, including what was in Terminal.app, and **split
panes come back as tabs**.

</details>

<details>
<summary><b>Your own notes on a session</b></summary>

`Ctrl-N` writes a note on the selected session — a name that means something to *you*, when
`web-app` doesn't say enough:

```
[ 1] web-app-checkout-rework   web-app   12m ago
     ✎ billing backend · main · opus-5 · "check the payment flow…"
```

`Enter` saves, an empty note deletes it, `esc` cancels. `Ctrl-N` starts from the existing text, so
correcting isn't rewriting. **You can also filter by it**, which is half the point: tag a repo
called `web-app` as "billing" and find it by that word.

Notes are **per session**, with the repo's note as a fallback: a session with no note of its own
shows the one for its directory. Both exist because they're two different uses — *"waiting on
Felipe"* is the state of one conversation, while *"billing backend"* describes the repo and applies
to all its sessions (and survives restarting Claude Code, which changes the session ID).

It's stored in `~/.claude/ccl-notes.json`:

```json
{
  "por_sesion": { "<sessionId>": "waiting on Felipe" },
  "por_repo":   { "/Users/you/code/api": "billing backend" }
}
```

`Ctrl-N` writes the session one; deleting it brings the repo one back. Repo notes are edited in
that file by hand — plain JSON on purpose. The older flat `{path: note}` format is still read, as
repo notes, so nothing written before this is lost.

Nothing is pruned — not dead sessions, not directories that no longer exist. An unmounted external
drive or a moved repo would silently delete something you typed by hand, and the file is a few KB
even when it piles up.

</details>

<details>
<summary><b>PAUSED: the ones waiting on someone else</b></summary>

A session that's blocked on a colleague's answer, a deploy, or a review looks exactly like one
that's waiting on *you*: Claude Code only reports `busy` or `idle`. So `Ctrl-P` is **your own
mark** for it.

Paused sessions get their own group, below WAITING, and — the point of the whole thing — they
**leave the WAITING queue**: `⌥1`…`⌥9` and `ccl -w` skip them, so the shortcut can't send you to
the one session you can't unblock. `Ctrl-P` again brings it back.

Pair it with a note saying *what* you're waiting for:

```
  PAUSED (2)

[ 4] api-invoice-rework        api       2h ago
     ✎ waiting on Felipe's schema · main · opus-5 · "…"
```

If a paused session starts working again it shows up under WORKING, not down here: if it's
running, it isn't waiting on anybody. There it carries a blue `⏸` before its name, so pausing one
that's still working visibly does something. But the mark only goes when **you** write to it. A
background task finishing or another Claude session messaging it also makes it work — and those
are exactly the sessions you pause — so while that runs it shows under WORKING, and then it's
back here.

It's stored next to the notes, in `~/.claude/ccl-notes.json` under `pausadas`, as a list of
session IDs, with when you paused each one under `pausada_desde`. Nothing is pruned there either — a session ID is a UUID and never comes back, so a
leftover entry can't pause anyone by mistake.

</details>

<details>
<summary><b>Table view</b>, and what it drops on a narrow window</summary>

Everything the panel does keeps working in the table: the cursor stays on the same session when
you toggle, clicking picks the row you clicked, and filtering keeps the column header.

Narrow windows drop the columns you can live without (the AI's pick first, then effort, model,
branch, the waits, and context last) instead of squeezing every column down to unreadable; whatever's
left over goes to the note. `Ctrl-E` lets you **hide the columns you don't look at** — state, repo,
branch, model, effort, ai, waits, context, last seen — and their room goes to the rest. It's
remembered, and `ccl --list --table` follows it too. Hide the state column and the table brings back
the group headers, so it still tells you who's waiting; and the `ai`, `effort` and `wait` columns only
take room once some session has something to put in them. Effort is yellow only on `xhigh` / `max`.

The `wait` column counts the replies a session is waiting for **on Cliq or email**. It reads the
`cliq-esperas` state file, `~/.local/state/cliq-esperas/estado.json` (or `$CLIQ_ESPERAS_DIR`), and
only ever reads it: no file, no column. Open waits that have already had a reply count too, because
the next message still reaches that session.

The count doesn't say *who*, so the row also carries `✉ Ana×2, Luis +3` after the note: cyan for
whoever hasn't answered yet, dim for whoever already did (the wait stays open), `×2` for two waits
with the same person and `+N` for the ones that don't fit. Names are shortened to the first word.
It shows even when the window is too narrow for the `wait` column, and hiding that column with
`Ctrl-E` hides this too. Type a name in the filter and you get the sessions waiting for that person.

`ccl --list --table` prints the same thing without the panel, and with no colours, so it pipes.

</details>

<details>
<summary><b>Context usage</b>: how full each session is</summary>

Every session shows how much of its context window it's using: `ctx 41%` on the detail line, and
a `ctx` column in the table. Green below 50 %, yellow from 50 %, red from 80 %. It's the figure
your status line shows inside each session, for all of them at once.

- **The tokens** are those of the session's last reply, read from its transcript: input plus
  cache, the same sum Claude Code uses. Right after a compaction it's what the compaction left,
  not what there was before.
- **The window size** comes from the model catalogue Claude Code caches in
  `~/.claude/cache/model-catalog/`: 1M for the current models, 200K for Haiku 4.5.

A model that isn't in that catalogue — a session running through another provider, say — shows
its token count in grey instead (`ctx 412K`): without the window size there's no percentage to
give.

A compaction re-injects your files after it, sometimes hundreds of KB, so the last reply can sit
beyond the 64 KB `ccl` normally reads. Only then does it look further back (up to 2 MB), and only
once per change to the transcript, not on every refresh.

</details>

<details>
<summary><b>Which model each session should use</b>, according to Haiku</summary>

The table has an `ai` column with the model family Haiku recommends for each session, judged by what
it actually does: its name, its title, and the tools and programs it has used lately (edits,
database queries, `ssh` and `git` read as code work; messages and lookups as coordination). `haiku`
for reading and formatting, `sonnet` for coordination, analysis and contained changes, `opus` for
agentic coding, reviews, debugging and security, `fable` for hours-long autonomous work. It's dim
when it matches the model the session is using; otherwise it carries an arrow: `↓sonnet` means a
cheaper one would do, `↑opus` that it needs a better one.

**It's off unless you turn it on**, because it spends a little of your Claude quota and sends
session titles and prompts to the API. Start the panel with `CCL_IA=1`, or put
`export CCL_IA=1` in your `~/.zshrc`. The column stays out of the way while it has nothing to
show, and the models you set by hand (below) work either way.

- **It only asks when the topic changes.** The panel runs `claude -p --model haiku` in the
  background when a session appears or Claude Code retitles it: every pending session in one
  call, and at most one call every 30 s. A call takes about 5 s and costs a fraction of a cent.
- **It leaves no trace**: no transcript (so it never shows up in `--recent`), and none of your
  hooks, settings or MCP servers are loaded.
- **It's cached** in `~/.claude/ccl-ia.json`, so restarting the panel doesn't ask again.
  `ccl --list` and the global shortcut only read that cache; they never call anything.
- **You can set it yourself.** Add `"a_mano": "sonnet"` (or `haiku`, `opus`, `fable`) to that
  session's entry in `~/.claude/ccl-ia.json` — find it by its `titulo` — or create
  `"<sessionId>": {"a_mano": "sonnet"}`. It overrides Haiku whatever the topic, that session is
  no longer asked about, and it never expires. Delete the key to hand it back to Haiku.
- What Haiku gets is each session's name, title and last prompt (clipped), and how many times
  it used each tool and program — names only, never their arguments or output.

</details>

<details>
<summary><b>By project</b>, and what counts as one</summary>

The `repo` column is just the name of the session's directory, which isn't much use for grouping:
a session in `api/apps/web` says `web`, and one in a worktree says the worktree's name. So a
**project** is the repository the directory belongs to:

- Subfolders go with their repo: it walks up until it finds `.git` or `.svn`.
- **Worktrees go with their main repo**, wherever they live — a linked worktree's `.git` file
  points back at it. Even worktrees you've already deleted, which is what `ccl --recent` is full
  of.
- A submodule, or a nested SVN checkout, is a project of its own.
- It never walks up into your home directory, so dotfiles kept in `~/.git` don't swallow every
  session that has no repo of its own. A directory with no repository is its own project.

No `git` is run for any of this; it reads a handful of files, a few milliseconds for hundreds of
directories.

Projects are sorted **alphabetically**, so they don't move around as sessions get busy and idle —
until you put them in your own order: **drag a tab** onto another one, or move the current one with
`Shift-←` `Shift-→`. The order is saved, and the groups in *All* and `ccl --list --projects` follow
it; a project you haven't placed goes after the ones you have, alphabetically. Inside one, sessions
keep the usual order: working first, then the ones waiting on you. Each row says its state, and the
`repo` column only shows something when the session isn't at the root — the worktree or subfolder
it's in.

The **tabs** (`←` `→`, wrapping around, or a click) show one project at a time, grouped by state.
The tab bar scrolls when it doesn't fit, always keeping the current one in sight, and `‹` `›` tell
you there's more — click them to bring in the next hidden tab on that side. Filtering works inside
a tab, and if every session of the project you're on closes, it goes back to *All*.

`⌥1`…`⌥9` and `ccl -w` don't change: they still count over the whole WAITING queue, whatever
view or tab you're on — the same key can't take you to different sessions depending on how the
list is grouped. Typing a number still works for a session in another tab.

`ccl --list --projects` (with or without `--table`) prints the grouped list without the panel.

</details>

<details>
<summary><b>Mouse, and how to select text to copy</b></summary>

Click selects, **double click opens**, the wheel moves the selection; in the project view a click
on a tab switches to it, and dragging one moves it. Terminals don't report double clicks — only
individual clicks — so it's synthesised by timing two clicks on the same row (400 ms).

While the panel is open **the clicks belong to it**, so dragging doesn't select text. Three ways
round it, fastest to most convenient:

| How | When |
|---|---|
| `⌥` + drag, then `⌘C` | Copy something quickly without leaving the panel |
| `CCL_MOUSE=0 ccl` | You're going to copy a lot: starts with no mouse, selection behaves normally |
| `ccl --list` | Best option: no panel, and it stays on screen. `ccl --list \| pbcopy` grabs everything |

`⌥` works because iTerm2 doesn't forward the event to the program while that modifier is held.
And mind the panel: it uses the alternate screen, so **quitting restores whatever was there and
takes the list with it** — copy before you quit. That's why `--list` is usually the better idea:
it writes to the normal screen and stays in your scrollback.

Since `--list` detects it isn't writing to a terminal, piped output carries **no colour codes**,
ready to paste.

</details>

<details>
<summary><b>Filtering</b></summary>

With many sessions, just type to narrow the list: `supp` leaves only `support-agent`. The project
counts too, so `api` finds the sessions in its worktrees and subfolders. It ignores
case and accents (`migracion` finds `migración`), and multiple terms combine in any order:
`api backend` matches the same as `backend api`.

While filtering, digits are part of the text (so you can search for `v5` or `0042`); with an
empty filter they go back to being number selection.

In small windows the group header **sticks to the top** while scrolling, so you don't lose track
of whether you're in WORKING or WAITING.

</details>

<details>
<summary><b>Multiple Claude Code accounts</b></summary>

It detects `~/.claude` and any `~/.claude-<something>` with a `projects/` directory inside on
its own, so a second account's sessions show up with no configuration. When there's more than
one, a column with the account name appears.

To pin the list by hand:

```bash
export CCL_CONFIG_DIRS=~/.claude:~/.claude-work
```

</details>

<details>
<summary><b>Stable numbering and colours</b></summary>

Each session's number is stored in `~/.claude/ccl-numbers.json` and **doesn't change between
runs**, even as the list reorders itself by activity. You can memorise "7 is the backend". When
a session dies its number is freed and recycled.

| Element | Meaning |
|---|---|
| `✎` note | bold muted salmon — the only thing on that line you wrote yourself |
| Age | green recent → yellow → grey old |
| Model | blue Opus · green Sonnet · grey Haiku · magenta Fable |
| `effort` | yellow only on `xhigh` / `max` |
| `wait` | cyan count of replies the session is waiting for on Cliq or email; empty when none |
| `✉ Ana×2, Luis +3` | who it's waiting for: cyan hasn't answered yet, dim already did; `×2` two waits, `+3` three more |
| red ⚠ | The session isn't in an iTerm window |
| `⚡2` | That session has 2 Bash commands running right now |
| red name, `same conversation as [26]` | The same conversation is open in two processes (a `claude --resume` while it was still open); both write to one transcript, so close one |
| selected row | cyan `▌` bar plus a dark grey band across the whole row; grey text is lightened on it so it stays readable |

The band is a 256-colour background, which reads well on a dark theme and badly on a light one.
`CCL_CURSOR_BG=236 ccl` picks another colour (an xterm-256 index), and `CCL_CURSOR_BG=0 ccl`
turns it off — the `▌` bar stays either way, so the selection is never ambiguous.

</details>

<details>
<summary><b>How it works</b>, and two performance traps</summary>

1. **Data source**: `claude agents --cwd ~ --json` gives PID, cwd, name and status of every live
   session.
2. **PID → iTerm window**: `ps -o tty=` gives each process's TTY, and one AppleScript call
   returns the iTerm2 window/tab pair for every TTY.
3. **Per-session context**: only the **last 64 KB** of the transcript
   (`~/.claude/projects/*/<sessionId>.jsonl`) is read, for last activity, branch, model, effort,
   context usage and last prompt. This is essential: those files get past 100 MB and reading them whole would
   make the command unusable.
4. **Refresh**: on a separate thread, every 4 s while you interact, relaxing to 20 s after two
   minutes without typing. Idle, the panel uses 0 % CPU.

Two things that cost time to find:

- The AppleScript **does not** walk session by session. Resolving the full path
  (`tty of session s of tab t of window w`) costs one IPC round trip per property and took 2.2 s
  with 44 tabs. Two bulk queries plus reconstruction in Python bring it down to ~0.5 s.
- **The transcript's `mtime` is not "last activity"**: it's written in batches and several
  sessions end up with the same stamp. You have to use the last `timestamp` field inside the file.

</details>

## Tests

```bash
python3 test_ccl.py         # pure logic — fast (~2 s)
python3 test_panel.py       # the real panel, over a pty (~3 min)
```

No dependencies, and **neither of them touches iTerm or runs `claude`**.

`test_ccl.py` covers the pure logic: width helpers, stable numbering, AppleScript output parsing,
transcript reading, grouping and ordering (by state and by project), project detection and the
tab bar, pausing, filtering, multi-account, both views' column
layout, the static listing, the help screen, key and mouse decoding, and error handling.

`test_panel.py` boots **the whole panel in a pty** and checks what you can only see by running
it: that arrows and wheel move the cursor where they should, that a click lands on the right row
in either view, that a double click opens and two slow clicks don't, that the note editor keeps
the keyboard so `Ctrl-P` in mid-sentence doesn't pause anything behind your back, that help
paginates, and that `--list` comes out without colours. It's hermetic because it swaps the session list for synthetic data and
leaves the iTerm map empty: **the jump fails gracefully and steals nobody's focus**.

One test is a design guardrail: it checks that **no action hangs off a bare letter**, because any
letter starts filtering. That already bit twice (`r` made it impossible to search for "revisa").

CI runs both suites on Linux (Python 3.9/3.11/3.13) and on macOS, where it also checks the script
degrades with a clear error when Claude Code isn't installed.

<details>
<summary>Regenerating the demo</summary>

```bash
python3 make_demo.py            # the animation at the top
python3 make_demo.py --table    # the still of the table view
```

Records the real program in a pty with synthetic sessions and writes `demo.svg` / `table.svg`. No
dependencies, no manual recording step, and it exposes none of your actual repos or prompts.

</details>

## Known limitations

- **Undocumented internal format**: `aiTitle` and `lastPrompt` come from Claude Code's
  transcript, which Anthropic doesn't document and may change in any release. They're treated as
  optional — if they vanish, the panel keeps working without that information.
- **Parked sessions show up as BACKGROUND.** Claude Code can park a session: the conversation
  carries on in a background job, with a new id, while its iTerm tab keeps the original process —
  which then vanishes from `claude agents`. `ccl` links the two through `~/.claude/sessions/`
  (also undocumented): the row is the job, so it says BACKGROUND, but `Enter` takes you to the
  tab, and the tab's conversation isn't offered for resuming as if it had died. If that format
  changes, the row just stops leading to the tab.
- **iTerm2 only** for the window jump. The listing works in any terminal. Terminal.app would be
  viable (it exposes `tty` over AppleScript) and so would tmux; see [TODO.md](TODO.md).
- **macOS and Linux/WSL only.** On native Windows (without WSL) the script won't even start: the
  panel uses `termios`/`tty`, which don't exist there. Porting it is real work, not a tweak —
  broken down in [TODO.md](TODO.md).
- **On Linux/WSL the jump only reaches tmux sessions.** With Windows Terminal, `ccl` renames the
  target's tab to `ccl:<tmux session>` (a tmux session option, not your global config), looks for
  a tab with that title through Windows UI Automation (`powershell.exe`) and selects it; if there
  isn't one it opens a new tab with `tmux attach`. That costs a few tenths of a second, and the
  title is the only link between a session and its tab, so a tab you rename by hand stops being
  found (and `ccl` opens another). Jumping to the session `ccl` itself runs in is a plain
  `switch-client`. Without `wt.exe` (plain Linux, or WSL without Windows Terminal) a session
  attached in *another* terminal can't be brought to the front: `ccl` switches your own client to
  it when it runs inside tmux (never nested), or prints the `tmux attach -t …` to run.
- **`--restore` isn't available on Linux/WSL**: it puts each session back in its window, tab and
  desktop, which only makes sense on macOS. Use `ccl --recent`, which reopens each session in a
  new tmux window (or prints the command to run when you're outside tmux).
- **Keys on Linux/WSL depend on your terminal.** In Windows Terminal, `Alt-1…9` arrive as
  `Ctrl-A…Ctrl-I` (measured with `cat -v`), so `ccl` can't tell `Alt-3` from `Ctrl-C` — it quits.
  The substitute for `Alt-N` is `ccl -w <n>` (the `n`th session in the WAITING queue, which is
  what `Alt-N` counts too). To get the real `Alt-N` back without touching `Ctrl-C`, you can tell
  Windows Terminal to send `ESC` + the digit, which `ccl` already reads as `Alt-N`: in its
  `settings.json`, under `"actions"`, add one entry per digit —
  `{ "command": { "action": "sendInput", "input": "\u001b3" }, "keys": "alt+3" }` for `Alt-3`.
  *(Suggested, not measured yet: check it with `cat -v` before relying on it.)*
  In VS Code's integrated terminal,
  `Ctrl-G`, `Ctrl-P` and `Ctrl-E` are taken by VS Code before `ccl` sees them (setting
  `terminal.integrated.sendKeybindingsToShell` hands them over). Arrows, `Enter`, `Esc`, `Tab`,
  `Ctrl-T/N/G/P/E` and the mouse work in Windows Terminal.

## What's missing

Terminal.app, native Windows, other terminals and some smaller details, with what's already
been researched about each: [TODO.md](TODO.md).

## License

MIT — see [LICENSE](LICENSE).
