# ACE Step

This is one of the services of [AI Studio](../../README.md), which has its web UI (the `ui` folder here), starts it with `docker-compose.yml` and passes requests on to it. Paths below are the service's own: AI Studio serves `/api/…` as `http://<host>:8080/api/ace-step/…`, and `http://<host>:8080/docs` documents them all.

Songs with vocals and instrumental music of 10 seconds to 10 minutes with [ACE-Step 1.5](https://github.com/ace-step/ACE-Step-1.5), from a description and lyrics or from an existing song.

| Feature | Web UI mode | API | Models |
|---|---|---|---|
| A song from a description, lyrics or both | Song | `POST /api/music/generate` | all |
| The same song in another style | Cover | `POST /api/music/cover` | all |
| Make one part of a song new | Repaint | `POST /api/music/repaint` | all |
| Let a song go on for longer | Extend | `POST /api/music/extend` | all |
| Take one track out of a song | Extract track | `POST /api/music/extract` | base |
| Make a new track that fits a recording | Add track | `POST /api/music/add` | base |
| Make the arrangement around a single track | Accompany | `POST /api/music/complete` | base |
| Write a description and lyrics from an idea | the *Idea* box | `POST /api/write` | planner |
| Improve a description and lyrics | the *Improve* button | `POST /api/improve` | planner |

## Models

They are downloaded when they are first used, without an account. The first one brings 10.1 GB that all of them need, including `turbo` and the 1.7b planner.

| model | download | steps | |
|---|---|---|---|
| `turbo` (default) | included | 8 | Fast and clean. The best one to start with. |
| `sft` | +4.8 GB | 50 | Slower, with more detail. Follows the description more closely. |
| `base` | +4.8 GB | 50 | Knows every task, including the ones for single tracks. |
| `xl-turbo`, `xl-sft`, `xl-base` | +20 GB each | as above | Twice the size: better sound, slower. |

One of them is loaded at a time, together with the planner. When a request for a single track doesn't name a model, `base` is used.

The **planner** is a language model that writes songs, and works out the tempo, key, length and structure before the music is made. `ACE_STEP_PLANNER` chooses its size: `0.6b`, `1.7b` or `4b`. Turn *Plan the song first* off (`plan=false`) to skip it, which is faster.

## Writing a song

The **description** (`caption`, up to 512 characters) says what the music sounds like: *melancholic indie folk, fingerpicked guitar, soft female voice, rain in the background*.

The **lyrics** (up to 4096 characters) have a tag above each part:

```
[Verse 1]
Streetlights hum a tune I know

[Chorus]
Take me home the long way round

[Guitar Solo]

[Outro]
```

Without lyrics the music is instrumental. There are 50 languages for them, which `GET /api/info` lists. Tempo, key, time signature and length are worked out unless you set them.

A **reference** recording gives a new song or a cover its overall sound: timbre, mix and mood, not the melody.

## Starting from a song

The recording can be WAV, FLAC, OGG, MP3, M4A or a video with sound, up to 10 minutes and 250 MB.

* **Cover**: `similarity` is how closely to follow the melody and structure (about 0.2 only takes over the style), `keep_sound` how much of the original's sound itself to keep.
* **Repaint**: the part from `start` to `end`, in seconds. `freedom` is how far it may move away from what is around it. To change a line, give the whole lyrics with the new line in them.
* **Extend** adds `seconds` at the end, 10 minutes in total at most.
* **Tracks**: `vocals`, `backing_vocals`, `drums`, `percussion`, `bass`, `guitar`, `keyboard`, `synth`, `strings`, `brass`, `woodwinds` and `fx`.

## API

The endpoints under `/api/music` take form fields and return `audio/wav`. The details (seed, tempo, key, lyrics, warnings, …) are in the `X-TTS-Metadata` header as URL-encoded JSON. `/api/write` and `/api/improve` take and return JSON.

```sh
S=http://localhost:8080/api/ace-step

curl $S/write -H 'Content-Type: application/json' -d '{"idea": "a cheerful song about a lazy cat", "language": "en"}'
curl $S/music/generate -F caption="cheerful swing, brass, male voice" -F "lyrics=<lyrics.txt" -F language=en -F bpm=140 -o cat.wav
curl $S/music/generate -F caption="dark ambient, slow pads" -F instrumental=true -F duration=120 -o ambient.wav
curl $S/music/cover -F audio=@cat.wav -F caption="heavy metal, distorted guitars" -F similarity=0.8 -o metal.wav
curl $S/music/repaint -F audio=@cat.wav -F start=30 -F end=42 -F caption="cheerful swing, trumpet solo" -o solo.wav
curl $S/music/extract -F audio=@cat.wav -F track=vocals -o vocals.wav
```

Every music endpoint also accepts `model`, `steps`, `guidance`, `shift` and `seed`. The turbo models do at most 8 steps and have no guidance. `POST /api/unload` frees the GPU.

## Configuration (environment variables)

`.env` in the repository's root has the common ones; the rest can be added under `environment:` in `docker-compose.yml`.

| variable | default |
|---|---|
| `ACE_STEP_MODEL` | `turbo`: used when a request doesn't name one |
| `ACE_STEP_PLANNER` | `1.7b` (or `0.6b`, `4b`) |
| `ACE_STEP_OFFLOAD` | `0`. `1` keeps the parts that aren't in use in RAM: slower, for cards with less than 16 GB |
| `ACE_STEP_DEVICE` | `auto` (`cuda`, `cpu`) |
| `ACE_STEP_DATA_DIR` | `/data/cache/ace-step` in the image, else `./data` |
| `ACE_STEP_BACKEND` | `ace-step` (`mock` for placeholder tones) |

If an XL model runs out of memory, turn `ACE_STEP_OFFLOAD` on or choose a smaller planner.

## License

The code and the models of ACE-Step 1.5 are MIT.

## Development

```sh
uv run pytest                                         # uses the mock back end; no GPU, no downloads
uv run ace-step --backend mock serve --port 8102      # the API with placeholder tones
uv run ace-step --backend mock openapi > openapi.json # after a change of the API
```

The real models only run in the Docker image: the [Dockerfile](Dockerfile) adds PyTorch and a tested commit of the ACE-Step code.

Layout: `src/poly_ace_step/` contains `engine.py` (the feature logic), `backends/` (ace_step, mock), `models.py` (the models, languages, tracks and options), `audio.py` (reading recordings), `api/` (FastAPI) and `cli.py`.
