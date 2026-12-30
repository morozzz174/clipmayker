# -*- coding: utf-8 -*-
"""Реестр 3D-героев ClipMaker.

Модели ищутся в assets/hero.glb, assets/heroes/ (в git) и assets/extra/ (локально).
Имена анимаций читаются из GLB/GLTF и автоматически сводятся к каноническим
SEMANTIC_ACTIONS. Пол, масштаб, поворот и ручной маппинг клипов задаются в
heroes.json рядом с моделями.
"""
import glob
import json
import math
import os
import re
import struct

# действие сценария -> каноническое имя клипа в модели
SEMANTIC_ACTIONS = {
    "stand": "Idle",
    "walk": "Walking_A",
    "run": "Running_A",
    "talk": "Interact",
    "wave": "Cheer",
    "sit": "Sit_Chair_Idle",
    "jump": "Jump_Full_Short",
    "fall": "Death_A",
    "punch": "Unarmed_Melee_Attack_Punch_A",
    "pickup": "PickUp",
    "throw": "Throw",
    "scared": "Dodge_Backward",
    "lie": "Lie_Idle",
}
CANON_ACTIONS = tuple(dict.fromkeys(SEMANTIC_ACTIONS.values()))

# ключевые слова в имени клипа -> каноническое действие (порядок важен)
_ALIASES = (
    ("head_shake", "Interact"),
    ("headshake", "Interact"),
    ("interact", "Interact"),
    ("talk", "Interact"),
    ("speak", "Interact"),
    ("use", "Interact"),
    ("sit", "Sit_Chair_Idle"),
    ("seated", "Sit_Chair_Idle"),
    ("lying", "Lie_Idle"),
    ("lie", "Lie_Idle"),
    ("jump", "Jump_Full_Short"),
    ("pick_up", "PickUp"),
    ("pickup", "PickUp"),
    ("throw", "Throw"),
    ("dodge", "Dodge_Backward"),
    ("scared", "Dodge_Backward"),
    ("death", "Death_A"),
    ("dead", "Death_A"),
    ("die", "Death_A"),
    ("punch", "Unarmed_Melee_Attack_Punch_A"),
    ("melee", "Unarmed_Melee_Attack_Punch_A"),
    ("attack", "Unarmed_Melee_Attack_Punch_A"),
    ("sprint", "Running_A"),
    ("run", "Running_A"),
    ("jog", "Running_A"),
    ("walk", "Walking_A"),
    ("agree", "Cheer"),
    ("cheer", "Cheer"),
    ("wave", "Cheer"),
    ("celebrate", "Cheer"),
    ("clap", "Cheer"),
    ("idle", "Idle"),
    ("breath", "Idle"),
)
_SUFFIXES = ("_armature", "_character", "_skeleton", "_rig")
_FINGER_RE = re.compile(r"(?:pinky|thumb|index|middle|ring|finger|toe)\d", re.I)
_SEMANTIC_BY_CANON = {v.lower(): v for v in CANON_ACTIONS}


def _norm_text(name):
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    return re.sub(r"[^a-z0-9]+", "_", s, flags=re.I).lower().strip("_")


def _strip_suffix(norm):
    changed = True
    while changed:
        changed = False
        for suffix in _SUFFIXES:
            if norm.endswith(suffix) and len(norm) > len(suffix):
                norm = norm[:-len(suffix)]
                changed = True
    return norm


def action_lookup_key(name):
    """Ключ для сопоставления клипа GLTF с именем action в Blender."""
    return _strip_suffix(_norm_text(str(name or "")))


_CANON_KEYS = []
for _canon in sorted(CANON_ACTIONS, key=len, reverse=True):
    _CANON_KEYS.append((_canon, tuple(sorted({_canon.lower(), _norm_text(_canon)}))))


def _ignored_clip(raw):
    low = str(raw).lower()
    if _FINGER_RE.search(low):
        return True
    norm = _norm_text(low)
    return any(x in norm for x in ("tpose", "bind_pose", "rest_pose"))


def canonical_clip(raw):
    """Вернуть (каноническое имя, ранг) для сырого имени клипа или (None, 99)."""
    if not raw or _ignored_clip(raw):
        return None, 99
    norm = _norm_text(str(raw))
    base = _strip_suffix(norm)
    if base in _SEMANTIC_BY_CANON:
        return _SEMANTIC_BY_CANON[base], 0
    for canon, keys in _CANON_KEYS:
        if any(key and key in norm for key in keys):
            return canon, 1
    for key, canon in _ALIASES:
        if key in norm:
            return canon, 2
    return None, 99


