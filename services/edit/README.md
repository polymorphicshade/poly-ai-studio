# Edit

This is one of the services of [AI Studio](../../README.md), which has its web UI (the `ui` folder here), starts it with `docker-compose.yml` and passes requests on to it. Paths below are the service's own: AI Studio serves `/api/…` as `http://<host>:8080/api/edit/…`, and `http://<host>:8080/docs` documents them all.

A simple video editor, in which any clip can be changed with words: "Make it snow", "Replace the car with a horse", "Turn it into a watercolour". The changes are made by [Bernini-R](https://github.com/bytedance/Bernini) (14B, Apache 2.0). If [Qwen Chat](../qwen-chat/README.md) is running, it can look at the clip and word a change better; nothing else here needs another tool.

1. **Files**: add videos, pictures and music, or take a video that another tool here has made. The first ones go straight onto the timeline.
2. **On the timeline**, cut clips, pull at their ends, drag them into another order, and add titles and sounds. Click on something to see its settings under **Details**: speed, volume, transitions, fades, letters.
3. **Change**: say what is to be different in the clip, and what stays. Up to five seconds change at once; the part is marked on the timeline. **Try** does it for two seconds.
4. **Compare** the new video with the old one. **Use it** puts it in the place of the old part. The original stays, and under **Details** you can go back to it, or to any other version, at any time.
5. **Finish** makes one video of it all. That needs no GPU.

Work goes on when you close the page. The keys are listed under Details while nothing is selected.

## What works best

- **Say what stays**, not only what changes: "Replace the red car with a brown horse that trots at the same speed. The street, the people and the movement of the camera stay as they are." **Word it better** does this for you.
- **One change at a time.** Use the result, then change that again.
- **Pictures to go by**, up to four, show a person, a thing, clothes, a place or a style. Say what is taken from which: "He wears the coat from picture 1."
- **Try first, then keep the seed**: **Use its settings** fills in everything of a video that you liked.
- The whole picture is made anew, with 16 or 24 frames per second and at most 848 pixels on the longer side. In a large video, the changed part is less sharp than the rest. **Smooth movement** makes up the missing frames in the finished video.
- For scenes longer than five seconds, cut them where the camera changes. Two parts that are changed separately don't look exactly the same where they meet.
- To give someone another face, [Face](../face/README.md) is more exact. It also changes nothing else in the picture.

Only change videos of people who agree to it.

## Qualities

| | Model | Steps | Download |
|---|---|---|---|
| **Draft** | The small one (1.3B). For a first impression of what the words do | 20 | 15 GB |
| **Fast** | The large one (14B), with an addition that needs few steps | 4 | 34 GB |
| **Best** | The large one. It follows the words more closely, and takes at least 20 times as long as Fast | 40 | 34 GB |

They share most of their files: 12 GB are the same for all three, and Fast and Best have the same large model. They download when you first use them, or beforehand:

```bash
docker compose run --rm edit edit download fast      # or draft, or best
```

It is made for a GPU with 24 GB. A computer with 16 GB of RAM is enough, since only one part of the model is loaded at a time, from the disk straight to the GPU. Each change therefore begins with loading, and an SSD helps much. If the GPU's memory isn't enough, choose the picture size 640, a shorter part, or fewer pictures to go by.

`EDIT_VARIANT` in `.env` chooses how much the large model is compressed: `q4_k_m` (2 × 9.7 GB), `q5_k_m` (2 × 10.8 GB) or `q8_0` (2 × 15.4 GB). The larger ones are more exact, and leave less room for the video.

## API

```bash
S=http://localhost:8080/api/edit

curl $S/projects -H 'Content-Type: application/json' -d '{"name": "Holiday"}'
curl $S/projects/<id>/media -F file=@street.mp4                         # its id is needed below
curl $S/projects/<id>/changes -H 'Content-Type: application/json' \
  -d '{"media": "<media id>", "start": 2, "seconds": 5, "prompt": "Make it snow. The people and the street stay as they are.", "wait": true}'
curl -o snow.mp4 $S/projects/<id>/media/<result>                         # the job's result is the id of the new video
```

To put it all together, send the timeline and have the video made:

```bash
curl -X PUT $S/projects/<id>/timeline -H 'Content-Type: application/json' -d '{
  "clips": [
    {"id": "a", "media": "<media id>", "start": 0, "end": 2},
    {"id": "b", "media": "<result>", "start": 0, "end": 5, "transition": "fade", "seconds": 0.5}
  ],
  "titles": [{"id": "t", "text": "Winter", "at": 0.5, "seconds": 2}]
}'
curl $S/projects/<id>/export -H 'Content-Type: application/json' -d '{"height": 1080, "wait": true}'
curl -o finished.mp4 $S/projects/<id>/exports/<result>
```

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/options` | The qualities, what they still have to download, and whether Qwen Chat is running |
| GET | `/api/title` | A title as a transparent picture, as it will be in the video |
| GET / POST | `/api/projects` | All projects · a new one: `name` |
| GET / PATCH / DELETE | `/api/projects/{id}` | Everything about one · change its `name` · delete it |
| POST | `…/media` | Add a video, a picture or a sound |
| GET / DELETE | `…/media/{media}` | The file · delete it, if it isn't on the timeline |
| GET | `…/media/{media}/look` | What the timeline shows of it |
| PUT | `…/timeline` | All of the timeline: `clips`, `titles`, `sounds`, `shape`, `fit`, `fps`, `ending` |
| POST | `…/changes` | Change a part of a video. The answer is a job |
| POST | `…/improve` | Have Qwen Chat word a change better |
| POST | `…/export` | Make the finished video. The answer is a job |
| GET / DELETE | `…/exports/{export}` | A finished video |
| GET / DELETE | `/api/jobs/{job}` | How a job is going · cancel it, or take it out of the list |
| GET | `/api/jobs/{job}/preview` | What a changed video looks like so far |

Clips follow each other without gaps, in the order of the list. In a transition, two of them overlap. `"wait": true` lets `changes` and `export` answer when they are done.

## Files

Projects are in `CONFIG_DIR/edit`, with copies of all files that were added, and the changed videos. Finished videos are in `OUTPUTS_DIR/edit`, and stay when you delete a project. The models are in `MODELS_DIR/edit`.

## Development

```bash
uv run pytest                 # without a model. With PyTorch and requirements.txt installed, its parts are tested too
GATEWAY_URL=http://127.0.0.1:8080 uv run edit serve --mock --port 8106      # inverts the colours instead of using the model
```

Layout: `src/edit_studio/` contains

- `timeline.py` (where everything is, in frames), `render.py` (the finished video), `titles.py`, `media.py` and `ffmpeg.py`. The web UI does the same sums in `ui/timeline.ts`.
- `engine.py` (the course of a change), `network.py` (Bernini-R), `sampler.py`, `weights.py` (what is downloaded) and `prompts.py`
- `chat.py` (Qwen Chat), `jobs.py`, `store.py` (projects) and `app.py` (FastAPI)
