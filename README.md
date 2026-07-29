# Image Node Tools

A small **Blender node-editor add-on** with two one-press jobs: move a node's connections
onto a different node, and turn a single rendered frame into a fully configured image
sequence.

Built for compositing renders shot by shot, where you swap the EXR you're grading and then
have to redo the same wiring and the same frame-range arithmetic every time.

Blender **4.2+** (extension format). Developed and tested on **5.2 LTS**.

## Relink

Works in the **compositor, shader editor and geometry nodes**.

Select the node that's already wired and the one that isn't, press **Ctrl+Shift+R**, and the
unconnected node takes over every downstream connection — matched **by socket name**, so an
EXR's passes (Combined, Mist, Glossy Direct/Indirect/Color, cryptomattes …) land where they
belong regardless of socket order.

- Nothing about it is image-specific: it will swap one texture, noise node or geometry
  branch for another just as happily.
- **Input sockets hold one link**, so wiring the target in necessarily unplugs the source.
  That's the point — the old node is left dangling, ready to delete or keep as a spare.
- **Multi-input sockets** (Join Geometry and friends) are the exception: there the target is
  added *alongside* the source, since those sockets accept many links.
- The sidebar previews what will happen — `From: Image.001 (5 links) → To: Image.002` —
  before you press anything.
- Sockets with no counterpart are skipped and named in the status report, so a partial match
  never silently drops a connection.

Options: match by **name** or **position**, an optional name→position fallback, and
*Also Copy Inputs* to bring across whatever feeds the source node (Mapping/UV and the like)
as well.

## Set Up Image Sequence

Compositor only. Point an Image node at **any one frame** of a render, press
**Ctrl+Shift+E**, and it fills in the rest:

| Sets | To |
|---|---|
| `source` | `SEQUENCE` |
| Frames | number of frames actually on disk |
| Start Frame | 1 |
| Offset | `first file number − 1` |
| Auto Refresh | on |
| Scene frame range | `1 … frame count` |
| Output path | rebuilt for the shot the sequence belongs to |

So a folder holding `shot_0180.exr … shot_0390.exr` becomes: 211 frames, offset 179, scene
range 1–211 — the first file sitting on frame 1.

- **Strict pattern matching.** Only `<base><digits><extension>` counts, so test renders,
  stray sub-folders and other passes living in the same directory are ignored rather than
  inflating the count.
- **Gaps are reported**, not silently miscounted.
- Every step is a toggle: *Set Scene Range*, *Start at Frame 1*, *Set Output Path*.

### Output path

With *Set Output Path* on, the render output is rebuilt as:

```
<blend folder>/Render/<shot>/exr_composited/<shot>_exr_composited_
```

The shot is found by climbing from the frame's folder up to whatever sits directly under
`Render/`, so nested pass folders (`Render/sq02_sc01.022/exr_volume/eevee volume/…`) resolve
to the right shot. Zero-padding is dropped from the shot number in the filename and a
trailing `_active` is stripped.

The sub-folder (`exr_composited`) and the suffix (`_exr_composited_`) are editable fields, and
the path follows whichever style the scene already uses — a `//` relative output stays
relative, an absolute one stays absolute. If the .blend isn't saved next to a `Render` folder,
this step is skipped with a warning and the rest still runs.

## Shortcuts

| Key | Action | Where |
|---|---|---|
| `Ctrl+Shift+R` | Relink to Selected Node | compositor, shader, geometry nodes |
| `Ctrl+Shift+E` | Set Up Image Sequence | compositor |

Both fire while the cursor is over a node editor. They're listed and **rebindable** in
Preferences → Add-ons → Image Node Tools, and neither collides with Blender's defaults or
with Node Wrangler.

Both commands are also in the node editor's right-click menu and in the sidebar
(**N** → *Image Tools*).

## Install

Download the zip from the [releases page](https://github.com/MadihsonNSFW/madi-image-node-tools/releases),
then in Blender: **Edit → Preferences → Add-ons → ⌄ → Install from Disk…** and pick the zip.

Or clone this repo and drop the `madi_relink_image` folder into your extensions directory:

```
%APPDATA%\Blender Foundation\Blender\<version>\extensions\user_default\
```

## Notes

- The sidebar deliberately does **no disk scan while drawing** — renders often live on a
  network drive, and panels redraw constantly. The frame count is only read when you press
  the button.
- Everything is a single registered operator with undo support, so `Ctrl+Z` puts back
  whatever it changed.

## License

GPL-3.0-or-later.
