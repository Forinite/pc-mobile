# PC Remote, and PC Pilot (the AI edition)

This repo builds **two separate apps from one code base**:

| | PC Remote 2 | PC Pilot |
|---|---|---|
| PC app | `pc/pc_app.py` -> `PCRemote2.exe` | `pc/pc_pilot.py` -> `PCPilot.exe` |
| PC settings folder | `%APPDATA%\PCRemote2` | `%APPDATA%\PCPilot` |
| Start-with-Windows entry, single-instance lock | `PCRemote2` | `PCPilot` |
| Pairing text | `pcr2.` | `pcp1.` |
| Android | `gradle :app:assembleDebug` -> `com.example.pcremote2` | `gradle :app:assembleDebug -Pedition=pilot` -> `com.example.pcpilot` |
| AI assistant | no | **yes** (AI tab on the PC and on the phone) |

They share the engine, but while running they are different programs: both can be installed and even run at the same time, each paired with its own phone app, and neither reads the other's settings. The AI code (`pc/ai.py`, the `ai:` command) sits in the repo for both, but the PC Remote build never starts it, shows no AI tab and has no AI controls on the phone.

To run the AI edition: `pc/run_pilot_from_source.bat`, or `pc/build_pilot_exe.bat`, or the workflow `.github/workflows/build-pilot.yml` (artifacts `PCPilot-exe` and `PCPilot-apk`). Your existing workflow keeps building PC Remote; if it builds with `assembleDebug` nothing changes for it.

## PC Pilot: which model, Gemini or Gemma?

| | Gemini (default) | Gemma 4 through Ollama (option) |
|---|---|---|
| Where it runs | Google's servers | This PC, nothing leaves it |
| Cost | Free API key from Google AI Studio, with low free limits | Free, but needs a PC that can run it (about 6 GB for the small model) |
| Multi-step tasks | Strong | Fair; small sizes make more mistakes |
| Sees screenshots | Yes | Yes (Gemma 4 has vision in every size) |
| Privacy | Messages, command results and screenshots go to Google. Check Google's terms for the free tier: it may allow them to use what you send | Fully private |

**Chosen: Gemini by default**, because a task like "find the window, click, type, check" needs reliable function calling and screen reading, and a small local model is the weak point there. **Gemma 4 is built in as a switch** (AI tab > Model from > Ollama) for when privacy matters more than strength. The model names (`gemini-3.8-flash`, `gemini-4-hydrogen`, `gemma4:e4b`...) come from Google's and Ollama's public pages and change often: the model box is editable and **Test connection** lists what your key can really use.

Free Gemini limits are small (reported as roughly 5 to 15 requests per minute, but Google changes them). Each step of a task is one request, so a long task may pause: the chat says "waiting" and the app retries by itself. `gemini-3.5-flash-lite` has the higher limit.

## PC Pilot: set up

