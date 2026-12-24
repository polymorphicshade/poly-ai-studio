# Stable Diffusion web UI

This is one of the services of [AI Studio](../../README.md), which shows it in a tab of its own (the `ui` folder here), starts it with `docker-compose.yml` and passes requests on to it. Paths below are the service's own: AI Studio serves `/sdapi/v1/…` as `http://<host>:8080/api/stable-diffusion/…`, and `http://<host>:8080/docs` documents them all.
A web interface for Stable Diffusion, implemented using Gradio library.

![](screenshot.png)

## Features
[Detailed feature showcase with images](https://github.com/AUTOMATIC1111/stable-diffusion-webui/wiki/Features):
- Original txt2img and img2img modes
- One click install and run script (but you still must install python and git)
- Outpainting
- Inpainting
- Color Sketch
- Prompt Matrix
- Stable Diffusion Upscale
- Attention, specify parts of text that the model should pay more attention to
    - a man in a `((tuxedo))` - will pay more attention to tuxedo
    - a man in a `(tuxedo:1.21)` - alternative syntax
    - select text and press `Ctrl+Up` or `Ctrl+Down` (or `Command+Up` or `Command+Down` if you're on a MacOS) to automatically adjust attention to selected text (code contributed by anonymous user)
- Loopback, run img2img processing multiple times
- X/Y/Z plot, a way to draw a 3 dimensional plot of images with different parameters
- Textual Inversion
    - have as many embeddings as you want and use any names you like for them
    - use multiple embeddings with different numbers of vectors per token
    - works with half precision floating point numbers
    - train embeddings on 8GB (also reports of 6GB working)
- Extras tab with:
    - GFPGAN, neural network that fixes faces
    - CodeFormer, face restoration tool as an alternative to GFPGAN
    - RealESRGAN, neural network upscaler
    - ESRGAN, neural network upscaler with a lot of third party models
    - SwinIR and Swin2SR ([see here](https://github.com/AUTOMATIC1111/stable-diffusion-webui/pull/2092)), neural network upscalers
    - LDSR, Latent diffusion super resolution upscaling
- Resizing aspect ratio options
- Sampling method selection
    - Adjust sampler eta values (noise multiplier)
    - More advanced noise setting options
- Interrupt processing at any time
- 4GB video card support (also reports of 2GB working)
- Correct seeds for batches
- Live prompt token length validation
- Generation parameters
     - parameters you used to generate images are saved with that image
     - in PNG chunks for PNG, in EXIF for JPEG
     - can drag the image to PNG info tab to restore generation parameters and automatically copy them into UI
     - can be disabled in settings
     - drag and drop an image/text-parameters to promptbox
- Read Generation Parameters Button, loads parameters in promptbox to UI
- Settings page
- Running arbitrary python code from UI (must run with `--allow-code` to enable)
- Mouseover hints for most UI elements
- Possible to change defaults/mix/max/step values for UI elements via text config
- Tiling support, a checkbox to create images that can be tiled like textures
- Progress bar and live image generation preview
    - Can use a separate neural network to produce previews with almost none VRAM or compute requirement
- Negative prompt, an extra text field that allows you to list what you don't want to see in generated image
- Styles, a way to save part of prompt and easily apply them via dropdown later
- Variations, a way to generate same image but with tiny differences
- Seed resizing, a way to generate same image but at slightly different resolution
- CLIP interrogator, a button that tries to guess prompt from an image
- Prompt Editing, a way to change prompt mid-generation, say to start making a watermelon and switch to anime girl midway
- Batch Processing, process a group of files using img2img
- Img2img Alternative, reverse Euler method of cross attention control
- Highres Fix, a convenience option to produce high resolution pictures in one click without usual distortions
- Reloading checkpoints on the fly
- Checkpoint Merger, a tab that allows you to merge up to 3 checkpoints into one
- [Custom scripts](https://github.com/AUTOMATIC1111/stable-diffusion-webui/wiki/Custom-Scripts) with many extensions from community
- [Composable-Diffusion](https://energy-based-model.github.io/Compositional-Visual-Generation-with-Composable-Diffusion-Models/), a way to use multiple prompts at once
     - separate prompts using uppercase `AND`
     - also supports weights for prompts: `a cat :1.2 AND a dog AND a penguin :2.2`
- No token limit for prompts (original stable diffusion lets you use up to 75 tokens)
- DeepDanbooru integration, creates danbooru style tags for anime prompts
- [xformers](https://github.com/AUTOMATIC1111/stable-diffusion-webui/wiki/Xformers), major speed increase for select cards: (add `--xformers` to commandline args)
- via extension: [History tab](https://github.com/yfszzx/stable-diffusion-webui-images-browser): view, direct and delete images conveniently within the UI
- Generate forever option
- Training tab
     - hypernetworks and embeddings options
     - Preprocessing images: cropping, mirroring, autotagging using BLIP or deepdanbooru (for anime)
- Clip skip
- Hypernetworks
- Loras (same as Hypernetworks but more pretty)
- A separate UI where you can choose, with preview, which embeddings, hypernetworks or Loras to add to your prompt
- Can select to load a different VAE from settings screen
- Estimated completion time in progress bar
- API
- Support for dedicated [inpainting model](https://github.com/runwayml/stable-diffusion#inpainting-with-stable-diffusion) by RunwayML
- via extension: [Aesthetic Gradients](https://github.com/AUTOMATIC1111/stable-diffusion-webui-aesthetic-gradients), a way to generate images with a specific aesthetic by using clip images embeds (implementation of [https://github.com/vicgalle/stable-diffusion-aesthetic-gradients](https://github.com/vicgalle/stable-diffusion-aesthetic-gradients))
- [Stable Diffusion 2.0](https://github.com/Stability-AI/stablediffusion) support - see [wiki](https://github.com/AUTOMATIC1111/stable-diffusion-webui/wiki/Features#stable-diffusion-20) for instructions
- [Alt-Diffusion](https://arxiv.org/abs/2211.06679) support - see [wiki](https://github.com/AUTOMATIC1111/stable-diffusion-webui/wiki/Features#alt-diffusion) for instructions
- Now without any bad letters!
- Load checkpoints in safetensors format
- Eased resolution restriction: generated image's dimensions must be a multiple of 8 rather than 64
- Now with a license!
- Reorder elements in the UI from settings screen
- [Segmind Stable Diffusion](https://huggingface.co/segmind/SSD-1B) support

## In AI Studio

- **Files:** checkpoints go in `MODELS_DIR/stable-diffusion/Stable-diffusion`, LoRAs in `…/Lora`, VAEs in `…/VAE`. If there is no checkpoint, the first start downloads SD 1.5 (~4 GB). Settings, styles, embeddings and extensions are in `CONFIG_DIR/stable-diffusion`, pictures in `OUTPUTS_DIR/stable-diffusion`.
- **Flags:** the webui starts with `--listen --port 7860 --api --data-dir /data --skip-load-model-at-start`, plus `SD_ARGS` from `.env`.
- **The GPU:** before a generation, a model load or another button that uses the GPU, the webui asks the gateway for its turn (`modules/gpu_lease.py`), and the gateway unloads the other tools first. Buttons that extensions add, such as ControlNet's preprocessor preview, don't ask.
- **Newer GPUs:** torch 2.1.2 with CUDA 12.1 supports cards up to the RTX 40 series. For an RTX 50, build with a newer one: `docker compose build --build-arg TORCH_COMMAND="pip install torch==2.7.1 torchvision==0.22.1 --extra-index-url https://download.pytorch.org/whl/cu128" stable-diffusion`, and take `--xformers` out of `SD_ARGS`.

## Bundled extensions

The image comes with these extensions:

| Extension | What it does |
|---|---|
| [ControlNet](https://github.com/Mikubill/sd-webui-controlnet) | Guidance from poses, edges, depth maps and line art. Its preprocessors include DWPose, Depth Anything and MobileSAM |
| [After Detailer](https://github.com/Bing-su/adetailer) | Detects faces, hands and people, and inpaints them |
| [Regional Prompter](https://github.com/hako-mikan/sd-webui-regional-prompter) | Separate prompts for regions of the canvas |
| [Ultimate SD Upscale](https://github.com/Coyote-A/ultimate-upscale-for-automatic1111) | Tile-by-tile upscaling |
| [Tiled Diffusion & VAE](https://github.com/pkuliyi2015/multidiffusion-upscaler-for-automatic1111) | Very large images within limited VRAM |
| [Dynamic Prompts](https://github.com/adieyal/sd-dynamic-prompts) | Wildcards and combinatorial prompts |
| [Civitai Helper](https://github.com/butaixianran/Stable-Diffusion-Webui-Civitai-Helper) | Previews, trigger words and metadata from Civitai |
| [Tag Complete](https://github.com/DominikDoom/a1111-sd-webui-tagcomplete) | Autocompletes Danbooru tags, wildcards and LoRA names |
| [Aspect Ratio selector](https://github.com/alemelis/sd-webui-ar) | Resolution and aspect ratio buttons |
| [OpenPose Editor](https://github.com/huchenlei/sd-webui-openpose-editor) | Skeleton poser for ControlNet |
| [ReActor](https://codeberg.org/Gourieff/sd-webui-reactor) | Face swapping |
| [Infinite Image Browsing](https://github.com/zanllp/sd-webui-infinite-image-browsing) | Gallery with search and generation info |
| [System Info](https://github.com/vladmandic/sd-extension-system-info) | VRAM, RAM, temperature and benchmark stats |
| [Rembg](https://github.com/AUTOMATIC1111/stable-diffusion-webui-rembg) | Background removal (Extras tab) |
| [FreeU](https://github.com/ljleb/sd-webui-freeu) | Color and detail boost at no speed cost |
| [Model Preset Manager](https://github.com/rifeWithKaiju/model_preset_manager) | Saved generation settings per model |
| [Segment Anything](https://github.com/continue-revolution/sd-webui-segment-anything) | Click and text mask generation |
| [openOutpaint](https://github.com/zero01101/openOutpaint-webUI-extension) | Infinite-canvas outpainting workspace |

- **How:** the list is in [bundled-extensions.txt](bundled-extensions.txt), each extension pinned to a tested commit. On start, `launch.py` copies any that are missing from the image into the extensions folder. Update extensions from the Extensions tab as usual.
- **Removing one:** disable it in the Extensions tab, or delete its folder: a deleted bundled extension is not installed again unless you also delete `extensions/.bundled-extensions.json`. `--skip-bundled-extensions` turns automatic installation off.
- **Models:** ControlNet models go in `models/ControlNet`, and SAM models for Segment Anything in `models/sam`. Neither is downloaded for you. ADetailer's detectors, ControlNet's preprocessors and ReActor's face-swap model download by themselves.
- **openOutpaint** needs the `--api` flag. The Docker image always runs with it.
- **Package safety:** while extensions install packages, pip is held to the installed torch, torchvision and numpy (plus [bundled-extensions-constraints.txt](bundled-extensions-constraints.txt)), so an extension can't replace the CUDA build of torch, pull in numpy 2, or break mediapipe, which ADetailer and ControlNet use.

## Contributing
Here's how to add code to this repo: [Contributing](https://github.com/AUTOMATIC1111/stable-diffusion-webui/wiki/Contributing)

## Documentation

The documentation was moved from this README over to the project's [wiki](https://github.com/AUTOMATIC1111/stable-diffusion-webui/wiki).

For the purposes of getting Google and other search engines to crawl the wiki, here's a link to the (not for humans) [crawlable wiki](https://github-wiki-see.page/m/AUTOMATIC1111/stable-diffusion-webui/wiki).

## Credits
Licenses for borrowed code can be found in `Settings -> Licenses` screen, and also in `html/licenses.html` file.

- Stable Diffusion - https://github.com/Stability-AI/stablediffusion, https://github.com/CompVis/taming-transformers, https://github.com/mcmonkey4eva/sd3-ref
- k-diffusion - https://github.com/crowsonkb/k-diffusion.git
- Spandrel - https://github.com/chaiNNer-org/spandrel implementing
  - GFPGAN - https://github.com/TencentARC/GFPGAN.git
  - CodeFormer - https://github.com/sczhou/CodeFormer
  - ESRGAN - https://github.com/xinntao/ESRGAN
  - SwinIR - https://github.com/JingyunLiang/SwinIR
  - Swin2SR - https://github.com/mv-lab/swin2sr
- LDSR - https://github.com/Hafiidz/latent-diffusion
- MiDaS - https://github.com/isl-org/MiDaS
- Ideas for optimizations - https://github.com/basujindal/stable-diffusion
- Cross Attention layer optimization - Doggettx - https://github.com/Doggettx/stable-diffusion, original idea for prompt editing.
- Cross Attention layer optimization - InvokeAI, lstein - https://github.com/invoke-ai/InvokeAI (originally http://github.com/lstein/stable-diffusion)
- Sub-quadratic Cross Attention layer optimization - Alex Birch (https://github.com/Birch-san/diffusers/pull/1), Amin Rezaei (https://github.com/AminRezaei0x443/memory-efficient-attention)
- Textual Inversion - Rinon Gal - https://github.com/rinongal/textual_inversion (we're not using his code, but we are using his ideas).
- Idea for SD upscale - https://github.com/jquesnelle/txt2imghd
- Noise generation for outpainting mk2 - https://github.com/parlance-zz/g-diffuser-bot
- CLIP interrogator idea and borrowing some code - https://github.com/pharmapsychotic/clip-interrogator
- Idea for Composable Diffusion - https://github.com/energy-based-model/Compositional-Visual-Generation-with-Composable-Diffusion-Models-PyTorch
- xformers - https://github.com/facebookresearch/xformers
- DeepDanbooru - interrogator for anime diffusers https://github.com/KichangKim/DeepDanbooru
- Sampling in float32 precision from a float16 UNet - marunine for the idea, Birch-san for the example Diffusers implementation (https://github.com/Birch-san/diffusers-play/tree/92feee6)
- Instruct pix2pix - Tim Brooks (star), Aleksander Holynski (star), Alexei A. Efros (no star) - https://github.com/timothybrooks/instruct-pix2pix
- Security advice - RyotaK
- UniPC sampler - Wenliang Zhao - https://github.com/wl-zhao/UniPC
- TAESD - Ollin Boer Bohan - https://github.com/madebyollin/taesd
- LyCORIS - KohakuBlueleaf
- Restart sampling - lambertae - https://github.com/Newbeeer/diffusion_restart_sampling
- Hypertile - tfernd - https://github.com/tfernd/HyperTile
- Initial Gradio script - posted on 4chan by an Anonymous user. Thank you Anonymous user.
- (You)
