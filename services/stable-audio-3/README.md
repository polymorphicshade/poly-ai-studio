# Stable Audio 3

This is one of the services of [AI Studio](../../README.md), which has its web UI (the `ui` folder here), starts it with `docker-compose.yml` and passes requests on to it. Paths below are the service's own: AI Studio serves `/api/…` as `http://<host>:8080/api/stable-audio/…`, and `http://<host>:8080/docs` documents them all.

Sound effects and music with [Stable Audio 3](https://github.com/Stability-AI/stable-audio-3), from a description or guided by a recording.

| Feature | Web UI mode | API |
|---|---|---|
| A sound effect or music from a description | From text | `POST /api/audio/generate` |
| Turn a recording into something else, with the same timing | From a recording | `POST /api/audio/transform` |
| Make parts of a recording new | Replace a part | `POST /api/audio/inpaint` |
| Let a recording go on for longer | Extend | `POST /api/audio/extend` |

## Models

| model | for | longest | download |
|---|---|---|---|
| `small-sfx` (default) | sound effects: impacts, foley, ambience, creatures, machines | 2 min | 3.5 GB |
| `small-music` | short instrumental music, loops, single instruments | 2 min | 3.5 GB |
| `medium` | both, at the best quality | 6 min 20 s | 10.4 GB |

None of them can make understandable speech or singing. For songs with vocals, use [ACE Step](../ace-step/README.md).

### Getting the models

A model is downloaded when it is first used. Stability AI only lets accounts that have accepted its terms do that, so once:

1. Sign in to [Hugging Face](https://huggingface.co) and accept the terms on the page of each model you want: [small-sfx](https://huggingface.co/stabilityai/stable-audio-3-small-sfx), [small-music](https://huggingface.co/stabilityai/stable-audio-3-small-music), [medium](https://huggingface.co/stabilityai/stable-audio-3-medium).
2. [Make a token](https://huggingface.co/settings/tokens) that can read them.
3. Put it in `.env` as `HF_TOKEN=…` and run `docker compose up -d`.

After the download, neither the token nor the internet is needed.

## Writing a description

Write it in English. Name the source, the material, the place, the distance and the kind of recording: *heavy oak door creaks open slowly in a stone hallway, close, dry recording*. For music, name the genre, the instruments, the mood and the tempo: *lo-fi hip hop, dusty drums, warm electric piano, 80 BPM*.

It helps to say which of the two you want, by starting with `TrackType: SFX` or `TrackType: Music, VocalType: Instrumental`. *Kind of sound* in the web UI does that for you.

## Starting from a recording

The recording can be WAV, FLAC, OGG, MP3, M4A or a video with sound, up to 100 MB and as long as the model's longest sound.

* **From a recording** (`transform`) has a `strength`: about 0.45 changes the timbre, 0.6 the style, and 0.9 keeps only the rough shape. Beatboxing becomes a drum kit, a hummed whoosh becomes a spaceship.
* **Replace a part** (`inpaint`) takes one part (`start` and `end` in seconds) or several (`regions`).
* **Extend** adds `seconds` at the end.

Replacing and extending leave the rest of the recording as it was, except for a short crossfade where old and new meet.

## API

The endpoints under `/api/audio` take form fields and return `audio/wav`. The details (seed, duration, warnings, …) are in the `X-TTS-Metadata` header as URL-encoded JSON. All of them accept `model`, `steps` (default 8, which is what the models are made for) and `seed`.

```sh
S=http://localhost:8080/api/stable-audio

curl $S/audio/generate -F prompt="TrackType: SFX, glass bottle shatters on concrete, close" -F duration=3 -o glass.wav
curl $S/audio/transform -F audio=@beatbox.wav -F prompt="acoustic drum kit, dry room" -F strength=0.6 -o drums.wav
curl $S/audio/inpaint -F audio=@forest.wav -F regions='[{"start": 2, "end": 3.5}, {"start": 8, "end": 9}]' -o clean.wav
curl $S/audio/extend -F audio=@rain.wav -F prompt="steady rain on a tin roof" -F seconds=20 -o longer.wav
```

`GET /api/info` lists the models, their limits and whether they are downloaded. `POST /api/unload` frees the GPU.

## Configuration (environment variables)

`.env` in the repository's root has the common ones; the rest can be added under `environment:` in `docker-compose.yml`.

| variable | default |
|---|---|
| `STABLE_AUDIO_MODEL` | `small-sfx` (or `small-music`, `medium`): used when a request doesn't name one |
| `STABLE_AUDIO_MAX_LOADED_MODELS` | `3` (the model used longest ago is unloaded first) |
| `STABLE_AUDIO_DEVICE` | `auto` (`cuda`, `cpu`) |
| `STABLE_AUDIO_BACKEND` | `stable-audio` (`mock` for placeholder tones) |
| `HF_TOKEN` | none: see [Getting the models](#getting-the-models) |

## License

The code of Stable Audio 3 is MIT. The models are under the [Stability AI Community License](https://stability.ai/license), which allows commercial use for free below a yearly revenue of $1 million, and include a text encoder under the [Gemma terms](https://ai.google.dev/gemma/terms). Read them before you use the results commercially.

## Development

```sh
uv run pytest                                             # uses the mock back end; no GPU, no downloads
uv run stable-audio --backend mock serve --port 8101      # the API with placeholder tones
uv run stable-audio --backend mock openapi > openapi.json # after a change of the API
```

The real models only run in the Docker image: the [Dockerfile](Dockerfile) adds PyTorch and a tested commit of the Stable Audio 3 code.

Layout: `src/poly_stable_audio/` contains `engine.py` (the feature logic), `backends/` (stable_audio, mock), `models.py` (the models and options), `audio.py` (reading recordings, keeping the original), `api/` (FastAPI) and `cli.py`.
