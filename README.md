# PC Remote MVP

Phone sends text → Supabase → PC app displays it and acknowledges → phone shows "Received by PC".
The PC app never runs message text as a command. The only things that can happen are a fixed list of actions
(`screenshot`, `volume:0-100|up|down|mute`, `mouse:X,Y`, `click`, `display:info`), and only when the **entire** message is exactly one of them.

## 1. Supabase (2 minutes)
Create a project, open **SQL Editor**, run `supabase/setup.sql`. Then copy the **Project URL** and the
**anon / publishable key** (Project Settings → API). Nothing else needs configuring.

## 2. Build both apps with GitHub Actions
Push this folder to a GitHub repo. Go to **Actions** and run (or just push):
- **Build PC exe** → download artifact `PCRemoteMVP-exe` → `PCRemoteMVP.exe` (standalone, no Python needed).
- **Build Android APK** → download artifact `PCRemote-apk` → `app-debug.apk` → install on the phone.

No secrets are needed for either build. (Local exe build: run `pc\build_exe.bat` on Windows with Python installed.)

## 3. Use
1. Run `PCRemoteMVP.exe`. Windows SmartScreen may warn because the exe is unsigned: **More info → Run anyway**.
2. Paste the URL and key, click **Save and create pairing string**, then **Copy pairing string**.
3. Get that text to your phone (message it to yourself, etc.), paste it into the phone app, tap **Save pairing**.
4. Type text and tap **Send** (or the quick buttons). It appears on the PC within ~2 seconds, and the phone flips to ✔✔.

## Notes / limits (MVP)
- Works over the internet; phone and PC can be on different networks.
- The PC checks for messages every 2 seconds (polling, not Realtime) — chosen because it is the most reliable thing to build.
- Security is basic: the secret 16-character code from the PC app is what separates your messages from others. Anyone with that string can send to your PC, so don't share it. Config (including the key) is stored in plain text on both devices.
- "New code" on the PC unpairs the phone.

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
On the PC, the 👆 and R buttons move to the X, Y in the toolbar and then click there (a plain "click here" button would click itself, because the pointer is on the button).

## Phone app layout
The screenshot box is fixed in the middle and never scrolls away. Take a screenshot (button), tap/drag on it to place the red pointer, check it, then press **Move PC mouse here**.
With no screenshot yet, tapping the box asks you to take one first. The last screenshot is remembered on the phone.

## Upgrading an existing setup
Run `supabase/upgrade_screenshots.sql` once in the Supabase SQL editor (new installs: `setup.sql` already includes it). Then rebuild/reinstall both apps.

## Landscape mode (phone)
The **Landscape** button turns the phone sideways, goes full screen and hides everything except the screenshot (drawn as large as it fits, with its true shape) and a slim icon column:
✕ leave, 📷 screenshot, ➤ move the PC mouse to the pointer, 👆 click, R right-click. Tap the screenshot to place the pointer, ➤ to move, 👆 to click. The Back button also leaves the mode.
