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
            page.screenshot(path=OUT / f"{device}-{name}.png")
            print("saved", device, name, flush=True)
        context.close()
    browser.close()
