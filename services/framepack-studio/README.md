# Framepack

This is one of the services of [AI Studio](../../README.md), which has its web UI (the `ui` folder here), starts it with `docker-compose.yml` and passes requests on to it. Paths below are the service's own: AI Studio serves `/api/…` as `http://<host>:8080/api/framepack/…`, and `http://<host>:8080/docs` documents them all.

A video generation studio for [FramePack](https://github.com/lllyasviel/FramePack) (HunyuanVideo). It is based on [FramePack Studio](https://github.com/FP-Studio/framepack-studio), with an HTTP API for every feature instead of its Gradio UI.

| Generation type | What it does |
|---|---|
| **Original** | Image-to-video (or text-to-video) with the original FramePack model. |
| **Original with Endframe** | Same, with an end frame whose influence you set. |
| **F1** | The FramePack F1 model, which generates forwards in time. |
| **Video**, **Video with Endframe**, **Video F1** | Extends an input video, optionally towards an end frame, and can join the result onto the source. |
| **Sequence** | One video through 2 to 10 keyframes: each gap between neighbouring keyframes is its own Original with Endframe segment with its own prompt and length, and the segments are joined into one video. With **Seamless transitions** on, each segment starts from the frame the previous one actually ended on, so the joins have no jump. |
| **Randomize** | One long video of a character that wanders between 2 to 30 pictures of its poses, for example for a compilation of idle animations. The order is random, and so is the length of each part, between a minimum and a maximum. Each part starts where the one before really ended, so there are no cuts. Some parts can stay in their pose, some can go where the model takes them, and the video can end where it began, to be looped. |

Every type runs in the same job queue. Other features:

- **Timestamped prompts**: give different prompts for different times, e.g. `[1s: waves hello] [3s: jumps]`, and choose how many sections to blend between them.
- **LoRAs**: works with most HunyuanVideo LoRAs, each with its own weight.
- **Compare** (XY plots): the same video with one, two or three settings changed step by step, put side by side in one video with labels.
- **Metadata**: the prompt and seed are stored in the output PNG; all other settings go into a JSON file. Load either back, or take the settings from a video in the list of outputs.
- **Presets**: named groups of settings per generation type. New workspaces can start with one of them.
- **Outputs**: every video made so far, with its settings, to look at or to go on with.
- **Queue**: it can be exported to a file and imported again. Videos that were still waiting when the app stopped can be resumed.
- **Face**: give any video a picture of a face its people should have. FramePack's own model gets it, through the encoder that also reads the start image, and if you like as one more finished frame. It guides the face rather than copying it; to make the faces of a finished video the same as a picture, use the Face tool.
- **Latent image options**: with no input image, start from noise, black, white or a green screen.
- **Prompt enhancer and captioner**: rewrite a prompt with an LLM, or caption the start image.
- **Post-processing**: ESRGAN upscaling with optional GFPGAN face restoration, RIFE frame interpolation, filters, loops, joining, and export to MP4, WebM or GIF. Steps run in any order, on one or more videos, and can be saved as a workflow. Filter settings can be saved as a look.
- **Frames**: take a video apart, delete frames, use one as a start or end frame, and make a video from the rest.
- **Caches**: MagCache or TeaCache speed up sampling.

## HTTP API

Generation jobs share one queue with those of the web UI. Post-processing jobs run one at a time on a worker of their own.

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/generate` | `prompt`, `model` (`original`/`f1`), optional `image` (start frame), `end_frame` (original only), `end_frame_strength`, `latent_type` (`noise`/`white`/`black`/`green`, used without an image) |
| POST | `/api/extend` | Video extension: `video` or `source_job`, `prompt`, `model` (`original` = Video, `f1` = Video F1), optional `end_frame`, `combine_with_source`, `context_frames` |
| POST | `/api/batch` | `images[]`, one job each with the same settings; seeds count up from `seed` unless `random_seeds` |
| POST | `/api/sequence` | `images[]` (2–10 keyframes, in order), `prompts` JSON list (one per segment; blank entries use `prompt`), `segment_seconds` JSON list (default: `seconds` each), `chain` (seamless joins, default true), `end_frame_strength` |
| POST | `/api/randomize` | `images[]` (2–30 poses, in any order), `prompt`, `prompts` JSON list (one per pose, added to `prompt` on the way to it), `total_seconds`, `min_seconds` and `max_seconds` of a part, `stay` and `free` (shares of the parts that stay in a pose, or have no target), `loop`, `end_frame_strength`, `count`. The seed decides the order too |
| POST | `/api/plot` | `x`, `y` and `z` (JSON, e.g. `{"axis": "steps", "values": "15-30 [3]"}`; `y` and `z` are optional), otherwise like `/api/generate`. `/api/options` has the axes |
| POST | `/api/enhance` · `/api/caption` | `prompt` → a more detailed prompt · `image` → a prompt describing it |
| POST | `/api/postprocess` | `video` or `source_job`, or several with `videos[]` and `source_jobs` (JSON list), and `operations` JSON: a chain of `upscale`, `interpolate`, `filters`, `loop` and `export` steps |
| POST | `/api/upscale` | Real-ESRGAN: `model`, `scale`, `tile`, `enhance_face` (GFPGAN), `denoise`, `streaming` |
| POST | `/api/interpolate` | RIFE: `interpolation` (`none`/`2x`/`4x`), `speed`, `streaming` |
| POST | `/api/filters` | `values` JSON: `brightness`, `contrast`, `saturation`, `temperature`, `sharpen`, `blur`, `denoise`, `vignette`, `s_curve_contrast`, `film_grain_strength` |
| POST | `/api/loop` · `/api/export` | `type` (`loop`/`ping-pong`), `loops` · `format` (`mp4`/`webm`/`gif`), `quality`, `max_width`, `name` |
| POST | `/api/join` | `videos[]` and/or `source_jobs` JSON list, in order |
| POST | `/api/analyze` | `video`: format, size, frame rate, length and audio |
| GET / PUT / DELETE | `/api/workflows/{name}` · `/api/filter-presets/{name}` | saved chains of operations · saved filter settings (GET without a name lists them all) |
| GET | `/api/outputs` | the videos made so far, newest first, with links to each one's video, thumbnail, last frame and settings; `limit`, `offset` |
| GET · POST | `/api/frames` | the videos that were taken apart · take one apart: `video` or `source_job`, `every` (keep every Nth frame) |
| GET / DELETE | `/api/frames/{name}` · `/api/frames/{name}/{frame}` | the frames of a video, or delete them all · one frame (GET only) |
| POST | `/api/frames/{name}/delete` · `/api/frames/{name}/video` | delete `frames` (JSON list) · make a video from the rest: `fps`, `title` |
| GET · DELETE | `/api/jobs` | list jobs, newest first · cancel every queued job |
| DELETE | `/api/jobs/finished` | take the finished jobs out of the list; their files stay |
| GET / DELETE | `/api/jobs/{id}` | poll or cancel a job; `DELETE` with `?remove=true` takes a finished one out of the list |
| POST | `/api/jobs/{id}/save` | keep the result of a post-processing job that is only temporary (see `toolbox_autosave_enabled` in the settings) |
| GET · POST | `/api/queue/export` · `/api/queue/import` | the unfinished generation jobs with their images as a zip file · queue the jobs of such a file (`file`) |
| GET / DELETE · POST | `/api/queue/saved` · `/api/queue/resume` | how many videos were waiting when the app stopped, or forget them · make them now |
| GET | `/api/jobs/{id}/videos/0` | the result video (while a generation runs, the video so far); `?download=true` |
| GET | `/api/jobs/{id}/files/metadata` · `/files/image` | the metadata JSON and start frame of a generation |
| GET | `/api/jobs/{id}/preview` | latest latent preview (PNG) while a generation runs |
| GET | `/api/last-state` · `/api/last-state/files/{name}` | the settings of the last generation started in the web UI (what its Restore button loads) · one of its inputs (`input_image`, `input_video`, `end_frame_image`, `face_image`, `sequence_image_N`, `batch_image_N`) |
| GET | `/api/health` · `/api/options` · `/api/loras` · `/api/presets` · `/api/models` | status (with RAM and VRAM use, to watch a long queue), field choices and ranges, LoRAs, saved presets, checkpoints and their download state |
| POST | `/api/metadata` | `file` (the JSON or PNG saved with a video) → the settings it was made with |
| GET | `/api/size` | `width` and `height`, and with a start image `image_width` and `image_height` → the size the video will have |
| GET · PUT | `/api/settings` | settings for every job, e.g. compression, GPU memory to keep free, what a new workspace starts with |
| POST | `/api/cleanup` | delete temporary files |
| POST | `/api/unload` | free every loaded model and its VRAM |

The generation endpoints share these options: `seed` (omit or `-1` for random), `seconds`, `width`, `height`, `steps`, `cfg`, `distilled_cfg`, `cfg_rescale`, `latent_window_size`, `blend_sections`, `negative_prompt`, `cache` (`magcache`/`teacache`/`none`) with `magcache_threshold`, `magcache_max_skips`, `magcache_retention`, `teacache_steps` and `teacache_threshold`, `loras` (JSON `{"name": weight}`), `save_metadata`, `face` (a picture of a face the people in the video should have) with `face_strength` (0–1) and `face_hold` (also give it to the model as a finished frame: stronger, but more than the face can get into the video), and `preset`. A `preset` is one saved in the UI for that generation type; the fields you send override it. Prompts can use timestamps, as in the UI.

**Long videos** need hardly more RAM than short ones: finished frames wait in a temporary file in the outputs folder until the video is done, about 37 MB for each second at 640x640. Upscaling and interpolating still read the whole video into RAM, unless `streaming` is on (**Use less memory** in the web UI).

Every operation returns a job (`202`) that you poll; send `wait=true` to block until it finishes instead. `source_job` takes the video of a finished job, so results can be chained without downloading them: a job's ID (`<id>/1` for its second video), or the `id` of an item in `/api/outputs`. A job's `status` is `queued`, `running`, `done`, `error` or `cancelled`.

```bash
curl -F prompt="[1s: the fox looks up] [3s: it runs into the snow]" -F image=@fox.png -F seconds=5 -F wait=true http://localhost:8080/api/framepack/generate
curl -F video=@clip.mp4 -F prompt="the camera keeps panning" -F model=f1 -F wait=true http://localhost:8080/api/framepack/extend
curl -F source_job=<id> -F operations='[{"op":"upscale","model":"RealESRGAN_x2plus"},{"op":"interpolate","interpolation":"2x"},{"op":"export","format":"gif","max_width":512}]' \
     -F wait=true http://localhost:8080/api/framepack/postprocess
curl -o fox.mp4 "http://localhost:8080/api/framepack/jobs/<id>/videos/0?download=true"
```

## Where files go

Everything the app writes lives under two folders, which both default to the project folder:

| Variable | Holds |
|---|---|
| `FRAMEPACK_DATA_DIR` | `.framepack/` (settings and presets), `outputs/`, `loras/`, `queue.json`, `queue_images/`, `input_files/`, `temp/` |
| `FRAMEPACK_CACHE_DIR` | `hf_download/` (Hugging Face models), `model_esrgan/`, `model_gfpgan/`, `model_rife/`, `ffmpeg/` |

The Docker image sets them to `/data` and `/data/cache`. The first start downloads the text encoders, VAE and image encoder before the service answers; each model family (about 25 GB) follows when it is first used.

## Development

```bash
pip install -r requirements-dev.txt
pytest           # API tests against the real job queue with a fake worker: no GPU, torch or weights needed
```

## Credits

Based on [FramePack Studio](https://github.com/FP-Studio/framepack-studio) and its contributors, under the Apache 2.0 license (see `LICENSE`).

Many thanks to [Lvmin Zhang](https://github.com/lllyasviel) for the original [FramePack](https://github.com/lllyasviel/FramePack) code, to [Rickard Edén](https://github.com/neph1) for the LoRA code, and to [Zehong Ma](https://github.com/Zehong-Ma) for [MagCache](https://github.com/Zehong-Ma/MagCache): Fast Video Generation with Magnitude-Aware Cache.

    @article{zhang2025framepack,
        title={Packing Input Frame Contexts in Next-Frame Prediction Models for Video Generation},
        author={Lvmin Zhang and Maneesh Agrawala},
        journal={Arxiv},
        year={2025}
    }

    @misc{zhang2025packinginputframecontext,
        title={Packing Input Frame Context in Next-Frame Prediction Models for Video Generation},
        author={Lvmin Zhang and Maneesh Agrawala},
        year={2025},
        eprint={2504.12626},
        archivePrefix={arXiv},
        primaryClass={cs.CV},
        url={https://arxiv.org/abs/2504.12626}
    }
