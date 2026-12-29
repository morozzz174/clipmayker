# Запуск только внутри Blender: blender -b --factory-startup -P scene3d.py -- scenario.json папка
import bpy, glob, json, math, os, sys
from mathutils import Matrix, Vector

job, out = sys.argv[sys.argv.index("--") + 1:][:2]
data = json.load(open(job, encoding="utf-8"))
try:
    FPS = max(8, min(60, int(data.get("fps") or 24)))
except (TypeError, ValueError):
    FPS = 24
ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
FILES = {os.path.splitext(os.path.basename(p))[0]: p
         for ext in ("gltf", "glb") for p in glob.glob(os.path.join(ASSETS, "**", "*." + ext), recursive=True)}
ANIM = {"walk": "Walking_A", "talk": "Interact", "wave": "Cheer", "stand": "Idle", "sit": "Sit_Chair_Idle",
        "run": "Running_A", "jump": "Jump_Full_Short", "fall": "Death_A", "punch": "Unarmed_Melee_Attack_Punch_A",
        "pickup": "PickUp", "throw": "Throw", "scared": "Dodge_Backward", "lie": "Lie_Idle"}
ONCE = ("jump", "fall", "punch", "pickup", "throw", "scared")  # играются один раз в середине сцены
# дополнительные модели высокого качества (assets/extra, лицензии проверить перед публикацией):
# приводят свои действия к каноническим именам ANIM, чтобы play() работал единообразно
EXTRA_ACTION_MAP = {
    "Soldier": {"Idle_Character": "Idle", "Walk_Character": "Walking_A", "Run_Character": "Running_A"},
    "Xbot": {"idle_Armature": "Idle", "walk_Armature": "Walking_A", "run_Armature": "Running_A",
             "agree_Armature": "Cheer", "headShake_Armature": "Interact"},
}
EXTRA_CHARS = tuple(m for m in EXTRA_ACTION_MAP if m in FILES)
# --- разнообразие персонажей: модели по полу говорящего + вариативность ---
# уникальная героиня hero (assets/hero.glb) — только если файл есть в assets
FEMALE_MODELS = ("hero", "Rogue", "Mage") if "hero" in FILES else ("Rogue", "Mage")
MALE_MODELS = EXTRA_CHARS if EXTRA_CHARS else ("Barbarian", "Knight", "Rogue_Hooded")
CORE_MODELS = tuple(m for m in (("hero",) if "hero" in FILES else ()) + EXTRA_CHARS if m in FILES)
DEFAULT_MODELS = CORE_MODELS + tuple(m for m in ("Rogue", "Mage", "Barbarian", "Knight", "Rogue_Hooded")
                                     if m in FILES)
# talk/walk/run/sit: несколько анимаций, выбираются по номеру сцены и персонажа
TALK_ANIMS = ("Interact", "Use_Item", "Spellcast_Raise")
WALK_ANIMS = ("Walking_A", "Walking_B", "Walking_C")
RUN_ANIMS = ("Running_A", "Running_B")
SIT_ANIMS = ("Sit_Chair_Idle", "Sit_Floor_Idle")
# hero (VRoid + Mixamo) и extra-модели: только базовые клипы ANIM, без вариантов KayKit
BASE_ANIM_MODELS = ("hero",) + EXTRA_CHARS
# hero ~1.57 м — чуть укрупняем, чтобы не терялась рядом с крупными KayKit (~2.1 м)
MODEL_SCALE = {"hero": 1.2}
# некоторые GLB (Soldier) смотрят в +Y, а не в -Y: доворачиваем к камере
MODEL_YAW = {"Soldier": math.pi}
# перекраска одежды (multiply-тон) — свежий вид в каждой сцене
TINTS = ((1.0, 1.0, 1.0), (1.0, .9, .82), (.82, .9, 1.0), (.95, .84, .95), (.86, 1.0, .88))
# эмоция -> (сдвиг бровей по высоте *высота головы*, направление: 0 ровно,
# +1 внутренние концы вверх (грусть/испуг), -1 вниз (злость/решимость))
BROW_EMOTION = {
    "neutral": (0.0, 0), "happy": (.035, 0), "sad": (.01, 1),
    "surprised": (.06, 0), "angry": (-.005, -1), "scared": (.05, 1),
    "determined": (-.01, -1),
}


def cast_models(sc, n):
    """Модели героев сцены: говорящий — по gender, собеседник — другого пола.

    Без известного пола — любая модель, но стабильная (по номеру сцены),
    чтобы в кадре не повторяться от сцены к сцене.
    """
    g = str(sc.get("gender") or "").strip().lower()
    focus = 1 if str(sc.get("focus") or "0") == "1" else 0
    cnt = min(2, len(sc.get("characters") or []) or 1)
    if g == "female" and cnt == 1 and "hero" in FILES:
        return ["hero"]                      # единственная героиня в кадре — всегда hero
    out = []
    for i in range(cnt):
        if g in ("male", "female"):
            pool = (MALE_MODELS if g == "male" else FEMALE_MODELS) if i == focus else \
                   (FEMALE_MODELS if g == "male" else MALE_MODELS)
            if pool is FEMALE_MODELS and "hero" in FILES:
                out.append("hero")
            else:
                out.append(pool[(n + (i if pool is MALE_MODELS else 0)) % len(pool)])
        else:
            pool = CORE_MODELS if len(CORE_MODELS) >= cnt else DEFAULT_MODELS
            out.append(pool[(n + i) % len(pool)])
    return out


def anim_name(act, n, i, model=""):
    """Имя анимации для действия: по номеру сцены и персонажа (вариативность)."""
    if model in BASE_ANIM_MODELS:
        return ANIM[act]
    if act == "talk":
        return TALK_ANIMS[(n + i) % len(TALK_ANIMS)]
    if act == "walk":
        return WALK_ANIMS[(n + i) % len(WALK_ANIMS)]
    if act == "run":
        return RUN_ANIMS[(n + i) % len(RUN_ANIMS)]
    if act == "sit":
        return SIT_ANIMS[(n + i) % len(SIT_ANIMS)]
    return ANIM[act]


def mat(rgb, rough=.82, metal=0.0):
    key = "cm_%s_%s_%s" % tuple("%.2f" % c for c in rgb)
    m = bpy.data.materials.get(key)
    if m is None:
        m = bpy.data.materials.new(key)
        m.use_nodes = True
        bsdf = m.node_tree.nodes["Principled BSDF"]
        bsdf.inputs["Base Color"].default_value = (*rgb, 1)
        bsdf.inputs["Roughness"].default_value = rough
        if "Metallic" in bsdf.inputs:
            bsdf.inputs["Metallic"].default_value = metal
    return m


def cube(loc, dims, rgb, rot=(0, 0, 0), name="part"):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc)
    o = bpy.context.object
    o.name = name
    o.scale, o.rotation_euler = dims, rot
    o.data.materials.append(mat(rgb))
    return o


