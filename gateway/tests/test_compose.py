"""docker-compose.yml, .env.example, the Dockerfiles and the service manifests have to agree with each other."""

import json
import re

import pytest
import yaml
from conftest import SERVICES

from gateway.services import load_services

ROOT = SERVICES.parent
TEXT = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
COMPOSE = yaml.safe_load(TEXT)["services"]
IMAGES = {"code-agent", "reverse-agent", "godot-agent"}  # only there to be built
HELPERS = {*IMAGES, "blender-worker", "blender-desktop", "godot-worker", "draw-backend", "draw-web", "n8n-server", "browser-chromium"}  # containers that only their own service knows
CODE = "\n".join(line for line in TEXT.splitlines() if not line.lstrip().startswith("#"))
MANIFESTS = {s.id: s for s in load_services(SERVICES, {}).values()}
FOLDERS = {"MODELS_DIR": "models", "OUTPUTS_DIR": "outputs", "CONFIG_DIR": "config", "CODE_DIR": "code"}


def dockerfile(name: str) -> str:
    build = COMPOSE[name]["build"]
    build = {"context": build} if isinstance(build, str) else build
    return (ROOT / build["context"] / build.get("dockerfile", "Dockerfile")).read_text(encoding="utf-8")


def context(name: str):
    build = COMPOSE[name]["build"]
    return ROOT / (build if isinstance(build, str) else build["context"])


def test_every_service_is_there():
    assert set(COMPOSE) == {"gateway", "init", *HELPERS, *MANIFESTS}


def test_only_the_gateway_is_reachable():
    assert [name for name, service in COMPOSE.items() if "ports" in service] == ["gateway"]
    inside = {p.rsplit(":", 1)[1] for p in COMPOSE["gateway"]["ports"]}
    assert inside <= set(re.search(r"^EXPOSE (.+)$", dockerfile("gateway"), re.M)[1].split())


@pytest.mark.parametrize("name", MANIFESTS)
def test_addresses(name):
    """The gateway looks for each service under its compose name, on the port its container listens on."""
    host, port = re.fullmatch(r"http://([\w-]+):(\d+)", MANIFESTS[name].url).groups()
    text = dockerfile(name)
    assert host == name and re.search(rf"^EXPOSE {port}$", text, re.M)
    assert f"--port {port}" in text and f"127.0.0.1:{port}/" in text  # the server and its health check


def test_links_go_through_the_gateway():
    for name, service in COMPOSE.items():
        if base := service.get("environment", {}).get("API_BASE_URL"):
            assert MANIFESTS[name].to_internal(base + "/x") == "/api/x"
    assert COMPOSE["stable-diffusion"]["environment"]["GPU_LEASE_URL"] == "http://gateway:8090/lease/stable-diffusion"
    for name in ("qwen-chat", "character", "assistant", "animation", "face", "talk", "edit", "blender", "code", "reverse", "godot", "draw", "pixel-art", "notebook", "n8n", "browser"):
        assert COMPOSE[name]["environment"]["GATEWAY_URL"] == "http://gateway:8090"


def test_the_example_settings():
    """.env.example has every setting of docker-compose.yml, with the same default, and no other."""
    used: dict[str, set[str]] = {}
    for name, default in re.findall(r"\$\{(\w+):?-([^}]*)\}", CODE):
        used.setdefault(name, set()).add(default)
    assert len(re.findall(r"(?<!\$)\$\{", CODE)) == len(re.findall(r"\$\{\w+:?-[^}]*\}", CODE)), "a setting without a default"
    example = dict(re.findall(r"^(\w+)=(.*)$", (ROOT / ".env.example").read_text(encoding="utf-8"), re.M))
    assert {name: {value} for name, value in example.items()} == used


def test_settings_reach_their_service():
    """A variable that nothing reads is a typo."""
    for name, service in COMPOSE.items():
        if name == "init":
            continue
        folder = context(name) if name != "gateway" else ROOT / "gateway" / "src"
        code = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in [*folder.rglob("*.py"), *folder.rglob("*.sh")] if ".venv" not in p.parts) + dockerfile(name)
        # The gateway makes the names of these from the manifests.
        embeds = {f"{s.embed.setting}_{what}" for s in MANIFESTS.values() if s.embed for what in ("PORT", "HTTPS_PORT", "URL")} if name == "gateway" else set()
        assert embeds <= set(service.get("environment", {}))
        for variable in set(service.get("environment", {})) - embeds:
            short = re.sub(r"^(CHATTERBOX|TTS)_", "", variable)  # these read theirs with a prefix
            assert short in code or variable in {"HF_TOKEN", "HF_HUB_OFFLINE", "SELKIES_VIDEO_BITRATE", "SELKIES_FRAMERATE"}, f"{name}: {variable}"


