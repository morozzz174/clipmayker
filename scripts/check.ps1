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
    'batch.py',
    'heroes.py',
    'environments.py',
    'scene3d.py'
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

$heroCode = @'
import sys
sys.path.insert(0, r".")
import heroes

def fail(message):
    raise AssertionError(message)

assert heroes.canonical_clip("Idle_Character")[0] == "Idle"
assert heroes.canonical_clip("Walk_Character")[0] == "Walking_A"
assert heroes.canonical_clip("Run_Character")[0] == "Running_A"
assert heroes.canonical_clip("headShake_Armature")[0] == "Interact"
assert heroes.canonical_clip("TPose_Character")[0] is None
assert heroes.canonical_clip("Idle_mixamorig:LeftHandPinky3")[0] is None
clips = ["Idle_Character", "Walk_Character", "Run_Character", "TPose_Character",
         "Idle_mixamorig:LeftHandPinky3"]
mapping = heroes.build_action_map(clips)
assert mapping.get("Idle_Character") == "Idle", mapping
assert mapping.get("Walk_Character") == "Walking_A", mapping
assert mapping.get("Run_Character") == "Running_A", mapping
assert "TPose_Character" not in mapping, mapping
assert "Idle_mixamorig:LeftHandPinky3" not in mapping, mapping
manual = heroes.build_action_map(["Walk_Character", "Custom_Cheer"], {"Custom_Cheer": "wave"})
assert manual == {"Walk_Character": "Walking_A", "Custom_Cheer": "Cheer"}, manual
registry = heroes.build_registry(r"assets", warn=fail)
if "hero" in registry:
    hero = registry["hero"]
    assert hero["gender"] == "female", hero
    assert abs(hero["scale"] - 1.2) < 0.001, hero
    assert hero["sit"] and "Sit_Chair_Idle" in hero["available"], hero
if "Soldier" in registry:
    soldier = registry["Soldier"]
    assert soldier["gender"] == "male", soldier
    assert {"Idle", "Walking_A", "Running_A"} <= set(soldier["available"]), soldier
    assert abs(soldier["yaw"] - 3.14159265) < 0.001, soldier
if "Xbot" in registry:
    xbot = registry["Xbot"]
    assert xbot["gender"] == "male", xbot
    assert {"Idle", "Walking_A", "Running_A", "Interact", "Cheer"} <= set(xbot["available"]), xbot
print("hero registry OK: %d models" % len(registry))
'@
$heroCode | & $python -
if ($LASTEXITCODE -ne 0) {
    Fail 'Hero registry checks failed.'
}

$envCode = @'
import ast
import glob
import os

with open("environments.py", encoding="utf-8") as f:
    tree = ast.parse(f.read())
funcs = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
consts = {}
builders = None
for node in tree.body:
    if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
        name = node.targets[0].id
        if name == "BUILDERS" and isinstance(node.value, ast.Dict):
            builders = {}
            for k, v in zip(node.value.keys, node.value.values):
                assert isinstance(k, ast.Constant) and isinstance(v, ast.Name), name
                builders[k.value] = v.id
        else:
            try:
                consts[name] = ast.literal_eval(node.value)
            except Exception:
                pass
locations = consts.get("LOCATIONS")
outside = consts.get("OUTSIDE")
expected = {"room", "office", "lab", "warehouse", "workshop",
            "park", "street", "beach", "forest", "spaceport"}
assert isinstance(locations, tuple) and set(locations) == expected, locations
assert isinstance(outside, set) and outside < set(locations), outside
assert {"build", "font_path"} <= funcs, funcs
assert isinstance(builders, dict), builders
assert set(builders) == set(locations), sorted(set(locations) ^ set(builders or {}))
for loc, fn in builders.items():
    assert fn in funcs, (loc, fn)
base = os.path.join("assets", "env", "polyhaven")
assert os.path.isfile(os.path.join(base, "hdri", "studio_small_08_1k.hdr")), "Poly Haven HDRI missing"
models = glob.glob(os.path.join(base, "models", "*", "*.gltf"))
assert len(models) >= 9, "Poly Haven models missing: %d" % len(models)
diffuse = glob.glob(os.path.join(base, "textures", "*_Diffuse_1k.jpg"))
assert len(diffuse) >= 4, "Poly Haven textures missing: %d" % len(diffuse)
print("environments OK: %d locations, %d outside, %d Poly Haven models" % (len(locations), len(outside), len(models)))
'@
$envCode | & $python -
if ($LASTEXITCODE -ne 0) {
    Fail 'Environment checks failed.'
}

$musicCode = @'
import inspect
import sys
sys.path.insert(0, r".")
import make3d

for fn in (make3d.make_topic, make3d.build_topic_audio):
    params = inspect.signature(fn).parameters
    assert "music" in params and "music_volume" in params, (fn.__name__, list(params))
assert "with_music" in inspect.signature(make3d._mix_scene).parameters
assert callable(make3d.check_music) and callable(make3d._mix_topic_music)
assert "mp3" in make3d.MUSIC_FILTER and "flac" in make3d.MUSIC_FILTER
assert 0.0 < make3d.MUSIC_VOLUME_DEFAULT <= 1.0
print("AI movie music hooks OK: music/music_volume, check_music, mix")
'@
$musicCode | & $python -
if ($LASTEXITCODE -ne 0) {
    Fail 'AI movie music checks failed.'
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

# AI movie dialog: custom music field and volume
ai_dlg = editor.AiMovieDialog(None)
ai_dlg.prompt_edit.setPlainText("Test topic")
assert ai_dlg.music_edit.text() == "", ai_dlg.music_edit.text()
assert ai_dlg.music_vol.value() == 30, ai_dlg.music_vol.value()
assert ai_dlg.music_vol_label.text() == "30%", ai_dlg.music_vol_label.text()
ai_dlg.music_vol.setValue(45)
app.processEvents()
assert ai_dlg.music_vol_label.text() == "45%", ai_dlg.music_vol_label.text()
ai_vals = ai_dlg.values()
assert len(ai_vals) == 7, ai_vals
assert ai_vals[5] == "" and abs(ai_vals[6] - 0.45) < 1e-6, ai_vals
# script-only mode ignores music and does not validate it
ai_dlg.music_edit.setText(os.path.join(tempfile.gettempdir(), "no_such_music_file.mp3"))
ai_dlg._go(False)
assert ai_dlg.result() == editor.QDialog.Accepted and ai_dlg._render is False

tmp = tempfile.mkdtemp(prefix="clipmaker_gallery_")
orig_dir = editor.AI_MOVIES_DIR
orig_load = editor.AiMoviesDialog._load_current
try:
    editor.AI_MOVIES_DIR = tmp
    editor.AiMoviesDialog._load_current = lambda self: None
    dlg = editor.AiMoviesDialog(None)
    assert dlg.lst.count() == 0, "expected empty gallery"
    assert not dlg.b_play.isEnabled(), "play should be disabled on empty gallery"
    assert "\u043f\u043e\u043a\u0430 \u043d\u0435\u0442" in dlg.meta.text().lower(), dlg.meta.text()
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
print("ui smoke OK: %d providers, gallery OK, AI movie music OK" % len(names))
'@
    $uiCode | & $python -
    if ($LASTEXITCODE -ne 0) {
        Fail 'UI smoke checks failed.'
    }
}

Write-Host 'OK: compile and core checks passed.' -ForegroundColor Green
exit 0
