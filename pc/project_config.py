"""The shared Supabase project that EVERY copy of this app talks to - fill these two in once, before you build.

With them filled in, nobody who uses the app ever sees or types a Supabase address: they create an account, press
"Create pairing code" and scan the QR code with the phone. The phone learns the address from the QR code itself,
so it needs no setting at all.

SUPABASE_URL  e.g. "https://abcdxyz.supabase.co"
SUPABASE_KEY  the project's anon / publishable key (Project Settings > API). It is meant to be public.
              Prefer the new short "sb_publishable_..." key: it makes a smaller, easier-to-scan QR code.

Left empty, the app shows the two boxes in Settings instead, so it also works with any project you type in there.
"""
SUPABASE_URL = "https://webxekmjvpjecqrkftfm.supabase.co"
SUPABASE_KEY = "sb_publishable_7QhxSlaTaSe_Yjq2evIpDw_f3Tla0Q7"