def test_init_makes_every_folder():
    script = COMPOSE["init"]["command"][-1]
    made = set(re.findall(r"\b(?:models|outputs|config|code)/[\w/-]+", script))
    mounted = {f"{FOLDERS[variable]}/{path}" for variable, path in re.findall(r"- \$\{(\w+):-[^}]*\}/([\w/-]+):", CODE)}
    assert mounted and mounted <= made
    # Mount points inside another mounted folder: made by Docker, as root, if they are not there yet.
    assert {"config/framepack/cache", "config/framepack/outputs", "config/framepack/loras",
            "config/stable-diffusion/models", "config/stable-diffusion/outputs"} <= made


def test_what_models_write_is_locked_in():
    """The worker has no way out, and only the Code service has Docker's socket."""
    worker, desktop = COMPOSE["blender-worker"], COMPOSE["blender-desktop"]
    assert desktop["network_mode"] == "none" and desktop["cap_drop"] == ["ALL"] and desktop["security_opt"] == worker["security_opt"] == ["no-new-privileges:true"]
    assert desktop["volumes"] == ["blender-socket:/run/blender", "${CONFIG_DIR:-./data/config}/blender-desktop:/data"] and "ports" not in desktop
    assert worker["network_mode"] == "none" and worker["cap_drop"] == ["ALL"] and worker["volumes"] == ["blender-socket:/run/blender"] and "environment" not in worker
    exporter = COMPOSE["godot-worker"]
    assert exporter["network_mode"] == "none" and exporter["cap_drop"] == ["ALL"] and exporter["volumes"] == ["godot-socket:/run/godot"] and "environment" not in exporter
    assert exporter["security_opt"] == ["no-new-privileges:true"]
    assert [name for name, service in COMPOSE.items() if "docker.sock" in str(service)] == ["code"]
    assert [name for name, service in COMPOSE.items() if {"agents", "agents-offline"} & set(service.get("networks", []))] == ["code"]
    assert [name for name, service in COMPOSE.items() if service.get("privileged") or service.get("user")] == ["code", "n8n-server"]
    settings = (SERVICES / "code" / "src" / "code_studio" / "config.py").read_text(encoding="utf-8")
    assert COMPOSE["code-agent"]["image"] in settings and all(f'"{n["name"]}"' in settings for n in yaml.safe_load(TEXT)["networks"].values() if n)
    offline = yaml.safe_load(TEXT)["networks"]["agents-offline"]
    assert offline["internal"] is True and offline["driver_opts"] == {"com.docker.network.bridge.gateway_mode_ipv4": "${CODE_OFFLINE_MODE:-isolated}"}
    worker_text, prompt = dockerfile("blender-worker"), (SERVICES / "blender" / "src" / "blender_studio" / "agent.py").read_text(encoding="utf-8")
    version = re.search(r"bpy==(\d+\.\d+\.\d+)", worker_text)[1]
    assert f"Blender {version.rpartition('.')[0]}" in prompt and f"/blender-{version}-linux-x64.tar.xz" in dockerfile("blender-desktop")


def test_embedded_uis_have_their_ports():
    embeds = [s.embed for s in MANIFESTS.values() if s.embed]
    published = {p.rsplit(":", 1)[1] for p in COMPOSE["gateway"]["ports"]}
    assert len(embeds) == 4 and published == {"8080", "8443", *(str(port) for e in embeds for port in (e.port, e.https_port))}


def test_excalidash():
    """Its server and its pages are made for each other. Nobody signs in to it, so only the gateway and the Draw service may reach it."""
    backend, web = dockerfile("draw-backend"), dockerfile("draw-web")
    version = re.compile(r"^FROM zimengxiong/excalidash-(?:backend|frontend):([\d.]+)@sha256:\w{64}$", re.M)
    assert version.findall(backend) == version.findall(web) != []
    url = COMPOSE["draw"]["environment"]["DRAW_EXCALIDASH_URL"]
    assert url == "http://draw-backend:8000" and url in (SERVICES / "draw" / "web" / "nginx.conf").read_text(encoding="utf-8") and "EXPOSE 8000" in backend
    assert MANIFESTS["draw"].embed.url == "http://draw-web:8080" and "EXPOSE 8080" in web


