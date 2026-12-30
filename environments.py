# -*- coding: utf-8 -*-
"""Процедурные 3D-локации ClipMaker (Blender/bpy).

Каждая локация собирается с нуля: геометрия из примитивов плюс CC0-ассеты
Poly Haven из assets/env/polyhaven (HDRI, текстуры, glTF-модели). Если файлов
Poly Haven нет, материалы и модели заменяются процедурными заглушками.
Публичный API: build(location, assets) -> bool, OUTSIDE, LOCATIONS, font_path().
"""
import math
import os
import random

import bpy
from mathutils import Vector

OUTSIDE = {"park", "street", "beach", "forest", "spaceport"}
LOCATIONS = ("room", "office", "lab", "warehouse", "workshop",
             "park", "street", "beach", "forest", "spaceport")
_MATS = {}
_WARNED = set()

_FONT_CANDIDATES = (
    os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "arialbd.ttf"),
    os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "arial.ttf"),
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
)


def font_path():
    """Путь к жирному шрифту с кириллицей (или None — останется шрифт Blender)."""
    for path in _FONT_CANDIDATES:
        if os.path.exists(path):
            return path
    return None


def _warn(message):
    if message not in _WARNED:
        _WARNED.add(message)
        print("ENV_WARN", message, flush=True)


def _env_file(assets, *parts):
    return os.path.join(assets, "env", "polyhaven", *parts)


def _reset():
    _MATS.clear()


def _set(bsdf, names, value):
    for name in names:
        if name in bsdf.inputs:
            try:
                bsdf.inputs[name].default_value = value
                return True
            except Exception:
                pass
    return False


def _bsdf(material):
    return material.node_tree.nodes.get("Principled BSDF")


def _solid(key, rgb, rough=.6, metal=0.0, emission=None, strength=0.0, alpha=1.0):
    if key in _MATS:
        return _MATS[key]
    m = bpy.data.materials.new(key)
    m.use_nodes = True
    b = _bsdf(m)
    _set(b, ("Base Color",), (*rgb, 1.0))
    _set(b, ("Roughness",), rough)
    _set(b, ("Metallic",), metal)
    if emission is not None:
        _set(b, ("Emission Color", "Emission"), (*emission, 1.0))
        _set(b, ("Emission Strength",), strength)
    if alpha < 1.0:
        _set(b, ("Alpha",), alpha)
        for attr, val in (("blend_method", "BLEND"), ("shadow_method", "NONE")):
            if hasattr(m, attr):
                try:
                    setattr(m, attr, val)
                except Exception:
                    pass
    _MATS[key] = m
    return m


def _emit(key, rgb, strength=4.0):
    if key in _MATS:
        return _MATS[key]
    m = bpy.data.materials.new(key)
    m.use_nodes = True
    nt = m.node_tree
    for node in list(nt.nodes):
        nt.nodes.remove(node)
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = (*rgb, 1.0)
    em.inputs["Strength"].default_value = strength
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    _MATS[key] = m
    return m


def _image(assets, rel, non_color=False):
    path = _env_file(assets, rel)
    if not os.path.exists(path):
        _warn("нет файла Poly Haven: %s" % rel)
        return None
    name = os.path.basename(path)
    img = bpy.data.images.get(name)
    if img is None:
        img = bpy.data.images.load(path, check_existing=True)
        if img.name != name:
            img.name = name
    if non_color:
        img.colorspace_settings.name = "Non-Color"
    return img


def _tex(assets, key, asset, uv_scale=(1.0, 1.0), normal_strength=0.45,
         rough_mul=1.0, tint=None, metal=0.0):
    if key in _MATS:
        return _MATS[key]
    files = (f"{asset}_Diffuse_1k.jpg", f"{asset}_Rough_1k.jpg", f"{asset}_nor_gl_1k.jpg")
    if not all(os.path.exists(_env_file(assets, "textures", f)) for f in files):
        _warn("нет текстур %s — процедурная замена" % asset)
        base = tint or (0.45, 0.42, 0.38)
        c1 = tuple(max(0.0, c * 0.78) for c in base)
        c2 = tuple(min(1.0, c * 1.12) for c in base)
        rough = 0.78 if rough_mul >= 0.8 else 0.5
        return _noise_mat(key, c1, c2, scale=max(3.0, uv_scale[0] * 1.5),
                          rough=rough, metal=metal, bump=0.08)
    m = bpy.data.materials.new(key)
    m.use_nodes = True
    nt = m.node_tree
    b = _bsdf(m)
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (uv_scale[0], uv_scale[1], 1.0)
    nt.links.new(tc.outputs["UV"], mp.inputs["Vector"])

    def tex_node(filename, non_color, y):
        node = nt.nodes.new("ShaderNodeTexImage")
        node.image = _image(assets, os.path.join("textures", filename), non_color)
        node.location = (-450, y)
        nt.links.new(mp.outputs["Vector"], node.inputs["Vector"])
        return node

    diff = tex_node(f"{asset}_Diffuse_1k.jpg", False, 300)
    rough = tex_node(f"{asset}_Rough_1k.jpg", True, 60)
    nor = tex_node(f"{asset}_nor_gl_1k.jpg", True, -180)
    col = diff.outputs["Color"]
    if tint is not None:
        mix = nt.nodes.new("ShaderNodeMixRGB")
        mix.blend_type = "MULTIPLY"
        mix.inputs[0].default_value = 1.0
        mix.inputs[2].default_value = (*tint, 1.0)
        nt.links.new(col, mix.inputs[1])
        col = mix.outputs["Color"]
    nt.links.new(col, b.inputs["Base Color"])
    src = rough.outputs["Color"]
    if rough_mul != 1.0:
        mul = nt.nodes.new("ShaderNodeMath")
        mul.operation = "MULTIPLY"
        mul.inputs[1].default_value = rough_mul
        nt.links.new(src, mul.inputs[0])
        src = mul.outputs["Value"]
    # не даём поверхности стать зеркальной: на 8 сэмплах EEVEE блики шумят
    floor = nt.nodes.new("ShaderNodeMath")
    floor.operation = "MAXIMUM"
    floor.inputs[1].default_value = 0.45
    nt.links.new(src, floor.inputs[0])
    nt.links.new(floor.outputs["Value"], b.inputs["Roughness"])
    nm = nt.nodes.new("ShaderNodeNormalMap")
    nm.inputs["Strength"].default_value = normal_strength
    nt.links.new(nor.outputs["Color"], nm.inputs["Color"])
    nt.links.new(nm.outputs["Normal"], b.inputs["Normal"])
    _set(b, ("Metallic",), metal)
    _MATS[key] = m
    return m


def _noise_mat(key, c1, c2, scale=8.0, rough=.8, metal=0.0, bump=.15, detail=3.0):
    if key in _MATS:
        return _MATS[key]
    m = bpy.data.materials.new(key)
    m.use_nodes = True
    nt = m.node_tree
    b = _bsdf(m)
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (scale, scale, 1.0)
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 1.0
    noise.inputs["Detail"].default_value = detail
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.35
    ramp.color_ramp.elements[0].color = (*c1, 1.0)
    ramp.color_ramp.elements[1].position = 0.68
    ramp.color_ramp.elements[1].color = (*c2, 1.0)
    nt.links.new(tc.outputs["UV"], mp.inputs["Vector"])
    nt.links.new(mp.outputs["Vector"], noise.inputs["Vector"])
    nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], b.inputs["Base Color"])
    _set(b, ("Roughness",), rough)
    _set(b, ("Metallic",), metal)
    if bump > 0:
        bn = nt.nodes.new("ShaderNodeBump")
        bn.inputs["Strength"].default_value = bump
        bn.inputs["Distance"].default_value = 0.05
        nt.links.new(noise.outputs["Fac"], bn.inputs["Height"])
        nt.links.new(bn.outputs["Normal"], b.inputs["Normal"])
    _MATS[key] = m
    return m


def _wave_mat(key, c_dark, c_light, bands=24.0, rough=.55, metal=.4, bump=.35, axis="X"):
    if key in _MATS:
        return _MATS[key]
    m = bpy.data.materials.new(key)
    m.use_nodes = True
    nt = m.node_tree
    b = _bsdf(m)
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (bands, 1.0, 1.0) if axis == "X" else (1.0, bands, 1.0)
    wave = nt.nodes.new("ShaderNodeTexWave")
    wave.wave_type = "BANDS"
    wave.bands_direction = axis
    wave.inputs["Scale"].default_value = 1.0
    wave.inputs["Distortion"].default_value = 0.0
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.3
    ramp.color_ramp.elements[0].color = (*c_dark, 1.0)
    ramp.color_ramp.elements[1].position = 0.7
    ramp.color_ramp.elements[1].color = (*c_light, 1.0)
    nt.links.new(tc.outputs["UV"], mp.inputs["Vector"])
    nt.links.new(mp.outputs["Vector"], wave.inputs["Vector"])
    nt.links.new(wave.outputs["Fac"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], b.inputs["Base Color"])
    _set(b, ("Roughness",), rough)
    _set(b, ("Metallic",), metal)
    if bump > 0:
        bn = nt.nodes.new("ShaderNodeBump")
        bn.inputs["Strength"].default_value = bump
        bn.inputs["Distance"].default_value = 0.08
        nt.links.new(wave.outputs["Fac"], bn.inputs["Height"])
        nt.links.new(bn.outputs["Normal"], b.inputs["Normal"])
    _MATS[key] = m
    return m


def _gradient_emit(key, bottom, middle, top, strength=1.0, axis="Y"):
    if key in _MATS:
        return _MATS[key]
    m = bpy.data.materials.new(key)
    m.use_nodes = True
    nt = m.node_tree
    for node in list(nt.nodes):
        nt.nodes.remove(node)
    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.interpolation = "EASE"
    e0, e1 = ramp.color_ramp.elements[0], ramp.color_ramp.elements[1]
    e0.position = 0.0
    e0.color = (*bottom, 1.0)
    e1.position = 1.0
    e1.color = (*top, 1.0)
    mid = ramp.color_ramp.elements.new(0.55)
    mid.color = (*middle, 1.0)
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Strength"].default_value = strength
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(tc.outputs["Generated"], sep.inputs["Vector"])
    nt.links.new(sep.outputs[axis], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], em.inputs["Color"])
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    _MATS[key] = m
    return m


def _window_mat(key, rgb, strength=2.4, rough=.35):
    return _solid(key, rgb, rough=rough, metal=0.0, emission=rgb, strength=strength)


def _cube_mesh(name, dims):
    hx, hy, hz = dims[0] * 0.5, dims[1] * 0.5, dims[2] * 0.5
    verts = [(-hx, -hy, -hz), (hx, -hy, -hz), (hx, hy, -hz), (-hx, hy, -hz),
             (-hx, -hy, hz), (hx, -hy, hz), (hx, hy, hz), (-hx, hy, hz)]
    faces = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4),
             (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    # UV-развёртка по граням (0..1): нужна для текстур и процедурных шумов на коробках
    uv = mesh.uv_layers.new(name="UVMap")
    corners = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
    for poly in mesh.polygons:
        for k, li in enumerate(poly.loop_indices):
            uv.data[li].uv = corners[k % 4]
    return mesh


def _box(name, loc, dims, mat, rot=(0.0, 0.0, 0.0), bevel=0.0):
    mesh = _cube_mesh(name, dims)
    ob = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(ob)
    ob.location = loc
    ob.rotation_euler = rot
    if mat is not None:
        mesh.materials.append(mat)
    if bevel > 0:
        mod = ob.modifiers.new("bevel", "BEVEL")
        mod.width = bevel
        mod.segments = 2
        mod.limit_method = "ANGLE"
    return ob


def _plane(name, loc, size, mat, rot=(0.0, 0.0, 0.0)):
    bpy.ops.mesh.primitive_plane_add(size=1.0, location=loc, rotation=rot)
    ob = bpy.context.object
    ob.name = name
    ob.scale = (size[0], size[1], 1.0)
    if mat is not None:
        ob.data.materials.append(mat)
    return ob


def _smooth(ob):
    for p in ob.data.polygons:
        p.use_smooth = True
    return ob


def _cyl(name, loc, radius, depth, mat, rot=(0.0, 0.0, 0.0), verts=20, smooth=True):
    bpy.ops.mesh.primitive_cylinder_add(vertices=verts, radius=radius, depth=depth, location=loc)
    ob = bpy.context.object
    ob.name = name
    ob.rotation_euler = rot
    if mat is not None:
        ob.data.materials.append(mat)
    if smooth:
        _smooth(ob)
    return ob


def _cone(name, loc, r1, r2, depth, mat, rot=(0.0, 0.0, 0.0), verts=20, smooth=True):
    bpy.ops.mesh.primitive_cone_add(vertices=verts, radius1=r1, radius2=r2, depth=depth, location=loc)
    ob = bpy.context.object
    ob.name = name
    ob.rotation_euler = rot
    if mat is not None:
        ob.data.materials.append(mat)
    if smooth:
        _smooth(ob)
    return ob


def _sphere(name, loc, radius, mat, scale=(1.0, 1.0, 1.0), segments=16, rings=8, ico=False, rot=(0.0, 0.0, 0.0)):
    if ico:
        bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, radius=radius, location=loc)
    else:
        bpy.ops.mesh.primitive_uv_sphere_add(segments=segments, ring_count=rings, radius=radius, location=loc)
    ob = bpy.context.object
    ob.name = name
    ob.scale = scale
    ob.rotation_euler = rot
    if mat is not None:
        ob.data.materials.append(mat)
    _smooth(ob)
    return ob


def _prism(name, pts, thickness, loc, mat, rot=(0.0, 0.0, 0.0), bevel=0.0):
    z = thickness * 0.5
    n = len(pts)
    verts = [(x, y, -z) for x, y in pts] + [(x, y, z) for x, y in pts]
    faces = [tuple(reversed(range(n))), tuple(range(n, 2 * n))]
    for i in range(n):
        j = (i + 1) % n
        faces.append((i, j, n + j, n + i))
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    ob = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(ob)
    ob.location = loc
    ob.rotation_euler = rot
    if mat is not None:
        mesh.materials.append(mat)
    if bevel > 0:
        mod = ob.modifiers.new("bevel", "BEVEL")
        mod.width = bevel
        mod.segments = 2
        mod.limit_method = "ANGLE"
    return ob


def _root(name, loc=(0.0, 0.0, 0.0), rot_z=0.0, scale=1.0):
    root = bpy.data.objects.new(name, None)
    bpy.context.scene.collection.objects.link(root)
    root.location = loc
    root.rotation_euler = (0.0, 0.0, rot_z)
    root.scale = (scale, scale, scale)
    return root


def _attach(root, objs):
    for ob in objs:
        if ob is not None and ob.parent is None:
            ob.parent = root
    return root


def _model(assets, rel, at=(0.0, 0.0, 0.0), rot_z=0.0, scale=1.0,
           align="ground", center_xy=True, name=None):
    path = _env_file(assets, "models", rel)
    if not os.path.exists(path):
        _warn("нет модели Poly Haven: %s" % rel)
        return None, []
    before = set(bpy.data.objects)
    try:
        bpy.ops.import_scene.gltf(filepath=path)
    except Exception as exc:
        _warn("не удалось импортировать %s: %r" % (rel, exc))
        return None, []
    new = [o for o in bpy.data.objects if o not in before]
    anchor = bpy.data.objects.new(name or os.path.basename(rel), None)
    bpy.context.scene.collection.objects.link(anchor)
    for ob in new:
        if ob.parent is None:
            ob.parent = anchor
    anchor.rotation_euler = (0.0, 0.0, rot_z)
    anchor.scale = (scale, scale, scale)
    bpy.context.view_layer.update()
    pts = []
    for ob in new:
        if ob.type == "MESH":
            for c in ob.bound_box:
                pts.append(ob.matrix_world @ Vector(c))
    if pts:
        lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
        hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
        ax, ay, az = at
        if center_xy:
            ax -= (lo.x + hi.x) * 0.5
            ay -= (lo.y + hi.y) * 0.5
        if align == "ground":
            az -= lo.z
        elif align == "top":
            az -= hi.z
        elif align == "center":
            az -= (lo.z + hi.z) * 0.5
        anchor.location = (ax, ay, az)
    else:
        anchor.location = at
    bpy.context.view_layer.update()
    return anchor, new


def _look_at(ob, target):
    direction = Vector(target) - ob.location
    if direction.length > 1e-6:
        ob.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def _area(name, loc, target, energy, size, size_y=None, color=(1.0, 1.0, 1.0), shadow=True):
    data = bpy.data.lights.new(name, "AREA")
    data.energy = energy
    data.color = color
    if size_y is not None:
        data.shape = "RECTANGLE"
        data.size = size
        data.size_y = size_y
    else:
        data.shape = "SQUARE"
        data.size = size
    if not shadow and hasattr(data, "use_shadow"):
        data.use_shadow = False
    # мягче блики на глянцевом полу: при 8 сэмплах EEVEE яркие пятна шумят
    if hasattr(data, "specular_factor"):
        try:
            data.specular_factor = 0.35 if shadow else 0.2
        except Exception:
            pass
    ob = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(ob)
    ob.location = loc
    _look_at(ob, target)
    return ob