def _coerce_canonical(value):
    if not isinstance(value, str):
        return None
    key = value.strip().lower()
    if key in SEMANTIC_ACTIONS:
        return SEMANTIC_ACTIONS[key]
    return _SEMANTIC_BY_CANON.get(_norm_text(key))


def build_action_map(clips, overrides=None):
    """Сырые имена клипов -> канонические. Один клип на каноническое действие."""
    clips = tuple(clips or ())
    clip_set = set(clips)
    result = {}
    claimed = set()
    for raw, dest in (overrides or {}).items():
        canon = _coerce_canonical(dest)
        if not canon or canon in claimed or raw not in clip_set:
            continue
        result[raw] = canon
        claimed.add(canon)
    candidates = {}
    for raw in clips:
        if raw in result or _ignored_clip(raw):
            continue
        canon, rank = canonical_clip(raw)
        if not canon or canon in claimed:
            continue
        candidates.setdefault(canon, []).append((rank, len(raw), raw))
    for canon in CANON_ACTIONS:
        if canon in claimed or canon not in candidates:
            continue
        raw = min(candidates[canon])[2]
        result[raw] = canon
        claimed.add(canon)
    return result


def _gltf_document(path):
    if path.lower().endswith(".glb"):
        with open(path, "rb") as fh:
            header = fh.read(12)
            if len(header) < 12:
                return {}
            magic, version, _length = struct.unpack("<4sII", header)
            if magic != b"glTF":
                return {}
            while True:
                head = fh.read(8)
                if len(head) < 8:
                    break
                length, chunk_type = struct.unpack("<II", head)
                data = fh.read(length)
                if len(data) < length:
                    break
                if chunk_type == 0x4E4F534A:          # JSON
                    return json.loads(data.decode("utf-8").rstrip("\x00 "))
        return {}
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def clip_names(path):
    """Имена анимаций из GLB/GLTF без запуска Blender."""
    try:
        doc = _gltf_document(path)
    except (OSError, ValueError, KeyError):
        return ()
    names = []
    for anim in doc.get("animations") or []:
        name = anim.get("name")
        if name and name not in names:
            names.append(name)
    return tuple(names)


def _load_manifest(root, warn=None):
    path = os.path.join(root, "heroes.json")
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        if warn:
            warn("не читается %s: %s" % (path, exc))
        return {}
    if not isinstance(data, dict):
        if warn:
            warn("%s: ожидался объект с героями" % path)
        return {}
    return {str(k): v for k, v in data.items() if isinstance(v, dict)}


def _num(value, default):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def build_registry(assets_dir, warn=None):
    """Собрать {имя: данные героя} из assets/hero.glb, assets/heroes и assets/extra."""
    main_dir = os.path.join(assets_dir, "heroes")
    extra_dir = os.path.join(assets_dir, "extra")
    meta = {}
    for root in (main_dir, extra_dir):
        meta.update(_load_manifest(root, warn))

    candidates = []
    legacy = os.path.join(assets_dir, "hero.glb")
    if os.path.isfile(legacy):
        candidates.append((legacy, "repo"))
    for root, source in ((main_dir, "repo"), (extra_dir, "extra")):
        if not os.path.isdir(root):
            continue
        paths = sorted(glob.glob(os.path.join(root, "**", "*"), recursive=True))
        for path in paths:
            if os.path.splitext(path)[1].lower() in (".glb", ".gltf") and os.path.isfile(path):
                candidates.append((path, source))

    entries = {}
    for path, source in candidates:
        name = os.path.splitext(os.path.basename(path))[0]
        if name in entries:
            if warn:
                warn("дубликат имени героя %s: %s (оставлен %s)" % (name, path, entries[name]["path"]))
            continue
        cfg = meta.get(name) or {}
        gender = str(cfg.get("gender") or "any").strip().lower()
        if gender not in ("male", "female", "any"):
            gender = "any"
        clips = clip_names(path)
        overrides = cfg.get("actions") if isinstance(cfg.get("actions"), dict) else None
        action_map = build_action_map(clips, overrides)
        available = tuple(c for c in CANON_ACTIONS if c in set(action_map.values()))
        sit = "Sit_Chair_Idle" in available
        if "sit" in cfg:
            sit = bool(cfg.get("sit"))
        action_keys = {action_lookup_key(raw): canon for raw, canon in action_map.items()}
        entries[name] = {
            "name": name,
            "path": path,
            "source": source,
            "gender": gender,
            "scale": _num(cfg.get("scale"), 1.0),
            "yaw": math.radians(_num(cfg.get("yaw_deg"), 0.0)),
            "actions": action_map,
            "action_keys": action_keys,
            "available": available,
            "sit": sit,
        }
    return entries