def test_n8n():
    """Workflows are root in n8n's container, so there is nothing of this machine in it but two folders of its own. Nobody signs in to it, so only the gateway and its service may reach it."""
    text, server = dockerfile("n8n-server"), COMPOSE["n8n-server"]
    assert server["user"] == "0:0" and "privileged" not in server and "cap_add" not in server
    assert server["volumes"] == ["${CONFIG_DIR:-./data/config}/n8n/home:/home/node/.n8n", "${OUTPUTS_DIR:-./data/outputs}/n8n:/data/outputs"]
    assert [name for name, service in COMPOSE.items() if "workflows" in service.get("networks", [])] == ["gateway", "n8n", "n8n-server"]
    assert server["networks"] == COMPOSE["n8n"]["networks"] == ["workflows"]  # out of reach of the other services, above all of the one with Docker's socket
    url = COMPOSE["n8n"]["environment"]["N8N_SERVER_URL"]
    assert url == MANIFESTS["n8n"].embed.url == "http://n8n-server:5678" and "EXPOSE 5678" in text
    version, kind = re.search(r"^FROM n8nio/n8n:([\d.]+)-debian@sha256:\w{64} AS n8n$", text, re.M)[1], MANIFESTS["n8n"].folder / "server" / "nodes" / "AiStudio.node.js"
    assert version in (MANIFESTS["n8n"].folder / "README.md").read_text(encoding="utf-8") and re.search(r"^FROM node:[\d.]+-trixie-slim@sha256:\w{64}$", text, re.M)
    assert "AI_STUDIO_URL=http://gateway:8090" in text and "NODES_EXCLUDE=[]" in text and re.search(r"^    N8N_RESTRICT_FILE_ACCESS_TO= ", text, re.M)
    code = kind.read_text(encoding="utf-8")
    assert 'name: "aiStudio"' in code and 'NODE = "CUSTOM.aiStudio"' in (MANIFESTS["n8n"].folder / "src" / "n8n_studio" / "work.py").read_text(encoding="utf-8")
    paths = {f"/api/{path}" for path in re.findall(r'work\(context, "([\w/-]+)"', code) if not path.startswith("v1/")} | set(re.findall(r'ask\([`"](/api/notebook/\w+)', code))
    assert len(paths) > 6
    for path in paths:  # what the node asks for is there
        service, own = next((s, own) for s in MANIFESTS.values() if (own := s.to_internal(path)) is not None)
        assert any((service.openapi.get("prefix", "") + p).startswith(own) for p in service.snapshot()["paths"]), path


def test_shared_code():
    """The services that use services/common get it when their image is built."""
    for name, service in COMPOSE.items():
        project = SERVICES / name / "pyproject.toml"
        shared = project.is_file() and "ai-studio-common" in project.read_text(encoding="utf-8")
        given = isinstance(service.get("build"), dict) and service["build"].get("additional_contexts", {}).get("common")
        assert bool(given) == shared and (not given or "--from=common" in dockerfile(name) and (ROOT / given / "pyproject.toml").is_file()), name


def test_the_same_godot_everywhere():
    """The agents try games with the Godot that exports them later, and it knows the presets and the guide that games begin with."""
    worker, agent = dockerfile("godot-worker"), dockerfile("godot-agent")
    version = re.search(r"^ARG GODOT_VERSION=(.+)$", worker, re.M)[1]
    assert f"\nARG GODOT_VERSION={version}\n" in agent
    assert set(re.findall(r'"(\w{64})  /tmp/godot.zip"', worker)) == set(re.findall(r'"(\w{64})  /tmp/godot.zip"', agent)) != set()
    template = SERVICES / "godot" / "src" / "godot_studio" / "template"
    assert f"Godot {version}" in (template / "guide.md").read_text(encoding="utf-8") and f'"{version}"' in (template / "project.godot").read_text(encoding="utf-8")


def test_the_agents_images():
    code, reverse, godot = COMPOSE["code-agent"], COMPOSE["reverse-agent"], COMPOSE["godot-agent"]
    settings = (SERVICES / "code" / "src" / "code_studio" / "config.py").read_text(encoding="utf-8")
    for service, stage in ((code, "agent"), (reverse, "reverse"), (godot, "godot")):
        assert f'"{service["image"]}"' in settings and service["build"]["target"] == stage and re.search(rf"^FROM \S+ AS {stage}$", dockerfile("code-agent"), re.M)
        assert service["entrypoint"] == ["true"] and service["network_mode"] == "none" and service["restart"] == "no"
    assert reverse["build"]["args"] == godot["build"]["args"] == code["build"]["args"] and (ROOT / godot["build"]["additional_contexts"]["game-tools"] / "studio").is_file()