def _point(name, loc, energy, color=(1.0, 1.0, 1.0), radius=0.1, shadow=False):
    data = bpy.data.lights.new(name, "POINT")
    data.energy = energy
    data.color = color
    if hasattr(data, "shadow_soft_size"):
        data.shadow_soft_size = radius
    if not shadow and hasattr(data, "use_shadow"):
        data.use_shadow = False
    ob = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(ob)
    ob.location = loc
    return ob


def _sun(loc, target, energy, color=(1.0, 0.95, 0.85), angle=math.radians(3.0)):
    data = bpy.data.lights.new("sun_env", "SUN")
    data.energy = energy
    data.color = color
    if hasattr(data, "angle"):
        data.angle = angle
    ob = bpy.data.objects.new("sun_env", data)
    bpy.context.scene.collection.objects.link(ob)
    ob.location = loc
    _look_at(ob, target)
    return ob


def _world_gradient(top, horizon, strength=1.0):
    w = bpy.data.worlds.new("env_sky")
    w.use_nodes = True
    nt = w.node_tree
    for node in list(nt.nodes):
        nt.nodes.remove(node)
    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    bg = nt.nodes.new("ShaderNodeBackground")
    out = nt.nodes.new("ShaderNodeOutputWorld")
    ramp.color_ramp.interpolation = "EASE"
    e0, e1 = ramp.color_ramp.elements[0], ramp.color_ramp.elements[1]
    e0.position = 0.47
    e0.color = (*horizon, 1.0)
    e1.position = 0.78
    e1.color = (*top, 1.0)
    bg.inputs["Strength"].default_value = strength
    nt.links.new(tc.outputs["Generated"], sep.inputs["Vector"])
    nt.links.new(sep.outputs["Z"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bg.inputs["Color"])
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])
    bpy.context.scene.world = w
    return w


def _world_hdri(assets, rel="hdri/studio_small_08_1k.hdr", strength=0.45, rotation=0.0,
                camera_bg=None):
    """HDRI-окружение для света и отражений.

    camera_bg — цвет фона, который видит только камера (для интерьеров: тёмный
    «потолок сцены» вместо студийного HDRI в кадре); свет и отражения по-прежнему
    берутся из HDRI.
    """
    if not os.path.exists(_env_file(assets, rel)):
        _warn("нет HDRI %s — градиентное небо" % rel)
        if camera_bg is None:
            return _world_gradient((0.12, 0.14, 0.2), (0.16, 0.14, 0.13), max(0.5, strength * 1.3))
        return _world_gradient(camera_bg, camera_bg, 1.0)
    img = _image(assets, rel)
    if img is None:
        return _world_gradient((0.12, 0.14, 0.2), (0.16, 0.14, 0.13), max(0.5, strength * 1.3))
    w = bpy.data.worlds.new("env_hdri")
    w.use_nodes = True
    nt = w.node_tree
    for node in list(nt.nodes):
        nt.nodes.remove(node)
    env = nt.nodes.new("ShaderNodeTexEnvironment")
    env.image = img
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Rotation"].default_value = (0.0, 0.0, rotation)
    tc = nt.nodes.new("ShaderNodeTexCoord")
    bg = nt.nodes.new("ShaderNodeBackground")
    out = nt.nodes.new("ShaderNodeOutputWorld")
    bg.inputs["Strength"].default_value = strength
    nt.links.new(tc.outputs["Generated"], mp.inputs["Vector"])
    nt.links.new(mp.outputs["Vector"], env.inputs["Vector"])
    nt.links.new(env.outputs["Color"], bg.inputs["Color"])
    if camera_bg is None:
        nt.links.new(bg.outputs["Background"], out.inputs["Surface"])
    else:
        bg_cam = nt.nodes.new("ShaderNodeBackground")
        bg_cam.inputs["Color"].default_value = (*camera_bg, 1.0)
        bg_cam.inputs["Strength"].default_value = 1.0
        lp = nt.nodes.new("ShaderNodeLightPath")
        mix = nt.nodes.new("ShaderNodeMixShader")
        nt.links.new(lp.outputs["Is Camera Ray"], mix.inputs["Fac"])
        nt.links.new(bg.outputs["Background"], mix.inputs[1])
        nt.links.new(bg_cam.outputs["Background"], mix.inputs[2])
        nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])
    bpy.context.scene.world = w
    return w


def _window_grid(name, origin, u, v, cols, rows, win_w, win_h, step_x, step_y, mats, seed=0, weights=(0.45, 0.25, 0.3)):
    rng = random.Random(seed)
    verts, faces, indices = [], [], []
    u, v = Vector(u), Vector(v)
    origin = Vector(origin)
    for r in range(rows):
        for c in range(cols):
            center = origin + u * (c * step_x + win_w * 0.5) + v * (r * step_y + win_h * 0.5)
            bl = center - u * (win_w * 0.5) - v * (win_h * 0.5)
            br = center + u * (win_w * 0.5) - v * (win_h * 0.5)
            tr = center + u * (win_w * 0.5) + v * (win_h * 0.5)
            tl = center - u * (win_w * 0.5) + v * (win_h * 0.5)
            base = len(verts)
            verts.extend([tuple(bl), tuple(br), tuple(tr), tuple(tl)])
            faces.append((base, base + 1, base + 2, base + 3))
            pick = rng.random()
            if pick < weights[0]:
                idx = 0
            elif pick < weights[0] + weights[1]:
                idx = 1
            else:
                idx = 2
            indices.append(min(idx, len(mats) - 1))
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    ob = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(ob)
    for m in mats:
        mesh.materials.append(m)
    for poly, idx in zip(mesh.polygons, indices):
        poly.material_index = idx
    return ob


def _shell(assets, half_w, front, back, height, floor_mat, wall_back_mat, wall_side_mat,
           ceil_mat=None, trim_mat=None, ceil_front=0.0):
    void = _solid("env_void", (0.012, 0.013, 0.016), rough=.95)
    _plane("env_ground", (0.0, 0.0, -0.035), (120.0, 120.0), void)
    # пол заходит далеко вперёд (к камере), чтобы в нижней части кадра не было края сцены
    apron = 12.0
    floor_front = front - apron
    floor_depth = back - floor_front
    floor_mid = (floor_front + back) * 0.5
    depth = back - front
    mid_y = (front + back) * 0.5
    _box("floor_slab", (0.0, floor_mid, -0.05), (half_w * 2.0 + 0.24, floor_depth + 0.24, 0.1),
         _solid("env_slab", (0.035, 0.03, 0.028), rough=.8))
    _plane("floor", (0.0, floor_mid, 0.0), (half_w * 2.0, floor_depth), floor_mat)
    _plane("wall_back", (0.0, back, height * 0.5), (half_w * 2.0, height), wall_back_mat,
           rot=(math.pi * 0.5, 0.0, 0.0))
    _plane("wall_left", (-half_w, mid_y, height * 0.5), (depth, height), wall_side_mat,
           rot=(math.pi * 0.5, 0.0, math.pi * 0.5))
    _plane("wall_right", (half_w, mid_y, height * 0.5), (depth, height), wall_side_mat,
           rot=(math.pi * 0.5, 0.0, -math.pi * 0.5))
    if ceil_mat is not None:
        _plane("ceiling", (0.0, (ceil_front + back) * 0.5, height), (half_w * 2.0, back - ceil_front),
               ceil_mat, rot=(math.pi, 0.0, 0.0))
    if trim_mat is not None:
        _box("trim_back", (0.0, back - 0.025, 0.07), (half_w * 2.0, 0.05, 0.14), trim_mat, bevel=0.008)
        _box("trim_left", (-half_w + 0.025, mid_y, 0.07), (0.05, depth, 0.14), trim_mat, bevel=0.008)
        _box("trim_right", (half_w - 0.025, mid_y, 0.07), (0.05, depth, 0.14), trim_mat, bevel=0.008)
        _box("crown_back", (0.0, back - 0.035, height - 0.075), (half_w * 2.0, 0.07, 0.15), trim_mat, bevel=0.008)
        _box("crown_left", (-half_w + 0.035, mid_y, height - 0.075), (0.07, depth, 0.15), trim_mat, bevel=0.008)
        _box("crown_right", (half_w - 0.035, mid_y, height - 0.075), (0.07, depth, 0.15), trim_mat, bevel=0.008)


def _room(assets):
    _world_hdri(assets, strength=0.42, rotation=0.5, camera_bg=(0.010, 0.010, 0.013))
    floor = _tex(assets, "room_floor", "herringbone_parquet", uv_scale=(3.2, 4.2),
                 normal_strength=0.45, rough_mul=1.25, tint=(0.95, 0.82, 0.67))
    wall_back = _tex(assets, "room_wall_back", "beige_wall_001", uv_scale=(2.6, 1.35),
                     normal_strength=0.25, tint=(0.95, 0.87, 0.76))
    wall_side = _tex(assets, "room_wall_side", "beige_wall_001", uv_scale=(3.6, 1.35),
                     normal_strength=0.25, tint=(0.9, 0.82, 0.72))
    ceil = _solid("room_ceiling", (0.34, 0.31, 0.27), rough=.92)
    trim = _solid("room_trim", (0.055, 0.032, 0.02), rough=.38)
    _shell(assets, 3.1, -3.0, 6.2, 3.2, floor, wall_back, wall_side, ceil, trim, ceil_front=-0.4)

    rug = _solid("room_rug", (0.07, 0.018, 0.024), rough=.96)
    _box("rug", (0.0, 1.05, 0.008), (3.9, 2.9, 0.016), rug, bevel=0.012)

    _model(assets, "sofa_02/sofa_02_1k.gltf", (0.0, 4.95, 0.0), name="Sofa")
    _model(assets, "CoffeeTable_01/CoffeeTable_01_1k.gltf", (-0.2, 2.95, 0.0), name="CoffeeTable")
    _model(assets, "modern_arm_chair_01/modern_arm_chair_01_1k.gltf", (2.05, 3.35, 0.0),
           rot_z=math.radians(-52), name="ArmChair")
    _model(assets, "potted_plant_01/potted_plant_01_1k.gltf", (-2.35, 4.85, 0.0), name="PlantTall")
    _model(assets, "potted_plant_02/potted_plant_02_1k.gltf", (-2.5, 2.2, 0.0), name="PlantLow")
    _model(assets, "Shelf_01/Shelf_01_1k.gltf", (2.45, 5.62, 0.0), name="Shelf")
    _model(assets, "hanging_picture_frame_01/hanging_picture_frame_01_1k.gltf",
           (0.0, 6.16, 2.1), scale=1.35, align="center", name="Picture")
    _model(assets, "antique_ceramic_vase_01/antique_ceramic_vase_01_1k.gltf",
           (-0.42, 2.86, 0.53), name="Vase")
    _model(assets, "modern_ceiling_lamp_01/modern_ceiling_lamp_01_1k.gltf",
           (-0.2, 2.95, 2.5), align="center", name="Lamp")
    _cyl("lamp_cable", (-0.2, 2.95, 3.0), 0.008, 0.35,
         _solid("cable_dark", (0.02, 0.02, 0.02), rough=.5, metal=.5), verts=8)
    _sphere("lamp_bulb", (-0.2, 2.95, 2.28), 0.07, _emit("bulb_warm", (1.0, 0.58, 0.25), 9.0))

    for i, (dims, offs, rz) in enumerate([
            ((0.32, 0.24, 0.045), (0.0, 0.0, 0.0), 0.12),
            ((0.28, 0.21, 0.04), (-0.015, 0.01, 0.043), -0.1),
            ((0.25, 0.19, 0.035), (0.01, -0.005, 0.082), 0.05)]):
        _box(f"book_{i}", (0.22 + offs[0], 2.85 + offs[1], 0.545 + 0.022 + offs[2]), dims,
             _solid(f"book_mat_{i}", ((0.09, 0.17, 0.3), (0.42, 0.06, 0.055), (0.67, 0.5, 0.19))[i], rough=.62),
             rot=(0.0, 0.0, rz), bevel=0.004)
    _cyl("mug", (0.58, 2.78, 0.585), 0.042, 0.1,
         _solid("mug_ceramic", (0.82, 0.76, 0.68), rough=.32), verts=18)

    _box("window_frame", (-3.085, 2.1, 1.95), (0.04, 2.65, 1.85), trim, bevel=0.012)
    _plane("window_glass", (-3.06, 2.1, 1.95), (2.45, 1.65),
           _gradient_emit("room_window_sky", (0.04, 0.07, 0.14), (0.55, 0.32, 0.28), (0.18, 0.26, 0.46), 0.85, "Y"),
           rot=(math.pi * 0.5, 0.0, math.pi * 0.5))
    for y in (1.5, 2.1, 2.7):
        _box("window_mullion", (-3.03, y, 1.95), (0.05, 0.045, 1.65), trim)
    _box("window_sill", (-2.98, 2.1, 1.08), (0.2, 2.75, 0.07), trim, bevel=0.012)

    _area("key_warm", (-1.9, 0.1, 2.95), (0.0, 0.5, 1.3), 260.0, 2.2, color=(1.0, 0.76, 0.53))
    _area("fill_cool", (2.3, -1.4, 2.2), (0.0, 0.5, 1.3), 85.0, 2.4, color=(0.55, 0.72, 1.0), shadow=False)
    _area("rim_warm", (1.5, 4.3, 2.9), (0.0, 0.5, 1.45), 140.0, 1.0, size_y=0.7, color=(0.62, 0.78, 1.0))
    _area("window_side", (-2.95, 2.1, 1.95), (0.2, 1.0, 1.2), 60.0, 1.8, size_y=1.6, color=(0.55, 0.7, 1.0), shadow=False)
    _point("lamp_glow", (-0.2, 2.95, 2.18), 18.0, color=(1.0, 0.6, 0.3), radius=0.12)


