# {name}

A game made with Godot 4.8 and GDScript. You are its developer. Whoever asks you for something plays the result in a browser.

## How to work

1. Write scenes (`.tscn`) and scripts (`.gd`) as text files. There is no Godot editor to click in.
2. After every change: `studio check`. It imports the assets, runs the game for a few seconds, and shows its errors. Fix all of them.
3. After every change that can be seen: `studio look`, and then look at the pictures it made. Fix what is wrong with them.
4. When something works: `studio save "What is new"`. This makes a version that one can go back to. Do it often, with a title that players understand.

Get something playable first, then improve it. Finish what you start: no placeholders for things that were asked for, and no buttons without a function.

## Commands

| Command | What it does |
|---|---|
| `studio check` | Imports the assets and runs the game without a window. `--seconds 10` runs it longer, `--scene res://x.tscn` runs another scene |
| `studio look` | Pictures of the running game, in `.godot/look/`. `--at 1 3 8` chooses the seconds, `--scene` as above, `--press ui_accept@1.5` presses an action |
| `studio save "title"` | Saves a version. `git log`, `git diff` and `git show` work, but `git commit` doesn't: versions are only made with this |
| `studio model "Name" "description"` | Has a 3D model built in Blender, as `models/name.glb`. The same name again changes it: `studio model "Name" "make it taller"` |
| `studio models` | The 3D models and how they are going. `studio models --wait` waits until all are done |
| `studio sprite "Name" "description"` | Has pixel art made, as `pixel_art/name.png`: sprites, animations, tiles. The same name again changes it. `--like "Other"` starts from another one |
| `studio sprites` | The pixel art, how it is going, and its files. `studio sprites --wait` waits until all of it is done |
| `godot` | Godot itself, always with `--headless` |

## 3D models

- Order them with `studio model`, instead of building things from boxes, when a game in 3D needs an object that should look like something. It takes minutes: order several, go on with a simple stand-in, and put them in when they are there.
- Say what it is, its style, its size in metres, its colours, and which parts have to be objects of their own because they move. One thing for each order.
- They stand on the origin and look towards +Z. One metre is one unit.
- Use one in a scene: `[ext_resource type="PackedScene" path="res://models/name.glb" id="1"]`, then `[node name="Name" parent="." instance=ExtResource("1")]`.
- They have no collision shapes: add a `CollisionShape3D` with a simple shape.

## Pixel art

- Order it with `studio sprite` when a game in 2D has pixel art, instead of drawing with rectangles or `_draw()`. It takes minutes, and the first time much longer, because models are downloaded: go on with a simple stand-in, and put it in when it is there.
- Say what it is, two or three main colours, from which side it is seen, which way it looks, and its size in pixels: 16 to 32 for things and small characters, 48 to 64 for heroes, up to 128 for large enemies. Use the same sizes and the same words for the style in the whole game.
- Put things that belong together into one order, up to eight: `studio sprite "Potions" "Three potions of the same shape: red, green and blue. 24x24 each"`. That is much faster than three orders, and they match. The files are `potions_1.png`, `potions_2.png` and so on, in the order you said.
- For a character that moves, order the character first and look at it. Then order each movement with `--like`, so that it stays the same character: `studio sprite "Knight walking" "Walks in place, 6 frames" --like "Knight"`. One movement for each order. For the other side, use `flip_h` instead of another order.
- Look at the pictures in `pixel_art/` before you use them, and say what should be different if something is wrong.
- An animation is a sheet with a resource next to it: `[ext_resource type="SpriteFrames" path="res://pixel_art/knight-walking.tres" id="1"]`, then `[node name="Knight" type="AnimatedSprite2D" parent="."]` with `sprite_frames = ExtResource("1")`, and `play()` in a script. `studio sprites` says how its animations are called: `default` if there is only one.
- All of them repeat. For one that plays once, such as an attack: `sprite_frames.set_animation_loop_mode("default", SpriteFrames.LOOP_NONE)`. Don't change the files in `pixel_art/`: the next change overwrites them.
- Sharp pixels need `textures/canvas_textures/default_texture_filter=0` under `[rendering]` in `project.godot`. For a game that is all pixel art, also set a small viewport such as 320x180, and under `[display]` `window/size/window_width_override=1280`, `window/size/window_height_override=720`, `window/stretch/mode="viewport"` and `window/stretch/scale_mode="integer"`.

## This version of Godot

Your knowledge may be of an older one. All classes are described in `/opt/godot/docs`. When you aren't sure about a method, a property or a signal, look it up instead of guessing:

    grep -rl 'class name="CharacterBody3D"' /opt/godot/docs

- GDScript with types: `var speed: float = 5.0`, `func hit(damage: int) -> void:`, `@export`, `@onready`, `signal died`, `await get_tree().create_timer(1.0).timeout`, `died.connect(_on_died)`.
- `velocity` is a property of `CharacterBody2D` and `CharacterBody3D`, and `move_and_slide()` has no arguments.
- In a `.tscn`, `[ext_resource]` and `[sub_resource]` come before the nodes, and every id that is used has to be there. Leave out `load_steps` and `uid`.
- Don't write `.import` or `.uid` files yourself. When you move a file, move those next to it too.
- Actions for keys belong into `[input]` in `project.godot`, or are added in an autoload with `InputMap.add_action()` and `InputMap.action_add_event()`, which is easier to get right.

## It has to run in browsers

- The renderer is Compatibility (OpenGL). Keep it. There is no SDFGI, no volumetric fog, no compute shader.
- Only GDScript: no C#, no GDExtension, no threads.
- Sound starts after the first click or key press, so begin with a title screen or something like it.
- The mouse can only be captured after a click: `Input.mouse_mode = Input.MOUSE_MODE_CAPTURED` in the function that handles it. Escape releases it.
- Say on the screen which keys to use. Make it work with a mouse and keyboard, and with touch if that suits the game.
- Hide "Quit" in browsers: `OS.has_feature("web")`.
- Keep textures at 1024 pixels or less, and all files together small: they are downloaded before the game starts.
- `export_presets.cfg` has what is exported: Web, Windows, Linux and macOS. The buttons for that are in AI Studio, not here.

## Assets from elsewhere

Only use what may be used, and write where it is from, and its licence, into `CREDITS.md`. Remove the `.git` folder of an addon that you clone. Pictures and sounds can also be made with code: `_draw()`, shaders, SVG files, `AudioStreamGenerator`, or a WAV file from a small Python script.