def test_reverse_engineering_only_reads():
    """Claude Code is told in the image which of REA's tools run programs, and OpenCode by the Code service."""
    tools = ROOT / COMPOSE["reverse-agent"]["build"]["additional_contexts"]["reverse-tools"]
    text, rea = dockerfile("reverse-agent"), (SERVICES / "code" / "src" / "code_studio" / "rea.py").read_text(encoding="utf-8")
    assert "COPY --from=reverse-tools managed-mcp.json managed-settings.json /etc/claude-code/" in text
    assert json.loads((tools / "managed-mcp.json").read_text(encoding="utf-8"))["mcpServers"]["rea"]["command"] == "rea"
    rules = json.loads((tools / "managed-settings.json").read_text(encoding="utf-8"))["permissions"]
    denied = {rule.removeprefix("mcp__rea__") for rule in rules["deny"]}
    assert "mcp__rea" in rules["allow"] and set(re.findall(r'"(\w+)"', re.search(r"RUNS_PROGRAMS = \((.*?)\)", rea)[1])) <= denied
    guide = (SERVICES / "reverse" / "src" / "reverse_studio" / "guide.md").read_text(encoding="utf-8")
    assert "/opt/rea-handbook/SKILL.md" in guide and "/opt/rea-handbook" in text


def test_the_picture_of_blender():
    """The page and the program that sends the picture are made for each other, and nothing connects the session with the user's computer."""
    desktop, version = dockerfile("blender-desktop"), re.compile(r"selkies/releases/download/([\d.]+)/")
    assert version.findall(desktop) == version.findall(dockerfile("blender")) and len(re.findall(r"sha256sum -c", desktop)) == 2
    for name, value in {"ENABLE_CLIPBOARD": "false", "FILE_TRANSFERS": "none", "COMMAND_ENABLED": "false", "AUDIO_ENABLED": "false", "MICROPHONE_ENABLED": "false",
                        "WEBCAM_ENABLED": "false", "PRINTING_ENABLED": "false", "ENABLE_SHARING": "false"}.items():
        assert re.search(rf"SELKIES_{name}={value}\b", desktop), name
    start = (SERVICES / "blender" / "worker" / "desktop" / "entrypoint.sh").read_text(encoding="utf-8")
    assert "setpriv --reuid=1000 --regid=1000" in start and "--unix-socket=/run/blender/stream.sock" in start and "--port" not in start
    assert COMPOSE["blender-desktop"]["cap_add"] == ["SETUID", "SETGID"] and "display" in str(COMPOSE["blender-desktop"]["deploy"])


def test_browser():
    """It shows pages from everywhere, and a model steers it. So it reaches nothing of AI Studio, and keeps its sandbox."""
    chromium, text, folder = COMPOSE["browser-chromium"], dockerfile("browser-chromium"), SERVICES / "browser"
    assert [name for name, service in COMPOSE.items() if "browsing" in service.get("networks", [])] == ["browser-chromium"] and chromium["networks"] == ["browsing"]
    assert chromium["cap_drop"] == ["ALL"] and chromium["cap_add"] == ["SETUID", "SETGID", "NET_ADMIN"] and "privileged" not in chromium
    assert chromium["volumes"] == ["${CONFIG_DIR:-./data/config}/browser/profile:/data/profile", "${OUTPUTS_DIR:-./data/outputs}/browser:/data/downloads", "browser-socket:/run/browser"]
    assert "${OUTPUTS_DIR:-./data/outputs}/browser:/data/files" in COMPOSE["browser"]["volumes"] and "networks" not in COMPOSE["browser"]
    rules = json.loads((ROOT / chromium["security_opt"][1].removeprefix("seccomp:")).read_text(encoding="utf-8"))
    assert chromium["security_opt"][0] == "no-new-privileges:true" and rules["defaultAction"] == "SCMP_ACT_ERRNO" and rules["syscalls"][-1]["names"] == ["clone", "unshare", "setns", "chroot"]
    start, control = ((folder / "chromium" / name).read_text(encoding="utf-8") for name in ("entrypoint.sh", "control.py"))
    assert "setpriv --reuid=1000 --regid=1000 --clear-groups --no-new-privs" in start and "--unix-socket=/run/browser/stream.sock" in start and "--port" not in start
    assert all(net in start for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "fc00::/7", "fe80::/10")) and start.index("reject") < start.index("exec setpriv")
    assert '"--remote-debugging-address=127.0.0.1"' in control and control.count("--no-sandbox") == 1
    versions = re.compile(r"selkies/releases/download/([\d.]+)/")
    assert versions.findall(text) == versions.findall(dockerfile("browser")) != [] and len(re.findall(r"sha256sum -c", text)) == 2
    for name, value in {"FILE_TRANSFERS": "none", "COMMAND_ENABLED": "false", "MICROPHONE_ENABLED": "false", "WEBCAM_ENABLED": "false", "PRINTING_ENABLED": "false", "ENABLE_SHARING": "false"}.items():
        assert re.search(rf"SELKIES_{name}={value}\b", text), name
    policies = json.loads((folder / "chromium" / "policies.json").read_text(encoding="utf-8"))
    settings = (folder / "src" / "browser_studio" / "config.py").read_text(encoding="utf-8")
    assert policies["DownloadDirectory"] == "/data/downloads" and '"/data/downloads"' in settings
    page = (folder / "src" / "browser_studio" / "page.js").read_text(encoding="utf-8")
    assert '<meta name="application-name" content="AI Studio" />' in (ROOT / "web" / "index.html").read_text(encoding="utf-8") and page.count('meta[name="application-name"][content="AI Studio"]') == 2


