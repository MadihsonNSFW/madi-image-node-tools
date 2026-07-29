"""Image Node Tools — two one-press helpers for node editors.

RELINK  (compositor, shader and geometry nodes)
    Copy the outgoing links of a wired node onto an unconnected one. Built for
    the swap-the-EXR case: an Image node whose passes (Combined / Mist /
    Glossy Direct / ...) are fanned out across the tree, and a second Image
    node pointing at a different file that has nothing plugged in. Select both,
    hit Relink, and the unconnected node takes over every downstream link.
    Nothing about it is image-specific, so it works on any node in any tree —
    swapping one texture, noise node or geometry branch for another.

    Note on "instead": a Blender input socket accepts a single link, so wiring
    the target into those inputs necessarily unplugs the source. That is the
    intent — the source node is left dangling, ready to delete or keep as a
    spare. Geometry-node multi-input sockets (Join Geometry and friends) are
    the exception: there both links survive, so the target is added alongside.

SET UP SEQUENCE  (compositor only)
    Point an Image node at any one frame of a render, press the button, and the
    add-on counts the frames on disk and fills in the rest: source becomes
    Sequence, Frames / Start / Offset are computed so frame 1 of the scene shows
    the first file, the scene range is set to match, and the render output path
    is rebuilt for the shot the sequence belongs to.
"""

import os
import re

import bpy
import rna_keymap_ui
from bpy.props import BoolProperty, EnumProperty, PointerProperty, StringProperty
from bpy.types import AddonPreferences, Operator, Panel, PropertyGroup


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _active_tree(context):
    """The node tree currently being edited, or None."""
    space = context.space_data
    if space is None or space.type != 'NODE_EDITOR':
        return None
    return space.edit_tree


def _outgoing(node):
    """All links leaving this node's output sockets."""
    return [link for socket in node.outputs for link in socket.links]


# ---------------------------------------------------------------------------
# Relink — resolving which node donates and which receives
# ---------------------------------------------------------------------------

def resolve_pair(tree):
    """Work out which node donates its links and which nodes receive them.

    Returns (source, targets, error). On success error is None; on failure
    source is None and error is a message fit for report()/the panel.
    """
    if tree is None:
        return None, [], "No node tree open"
    if tree.library is not None:
        return None, [], "Node tree is linked from another file (read-only)"

    selected = [n for n in tree.nodes if n.select]
    if not selected:
        return None, [], "Select the connected node and the unconnected one"

    wired = [n for n in selected if _outgoing(n)]
    free = [n for n in selected if not _outgoing(n)]

    if len(wired) > 1:
        return None, [], "More than one selected node has outgoing links"

    if len(wired) == 1:
        if not free:
            return None, [], "Also select the unconnected node to link up"
        return wired[0], free, None

    # Nothing selected is wired: look for a single obvious donor of the same
    # node type elsewhere in the tree.
    kind = free[0].bl_idname
    if any(n.bl_idname != kind for n in free):
        return None, [], "Selected nodes are different types — select the source too"

    candidates = [
        n for n in tree.nodes
        if n.bl_idname == kind and not n.select and _outgoing(n)
    ]
    if len(candidates) == 1:
        return candidates[0], free, None
    if not candidates:
        return None, [], "Nothing selected has outgoing links to copy"
    return None, [], "Several %s nodes are wired — select the source too" % kind


def _match_socket(source_socket, source_index, sockets, match_mode, index_fallback):
    """Find the socket in `sockets` that stands in for `source_socket`."""
    if match_mode == 'NAME':
        named = [s for s in sockets if s.name == source_socket.name]
        # Node types like Mix repeat a socket name once per data type, so
        # prefer the one whose type also matches before settling for any.
        for socket in named:
            if socket.enabled and socket.type == source_socket.type:
                return socket
        for socket in named:
            if socket.enabled:
                return socket
        if not index_fallback:
            return None

    if source_index < len(sockets):
        socket = sockets[source_index]
        if socket.enabled:
            return socket
    return None


# ---------------------------------------------------------------------------
# Sequence — scanning the folder and deriving the output path
# ---------------------------------------------------------------------------

# Splits "sq02_sc01.027_0180.exr" into "sq02_sc01.027_" / "0180" / ".exr".
# The base is non-greedy but the extension is anchored, so backtracking always
# lands on the last run of digits even when the name contains earlier numbers.
_FRAME_PATTERN = re.compile(r"^(?P<base>.*?)(?P<number>\d+)(?P<ext>\.[^.]*)$")