def cyl(loc, radius, depth, rgb, rot=(0, 0, 0), name="part"):
    bpy.ops.mesh.primitive_cylinder_add(vertices=14, radius=radius, depth=depth, location=loc)
    o = bpy.context.object
    o.name = name
    o.rotation_euler = rot
    o.data.materials.append(mat(rgb))
    for p in o.data.polygons:
        p.use_smooth = True
    return o


def ball(loc, radius, rgb, scale=(1, 1, 1), name="part"):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=10, radius=radius, location=loc)
    o = bpy.context.object
    o.name = name
    o.scale = scale
    o.data.materials.append(mat(rgb))
    for p in o.data.polygons:
        p.use_smooth = True
    return o


def fallback_props(name):
    """Простые 3D-предметы, если папки assets с GLTF-моделями нет."""
    new = []

    def add(o):
        new.append(o)
        return o

    if name.startswith("building_"):
        cols = [(.66, .31, .24), (.28, .4, .52), (.72, .6, .41), (.42, .45, .4), (.5, .33, .48)]
        idx = ord(name[-1]) - ord("A") if name[-1:].isalpha() else 0
        col = cols[idx % len(cols)]
        add(cube((0, 0, 2.0), (1.65, 1.5, 4.0), col))
        add(cube((0, 0, 4.08), (1.82, 1.68, .18), (.17, .15, .13)))
        for row in range(3):
            for colx in (-.48, .48):
                win = (.98, .85, .48) if (row + idx + int(colx > 0)) % 3 else (.25, .38, .5)
                add(cube((colx, -.77, .85 + row * 1.05), (.38, .04, .5), win))
        add(cube((0, -.8, .48), (.5, .05, .95), (.22, .13, .08)))
    elif name == "car_taxi":
        add(cube((0, 0, .38), (1.3, .62, .38), (.92, .66, .08)))
        add(cube((-.05, 0, .65), (.68, .55, .3), (.25, .34, .4)))
        add(cube((0, 0, .59), (1.2, .64, .06), (.1, .1, .1)))
        for x in (-.42, .42):
            for y in (-.32, .32):
                add(cyl((x, y, .15), .15, .1, (.05, .05, .05), rot=(math.pi / 2, 0, 0)))
    elif name == "streetlight":
        add(cyl((0, 0, .9), .045, 1.8, (.16, .17, .19)))
        add(cube((0, -.12, 1.78), (.07, .34, .06), (.16, .17, .19)))
        add(ball((0, -.28, 1.72), .085, (1.0, .9, .6)))
    elif name == "firehydrant":
        add(cyl((0, 0, .18), .1, .36, (.72, .1, .08)))
        add(ball((0, 0, .38), .1, (.8, .12, .09)))
        for x in (-.14, .14):
            add(cyl((x, 0, .23), .045, .12, (.64, .09, .07), rot=(0, math.pi / 2, 0)))
    elif name == "bush":
        for x, y, z, r, c in ((0, 0, .2, .2, (.1, .38, .1)), (-.14, .04, .14, .15, (.14, .45, .12)),
                              (.14, -.02, .15, .16, (.08, .33, .09)), (.02, .1, .3, .13, (.16, .48, .14))):
            add(ball((x, y, z), r, c))
    elif name == "bench":
        add(cube((0, 0, .28), (.56, .2, .05), (.46, .27, .12)))
        add(cube((0, .1, .52), (.56, .05, .34), (.46, .27, .12)))
        for x in (-.22, .22):
            add(cube((x, 0, .14), (.045, .17, .28), (.16, .17, .19)))
    elif name == "couch_pillows":
        add(cube((0, 0, .28), (1.35, .62, .48), (.22, .36, .46)))
        add(cube((0, .27, .62), (1.35, .18, .5), (.2, .32, .42)))
        for x in (-.55, 0, .55):
            add(cube((x, -.02, .68), (.33, .14, .28), (.82, .54, .28)))
    elif name == "table_medium_long":
        add(cube((0, 0, .43), (1.5, .7, .07), (.4, .25, .13)))
        for x in (-.62, .62):
            for y in (-.25, .25):
                add(cube((x, y, .21), (.07, .07, .42), (.28, .17, .09)))
    elif name == "cabinet_medium_decorated":
        add(cube((0, 0, .6), (.9, .36, 1.2), (.34, .26, .18)))
        for x in (-.22, .22):
            add(cube((x, -.19, .7), (.38, .025, .82), (.42, .32, .22)))
    elif name == "shelf_B_large_decorated":
        add(cube((0, 0, .45), (1.1, .32, 1.05), (.36, .25, .16)))
        for z in (.35, .75):
            add(cube((0, -.17, z), (1.0, .02, .05), (.5, .37, .22)))
    elif name == "pictureframe_large_A":
        add(cube((0, 0, 0), (1.0, .05, .68), (.18, .13, .09)))
        add(cube((0, -.035, 0), (.86, .025, .54), (.55, .68, .74)))
    elif name == "cactus_medium_A":
        add(cyl((0, 0, .1), .1, .2, (.55, .24, .13)))
        add(cyl((0, 0, .3), .065, .42, (.12, .45, .18)))
        add(cyl((-.08, 0, .34), .04, .24, (.12, .45, .18), rot=(0, .9, 0)))
    elif name.startswith("box_"):
        c = (.46, .33, .19) if name.endswith("A") else (.5, .42, .27)
        add(cube((0, 0, .085), (.4, .4, .17), c))
    elif name == "dumpster":
        add(cube((0, 0, .4), (1.1, .58, .65), (.1, .35, .24)))
        add(cube((0, -.01, .76), (1.15, .62, .08), (.08, .13, .11)))
    else:
        add(cube((0, 0, .3), (.5, .5, .6), (.4, .4, .45)))
    return new


def load(name, loc=(0, 0, 0), scale=1.0, turn=0.0):
    before = set(bpy.data.objects)
    if name in FILES:
        bpy.ops.import_scene.gltf(filepath=FILES[name])
        new = [o for o in bpy.data.objects if o not in before]
    else:
        new = fallback_props(name)
    root = bpy.data.objects.new(name + "_root", None)
    bpy.context.collection.objects.link(root)
    for o in new:
        if o.parent is None:
            o.parent = root
    root.location, root.scale, root.rotation_euler.z = loc, (scale,) * 3, turn
    return root, new


def plane(loc, size, rgb, upright=False, yaw=0.0):
    bpy.ops.mesh.primitive_plane_add(size=1, location=loc,
                                     rotation=(math.pi / 2 if upright else 0, 0, yaw))
    o = bpy.context.object
    o.scale = (size[0], size[1], 1)
    o.data.materials.append(mat(rgb, rough=.9))


