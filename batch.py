"""Ссылки из links.txt -> ролики -> 3D-мультики в папке cartoons.
python batch.py [--ai groq] [--browser firefox]"""
import argparse, os, subprocess, sys
from yt_dlp import YoutubeDL

p = argparse.ArgumentParser()
p.add_argument("--ai", default="groq")
p.add_argument("--browser", help="взять cookies из браузера, если сайт требует вход")
a = p.parse_args()

here = os.path.dirname(os.path.abspath(__file__))
os.chdir(here)
os.makedirs("sources", exist_ok=True)
os.makedirs("cartoons", exist_ok=True)
opts = {"outtmpl": "sources/%(extractor)s_%(id)s.%(ext)s", "format": "mp4/best", "noplaylist": True}
if a.browser:
    opts["cookiesfrombrowser"] = (a.browser,)

with open("links.txt", encoding="utf-8-sig") as f:
    links = [s.strip() for s in f if s.strip() and not s.startswith("#")]

for url in links:
    try:
        with YoutubeDL(opts) as y:
            info = y.extract_info(url, download=True)
            src = y.prepare_filename(info)
        name = os.path.splitext(os.path.basename(src))[0]
        out = os.path.join("cartoons", name + ".mp4")
        if os.path.exists(out):
            continue
        subprocess.run([sys.executable, "make3d.py", src, "--ai", a.ai, "--watch", a.ai, "--out", out], check=True)
        with open("cartoons/authors.txt", "a", encoding="utf-8") as f:
            f.write(f"{name}.mp4 — автор: {info.get('uploader') or 'неизвестен'}, {url}\n")
    except Exception as e:
        print("Пропускаю", url, "-", e)