def scan_sequence(filepath):
    """Count the frames of the sequence `filepath` belongs to.

    Returns (info, error) where info is a dict with base/ext/first/last/count/
    padding/directory, or (None, message) if there is nothing to scan.
    """
    if not filepath:
        return None, "Node has no image loaded"

    absolute = bpy.path.abspath(filepath)
    directory, filename = os.path.split(absolute)
    if not os.path.isdir(directory):
        return None, "Folder not found: %s" % directory

    match = _FRAME_PATTERN.match(filename)
    if match is None:
        return None, "No frame number in '%s'" % filename

    base = match.group("base")
    ext = match.group("ext")
    padding = len(match.group("number"))

    # Other renders and stray sub-folders live alongside the frames, so match
    # the exact name shape rather than trusting everything in the directory.
    frame_of = re.compile(
        r"^%s(\d+)%s$" % (re.escape(base), re.escape(ext)), re.IGNORECASE)
    numbers = []
    for entry in os.listdir(directory):
        found = frame_of.match(entry)
        if found and os.path.isfile(os.path.join(directory, entry)):
            numbers.append(int(found.group(1)))

    if not numbers:
        return None, "No frames matching '%s####%s'" % (base, ext)

    numbers.sort()
    return {
        "directory": directory,
        "base": base,
        "ext": ext,
        "padding": padding,
        "first": numbers[0],
        "last": numbers[-1],
        "count": len(numbers),
        "gaps": len(numbers) != numbers[-1] - numbers[0] + 1,
    }, None


def _render_root():
    """The project's Render folder, derived from the .blend location."""
    if not bpy.data.filepath:
        return None
    root = os.path.join(os.path.dirname(bpy.data.filepath), "Render")
    return root if os.path.isdir(root) else None


def _shot_folder(directory):
    """The shot folder a rendered frame sits under, e.g. 'sq02_sc01.027'.

    Frames live at Render/<shot>/exr/... or deeper (Render/<shot>/exr_volume/
    eevee volume/...), so climb until the parent is the Render root.
    """
    root = _render_root()
    if root is None:
        return None
    current = os.path.normpath(directory)
    root = os.path.normpath(root)
    while True:
        parent = os.path.dirname(current)
        if os.path.normcase(parent) == os.path.normcase(root):
            return os.path.basename(current)
        if parent == current:
            return None
        current = parent


def _short_shot(shot):
    """'sq02_sc01.027_active' -> 'sq02_sc01.27', matching the existing output
    files (the shot folder keeps its padding, the filename drops it)."""
    shot = re.sub(r"_active$", "", shot, flags=re.IGNORECASE)
    return re.sub(r"\.0*(\d+)$", lambda m: "." + m.group(1), shot)


def build_output_path(directory, folder, suffix):
    """The render output path for a sequence living in `directory`.

    Returns (path, error). Mirrors whichever style the scene already uses:
    a '//' relative path stays relative, an absolute one stays absolute.
    """
    root = _render_root()
    if root is None:
        return None, "Save the .blend next to a Render folder first"

    shot = _shot_folder(directory)
    if shot is None:
        return None, "Sequence is not inside the project's Render folder"

    name = _short_shot(shot) + suffix
    path = os.path.join(root, shot, folder, name)

    if bpy.context.scene.render.filepath.startswith("//"):
        path = bpy.path.relpath(path)
    return path, None


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

class MADI_ImageToolsSettings(PropertyGroup):
    # Relink
    match_mode: EnumProperty(
        name="Match Sockets By",
        items=(
            ('NAME', "Name", "Pair sockets by name — right for image nodes "
                              "whose passes/layers line up"),
            ('INDEX', "Position", "Pair sockets by their order in the node"),
        ),
        default='NAME',
    )
    index_fallback: BoolProperty(
        name="Fall Back to Position",
        description="When a socket name has no counterpart, use the socket in "
                    "the same position instead of skipping it",
        default=False,
    )
    copy_inputs: BoolProperty(
        name="Also Copy Inputs",
        description="Copy the links feeding the source node as well. The "
                    "source keeps its own inputs",
        default=False,
    )

    # Sequence
    set_scene_range: BoolProperty(
        name="Set Scene Range",
        description="Set the scene's frame range to cover the whole sequence",
        default=True,
    )
    start_at_one: BoolProperty(
        name="Start at Frame 1",
        description="Play the sequence from scene frame 1. Turn off to keep "
                    "the scene's current start frame",
        default=True,
    )
    set_output: BoolProperty(
        name="Set Output Path",
        description="Rebuild the render output path for the shot this "
                    "sequence belongs to",
        default=True,
    )
    output_folder: StringProperty(
        name="Output Folder",
        description="Sub-folder of the shot that composited frames are "
                    "written to",
        default="exr_composited",
    )
    output_suffix: StringProperty(
        name="Output Suffix",
        description="Appended to the shot name; Blender adds the frame number "
                    "and extension after it",
        default="_exr_composited_",
    )


