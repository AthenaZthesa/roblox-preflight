# SPDX-License-Identifier: GPL-3.0-or-later
"""Mesh checks and fixes. No UI code here, so tests can call it directly."""

from collections import namedtuple

import bmesh
import bpy

# https://create.roblox.com/docs/art/modeling/specifications
MAX_TRIANGLES = 20_000
EPSILON = 1e-5

ERROR, WARNING, INFO = "ERROR", "WARNING", "INFO"

Issue = namedtuple("Issue", "code level message fixable")


def _scale_blocker(obj):
    """Why applying scale could change how the model looks, or None if safe."""
    if any(s < EPSILON for s in obj.scale):
        return "negative or zero scale"
    if obj.data.users > 1:
        return "mesh is shared with other objects"
    if obj.modifiers:
        return "object has modifiers"
    if obj.children:
        return "object has children"
    if obj.animation_data:
        return "object is animated"
    return None


def _editable(obj):
    return (obj.data.users == 1 and obj.library is None
            and obj.data.library is None and obj.override_library is None)


def check_object(obj, depsgraph):
    """Return the issues for one mesh object, as it looks after modifiers."""
    issues = []

    def add(code, level, message, fixable=False):
        issues.append(Issue(code, level, message, fixable and _editable(obj)))

    if any(abs(s - 1.0) > EPSILON for s in obj.scale):
        blocker = _scale_blocker(obj)
        note = f" (apply by hand: {blocker})" if blocker else ""
        add("SCALE", WARNING, "Scale is not applied" + note, blocker is None)

    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        if not mesh.polygons:
            add("EMPTY", ERROR, "Mesh has no faces")
            return issues

        triangles = sum(len(p.vertices) - 2 for p in mesh.polygons)
        if triangles > MAX_TRIANGLES:
            add("TRIANGLES", ERROR,
                f"{triangles:,} triangles (Roblox limit is {MAX_TRIANGLES:,})")

        coords = [v.co for v in mesh.vertices]
        size = [max(c[i] for c in coords) - min(c[i] for c in coords)
                for i in range(3)]
        flat = min(size) < EPSILON
        if flat:
            add("FLAT", ERROR, "Mesh is flat; Roblox needs some thickness")

        if not mesh.uv_layers:
            add("NO_UV", WARNING, "No UV map, so textures will not display",
                not obj.data.uv_layers and bool(obj.data.polygons))
        elif len(mesh.uv_layers) > 1:
            add("MULTI_UV", INFO,
                f"{len(mesh.uv_layers)} UV maps; check the right one is used")

        used = {p.material_index for p in mesh.polygons}
        if len(used) > 1:
            add("MATERIALS", WARNING,
                f"{len(used)} materials; consider one texture for the mesh")

        ngons = sum(len(p.vertices) > 4 for p in mesh.polygons)
        if ngons:
            add("NGONS", INFO, f"{ngons} n-gons; quads are recommended")

        bm = bmesh.new()
        try:
            bm.from_mesh(mesh)
            loose = (sum(not v.link_faces for v in bm.verts)
                     + sum(not e.link_faces for e in bm.edges))
            if loose:
                add("LOOSE", WARNING, "Loose vertices or edges",
                    not obj.modifiers)

            bad = sum(bool(e.link_faces) and not e.is_manifold
                      for e in bm.edges)
            if bad and not flat:
                add("OPEN", WARNING,
                    f"Not watertight: {bad} open or non-manifold edges")

            flipped = any(e.is_manifold and not e.is_contiguous
                          for e in bm.edges)
            inside_out = (not bad and not flipped and not flat
                          and bm.calc_volume(signed=True) < 0)
            if flipped or inside_out:
                add("NORMALS", WARNING, "Some faces point the wrong way",
                    not obj.modifiers)
        finally:
            bm.free()
    finally:
        evaluated.to_mesh_clear()
    return issues


def _edit_bmesh(obj, edit):
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        edit(bm)
        bm.to_mesh(obj.data)
    finally:
        bm.free()
    obj.data.update()


def _delete_loose(bm):
    edges = [e for e in bm.edges if not e.link_faces]
    bmesh.ops.delete(bm, geom=edges, context="EDGES")
    verts = [v for v in bm.verts if not v.link_faces]
    bmesh.ops.delete(bm, geom=verts, context="VERTS")


def _fix_scale(context, obj):
    with context.temp_override(
            object=obj, active_object=obj, selected_objects=[obj],
            selected_editable_objects=[obj]):
        bpy.ops.object.transform_apply(
            location=False, rotation=False, scale=True)


def _fix_uv(context, obj):
    """Smart-unwrap one object, then restore the user's selection."""
    layer = context.view_layer
    active, selected = layer.objects.active, list(context.selected_objects)
    for other in selected:
        other.select_set(False)
    obj.select_set(True)
    layer.objects.active = obj
    try:
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.reveal(select=False)
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.smart_project(island_margin=0.02)
    finally:
        if obj.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        obj.select_set(False)
        for other in selected:
            other.select_set(True)
        layer.objects.active = active


def fix_object(context, obj):
    """Apply every safe fix. Returns the codes that were fixed."""
    codes = {i.code for i in
             check_object(obj, context.evaluated_depsgraph_get()) if i.fixable}
    done = []
    # Order matters: clean the geometry before unwrapping it.
    for code, fix in (
        ("SCALE", lambda: _fix_scale(context, obj)),
        ("LOOSE", lambda: _edit_bmesh(obj, _delete_loose)),
        ("NORMALS", lambda: _edit_bmesh(
            obj, lambda bm: bmesh.ops.recalc_face_normals(bm, faces=bm.faces))),
        ("NO_UV", lambda: _fix_uv(context, obj)),
    ):
        if code in codes:
            fix()
            done.append(code)
    context.view_layer.update()
    return done
