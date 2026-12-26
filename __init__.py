# SPDX-License-Identifier: GPL-3.0-or-later
"""Preflight for Roblox: check, fix and export meshes for Roblox Studio."""

import textwrap

import bpy
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty,
                       PointerProperty, StringProperty)
from bpy_extras.io_utils import ExportHelper

from . import checks

ICONS = {"ERROR": "CANCEL", "WARNING": "ERROR", "INFO": "INFO"}


class RBXPF_Issue(bpy.types.PropertyGroup):
    object_name: StringProperty()
    message: StringProperty()
    level: EnumProperty(items=[(k, k.title(), "") for k in ICONS])
    fixable: BoolProperty()


class RBXPF_State(bpy.types.PropertyGroup):
    issues: CollectionProperty(type=RBXPF_Issue)
    summary: StringProperty()


def selected_meshes(context):
    return [o for o in context.selected_objects if o.type == "MESH"]


def run_checks(context):
    """Check the selection, store results for the panel, return error count."""
    state = context.window_manager.roblox_preflight
    state.issues.clear()
    depsgraph = context.evaluated_depsgraph_get()
    objects = selected_meshes(context)
    counts = dict.fromkeys(ICONS, 0)
    for obj in objects:
        for issue in checks.check_object(obj, depsgraph):
            item = state.issues.add()
            item.object_name = obj.name
            item.message = issue.message
            item.level = issue.level
            item.fixable = issue.fixable
            counts[issue.level] += 1
    state.summary = (f"{len(objects)} checked: {counts['ERROR']} errors, "
                     f"{counts['WARNING']} warnings")
    return counts["ERROR"]


class NeedsMeshes:
    @classmethod
    def poll(cls, context):
        if context.mode != "OBJECT":
            cls.poll_message_set("Switch to Object Mode first")
            return False
        if not selected_meshes(context):
            cls.poll_message_set("Select at least one mesh object")
            return False
        return True


class RBXPF_OT_check(NeedsMeshes, bpy.types.Operator):
    bl_idname = "roblox_preflight.check"
    bl_label = "Check Selected"
    bl_description = "Look for problems that affect importing to Roblox Studio"

    def execute(self, context):
        run_checks(context)
        self.report({"INFO"}, context.window_manager.roblox_preflight.summary)
        return {"FINISHED"}


class RBXPF_OT_fix(NeedsMeshes, bpy.types.Operator):
    bl_idname = "roblox_preflight.fix"
    bl_label = "Fix Safe Issues"
    bl_description = ("Apply scale, remove loose geometry, correct face "
                      "direction and add missing UV maps")
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        fixed = sum(len(checks.fix_object(context, o))
                    for o in selected_meshes(context))
        run_checks(context)
        self.report({"INFO"}, f"Fixed {fixed} issues")
        return {"FINISHED"}


class RBXPF_OT_select(bpy.types.Operator):
    bl_idname = "roblox_preflight.select"
    bl_label = "Make Active"
    bl_description = "Make this object the active one"
    bl_options = {"REGISTER", "UNDO"}

    name: StringProperty()

    def execute(self, context):
        obj = context.view_layer.objects.get(self.name)
        if obj is None:
            self.report({"WARNING"}, "Object not found; check again")
            return {"CANCELLED"}
        obj.select_set(True)
        context.view_layer.objects.active = obj
        return {"FINISHED"}


class RBXPF_OT_export(NeedsMeshes, bpy.types.Operator, ExportHelper):
    bl_idname = "roblox_preflight.export"
    bl_label = "Export for Roblox"
    bl_description = "Check the selection, then export it as FBX"

    filename_ext = ".fbx"
    filter_glob: StringProperty(default="*.fbx", options={"HIDDEN"})
    ignore_errors: BoolProperty(
        name="Export Despite Errors",
        description="Export even if the check finds errors",
        default=False)

    def execute(self, context):
        errors = run_checks(context)
        if errors and not self.ignore_errors:
            self.report({"ERROR"}, f"Not exported: {errors} errors found. "
                                   "See the Roblox tab in the sidebar")
            return {"CANCELLED"}
        # https://create.roblox.com/docs/art/modeling/export-requirements
        return bpy.ops.export_scene.fbx(
            filepath=self.filepath,
            use_selection=True,
            object_types={"MESH", "ARMATURE", "EMPTY"},
            apply_scale_options="FBX_SCALE_UNITS",
            axis_forward="Z",
            axis_up="Y",
            path_mode="COPY",
            embed_textures=True,
            add_leaf_bones=False,
            bake_anim=False)


class RBXPF_PT_panel(bpy.types.Panel):
    bl_label = "Preflight for Roblox"
    bl_idname = "RBXPF_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Roblox"

    def draw(self, context):
        layout = self.layout
        state = context.window_manager.roblox_preflight
        layout.operator("roblox_preflight.check", icon="VIEWZOOM")
        if state.summary:
            layout.label(text=state.summary)
        box = current = None
        for issue in state.issues:
            if issue.object_name != current:
                current = issue.object_name
                box = layout.box()
                box.operator("roblox_preflight.select", text=current,
                             icon="MESH_DATA", emboss=False).name = current
            column = box.column(align=True)
            # Blender labels do not wrap, so split long messages by hand.
            for n, line in enumerate(textwrap.wrap(issue.message, 28)):
                row = column.row()
                row.label(text=line, icon="BLANK1" if n else ICONS[issue.level])
                if issue.fixable and n == 0:
                    row.label(text="", icon="TOOL_SETTINGS")
        if any(i.fixable for i in state.issues):
            layout.operator("roblox_preflight.fix", icon="TOOL_SETTINGS")
        layout.separator()
        layout.operator("roblox_preflight.export", icon="EXPORT")


classes = (RBXPF_Issue, RBXPF_State, RBXPF_OT_check, RBXPF_OT_fix,
           RBXPF_OT_select, RBXPF_OT_export, RBXPF_PT_panel)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.roblox_preflight = PointerProperty(type=RBXPF_State)


def unregister():
    del bpy.types.WindowManager.roblox_preflight
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