def location(name):
    outside = name in ("park", "street", "beach", "forest", "spaceport")
    plane((0, 8, 0), (40, 40), {"park": (.16, .42, .08), "street": (.09, .09, .11),
                                "beach": (.74, .66, .43), "forest": (.11, .26, .09),
                                "spaceport": (.12, .12, .14)}.get(name, (.32, .17, .08)))
    if not outside:
        # помещение: задняя + боковые стены и дверь, иначе фон читается как небо
        wall = {"room": (.62, .42, .26), "office": (.3, .45, .55)}.get(name, (.28, .3, .34))
        plane((0, 4.5, 5), (24, 10), wall, True)
        plane((-7, 5, 5), (18, 10), wall, True, math.pi / 2)
        plane((7, 5, 5), (18, 10), wall, True, math.pi / 2)
        plane((2.6, 4.4, 1.6), (2.4, 3.2), (.09, .09, .11), True)   # дверь на задней стене
    if name == "street":
        for i, n in enumerate("ABCDE"):
            load("building_" + n, ((i - 2) * 3.6, 9, 0), 1.8)
        load("car_taxi", (-2.2, 4, 0), 3, math.pi / 2)
        load("streetlight", (2.4, 2.5, 0), 3)
        load("firehydrant", (1.8, 1.2, 0), 3)
    elif name == "beach":
        for x, y in ((-3.4, 4.5), (-1.2, 6.0), (2.1, 5.1), (3.4, 7.0)):
            load("bush", (x, y, 0), 7.5)
        load("bench", (-1.8, 2.8, 0), 3.2, .3)
        load("streetlight", (2.9, 3.6, 0), 3.7)
        load("car_taxi", (0.2, 8.4, 0), 2.3, 0)
    elif name == "forest":
        for x, y in ((-4.0, 3.2), (-2.4, 6.3), (-.8, 8.8), (1.2, 10.4), (3.1, 6.9), (4.3, 11.5)):
            load("bush", (x, y, 0), 9)
        for x in (-2.8, .2, 2.5):
            load("streetlight", (x, 12.2, 0), 2.2)
    elif name == "spaceport":
        for x in (-3.6, -1.2, 1.2, 3.6):
            load("box_A", (x, 3.4, 0), 4.2)
            load("box_B", (x, 4.3, .75), 4.0)
        load("dumpster", (0, 8.2, 0), 3.1)
        load("streetlight", (-3.3, 2.4, 0), 4.4)
        load("streetlight", (3.3, 2.4, 0), 4.4)
    elif name == "park":
        for x, y in ((-2.6, 3), (2.8, 5), (-4, 9), (1, 10), (4.5, 11), (-1.5, 13)):
            load("bush", (x, y, 0), 9)
        load("bench", (1.8, 2.4, 0), 3.5)
        load("streetlight", (-2.8, 6, 0), 4)
    elif name in ("room", "office", "lab"):
        load("couch_pillows" if name == "room" else "table_medium_long", (0, 3, 0), 1.2)
        load("cabinet_medium_decorated", (-2.6, 3.6, 0), 1.2)
        load("shelf_B_large_decorated", (2.2, 4.2, 2.6), 1.2)
        load("pictureframe_large_A", (-.6, 4.4, 3.2), 1.3)
        load("cactus_medium_A", (2.7, 2.6, 0), 1.3)
        if name == "lab":
            for x in (-1.4, 0, 1.4):
                load("box_B", (x, 2.4, .78), 2.6)
            load("streetlight", (0, 1.8, 0), 2.0)
    else:  # склад и цех
        for x in (-2.8, -1.2, 1.2, 2.8):
            for i in range(2 if abs(x) < 2 else 3):
                load("box_A" if i % 2 else "box_B", (x, 3.2, i * .75), 4)
        load("dumpster", (0, 4, 0), 2.5)


def make_figure(name):
    """Процедурный герой, если GLTF-модели персонажа нет."""
    root = bpy.data.objects.new(name + "_root", None)
    bpy.context.collection.objects.link(root)
    if name == "Rogue":
        cloth, accent, hair, skin = (.06, .3, .32), (.12, .58, .52), (.13, .08, .06), (.78, .55, .4)
    else:
        cloth, accent, hair, skin = (.4, .2, .08), (.65, .38, .12), (.62, .42, .14), (.72, .5, .36)
    parts = {
        "torso": cube((0, 0, 1.03), (.42, .25, .52), cloth, name="torso"),
        "head": ball((0, -.01, 1.46), .16, skin, scale=(.96, .95, 1.06), name="head"),
        "arm_l": cyl((-.29, 0, 1.08), .075, .66, cloth, rot=(0, -.08, 0), name="arm_l"),
        "arm_r": cyl((.29, 0, 1.08), .075, .66, cloth, rot=(0, .08, 0), name="arm_r"),
        "leg_l": cyl((-.11, 0, .43), .095, .78, (cloth[0] * .55, cloth[1] * .55, cloth[2] * .55), name="leg_l"),
        "leg_r": cyl((.11, 0, .43), .095, .78, (cloth[0] * .55, cloth[1] * .55, cloth[2] * .55), name="leg_r"),
    }
    extras = [
        ball((0, .025, 1.55), .17, hair, scale=(1.0, .95, .8)),
        cube((0, -.13, 1.03), (.28, .025, .12), accent),
        ball((-.06, -.15, 1.49), .022, (.04, .04, .05)),
        ball((.06, -.15, 1.49), .022, (.04, .04, .05)),
        cube((0, -.15, 1.38), (.075, .035, .035), skin),
    ]
    for o in list(parts.values()) + extras:
        o.parent = root
    return root, {"root": root, **parts}, None


def character(name, scale=1.0, n=0, i=0):
    """Герой сцены. n — номер сцены, i — номер персонажа: ими варьируются
    аксессуары (плащ/шляпа), перекраска и выбор анимаций."""
    if name not in FILES:
        return make_figure(name) + (None,)
    before = set(bpy.data.actions)
    root, objs = load(name, scale=scale)
    weapons = ("Crossbow", "Knife", "Throwable", "Axe", "Shield", "Mug", "Wand",
               "Staff", "Spellbook", "Icosphere")
    for o in objs:
        if any(h in o.name for h in weapons):
            o.hide_render = True                     # оружие не показываем никогда
        elif "Cape" in o.name:
            o.hide_render = (n + i) % 2 == 1         # плащ — через сцену
        elif "Hat" in o.name:
            o.hide_render = (n + i) % 3 != 0         # шляпа — реже плаща
    rig = next(o for o in objs if o.type == "ARMATURE")
    rig.animation_data_create()
    for tr in list(rig.animation_data.nla_tracks):
        rig.animation_data.nla_tracks.remove(tr)
    actions = [a for a in bpy.data.actions if a not in before]
    amap = EXTRA_ACTION_MAP.get(name)
    if amap:
        for a in actions:
            dst = amap.get(a.name)
            if dst:
                a.name = dst
    return root, rig, actions, objs