def _office(assets):
    _world_hdri(assets, strength=0.38, rotation=1.2, camera_bg=(0.010, 0.011, 0.015))
    floor = _tex(assets, "office_floor", "herringbone_parquet", uv_scale=(3.4, 4.4),
                 normal_strength=0.4, rough_mul=1.2, tint=(0.62, 0.64, 0.68))
    wall_back = _tex(assets, "office_wall_back", "painted_plaster_wall", uv_scale=(2.8, 1.3),
                     normal_strength=0.3, rough_mul=0.9, tint=(0.62, 0.68, 0.78))
    wall_side = _tex(assets, "office_wall_side", "painted_plaster_wall", uv_scale=(3.8, 1.3),
                     normal_strength=0.3, rough_mul=0.9, tint=(0.56, 0.62, 0.72))
    ceil = _solid("office_ceiling", (0.2, 0.22, 0.26), rough=.9)
    trim = _solid("office_trim", (0.04, 0.035, 0.032), rough=.4)
    _shell(assets, 3.3, -3.0, 6.2, 3.2, floor, wall_back, wall_side, ceil, trim, ceil_front=-0.2)

    walnut = _solid("office_walnut", (0.17, 0.085, 0.04), rough=.38)
    walnut_dark = _solid("office_walnut_dark", (0.075, 0.04, 0.022), rough=.42)
    black_metal = _solid("office_metal", (0.025, 0.027, 0.03), rough=.32, metal=.75)
    _box("slat_wall", (0.0, 6.115, 1.95), (3.8, 0.05, 2.75),
         _solid("office_slat_back", (0.025, 0.022, 0.022), rough=.7))
    for i in range(27):
        _box(f"slat_{i}", (-1.79 + i * 0.137, 6.07, 1.98), (0.07, 0.055, 2.7), walnut, bevel=0.008)
    _box("credenza", (0.2, 5.96, 0.42), (2.6, 0.46, 0.84), walnut, bevel=0.015)
    for i in range(4):
        _box(f"credenza_drawer_{i}", (-0.72 + i * 0.61, 5.72, 0.44), (0.56, 0.035, 0.68),
             _solid("office_drawer", (0.2, 0.1, 0.048), rough=.4))
        _box(f"credenza_handle_{i}", (-0.72 + i * 0.61, 5.695, 0.62), (0.2, 0.025, 0.02), black_metal, bevel=0.005)

    _box("desk_top", (-0.25, 4.5, 0.76), (2.5, 0.9, 0.07), walnut, bevel=0.018)
    for x in (-1.35, 0.85):
        _box("desk_leg_side", (x, 4.5, 0.37), (0.07, 0.78, 0.74), black_metal, bevel=0.01)
    _box("desk_modesty", (-0.25, 4.92, 0.6), (2.35, 0.04, 0.42), walnut_dark)
    _model(assets, "modern_arm_chair_01/modern_arm_chair_01_1k.gltf", (-0.25, 5.35, 0.0),
           rot_z=math.pi, name="DeskChair")
    _box("monitor_stand", (-0.35, 4.78, 0.9), (0.24, 0.16, 0.2), black_metal, bevel=0.008)
    _box("monitor_back", (-0.35, 4.74, 1.22), (1.35, 0.055, 0.75), black_metal, bevel=0.02)
    _box("monitor_screen", (-0.35, 4.706, 1.22), (1.26, 0.012, 0.66),
         _gradient_emit("office_screen", (0.02, 0.1, 0.17), (0.05, 0.32, 0.44), (0.07, 0.6, 0.65), 2.2, "Y"))
    for i, (x, w, h, col) in enumerate([(-0.75, 0.34, 0.09, (0.25, 0.85, 0.95)),
                                        (-0.72, 0.22, 0.055, (0.95, 0.72, 0.3)),
                                        (-0.66, 0.3, 0.055, (0.75, 0.85, 0.95)),
                                        (-0.7, 0.18, 0.055, (0.5, 0.9, 0.7))]):
        _box(f"screen_line_{i}", (x, 4.697, 1.4 - i * 0.13), (w, 0.01, h), _emit(f"ui_{i}", col, 2.6))
    _box("keyboard", (-0.35, 4.27, 0.805), (0.62, 0.2, 0.025),
         _solid("office_keyboard", (0.05, 0.055, 0.065), rough=.45), bevel=0.006)
    _sphere("mouse", (0.16, 4.28, 0.82), 0.04, _solid("office_mouse", (0.05, 0.055, 0.06), rough=.35),
            scale=(0.8, 1.25, 0.5))
    _sphere("desk_lamp_base", (-1.25, 4.62, 0.81), 0.085, black_metal, scale=(1.0, 1.0, 0.25))
    _cyl("desk_lamp_arm", (-1.25, 4.62, 1.02), 0.018, 0.42, black_metal, verts=10)
    _cone("desk_lamp_shade", (-1.16, 4.58, 1.25), 0.16, 0.055, 0.15,
          _solid("office_shade", (0.07, 0.065, 0.06), rough=.35, metal=.6), rot=(0.0, math.radians(35), 0.0))
    _sphere("desk_lamp_bulb", (-1.11, 4.57, 1.2), 0.04, _emit("office_bulb", (1.0, 0.62, 0.28), 6.0))

    _box("window_frame", (-3.285, 3.4, 1.95), (0.05, 2.5, 2.0), black_metal, bevel=0.012)
    _plane("window_glass", (-3.25, 3.4, 1.95), (2.25, 1.75),
           _gradient_emit("office_window_sky", (0.03, 0.06, 0.14), (0.38, 0.25, 0.3), (0.12, 0.18, 0.36), 0.75, "Y"),
           rot=(math.pi * 0.5, 0.0, math.pi * 0.5))
    for y in (2.9, 3.4, 3.9):
        _box("window_mullion", (-3.23, y, 1.95), (0.055, 0.045, 1.8), black_metal)
    _box("window_sill", (-3.16, 3.4, 0.95), (0.26, 2.65, 0.075), walnut, bevel=0.012)

    _model(assets, "CoffeeTable_01/CoffeeTable_01_1k.gltf", (-1.85, 3.2, 0.0), scale=0.85, name="LoungeTable")
    _model(assets, "modern_arm_chair_01/modern_arm_chair_01_1k.gltf", (-2.25, 2.05, 0.0),
           rot_z=math.radians(-18), name="LoungeChair")
    _model(assets, "potted_plant_01/potted_plant_01_1k.gltf", (-2.75, 4.95, 0.0), name="PlantTall")
    _model(assets, "Shelf_01/Shelf_01_1k.gltf", (2.72, 5.62, 0.0), name="Shelf")
    _model(assets, "hanging_picture_frame_01/hanging_picture_frame_01_1k.gltf",
           (2.72, 6.16, 2.2), scale=1.15, align="center", name="Picture")
    _model(assets, "antique_ceramic_vase_01/antique_ceramic_vase_01_1k.gltf",
           (-0.35, 2.95, 0.86), scale=0.8, name="Vase")

    _area("office_key_cool", (-2.6, 2.2, 2.9), (0.0, 0.6, 1.3), 230.0, 2.0, color=(0.62, 0.78, 1.0))
    _area("office_front_warm", (1.8, -1.0, 2.7), (0.0, 0.5, 1.35), 140.0, 2.5, color=(1.0, 0.8, 0.65), shadow=False)
    _area("office_desk_rim", (0.4, 5.2, 2.95), (0.0, 0.4, 1.45), 165.0, 1.2, size_y=0.8, color=(1.0, 0.72, 0.45))
    _area("office_screen_glow", (-0.35, 4.45, 1.35), (-0.2, 0.0, 1.2), 35.0, 0.9, size_y=0.5, color=(0.35, 0.75, 1.0), shadow=False)
    _point("office_lamp_glow", (-1.1, 4.55, 1.18), 22.0, color=(1.0, 0.6, 0.3), radius=0.08)


def _lab(assets):
    _world_hdri(assets, strength=0.25, rotation=2.0, camera_bg=(0.008, 0.010, 0.015))
    floor = _solid("lab_floor", (0.022, 0.028, 0.035), rough=.16, metal=.35)
    wall_back = _tex(assets, "lab_wall_back", "painted_plaster_wall", uv_scale=(2.6, 1.25),
                     normal_strength=0.2, rough_mul=0.7, tint=(0.36, 0.42, 0.52))
    wall_side = _tex(assets, "lab_wall_side", "painted_plaster_wall", uv_scale=(3.4, 1.25),
                     normal_strength=0.2, rough_mul=0.7, tint=(0.28, 0.34, 0.44))
    ceil = _solid("lab_ceiling", (0.035, 0.043, 0.055), rough=.6, metal=.2)
    trim = _solid("lab_trim", (0.03, 0.04, 0.055), rough=.3, metal=.65)
    _shell(assets, 3.5, -3.0, 6.2, 3.3, floor, wall_back, wall_side, ceil, trim, ceil_front=-0.2)
    _plane("floor_epoxy", (0.0, 1.6, 0.006), (6.96, 9.2),
           _solid("lab_epoxy", (0.025, 0.04, 0.05), rough=.12, metal=.25))

    teal_emit = _emit("lab_teal", (0.15, 0.9, 0.95), 5.0)
    blue_emit = _emit("lab_blue", (0.15, 0.45, 1.0), 4.0)
    amber_emit = _emit("lab_amber", (1.0, 0.5, 0.16), 4.5)
    metal = _solid("lab_metal", (0.09, 0.105, 0.125), rough=.28, metal=.8)
    panel = _solid("lab_panel", (0.035, 0.045, 0.06), rough=.32, metal=.45)
    white = _solid("lab_white", (0.55, 0.6, 0.65), rough=.3, metal=.2)

    for side in (-1, 1):
        x = side * 2.85
        for i in range(3):
            _box(f"rack_{side}_{i}", (x, 5.7 + i * 0.12, 1.25), (0.72, 0.55, 2.5),
                 _solid(f"lab_rack_{i}", (0.03, 0.038, 0.05), rough=.35, metal=.55), bevel=0.015)
            for row in range(7):
                _box(f"rack_led_{side}_{i}_{row}", (side * (abs(x) - 0.21), 5.4 + i * 0.12, 0.45 + row * 0.28),
                     (0.28, 0.02, 0.055), teal_emit if (row + i) % 3 == 0 else blue_emit)

    _box("hologram_frame", (0.0, 6.14, 2.05), (4.2, 0.08, 2.3), panel, bevel=0.03)
    _plane("hologram", (0.0, 6.085, 2.05), (3.85, 1.95),
           _gradient_emit("lab_holo_grad", (0.01, 0.06, 0.1), (0.03, 0.28, 0.34), (0.05, 0.48, 0.52), 1.3, "Y"),
           rot=(math.pi * 0.5, 0.0, 0.0))
    for i in range(6):
        w = 0.5 + 0.38 * ((i * 7) % 4)
        _box(f"holo_line_{i}", (-1.0 + (i % 2) * 0.1, 6.07, 2.72 - i * 0.23), (w, 0.012, 0.045),
             teal_emit if i % 3 else amber_emit)
    for cx, cz, r in ((-1.35, 1.85, 0.38), (0.1, 2.1, 0.46), (1.35, 1.78, 0.32)):
        _cyl("holo_ring", (cx, 6.06, cz), r, 0.015, teal_emit, rot=(math.pi * 0.5, 0.0, 0.0), verts=32)
    _sphere("holo_core", (0.1, 6.03, 2.1), 0.27,
            _solid("lab_holo_core", (0.08, 0.32, 0.38), rough=.15, metal=.3,
                   emission=(0.1, 0.75, 0.85), strength=1.2), scale=(1.0, 0.5, 1.0))

    _box("lab_bench_top", (0.0, 4.95, 0.92), (3.0, 0.95, 0.07), white, bevel=0.02)
    _box("lab_bench_body", (0.0, 4.95, 0.46), (2.85, 0.82, 0.8), panel, bevel=0.012)
    for i in range(3):
        _box(f"lab_drawer_{i}", (-0.9 + i * 0.9, 4.52, 0.48), (0.8, 0.035, 0.62),
             _solid("lab_drawer", (0.08, 0.1, 0.12), rough=.35, metal=.5))
        _box(f"lab_drawer_handle_{i}", (-0.9 + i * 0.9, 4.495, 0.72), (0.3, 0.025, 0.025), metal, bevel=0.004)
    _box("lab_monitor_stand", (0.25, 5.12, 1.12), (0.16, 0.16, 0.32), metal, bevel=0.012)
    _box("lab_monitor", (0.25, 5.06, 1.48), (1.2, 0.06, 0.72), panel, bevel=0.018)
    _plane("lab_monitor_screen", (0.25, 5.02, 1.48), (1.1, 0.6),
           _gradient_emit("lab_screen_grad", (0.01, 0.08, 0.12), (0.03, 0.38, 0.42), (0.1, 0.72, 0.68), 2.0, "Y"),
           rot=(math.pi * 0.5, 0.0, 0.0))
    for i, (w, col) in enumerate([(0.55, teal_emit), (0.35, blue_emit), (0.62, amber_emit), (0.28, teal_emit)]):
        _box(f"lab_chart_{i}", (-0.05, 5.01, 1.66 - i * 0.12), (w, 0.01, 0.04), col)

    _sphere("lab_specimen_base", (-0.95, 4.95, 1.0), 0.13, metal, scale=(1.0, 1.0, 0.35))
    _cyl("lab_specimen_fluid", (-0.95, 4.95, 1.28), 0.1, 0.46, _emit("lab_fluid_a", (0.12, 0.85, 0.75), 2.6), verts=20)
    _cyl("lab_specimen_cap", (-0.95, 4.95, 1.55), 0.135, 0.06, metal, verts=20)
    _sphere("lab_globe_base", (0.95, 4.95, 1.0), 0.14, metal, scale=(1.0, 1.0, 0.35))
    _sphere("lab_globe", (0.95, 4.95, 1.25), 0.18,
            _solid("lab_globe_mat", (0.08, 0.22, 0.9), rough=.18, metal=.4, emission=(0.1, 0.25, 0.8), strength=.6))
    _sphere("lab_globe_ring", (0.95, 4.95, 1.25), 0.21, _emit("lab_globe_ring", (0.35, 0.75, 1.0), 2.2), scale=(1.0, 1.0, 0.12))

    for side in (-1, 1):
        x = side * 2.55
        y = 4.25
        _cyl(f"tank_base_{side}", (x, y, 0.1), 0.34, 0.2, metal, verts=24)
        _cyl(f"tank_glass_{side}", (x, y, 1.3), 0.27, 2.2,
             _solid(f"lab_tank_glass_{side}", (0.08, 0.25, 0.32), rough=.05, metal=.1,
                    emission=(0.05, 0.42, 0.5), strength=.8, alpha=0.45), verts=24)
        _cyl(f"tank_liquid_{side}", (x, y, 1.05), 0.2, 1.5,
             _emit(f"lab_liquid_{side}", (0.1, 0.7, 0.85) if side < 0 else (0.9, 0.35, 0.55), 1.8), verts=20)
        _cyl(f"tank_cap_{side}", (x, y, 2.43), 0.33, 0.14, metal, verts=24)
        for j in range(3):
            _cyl(f"tank_band_{side}_{j}", (x, y, 0.55 + j * 0.55), 0.285, 0.045, metal, verts=24)

    _model(assets, "Shelf_01/Shelf_01_1k.gltf", (2.98, 2.95, 0.0), rot_z=math.radians(-90), scale=0.9, name="LabShelf")
    _model(assets, "potted_plant_02/potted_plant_02_1k.gltf", (-2.9, 2.2, 0.0), name="LabPlant")

    for x in (-1.75, 1.75):
        _box("ceil_strip_housing", (x, 2.2, 3.24), (0.16, 5.2, 0.06), panel)
        _box("ceil_strip", (x, 2.2, 3.2), (0.07, 4.9, 0.025), _emit("lab_strip", (0.6, 0.9, 1.0), 5.0))
    _box("floor_guide_l", (-1.65, 2.0, 0.014), (0.025, 7.5, 0.01), teal_emit)
    _box("floor_guide_r", (1.65, 2.0, 0.014), (0.025, 7.5, 0.01), teal_emit)

    _area("lab_top", (0.0, 1.0, 3.12), (0.0, 0.6, 1.2), 260.0, 2.2, size_y=3.6, color=(0.72, 0.88, 1.0))
    _area("lab_front_fill", (0.0, -1.8, 2.4), (0.0, 0.3, 1.3), 80.0, 2.6, color=(0.6, 0.78, 1.0), shadow=False)
    _area("lab_holo_fill", (0.0, 4.8, 2.5), (0.0, 0.2, 1.5), 150.0, 1.8, size_y=1.0, color=(0.25, 0.75, 0.9))
    _area("lab_amber_rim", (-2.4, 3.8, 2.9), (0.0, 0.5, 1.5), 130.0, 1.0, color=(1.0, 0.55, 0.25), shadow=False)
    _area("lab_monitor_glow", (0.25, 4.85, 1.45), (0.0, 0.2, 1.3), 28.0, 0.8, size_y=0.5, color=(0.35, 0.8, 1.0), shadow=False)


def _crate(name, x, y, z, size, wood, band=None, rot_z=0.0):
    root = _root(name, (x, y, z), rot_z)
    w, d, h = size
    frame = _solid("crate_frame", (0.12, 0.075, 0.04), rough=.72)
    parts = [_box(name + "_body", (0.0, 0.0, h * 0.5), (w, d, h), wood, bevel=0.018)]
    for sx in (-1, 1):
        for sy in (-1, 1):
            parts.append(_box(name + "_post", (sx * (w * 0.5 - 0.04), sy * (d * 0.5 - 0.04), h * 0.5),
                              (0.075, 0.075, h + 0.015), frame, bevel=0.008))
    for zz in (0.06, h - 0.06):
        parts.append(_box(name + "_band_h", (0.0, 0.0, zz), (w + 0.025, d + 0.025, 0.055), frame))
    if band is not None:
        parts.append(_box(name + "_stripe", (0.0, -d * 0.5 - 0.005, h * 0.7), (w * 0.7, 0.015, 0.1), band))
    _attach(root, parts)
    return root


def _pallet(name, loc, wood):
    root = _root(name, loc)
    parts = []
    for i in range(5):
        parts.append(_box(name + "_top", (0.0, -0.5 + i * 0.25, 0.12), (1.2, 0.16, 0.035), wood, bevel=0.005))
    for i in range(3):
        parts.append(_box(name + "_block", (-0.45 + i * 0.45, 0.0, 0.055), (0.12, 1.08, 0.11), wood))
    _attach(root, parts)
    return root


