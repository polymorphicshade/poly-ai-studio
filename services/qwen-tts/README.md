# Qwen TTS

This is one of the services of [AI Studio](../../README.md), which has its web UI (the `ui` folder here), starts it with `docker-compose.yml` and passes requests on to it. Paths below are the service's own: AI Studio serves `/api/…` as `http://<host>:8080/api/qwen-tts/…`, and `http://<host>:8080/docs` documents them all.

A toolkit around [Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS) with a REST API and a command line.

| Feature | Web UI mode | API | CLI |
|---|---|---|---|
| Voice design from a text description | Voice Design | `POST /api/tts/design` | `qwen-tts design` |
| Emotion & prosody control | Emotion & Prosody | `POST /api/tts/control` | `qwen-tts control` |
| Zero-shot voice cloning (≥ 3 s clip) | Voice Clone | `POST /api/tts/clone` | `qwen-tts clone` |
| Cross-lingual voice cloning | Cross-lingual | `POST /api/tts/cross-lingual` | `qwen-tts cross-lingual` |
| 50-voice library (+ your saved clones) | Voice Library | `POST /api/tts/voice`, `GET/POST/DELETE /api/voices` | `qwen-tts speak`, `qwen-tts voices` |
| Preset voice + style instruction | Style | `POST /api/tts/style` | `qwen-tts style` |
| Speech-to-text for reference clips (Whisper) | automatic in the clone modes | `POST /api/transcribe` | `qwen-tts transcribe` |
| Cloned voice with full emotion/style control | Styled Clone | `POST /api/tts/styled-clone` | `qwen-tts styled-clone` |
| Your own recording in another voice | Convert voice | `POST /api/tts/convert` | `qwen-tts convert` |

Supported languages: Chinese, English, Japanese, Korean, German, French, Russian, Portuguese, Spanish, Italian (or `Auto`).

## Automatic reference transcripts

Cloning is most faithful when the Base model gets the transcript of the reference clip. If you leave the transcript empty, it is generated with Whisper (`openai/whisper-large-v3-turbo`, ~1.6 GB, downloaded on first use):

* **Web UI**: uploading or recording a clip fills the empty *Reference transcript* box. Check it and fix it if needed. *Transcribe with Whisper* runs it again on demand.
* **API / CLI**: a clone, cross-lingual or save-voice request without `ref_text` is transcribed on the server. The transcript is returned as `ref_text_auto` in the result metadata. `POST /api/transcribe` and `qwen-tts transcribe clip.wav` return a transcript on their own.
* Saved voices that have no transcript get one the first time they are used, and it is stored with the voice.

Pass `x_vector_only` (`--x-vector-only`) to skip the transcript, or set `TTS_AUTO_TRANSCRIBE=0` to turn auto-transcription off. Either way, cloning without a transcript uses the speaker embedding only. If transcription fails, the request still succeeds in embedding-only mode and returns a warning.

## Granular control

Structured controls are compiled into an instruction for the model:

| control | values |
|---|---|
| emotion | neutral, joy, excitement, tenderness, calm, sadness, anger, fear, panic, surprise, incredulity, disgust, sarcasm, nervousness, pride |
| intensity | slight, moderate, strong, extreme |
| delivery | normal, whisper, soft, breathy, loud, shouting, crying, laughing, trembling |
| pace | very_slow, slow, normal, fast, very_fast |
| pitch | very_low, low, normal, high, very_high |
| intonation | natural, flat, rising, falling, expressive |
| pauses | natural, none, few, frequent, dramatic |

Inline markup works in every mode:

```
I told you not to open that door! [pause 800ms] [style: whispering, terrified]It's right behind you.[/style]
```

* `[pause]` inserts 0.5 s of silence. `[pause 800ms]`, `[pause 1.5s]` and `[pause 2]` set an explicit length.
* `[style: …]…[/style]` adds an instruction for that span only. Cloned voices ignore it, because the Base model takes no instructions. Use Styled Clone to style a cloned voice.

## Styled Clone

The Base model that clones voices takes no instructions, so plain clones can't follow emotion or style controls. Styled Clone works around this in two steps:

