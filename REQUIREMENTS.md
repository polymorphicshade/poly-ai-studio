# Overview
This repo is meant to be a centralized version of all my core AI tools:
- `poly-chatterbox`
- `poly-framepack-studio`
- `poly-qwen-image`
- `poly-qwen-tts`
- `poly-stable-diffusion-webui`
- `poly-qwen-chat`
These core AI tools are meant to be "back-end" components for the app (abstracted from the user).

This repo should behave similar to `poly-ai-manager` (note: `poly-ai-manager` should not belong to this repo, it is simply for reference), in that it will handle GPU load intelligently. For example, if a request comes in for generating an image, and the GPU currently has a different model loaded, unload that model so the image-generation can proceed.

This repo is meant to work stand-alone; it should not have any dependencies on external `poly-*` AI repos; just use the other `poly-*` repo folders in this workspace as reference.

# UI
- the UI should be branded as "AI Studio"
- the UI should have tabs for different generation types:
  - `Text`
    - `poly-qwen-chat`
      - tab name: `Qwen Chat`
      - rebuild UI: `yes`
  - `Audio`
    - `poly-chatterbox`
      - tab name: `Chatterbox`
      - rebuild UI: `yes`
    - `poly-qwen-tts`
      - tab name: `Qwen TTS`
      - rebuild UI: `yes`
  - `Image`
    - `poly-qwen-image`
      - tab name: `Qwen Image`
      - rebuild UI: `yes`
    - `poly-stable-diffusion-webui`
      - tab name: `Stable Diffusion`
      - rebuild UI: `no`
        - this should be a simple view in to the specific webui used by stable diffusion (instead of re-creating the UI, just allow SD WebUI to be used in the app somehow)
  - `Video`
    - tab name: `Framepack`
    - rebuild UI: `yes`
- the UI should have a button for unloading all models from the GPU (i.e. a quick way to clean up VRAM usage)

No branding with the text "poly" should be anywhere (the `poly-*` identifier is for internal use like the back-end tools and deployment).

# API
Like how the other core `poly-*` components have their respective APIs, this repo should have an API that allows developers to use each part of this repo's functionality via a REST API.

# Code
Organize the code so it's easy to find which pieces of code are meant for a specific core `poly-*` service.

For example, all code for `poly-chatterbox` should live in a `poly-chatterbox` folder.

# Deployment
This repo should be deployable via a single `docker-compose.yml` file. See the other `poly-*` repos for examples on how their `docker-compose.yml` deployments work.

Things like outputs, models, configs, etc should be easily configurable via `docker-compose.yml`, `.env`, or any similar kind of trackable deployment configuration.

All models should be downloaded automatically (if they don't exist on disk yet).

Apps should work without internet connectivity (unless model(s) aren't downloaded yet).