def _warehouse(assets):
    _world_gradient((0.03, 0.04, 0.07), (0.16, 0.13, 0.14), 0.75)
    floor = _tex(assets, "warehouse_floor", "asphalt_02", uv_scale=(5.0, 5.0),
                 normal_strength=0.35, rough_mul=1.05, tint=(0.44, 0.45, 0.48))
    rib_back = _wave_mat("warehouse_ribs_back", (0.05, 0.06, 0.075), (0.11, 0.13, 0.155), 22.0,
                         rough=.45, metal=.55, bump=.5)
    rib_side = _wave_mat("warehouse_ribs_side", (0.045, 0.055, 0.07), (0.095, 0.115, 0.14), 30.0,
                         rough=.45, metal=.55, bump=.5)
    _shell(assets, 4.1, -3.4, 7.0, 4.0, floor, rib_back, rib_side, None, None)
    ceiling = _solid("warehouse_ceiling", (0.035, 0.04, 0.05), rough=.7, metal=.3)
    _plane("ceiling", (0.0, 2.0, 4.0), (8.4, 10.4), ceiling, rot=(math.pi, 0.0, 0.0))
    steel = _solid("warehouse_steel", (0.06, 0.07, 0.085), rough=.36, metal=.75)
    steel_dark = _solid("warehouse_steel_dark", (0.025, 0.03, 0.036), rough=.4, metal=.6)
    wood = _solid("warehouse_wood", (0.29, 0.17, 0.075), rough=.72)
    for i, y in enumerate((0.8, 2.6, 4.4, 6.2)):
        _box(f"truss_{i}", (0.0, y, 3.78), (8.1, 0.1, 0.22), steel)
        _box(f"truss_low_{i}", (0.0, y, 3.55), (8.1, 0.08, 0.08), steel)
        for j, x in enumerate((-3.4, -1.7, 0.0, 1.7, 3.4)):
            _box(f"truss_brace_{i}_{j}", (x, y, 3.66), (0.07, 0.08, 0.26), steel)
    for x in (-3.0, 0.0, 3.0):
        _box("column", (x, 6.86, 2.0), (0.24, 0.24, 4.0), steel_dark, bevel=0.02)

    _box("window_frame", (0.0, 6.88, 2.75), (4.6, 0.12, 1.6), steel_dark, bevel=0.025)
    _plane("window_dusk", (0.0, 6.8, 2.75), (4.25, 1.3),
           _gradient_emit("warehouse_window", (0.14, 0.13, 0.2), (0.85, 0.36, 0.2), (0.2, 0.32, 0.52), 1.15, "Y"),
           rot=(math.pi * 0.5, 0.0, 0.0))
    for x in (-1.42, -0.47, 0.47, 1.42):
        _box("window_bar", (x, 6.73, 2.75), (0.045, 0.045, 1.32), steel_dark)
    for z in (2.2, 2.75, 3.3):
        _box("window_bar_h", (0.0, 6.72, z), (4.25, 0.045, 0.04), steel_dark)

    for i, x in enumerate((-2.7, -0.2, 2.5)):
        y = 2.7 + (i % 2) * 1.6
        _box(f"pendant_shade_{i}", (x, y, 3.05), (0.56, 0.56, 0.2), steel_dark, bevel=0.03)
        _cyl(f"pendant_rod_{i}", (x, y, 3.55), 0.018, 0.85, steel_dark, verts=8)
        _cyl(f"pendant_bulb_{i}", (x, y, 2.93), 0.1, 0.05, _emit("wh_lamp", (1.0, 0.62, 0.3), 8.0), verts=16)

    _pallet("pallet_a", (-2.9, 5.2, 0.0), wood)
    _crate("crate_a", -2.9, 5.2, 0.14, (1.05, 0.95, 0.95), wood,
           _solid("crate_band_w", (0.75, 0.55, 0.22), rough=.6))
    _pallet("pallet_b", (-2.9, 5.2, 1.12), wood)
    _crate("crate_b", -2.75, 5.2, 1.26, (0.8, 0.75, 0.7),
           _solid("warehouse_wood2", (0.34, 0.21, 0.1), rough=.75), rot_z=0.08)
    _pallet("pallet_c", (2.8, 5.25, 0.0), wood)
    _crate("crate_c", 2.85, 5.25, 0.14, (1.1, 0.95, 1.0),
           _solid("warehouse_wood3", (0.26, 0.155, 0.07), rough=.7))
    _crate("crate_d", 2.45, 5.2, 1.17, (0.65, 0.65, 0.55), wood,
           _solid("crate_band_teal", (0.12, 0.38, 0.42), rough=.45), rot_z=-0.14)

    _box("shelf_post_a", (-3.85, 3.4, 1.35), (0.09, 0.09, 2.7), steel, bevel=0.01)
    _box("shelf_post_b", (-2.45, 3.4, 1.35), (0.09, 0.09, 2.7), steel, bevel=0.01)
    for k, z in enumerate((0.25, 0.95, 1.65, 2.35)):
        _box(f"metal_shelf_{k}", (-3.15, 3.4, z), (1.55, 0.6, 0.055), steel, bevel=0.008)
        for j in range(2 if k < 3 else 1):
            _box(f"shelf_box_{k}_{j}", (-3.55 + j * 0.72, 3.4, z + 0.2), (0.48, 0.44, 0.34),
                 _solid(f"shelf_card_{k}_{j}", ((0.42, 0.31, 0.18), (0.24, 0.3, 0.34), (0.5, 0.42, 0.3))[(k + j) % 3],
                        rough=.8), bevel=0.008)

    _pallet("pallet_front", (2.75, 3.1, 0.0), wood)
    _crate("crate_front", 2.75, 3.1, 0.14, (0.9, 0.8, 0.7), wood, rot_z=-0.1)
    _box("hazard_l_1", (-2.9, 2.0, 0.014), (1.5, 0.08, 0.012),
         _solid("hazard_yellow", (0.75, 0.5, 0.05), rough=.6))
    _box("hazard_l_2", (2.9, 2.0, 0.014), (1.5, 0.08, 0.012),
         _solid("hazard_yellow", (0.75, 0.5, 0.05), rough=.6))

    _area("wh_win", (0.0, 5.8, 2.9), (0.0, 0.5, 1.3), 380.0, 2.2, size_y=1.2, color=(1.0, 0.6, 0.36))
    _area("wh_key_warm", (-2.0, 0.6, 3.5), (0.0, 0.5, 1.3), 480.0, 2.0, color=(1.0, 0.76, 0.52))
    _area("wh_fill_cool", (2.8, -1.2, 2.6), (0.0, 0.4, 1.3), 150.0, 2.8, color=(0.6, 0.72, 1.0), shadow=False)
    _area("wh_rim_cool", (2.4, 4.2, 3.4), (0.0, 0.5, 1.5), 210.0, 1.2, color=(0.58, 0.76, 1.0))
    _point("wh_lamp_glow", (-0.2, 2.7, 2.86), 40.0, color=(1.0, 0.64, 0.34), radius=0.2)


def _workshop(assets):
    _world_hdri(assets, strength=0.3, rotation=1.5, camera_bg=(0.011, 0.009, 0.008))
    floor = _tex(assets, "workshop_floor", "asphalt_02", uv_scale=(4.5, 4.5),
                 normal_strength=0.35, rough_mul=0.9, tint=(0.42, 0.4, 0.38))
    wall_back = _tex(assets, "workshop_wall_back", "painted_plaster_wall", uv_scale=(2.8, 1.35),
                     normal_strength=0.35, rough_mul=0.95, tint=(0.4, 0.34, 0.29))
    wall_side = _tex(assets, "workshop_wall_side", "painted_plaster_wall", uv_scale=(3.6, 1.35),
                     normal_strength=0.35, rough_mul=0.95, tint=(0.34, 0.3, 0.26))
    ceil = _solid("workshop_ceiling", (0.055, 0.045, 0.038), rough=.85)
    trim = _solid("workshop_trim", (0.06, 0.036, 0.02), rough=.5)
    _shell(assets, 3.6, -3.0, 6.2, 3.2, floor, wall_back, wall_side, ceil, trim, ceil_front=-0.3)
    wood = _solid("workshop_wood", (0.33, 0.18, 0.08), rough=.6)
    wood_dark = _solid("workshop_wood_dark", (0.15, 0.08, 0.04), rough=.65)
    steel = _solid("workshop_steel", (0.07, 0.075, 0.085), rough=.36, metal=.75)
    steel_dark = _solid("workshop_steel_dark", (0.025, 0.027, 0.032), rough=.42, metal=.6)
    red = _solid("workshop_red", (0.42, 0.04, 0.03), rough=.35, metal=.35)
    for i in range(4):
        _box(f"beam_{i}", (0.0, -1.2 + i * 2.1, 3.08), (7.05, 0.13, 0.18), wood_dark, bevel=0.012)

    _box("pegboard", (0.25, 6.13, 1.95), (3.4, 0.055, 1.45),
         _solid("workshop_pegboard", (0.3, 0.2, 0.12), rough=.82))
    for name, loc, dims in (("pegboard_frame_l", (-1.49, 6.1, 1.95), (0.07, 0.09, 1.55)),
                            ("pegboard_frame_r", (1.99, 6.1, 1.95), (0.07, 0.09, 1.55)),
                            ("pegboard_frame_t", (0.25, 6.1, 2.71), (3.55, 0.09, 0.07)),
                            ("pegboard_frame_b", (0.25, 6.1, 1.19), (3.55, 0.09, 0.07))):
        _box(name, loc, dims, wood_dark)
    for i, x in enumerate((-1.1, -0.65, -0.15, 0.45, 0.95, 1.45)):
        z = 2.25 - (i % 2) * 0.12
        _box(f"tool_handle_{i}", (x, 6.07, z), (0.06, 0.05, 0.45 + (i % 3) * 0.16),
             _solid("tool_grip", (0.11, 0.07, 0.045) if i % 2 else (0.08, 0.09, 0.1), rough=.55), bevel=0.012)
        _box(f"tool_head_{i}", (x, 6.045, z + 0.23), (0.2 + (i % 2) * 0.06, 0.06, 0.09),
             _solid("tool_metal", (0.35, 0.37, 0.4), rough=.3, metal=.85), bevel=0.015)
    _cyl("saw_blade", (0.2, 6.055, 1.75), 0.22, 0.02,
         _solid("saw_steel", (0.55, 0.57, 0.6), rough=.25, metal=.9), rot=(math.pi * 0.5, 0.0, 0.0), verts=28)
    _cyl("saw_hub", (0.2, 6.035, 1.75), 0.055, 0.035, red, rot=(math.pi * 0.5, 0.0, 0.0), verts=18)

    _box("bench_top", (0.15, 5.15, 0.92), (3.2, 0.95, 0.11), wood, bevel=0.02)
    _box("bench_apron", (0.15, 5.15, 0.82), (2.95, 0.7, 0.12), wood_dark)
    for x in (-1.25, 1.55):
        for y in (4.8, 5.5):
            _box("bench_leg", (x, y, 0.43), (0.1, 0.1, 0.86), steel_dark, bevel=0.01)
    _box("bench_lower_shelf", (0.15, 5.15, 0.26), (3.0, 0.75, 0.05), wood_dark)
    for i in range(2):
        _box(f"lower_box_{i}", (-0.8 + i * 1.7, 5.15, 0.45), (0.75, 0.55, 0.32),
             _solid(f"workshop_low_box_{i}", (0.24, 0.28, 0.33) if i else (0.42, 0.3, 0.16), rough=.75), bevel=0.01)

    _box("vise_base", (-1.22, 5.0, 1.02), (0.32, 0.24, 0.12), steel, bevel=0.012)
    _box("vise_jaw_a", (-1.32, 5.0, 1.105), (0.08, 0.25, 0.11), steel, bevel=0.01)
    _box("vise_jaw_b", (-1.1, 5.0, 1.105), (0.08, 0.25, 0.11), steel, bevel=0.01)
    _cyl("vise_screw", (-1.21, 4.86, 1.04), 0.03, 0.3, steel, rot=(math.pi * 0.5, 0.0, 0.0), verts=12)
    _cyl("vise_handle", (-1.53, 4.99, 1.04), 0.02, 0.36, steel_dark, rot=(0.0, math.pi * 0.5, 0.0), verts=10)

    _box("printer_base", (0.85, 5.1, 1.06), (0.52, 0.46, 0.16), steel_dark, bevel=0.012)
    for dx in (-0.22, 0.22):
        for dy in (-0.19, 0.19):
            _box("printer_post", (0.85 + dx, 5.1 + dy, 1.36), (0.025, 0.025, 0.5),
                 _solid("printer_frame", (0.04, 0.045, 0.05), rough=.3, metal=.7))
    _box("printer_top", (0.85, 5.1, 1.61), (0.5, 0.44, 0.055), steel_dark, bevel=0.01)
    _box("printer_bed", (0.85, 5.1, 1.15), (0.36, 0.32, 0.025),
         _solid("printer_bed", (0.05, 0.055, 0.06), rough=.4, metal=.5))
    _box("printer_print", (0.85, 5.1, 1.21), (0.12, 0.1, 0.1), _emit("printer_orange", (1.0, 0.36, 0.08), 0.8), bevel=0.01)
    _box("printer_screen", (0.85, 4.86, 1.09), (0.24, 0.02, 0.09), _emit("printer_ui", (0.15, 0.55, 0.8), 2.0))
    _cyl("printer_spool", (1.32, 5.2, 1.36), 0.16, 0.13,
         _solid("spool_black", (0.03, 0.03, 0.035), rough=.5), rot=(math.pi * 0.5, 0.0, 0.0), verts=20)
    _cyl("printer_filament", (1.32, 5.2, 1.36), 0.11, 0.14,
         _solid("filament", (0.82, 0.29, 0.07), rough=.45), rot=(math.pi * 0.5, 0.0, 0.0), verts=20)

    _cyl("task_lamp_base", (-0.35, 5.45, 0.995), 0.1, 0.04, steel_dark, verts=18)
    _cyl("task_lamp_arm1", (-0.35, 5.45, 1.24), 0.018, 0.5, steel_dark, rot=(0.22, 0.0, 0.0), verts=10)
    _cyl("task_lamp_arm2", (-0.25, 5.25, 1.5), 0.016, 0.46, steel_dark, rot=(-0.75, 0.0, 0.2), verts=10)
    _cone("task_lamp_shade", (-0.15, 5.05, 1.58), 0.14, 0.05, 0.15, steel_dark, rot=(0.45, 0.0, 0.0))
    _sphere("task_lamp_bulb", (-0.15, 5.03, 1.52), 0.045, _emit("ws_bulb", (1.0, 0.62, 0.28), 8.0))

    _box("tool_cabinet", (2.25, 4.75, 0.52), (0.85, 0.55, 1.0), red, bevel=0.02)
    for i in range(4):
        _box(f"cab_drawer_{i}", (2.25, 4.465, 0.2 + i * 0.21), (0.74, 0.025, 0.17),
             _solid("cab_red", (0.48, 0.06, 0.04), rough=.35, metal=.25), bevel=0.008)
        _box(f"cab_handle_{i}", (2.25, 4.44, 0.24 + i * 0.21), (0.36, 0.025, 0.025),
             _solid("cab_chrome", (0.55, 0.57, 0.6), rough=.2, metal=.9), bevel=0.005)
    _box("tool_box", (2.25, 4.75, 1.115), (0.72, 0.42, 0.18), steel_dark, bevel=0.015)

    _model(assets, "Shelf_01/Shelf_01_1k.gltf", (2.95, 5.6, 0.0), name="WorkshopShelf")
    _model(assets, "potted_plant_02/potted_plant_02_1k.gltf", (-2.85, 2.1, 0.0), scale=0.75, name="WorkshopPlant")

    _box("window_frame", (-3.585, 2.7, 2.05), (0.05, 1.7, 1.4), wood_dark, bevel=0.012)
    _plane("window_glass", (-3.555, 2.7, 2.05), (1.5, 1.2),
           _gradient_emit("workshop_window", (0.04, 0.06, 0.12), (0.42, 0.28, 0.24), (0.12, 0.19, 0.34), 0.8, "Y"),
           rot=(math.pi * 0.5, 0.0, math.pi * 0.5))
    _box("window_mullion_v", (-3.52, 2.7, 2.05), (0.05, 0.04, 1.2), wood_dark)
    _box("window_mullion_h", (-3.52, 2.7, 2.05), (0.05, 1.5, 0.04), wood_dark)
    _box("window_sill", (-3.45, 2.7, 1.33), (0.22, 1.85, 0.07), wood, bevel=0.012)

    _area("ws_key_warm", (-1.7, 0.3, 2.9), (0.0, 0.5, 1.3), 270.0, 2.2, color=(1.0, 0.77, 0.55))
    _area("ws_fill_cool", (2.4, -1.2, 2.4), (0.0, 0.4, 1.3), 95.0, 2.6, color=(0.55, 0.72, 1.0), shadow=False)
    _area("ws_bench_rim", (0.3, 4.8, 2.65), (0.0, 0.5, 1.45), 170.0, 1.4, size_y=0.8, color=(1.0, 0.68, 0.38))
    _area("ws_window_side", (-3.3, 2.7, 2.05), (0.2, 1.0, 1.3), 45.0, 1.2, size_y=1.0, color=(0.55, 0.68, 1.0), shadow=False)
    _point("ws_task_glow", (-0.15, 4.98, 1.5), 24.0, color=(1.0, 0.6, 0.28), radius=0.09)
    _point("ws_pendant_glow", (0.2, 2.6, 2.7), 16.0, color=(1.0, 0.64, 0.34), radius=0.16)