# ---------------------------------------------------------------------------
# Operator — relink
# ---------------------------------------------------------------------------

class NODE_OT_madi_relink_image(Operator):
    """Move the connected node's links onto the unconnected node"""
    bl_idname = "node.madi_relink_image"
    bl_label = "Relink to Selected Node"
    bl_options = {'REGISTER', 'UNDO'}

    match_mode: EnumProperty(
        name="Match Sockets By",
        items=(
            ('NAME', "Name", "Pair sockets by name"),
            ('INDEX', "Position", "Pair sockets by their order in the node"),
        ),
        default='NAME',
    )
    index_fallback: BoolProperty(
        name="Fall Back to Position",
        description="When a socket name has no counterpart, use the socket in "
                    "the same position instead of skipping it",
        default=False,
    )
    copy_inputs: BoolProperty(
        name="Also Copy Inputs",
        description="Copy the links feeding the source node as well",
        default=False,
    )

    @classmethod
    def poll(cls, context):
        return _active_tree(context) is not None

    def execute(self, context):
        tree = _active_tree(context)
        source, targets, error = resolve_pair(tree)
        if error:
            self.report({'ERROR'}, error)
            return {'CANCELLED'}

        made = 0
        missing = []

        for target in targets:
            for index, socket in enumerate(source.outputs):
                if not socket.links:
                    continue
                replacement = _match_socket(
                    socket, index, target.outputs, self.match_mode,
                    self.index_fallback)
                if replacement is None:
                    missing.append(socket.name)
                    continue
                # Snapshot the links first: tree.links.new() unplugs the
                # source as it goes, mutating socket.links mid-iteration.
                for link in list(socket.links):
                    new_link = tree.links.new(replacement, link.to_socket)
                    new_link.is_muted = link.is_muted
                    made += 1

            if not self.copy_inputs:
                continue

            for index, socket in enumerate(source.inputs):
                if not socket.links:
                    continue
                replacement = _match_socket(
                    socket, index, target.inputs, self.match_mode,
                    self.index_fallback)
                if replacement is None:
                    missing.append(socket.name)
                    continue
                for link in list(socket.links):
                    new_link = tree.links.new(link.from_socket, replacement)
                    new_link.is_muted = link.is_muted
                    made += 1

        if not made:
            self.report({'WARNING'}, "No matching sockets — nothing to relink")
            return {'CANCELLED'}

        names = ", ".join(n.name for n in targets)
        message = "Relinked %d connection%s: %s to %s" % (
            made, "" if made == 1 else "s", source.name, names)
        if missing:
            message += " (no match for: %s)" % ", ".join(sorted(set(missing)))
            self.report({'WARNING'}, message)
        else:
            self.report({'INFO'}, message)
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Operator — sequence setup
# ---------------------------------------------------------------------------

def active_image_node(context):
    """The Image node the sequence tools should act on, or None.

    Prefers the active node, falls back to a lone selected Image node.
    """
    tree = _active_tree(context)
    if tree is None:
        return None
    active = tree.nodes.active
    if active is not None and active.bl_idname == 'CompositorNodeImage' and active.select:
        return active
    selected = [n for n in tree.nodes if n.select and n.bl_idname == 'CompositorNodeImage']
    return selected[0] if len(selected) == 1 else None