def make_brows(rig, objs, emotion, s=1.0):
    """Брови поверх лица (по эмоции сцены): привязываются к кости head.

    Лица на KayKit нарисованы на текстуре и не анимируются — брови дают
    живую мимику: приподняты (испуг/удивление), внутренние концы вверх
    (грусть) или вниз (злость/решимость).
    """
    if isinstance(rig, dict) or not objs:
        return
    head = next((o for o in objs if o.type == "MESH" and "_Head" in o.name), None)
    if head is None or "head" not in rig.pose.bones:
        return
    bb = [head.matrix_world @ Vector(c) for c in head.bound_box]
    ys, zs = [v.y for v in bb], [v.z for v in bb]
    y, z0, h = min(ys), min(zs), max(zs) - min(zs)
    dz, mode = BROW_EMOTION.get(str(emotion or "").strip().lower(), (0.0, 0))
    z = z0 + .55 * h + dz * h
    tilt = .26 * mode
    for sgn in (-1, 1):
        b = cube((sgn * .14 * s, y + .01, z), (.22 * s, .06, .05 * s),
                 (.07, .05, .035), name="brow")
        b.parent = rig
        b.parent_type, b.parent_bone = "BONE", "head"
        # мировая матрица с наклоном внутреннего конца (по эмоции);
        # масштаб обязателен — matrix_world затирает o.scale от cube()
        ang = tilt * sgn
        m = Matrix.Diagonal((.22 * s, .06, .05 * s, 1.0))
        b.matrix_world = (Matrix.Translation((sgn * .14 * s, y + .01, z)) @
                          Matrix.Rotation(ang, 4, "Y") @ m)


# эмоция -> shape keys лица VRoid (Fcl_ALL_*) для hero
MOOD_KEYS = {
    "happy": (("Fcl_ALL_Joy", 1.0),),
    "sad": (("Fcl_ALL_Sorrow", 1.0),),
    "surprised": (("Fcl_ALL_Surprised", 1.0),),
    "angry": (("Fcl_ALL_Angry", 1.0),),
    "scared": (("Fcl_ALL_Surprised", .9),),
    "determined": (("Fcl_ALL_Angry", .7),),
}


def vroid_mood(objs, emotion):
    """Мимика VRoid-героини через shape keys лица (аналог make_brows у KayKit)."""
    preset = MOOD_KEYS.get(str(emotion or "").strip().lower(), ())
    for o in objs or []:
        if o.type != "MESH" or o.data.shape_keys is None:
            continue
        kb = o.data.shape_keys.key_blocks
        if not any(k.name.startswith("Fcl_ALL_") for k in kb):
            continue
        for k in kb:
            if k.name.startswith("Fcl_ALL_"):
                k.value = 0.0
        for name, val in preset:
            if name in kb:
                kb[name].value = val


def tint(objs, rgb):
    """Тонировка одежды: multiply-смесь перед Base Color у текстурных материалов."""
    if not objs or rgb == (1.0, 1.0, 1.0):
        return
    for o in objs:
        if o.type != "MESH":
            continue
        for m in o.data.materials:
            if m is None or not m.use_nodes or m.node_tree is None or m.get("cm_tint"):
                continue
            m["cm_tint"] = 1
            nt = m.node_tree
            bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if bsdf is None:
                continue
            base = bsdf.inputs.get("Base Color")
            link = next((l for l in nt.links if l.to_socket == base), None)
            if link is None:                          # без текстуры — не трогаем
                continue
            src = link.from_socket
            nt.links.remove(link)
            mix = nt.nodes.new("ShaderNodeMix")
            mix.data_type, mix.blend_type = "RGBA", "MULTIPLY"
            fac = next(s for s in mix.inputs if s.name == "Factor" and s.type == "VALUE")
            a = next(s for s in mix.inputs if s.name == "A" and s.type == "RGBA")
            b = next(s for s in mix.inputs if s.name == "B" and s.type == "RGBA")
            res = next(s for s in mix.outputs if s.name == "Result" and s.type == "RGBA")
            fac.default_value, b.default_value = .45, (*rgb, 1)
            nt.links.new(src, a)
            nt.links.new(res, base)


def play(rig, actions, name, t, once=False, speed=1.0):
    if not actions:
        return
    act = (next((a for a in actions if a.name == name), None) or
           next((a for a in actions if a.name.startswith(name)), None) or
           next((a for a in actions if a.name == "Idle" or a.name.lower().startswith("idle")), None) or
           actions[0])
    ad = rig.animation_data
    if ad.action != act:
        ad.action = act
        if getattr(ad, "action_suitable_slots", None):
            ad.action_slot = ad.action_suitable_slots[0]
    a, b = act.frame_range
    f = a + (min(t * 24 * speed, b - a) if once else (t * 24) % max(b - a, 1))
    bpy.context.scene.frame_set(int(f), subframe=f % 1)


def snap_pose(rig):
    """Снимок позы рига: кости + объектный transform (у hero он тоже анимирован)."""
    return (rig.location.copy(), rig.rotation_euler.copy(), rig.rotation_quaternion.copy(),
            rig.scale.copy(), {b.name: b.matrix_basis.copy() for b in rig.pose.bones})


def freeze_pose(rig, snap):
    """Статически применить снимок и снять action: иначе следующий scene.frame_set
    (play другого персонажа) переоценит этот риг на чужом кадре."""
    if rig.animation_data:
        rig.animation_data.action = None
    rig.location, rig.rotation_euler, rig.rotation_quaternion, rig.scale, pose = snap
    for bone in rig.pose.bones:
        bone.matrix_basis = pose[bone.name]


