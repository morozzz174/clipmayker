"""Редактор роликов 9:16: видно нарезку, можно менять границы, текст, озвучку и музыку.
Запуск: python editor.py   (рядом должен лежать app.py)"""
import glob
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
from dataclasses import dataclass, replace

from PySide6.QtCore import QObject, QPointF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QIcon, QImage, QKeySequence,
                          QPainter, QPainterPath, QPen, QPixmap, QShortcut)
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
                               QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMainWindow,
                               QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSlider, QSpinBox,
                               QStyle, QTabWidget, QVBoxLayout, QWidget)

import app as core
import make3d

FONTS = ["Arial", "Arial Black", "Impact", "Verdana", "Trebuchet MS", "Segoe UI"]
COLORS = {"Белый": "&H00FFFFFF", "Жёлтый": "&H0000FFFF", "Оранжевый": "&H0000A5FF",
          "Голубой": "&H00FFFF00", "Зелёный": "&H0000FF00", "Розовый": "&H00FF00FF",
          "Чёрный": "&H00000000"}
CAP_FONT_SIZE = 11          # текст сверху — меньше субтитров
CAP_MARGIN_V = 8            # меньше MarginV — выше к верхнему краю
CAP_PREVIEW_RATIO = 0.038
CAP_PREVIEW_MARGIN = 0.026
SUB_PREVIEW_RATIO = 0.055
SUB_PREVIEW_MARGIN = 0.045
SUB_FONT_SIZE = 16
AI_MOVIES_DIR = os.path.join(core.DATA_DIR, "ai_movies")


def cap_style(font="Arial", color="&H00FFFFFF"):
    """Текст сверху: позиция задаётся тегом {\\an8} в тексте (см. render)."""
    return (f"FontName={font},FontSize={CAP_FONT_SIZE},Bold=1,Outline=2,"
            f"Alignment=2,MarginV={CAP_MARGIN_V},PrimaryColour={color},OutlineColour=&H00000000")


def sub_style(font="Arial", color="&H00FFFFFF", scale=1.0):
    """Субтитры: по центру снизу."""
    size = max(8, int(round(SUB_FONT_SIZE * scale)))
    return (f"FontName={font},FontSize={size},Bold=1,PrimaryColour={color},"
            f"OutlineColour=&H00000000,Outline=2,Shadow=1,Alignment=2,MarginV=45")


# --- покадровые субтитры (ASS: событие на каждое слово) ---
ASS_SIZE = 53        # = FontSize 16 при PlayRes 288 (старые SRT): 16*960/288
HILITE = "&H0000FFFF"          # жёлтая подсветка текущего слова (ASS в BGR)
HILITE_DARK = "&H00FFFFFF"     # белая — если основной текст жёлтый
HILITE_RGB = (255, 255, 0)     # то же жёлтое для превью в плеере


def ass_ts(t):
    """Время ASS: H:MM:SS.CC (сотые доли секунды)."""
    cs = int(round(max(t, 0) * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02}:{s:02}.{cs:02}"


def ass_esc(s):
    """Экранирование текста события ASS (фигурные скобки — это теги)."""
    return str(s).replace("{", "(").replace("}", ")").replace("\r", " ").replace("\n", "\\N")


def write_ass(path, sub, font, color, scale=1.0):
    """Субтитры по словам: событие на каждое слово, текущее подсвечено.

    sub — [(start, end, text, words)] уже в секундах клипа. Стиль записан
    в самом файле (PlayRes 540x960), force_style не нужен.
    scale — размер субтитров относительно стандартного (1.0 = как раньше).
    """
    ass_size = max(12, int(round(ASS_SIZE * scale)))
    hilite = HILITE_DARK if color == HILITE else HILITE
    ev = []
    for a, b, t, words in sub:
        ws = [w for w in (words or []) if len(w) >= 3 and w[2] > w[1]]
        if not ws:                                   # без слов — фраза целиком
            ev.append((a, b, ass_esc(t)))
            continue
        for k, w in enumerate(ws):
            start = max(a, min(w[1], b))
            # держим событие до начала следующего слова — без мигания пауз
            end = ws[k + 1][1] if k + 1 < len(ws) else b
            end = max(min(end, b), start + 0.05)
            parts = [f"{{\\c{hilite}&\\b1}}{ass_esc(str(x[0]))}{{\\c{color}&\\b0}}"
                     if j == k else ass_esc(str(x[0])) for j, x in enumerate(ws)]
            ev.append((start, end, " ".join(parts)))
    with open(path, "w", encoding="utf-8") as f:
        f.write("[Script Info]\nScriptType: v4.00+\nPlayResX: 540\nPlayResY: 960\n"
                "WrapStyle: 0\nScaledBorderAndShadow: yes\n\n[V4+ Styles]\n"
                "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
                "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
                "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
                "Alignment, MarginL, MarginR, MarginV, Encoding\n"
                f"Style: Default,{font},{ass_size},{color},&H000000FF,&H00000000,"
                "&H7F000000,-1,0,0,0,100,100,0,0,1,2,1,2,10,10,45,1\n\n"
                "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, "
                "MarginV, Effect, Text\n")
        for s, e, txt in ev:
            if e > s:
                f.write(f"Dialogue: 0,{ass_ts(s)},{ass_ts(e)},Default,,0,0,0,,{txt}\n")


def ass_rgb(color):
    """Цвет ASS (&H00BBGGRR) -> (r, g, b) для рисования в плеере."""
    s = str(color).replace("&H", "").replace("&h", "").replace("&", "").strip()
    try:
        return int(s[6:8], 16), int(s[4:6], 16), int(s[2:4], 16)
    except Exception:
        return 255, 255, 255


def paint_tokens(p, width, height, tokens, rgb, family, ratio, pos="top", y0=None, pad=None):
    """Рисует слова с чёрной обводкой по центру — в превью и на обложке.

    tokens — [(слово, подсветить)]; ratio — размер шрифта долями высоты
    (в рендере 46-53 px на 960); pos «top»/«bottom» выбирает край, если
    y0 не задан. pad — отступ от края в пикселях (по умолчанию 4.5% высоты).
    Возвращает нижнюю границу текста (ею можно подогнать подпись снизу).
    """
    if not tokens:
        return 0
    f = QFont(family)
    f.setBold(True)
    f.setPixelSize(max(11, int(height * ratio)))
    fm = QFontMetrics(f)
    maxw = max(width - 20, 60)
    # разбивка на строки по словам — как делает libass
    lines, cur, wsum = [], [], 0
    for tok in tokens:
        tw, sp = fm.horizontalAdvance(tok[0]), (fm.horizontalAdvance(" ") if cur else 0)
        if cur and wsum + sp + tw > maxw:
            lines.append(cur)
            cur, wsum = [], 0
            sp = 0
        cur.append(tok)
        wsum += sp + tw
    if cur:
        lines.append(cur)
    lh = fm.height()
    pad = max(6, int(height * 0.045)) if pad is None else max(6, int(pad))
    if y0 is None:
        total = lh * len(lines)
        y0 = pad if pos == "top" else max(pad, height - total - pad)
    p.setFont(f)
    sw = max(1.0, height * 2 / 960)                    # обводка 2px в рендере
    for line in lines:
        lw = sum(fm.horizontalAdvance(t[0]) for t in line) + fm.horizontalAdvance(" ") * (len(line) - 1)
        x, y = (width - lw) / 2, y0 + fm.ascent()
        for tok, hl in line:
            path = QPainterPath()
            path.addText(QPointF(x, y), f, tok)
            p.setPen(QPen(QColor(0, 0, 0), sw))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)                           # сначала обводка
            p.setPen(Qt.NoPen)
            c = (255, 255, 255) if hl and rgb == HILITE_RGB else \
                (HILITE_RGB if hl else rgb)
            p.setBrush(QColor(*c))
            p.fillPath(path, QColor(*c))
            x += fm.horizontalAdvance(tok) + fm.horizontalAdvance(" ")
        y0 += lh
    return y0


