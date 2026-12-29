[CmdletBinding()]
param(
    [switch]$WithUi
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root

function Fail([string]$Message) {
    Write-Host ("FAIL: " + $Message) -ForegroundColor Red
    exit 1
}

$python = $null
foreach ($candidate in @(
    (Join-Path $root 'venv\Scripts\python.exe'),
    (Join-Path $root '.venv\Scripts\python.exe')
)) {
    if (Test-Path -LiteralPath $candidate) {
        $python = $candidate
        break
    }
}
if (-not $python) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { $python = $cmd.Source }
}
if (-not $python) {
    Fail 'Python not found in venv or PATH.'
}

$files = @(
    'app.py',
    'editor.py',
    'make3d.py',
    'vision.py',
    'batch.py'
) | Where-Object { Test-Path -LiteralPath (Join-Path $root $_) }

if ($files.Count -lt 4) {
    Fail 'Expected ClipMaker Python files were not found. Run from the repository.'
}

& $python -m py_compile @files
if ($LASTEXITCODE -ne 0) {
    Fail 'py_compile failed.'
}

$coreCode = @'
import sys
sys.path.insert(0, r".")
import app as core

expected = {
    "API (SambaNova)",
    "API (Cloudflare)",
    "API (Pollinations)",
    "API (Z.AI)",
    "API (Hugging Face)",
    "API (OxionAI)",
}
missing = expected - set(core.API_PROVIDERS)
assert not missing, f"missing providers: {sorted(missing)}"
for provider in sorted(expected):
    assert provider in core.API_MODELS, provider
    assert provider in core.PING_URL, provider
    assert provider in core.KEY_HINTS, provider
assert callable(core.fallback_order_text)
assert callable(core.provider_chat)
assert callable(core.make_chat)
assert callable(core.ai_status)
print("core import OK: %d API providers" % len(core.API_PROVIDERS))
'@
$coreCode | & $python -
if ($LASTEXITCODE -ne 0) {
    Fail 'Core import/provider checks failed.'
}

if ($WithUi) {
    $env:QT_QPA_PLATFORM = 'offscreen'
    $uiCode = @'
import os
import shutil
import sys
import tempfile
import time
sys.path.insert(0, r".")
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtWidgets import QApplication
import editor

app = QApplication([])
window = editor.Main()
names = [window.ai_prov.itemText(i) for i in range(window.ai_prov.count())]
assert len(names) >= 10, names
for provider in ("API (Cloudflare)", "API (SambaNova)", "API (OxionAI)"):
    window.ai_prov.setCurrentText(provider)
    app.processEvents()
    assert window.model.text().strip(), provider
    assert window.api_key.placeholderText().strip(), provider
assert hasattr(window, "b_movies"), "gallery button missing"
assert window.b_movies in window.btns, "gallery button not in busy list"
window.close()

tmp = tempfile.mkdtemp(prefix="clipmaker_gallery_")
orig_dir = editor.AI_MOVIES_DIR
orig_load = editor.AiMoviesDialog._load_current
try:
    editor.AI_MOVIES_DIR = tmp
    editor.AiMoviesDialog._load_current = lambda self: None
    dlg = editor.AiMoviesDialog(None)
    assert dlg.lst.count() == 0, "expected empty gallery"
    assert not dlg.b_play.isEnabled(), "play should be disabled on empty gallery"
    assert "пока нет" in dlg.meta.text().lower(), dlg.meta.text()
    old = os.path.join(tmp, "old.mp4")
    new = os.path.join(tmp, "new.MP4")
    junk = os.path.join(tmp, "junk.txt")
    zero = os.path.join(tmp, "zero.mp4")
    for path, data in ((old, b"old"), (new, b"new"), (junk, b"junk"), (zero, b"")):
        with open(path, "wb") as f:
            f.write(data)
    now = time.time()
    os.utime(old, (now - 500, now - 500))
    os.utime(new, (now, now))
    dlg._refresh()
    paths = [dlg.lst.item(i).data(editor.Qt.UserRole) for i in range(dlg.lst.count())]
    assert paths == [new, old], paths
    assert dlg.lst.currentRow() == 0, dlg.lst.currentRow()
    dlg.lst.setCurrentRow(1)
    dlg._refresh()
    assert dlg.lst.currentRow() == 1, "refresh should keep current video"
    dlg.accept()
finally:
    editor.AI_MOVIES_DIR = orig_dir
    editor.AiMoviesDialog._load_current = orig_load
    shutil.rmtree(tmp, ignore_errors=True)
app.quit()
print("ui smoke OK: %d providers, gallery OK" % len(names))
'@
    $uiCode | & $python -
    if ($LASTEXITCODE -ne 0) {
        Fail 'UI smoke checks failed.'
    }
}

Write-Host 'OK: compile and core checks passed.' -ForegroundColor Green
exit 0