def _tree(name, x, y, height, radius, trunk_mat, leaf_mats, seed=0, leaf_count=6):
    rng = random.Random(seed)
    root = _root(name, (x, y, 0.0))
    parts = []
    trunk_h = height * 0.58
    parts.append(_cone(name + "_trunk", (0.0, 0.0, trunk_h * 0.5), radius * 0.16, radius * 0.075,
                       trunk_h, trunk_mat, verts=12))
    for i in range(leaf_count):
        ang = rng.uniform(0.0, math.tau)
        rr = rng.uniform(0.0, radius * 0.62)
        z = trunk_h + height * 0.12 + rng.uniform(-radius * 0.18, radius * 0.65)
        s = rng.uniform(0.55, 1.0)
        parts.append(_sphere(name + f"_leaf_{i}", (math.cos(ang) * rr, math.sin(ang) * rr, z),
                             radius * rng.uniform(0.55, 0.8), leaf_mats[rng.randrange(len(leaf_mats))],
                             scale=(s, s, rng.uniform(0.65, 0.9)), ico=True))
    _attach(root, parts)
    return root


def _park(assets):
    _world_gradient((0.07, 0.1, 0.24), (1.0, 0.47, 0.2), 0.85)
    grass = _noise_mat("park_grass", (0.035, 0.11, 0.035), (0.14, 0.25, 0.07), scale=45.0, rough=.92, bump=.12)
    _plane("park_ground", (0.0, 9.0, 0.0), (70.0, 55.0), grass)
    path = _tex(assets, "park_path", "asphalt_02", uv_scale=(1.2, 8.0),
                normal_strength=0.3, rough_mul=0.7, tint=(0.42, 0.42, 0.46))
    _box("park_path", (0.35, 5.0, 0.012), (2.8, 30.0, 0.02), path)
    curb = _solid("park_curb", (0.24, 0.23, 0.21), rough=.8)
    _box("park_path_edge_l", (-1.08, 5.0, 0.022), (0.11, 30.0, 0.03), curb)
    _box("park_path_edge_r", (1.78, 5.0, 0.022), (0.11, 30.0, 0.03), curb)

    wood = _solid("park_wood", (0.36, 0.19, 0.075), rough=.55)
    bench_metal = _solid("park_metal", (0.035, 0.038, 0.045), rough=.35, metal=.75)
    root = _root("park_bench", (2.45, 3.6, 0.0), rot_z=math.radians(-18))
    parts = []
    for i in range(5):
        parts.append(_box("bench_slat_seat", (0.0, -0.22 + i * 0.11, 0.46), (1.65, 0.085, 0.045), wood, bevel=0.012))
    for i in range(4):
        parts.append(_box("bench_slat_back", (0.0, 0.31, 0.68 + i * 0.13), (1.65, 0.045, 0.09), wood,
                          bevel=0.012, rot=(math.radians(-8), 0.0, 0.0)))
    for sx in (-0.66, 0.66):
        parts.append(_box("bench_leg", (sx, 0.0, 0.23), (0.07, 0.55, 0.46), bench_metal, bevel=0.012))
        parts.append(_box("bench_back_post", (sx, 0.33, 0.72), (0.06, 0.08, 0.62), bench_metal,
                          bevel=0.01, rot=(math.radians(-8), 0.0, 0.0)))
    _attach(root, parts)

    lamp_glow = _emit("park_lamp_glow", (1.0, 0.62, 0.27), 9.0)
    for i, (lx, ly, lh) in enumerate([(-2.55, 4.7, 3.2), (3.15, 8.8, 3.3), (-2.85, 12.0, 3.2)]):
        _cyl(f"park_lamp_pole_{i}", (lx, ly, lh * 0.5), 0.055, lh, bench_metal, verts=14)
        _cyl(f"park_lamp_base_{i}", (lx, ly, 0.12), 0.16, 0.24, bench_metal, verts=16)
        _sphere(f"park_lamp_globe_{i}", (lx, ly, lh + 0.13), 0.19, lamp_glow)
        _point(f"park_lamp_light_{i}", (lx, ly, lh + 0.02), 12.0 if i < 2 else 8.0, color=(1.0, 0.62, 0.3), radius=0.22)

    trunk = _solid("park_trunk", (0.11, 0.065, 0.035), rough=.88)
    leaves = [_noise_mat("park_leaf_a", (0.025, 0.085, 0.025), (0.12, 0.23, 0.06), scale=4.0, rough=.85, bump=.05),
              _noise_mat("park_leaf_b", (0.04, 0.11, 0.035), (0.18, 0.3, 0.075), scale=5.0, rough=.82, bump=.05),
              _noise_mat("park_leaf_c", (0.03, 0.07, 0.04), (0.1, 0.2, 0.1), scale=4.0, rough=.85, bump=.05)]
    for i, (tx, ty, th, tr) in enumerate([(-4.6, 5.2, 6.2, 2.0), (4.8, 6.0, 6.8, 2.2), (-5.8, 10.5, 7.4, 2.5),
                                           (5.9, 11.5, 7.0, 2.3), (-3.4, 15.5, 6.4, 2.1), (3.5, 16.5, 7.2, 2.4),
                                           (-7.5, 14.0, 8.0, 2.6), (7.2, 15.0, 7.6, 2.5)]):
        _tree(f"park_tree_{i}", tx, ty, th, tr, trunk, leaves, seed=10 + i, leaf_count=7)
    for i, (bx, by, br) in enumerate([(-2.1, 2.2, 0.55), (2.2, 5.1, 0.65), (-3.2, 7.2, 0.8), (3.3, 10.4, 0.75),
                                       (-2.0, 13.0, 0.85), (2.1, 15.0, 0.8)]):
        _sphere(f"park_bush_{i}", (bx, by, br * 0.42), br, leaves[i % 3], scale=(1.25, 1.0, 0.75), ico=True)

    warm = _window_mat("park_win_warm", (1.0, 0.68, 0.34), 2.0)
    cool = _window_mat("park_win_cool", (0.45, 0.65, 1.0), 1.6)
    dark = _solid("park_win_dark", (0.02, 0.028, 0.05), rough=.15, metal=.3)
    bld_mat = _solid("park_building", (0.035, 0.04, 0.065), rough=.8)
    rng = random.Random(5)
    for i in range(9):
        x = -16.0 + i * 4.0 + rng.uniform(-0.7, 0.7)
        y = 24.0 + rng.uniform(0.0, 4.0)
        w = rng.uniform(3.0, 4.6)
        d = rng.uniform(2.5, 4.0)
        h = rng.uniform(7.0, 15.0)
        _box(f"skyline_bld_{i}", (x, y, h * 0.5), (w, d, h), bld_mat)
        cols = max(2, int(w / 1.1))
        rows = max(3, int(h / 1.45))
        _window_grid(f"skyline_win_{i}", (x - w * 0.5 + 0.35, y - d * 0.5 - 0.02, 1.6),
                     (1, 0, 0), (0, 0, 1), cols, rows, 0.5, 0.7,
                     (w - 0.7) / cols, (h - 2.2) / rows, [warm, cool, dark], seed=30 + i)

    _sun((8.0, 24.0, 7.0), (0.0, 0.0, 1.0), 2.4, (1.0, 0.62, 0.36), math.radians(4.0))
    _area("park_key_warm", (-2.2, -2.0, 4.2), (0.0, 0.4, 1.3), 190.0, 3.0, color=(1.0, 0.72, 0.47))
    _area("park_fill_cool", (2.8, -1.5, 3.2), (0.0, 0.3, 1.3), 85.0, 3.0, color=(0.55, 0.68, 1.0), shadow=False)
    _area("park_rim", (2.0, 4.8, 4.0), (0.0, 0.5, 1.6), 150.0, 1.6, color=(1.0, 0.55, 0.3))


def _car(root_name, loc, rot_z, body_mat, stripe_mat=None):
    root = _root(root_name, loc, rot_z)
    tire = _solid("car_tire", (0.018, 0.018, 0.02), rough=.82)
    rim = _solid("car_rim", (0.3, 0.32, 0.36), rough=.22, metal=.9)
    glass = _solid("car_glass", (0.025, 0.04, 0.06), rough=.06, metal=.25)
    head = _emit("car_head", (1.0, 0.9, 0.72), 6.0)
    tail = _emit("car_tail", (1.0, 0.05, 0.03), 5.0)
    parts = []
    parts.append(_box(root_name + "_body", (0.0, 0.0, 0.5), (1.85, 4.15, 0.5), body_mat, bevel=0.16))
    parts.append(_prism(root_name + "_cabin", [(-0.78, -1.15), (0.78, -1.15), (0.66, 0.95), (-0.66, 0.95)],
                        0.62, (0.0, 0.0, 0.9), body_mat, bevel=0.05))
    parts.append(_box(root_name + "_glass_front", (0.0, -1.1, 0.97), (1.4, 0.06, 0.42), glass,
                      rot=(math.radians(-28), 0.0, 0.0), bevel=0.025))
    parts.append(_box(root_name + "_glass_rear", (0.0, 0.9, 0.97), (1.25, 0.06, 0.4), glass,
                      rot=(math.radians(24), 0.0, 0.0), bevel=0.025))
    for sx in (-0.82, 0.82):
        parts.append(_box(root_name + "_glass_side", (sx, -0.05, 0.96), (0.04, 1.55, 0.38), glass, bevel=0.025))
    if stripe_mat is not None:
        parts.append(_box(root_name + "_stripe", (0.0, 0.1, 0.765), (0.28, 3.6, 0.012), stripe_mat))
    for sx in (-1.0, 1.0):
        parts.append(_box(root_name + "_headlight", (sx * 0.58, -2.04, 0.56), (0.42, 0.08, 0.13), head, bevel=0.03))
        parts.append(_box(root_name + "_taillight", (sx * 0.58, 2.04, 0.58), (0.44, 0.06, 0.1), tail, bevel=0.025))
        parts.append(_box(root_name + "_mirror", (sx * 1.02, -0.78, 0.92), (0.24, 0.1, 0.08), body_mat, bevel=0.025))
    for sx in (-0.9, 0.9):
        for sy in (-1.3, 1.3):
            parts.append(_cyl(root_name + "_wheel", (sx, sy, 0.36), 0.36, 0.24, tire,
                              rot=(0.0, math.pi * 0.5, 0.0), verts=24))
            parts.append(_cyl(root_name + "_rim", (sx * 1.045, sy, 0.36), 0.23, 0.05, rim,
                              rot=(0.0, math.pi * 0.5, 0.0), verts=20))
    parts.append(_box(root_name + "_splitter", (0.0, -2.02, 0.27), (1.7, 0.14, 0.06), _solid("car_trim", (0.02, 0.022, 0.025), rough=.35, metal=.5), bevel=0.02))
    _attach(root, parts)
    return root


def _text3d(name, text, loc, size, mat, rot=(math.pi * 0.5, 0.0, 0.0), extrude=0.012):
    curve = bpy.data.curves.new(name, type="FONT")
    curve.body = text
    curve.size = size
    curve.extrude = extrude
    curve.align_x = "CENTER"
    curve.align_y = "CENTER"
    fp = font_path()
    if fp:
        try:
            curve.font = bpy.data.fonts.load(fp)
        except Exception:
            pass
    ob = bpy.data.objects.new(name, curve)
    bpy.context.scene.collection.objects.link(ob)
    ob.location = loc
    ob.rotation_euler = rot
    ob.data.materials.append(mat)
    return ob


