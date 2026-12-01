# PC Remote MVP

Phone sends text → Supabase → PC app displays it and acknowledges → phone shows "Received by PC".
The PC app does **not** execute anything. It only displays text.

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
"# pc-mobile" 