@pytest.mark.parametrize("name", [n for n in COMPOSE if n != "init" and n not in IMAGES])
def test_containers(name):
    service, text = COMPOSE[name], dockerfile(name)
    assert service["image"].startswith("ai-studio-") and service["restart"] == "unless-stopped"
    if name in ("gateway", "blender-desktop") or name in MANIFESTS and MANIFESTS[name].uses_gpu:
        assert service["deploy"]["resources"]["reservations"]["devices"][0]["driver"] == "nvidia"
    else:
        assert "deploy" not in service
    assert service["depends_on"]["init"]["condition"] == "service_completed_successfully"
    assert "HEALTHCHECK" in text and ("--uid 1000 app" in text or name == "n8n-server")
    assert "\nUSER app\n" in text or name in ("blender-desktop", "browser-chromium", "n8n-server")  # the first two do something as root before: test_the_picture_of_blender and test_browser. The other stays root: test_n8n
    for sources in re.findall(r"^COPY (?!--from)(?:--\S+ )*(.+) \S+$", text, re.M):
        for source in sources.split():
            assert (context(name) / source).exists(), source


def test_nothing_visible_carries_the_internal_name():
    """"poly" is only in the names of Python modules, never in what people see or set."""
    visible = [ROOT / ".env.example", ROOT / "docker-compose.yml", ROOT / "web" / "index.html", *(SERVICES.glob("*/service.json")),
               *(p for folder in (ROOT / "web", *SERVICES.glob("*/ui")) for p in folder.rglob("*.ts*"))]
    for path in visible:
        for line in path.read_text(encoding="utf-8").splitlines():
            # A polygon is a polygon.
            assert not re.search(r"\bpoly\b|poly[-_ ](?!gon)", line, re.I), f"{path}: {line}"
    for path in (*SERVICES.glob("*/Dockerfile"), *SERVICES.glob("*/pyproject.toml"), *SERVICES.glob("*/README.md"), *SERVICES.glob("*/src/*/config.py")):
        assert not re.search(r"\bpoly-|\bPOLY_", path.read_text(encoding="utf-8")), path


def test_the_file_manager_has_the_models():
    """The gateway finds each service's models, and the folders for your own, where service.json says, wherever .env puts them."""
    mounts = {inside: outside for outside, inside in (v.rsplit(":", 1) for v in COMPOSE["gateway"]["volumes"])}
    made = re.findall(r"\bmodels/([\w-]+)", COMPOSE["init"]["command"][-1])
    assert mounts["/data/models"] == "${MODELS_DIR:-./data/models}" and re.search(r"MODELS_DIR=/data/models$", dockerfile("gateway"), re.M)
    for name, service in COMPOSE.items():
        for volume in service.get("volumes", []) if name in MANIFESTS else []:
            outside = volume.removesuffix(":ro").rsplit(":", 1)[0]
            if outside.startswith("${MODELS_DIR"):
                assert outside.endswith(f"/{name}")
            elif "LORAS_DIR" in outside or "CHAT_MODELS_DIR" in outside:
                folder = next(inside for inside, there in mounts.items() if there == outside).removeprefix("/data/models/")
                assert folder in made and folder in [p.folder for p in MANIFESTS[name].own_models]
    for name, service in MANIFESTS.items():
        for place in service.own_models:
            assert place.folder.startswith(f"{name}/") or f"/data/models/{place.folder}" in mounts