def proc_play(rig, act, t, once=False):
    """Анимация процедурного героя без готовых анимаций."""
    root = rig["root"]
    root.location.z = 0.0
    root.rotation_euler.x = root.rotation_euler.y = 0.0
    for k in ("torso", "head", "arm_l", "arm_r", "leg_l", "leg_r"):
        rig[k].rotation_euler = (0, 0, 0)

    def stand():
        root.location.z = math.sin(t * 2.4) * .012
        rig["arm_l"].rotation_euler.y = -.06
        rig["arm_r"].rotation_euler.y = .06

    if once:
        if act == "jump":
            if t > .95:
                stand()
                return
            p = t / .95
            root.location.z = 4 * .82 * p * (1 - p)
            rig["leg_l"].rotation_euler.x, rig["leg_r"].rotation_euler.x = .3 * p, -.3 * p
            rig["arm_l"].rotation_euler.y, rig["arm_r"].rotation_euler.y = -1.2 * p, 1.2 * p
        elif act == "punch":
            if t > .55:
                stand()
                return
            sw = math.sin(math.pi * t / .55)
            rig["arm_r"].rotation_euler.x = 1.55 * sw
            rig["torso"].rotation_euler.x = .16 * sw
        elif act == "pickup":
            if t > 1.0:
                stand()
                return
            b = math.sin(math.pi * t / 1.0)
            rig["torso"].rotation_euler.x = .5 * b
            rig["arm_r"].rotation_euler.x = 1.2 * b
            root.location.z = -.12 * b
        elif act == "throw":
            if t > .8:
                stand()
                return
            sw = math.sin(math.pi * t / .8)
            rig["arm_r"].rotation_euler.x = 1.8 * sw
            rig["torso"].rotation_euler.x = .22 * sw
        elif act == "scared":
            if t > 1.1:
                stand()
                return
            rig["arm_l"].rotation_euler.y, rig["arm_r"].rotation_euler.y = -1.35, 1.35
            root.location.z = .03 * abs(math.sin(t * 18))
        elif act == "fall":
            p = min(1.0, t / .9)
            root.rotation_euler.x = 1.22 * p
            root.location.z = .12 * p
            rig["arm_l"].rotation_euler.y, rig["arm_r"].rotation_euler.y = -1.3 * p, 1.3 * p
        else:
            stand()
        return

    if act == "walk":
        s = math.sin(t * 6.5)
        rig["leg_l"].rotation_euler.x, rig["leg_r"].rotation_euler.x = .55 * s, -.55 * s
        rig["arm_l"].rotation_euler.x, rig["arm_r"].rotation_euler.x = -.38 * s, .38 * s
        root.location.z = abs(s) * .025
    elif act == "run":
        s = math.sin(t * 9.0)
        rig["leg_l"].rotation_euler.x, rig["leg_r"].rotation_euler.x = .85 * s, -.85 * s
        rig["arm_l"].rotation_euler.x, rig["arm_r"].rotation_euler.x = -.72 * s, .72 * s
        root.location.z = abs(s) * .04
        rig["torso"].rotation_euler.x = .18
    elif act == "talk":
        rig["arm_r"].rotation_euler.y = 1.0 + .15 * math.sin(t * 3.1)
        rig["arm_r"].rotation_euler.x = .25 * math.sin(t * 4.2)
        rig["arm_l"].rotation_euler.y = -.8 - .1 * math.sin(t * 2.4)
        rig["head"].rotation_euler.z = .12 * math.sin(t * 2.1)
    elif act == "wave":
        rig["arm_r"].rotation_euler.y = 1.35 + .28 * math.sin(t * 11)
        rig["arm_l"].rotation_euler.y = -.15
        rig["head"].rotation_euler.z = .1 * math.sin(t * 2)
    elif act == "sit":
        root.location.z = -.42
        rig["leg_l"].rotation_euler.x = rig["leg_r"].rotation_euler.x = 1.2
        rig["arm_l"].rotation_euler.x = rig["arm_r"].rotation_euler.x = .45
    elif act == "scared":
        rig["arm_l"].rotation_euler.y, rig["arm_r"].rotation_euler.y = -1.35, 1.35
        root.location.z = .025 * abs(math.sin(t * 20))
        rig["torso"].rotation_euler.x = .08
    elif act == "lie":
        root.rotation_euler.x = 1.35
        root.location.z = .15
        rig["arm_l"].rotation_euler.y, rig["arm_r"].rotation_euler.y = -1.25, 1.25
    else:
        stand()


def sun(rot, power, rgb):
    light = bpy.data.lights.new("s", "SUN")
    light.energy, light.color = power, rgb
    if hasattr(light, "shadow_cascade_count"):
        light.shadow_cascade_count = 2        # 4→2: меньше памяти на тени (Intel UHD)
    o = bpy.data.objects.new("s", light)
    o.rotation_euler = rot
    bpy.context.collection.objects.link(o)


def title3d(text):
    """3D-заголовок из первой фразы: золотой объёмный текст над персонажами."""
    if not text:
        return None
    curve = bpy.data.curves.new("title", type="FONT")
    curve.body = "".join(ch for ch in text if ord(ch) < 0x2190 or ch in "«»—…").strip()  # без эмодзи
    curve.extrude = 0.06
    curve.bevel_depth = 0.012
    curve.align_x = "CENTER"
    curve.align_y = "CENTER"
    try:
        curve.font = bpy.data.fonts.load(r"C:\Windows\Fonts\arialbd.ttf")
    except Exception:
        pass                                # нет Arial — останется шрифт Blender
    obj = bpy.data.objects.new("title", curve)
    bpy.context.collection.objects.link(obj)
    obj.rotation_euler = (math.radians(78), 0, 0)   # чуть откинут назад, лицом к камере
    obj.location = (0, 1.5, 4.4)
    m = bpy.data.materials.new("t")
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (1, .78, .12, 1)
    b.inputs["Roughness"].default_value = .3
    if "Emission Color" in b.inputs:
        b.inputs["Emission Color"].default_value = (1, .7, .1, 1)
        b.inputs["Emission Strength"].default_value = .5
    obj.data.materials.append(m)
    bpy.context.view_layer.update()
    w = obj.dimensions.x                   # вписываем в кадр по ширине
    if w > 3.6:
        obj.scale = (3.6 / w,) * 3
    return obj


# --- диалог за столом: постоянные герои, лицом друг к другу ---
GENDERS = {}
for _s in data["scenes"]:
    if _s.get("gender"):
        GENDERS.setdefault(1 if str(_s.get("focus")) == "1" else 0, _s["gender"])
DIALOG = len(GENDERS) == 2
ARMS = ("arm", "wrist", "hand", "head", "chest")
CAMERAS = ("follow", "orbit", "dolly", "handheld", "static")
CAMERA_OVERRIDE = os.environ.get("CLIPMAKER_CAMERA", "").strip().lower()
DIALOG_MALE = (EXTRA_CHARS[0] if EXTRA_CHARS else
               ("Rogue_Hooded" if "Rogue_Hooded" in FILES else "Barbarian"))
SIT_CAPABLE = ("hero", "Rogue", "Mage", "Barbarian", "Knight", "Rogue_Hooded")


def pose_of(rig, actions, name, t):
    play(rig, actions, name, t)
    return {b.name: b.matrix_basis.copy() for b in rig.pose.bones}


def table_set(seat_z=(.47, .47)):
    wood, dark = (.3, .13, .04), (.05, .05, .06)
    cube((0, 0, .92), (1.15, 1.0, .1), wood)
    for x in (-.45, .45):
        for y in (-.38, .38):
            cube((x, y, .45), (.09, .09, .9), wood)
    for k, side in enumerate((-1, 1)):  # стулья (высота сиденья — под рост героя)
        top = seat_z[k]
        cube((side * 1.55, 0, top - .05), (.6, .6, .1), dark)
        cube((side * 1.85, 0, top + .48), (.1, .6, 1.0), dark)
    cyl((.3, -.15, 1.11), .11, .28, (.85, .85, .82))   # стакан кофе
    cyl((.3, -.15, 1.26), .12, .04, dark)              # крышка
    cube((-.28, -.1, .99), (.42, .55, .04), (.05, .15, .4))  # папка
    return cyl((-.2, -.38, 1.0), .022, .34, (.9, .05, .03), rot=(0, math.pi / 2, 0))  # ручка


