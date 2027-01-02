# Face

This is one of the services of [AI Studio](../../README.md), which has its web UI (the `ui` folder here), starts it with `docker-compose.yml` and passes requests on to it. Paths below are the service's own: AI Studio serves `/api/…` as `http://<host>:8080/api/face/…`, and `http://<host>:8080/docs` documents them all.

Gives someone in a finished video the face of a picture: to repair a face that changes from frame to frame or is blurred, or to make it another person's. It has no models: [Wan](../wan/README.md) makes the face anew in every frame, close up, with the expression and the light of the video. [Qwen Image](../qwen-image/README.md) can make or change the picture of the face. Wan needs to run, Qwen Image only for that.

1. **A video**, your own or one that another tool here has made. Everything but the face stays as it is: the picture around it, the size, the frame rate and the sound.
2. **A face.** Add pictures and choose one, take the face from the moment of the video where it looks right, or make or change one with words. **Extract faces** cuts every face out of a picture of several people, or out of the video where it is now.
3. **A person**, if there are several: look for the faces at one moment and click the one that changes. The person is followed from there.
4. **Check** shows in seconds, in red, what will be made anew. **Try** does it for a short part.
5. **Change the face** does it for the whole video, or for the part you chose. Compare it with the original side by side.

The result can be the project's next video, for example to change someone else's face too. Work goes on when you close the page.

## This or the other tools' face input?

- **[Wan](../wan/README.md)** has a face input that does the same to a video it has just made, in one go.
- **[Framepack](../framepack-studio/README.md)** only shows the face to its model while it makes the video. That guides it and costs no extra time, but it is not exact.
- **[Animation](../animation/README.md)** puts the face into the key pictures, before there is a video.
- **Face** works on any finished video, and has the most control. If a face from the other three isn't right, finish it here.

## What works best

- **A sharp picture from the front, in even light, of one person.** If yours is not like that, **Change or make a face with words** has a suggestion that makes one from it. Look at it closely: it has to be the same person still.
- **The same style as the video.** A photo in a drawn video stands out. Change the picture first.
- If the original's face is so broken that the new one flickers too, turn **Follow the expression** off.
- **The head** instead of the face if the new person has other hair, or none.
- If there is an edge around the face, give it more **room**. If the head is small in the video, raise **How close**. For close-ups, use high **Detail**.
- Where the face can't be seen, from behind or outside the picture, the frames stay as they are. If they are too many, point at the person at a moment where the face is large and clear.
- Cuts to another scene confuse it. Do one scene at a time with **From** and **To**, and go on with the result.

Only change the faces of people who agree to it.

## Extracting faces

You can also use this tab only to get faces out of pictures: make a project, and drop a picture at **Extract faces**. Every face in it becomes a picture of its own, in the size it has there, with a bit of room around it. **Without the background** leaves only the head, on nothing. Qwen Image does that part, and needs to run for it. **Cut out the one that is used** does the same to a picture that is there already.

**Download** is next to the face that is used. All extracted faces are also PNG files in `OUTPUTS_DIR/face`, and stay there when you delete the project.

## API

```bash
S=http://localhost:8080/api/face

curl $S/projects -H 'Content-Type: application/json' -d '{"name": "Street", "settings": {"area": "face"}}'
curl -X PUT $S/projects/<id>/video -F file=@street.mp4
curl $S/projects/<id>/faces -F image=@me.png
curl $S/projects/<id>/try -H 'Content-Type: application/json' -d '{"at": 3, "seconds": 2}'
curl $S/projects/<id>/run -H 'Content-Type: application/json' -d '{}'
curl $S/projects/<id>                                      # until run.state is idle; then results has the new one first
curl -o new.mp4 $S/projects/<id>/results/<result id>
```

To point at a person, look for the faces, and send back where the one is:

```bash
curl $S/projects/<id>/people -H 'Content-Type: application/json' -d '{"at": 1.5, "wait": true}'   # people.faces, from left to right
curl -X PUT $S/projects/<id>/person -H 'Content-Type: application/json' -d '{"x": 0.71, "y": 0.32, "at": 1.5}'
```

| Method | Path | Purpose |
|---|---|---|
| GET / POST | `/api/projects` | All projects · a new one: `name`, `settings` |
| GET / PATCH / DELETE | `/api/projects/{id}` | Everything about one · change `name`, `face` (which one is used) or some `settings` · delete it |
| GET / PUT | `…/video` | The video. `?version=` gives the one a result was made from, its `source` |
| GET / POST | `…/people` | The frame that was looked at · find the faces `at` a moment |
| PUT / DELETE | `…/person` | Whose face changes: `x` and `y` as shares of the picture, and `at` · go by the setting `person` again |
| POST | `…/faces` | Add a picture of a face. It is used from then on |
| POST | `…/faces/from-video` | Take one of `people`: `index` |
| POST | `…/faces/extract` | Cut out every face in an `image`, in one of the project's pictures (`face`) or `at` a moment of the video. `cutout=true` also takes away the background. A form, not JSON |
| POST | `…/faces/make` | Make one from words: `prompt`, `seed`. With `face`, change that one |
| GET / DELETE | `…/faces/{face}` | A picture. `?cutout=true` without its background, `?download=true` to save it |
| GET / POST | `…/check` | The video with what will be made anew in red |
| POST | `…/try` · `…/run` | A short part: `at`, `seconds` · all of it |
| POST | `…/stop` | Stop |
| GET / DELETE | `…/results/{result}` | A finished video |
| POST | `…/results/{result}/use` | Make it the project's video |

`"wait": true` lets `people`, `faces/extract`, `faces/make`, `check`, `try` and `run` answer when they are done. For one video and one face without a project, `POST /api/wan/face` is shorter.

## Files

Projects are in `CONFIG_DIR/face`, with their videos, faces and tries. Finished videos with their settings are in `OUTPUTS_DIR/face`, and stay when you delete a project. Pictures that Qwen Image has made are also in its own folder of `OUTPUTS_DIR`.

## Development

```bash
uv run pytest                 # with stand-ins for the other services
GATEWAY_URL=http://127.0.0.1:8080 uv run face serve --port 8105
```

Layout: `src/face_studio/` contains `video.py` (FFmpeg), `studio.py` (the other services), `runs.py` (the work, and what Wan is asked for), `store.py` (projects) and `app.py` (FastAPI).