def _street(assets):
    _world_gradient((0.025, 0.045, 0.14), (0.95, 0.32, 0.22), 0.65)
    void = _solid("street_void", (0.012, 0.013, 0.02), rough=.9)
    _plane("street_ground", (0.0, 24.0, -0.03), (120.0, 130.0), void)
    road = _tex(assets, "street_road", "asphalt_02", uv_scale=(2.0, 22.0),
                normal_strength=0.45, rough_mul=0.5, tint=(0.42, 0.44, 0.52), metal=.15)
    _box("street_road", (0.0, 22.0, 0.0), (7.2, 100.0, 0.04), road)
    sidewalk_tex = _noise_mat("street_sidewalk", (0.07, 0.075, 0.09), (0.14, 0.145, 0.17),
                              scale=26.0, rough=.45, bump=.12, metal=.1)
    for side in (-1, 1):
        _box(f"sidewalk_{side}", (side * 3.99, 22.0, 0.075), (1.6, 100.0, 0.15), sidewalk_tex)
        _box(f"curb_{side}", (side * 3.62, 22.0, 0.1), (0.16, 100.0, 0.2),
             _solid("street_curb", (0.11, 0.115, 0.14), rough=.55))
    paint = _solid("street_paint", (0.58, 0.58, 0.55), rough=.55)
    for i in range(9):
        _box(f"crosswalk_{i}", (-2.8 + i * 0.7, 1.75, 0.026), (0.42, 2.35, 0.012), paint)
    for i in range(10):
        y = 4.0 + i * 3.1
        if abs(y - 5.4) < 1.8:
            continue
        _box(f"lane_dash_{i}", (0.0, y, 0.025), (0.11, 1.5, 0.012), _solid("street_lane", (0.62, 0.48, 0.16), rough=.6))
    for side in (-1, 1):
        for i in range(3):
            y = 9.0 + i * 9.0
            _box(f"sidewalk_joint_{side}_{i}", (side * 3.99, y, 0.155), (1.58, 0.035, 0.012),
                 _solid("street_joint", (0.035, 0.038, 0.048), rough=.75))
    for i, (px, py, sy) in enumerate([(1.1, 3.4, 2.2), (-1.35, 7.5, 2.8), (0.9, 14.0, 3.2)]):
        _box(f"puddle_{i}", (px, py, 0.023), (1.15, sy, 0.008),
             _solid(f"street_puddle_{i}", (0.018, 0.025, 0.04), rough=.04, metal=.45))

    wall_mats = [
        _solid("street_wall_a", (0.045, 0.05, 0.07), rough=.8),
        _solid("street_wall_b", (0.075, 0.06, 0.06), rough=.82),
        _solid("street_wall_c", (0.04, 0.055, 0.065), rough=.78),
        _solid("street_wall_d", (0.065, 0.055, 0.075), rough=.8),
    ]
    trim = _solid("street_trim", (0.02, 0.022, 0.03), rough=.4, metal=.4)
    warm = _window_mat("street_win_warm", (1.0, 0.66, 0.32), 2.2)
    cool = _window_mat("street_win_cool", (0.42, 0.68, 1.0), 1.8)
    dark = _solid("street_win_dark", (0.018, 0.028, 0.05), rough=.12, metal=.35)
    neon_cyan = _emit("neon_cyan", (0.12, 0.85, 1.0), 7.0)
    neon_pink = _emit("neon_pink", (1.0, 0.16, 0.5), 7.0)
    neon_amber = _emit("neon_amber", (1.0, 0.55, 0.12), 6.5)
    neon_green = _emit("neon_green", (0.25, 1.0, 0.45), 6.0)
    neon_mats = [neon_cyan, neon_pink, neon_amber]
    rng = random.Random(17)
    y_starts = [-1.5, 4.4, 10.2, 16.0, 21.8, 27.6]
    for side in (-1, 1):
        for i, y0 in enumerate(y_starts):
            depth = 5.2 if i != 2 else 5.5
            h = (8.5, 11.5, 9.5, 13.0, 10.0, 14.5)[(i + (0 if side < 0 else 2)) % 6]
            width = 4.2
            cy = y0 + depth * 0.5
            wall = wall_mats[(i + (side > 0)) % len(wall_mats)]
            _box(f"bld_{side}_{i}", (side * (3.72 + width * 0.5), cy, h * 0.5), (width, depth, h), wall)
            _box(f"bld_cornice_{side}_{i}", (side * (3.7 + width * 0.5 - 0.05), cy, h - 0.14),
                 (width + 0.25, depth + 0.18, 0.22), trim, bevel=0.03)
            face_x = side * 3.69
            cols = max(2, int(depth / 1.15))
            rows = max(3, int((h - 2.6) / 1.5))
            u = (0.0, 1.0, 0.0) if side < 0 else (0.0, -1.0, 0.0)
            origin = (face_x, y0 + 0.35, 2.75) if side < 0 else (face_x, y0 + depth - 0.35, 2.75)
            _window_grid(f"bld_win_side_{side}_{i}", origin, u, (0.0, 0.0, 1.0), cols, rows,
                         0.56, 0.8, (depth - 0.7) / cols, (h - 3.3) / rows,
                         [warm, cool, dark], seed=100 + i + (20 if side > 0 else 0),
                         weights=(0.3, 0.2, 0.5))
            _window_grid(f"bld_win_front_{side}_{i}", (side * (3.72 + 0.35), y0 - 0.02, 2.75),
                         (1.0 if side > 0 else -1.0, 0.0, 0.0), (0.0, 0.0, 1.0),
                         max(2, int(width / 1.3)), rows, 0.58, 0.8, (width - 0.7) / max(2, int(width / 1.3)),
                         (h - 3.3) / rows, [warm, cool, dark], seed=140 + i + (20 if side > 0 else 0),
                         weights=(0.3, 0.2, 0.5))

            shop_y = y0 + (1.2 if side > 0 else depth - 1.2)
            shop_h = 2.15
            glass_mat = _gradient_emit(f"shop_glass_{side}_{i}", (0.05, 0.06, 0.08), (0.35, 0.24, 0.16),
                                       (0.6, 0.38, 0.2) if i % 2 else (0.22, 0.4, 0.52), 0.9, "Z")
            _box(f"shop_front_{side}_{i}", (side * 3.67, cy, 1.15), (0.06, depth - 0.5, shop_h), glass_mat)
            for k in range(3):
                kk = cy - (depth - 0.8) * 0.5 + k * (depth - 0.8) / 2.0
                _box(f"shop_mullion_{side}_{i}_{k}", (side * 3.63, kk, 1.15), (0.07, 0.07, shop_h), trim)
            awning_col = _solid(f"awning_{i % 3}", ((0.16, 0.05, 0.06), (0.05, 0.14, 0.18), (0.2, 0.14, 0.05))[i % 3], rough=.7)
            _box(f"awning_{side}_{i}", (side * 3.35, cy, 2.45), (0.75, depth - 0.7, 0.07), awning_col,
                 rot=(0.0, side * math.radians(-8), 0.0), bevel=0.015)
            _box(f"shop_sign_board_{side}_{i}", (side * 3.56, cy, 2.86), (0.12, depth - 0.75, 0.42), trim, bevel=0.02)
            sign_col = neon_mats[(i + (1 if side > 0 else 0)) % len(neon_mats)]
            _box(f"shop_sign_glow_{side}_{i}", (side * 3.49, cy, 2.86), (0.025, depth - 1.0, 0.07), sign_col)

            if i in (1, 2, 3):
                sx = side * 3.05
                sy = y0 + (1.6 if side < 0 else depth - 1.6)
                _box(f"blade_sign_housing_{side}_{i}", (sx, sy, 3.9), (0.72, 0.08, 0.6), trim, bevel=0.02)
                _box(f"blade_sign_glow_{side}_{i}", (sx, sy - 0.045, 3.9), (0.63, 0.02, 0.5), sign_col)
                _box(f"blade_sign_arm_{side}_{i}", (side * 3.42, sy, 4.16), (0.75, 0.045, 0.045), trim)

    for i, side in enumerate((-1, 1)):
        _box(f"end_block_{side}", (side * 2.9, 36.0, 5.2), (4.4, 4.0, 10.4), wall_mats[1])
        _window_grid(f"end_win_{side}", (side * 2.9 - 1.8, 33.98, 3.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0),
                     3, 5, 0.6, 0.85, 1.2, 1.45, [warm, cool, dark], seed=70 + i)
    for i, (x, y, z, w, d, h) in enumerate([(-5.5, 44.0, 5.0, 4.0, 4.0, 10.0), (-1.0, 48.0, 6.5, 4.2, 4.0, 13.0),
                                             (3.8, 45.0, 5.6, 4.2, 4.0, 11.2), (7.8, 50.0, 7.2, 4.5, 4.0, 14.4),
                                             (0.0, 56.0, 8.5, 6.0, 4.0, 17.0)]):
        _box(f"sky_tower_{i}", (x, y, z), (w, d, h), _solid("sky_wall", (0.03, 0.035, 0.06), rough=.8))
        _window_grid(f"sky_win_{i}", (x - w * 0.5 + 0.3, y - d * 0.5 - 0.02, 2.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0),
                     max(2, int(w / 1.0)), max(3, int((h - 2.5) / 1.5)), 0.5, 0.75,
                     (w - 0.6) / max(2, int(w / 1.0)), (h - 3.2) / max(3, int((h - 2.5) / 1.5)),
                     [warm, cool, dark], seed=170 + i, weights=(0.35, 0.25, 0.4))

    _car("street_car_a", (1.95, 5.6, 0.02), math.radians(166),
         _solid("car_paint_red", (0.42, 0.02, 0.028), rough=.2, metal=.45))
    _car("street_car_b", (-1.75, 13.4, 0.02), math.radians(-8),
         _solid("car_paint_teal", (0.025, 0.19, 0.24), rough=.2, metal=.45),
         stripe_mat=_solid("car_stripe_cream", (0.72, 0.65, 0.52), rough=.35))

    lamp_metal = _solid("street_lamp_metal", (0.025, 0.028, 0.036), rough=.35, metal=.75)
    lamp_glow = _emit("street_lamp_glow", (1.0, 0.68, 0.34), 8.0)
    for i, (side, y) in enumerate([(-1, 3.1), (1, 8.4), (-1, 13.8), (1, 19.6)]):
        x = side * 3.15
        _cyl(f"street_lamp_pole_{i}", (x, y, 2.35), 0.06, 4.7, lamp_metal, verts=14)
        _box(f"street_lamp_arm_{i}", (x - side * 0.48, y, 4.68), (1.1, 0.07, 0.07), lamp_metal, bevel=0.012)
        _box(f"street_lamp_head_{i}", (x - side * 0.96, y, 4.58), (0.62, 0.3, 0.13), lamp_metal, bevel=0.035)
        _box(f"street_lamp_glow_{i}", (x - side * 0.96, y, 4.5), (0.5, 0.22, 0.03), lamp_glow)
        if i < 2:
            _point(f"street_lamp_light_{i}", (x - side * 0.96, y, 4.35), 32.0, color=(1.0, 0.66, 0.34), radius=0.25)

    for i, (px, py) in enumerate([(3.25, 5.5), (-3.25, 8.7), (3.25, 12.0), (-3.25, 18.0)]):
        _box(f"planter_{i}", (px, py, 0.36), (0.62, 0.62, 0.45),
             _solid("street_planter", (0.1, 0.1, 0.11), rough=.75), bevel=0.03)
        _sphere(f"planter_bush_{i}", (px, py, 0.75), 0.34,
                _noise_mat("street_leaf", (0.02, 0.06, 0.03), (0.07, 0.16, 0.06), scale=5.0, rough=.85, bump=.05),
                scale=(1.0, 1.0, 0.8), ico=True)
    _cyl("street_bin", (3.2, 8.0, 0.46), 0.21, 0.62, lamp_metal, verts=18)

    sign_specs = [(2.72, 5.2, 2.98, "RAMEN", neon_cyan, 0.2), (-2.55, 8.8, 3.05, "BAR", neon_pink, 0.24),
                  (2.62, 11.5, 2.92, "24H", neon_amber, 0.24), (-2.72, 14.2, 3.0, "NIGHT", neon_cyan, 0.2),
                  (2.72, 18.3, 3.0, "CLUB", neon_green, 0.2), (-2.62, 20.6, 2.95, "CAFE", neon_amber, 0.22)]
    for i, (x, y, z, text, mat, size) in enumerate(sign_specs):
        _text3d(f"neon_text_{i}", text, (x, y - 0.09, z), size, mat)

    _area("street_key_warm", (-1.9, -0.8, 3.1), (0.0, 0.4, 1.35), 230.0, 2.4, color=(1.0, 0.72, 0.5))
    _area("street_fill_cyan", (2.2, -1.4, 2.6), (0.0, 0.4, 1.3), 110.0, 2.8, color=(0.42, 0.68, 1.0), shadow=False)
    _area("street_rim_pink", (0.6, 5.2, 3.4), (0.0, 0.4, 1.45), 170.0, 1.4, color=(1.0, 0.36, 0.48))
    _area("street_far_glow", (0.0, 24.0, 7.0), (0.0, 10.0, 2.0), 260.0, 6.0, color=(1.0, 0.42, 0.3), shadow=False)


def _palm(name, x, y, height, lean_deg, yaw, trunk_mat, leaf_mats, seed=0, fronds=9):
    rng = random.Random(seed)
    root = _root(name, (x, y, 0.0), rot_z=yaw)
    parts = []
    n = 8
    seg = height / n
    px, pz = 0.0, 0.0
    lean = math.radians(lean_deg)
    for i in range(n):
        t = (i + 0.5) / n
        tilt = lean * (0.22 + 0.78 * t)
        r_bot = 0.2 * (1.0 - 0.48 * i / n)
        r_top = 0.2 * (1.0 - 0.48 * (i + 1) / n)
        cx = px + math.sin(tilt) * seg * 0.5
        cz = pz + math.cos(tilt) * seg * 0.5
        parts.append(_cone(f"{name}_seg{i}", (cx, 0.0, cz), r_bot, r_top, seg * 1.07, trunk_mat,
                           rot=(0.0, tilt, 0.0), verts=10))
        px += math.sin(tilt) * seg
        pz += math.cos(tilt) * seg
    scale = 0.72 + 0.28 * (height / 7.0)
    for i in range(fronds):
        a = (i / fronds) * math.tau + rng.uniform(-0.2, 0.2)
        pitch = rng.uniform(-0.28, 0.55)          # <0 — лист вверх, >0 — свисает вниз
        length = rng.uniform(1.9, 2.7) * scale
        dx = math.cos(a) * math.cos(pitch) * length * 0.5
        dy = math.sin(a) * math.cos(pitch) * length * 0.5
        dz = -math.sin(pitch) * length * 0.5
        parts.append(_sphere(f"{name}_frond{i}", (px + dx, dy, pz + dz), 1.0,
                             leaf_mats[i % len(leaf_mats)],
                             scale=(length * 0.52, 0.25, 0.055),
                             rot=(0.0, pitch, a), segments=10, rings=6))
    coco = _solid("beach_coconut", (0.13, 0.08, 0.035), rough=.7)
    for k in range(3):
        a = k * 2.1 + rng.uniform(0.0, 0.5)
        parts.append(_sphere(f"{name}_coco{k}", (px + math.cos(a) * 0.22, math.sin(a) * 0.22, pz - 0.18),
                             0.13, coco, scale=(1.0, 1.0, 1.15), ico=True))
    _attach(root, parts)
    return root


def _umbrella(name, x, y, radius, height, tilt=(0.0, 0.0)):
    root = _root(name, (x, y, 0.0))
    col_a = _solid("beach_umbrella_red", (0.72, 0.09, 0.07), rough=.68)
    col_b = _solid("beach_umbrella_cream", (0.9, 0.84, 0.72), rough=.68)
    pole = _solid("beach_umbrella_pole", (0.74, 0.72, 0.67), rough=.4, metal=.4)
    parts = [_cone(name + "_pole", (0.0, 0.0, height * 0.5), 0.045, 0.03, height, pole, verts=10)]
    n = 12
    apex = (0.0, 0.0, height + 0.1)
    rim = [(math.cos(i / n * math.tau) * radius, math.sin(i / n * math.tau) * radius, height - 0.38)
           for i in range(n)]
    verts = [apex] + rim
    faces, idx = [], []
    for i in range(n):
        faces.append((0, 1 + i, 1 + (i + 1) % n))
        faces.append((0, 1 + (i + 1) % n, 1 + i))
        idx += [i % 2, i % 2]
    mesh = bpy.data.meshes.new(name + "_canopy")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    mesh.materials.append(col_a)
    mesh.materials.append(col_b)
    for poly, m in zip(mesh.polygons, idx):
        poly.material_index = m
    canopy = bpy.data.objects.new(name + "_canopy", mesh)
    bpy.context.scene.collection.objects.link(canopy)
    parts.append(canopy)
    parts.append(_sphere(name + "_finial", (0.0, 0.0, height + 0.14), 0.06, pole, ico=True))
    _attach(root, parts)
    root.rotation_euler = (tilt[0], tilt[1], 0.0)
    return root


def _lounger(name, x, y, rot_z, cushion_mat):
    root = _root(name, (x, y, 0.0), rot_z=rot_z)
    wood = _solid("beach_lounger_wood", (0.36, 0.22, 0.11), rough=.55)
    parts = []
    for sx in (-0.29, 0.29):
        parts.append(_box(name + "_rail", (sx, -0.05, 0.3), (0.06, 1.65, 0.06), wood, bevel=0.01))
        for sy in (-0.72, 0.55):
            parts.append(_box(name + "_leg", (sx, sy, 0.15), (0.05, 0.05, 0.3), wood))
    for i in range(4):
        parts.append(_box(name + f"_slat{i}", (0.0, -0.62 + i * 0.3, 0.335), (0.56, 0.16, 0.025), wood, bevel=0.006))
    parts.append(_box(name + "_cushion", (0.0, -0.14, 0.385), (0.53, 1.18, 0.07), cushion_mat, bevel=0.025))
    ang = math.radians(38)
    parts.append(_box(name + "_back", (0.0, 0.98, 0.585), (0.54, 0.74, 0.06), wood,
                      rot=(ang, 0.0, 0.0), bevel=0.012))
    parts.append(_box(name + "_back_cushion", (0.0, 0.945, 0.635), (0.5, 0.7, 0.06), cushion_mat,
                      rot=(ang, 0.0, 0.0), bevel=0.022))
    _attach(root, parts)
    return root


def _lighthouse(x, y, base_z):
    white = _solid("beach_lh_white", (0.86, 0.86, 0.84), rough=.55)
    red = _solid("beach_lh_red", (0.62, 0.07, 0.05), rough=.5)
    dark = _solid("beach_lh_dark", (0.06, 0.065, 0.075), rough=.4, metal=.5)
    glow = _emit("beach_lh_glow", (1.0, 0.86, 0.5), 7.0)
    _cone("lh_tower", (x, y, base_z + 1.9), 0.62, 0.42, 3.8, white, verts=20)
    for k, z in enumerate((base_z + 1.15, base_z + 2.75)):
        _cyl(f"lh_band_{k}", (x, y, z), 0.585 - k * 0.1, 0.5, red, verts=20)
    _cyl("lh_gallery", (x, y, base_z + 3.88), 0.56, 0.14, dark, verts=20)
    _cyl("lh_lantern", (x, y, base_z + 4.2), 0.32, 0.5, glow, verts=16)
    _cone("lh_roof", (x, y, base_z + 4.68), 0.42, 0.02, 0.5, red, verts=16)
    _sphere("lh_knob", (x, y, base_z + 4.96), 0.06, dark, ico=True)
    _point("lh_light", (x, y - 0.2, base_z + 4.2), 20.0, color=(1.0, 0.82, 0.45), radius=0.25)