def dialog_frame(sc, n, chars, cam, pen, t, k, models):
    last = n == len(data["scenes"]) - 1
    sp = 1 if str(sc.get("focus")) == "1" else 0
    react = last and k > .65
    snaps = []
    for i, (c, root, rig, actions, objs) in enumerate(chars):
        play(rig, actions, "Sit_Chair_Idle", t + i * .7)
        sit = snap_pose(rig)                     # сидение целиком: кости + объектный transform
        extra = None
        if react and i != sp:
            extra = pose_of(rig, actions, "Dodge_Backward", min((k - .65) * sc["duration"], .4))
        elif i == sp and not react:
            extra = pose_of(rig, actions, "Interact", t)
        # ноги сидят, руки и голова — из другой анимации
        arms = {b: m for b, m in extra.items() if any(a in b.lower() for a in ARMS)} if extra else {}
        snaps.append((sit, arms))
        side = -1 if i == 0 else 1
        if models[i] == "hero":
            # посадка Mixamo (Sitting): бёдра точно над сиденьем стула (стул на ±1.55)
            root.location = (side * 1.53, .07, 0)
        else:
            root.location = (side * 1.15, 0, 0)
        root.rotation_euler = (0, 0, -side * math.radians(70))
    for (c, root, rig, actions, objs), (sit, arms) in zip(chars, snaps):
        freeze_pose(rig, sit)                    # статическая поза сидения
        for name, m in arms.items():
            if name in rig.pose.bones:
                rig.pose.bones[name].matrix_basis = m
    fall = max(0.0, (k - .65) * sc["duration"]) if last else 0.0
    pen.location = (-.2, -.38 - min(fall, .4) * .7, max(.03, 1.0 - 1.2 * fall * fall))
    who = 1 - sp if react else sp
    side = -1 if who == 0 else 1
    mode = CAMERA_OVERRIDE or str(sc.get("camera") or "follow").lower()
    if n == 0:  # общий план в начале
        pos, aim = Vector((.6 * (k - .5), -13.5 + k, 3.2)), Vector((0, 0, 1.4))
    elif models[who] == "hero":
        # hero ниже и сидит ниже кресел KayKit: наезжаем ближе и целимся в её лицо
        bpy.context.view_layer.update()
        hb = chars[who][2].pose.bones.get("J_Bip_C_Head")
        aim = (chars[who][2].matrix_world @ hb.head + Vector((0, 0, .12))) if hb \
            else Vector((side * 1.53, 0, 1.2))
        near = 1.0 * k if (last or sc.get("shot") == "close") else .5 * k
        pos = Vector((side * -.15, -3.7 + near, 1.55))
    else:
        near = 1.6 * k if (last or sc.get("shot") == "close") else .4 * k
        pos = Vector((-side * .15, -6.6 + near, 2.35))
        aim = Vector((side * 1.15, 0, 1.55))
    if mode == "handheld" and n > 0:
        pos = pos + Vector((.06 * math.sin(t * 3.8 + n), 0, .04 * math.sin(t * 4.6 + n * .7)))
    cam.location = pos
    cam.rotation_euler = (aim - pos).to_track_quat("-Z", "Y").to_euler()
    return aim


def char_anchor(ch):
    """Точка на корпусе героя для камеры: грудь/спина рига или корень модели."""
    root, rig = ch[1], ch[2]
    if rig is not None and not isinstance(rig, dict):
        pb = next((rig.pose.bones[b] for b in (
            "J_Bip_C_Chest", "J_Bip_C_Spine", "chest", "spine", "mixamorig:Spine2",
            "mixamorig:Spine1", "mixamorigSpine2", "mixamorigSpine1") if b in rig.pose.bones), None)
        if pb is None:
            pb = next((b for b in rig.pose.bones if any(
                k in b.name.lower() for k in ("chest", "spine2", "spine1", "spine"))), None)
        if pb is not None:
            bpy.context.view_layer.update()
            w = rig.matrix_world @ ((pb.head + pb.tail) * .5)
            return Vector((w.x, w.y, max(.6, min(2.2, w.z))))
    return Vector((root.location.x, root.location.y, 1.42))


def camera_frame(sc, n, chars, sp, t, k, cam):
    """Поставить камеру по режиму сцены; вернуть режим и точку взгляда."""
    mode = CAMERA_OVERRIDE or str(sc.get("camera") or "follow").strip().lower()
    if mode not in CAMERAS:
        mode = "follow"
    anchors = [char_anchor(c) for c in chars] or [Vector((0, 0, 1.4))]
    speaker = anchors[min(sp, len(anchors) - 1)]
    center = sum(anchors, Vector((0, 0, 0))) / len(anchors)
    close = sc.get("shot") == "close"
    one = len(chars) <= 1
    sep = max(a.x for a in anchors) - min(a.x for a in anchors) if not one else 0.0
    # горизонтальная половина кадра на 1 м дистанции (портретный кадр уже, чем пейзажный)
    scene = bpy.context.scene
    aspect = scene.render.resolution_x / max(1, scene.render.resolution_y)
    half_tan = min(aspect, 1.0) * cam.data.sensor_width * .5 / cam.data.lens
    wide = Vector((2.2 * (k - .5) * (-1) ** n, -13 + 2 * k, 3.2))
    pos, aim = wide, Vector((0, 0, 1.5))
    if mode == "static":
        pass
    elif mode == "orbit":
        focus = center                   # облетаем группу целиком, иначе второй герой выпадает
        radius = 6.2 if close else 9.4
        if not one:                      # вписываем обоих с запасом по ширине
            radius = max(radius, min(15.0, (sep * .5 + (.35 if close else .65)) / half_tan))
        swing = (.42 if close else .5) * (1 if n % 2 == 0 else -1)
        ang = -.22 + swing * (k - .5) * 2
        pos = Vector((focus.x + math.sin(ang) * radius, focus.y - math.cos(ang) * radius,
                      (1.9 if close else 2.7) + .25 * math.sin(ang * 2 + .4)))
        aim = Vector((focus.x, focus.y, focus.z + .15 if close else 1.4))
    elif mode == "dolly":
        pos = wide + Vector((center.x * .5, 0, 0))
        aim = Vector((center.x * .35, 0, 1.45))
        if close:
            b = 0.0 if k <= .45 else min((k - .45) / .12, 1)
            b = b * b * (3 - 2 * b)
            near = Vector((speaker.x * .85, -8.6 + 3.3 * k, 1.95))
            goal = Vector((speaker.x, speaker.y, max(1.15, min(1.65, speaker.z))))
            pos, aim = pos.lerp(near, b), aim.lerp(goal, b)
    else:  # follow / handheld: плавно сопровождаем говорящего
        if one:
            dist = 5.9 if close else 10.4
            aim_x = pos_x = speaker.x
        else:                            # двоих вписываем в кадр и подъезжаем по мере сближения
            dist = (sep * .5 + (.35 if close else .8)) / half_tan
            dist = max(5.9 if close else 8.2, min(dist, 18.5))
            aim_x = pos_x = center.x
        sway = .38 * math.sin((n + 1) * .8 + 1.6 * k * math.pi)
        pos = Vector((pos_x + sway * (.65 if one else .45), -dist + .6 * k,
                      (1.85 if close else 2.65) + .12 * math.sin(2 * math.pi * k + n)))
        aim = Vector((aim_x, center.y, center.z + .12 if close else 1.45))
        if mode == "handheld":
            pos += Vector((.07 * math.sin(t * 3.9 + n) + .025 * math.sin(t * 8.3),
                           0, .05 * math.sin(t * 4.7 + n * .6)))
            aim += Vector((.03 * math.sin(t * 3.1 + n), 0, .025 * math.sin(t * 5.3 + n)))
    cam.location = pos
    cam.rotation_euler = (aim - pos).to_track_quat("-Z", "Y").to_euler()
    return mode, aim


