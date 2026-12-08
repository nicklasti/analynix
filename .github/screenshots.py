"""Takes phone and desktop screenshots of the live site into screenshots/.

Run by the status job when a commit message contains [screenshots]; the pictures are
uploaded as the run's "screenshots" artifact. Not used by the site.
"""

from pathlib import Path

from playwright.sync_api import sync_playwright

SITE = "https://nixreenr.com"
PAGES = {
    "home": "/",
    "rankings": "/rankings",
    "stock": "/overview?text=NVDA",
    "calendar": "/calendar",
    "fundflows": "/fundflows",
    "shortsqueeze": "/shortsqueeze",
}
OUT = Path("screenshots")
OUT.mkdir(exist_ok=True)

with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    for device, options in (
        ("phone", playwright.devices["iPhone 13"]),
        ("desktop", {"viewport": {"width": 1440, "height": 900}, "device_scale_factor": 2}),
    ):
        context = browser.new_context(**options)
        # Keep the "add to home screen" popup away.
        context.add_init_script("try { localStorage.setItem('installPromptDismissedAt', String(Date.now())) } catch (e) {}")
        page = context.new_page()
        for name, path in PAGES.items():
            page.goto(SITE + path, wait_until="networkidle")
            page.wait_for_timeout(1500)
            page.screenshot(path=OUT / f"{device}-{name}.png", full_page=device == "phone")
            print("saved", device, name, flush=True)
        # The calendar's timeline of reports, starting at its heading.
        page.goto(SITE + "/calendar", wait_until="networkidle")
        page.evaluate(
            "() => { const h = [...document.querySelectorAll('h2')].find(e => e.textContent.includes('Economic calendar'));"
            " window.scrollTo(0, h.closest('section, div').getBoundingClientRect().top + window.scrollY - 12); }"
        )
        page.wait_for_timeout(800)
        page.screenshot(path=OUT / f"{device}-calendar-timeline.png")
        context.close()
    browser.close()

# The artifact store can't be reached from every machine, so print the pictures too
# (as JPEG, base64, one line each) for whoever reads the log.
import base64
import io

from PIL import Image

for path in sorted(OUT.glob("*.png")):
    buffer = io.BytesIO()
    picture = Image.open(path).convert("RGB")
    picture.crop((0, 0, picture.width, min(picture.height, 4000))).save(buffer, "JPEG", quality=85)
    print(f"IMG {path.stem} {base64.b64encode(buffer.getvalue()).decode()}", flush=True)
