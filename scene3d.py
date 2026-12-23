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

def load(name, loc=(0, 0, 0), scale=1.0, turn=0.0):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=FILES[name])
    new = [o for o in bpy.data.objects if o not in before]
    root = bpy.data.objects.new(name + "_root", None)
    bpy.context.collection.objects.link(root)
    for o in new:
        if o.parent is None: o.parent = root
    root.location, root.scale, root.rotation_euler.z = loc, (scale,) * 3, turn
    return root, new

def plane(loc, size, rgb, upright=False):
    bpy.ops.mesh.primitive_plane_add(size=1, location=loc, rotation=(math.pi / 2 if upright else 0, 0, 0))
    o = bpy.context.object
    o.scale = (size[0], size[1], 1)
    m = bpy.data.materials.new("m")
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*rgb, 1)
    bsdf.inputs["Roughness"].default_value = .9
    o.data.materials.append(m)

def location(name):
    outside = name in ("park", "street")
    plane((0, 8, 0), (40, 40), {"park": (.16, .42, .08), "street": (.09, .09, .11)}.get(name, (.32, .17, .08)))
    if not outside:
        wall = {"room": (.62, .42, .26), "office": (.3, .45, .55)}.get(name, (.28, .3, .34))
        plane((0, 4.5, 5), (24, 10), wall, True)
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

def character(name, scale=1.0):
    before = set(bpy.data.actions)
    root, objs = load(name, scale=scale)
    hide = ("Crossbow", "Knife", "Throwable", "Axe", "Shield", "Mug", "Wand", "Staff",
            "Spellbook", "Cape", "Hat", "Icosphere")
    for o in objs:
        if any(h in o.name for h in hide): o.hide_render = True
    rig = next(o for o in objs if o.type == "ARMATURE")
    rig.animation_data_create()
    for tr in list(rig.animation_data.nla_tracks): rig.animation_data.nla_tracks.remove(tr)
    actions = [a for a in bpy.data.actions if a not in before]
    return root, rig, actions

def play(rig, actions, name, t, once=False):
    act = next(a for a in actions if a.name.startswith(name))
    ad = rig.animation_data
    if ad.action != act:
        ad.action = act
        if getattr(ad, "action_suitable_slots", None): ad.action_slot = ad.action_suitable_slots[0]
    a, b = act.frame_range
    f = a + (min(t * 24, b - a) if once else (t * 24) % max(b - a, 1))
    bpy.context.scene.frame_set(int(f), subframe=f % 1)

def sun(rot, power, rgb):
    light = bpy.data.lights.new("s", "SUN")
    light.energy, light.color = power, rgb
    o = bpy.data.objects.new("s", light)
    o.rotation_euler = rot
    bpy.context.collection.objects.link(o)

for n, sc in enumerate(data["scenes"]):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    s = bpy.context.scene
    s.render.fps = 24
    for engine in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        try:
            s.render.engine = engine
            break
        except TypeError:
            pass
    s.eevee.taa_render_samples = 16
    if hasattr(s.eevee, "use_gtao"): s.eevee.use_gtao = True
    s.view_settings.view_transform = "Standard"
    s.render.resolution_x, s.render.resolution_y = 720, 1280
    s.world = bpy.data.worlds.new("w")
    s.world.use_nodes = True
    bg = s.world.node_tree.nodes["Background"]
    bg.inputs[0].default_value = (.32, .6, .9, 1)
    bg.inputs[1].default_value = .8
    location(sc["location"])
    sun((math.radians(50), 0, math.radians(30)), 2.6, (1, .93, .82))
    sun((math.radians(70), 0, math.radians(-60)), .8, (.7, .8, 1))
    chars = [(c,) + character(["Rogue", "Barbarian"][i]) for i, c in enumerate(sc["characters"][:2])]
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
            if act in ("walk", "run"): x += (side or -1) * 3 * (1 - p)
            root.location.x = x
            # модель смотрит в камеру (-Y); идущий поворачивается по ходу движения
            root.rotation_euler.z = -(side or -1) * (math.pi / 2 if moving else .45 if side else 0)
            if act in ONCE:
                delay = sc["duration"] * .35
                if t < delay: play(rig, actions, ANIM["stand"], t)
                else: play(rig, actions, ANIM[act], t - delay, True)
            else:
                play(rig, actions, ANIM["stand" if act in ("walk", "run") and not moving else act], t + i * .4)
        if sc.get("shot") == "close" and k > .45:
            target = Vector((chars[sp][1].location.x, 0, 1.7))
            cam.location = (target.x * 1.5, -7 + k, 2.4)
        else:
            target = Vector((0, 0, 1.5))
            cam.location = (2.2 * (k - .5) * (-1) ** n, -13 + 2 * k, 3.2)
        cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
        s.render.filepath = os.path.join(out, "s%03d" % n, "%05d.png" % f)
        bpy.ops.render.render(write_still=True)
    print("SCENE_DONE", n + 1, len(data["scenes"]), flush=True)