class NODE_OT_madi_setup_sequence(Operator):
    """Count the frames on disk and fill in the sequence, scene range and output path"""
    bl_idname = "node.madi_setup_sequence"
    bl_label = "Set Up Image Sequence"
    bl_options = {'REGISTER', 'UNDO'}

    set_scene_range: BoolProperty(name="Set Scene Range", default=True)
    start_at_one: BoolProperty(name="Start at Frame 1", default=True)
    set_output: BoolProperty(name="Set Output Path", default=True)
    output_folder: StringProperty(name="Output Folder", default="exr_composited")
    output_suffix: StringProperty(name="Output Suffix", default="_exr_composited_")

    @classmethod
    def poll(cls, context):
        return active_image_node(context) is not None

    def execute(self, context):
        scene = context.scene
        node = active_image_node(context)
        if node is None or node.image is None:
            self.report({'ERROR'}, "Select one Image node with an image loaded")
            return {'CANCELLED'}

        info, error = scan_sequence(node.image.filepath)
        if error:
            self.report({'ERROR'}, error)
            return {'CANCELLED'}

        node.image.source = 'SEQUENCE'
        start = 1 if self.start_at_one else scene.frame_start
        node.frame_start = start
        node.frame_duration = info["count"]
        # Blender resolves the file number as
        #   cfra - frame_start + 1 + frame_offset
        # so this offset puts the first file on the scene's start frame.
        node.frame_offset = info["first"] - 1
        node.use_auto_refresh = True

        if self.set_scene_range:
            scene.frame_start = start
            scene.frame_end = start + info["count"] - 1
            if not (scene.frame_start <= scene.frame_current <= scene.frame_end):
                scene.frame_current = scene.frame_start

        notes = []
        if self.set_output:
            path, path_error = build_output_path(
                info["directory"], self.output_folder, self.output_suffix)
            if path_error:
                notes.append(path_error)
            else:
                scene.render.filepath = path

        if info["gaps"]:
            notes.append("frames %d-%d have gaps" % (info["first"], info["last"]))

        message = "%d frames (%d-%d), scene %d-%d" % (
            info["count"], info["first"], info["last"],
            scene.frame_start, scene.frame_end)
        if notes:
            self.report({'WARNING'}, message + " — " + "; ".join(notes))
        else:
            self.report({'INFO'}, message)
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------

class NODE_PT_madi_relink_image(Panel):
    bl_label = "Relink"
    bl_space_type = 'NODE_EDITOR'
    bl_region_type = 'UI'
    bl_category = "Image Tools"

    @classmethod
    def poll(cls, context):
        return _active_tree(context) is not None

    def draw(self, context):
        layout = self.layout
        settings = context.scene.madi_image_tools
        source, targets, error = resolve_pair(_active_tree(context))

        box = layout.box()
        if error:
            box.label(text=error, icon='INFO')
        else:
            count = len(_outgoing(source))
            box.label(text="From: %s (%d link%s)" % (
                source.name, count, "" if count == 1 else "s"), icon='NODE_SEL')
            for target in targets:
                box.label(text="To: %s" % target.name, icon='FORWARD')

        column = layout.column()
        column.enabled = error is None
        operator = column.operator(
            NODE_OT_madi_relink_image.bl_idname, icon='LINKED')
        operator.match_mode = settings.match_mode
        operator.index_fallback = settings.index_fallback
        operator.copy_inputs = settings.copy_inputs

        layout.prop(settings, "match_mode")
        sub = layout.column()
        sub.enabled = settings.match_mode == 'NAME'
        sub.prop(settings, "index_fallback")
        layout.prop(settings, "copy_inputs")


class NODE_PT_madi_sequence(Panel):
    bl_label = "Sequence Setup"
    bl_space_type = 'NODE_EDITOR'
    bl_region_type = 'UI'
    bl_category = "Image Tools"

    @classmethod
    def poll(cls, context):
        # Compositor only — nothing else has frame-sequence Image nodes.
        tree = _active_tree(context)
        return tree is not None and tree.bl_idname == 'CompositorNodeTree'

    def draw(self, context):
        layout = self.layout
        settings = context.scene.madi_image_tools
        node = active_image_node(context)

        box = layout.box()
        if node is None:
            box.label(text="Select one Image node", icon='INFO')
        elif node.image is None:
            box.label(text="%s has no image" % node.name, icon='INFO')
        else:
            # Deliberately no disk scan here — the panel redraws constantly and
            # these renders live on a network drive. The frame count comes from
            # pressing the button.
            box.label(text=node.name, icon='IMAGE_DATA')
            box.label(text=os.path.basename(node.image.filepath))
            row = box.row()
            row.label(text="Now: %d frames, offset %d"
                           % (node.frame_duration, node.frame_offset))
            if settings.set_output:
                directory = os.path.dirname(bpy.path.abspath(node.image.filepath))
                path, error = build_output_path(
                    directory, settings.output_folder, settings.output_suffix)
                box.label(text=error if error else "Out: " + path,
                          icon='ERROR' if error else 'FILE_MOVIE')

        column = layout.column()
        column.enabled = node is not None and node.image is not None
        operator = column.operator(
            NODE_OT_madi_setup_sequence.bl_idname, icon='SEQUENCE')
        operator.set_scene_range = settings.set_scene_range
        operator.start_at_one = settings.start_at_one
        operator.set_output = settings.set_output
        operator.output_folder = settings.output_folder
        operator.output_suffix = settings.output_suffix

        layout.prop(settings, "set_scene_range")
        sub = layout.column()
        sub.enabled = settings.set_scene_range
        sub.prop(settings, "start_at_one")

        layout.prop(settings, "set_output")
        sub = layout.column()
        sub.enabled = settings.set_output
        sub.prop(settings, "output_folder")
        sub.prop(settings, "output_suffix")


