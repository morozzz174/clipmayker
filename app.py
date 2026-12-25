"""Нарезка роликов 9:16 с субтитрами и озвучкой. Запуск: python app.py

Источник (пользователь вводит сам):
  - ссылка на видео (YouTube и др.)  -> скачать, распознать речь, нарезать на ролики с субтитрами
  - видеофайл                        -> то же самое
  - текст или .txt файл              -> озвучка (edge-tts) + субтитры на фоне
"""
import asyncio
import glob
import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from urllib.parse import urlparse
import tkinter as tk
from tkinter import filedialog, ttk
from tkinter.scrolledtext import ScrolledText

for _name in ("stdout", "stderr"):  # в .exe без консоли потоков вывода нет
    if getattr(sys, _name) is None:
        setattr(sys, _name, open(os.devnull, "w", encoding="utf-8"))

APP_DIR = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
VOICES = {
    "Светлана (жен., RU)": "ru-RU-SvetlanaNeural",
    "Дмитрий (муж., RU)": "ru-RU-DmitryNeural",
    "Jenny (EN)": "en-US-JennyNeural",
    "Guy (EN)": "en-US-GuyNeural",
}
STYLE = "FontName=Arial,FontSize=11,Bold=1,Outline=2,Alignment=2,MarginV=55"

# --- куда складывать модели и кэш расшифровок ---
# одна папка и для .exe, и для запуска из исходников: %LOCALAPPDATA%\ClipMaker
DATA_DIR = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "ClipMaker")
MODEL_ROOT = os.path.join(DATA_DIR, "models")
TR_CACHE = os.path.join(DATA_DIR, "transcripts")
TTS_CACHE = os.path.join(DATA_DIR, "tts")
DL_DIR = os.path.join(DATA_DIR, "downloads")      # скачанные из интернета исходники
SESSION_PATH = os.path.join(DATA_DIR, "session.json")   # последний проект редактора
SOURCES_PATH = os.path.join(DATA_DIR, "sources.json")   # URL + лимит минут → скачанный файл
ROUTES_PATH = os.path.join(DATA_DIR, "yt_routes.json")  # хост → успешный маршрут direct/proxy
AI_CACHE_DIR = os.path.join(DATA_DIR, "ai_cache")       # кэш ответов ИИ по модели и входу
AI_COOLDOWN_PATH = os.path.join(DATA_DIR, "ai_cooldown.json")  # временно исключённые провайдеры
LOG_DIR = os.path.join(DATA_DIR, "logs")
LOG_PATH = os.path.join(LOG_DIR, "clipmaker.log")
LOG_MAX_BYTES = 1_500_000
LOG_KEEP_FILES = 3
MIN_FREE_DOWNLOAD_GB = 0.5     # минимум свободного места перед скачиванием
MIN_FREE_RENDER_GB = 0.25      # минимум свободного места перед рендером
DOWNLOADS_KEEP_DAYS = 7        # старше — автоудаление при следующем скачивании
DOWNLOADS_MAX_GB = 3.0         # общий лимит папки загрузок
APP_VERSION = "1.5.2"          # версия программы (держать в согласии с файлом VERSION)
VERSION_URL = "https://raw.githubusercontent.com/morozzz174/clipmayker/main/VERSION"


class StopRequested(Exception):
    """Пользователь нажал «Остановить» — операция должна быстро завершиться."""


def check_stop_event(stop_event):
    if stop_event is not None and stop_event.is_set():
        raise StopRequested("Остановлено пользователем")


def call_stoppable(fn, stop_event=None, poll=0.1):
    """Выполнить fn, но не ждать дольше, чем нужно при нажатии «Остановить».

    Сам сетевой запрос в фоновом потоке-демоне доживёт до своего timeout,
    но интерфейс и рабочий поток освобождаются сразу и могут начать заново.
    """
    if stop_event is None:
        return fn()
    check_stop_event(stop_event)
    box, done = {}, threading.Event()

    def run():
        try:
            box["r"] = fn()
        except BaseException as ex:
            box["e"] = ex
        finally:
            done.set()

    threading.Thread(target=run, daemon=True).start()
    while not done.wait(poll):
        check_stop_event(stop_event)
    if "e" in box:
        raise box["e"]
    check_stop_event(stop_event)
    return box.get("r")


def wait_stoppable(seconds, stop_event=None):
    """Пауза между повторами, просыпается сразу при остановке."""
    if stop_event is None:
        time.sleep(seconds)
        return
    if stop_event.wait(max(0.0, seconds)):
        raise StopRequested("Остановлено пользователем")
YT_COOKIES = os.path.join(DATA_DIR, "cookies.txt")
DENO_DIR = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Programs", "Deno")
DENO_URL = "https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip"
# старое место (модели, скачанные до этого изменения) — переиспользуем, чтобы не качать заново
MODEL_CANDIDATES = [MODEL_ROOT, os.path.join(APP_DIR, "data", "models")]

MODEL_REPOS = {
    "tiny": "Systran/faster-whisper-tiny",
    "base": "Systran/faster-whisper-base",
    "small": "Systran/faster-whisper-small",
    "medium": "Systran/faster-whisper-medium",
}
# основное зеркало и запасное; качаем обычным HTTP (резюме по Range), без xet/CAS —
# тот как раз и обрывается на нестабильной сети
HF_ENDPOINTS = [e for e in (os.environ.get("HF_ENDPOINT", "").rstrip("/"),
                            "https://huggingface.co", "https://hf-mirror.com") if e]


def hms(t):
    t = max(int(t), 0)
    return f"{t // 60:02}:{t % 60:02}"


def tool(name):
    p = os.path.join(APP_DIR, name + ".exe")
    return p if os.path.exists(p) else shutil.which(name)


FFMPEG, FFPROBE = tool("ffmpeg"), tool("ffprobe")
if FFMPEG:
    _ffdir = os.path.dirname(FFMPEG)
    if _ffdir and _ffdir.lower() not in os.environ.get("PATH", "").lower():
        os.environ["PATH"] = _ffdir + os.pathsep + os.environ.get("PATH", "")


def total_ram_gb():
    try:
        import ctypes
        class _MemoryStatusEx(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]
        st = _MemoryStatusEx()
        st.dwLength = ctypes.sizeof(st)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return st.ullTotalPhys / (1024 ** 3)
    except Exception:
        pass
    return 0.0


def default_speech_model():
    ram = total_ram_gb()
    if 0 < ram <= 4.5:
        return "base"
    return "small"


def _thread_budget():
    cpus = os.cpu_count() or 2
    ram = total_ram_gb()
    if 0 < ram <= 4.5:
        return max(1, min(cpus, 2))
    return max(1, min(cpus, 4))


def speech_threads():
    return _thread_budget()


def video_threads():
    return _thread_budget()


def default_ollama_model():
    ram = total_ram_gb()
    if 0 < ram <= 4.5:
        return "qwen3:0.6b"
    if 0 < ram <= 8.5:
        return "qwen3:4b"
    return "qwen3:8b"


def fmt_size(n):
    n = float(n or 0)
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024 or unit == "ГБ":
            return f"{n:.0f} {unit}" if unit == "Б" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} ГБ"


def dir_size(path):
    total = 0
    if not path or not os.path.isdir(path):
        return 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def _file_count(path):
    if not path or not os.path.isdir(path):
        return 0
    return sum(len(files) for _root, _dirs, files in os.walk(path))


def cache_info():
    """Размеры кэшей и скачанных исходников для экрана управления кэшем."""
    items = [("transcripts", "Кэш расшифровок", TR_CACHE),
             ("tts", "Кэш озвучки", TTS_CACHE),
             ("ai_cache", "Кэш ответов ИИ", AI_CACHE_DIR),
             ("downloads", "Скачанные исходники", DL_DIR)]
    return [{"key": k, "title": title, "path": path,
             "size": dir_size(path), "count": _file_count(path)} for k, title, path in items]


def free_space_gb(path=None):
    """Свободно на диске (ГБ) для пути или его ближайшего существующего родителя."""
    p = os.path.abspath(path or DATA_DIR)
    while p and not os.path.exists(p):
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    try:
        return shutil.disk_usage(p or os.path.abspath(".")).free / (1024 ** 3)
    except OSError:
        return None


def require_free_space(path, min_gb, what, log=None):
    """Проверить свободное место до начала длинной операции; вернуть ГБ или None."""
    free = free_space_gb(path)
    if free is not None and free < float(min_gb):
        msg = (f"Мало свободного места для {what}: свободно {free:.2f} ГБ, "
               f"нужно не меньше {min_gb:.2f} ГБ. Освободите диск (кнопка «Кэш») и повторите.")
        if log:
            log("⚠ " + msg)
        raise RuntimeError(msg)
    return free


def download_retention():
    """Настройки автоочистки загрузок: (сколько дней хранить, лимит ГБ)."""
    cfg = load_cfg()
    try:
        keep_days = max(0.0, float(cfg.get("downloads_keep_days", DOWNLOADS_KEEP_DAYS)))
    except (TypeError, ValueError):
        keep_days = float(DOWNLOADS_KEEP_DAYS)
    try:
        max_gb = max(0.0, float(cfg.get("downloads_max_gb", DOWNLOADS_MAX_GB)))
    except (TypeError, ValueError):
        max_gb = float(DOWNLOADS_MAX_GB)
    return keep_days, max_gb


def save_download_retention(keep_days, max_gb):
    cfg = load_cfg()
    cfg["downloads_keep_days"] = max(0.0, float(keep_days))
    cfg["downloads_max_gb"] = max(0.0, float(max_gb))
    save_cfg(cfg)


def _session_source_path():
    try:
        with open(SESSION_PATH, encoding="utf-8") as f:
            d = json.load(f)
        src = d.get("src") if isinstance(d, dict) else ""
        return os.path.abspath(src) if src else ""
    except Exception:
        return ""


def _download_files():
    """Скачанные (не временные) исходники: список словарей path/size/mtime."""
    out = []
    if not os.path.isdir(DL_DIR):
        return out
    for name in os.listdir(DL_DIR):
        if name.lower().endswith((".part", ".ytdl", ".tmp")):
            continue
        p = os.path.join(DL_DIR, name)
        try:
            st = os.stat(p)
        except OSError:
            continue
        if os.path.isfile(p):
            out.append({"path": p, "size": st.st_size, "mtime": st.st_mtime})
    return out


def prune_downloads(keep_days=None, max_gb=None, protected=(), log=None):
    """Удалить старые/лишние скачанные исходники по возрасту и общему лимиту.

    Защищены: текущий исходник проекта (session.json), переданные protected
    и файлы, изменённые меньше часа назад. Возвращает (удалено, байт).
    """
    if keep_days is None or max_gb is None:
        kd, mg = download_retention()
        keep_days = kd if keep_days is None else keep_days
        max_gb = mg if max_gb is None else max_gb
    keep_days, max_gb = max(0.0, float(keep_days)), max(0.0, float(max_gb))
    if keep_days <= 0 and max_gb <= 0:
        return 0, 0
    keep = {os.path.normcase(os.path.abspath(p)) for p in protected if p}
    if _session_source_path():
        keep.add(os.path.normcase(_session_source_path()))
    now = time.time()
    files = []
    for e in _download_files():
        norm = os.path.normcase(os.path.abspath(e["path"]))
        if norm in keep or now - e["mtime"] < 3600:
            continue
        files.append(e)
    files.sort(key=lambda e: e["mtime"])
    removed = freed = 0

    def _drop(e):
        nonlocal removed, freed
        try:
            size = os.path.getsize(e["path"])
            os.remove(e["path"])
            removed += 1
            freed += size
            return size
        except OSError:
            return 0

    if keep_days > 0:
        cutoff = now - keep_days * 86400
        rest = []
        for e in files:
            if e["mtime"] < cutoff and _drop(e):
                continue
            rest.append(e)
        files = rest
    if max_gb > 0:
        total = sum(e["size"] for e in _download_files())
        max_bytes = int(max_gb * 1024 ** 3)
        for e in files:
            if total <= max_bytes:
                break
            got = _drop(e)
            total -= got
    if removed:
        msg = (f"🧹 Автоочистка загрузок: удалено старых исходников: {removed}, "
               f"освобождено {fmt_size(freed)} (хранить {keep_days:g} дн., лимит {max_gb:g} ГБ).")
        if log:
            log(msg)
        else:
            log_to_file(msg)
    return removed, freed


def cleanup_stale_temp(max_age_hours=12):
    """Удалить старые недокачанные .part/.ytdl/.tmp из кэша и загрузок при запуске."""
    removed = freed = 0
    cutoff = time.time() - max_age_hours * 3600
    for folder in (DL_DIR, TR_CACHE, TTS_CACHE, AI_CACHE_DIR):
        if not os.path.isdir(folder):
            continue
        for name in os.listdir(folder):
            if not name.lower().endswith((".part", ".ytdl", ".tmp")):
                continue
            p = os.path.join(folder, name)
            try:
                if os.path.isfile(p) and os.path.getmtime(p) < cutoff:
                    size = os.path.getsize(p)
                    os.remove(p)
                    removed += 1
                    freed += size
            except OSError:
                pass
    return removed, freed


def clear_cache(kind):
    """Очистить один из кэшей: transcripts / tts / ai_cache / downloads. Возвращает (файлов, байт)."""
    paths = {"transcripts": [TR_CACHE], "tts": [TTS_CACHE],
             "ai_cache": [AI_CACHE_DIR], "downloads": [DL_DIR]}.get(kind, [])
    removed = freed = 0
    for base in paths:
        if not os.path.isdir(base):
            continue
        for root, dirs, files in os.walk(base, topdown=False):
            for name in files:
                p = os.path.join(root, name)
                try:
                    size = os.path.getsize(p)
                    os.remove(p)
                    removed += 1
                    freed += size
                except OSError:
                    pass
            for name in dirs:
                try:
                    os.rmdir(os.path.join(root, name))
                except OSError:
                    pass
    return removed, freed


def ydl_opts(base=None):
    """Настройки yt-dlp: cookies браузера, JS-рантайм (Deno) и локальный ffmpeg."""
    opts = dict(base or {})
    opts.setdefault("proxy", "")
    if os.path.isfile(YT_COOKIES):
        opts.setdefault("cookiefile", YT_COOKIES)
    deno = os.path.join(DENO_DIR, "deno.exe")
    if os.path.isfile(deno):
        opts.setdefault("js_runtimes", {"deno": {"path": DENO_DIR}})
    opts.setdefault("remote_components", ["ejs:github"])
    if FFMPEG:
        opts.setdefault("ffmpeg_location", FFMPEG)
    return opts


def yt_range_opts(first_minutes):
    """Настройки yt-dlp: скачать только первые N минут ролика (0 — целиком).

    Для YouTube (DASH-фрагменты) yt-dlp качает только нужные фрагменты и
    обрезает по времени, а не тянет весь исходник. На сайтах без range/
    фрагментов может скачаться целиком — это ограничение самого сайта.
    """
    try:
        seconds = int(round(float(first_minutes) * 60))
    except (TypeError, ValueError):
        return {}
    if seconds <= 0:
        return {}

    def ranges(info, _ydl):
        dur = info.get("duration")
        end = float(seconds)
        if dur and float(dur) > 0:
            if float(dur) <= end + 0.5:      # ролик целиком в пределах лимита —
                return [{}]                   # качаем нативно, без ffmpeg по сети
            end = min(end, float(dur))
        return [{"start_time": 0, "end_time": end}]

    return {"download_ranges": ranges}