1. A **performer** speaks the text with every control (emotion, intensity, delivery, pace, pitch, intonation, pauses, free-text instruction and `[style:…]` markup). The performer is a native speaker or designed preset, a voice you describe, or by default a VoiceDesign voice picked to match the target's pitch range.
2. **Zero-shot voice conversion** gives that performance the cloned voice's timbre and keeps its timing and intonation. It uses [Seed-VC](https://github.com/Plachtaa/seed-vc) (best quality), or [OpenVoice v2](https://github.com/myshell-ai/OpenVoice) as a lighter, faster fallback.

The target can be an uploaded or recorded clip, a saved clone or a designed preset. A performer close to the target's gender and pitch converts best. Output is 22.05 kHz.

Setup: both converters run from a source checkout, because their PyPI packaging pins old numpy/protobuf versions that conflict with qwen-tts. A script sets this up:

```sh
uv run python scripts/setup_vc.py           # add --only seed-vc to skip OpenVoice, --load to also fetch the weights now
```

It installs the `vc` extra (`uv sync --extra qwen --extra vc`), checks out Seed-VC and OpenVoice at their tested commits into `data/vendor/` (or `TTS_SEED_VC_DIR` / `TTS_OPENVOICE_DIR`), and checks that qwen-tts can load them. You can rerun it safely. Otherwise the weights download from Hugging Face on first use.

```sh
qwen-tts styled-clone "I can't believe you did this!" --ref-audio me.wav --emotion anger --intensity strong --delivery shouting
qwen-tts styled-clone "Come closer..." --voice me --performer serena --delivery whisper --vc-steps 40
curl -X POST localhost:8080/api/qwen-tts/tts/styled-clone -F text="No way!" -F ref_audio=@me.wav \
  -F controls='{"emotion":"surprise","intensity":"strong"}' -F conversion='{"steps":30}' -o styled.wav
```

Conversion options are `steps` (Seed-VC diffusion steps, default 25: 30–50 sound best, 4–10 are fast), `cfg_rate` (Seed-VC guidance, default 0.7) and `tau` (OpenVoice, default 0.3). `GET /api/info` reports which converters are installed under `voice_conversion`.

## Voice conversion

Convert voice takes a recording instead of text. It keeps the words, timing and delivery and changes the voice, with the same converters, setup and options as Styled Clone. Qwen3-TTS itself is only used to render a built-in voice's reference clip, the first time that voice is picked.

The new voice is any library voice (native, designed or saved) or a clip of 3 seconds or more. To use a voice made with Voice Design, save a result to the library or pass it as the clip. Accent and speaking style come from the recording, not from the new voice.

```sh
qwen-tts convert me.wav --voice noir_detective -o detective.wav
qwen-tts convert me.wav --ref-audio designed.wav --vc-steps 40
curl -X POST localhost:8080/api/qwen-tts/tts/convert -F source_audio=@me.wav -F voice_id=noir_detective -o detective.wav
```

## Voice library

* **9 native speakers** (`vivian`, `serena`, `uncle_fu`, `dylan`, `eric`, `ryan`, `aiden`, `ono_anna`, `sohee`) from the CustomVoice model. They accept style instructions directly. Converting a recording to one of them renders a reference clip first, which is cached in `data/presets/` too.
* **41 designed presets** spanning children to seniors, many character roles and all 10 languages (e.g. `narrator_deep`, `noir_detective`, `grandma_story`, `zh_storyteller`, `ja_anime_hero`, `fr_parisian`). The first time a preset is used, a reference clip is rendered with VoiceDesign and cached in `data/presets/`. Plain requests then clone that clip, so the timbre stays the same every time. Requests with a style instruction re-run VoiceDesign with the description plus the style.
* **Your clones**: save one with `qwen-tts voices add`, `POST /api/voices` or the UI. They are stored in `data/voices/`.

`qwen-tts voices list` lists every voice.

## CLI

```sh
qwen-tts design "Welcome back, traveler." -d "Deep male voice with a slight rasp, calm authoritative narrator" -o narrator.wav
qwen-tts control "No way!" --voice sohee --emotion panic --intensity extreme --delivery shouting
qwen-tts clone "New words in my voice." --ref-audio me.wav --ref-text "What I said in the clip." --save-as "Me"
qwen-tts cross-lingual "Bonjour à tous !" -t fr --voice me          # or --ref-audio clip.wav --ref-text ...
qwen-tts speak "Ready for the big game?" --voice sports_commentator
qwen-tts style "You actually won?" --voice serena -i "sound incredulous and excited"
echo "Text from a pipe" | qwen-tts speak --voice aiden -o - > out.wav
qwen-tts transcribe me.wav -l en                                  # Whisper transcript of a clip
```

