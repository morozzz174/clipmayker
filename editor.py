"""Редактор роликов 9:16: видно нарезку, можно менять границы, текст, озвучку и музыку.
Запуск: python editor.py   (рядом должен лежать app.py)"""
import glob
import os
import re
import shutil
import sys
import tempfile
import threading
from dataclasses import dataclass, replace

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QMainWindow, QMessageBox,
                               QPlainTextEdit, QPushButton, QSlider, QVBoxLayout, QWidget)

import app as core

CAP_STYLE = "FontName=Arial,FontSize=16,Bold=1,Outline=2,Alignment=8,MarginV=45"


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


def render(src, c, segs, out, wd, voice_name, scale=1.0, fast=False):
    """Собираем ролик 9:16 ровно с теми настройками, что видны в окне."""
    dur = c.end - c.start
    ins = ["-ss", f"{c.start:.2f}", "-t", f"{dur:.2f}", "-i", src]
    aud, n = [], 1                      # (номер входа, громкость)
    src_audio = has_audio(src)
    if not c.mute and src_audio:
        aud.append((0, 1.0))
    if c.music and os.path.isfile(c.music):
        ins += ["-stream_loop", "-1", "-i", c.music]
        aud.append((n, c.mvol))
        n += 1
    if c.voice.strip():
        mp3 = os.path.join(wd, "voice.mp3")
        core.tts(c.voice, core.VOICES[voice_name], mp3, os.path.join(wd, "voice.srt"))
        ins += ["-i", mp3]
        aud.append((n, 1.0))
        n += 1
    sub = [(max(a, c.start) - c.start, min(b, c.end) - c.start, t) for a, b, t in segs if b > c.start and a < c.end]
    core.write_srt(os.path.join(wd, "s.srt"), sub)
    core.write_srt(os.path.join(wd, "cap.srt"), [(0, dur, c.caption)])
    W, H = int(1080 * scale) // 2 * 2, int(1920 * scale) // 2 * 2
    vf = f"crop=min(iw\\,ih*9/16):ih,scale={W}:{H},setsar=1"
    if c.subs and sub:
        vf += f",subtitles=s.srt:force_style='{core.STYLE}'"
    if c.caption.strip():
        vf += f",subtitles=cap.srt:force_style='{CAP_STYLE}'"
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
    cmd += ["-t", f"{dur:.2f}", "-c:v", "libx264", "-preset", "ultrafast" if fast else "veryfast",
            "-crf", "30" if fast else "21", "-pix_fmt", "yuv420p", out]
    core.run(cmd, cwd=wd)


class Bus(QObject):
    done = Signal(object, object, object)
    msg = Signal(str)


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