TOTAL = len(data["scenes"])
for n, sc in enumerate(data["scenes"]):
    print("SCENE_START", n + 1, TOTAL, flush=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    s = bpy.context.scene
    s.render.fps = 24
    engine = os.environ.get("CLIPMAKER_BLENDER_ENGINE", "").strip().lower()
    if engine == "workbench":
        default_h = 960
        s.render.engine = "BLENDER_WORKBENCH"
        sh = s.display.shading
        sh.light, sh.color_type = "STUDIO", "MATERIAL"
        sh.show_shadows, sh.show_cavity = True, True
        try:
            s.display.render_aa = "8"
        except Exception:
            pass
    elif engine == "cycles":
        default_h = 480
        s.render.engine = "CYCLES"
        s.cycles.device = "CPU"
        s.cycles.samples = max(4, int(os.environ.get("CLIPMAKER_CYCLES_SAMPLES", "12") or 12))
        s.cycles.use_adaptive_sampling = True
        s.cycles.adaptive_threshold = .12
        try:
            s.cycles.use_denoising = True
        except Exception:
            pass
        try:
            s.render.image_settings.file_format = "PNG"
        except Exception:
            pass
    else:
        for candidate in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
            try:
                s.render.engine = candidate
                break
            except TypeError:
                pass
        legacy = s.render.engine == "BLENDER_EEVEE"
        default_h = 1280                    # 720×1280, как в showcase-ролике
        s.eevee.taa_render_samples = max(4, int(os.environ.get(
            "CLIPMAKER_EEVEE_SAMPLES", "8" if legacy else "8") or 8))
        if hasattr(s.eevee, "use_gtao"):
            s.eevee.use_gtao = True
            s.eevee.gtao_distance = .35
        if legacy:
            # мягче и объёмнее, как в showcase: лёгкий bloom и мягкие тени
            if hasattr(s.eevee, "use_bloom"):
                s.eevee.use_bloom = os.environ.get("CLIPMAKER_3D_SAFE") != "1"
                s.eevee.bloom_intensity = .03
                s.eevee.bloom_threshold = .95
            if hasattr(s.eevee, "use_soft_shadows"):
                s.eevee.use_soft_shadows = True
            for attr, value in (("shadow_cube_size", "512"), ("shadow_cascade_size", "1024"),
                                ("use_shadow_high_bitdepth", True)):
                if hasattr(s.eevee, attr):
                    try:
                        setattr(s.eevee, attr, value)
                    except Exception:
                        pass
            if os.environ.get("CLIPMAKER_SSR") == "1" and hasattr(s.eevee, "use_ssr"):
                s.eevee.use_ssr = True
                s.eevee.use_ssr_halfres = True
                s.eevee.ssr_quality = .5
        # Intel UHD: ужимаем GPU-пулы, иначе «Could not allocate shadow atlas» и падение
        if hasattr(s.eevee, "use_raytracing"):
            s.eevee.use_raytracing = False
        if hasattr(s.eevee, "shadow_pool_size"):
            s.eevee.shadow_pool_size = "128"
        if hasattr(s.eevee, "use_fast_gi"):
            s.eevee.use_fast_gi = False       # world probe (fast GI) падал на драйвере Intel
        if os.environ.get("CLIPMAKER_3D_SAFE") == "1":
            if hasattr(s.eevee, "use_shadows"):
                s.eevee.use_shadows = False
            if hasattr(s.eevee, "use_bloom"):
                s.eevee.use_bloom = False
            if hasattr(s.eevee, "shadow_pool_size"):
                s.eevee.shadow_pool_size = "16"
    look = os.environ.get("CLIPMAKER_LOOK", "").strip().lower()
    if look == "standard":
        s.view_settings.view_transform = "Standard"
    else:
        try:
            s.view_settings.view_transform = "Filmic"
            s.view_settings.look = "Medium High Contrast"
            s.view_settings.exposure = .1
        except Exception:
            s.view_settings.view_transform = "Standard"
    try:
        h = int(os.environ.get("CLIPMAKER_RENDER_HEIGHT", "") or default_h)
    except ValueError:
        h = default_h
    h = max(240, min(1920, h))
    s.render.resolution_x, s.render.resolution_y = (h * 9 // 16) // 2 * 2, h
    s.world = bpy.data.worlds.new("w")
    s.world.use_nodes = True
    bg = s.world.node_tree.nodes["Background"]
    outside = location(sc["location"])
    # на улице — голубое небо, в помещении — тёмный фон, чтобы стены читались как интерьер
    bg.inputs[0].default_value = {"beach": (.55, .74, .9, 1), "forest": (.2, .32, .22, 1),
                                  "spaceport": (.06, .07, .09, 1)}.get(
                                      sc["location"], (.32, .6, .9, 1) if outside else (.1, .11, .13, 1))
    bg.inputs[1].default_value = .65 if sc["location"] == "spaceport" else (.8 if outside else .5)
    sun((math.radians(50), 0, math.radians(30)), 2.6, (1, .93, .82))
    sun((math.radians(70), 0, math.radians(-60)), .8, (.7, .8, 1))
    models = cast_models(sc, n)
    if DIALOG:  # одни и те же герои во всех сценах
        fem = "hero" if "hero" in FILES else "Rogue"
        models = [fem if GENDERS[i] == "female" else DIALOG_MALE for i in (0, 1)]
        if models[0] == models[1]:
            alt = next((m for m in tuple(EXTRA_CHARS[1:]) + ("Knight", "Barbarian", "Rogue_Hooded")
                        if m in FILES and m != models[0]), None)
            if alt:
                models[1] = alt
    # за столом сидят только модели с клипом Sit_Chair_Idle; extra-герои стоят
    seated = (DIALOG and sc["location"] in ("office", "room") and len(sc["characters"]) > 1
              and all(m in SIT_CAPABLE for m in models))
    chars = [(c,) + character(models[i], MODEL_SCALE.get(models[i], 1.0), n, i)
             for i, c in enumerate(sc["characters"][:2])]
    for i, (c, root, rig, actions, objs) in enumerate(chars):
        make_brows(rig, objs, c.get("emotion"))       # мимика по эмоции сцены
        vroid_mood(objs, c.get("emotion"))            # мимика hero (shape keys VRoid)
        if DIALOG:
            for o in objs or []:
                if "Cape" in o.name or "Hat" in o.name:
                    o.hide_render = True
            if GENDERS[i] == "male":  # другой цвет одежды
                tint(objs, (.45, .5, 1.0))
        elif models[i] not in BASE_ANIM_MODELS:       # hero не перекрашиваем
            tint(objs, TINTS[(n + i) % len(TINTS)])   # перекраска одежды
    # hero (VRoid ~1.57 м) сидит ниже кресел KayKit — опускаем сиденье её стула
    pen = table_set(tuple(.425 if m == "hero" else .47 for m in models)) if seated else None
    if seated:  # старый большой стол за спинами не нужен
        for o in list(bpy.data.objects):
            if o.name.startswith("table_medium_long"):
                for child in o.children_recursive:
                    child.hide_render = True
    title = title3d(data.get("title")) if n == 0 else None
    t_scale = tuple(title.scale) if title else None   # масштаб после вписывания в кадр
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    s.collection.objects.link(cam)
    s.camera, cam.data.lens = cam, 55
    # мягкое размытие фона на крупных планах; CLIPMAKER_DOF=0/1 принудительно выключает/включает
    dof_env = os.environ.get("CLIPMAKER_DOF", "").strip().lower()
    dof = (sc.get("shot") == "close") if dof_env not in ("0", "1") else (dof_env == "1")
    if dof and os.environ.get("CLIPMAKER_3D_SAFE") != "1":
        cam.data.dof.use_dof = True
        cam.data.dof.aperture_fstop = 2.0 if sc.get("shot") == "close" else 4.0
        try:
            cam.data.dof.aperture_blades = 6
        except Exception:
            pass
    frames = max(1, round(sc["duration"] * FPS))
    print("SCENE_BEGIN", n + 1, TOTAL, frames, sc.get("location", ""), sc.get("shot", ""), flush=True)
    sp = 1 if str(sc.get("focus")) == "1" and len(chars) > 1 else 0
    for f in range(frames):
        t, k = f / FPS, f / frames
        if seated and all(c[2] is not None and not isinstance(c[2], dict) for c in chars):
            target = dialog_frame(sc, n, chars, cam, pen, t, k, models)
            if cam.data.dof.use_dof:
                cam.data.dof.focus_distance = max(.5, (target - cam.location).length)
            if title:
                e = min(t / .5, 1)
                title.scale = tuple(v * e * .8 for v in t_scale)
                title.location.z = 3.7
            s.render.filepath = os.path.join(out, "s%03d" % n, "%05d.png" % f)
            bpy.ops.render.render(write_still=True)
            print("FRAME_DONE", n + 1, TOTAL, f + 1, frames, flush=True)
            continue
        snaps = []
        for i, (c, root, rig, actions, objs) in enumerate(chars):
            act = c.get("action", "stand")
            side = (-1 if i == 0 else 1) if len(chars) > 1 else 0
            p = min(t / (sc["duration"] * .5), 1)
            x = side * .95
            moving = act in ("walk", "run") and p < 1
            if act in ("walk", "run"):
                x += (side or -1) * 3 * (1 - p)
            root.location.x, root.location.y = x, 0
            # модель смотрит в камеру (-Y); идущий поворачивается по ходу движения
            root.rotation_euler.z = MODEL_YAW.get(models[i], 0.0) - (side or -1) * (
                math.pi / 2 if moving else .45 if side else 0)
            delay = sc["duration"] * .35
            if isinstance(rig, dict):
                if act in ONCE:
                    if t < delay:
                        proc_play(rig, "stand", t + i * .4)
                    else:
                        proc_play(rig, act, t - delay, once=True)
                else:
                    proc_play(rig, act, t + i * .4)
            elif act in ONCE:
                if t < delay:
                    play(rig, actions, ANIM["stand"], t)
                else:
                    name = anim_name(act, n, i, models[i])
                    clip = next((x for x in actions if x.name.startswith(name)), None)
                    rest = max(sc["duration"] - delay, .1)
                    clip_len = max((clip.frame_range[1] - clip.frame_range[0]) / 24, .1) if clip else 0
                    # длинные клипы Mixamo (Jump, PickUp, Throw) чуть ускоряем, чтобы успели доиграть
                    speed = min(max(1.0, clip_len / rest), 1.6)
                    play(rig, actions, name, t - delay, True, speed)
            else:
                a = ANIM["stand"] if act in ("walk", "run") and not moving \
                    else anim_name(act, n, i, models[i])
                play(rig, actions, a, t + i * .4)
            if not isinstance(rig, dict):  # снимок сразу, до frame_set следующего героя
                snaps.append((rig, snap_pose(rig)))
        for rig, snap in snaps:              # каждый герой рендерится на своём кадре
            freeze_pose(rig, snap)
        mode, target = camera_frame(sc, n, chars, sp, t, k, cam)
        hero = chars[sp][0].get("action")
        since = t - sc["duration"] * .35
        if hero in ONCE and since > 0 and mode != "static":  # наезд на трюк
            z = min(since / .25, 1)
            gx, gy = chars[sp][1].location.x, 0.0
            rig_sp = chars[sp][2]
            if not isinstance(rig_sp, dict):
                anchor = char_anchor(chars[sp])
                gx, gy = anchor.x, anchor.y
            goal = Vector((gx, gy * .4, .7 if hero == "fall" else 1.6))
            target = target.lerp(goal, z)
            cam.location = cam.location.lerp(Vector((gx * 1.15, -6.5, 2.6)), z)
            cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
        if cam.data.dof.use_dof:
            cam.data.dof.focus_distance = max(.5, (target - cam.location).length)
        if title:                             # заголовок: выпрыгивает за 0.5 с и слегка покачивается
            p = min(t / .5, 1)
            e = p * p * (3 - 2 * p)           # smoothstep
            title.scale = tuple(v * e for v in t_scale)
            title.location.z = 4.4 + .08 * math.sin(t * 2.2)
        s.render.filepath = os.path.join(out, "s%03d" % n, "%05d.png" % f)
        bpy.ops.render.render(write_still=True)
        print("FRAME_DONE", n + 1, TOTAL, f + 1, frames, flush=True)
    print("SCENE_DONE", n + 1, TOTAL, flush=True)