Common options: `-l/--language`, `-o/--output` (`-` writes to stdout), `--json` (prints metadata), `--seed`, `--temperature`, `--top-p`, `--top-k`, `--max-new-tokens`, `--text-file`.

## Generation options

These sampling options tune how a take sounds. Leave them unset to use the model defaults. The web UI shows this advice next to each box, `qwen-tts <command> --help` prints it, and `GET /api/info` returns it as `generation_options`.

| option | default | what it does |
|---|---|---|
| `temperature` | 0.9 | Lower (0.6–0.8) gives a steadier read. Higher (1.0–1.2) gives livelier intonation but can slur or glitch. |
| `top_p` | 1.0 | Lower (0.8–0.95) trims unlikely sounds, so speech is cleaner but flatter. |
| `top_k` | 50 | Smaller (10–30) is safer and more monotone. Larger allows more variety. |
| `repetition_penalty` | 1.05 | Raise it to 1.1–1.2 if the voice stutters or loops. Too high distorts the voice. |
| `max_new_tokens` | 8192 | Caps the audio length per segment (about 12 tokens per second). |
| `seed` | random | The same seed, text and settings give the same take. Fix it, then change one option at a time. |

By default the CLI loads models in-process. For scripting many calls, add `--server http://<host>:8080/api/qwen-tts` (or set `TTS_SERVER`) so the models stay loaded between calls.

## API

Synthesis endpoints return `audio/wav`. Metadata (duration, effective instruction, warnings, …) comes back in the `X-TTS-Metadata` header as URL-encoded JSON. JSON endpoints accept an optional `generation` object; multipart endpoints take it as a JSON string field.

```sh
curl -X POST localhost:8080/api/qwen-tts/tts/style -H 'Content-Type: application/json' \
  -d '{"text":"You actually won?","voice_id":"serena","instruct":"sound incredulous"}' -o out.wav
curl -X POST localhost:8080/api/qwen-tts/tts/clone -F text="Hello there" -F ref_audio=@me.wav -F ref_text="..." -o clone.wav
```

## Configuration (environment variables)

`.env` in the repository's root has names of its own for the common ones; the rest can be added under `environment:` in `docker-compose.yml`.

| variable | default |
|---|---|
| `TTS_BACKEND` | `qwen` (`mock` for placeholder tones) |
| `TTS_DEVICE` | `auto` (`cuda:0`, `cpu`) |
| `TTS_DTYPE` | `bfloat16` |
| `TTS_ATTN` | `auto` (flash_attention_2 if installed, else sdpa) |
| `TTS_CUSTOM_VOICE_MODEL` / `_VOICE_DESIGN_MODEL` / `_BASE_MODEL` | the `Qwen/Qwen3-TTS-12Hz-1.7B-*` checkpoints |
| `TTS_MAX_LOADED_MODELS` | `3` (least recently used model is unloaded first) |
| `TTS_DATA_DIR` | `./data` |
| `TTS_MIN_REF_SECONDS` / `_MAX_REF_SECONDS` | `3` / `60` |
| `TTS_AUTO_TRANSCRIBE` | `1` (transcribe reference clips that have no transcript; `0` to disable) |
| `TTS_ASR_MODEL` | `openai/whisper-large-v3-turbo` |
| `TTS_VOICE_CONVERTER` | `auto` (converter for Styled Clone and Convert voice: Seed-VC if installed, else OpenVoice; or `seed-vc` / `openvoice`) |
| `TTS_SEED_VC_DIR` / `_OPENVOICE_DIR` | `<data dir>/vendor/seed-vc` / `<data dir>/vendor/OpenVoice` |

The 0.6B CustomVoice checkpoint ignores instructions, so the defaults use 1.7B.

## Development

```sh
uv run pytest                            # uses the mock backend; no GPU needed
uv run qwen-tts --backend mock serve     # the API with placeholder tones, on port 8000
uv sync --extra qwen                     # the real models
```

Layout: `src/poly_tts/` contains `engine.py` (the feature logic), `backends/` (qwen, mock), `asr.py` (Whisper transcription), `vc.py` (voice conversion), `controls.py` (controls and markup), `voices.py` and `library.py` (the voice library), `api/` (FastAPI) and `cli.py`.