class Main(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Редактор роликов 9:16")
        self.resize(1320, 780)
        self.wd = tempfile.mkdtemp()
        self.src, self.segs, self.clips = "", [], []
        self.loading = self.busy = False
        self.n = 0
        self.bus = Bus()
        self.bus.done.connect(lambda cb, r, e: cb(r, e))
        self.bus.msg.connect(lambda m: self.status.setText(m))

        self.srcbox = QLineEdit()
        self.srcbox.setPlaceholderText("Ссылка на видео или путь к файлу")
        self.srcbox.editingFinished.connect(
            lambda: self.load_player(self.srcbox.text().strip().strip('"')))
        b_open = QPushButton("Открыть файл…")
        b_open.clicked.connect(self.open_file)
        self.b_find = QPushButton("Найти моменты")
        self.b_find.clicked.connect(self.find)
        cfg = core.load_cfg()
        self.ai = QCheckBox("ИИ-подбор:")
        self.ai_prov = QComboBox()
        self.ai_prov.addItems([core.PROV_OLLAMA, core.PROV_API])
        self._shown_prov = cfg.get("provider", core.PROV_OLLAMA)
        if self._shown_prov not in (core.PROV_OLLAMA, core.PROV_API):
            self._shown_prov = core.PROV_OLLAMA
        self.ai_prov.setCurrentText(self._shown_prov)
        self._ollama_model = cfg.get("ollama_model", "qwen3:8b")
        self._api_model = cfg.get("api_model", core.API_DEFAULT_MODEL)
        self.model = QLineEdit(self._api_model if self._shown_prov == core.PROV_API else self._ollama_model)
        self.model.setToolTip("Модель ИИ для подбора моментов")
        self.api_key = QLineEdit(cfg.get("api_key", ""))
        self.api_key.setEchoMode(QLineEdit.Password)
        self.api_key.setPlaceholderText("Ключ API (openrouter.ai/keys)")
        self.api_key.setToolTip("Ключ OpenRouter. Бесплатные модели: openrouter/free, "
                                "z-ai/glm-5.3:free, google/gemma-4-31b-it:free")
        self.api_key.setVisible(self._shown_prov == core.PROV_API)
        self.ai_prov.currentTextChanged.connect(self.on_prov)
        self.wmodel = QComboBox()
        self.wmodel.addItems(["tiny", "base", "small", "medium"])
        self.wmodel.setCurrentText("small")
        self.wmodel.setToolTip("Модель распознавания речи (чем больше, тем точнее и медленнее)")
        self.lst = QListWidget()
        self.lst.currentRowChanged.connect(self.select)
        b_add = QPushButton("+ Клип с текущего места")
        b_add.clicked.connect(self.add_clip)
        b_del = QPushButton("Удалить клип")
        b_del.clicked.connect(self.del_clip)

        self.vw = QVideoWidget()
        self.vw.setMinimumSize(480, 270)
        self.player, self.ao = QMediaPlayer(self), QAudioOutput(self)
        self.player.setAudioOutput(self.ao)
        self.player.setVideoOutput(self.vw)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.sliderMoved.connect(self.player.setPosition)
        self.player.durationChanged.connect(lambda d: self.slider.setRange(0, d))
        self.player.positionChanged.connect(self.on_pos)
        self.player.errorOccurred.connect(lambda *a: self.status.setText("Ошибка плеера: " + self.player.errorString()))
        b_play = QPushButton("▶ / ⏸")
        b_play.clicked.connect(self.toggle)
        b_s, b_e = QPushButton("Начало здесь"), QPushButton("Конец здесь")
        self.sp_s, self.sp_e = QDoubleSpinBox(), QDoubleSpinBox()
        for sp in (self.sp_s, self.sp_e):
            sp.setDecimals(1)
            sp.setSingleStep(0.5)
            sp.setRange(0, 36000)
            sp.setSuffix(" с")
        b_s.clicked.connect(lambda: self.sp_s.setValue(self.player.position() / 1000))
        b_e.clicked.connect(lambda: self.sp_e.setValue(self.player.position() / 1000))

        self.ttl = QLineEdit()
        self.caption = QLineEdit()
        self.caption.setPlaceholderText("Текст сверху на видео")
        self.subs = QCheckBox("Субтитры из речи")
        self.voice = QPlainTextEdit()
        self.voice.setPlaceholderText("Текст озвучки (необязательно)")
        self.voice.setFixedHeight(90)
        self.vname = QComboBox()
        self.vname.addItems(list(core.VOICES))
        self.music = QLineEdit()
        b_music = QPushButton("Музыка…")
        b_music.clicked.connect(self.pick_music)
        self.mvol = QSlider(Qt.Horizontal)
        self.mvol.setRange(0, 100)
        self.mvol.setValue(30)
        self.mute = QCheckBox("Выключить оригинальный звук")
        b_pv, b_save, b_all = QPushButton("Предпросмотр 9:16"), QPushButton("Сохранить ролик…"), QPushButton("Сохранить все…")
        b_pv.clicked.connect(self.preview)
        b_save.clicked.connect(self.save)
        b_all.clicked.connect(self.save_all)
        self.status = QLabel("Откройте видео или вставьте ссылку и нажмите «Найти моменты».")
        self.status.setWordWrap(True)
        self.btns = [self.b_find, b_pv, b_save, b_all]

        for sig in (self.ttl.textChanged, self.caption.textChanged, self.voice.textChanged, self.music.textChanged,
                    self.mvol.valueChanged, self.subs.toggled, self.mute.toggled):
            sig.connect(self.push)
        self.sp_s.valueChanged.connect(lambda _: self.span(False))
        self.sp_e.valueChanged.connect(lambda _: self.span(True))

        left = box(QVBoxLayout, self.srcbox, box(QHBoxLayout, b_open, self.b_find),
                   box(QHBoxLayout, QLabel("Модель речи:"), self.wmodel),
                   box(QHBoxLayout, self.ai, self.ai_prov, self.model),
                   box(QHBoxLayout, self.api_key),
                   self.lst, box(QHBoxLayout, b_add, b_del))
        mid = box(QVBoxLayout, self.vw, self.slider, box(QHBoxLayout, b_play, b_s, b_e),
                  box(QHBoxLayout, QLabel("Начало"), self.sp_s, QLabel("Конец"), self.sp_e))
        right = box(QVBoxLayout, QLabel("Название"), self.ttl, QLabel("Текст сверху"), self.caption, self.subs,
                    QLabel("Озвучка"), self.voice, self.vname, QLabel("Музыка и громкость"),
                    box(QHBoxLayout, self.music, b_music), self.mvol, self.mute, b_pv, b_save, b_all, self.status)
        root = QHBoxLayout()
        root.addLayout(left, 2)
        root.addLayout(mid, 5)
        root.addLayout(right, 3)
        w = QWidget()
        w.setLayout(root)
        self.setCentralWidget(w)
        if not core.FFMPEG:
            self.status.setText("Не найден ffmpeg: winget install Gyan.FFmpeg (потом перезапустите).")

    # --- вспомогательное ---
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

    def on_prov(self, new):
        """Смена провайдера ИИ: у каждого своя модель, для API показываем поле ключа."""
        if new == self._shown_prov:
            return
        if new == core.PROV_API:
            self._ollama_model = self.model.text().strip() or self._ollama_model
            self.model.setText(self._api_model)
        else:
            self._api_model = self.model.text().strip() or self._api_model
            self.model.setText(self._ollama_model)
        self._shown_prov = new
        self.api_key.setVisible(new == core.PROV_API)

    def cur(self):
        i = self.lst.currentRow()
        return self.clips[i] if 0 <= i < len(self.clips) else None

    def refill(self, row=0):
        self.lst.clear()
        for i, c in enumerate(self.clips):
            self.lst.addItem(label(i, c))
        if self.clips:
            self.lst.setCurrentRow(row)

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
        self.subs.setChecked(c.subs)
        self.voice.setPlainText(c.voice)
        self.music.setText(c.music)
        self.mvol.setValue(int(c.mvol * 100))
        self.mute.setChecked(c.mute)
        self.loading = False
        self.player.setPosition(int(c.start * 1000))

    def push(self, *_):
        c = self.cur()
        if self.loading or not c:
            return
        c.start, c.end = self.sp_s.value(), self.sp_e.value()
        c.title, c.caption, c.subs = self.ttl.text(), self.caption.text(), self.subs.isChecked()
        c.voice, c.music = self.voice.toPlainText(), self.music.text().strip().strip('"')
        c.mvol, c.mute = self.mvol.value() / 100, self.mute.isChecked()
        self.lst.item(self.lst.currentRow()).setText(label(self.lst.currentRow(), c))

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
        self.clips.append(Clip(s, end))
        self.refill(len(self.clips) - 1)

    def del_clip(self):
        i = self.lst.currentRow()
        if i >= 0:
            del self.clips[i]
            self.refill(min(i, len(self.clips) - 1))

    def open_file(self):
        p, _ = QFileDialog.getOpenFileName(self, "Видео", "", "Видео (*.mp4 *.mov *.mkv *.avi *.webm *.m4v)")
        if p:
            self.srcbox.setText(p)
            self.load_player(p)

    def load_player(self, p):
        """Сразу показываем видео в окне, чтобы плёнка не была чёрной до анализа."""
        if not p or not os.path.isfile(p):
            return
        self.src = p
        self.player.setSource(QUrl.fromLocalFile(p))
        self.status.setText("Видео загружено. Нажмите «Найти моменты», чтобы распознать речь.")

    def pick_music(self):
        p, _ = QFileDialog.getOpenFileName(self, "Музыка", "", "Аудио (*.mp3 *.wav *.m4a *.aac *.ogg)")
        if p:
            self.music.setText(p)

    # --- поиск моментов ---
    def analyze(self, s, use_ai, model, chat=None):
        kind, data = core.detect(s)
        if kind == "url":
            from yt_dlp import YoutubeDL
            self.bus.msg.emit("Скачиваю видео…")
            opts = {"format": "bv*[height<=1080][vcodec^=avc1]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b", "quiet": True,
                    "outtmpl": os.path.join(self.wd, "src.%(ext)s"), "merge_output_format": "mp4"}
            with YoutubeDL(opts) as y:
                y.download([data])
            data = glob.glob(os.path.join(self.wd, "src.*"))[0]
        elif kind != "video":
            raise RuntimeError("Нужна ссылка на видео или путь к видеофайлу.")
        self.bus.msg.emit("Распознаю речь (при первом запуске модель скачивается ~480 МБ)…")
        segs = core.transcribe_cached(data, self.wmodel.currentText(), self.bus.msg.emit)
        if not segs:
            return data, segs, []                 # речи нет — ИИ подбирать нечего
        picks = []
        if use_ai:
            try:
                picks = core.ai_pick(segs, 25, 55, 6, model, "http://localhost:11434", self.bus.msg.emit, chat)
            except Exception as e:
                self.bus.msg.emit(f"ИИ недоступен ({e}), режу по длине…")
        if not picks:
            picks = [(g, "") for g in core.plan_clips(segs, 25, 55)]
        return data, segs, [Clip(g[0][0], g[-1][1], t) for g, t in picks]

    def find(self):
        if self.busy:
            return
        s = self.srcbox.text().strip().strip('"') or self.src
        if not s:
            self.status.setText("Сначала откройте видео («Открыть файл…») или вставьте ссылку.")
            return
        prov = self.ai_prov.currentText()
        if prov == core.PROV_API:
            self._api_model = self.model.text().strip() or self._api_model
        else:
            self._ollama_model = self.model.text().strip() or self._ollama_model
        cfg = core.load_cfg()
        cfg.update(provider=prov, ollama_model=self._ollama_model, api_model=self._api_model,
                   api_key=self.api_key.text().strip())
        core.save_cfg(cfg)                     # ключ остаётся в %LOCALAPPDATA%, в git не попадает
        chat = core.make_chat(prov, self.model.text().strip(),
                              cfg.get("ollama_url", "http://localhost:11434"),
                              self.api_key.text().strip()) if prov == core.PROV_API else None
        self.set_busy(True)
        self.status.setText("Анализ видео, это может занять несколько минут…")
        self.bg(lambda: self.analyze(s, self.ai.isChecked(), self.model.text().strip(), chat), self.analyzed)

    def analyzed(self, r, e):
        self.set_busy(False)
        if e:
            self.status.setText(f"Ошибка: {str(e)[-300:]}")
            return
        self.src, self.segs, self.clips = r
        self.player.setSource(QUrl.fromLocalFile(self.src))
        self.refill()
        if not self.segs:
            self.status.setText("Речь не распознана (в видео нет речи) — ИИ подбирать нечего.")
            QMessageBox.information(
                self, "Речь не распознана",
                "В видео нет речи — распознать нечего, ИИ подбирать не нужно.\n\n"
                "• Клипы добавляются вручную: поставьте плеер на нужное место\n"
                "  и нажмите «+ Клип с текущего места»;\n"
                "• ИИ-подбор работает только на видео, где кто-то говорит.")
        elif not self.clips:
            self.status.setText("Клипы не найдены. Добавляйте вручную кнопкой «+ Клип с текущего места».")
            QMessageBox.information(
                self, "Клипы не найдены",
                "Модель не нашла подходящих фрагментов.\n"
                "Добавляйте клипы вручную кнопкой «+ Клип с текущего места».")
        else:
            self.status.setText(f"Найдено клипов: {len(self.clips)}. Выберите клип в списке и правьте.")

    # --- предпросмотр и сохранение ---
    def preview(self):
        c = self.cur()
        if not c or self.busy:
            return
        self.n += 1
        out, snap, vn = os.path.join(self.wd, f"pv{self.n}.mp4"), replace(c), self.vname.currentText()
        self.player.pause()
        self.set_busy(True)
        self.status.setText("Готовлю предпросмотр…")
        self.bg(lambda: render(self.src, snap, self.segs, out, self.wd, vn, 0.5, True) or out, self.previewed)

    def previewed(self, r, e):
        self.set_busy(False)
        if e:
            self.status.setText(f"Ошибка: {str(e)[-300:]}")
            return
        self.pv = Preview(r, self)
        self.pv.show()
        self.status.setText("Предпросмотр готов.")

    def run_save(self, jobs):
        vn = self.vname.currentText()
        self.set_busy(True)

        def job():
            for k, (c, out) in enumerate(jobs, 1):
                self.bus.msg.emit(f"Рендер {k}/{len(jobs)}…")
                render(self.src, c, self.segs, out, self.wd, vn)
            return len(jobs)
        self.bg(job, self.saved)

    def saved(self, r, e):
        self.set_busy(False)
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
        self.player.stop()
        shutil.rmtree(self.wd, ignore_errors=True)
        super().closeEvent(ev)


if __name__ == "__main__":
    qa = QApplication(sys.argv)
    main = Main()
    main.show()
    sys.exit(qa.exec())
