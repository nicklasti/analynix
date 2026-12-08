"""Builds myapp/preview_assets/default.png: the logo above phone screenshots of the site.

Usage: python .github/make_default_preview.py FOLDER, where FOLDER/shots holds the phone
screenshots from a [screenshots] status run (phone-rankings.jpg, ...). Writes
FOLDER/previews/default-snapshot.png; copy it to myapp/preview_assets/default.png.
"""
import sys
from PIL import Image, ImageDraw, ImageFilter
S = sys.argv[1]
W, H = 1200, 630
BG, CARD = "#1f2d35", "#293b45"
img = Image.new("RGB", (W, H), BG)
d = ImageDraw.Draw(img)
d.rounded_rectangle((24, 24, W - 24, H - 24), radius=32, fill=CARD)

logo = Image.open("myapp/preview_assets/logo.png").convert("RGBA")
lh = 108
logo = logo.resize((round(logo.width * lh / logo.height), lh), Image.LANCZOS)
img.paste(logo, ((W - logo.width) // 2, 52), logo)

names = ["rankings", "stock", "calendar", "fundflows"]
colours = ["#5cb85c", "#7c9cec", "#b98cf5", "#f0ad4e"]
pw, gap = 236, 28
total = len(names) * pw + (len(names) - 1) * gap
x0 = (W - total) // 2
top = 200
ph = H - 24 - top + 40  # runs past the card's bottom edge
mask_card = Image.new("L", (W, H), 0)
ImageDraw.Draw(mask_card).rounded_rectangle((24, 24, W - 24, H - 24), radius=32, fill=255)
layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
for i, (name, colour) in enumerate(zip(names, colours)):
    if name == "calendar":
        # The timeline of reports, trimmed a little at the sides so it fills the frame.
        shot = Image.open(f"{S}/shots/phone-calendar-timeline.jpg").convert("RGB")
        crop_top, side = 0, 40
    else:
        shot = Image.open(f"{S}/shots/phone-{name}.jpg").convert("RGB")
        crop_top, side = 700, 0  # skip the menu at the top of each page
    width = shot.width - 2 * side
    height = round(width * ph / pw)
    shot = shot.crop((side, crop_top, side + width, crop_top + height)).resize((pw, ph), Image.LANCZOS)
    x = x0 + i * (pw + gap)
    y = top + (0 if i % 3 == 0 else -14)
    frame = Image.new("RGBA", (pw + 8, ph + 8), (0, 0, 0, 0))
    fd = ImageDraw.Draw(frame)
    fd.rounded_rectangle((0, 0, pw + 7, ph + 7 + 40), radius=26, fill=colour)
    m = Image.new("L", (pw, ph), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, pw - 1, ph - 1 + 40), radius=22, fill=255)
    frame.paste(shot, (4, 4), m)
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((x + 4, y + 12, x + pw + 12, y + ph + 60), radius=26, fill=(0, 0, 0, 110))
    layer = Image.alpha_composite(layer, shadow.filter(ImageFilter.GaussianBlur(14)))
    layer.alpha_composite(frame, (x - 4, y - 4))
clipped = Image.new("RGBA", (W, H), (0, 0, 0, 0))
clipped.paste(layer, (0, 0), Image.composite(layer.split()[3], Image.new("L", (W, H), 0), mask_card))
img = img.convert("RGBA")
img.alpha_composite(clipped)
img.convert("RGB").save(f"{S}/previews/default-snapshot.png", optimize=True)
