# Запуск только внутри Blender: blender -b --factory-startup -P scene3d.py -- scenario.json папка
import bpy, glob, json, math, os, sys
from mathutils import Vector

job, out = sys.argv[sys.argv.index("--") + 1:][:2]
data = json.load(open(job, encoding="utf-8"))
FPS = data.get("fps", 15)
ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
FILES = {os.path.splitext(os.path.basename(p))[0]: p
         for ext in ("gltf", "glb") for p in glob.glob(os.path.join(ASSETS, "**", "*." + ext), recursive=True)}
ANIM = {"walk": "Walking_A", "talk": "Interact", "wave": "Cheer", "stand": "Idle", "sit": "Sit_Chair_Idle",
        "run": "Running_A", "jump": "Jump_Full_Short", "fall": "Death_A", "punch": "Unarmed_Melee_Attack_Punch_A",
        "pickup": "PickUp", "throw": "Throw", "scared": "Dodge_Backward", "lie": "Lie_Idle"}
ONCE = ("jump", "fall", "punch", "pickup", "throw", "scared")  # играются один раз в середине сцены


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
    outside = name in ("park", "street")
    plane((0, 8, 0), (40, 40), {"park": (.16, .42, .08), "street": (.09, .09, .11)}.get(name, (.32, .17, .08)))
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
    elif name == "park":
        for x, y in ((-2.6, 3), (2.8, 5), (-4, 9), (1, 10), (4.5, 11), (-1.5, 13)):
            load("bush", (x, y, 0), 9)
        load("bench", (1.8, 2.4, 0), 3.5)
        load("streetlight", (-2.8, 6, 0), 4)
    elif name in ("room", "office"):
        load("couch_pillows" if name == "room" else "table_medium_long", (0, 3, 0), 1.2)
        load("cabinet_medium_decorated", (-2.6, 3.6, 0), 1.2)
        load("shelf_B_large_decorated", (2.2, 4.2, 2.6), 1.2)
        load("pictureframe_large_A", (-.6, 4.4, 3.2), 1.3)
        load("cactus_medium_A", (2.7, 2.6, 0), 1.3)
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


def character(name, scale=1.0):
    if name not in FILES:
        return make_figure(name)
    before = set(bpy.data.actions)
    root, objs = load(name, scale=scale)
    hide = ("Crossbow", "Knife", "Throwable", "Axe", "Shield", "Mug", "Wand", "Staff",
            "Spellbook", "Cape", "Hat", "Icosphere")
    for o in objs:
        if any(h in o.name for h in hide):
            o.hide_render = True
    rig = next(o for o in objs if o.type == "ARMATURE")
    rig.animation_data_create()
    for tr in list(rig.animation_data.nla_tracks):
        rig.animation_data.nla_tracks.remove(tr)
    actions = [a for a in bpy.data.actions if a not in before]
    return root, rig, actions


def play(rig, actions, name, t, once=False):
    act = next(a for a in actions if a.name.startswith(name))
    ad = rig.animation_data
    if ad.action != act:
        ad.action = act
        if getattr(ad, "action_suitable_slots", None):
            ad.action_slot = ad.action_suitable_slots[0]
    a, b = act.frame_range
    f = a + (min(t * 24, b - a) if once else (t * 24) % max(b - a, 1))
    bpy.context.scene.frame_set(int(f), subframe=f % 1)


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
    curve.body = text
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


for n, sc in enumerate(data["scenes"]):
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
        default_h = 960 if legacy else 1280
        s.eevee.taa_render_samples = max(4, int(os.environ.get(
            "CLIPMAKER_EEVEE_SAMPLES", "8" if legacy else "8") or 8))
        if hasattr(s.eevee, "use_gtao"):
            s.eevee.use_gtao = True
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
            if hasattr(s.eevee, "shadow_pool_size"):
                s.eevee.shadow_pool_size = "16"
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
    bg.inputs[0].default_value = (.32, .6, .9, 1) if outside else (.1, .11, .13, 1)
    bg.inputs[1].default_value = .8 if outside else .5
    sun((math.radians(50), 0, math.radians(30)), 2.6, (1, .93, .82))
    sun((math.radians(70), 0, math.radians(-60)), .8, (.7, .8, 1))
    chars = [(c,) + character(["Rogue", "Barbarian"][i]) for i, c in enumerate(sc["characters"][:2])]
    title = title3d(data.get("title")) if n == 0 else None
    t_scale = tuple(title.scale) if title else None   # масштаб после вписывания в кадр
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    s.collection.objects.link(cam)
    s.camera, cam.data.lens = cam, 55
    frames = max(1, round(sc["duration"] * FPS))
    sp = 1 if str(sc.get("focus")) == "1" and len(chars) > 1 else 0
    for f in range(frames):
        t, k = f / FPS, f / frames
        for i, (c, root, rig, actions) in enumerate(chars):
            act = c.get("action", "stand")
            side = (-1 if i == 0 else 1) if len(chars) > 1 else 0
            p = min(t / (sc["duration"] * .5), 1)
            x = side * .95
            moving = act in ("walk", "run") and p < 1
            if act in ("walk", "run"):
                x += (side or -1) * 3 * (1 - p)
            root.location.x, root.location.y = x, 0
            # модель смотрит в камеру (-Y); идущий поворачивается по ходу движения
            root.rotation_euler.z = -(side or -1) * (math.pi / 2 if moving else .45 if side else 0)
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
                    play(rig, actions, ANIM[act], t - delay, True)
            else:
                play(rig, actions, ANIM["stand" if act in ("walk", "run") and not moving else act], t + i * .4)
        # камера: wide едет с боку, close плавно наезжает на говорящего (без рывка)
        wide = Vector((2.2 * (k - .5) * (-1) ** n, -13 + 2 * k, 3.2))
        target = Vector((0, 0, 1.5))
        if sc.get("shot") == "close" and chars:
            b = 0.0 if k <= .45 else min((k - .45) / .12, 1)
            b = b * b * (3 - 2 * b)           # сглаживание (smoothstep)
            near = Vector((chars[sp][1].location.x * 1.3, -9.5 + 1.5 * k, 2.3))
            aim = Vector((chars[sp][1].location.x, 0, 1.45))
            cam.location = wide.lerp(near, b)
            target = target.lerp(aim, b)
        else:
            cam.location = wide
        hero = chars[sp][0].get("action")
        since = t - sc["duration"] * .35
        if hero in ONCE and since > 0:  # резкий наезд на трюк
            z = min(since / .25, 1)
            goal = Vector((chars[sp][1].location.x, 0, .7 if hero == "fall" else 1.6))
            target = target.lerp(goal, z)
            cam.location = cam.location.lerp(Vector((goal.x * 1.3, -6.5, 2.6)), z)
        cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
        if title:                             # заголовок: выпрыгивает за 0.5 с и слегка покачивается
            p = min(t / .5, 1)
            e = p * p * (3 - 2 * p)           # smoothstep
            title.scale = tuple(v * e for v in t_scale)
            title.location.z = 4.4 + .08 * math.sin(t * 2.2)
        s.render.filepath = os.path.join(out, "s%03d" % n, "%05d.png" % f)
        bpy.ops.render.render(write_still=True)
    print("SCENE_DONE", n + 1, len(data["scenes"]), flush=True)