def _source_key(url, first_min):
    try:
        m = max(0, int(round(float(first_min or 0))))
    except (TypeError, ValueError):
        m = 0
    return f"{str(url or '').strip()}|{m}"


def _load_sources():
    try:
        with open(SOURCES_PATH, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save_sources(reg):
    os.makedirs(os.path.dirname(SOURCES_PATH) or ".", exist_ok=True)
    tmp = SOURCES_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(reg, f, ensure_ascii=False, indent=1)
    os.replace(tmp, SOURCES_PATH)


def cached_source(url, first_min):
    """Уже скачанный исходник для этой ссылки и лимита минут (или None)."""
    key = _source_key(url, first_min)
    reg = _load_sources()
    rec = reg.get(key)
    path = rec.get("path") if isinstance(rec, dict) else rec
    try:
        ok = bool(path) and os.path.isfile(path) and os.path.getsize(path) > 0
    except OSError:
        ok = False
    if ok:
        return str(path)
    if key in reg:
        reg.pop(key, None)
        try:
            _save_sources(reg)
        except Exception:
            pass
    return None


def remember_source(url, first_min, path):
    """Запомнить успешно скачанный исходник для повторного использования."""
    try:
        if not path or not os.path.isfile(path) or os.path.getsize(path) <= 0:
            return False
        reg = _load_sources()
        reg[_source_key(url, first_min)] = {
            "path": os.path.abspath(path),
            "size": os.path.getsize(path),
            "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        _save_sources(reg)
        return True
    except Exception:
        return False


_LOG_LOCK = threading.Lock()


def log_to_file(msg):
    """Дописать строку в постоянный журнал с ротацией (для разбора после закрытия)."""
    m = " ".join(str(msg or "").split())
    if not m:
        return
    try:
        with _LOG_LOCK:
            os.makedirs(LOG_DIR, exist_ok=True)
            try:
                if os.path.isfile(LOG_PATH) and os.path.getsize(LOG_PATH) >= LOG_MAX_BYTES:
                    for i in range(LOG_KEEP_FILES - 1, 0, -1):
                        src = f"{LOG_PATH}.{i}"
                        dst = f"{LOG_PATH}.{i + 1}"
                        if os.path.exists(src):
                            os.replace(src, dst)
                    os.replace(LOG_PATH, LOG_PATH + ".1")
            except OSError:
                pass
            with open(LOG_PATH, "a", encoding="utf-8", errors="replace") as f:
                f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {m}\n")
    except OSError:
        pass


def _route_host(url):
    try:
        host = (urlparse(str(url)).hostname or "").lower()
    except Exception:
        host = ""
    if host.startswith("www."):
        host = host[4:]
    if host == "youtu.be" or host == "youtube.com" or host.endswith(".youtube.com"):
        return "youtube.com"
    return host or "default"


def _load_routes():
    try:
        with open(ROUTES_PATH, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save_routes(reg):
    os.makedirs(os.path.dirname(ROUTES_PATH) or ".", exist_ok=True)
    tmp = ROUTES_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(reg, f, ensure_ascii=False, indent=1)
    os.replace(tmp, ROUTES_PATH)


def saved_download_route(url):
    """Сохранённый успешный маршрут для хоста: \"direct\", \"proxy\" или None."""
    r = _load_routes().get(_route_host(url))
    return r if r in ("direct", "proxy") else None


def remember_download_route(url, route):
    """Запомнить успешный маршрут (direct/proxy) для хоста URL."""
    if route not in ("direct", "proxy"):
        return False
    try:
        reg = _load_routes()
        reg[_route_host(url)] = route
        _save_routes(reg)
        return True
    except Exception:
        return False


def _url_download(url, dest, log=print):
    last = None
    headers = {"User-Agent": "ClipMaker/1.0"}
    for direct in (True, False):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({})) if direct else urllib.request.build_opener()
        try:
            with opener.open(urllib.request.Request(url, headers=headers), timeout=120) as r, open(dest, "wb") as f:
                shutil.copyfileobj(r, f)
            return
        except Exception as ex:
            last = ex
    raise RuntimeError(f"Не удалось скачать {url}: {last}")


def find_deno():
    for p in (os.path.join(DENO_DIR, "deno.exe"), shutil.which("deno")):
        if p and os.path.isfile(p):
            return p
    return ""


def ensure_deno(log=print):
    p = find_deno()
    if p:
        return p
    log("Deno не найден — скачиваю JS-рантайм (~45 МБ)…")
    os.makedirs(DENO_DIR, exist_ok=True)
    zp = os.path.join(DENO_DIR, "deno.zip")
    _url_download(DENO_URL, zp, log)
    with zipfile.ZipFile(zp) as z:
        z.extractall(DENO_DIR)
    try:
        os.remove(zp)
    except OSError:
        pass
    p = find_deno()
    if not p:
        raise RuntimeError("Deno скачан, но deno.exe не найден.")
    log("Deno установлен.")
    return p


def refresh_cookies(log=print):
    """Читает cookies из установленного браузера (браузер должен быть закрыт)."""
    from yt_dlp import YoutubeDL
    local = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    candidates = [
        ("chromium", os.path.join(local, "Yandex", "YandexBrowser", "User Data", "Default"), "Yandex Browser"),
        ("chromium", os.path.join(local, "Google", "Chrome", "User Data", "Default"), "Chrome"),
        ("chromium", os.path.join(local, "Microsoft", "Edge", "User Data", "Default"), "Edge"),
        ("firefox", None, "Firefox"),
    ]
    errors = []
    for browser, profile, label in candidates:
        if profile and not os.path.isdir(profile):
            continue
        try:
            with YoutubeDL({"quiet": True, "cookiesfrombrowser": (browser, profile, None, None)}) as y:
                jar = y.cookiejar
            cookies = list(jar)
            yt_count = sum(1 for c in cookies if "youtube" in (c.domain or "") or "google" in (c.domain or ""))
            auth = sum(1 for c in cookies if c.name in ("SID", "__Secure-1PSID", "__Secure-3PSID",
                                                        "__Secure-3PSIDTS", "SAPISID")
                       and ("youtube" in (c.domain or "") or "google" in (c.domain or "")))
            if auth < 1:
                raise RuntimeError("в браузере нет входа в Google/YouTube")
            os.makedirs(DATA_DIR, exist_ok=True)
            tmp = YT_COOKIES + ".tmp"
            jar.save(tmp, ignore_discard=True, ignore_expires=True)
            os.replace(tmp, YT_COOKIES)
            log(f"Cookies обновлены из {label}: {len(cookies)} шт. (YouTube/Google: {yt_count})")
            return len(cookies)
        except Exception as ex:
            errors.append(f"{label}: {ex}")
    raise RuntimeError("Закройте браузер и повторите. " + " | ".join(errors)[:500])


def _version_key(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v)))


def maybe_update_ytdlp(log=print):
    if getattr(sys, "frozen", False) or "yt_dlp" in sys.modules:
        return
    try:
        from importlib.metadata import version as pkg_version
        cur = pkg_version("yt-dlp")
    except Exception:
        return
    state_file = os.path.join(DATA_DIR, "ytdlp_update.json")
    try:
        with open(state_file, encoding="utf-8") as f:
            state = json.load(f)
    except Exception:
        state = {}
    if time.time() - float(state.get("checked", 0)) < 86400:
        return
    last = None
    for direct in (True, False):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({})) if direct else urllib.request.build_opener()
        try:
            req = urllib.request.Request("https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest",
                                         headers={"User-Agent": "ClipMaker/1.0",
                                                  "Accept": "application/vnd.github+json"})
            with opener.open(req, timeout=10) as r:
                info = json.load(r)
            last = None
            break
        except Exception as ex:
            last = ex
            info = None
    if info is None:
        return last
    latest = str(info.get("tag_name", "")).lstrip("v") or cur
    state = {"checked": time.time(), "latest": latest}
    if _version_key(latest) > _version_key(cur):
        wheel = next((a for a in info.get("assets", [])
                      if a.get("name", "").startswith("yt_dlp-") and a.get("name", "").endswith("-py3-none-any.whl")), None)
        if wheel:
            log(f"Обновляю yt-dlp: {cur} → {latest}…")
            dest = os.path.join(tempfile.gettempdir(), wheel["name"])
            try:
                _url_download(wheel["browser_download_url"], dest, log)
                p = subprocess.run([sys.executable, "-m", "pip", "install", "--no-index", "--no-deps",
                                    "--force-reinstall", "--disable-pip-version-check", "-q", dest],
                                   capture_output=True, text=True, timeout=180, creationflags=NOWIN)
                if p.returncode:
                    raise RuntimeError((p.stderr or p.stdout)[-300:])
                log(f"yt-dlp обновлён до {latest}.")
            except Exception as ex:
                log(f"yt-dlp не обновился ({str(ex)[:200]}), использую установленную версию.")
                state["latest"] = cur
            finally:
                try:
                    os.remove(dest)
                except OSError:
                    pass
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        _save_json(state_file, state)
    except OSError:
        pass
    return None


def check_for_updates(local=None):
    """Сравнить версию программы с файлом VERSION в репозитории на GitHub.

    Возвращает (уровень, текст): "new" — есть более новая версия,
    "same" — версия актуальна, "offline" — проверить не удалось (нет сети).
    """
    local = (local or APP_VERSION).strip()

    def _parse(v):
        return tuple(int(x) for x in re.findall(r"\d+", str(v))) or (0,)

    remote, last = "", None
    for direct in (True, False):                # сначала напрямую, потом через системный прокси
        opener = (urllib.request.build_opener(urllib.request.ProxyHandler({})) if direct
                  else urllib.request.build_opener())
        try:
            with opener.open(VERSION_URL, timeout=6) as r:
                remote = r.read().decode("utf-8", "replace").strip().split()[0]
            break
        except Exception as ex:
            last = ex
    if not remote:
        return ("offline", f"не удалось проверить обновления ({str(last)[:80]})")
    if _parse(remote) > _parse(local):
        return ("new", f"Доступна новая версия {remote} (у вас {local}) — обновите: "
                       "git pull (запуск из исходников) или заново скачайте сборку.")
    return ("same", f"Версия {local} актуальна (на GitHub: {remote}).")


class _YtLogger:
    """Передаёт предупреждения/ошибки yt-dlp в журнал программы."""

    def __init__(self, log):
        self._log = log

    def debug(self, msg):
        pass

    def info(self, msg):
        msg = str(msg or "").strip()
        if msg and not msg.startswith("[debug]"):
            self._log(msg)

    def warning(self, msg):
        msg = str(msg or "").strip()
        if msg:
            self._log("yt-dlp: " + msg)

    def error(self, msg):
        msg = str(msg or "").strip()
        if msg:
            self._log("yt-dlp: " + msg)


def yt_download(url, opts, log=print, mode="auto", stop_event=None):
    log("YouTube: проверяю yt-dlp, Deno и cookies…")
    try:
        maybe_update_ytdlp(log)
    except Exception:
        pass
    from yt_dlp import YoutubeDL
    try:
        deno = ensure_deno(log)
    except Exception as ex:
        deno = find_deno()
        log(f"Deno недоступен ({ex}) — пробую без него.")
    base = dict(opts or {})
    if deno:
        base.setdefault("js_runtimes", {"deno": {"path": os.path.dirname(deno)}})
    base.setdefault("remote_components", ["ejs:github"])
    base.setdefault("socket_timeout", 25)
    if FFMPEG:
        base.setdefault("ffmpeg_location", FFMPEG)
    if not os.path.isfile(YT_COOKIES):
        try:
            refresh_cookies(log)
        except Exception as ex:
            log(f"Cookies не обновлены: {ex}")
    if os.path.isfile(YT_COOKIES):
        base.setdefault("cookiefile", YT_COOKIES)
    host = _route_host(url)
    saved = saved_download_route(url)
    if mode == "direct":
        modes = [("напрямую", "")]
    elif mode == "proxy":
        modes = [("через системный прокси", None)]
    elif saved == "proxy":
        modes = [("через системный прокси", None), ("напрямую", "")]
        log(f"YouTube: авто — начинаю с сохранённого маршрута «через системный прокси» ({host}).")
    else:
        modes = [("напрямую", ""), ("через системный прокси", None)]
        if saved == "direct":
            log(f"YouTube: авто — начинаю с сохранённого маршрута «напрямую» ({host}).")
    transient = ("ssl", "eof", "4294957242", "3436169992", "timed out", "timeout",
                 "connection reset", "connection aborted", "failed to download",
                 "temporarily unavailable", "503", "http error 403")
    for i, (label, proxy) in enumerate(modes):
        o = dict(base)
        if proxy is None:
            o.pop("proxy", None)
        else:
            o["proxy"] = proxy
        for attempt in range(1, 3):              # сеть бывает нестабильной — 2 попытки на маршрут
            done = threading.Event()
            t0 = time.monotonic()
            last = [t0]

            def note(msg, _last=last):
                _last[0] = time.monotonic()
                if msg:
                    log(msg)

            def beat(_label=label, _done=done, _last=last, _t0=t0, _attempt=attempt):
                while not _done.wait(10):
                    if stop_event and stop_event.is_set():
                        return
                    idle = time.monotonic() - _last[0]
                    if idle >= 9:
                        log(f"YouTube: {_label} (попытка {_attempt}/2) — ответа/данных нет уже "
                            f"{int(idle)} с (идёт {int(time.monotonic() - _t0)} с)…")

            o["logger"] = _YtLogger(note)
            hooks = list(o.get("progress_hooks") or [])

            def touched(hook, _last=last):
                def wrapped(st):
                    _last[0] = time.monotonic()
                    return hook(st)
                return wrapped

            if hooks:
                o["progress_hooks"] = [touched(h) for h in hooks]
            else:
                o["progress_hooks"] = [lambda _st, _last=last: _last.__setitem__(0, time.monotonic())]
            hb = threading.Thread(target=beat, daemon=True)
            hb.start()
            try:
                log(f"YouTube: пробую {label}" + (f" (попытка {attempt}/2)…" if attempt > 1 else "…"))
                with YoutubeDL(o) as y:
                    y.download([url])
                route = "proxy" if proxy is None else "direct"
                prev = saved_download_route(url)
                if remember_download_route(url, route) and prev != route:
                    note(f"YouTube: маршрут «{label}» сработал — запомнил для {host}; "
                         f"следующий запуск начнёт с него.")
                return
            except Exception as ex:
                if type(ex).__name__ == "DownloadCancelled" or (stop_event and stop_event.is_set()):
                    raise
                msg = str(ex)
                low = msg.lower()
                why = " (403/бот-проверка)" if any(k in low for k in ("403", "forbidden", "sign in to confirm", "not a bot", "login_required")) else ""
                if attempt < 2 and any(k in low for k in transient):
                    note(f"YouTube: {label} — сбой сети: {msg[:220]} — повторяю эту же попытку…")
                    if stop_event and stop_event.wait(2.0):
                        raise
                    continue
                if i + 1 < len(modes):
                    note(f"YouTube: {label} не сработал: {msg[:260]} — пробую {modes[i + 1][0]}…")
                    break
                raise RuntimeError(f"YouTube: ошибка скачивания{why}: {msg[:400]}") from ex
            finally:
                done.set()


