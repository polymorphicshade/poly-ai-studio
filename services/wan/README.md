# Wan

This is one of the services of [AI Studio](../../README.md), which has its web UI (the `ui` folder here), starts it with `docker-compose.yml` and passes requests on to it. Paths below are the service's own: AI Studio serves `/api/…` as `http://<host>:8080/api/wan/…`, and `http://<host>:8080/docs` documents them all.

A picture of a character and a video of a movement become a video of the character making that movement. The model is [Wan2.2-Animate-14B](https://huggingface.co/Wan-AI/Wan2.2-Animate-14B).

| Mode | What it does |
|---|---|
| **Animate** | The character moves like the person in the video, in its own picture |
| **Replace** | The character takes the place of the person in the video. The rest of the video stays, and the light is matched |
| **From a picture** | A picture and a sentence become a video of up to 8 seconds, without a video to follow. Cut-out pictures stay transparent |

The third mode uses [Wan2.2-I2V-A14B](https://huggingface.co/Wan-AI/Wan2.2-I2V-A14B), and [Wan-Alpha](https://huggingface.co/htdong/Wan-Alpha-I2V) for transparent pictures.

- **Motions**: a library of clips, such as the animations of a game character, to use with any picture. Results can go into it too.
- **Check the motion** draws the skeleton over the character in seconds, before the long part.
- **Fit the motion to the character**: body proportions (each limb keeps its direction and gets the character's length), size and position only, or as in the video.
- Use a part of a video, follow one of several people, smooth the poses, leave out fingers or facial expressions.
- **Fast** makes a video in 6 steps with the LightX2V LoRA; **Quality** takes 20.
- **Face**: with a picture of a face as well, the video's face is made a second time, close up and from that picture, so it stays the same in every frame. Both versions are kept to compare.
- Your own LoRAs for Wan 2.1 or 2.2 with 14B, from `WAN_LORAS_DIR`.
- Videos of any length, made in parts of 77 frames that continue each other. Download as MP4, WebM or GIF.

### From a picture

- **Repeat without a jump** ends the video with the picture it starts with, for walk cycles, idle animations and backgrounds. **Last picture** ends it with any other.
- **Transparent** pictures (a PNG or WebP that is cut out) are put into the middle of the frame with some room to move in, and stay transparent in the result. Download it as a sprite sheet, a PNG for every frame, an animated PNG, a WebM or a GIF. Only MP4 can't be transparent.
- Pictures up to 256 pixels are taken for pixel art: they are enlarged with hard edges. The result is a normal video, not pixel art; the Pixel Art tool makes real sprites.
- **Fast** makes a video in 4 steps with the Lightning LoRA. **Quality** takes 20 steps with guidance, about ten times as long, and things move more.
- Your own LoRAs for it often come in pairs. Choose both: a file with `high` or `low` in its name is used by the half of the model it belongs to.

## What works best

- A picture from the front that shows as much of the body as the motion needs. If only the head and shoulders are visible, the model has to make up the rest.
- A video of one person whose whole body can be seen, without cuts. Rendered game characters work if their body looks like a person's. Turn **Facial expressions** off if they have no face that moves.
- For **Replace**, a character about as wide as the person in the video. For a bigger one, give it more room under **Motion**.

If the pose detector finds no body in the picture (animals, very simple drawings), the motion is used as it is in the video, and the result says so.

## Models

They download when they are first used. Each needs another 13.2 GB once, for what they share, and 3.6 GB for the fast mode and the relighting.

| Name | Download | |
|---|---|---|
| `q8_0` | 18.7 GB | Looks like the original. On 24 GB only for 480p and short parts |
| `q6_k` | 14.6 GB | Close to the original, at 480p |
| `q5_k_m` | 13.0 GB | A little better than the default |
| `q4_k_m` | 11.5 GB | The default, chosen to leave room for 720p on 24 GB |
| `q3_k_m` · `q2_k` | 8.6 · 6.5 GB | For 16 and 12 GB |

For **From a picture**, the same names mean two models of 15.4, 12.0, 10.8, 9.7, 7.2 or 5.3 GB each. They take turns: only the one in use is on the GPU, loaded from the disk and never kept in RAM, unless the card has room for both. So a fast disk helps, and the first steps of each video wait for it. The fast mode needs 2.5 GB more, and transparency 4.2 GB. What the models share is downloaded once for both.

The names are for `WAN_VARIANT` in `.env`, and for `variant` in the API. If the GPU's memory isn't enough, choose 480p, a smaller model, or fewer **Frames per part**.

## API

```bash
S=http://localhost:8080/api/wan

curl $S/animate -F image=@knight.png -F video=@sword-swing.mp4
curl $S/animate -F image=@knight.png -F video=@street.mp4 -F mode=replace -F start=2 -F seconds=5
curl $S/animate -F image=@knight.png -F video=@sword-swing.mp4 -F face=@knight-face.png
curl $S/face -F face=@me.png -F video=@street.mp4 -F person=left       # only the face of a finished video
curl $S/image-to-video -F image=@castle.png -F prompt="The flags wave in the wind. Fixed camera." -F loop=true
curl $S/image-to-video -F image=@orc-cut-out.png -F prompt="The orc roars and beats his chest" -F seconds=2
curl $S/jobs/<id>                                                   # until status is done
curl -o knight.mp4 "$S/jobs/<id>/videos/0?download=true"
curl -o knight.gif "$S/jobs/<id>/videos/0?format=gif&fps=15&width=400"

curl -o orc.png "$S/jobs/<id>/videos/0?format=sheet&fps=8"            # a transparent sprite sheet

curl $S/motions -F name="Sword swing" -F video=@sword-swing.mp4     # into the library
curl $S/animate -F image=@orc.png -F motion=<motion id>
```

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/animate` | `image`, and one of `video`, `motion` (of the library) and `source_job` (an earlier result); optional `prompt`, `face` (a picture; the face is then made again from it) and all options |
| POST | `/api/image-to-video` | `image`; optional `last_image`, `prompt` and its own options, such as `seconds`, `loop` and `transparent` (`auto`, `on`, `off`) |
| POST | `/api/motion` | The same without the model: the skeleton over the character. `image` is optional |
| POST | `/api/face` | `face` (a picture) and a video as above: gives someone in the video that face. Everything else, the size, the frame rate and the sound stay as they are. `person`, or `person_x`, `person_y` and `person_at`, say whose; `face_area` is `face` or `head`; with `keep=false` the result isn't put in the outputs |
| POST | `/api/face/check` · `/api/face/find` | The same `video` with what would be made again in red, in seconds · `image`: where the faces are, in the job's `info.faces` |
| GET | `/api/options` | Every option with its default and limits |
| GET / DELETE | `/api/jobs` · `/api/jobs/{id}` | All jobs · one, or cancel it. `?remove=true` takes a finished one out of the list |
| GET | `/api/jobs/{id}/videos/0` · `/preview` · `/extras/pose` | The video (`format`: `mp4`, `webm`, `gif`, `png` (animated), `sheet` or `zip`; `fps`, `width`, `quality`, `download`) · how it looks so far · the skeleton it was made with; `/extras/before` is the video before its face was made again, and `/extras/frames` a transparent one without any loss |
| GET / POST | `/api/motions` | The library · add a clip: `name`, `video` or `source_job`, `start`, `seconds` |
| PATCH / DELETE | `/api/motions/{id}` | Rename · delete. `/video` and `/thumbnail` show it |
| GET | `/api/models` · `/api/loras` | Models with their state · your LoRAs |
| POST | `/api/models/download` · `/api/models/load` | `name`, and `image_to_video=true` for the models of that mode · `variant` |
| POST | `/api/unload` | Free the memory |

A job's `status` is `queued`, `running`, `done`, `error` or `cancelled`. With `wait=true` the answer comes when it is over.

## Files

Videos are in `OUTPUTS_DIR/wan`, one folder per job with the settings in `job.json`. The motion library is in `CONFIG_DIR/wan`.

## Development

```bash
python -m pytest                                      # needs PyTorch and diffusers, but no GPU and no downloads
WAN_ENABLE_MOCK=1 wan serve --variant mock            # draws the skeleton instead of making a video
```

Layout: `wan_animate/` contains `dwpose.py` (finds the poses), `retarget.py` (fits them to the character), `pose.py` (draws them the way the model knows), `sampler.py` (makes the video, part by part), `face.py` (cuts the face out of a video and puts the new one in), `clips.py` and `alpha.py` (videos from a picture, and their transparency), `models.py`, `variants.py` and `loras.py` (loading), `engine.py` (all of it together), `jobs.py`, `motions.py` and `api.py`. The Animation service has the same `retarget.py`; a test there compares the two.