def _beach(assets):
    _world_gradient((0.08, 0.22, 0.55), (1.0, 0.6, 0.36), 0.9)
    sand = _noise_mat("beach_sand", (0.48, 0.38, 0.24), (0.78, 0.66, 0.45), scale=32.0, rough=.92, bump=.2)
    _plane("beach_sand", (0.0, -0.75, 0.0), (100.0, 25.5), sand)
    wet = _noise_mat("beach_wet_sand", (0.26, 0.2, 0.13), (0.42, 0.33, 0.21), scale=22.0, rough=.28, bump=.05)
    _plane("beach_wet_sand", (0.0, 11.25, 0.006), (100.0, 2.1), wet)

    sea = _wave_mat("beach_sea", (0.02, 0.18, 0.33), (0.07, 0.42, 0.52), bands=46.0,
                    rough=.3, metal=.08, bump=.45, axis="Y")
    _plane("beach_sea", (0.0, 51.0, 0.02), (120.0, 78.0), sea)
    foam = _noise_mat("beach_foam", (0.55, 0.7, 0.76), (0.95, 0.98, 1.0), scale=26.0, rough=.5, bump=.05)
    _box("beach_foam_band", (0.0, 12.0, 0.045), (100.0, 0.5, 0.012), foam)
    foam_line = _solid("beach_foam_line", (0.88, 0.94, 0.96), rough=.55, emission=(0.8, 0.88, 0.92), strength=.25)
    _box("beach_foam_1", (0.0, 12.55, 0.04), (100.0, 0.2, 0.012), foam_line)
    _box("beach_foam_2", (0.0, 13.4, 0.035), (100.0, 0.13, 0.012), foam_line)

    island = _noise_mat("beach_island", (0.06, 0.14, 0.13), (0.2, 0.32, 0.24), scale=3.0, rough=.92, bump=.1)
    _sphere("beach_island_a", (-4.5, 82.0, 0.0), 10.0, island, scale=(1.7, 0.6, 0.34), ico=True)
    _sphere("beach_island_b", (9.5, 88.0, 0.0), 12.0, island, scale=(1.5, 0.55, 0.27), ico=True)
    _sphere("beach_island_c", (-15.0, 80.0, 0.0), 8.0, island, scale=(1.4, 0.6, 0.42), ico=True)

    rock = _noise_mat("beach_rock", (0.1, 0.095, 0.09), (0.26, 0.24, 0.22), scale=5.0, rough=.85, bump=.2)
    _sphere("beach_lh_rock", (3.9, 18.5, 0.15), 1.7, rock, scale=(1.5, 1.25, 0.75), ico=True)
    _sphere("beach_lh_rock2", (5.5, 17.9, 0.05), 0.8, rock, scale=(1.2, 1.0, 0.8), ico=True)
    _sphere("beach_lh_rock3", (2.5, 19.3, 0.0), 0.6, rock, scale=(1.1, 1.0, 0.7), ico=True)
    _lighthouse(3.9, 18.5, 1.05)
    for i, (rx, ry, rr, sx, sy, sz) in enumerate([(-5.6, 10.6, 0.6, 1.4, 1.0, 0.7), (-4.8, 11.4, 0.4, 1.2, 1.1, 0.8),
                                                  (5.8, 11.6, 0.5, 1.35, 1.0, 0.7), (6.4, 10.7, 0.38, 1.2, 1.2, 0.75)]):
        _sphere(f"beach_rock_{i}", (rx, ry, 0.12), rr, rock, scale=(sx, sy, sz), ico=True)

    # парусник в море
    hull = _solid("beach_boat_hull", (0.82, 0.8, 0.74), rough=.45)
    sail = _solid("beach_boat_sail", (0.94, 0.9, 0.8), rough=.7)
    mast = _solid("beach_boat_mast", (0.2, 0.13, 0.07), rough=.6)
    bx, by = -2.6, 31.0
    _prism("boat_hull", [(-1.5, -0.3), (1.1, -0.3), (1.7, 0.0), (1.1, 0.3), (-1.4, 0.3)], 0.55,
           (bx, by, 0.3), hull, rot=(0.0, 0.0, 0.35))
    _box("boat_deck", (bx, by, 0.56), (2.2, 0.5, 0.06), hull, rot=(0.0, 0.0, 0.35))
    _cyl("boat_mast", (bx + 0.15, by - 0.05, 2.65), 0.05, 4.3, mast, verts=10)
    _prism("boat_sail_a", [(0.18, 0.0), (2.0, 0.0), (0.25, 3.7)], 0.04, (bx, by - 0.05, 0.85), sail,
           rot=(math.pi * 0.5, 0.0, 0.35))
    _prism("boat_sail_b", [(0.12, 0.0), (0.12, 2.6), (-1.1, 0.25)], 0.04, (bx, by - 0.05, 1.15), sail,
           rot=(math.pi * 0.5, 0.0, 0.35))

    trunk = _noise_mat("beach_palm_trunk", (0.14, 0.09, 0.05), (0.3, 0.2, 0.11), scale=7.0, rough=.85, bump=.2)
    leaf_a = _noise_mat("beach_palm_leaf_a", (0.025, 0.11, 0.03), (0.12, 0.27, 0.07), scale=4.0, rough=.78, bump=.05)
    leaf_b = _noise_mat("beach_palm_leaf_b", (0.04, 0.14, 0.035), (0.2, 0.34, 0.09), scale=4.5, rough=.75, bump=.05)
    for i, (px, py, ph, lean, yaw) in enumerate([
            (-3.7, 4.9, 6.1, 26.0, 0.0), (-5.7, 8.4, 7.0, 22.0, 0.5), (-3.0, 9.7, 5.5, 32.0, 0.2),
            (4.05, 5.3, 6.5, 24.0, math.pi), (6.1, 8.9, 7.2, 20.0, math.pi + 0.35), (3.35, 10.7, 5.9, 30.0, math.pi - 0.2),
            (-6.8, 11.2, 6.2, 28.0, -0.3), (7.4, 11.4, 6.4, 26.0, math.pi + 0.4)]):
        _palm(f"beach_palm_{i}", px, py, ph, lean, yaw, trunk, [leaf_a, leaf_b], seed=20 + i)

    _umbrella("beach_umbrella_a", 2.7, 4.2, 1.45, 2.3, tilt=(0.06, -0.05))
    _lounger("beach_lounger_a", 2.05, 4.3, 0.12, _solid("beach_cushion_teal", (0.05, 0.4, 0.46), rough=.8))
    _lounger("beach_lounger_b", 3.35, 4.75, -0.1, _solid("beach_cushion_coral", (0.78, 0.26, 0.15), rough=.8))
    _umbrella("beach_umbrella_b", -3.25, 7.3, 1.3, 2.2, tilt=(0.05, 0.08))
    _lounger("beach_lounger_c", -3.05, 7.15, 0.55, _solid("beach_cushion_yellow", (0.82, 0.62, 0.12), rough=.8))

    towel = _wave_mat("beach_towel_mat", (0.1, 0.3, 0.58), (0.88, 0.9, 0.94), bands=6.0,
                      rough=.88, metal=0.0, bump=.02)
    _box("beach_towel", (-2.15, 2.85, 0.022), (0.95, 1.75, 0.03), towel, rot=(0.0, 0.0, 0.35), bevel=0.008)
    ball = _noise_mat("beach_ball_mat", (0.82, 0.12, 0.1), (0.95, 0.82, 0.16), scale=2.2, rough=.35, bump=0.0)
    _sphere("beach_ball", (-1.65, 3.6, 0.24), 0.24, ball)
    board = _solid("beach_board", (0.9, 0.55, 0.08), rough=.35)
    _sphere("beach_surfboard", (2.05, 2.7, 0.1), 1.0, board, scale=(0.3, 1.25, 0.055), rot=(0.0, 0.0, -0.55))
    _box("beach_surfboard_stripe", (2.05, 2.7, 0.152), (0.07, 2.0, 0.012), _solid("beach_board_stripe", (0.1, 0.38, 0.45), rough=.35),
         rot=(0.0, 0.0, -0.55))

    _sun((14.0, 28.0, 10.0), (0.0, 1.0, 1.2), 2.8, (1.0, 0.74, 0.48), math.radians(3.0))
    _area("beach_key", (-2.2, -2.0, 4.0), (0.0, 0.4, 1.3), 165.0, 3.0, color=(1.0, 0.84, 0.64))
    _area("beach_fill", (2.8, -1.5, 3.2), (0.0, 0.3, 1.3), 70.0, 3.0, color=(0.68, 0.82, 1.0), shadow=False)
    _area("beach_rim", (1.8, 4.8, 4.2), (0.0, 0.5, 1.6), 140.0, 1.6, color=(1.0, 0.66, 0.4))


def _mushroom(name, x, y, h, cap_r, stem_mat, cap_mat, spot_mat=None):
    _cyl(name + "_stem", (x, y, h * 0.5), cap_r * 0.28, h, stem_mat, verts=10)
    _cone(name + "_cap", (x, y, h + cap_r * 0.22), cap_r, cap_r * 0.2, cap_r * 0.62, cap_mat, verts=14)
    if spot_mat is not None:
        _sphere(name + "_spot", (x + cap_r * 0.28, y - cap_r * 0.3, h + cap_r * 0.44), cap_r * 0.15,
                spot_mat, ico=True)


def _campfire(name, x, y, stone_mat, log_mat, seed=0):
    rng = random.Random(seed)
    root = _root(name, (x, y, 0.0))
    parts = []
    for i in range(8):
        a = i / 8.0 * math.tau + rng.uniform(-0.1, 0.1)
        r = 0.44 + rng.uniform(-0.04, 0.04)
        rr = rng.uniform(0.1, 0.145)
        parts.append(_sphere(f"{name}_stone{i}", (math.cos(a) * r, math.sin(a) * r, rr * 0.6), rr,
                             stone_mat, scale=(1.2, 1.0, 0.75), ico=True))
    for i in range(4):
        a = i * math.pi / 4.0 + 0.3
        parts.append(_cyl(f"{name}_log{i}", (math.cos(a + 1.0) * 0.05, math.sin(a + 1.0) * 0.05, 0.13),
                          0.055, 0.64, log_mat, rot=(math.pi * 0.5, 0.0, a), verts=10))
    parts.append(_cone(name + "_flame_outer", (0.0, 0.0, 0.46), 0.2, 0.02, 0.64,
                       _emit("forest_fire_outer", (1.0, 0.34, 0.05), 6.5), verts=10))
    parts.append(_cone(name + "_flame_inner", (0.0, 0.0, 0.4), 0.11, 0.015, 0.46,
                       _emit("forest_fire_inner", (1.0, 0.78, 0.22), 9.0), verts=10, rot=(0.25, 0.0, 0.3)))
    for k in range(3):
        parts.append(_sphere(f"{name}_ember{k}", (rng.uniform(-0.1, 0.1), rng.uniform(-0.1, 0.1),
                                                  rng.uniform(0.72, 0.95)), 0.022,
                             _emit("forest_ember", (1.0, 0.5, 0.12), 10.0), ico=True))
    _attach(root, parts)
    _point(name + "_light", (x, y, 0.8), 26.0, color=(1.0, 0.55, 0.24), radius=0.25)


def _forest(assets):
    _world_gradient((0.14, 0.32, 0.56), (0.62, 0.78, 0.72), 0.85)
    ground = _noise_mat("forest_ground", (0.035, 0.085, 0.03), (0.11, 0.2, 0.06), scale=42.0,
                        rough=.94, bump=.24, detail=4.0)
    _plane("forest_ground", (0.0, 10.0, 0.0), (90.0, 64.0), ground)
    path = _tex(assets, "forest_path", "asphalt_02", uv_scale=(1.1, 8.0), normal_strength=0.35,
                rough_mul=1.15, tint=(0.44, 0.33, 0.22))
    _box("forest_path", (0.1, 5.0, 0.012), (2.5, 24.0, 0.024), path, rot=(0.0, 0.0, 0.04))
    edge = _noise_mat("forest_edge", (0.06, 0.075, 0.045), (0.16, 0.17, 0.1), scale=20.0, rough=.9, bump=.15)
    _box("forest_edge_l", (-1.2, 5.0, 0.024), (0.14, 24.0, 0.028), edge, rot=(0.0, 0.0, 0.04))
    _box("forest_edge_r", (1.4, 5.0, 0.024), (0.14, 24.0, 0.028), edge, rot=(0.0, 0.0, 0.04))

    trunk = _noise_mat("forest_trunk", (0.075, 0.05, 0.03), (0.2, 0.13, 0.075), scale=9.0, rough=.88, bump=.25)
    trunk_b = _noise_mat("forest_trunk_b", (0.06, 0.045, 0.03), (0.16, 0.11, 0.07), scale=11.0, rough=.9, bump=.25)
    leaves = [
        _noise_mat("forest_leaf_dark", (0.018, 0.065, 0.022), (0.075, 0.17, 0.05), scale=4.0, rough=.85, bump=.05),
        _noise_mat("forest_leaf_mid", (0.03, 0.1, 0.03), (0.14, 0.26, 0.07), scale=4.5, rough=.82, bump=.05),
        _noise_mat("forest_leaf_light", (0.055, 0.14, 0.03), (0.23, 0.36, 0.09), scale=5.0, rough=.78, bump=.05),
        _noise_mat("forest_leaf_sun", (0.09, 0.17, 0.035), (0.32, 0.42, 0.1), scale=5.0, rough=.75, bump=.05),
    ]
    trees = [
        (-3.9, 3.4, 7.8, 2.5), (-5.7, 5.6, 9.0, 2.9), (-3.5, 8.0, 8.3, 2.6), (-6.7, 10.0, 10.0, 3.1),
        (-4.2, 12.4, 9.1, 2.8), (-7.9, 15.0, 10.4, 3.2), (-2.9, 16.6, 8.7, 2.7),
        (3.8, 3.9, 8.2, 2.6), (6.0, 6.1, 9.4, 3.0), (3.6, 8.7, 8.0, 2.5), (7.1, 10.5, 10.2, 3.2),
        (4.4, 12.8, 9.0, 2.8), (8.3, 15.5, 10.6, 3.3), (2.95, 17.0, 8.5, 2.7),
        (-1.9, 21.0, 10.0, 3.0), (1.9, 22.0, 10.4, 3.1), (0.2, 26.0, 11.0, 3.4),
        (-5.2, 23.0, 10.4, 3.2), (5.5, 23.5, 10.5, 3.2), (-10.5, 20.0, 10.8, 3.4), (10.6, 20.5, 10.8, 3.4),
    ]
    for i, (tx, ty, th, tr) in enumerate(trees):
        mats = [leaves[(i + k) % len(leaves)] for k in range(3)]
        if i % 2:
            mats = [mats[2], mats[0], mats[1]]
        _tree(f"forest_tree_{i}", tx, ty, th, tr, trunk if i % 2 == 0 else trunk_b, mats,
              seed=40 + i, leaf_count=8)

    for i, (bx, by, br) in enumerate([(-2.2, 2.4, 0.62), (2.25, 3.0, 0.7), (-3.0, 5.4, 0.85), (2.7, 6.2, 0.78),
                                      (-2.5, 8.6, 0.8), (2.4, 9.9, 0.9), (-3.4, 11.8, 0.95), (3.2, 13.4, 0.9),
                                      (-2.1, 14.8, 0.85), (2.0, 15.8, 0.9), (-4.6, 1.8, 0.9), (4.9, 2.2, 0.95)]):
        _sphere(f"forest_bush_{i}", (bx, by, br * 0.42), br, leaves[i % 3], scale=(1.25, 1.05, 0.75), ico=True)

    rock = _noise_mat("forest_rock", (0.1, 0.1, 0.095), (0.27, 0.26, 0.24), scale=5.0, rough=.85, bump=.2)
    for i, (rx, ry, rr, sx, sy, sz) in enumerate([(-1.75, 2.9, 0.26, 1.3, 1.0, 0.7), (1.85, 4.1, 0.22, 1.2, 1.0, 0.72),
                                                  (-1.7, 6.8, 0.3, 1.35, 1.0, 0.68), (1.95, 8.2, 0.27, 1.25, 1.1, 0.7),
                                                  (-2.3, 4.5, 0.34, 1.3, 1.0, 0.65), (2.6, 5.3, 0.3, 1.4, 1.1, 0.62)]):
        _sphere(f"forest_rock_{i}", (rx, ry, rr * 0.45), rr, rock, scale=(sx, sy, sz), ico=True)

    _campfire("forest_campfire", 2.45, 3.35, rock, _solid("forest_log", (0.15, 0.085, 0.04), rough=.78), seed=7)

    stem = _solid("forest_mush_stem", (0.78, 0.72, 0.6), rough=.75)
    cap = _solid("forest_mush_cap", (0.6, 0.07, 0.045), rough=.5)
    spot = _solid("forest_mush_spot", (0.92, 0.9, 0.84), rough=.6)
    for i, (mx, my, mh, mr) in enumerate([(-2.05, 3.6, 0.13, 0.13), (-2.3, 3.75, 0.09, 0.095), (-1.85, 3.85, 0.08, 0.08),
                                          (1.72, 6.4, 0.12, 0.12), (1.95, 6.55, 0.085, 0.09), (-2.4, 9.3, 0.11, 0.115)]):
        _mushroom(f"forest_mushroom_{i}", mx, my, mh, mr, stem, cap, spot if i % 2 == 0 else None)

    fly = _emit("forest_firefly", (1.0, 0.86, 0.42), 10.0)
    rng = random.Random(33)
    for i in range(16):
        fx = rng.uniform(-3.6, 3.6)
        fy = rng.uniform(1.6, 10.0)
        fz = rng.uniform(0.7, 2.7)
        _sphere(f"forest_firefly_{i}", (fx, fy, fz), rng.uniform(0.02, 0.034), fly, ico=True)

    _sun((6.0, 18.0, 12.0), (0.0, 1.0, 1.0), 2.6, (1.0, 0.9, 0.68), math.radians(4.0))
    _area("forest_key", (-2.2, -2.0, 4.0), (0.0, 0.4, 1.3), 230.0, 3.0, color=(1.0, 0.88, 0.68))
    _area("forest_fill", (2.8, -1.5, 3.2), (0.0, 0.3, 1.3), 80.0, 3.0, color=(0.62, 0.82, 0.78), shadow=False)
    _area("forest_rim", (1.8, 4.8, 4.2), (0.0, 0.5, 1.6), 155.0, 1.6, color=(1.0, 0.8, 0.48))


def _container(name, loc, size, mat, rot_z=0.0, stripe=None):
    root = _root(name, loc, rot_z)
    w, d, h = size
    frame = _solid("space_cont_frame", (0.03, 0.035, 0.05), rough=.45, metal=.6)
    parts = [_box(name + "_body", (0.0, 0.0, h * 0.5), (w, d, h), mat, bevel=0.02)]
    for sx in (-1, 1):
        for sy in (-1, 1):
            parts.append(_box(name + "_post", (sx * (w * 0.5 - 0.025), sy * (d * 0.5 - 0.025), h * 0.5),
                              (0.07, 0.07, h + 0.03), frame, bevel=0.008))
    for zz in (0.045, h - 0.045):
        parts.append(_box(name + "_rail", (0.0, -d * 0.5 - 0.004, zz), (w + 0.02, 0.04, 0.07), frame))
    for k in range(5):
        xx = -w * 0.5 + 0.18 + k * (w - 0.36) / 4.0
        parts.append(_box(name + "_rib", (xx, -d * 0.5 - 0.012, h * 0.5), (0.045, 0.03, h - 0.14), frame))
    if stripe is not None:
        parts.append(_box(name + "_stripe", (0.0, -d * 0.5 - 0.03, h * 0.62), (w * 0.5, 0.012, 0.12), stripe))
    _attach(root, parts)
    return root


