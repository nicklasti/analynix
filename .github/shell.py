from django.test import Client
r = Client(HTTP_HOST="nixreenr.com").get("/trivia")
html = r.content.decode()
print("CHK status", r.status_code, "timer" , "trivia-timer" in html, "points fn", "PER_QUESTION" in html, "len", len(html))
import re
print("CHK css has timer:", open("/app/static/app.css").read().count("trivia-timer") if __import__("os").path.exists("/app/static/app.css") else "n/a")
from django.conf import settings
print("CHK static root", settings.STATIC_ROOT)
