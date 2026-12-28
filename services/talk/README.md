# Talk

This is one of the services of [AI Studio](../../README.md), which has its web UI (the `ui` folder here), starts it with `docker-compose.yml` and passes requests on to it. Paths below are the service's own: AI Studio serves `/api/…` as `http://<host>:8080/api/talk/…`, and `http://<host>:8080/docs` documents them all.

Makes the face in a picture speak: for videos, and for assistants and other apps that need a face. The mouth follows the words, the head moves with them, and the eyes blink. The model is [SoulX-FlashHead](https://github.com/Soul-AILab/SoulX-FlashHead), which is made for exactly this. [Qwen TTS](../qwen-tts/README.md) or [Chatterbox](../chatterbox/README.md) speaks the text, so one of them has to run too.

1. **A picture.** The square around the head is what speaks. It is put around the largest face by itself; move it if it isn't right.
2. **A voice**, if you want one: one from the library, a recording, or one made from a description, as for [characters](../character/README.md). Without a voice, the mouth says the words in silence.
3. **A text**, with a mood. Or a recording, which the face then says with its own voice.

The videos have 512 × 512 pixels and 25 frames per second. They are in the outputs, and work goes on when you close the page.

## Best or Live

| | Best | Live |
|---|---|---|
| Picture | Clearer mouth and teeth, closer to the picture | Softer |
| Speed | Several times slower than it plays: you see the video when it is finished | Faster than it plays: the face starts to speak while the rest is being made |
| GPU memory | About 11 to 17 GB. It gets the GPU to itself | About 6 GB. The voice's model stays loaded next to it if there is room |
| Download | 6.9 GB | 8.2 GB |
| For | Videos to keep | Assistants |

The numbers are other people's, for an RTX 3090 or 4090.

**The first start of Live takes minutes.** It is compiled for your GPU, without which it is slower than it plays. The result is kept in `MODELS_DIR/talk`, so after a restart it takes about one minute. `TALK_COMPILE=0` in `.env` leaves this out.

When another tool needs the GPU, the model moves to RAM, if there is room, and is back in seconds. `TALK_KEEP_IN_RAM=0` turns this off.

## What works best

- **A sharp picture from the front, with the mouth closed** and nothing in front of it.
- **The whole head and a little of the shoulders** in the square. If the head fills the square, it can move out of it.
- **Realistic faces.** The model was trained with people. Drawn and rendered faces with human proportions often work. With simple cartoon characters and animals, the head may move while the mouth stays shut.
- **Clear speech.** Music or a second voice in a recording confuses the mouth.
- If the head moves in a way you don't like, make the clip again: every seed moves it differently.

Only use pictures and voices of people who agree to it, and say that a video was made if others could take it for real.

## For your apps

The page at `/api/faces/{id}/screen` shows nothing but the face. Open it in a window, a web view or OBS. While nothing is said, it shows the picture, or a loop in which the face looks around and blinks, once you have made one. It speaks every clip that is made for the face from then on, whoever asks for it. `?background=black` changes the colour around it.

```bash
S=http://localhost:8080/api/talk

curl $S/faces -F image=@ada.png -F name=Ada                     # {"id": "3f2a…", …}
curl -X PATCH $S/faces/<id> -H 'Content-Type: application/json' \
  -d '{"quality": "live", "voice": {"engine": "qwen-tts", "id": "ryan", "language": "English"}}'
curl $S/faces/<id>/idle -H 'Content-Type: application/json' -d '{}'   # the loop, once
curl $S/load -H 'Content-Type: application/json' -d '{"quality": "live"}'   # optional: so that the first text doesn't have to wait

curl $S/faces/<id>/clips -H 'Content-Type: application/json' -d '{"text": "Good morning!", "emotion": "joy"}'
```

The last request answers at once with the clip. Then:

- `GET /api/clips/{id}` says how it is going. When its `status` is `done`, `videos` has the address.
- `GET /api/clips/{id}/live` is the video while it is being made, for a player of your own: a fragmented MP4 that a `<video>` element plays as it comes.
- `"wait": true` in the request answers only when the video is finished.

**With a voice of its own**, or with the voice messages of [characters](../character/README.md) and [assistants](../assistant/README.md), an app sends the recording:

```bash
curl $S/faces/<id>/clips/audio -F audio=@reply.wav
```

Good to know:

- **A chat model on the same GPU takes turns with Talk.** Live and a voice share the GPU, but there is no room for a third model that large. If your assistant's words come from Qwen Chat on the same GPU, models are swapped for each reply, which takes a while. With a model of another provider, or on another computer, they aren't.
- **Sound needs a click.** Browsers only play sound by themselves after someone has clicked on the page, so it shows a button for that. Electron, OBS and others have a setting for it.
- **Safari** may not play the `live` address. The finished video works everywhere.
- **With a password**, the page needs it too: sign in to AI Studio in the same browser first, or have your app send it with each request.

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/options` | The qualities, and whether the speech services run |
| GET / POST | `/api/faces` | All faces · a new one: `image`, `name` |
| GET / PATCH / DELETE | `/api/faces/{id}` | A face · change `name`, `voice`, `quality` or `square` (`x`, `y`, `size` in pixels of the picture) · delete it. Its videos stay |
| GET / PUT | `…/picture` | The whole picture · another one |
| GET | `…/portrait` | The part that speaks |
| POST | `…/clips` | Say a `text`. Optional: `emotion`, `intensity`, `delivery`, `pace`, `direction` (Qwen TTS only), `voice`, `silent`, `quality`, `seed`, `wait` |
| POST | `…/clips/audio` | Say a recording: `audio`. Optional: `text`, `silent`, `quality`, `seed`, `wait` |
| GET / POST | `…/idle` | The loop for when it says nothing · make it |
| GET | `…/next` | Wait for the next clip of a face, for players |
| GET | `…/screen` | The page that shows the face |
| GET | `/api/clips` | The clips, newest first. `?face=` for those of one |
| GET / DELETE | `/api/clips/{id}` | A clip. `?wait=true` answers when it is finished · delete it with its video |
| GET | `…/video` · `…/live` | The finished video, `?download=true` to save it · the video while it is made |
| POST | `…/cancel` | Stop making it |
| POST | `/api/speak` | Try a voice: only the sound |
| POST | `/api/load` · `/api/unload` | Get a model ready · take it off the GPU |

`POST /api/clips/{id}/render` is only for the service itself. When a clip's sound is ready, it sends this request to itself through the gateway, which first has the other tools make room on the GPU.

## Files

| Folder in the container | Setting | Holds |
|---|---|---|
| `/data/cache` | `MODELS_DIR/talk` | Models, and what was compiled |
| `/data/faces` | `CONFIG_DIR/talk` | The faces: pictures, settings, idle loops |
| `/data/outputs` | `OUTPUTS_DIR/talk` | The videos, each with a JSON file that says how it was made |

To download a model beforehand: `docker compose exec talk talk download live` (or `best`).

## Licences

FlashHead's code and models are under Apache 2.0, and so is everything that **Best** uses. **Live** also uses the video decoder of LTX-Video 0.9, whose licence [may only allow research](https://github.com/Soul-AILab/SoulX-FlashHead/issues/88): read it before you use Live commercially. The face detector, YuNet, is under the MIT licence.

## Development

```bash
uv run talk serve --mock --port 8110                         # a mouth that opens with the sound, without a GPU
TALK_URL=http://127.0.0.1:8110 uv run python -m gateway      # in gateway/
uv run pytest
```

`GATEWAY_URL` says where the gateway is for this service (default: `http://127.0.0.1:8080`). `requirements.txt` has the exact versions of what the model needs. Only the Dockerfile installs it.