def _gantry(x, y, height):
    steel = _solid("space_gantry", (0.055, 0.065, 0.085), rough=.38, metal=.7)
    steel2 = _solid("space_gantry_light", (0.14, 0.16, 0.2), rough=.35, metal=.65)
    beacon = _emit("space_beacon", (1.0, 0.12, 0.06), 8.0)
    w = 0.85
    for sx in (-w, w):
        for sy in (-w, w):
            _box("gantry_post", (x + sx, y + sy, height * 0.5), (0.14, 0.14, height), steel, bevel=0.015)
    levels = int(height // 1.7) + 1
    for i in range(levels):
        z = 0.6 + i * 1.7
        if z > height - 0.2:
            break
        _box("gantry_ring_f", (x, y - w, z), (w * 2, 0.09, 0.09), steel)
        _box("gantry_ring_b", (x, y + w, z), (w * 2, 0.09, 0.09), steel)
        _box("gantry_ring_l", (x - w, y, z), (0.09, w * 2, 0.09), steel)
        _box("gantry_ring_r", (x + w, y, z), (0.09, w * 2, 0.09), steel)
        _box("gantry_diag", (x, y - w, z + 0.85), (w * 2.45, 0.06, 0.07), steel2,
             rot=(0.0, math.radians(45 if i % 2 else -45), 0.0))
    _box("gantry_top", (x, y, height + 0.05), (w * 2.24, w * 2.24, 0.12), steel2)
    _cyl("gantry_mast", (x, y, height + 0.75), 0.035, 1.3, steel, verts=8)
    _sphere("gantry_beacon", (x, y, height + 1.45), 0.1, beacon, ico=True)


def _rocket(x, y):
    white = _solid("space_rocket_white", (0.85, 0.87, 0.9), rough=.42, metal=.06)
    gray = _solid("space_rocket_dark", (0.07, 0.075, 0.095), rough=.42, metal=.45)
    accent = _solid("space_rocket_accent", (0.72, 0.16, 0.05), rough=.38, metal=.15)
    win = _emit("space_rocket_win", (0.4, 0.9, 1.0), 4.5)
    _box("rocket_mount", (x, y, 0.38), (4.5, 4.5, 0.76), gray, bevel=0.04)
    _cyl("rocket_mount_ring", (x, y, 0.8), 1.55, 0.12, _solid("space_mount_ring", (0.08, 0.09, 0.11), rough=.4, metal=.7), verts=28)
    _cyl("rocket_core", (x, y, 4.45), 0.95, 7.3, white, verts=28)
    _cyl("rocket_band_low", (x, y, 2.05), 0.975, 0.42, gray, verts=28)
    _cyl("rocket_band_mid", (x, y, 4.15), 0.975, 0.22, accent, verts=28)
    _cyl("rocket_band_top", (x, y, 7.15), 0.975, 0.55, accent, verts=28)
    _cone("rocket_nose", (x, y, 9.35), 0.95, 0.05, 2.5, accent, verts=28)
    _cyl("rocket_tower_base", (x, y, 10.75), 0.1, 0.5, gray, verts=12)
    _cone("rocket_tower", (x, y, 11.45), 0.07, 0.015, 0.9, accent, verts=10)
    _sphere("rocket_window", (x, y - 0.9, 6.3), 0.24, win, scale=(1.0, 0.3, 1.0), ico=True)
    for sx in (-1, 1):
        bx = x + sx * 1.42
        _cyl(f"rocket_booster_{sx}", (bx, y, 3.55), 0.5, 5.65, white, verts=22)
        _cone(f"rocket_booster_nose_{sx}", (bx, y, 6.93), 0.5, 0.04, 1.1, accent, verts=22)
        _cone(f"rocket_booster_nozzle_{sx}", (bx, y, 0.55), 0.64, 0.4, 0.55, gray, verts=22)
        _cyl(f"rocket_booster_band_{sx}", (bx, y, 4.3), 0.515, 0.2, gray, verts=22)
    for k, ang in enumerate((math.pi * 0.25, math.pi * 0.75, math.pi * 1.25, math.pi * 1.75)):
        _prism(f"rocket_fin_{k}", [(0.9, 0.0), (1.78, 0.12), (1.5, 1.3), (0.9, 2.0)], 0.09,
               (x, y, 1.05), accent, rot=(math.pi * 0.5, 0.0, ang), bevel=0.02)
    _cone("rocket_nozzle", (x, y, 0.62), 1.12, 0.78, 0.5, gray, verts=28)
    steam = _noise_mat("space_steam", (0.4, 0.44, 0.54), (0.74, 0.78, 0.88), scale=2.2, rough=1.0, bump=0.0)
    rng = random.Random(12)
    for i in range(9):
        a = i / 9.0 * math.tau + rng.uniform(-0.25, 0.25)
        r = rng.uniform(2.1, 3.3)
        _sphere(f"rocket_steam_{i}", (x + math.cos(a) * r, y + math.sin(a) * r * 0.8, rng.uniform(0.5, 1.05)),
                rng.uniform(0.85, 1.25), steam, scale=(1.5, 1.15, 0.62), ico=True)


def _spaceport(assets):
    _world_gradient((0.01, 0.018, 0.06), (0.1, 0.07, 0.16), 0.5)
    # планета и звёзды на ночном небе
    planet = _solid("space_planet", (0.16, 0.26, 0.5), rough=.95, emission=(0.28, 0.42, 0.75), strength=0.85)
    _sphere("space_planet", (-19.0, 72.0, 25.0), 7.5, planet)
    _sphere("space_moon", (17.0, 70.0, 29.0), 2.3, _solid("space_moon_mat", (0.5, 0.52, 0.58), rough=.95,
                                                           emission=(0.55, 0.58, 0.66), strength=0.7))
    star = _emit("space_star", (0.88, 0.94, 1.0), 7.0)
    rng = random.Random(41)
    for i in range(46):
        sx = rng.uniform(-48.0, 48.0)
        sy = rng.uniform(55.0, 82.0)
        sz = rng.uniform(7.0, 46.0)
        _sphere(f"space_star_{i}", (sx, sy, sz), rng.uniform(0.09, 0.24), star, ico=True)

    floor = _tex(assets, "space_floor", "asphalt_02", uv_scale=(12.0, 12.0), normal_strength=0.3,
                 rough_mul=0.55, tint=(0.22, 0.25, 0.34), metal=0.35)
    _plane("space_ground", (0.0, 16.0, 0.0), (110.0, 108.0), floor)
    pad_dark = _solid("space_pad_dark", (0.035, 0.04, 0.055), rough=.32, metal=.6)
    amber = _emit("space_pad_amber", (1.0, 0.55, 0.12), 4.5)
    cyan = _emit("space_pad_cyan", (0.2, 0.82, 1.0), 4.5)
    _cyl("space_pad_ring_amber", (0.0, 12.6, 0.035), 5.45, 0.03, amber, verts=56)
    _cyl("space_pad_disc", (0.0, 12.6, 0.055), 5.2, 0.04, pad_dark, verts=56)
    _cyl("space_pad_ring_cyan", (0.0, 12.6, 0.08), 3.35, 0.03, cyan, verts=48)
    _cyl("space_pad_disc_in", (0.0, 12.6, 0.1), 3.18, 0.04, pad_dark, verts=48)
    paint = _solid("space_paint", (0.5, 0.52, 0.56), rough=.6)
    for k in range(8):
        a = k * math.tau / 8.0 + 0.2
        _box(f"space_pad_mark_{k}", (math.cos(a) * 4.2, 12.6 + math.sin(a) * 4.2, 0.078),
             (0.14, 1.1, 0.012), paint, rot=(0.0, 0.0, a + math.pi * 0.5))
    for i in range(7):
        gy = 1.1 + i * 1.05
        for side in (-1, 1):
            _box(f"space_guide_{side}_{i}", (side * 2.15, gy, 0.05), (0.12, 0.42, 0.04), cyan)
    _box("space_hazard_l", (-2.15, 0.2, 0.052), (0.12, 0.5, 0.04), amber)
    _box("space_hazard_r", (2.15, 0.2, 0.052), (0.12, 0.5, 0.04), amber)

    _rocket(0.0, 13.0)
    _gantry(-3.6, 13.0, 10.6)
    arm_mat = _solid("space_arm", (0.12, 0.14, 0.18), rough=.4, metal=.65)
    for k, az in enumerate((4.55, 6.55, 8.35)):
        _box(f"gantry_arm_{k}", (-1.84, 13.0, az), (1.78, 0.26, 0.18), arm_mat, bevel=0.02)
        _box(f"gantry_clamp_{k}", (-1.0, 13.0, az), (0.14, 0.42, 0.34), amber)

    # ангары и диспетчерская вышка
    hangar = _solid("space_hangar", (0.045, 0.055, 0.08), rough=.6, metal=.3)
    trim = _solid("space_trim", (0.02, 0.024, 0.035), rough=.4, metal=.5)
    warm = _window_mat("space_win_warm", (1.0, 0.68, 0.36), 2.2)
    cool = _window_mat("space_win_cool", (0.35, 0.76, 1.0), 2.0)
    dark = _solid("space_win_dark", (0.015, 0.02, 0.04), rough=.12, metal=.35)
    _box("space_hangar_l", (-9.2, 22.0, 2.3), (8.0, 5.2, 4.6), hangar, bevel=0.04)
    _box("space_hangar_l_roof", (-9.2, 22.0, 4.68), (8.3, 5.5, 0.18), trim)
    _box("space_hangar_l_door", (-9.2, 19.34, 1.7), (4.8, 0.12, 3.4), trim)
    for side in (-1, 1):
        _box(f"space_hangar_l_strip_{side}", (-9.2 + side * 2.55, 19.3, 1.8), (0.14, 0.08, 3.1), cyan)
    _window_grid("space_hangar_l_win", (-12.4, 19.38, 3.55), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0),
                 7, 1, 0.62, 0.62, 0.98, 2.0, [cool, warm, dark], seed=11)

    _box("space_ctrl_bldg", (9.3, 23.0, 3.0), (6.2, 5.0, 6.0), hangar, bevel=0.04)
    _window_grid("space_ctrl_bldg_win", (6.55, 20.48, 1.5), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0),
                 5, 3, 0.66, 0.72, 1.14, 1.55, [warm, cool, dark], seed=21, weights=(0.35, 0.3, 0.35))
    tx, ty = 11.2, 22.6
    _cyl("space_tower_shaft", (tx, ty, 2.9), 0.85, 5.8, hangar, verts=20)
    _cyl("space_tower_cab", (tx, ty, 6.1), 1.65, 1.15, trim, verts=24)
    _cyl("space_tower_glass", (tx, ty, 6.15), 1.68, 0.52, _window_mat("space_tower_glass_mat", (0.35, 0.82, 0.96), 2.4), verts=24)
    _cone("space_tower_roof", (tx, ty, 6.95), 1.85, 0.9, 0.55, hangar, verts=24)
    _cyl("space_tower_mast", (tx, ty, 8.4), 0.045, 2.5, trim, verts=8)
    _sphere("space_tower_beacon", (tx, ty, 9.72), 0.11, _emit("space_tower_beacon_mat", (1.0, 0.1, 0.05), 9.0), ico=True)

    for i, (sx, sy, sz, w, d, h) in enumerate([(-27.0, 52.0, 7.0, 5.0, 5.0, 14.0), (-18.0, 58.0, 5.5, 5.5, 5.0, 11.0),
                                                (-7.0, 60.0, 8.0, 5.0, 5.0, 16.0), (6.0, 62.0, 6.5, 5.5, 5.0, 13.0),
                                                (16.0, 57.0, 8.5, 5.0, 5.0, 17.0), (27.0, 53.0, 6.0, 5.0, 5.0, 12.0)]):
        _box(f"space_sky_tower_{i}", (sx, sy, sz), (w, d, h), _solid("space_sky_wall", (0.025, 0.03, 0.055), rough=.8))
        cols, rows = 3, max(4, int(h / 1.6))
        _window_grid(f"space_sky_win_{i}", (sx - w * 0.5 + 0.35, sy - d * 0.5 - 0.02, 2.2),
                     (1.0, 0.0, 0.0), (0.0, 0.0, 1.0), cols, rows, 0.55, 0.8,
                     (w - 0.7) / cols, (h - 2.8) / rows, [cool, warm, dark], seed=60 + i, weights=(0.3, 0.2, 0.5))

    # контейнеры и цистерна у стартовой площадки
    _container("space_cont_a", (-5.0, 4.9, 0.0), (2.6, 1.25, 1.35),
               _solid("space_cont_orange", (0.55, 0.2, 0.05), rough=.5, metal=.25), rot_z=0.12,
               stripe=_solid("space_cont_white", (0.82, 0.82, 0.8), rough=.5))
    _container("space_cont_b", (-5.1, 4.8, 1.35), (2.3, 1.15, 1.2),
               _solid("space_cont_blue", (0.05, 0.15, 0.32), rough=.5, metal=.25), rot_z=-0.08)
    _container("space_cont_c", (4.95, 5.7, 0.0), (2.5, 1.25, 1.35),
               _solid("space_cont_teal", (0.04, 0.26, 0.26), rough=.5, metal=.25), rot_z=-0.1,
               stripe=_solid("space_cont_amber_stripe", (0.82, 0.46, 0.08), rough=.5))
    _container("space_cont_d", (-3.75, 6.6, 0.0), (1.4, 1.15, 1.05),
               _solid("space_cont_gray", (0.16, 0.18, 0.22), rough=.5, metal=.3), rot_z=0.45)
    tank = _solid("space_tank", (0.6, 0.62, 0.66), rough=.32, metal=.55)
    _cyl("space_tank_body", (5.9, 9.6, 1.75), 0.78, 3.1, tank, rot=(0.0, math.pi * 0.5, 0.0), verts=24)
    for sx in (-1.0, 1.0):
        _sphere("space_tank_cap", (5.9 + sx * 1.55, 9.6, 1.75), 0.78, tank, scale=(0.5, 1.0, 1.0), ico=True)
        _box("space_tank_saddle", (5.9 + sx * 0.85, 9.6, 0.5), (0.24, 1.4, 1.0), trim, bevel=0.02)
    _cyl("space_tank_band", (5.9, 9.6, 1.75), 0.795, 0.24, amber, rot=(0.0, math.pi * 0.5, 0.0), verts=24)
    pipe = _solid("space_pipe", (0.12, 0.13, 0.16), rough=.4, metal=.6)
    _cyl("space_pipe_a", (5.9, 7.7, 0.32), 0.07, 3.4, pipe, rot=(math.pi * 0.5, 0.0, 0.0), verts=10)

    _sun((18.0, 30.0, 6.0), (0.0, 1.0, 1.0), 1.2, (1.0, 0.45, 0.3), math.radians(3.0))
    _area("space_key", (-2.2, -2.0, 4.2), (0.0, 0.4, 1.3), 290.0, 3.0, color=(0.94, 0.95, 1.0))
    _area("space_fill", (2.8, -1.5, 3.2), (0.0, 0.3, 1.3), 85.0, 3.0, color=(0.6, 0.68, 1.0), shadow=False)
    _area("space_rim", (1.6, 5.0, 4.4), (0.0, 0.5, 1.6), 170.0, 1.6, color=(1.0, 0.72, 0.48))
    _area("space_cyan", (-2.8, 4.2, 2.8), (0.0, 0.6, 1.4), 105.0, 1.6, color=(0.32, 0.8, 1.0), shadow=False)
    _point("space_pad_glow", (0.0, 8.6, 0.65), 30.0, color=(0.4, 0.82, 1.0), radius=0.5)


BUILDERS = {
    "room": _room, "office": _office, "lab": _lab, "warehouse": _warehouse, "workshop": _workshop,
    "park": _park, "street": _street, "beach": _beach, "forest": _forest, "spaceport": _spaceport,
}


def build(location, assets):
    """Построить локацию в текущей сцене Blender (мир, свет и геометрия).

    Возвращает True при успехе; False — локация неизвестна или сборка упала
    (созданные объекты удаляются, вызывающий код ставит простую заглушку).
    """
    _reset()
    name = str(location or "").strip().lower()
    fn = BUILDERS.get(name)
    if fn is None:
        _warn("нет локации: %s" % name)
        return False
    before = set(bpy.data.objects)
    try:
        fn(assets)
    except Exception as exc:  # noqa: BLE001 — сцена важнее: при сбое откатываемся на заглушку
        import traceback
        traceback.print_exc()
        _warn("ошибка сборки локации %s: %r" % (name, exc))
        for ob in [o for o in bpy.data.objects if o not in before]:
            try:
                bpy.data.objects.remove(ob, do_unlink=True)
            except Exception:
                pass
        return False
    print("ENV_BUILT", name, len([o for o in bpy.data.objects if o not in before]), flush=True)
    return True
