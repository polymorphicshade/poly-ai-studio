# Animation

This is one of the services of [AI Studio](../../README.md), which has its web UI (the `ui` folder here), starts it with `docker-compose.yml` and passes requests on to it. Paths below are the service's own: AI Studio serves `/api/…` as `http://<host>:8080/api/animation/…`, and `http://<host>:8080/docs` documents them all.

Makes a picture of a character move like a video, key pose by key pose. It has no models: [Qwen Image](../qwen-image/README.md) finds the poses and draws the character in them, and [Framepack](../framepack-studio/README.md) makes the video. Both need to run.

1. **A character and a motion.** Add a picture and a video, such as an animation of a game character.
2. **Key frames.** Take 2 to 10 out of the video: a number of them, one every so many seconds, the frame the player shows, or a click in the strip.
3. **Skeletons.** The pose in each key frame is found and fitted to the character's proportions. You can move every joint.
4. **Key pictures.** The character is drawn in each pose. Make one again, or replace it with a picture of your own.
5. **The face**, if you give a picture of one: every key picture gets it, in a step of its own that touches only the head. Pictures from behind are left alone.
6. **The video** goes through all key pictures, in the rhythm of the original. It can end where it starts, for a loop.

One button does everything. The other buttons stop earlier, so that you can look and correct. Only what is missing or out of date is made again. Work goes on when you close the page.

## This or Wan?

[Wan](../wan/README.md) follows every frame of the motion, so it is the first choice for fast or complicated movements, and for people. Animation knows only the key poses and makes up what is between them. In return you can correct each pose and picture, draw a skeleton for characters in which no body is found, and make sprites on a plain background.

## What works best

- **Few, telling key frames**: where a foot lands, where a hand is highest, where the direction changes. More in fast parts.
- **A picture that shows the whole body** if the motion needs it.
- If no body is found in the character, open **Skeleton** under its picture and put the joints in place. Without that, the poses are used as they are in the video.
- If the face changes from picture to picture, add a picture of the face alone. For the faces of a finished video, there is the [Face](../face/README.md) tool.
- If the character's build changes, lower **Follow the skeleton**. If the poses aren't met, raise it.
- If the video makes small jumps where the parts meet, leave **Join the parts smoothly** on. If it drifts away from the key pictures, turn it off.

**Timing.** Framepack makes at least 1.2 seconds between two pictures, and key poses are often closer together. The video is then made slower and sped up afterwards, up to four times. If that isn't enough, it stays slower than the original: take fewer key frames.

## API

```bash
S=http://localhost:8080/api/animation

curl $S/projects -H 'Content-Type: application/json' -d '{"name": "Knight", "settings": {"background": "plain", "loop": true}}'
curl -X PUT $S/projects/<id>/avatar -F image=@knight.png
curl -X PUT $S/projects/<id>/face -F image=@knight-face.png    # if you like
curl -X PUT $S/projects/<id>/motion -F file=@walk.mp4
curl $S/projects/<id>/frames -H 'Content-Type: application/json' -d '{"count": 6, "start": 0.5, "end": 1.7}'
curl $S/projects/<id>/run -H 'Content-Type: application/json' -d '{"until": "video"}'
curl $S/projects/<id>                                      # until run.state is idle; then videos has the new one first
curl -o knight.mp4 $S/projects/<id>/videos/<video id>
```

| Method | Path | Purpose |
|---|---|---|
| GET / POST | `/api/projects` | All projects · a new one: `name`, `settings` |
| GET / PATCH / DELETE | `/api/projects/{id}` | Everything about one · change `name` or some `settings` · delete it |
| GET / PUT | `…/avatar` | The character |
| PUT / DELETE | `…/avatar/pose` | Set its joints yourself · go back to those that were found |
| GET / PUT / DELETE | `…/face` | A picture of the face that every key picture gets. The settings that begin with `face_` say how |
| GET / PUT | `…/motion` | The video. `start` and `seconds` keep a part of it. `/motion/thumbnails/{n}` has small pictures |
| POST | `…/frames` | Take key frames: `times`, `count` or `every`, with `start` and `end`. `add` keeps those there are |
| PATCH / DELETE | `…/frames/{frame}` | `prompt`: what happens until the next one · remove it |
| GET | `…/frames/{frame}/image` | The frame of the video |
| PUT / DELETE | `…/frames/{frame}/pose` | Change the skeleton · go back to the one that was found |
| GET / PUT / POST | `…/frames/{frame}/picture` | The key picture · use your own · make it again, with `seed` if you like |
| GET | `…/export?what=pictures` | All key pictures, or `frames`, as a ZIP file |
| POST | `…/run` | `until`: `poses`, `pictures` or `video`. `again` makes all pictures anew, `wait` answers at the end |
| POST | `…/stop` | Stop. What is finished stays |
| GET / DELETE | `…/videos/{video}` | A finished video |

## Files

Projects are in `CONFIG_DIR/animation`, finished videos with their settings in `OUTPUTS_DIR/animation`. Deleting a project keeps its videos. The other two services also keep what they made for it, in their own folders of `OUTPUTS_DIR`.

## Development

```bash
uv run pytest                 # with stand-ins for the other services
GATEWAY_URL=http://127.0.0.1:8080 uv run animation serve --port 8104
```

Layout: `src/animation_studio/` contains `plan.py` (sizes, poses, prompts and timing), `retarget.py` (fits a motion to a body, the same file as Wan's), `video.py` (FFmpeg), `studio.py` (the other services), `runs.py` (the work, step by step), `store.py` (projects) and `app.py` (FastAPI).