def run(cmd, cwd=None):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", creationflags=NOWIN)
    if p.returncode:
        raise RuntimeError(p.stderr[-1500:])
    return p.stdout


def ts(t):
    ms = int(round(max(t, 0) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def write_srt(path, items):
    with open(path, "w", encoding="utf-8") as f:
        for i, (a, b, text, *_) in enumerate(items, 1):
            f.write(f"{i}\n{ts(a)} --> {ts(b)}\n{text}\n\n")


def detect(src):
    s = src.strip().strip('"')
    if re.fullmatch(r"https?://\S+", s):
        return "url", s
    if os.path.isfile(s):
        ext = os.path.splitext(s)[1].lower()
        if ext in VIDEO_EXT:
            return "video", s
        if ext == ".txt":
            with open(s, encoding="utf-8-sig", errors="replace") as f:
                return "text", f.read()
    return "text", src


def split_text(text, max_words):
    sents = re.split(r"(?<=[.!?…])\s+", text.strip())
    parts, cur = [], []
    for s in sents:
        if cur and sum(len(x.split()) for x in cur) + len(s.split()) > max_words:
            parts.append(" ".join(cur))
            cur = []
        cur.append(s)
    if cur:
        parts.append(" ".join(cur))
    return parts


def plan_clips(segs, lo, hi):
    """Группируем фразы в ролики длиной lo..hi секунд, стараясь резать по концу предложения."""
    clips, cur = [], []
    for s in segs:
        if cur and s[1] - cur[0][0] > hi:
            clips.append(cur)
            cur = []
        cur.append(s)
        if cur[-1][1] - cur[0][0] >= lo and s[2].rstrip().endswith((".", "!", "?", "…")):
            clips.append(cur)
            cur = []
    if cur and cur[-1][1] - cur[0][0] >= lo / 2:
        clips.append(cur)
    if not clips and segs and segs[-1][1] - segs[0][0] >= 3:
        clips.append(segs)                    # видео короче минимума — берём всё целиком
    return clips


AI_SYSTEM = ("Ты редактор коротких вертикальных видео (Shorts/Reels/TikTok). Из расшифровки выбираешь самые сильные "
             "самостоятельные фрагменты: законченная мысль, цепляющее начало, польза, эмоция или неожиданный поворот. "
             "Отвечаешь только JSON.")


def ollama_chat(url, model, system, user, timeout=900, stop_event=None):
    check_stop_event(stop_event)
    body = json.dumps({"model": model, "stream": False, "format": "json", "think": False,
                       "options": {"num_ctx": 8192, "temperature": 0.3},
                       "messages": [{"role": "system", "content": system},
                                    {"role": "user", "content": user}]}).encode("utf-8")
    req = urllib.request.Request(url.rstrip("/") + "/api/chat", data=body,
                                 headers={"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # localhost без системного прокси

    def _call():
        with opener.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))["message"]["content"]

    out = call_stoppable(_call, stop_event)
    check_stop_event(stop_event)
    return out


# --- настройки ИИ: провайдер, модель и ключ API ---
# хранятся в %LOCALAPPDATA%\ClipMaker\config.json — вне репозитория, в git не попадают
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
PROV_OLLAMA, PROV_API, PROV_GROQ, PROV_COHERE = (
    "Ollama (локально)", "API (OpenRouter)", "API (Groq)", "API (Cohere)")
PROV_SAMBANOVA = "API (SambaNova)"
PROV_CLOUDFLARE = "API (Cloudflare)"
PROV_POLLINATIONS = "API (Pollinations)"
PROV_ZAI = "API (Z.AI)"
PROV_HF = "API (Hugging Face)"
PROV_OXION = "API (OxionAI)"
API_PROVIDERS = (PROV_API, PROV_GROQ, PROV_COHERE, PROV_SAMBANOVA, PROV_CLOUDFLARE,
                 PROV_POLLINATIONS, PROV_ZAI, PROV_HF, PROV_OXION)
# порядок автопереключения при отказе модели: выбранная, затем по надёжности,
# последней — локальная Ollama (работает без интернета и лимитов)
AI_ORDER = (PROV_GROQ, PROV_CLOUDFLARE, PROV_POLLINATIONS, PROV_API, PROV_COHERE,
            PROV_SAMBANOVA, PROV_ZAI, PROV_HF, PROV_OXION)
API_DEFAULT_MODEL = "openrouter/free"     # маршрутизатор: сам выбирает бесплатную модель
GROQ_DEFAULT_MODEL = "openai/gpt-oss-20b"
COHERE_DEFAULT_MODEL = "command-a-03-2025"
SAMBANOVA_DEFAULT_MODEL = "gpt-oss-120b"
CLOUDFLARE_DEFAULT_MODEL = "@cf/qwen/qwen3.8-27b"
POLLINATIONS_DEFAULT_MODEL = "openai/gpt-5.4-nano"
ZAI_DEFAULT_MODEL = "glm-4.7"
HF_DEFAULT_MODEL = "deepseek-ai/DeepSeek-V4.1-Flash-1214"
OXION_DEFAULT_MODEL = "gpt-5.6-luna"
API_URL = "https://openrouter.ai/api/v1/chat/completions"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
COHERE_URL = "https://api.cohere.com/v2/chat"
SAMBANOVA_URL = "https://api.sambanova.ai/v1/chat/completions"
CLOUDFLARE_URL = "https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1/chat/completions"
POLLINATIONS_URL = "https://gen.pollinations.ai/v1/chat/completions"
ZAI_URL = "https://api.z.ai/api/paas/v4/chat/completions"
HF_URL = "https://router.huggingface.co/v1/chat/completions"
OXION_URL = "https://oxionai.com/v1/chat/completions"
API_CRED_TARGET = "ClipMaker:OpenRouter"
GROQ_CRED_TARGET = "ClipMaker:Groq"
# провайдер: (поле модели, модель по умолчанию, поле ключа, подпись, где взять ключ)
API_MODELS = {
    PROV_API: ("api_model", API_DEFAULT_MODEL, "api_key", "OpenRouter", "openrouter.ai/keys"),
    PROV_GROQ: ("groq_model", GROQ_DEFAULT_MODEL, "groq_api_key", "Groq", "console.groq.com/keys"),
    PROV_COHERE: ("cohere_model", COHERE_DEFAULT_MODEL, "cohere_api_key",
                  "Cohere", "dashboard.cohere.com/api-keys"),
    PROV_SAMBANOVA: ("sambanova_model", SAMBANOVA_DEFAULT_MODEL, "sambanova_api_key",
                     "SambaNova", "cloud.sambanova.ai/apis"),
    PROV_CLOUDFLARE: ("cloudflare_model", CLOUDFLARE_DEFAULT_MODEL, "cloudflare_api_key",
                      "Cloudflare", "account_id|API token"),
    PROV_POLLINATIONS: ("pollinations_model", POLLINATIONS_DEFAULT_MODEL, "pollinations_api_key",
                        "Pollinations", "enter.pollinations.ai"),
    PROV_ZAI: ("zai_model", ZAI_DEFAULT_MODEL, "zai_api_key", "Z.AI",
               "z.ai/manage-apikey/apikey-list"),
    PROV_HF: ("hf_model", HF_DEFAULT_MODEL, "hf_api_key", "Hugging Face",
              "huggingface.co/settings/tokens"),
    PROV_OXION: ("oxion_model", OXION_DEFAULT_MODEL, "oxion_api_key", "OxionAI",
                 "oxionai.com/dashboard/api-keys"),
}
CLI_PROVIDERS = {
    "ollama": PROV_OLLAMA, "openrouter": PROV_API, "groq": PROV_GROQ, "cohere": PROV_COHERE,
    "sambanova": PROV_SAMBANOVA, "cloudflare": PROV_CLOUDFLARE,
    "pollinations": PROV_POLLINATIONS, "zai": PROV_ZAI, "hf": PROV_HF, "oxion": PROV_OXION,
}
KEY_FIELDS = tuple((kf, prov, label) for prov, (_mf, _d, kf, label, _u) in API_MODELS.items())
CRED_TARGETS = {PROV_API: API_CRED_TARGET, PROV_GROQ: GROQ_CRED_TARGET,
                PROV_COHERE: "ClipMaker:Cohere", PROV_SAMBANOVA: "ClipMaker:SambaNova",
                PROV_CLOUDFLARE: "ClipMaker:Cloudflare",
                PROV_POLLINATIONS: "ClipMaker:Pollinations", PROV_ZAI: "ClipMaker:ZAI",
                PROV_HF: "ClipMaker:HuggingFace", PROV_OXION: "ClipMaker:OxionAI"}
KEY_HINTS = {
    PROV_API: "Бесплатные модели: openrouter/free, z-ai/glm-5.3:free, google/gemma-4-31b-it:free",
    PROV_GROQ: "Быстрый бесплатный API: openai/gpt-oss-20b, openai/gpt-oss-120b, qwen/qwen3.8-27b",
    PROV_COHERE: "Бесплатные модели: command-a-03-2025 (лучшая), command-r7b-12-2024 (быстрая), "
                 "command-r-08-2024",
    PROV_SAMBANOVA: "Бесплатный API: gpt-oss-120b, GLM-5.3, MiniMax-M3.1-Flash, gemma-4-31B-it",
    PROV_CLOUDFLARE: "Workers AI: @cf/qwen/qwen3.8-27b, @cf/openai/gpt-oss-120b, "
                     "@cf/qwen/qwen2.5-coder-32b-instruct, @cf/zai-org/glm-4.7-flash. "
                     "Ключ: account_id|API token (https://dash.cloudflare.com/profile/api-tokens)",
    PROV_POLLINATIONS: "openai/gpt-5.4-nano, openai/gpt-5.3-codex, "
                       "deepseek/deepseek-v4.1-flash-1017, z-ai/glm-5.3-flash",
    PROV_ZAI: "glm-4.7, glm-5.3-flash, glm-5.3 и другие модели Z.AI",
    PROV_HF: "deepseek-ai/DeepSeek-V4.1-Flash-1214, Qwen/Qwen3-Coder-Next и другие модели "
             "Hugging Face Inference Providers",
    PROV_OXION: "gpt-5.6-luna, claude-fable-5, deepseek-v4-pro-0813 и другие модели OxionAI",
}
# лёгкая проверка ключа (без траты лимита): GET по списку моделей/данных ключа
PING_URL = {
    PROV_API: "https://openrouter.ai/api/v1/key",
    PROV_GROQ: "https://api.groq.com/openai/v1/models",
    PROV_COHERE: "https://api.cohere.com/v2/models",
    PROV_SAMBANOVA: "https://api.sambanova.ai/v1/models",
    PROV_CLOUDFLARE: "https://api.cloudflare.com/client/v4/user/tokens/verify",
    PROV_POLLINATIONS: "https://gen.pollinations.ai/v1/models",
    PROV_ZAI: "https://api.z.ai/api/paas/v4/models",
    PROV_HF: "https://router.huggingface.co/v1/models",
    PROV_OXION: "https://oxionai.com/v1/models",
}
# последняя ошибка по подписи провайдера — чтобы индикатор показал «лимит исчерпан»
_AI_LAST = {}
AI_COOLDOWN_SEC = 900          # после 403 провайдер временно не пробуется (15 мин)


def _label_to_provider(label):
    for p, (_mf, _d, _kf, lab, _u) in API_MODELS.items():
        if lab == label:
            return p
    return None


def fallback_order_text():
    return " → ".join(API_MODELS[p][3] for p in AI_ORDER)


def _cloudflare_cred(key):
    raw = (key or "").strip()
    for sep in ("|", "\n", ":"):
        if sep in raw:
            account_id, token = raw.split(sep, 1)
            return account_id.strip(), token.strip()
    return (os.environ.get("CLOUDFLARE_ACCOUNT_ID") or "").strip(), raw


def _load_cooldowns():
    try:
        with open(AI_COOLDOWN_PATH, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save_cooldowns(reg):
    os.makedirs(os.path.dirname(AI_COOLDOWN_PATH) or ".", exist_ok=True)
    tmp = AI_COOLDOWN_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(reg, f, ensure_ascii=False)
    os.replace(tmp, AI_COOLDOWN_PATH)


def provider_cooldown(provider):
    """Активный cool-down провайдера: {until, left, reason} или None."""
    if provider not in API_PROVIDERS:
        return None
    now = time.time()
    reg = _load_cooldowns()
    rec = reg.get(provider)
    if not isinstance(rec, dict):
        return None
    try:
        until = float(rec.get("until") or 0)
    except (TypeError, ValueError):
        until = 0.0
    if until <= now:
        reg.pop(provider, None)
        try:
            _save_cooldowns(reg)
        except Exception:
            pass
        return None
    return {"until": until, "left": max(1, int(until - now)),
            "reason": str(rec.get("reason") or "")}


def mark_provider_cooldown(provider_or_label, reason="HTTP 403", seconds=AI_COOLDOWN_SEC):
    """Временно исключить провайдера из цепочки (после 403)."""
    p = provider_or_label
    if p not in API_PROVIDERS:
        p = _label_to_provider(str(provider_or_label))
    if p not in API_PROVIDERS:
        return None
    until = time.time() + max(1, int(seconds))
    rec = {"until": until, "reason": str(reason or "")[:200],
           "until_text": time.strftime("%H:%M:%S", time.localtime(until))}
    try:
        reg = _load_cooldowns()
        reg[p] = rec
        _save_cooldowns(reg)
    except Exception:
        pass
    return rec


def clear_provider_cooldown(provider):
    try:
        reg = _load_cooldowns()
        if provider in reg:
            reg.pop(provider, None)
            _save_cooldowns(reg)
    except Exception:
        pass


def _cred_types():
    import ctypes
    from ctypes import wintypes
    class CREDENTIALW(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", wintypes.FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        ]
    return ctypes, CREDENTIALW


def _key_target(provider=PROV_API):
    return CRED_TARGETS.get(provider, API_CRED_TARGET)


def _key_label(provider=PROV_API):
    return API_MODELS.get(provider, (None, None, None, "OpenRouter", None))[3]


def _provider_token(provider, key):
    if provider == PROV_CLOUDFLARE:
        return _cloudflare_cred(key)[1]
    return key


def save_api_key(key, provider=PROV_API):
    key = (key or "").strip()
    if not key:
        return delete_api_key(provider)
    try:
        ctypes, CREDENTIALW = _cred_types()
        blob = ctypes.create_unicode_buffer(key)
        cred = CREDENTIALW()
        cred.Type = 1
        cred.TargetName = _key_target(provider)
        cred.Comment = f"ClipMaker {_key_label(provider)} API key"
        cred.CredentialBlobSize = ctypes.sizeof(blob) - ctypes.sizeof(ctypes.c_wchar)
        cred.CredentialBlob = ctypes.cast(blob, ctypes.POINTER(ctypes.c_ubyte))
        cred.Persist = 2
        cred.UserName = _key_label(provider)
        return bool(ctypes.windll.advapi32.CredWriteW(ctypes.byref(cred), 0))
    except Exception:
        return False


def load_api_key(provider=PROV_API):
    try:
        ctypes, CREDENTIALW = _cred_types()
        pcred = ctypes.POINTER(CREDENTIALW)()
        if not ctypes.windll.advapi32.CredReadW(_key_target(provider), 1, 0, ctypes.byref(pcred)):
            return ""
        try:
            size = int(pcred.contents.CredentialBlobSize)
            raw = ctypes.string_at(pcred.contents.CredentialBlob, size)
            return raw.decode("utf-16-le").rstrip("\x00").strip()
        finally:
            ctypes.windll.advapi32.CredFree(pcred)
    except Exception:
        return ""


def delete_api_key(provider=PROV_API):
    try:
        ctypes, _ = _cred_types()
        ok = ctypes.windll.advapi32.CredDeleteW(_key_target(provider), 1, 0)
        return bool(ok)
    except Exception:
        return False


def _write_cfg_file(cfg):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)
    os.replace(tmp, CONFIG_PATH)


def load_cfg():
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg = json.load(f)
        if not isinstance(cfg, dict):
            cfg = {}
    except Exception:
        cfg = {}
    file_cfg = dict(cfg)
    changed = False
    for field, provider, _label in KEY_FIELDS:
        plain = str(cfg.get(field, "") or "").strip()
        stored = load_api_key(provider)
        if plain:
            if stored != plain:
                save_api_key(plain, provider)
            stored = load_api_key(provider) or plain
            if load_api_key(provider) == plain:
                file_cfg.pop(field, None)
                changed = True
        cfg[field] = stored
    if changed:
        try:
            _write_cfg_file(file_cfg)
        except Exception:
            pass
    return cfg


def save_cfg(cfg):
    try:
        data = dict(cfg or {})
        for field, provider, _label in KEY_FIELDS:
            if field not in data:
                continue
            key = str(data.pop(field, "") or "").strip()
            if key:
                save_api_key(key, provider)
            else:
                delete_api_key(provider)
        _write_cfg_file(data)
    except Exception:
        pass


def check_environment(provider="", ollama_model="", speech_model="", yt_mode="auto", **models):
    """Проверка окружения для кнопки «Проверка»: что готово, что мешает и что сделать.

    models — модели API-провайдеров по именам полей config.json
    (api_model, groq_model, cohere_model).
    """
    cfg = load_cfg()
    prov = provider or cfg.get("provider", PROV_OLLAMA)
    ollama_model = (ollama_model or cfg.get("ollama_model") or default_ollama_model()).strip()
    prov_models = {p: (((models.get(mfield) or "").strip()) or cfg.get(mfield) or default)
                   for p, (mfield, default, _kf, _l, _u) in API_MODELS.items()}
    speech_model = (speech_model or cfg.get("speech_model") or default_speech_model()).strip()
    ram = total_ram_gb()
    rec_ollama = default_ollama_model()
    lines, errors, warns = [], 0, 0

    def ok(msg):
        lines.append("✓ " + msg)

    def warn(msg):
        nonlocal warns
        warns += 1
        lines.append("! " + msg)

    def err(msg):
        nonlocal errors
        errors += 1
        lines.append("✗ " + msg)

    def note(msg):
        lines.append("  " + msg)

    ram_txt = f"ОЗУ {ram:.1f} ГБ" if ram else "ОЗУ неизвестно"
    lines.append(f"Система: Windows, Python {sys.version.split()[0]}, {ram_txt}")

    try:
        free_gb = shutil.disk_usage(os.environ.get("SystemDrive", "C:") + os.sep).free / (1024 ** 3)
        if free_gb < 1.5:
            warn(f"Свободно на диске {free_gb:.1f} ГБ — мало для скачивания и моделей (нужно хотя бы 3 ГБ).")
        elif free_gb < 3:
            warn(f"Свободно на диске {free_gb:.1f} ГБ — для моделей и клипов желательно ≥3 ГБ.")
        else:
            ok(f"Свободно на диске: {free_gb:.1f} ГБ")
    except Exception as ex:
        warn(f"Не удалось проверить свободное место: {ex}")

    try:
        from importlib.metadata import version as pkg_version
    except Exception:
        pkg_version = None
    for title, pkg in (("PySide6", "PySide6"), ("faster-whisper", "faster-whisper"),
                       ("edge-tts", "edge-tts")):
        try:
            ver = pkg_version(pkg) if pkg_version else "?"
            if not ver or ver == "?":
                raise RuntimeError("версия не определена")
            ok(f"{title} {ver}")
        except Exception:
            err(f"{title} не установлен (pip install {pkg})")

    for name, path in (("ffmpeg", FFMPEG), ("ffprobe", FFPROBE)):
        if not path or not os.path.isfile(path):
            err(f"{name} не найден — установите: winget install Gyan.FFmpeg, затем перезапустите ClipMaker.")
            continue
        try:
            r = subprocess.run([path, "-version"], capture_output=True, text=True, errors="replace",
                               timeout=10, creationflags=NOWIN)
            first = ((r.stdout or r.stderr or "").strip().splitlines() or [""])[0]
            if r.returncode == 0:
                ok(f"{name}: {first[:100]}")
            else:
                err(f"{name} не запускается (код {r.returncode}).")
        except Exception as ex:
            err(f"{name} не запускается: {ex}")

    deno = find_deno()
    if deno:
        try:
            r = subprocess.run([deno, "--version"], capture_output=True, text=True, errors="replace",
                               timeout=10, creationflags=NOWIN)
            first = ((r.stdout or r.stderr or "").strip().splitlines() or [""])[0]
            if r.returncode == 0:
                ok(f"Deno: {first[:80]}")
            else:
                warn("Deno найден, но не запускается — YouTube может не расшифровать JS.")
        except Exception as ex:
            warn(f"Deno найден, но не запускается: {ex}")
    else:
        warn("Deno не найден — он скачается автоматически при первом скачивании YouTube (нужен для JS-расшифровки).")

    if os.path.isfile(YT_COOKIES):
        try:
            import http.cookiejar
            jar = http.cookiejar.MozillaCookieJar(YT_COOKIES)
            jar.load(ignore_discard=True, ignore_expires=True)
            cookies = list(jar)
            yt_cookies = [c for c in cookies if "youtube" in (c.domain or "") or "google" in (c.domain or "")]
            auth_names = {"SID", "__Secure-1PSID", "__Secure-3PSID", "__Secure-3PSIDTS",
                          "SAPISID", "__Secure-1PAPISID", "__Secure-3PAPISID", "LOGIN_INFO"}
            auth = [c for c in yt_cookies if c.name in auth_names]
            when = time.strftime("%d.%m %H:%M", time.localtime(os.path.getmtime(YT_COOKIES)))
            if auth:
                ok(f"cookies.txt: {len(cookies)} шт., вход Google/YouTube найден ({len(yt_cookies)} шт. для YouTube/Google), обновлён {when}")
            else:
                warn(f"cookies.txt есть ({len(cookies)} шт.), но входа Google/YouTube не видно — нажмите «Обновить cookies» при закрытом браузере.")
        except Exception as ex:
            warn(f"Не удалось прочитать cookies.txt ({str(ex)[:120]}) — нажмите «Обновить cookies».")
    else:
        warn("cookies.txt нет — для YouTube нажмите «Обновить cookies» (браузер перед этим закройте).")

    model_dir, model_size = "", 0
    for cand in MODEL_CANDIDATES:
        d = os.path.join(cand, speech_model)
        if _model_complete(d):
            model_dir, model_size = d, dir_size(d)
            break
    if model_dir:
        ok(f"Модель речи «{speech_model}» готова ({fmt_size(model_size)})")
    else:
        sizes = {"tiny": "~75 МБ", "base": "~145 МБ", "small": "~470 МБ", "medium": "~1.5 ГБ"}
        need = sizes.get(speech_model, "")
        warn(f"Модель речи «{speech_model}» ещё не скачана{f' ({need})' if need else ''} — скачается при первом распознавании.")
    if ram and ram <= 4.5 and speech_model in ("small", "medium"):
        warn(f"«{speech_model}» на {ram:.1f} ГБ ОЗУ может распознавать очень долго — быстрее «base» или «tiny».")

    tags = None
    ollama_error = ""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open("http://localhost:11434/api/tags", timeout=2.5) as r:
            data = json.load(r)
        tags = sorted({str(m.get("name") or "").strip() for m in (data.get("models") or [])
                       if str(m.get("name") or "").strip()})
    except Exception as ex:
        ollama_error = str(ex)[:100]

    def installed(name):
        return tags is not None and (name in tags or f"{name}:latest" in tags)

    if prov == PROV_OLLAMA:
        if tags is None:
            err(f"Ollama не запущена или недоступна на localhost:11434 ({ollama_error}) — локальный ИИ сейчас не сработает. Запустите Ollama или переключитесь на API.")
        else:
            if tags:
                ok(f"Ollama запущена, моделей: {len(tags)}")
                note("установлены: " + ", ".join(tags[:6]) + ("…" if len(tags) > 6 else ""))
            else:
                warn("Ollama запущена, но моделей нет — скачайте лёгкую модель или переключитесь на API.")
            if installed(ollama_model):
                ok(f"Модель Ollama «{ollama_model}» установлена")
            elif tags:
                warn(f"Модель Ollama «{ollama_model}» не установлена — выполните «ollama pull {ollama_model}» или переключитесь на API.")
        heavy = bool(re.search(r"(?:^|[:_-])(4b|7b|8b|9b|12b|14b|27b|30b|32b|70b)(?:$|[^0-9])", ollama_model.lower()))
        if ram and ram <= 4.5:
            if heavy:
                warn(f"Модель «{ollama_model}» слишком тяжёлая для {ram:.1f} ГБ ОЗУ. Рекомендуется API (OpenRouter) или лёгкая «{rec_ollama}».")
            else:
                warn(f"На этом ПК {ram:.1f} ГБ ОЗУ: локальный ИИ может работать медленно. Если что — API (OpenRouter) или модель «{rec_ollama}».")
    else:
        selected = _key_label(prov)
        if tags is None:
            note(f"Ollama не запущена — не критично, выбран API ({selected}).")
        else:
            ok(f"Ollama запущена, моделей: {len(tags)}" + (" (локальный ИИ доступен как запасной)" if tags else " (моделей нет)"))
        if ram and ram <= 4.5:
            note(f"На этом ПК {ram:.1f} ГБ ОЗУ: локальный ИИ лучше не тяжелее «{rec_ollama}» или через API.")

    raw_plain = {}
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            raw = json.load(f)
        raw_plain = {p: str(raw.get(field) or "").strip() for field, p, _label in KEY_FIELDS}
    except Exception:
        pass
    key_urls = {label: kurl for _mf, _d, _kf, label, kurl in API_MODELS.values()}
    for field, key_prov, label in KEY_FIELDS:
        stored = load_api_key(key_prov)
        plain = raw_plain.get(key_prov, "")
        if stored:
            ok(f"Ключ {label} сохранён в Windows Credential Manager ({len(stored)} симв.)")
            if plain:
                warn(f"В config.json ещё остался открытый ключ {label} — сохраните настройки ещё раз.")
        elif plain:
            warn(f"Ключ {label} пока лежит открытым текстом в config.json — при сохранении перенесётся в Credential Manager.")
        elif prov == key_prov:
            err(f"Ключ {label} не задан — вставьте его в поле «Ключ API» (получить: {key_urls[label]}).")
        else:
            note(f"Ключ {label} не задан — понадобится, если переключитесь на этого провайдера.")

    if prov in API_PROVIDERS:
        _mf, _d, _kf, label, _kurl = API_MODELS[prov]
        ok(f"Провайдер ИИ: API ({label}), модель «{prov_models.get(prov) or 'не задана'}»")
        if prov == PROV_GROQ:
            note("Groq: быстрый бесплатный API; при ошибке 429 подождите минуту или переключитесь.")
        elif prov == PROV_COHERE:
            note("Cohere: бесплатные модели с лимитами; command-a-03-2025 — лучшая, "
                 "command-r7b-12-2024 — быстрая.")
        elif prov == PROV_CLOUDFLARE:
            note("Cloudflare: ключ хранится в формате account_id|API token "
                 "(оба значения из панели Cloudflare).")
        note("Если модель ответит ошибкой (лимит, ключ, нет связи), программа сама "
             f"переключится: выбранная → {fallback_order_text()} → Ollama.")
    else:
        ok(f"Провайдер ИИ: Ollama, модель «{ollama_model}»")

    try:
        from importlib.metadata import version as pkg_version
        ytv = pkg_version("yt-dlp")
        latest = ""
        state_path = os.path.join(DATA_DIR, "ytdlp_update.json")
        if os.path.isfile(state_path):
            with open(state_path, encoding="utf-8") as f:
                latest = str(json.load(f).get("latest") or "")
        if latest and _version_key(latest) > _version_key(ytv):
            note(f"yt-dlp {ytv}: доступна версия {latest} — обновится сам при следующем скачивании.")
        else:
            ok(f"yt-dlp {ytv}" + (f" (последняя проверенная: {latest})" if latest else ""))
    except Exception:
        err("yt-dlp не установлен (pip install yt-dlp).")

    mode_label = {"direct": "напрямую", "proxy": "через системный прокси"}.get(yt_mode, "авто (напрямую → прокси)")
    lines.append(f"Режим YouTube: {mode_label}.")

    if errors:
        lines.append(f"Итого: ошибок — {errors}, предупреждений — {warns}.")
    elif warns:
        lines.append(f"Итого: всё готово, но есть предупреждения: {warns} (см. строки с «!»).")
    else:
        lines.append("Итого: всё готово, ошибок и предупреждений нет.")
    return "\n".join(lines)


def openai_chat(url, host, label, model, system, user, api_key, timeout=300, parse=None,
                stop_event=None):
    """Запрос к OpenAI-совместимому API (OpenRouter, Groq, Cohere и т.п.).

    parse — как достать текст из ответа (по умолчанию формат OpenAI:
    choices[0].message.content); у Cohere формат другой.
    """
    key = (api_key or "").strip()
    if not key:
        raise RuntimeError(f"не задан ключ {label} — вставьте его в поле «Ключ API»")

    def _openai_text(j):
        msg = (j.get("choices") or [{}])[0].get("message") or {}
        return (msg.get("content") or "").strip() or (msg.get("reasoning") or "").strip()
    parse = parse or _openai_text
    body = json.dumps({"model": model, "temperature": 0.3, "max_tokens": 4096,
                       "messages": [{"role": "system", "content": system},
                                    {"role": "user", "content": user}]}).encode("utf-8")
    headers = {"Content-Type": "application/json",
               "Authorization": f"Bearer {key}",
               "User-Agent": "ClipMaker/1.0"}
    if label == "OpenRouter":
        headers["HTTP-Referer"] = "https://github.com/morozzz174/clipmayker"
        headers["X-Title"] = "ClipMaker"
    req = urllib.request.Request(url, data=body, headers=headers)
    last = None
    check_stop_event(stop_event)

    def _request():
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)

    for att in range(1, 4):                      # 429/5xx — временные, повторяем
        check_stop_event(stop_event)
        try:
            j = call_stoppable(_request, stop_event)
        except StopRequested:
            raise
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            if e.code == 402:
                detail += (" — исчерпан бесплатный лимит или нужен платёжный метод "
                           "у провайдера (подробности у провайдера)")
            _AI_LAST[label] = f"{e.code}: {detail[:120]}"   # для индикатора готовности
            if e.code == 403:
                mark_provider_cooldown(label, f"HTTP 403: {detail[:120]}")
            last = RuntimeError(f"{label} вернул {e.code}: {detail}")
            if e.code not in (429, 500, 502, 503, 504):
                raise last                        # ключ/модель/кредиты — повтор бессмысленен
            wait_stoppable(4 * att, stop_event)
            continue
        except Exception as e:
            _AI_LAST[label] = f"нет связи: {str(e)[:120]}"
            last = RuntimeError(f"нет связи с {host}: {e}")
            wait_stoppable(4 * att, stop_event)
            continue
        check_stop_event(stop_event)
        out = (parse(j) or "").strip()
        if out:
            _AI_LAST.pop(label, None)             # ответ получен — ошибок нет
            prov = _label_to_provider(label)
            if prov:
                clear_provider_cooldown(prov)
            return out
        last = RuntimeError(f"модель {model} вернула пустой ответ: {str(j)[:200]}")
        wait_stoppable(2 * att, stop_event)
    raise last


def openrouter_chat(model, system, user, api_key, timeout=300, stop_event=None):
    """Запрос к API OpenRouter (формат OpenAI): https://openrouter.ai/docs"""
    return openai_chat(API_URL, "openrouter.ai", "OpenRouter", model, system, user, api_key,
                       timeout, stop_event=stop_event)


def groq_chat(model, system, user, api_key, timeout=300, stop_event=None):
    """Запрос к API Groq (OpenAI-совместимый): https://console.groq.com/docs"""
    return openai_chat(GROQ_URL, "api.groq.com", "Groq", model, system, user, api_key,
                       timeout, stop_event=stop_event)


def _cohere_text(j):
    """Текст ответа Cohere v2: {"message": {"content": [{"text": …}]}}."""
    content = ((j.get("message") or {}).get("content") or [])
    return "".join(c.get("text", "") for c in content if isinstance(c, dict)).strip()


def cohere_chat(model, system, user, api_key, timeout=300, stop_event=None):
    """Запрос к API Cohere v2: https://docs.cohere.com/reference/chat"""
    return openai_chat(COHERE_URL, "api.cohere.com", "Cohere", model, system, user,
                       api_key, timeout, parse=_cohere_text, stop_event=stop_event)


def sambanova_chat(model, system, user, api_key, timeout=300, stop_event=None):
    """Запрос к API SambaNova Cloud (OpenAI-совместимый)."""
    return openai_chat(SAMBANOVA_URL, "api.sambanova.ai", "SambaNova", model, system, user,
                       api_key, timeout, stop_event=stop_event)


def cloudflare_chat(model, system, user, api_key, timeout=300, stop_event=None):
    """Запрос к Cloudflare Workers AI (OpenAI-совместимый endpoint)."""
    account_id, token = _cloudflare_cred(api_key)
    if not account_id or not token:
        raise RuntimeError("ключ Cloudflare должен быть в формате account_id|API token")
    url = CLOUDFLARE_URL.format(account_id=account_id)
    return openai_chat(url, "api.cloudflare.com", "Cloudflare", model, system, user,
                       token, timeout, stop_event=stop_event)


def pollinations_chat(model, system, user, api_key, timeout=300, stop_event=None):
    """Запрос к Pollinations API (OpenAI-совместимый)."""
    return openai_chat(POLLINATIONS_URL, "gen.pollinations.ai", "Pollinations", model, system,
                       user, api_key, timeout, stop_event=stop_event)


def zai_chat(model, system, user, api_key, timeout=300, stop_event=None):
    """Запрос к Z.AI API (OpenAI-совместимый)."""
    return openai_chat(ZAI_URL, "api.z.ai", "Z.AI", model, system, user, api_key,
                       timeout, stop_event=stop_event)


def hf_chat(model, system, user, api_key, timeout=300, stop_event=None):
    """Запрос к Hugging Face Inference Providers (OpenAI-совместимый router)."""
    return openai_chat(HF_URL, "router.huggingface.co", "Hugging Face", model, system, user,
                       api_key, timeout, stop_event=stop_event)


def oxion_chat(model, system, user, api_key, timeout=300, stop_event=None):
    """Запрос к OxionAI API (OpenAI-совместимый)."""
    return openai_chat(OXION_URL, "oxionai.com", "OxionAI", model, system, user, api_key,
                       timeout, stop_event=stop_event)


def provider_chat(provider, model, system, user, api_key, timeout=300, stop_event=None):
    """Единая точка входа для запроса к выбранному API-провайдеру."""
    if provider == PROV_API:
        return openrouter_chat(model, system, user, api_key, timeout, stop_event=stop_event)
    if provider == PROV_GROQ:
        return groq_chat(model, system, user, api_key, timeout, stop_event=stop_event)
    if provider == PROV_COHERE:
        return cohere_chat(model, system, user, api_key, timeout, stop_event=stop_event)
    if provider == PROV_SAMBANOVA:
        return sambanova_chat(model, system, user, api_key, timeout, stop_event=stop_event)
    if provider == PROV_CLOUDFLARE:
        return cloudflare_chat(model, system, user, api_key, timeout, stop_event=stop_event)
    if provider == PROV_POLLINATIONS:
        return pollinations_chat(model, system, user, api_key, timeout, stop_event=stop_event)
    if provider == PROV_ZAI:
        return zai_chat(model, system, user, api_key, timeout, stop_event=stop_event)
    if provider == PROV_HF:
        return hf_chat(model, system, user, api_key, timeout, stop_event=stop_event)
    if provider == PROV_OXION:
        return oxion_chat(model, system, user, api_key, timeout, stop_event=stop_event)
    raise RuntimeError(f"неизвестный API-провайдер: {provider}")


def make_chat(provider, model, url="", key="", on_switch=None, stop_event=None):
    """Функция (system, user) -> ответ модели с автопереключением.

    Если выбранная модель недоступна (лимит, ключ, нет связи, Ollama выключена),
    пробует следующую по цепочке: выбранная → остальные API-провайдеры по порядку
    AI_ORDER → локальная Ollama последней. on_switch(текст) вызывается
    при каждом переключении — для сообщения в статусе.
    """
    cfg = load_cfg()
    ollama_url = (url or cfg.get("ollama_url") or "http://localhost:11434").strip()
    ollama_model = (cfg.get("ollama_model") or default_ollama_model()).strip()
    chain = [(provider, model, key)] # выбранная — первой
    for p in AI_ORDER:
        if p != provider and load_api_key(p):        # без ключа не пробуем
            _mf, dflt, _kf, _l, _u = API_MODELS[p]
            chain.append((p, (cfg.get(_mf) or dflt).strip(), load_api_key(p)))
    if provider != PROV_OLLAMA:                      # Ollama — последний рубеж
        chain.append((PROV_OLLAMA, ollama_model, ""))

    def _one(p, m, k, s, u):
        if p == PROV_OLLAMA:
            return ollama_chat(ollama_url, m, s, u, stop_event=stop_event)
        return provider_chat(p, m, s, u, k, timeout=300, stop_event=stop_event)

    def chat(s, u):
        errs, tried = [], set()
        check_stop_event(stop_event)

        def next_available():
            for c in chain:
                if c[0] in tried:
                    continue
                if c[0] != PROV_OLLAMA:
                    cd = provider_cooldown(c[0])
                    if cd:
                        tried.add(c[0])
                        lab = API_MODELS[c[0]][3]
                        left = max(1, cd["left"] // 60)
                        errs.append(f"{lab}: временно исключён ({cd['reason']})")
                        if on_switch:
                            on_switch(f"⏸ {lab} временно исключён — {cd['reason']} "
                                      f"(осталось ~{left} мин); пропускаю…")
                        continue
                return c
            return None

        while True:
            cur = next_available()
            if cur is None:
                raise RuntimeError("Все модели недоступны:\n• " + "\n• ".join(errs))
            p, m, k = cur
            label = "Ollama" if p == PROV_OLLAMA else API_MODELS[p][3]
            try:
                check_stop_event(stop_event)
                out = call_stoppable(lambda: _one(p, m, k, s, u), stop_event)
                check_stop_event(stop_event)
                chat.last_provider, chat.last_label, chat.last_model = p, label, m
                if tried and on_switch and not (stop_event and stop_event.is_set()):
                    on_switch(f"✓ {label} ({m}) — работа продолжена на этой модели")
                return out
            except StopRequested:
                raise
            except Exception as e:
                check_stop_event(stop_event)
                tried.add(p)
                why = str(e).replace("\n", " ")[:160]
                cd = provider_cooldown(p) if p != PROV_OLLAMA else None
                if cd:
                    errs.append(f"{label}: {why} (исключён на {max(1, cd['left'] // 60)} мин)")
                else:
                    errs.append(f"{label}: {why}")
                nxt = next_available()
                if nxt and on_switch and not (stop_event and stop_event.is_set()):
                    nl = "Ollama" if nxt[0] == PROV_OLLAMA else API_MODELS[nxt[0]][3]
                    extra = (f"; {label} временно исключён"
                             if cd else "")
                    on_switch(f"⚠ {label} недоступен ({why[:80]}){extra} → пробую {nl}…")

    chat.requested = (provider, model)
    chat.last_provider, chat.last_label, chat.last_model = None, None, None
    return chat


def parse_clips(raw):
    return parse_json(raw).get("clips", [])


def ai_status(provider, model="", url="", key=""):
    """Готовность модели к работе: (уровень, текст) для индикатора.

    Уровни: "ok" — готова, "warn" — есть нюанс (лимит, Ollama не запущена),
    "err" — не работает (нет ключа, модель не установлена, ошибка последнего запроса).
    """
    cfg = load_cfg()
    if provider == PROV_OLLAMA:
        m = (model or cfg.get("ollama_model") or default_ollama_model()).strip()
        u = (url or cfg.get("ollama_url") or "http://localhost:11434").rstrip("/")
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(u + "/api/tags", timeout=3) as r:
                tags = sorted({str(x.get("name") or "").strip()
                               for x in (json.load(r).get("models") or [])})
        except Exception as e:
            return ("err", f"Ollama не запущена на {u} ({str(e)[:60]}) — "
                           "откройте приложение Ollama или выберите API")
        if not tags:
            return ("err", "Ollama запущена, но моделей нет — выполните «ollama pull " + m + "»")
        if m not in tags and f"{m}:latest" not in tags:
            return ("warn", f"Модель «{m}» не установлена (есть: {', '.join(tags[:3])}) — "
                            f"«ollama pull {m}» или возьмите одну из установленных")
        return ("ok", f"Ollama готова: «{m}», моделей {len(tags)}")

    _mf, _d, _kf, label, kurl = API_MODELS[provider]
    k = (key or "").strip() or load_api_key(provider)
    if not k:
        return ("err", f"Нет ключа {label} — вставьте его (получить: {kurl})")
    if provider == PROV_CLOUDFLARE:
        account_id, token = _cloudflare_cred(k)
        if not account_id or not token:
            return ("err", "Ключ Cloudflare должен быть в формате account_id|API token")
    ping_token = _provider_token(provider, k)
    cd = provider_cooldown(provider)
    if cd:
        until = time.strftime("%H:%M:%S", time.localtime(cd["until"]))
        return ("warn", f"{label}: временно исключён до {until} ({cd['reason'][:100]})")
    last = _AI_LAST.get(label)
    if last:
        return ("warn", f"{label}: последняя ошибка — {last}")
    # лёгкая проверка ключа: GET списка моделей (лимит не тратит)
    req = urllib.request.Request(PING_URL[provider],
                                 headers={"Authorization": f"Bearer {ping_token}",
                                          "User-Agent": "ClipMaker/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=6) as r:
            code = r.status
    except urllib.error.HTTPError as e:
        code = e.code
    except Exception as e:
        return ("warn", f"{label}: нет связи ({str(e)[:60]}) — проверьте интернет")
    if code in (401, 403):
        return ("err", f"{label}: ключ не принят (HTTP {code}) — проверьте ключ ({kurl})")
    if code == 402:
        return ("warn", f"{label}: исчерпан бесплатный лимит — подождите или добавьте платёжный метод")
    if code == 429:
        return ("warn", f"{label}: временно перегружен (HTTP 429) — подождите минуту")
    if code >= 500:
        return ("warn", f"{label}: сервер отвечает ошибкой (HTTP {code}) — попробуйте позже")
    return ("ok", f"{label} готова: ключ принят, HTTP {code}")


def parse_json(raw):
    """Достаёт первый {...} из ответа модели: убирает ```json-обёртки и служебные блоки."""
    clean = re.sub(r"```[a-zA-Z0-9_-]*", "", raw)          # только маркеры fences
    tag = "".join(chr(c) for c in (116, 104, 105, 110, 107))   # имя служебного блока
    clean = re.sub("<" + tag + ">.*?</" + tag + ">", "", clean, flags=re.S | re.I)
    m = re.search(r"\{.*\}", clean, flags=re.S)
    return json.loads(m.group(0)) if m else {}


def windows(segs, max_chars=6500):
    """Делим расшифровку на части, чтобы они влезали в контекст модели."""
    out, cur, n = [], [], 0
    for i, s in enumerate(segs):
        line = f"{i}: {s[0]:.0f}-{s[1]:.0f}с: {s[2]}"
        if cur and n + len(line) > max_chars:
            out.append(cur)
            cur, n = [], 0
        cur.append((i, line))
        n += len(line)
    if cur:
        out.append(cur)
    return out


def fit(segs, a, b, lo, hi):
    """Подгоняем выбранный моделью фрагмент под длину lo..hi секунд."""
    if a > b:
        return None
    while b > a and segs[b][1] - segs[a][0] > hi:
        b -= 1
    while b + 1 < len(segs) and segs[b][1] - segs[a][0] < lo:
        b += 1
    d = segs[b][1] - segs[a][0]
    return (a, b) if lo * 0.6 <= d <= hi * 1.3 else None


AI_CACHE_VERSION = 1


def _cache_requested(chat, model):
    if chat is not None:
        r = getattr(chat, "requested", None)
        if isinstance(r, tuple) and len(r) == 2:
            return f"{r[0]}|{r[1]}"
    return f"Ollama (локально)|{model}"


def _ai_cache_file(kind, payload, model, chat):
    raw = json.dumps({"v": AI_CACHE_VERSION, "kind": kind,
                      "requested": _cache_requested(chat, model),
                      "model": model, "payload": payload},
                     ensure_ascii=False, sort_keys=True, default=str)
    key = hashlib.sha1(raw.encode("utf-8")).hexdigest()
    return os.path.join(AI_CACHE_DIR, key + ".json")


def _ai_cache_get(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and isinstance(d.get("raw"), str) and d["raw"].strip():
            return d
    except Exception:
        pass
    return None


def _ai_cache_put(path, raw, requested, actual_label, actual_model):
    try:
        os.makedirs(AI_CACHE_DIR, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"created": time.strftime("%Y-%m-%d %H:%M:%S"),
                       "raw": raw, "requested": requested,
                       "actual_label": actual_label, "actual_model": actual_model},
                      f, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        pass


def _ai_ask(kind, user, model, url, log, chat=None, extra=None, stop_event=None):
    """Запрос к ИИ с кэшем по модели/входу и записью в журнал реального провайдера."""
    check_stop_event(stop_event)
    payload = {"user": user, "extra": extra or {}}
    path = _ai_cache_file(kind, payload, model, chat)
    cached = _ai_cache_get(path)
    if cached:
        lab = cached.get("actual_label") or "?"
        mod = cached.get("actual_model") or model
        log(f"ИИ ({kind}): ответ из кэша (тогда ответил {lab} / {mod}).")
        return cached["raw"]
    requested = _cache_requested(chat, model)
    if chat is not None:
        raw = call_stoppable(lambda: chat(AI_SYSTEM, user), stop_event)
    else:
        raw = ollama_chat(url, model, AI_SYSTEM, user, stop_event=stop_event)
    check_stop_event(stop_event)
    if chat is not None:
        lab = getattr(chat, "last_label", None) or "?"
        mod = getattr(chat, "last_model", None) or model
    else:
        lab, mod = "Ollama", model
    log(f"ИИ ({kind}) ответил: {lab} / {mod}.")
    if stop_event is None or not stop_event.is_set():
        _ai_cache_put(path, raw, requested, lab, mod)
    return raw


def ai_pick(segs, lo, hi, count, model, url, log, chat=None, stop_event=None):
    """Подбор моментов моделью. chat — функция (system, user) -> ответ;
    если не передана, используется локальный Ollama (model, url)."""
    cands = []
    check_stop_event(stop_event)
    for wi, win in enumerate(windows(segs), 1):
        check_stop_event(stop_event)
        first, last = win[0][0], win[-1][0]
        log(f"ИИ анализирует часть {wi}…")
        text = "\n".join(line for _, line in win)
        user = (f"Расшифровка (формат: номер: время в секундах: текст):\n{text}\n\n"
                f"Выбери до {count} лучших фрагментов. Фрагмент: подряд идущие реплики от номера start до номера end "
                f"включительно, длительность {lo}-{hi} секунд. Фрагменты не должны пересекаться. "
                "Для каждого фрагмента придумай цепляющий заголовок (до 60 символов), "
                "текст поверх видео (3-7 слов) и 5 хештегов. "
                'Ответь JSON вида {"clips":[{"start":номер,"end":номер,"score":от 1 до 10,'
                '"title":"заголовок","caption":"текст поверх видео","tags":["хештег","ещё"]}]}')
        try:
            raw = _ai_ask("подбор моментов", user, model, url, log, chat,
                          {"часть": wi, "первый": first, "последний": last,
                           "count": count, "lo": lo, "hi": hi}, stop_event=stop_event)
            check_stop_event(stop_event)
            items = parse_clips(raw)
        except StopRequested:
            raise
        except Exception as e:
            log(f"  часть {wi} пропущена: {e}")
            continue
        for it in items:
            try:
                a, b = max(int(it["start"]), first), min(int(it["end"]), last)
                score = int(it.get("score", 5))
            except (KeyError, TypeError, ValueError):
                continue
            ab = fit(segs, a, b, lo, hi)
            if ab:
                tags = it.get("tags") or []
                if isinstance(tags, str):
                    tags = tags.split()
                tg = " ".join("#" + str(t).lstrip("#") for t in tags if str(t).strip())
                cands.append((score, ab[0], ab[1], str(it.get("title", "")),
                              str(it.get("caption", "")), tg))
    cands.sort(key=lambda c: -c[0])
    chosen = []
    for sc, a, b, t, cap, tg in cands:
        if all(b < ca or a > cb for _, ca, cb, *_ in chosen):
            chosen.append((sc, a, b, t, cap, tg))
        if len(chosen) >= count:
            break
    chosen.sort(key=lambda c: c[1])
    return [(segs[a:b + 1], t, cap, tg) for _, a, b, t, cap, tg in chosen]


def ai_improve(fragment, model, url, log, chat=None, stop_event=None):
    """ИИ улучшает клип: заголовок, текст поверх видео, хештеги, сценарий озвучки.

    fragment — реплики клипа [(t0, t1, text)]. Возвращает словарь с ключами
    title / caption / tags / voice (пустая строка, если модель не дала).
    """
    text = "\n".join(f"{a:.0f}-{b:.0f}с: {t}" for a, b, t, *_ in fragment)
    user = (f"Фрагмент вертикального видео (реплики с таймкодами):\n{text}\n\n"
            "Придумай для этого фрагмента:\n"
            "- title: цепляющий заголовок до 60 символов (выгода, цифра или интрига, без обмана);\n"
            "- caption: текст поверх видео, 3-7 слов, громкий и понятный;\n"
            "- tags: ровно 5 хештегов по теме, без символа #;\n"
            "- voice: сценарий озвучки, 2-3 коротких предложения, разговорным языком, "
            "первая фраза должна цеплять.\n"
            'Ответь JSON вида {"title":"...","caption":"...","tags":["...","..."],"voice":"..."}')
    log("ИИ придумывает заголовок, текст и сценарий…")
    raw = _ai_ask("улучшение клипа", user, model, url, log, chat, stop_event=stop_event)
    d = parse_json(raw)
    tags = d.get("tags") or []
    if isinstance(tags, str):
        tags = tags.split()
    return {"title": str(d.get("title") or "").strip()[:100],
            "caption": str(d.get("caption") or "").strip()[:100],
            "tags": " ".join("#" + str(t).lstrip("#") for t in tags if str(t).strip()),
            "voice": str(d.get("voice") or "").strip()}


def ai_review(fragment, model, url, log, chat=None, stop_event=None):
    """Оценка клипа: держит внимание или слабый, что цепляет и как усилить.

    fragment — [(t0, t1, text, words)]. Возвращает dict с ключами
    score (0-10), verdict, good, bad, fix (пустые строки, если не ответили).
    """
    text = "\n".join(f"{a:.0f}-{b:.0f}с: {t}" for a, b, t, *_ in fragment)
    user = (f"Фрагмент вертикального видео (реплики с таймкодами):\n{text}\n\n"
            "Оцени фрагмент как редактор Shorts/Reels/TikTok:\n"
            "- score: оценка 0-10 (10 — цепляет с первой секунды и держит до конца);\n"
            "- verdict: короткий вердикт до 40 символов, по делу;\n"
            "- good: что в нём работает (1 предложение);\n"
            "- bad: что мешает (1 предложение);\n"
            "- fix: как усилить конкретным действием (1 предложение).\n"
            "Все поля — по-русски, коротко и по делу.\n"
            'Ответь JSON вида {"score":8,"verdict":"...","good":"...","bad":"...","fix":"..."}')
    log("ИИ оценивает клип…")
    raw = _ai_ask("оценка клипа", user, model, url, log, chat, stop_event=stop_event)
    d = parse_json(raw)
    try:
        score = int(float(str(d.get("score")).strip().rstrip("/10")))
    except Exception:
        score = 0
    return {"score": max(0, min(10, score)),
            "verdict": str(d.get("verdict") or "").strip()[:80],
            "good": str(d.get("good") or "").strip()[:300],
            "bad": str(d.get("bad") or "").strip()[:300],
            "fix": str(d.get("fix") or "").strip()[:300]}


def ai_series(fragment, model, url, log, chat=None, stop_event=None):
    """Серия продолжений: 3 идеи следующих роликов с крючками.

    fragment — [(t0, t1, text, words)]. Возвращает список dict
    {title, caption, hook, idea} (до 3 штук).
    """
    text = "\n".join(f"{a:.0f}-{b:.0f}с: {t}" for a, b, t, *_ in fragment)
    user = (f"Ролик (реплики с таймкодами):\n{text}\n\n"
            "Придумай серию из 3 продолжений — следующих вертикальных роликов "
            "на эту же тему, чтобы удержать аудиторию. Для каждого:\n"
            "- title: цепляющий заголовок до 60 символов;\n"
            "- caption: текст поверх видео, 3-7 слов;\n"
            "- hook: крючок — что сказать в первые 2-3 секунды (1 предложение);\n"
            "- idea: о чём ролик (1 предложение).\n"
            "Все поля — по-русски, заголовки цепляющие.\n"
            'Ответь JSON вида {"series":[{"title":"...","caption":"...",'
            '"hook":"...","idea":"..."}]}')
    log("ИИ придумывает серию продолжений…")
    raw = _ai_ask("серия продолжений", user, model, url, log, chat, stop_event=stop_event)
    d = parse_json(raw)
    arr = d.get("series") if isinstance(d, dict) else d
    out = []
    for it in (arr or [])[:3]:
        if isinstance(it, dict):
            out.append({k: str(it.get(k) or "").strip()[:160]
                        for k in ("title", "caption", "hook", "idea")})
    return out


def ai_cover(fragment, model, url, log, chat=None, stop_event=None):
    """Текст для обложки ролика: крупная строка + короткая подпись.

    fragment — [(t0, t1, text, words)]. Возвращает dict {text, sub}
    (sub может быть пустой строкой).
    """
    text = "\n".join(f"{a:.0f}-{b:.0f}с: {t}" for a, b, t, *_ in fragment)
    user = (f"Фрагмент вертикального видео (реплики с таймкодами):\n{text}\n\n"
            "Придумай текст для обложки (thumbnail) этого ролика:\n"
            "- text: 2-5 слов крупно, можно ЗАГЛАВНЫМИ — читается за секунду "
            "и цепляет больше, чем заголовок;\n"
            "- sub: одна короткая подпись под ним (до 40 символов) или пустая строка.\n"
            "Все поля — по-русски, без кавычек внутри значений.\n"
            'Ответь JSON вида {"text":"...","sub":"..."}')
    log("ИИ придумывает текст обложки…")
    raw = _ai_ask("текст обложки", user, model, url, log, chat, stop_event=stop_event)
    d = parse_json(raw)
    return {"text": str(d.get("text") or "").strip()[:60],
            "sub": str(d.get("sub") or "").strip()[:80]}


def _words_fit(words, text, a, b):
    """Слова сегмента под новый текст субтитра.

    Тайминги сохраняем, если слов столько же (whisper считал их точно),
    иначе делим время сегмента пропорционально длине слов.
    """
    parts = [w for w in text.split() if w]
    if not parts:
        return []
    if words and len(parts) == len(words):
        return [[parts[k], words[k][1], words[k][2]] for k in range(len(parts))]
    total = sum(len(w) for w in parts) or 1
    span = max(b - a, 0.01)
    out, t = [], a
    for w in parts:
        d = span * len(w) / total
        out.append([w, t, t + d])
        t += d
    return out


def ai_clean(segs, model, url, log, chat=None, stop_event=None):
    """ИИ почистит субтитры: убирает «эээ», слова-паразиты, повторы, опечатки.

    segs — [(start, end, text, words)]. Тексты переписываются 1:1 (модель
    возвращает массив строк той же длины), тайминги фраз не меняются, слова
    перераспределяются внутри фразы. Окно ошибки не роняет остальные фразы.
    """
    if not segs:
        return list(segs)
    out, win = [], 15                       # фраз в одном запросе
    nudge = ("\nВнимание: строки должны отличаться от исходных — убери «эээ», «ну», "
             "«короче», повторы. Если вернёшь исходные строки, задание не выполнено.")
    for i in range(0, len(segs), win):
        check_stop_event(stop_event)
        part = segs[i:i + win]
        numbered = "\n".join(f"{j + 1}. {s[2]}" for j, s in enumerate(part))
        base = (f"Расшифровка речи вертикального ролика (фразы по порядку):\n{numbered}\n\n"
                "Почисти каждую фразу: убери слова-паразиты («эээ», «эм», «типа», "
                "«короче»), лишние повторы и опечатки, оставь только осмысленный текст. "
                "Смысл и язык не меняй, ничего не добавляй от себя и не сокращай сильно.\n"
                'Ответь JSON-массивом строк той же длины и в том же порядке: '
                '{"lines":["...","..."]}')
        nts = []
        for attempt in (0, 1):              # бесплатная модель может вернуть строки как есть
            arr = []
            try:
                log(f"ИИ чистит субтитры: фразы {i + 1}–{i + len(part)} из {len(segs)}…")
                raw = _ai_ask("чистка субтитров", base + (nudge if attempt else ""),
                              model, url, log, chat,
                              {"часть": i, "попытка": attempt, "всего": len(segs)},
                              stop_event=stop_event)
                check_stop_event(stop_event)
                d = parse_json(raw)
                arr = d if isinstance(d, list) else (d.get("lines") or [])
            except StopRequested:
                raise
            except Exception as e:
                log(f"Окне фраз {i + 1}–{i + len(part)} не удалось ({e}) — оставляю как есть.")
            cand = [" ".join(str(arr[j]).replace("\r", " ").replace("\n", " ").split())
                    if j < len(arr) and str(arr[j]).strip() else "" for j in range(len(part))]
            changed = any(c and c != s[2] for c, s in zip(cand, part))
            if changed or attempt:
                nts = cand
                break
            nts = cand
        for j, s in enumerate(part):
            a, b = s[0], s[1]
            t = s[2]
            words = s[3] if len(s) > 3 else []
            nt = nts[j] if j < len(nts) else ""
            if not nt:
                nt = t
            out.append((a, b, nt, _words_fit(words, nt, a, b)))
    return out


def _duration(path):
    """Длительность видео в секундах (нужна для прогресса распознавания)."""
    if not FFPROBE:
        return 0.0
    try:
        return float(run([FFPROBE, "-v", "error", "-show_entries", "format=duration",
                          "-of", "csv=p=0", path]).strip())
    except Exception:
        return 0.0


def hf_files(repo, endpoint):
    from huggingface_hub import HfApi
    info = HfApi(endpoint=endpoint).model_info(repo, files_metadata=True)
    return [(s.rfilename, int(s.size or 0)) for s in info.siblings]


def _fetch(url, dest, size, log, label, tries=15, stop_event=None):
    """Скачивание одного файла с резюме (Range), повторами и прогрессом в лог."""
    part = dest + ".part"
    check_stop_event(stop_event)
    if os.path.exists(part) and os.path.getsize(part):
        log(f"  {label}: продолжаю с места обрыва ({os.path.getsize(part) // 1048576} МБ)")
    for attempt in range(1, tries + 1):
        check_stop_event(stop_event)
        pos = os.path.getsize(part) if os.path.exists(part) else 0
        if size and pos >= size:
            break
        headers = {"User-Agent": "ClipMaker/1.0"}
        if pos:
            headers["Range"] = f"bytes={pos}-"
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=60) as r:
                if pos and getattr(r, "status", 200) == 200:   # сервер проигнорировал Range — начинаем заново
                    pos = 0
                last = time.time()
                with open(part, "ab" if pos else "wb") as f:
                    while True:
                        check_stop_event(stop_event)
                        chunk = r.read(262144)
                        if not chunk:
                            break
                        f.write(chunk)
                        pos += len(chunk)
                        now = time.time()
                        if now - last >= 2:
                            last = now
                            if size:
                                log(f"  {label}: {pos * 100 // size}% ({pos // 1048576} из {size // 1048576} МБ)")
            got = os.path.getsize(part)
            if size and got != size:
                raise IOError(f"обрыв связи, получено {got} из {size} байт")
            os.replace(part, dest)
            return
        except StopRequested:
            raise
        except Exception as e:
            log(f"  {label}: попытка {attempt}/{tries} — {e}")
            if attempt < tries:
                wait_stoppable(min(3 * attempt, 30), stop_event)
    raise RuntimeError(f"не удалось скачать {label} ({url})")


def _model_complete(d):
    """Модель в папке d на месте целиком? (без манифеста достаточно model.bin + config.json)"""
    mb = os.path.join(d, "model.bin")
    if not (os.path.exists(mb) and os.path.getsize(mb) > 1024 * 1024
            and os.path.exists(os.path.join(d, "config.json"))):
        return False
    mf = os.path.join(d, "files.json")
    if os.path.exists(mf):
        try:
            with open(mf, encoding="utf-8") as f:
                files = json.load(f)
            return all(os.path.exists(os.path.join(d, fn)) and
                       (not sz or os.path.getsize(os.path.join(d, fn)) == sz)
                       for fn, sz in files.items())
        except Exception:
            return True
    return True


def ensure_model(name, log=print, stop_event=None):
    """Гарантированно кладёт модель распознавания речи в MODEL_ROOT/<имя> и возвращает путь к ней.

    Работает без hf_xet (транспорт CAS отключён), умеет продолжать обрыв и переходить на зеркало.
    """
    check_stop_event(stop_event)
    for cand in MODEL_CANDIDATES:
        if _model_complete(os.path.join(cand, name)):
            return os.path.join(cand, name)           # всё на месте — в сеть не ходим

    repo = MODEL_REPOS.get(name, f"Systran/faster-whisper-{name}")
    dest = os.path.join(MODEL_ROOT, name)
    os.makedirs(dest, exist_ok=True)
    manifest = os.path.join(dest, "files.json")

    remote = None
    for ep in HF_ENDPOINTS:
        check_stop_event(stop_event)
        try:
            remote = call_stoppable(lambda _ep=ep: hf_files(repo, _ep), stop_event)
            break
        except StopRequested:
            raise
        except Exception as e:
            log(f"Hugging Face ({ep}) недоступен: {e}")
    if remote is None:
        for cand in MODEL_CANDIDATES:                 # сеть мертва, но модель уже где-то есть
            if _model_complete(os.path.join(cand, name)):
                log("Нет связи с Hugging Face, использую уже скачанную модель.")
                return os.path.join(cand, name)
        raise RuntimeError("Hugging Face недоступен. Проверьте интернет/VPN и нажмите «Найти моменты» ещё раз.")

    todo = [(fn, sz) for fn, sz in remote if not fn.startswith(".") and fn.lower() != "readme.md"]
    for fn, sz in todo:
        check_stop_event(stop_event)
        path = os.path.join(dest, fn)
        if os.path.exists(path) and (not sz or os.path.getsize(path) == sz):
            continue
        if sz >= 1024 * 1024:
            log(f"Скачиваю {fn} ({sz / 1048576:.0f} МБ)…")
        last_err = None
        for ep in HF_ENDPOINTS:
            check_stop_event(stop_event)
            try:
                _fetch(f"{ep}/{repo}/resolve/main/{fn}", path, sz, log, fn,
                       stop_event=stop_event)
                last_err = None
                break
            except StopRequested:
                raise
            except Exception as e:
                last_err = e
                log(f"  {fn}: не вышло через {ep} — {e}")
        if last_err is not None:
            raise RuntimeError(f"Не удалось скачать модель ({fn}). Ошибка: {last_err}")
    try:
        with open(manifest, "w", encoding="utf-8") as f:
            json.dump(dict(todo), f)
    except Exception:
        pass
    return dest


def _eta_text(sec):
    sec = max(int(sec), 0)
    if sec >= 3600:
        return f"{sec // 3600} ч {(sec % 3600) // 60} мин"
    if sec >= 60:
        return f"{sec // 60} мин"
    return f"{sec} с"


def _save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def transcribe(path, model_name, log=print, checkpoint=None, stop_event=None):
    from faster_whisper import WhisperModel
    check_stop_event(stop_event)
    d = ensure_model(model_name, log, stop_event=stop_event)
    check_stop_event(stop_event)
    threads = speech_threads()
    ram = total_ram_gb()
    cap = f" — ограничено для {ram:.1f} ГБ ОЗУ" if 0 < ram <= 4.5 else ""
    log(f"Модель «{model_name}» на месте, распознаю речь (потоков CPU: {threads}{cap})…")
    total = _duration(path)
    out, resume_at = [], 0.0
    if checkpoint and os.path.exists(checkpoint):
        try:
            with open(checkpoint, encoding="utf-8") as f:
                data = json.load(f)
            out = [(float(x[0]), float(x[1]), x[2], [list(w) for w in (x[3] if len(x) > 3 else [])])
                   for x in data if len(x) >= 3]
            if out:
                resume_at = max(float(x[1]) for x in out)
                log(f"Продолжаю распознавание с {hms(resume_at)} — сохранено {len(out)} фраз.")
        except Exception:
            out, resume_at = [], 0.0
    model = WhisperModel(d, device="cpu", compute_type="int8", cpu_threads=threads)
    check_stop_event(stop_event)
    if resume_at >= total > 0:
        return out
    audio_arg, kw = path, {}
    if resume_at > 0:
        from faster_whisper.audio import decode_audio
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        audio = decode_audio(path, sampling_rate=16000)
        clips = []
        for ch in get_speech_timestamps(audio, VadOptions()):
            a, b = ch["start"] / 16000.0, ch["end"] / 16000.0
            if b <= resume_at + 0.05:
                continue
            clips.extend([round(max(a, resume_at), 3), round(b, 3)])
        if not clips:
            return out
        audio_arg, kw = audio, {"clip_timestamps": clips}
    # word_timestamps — тайминги по словам: из них редактор собирает
    # покадровые субтитры (текущее слово подсвечивается)
    segs, _ = model.transcribe(audio_arg, vad_filter=True, condition_on_previous_text=False,
                               word_timestamps=True, **kw)
    last, last_save = 0.0, time.monotonic()
    t0 = time.monotonic()
    dirty = False
    try:
        for s in segs:
            check_stop_event(stop_event)
            if resume_at > 0 and s.end <= resume_at + 0.05:
                continue
            if s.text.strip():
                words = [[w.word.strip(), round(float(w.start), 3), round(float(w.end), 3)]
                         for w in (s.words or []) if w.word.strip()]
                out.append((round(float(s.start), 3), round(float(s.end), 3), s.text.strip(), words))
                dirty = True
            now = time.monotonic()
            if dirty and checkpoint and now - last_save >= 5:
                try:
                    _save_json(checkpoint, out)
                except OSError:
                    pass
                last_save, dirty = now, False
            if total and now - last >= 2:
                last = now
                pct = min(100, int(s.end * 100 / total))
                speed = max(s.end - resume_at, 0.01) / max(now - t0, 0.01)
                eta = (total - s.end) / speed if speed > 0 else 0
                extra = f" · осталось ~{_eta_text(eta)}" if 0 < pct < 100 else ""
                log(f"  распознано: {pct}% ({hms(s.end)} из {hms(total)}){extra}")
    finally:
        if dirty and checkpoint:
            try:
                _save_json(checkpoint, out)
            except OSError:
                pass
    return out


def transcribe_cached(path, model_name, log=print, stop_event=None):
    """Расшифровка с кэшем: один и тот же файл не распознаём дважды."""
    cf = None
    try:
        st = os.stat(path)
        key = hashlib.sha1(f"{os.path.abspath(path)}|{st.st_size}|{int(st.st_mtime)}|{model_name}"
                           .encode("utf-8")).hexdigest()[:20]
        cf = os.path.join(TR_CACHE, key + ".json")
        if os.path.exists(cf):
            with open(cf, encoding="utf-8") as f:
                # старый кэш хранит тройки (без слов) — дополняем пустым списком
                segs = [tuple(x) if len(x) >= 4 else (x[0], x[1], x[2], []) for x in json.load(f)]
            log(f"Расшифровка уже есть в кэше: {len(segs)} фраз — повторно не распознаю.")
            return segs
    except Exception:
        cf = None
    part = cf + ".part" if cf else None
    segs = transcribe(path, model_name, log, part, stop_event)
    if cf:
        try:
            os.makedirs(TR_CACHE, exist_ok=True)
            _save_json(cf, segs)
            if part and os.path.exists(part):
                os.remove(part)
        except OSError:
            pass
    return segs


def make_clip(src, group, out, wd, idx):
    t0, t1 = group[0][0], group[-1][1]
    srt = f"c{idx}.srt"
    write_srt(os.path.join(wd, srt), [(a - t0, b - t0, t) for a, b, t, *_ in group])
    vf = (f"crop=min(iw\\,ih*9/16):ih,scale=1080:1920,setsar=1,"
          f"subtitles={srt}:force_style='{STYLE}'")
    run([FFMPEG, "-y", "-ss", f"{t0:.2f}", "-i", src, "-t", f"{t1 - t0:.2f}", "-vf", vf,
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "160k", out], cwd=wd)


async def _tts_once(text, voice, mp3, srt_path, stop_event=None, rate="+0%", pitch="+0Hz"):
    import edge_tts
    sub = edge_tts.SubMaker()
    stream = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch).stream()
    it = stream.__aiter__()
    try:
        with open(mp3, "wb") as f:
            while True:
                check_stop_event(stop_event)
                task = asyncio.ensure_future(it.__anext__())
                try:
                    while not task.done():
                        if stop_event is not None and stop_event.is_set():
                            task.cancel()
                            try:
                                await task
                            except BaseException:
                                pass
                            raise StopRequested("Остановлено пользователем")
                        await asyncio.sleep(0.1)
                    try:
                        ch = task.result()
                    except StopAsyncIteration:
                        break
                except asyncio.CancelledError as ex:
                    raise StopRequested("Остановлено пользователем") from ex
                if ch["type"] == "audio":
                    f.write(ch["data"])
                elif ch["type"] in ("WordBoundary", "SentenceBoundary"):
                    sub.feed(ch)
    finally:
        close = getattr(it, "aclose", None)
        if close is not None:
            try:
                await close()
            except Exception:
                pass
    with open(srt_path, "w", encoding="utf-8") as f:
        f.write(sub.get_srt())


def tts(text, voice, mp3, srt_path, log=None, stop_event=None, rate="+0%", pitch="+0Hz"):
    """Озвучка текста (edge-tts) с кэшем и повторами.

    Сервис Microsoft иногда рвёт соединение (close code 1006 / rate limit) —
    повторяем с паузой, а готовый результат кладём в кэш, чтобы при
    предпросмотре/сохранении один и тот же текст не запрашивался заново.
    """
    log = log or (lambda m: None)
    check_stop_event(stop_event)
    style = "" if (rate, pitch) == ("+0%", "+0Hz") else f"|{rate}|{pitch}"
    key = hashlib.sha1(f"{voice}{style}|{text}".encode("utf-8")).hexdigest()[:24]
    c_mp3, c_srt = os.path.join(TTS_CACHE, key + ".mp3"), os.path.join(TTS_CACHE, key + ".srt")
    if os.path.exists(c_mp3) and os.path.exists(c_srt) and os.path.getsize(c_mp3) > 500:
        os.makedirs(os.path.dirname(os.path.abspath(mp3)) or ".", exist_ok=True)
        shutil.copyfile(c_mp3, mp3)
        shutil.copyfile(c_srt, srt_path)
        log("Озвучка найдена в кэше, сеть не нужна.")
        return
    last = None
    for attempt in range(1, 6):
        check_stop_event(stop_event)
        try:
            asyncio.run(_tts_once(text, voice, mp3, srt_path, stop_event=stop_event,
                                  rate=rate, pitch=pitch))
            check_stop_event(stop_event)
            if not os.path.exists(mp3) or os.path.getsize(mp3) < 500:
                raise IOError("сервер вернул пустой файл озвучки")
            os.makedirs(TTS_CACHE, exist_ok=True)
            tmp_mp3, tmp_srt = c_mp3 + ".tmp", c_srt + ".tmp"
            shutil.copyfile(mp3, tmp_mp3)
            shutil.copyfile(srt_path, tmp_srt)
            os.replace(tmp_mp3, c_mp3)
            os.replace(tmp_srt, c_srt)
            return
        except StopRequested:
            for p in (mp3, srt_path, c_mp3 + ".tmp", c_srt + ".tmp"):
                try:
                    if os.path.exists(p):
                        os.remove(p)
                except OSError:
                    pass
            raise
        except Exception as e:
            last = e
            for p in (mp3, srt_path):
                try:
                    if os.path.exists(p):
                        os.remove(p)
                except OSError:
                    pass
            log(f"Озвучка: попытка {attempt}/5 — {e}")
            if attempt < 5:
                wait_stoppable(min(3 * attempt, 15), stop_event)
    raise RuntimeError(
        "Не удалось получить озвучку (edge-tts). Обычно это временная проблема "
        "на стороне сервиса или ограничение по IP: подождите несколько минут, "
        "смените голос или сеть/VPN. Подробности: "
        "github.com/rany2/edge-tts/blob/master/TROUBLESHOOTING.md\n"
        f"Последняя ошибка: {last}")


def make_text_video(text, voice, bg, out, wd, idx, log=None, stop_event=None):
    mp3, srt = os.path.join(wd, f"v{idx}.mp3"), f"v{idx}.srt"
    tts(text, voice, mp3, os.path.join(wd, srt), log, stop_event=stop_event)
    dur = float(run([FFPROBE, "-v", "error", "-show_entries", "format=duration",
                     "-of", "csv=p=0", mp3]).strip())
    ext = os.path.splitext(bg)[1].lower() if bg else ""
    if ext in VIDEO_EXT:
        bg_in = ["-stream_loop", "-1", "-i", bg]
    elif ext in IMAGE_EXT:
        bg_in = ["-loop", "1", "-i", bg]
    else:
        bg_in = ["-f", "lavfi", "-i", "color=c=0x15202b:s=1080x1920:r=30"]
    vf = ("scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,"
          f"subtitles={srt}:force_style='{STYLE}'")
    run([FFMPEG, "-y", *bg_in, "-i", mp3, "-t", f"{dur + 0.3:.2f}", "-vf", vf,
         "-map", "0:v", "-map", "1:a", "-r", "30", "-c:v", "libx264", "-preset", "veryfast",
         "-crf", "21", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", out], cwd=wd)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"Нарезка роликов 9:16: текст и озвучка — v{APP_VERSION}")
        self.geometry("780x780")
        self.q = queue.Queue()
        pad = {"padx": 8, "pady": 4}
        ttk.Label(self, text="Источник: вставьте текст или ссылку на видео, либо выберите файл (видео / .txt)").pack(anchor="w", **pad)
        self.src = ScrolledText(self, height=8, wrap="word")
        self.src.pack(fill="x", **pad)
        ttk.Button(self, text="Выбрать файл…", command=self.pick_src).pack(anchor="w", **pad)

        self.out = tk.StringVar(value=os.path.join(os.path.expanduser("~"), "Videos", "clips"))
        self.bg = tk.StringVar()
        self.voice = tk.StringVar(value=list(VOICES)[0])
        self.model = tk.StringVar(value="small")
        self.lo, self.hi = tk.IntVar(value=25), tk.IntVar(value=55)
        self.ai, self.count = tk.BooleanVar(value=False), tk.IntVar(value=5)
        cfg = load_cfg()
        self.ai.set(cfg.get("ai_enabled", True))          # запоминаем прошлый выбор
        prov0 = cfg.get("provider", PROV_OLLAMA)
        if prov0 not in (PROV_OLLAMA,) + API_PROVIDERS:
            prov0 = PROV_OLLAMA
        self.ai_prov = tk.StringVar(value=prov0)
        self._ollama_model = cfg.get("ollama_model", "qwen3:8b")
        self._api_models = {p: cfg.get(field, default)
                            for p, (field, default, _kf, _l, _u) in API_MODELS.items()}
        self._keys = {p: cfg.get(kfield, "")
                      for p, (_mf, _d, kfield, _l, _u) in API_MODELS.items()}
        self.ai_model = tk.StringVar(value=self._ollama_model if prov0 == PROV_OLLAMA
                                     else self._api_models[prov0])
        self.ai_url = tk.StringVar(value=cfg.get("ollama_url", "http://localhost:11434"))
        self.ai_key = tk.StringVar(value=self._keys.get(prov0, ""))

        g = ttk.Frame(self)
        g.pack(fill="x", **pad)
        g.columnconfigure(1, weight=1)
        ttk.Label(g, text="Папка результата").grid(row=0, column=0, sticky="w")
        ttk.Entry(g, textvariable=self.out).grid(row=0, column=1, sticky="ew", padx=6, pady=2)
        ttk.Button(g, text="…", width=3, command=lambda: self.out.set(filedialog.askdirectory() or self.out.get())).grid(row=0, column=2)
        ttk.Label(g, text="Фон для текста (видео/картинка)").grid(row=1, column=0, sticky="w")
        ttk.Entry(g, textvariable=self.bg).grid(row=1, column=1, sticky="ew", padx=6, pady=2)
        ttk.Button(g, text="…", width=3, command=lambda: self.bg.set(filedialog.askopenfilename() or self.bg.get())).grid(row=1, column=2)
        ttk.Label(g, text="Голос озвучки").grid(row=2, column=0, sticky="w")
        ttk.Combobox(g, textvariable=self.voice, values=list(VOICES), state="readonly").grid(row=2, column=1, sticky="ew", padx=6, pady=2)
        ttk.Label(g, text="Модель распознавания речи").grid(row=3, column=0, sticky="w")
        ttk.Combobox(g, textvariable=self.model, values=["tiny", "base", "small", "medium"], state="readonly").grid(row=3, column=1, sticky="ew", padx=6, pady=2)
        ttk.Label(g, text="Длина ролика, сек: от / до").grid(row=4, column=0, sticky="w")
        f = ttk.Frame(g)
        f.grid(row=4, column=1, sticky="w", padx=6)
        ttk.Spinbox(f, from_=10, to=120, textvariable=self.lo, width=5).pack(side="left")
        ttk.Spinbox(f, from_=15, to=180, textvariable=self.hi, width=5).pack(side="left", padx=6)

        f2 = ttk.Frame(g)
        f2.grid(row=5, column=0, columnspan=2, sticky="w", pady=2)
        ttk.Checkbutton(f2, text="Подбирать лучшие моменты через ИИ (Ollama). Макс. роликов:", variable=self.ai).pack(side="left")
        ttk.Spinbox(f2, from_=1, to=30, textvariable=self.count, width=4).pack(side="left", padx=6)
        self.ai_model_lbl = ttk.Label(g, text="Модель Ollama")
        self.ai_model_lbl.grid(row=6, column=0, sticky="w")
        self.ai_model_ent = ttk.Entry(g, textvariable=self.ai_model)
        self.ai_model_ent.grid(row=6, column=1, sticky="ew", padx=6, pady=2)
        self.ai_model_ent.bind("<FocusOut>", lambda e: self.refresh_ai_state())
        self.ai_url_lbl = ttk.Label(g, text="Адрес Ollama")
        self.ai_url_lbl.grid(row=7, column=0, sticky="w")
        self.ai_url_ent = ttk.Entry(g, textvariable=self.ai_url)
        self.ai_url_ent.grid(row=7, column=1, sticky="ew", padx=6, pady=2)
        ttk.Label(g, text="ИИ-провайдер").grid(row=8, column=0, sticky="w")
        ttk.Combobox(g, textvariable=self.ai_prov, values=[PROV_OLLAMA, *API_PROVIDERS],
                     state="readonly").grid(row=8, column=1, sticky="ew", padx=6, pady=2)
        # индикатор готовности модели: ● зелёный/жёлтый/красный + пояснение
        self.ai_state = ttk.Label(g, text="… проверяю готовность модели")
        self.ai_state.grid(row=9, column=0, columnspan=2, sticky="w", padx=6)
        self.ai_state._gen = 0                     # поколение проверки (против гонок)
        self.ai_key_lbl = ttk.Label(g, text="Ключ API")
        self.ai_key_lbl.grid(row=10, column=0, sticky="w")
        self.ai_key_ent = ttk.Entry(g, textvariable=self.ai_key, show="*")
        self.ai_key_ent.grid(row=10, column=1, sticky="ew", padx=6, pady=2)
        self.ai_key_ent.bind("<FocusOut>", lambda e: self.refresh_ai_state())
        self._shown_prov = self.ai_prov.get()
        self.ai_prov.trace_add("write", self.on_prov)
        self.on_prov()                     # показать поля выбранного провайдера

        self.btn = ttk.Button(self, text="Создать ролики", command=self.start)
        self.btn.pack(**pad)
        self.log = ScrolledText(self, height=12, wrap="word")
        self.log.pack(fill="both", expand=True, **pad)
        self.q.put(f"ClipMaker v{APP_VERSION} запущен.")
        threading.Thread(target=self._check_update, daemon=True).start()
        self.poll()

    def _check_update(self):
        """Проверка новой версии на GitHub в фоне (один раз при запуске)."""
        try:
            level, text = check_for_updates()
        except Exception:
            return
        if level == "new":                       # актуальная версия и оффлайн — молчим
            self.q.put("⚠ " + text)

    def pick_src(self):
        p = filedialog.askopenfilename(filetypes=[("Видео и текст", "*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.txt"), ("Все файлы", "*.*")])
        if p:
            self.src.delete("1.0", "end")
            self.src.insert("1.0", p)

    def on_prov(self, *_):
        """Смена провайдера: своя модель и свой ключ у каждого, показываем нужные поля."""
        new = self.ai_prov.get()
        if new != self._shown_prov:
            cur = self.ai_model.get().strip()
            if self._shown_prov == PROV_OLLAMA:
                self._ollama_model = cur or self._ollama_model
            else:                                  # запоминаем модель и ключ уходящего API
                self._api_models[self._shown_prov] = cur or self._api_models[self._shown_prov]
                self._keys[self._shown_prov] = self.ai_key.get().strip()
            self._shown_prov = new
        api = new in API_PROVIDERS
        if api:
            _mf, _d, _kf, label, key_url = API_MODELS[new]
            self.ai_model.set(self._api_models[new])
            self.ai_key.set(self._keys.get(new, ""))
            self.ai_model_lbl.config(text=f"Модель API ({label})")
            self.ai_key_lbl.config(text=f"Ключ {label} ({key_url})")
        else:
            self.ai_model.set(self._ollama_model)
            self.ai_model_lbl.config(text="Модель Ollama")
        self.ai_url_lbl.grid_remove() if api else self.ai_url_lbl.grid()
        self.ai_url_ent.grid_remove() if api else self.ai_url_ent.grid()
        self.ai_key_lbl.grid() if api else self.ai_key_lbl.grid_remove()
        self.ai_key_ent.grid() if api else self.ai_key_ent.grid_remove()
        self.refresh_ai_state()               # готовность модели — сразу при смене провайдера

    def refresh_ai_state(self):
        """Проверить готовность выбранной модели в фоне (результат придёт в poll)."""
        prov = self.ai_prov.get()
        model = self.ai_model.get().strip()
        key = self.ai_key.get().strip() if prov in API_PROVIDERS else ""
        url = self.ai_url.get().strip()
        self.ai_state._gen += 1
        gen = self.ai_state._gen
        self.ai_state.config(text="… проверяю готовность модели")

        def go():
            try:
                res = ai_status(prov, model, url, key)
            except Exception as e:
                res = ("warn", f"не удалось проверить: {str(e)[:80]}")
            self.q.put(("state", gen, res))

        threading.Thread(target=go, daemon=True).start()

    def _show_state(self, gen, res):
        if gen != self.ai_state._gen:          # уже запущена более новая проверка
            return
        level, text = res or ("warn", "")
        color = {"ok": "#1a7f37", "warn": "#b26a00", "err": "#c62828"}.get(level, "#b26a00")
        self.ai_state.config(text="● " + (text or ""), foreground=color)

    def poll(self):
        while not self.q.empty():
            m = self.q.get()
            if m is None:
                self.btn.config(state="normal")
                self.refresh_ai_state()        # работа кончилась — перепроверить готовность
            elif isinstance(m, tuple) and m and m[0] == "state":
                self._show_state(m[1], m[2])
            else:
                self.log.insert("end", m + "\n")
                self.log.see("end")
        self.after(200, self.poll)

    def start(self):
        src = self.src.get("1.0", "end").strip()
        if not src:
            self.q.put("Вставьте источник: текст, ссылку или путь к файлу.")
            return
        self.btn.config(state="disabled")
        prov = self.ai_prov.get()
        cur = self.ai_model.get().strip()
        if prov == PROV_OLLAMA:
            self._ollama_model = cur or self._ollama_model
        else:
            field, default, kfield, _l, _u = API_MODELS[prov]
            self._api_models[prov] = cur or default
            self._keys[prov] = self.ai_key.get().strip()
        cfg = load_cfg()
        cfg.update(provider=prov, ollama_model=self._ollama_model, ollama_url=self.ai_url.get().strip(),
                   ai_enabled=self.ai.get())
        for p, (mfield, _d, kfield, _l, _u) in API_MODELS.items():
            cfg[mfield] = self._api_models.get(p, "")
            cfg[kfield] = self._keys.get(p, "")
        save_cfg(cfg)                                    # ключи уходят в Windows Credential Manager
        chat = make_chat(prov, cur, self.ai_url.get().strip(), self.ai_key.get().strip(),
                         on_switch=lambda m: self.q.put("→ " + m))
        args = (src, self.out.get(), VOICES[self.voice.get()], self.model.get(),
                self.lo.get(), self.hi.get(), self.bg.get().strip().strip('"'),
                self.ai.get(), self.ai_model.get().strip(), self.ai_url.get().strip(), self.count.get(), chat)
        threading.Thread(target=self.work, args=args, daemon=True).start()

    def work(self, src, out_dir, voice, model, lo, hi, bg, ai, ai_model, ai_url, count, chat=None):
        log = self.q.put
        try:
            if not (FFMPEG and FFPROBE):
                raise RuntimeError("Не найден ffmpeg. Установите: winget install Gyan.FFmpeg (и перезапустите программу).")
            os.makedirs(out_dir, exist_ok=True)
            kind, data = detect(src)
            base, made = time.strftime("%Y%m%d_%H%M%S"), 0
            with tempfile.TemporaryDirectory() as wd:
                if kind == "url":
                    log("Скачиваю видео…")
                    opts = ydl_opts({"format": "bv*[height<=1080]+ba/b[height<=1080]/b", "quiet": True,
                                     "outtmpl": os.path.join(wd, "src.%(ext)s"), "merge_output_format": "mp4"})
                    yt_download(data, opts, log, mode=load_cfg().get("yt_mode", "auto"))
                    data, kind = glob.glob(os.path.join(wd, "src.*"))[0], "video"
                if kind == "video":
                    log("Распознаю речь (при первом запуске модель скачивается ~480 МБ, это долго)…")
                    segs = transcribe_cached(data, model, log)
                    if not segs:
                        log("Речь не распознана (в видео нет речи или она не разборчива) — нечего нарезать.")
                    picks = []
                    if ai and segs:
                        log("Подбираю лучшие моменты через ИИ…" if not chat else
                            "Подбираю лучшие моменты через ИИ (API)…")
                        try:
                            picks = ai_pick(segs, lo, hi, count, ai_model, ai_url, log, chat)
                        except Exception as e:
                            if chat:
                                log(f"ИИ (API) недоступен: {e}")
                            else:
                                log(f"ИИ недоступен ({e}). Запустите Ollama и проверьте имя модели.")
                        if not picks:
                            log("ИИ ничего не выбрал, делаю обычную нарезку.")
                    if not picks:
                        picks = [(g, "", "", "") for g in plan_clips(segs, lo, hi)]
                    log(f"Роликов: {len(picks)}")
                    for i, (grp, title, _cap, _tags) in enumerate(picks, 1):
                        log(f"Ролик {i}/{len(picks)}: {title or 'без названия'}…")
                        safe = re.sub(r'[\\/:*?"<>|\r\n]+', " ", title).strip()[:40]
                        name = f"{base}_{i:02}" + (f"_{safe}" if safe else "") + ".mp4"
                        make_clip(data, grp, os.path.join(out_dir, name), wd, i)
                        made += 1
                else:
                    parts = split_text(data, int(hi * 2.3))
                    log(f"Частей текста (роликов): {len(parts)}")
                    for i, part in enumerate(parts, 1):
                        log(f"Озвучка и сборка {i}/{len(parts)}…")
                        make_text_video(part, voice, bg if os.path.isfile(bg) else "",
                                        os.path.join(out_dir, f"{base}_{i:02}.mp4"), wd, i, log)
                        made += 1
            log(f"Готово. Роликов: {made}. Папка: {out_dir}")
            if hasattr(os, "startfile"):
                os.startfile(out_dir)
        except Exception as e:
            log(f"Ошибка: {str(e)[-600:]}")
        finally:
            log(None)


if __name__ == "__main__":
    App().mainloop()
