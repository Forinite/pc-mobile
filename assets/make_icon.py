from PIL import Image, ImageDraw
import math, base64, io, os

S = 1024
NAVY = (30, 58, 138, 255)
WHITE = (255, 255, 255, 255)

# ---- the artwork, in a 1024 x 1024 design space: a monitor with a mouse pointer on it ----
BEZEL = (225, 257, 600, 390, 46)          # x, y, w, h, corner radius
SCREEN = (261, 293, 528, 318, 24)
NECK = (475, 647, 100, 70)
BASE = (375, 717, 300, 50, 25)
K = 2.4
ARROW = [(0, 0), (0, 92), (21, 72), (35, 104), (50, 97), (36, 66), (64, 66)]
TIP = (462, 338)
POINTER = [(TIP[0] + x * K, TIP[1] + y * K) for x, y in ARROW]

def gradient_bg(size):
    top, bot = (59, 130, 246), (29, 78, 216)
    img = Image.new("RGBA", (size, size))
    px = img.load()
    for y in range(size):
        t = y / (size - 1)
        c = tuple(int(top[i] + (bot[i] - top[i]) * t) for i in range(3)) + (255,)
        for x in range(size):
            px[x, y] = c
    return img

def draw_art(img, scale=1.0):
    d = ImageDraw.Draw(img)
    def rr(box, fill):
        x, y, w, h, r = box
        d.rounded_rectangle([x * scale, y * scale, (x + w) * scale, (y + h) * scale], radius=r * scale, fill=fill)
    rr(BEZEL, WHITE)
    rr(SCREEN, NAVY)
    d.rectangle([NECK[0] * scale, NECK[1] * scale, (NECK[0] + NECK[2]) * scale, (NECK[1] + NECK[3]) * scale], fill=WHITE)
    rr(BASE, WHITE)
    pts = [(x * scale, y * scale) for x, y in POINTER]
    d.polygon(pts, fill=WHITE)

def master(size=1024, shape="square"):
    big = 2048
    bg = gradient_bg(big)
    draw_art(bg, scale=big / S)
    mask = Image.new("L", (big, big), 0)
    md = ImageDraw.Draw(mask)
    if shape == "round":
        md.ellipse([0, 0, big - 1, big - 1], fill=255)
    else:
        md.rounded_rectangle([0, 0, big - 1, big - 1], radius=int(big * 0.22), fill=255)
    out = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    out.paste(bg, (0, 0), mask)
    return out.resize((size, size), Image.LANCZOS)

root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
res = root + "/android/app/src/main/res"

# ---- Android legacy icons (Android 7 / 7.1) ----
for folder, px in (("mdpi", 48), ("hdpi", 72), ("xhdpi", 96), ("xxhdpi", 144), ("xxxhdpi", 192)):
    os.makedirs(f"{res}/mipmap-{folder}", exist_ok=True)
    master(px, "square").save(f"{res}/mipmap-{folder}/ic_launcher.png")
    master(px, "round").save(f"{res}/mipmap-{folder}/ic_launcher_round.png")

# ---- Android 8+ adaptive icon: vector foreground on a flat blue background (+ one-colour version for themed icons) ----
def v(x, y):
    f = lambda a: round((a - 512) * 0.105 + 54, 2)
    return f(x), f(y)

def rr_path(box):
    x, y, w, h, r = box
    x0, y0 = v(x, y); x1, y1 = v(x + w, y + h); rv = round(r * 0.105, 2)
    return (f"M{x0 + rv},{y0} H{x1 - rv} A{rv},{rv} 0 0 1 {x1},{y0 + rv} V{y1 - rv} A{rv},{rv} 0 0 1 {x1 - rv},{y1} "
            f"H{x0 + rv} A{rv},{rv} 0 0 1 {x0},{y1 - rv} V{y0 + rv} A{rv},{rv} 0 0 1 {x0 + rv},{y0} Z")

def rect_path(box):
    x, y, w, h = box
    x0, y0 = v(x, y); x1, y1 = v(x + w, y + h)
    return f"M{x0},{y0} H{x1} V{y1} H{x0} Z"

def poly_path(pts):
    p = [v(x, y) for x, y in pts]
    return "M" + " L".join(f"{x},{y}" for x, y in p) + " Z"

HEAD = '<vector xmlns:android="http://schemas.android.com/apk/res/android"\n    android:width="108dp" android:height="108dp"\n    android:viewportWidth="108" android:viewportHeight="108">\n'
fg = HEAD
fg += f'    <path android:fillColor="#FFFFFF" android:pathData="{rr_path(BEZEL)}"/>\n'
fg += f'    <path android:fillColor="#1E3A8A" android:pathData="{rr_path(SCREEN)}"/>\n'
fg += f'    <path android:fillColor="#FFFFFF" android:pathData="{rect_path(NECK)}"/>\n'
fg += f'    <path android:fillColor="#FFFFFF" android:pathData="{rr_path(BASE)}"/>\n'
fg += f'    <path android:fillColor="#FFFFFF" android:pathData="{poly_path(POINTER)}"/>\n'
fg += '</vector>\n'
mono = HEAD
mono += f'    <path android:fillColor="#000000" android:fillType="evenOdd" android:pathData="{rr_path(BEZEL)} {rr_path(SCREEN)}"/>\n'
mono += f'    <path android:fillColor="#000000" android:pathData="{rect_path(NECK)}"/>\n'
mono += f'    <path android:fillColor="#000000" android:pathData="{rr_path(BASE)}"/>\n'
mono += f'    <path android:fillColor="#000000" android:pathData="{poly_path(POINTER)}"/>\n'
mono += '</vector>\n'
os.makedirs(res + "/drawable", exist_ok=True)
open(res + "/drawable/ic_launcher_foreground.xml", "w").write(fg)
open(res + "/drawable/ic_launcher_monochrome.xml", "w").write(mono)
adaptive = ('<?xml version="1.0" encoding="utf-8"?>\n<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">\n'
            '    <background android:drawable="@color/ic_launcher_background"/>\n'
            '    <foreground android:drawable="@drawable/ic_launcher_foreground"/>\n'
            '    <monochrome android:drawable="@drawable/ic_launcher_monochrome"/>\n</adaptive-icon>\n')
os.makedirs(res + "/mipmap-anydpi-v26", exist_ok=True)
open(res + "/mipmap-anydpi-v26/ic_launcher.xml", "w").write(adaptive)
open(res + "/mipmap-anydpi-v26/ic_launcher_round.xml", "w").write(adaptive)

# ---- PC: window icon (embedded as text so the exe needs no extra file) + icon.ico for the exe itself ----
m = master(256, "square")
m.save(root + "/pc/icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
buf = io.BytesIO(); master(64, "square").save(buf, "PNG", optimize=True)
b64 = base64.b64encode(buf.getvalue()).decode()
lines = [b64[i:i + 100] for i in range(0, len(b64), 100)]
open(root + "/pc/app_icon.py", "w").write(
    '"""The app icon as a 64 x 64 PNG, embedded as text (made by the icon script; see README)."""\nICON_PNG_B64 = (\n'
    + "\n".join(f'    "{l}"' for l in lines) + "\n)\n")
os.makedirs(root + "/assets", exist_ok=True)
master(512, "square").save(root + "/assets/icon-512.png")
pass
print("done", len(b64))