class OverlayText(QWidget):
    """Текст поверх видео с чёрной обводкой — как в готовом ролике.

    tokens — [(слово, подсветить)]; pos «top» — как текст сверху (\\an8),
    «bottom» — как субтитры. Рисует paint_tokens().
    """

    def __init__(self, parent=None, pos="top", ratio=0.05, margin=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._tokens, self._rgb, self._pos, self._ratio = [], (255, 255, 255), pos, ratio
        self._margin = margin
        self.family = "Arial"
        self.hide()

    def set_ratio(self, ratio):
        self._ratio = ratio
        self.update()

    def set_tokens(self, tokens, rgb, family=None):
        if family:
            self.family = family
        self._tokens, self._rgb = tokens or [], rgb or (255, 255, 255)
        self.setVisible(bool(self._tokens))
        if self._tokens:
            self.raise_()
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pad = self.height() * self._margin if self._margin is not None else None
        paint_tokens(p, self.width(), self.height(), self._tokens,
                     self._rgb, self.family, self._ratio, self._pos, pad=pad)


class VideoStage(QWidget):
    """Видео + живой текст поверх: подписи переносятся при изменении размера."""

    def __init__(self):
        super().__init__()
        self.setMinimumSize(480, 270)
        self.setStyleSheet("background-color:#101820;")   # тёмная подложка, как в ролике
        self.vw = QVideoWidget(self)
        self.cap = OverlayText(self, "top", CAP_PREVIEW_RATIO, CAP_PREVIEW_MARGIN)   # текст сверху (как {\an8})
        self.sub = OverlayText(self, "bottom", SUB_PREVIEW_RATIO, SUB_PREVIEW_MARGIN)  # субтитры внизу

    def set_sub_scale(self, scale):
        self.sub.set_ratio(SUB_PREVIEW_RATIO * scale)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        for wdg in (self.vw, self.cap, self.sub):
            wdg.setGeometry(self.rect())


@dataclass
class Clip:
    start: float
    end: float
    title: str = ""
    caption: str = ""
    subs: bool = True
    voice: str = ""
    music: str = ""
    mvol: float = 0.3
    mute: bool = False
    tags: str = ""
    track: bool = True            # кадр сдвигается за героем (автокадр)
    submode: str = "по фразам"    # «по фразам» — строка целиком, «по словам» — покадровые


def fmt(t):
    return f"{int(t // 60)}:{int(t % 60):02}"


def label(i, c):
    return f"{i + 1:02}  {fmt(c.start)}–{fmt(c.end)}  {c.title}"


def fname(t):
    return re.sub(r'[\\/:*?"<>|\r\n]+', " ", t).strip()[:40] or "clip"


def box(cls, *items):
    lay = cls()
    for it in items:
        lay.addWidget(it) if isinstance(it, QWidget) else lay.addLayout(it)
    return lay


def page(lay):
    """Макет → страница для вкладки."""
    w = QWidget()
    w.setLayout(lay)
    return w


# --- тёмная тема: единый QSS на всё приложение ---
DARK_QSS = """
QMainWindow, QWidget { background:#1b1d22; color:#dfe3ea; }
QLabel { color:#dfe3ea; background:transparent; }
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox, QListWidget {
    background:#24272e; color:#e8eaed; border:1px solid #3a3f49; border-radius:5px;
    padding:3px 6px; selection-background-color:#3b6fd4; selection-color:#ffffff;
}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus { border:1px solid #5b8def; }
QComboBox::drop-down { border:none; width:22px; }
QComboBox::down-arrow { border-left:4px solid transparent; border-right:4px solid transparent;
    border-top:5px solid #aeb6c2; margin-right:8px; }
QComboBox QAbstractItemView { background:#24272e; color:#e8eaed; border:1px solid #3a3f49;
    selection-background-color:#3b6fd4; selection-color:#ffffff; }
QPushButton {
    background:#2d313a; color:#e8eaed; border:1px solid #3f4550;
    border-radius:5px; padding:5px 11px;
}
QPushButton:hover { background:#39404c; }
QPushButton:pressed { background:#24272e; }
QPushButton:disabled { color:#79808d; background:#24272e; border:1px solid #2f333b; }
QTabWidget::pane { border:1px solid #3a3f49; background:#1f2228; border-radius:6px; top:-1px; }
QTabBar::tab { background:#24272e; color:#aeb6c2; padding:6px 16px;
    border:1px solid #3a3f49; border-bottom:none;
    border-top-left-radius:6px; border-top-right-radius:6px; margin-right:2px; }
QTabBar::tab:selected { background:#2f3440; color:#ffffff; }
QTabBar::tab:!selected { margin-top:2px; }
QProgressBar { background:#24272e; border:1px solid #3a3f49; border-radius:5px;
    text-align:center; color:#e8eaed; font-size:11px; min-height:16px; }
QProgressBar::chunk { background:#3b6fd4; border-radius:4px; }
QListWidget::item { padding:5px 4px; border-radius:4px; }
QListWidget::item:selected { background:#3b6fd4; color:#ffffff; }
QListWidget::item:hover { background:#2d313a; }
QCheckBox, QRadioButton { color:#dfe3ea; spacing:6px; }
QCheckBox::indicator { width:16px; height:16px; border-radius:3px;
    border:1px solid #3a3f49; background:#24272e; }
QCheckBox::indicator:checked { background:#3b6fd4; border-color:#5b8def; }
QSlider::groove:horizontal { height:6px; background:#24272e; border-radius:3px; }
QSlider::sub-page:horizontal { background:#3b6fd4; border-radius:3px; }
QSlider::handle:horizontal { width:14px; height:14px; margin:-5px 0; border-radius:7px;
    background:#e8eaed; border:1px solid #3a3f49; }
QToolTip { background:#2d313a; color:#e8eaed; border:1px solid #3f4550; padding:3px; }
QScrollBar:vertical { background:#1f2228; width:12px; border-radius:6px; margin:0; }
QScrollBar::handle:vertical { background:#3a3f49; border-radius:6px; min-height:26px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0; width:0; }
QScrollBar:horizontal { background:#1f2228; height:12px; border-radius:6px; margin:0; }
QScrollBar::handle:horizontal { background:#3a3f49; border-radius:6px; min-width:26px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { height:0; width:0; }
"""


def has_audio(path):
    """Есть ли в файле аудиодорожка (тихое видео не должно ломать рендер)."""
    if not core.FFPROBE:
        return True
    try:
        out = core.run([core.FFPROBE, "-v", "error", "-select_streams", "a",
                        "-show_entries", "stream=index", "-of", "csv=p=0", path])
        return bool(out.strip())
    except Exception:
        return True


_YUNET = os.path.join(core.MODEL_ROOT, "face_detection_yunet_2023mar.onnx")
_YUNET_URLS = ("https://github.com/opencv/opencv_zoo/raw/main/models/"
               "face_detection_yunet/face_detection_yunet_2023mar.onnx",
               "https://raw.githubusercontent.com/opencv/opencv_zoo/main/models/"
               "face_detection_yunet/face_detection_yunet_2023mar.onnx")
_track_cache = {}
_model_tried = False


def _ensure_face_model():
    """Качает модель поиска лица (YuNet, ~230 КБ) при первом использовании."""
    global _model_tried
    if _model_tried or os.path.isfile(_YUNET):
        _model_tried = True
        return os.path.isfile(_YUNET)
    _model_tried = True
    import urllib.request
    os.makedirs(os.path.dirname(_YUNET), exist_ok=True)
    for url in _YUNET_URLS:
        try:
            with urllib.request.urlopen(url, timeout=30) as r, open(_YUNET, "wb") as f:
                f.write(r.read())
            if os.path.getsize(_YUNET) > 100_000:
                return True
        except Exception:
            pass
    if os.path.exists(_YUNET):
        os.remove(_YUNET)
    return False


def subject_offset(src, start, end, sample=0.5):
    """Сдвиг кадра 9:16 за героем: возвращает x в пикселях исходника.

    Ищем лицо в кадрах клипа (YuNet), берём медиану позиции крупнейшего лица
    и сдвигаем обрезку так, чтобы герой попадал в центр. Лиц нет (пейзаж,
    текст) или видео уже вертикальное — 0, обычный центр. Результат кэшируется
    по файлу и границам клипа.
    """
    key = (os.path.abspath(src), round(start, 2), round(end, 2))
    if key in _track_cache:
        return _track_cache[key]
    x = 0
    try:
        import cv2
        cap = cv2.VideoCapture(src)
        W = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        H = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        crop_w = min(W, int(H * 9 / 16))
        if W > crop_w and _ensure_face_model():      # только широкие видео
            # порог 0.3: на части кадров лицо справа набирает лишь ~0.31,
            # мусорные срабатывания уходят ниже 0.07
            det = cv2.FaceDetectorYN.create(_YUNET, "", (320, 320), 0.3, 0.3, 5000)
            sample = max(sample, (end - start) / 40)   # не больше ~40 кадров на клип
            centers, t = [], start
            while t < end:
                cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
                ok, frame = cap.read()
                if not ok:
                    break
                h, w = frame.shape[:2]
                if w > 480:                          # детекция на уменьшенном кадре
                    frame = cv2.resize(frame, (480, int(h * 480 / w)))
                sh, sw = frame.shape[:2]
                det.setInputSize((sw, sh))
                faces = det.detect(frame)[1]
                if faces is not None and len(faces):
                    f = max(faces, key=lambda r: r[2] * r[3])   # крупнейшее лицо
                    centers.append((f[0] + f[2] / 2) / sw)
                t += sample
            cap.release()
            if centers:
                centers.sort()
                x = int(round(centers[len(centers) // 2] * W - crop_w / 2))
                x = max(0, min(x, W - crop_w))
        else:
            cap.release()
    except Exception:
        x = 0
    _track_cache[key] = x
    return x


def grab_frame(src, t, out, track=True, size=(1080, 1920)):
    """Один кадр 9:16 под обложку или миниатюру: обрезка как в ролике.

    t — секунда исходника; track — автокадр за героем (тот же x, что в render);
    size — итоговый размер (по умолчанию 1080x1920, для списка клипов — мелкий).
    """
    src, out = os.path.abspath(src), os.path.abspath(out)
    x = subject_offset(src, max(0.0, t - 0.5), t + 0.5) if track else "(iw-ow)/2"
    vf = (f"crop=min(iw\\,ih*9/16):ih:x={x}:y=0,"
          f"scale={int(size[0])}:{int(size[1])},setsar=1")
    core.run([core.FFMPEG, "-y", "-ss", f"{t:.2f}", "-i", src, "-vf", vf,
              "-frames:v", "1", out])
    return out


def draw_cover(path, text, sub, family, rgb):
    """Крупная надпись + подпись поверх кадра — готовая обложка (PNG).

    Текст рисуется той же paint_tokens, что и превью в плеере, поэтому
    обложка совпадает со стилем ролика (шрифт, цвет, чёрная обводка).
    """
    img = QImage(path)
    if img.isNull():
        raise RuntimeError(f"не удалось прочитать кадр: {path}")
    w, h = img.width(), img.height()
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    toks = [(t_, False) for t_ in str(text).split()] if str(text).strip() else []
    # заголовок крупно (доля высоты как в ролике, но пошире) и ближе к центру
    bottom = paint_tokens(p, w, h, toks, rgb, family, 0.085, "top", y0=int(h * 0.18))
    if sub and str(sub).strip():
        paint_tokens(p, w, h, [(t_, False) for t_ in str(sub).split()],
                     rgb, family, 0.038, "top", y0=bottom + int(h * 0.03))
    p.end()
    img.save(path, "PNG")
    return path


def run_ffmpeg(cmd, wd, dur=0.0, prog=None, stop_event=None):
    """ffmpeg с процентами и остановкой: prog(pct) вызывается по ходу рендера."""
    if stop_event is not None and stop_event.is_set():
        raise Stopped("Остановлено пользователем")
    if not prog and not stop_event:
        core.run(cmd, cwd=wd)
        return
    p = subprocess.Popen([cmd[0], "-progress", "pipe:1", "-nostats", *cmd[1:]],
                         cwd=wd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, encoding="utf-8", errors="replace",
                         creationflags=getattr(core, "NOWIN", 0))
    q = queue.Queue()
    err = []

    def pump_out():
        try:
            for line in p.stdout:
                q.put(line)
        finally:
            q.put(None)

    def pump_err():
        try:
            err.extend(p.stderr)
        except Exception:
            pass

    t_out = threading.Thread(target=pump_out, daemon=True)
    t_err = threading.Thread(target=pump_err, daemon=True)
    t_out.start()
    t_err.start()
    last = -1
    stopped = False
    try:
        while True:
            if stop_event is not None and stop_event.is_set():
                stopped = True
                break
            try:
                line = q.get(timeout=0.1)
            except queue.Empty:
                if p.poll() is not None:
                    break
                continue
            if line is None:
                break
            line = line.strip()
            if not dur or dur <= 0 or not line.startswith(("out_time_us=", "out_time_ms=")):
                continue
            try:
                t = int(line.split("=", 1)[1]) / 1e6   # оба в микросекундах
            except ValueError:
                continue
            pct = max(0, min(99, int(t * 100 / dur)))
            if pct != last:
                last = pct
                if prog:
                    prog(pct)
    finally:
        if stopped or p.poll() is None:
            try:
                p.terminate()
                p.wait(timeout=3)
            except Exception:
                try:
                    p.kill()
                    p.wait(timeout=2)
                except Exception:
                    pass
    if stopped:
        raise Stopped("Рендер остановлен пользователем")
    p.wait()
    t_err.join(timeout=1.0)
    t_out.join(timeout=1.0)
    if p.returncode:
        raise RuntimeError("".join(err)[-1500:])
    if prog:
        prog(100)


def _render_cleanup(out, wd, remove_out=True):
    """Убрать частичный результат и временные файлы прерванного рендера."""
    items = [os.path.join(wd, "voice.mp3"), os.path.join(wd, "voice.srt"),
             os.path.join(wd, "s.srt"), os.path.join(wd, "s.ass"),
             os.path.join(wd, "cap.srt")]
    if remove_out:
        items.append(out)
    for p in items:
        try:
            if p and os.path.isfile(p):
                os.remove(p)
        except OSError:
            pass


def render(src, c, segs, out, wd, voice_name, scale=1.0, fast=False, font="Arial",
           color="&H00FFFFFF", prog=None, sub_scale=1.0, stop_event=None):
    """Собираем ролик 9:16 ровно с теми настройками, что видны в окне.

    font / color — шрифт и цвет текста (сверху и субтитры).
    sub_scale — масштаб размера субтитров (1.0 = стандартный).
    """
    # ffmpeg запускается с cwd=wd (там лежат s.srt/cap.srt), поэтому пути к
    # файлам обязаны быть полными — иначе относительный путь ломается.
    if stop_event is not None and stop_event.is_set():
        raise Stopped("Рендер остановлен пользователем")
    src, out, wd = os.path.abspath(src), os.path.abspath(out), os.path.abspath(wd)
    core.require_free_space(wd, core.MIN_FREE_RENDER_GB, "рендера ролика")
    core.require_free_space(os.path.dirname(out) or ".", core.MIN_FREE_RENDER_GB,
                            "сохранения ролика")
    music = os.path.abspath(c.music) if c.music.strip() else ""
    dur = c.end - c.start
    ins = ["-ss", f"{c.start:.2f}", "-t", f"{dur:.2f}", "-i", src]
    aud, n = [], 1                      # (номер входа, громкость)
    src_audio = has_audio(src)
    if not c.mute and src_audio:
        aud.append((0, 1.0))
    if music and os.path.isfile(music):
        ins += ["-stream_loop", "-1", "-i", music]
        aud.append((n, c.mvol))
        n += 1
    if c.voice.strip():
        mp3 = os.path.join(wd, "voice.mp3")
        had_out = os.path.exists(out)
        try:
            core.tts(c.voice, core.VOICES[voice_name], mp3, os.path.join(wd, "voice.srt"),
                     stop_event=stop_event)
        except core.StopRequested:
            _render_cleanup(out, wd, remove_out=not had_out)
            raise Stopped("Озвучка остановлена пользователем") from None
        ins += ["-i", mp3]
        aud.append((n, 1.0))
        n += 1
    if stop_event is not None and stop_event.is_set():
        _render_cleanup(out, wd, remove_out=not os.path.exists(out))
        raise Stopped("Рендер остановлен пользователем")
    sub = []
    for s in segs:
        a, b = s[0], s[1]
        if b <= c.start or a >= c.end:
            continue
        # слова храним в абсолютных секундах исходника — приводим к клипу
        words = [[w[0], max(w[1], c.start) - c.start, min(w[2], c.end) - c.start]
                 for w in (s[3] if len(s) > 3 else []) if len(w) >= 3]
        words = [w for w in words if w[2] > w[1]]
        sub.append((max(a, c.start) - c.start, min(b, c.end) - c.start, s[2], words))
    # {\an8} в тексте — надёжно ставит строку сверху по центру: в этом сборке
    # ffmpeg force_style с Alignment=8/5 ведёт себя неправильно, а тег в
    # диалоге перебивает стиль всегда.
    core.write_srt(os.path.join(wd, "cap.srt"), [(0, dur, "{\\an8}" + c.caption)])
    W, H = int(1080 * scale) // 2 * 2, int(1920 * scale) // 2 * 2
    # автокадр: x за героем; без него — классический центр (iw-ow)/2
    x = subject_offset(src, c.start, c.end) if c.track else "(iw-ow)/2"
    vf = f"crop=min(iw\\,ih*9/16):ih:x={x}:y=0,scale={W}:{H},setsar=1"
    if c.subs and sub:
        if c.submode == "по словам" and any(s[3] for s in sub):
            # стиль запишем в сам файл: force_style перебил бы Fontsize
            write_ass(os.path.join(wd, "s.ass"), sub, font, color, sub_scale)
            vf += ",subtitles=s.ass"
        else:
            core.write_srt(os.path.join(wd, "s.srt"), [(a, b, t) for a, b, t, _ in sub])
            vf += f",subtitles=s.srt:force_style='{sub_style(font, color, sub_scale)}'"
    if c.caption.strip():
        vf += f",subtitles=cap.srt:force_style='{cap_style(font, color)}'"
    cmd = [core.FFMPEG, "-y", *ins, "-vf", vf]
    if not aud:
        cmd += ["-map", "0:v", "-an"]
    else:
        fc = ";".join(f"[{i}:a]volume={v}[a{k}]" for k, (i, v) in enumerate(aud))
        lab = "[a0]"
        if len(aud) > 1:
            fc += ";" + "".join(f"[a{k}]" for k in range(len(aud))) + f"amix=inputs={len(aud)}:duration=longest:normalize=0[m]"
            lab = "[m]"
        cmd += ["-filter_complex", fc, "-map", "0:v", "-map", lab, "-c:a", "aac", "-b:a", "160k"]
    cmd += ["-t", f"{dur:.2f}", "-threads", str(core.video_threads()),
            "-c:v", "libx264", "-preset", "ultrafast" if fast else "veryfast",
            "-crf", "30" if fast else "21", "-pix_fmt", "yuv420p", out]
    try:
        run_ffmpeg(cmd, wd, dur, prog, stop_event=stop_event)
    except core.StopRequested:
        _render_cleanup(out, wd)
        raise Stopped("Рендер остановлен пользователем") from None


class Bus(QObject):
    done = Signal(object, object, object)
    msg = Signal(str)
    stage = Signal(int)        # 0 скачивание, 1 речь, 2 ИИ/нарезка, 3 готово
    prog = Signal(int)         # проценты текущей операции (рендер, скачивание)
    thumb = Signal(int, float, str)   # миниатюра: строка, start клипа, путь к картинке
    st = Signal()              # пересчитать индикатор готовности ИИ


class Stopped(core.StopRequested):
    """Пользователь сам остановил работу кнопкой «Остановить»."""


class Preview(QDialog):
    def __init__(self, path, parent):
        super().__init__(parent)
        self.setWindowTitle("Предпросмотр 9:16")
        self.resize(380, 700)
        vw = QVideoWidget()
        box_ = QVBoxLayout(self)
        box_.addWidget(vw)
        self.p, self.ao = QMediaPlayer(self), QAudioOutput(self)
        self.p.setAudioOutput(self.ao)
        self.p.setVideoOutput(vw)
        self.p.setSource(QUrl.fromLocalFile(path))
        self.p.play()
        self.finished.connect(lambda *_: self.p.stop())


class AiMoviesDialog(QDialog):
    """Галерея готовых ИИ-роликов: просмотр, переключение, повтор, папка."""

    def __init__(self, parent=None, select_path=None):
        super().__init__(parent)
        self.setWindowTitle("🎞 Готовые ИИ-ролики")
        scr = QApplication.primaryScreen()
        if scr is not None:
            g = scr.availableGeometry()
            self.resize(min(1040, max(720, int(g.width() * .84))),
                        min(700, max(540, int(g.height() * .86))))
        else:
            self.resize(1000, 680)
        self.setMinimumSize(660, 500)
        self._select_path = select_path
        self._slider_dragging = False

        lay = QVBoxLayout(self)
        info = QLabel("Недавние ИИ-ролики из папки ClipMaker\\ai_movies (новые сверху). "
                      "Кликните по ролику, чтобы посмотреть.")
        info.setWordWrap(True)
        info.setStyleSheet("color:#cfd8e3; background:#242830; border:1px solid #38404c; "
                           "border-radius:6px; padding:6px;")
        lay.addWidget(info)

        mid = QHBoxLayout()
        self.lst = QListWidget()
        self.lst.setIconSize(QSize(32, 32))
        self.lst.currentRowChanged.connect(self._on_select)
        mid.addWidget(self.lst, 2)

        right = QVBoxLayout()
        self.vw = QVideoWidget()
        self.vw.setMinimumSize(260, 360)
        right.addWidget(self.vw, 1)
        self.meta = QLabel("")
        self.meta.setWordWrap(True)
        self.meta.setStyleSheet("color:#aeb6c2; font-size:11px;")
        right.addWidget(self.meta)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.sliderPressed.connect(self._slider_pressed)
        self.slider.sliderReleased.connect(self._slider_released)
        self.slider.sliderMoved.connect(self._slider_moved)
        right.addWidget(self.slider)
        self.time_lbl = QLabel("0:00 / 0:00")
        self.time_lbl.setStyleSheet("color:#aeb6c2; font-size:11px;")
        right.addWidget(self.time_lbl)
        ctrl = QHBoxLayout()
        self.b_play = QPushButton("▶ Смотреть")
        self.b_play.clicked.connect(self._toggle_play)
        self.b_prev = QPushButton("⏮ Предыдущий")
        self.b_prev.clicked.connect(self._prev)
        self.b_next = QPushButton("Следующий ⏭")
        self.b_next.clicked.connect(self._next)
        self.chk_loop = QCheckBox("Повтор")
        self.chk_loop.setToolTip("Повторять выбранный ролик")
        self.vol = QSlider(Qt.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.setValue(100)
        self.vol.setToolTip("Громкость")
        self.vol.valueChanged.connect(self._set_vol)
        ctrl.addWidget(self.b_play)
        ctrl.addWidget(self.b_prev)
        ctrl.addWidget(self.b_next)
        ctrl.addWidget(self.chk_loop)
        ctrl.addWidget(QLabel("🔊"))
        ctrl.addWidget(self.vol, 1)
        right.addLayout(ctrl)
        mid.addLayout(right, 3)
        lay.addLayout(mid, 1)

        bot = QHBoxLayout()
        b_open = QPushButton("📂 Открыть папку")
        b_open.clicked.connect(self._open_folder)
        b_refresh = QPushButton("🔄 Обновить")
        b_refresh.clicked.connect(lambda: self._refresh())
        b_close = QPushButton("Закрыть")
        b_close.clicked.connect(self.accept)
        bot.addWidget(b_open)
        bot.addWidget(b_refresh)
        bot.addStretch(1)
        bot.addWidget(b_close)
        lay.addLayout(bot)

        self.p = QMediaPlayer(self)
        self.ao = QAudioOutput(self)
        self.p.setAudioOutput(self.ao)
        self.p.setVideoOutput(self.vw)
        self.p.positionChanged.connect(self._on_pos)
        self.p.durationChanged.connect(self._on_dur)
        self.p.errorOccurred.connect(self._on_err)
        self.p.mediaStatusChanged.connect(self._on_status)

        self._refresh()
        self.finished.connect(self._cleanup)

    def _cleanup(self, *_):
        self.p.stop()
        self.p.setSource(QUrl())
        self.p.setVideoOutput(None)

    def closeEvent(self, ev):
        self._cleanup()
        super().closeEvent(ev)

    def _scan(self):
        items = []
        try:
            os.makedirs(AI_MOVIES_DIR, exist_ok=True)
            for f in os.listdir(AI_MOVIES_DIR):
                p = os.path.join(AI_MOVIES_DIR, f)
                if not os.path.isfile(p):
                    continue
                if os.path.splitext(f)[1].lower() not in core.VIDEO_EXT:
                    continue
                try:
                    sz = os.path.getsize(p)
                except OSError:
                    continue
                if sz <= 0:
                    continue
                items.append((os.path.getmtime(p), sz, p))
        except OSError:
            pass
        items.sort(key=lambda x: x[0], reverse=True)
        return items

    def _refresh(self, keep_path=None):
        items = self._scan()
        current = None
        row = self.lst.currentRow()
        if 0 <= row < self.lst.count():
            current = self.lst.item(row).data(Qt.UserRole)
        target = keep_path or current or self._select_path
        icon = self.style().standardIcon(QStyle.SP_MediaPlay)
        self.lst.blockSignals(True)
        self.lst.clear()
        for mt, sz, p in items:
            dt = time.strftime("%d.%m.%Y %H:%M", time.localtime(mt))
            it = QListWidgetItem(f"{dt}  {core.fmt_size(sz)}  {os.path.basename(p)}")
            it.setData(Qt.UserRole, p)
            it.setToolTip(p)
            it.setIcon(icon)
            self.lst.addItem(it)
        row = 0
        if items and target:
            for i in range(self.lst.count()):
                if self.lst.item(i).data(Qt.UserRole) == target:
                    row = i
                    break
        if items:
            self.lst.setCurrentRow(row)
        self.lst.blockSignals(False)
        if not items:
            self.meta.setText("Готовых ИИ-роликов пока нет.\n"
                              "Нажмите «🎬 Создать ИИ-ролик 3D» — готовый ролик появится здесь.")
            self.b_play.setText("▶ Смотреть")
            self.b_play.setEnabled(False)
            self.b_prev.setEnabled(False)
            self.b_next.setEnabled(False)
            self.chk_loop.setEnabled(False)
            self.vol.setEnabled(False)
            self.slider.setEnabled(False)
            self.slider.setRange(0, 0)
            self.time_lbl.setText("0:00 / 0:00")
            self.p.stop()
            self.p.setSource(QUrl())
            return
        self.b_play.setEnabled(True)
        self.chk_loop.setEnabled(True)
        self.vol.setEnabled(True)
        self.slider.setEnabled(True)
        self._on_select(row)

    def _update_nav(self):
        row = self.lst.currentRow()
        n = self.lst.count()
        self.b_prev.setEnabled(row > 0)
        self.b_next.setEnabled(0 <= row < n - 1)

    def _on_select(self, row):
        if row < 0:
            return
        self._update_nav()
        self._load_current()

    def _load_current(self):
        row = self.lst.currentRow()
        if row < 0 or row >= self.lst.count():
            return
        p = self.lst.item(row).data(Qt.UserRole)
        if not p or not os.path.isfile(p):
            return
        self.slider.setRange(0, 0)
        self.time_lbl.setText("0:00 / 0:00")
        self.p.stop()
        self.p.setSource(QUrl.fromLocalFile(p))
        self.p.play()
        self.b_play.setText("⏸ Пауза")
        try:
            sz = os.path.getsize(p)
            mt = os.path.getmtime(p)
            dt = time.strftime("%d.%m.%Y %H:%M", time.localtime(mt))
            self.meta.setText(f"{os.path.basename(p)}\n{dt} · {core.fmt_size(sz)}")
        except OSError:
            self.meta.setText(os.path.basename(p))

    def _toggle_play(self):
        st = self.p.playbackState()
        if st == QMediaPlayer.PlayingState:
            self.p.pause()
            self.b_play.setText("▶ Продолжить")
        elif st == QMediaPlayer.PausedState:
            self.p.play()
            self.b_play.setText("⏸ Пауза")
        else:
            if self.p.position() >= self.p.duration() > 0:
                self.p.setPosition(0)
            self.p.play()
            self.b_play.setText("⏸ Пауза")

    def _prev(self):
        row = self.lst.currentRow()
        if row > 0:
            self.lst.setCurrentRow(row - 1)

    def _next(self):
        row = self.lst.currentRow()
        if row < self.lst.count() - 1:
            self.lst.setCurrentRow(row + 1)

    def _set_vol(self, v):
        self.ao.setVolume(v / 100.0)

    def _slider_pressed(self):
        self._slider_dragging = True

    def _slider_released(self):
        self._slider_dragging = False
        self.p.setPosition(self.slider.value())

    def _slider_moved(self, v):
        if self._slider_dragging:
            self.time_lbl.setText(f"{fmt(v / 1000)} / {fmt(self.p.duration() / 1000)}")

    def _on_pos(self, ms):
        if not self._slider_dragging:
            self.slider.setValue(ms)
        self.time_lbl.setText(f"{fmt(ms / 1000)} / {fmt(self.p.duration() / 1000)}")

    def _on_dur(self, d):
        self.slider.setRange(0, max(0, d))

    def _on_err(self, err, msg):
        self.meta.setText(f"Ошибка воспроизведения: {msg}")

    def _on_status(self, st):
        if st == QMediaPlayer.EndOfMedia:
            self.p.setPosition(0)
            if self.chk_loop.isChecked():
                self.p.play()
                self.b_play.setText("⏸ Пауза")
            else:
                self.b_play.setText("🔁 Смотреть снова")

    def _open_folder(self):
        try:
            os.makedirs(AI_MOVIES_DIR, exist_ok=True)
            os.startfile(AI_MOVIES_DIR)
        except OSError as e:
            self.meta.setText(f"Не удалось открыть папку: {e}")


class TextDialog(QDialog):
    """Окно с готовым текстом (оценка клипа, серия) — результат можно скопировать."""

    def __init__(self, title, text, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(560, 480)
        lay = QVBoxLayout(self)
        ed = QPlainTextEdit(text, self)
        ed.setReadOnly(True)
        ed.setStyleSheet("font-size:13px;")
        lay.addWidget(ed)
        row = QHBoxLayout()
        b_copy = QPushButton("Скопировать")
        b_copy.setToolTip("Скопировать текст в буфер обмена")
        b_copy.clicked.connect(lambda: QApplication.clipboard().setText(ed.toPlainText()))
        b_close = QPushButton("Закрыть")
        b_close.clicked.connect(self.accept)
        row.addWidget(b_copy)
        row.addWidget(b_close)
        lay.addLayout(row)


class AiMovieDialog(QDialog):
    """Промт или тема для самостоятельного 3D-ролика, который придумывает ИИ."""

    def __init__(self, parent=None, default_voice=None):
        super().__init__(parent)
        self.setWindowTitle("🎬 Создать ИИ-ролик 3D")
        self.resize(620, 660)
        self._render = False
        lay = QVBoxLayout(self)
        info = QLabel("Вставьте готовый промт или опишите тему. ИИ придумает связную историю: "
                      "речь, действия и эмоции героев, звуки, фон и музыку (или возьмите свой "
                      "MP3/WAV вместо неё), затем озвучит реплики, добавит звуковое сопровождение "
                      "и соберёт 3D-мультфильм.\n"
                      "Если Blender не установлен, при запуске ролика программа сама предложит "
                      "скачать и установить его.")
        info.setWordWrap(True)
        info.setStyleSheet("color:#cfd8e3; background:#242830; border:1px solid #38404c; "
                           "border-radius:6px; padding:7px;")
        lay.addWidget(info)
        lay.addWidget(QLabel("Промт или тема ролика:"))
        self.prompt_edit = QPlainTextEdit()
        self.prompt_edit.setPlaceholderText(
            "Например: «Кот-детектив расследует кражу сметаны в ночном городе».\n"
            "Или вставьте свой промт: стиль, герои, действие, настроение…")
        self.prompt_edit.setStyleSheet("font-size:13px;")
        lay.addWidget(self.prompt_edit, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel("Длительность:"))
        self._seconds = QSpinBox()
        self._seconds.setRange(8, 60)
        self._seconds.setSingleStep(2)
        self._seconds.setValue(20)
        self._seconds.setSuffix(" с")
        self._seconds.setToolTip("Примерная длительность ролика; ИИ подберёт число сцен под неё")
        row.addWidget(self._seconds)
        row.addWidget(QLabel("Голос:"))
        self._vname = QComboBox()
        self._vname.addItems(list(core.VOICES))
        if default_voice in core.VOICES:
            self._vname.setCurrentText(default_voice)
        self._vname.setToolTip("Голос озвучки реплик: офлайн-голоса Windows (запасной — edge-tts)")
        row.addWidget(self._vname, 1)
        lay.addLayout(row)
        row2 = QHBoxLayout()
        row2.addWidget(QLabel("Кадры:"))
        self._fps = QComboBox()
        for label, value in (("24 кадра/с — плавно", 24), ("30 кадров/с — максимально плавно", 30),
                             ("15 кадров/с — быстрее рендер", 15)):
            self._fps.addItem(label, value)
        self._fps.setToolTip("Частота кадров итогового видео. 24 — оптимально по плавности и времени рендера; "
                             "30 требует примерно на четверть больше времени; 15 быстрее, но заметны рывки.")
        row2.addWidget(self._fps)
        row2.addStretch(1)
        lay.addLayout(row2)
        lay.addWidget(QLabel("Своя музыка (необязательно):"))
        music_row = QHBoxLayout()
        self.music_edit = QLineEdit()
        self.music_edit.setPlaceholderText("MP3, WAV, M4A, AAC, OGG, OPUS, FLAC…")
        self.music_edit.setToolTip("Своя музыкальная дорожка вместо встроенной фоновой музыки ИИ.\n"
                                   "Файл зацикливается до конца ролика, плавно входит и затихает.\n"
                                   "В режиме «Только сценарий» музыка не используется.")
        self.music_edit.setClearButtonEnabled(True)
        music_row.addWidget(self.music_edit, 1)
        b_music = QPushButton("Выбрать…")
        b_music.setToolTip("Выбрать аудиофайл с компьютера (MP3, WAV, M4A, AAC, OGG, OPUS, FLAC, WMA…)")
        b_music.clicked.connect(self.pick_music)
        music_row.addWidget(b_music)
        b_music_clear = QPushButton("Очистить")
        b_music_clear.setToolTip("Убрать свою музыку — ИИ снова добавит свою фоновую")
        b_music_clear.clicked.connect(self.music_edit.clear)
        music_row.addWidget(b_music_clear)
        lay.addLayout(music_row)
        vol_row = QHBoxLayout()
        vol_row.addWidget(QLabel("Громкость музыки:"))
        self.music_vol = QSlider(Qt.Horizontal)
        self.music_vol.setRange(0, 100)
        self.music_vol.setValue(30)
        self.music_vol.setToolTip("Громкость своей музыки относительно речи и звуков (по умолчанию 30%)")
        vol_row.addWidget(self.music_vol, 1)
        self.music_vol_label = QLabel("30%")
        self.music_vol_label.setMinimumWidth(42)
        self.music_vol_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.music_vol.valueChanged.connect(lambda v: self.music_vol_label.setText(f"{v}%"))
        vol_row.addWidget(self.music_vol_label)
        lay.addLayout(vol_row)
        blender = make3d.find_blender(optional=True)
        if blender:
            bl_text = f"Blender найден: {os.path.dirname(blender)}"
            bl_style = "color:#8fd694; background:#1e3226; border:1px solid #32603b;"
        else:
            bl_text = ("Blender не установлен — при нажатии «Создать ролик» предложу скачать "
                       "и установить его автоматически (~400 МБ, без прав администратора).")
            bl_style = "color:#f0c36b; background:#352c1d; border:1px solid #69522b;"
        bl = QLabel(bl_text)
        bl.setWordWrap(True)
        bl.setStyleSheet(bl_style + " border-radius:6px; padding:7px;")
        lay.addWidget(bl)
        hint = QLabel("«Только сценарий» — быстро и без Blender: сохранит .txt и .json (музыка не используется). "
                      "«Создать ролик» — озвучка, звук, 3D-рендер и готовый MP4 в папке "
                      "ClipMaker\\ai_movies. Своя музыка заменяет встроенную фоновую: файл зацикливается "
                      "до конца ролика и плавно затихает. Готовый ролик откроется в финальном просмотрщике; "
                      "все недавние ролики доступны через «🎞 Готовые ИИ-ролики».")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#9fb0c4; font-size:11px;")
        lay.addWidget(hint)
        btns = QHBoxLayout()
        b_script = QPushButton("📝 Только сценарий")
        b_script.setToolTip("ИИ придумает историю и сохранит сценарий текстом и JSON — без озвучки и рендера")
        b_script.clicked.connect(lambda: self._go(False))
        b_create = QPushButton("🎬 Создать ролик")
        b_create.setToolTip("ИИ придумает сценарий, озвучит реплики, сделает звуки/музыку\n"
                            "(или возьмёт выбранную вами) и отрендерит 3D-видео в Blender")
        b_create.clicked.connect(lambda: self._go(True))
        b_cancel = QPushButton("Отмена")
        b_cancel.clicked.connect(self.reject)
        btns.addWidget(b_script)
        btns.addStretch(1)
        btns.addWidget(b_cancel)
        btns.addWidget(b_create)
        lay.addLayout(btns)

    def pick_music(self):
        cur = self.music_edit.text().strip().strip('"').strip("'")
        start = os.path.dirname(cur) if cur and os.path.isdir(os.path.dirname(cur)) else ""
        p, _ = QFileDialog.getOpenFileName(self, "Музыка для ИИ-ролика", start, make3d.MUSIC_FILTER)
        if p:
            self.music_edit.setText(os.path.normpath(p))

    def _go(self, render):
        if not self.prompt_edit.toPlainText().strip():
            QMessageBox.information(self, "Нужен промт или тема",
                                    "Вставьте промт или напишите тему ролика — без этого ИИ не поймёт, что придумывать.")
            self.prompt_edit.setFocus()
            return
        music = self.music_edit.text().strip().strip('"').strip("'")
        if render and music:
            # проверяем файл сразу, до запуска ИИ и рендера — ошибку видно в окне
            try:
                make3d.check_music(music)
            except Exception as e:
                QMessageBox.warning(self, "Не получилось с музыкой", str(e))
                self.music_edit.setFocus()
                return
        self._render = bool(render)
        self.accept()

    def values(self):
        music = self.music_edit.text().strip().strip('"').strip("'")
        return (self.prompt_edit.toPlainText().strip(), self._seconds.value(),
                self._vname.currentText(), self._render, int(self._fps.currentData() or 24),
                music, round(self.music_vol.value() / 100.0, 3))


class LogDialog(QDialog):
    """Живой журнал фоновых действий с временем: скачивание, распознавание, ИИ, рендер."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Журнал действий")
        self.resize(760, 500)
        self.setModal(False)
        lay = QVBoxLayout(self)
        self.current = QLabel("Сейчас: —")
        self.current.setWordWrap(True)
        self.current.setStyleSheet("color:#cfd8e3; background:#242830; border:1px solid #38404c; "
                                   "border-radius:6px; padding:6px;")
        lay.addWidget(self.current)
        self.text = QPlainTextEdit(self)
        self.text.setReadOnly(True)
        self.text.setStyleSheet("font-size:12px;")
        self.text.setMaximumBlockCount(2000)
        lay.addWidget(self.text)
        row = QHBoxLayout()
        b_copy = QPushButton("Скопировать")
        b_copy.setToolTip("Скопировать журнал в буфер обмена")
        b_copy.clicked.connect(lambda: QApplication.clipboard().setText(self.text.toPlainText()))
        b_close = QPushButton("Закрыть")
        b_close.clicked.connect(self.hide)
        row.addWidget(b_copy)
        row.addStretch(1)
        row.addWidget(b_close)
        lay.addLayout(row)

    def set_lines(self, lines):
        self.text.setPlainText("\n".join(lines))
        sb = self.text.verticalScrollBar()
        sb.setValue(sb.maximum())

    def set_current(self, msg):
        self.current.setText("Сейчас: " + (msg or "—"))

    def append_line(self, line):
        self.text.appendPlainText(line)


class CacheDialog(QDialog):
    """Размеры кэшей и очистка временных файлов без удаления настроек и моделей."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Кэш и временные файлы")
        self.resize(600, 360)
        lay = QVBoxLayout(self)
        self.text = QPlainTextEdit(self)
        self.text.setReadOnly(True)
        self.text.setStyleSheet("font-size:13px;")
        lay.addWidget(self.text)
        row1 = QHBoxLayout()
        b_tmp = QPushButton("Очистить кэш расшифровок, озвучки и ИИ")
        b_tmp.setToolTip("Удалить сохранённые расшифровки, файлы озвучки и ответы ИИ. Видео, модели и настройки не тронутся.")
        b_tmp.clicked.connect(self.clear_tmp)
        b_dl = QPushButton("Удалить скачанные исходники…")
        b_dl.setToolTip("Удалить исходные видео из папки загрузок. Их придётся скачать заново.")
        b_dl.clicked.connect(self.clear_dl)
        row1.addWidget(b_tmp)
        row1.addWidget(b_dl)
        lay.addLayout(row1)
        row3 = QHBoxLayout()
        row3.addWidget(QLabel("Хранить скачанные исходники, дней:"))
        self.keep_days = QSpinBox()
        self.keep_days.setRange(0, 365)
        self.keep_days.setSpecialValueText("не удалять")
        self.keep_days.setSuffix(" дн.")
        row3.addWidget(self.keep_days)
        row3.addWidget(QLabel("Лимит папки загрузок:"))
        self.max_gb = QDoubleSpinBox()
        self.max_gb.setRange(0.0, 200.0)
        self.max_gb.setDecimals(1)
        self.max_gb.setSingleStep(0.5)
        self.max_gb.setSpecialValueText("без лимита")
        self.max_gb.setSuffix(" ГБ")
        row3.addWidget(self.max_gb)
        b_save = QPushButton("Сохранить")
        b_save.setToolTip("Сохранить правила автоочистки старых исходников при скачивании.")
        b_save.clicked.connect(self.save_retention)
        row3.addWidget(b_save)
        row3.addStretch(1)
        lay.addLayout(row3)
        row4 = QHBoxLayout()
        b_old = QPushButton("Удалить старые исходники…")
        b_old.setToolTip("Удалить скачанные исходники старше срока хранения или сверх лимита. Текущий проект не тронется.")
        b_old.clicked.connect(self.clear_old)
        row4.addWidget(b_old)
        row4.addStretch(1)
        lay.addLayout(row4)
        row2 = QHBoxLayout()
        b_data = QPushButton("Открыть папку данных")
        b_data.clicked.connect(lambda: self._open(core.DATA_DIR))
        b_models = QPushButton("Открыть папку моделей")
        b_models.clicked.connect(lambda: self._open(core.MODEL_ROOT))
        b_close = QPushButton("Закрыть")
        b_close.clicked.connect(self.accept)
        row2.addWidget(b_data)
        row2.addWidget(b_models)
        row2.addStretch(1)
        row2.addWidget(b_close)
        lay.addLayout(row2)
        kd, mg = core.download_retention()
        self.keep_days.setValue(int(round(kd)))
        self.max_gb.setValue(mg)
        self.refresh()

    def _open(self, path):
        try:
            os.makedirs(path, exist_ok=True)
            os.startfile(path)
        except Exception as ex:
            QMessageBox.warning(self, "Папка", f"Не удалось открыть папку:\n{path}\n\n{ex}")

    def refresh(self):
        lines, total = [], 0
        for e in core.cache_info():
            total += e["size"]
            lines.append(f"{e['title']}: {core.fmt_size(e['size'])} ({e['count']} файлов)\n  {e['path']}")
        lines.append(f"Модели речи: {core.fmt_size(core.dir_size(core.MODEL_ROOT))}\n  {core.MODEL_ROOT}")
        part_count = len(glob.glob(os.path.join(core.TR_CACHE, "*.part")))
        if part_count:
            lines.append(f"Недокачанных чекпоинтов распознавания: {part_count} — удаляются очисткой кэша расшифровок.")
        lines.append(f"\nВсего кэшей и загрузок: {core.fmt_size(total)}")
        kd, mg = core.download_retention()
        lines.append(f"Автоочистка при скачивании: хранить {kd:g} дн., лимит папки {mg:g} ГБ "
                     "(0 — без ограничения; исходник текущего проекта не удаляется).")
        lines.append("Модели речи автоматически не удаляются — если они больше не нужны, удалите ненужные папки вручную.")
        self.text.setPlainText("\n".join(lines))

    def save_retention(self):
        try:
            core.save_download_retention(self.keep_days.value(), self.max_gb.value())
        except Exception as ex:
            QMessageBox.warning(self, "Настройки", f"Не удалось сохранить настройки:\n{ex}")
            return
        self.refresh()

    def clear_old(self):
        kd, mg = self.keep_days.value(), self.max_gb.value()
        if kd <= 0 and mg <= 0:
            QMessageBox.information(self, "Старые исходники",
                                    "Ограничения отключены: хранение без срока и без лимита размера.")
            return
        if QMessageBox.question(self, "Старые исходники",
                                f"Удалить скачанные исходники старше {kd:g} дн. "
                                f"или сверх лимита {mg:g} ГБ?\n"
                                "Текущий проект и недавние файлы не тронутся.",
                                QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) != QMessageBox.Yes:
            return
        removed, freed = core.prune_downloads(kd, mg)
        self.refresh()
        QMessageBox.information(self, "Старые исходники",
                                f"Удалено исходников: {removed}, освобождено: {core.fmt_size(freed)}.")

    def _clear(self, keys, question):
        if QMessageBox.question(self, "Очистка", question, QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) != QMessageBox.Yes:
            return
        removed = freed = 0
        for key in keys:
            n, b = core.clear_cache(key)
            removed += n
            freed += b
        self.refresh()
        QMessageBox.information(self, "Очистка", f"Удалено файлов: {removed}, освобождено: {core.fmt_size(freed)}.")

    def clear_tmp(self):
        self._clear(("transcripts", "tts", "ai_cache"),
                    "Очистить кэш расшифровок, озвучки и ответов ИИ?\nВидео, скачанные исходники, модели и настройки останутся.")

    def clear_dl(self):
        self._clear(("downloads",),
                    "Удалить все скачанные исходники из папки загрузок?\nОни будут скачаны заново при следующем анализе ссылки.")


class Main(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"Редактор роликов 9:16 — v{core.APP_VERSION}")
        _ico = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.ico")
        if os.path.isfile(_ico):
            self.setWindowIcon(QIcon(_ico))        # та же иконка, что у ярлычка на рабочем столе
        self.resize(1400, 860)
        self.wd = tempfile.mkdtemp()
        try:
            core.cleanup_stale_temp()
        except Exception:
            pass
        self.src, self.segs, self.clips = "", [], []
        self.loading = self.busy = False
        self._undo_stack, self._redo_stack = [], []
        self._undo_t, self._undo_row = 0.0, -1
        self._source_limit_sec = 0.0
        self._pending_limit_sec = 0.0
        self._limit_warn_on = False
        self.setAcceptDrops(True)
        self._stop = threading.Event()             # взводится кнопкой «Остановить»
        self._stoppable = False                    # либо идёт анализ (find), его и останавливаем
        self.n = 0
        self.bus = Bus()
        self.bus.done.connect(lambda cb, r, e: cb(r, e))
        self._log_lines = []
        self._log_dialog = None
        self._log_prog_t = 0.0
        self._session_ready = False
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(700)
        self._save_timer.timeout.connect(self.save_session)
        self.bus.msg.connect(self.on_msg)
        self.bus.stage.connect(self.on_stage)
        self.bus.prog.connect(self.on_prog)
        self.bus.thumb.connect(self.on_thumb)
        self.bus.st.connect(self.refresh_ai_state)
        self._thumb_cache = {}                     # (src, start) -> картинка миниатюры
        self._thumb_gen = 0                        # поколение задачи миниатюр
        self._stage_i, self._stage_t0, self._stage_dur, self._stage_err = -1, 0.0, {}, False
        self._stage_stop = False                   # текущий этап прерван пользователем
        self._need_dl = False
        self._tick = QTimer(self)                   # обновляет счётчик секунд текущего этапа
        self._tick.setInterval(1000)
        self._tick.timeout.connect(lambda: self._render_stage() if self._stage_i >= 0 else None)
        self._tick.start()

        self.srcbox = QLineEdit()
        self.srcbox.setPlaceholderText("Ссылка на видео или путь к файлу")
        self.srcbox.setToolTip("Вставьте ссылку на YouTube и др. либо путь к видеофайлу на компьютере")
        self.srcbox.editingFinished.connect(
            lambda: self.load_player(self.srcbox.text().strip().strip('"')))
        steps = QLabel("<b>Как сделать ролик:</b>&nbsp; <b>1.</b> откройте видео или вставьте ссылку &nbsp;→&nbsp; "
                       "<b>2.</b> нажмите «Найти моменты» (ИИ выберет лучшие моменты и напишет заголовки) "
                       "&nbsp;→&nbsp; <b>3.</b> выберите клип в списке и поправьте границы/тексты &nbsp;→&nbsp; "
                       "<b>4.</b> «Сохранить ролик…»<br>"
                       "<b>Или:</b> «🎬 Создать ИИ-ролик 3D» — вставьте промт или напишите тему, "
                       "ИИ придумает сценарий и соберёт 3D-мультфильм. "
                       "Готовые ролики — в «🎞 Готовые ИИ-ролики».")
        steps.setWordWrap(True)
        steps.setStyleSheet("color:#cfd8e3; background:#242830; border:1px solid #38404c; "
                            "border-radius:6px; padding:6px;")
        b_open = QPushButton("Открыть файл…")
        b_open.setToolTip("Выбрать видеофайл с компьютера")
        b_open.clicked.connect(self.open_file)
        b_dl = QPushButton("📂 Папка загрузок")
        b_dl.setToolTip("Где лежат скачанные из интернета исходники:\n" + core.DL_DIR)
        b_dl.clicked.connect(self.open_downloads)
        b_cookies = QPushButton("🍪 Обновить cookies")
        b_cookies.setToolTip("Обновить cookies YouTube из браузера (Yandex/Chrome/Edge/Firefox).\n"
                             "Перед нажатием закройте браузер — иначе он не даст прочитать базу cookies.")
        b_cookies.clicked.connect(self.refresh_cookies)
        b_check = QPushButton("🩺 Проверка")
        b_check.setToolTip("Проверить окружение: ffmpeg, Deno, cookies, модель речи, Ollama, ключ API и место на диске.")
        b_check.clicked.connect(self.check_env)
        b_cache = QPushButton("🧹 Кэш")
        b_cache.setToolTip("Размеры кэшей и скачанных исходников, очистка временных файлов.")
        b_cache.clicked.connect(self.open_cache)
        b_log = QPushButton("📜 Журнал")
        b_log.setToolTip("Окно с журналом фоновых действий и временем: что качается, какие попытки, ошибки и этапы.")
        b_log.clicked.connect(self.open_log)
        self.b_find = QPushButton("Найти моменты")
        self.b_find.setToolTip("Распознать речь и подобрать лучшие моменты.\n"
                               "С включённым «ИИ-подбор» нейросеть сама выберет сильные фрагменты, "
                               "напишет заголовки, текст сверху и хештеги.\n"
                               "Может занять минуту-другую: сначала распознавание речи, потом ИИ.")
        self.b_find.clicked.connect(self.find)
        self.b_stop = QPushButton("⏹ Остановить")
        self.b_stop.setToolTip("Прервать текущую длинную операцию: скачивание, распознавание речи,\n"
                               "ИИ-подбор/чистку/улучшение/оценку/серию/обложку/ИИ-ролик, озвучку,\n"
                               "предпросмотр или сохранение (включая «Сохранить все…»).\n"
                               "Программа не закроется: частичные файлы уберутся, можно начать заново.")
        self.b_stop.clicked.connect(self.stop_work)
        self.b_stop.setVisible(False)              # показываем, только пока что-то идёт
        self.b_movie = QPushButton("🎬 Создать ИИ-ролик 3D")
        self.b_movie.setToolTip("3D-мультфильм по вашему промту или теме — без исходного видео.\n"
                                "Вставьте готовый промт или напишите тему: ИИ придумает сценарий\n"
                                "(речь, действия и эмоции героев, звуки, фон, музыка), озвучит реплики\n"
                                "и соберёт ролик. Можно сохранить только сценарий.\n"
                                "Для готового видео нужен Blender.")
        self.b_movie.clicked.connect(self.ai_movie)
        self.b_movies = QPushButton("🎞 Готовые ИИ-ролики")
        self.b_movies.setToolTip("Открыть просмотр недавних ИИ-роликов из ClipMaker\\ai_movies:\n"
                                 "пересмотреть, переключаться между роликами, повтор, открыть папку.")
        self.b_movies.clicked.connect(self.ai_movies)
        self.stage = QLabel("")
        self.stage.setWordWrap(True)
        self.stage.setStyleSheet("color:#cfd8e3; background:#242830; border:1px solid #38404c; "
                                 "border-radius:6px; padding:5px; font-size:11px;")
        cfg = core.load_cfg()
        self.ai = QCheckBox("ИИ-подбор:")
        self.ai.setChecked(cfg.get("ai_enabled", True))   # запоминаем прошлый выбор
        self.ai.setToolTip("Поручить выбор моментов нейросети: она найдёт самые сильные реплики\n"
                           "и даст заголовки. Без галочки — обычная нарезка по длине.\n"
                           "Состояние галочки запоминается между запусками.")
        self.ai_prov = QComboBox()
        self.ai_prov.addItems([core.PROV_OLLAMA] + list(core.API_PROVIDERS))
        rec_ollama = core.default_ollama_model()
        cloud_names = ", ".join(core.API_MODELS[p][3] for p in core.API_PROVIDERS)
        self.ai_prov.setToolTip("Где считать:\n"
                                "· Ollama — локально и бесплатно (нужна установленная Ollama + модель);\n"
                                f"· облачные API — {cloud_names} (ключ вводится ниже).\n"
                                "Если модель недоступна (лимит, ключ, Ollama выключена) — программа\n"
                                f"сама переключится: выбранная → {core.fallback_order_text()} → Ollama.\n"
                                f"На этом ПК рекомендуется: облачный API или лёгкая модель Ollama «{rec_ollama}».")
        self._shown_prov = cfg.get("provider", core.PROV_OLLAMA)
        if self._shown_prov not in (core.PROV_OLLAMA,) + core.API_PROVIDERS:
            self._shown_prov = core.PROV_OLLAMA
        self.ai_prov.setCurrentText(self._shown_prov)
        self._ollama_model = cfg.get("ollama_model") or rec_ollama
        if self._ollama_model == "qwen3:8b" and rec_ollama != "qwen3:8b":
            self._ollama_model = rec_ollama
        self._api_models = {p: cfg.get(field, default)
                            for p, (field, default, _kf, _l, _u) in core.API_MODELS.items()}
        if self._shown_prov in core.API_PROVIDERS:
            initial_model = self._api_models[self._shown_prov]
        else:
            initial_model = self._ollama_model
        self.model = QLineEdit(initial_model)
        self.model.setToolTip("Модель ИИ для подбора моментов")
        self._keys = {p: cfg.get(kfield, "")
                      for p, (_mf, _d, kfield, _l, _u) in core.API_MODELS.items()}
        initial_key = self._keys.get(self._shown_prov, "")
        self.api_key = QLineEdit(initial_key)
        self.api_key.setEchoMode(QLineEdit.Password)
        self._update_key_hints()
        self.api_key.setVisible(self._shown_prov in core.API_PROVIDERS)
        # индикатор готовности модели: ● зелёный/жёлтый/красный + пояснение
        self.ai_state = QLabel("")
        self.ai_state.setWordWrap(True)
        self.ai_state.setTextFormat(Qt.RichText)
        self.ai_state.setStyleSheet("font-size:11px;")
        self.ai_state.setToolTip("Проверка готовности выбранной модели:\n"
                                 "зелёная — работает, жёлтая — есть нюанс (лимит, перегрузка),\n"
                                 "красная — не готова (нет ключа, Ollama выключена, модель не установлена).\n"
                                 "При отказе программа сама переключится на запасную модель.")
        self._ai_state_gen = 0                      # поколение проверки (против гонок)
        self.ai_prov.currentTextChanged.connect(self.on_prov)
        self.model.editingFinished.connect(self.refresh_ai_state)
        self.api_key.editingFinished.connect(self.refresh_ai_state)
        self.wmodel = QComboBox()
        self.wmodel.addItems(["tiny", "base", "small", "medium"])
        rec = core.default_speech_model()
        self.wmodel.setCurrentText(rec)
        saved_wmodel = cfg.get("speech_model")
        if saved_wmodel and self.wmodel.findText(saved_wmodel) >= 0:
            self.wmodel.setCurrentText(saved_wmodel)
        ram = core.total_ram_gb()
        ram_txt = f" (ОЗУ {ram:.1f} ГБ)" if ram else ""
        self.wmodel.setToolTip("Модель распознавания речи (чем больше, тем точнее и медленнее)."
                               f"\nНа этом ПК{ram_txt} рекомендуется: {rec}.")
        self.yt_mode = QComboBox()
        self.yt_mode.addItems(["авто: напрямую → прокси", "напрямую", "через прокси"])
        yt_mode = cfg.get("yt_mode", "auto")
        self.yt_mode.setCurrentIndex({"auto": 0, "direct": 1, "proxy": 2}.get(yt_mode, 0))
        self.yt_mode.setToolTip("Как скачивать YouTube:\n"
                                "· авто — сначала напрямую, при 403/бот-проверке через системный прокси;\n"
                                "· напрямую — без прокси;\n"
                                "· через прокси — использовать системный прокси Windows.")
        self.yt_first = QSpinBox()
        self.yt_first.setRange(0, 600)
        self.yt_first.setSingleStep(5)
        self.yt_first.setSuffix(" мин")
        self.yt_first.setSpecialValueText("целиком")
        try:
            saved_first = int(round(float(cfg.get("yt_first_min", 0))))
        except (TypeError, ValueError):
            saved_first = 0
        self.yt_first.setValue(max(0, min(600, saved_first)))
        self.yt_first.setToolTip("Скачивать только первые N минут ролика.\n"
                                 "«целиком» (0) — скачать весь исходник.\n"
                                 "YouTube: лишние минуты не качаются и не распознаются.\n"
                                 "На сайтах без поддержки диапазонов может скачаться целиком.")
        self.lst = QListWidget()
        self.lst.setIconSize(QSize(56, 100))     # миниатюра клипа 9:16 в пункте списка
        self.lst.setSpacing(4)
        self.lst.setToolTip("Найденные клипы. Выберите клип — его настройки появятся справа")
        self.lst.currentRowChanged.connect(self.select)
        b_add = QPushButton("+ Клип с текущего места")
        b_add.setToolTip("Создать клип с текущего места плеера (если ИИ ничего не выбрал)")
        b_add.clicked.connect(self.add_clip)
        b_del = QPushButton("Удалить клип")
        b_del.clicked.connect(self.del_clip)
        b_snap_s = QPushButton("⇤ Начало к фразе")
        b_snap_s.setToolTip("Поставить начало клипа на ближайшую границу начала фразы из расшифровки")
        b_snap_s.clicked.connect(lambda: self.snap_to_phrase(False))
        b_snap_e = QPushButton("Конец к фразе ⇥")
        b_snap_e.setToolTip("Поставить конец клипа на ближайшую границу конца фразы из расшифровки")
        b_snap_e.clicked.connect(lambda: self.snap_to_phrase(True))
        self.b_undo = QPushButton("↩ Отмена")
        self.b_undo.setToolTip("Отменить последнее изменение клипов (Ctrl+Z)")
        self.b_undo.setEnabled(False)
        self.b_undo.clicked.connect(self.undo)
        self.b_redo = QPushButton("↪ Повтор")
        self.b_redo.setToolTip("Повторить отменённое изменение клипов (Ctrl+Y или Ctrl+Shift+Z)")
        self.b_redo.setEnabled(False)
        self.b_redo.clicked.connect(self.redo)
        b_last = QPushButton("📂 Последний")
        b_last.setToolTip("Открыть последний сохранённый проект из session.json (текущие правки заменятся)")
        b_last.clicked.connect(self.open_last_session)

        self.vstage = VideoStage()               # видео + живой текст поверх
        self.player, self.ao = QMediaPlayer(self), QAudioOutput(self)
        self.player.setAudioOutput(self.ao)
        self.player.setVideoOutput(self.vstage.vw)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.sliderMoved.connect(self.player.setPosition)
        self.player.durationChanged.connect(lambda d: self.slider.setRange(0, d))
        self.player.positionChanged.connect(self.on_pos)
        self.player.errorOccurred.connect(lambda *a: self.status.setText("Ошибка плеера: " + self.player.errorString()))
        b_play = QPushButton("▶ / ⏸")
        b_play.setToolTip("Воспроизведение / пауза. Клип крутится по кругу")
        b_play.clicked.connect(self.toggle)
        b_s, b_e = QPushButton("Начало здесь"), QPushButton("Конец здесь")
        b_s.setToolTip("Поставить начало клипа на текущей позиции плеера")
        b_e.setToolTip("Поставить конец клипа на текущей позиции плеера")
        self.sp_s, self.sp_e = QDoubleSpinBox(), QDoubleSpinBox()
        for sp in (self.sp_s, self.sp_e):
            sp.setDecimals(1)
            sp.setSingleStep(0.5)
            sp.setRange(0, 36000)
            sp.setSuffix(" с")
        b_s.clicked.connect(lambda: self.sp_s.setValue(self.player.position() / 1000))
        b_e.clicked.connect(lambda: self.sp_e.setValue(self.player.position() / 1000))

        self.ttl = QLineEdit()
        self.ttl.setToolTip("Название клипа — видно в списке слева")
        self.caption = QLineEdit()
        self.caption.setPlaceholderText("Текст сверху на видео")
        self.caption.setToolTip("Короткий громкий текст поверх видео (3-7 слов) — привлекает внимание")
        self.tags = QLineEdit()
        self.tags.setPlaceholderText("#хештег1 #хештег2 …")
        self.tags.setToolTip("Хештеги для описания при публикации — нажмите Ctrl+A, Ctrl+C, чтобы скопировать")
        self.font = QComboBox()
        self.font.addItems(FONTS)
        self.font.setCurrentText(cfg.get("font_text", "Arial"))
        self.font.setToolTip("Шрифт текста поверх видео и субтитров (несколько основных)")
        self.color = QComboBox()
        self.color.addItems(list(COLORS))
        self.color.setCurrentText(cfg.get("text_color", "Белый"))
        self.color.setToolTip("Цвет текста поверх видео и субтитров\n"
                              "(чёрный и белый — с контурной обводкой, читаемо на любом фоне)")
        self.subs = QCheckBox("Субтитры из речи")
        self.subs.setToolTip("Красивые субтитры поверх видео, внизу по центру")
        self.sub_size = QDoubleSpinBox()
        self.sub_size.setDecimals(0)
        self.sub_size.setRange(60, 160)
        self.sub_size.setSingleStep(5)
        self.sub_size.setSuffix(" %")
        try:
            saved_sub = int(round(float(cfg.get("sub_size", 100))))
        except (TypeError, ValueError):
            saved_sub = 100
        self.sub_size.setValue(max(60, min(160, saved_sub)))
        self.sub_size.setToolTip("Размер субтитров: 100% — стандартный.\n"
                                 "Уменьшайте или увеличивайте под свой вкус — превью меняется сразу.")
        self.submode = QComboBox()
        self.submode.addItems(["по фразам", "по словам"])
        self.submode.setToolTip("По фразам — строка целиком.\n"
                                "По словам — покадровые: текст фразы целиком,\n"
                                "текущее слово подсвечено цветом (нужна речь в видео).")
        b_clean = QPushButton("🧹 ИИ почистить субтитры")
        b_clean.setToolTip("ИИ уберёт из расшифровки «эээ», слова-паразиты, повторы\n"
                           "и опечатки — субтитры станут короче и читабельнее.\n"
                           "Тайминги не меняются, речь в видео не трогается.")
        b_clean.clicked.connect(self.clean_subs)
        self.track = QCheckBox("Следить за героем")
        self.track.setToolTip("Кадр 9:16 сдвигается за лицом: если герой в широком видео\n"
                              "стоит сбоку, ролик обрезается по нему, а не по центру.\n"
                              "Если лиц нет — обычный центральный кадр.")
        self.voice = QPlainTextEdit()
        self.voice.setPlaceholderText("Текст озвучки (необязательно)")
        self.voice.setToolTip("Если заполнено — поверх видео озвучивается этот текст (ИИ может придумать\n"
                              "сценарий кнопкой «ИИ улучшить клип»)")
        self.voice.setFixedHeight(90)
        self.vname = QComboBox()
        self.vname.addItems(list(core.VOICES))
        self.vname.setToolTip("Голос озвучки")
        self.music = QLineEdit()
        b_music = QPushButton("Музыка…")
        b_music.setToolTip("Музыкальный фон поверх видео (файл с компьютера)")
        b_music.clicked.connect(self.pick_music)
        self.mvol = QSlider(Qt.Horizontal)
        self.mvol.setRange(0, 100)
        self.mvol.setValue(30)
        self.mvol.setToolTip("Громкость музыки")
        self.mute = QCheckBox("Выключить оригинальный звук")
        b_improve = QPushButton("✨ ИИ улучшить клип")
        b_improve.setToolTip("ИИ для выбранного клипа придумает:\n"
                             "· цепляющий заголовок\n· текст поверх видео\n· 5 хештегов\n"
                             "· сценарий озвучки (если поле озвучки пустое)")
        b_improve.clicked.connect(self.improve)
        b_review = QPushButton("⭐ Оценить клип")
        b_review.setToolTip("ИИ оценит фрагмент по 10-балльной шкале:\n"
                            "что цепляет, что мешает и как усилить одним действием.")
        b_review.clicked.connect(self.review)
        b_series = QPushButton("🎬 Серия: 3 продолжения")
        b_series.setToolTip("ИИ придумает 3 следующих ролика на эту тему:\n"
                            "заголовок, текст поверх видео и крючок для первых секунд.")
        b_series.clicked.connect(self.series)
        b_cover = QPushButton("🖼 Обложка")
        b_cover.setToolTip("Картинка для публикации: кадр из клипа 9:16\n"
                           "с крупной надписью. ИИ предложит текст — его можно поправить.")
        b_cover.clicked.connect(self.cover)
        b_pv, b_save, b_all = QPushButton("Предпросмотр 9:16"), QPushButton("Сохранить ролик…"), QPushButton("Сохранить все…")
        b_pv.setToolTip("Посмотреть выбранный клип в формате 9:16 — с текстами и озвучкой")
        b_save.setToolTip("Сохранить выбранный клип в MP4")
        b_all.setToolTip("Сохранить все найденные клипы одной кнопкой")
        b_pv.clicked.connect(self.preview)
        b_save.clicked.connect(self.save)
        b_all.clicked.connect(self.save_all)
        self.status = QLabel("Откройте видео или вставьте ссылку и нажмите «Найти моменты».")
        self.status.setWordWrap(True)
        self.pbar = QProgressBar()               # проценты скачивания/рендера
        self.pbar.setRange(0, 100)
        self.pbar.setVisible(False)
        self.pbar.setToolTip("Прогресс текущей операции: скачивание или рендер")
        self.btns = [self.b_find, self.b_movie, self.b_movies, b_improve, b_review, b_series, b_cover, b_clean, b_pv, b_save, b_all]

        for sig in (self.ttl.textChanged, self.caption.textChanged, self.tags.textChanged,
                    self.voice.textChanged, self.music.textChanged,
                    self.mvol.valueChanged, self.subs.toggled, self.mute.toggled,
                    self.submode.currentTextChanged, self.track.toggled):
            sig.connect(self.push)
        self.sub_size.valueChanged.connect(self.on_sub_size)
        self.yt_first.valueChanged.connect(self.on_yt_first)
        self.sp_s.valueChanged.connect(lambda _: self.span(False))
        self.sp_e.valueChanged.connect(lambda _: self.span(True))
        self._shortcuts = []
        for keys, fn in (("Ctrl+Z", self.undo), ("Ctrl+Y", self.redo),
                         ("Ctrl+Shift+Z", self.redo)):
            sc = QShortcut(QKeySequence(keys), self)
            sc.activated.connect(fn)
            self._shortcuts.append(sc)
        # шрифт/цвет общие для всех клипов — перерисовываем текст на лету
        for sig in (self.font.currentTextChanged, self.color.currentTextChanged):
            sig.connect(lambda *_: self.update_overlay(self.player.position()))

        left = box(QVBoxLayout, steps, self.srcbox, box(QHBoxLayout, b_open, b_dl),
                   box(QHBoxLayout, b_cookies, b_check),
                   box(QHBoxLayout, b_cache, b_log),
                   box(QHBoxLayout, QLabel("YouTube:"), self.yt_mode),
                   box(QHBoxLayout, QLabel("Скачать первые:"), self.yt_first),
                   box(QHBoxLayout, self.b_find, self.b_stop), self.stage,
                   self.b_movie,
                   self.b_movies,
                   box(QHBoxLayout, QLabel("Модель речи:"), self.wmodel),
                   box(QHBoxLayout, self.ai, self.ai_prov, self.model),
                   box(QHBoxLayout, self.api_key), self.ai_state,
                   self.lst, box(QHBoxLayout, b_add, b_del),
                   box(QHBoxLayout, b_snap_s, b_snap_e),
                   box(QHBoxLayout, self.b_undo, self.b_redo, b_last))
        mid = box(QVBoxLayout, self.vstage, self.slider, box(QHBoxLayout, b_play, b_s, b_e),
                  box(QHBoxLayout, QLabel("Начало"), self.sp_s, QLabel("Конец"), self.sp_e))
        # правая колонка — вкладки: текст, звук, видео; под ними общий статус и прогресс
        tabs = QTabWidget()
        lay_t = box(QVBoxLayout, QLabel("Название"), self.ttl,
                    QLabel("Текст сверху"), self.caption,
                    QLabel("Хештеги (для описания)"), self.tags,
                    box(QHBoxLayout, QLabel("Шрифт"), self.font, QLabel("Цвет"), self.color),
                    box(QHBoxLayout, self.subs, QLabel("режим:"), self.submode),
                    box(QHBoxLayout, QLabel("Размер субтитров:"), self.sub_size),
                    b_clean,
                    b_improve, b_review, b_series, b_cover)
        lay_s = box(QVBoxLayout, QLabel("Озвучка"), self.voice, self.vname,
                    QLabel("Музыка и громкость"),
                    box(QHBoxLayout, self.music, b_music), self.mvol, self.mute)
        lay_v = box(QVBoxLayout, self.track, b_pv, b_save, b_all)
        for lay in (lay_t, lay_s, lay_v):        # пустое место — в конец, а не между полями
            lay.addStretch(1)
        tabs.addTab(page(lay_t), "Текст")
        tabs.addTab(page(lay_s), "Звук")
        tabs.addTab(page(lay_v), "Видео")
        right = box(QVBoxLayout, tabs, self.status, self.pbar)
        root = QHBoxLayout()
        root.addLayout(left, 2)
        root.addLayout(mid, 5)
        root.addLayout(right, 3)
        w = QWidget()
        w.setLayout(root)
        w.setAcceptDrops(True)
        self.setCentralWidget(w)
        self._render_stage()
        if not core.FFMPEG:
            self.status.setText("Не найден ffmpeg: winget install Gyan.FFmpeg (потом перезапустите).")
        self.refresh_ai_state()               # первый показ индикатора готовности модели
        self._restore_session()
        self._session_ready = True
        self.add_log(f"ClipMaker v{core.APP_VERSION} запущен; файл журнала: {core.LOG_PATH}")
        threading.Thread(target=self._check_update, daemon=True).start()

    def _check_update(self):
        """Проверка новой версии на GitHub в фоне (один раз при запуске)."""
        try:
            level, text = core.check_for_updates()
        except Exception:
            return
        if level == "new":                       # актуальная версия и оффлайн — молчим
            self.bus.msg.emit("⚠ " + text)

    # --- сохранение и восстановление последнего проекта ---
    def schedule_save(self):
        if getattr(self, "_session_ready", False):
            self._save_timer.start()

    @staticmethod
    def _clip_dict(c):
        return dict(start=c.start, end=c.end, title=c.title, caption=c.caption,
                    subs=c.subs, voice=c.voice, music=c.music, mvol=c.mvol,
                    mute=c.mute, tags=c.tags, track=c.track, submode=c.submode)

    @staticmethod
    def _clip_from_dict(d):
        c = Clip(
            float(d["start"]), float(d["end"]),
            str(d.get("title", "")), str(d.get("caption", "")),
            bool(d.get("subs", True)), str(d.get("voice", "")),
            str(d.get("music", "")), max(0.0, min(1.0, float(d.get("mvol", 0.3)))),
            bool(d.get("mute", False)), str(d.get("tags", "")),
            bool(d.get("track", True)), str(d.get("submode", "по фразам")))
        if c.end <= c.start:
            raise ValueError("пустой клип")
        return c

    def save_session(self):
        if not getattr(self, "_session_ready", False):
            return
        try:
            data = {
                "version": 1,
                "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "src": self.src,
                "source_input": self.srcbox.text().strip(),
                "yt_first_min": int(self.yt_first.value()),
                "speech_model": self.wmodel.currentText(),
                "source_limit_sec": round(float(self._source_limit_sec), 3),
                "selected": max(-1, self.lst.currentRow()),
                "segs": self.segs,
                "clips": [self._clip_dict(c) for c in self.clips],
            }
            os.makedirs(core.DATA_DIR, exist_ok=True)
            tmp = core.SESSION_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, core.SESSION_PATH)
        except Exception as ex:
            self.add_log(f"Сессия не сохранена: {ex}")

    def _restore_session(self, manual=False):
        if not os.path.isfile(core.SESSION_PATH):
            if manual:
                msg = "Сохранённого проекта пока нет."
                self.status.setText(msg)
                self.add_log(msg)
            return
        try:
            with open(core.SESSION_PATH, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return
        except Exception as ex:
            self.add_log(f"Не удалось прочитать прошлую сессию: {ex}")
            return
        src = str(data.get("src") or "")
        src_input = str(data.get("source_input") or src).strip()
        if not src or not os.path.isfile(src):
            if src_input:
                self.srcbox.setText(src_input)
            msg = "Прошлый проект не восстановлен: исходный файл не найден."
            self.status.setText(msg)
            self.add_log(msg)
            return
        segs = []
        for x in data.get("segs") or []:
            try:
                words = [[str(w[0]), float(w[1]), float(w[2])]
                         for w in (x[3] if len(x) > 3 else []) if len(w) >= 3]
                segs.append((float(x[0]), float(x[1]), str(x[2]), words))
            except (TypeError, ValueError, IndexError):
                continue
        clips = []
        for d in data.get("clips") or []:
            try:
                clips.append(self._clip_from_dict(d))
            except (KeyError, TypeError, ValueError):
                continue
        self.src, self.segs, self.clips = src, segs, clips
        self.srcbox.setText(src_input or src)
        try:
            self._source_limit_sec = max(0.0, float(data.get("source_limit_sec") or 0.0))
        except (TypeError, ValueError):
            self._source_limit_sec = 0.0
        self.player.setSource(QUrl.fromLocalFile(src))
        row = data.get("selected", 0)
        try:
            row = int(row)
        except (TypeError, ValueError):
            row = 0
        row = max(0, min(row, len(clips) - 1)) if clips else 0
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._undo_t, self._undo_row = 0.0, -1
        self._limit_warn_on = False
        self._update_undo_buttons()
        self.refill(row)
        self.update_overlay(self.player.position())
        msg = f"Сессия восстановлена: клипов {len(clips)}, фраз {len(segs)}."
        self.status.setText(msg)
        self.add_log(msg)
        self._check_limit_warning()

    # --- отмена/повтор изменений клипов, предупреждение о лимите минут ---
    def _snapshot_state(self):
        return ([self._clip_dict(c) for c in self.clips], max(-1, self.lst.currentRow()))

    def _update_undo_buttons(self):
        if hasattr(self, "b_undo"):
            busy = getattr(self, "busy", False)
            self.b_undo.setEnabled(bool(self._undo_stack) and not busy)
            self.b_redo.setEnabled(bool(self._redo_stack) and not busy)

    def _push_undo(self):
        snap = self._snapshot_state()
        if self._undo_stack and self._undo_stack[-1] == snap:
            return
        self._undo_stack.append(snap)
        if len(self._undo_stack) > 60:
            del self._undo_stack[0]
        self._redo_stack.clear()
        self._update_undo_buttons()

    def _apply_snapshot(self, snap):
        clips_data, row = snap
        self.loading = True
        clips = []
        for d in clips_data:
            try:
                clips.append(self._clip_from_dict(d))
            except (KeyError, TypeError, ValueError):
                continue
        self.clips = clips
        self.loading = False
        try:
            row = int(row)
        except (TypeError, ValueError):
            row = 0
        row = max(0, min(row, len(clips) - 1)) if clips else 0
        self.refill(row if clips else -1)
        if clips:
            self.select(row)
        self.update_overlay(self.player.position())
        self._undo_t, self._undo_row = 0.0, -1
        self.schedule_save()
        return self._check_limit_warning()

    def undo(self):
        if self.busy or not self._undo_stack:
            return
        cur = self._snapshot_state()
        snap = self._undo_stack.pop()
        self._redo_stack.append(cur)
        warned = self._apply_snapshot(snap)
        self._undo_row, self._undo_t = -1, 0.0
        self._update_undo_buttons()
        if not warned:
            self.status.setText("Шаг отменён (Ctrl+Z — отменить, Ctrl+Y — повторить).")
        self.add_log("Отменено последнее изменение клипов.")

    def redo(self):
        if self.busy or not self._redo_stack:
            return
        cur = self._snapshot_state()
        snap = self._redo_stack.pop()
        self._undo_stack.append(cur)
        warned = self._apply_snapshot(snap)
        self._undo_row, self._undo_t = -1, 0.0
        self._update_undo_buttons()
        if not warned:
            self.status.setText("Повторено (Ctrl+Z — отменить, Ctrl+Y — повторить).")
        self.add_log("Повторено изменение клипов.")

    def _limit_warning_text(self):
        lim = getattr(self, "_source_limit_sec", 0.0)
        if lim <= 0:
            return ""
        for i, c in enumerate(self.clips):
            if c.end > lim + 0.05:
                return (f"Клип {i + 1} выходит за первые {lim / 60:g} мин скачанного "
                        f"исходника (конец {c.end:.1f} с > {lim:.0f} с).")
        return ""

    def _check_limit_warning(self):
        w = self._limit_warning_text()
        if w:
            self.status.setText("⚠ " + w)
            if not self._limit_warn_on:
                self._limit_warn_on = True
                self.add_log("⚠ " + w)
            return True
        if self._limit_warn_on:
            self._limit_warn_on = False
            self.status.setText("Клип снова в пределах скачанных первых минут.")
        return False

    def open_last_session(self):
        if self.busy:
            self.status.setText("Дождитесь окончания текущей операции.")
            return
        if not os.path.isfile(core.SESSION_PATH):
            self.status.setText("Сохранённого проекта пока нет — он появится после анализа или правок.")
            return
        if self.src or self.clips:
            ans = QMessageBox.question(
                self, "Открыть последний проект",
                "Открыть последний сохранённый проект?\n"
                "Текущие клипы и правки в окне будут заменены.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if ans != QMessageBox.Yes:
                return
        self._save_timer.stop()
        self._session_ready = False
        self.player.stop()
        self.player.setSource(QUrl())
        self.src, self.segs, self.clips = "", [], []
        self.srcbox.clear()
        self._source_limit_sec = 0.0
        self._limit_warn_on = False
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._undo_t, self._undo_row = 0.0, -1
        self.refill(-1)
        self._update_undo_buttons()
        self.update_overlay(0)
        self._session_ready = True
        self._restore_session(manual=True)

    # --- вспомогательное ---
    def yt_mode_key(self):
        return ("auto", "direct", "proxy")[max(0, self.yt_mode.currentIndex())]

    @staticmethod
    def _is_dl_progress(msg):
        if msg.startswith("Скачиваю видео…") and "%" in msg:
            return True
        # частые строки прогресса 3D-рендера («…, кадр 18/64 — 37%…»): в журнал не чаще раза в 3 с
        return msg.startswith("Рендер 3D-сцен: сцена ") and ", кадр " in msg and "%" in msg

    def on_msg(self, msg):
        m = " ".join(str(msg).split())
        if not m:
            return
        self.status.setText(m)
        if self._log_dialog is not None:
            self._log_dialog.set_current(m)
        self.add_log(m)

    def add_log(self, msg):
        m = " ".join(str(msg).split())
        if not m:
            return
        now = time.monotonic()
        if self._is_dl_progress(m):
            if now - self._log_prog_t < 3.0:
                return
            self._log_prog_t = now
        line = f"[{time.strftime('%H:%M:%S')}] {m}"
        self._log_lines.append(line)
        if len(self._log_lines) > 2000:
            del self._log_lines[:-2000]
        core.log_to_file(m)
        if self._log_dialog is not None and self._log_dialog.isVisible():
            self._log_dialog.append_line(line)

    def open_log(self):
        if self._log_dialog is None:
            self._log_dialog = LogDialog(self)
            self._log_dialog.set_lines(self._log_lines)
        elif not self._log_dialog.isVisible():
            self._log_dialog.set_lines(self._log_lines)
        if self.status.text():
            self._log_dialog.set_current(" ".join(self.status.text().split()))
        self._log_dialog.show()
        self._log_dialog.raise_()
        self._log_dialog.activateWindow()

    def check_env(self):
        if self.busy:
            self.status.setText("Дождитесь окончания текущей операции.")
            return
        prov = self.ai_prov.currentText()
        cur = self.model.text().strip()
        args = dict(provider=prov,
                    ollama_model=cur if prov == core.PROV_OLLAMA else self._ollama_model,
                    speech_model=self.wmodel.currentText(), yt_mode=self.yt_mode_key())
        for p, (mfield, _d, _kf, _l, _u) in core.API_MODELS.items():
            args[mfield] = cur if p == prov else self._api_models.get(p, "")
        self.status.setText("Проверяю окружение…")
        self.bg(lambda: core.check_environment(**args), self._check_done)

    def _check_done(self, report, err):
        if err is not None:
            QMessageBox.warning(self, "Проверка окружения", f"Не удалось выполнить проверку: {err}")
            self.status.setText("Проверка окружения не удалась.")
            return
        self.status.setText("Проверка окружения завершена.")
        TextDialog("Проверка окружения", str(report), self).exec()

    def open_cache(self):
        if self.busy:
            self.status.setText("Дождитесь окончания текущей операции.")
            return
        CacheDialog(self).exec()

    def refresh_cookies(self):
        if self.busy:
            self.status.setText("Дождитесь окончания текущей операции.")
            return
        ans = QMessageBox.question(
            self, "Обновить cookies",
            "Закройте браузер (Yandex Browser, Chrome, Edge или Firefox) и нажмите «Да».\n"
            "Будут прочитаны cookies для YouTube и сохранены в папку ClipMaker.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
        if ans != QMessageBox.Yes:
            return
        self.bus.msg.emit("Читаю cookies из браузера…")
        self.bg(lambda: core.refresh_cookies(self.bus.msg.emit), self._cookies_done)

    def _cookies_done(self, res, err):
        if err is not None:
            self.status.setText(f"Cookies не обновлены: {err}")
        else:
            self.status.setText(f"Cookies обновлены: {res} шт.")

    def bg(self, fn, cb):
        def job():
            try:
                r, e = fn(), None
            except Exception as ex:
                r, e = None, ex
            self.bus.done.emit(cb, r, e)
        threading.Thread(target=job, daemon=True).start()

    def set_busy(self, v):
        self.busy = v
        for b in self.btns:
            b.setEnabled(not v)
        self._update_undo_buttons()
        self.pbar.setVisible(v)                  # проценты — только пока что-то идёт
        if v:
            self.pbar.setValue(0)
        else:
            self.bus.st.emit()                   # операция кончилась — пересчитать индикатор ИИ

    def on_prog(self, pct):
        """Проценты из ffmpeg/yt-dlp — на прогресс-бар внизу правой колонки."""
        if not self.busy:
            return                               # работа уже кончилась — опоздавший процент не показываем
        self.pbar.setVisible(True)
        self.pbar.setValue(max(0, min(100, pct)))

    def on_thumb(self, row, start, path):
        """Готовая миниатюра клипа из фонового потока — вешаем на пункт списка."""
        item = self.lst.item(row)
        if item is None or row >= len(self.clips):
            return
        if abs(self.clips[row].start - start) > 1e-6:
            return                               # список уже перестроили — картинка устарела
        if os.path.isfile(path):
            item.setIcon(QIcon(path))

    # --- остановка длинной работы (скачивание по ссылке, анализ) ---
    def stop_work(self):
        """Прервать текущую длинную операцию, не закрывая программу."""
        if not self.busy or not self._stoppable:
            return
        self._stop.set()
        self.b_stop.setEnabled(False)
        self.status.setText("Останавливаю…")
        self.add_log("⏹ Запрошена остановка текущей операции…")

    def _check_stop(self):
        """Граница этапа: если попросили остановить — выходим из analyze()."""
        if self._stop.is_set():
            raise Stopped("Работа остановлена")

    def _begin_stoppable(self):
        """Начать длинную операцию с доступной кнопкой «Остановить»."""
        self._stop.clear()
        self._stoppable = True
        self.b_stop.setVisible(True)
        self.b_stop.setEnabled(True)
        self.set_busy(True)

    def _finish_stoppable(self):
        """Закончить/прервать длинную операцию и вернуть кнопки."""
        self._stoppable = False
        self.b_stop.setVisible(False)
        self.b_stop.setEnabled(True)
        self.set_busy(False)

    def _report_if_stopped(self, e, what):
        if not (isinstance(e, core.StopRequested) or
                (e is not None and self._stop.is_set())):
            return False
        msg = f"⏹ {what} остановлено. Программа готова к новому запуску."
        self.status.setText(msg)
        self.add_log(msg)
        return True

    # --- трекер этапов: что уже сделано, что идёт сейчас ---
    def _stage_names(self):
        return ["Скачивание видео" if self._need_dl else "Видео открыто",
                "Распознавание речи",
                "ИИ-анализ" if self.ai.isChecked() else "Нарезка по длине",
                "Готово"]

    def on_stage(self, i):
        """Смена этапа (приходит из фонового потока через сигнал)."""
        now = time.time()
        if i == 0:                                # новый разбор — обнуляем прошлый
            self._stage_dur, self._stage_err = {}, False
            self._stage_stop = False
            self._stage_i, self._stage_t0 = 0, now
            self._render_stage()
            return
        if 0 <= self._stage_i < i:                # закрываем предыдущий этап
            self._stage_dur.setdefault(self._stage_i, now - self._stage_t0)
        if i != self._stage_i:
            self._stage_i, self._stage_t0 = i, now
        self._render_stage()

    def _render_stage(self):
        lines = []
        now = time.time()
        for k, name in enumerate(self._stage_names()):
            if k == self._stage_i and self._stage_err:
                mark = "✗"
            elif k == self._stage_i and self._stage_stop:
                mark = "⏹"                        # этап прерван кнопкой «Остановить»
            elif k == 3 and self._stage_i >= 3:
                mark = "✓"
            elif k in self._stage_dur or k < self._stage_i:
                mark = "✓"
            elif k == self._stage_i:
                mark = "▶"
            else:
                mark = "○"
            text = f"{mark} {k + 1}. {name}"
            if k in self._stage_dur:
                text += f" — {int(self._stage_dur[k])} с"
            elif k == self._stage_i and k < 3 and now > self._stage_t0:
                text += f"… {int(now - self._stage_t0)} с"
            lines.append(text)
        self.stage.setText("\n".join(lines))

    def _update_key_hints(self):
        prov = getattr(self, "_shown_prov", core.PROV_API)
        if prov in core.API_MODELS:
            _mf, _d, _kf, label, key_url = core.API_MODELS[prov]
            self.api_key.setPlaceholderText(f"Ключ {label} ({key_url})")
            self.api_key.setToolTip(f"Ключ {label}. {core.KEY_HINTS.get(prov, '')}")
        else:
            self.api_key.setPlaceholderText("Ключ API")
            self.api_key.setToolTip("")

    def on_prov(self, new):
        """Смена провайдера ИИ: у каждого своя модель и свой ключ API."""
        if new == self._shown_prov:
            return
        old = self._shown_prov
        cur = self.model.text().strip()
        if old == core.PROV_OLLAMA:
            self._ollama_model = cur or self._ollama_model
        else:
            self._api_models[old] = cur or self._api_models[old]
        if old in core.API_PROVIDERS:
            self._keys[old] = self.api_key.text().strip()
        self._shown_prov = new
        self.model.setText(self._ollama_model if new == core.PROV_OLLAMA
                          else self._api_models.get(new, ""))
        is_api = new in core.API_PROVIDERS
        self.api_key.setVisible(is_api)
        if is_api:
            self.api_key.setText(self._keys.get(new, ""))
        self._update_key_hints()
        self.refresh_ai_state()               # готовность модели — сразу при смене провайдера

    # --- индикатор готовности модели (рядом с выбором провайдера) ---
    def refresh_ai_state(self):
        """Проверить готовность выбранной модели в фоне и покрасить ● в self.ai_state."""
        prov = self.ai_prov.currentText()
        model = self.model.text().strip()
        key = self.api_key.text().strip() if prov in core.API_PROVIDERS else ""
        url = core.load_cfg().get("ollama_url", "http://localhost:11434")
        self._ai_state_gen += 1
        gen = self._ai_state_gen
        self.ai_state.setText('<span style="color:#8fa3bf">… проверяю готовность модели</span>')

        def check():
            return core.ai_status(prov, model, url, key)

        def done(res, err):
            if gen != self._ai_state_gen:     # уже запущена более новая проверка
                return
            if err is not None:
                res = ("warn", f"не удалось проверить: {str(err)[:100]}")
            self._set_ai_state(res)

        self.bg(check, done)

    def _set_ai_state(self, res):
        """Покрасить индикатор: зелёный — готова, жёлтый — нюанс, красный — не работает."""
        level, text = res or ("warn", "")
        color = {"ok": "#4caf50", "warn": "#ffb300", "err": "#f44336"}.get(level, "#ffb300")
        safe = (text or "").replace("&", "&amp;").replace("<", "&lt;")
        self.ai_state.setText(
            f'<span style="color:{color}; font-size:13px">●</span> '
            f'<span style="color:#cfd8e3">{safe}</span>')

    def cur(self):
        i = self.lst.currentRow()
        return self.clips[i] if 0 <= i < len(self.clips) else None

    def refill(self, row=0):
        self.lst.clear()
        src = self.src
        for i, c in enumerate(self.clips):
            it = QListWidgetItem(label(i, c))
            p = self._thumb_cache.get((src, c.start))   # миниатюра уже есть — ставим сразу
            if p and os.path.isfile(p):
                it.setIcon(QIcon(p))
            self.lst.addItem(it)
        if self.clips:
            self.lst.setCurrentRow(row)
        self._thumbs_bg()

    def _thumbs_bg(self):
        """Миниатюры клипов: один кадр из середины каждого, в фоне, в кэш."""
        if not self.src or not self.clips:
            return
        self._thumb_gen += 1
        gen, src = self._thumb_gen, self.src
        todo = [(i, c.start, c.start + (c.end - c.start) / 2)
                for i, c in enumerate(self.clips)
                if (src, c.start) not in self._thumb_cache]
        if not todo:
            return

        def job():
            for i, start, t in todo:
                if gen != self._thumb_gen:
                    return                       # список перестроили — эта серия уже не нужна
                path = os.path.join(self.wd, f"th{gen}_{i}.jpg")
                try:
                    grab_frame(src, t, path, track=False, size=(96, 171))
                except Exception:
                    continue                     # кадр не взять — живём без миниатюры
                self._thumb_cache[(src, start)] = path
                self.bus.thumb.emit(i, start, path)
        threading.Thread(target=job, daemon=True).start()

    # --- клипы и плеер ---
    def select(self, i):
        c = self.cur()
        if not c:
            return
        self.loading = True
        self.sp_s.setValue(c.start)
        self.sp_e.setValue(c.end)
        self.ttl.setText(c.title)
        self.caption.setText(c.caption)
        self.tags.setText(c.tags)
        self.subs.setChecked(c.subs)
        self.submode.setCurrentText(c.submode)
        self.track.setChecked(c.track)
        self.voice.setPlainText(c.voice)
        self.music.setText(c.music)
        self.mvol.setValue(int(c.mvol * 100))
        self.mute.setChecked(c.mute)
        self.loading = False
        self.player.setPosition(int(c.start * 1000))
        self.update_overlay(int(c.start * 1000))

    def push(self, *_):
        c = self.cur()
        if self.loading or not c:
            return
        vals = (round(self.sp_s.value(), 3), round(self.sp_e.value(), 3),
                self.ttl.text(), self.caption.text(), self.subs.isChecked(),
                self.submode.currentText(), self.voice.toPlainText(),
                self.music.text().strip().strip('"'), round(self.mvol.value() / 100, 3),
                self.mute.isChecked(), self.tags.text(), self.track.isChecked())
        old = (round(c.start, 3), round(c.end, 3), c.title, c.caption, c.subs,
               c.submode, c.voice, c.music, round(c.mvol, 3), c.mute, c.tags, c.track)
        if vals == old:
            return
        row = max(-1, self.lst.currentRow())
        now = time.monotonic()
        if not (row == self._undo_row and now - self._undo_t < 0.8):
            self._push_undo()
        self._undo_row, self._undo_t = row, now
        c.start, c.end = self.sp_s.value(), self.sp_e.value()
        c.title, c.caption, c.subs = self.ttl.text(), self.caption.text(), self.subs.isChecked()
        c.submode = self.submode.currentText()
        c.voice, c.music = self.voice.toPlainText(), self.music.text().strip().strip('"')
        c.mvol, c.mute = self.mvol.value() / 100, self.mute.isChecked()
        c.tags, c.track = self.tags.text(), self.track.isChecked()
        it = self.lst.item(self.lst.currentRow())
        if it is not None:
            it.setText(label(self.lst.currentRow(), c))
        self.update_overlay(self.player.position())
        self.schedule_save()
        self._check_limit_warning()

    def snap_to_phrase(self, end):
        c = self.cur()
        if not c:
            return
        if not self.segs:
            self.status.setText("Сначала нажмите «Найти моменты» — нужны фразы расшифровки.")
            return
        cur = self.sp_e.value() if end else self.sp_s.value()
        if end:
            cands = [float(s[1]) for s in self.segs if float(s[1]) > self.sp_s.value() + 0.05]
            if not cands:
                self.status.setText("Не нашёл подходящую границу фразы для конца клипа.")
                return
            best = min(cands, key=lambda v: abs(v - cur))
            self.sp_e.setValue(best)
        else:
            cands = [float(s[0]) for s in self.segs if float(s[0]) < self.sp_e.value() - 0.05]
            if not cands:
                self.status.setText("Не нашёл подходящую границу фразы для начала клипа.")
                return
            best = min(cands, key=lambda v: abs(v - cur))
            self.sp_s.setValue(best)
        self.push()

    def span(self, end):
        self.push()
        c = self.cur()
        if c and not self.loading:
            self.player.setPosition(int((max(c.end - 1.5, c.start) if end else c.start) * 1000))

    def on_pos(self, ms):
        self.slider.setValue(ms)
        c = self.cur()
        if c and self.player.playbackState() == QMediaPlayer.PlayingState and ms >= c.end * 1000:
            self.player.setPosition(int(c.start * 1000))   # крутим клип по кругу
        self.update_overlay(ms)

    def on_yt_first(self, *_):
        try:
            cfg = core.load_cfg()
            cfg["yt_first_min"] = int(self.yt_first.value())
            core.save_cfg(cfg)
        except Exception:
            pass

    def on_sub_size(self, *_):
        self.vstage.set_sub_scale(self.sub_size.value() / 100.0)
        self.update_overlay(self.player.position())
        try:
            cfg = core.load_cfg()
            cfg["sub_size"] = int(round(self.sub_size.value()))
            core.save_cfg(cfg)
        except Exception:
            pass

    def update_overlay(self, ms):
        """Живое превью: текст сверху и субтитры поверх видео, как в рендере.

        Показываем только то, что попадёт в ролик: текст — внутри границ клипа,
        субтитры — по фразе на текущую секунду (в режиме «по словам» текущее
        слово подсвечено, как в ASS-событии).
        """
        c, t = self.cur(), ms / 1000.0
        col = ass_rgb(COLORS.get(self.color.currentText(), "&H00FFFFFF"))
        fam = self.font.currentText()
        self.vstage.set_sub_scale(self.sub_size.value() / 100.0)
        inside = bool(c) and c.start <= t <= c.end
        cap = [(w_, False) for w_ in c.caption.split()] if inside and c.caption.strip() else []
        self.vstage.cap.set_tokens(cap, col, fam)
        st = []
        if inside and c.subs:
            for s in self.segs:
                if s[0] <= t < s[1]:
                    words = s[3] if len(s) > 3 else []
                    if c.submode == "по словам" and words:
                        hl = max((i for i, (_, w0, _) in enumerate(words) if t >= w0), default=-1)
                        st = [(w_, i == hl) for i, (w_, _, _) in enumerate(words)]
                    else:
                        st = [(w_, False) for w_ in s[2].split()]
                    break
        self.vstage.sub.set_tokens(st, col, fam)

    def toggle(self):
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def add_clip(self):
        if not self.src:
            return
        s = self.player.position() / 1000
        end = min(s + 30, self.player.duration() / 1000) if self.player.duration() else s + 30
        self._push_undo()
        self._undo_row, self._undo_t = -1, 0.0
        self.clips.append(Clip(s, end))
        self.refill(len(self.clips) - 1)
        self.schedule_save()
        self._check_limit_warning()

    def del_clip(self):
        i = self.lst.currentRow()
        if i >= 0:
            self._push_undo()
            self._undo_row, self._undo_t = -1, 0.0
            del self.clips[i]
            self.refill(min(i, len(self.clips) - 1))
            self.schedule_save()
            self._check_limit_warning()

    def open_file(self):
        p, _ = QFileDialog.getOpenFileName(self, "Видео", "", "Видео (*.mp4 *.mov *.mkv *.avi *.webm *.m4v)")
        if p:
            self.srcbox.setText(p)
            self.load_player(p)

    def _drop_video_path(self, mime):
        if not mime or not mime.hasUrls():
            return ""
        for u in mime.urls():
            p = u.toLocalFile() if u.isLocalFile() else ""
            if p and os.path.isfile(p) and os.path.splitext(p)[1].lower() in core.VIDEO_EXT:
                return p
        return ""

    def dragEnterEvent(self, ev):
        if self._drop_video_path(ev.mimeData()):
            ev.acceptProposedAction()
        else:
            ev.ignore()

    def dropEvent(self, ev):
        p = self._drop_video_path(ev.mimeData())
        if not p:
            ev.ignore()
            return
        if self.busy:
            self.status.setText("Дождитесь окончания текущей операции, потом перетащите видео.")
            ev.ignore()
            return
        self.srcbox.setText(p)
        self.load_player(p)
        self.status.setText(f"Видео загружено перетаскиванием: {os.path.basename(p)}. "
                            "Нажмите «Найти моменты».")
        self.add_log(f"Видео загружено перетаскиванием: {p}")
        ev.acceptProposedAction()

    def open_downloads(self):
        """Открыть папку со скачанными исходниками в Проводнике."""
        os.makedirs(core.DL_DIR, exist_ok=True)
        os.startfile(core.DL_DIR)

    def load_player(self, p):
        """Сразу показываем видео в окне, чтобы плёнка не была чёрной до анализа."""
        if not p or not os.path.isfile(p):
            return
        self.src = p
        self._source_limit_sec = 0.0
        self._limit_warn_on = False
        self.player.setSource(QUrl.fromLocalFile(p))
        self.update_overlay(self.player.position())
        self.status.setText("Видео загружено. Нажмите «Найти моменты», чтобы распознать речь.")

    def pick_music(self):
        p, _ = QFileDialog.getOpenFileName(self, "Музыка", "", "Аудио (*.mp3 *.wav *.m4a *.aac *.ogg)")
        if p:
            self.music.setText(p)

    # --- поиск моментов ---
    @staticmethod
    def _dl_hook(bus, stop=None):
        """Прогресс скачивания с YouTube: проценты, скорость, остаток времени.

        Если взведена кнопка «Остановить» (stop) — бросает DownloadCancelled:
        yt-dlp прерывает скачивание и отдаёт управление наружу.
        """
        from yt_dlp.utils import DownloadCancelled

        def hook(st):
            if stop is not None and stop.is_set():
                raise DownloadCancelled("Скачивание остановлено")
            if st.get("status") == "downloading":
                total = st.get("total_bytes") or st.get("total_bytes_estimate") or 0
                done = st.get("downloaded_bytes") or 0
                msg = f"Скачиваю видео… {(done * 100 / total):.0f}%" if total else "Скачиваю видео…"
                if st.get("speed") and total:
                    msg += f" · {st['speed'] / 1048576:.1f} МБ/с"
                if st.get("eta"):
                    msg += f" · осталось ~{st['eta']} с"
                bus.msg.emit(msg)
                if total:
                    bus.prog.emit(int(done * 100 / total))   # на прогресс-бар
            elif st.get("status") == "finished":
                bus.msg.emit("Скачивание завершено, объединяю дорожки…")
                bus.prog.emit(100)
        return hook

    def analyze(self, s, use_ai, model, chat=None, first_min=0):
        self._need_dl = False
        self.bus.stage.emit(0)                    # этап 1: источник (файл или скачивание)
        kind, data = core.detect(s)
        if kind == "url":
            first_min = max(0, int(first_min or 0))
            url = data
            cached = core.cached_source(url, first_min)
            if cached:
                data = cached
                self.bus.msg.emit(f"Использую уже скачанный исходник (кэш): {data}")
            else:
                self._need_dl = True
                self.bus.msg.emit(f"Скачиваю первые {first_min} мин видео…" if first_min
                                  else "Скачиваю видео…")
                core.prune_downloads(protected=[getattr(self, "src", "")],
                                     log=self.bus.msg.emit)
                core.require_free_space(core.DL_DIR, core.MIN_FREE_DOWNLOAD_GB,
                                        "скачивания видео", log=self.bus.msg.emit)
                os.makedirs(core.DL_DIR, exist_ok=True)
                stamp = time.strftime("%Y%m%d_%H%M%S")
                prefix = os.path.join(core.DL_DIR, f"src_{stamp}_")
                opts = core.ydl_opts({"format": "bv*[height<=1080][vcodec^=avc1]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b", "quiet": True,
                                      "outtmpl": prefix + "%(title).60B.%(ext)s", "merge_output_format": "mp4",
                                      "progress_hooks": [self._dl_hook(self.bus, self._stop)]})
                if first_min:
                    opts.update(core.yt_range_opts(first_min))
                try:
                    core.yt_download(data, opts, self.bus.msg.emit, self.yt_mode_key(), self._stop)
                except Exception as ex:
                    stopped = self._stop.is_set() or type(ex).__name__ == "DownloadCancelled"
                    removed = 0
                    for p in glob.glob(glob.escape(prefix) + "*"):
                        try:
                            os.remove(p)           # подчищаем .part и фрагменты
                            removed += 1
                        except OSError:
                            pass
                    if stopped:
                        raise Stopped("Скачивание остановлено") from ex
                    if removed:
                        self.bus.msg.emit(f"Удалены недокачанные файлы после ошибки: {removed}.")
                    raise
                got = [p for p in glob.glob(glob.escape(prefix) + "*")
                       if not p.endswith(".part")]
                if got:
                    data = max(got, key=lambda p: os.path.getsize(p))
                else:
                    data = glob.glob(os.path.join(self.wd, "src.*"))[0]
                if core.remember_source(url, first_min, data):
                    self.bus.msg.emit(f"Исходник сохранён и запомнен для повторного использования: {data}")
                else:
                    self.bus.msg.emit(f"Исходник сохранён: {data}")
        elif kind != "video":
            raise RuntimeError("Нужна ссылка на видео или путь к видеофайлу.")
        self._check_stop()
        self.bus.stage.emit(1)
        model_name = self.wmodel.currentText()
        ram = core.total_ram_gb()
        warn = ""
        if 0 < ram <= 4.5 and model_name in ("small", "medium"):
            warn = f" — {model_name} на этом ПК может идти очень долго, быстрее base/tiny"
        self.bus.msg.emit(f"Распознаю речь{warn} (модель скачается при необходимости)…")
        try:
            segs = core.transcribe_cached(data, model_name, self.bus.msg.emit, stop_event=self._stop)
        except Exception:
            self._check_stop()
            raise
        self._check_stop()
        if not segs:
            self.bus.stage.emit(3)
            return data, segs, []                 # речи нет — ИИ подбирать нечего
        self.bus.stage.emit(2)
        picks = []
        if use_ai:
            self._check_stop()
            try:
                picks = core.ai_pick(segs, 25, 55, 6, model, "http://localhost:11434",
                                     self.bus.msg.emit, chat, stop_event=self._stop)
            except Exception as e:
                if self._stop.is_set():
                    raise Stopped("Работа остановлена") from e
                self.bus.msg.emit(f"ИИ недоступен ({e}), режу по длине…")
        self._check_stop()
        if not picks:
            picks = [(g, "", "", "") for g in core.plan_clips(segs, 25, 55)]
        self.bus.stage.emit(3)
        return data, segs, [Clip(g[0][0], g[-1][1], t, cap, tags=tg) for g, t, cap, tg in picks]

    def find(self):
        if self.busy:
            return
        s = self.srcbox.text().strip().strip('"') or self.src
        if not s:
            self.status.setText("Сначала откройте видео («Открыть файл…») или вставьте ссылку.")
            return
        if self.wmodel.currentText() == "medium":
            ram = core.total_ram_gb()
            if 0 < ram <= 4.5:
                ans = QMessageBox.warning(
                    self, "Тяжёлая модель речи",
                    f"Модель medium на ПК с {ram:.1f} ГБ ОЗУ может занять почти всю память "
                    "и распознавать очень долго.\n\nВсё равно запустить medium?\n"
                    "Лучше выбрать base или small — быстрее и безопаснее.",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                if ans != QMessageBox.Yes:
                    msg = "Запуск medium отменён — выберите base/small/tiny."
                    self.status.setText(msg)
                    self.add_log(msg)
                    return
        prov = self.ai_prov.currentText()
        cur = self.model.text().strip()
        if prov == core.PROV_OLLAMA:
            self._ollama_model = cur or self._ollama_model
        else:
            self._api_models[prov] = cur or self._api_models[prov]
        if prov in core.API_PROVIDERS:
            self._keys[prov] = self.api_key.text().strip()
        cfg = core.load_cfg()
        cfg.update(provider=prov, ollama_model=self._ollama_model,
                   ai_enabled=self.ai.isChecked(),
                   speech_model=self.wmodel.currentText(),
                   font_text=self.font.currentText(), text_color=self.color.currentText(),
                   sub_size=int(round(self.sub_size.value())),
                   yt_mode=self.yt_mode_key(),
                   yt_first_min=int(self.yt_first.value()))
        for p, (mfield, _d, kfield, _l, _u) in core.API_MODELS.items():
            cfg[mfield] = self._api_models.get(p, "")
            cfg[kfield] = self._keys.get(p, "")
        core.save_cfg(cfg)                     # ключи уходят в Windows Credential Manager
        chat = self.ai_chat(cfg)
        self._begin_stoppable()
        self.status.setText("Анализ видео, это может занять несколько минут…")
        is_url = core.detect(s)[0] == "url"
        self._pending_limit_sec = (float(self.yt_first.value()) * 60.0
                                   if is_url and self.yt_first.value() > 0 else 0.0)
        if is_url:
            self.open_log()
        self.bg(lambda: self.analyze(s, self.ai.isChecked(), self.model.text().strip(), chat,
                                     self.yt_first.value()), self.analyzed)

    def ai_chat(self, cfg=None):
        """Чат-функция выбранного провайдера с автопереключением при отказе модели.

        Цепочка: выбранная → остальные API-провайдеры по порядку → Ollama последней;
        о переключении сообщаем в статус и пересчитываем индикатор готовности.
        """
        prov = self.ai_prov.currentText()
        if prov in core.API_PROVIDERS:
            self._keys[prov] = self.api_key.text().strip()
        cfg = cfg or core.load_cfg()

        def on_switch(msg):
            self.bus.msg.emit(msg)
            self.bus.st.emit()

        return core.make_chat(prov, self.model.text().strip(),
                              cfg.get("ollama_url", "http://localhost:11434"),
                              self._keys.get(prov, ""), on_switch,
                              stop_event=self._stop)

    def analyzed(self, r, e):
        self._finish_stoppable()
        if isinstance(e, core.StopRequested):
            # прерывание кнопкой — не ошибка: этап помечаем ⏹, дальше всё по новой
            self._stage_stop = True
            if self._stage_i >= 0:                # замораживаем счётчик секунд этапа
                self._stage_dur.setdefault(self._stage_i, time.time() - self._stage_t0)
            self._render_stage()
            msg = f"⏹ {e}. Программа готова к новому запуску."
            self.status.setText(msg)
            self.add_log(msg)
            return
        if e:
            self._stage_err = True
            self._render_stage()
            msg = f"Ошибка: {str(e)[-600:]}"
            self.status.setText(msg[-300:])
            self.add_log(msg)
            return
        self.src, self.segs, self.clips = r
        self._source_limit_sec = self._pending_limit_sec
        self._limit_warn_on = False
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._undo_t, self._undo_row = 0.0, -1
        self._update_undo_buttons()
        self.player.setSource(QUrl.fromLocalFile(self.src))
        self.refill()
        self.update_overlay(self.player.position())
        self.schedule_save()
        if not self.segs:
            msg = "Речь не распознана (в видео нет речи) — ИИ подбирать нечего."
            self.status.setText(msg)
            self.add_log(msg)
            QMessageBox.information(
                self, "Речь не распознана",
                "В видео нет речи — распознать нечего, ИИ подбирать не нужно.\n\n"
                "• Клипы добавляются вручную: поставьте плеер на нужное место\n"
                "  и нажмите «+ Клип с текущего места»;\n"
                "• ИИ-подбор работает только на видео, где кто-то говорит.")
        elif not self.clips:
            msg = "Клипы не найдены. Добавляйте вручную кнопкой «+ Клип с текущего места»."
            self.status.setText(msg)
            self.add_log(msg)
            QMessageBox.information(
                self, "Клипы не найдены",
                "Модель не нашла подходящих фрагментов.\n"
                "Добавляйте клипы вручную кнопкой «+ Клип с текущего места».")
        else:
            msg = f"Найдено клипов: {len(self.clips)}. Выберите клип в списке и правьте."
            self.status.setText(msg)
            self.add_log(msg)
        self._check_limit_warning()

    # --- самостоятельный 3D-ролик по промту/теме ---
    def ai_movie(self):
        if self.busy:
            return
        dlg = AiMovieDialog(self, self.vname.currentText())
        if dlg.exec() != QDialog.Accepted:
            return
        prompt, seconds, voice_label, do_render, fps, music_path, music_volume = dlg.values()
        if not prompt:
            return
        need_install = False
        if do_render and not make3d.find_blender(optional=True):
            box = QMessageBox(self)
            box.setWindowTitle("Для ролика нужен Blender")
            box.setIcon(QMessageBox.Question)
            box.setText("Blender не установлен. Скачать и установить его сейчас?")
            box.setInformativeText(
                f"Программа сама скачает Blender {make3d.BLENDER_VERSION} LTS (~400 МБ), проверит контрольную сумму "
                "и распакует в папку пользователя — права администратора не нужны. "
                "Потребуется около 2.6 ГБ свободного места; установка начнётся сразу. "
                "Можно также сохранить только сценарий без Blender.")
            b_install = box.addButton("Скачать и установить", QMessageBox.AcceptRole)
            b_script = box.addButton("Только сценарий", QMessageBox.ActionRole)
            b_cancel = box.addButton("Отмена", QMessageBox.RejectRole)
            box.setDefaultButton(b_install)
            box.exec()
            clicked = box.clickedButton()
            if clicked is b_install:
                need_install = True
            elif clicked is b_script:
                do_render = False
            else:
                return
        pref = self.ai_prov.currentText()
        model = self.model.text().strip()
        if pref in core.API_PROVIDERS:
            self._keys[pref] = self.api_key.text().strip()
        chat = make3d.movie_chat(pref, model, self._keys.get(pref, ""),
                                 log=self.bus.msg.emit, stop_event=self._stop)
        voice = core.VOICES.get(voice_label, next(iter(core.VOICES.values())))
        out_dir = AI_MOVIES_DIR
        try:
            os.makedirs(out_dir, exist_ok=True)
        except OSError as e:
            self.status.setText(f"Не создать папку для роликов: {e}")
            return
        out_path = os.path.join(out_dir, "ai_movie_" + time.strftime("%Y%m%d_%H%M%S") + ".mp4")
        self._begin_stoppable()
        mode = "ролик" if do_render else "только сценарий"
        if need_install:
            self.status.setText(f"ИИ-ролик: скачиваю и устанавливаю Blender {make3d.BLENDER_VERSION} LTS (~400 МБ)…")
            self.add_log(f"Установка Blender {make3d.BLENDER_VERSION} LTS в папку пользователя (без прав администратора)…")
        else:
            self.status.setText(f"ИИ-ролик: придумываю сценарий по промту ({mode})…")
        self.add_log(f"ИИ-ролик по промту/теме ({mode}): «{prompt[:160]}»")
        if do_render and music_path:
            self.add_log(f"Своя музыка: {music_path} (громкость {int(round(music_volume * 100))}%)")

        def work():
            log, prog = self.bus.msg.emit, self.bus.prog.emit
            base, span = (15, .85) if need_install else (0, 1.)
            if need_install:
                make3d.install_blender(log=log, progress=lambda p: prog(int(p * .15)),
                                       stop_event=self._stop)
                log("Blender установлен — продолжаю ИИ-ролик.")
            return make3d.make_topic(prompt, seconds, voice, chat, out_path, render=do_render,
                                     log=log, progress=lambda p: prog(int(base + p * span)),
                                     stop_event=self._stop, fps=fps,
                                     music=music_path if do_render else None,
                                     music_volume=music_volume)

        self.bg(work, self.movie_done)

    def movie_done(self, r, e):
        self._finish_stoppable()
        if self._report_if_stopped(e, "ИИ-ролик"):
            return
        if e:
            msg = f"ИИ-ролик: ошибка: {str(e)[-700:]}"
            self.status.setText(msg[-300:])
            self.add_log(msg)
            QMessageBox.warning(self, "ИИ-ролик не создан", str(e)[-1400:])
            return
        if not r:
            self.status.setText("ИИ-ролик: пустой результат.")
            return
        out = r.get("output")
        if out and os.path.isfile(out):
            msg = f"🎬 Готов ИИ-ролик: {out}"
            self.add_log(msg)
            self.status.setText(f"Готово: {os.path.basename(out)}")
            AiMoviesDialog(self, select_path=out).exec()
            return
        txt = r.get("txt") or ""
        self.add_log(f"📝 Сценарий ИИ-ролика сохранён: {txt}")
        self.status.setText(f"Сценарий сохранён: {txt}")
        try:
            body = open(txt, encoding="utf-8").read() if txt else ""
        except OSError:
            body = ""
        title = (r.get("data") or {}).get("title") or "Сценарий"
        self._script_dlg = TextDialog(f"Сценарий ИИ-ролика: {title}", body, self)
        self._script_dlg.show()

    def ai_movies(self):
        if self.busy:
            self.status.setText("Дождитесь окончания текущей операции.")
            return
        AiMoviesDialog(self).exec()

    # --- ИИ улучшает конкретный клип ---
    def improve(self):
        c = self.cur()
        if self.busy:
            return
        if not c or not self.segs:
            self.status.setText("Сначала нажмите «Найти моменты» — ИИ работает на расшифровке речи.")
            return
        chat, model = self.ai_chat(), self.model.text().strip()
        url = core.load_cfg().get("ollama_url", "http://localhost:11434")
        frag = [s for s in self.segs if s[1] > c.start and s[0] < c.end] or self.segs
        had_voice = bool(self.voice.toPlainText().strip())
        self._begin_stoppable()
        self.status.setText("ИИ придумывает заголовок, текст и сценарий…")
        self.bg(lambda: core.ai_improve(frag, model, url, self.bus.msg.emit, chat,
                                        stop_event=self._stop),
                lambda r, e: self.improved(r, e, had_voice))

    def improved(self, r, e, had_voice=False):
        self._finish_stoppable()
        if self._report_if_stopped(e, "ИИ-улучшение"):
            return
        if e:
            self.status.setText(f"ИИ недоступен: {str(e)[-300:]}")
            return
        c = self.cur()
        if not c or not r:
            return
        self.loading = True
        if r.get("title"):
            self.ttl.setText(r["title"])
        if r.get("caption"):
            self.caption.setText(r["caption"])
        if r.get("tags"):
            self.tags.setText(r["tags"])
        if r.get("voice") and not had_voice:
            self.voice.setPlainText(r["voice"])
        self.loading = False
        self.push()
        done = "ИИ обновил заголовок, текст сверху и хештеги"
        if r.get("voice") and not had_voice:
            done += ", добавил сценарий озвучки"
        elif had_voice:
            done += " (вашу озвучку не трогал)"
        self.status.setText(done + ".")

    # --- ИИ чистит субтитры (всю расшифровку) ---
    def clean_subs(self):
        if self.busy:
            return
        if not self.segs:
            self.status.setText("Сначала нажмите «Найти моменты» — чистить субтитры пока нечего.")
            return
        chat, model = self.ai_chat(), self.model.text().strip()
        url = core.load_cfg().get("ollama_url", "http://localhost:11434")
        segs = self.segs
        self._begin_stoppable()
        self.status.setText("ИИ чистит субтитры…")
        self.bg(lambda: core.ai_clean(segs, model, url, self.bus.msg.emit, chat,
                                      stop_event=self._stop), self.cleaned)

    def cleaned(self, r, e):
        self._finish_stoppable()
        if self._report_if_stopped(e, "ИИ-чистка субтитров"):
            return
        if e:
            self.status.setText(f"ИИ недоступен: {str(e)[-300:]}")
            return
        if not r or len(r) != len(self.segs):
            self.status.setText("ИИ не смог почистить субтитры — текст остался прежним.")
            return
        n = sum(1 for a, b in zip(self.segs, r) if a[2] != b[2])
        self.segs = r
        self.schedule_save()
        self.status.setText(f"Субтитры почищены: изменено фраз {n} из {len(r)}. "
                            "Сделайте предпросмотр, чтобы увидеть результат.")

    # --- ИИ оценивает клип и придумывает серию ---
    def _ai_ctx(self):
        """Общее для ИИ-кнопок: фрагмент выбранного клипа + настройки провайдера."""
        c = self.cur()
        if self.busy:
            return None
        if not c or not self.segs:
            self.status.setText("Сначала нажмите «Найти моменты» — ИИ работает на расшифровке речи.")
            return None
        frag = [s for s in self.segs if s[1] > c.start and s[0] < c.end] or self.segs
        url = core.load_cfg().get("ollama_url", "http://localhost:11434")
        return frag, self.model.text().strip(), url, self.ai_chat()

    def review(self):
        ctx = self._ai_ctx()
        if not ctx:
            return
        frag, model, url, chat = ctx
        self._begin_stoppable()
        self.status.setText("ИИ оценивает клип…")
        self.bg(lambda: core.ai_review(frag, model, url, self.bus.msg.emit, chat,
                                       stop_event=self._stop), self.reviewed)

    def reviewed(self, r, e):
        self._finish_stoppable()
        if self._report_if_stopped(e, "ИИ-оценка"):
            return
        if e:
            self.status.setText(f"ИИ недоступен: {str(e)[-300:]}")
            return
        if not r or not (r.get("verdict") or r.get("score")):
            self.status.setText("ИИ не смог оценить клип — попробуйте ещё раз.")
            return
        lines = [f"⭐ {r['score']}/10 — {r.get('verdict', '')}", ""]
        for k, name in (("good", "Что цепляет"), ("bad", "Что мешает"), ("fix", "Как усилить")):
            if r.get(k):
                lines.append(f"{name}: {r[k]}")
        TextDialog("Оценка клипа", "\n".join(lines), self).exec()
        self.status.setText(f"Оценка клипа: {r['score']}/10 — {r.get('verdict', '')}")

    def series(self):
        ctx = self._ai_ctx()
        if not ctx:
            return
        frag, model, url, chat = ctx
        self._begin_stoppable()
        self.status.setText("ИИ придумывает серию продолжений…")
        self.bg(lambda: core.ai_series(frag, model, url, self.bus.msg.emit, chat,
                                       stop_event=self._stop), self.series_done)

    def series_done(self, r, e):
        self._finish_stoppable()
        if self._report_if_stopped(e, "ИИ-серия"):
            return
        if e:
            self.status.setText(f"ИИ недоступен: {str(e)[-300:]}")
            return
        if not r:
            self.status.setText("ИИ не смог придумать продолжения — попробуйте ещё раз.")
            return
        lines = []
        for i, it in enumerate(r, 1):
            lines.append(f"{i}. {it.get('title') or '—'}")
            for k, name in (("caption", "Текст сверху"), ("hook", "Крючок"), ("idea", "О чём ролик")):
                if it.get(k):
                    lines.append(f"   {name}: {it[k]}")
            lines.append("")
        TextDialog("Серия: 3 продолжения", "\n".join(lines), self).exec()
        self.status.setText(f"Серия готова: продолжений — {len(r)}.")

    # --- обложка ролика ---
    def cover(self):
        c = self.cur()
        if self.busy:
            return
        if not c or not self.src:
            self.status.setText("Сначала откройте видео и выберите клип.")
            return
        if self.ai.isChecked() and self.segs:
            frag = [s for s in self.segs if s[1] > c.start and s[0] < c.end] or self.segs
            chat, model = self.ai_chat(), self.model.text().strip()
            url = core.load_cfg().get("ollama_url", "http://localhost:11434")
            self._begin_stoppable()
            self.status.setText("ИИ придумывает текст обложки…")
            self.bg(lambda: core.ai_cover(frag, model, url, self.bus.msg.emit, chat,
                                          stop_event=self._stop),
                    self.cover_done)
            return
        self.cover_text({"text": c.caption.strip() or c.title, "sub": ""})

    def cover_done(self, r, e):
        self._finish_stoppable()
        if self._report_if_stopped(e, "ИИ-обложка"):
            return
        if e:
            self.status.setText(f"ИИ недоступен: {str(e)[-300:]} — беру текст клипа.")
        r = r or {}
        if not r.get("text"):
            c = self.cur()
            r = {"text": (c.caption.strip() if c else "") or (c.title if c else "Обложка"),
                 "sub": ""}
        self.cover_text(r)

    def cover_text(self, r):
        """Правка текста, выбор места сохранения, кадр + надпись."""
        c = self.cur()
        if not c:
            return
        text, ok = QInputDialog.getText(self, "Текст обложки",
                                        "Крупная надпись (2-5 слов):",
                                        QLineEdit.Normal, str(r.get("text") or ""))
        if not ok or not text.strip():
            self.status.setText("Обложка отменена.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить обложку",
                                              fname(c.title) + "_обложка.png",
                                              "PNG (*.png)")
        if not path:
            self.status.setText("Обложка отменена.")
            return
        if not path.lower().endswith(".png"):
            path += ".png"
        try:
            t = self.player.position() / 1000.0
            if not (c.start <= t <= c.end):
                t = (c.start + c.end) / 2              # кадр из середины клипа
            self.status.setText("Собираю обложку…")
            grab_frame(self.src, t, path, c.track)
            draw_cover(path, text.strip(), str(r.get("sub") or ""),
                       self.font.currentText(),
                       ass_rgb(COLORS.get(self.color.currentText(), "&H00FFFFFF")))
        except Exception as e:
            self.status.setText(f"Обложка не получилась: {str(e)[-300:]}")
            return
        self.status.setText(f"Обложка сохранена: {path}")

    # --- предпросмотр и сохранение ---
    def preview(self):
        c = self.cur()
        if not c or self.busy:
            return
        self.n += 1
        out, snap, vn = os.path.join(self.wd, f"pv{self.n}.mp4"), replace(c), self.vname.currentText()
        self.player.pause()
        self._begin_stoppable()
        self.status.setText("Готовлю предпросмотр…")
        self.bg(lambda: render(self.src, snap, self.segs, out, self.wd, vn, 0.5, True,
                               self.font.currentText(), COLORS[self.color.currentText()],
                               prog=self.bus.prog.emit,
                               sub_scale=self.sub_size.value() / 100.0,
                               stop_event=self._stop) or out,
                self.previewed)

    def previewed(self, r, e):
        self._finish_stoppable()
        if self._report_if_stopped(e, "Предпросмотр"):
            return
        if e:
            self.status.setText(f"Ошибка: {str(e)[-300:]}")
            return
        self.pv = Preview(r, self)
        self.pv.show()
        self.status.setText("Предпросмотр готов.")

    def run_save(self, jobs):
        vn, font = self.vname.currentText(), self.font.currentText()
        color = COLORS[self.color.currentText()]
        sub_scale = self.sub_size.value() / 100.0
        self._begin_stoppable()

        def job():
            n = len(jobs)
            for k, (c, out) in enumerate(jobs, 1):
                if self._stop.is_set():
                    raise Stopped("Сохранение остановлено пользователем")
                self.bus.msg.emit(f"Рендер {k}/{n}…")
                # общий процент: клипы идут подряд, внутри клипа — свой прогресс ffmpeg
                base, span = (k - 1) * 100 // n, max(1, 100 // n)
                render(self.src, c, self.segs, out, self.wd, vn, font=font, color=color,
                       sub_scale=sub_scale,
                       prog=lambda pct, b=base, s=span: self.bus.prog.emit(min(99, b + pct * s // 100)),
                       stop_event=self._stop)
            self.bus.prog.emit(100)
            return n
        self.bg(job, self.saved)

    def saved(self, r, e):
        self._finish_stoppable()
        if self._report_if_stopped(e, "Сохранение"):
            return
        self.status.setText(f"Ошибка: {str(e)[-300:]}" if e else f"Готово, роликов: {r}.")

    def save(self):
        c = self.cur()
        if c and not self.busy:
            out, _ = QFileDialog.getSaveFileName(self, "Сохранить ролик", fname(c.title) + ".mp4", "MP4 (*.mp4)")
            if out:
                self.run_save([(replace(c), out)])

    def save_all(self):
        d = QFileDialog.getExistingDirectory(self, "Папка для роликов")
        if d and self.clips and not self.busy:
            self.run_save([(replace(c), os.path.join(d, f"{i + 1:02}_{fname(c.title)}.mp4")) for i, c in enumerate(self.clips)])

    def closeEvent(self, ev):
        try:
            self._save_timer.stop()
            self.save_session()
        except Exception:
            pass
        self.player.stop()
        shutil.rmtree(self.wd, ignore_errors=True)
        super().closeEvent(ev)


if __name__ == "__main__":
    qa = QApplication(sys.argv)
    qa.setStyleSheet(DARK_QSS)               # тёмная тема — на всё приложение
    main = Main()
    main.show()
    sys.exit(qa.exec())