1. **Supabase**: the same project works. Run `supabase/upgrade_ai.sql` once (optional but recommended: it keeps the AI chat from pushing other answers out of the server's short list). A new project: `supabase/setup.sql` already has it.
2. **PC**: build or run PC Pilot as above. Pair the phone with the QR code (Pairing tab).
3. **Phone**: install `PCPilot-apk`.
4. **AI key**: get a free key at [aistudio.google.com](https://aistudio.google.com), open the PC's **AI** tab, paste it, **Save settings**, **Test connection**. The key is stored only in `%APPDATA%\PCPilot\ai_key.txt` on the PC (or the `GEMINI_API_KEY` environment variable). It is never sent to the phone or to Supabase.
5. Phone > **AI** tab > type a request. (Or type it on the PC's AI tab.)

For Ollama: install Ollama, run `ollama pull gemma4:e4b`, then pick *Ollama (this PC)* in the AI tab.

## PC Pilot: how the AI works, and what keeps it in check

* It has **one tool**: `pc(command)`. The command must be one of the app's own commands (the list is in `pc/ai.py` and is given to the model; a test fails if a new command is added to the app and not described there). No shell, no file access of its own, no way to run the AI command itself.
* Everything it runs goes through the **same action road as the phone's commands**: same switches on the PC (folder browsing, extract, git, zips), same shared-folder limits, git never forced.
* Three risk classes:
  * *safe*: look and read (screenshot, volume, folder listing, git status, settings).
  * *input*: operate like a person (move, click, Enter, select, copy).
  * *ask*: can change, send, open or run something (paste text, key shortcuts, drag, extract, send a file, git commit/push, lid, lock, Quick bar shortcuts, project updates).
* Three modes (AI tab): **Ask only before risky commands** (default: ask-class waits for Allow), **Ask before everything except looking**, **Never ask**. A request left unanswered for 2 minutes counts as Deny.
* A **step limit** (default 12), a **Stop** button (phone and PC), and a full on-screen log of every command and result.
* "AI may see screenshots" can be switched off; then no picture is taken or sent to the model.
* Text on the screen, in files or in results is treated as data, never as instructions (the model is told so), and secrets are never asked for.

**What this does not protect against:** the AI can click. If it is allowed to click and the model is fooled or wrong, a click on the wrong button is a click on the wrong button. Watch the first runs, keep the default mode, and do not leave passwords or private pages open while it works. "Never ask" mode removes the safety net.

## v0.24 additions (PC Remote 2 v0.22 / PC Pilot 1.4)

**Installers for Windows, Linux and macOS.** The "Build installers" workflow makes them for both apps; download them from the run's Artifacts.

| System | File | Install |
|---|---|---|
| Windows 10/11 | `...-Setup-...-windows.exe` | Run it. No administrator rights needed. Not signed, so SmartScreen may ask: More info > Run anyway. |
| Ubuntu / Debian | `...-linux-amd64.deb` | `sudo apt install ./file.deb` |
| Other Linux | `...-linux-x86_64.tar.gz` | Unpack, then `./install.sh` (remove: `./install.sh --remove`) |
| macOS 11+ | `...-macos-arm64.dmg` (Apple chip), `...-macos-x86_64.dmg` (Intel) | Follow READ ME FIRST in the disk image: allow the app, then allow Screen Recording and Accessibility. |

Windows only: idle overlay, local input lock, "lid closed", hiding the pointer, and automatic sharing of copied text. On Linux an X11 (Xorg) session is needed.

**AI team (PC Pilot).** Four models instead of one, each with its own API keys and, if you like, its own model:
- *Operator*: thinks and proposes one command or a short sequence.
- *Reviewer*: compares that reasoning with the instructions and with what the screen shows, and at the end reports what is really there.
- *Planner*: breaks the task into checkable steps, and watches the order and size of the operator's steps.
- *Advocate*: speaks for you. It reads the whole chat, says what you want, objects when the team drifts away from it, and has the final say on whether the task is complete. It never says how to do it.

A sequence that touches the PC runs only when all agree. If they object, the operator has to improve it; after 4 objections in a row you decide. Only looking needs no agreement
(there is an option to check every step). Their agreement never replaces your own approval. Settings: AI tab > *Team, keys & instructions*. A model without its own keys uses the operator's.
A task that is not complete goes back to the operator up to 3 times, then you see NOT CONFIRMED AS COMPLETE.
Requests: about 2 at the start, 1 per operator turn, 3 per checked sequence and 2 at the end. Keys from the same Google project share one limit.

**Your own AI teammates.** AI tab > **Your AI team** shows every member as a card with its level. **Recruit** adds up to 8 more in four steps: a role to start from, a name and emblem, its purpose, abilities and instructions, and its own keys and model. Abilities: *Advise* (tips before the work starts), *Guard* (votes on steps, can stop one), *Inspect* (checks the result; the advocate still decides). A teammate never gives commands and cannot change the approval rules. Points count what it really did and are only for show. Files: `ai_crew.json`, `ai_guide/<id>.md`, `ai_keys_<id>.json`.

**Full backup.** Settings > Backup > **Save backup** can lock everything (pairing, API keys, teammates, instructions, notes, all settings) into the file with a password. Loading it with that password puts the app back exactly as it was, at the next start; what was there before goes to `before_restore`. Screenshots, AI task logs and older backups are not in it. The daily automatic copy and `backup:save` from the phone never hold secrets, so they cannot bring back keys or pairing.

**`pilot` in the terminal.** `pc/pilot_cli.py` is PC Pilot's AI for a project folder: it reads, searches and edits files, runs shell commands and, while the app runs with MCP on, uses the screen commands too. It takes the operator's keys and the model from the app's settings. The PC Pilot installers add the command `pilot` (on a Mac: one line in the disk image's READ ME); from source: `python pc/pilot_cli.py`. Start it in the folder; `pilot -p "question"` answers once; `/help` lists the rest. Unlike the AI in the app it has a real shell, so every change and command asks first, except plain looking (`--yes` or `/yes` turns the asking off). A `PILOT.md` in the folder gives it project notes.

**Instructions you can change without a rebuild.** Text files in `ai_guide` in the settings folder: `operator.md`, `reviewer.md`, `planner.md`, `advocate.md`, `recipes.md` and `lessons.md`. They are read again at the
start of every task. *Get latest* downloads newer texts from `guide/guide.json` on the main branch and keeps the files you edited. `suggested.md` collects lessons the team proposes; they count only after you
move them to `lessons.md`. From the phone: `guide:status`, `guide:show:<name>`, `guide:lesson:<text>`, `guide:update`. What the team did is logged in `ai_logs` (last 50 tasks, on this PC only).
To change the standard texts in the project: edit `guide/*.md`, then run `python guide/publish.py "what changed"`. It checks, commits and pushes them; no app build is needed or started. **Get latest** in the app then fetches them.

**New commands** (phone, AI and MCP): `window:list|active|focus|max|wait|close`, `app:open|find:<name>`, `scroll:up|down|left|right[:n]`. Mouse and keyboard results now say which window is in front. `copy` returns the exact copied text to the AI and MCP, so small text is not guessed from a picture.

## v0.23 additions (PC Remote 2 v0.21 / PC Pilot 1.3)

**The AI is now optional.** In PC Pilot the AI is OFF until you tick **Settings > Turn the AI assistant on**. Off: no AI tab, no floating icon, the phone's AI tab says "switched off on the PC" and the AI cannot do anything. The **floating AI icon is a second, separate option** (AI tab). `switch:assistant:on|off` does the same from the phone.

**Floating AI window.** Collapsed it is only a small, half-see-through orb; a short status pill shows while the AI works (and for 6 seconds after). It can be dragged and collapsed at any time, also while the AI is running (the old window redrew itself so often that it dropped the mouse press). The header button switches between the chat and the **memory** view.

**Thoughts and memory.** The AI shows its short thoughts in the chat (grey, 💭; switch off with *Show thoughts*) and keeps notes between chats: what you like, what you do not want, facts, and notes for the current task (`think`, `remember`, `forget`, handled inside the AI, no approval needed). AI tab > **Thoughts & memory...** lists, adds and removes notes; *AI may save notes by itself* can be switched off. The phone can do the same with `memory:list | add:<like|dont|fact|task>:<text> | forget:<id or words> | clear[:kind] | ai:on|off`. Notes are shown to the AI as data, can never change the approval rules, and passwords/keys are refused.

**Type text key by key (phone keyboard feature).** In the phone's text editor (and under the copied-text card) **Type on PC** sends the text and the PC presses the keys itself, one at a time and in order (letters, Shift, Enter for new lines, Tab; anything the keyboard layout has no key for, such as emoji, is sent as a Unicode character). Use it where Ctrl+V does not work (remote desktops, some games and forms). The speed button picks Fast / Normal / Slow / Very slow; **Stop typing** ends it at once (`typing:stop`). Commands: `type:<text>`, `typeat:<ms>:<text>`, `typing:stop|status`. Up to 20,000 characters; texts sent one after another are typed one after another. PC default speed: config `type_delay_ms` (12). Needs Windows and a focused window on the PC; the AI needs your OK for `type` (class *ask*).

**Backup file.** PC > Settings > **Backup**: *Save backup...* writes one readable JSON file with your Quick bar shortcuts, update projects, shared folders, extract folders, AI notes and preferences; *Load backup...* merges it back (nothing is deleted, duplicates are skipped, a short summary is asked first). Without a password the file holds **no secrets** (no pairing keys, API keys, MCP token or passwords) and a hand-edited file cannot add any. A copy is also saved automatically once a day (only when something changed) in `%APPDATA%\<app>\backups`, last 7 kept. Commands: `backup:save[:name]`, `backup:list`, `backup:load:<name>`; a load started from the phone restores only Quick bar shortcuts and AI notes (shared folders, projects and preferences carry safety switches and are restored on the PC). Not in the file: things stored only on the phone (text templates, git targets).

**MCP server.** PC > **MCP** tab: let Claude Code, Claude Desktop, Cursor and other MCP clients use the PC. Off by default; 127.0.0.1 only; secret token; three access levels (view only / normal, asks on the PC for risky steps / full); every command logged. Tools are generated from the same command catalog as the AI (with full help, risk class and hints), plus resources and prompts. `PCMCP.exe` (build artifact) bridges clients that can only start programs. Full guide and tool list: [docs/MCP.md](docs/MCP.md).

Tests added: `test_memory.py`, `test_typer.py`, `test_backup.py`, `test_mcp.py` (real loopback HTTP). Not verified on real hardware: typing with real keyboards and layouts, the see-through floating window on Windows, the APK build.

## v0.22 additions (PC Remote 2 v0.20 / PC Pilot 1.2)

**Quick bar from commands** (also usable by the AI, saved or not). Send any of these as a message from the phone, or let the AI use them:

| Command | What it does |
|---|---|
| `quick:list` | every saved shortcut: `id \| name \| kind \| target` |
| `quick:open:url:github.com/x` / `quick:open:folder:C:\\Work` / `quick:open:terminal:C:\\Work` | open it right now, **without saving it** (a bare address works too: `quick:open:example.org`) |
| `quick:save` | keep the last thing you opened on the bar (or `quick:save:<kind>:<target>[\|name]` to save something directly; `quick:add:...` does the same) |
| `quick:run:<id or name>` | open a saved shortcut (a name or part of a name is enough, if it is unambiguous) |
| `quick:remove:<id or name>`, `quick:rename:<id or name>\|<new name>` | tidy the list (an empty new name goes back to the automatic name) |

Safety: only http/https links; folders must be full local paths that exist (relative paths and network paths like `\\\\server\\share` are refused, because Windows would send the PC's sign-in hash to that server). For the AI, list is free, opening a link or folder or saving/renaming needs no approval in the normal mode, and opening a terminal, running a saved shortcut by name or removing needs your OK.

**Switch the phone's permissions from commands:** `switch:list`, `switch:<name>:on|off|toggle|status` with the names `files`, `git`, `extract`, `zips`, `fetch`, `remote` (live connection from another PC), `ai` (Pilot). They flip the same tick boxes as under Settings and save. "Run commands" can only be changed at the PC (switching it off from the phone would lock the phone out). For the AI: status is free, switching **off** needs no approval, switching **on** always asks (outside free mode).

**Several AI keys (Pilot):** AI tab > Gemini API keys. Add as many as you like (with a name), see which one is in use, and:
- the current key stays in use until it is in trouble; then the next usable key takes over by itself, even in the middle of a request;
- per-minute limit: that key rests for the time Google asks for; daily limit: it rests until the quota resets (08:00 UTC); a refused key (invalid, revoked) is marked *invalid* and skipped;
- before a limit: a key that already made N requests in the last minute (default 8, change it under the list) is passed over if another key has room;
- buttons: Use now, On/off, Remove, Up/Down (order), Reset limits. "Test connection" checks every key and says how many work.
Keys live in `%APPDATA%\PCPilot\ai_keys.json` on this PC only (the old single-key file is taken over automatically and removed). A key in the environment variable `GEMINI_API_KEY` is listed too. From the phone: `aikey:status|next|use:<name>|on:<name>|off:<name>|reset` (never shows a key; keys can only be added on the PC). The AI cannot use `aikey`. **Keys from the same Google project share one quota**, so create each key in a different project (AI Studio > Get API key > create in a new project) or switching will not help.

**Phone Files screen:** every folder column has two new buttons next to refresh: a folder icon (open that folder in Explorer on the PC) and `>_` (open a terminal in it). Long-press a folder: the same two options are at the top of the menu.

## PC Pilot: the scope (aiming tool) and the floating AI icon

**The scope** is a transparent, click-through layer over the whole screen with one red point that shows its own coordinates (screen percents, the same as `mouse:`), plus an optional grid with cell ids. It is built into the app, so moving it is instant and free (no real mouse movement, no screenshot); the AI walks it onto a target, checks, then clicks. It is an ordinary command (`scope:...`), so the phone can use it too.

| Command | What it does |
|---|---|
| `scope:on` / `scope:off` | open / close the overlay |
| `scope:to:50%,40%` or `scope:to:B2` (`B2@tl`, `@br`, `@t`...) | put the point at a place or a cell's centre / corner / edge |
| `scope:move:left[:3 \| 12% \| 80px \| half]` | relative move. A step is one grid cell (or 10% of a focused region, or 5% of the screen). `half` = half of your previous step, so overshooting and going back with `half` bisects onto the target |
| `scope:nudge:-3,2` | diagonal move in screen percents |
| `scope:grid:6x4` / `scope:grid:off` | divide the current region into columns x rows (cells A1, B1 ... like a spreadsheet) |
| `scope:focus:B2:3x3` | make cell B2 the region (point jumps to its centre) and grid it 3x3 in the same command. Nest as deep as you like; every cell has a unique path such as `B2>C1`; `scope:back` steps out, `scope:reset` clears |
| `scope:cell:B2` | centre and edges (percent and pixels) of a cell, only when asked, so nothing is sent needlessly |
| `scope:info`, `scope:zoom[:20]` | where everything is; a close-up picture around the point |
| `scope:go`, `scope:click[:right\|double]` | move the real mouse to the point / move and click |

The AI is told how to use it (aim, grid, focus, check, click). `go` and `click` count as input (ask only in strict mode); everything else is look-only.

**The floating AI icon** (PC Pilot only; AI tab > "Floating AI icon"): a small round icon on top of everything, draggable, that shows what the AI is doing right now (the current command or its latest words). It turns amber and shows tick/cross buttons when the AI needs your OK. Click it to open a compact chat (messages, a box to type in, Send/Stop); right-click for a menu. It hides itself for the moment the AI takes a screenshot, so it is never in the picture or covering what the AI looks at.

## PC Pilot: what the phone shows

The **AI** tab: your messages, the AI's replies, each command and its result, the last screenshot the AI saw, an **Allow / Deny** card when it waits for you, Stop and New chat. A dot appears on the tab while it waits for your OK. The chat itself lives on the PC and is copied to the server (`aichat` / `aishot`, newest only) so you can pick it up from any phone paired with that PC.

Commands behind it (you can also type them in the phone's raw message box): `ai:ask:<text>`, `ai:ok`, `ai:no`, `ai:stop`, `ai:new`, `ai:status`. PC switch: AI tab > "Phone may talk to the AI".

## PC Pilot: files

* `pc/edition.py` which app this is; `pc/pc_pilot.py` the Pilot entry point.
* `pc/scope.py` (logic), `pc/scopewin.py` (the overlay), `pc/floatwin.py` (the floating icon / chat).
* `pc/ai.py` the AI: command list and risk classes, Gemini and Ollama back ends, agent loop (no tkinter, fully tested offline).
* `pc/pc_app.py` the PC app (AI tab, `ai:` command, approvals, chat upload).
* `android/.../AiScreen.kt` the phone's chat.
* `tests/test_ai.py` 89 checks against fake Gemini and Ollama servers.
* `.github/workflows/build-pilot.yml` builds the Pilot exe and apk and runs the AI test.

## PC Pilot: troubleshooting

* "no Gemini API key": paste it in the AI tab and press Save settings.
* "refused the request (403/404)": the key or the model name is wrong; press Test connection and pick a model from its list.
* "busy or the free limit is used up": wait a minute, or choose `gemini-3.5-flash-lite`.
* Ollama "could not reach the model": Ollama is not running (start it) or the model is not downloaded.
* The Windows firewall or antivirus may ask about the exe: it is unsigned.


---

# PC Remote (original manual)


Phone sends text → Supabase → PC app displays it and acknowledges → phone shows "Received by PC".
The PC app never runs message text as a command. The only things that can happen are a fixed list of actions
(`screenshot`, `volume:0-100|up|down|mute`, `mouse:X,Y`, `click[:right|middle|double]`, `enter`, `select:all`, `copy`, `paste:<text>`, `keys:<shortcut>`, `display:info`, `fs:...` folder listing, `extract:...` unzip into a saved folder, `dest:...` saved folders, `fetch:...` send a file to the phone, `stream:...` live view, `lock:...` local input lock, `cursor:...`, `name:...`, plus the v0.13 ones below),
and only when the **entire** message is exactly one of them. `paste:` text is only ever placed on the clipboard and pasted with Ctrl+V; it is never run as a command.

## 1. Supabase (once, for everybody who will use the app)
Create ONE project, open **SQL Editor**, run `supabase/setup.sql` (a fresh project needs nothing else). Copy the **Project URL** and the
**publishable key** (Project Settings → API; the new short `sb_publishable_...` key is best because it makes a small QR code).
Put both in `pc/project_config.py` **before building**. That is the only place a Supabase address is ever typed: the people who then use
the app never see it (the phone learns it from the QR code). If you leave the file empty, the PC app shows two boxes in **Settings** instead.

## 2. Build both apps with GitHub Actions
Push this folder to a GitHub repo. Go to **Actions** and run (or just push):
- **Build PC exe** → download artifact `PCRemote2-exe` → `PCRemote2.exe` (standalone, no Python needed).
- **Build Android APK** → download artifact `PCRemote-apk` → `app-debug.apk` → install on the phone.

No secrets are needed for either build. (Local exe build: run `pc\build_exe.bat` on Windows with Python installed.)
The phone app has its own QR scanner (`QrScan.kt`: full-screen camera, no Google Play services). It uses one small library, ZXing's QR decoder (`com.google.zxing:core`, declared in `android/app/build.gradle.kts`); Gradle downloads it. The first scan asks for the camera permission; the camera is only on while the scanner is open.

## 3. Use (every person, their own PC and phone)
1. Run `PCRemote2.exe`. Windows SmartScreen may warn because the exe is unsigned: **More info → Run anyway**.
2. **Pairing** tab: the first time, pick a username and password. Press **Create pairing code**: a QR code and a long text appear.
3. Phone app: **Pairing** → create the phone's own username and password the first time → **Scan code** and point it at the PC. (Or paste the long text and tap **Connect**.)
4. Type text and tap **Send** (or the quick buttons). It appears on the PC within ~2 seconds, and the phone flips to ✔✔.

## Notes / limits (MVP)
- Works over the internet; phone and PC can be on different networks.
- The PC checks for messages every 2 seconds (polling, not Realtime) — chosen because it is the most reliable thing to build.
- Security is basic: the secret room code of your PC (40 random characters since v0.15) is what separates your messages from everybody else's. Anyone who has it can control your PC, so it is never shown: the QR code holds a one-time token instead (see v0.15 below). Config (including the key) is stored in plain text on both devices.
- "New secret key" on the PC unpairs every phone (and wipes what was stored on the server for the old code).

## PC quick-action icons
The toolbar at the top of the PC app has icons for screenshot, display info, open screenshots folder, mute, and a volume slider.
They call the same `execute()` function as phone messages (see `ACTIONS` in `pc/pc_app.py`), so both always behave the same.
To add a feature: write one `act_xxx(arg)` function and add it to `ACTIONS`.
- Screenshots are saved to `%APPDATA%\PCRemoteMVP\screenshots` first. Sending to the phone is a separate step, so a screenshot still works with no phone or no internet; the log just shows a "Not sent to phone" warning.
- After saving, the PC uploads a phone-sized copy (max 1280 px wide) to Supabase; the phone downloads it. The newest 3 per pairing are kept on the server, so a phone that was offline still gets the latest one when it opens.
- "Run commands from phone" (⚙ settings) turns phone-triggered actions off. Messages already waiting when the app starts are shown but never run.
- Volume uses Windows media keys (2% per press), so `volume:N` is accurate to about 2%.

## Moving the mouse
- PC: second toolbar row: `X`, `Y`, a `%`/`px` switch and ▶. Phone: the same thing sends `mouse:37.52%,61.07%`.
- Command forms: `mouse:50%,50%`, `mouse:960,540`, or mixed (`mouse:960px,25%`). `0,0` is the top-left of the whole desktop (all monitors), the same area the screenshot covers. Values past the edge stop at the edge.

## Clicking
`click` (left), `click:right`, `click:middle`, `click:double`. A click happens at the pointer's **current** position, so send `mouse:X,Y` first.
On the PC, the **Click** and **Right-click** buttons wait **3 seconds** and then click at wherever the pointer is, so you have time to move it onto the target
(phone-sent clicks are immediate). Presses are ignored during the countdown and for 2 s after, so a pointer left over the button can't loop.
If a click is reported as done (`✔ Left-clicked at x, y`) but nothing happens, the target is probably an admin/elevated window (Windows blocks clicks into those): run the PC app as administrator.

## Phone app layout
The screenshot box is fixed in the middle and never scrolls away. Take a screenshot (button), tap/drag on it to place the red pointer, check it, then press **Move PC mouse here**.
With no screenshot yet, tapping the box asks you to take one first. The last screenshot is remembered on the phone.

## Upgrading an existing setup
Run these once in the Supabase SQL editor (new installs: `setup.sql` already includes both), then rebuild/reinstall both apps:
- `supabase/upgrade_screenshots.sql` (screenshots to the phone)
- `supabase/upgrade_clipboard.sql` (copied-text sync, and messages up to 20,000 characters instead of 1,000 so long text can be pasted)
- `supabase/upgrade_v015.sql` (pairing by QR code, `forget_room`, message tidy-up; see v0.15 below)
- `supabase/upgrade_fs.sql` (the phone's **Files** screen: folder and file-name listings, saved extract folders). **Run it again if you ran an older version**: it is safe to repeat and the newer one also keeps the pushed folder and saved folders from being pruned

All are safe to run again. Without the clipboard one, everything else keeps working; short pastes work, long ones are refused with a message saying what to run. Without `upgrade_fs.sql` only the Files screen is affected (it says what to run).

## Text: paste, select all, copy
**Commands** (the PC runs a message only if the whole message is exactly one of these; anything else is just displayed):
`select:all` (Ctrl+A), `copy` (Ctrl+C), `paste:<text>` (puts the text on the PC clipboard and presses Ctrl+V), plus the existing `click:double`.
They act on **whichever window has focus on the PC**, so put the pointer on the right window and click first. `paste` keeps the text exactly as sent (capitals, spaces, new lines).

**Phone, portrait:** one slim row under the quick buttons: `^A` select all · `^C` copy · `×2` double-click · **[tiny text strip]** · `✎` edit · `Copy` · `Paste`.
**Phone, landscape:** a second icon column with the same tools, and a one-line chip (tiny font, top-left corner of the screenshot) showing the text. Tap the chip or the strip to edit.
- The strip shows the text the PC last copied (truncated, 8 sp font), updated about every second. Copying on the PC with Ctrl+C anywhere, or tapping `^C` on the phone, both end up here.
- `✎` opens a full-screen editor so you can read and change all of it; **Done** goes back to the tiny strip. The editor also has **Paste on PC**. To paste text you typed yourself, tap `✎`, type, then **Paste on PC**.
- `Copy` puts the text on the phone's own clipboard. `Paste` pastes the text on the PC (it uses exactly the same `paste:` message as everything else).
- While the editor is open, text the PC copies is ignored so it can never replace what you are typing.
- Texts over 20,000 characters are not shared or pasted.

**PC:** a "Select all" and "Copy" button (3-second delay so you can click into the target window first), a "Double-click" button, and the **Share copied text with phone** checkbox.

**Privacy of copied text:** while the checkbox is on, every text you copy on the PC is uploaded to your Supabase project (only the latest copy is kept, overwritten each time) and anyone holding the pairing string could read it. Text copied before the app started is not shared. Copies marked private by their program (password managers do this) are skipped, but not every program marks them: **turn the checkbox off when handling passwords or anything sensitive.**
Pasting replaces the PC's clipboard with the pasted text (the previous clipboard content is not restored).

## Landscape mode (phone)
The **Landscape** button turns the phone sideways, goes full screen and hides everything except the screenshot (drawn as large as it fits, with its true shape) and a slim icon column:
✕ leave, 📷 screenshot, ➤ move the PC mouse to the pointer, 👆 click, R right-click, ○/● pointer size. The Back button also leaves the mode.

**Joystick.** Touch anywhere on the screenshot and a white, see-through joystick appears under your finger. Push it in any direction and the red pointer moves that way,
at a speed proportional to how far you push (a small push = slow and precise, full push = fast; a tiny dead zone stops a resting thumb from drifting it).
Lift your finger and the joystick fades out after about 3 seconds of not being touched; touching again anywhere summons it at the new spot.
The first touch with no pointer yet starts the pointer in the middle. The pointer stops at the screenshot's edges. Then use ➤ to move the PC mouse and 👆 to click.
In portrait mode nothing changed: tap/drag the screenshot to place the pointer directly.

**Dot pointer.** The ○ button switches the big ring-and-crosshair pointer to a small dot (red centre, white ring, dark outline so it shows on any background); ● switches back.
It is only applied in landscape mode (portrait always shows the big pointer) and is remembered until the app closes.

Feel and sizes are constants at the bottom of `ScreenshotView` in `MainActivity.kt` (`MAX_SPEED_DP_PER_S`, `DEAD_ZONE`, `HOLD_MS`, `STICK_RADIUS_DP`, `DOT_*_DP`).

## Text templates (phone, in the full-screen text editor)
Saved blocks of text with blanks. Open the editor (tap the text, or the ✎ button); it has two extra buttons under the top row:
- **Save as template:** type the text (or paste it), write **`(var)`** wherever a value should be filled in later, tap **Save as template**, name it, **Save**. Saving under an existing name asks before replacing it.
  ```
  git add -A
  git commit -m "(var)"
  git push
  ```
  You can use as many `(var)` as you like. Optional: `(var:commit message)` shows that name in the form instead of "Variable 1 of 2", and the same name used twice is asked once and filled in everywhere.
- **Templates:** lists the saved templates (with how many variables each has). Tap one: a form asks for every variable (it shows the line the blank is in, so you know what it is for). Tap **Paste** and the finished text is put into the text box at the cursor (replacing any selected text). Then use **Paste on PC** as usual. A template without variables is put in right away.
- Press and hold a template for **Load into the text box (to edit it)** or **Delete**. To change one, load it, edit, and Save as template with the same name.
Templates are kept in the app's private storage and survive restarting the app.

## Look and feel (v0.11)
**Phone, portrait** - one thumb-friendly screen:
- **Top:** app name and whether you are paired (green/red dot), plus *Landscape* and *Pairing* (the pairing form opens in a card and also shows the app version).
- **Middle:** the screen in a rounded box that takes all spare height. Floating on it: the screenshot status light with the size and time of the last screenshot (tap it for details), the pointer position, and the blue **Screenshot** button. Tap the screen to place the pointer.
- **Under it:** **Move PC mouse here** and **Click**, then a row of chips you can swipe sideways: Right-click, Double-click, Enter, Select all, Copy on PC, **Volume** (a slider; the PC changes when you let go), Display info.
- **Clipboard card:** text copied on the PC (or typed here). **Edit**, **Copy to phone**, **Paste on PC**.
- **Activity line:** the last thing sent (✔ sent, ✔✔ received by the PC). Tap it for the raw message box and the full log, which no longer take space on the main screen.
- **Bottom navigation:** Remote | Files.
- Follows the phone's **light or dark** mode (including the status and navigation bars).
**Phone, text editor and Files screen** use the same buttons and colours; in the Files screen the file filter and the zip target are drop-down menus instead of fixed boxes.
**PC window** - flat light theme with four blocks: the header (name, version, connection status, Settings), cards for *Screen and sound*, *Mouse* and *Keyboard and clipboard* with labelled buttons (the blue one is the main action of each card), and the tabs *Activity log* (with a Clear button) and *Files*. The 3-second countdown for delayed clicks and keys appears as an orange banner in the header only while it counts. Settings are grouped into *Connection* and *What the phone may do*.

## App icon
A blue rounded square with a monitor and a mouse pointer on it.
- **Phone:** launcher icon in all sizes. On Android 8+ it is an *adaptive* icon (so it takes the shape your launcher uses), and on Android 13+ there is also a one-colour version for themed icons. Android 7 uses the plain pictures in `res/mipmap-*`.
- **PC:** the same picture in the window's title bar and taskbar and as a small logo in the header (embedded in `pc/app_icon.py`, so the exe needs no extra file). The exe file itself gets `pc/icon.ico` (both build scripts pass `--icon`).
- `assets/icon-512.png` is the full-size picture, e.g. for a store listing or a shortcut.

## Enter key
`enter` presses the Enter key in whichever window has focus on the PC. Phone: the **Enter ⏎** chip in the row of chips under the Move / Click buttons (portrait), or the ⏎ icon in the second icon column (landscape).
PC: an **Enter** button in the *Keyboard and clipboard* card (3-second delay, like the other keyboard buttons, so you can click into the target window first).

## Files: share a folder from the PC, browse it on the phone
The folder structure is **sent from the PC**; nobody types a path on the phone.
The PC reads folder and file **names** (plus file sizes) with Python's `os.scandir`. It never opens, copies or sends a file, and it never starts a terminal or runs any command for this.
Switch the phone's follow-up requests off with "Let the phone browse folders" in the PC's settings (⚙).

**On the PC** - new **Files** tab next to **Log**
1. Click **Choose folder & send to phone** and pick a folder (e.g. `C:\Users\Name`). The PC reads the folder tree below it (2 levels deep) and sends it to the phone.
2. The same tree is shown in the Files tab (folders; files appear under a folder once the phone has refreshed it). **Send again** re-sends it; **Include hidden** adds hidden/system folders (AppData, `$Recycle.Bin`... stay out by default).
3. That one folder is the only place the phone can ever look: requests for anything outside it are refused by the PC. The choice is remembered, so it still applies after restarting the PC app.

**On the phone** - Files tab (next to Remote)
1. Open the Files tab: the folder the PC sent appears by itself within a few seconds. **Folders ▾** lists every folder received so far.
2. Tap a folder to open it as the next column to the right. Columns 1 and 2 are sidebars, column 3 takes the rest of the screen. A 4th column squeezes the oldest into a thin vertical strip with the folder name written upwards; tap a strip to jump back. The Back button closes the newest column.
3. Folders not read yet are fetched when you open them (always one level ahead, so the next tap is instant).
4. **Files:** the **↻** at the top of a column asks the PC for the file names (with size) of that one folder, and its folder names again (in case new folders appeared). Files are never fetched automatically.

**Filters and order (phone):** the drop-down at the top of the Files tab filters the *files* shown (All files / PDF / ZIP / Videos / Images / Other); folders always show. Everything is sorted by modified date, newest on top (folders first, then files; each file shows its size and date). The choice is remembered.

## Extract a zip into a saved folder
Only `.zip` files are supported (password-protected zips are refused). Files are extracted **straight into** the saved folder and **overwrite** files that already exist there (that is how you update a folder). Each file is written to a temporary `.part` file and then swapped in, so a failure (for example a file that is open in another program) never leaves a half-written file; the result then says how many files could not be written. Any entry whose path would land outside the target folder is ignored.

**On the PC** (Files tab, panel on the right)
1. **Add folder...** saves a destination folder. The list is kept permanently in the config file, so it is still there after restarting. **Remove** deletes one from the list.
2. Click a folder in the tree: its files appear under it (newest first; this is a local look, nothing is sent to the phone). Click a `.zip`, click one of the saved folders, click **Extract selected zip**. It runs in the background; the Log says when it is done.

**On the phone** (Files tab)
1. The saved folders are sent from the PC by themselves (whenever you add/remove one, and each time the PC app starts).
2. Open a folder, tap the **↻** to load its files, tap a `.zip` (it turns blue). A bar appears at the bottom: pick one of the saved folders in the drop-down and tap **Extract**, then confirm. The PC unzips it and the result ("Extracted 12 file(s) ... ") shows in the status line and a toast.

**What is sent (plain text, like the other commands):** `extract:<request id>|<saved folder path>|<zip file path>`, e.g. `extract:a1b2c3d4e5|D:\Unzipped|C:\Users\Name\Downloads\photos.zip`. The PC accepts it only if the zip is inside the shared folder **and** the target is exactly one of the PC's saved folders, so the phone cannot make the PC write anywhere else. Switch phone-triggered extraction off with "Let the phone extract zip files" in the PC's settings (the PC's own button always works). The `|` is used instead of `:` because both paths contain colons.

**Remembered:** everything the phone receives is kept in a private file in the app (`fs_tree.json`) with which folders you had open, so it all returns after restarting the app. Refreshing a folder keeps what the phone knows about unchanged subfolders. Pairing with a different PC clears it.

**Limits:** at most 2,000 folders per tree answer and 2,000 folders / 3,000 files per ↻ (the status line says "cut"). Junctions/links are listed but not entered. A phone refresh takes a few seconds; no answer after 60 s shows a message.

**Protocol (for reference):** the PC button sends the tree under the fixed request id `push` (`put_fs`); the phone checks `fetch_fs('push')` while the Files tab is open and ignores one it already has (by its `stamp`). Phone refreshes use `fs:tree|list:<id>:<levels>:<hidden>:<folder>` as an ordinary message, answered under that id. Only the newest 20 answers per pairing are kept on the server.

## v0.18: control one PC from another PC

**Set up (once per PC pair).** On the PC you want to control (the *host*): Pairing tab -> create a pairing code and copy the long text. On the PC you sit at (the *controller*): new tab **Control a PC** -> paste the text -> **Add this PC**. Then select it and press **Connect**.
Both PCs need this version, and the same Supabase project as before (nothing new to run in Supabase). The host has a tick box *Allow another PC to see and control this PC* (on by default; it only answers PCs paired with it).

**The remote window.** The other PC's whole screen (task bar included) fills yours. The only thing drawn on top is a small round menu icon: drag it anywhere, click it for the menu.
- *Send my keyboard to the other PC*: while on, nothing you type does anything on this PC; every key, Win key and Alt+Tab included, goes to the other one. **Ctrl+Alt+Shift+R** switches it on/off from the keyboard.
- *Lock the other PC's own keyboard and mouse* for 15 min ... 4 hours or until you unlock it (your own input keeps working).
- *Send a key combination the keyboard cannot* (Ctrl+Shift+Esc, Win+L...), *Picture quality* (smooth / balanced / sharp), *Full screen*, *Disconnect*.
- Ctrl+Alt+Del can never be sent (Windows does not allow any program to do that).
- On-screen move/click/drag buttons are not shown (the other PC has real ones). They come with the second delivery, switched off by default and hidden behind the same icon.

**Two ways to connect - switch whenever you like.** *Live* (default) is real time through Supabase Realtime. *Classic* is the original principle, the same one the phone uses: commands go through the database and the other PC picks them up about every 2 seconds, and the picture is its live view. Choose it in the Control a PC tab, or switch while connected from the menu icon (*Connection type*). In Classic a click arrives after up to ~2 s, a drag is sent as one move, the wheel becomes arrow-key presses and typed keys are sent in short batches as shortcuts. The phone keeps using Classic. The tick box on the controlled PC switches off the *live* connection only; Classic needs nothing extra.

**Lock this PC (Remote tab).** *Lock this PC now* locks the keyboard and mouse straight away, whether or not anything is controlling it, for 0-240 minutes (0 = until you unlock). The old *Give the PC back after ... seconds* now goes up to 14400 s (4 hours). Your secret unlock keys always end any lock, and the phone's Tools tab can set the same longer limit. Phones and other PCs keep working while the lock is on.

**Limits to know.** The picture and input travel through your Supabase project's *Realtime* channel: not end-to-end encrypted, about 100 messages a second and ~250 KB per message at most, and the free plan's 2 million messages a month is roughly 40 hours of use. Needs **Pillow** on the controller (included when you build with build_exe.bat; **add `pillow` to your GitHub workflow's pip install line** too). Not yet in this version: file / zip / clipboard panels, drag and drop and the Quick bar inside the remote window (delivery 2).

## v0.17: drag and drop, git from the phone
**Drag and drop** (portrait and landscape). Put the pointer where the thing is, then tap **Drag** (landscape: the ✥ icon): a blue dot stays there and the pointer turns blue. Move the pointer to where it should go (finger or joystick: the chip under the screenshot switches between them, in landscape too via press-and-hold) and tap **Drop**. The pointer turns normal again and the path is drawn in blue, but **nothing is sent yet**: you can still shift the drop spot by moving the pointer, then tap **Send drag**. **Cancel** (or Press-and-hold → *Cancel the drag*) stops at any point.
- Path: *straight line* (default) or *follows my pointer* (the route you moved the pointer along is replayed). Change it with the chip under the screenshot or by pressing and holding the Drag button; it is remembered.
- PC command: `drag:X,Y>X,Y[>X,Y…]` (percent or pixels). The PC presses the left button at the first point, moves along the path in small steps and releases at the last one. The button is always released, even if something goes wrong halfway. Counts as "phone is operating the PC" (input lock, overlay) like the mouse.
- Some apps need a moment to accept a drag (they ignore a press that moves immediately). The PC holds still for ~0.1 s before moving and before letting go.

**Git add / commit / push from the phone.** Files tab → press and hold a **folder** → *Git: add, commit & push…*. The PC (using its own `git` and the login it has already saved, the same way VS Code does; no terminal window needed) is asked what changed; the phone shows the branch, remote, changed files and a commit message box; then **Commit & push**, **Commit only** or **Push** (when only unpushed commits exist).
- Needs Git installed on the PC and the repository logged in once (push from VS Code or a terminal one time so Windows saves the login). Prompts are switched off, so a missing login produces a clear message instead of hanging.
- Safety: only folders inside the folders shared on the Files tab; only that folder's files are staged (`git add -A -- .`); never force-pushes, never pulls or rewrites history; secrets-looking files (`.env`, keys, `id_rsa`…) are flagged in red before you commit. A rejected push (the remote has newer commits) is explained; resolve it on the PC. On/off switch: PC Settings → "Git commit and push".
- Commands: `git:status:<id>:<folder>` and `git:run:<id>:<push|commit|pushonly>:<folder>|<message>`. Answers come back through the same channel as folder browsing (needs `supabase/upgrade_fs.sql`, already part of `setup.sql`).
- Tests: `tests/test_git.py` runs against real repositories with a local "remote".

## v0.16: fresh start (new identity), Quick bar, lid closed
**New identity, no leftovers.** This version is a different app as far as Windows and Android are concerned, so it can sit next to the old one and they never mix:
PC settings folder `%APPDATA%\\PCRemote2` (the old `PCRemote` folder is simply not read), start-with-Windows entry and single-instance lock `PCRemote2`, exe `PCRemote2.exe`,
Android package `com.example.pcremote2` (named "PC Remote 2"; installs beside the old app instead of replacing it) and the pairing text starts with `pcr2.` (the old format is refused with a clear message).
The server written in `pc/project_config.py` now **always wins** over anything saved on the PC: if a saved copy points somewhere else, the old room and phone list are dropped on start.
The old classic `url|key|room` pairing string is gone. Uninstall the old phone app and delete the old exe/folder whenever you like; nothing here reads them.

**Quick bar** (floating button on the PC and on the phone). Run `supabase/upgrade_v016.sql` once (or use a fresh `setup.sql`, which includes it).
- PC: hover the round ⚡ button → one icon per group drops down (scrolls after 6); click a group → its shortcuts open sideways. Drag the button anywhere. Right-click a shortcut: open / rename / automatic name again / remove; right-click the button or **+**: add the link you copied, a folder, a terminal in a folder, hide the bar. Everything is also in the new **Quick bar** tab, where you can bring a hidden bar back.
- Phone: tap the ⚡ button (drag to move). At the top: **PC | Phone** (PC = a tap makes the PC open it; Phone = links open on the phone, the PC is not involved) and **✕** (hide the bar completely). Long-press a shortcut for rename / remove / open on the PC or phone. **+** adds a link (prefilled from your clipboard), a folder path or a terminal. In the Files tab, long-press a folder → *Add to the Quick bar*. Bring a hidden bar back in the **Tools** tab (switches for the phone bar and the PC bar, and one button that opens both).
- The phone and PC bars hide separately. *Open the Quick bar* (PC tab button or phone button) shows both; the phone's open button also tells the PC, and the PC's tells the phone (the phone app has to be open).
- **Groups and names** are worked out by the PC and the phone from the same saved list with the same code, so they always agree. Links are grouped by website without `www.`; when a group has several links the part they all share goes into the group's title (`github.com/Forinite`) and each shortcut's name is what is left (`pc-mobile actions`, `syncplay actions`, `stopwatch`). Add the bare `github.com` and it becomes the group title, the others' names grow to `Forinite pc-mobile actions`… . A name you type yourself is never changed; **Automatic name** takes it back. Same names get a number; two folders with the same name get their parent folder in brackets.
- Icons are a coloured letter (colour from the website name, always the same) and a folder / terminal symbol. No website icons are downloaded.
- The phone bar lives inside the app (it is not drawn over other apps). Shortcuts are stored on the server under your secret room code like everything else. At most 100.
- Tests: `python tests/test_quick.py` checks the grouping against `tests/quick_golden.txt`; the phone code (`QuickNames.kt`) is checked against the same file.

**Laptop lid.** Remote tab → *Sleep* → "Keep running with the lid closed" (or the phone's Tools tab). It sets Windows' "when I close the lid" action to *Do nothing* for the current power plan (plugged in and on battery) and puts the old setting back when you untick it or close the app (if the app is killed instead, set it back in Control Panel → Power Options → *Choose what closing the lid does*).
Be aware: with the lid closed and no external monitor the screen is off, so screenshots / live view can be black; a closed laptop in a bag gets hot; some work PCs have a policy that refuses the change (the Activity log says so).

## v0.15: one shared Supabase project, QR pairing, accounts, new PC layout, several shared folders
**Pairing by QR code.** The PC makes a one-time token and stores it on the server (`create_pair_offer`). The QR code (and the long text under it, which says the same thing) contains
the server address, its public key and that token, and nothing secret that lasts. The phone sends the token to the server (`redeem_pair_offer`), which answers with the PC's room code
once and then forgets the token. A code works once and only for 10 minutes, so a photo of an old QR code is useless. The PC watches (`pair_offer_state`) and shows "Paired with <phone>".
The long text starts with `pcr1.`; phones with the old app (before v0.15) still use the classic `url|key|room` string (Pairing tab → **Older phone app**).

**Accounts.** Both apps ask you to create a username and password the first time you open **Pairing**; that password is required each time to make a pairing code (PC) or to open the
Pairing section (phone). They are checked on the device itself (PBKDF2-SHA256, salted) and are **never sent to the server**, so there is nothing to sign up for and nothing to leak from it.
The PC's Pairing tab locks again when you leave it or after 10 minutes; five wrong passwords make it wait. "Forgot password" cannot recover anything: it removes the account and
makes a new secret key, so you pair again. The username is also used as the name tag of the remote cursor.

**Many people, one project.** Everyone is kept apart by their own room code. The tables are locked: the apps can only call the SQL functions, which need the room code, and nobody can list
rooms. Old messages are removed as new ones are sent; "New secret key" calls `forget_room`, which deletes everything stored for the old room. For an existing project run
`supabase/upgrade_v015.sql` once (safe to repeat); a brand new project only needs `setup.sql`. Known limit: the publishable key is public by design, so a stranger could still create junk
rooms (it costs you storage, not anyone's privacy). If that ever happens, use Supabase's rate limits or ask for a stricter design.

**PC layout.** The window now has tabs: **Control** (screen, mouse, keyboard, clipboard), **Remote** (lock, cursor, live view, idle overlay, sleep), **Files**, **Zips**, **Pairing**, **Settings** and
**Activity**. Control, Remote, Pairing, Settings and the side column of Files scroll with the mouse wheel, so nothing is ever below the edge of a small window. Long labels wrap instead of being cut off.

**Several shared folders (fixes "outside the folder shared by the PC").** The phone remembers every folder you ever sent it, but until now the PC only allowed the newest one, so an older
folder (for example Desktop after you shared Downloads) was refused. The PC now keeps a list: **Choose folder & send** adds to it, **Stop sharing** removes one, and the error message
names the folders that are shared.

## v0.14: shortcuts, saved folders from the phone, start with Windows, input lock, copy path, files to the phone, live view, remote cursor

**Upgrade the database first:** run `supabase/upgrade_v014.sql` once in the Supabase SQL editor (new installs: `setup.sql` already has it; safe to run again). Then update both apps. Only *Live view* and *Get file* need it; everything else works without it.

**Keyboard shortcuts.** Phone: the **⌨ Shortcuts** chip (portrait) or **⌨** (landscape, second column) opens a sheet with built-in groups (Undo, Redo, Save, Find, New/Close/Reopen tab, Alt+Tab, Alt+F4, Win+D, arrows, Esc, Task Manager, Win+Shift+S...). **＋ Add a shortcut** builds your own: tap Ctrl / Shift / Alt / Win, type a key (`t`, `f5`, `tab`, `delete`, `down`...), name the button, **Try it**, **Save**. You can also type a whole sequence such as `ctrl+k ctrl+c` or a repeat such as `down*5`. Press and hold one of your own to delete it. PC: a **Shortcut** box + **Press** in the *Keyboard and clipboard* card (3-second delay).
Command: `keys:ctrl+shift+t` (several separated by spaces, `*N` repeats, max 100 presses). The PC only presses keys from its own fixed list. Windows never lets any program press **Ctrl+Alt+Del** or **Win+L**.

**Saved extract folders from the phone.** The bottom bar of the Files tab is now always there once a folder is shared. Its drop-down lists the saved folders plus **＋ Add "<the folder you have open>"** (the newest column) and **－ Remove "<chosen>"**. **Extract** only appears when a `.zip` is selected. You can also press and hold any folder > *Add as a saved extract folder*. Commands: `dest:add:<id>|<folder>`, `dest:remove:<id>|<folder>`. The phone can only add folders **inside the shared folder**; the PC's settings switch *Extract zip files* also covers this.

**Start with Windows.** PC Settings > *This PC* > **Start PC Remote when Windows starts** (on by default; the log says so the first time). It adds one entry under `HKCU\...\CurrentVersion\Run` (no admin rights) pointing at the exe you are running, with `--minimized` so it opens minimized in the taskbar. If you move or update the exe, just run the new one once and the entry follows it. A second copy can no longer be started by accident (it would run every phone command twice).

**Lock this PC's keyboard and mouse while the phone controls it.** PC: *Remote control* card, or phone: Tools > *Remote control*. Once armed, the lock starts with the first phone command that operates the PC (mouse, click, keys, paste, Enter...) and ends by itself after *N* seconds without such commands (default 120, 10-3600).
How it works (better than locking between commands): Windows marks every key press and mouse event made by a program as *injected*. Low-level keyboard/mouse hooks (no admin rights) let injected events through (the phone's commands) and swallow the real ones from the physical keyboard and mouse, so there is no gap at all. Pressing a key at the PC shows a bar at the bottom of the screen: *"This PC is being controlled from a phone... You pressed: K"*.
**Getting control back at the PC:** the secret **Unlock with** keys in the *Remote control* card (default `ctrl+alt+shift+u`; change it and keep it to yourself). That unlocks and switches the lock off until re-armed. **Ctrl+Alt+Del always works** (Windows does not let any program block it), and closing the app ends the lock. Commands: `lock:on` (arm and lock now), `lock:off`, `lock:idle:<seconds>`.
Limits: windows running *as administrator* still receive real input while the app is not elevated (run the app as administrator if that matters); the sign-in / Ctrl+Alt+Del screens are never affected.

**Copy a folder's path / cd.** Files tab: press and hold a folder (or a column's title): *Copy path* (`C:\Users\Forinite\Desktop\pc-software\pc-remote-mvp`), *Copy `cd /d "..."`* (Command Prompt, also changes drive), *Copy `cd "..."`* (PowerShell), or *Run the cd on the PC now* (pastes it + Enter into the focused window). Press and hold a file: *Get this file*, *Copy path*.

**Files from the PC to the phone.** Files tab: tap a file (refresh ↻ first to list files), then **⬇ Get** (or press and hold > *Get this file on the phone*). The PC checks it is inside the shared folder and at most 50 MB, then uploads it in 512 KB pieces; the phone downloads each piece as soon as it is there, checks the SHA-256 and saves it in **Downloads/PC Remote** (Android 10+; older phones: the app's own Downloads folder). A dialog offers **Open**. The pieces are deleted from Supabase afterwards; entries are kept a day. Command: `fetch:<id>|<file>`. PC switch: Settings > *Send files to the phone*.

**Live view (separate from screenshots).** The screen box has a **📷 Shot | 🎥 Live** switch (landscape: the 🎥 / ■ button). Screenshot mode is exactly as before. In Live mode the PC captures the screen with Windows' own scaler and JPEG encoder (StretchBlt + GDI+, both built into Windows, so it is fast and needs no packages) and keeps one frame per pairing up to date in Supabase; the phone fetches the newest one about 6 times a second. Unchanged screens are not re-sent (just a tiny keep-alive every 4 s). **⚙ Low / Medium / High** sets the size and quality (640 / 960 / 1280 px wide). Switching back shows your last screenshot again.
Nothing streams unless Live is on: switching it off, leaving the app, or losing the connection stops it (the PC stops by itself 20 s after the phone stops looking). Expect a few frames a second (every frame makes a round trip through Supabase); Medium uses very roughly 0.2-0.5 MB/s while the screen is changing. The PC window shows *Live view: ON (... fps)*. Commands: `stream:on[:low|med|high]`, `stream:off`.

**Remote cursor.** While the phone is in control (a recent operating command, the live view, or the lock), the PC shows a blue pointer with a rounded tag next to it: the phone's **name** and the last command (e.g. *Forinite · Ctrl+Shift+T*, a 🔒 when locked). It follows the mouse, is click-through, and never takes the focus. With *Hide the normal pointer meanwhile* the Windows pointer is hidden and put back as soon as the remote cursor goes away (also at the next start if the app ever crashed, or by signing out). It also appears in screenshots and the live view, so you can see where the PC's mouse is. Set the name on the phone: Tools > *Remote control* > *Name on the cursor*. Commands: `cursor:on|off`, `name:<text>`.

## Idle overlay, keep-awake, zip upload, online/charging (v0.13)

**Upgrade the database first:** run `supabase/upgrade_features.sql` once in the Supabase SQL editor (new installs: `setup.sql` already has it). Then update both apps.

**Indicators.** Two small indicators show on the phone (under the app bar, and at the top of the Tools tab) and in the PC window: *PC online* (the PC reports to the server every 5 s; older than 20 s = offline) and *Charging / Plugged in / On battery / No battery* with the percentage.

**Idle overlay.** PC window > "Idle overlay and sleep", or phone > Tools tab. When on, a borderless always-on-top wallpaper covers the whole desktop (all monitors) after N seconds (default 15, 5-3600) with no keyboard/mouse use *and* no phone command. It clears when you touch the PC, and **before every phone command that needs the real screen** (screenshot, mouse, click, select all, copy, paste, enter), so screenshots always show the actual screen; it returns N seconds after the last such command. The default wallpaper is dark with a clock; "Choose image..." takes a PNG or GIF (shown centred, scaled by whole numbers; use a picture the size of your screen). Commands: `overlay:on`, `overlay:off`, `overlay:show`, `overlay:hide`, `overlay:delay:<seconds>`.

**Keep awake.** Uses Windows' own "I am in use" request (`SetThreadExecutionState`) from a small thread: no extra process, no fake key presses, and it disappears by itself when the PC app is closed or crashes. It stops the automatic sleep timer only (not the power button / lid / Start > Sleep). Because Windows' sleep timer starts counting from the moment you stop using the PC, the request has to be in place *before* it fires, so it is held the whole time the option is on instead of only "after a few minutes of inactivity". "Keep the screen on too" also stops the display from turning off. The setting is remembered across restarts. Commands: `awake:on`, `awake:off`, `awake:screen:on`, `awake:screen:off`.

**Zip upload (phone to PC).** Phone > Tools > "Send a zip..." (or Share a .zip from any file manager to *PC Remote*). Max 50 MB. The file travels through Supabase in 512 KB pieces with a SHA-256 check. The PC shows a banner and a log line, lists it in the **Zips** tab (with every earlier upload and its status), and you click *Download selected* / *Download all waiting*, or send `zip:download:<id>` / `zip:download:all` from the phone (tapping a file in the phone's list does this for you). Files are saved to `Downloads\PC Remote uploads` (changeable), never overwrite anything (`name (2).zip`), and are checked to be real zips; they are never opened or extracted. Feedback: PC banner + log + list status, and a message on the phone ("downloaded on the PC") plus the status in the phone's list. After a successful download the stored pieces are deleted from the server; list entries are kept 14 days (newest 50). Switch it off with "Download zip files uploaded from the phone" in the PC settings.

## Antivirus flags the PC exe
Folder sharing adds nothing that antivirus tools look for (no terminal, no commands, no file contents). If the exe is flagged, the usual reasons are that it is an unsigned PyInstaller one-file exe (a very common false positive) and that the app presses keys, moves the mouse, takes screenshots and reads the clipboard (it has to, that is what it is for).
Two ways around it:
- **Run from source:** install Python 3.10+ (with tcl/tk), then double-click `pc/run_from_source.bat`. No exe, no pip packages.
- Keep the exe but add an exception in your antivirus for it, or report it to the vendor as a false positive.

## Which version am I running?
- PC: the window title and the first line of the log show `v0.12 (build N)` and the feature list. `build dev` means a local run; CI builds show the run number. If you don't see Click / Right-click buttons, you are running an old exe: download the newest `PCRemote2-exe` artifact.
- Phone: "Version 0.12.N" under the title.

## Updating the phone app without uninstalling
Android only installs an APK over an existing app if it is signed with the **same key** and has a **higher versionCode**. The build now does both: it signs with the fixed key in `android/keystore/pcremote.jks` and sets versionCode from the GitHub run number.
**One-time step:** the APK you have installed now was signed with a different (random) key, so uninstall it once, install the new APK, and from then on every newer APK installs as a normal update (data and pairing are kept).
Security note: the keystore password is in `android/app/build.gradle.kts`. That is fine for a private repo and a personal phone; for a public repo, move the key to GitHub Secrets.

## Screenshot status dot (phone)
A tiny round light sits to the left of the "Screenshot ... received" line (portrait) and in the top-right corner of the screenshot (landscape; touches pass straight through it).
- **Yellow** - you asked for a screenshot and it has not arrived yet.
- **Green** - the phone received a screenshot.
- **Red** - it failed: the request could not be sent, the download failed, or nothing arrived within 30 seconds. Tap the dot (portrait) or the line next to it to see the reason (for example "the PC has not picked up the request").
- **Grey** - nothing requested yet, or the app has not been touched for 5 minutes.

## If copied text does not reach the phone
The PC app watches its clipboard and uploads every new text copy (Ctrl+C anywhere, or the phone's ^C). Check, in this order:
1. Run `supabase/upgrade_clipboard.sql` in the Supabase SQL editor (once). Without it the PC log says "Could not share copied text ... run supabase/upgrade_clipboard.sql" and the phone shows a toast.
2. The PC window must say **Connected**, and **Share copied text with phone** must be ticked.
3. Press **Send clipboard now** on the PC (third toolbar row). The log then says either "Copied text sent to phone" or the exact reason it was not sent.
4. Every reason for not sending is now written to the PC log (clipboard holds only an image, text marked private by a password manager, too long, clipboard locked by another program, ...). A locked clipboard is retried for about 3 seconds instead of the copy being dropped.

## v0.19 - Live on the phone (old look kept)

Tools -> **Connection**: the *Fast Live connection* switch. On: while the app is on screen it keeps one open Supabase Realtime connection to the PC, so buttons act at once and the Live view is a real stream (a small lightning mark shows next to LIVE). Off, or whenever the PC does not answer: Classic, the 2-second database way, exactly as before. The phone closes the connection when you leave the app. Needs the v0.19 PC app (commands from the live connection take the same road as polled ones). Free-plan Realtime allowance is about 2 million messages a month.

## v0.19 - update a project from a zip (PC "Projects" tab)

Register a project folder (a git repository) on the PC: **Projects -> Add project**. A project remembers the name of the **first folder inside its zips** (e.g. `pc-remote-mvp`) and a few **marker files** (so a different project with the same folder name is not mixed up). Switch it to **Automatic** and then, whenever a new zip whose first folder matches shows up:

1. the PC extracts it straight into the project folder (the first folder's name is dropped, `.git` is never touched, files are swapped in safely);
2. it asks for a **commit message** in a small window (it does not block anything; several can be open at once);
3. it commits and pushes (never forced, never pulled; the usual login on the PC is used).

Where zips come from: (a) any zip that **appears in the watched folder** (default: your Downloads folder; what is already there when the app starts is ignored); (b) a zip **the phone asks the PC to download**: the file *name* is recognised before the download finishes, so the message is asked at once and you can type it while it downloads; (c) **Use a zip now...** for one-off use (works even if the project is not Automatic). Several zips at once are handled in the order they arrived, one project at a time, each with its own message. A zip that does not match any Automatic project is ignored without a word. If the zip is identical to what is already there, nothing is committed.

Not at the PC? **Tools -> Project updates** on the phone sends the message (`autoupdate:msg:<text>` answers the oldest waiting update, `autoupdate:skip` uses "Update <project> from <zip>"). The PC settings row *If I do not type a commit message within N seconds* chooses between waiting (0, default) and using the default message.

Limits: files that were deleted in the new zip are not deleted from the folder (only added/overwritten); if the folder already had uncommitted changes they are included in the commit (the result line says so).

### Project updates from the phone

Tools -> **Project updates** (needs the v0.19 PC app): lists the PC's projects with an *automatic* switch each, every unfinished update (zip name, what it is doing), a **project chooser** per update (also for a phone-downloaded zip that matched nothing: it waits there until you pick a project), the **commit message** box with *Send message* / *Default* / *Cancel*, and **Add a project from a shared folder** (must be a git repository inside the folders shared from the PC). Underneath these are simple text commands answered by the PC: `autoupdate:status`, `msg:<text>` / `skip` (oldest waiting), `jmsg:<id>:<text>`, `jskip:<id>`, `cancel:<id>`, `target:<id>:<project>`, `auto:<project>:<on|off>`, `add:<folder>`.