class MADI_ImageToolsPreferences(AddonPreferences):
    bl_idname = __package__

    def draw(self, context):
        layout = self.layout
        entries = (
            (NODE_OT_madi_relink_image.bl_idname, "Relink to Selected Node"),
            (NODE_OT_madi_setup_sequence.bl_idname, "Set Up Image Sequence"),
        )

        box = layout.box()
        box.label(text="Shortcuts — hover the Node Editor", icon='KEYINGSET')
        for idname, label in entries:
            _, _, item = _display_kmi(context, idname)
            # Read the binding back rather than repeating the defaults, so this
            # stays honest after a rebind.
            shortcut = item.to_string() if item else "unassigned"
            box.label(text="%s  —  %s" % (shortcut, label))
        box.label(text="Relink works in compositor, shader and geometry nodes; "
                       "Set Up Image Sequence only fires in the compositor.",
                  icon='INFO')

        column = layout.column()
        column.label(text="Rebind:")
        for idname, _ in entries:
            keyconfig, keymap, item = _display_kmi(context, idname)
            if item is not None:
                rna_keymap_ui.draw_kmi([], keyconfig, keymap, item, column, 0)


def _context_menu(self, context):
    tree = _active_tree(context)
    if tree is None:
        return
    layout = self.layout
    layout.separator()
    layout.operator(NODE_OT_madi_relink_image.bl_idname, icon='LINKED')
    if tree.bl_idname == 'CompositorNodeTree':
        layout.operator(NODE_OT_madi_setup_sequence.bl_idname, icon='SEQUENCE')


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

_KEYMAP_NAME = "Node Editor"

# Ctrl+Shift+R / Ctrl+Shift+E are unclaimed in the Node Editor, including by
# Node Wrangler, which owns a lot of this keymap.
_DEFAULT_KEYS = (
    (NODE_OT_madi_relink_image.bl_idname, 'R'),
    (NODE_OT_madi_setup_sequence.bl_idname, 'E'),
)

_addon_keymaps = []

_classes = (
    MADI_ImageToolsSettings,
    MADI_ImageToolsPreferences,
    NODE_OT_madi_relink_image,
    NODE_OT_madi_setup_sequence,
    NODE_PT_madi_relink_image,
    NODE_PT_madi_sequence,
)


def _kmi_in(keymap, idname):
    """The keymap item for one of our operators, or None."""
    if keymap is None:
        return None
    for item in keymap.keymap_items:
        if item.idname == idname:
            return item
    return None


def _display_kmi(context, idname):
    """The (keyconfig, keymap, item) the preferences should show for `idname`.

    Prefers the user keyconfig, since that is where a rebind lands. Right
    after an install it has not merged our items yet, so fall back to the
    add-on's own keyconfig — otherwise the panel would claim "unassigned"
    while the shortcut plainly works.
    """
    manager = context.window_manager
    for keyconfig in (manager.keyconfigs.user, manager.keyconfigs.addon):
        if keyconfig is None:
            continue
        keymap = keyconfig.keymaps.get(_KEYMAP_NAME)
        item = _kmi_in(keymap, idname)
        if item is not None:
            return keyconfig, keymap, item
    return None, None, None


def _register_keymaps():
    keyconfig = bpy.context.window_manager.keyconfigs.addon
    if keyconfig is None:  # background mode has no addon keyconfig
        return
    keymap = keyconfig.keymaps.new(name=_KEYMAP_NAME, space_type='NODE_EDITOR')
    for idname, key in _DEFAULT_KEYS:
        item = keymap.keymap_items.new(idname, key, 'PRESS', ctrl=True, shift=True)
        _addon_keymaps.append((keymap, item))


def _unregister_keymaps():
    for keymap, item in _addon_keymaps:
        keymap.keymap_items.remove(item)
    _addon_keymaps.clear()


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.madi_image_tools = PointerProperty(type=MADI_ImageToolsSettings)
    bpy.types.NODE_MT_context_menu.append(_context_menu)
    _register_keymaps()


def unregister():
    _unregister_keymaps()
    bpy.types.NODE_MT_context_menu.remove(_context_menu)
    del bpy.types.Scene.madi_image_tools
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
