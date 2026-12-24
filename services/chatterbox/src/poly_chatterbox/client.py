"""Clients used by the CLI: run in-process (``LocalClient``) or against a server (``HttpClient``).

Both expose the same methods and return ``(wav_bytes, metadata)`` for synthesis calls.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional
from urllib.parse import unquote

from .audio import load_audio

Result = tuple[bytes, dict[str, Any]]


def _load(path: Optional[Path]):
    return load_audio(path) if path else None


def _iterations(n: int) -> Optional[str]:
    """The ``iterations`` form field: only sent when re-cloning, so older servers keep working."""
    return str(n) if n and n != 1 else None


class LocalClient:
    def __init__(self, engine=None):
        from .engine import get_engine

        self.engine = engine or get_engine()

    @staticmethod
    def _out(result) -> Result:
        return result.wav_bytes(), result.metadata()

    @staticmethod
    def _params(gen: Optional[dict]):
        from .backends import GenerationParams

        return GenerationParams(**(gen or {}))

    def original(self, text, ref_audio: Optional[Path] = None, voice_id=None, generation=None,
                 preset=None, translate_from=None, iterations=1) -> Result:
        return self._out(self.engine.original(text, _load(ref_audio), voice_id, self._params(generation), preset, translate_from,
                                              iterations))

    def turbo(self, text, ref_audio: Optional[Path] = None, voice_id=None, generation=None, nano=False,
              preset=None, translate_from=None, iterations=1) -> Result:
        return self._out(self.engine.turbo(text, _load(ref_audio), voice_id, self._params(generation), nano, preset, translate_from,
                                           iterations))

    def multilingual(self, text, language, ref_audio: Optional[Path] = None, voice_id=None, version=None,
                     generation=None, preset=None, translate_from=None, iterations=1) -> Result:
        return self._out(self.engine.multilingual(text, language, _load(ref_audio), voice_id, version,
                                                  self._params(generation), preset, translate_from, iterations))

    def translate(self, text, source, target) -> dict:
        return self.engine.translate(text, source, target)

    def translate_speech(self, source_audio: Path, language, source_language=None, ref_audio: Optional[Path] = None,
                         voice_id=None, keep_voice=False, version=None, generation=None, preset=None) -> Result:
        return self._out(self.engine.translate_speech(load_audio(source_audio), language, source_language,
                                                      _load(ref_audio), voice_id, keep_voice, version,
                                                      self._params(generation), preset))

    def convert(self, source_audio: Path, target_audio: Optional[Path] = None, target_voice_id=None) -> Result:
        return self._out(self.engine.convert(load_audio(source_audio), _load(target_audio), target_voice_id))

    def convert_clip(self, audio, target_audio: Optional[Path] = None, target_voice_id=None):
        """Voice-convert an in-memory clip; returns ``(wav, sample_rate)``. Used by live streaming."""
        return self._audio_of(self.engine.convert(audio, _load(target_audio), target_voice_id))

    @staticmethod
    def _audio_of(result):
        return result.audio, result.sample_rate

    def voices(self) -> list[dict]:
        return [v.to_dict() for v in self.engine.library.list()]

    def save_voice(self, name, ref_audio: Path, language=None, description=None, denoise=False) -> dict:
        return self.engine.save_voice(name, load_audio(ref_audio), language, description, denoise).to_dict()

    def denoise(self, audio: Path) -> Result:
        return self._out(self.engine.denoise(load_audio(audio)))

    def isolate_vocals(self, audio: Path) -> Result:
        return self._out(self.engine.isolate_vocals(load_audio(audio)))

    def remove_voice(self, voice_id) -> None:
        self.engine.remove_voice(voice_id)

    def prompts(self) -> list[dict]:
        return [p.to_dict() for p in self.engine.prompts.list()]

    def prompt(self, prompt_id) -> dict:
        return self.engine.prompts.get(prompt_id).to_dict()

    def save_prompt(self, name, text, mode=None, language=None, version=None, voice_id=None, generation=None) -> dict:
        return self.engine.save_prompt(name, text, mode, language, version, voice_id, generation)[0].to_dict()

    def remove_prompt(self, prompt_id) -> None:
        self.engine.prompts.remove(prompt_id)

    def watermark(self, audio: Path) -> dict:
        return self.engine.detect_watermark(load_audio(audio))

    def transcribe(self, audio: Path, language=None) -> dict:
        return self.engine.transcribe(load_audio(audio), language)

    def presets(self) -> list[dict]:
        from .presets import describe_presets

        return describe_presets()

    def info(self) -> dict:
        from .backends import GENERATION_OPTIONS
        from .engine import MODEL_LABELS
        from .languages import LANGUAGES

        return {"backend": self.engine.info(), "models": MODEL_LABELS, "languages": LANGUAGES,
                "multilingual_version": self.engine.settings.multilingual_version,
                "generation_options": GENERATION_OPTIONS}


class ApiError(RuntimeError):
    pass


def api_url(server: str) -> str:
    """Where a server has the API: under /api, or as AI Studio's address says, e.g. http://host:8080/api/chatterbox."""
    server = server.rstrip("/")
    return server if "/api" in server.split("://", 1)[-1] else server + "/api"


class HttpClient:
    def __init__(self, base_url: str, timeout: float = 900.0, verify: bool = True):
        import httpx

        self.http = httpx.Client(base_url=api_url(base_url), timeout=timeout, verify=verify)

    def _check(self, res):
        if res.status_code >= 400:
            try:
                detail = res.json().get("detail")
            except Exception:
                detail = res.text
            raise ApiError(f"HTTP {res.status_code}: {detail}")
        return res

    def _audio(self, res) -> Result:
        self._check(res)
        meta = json.loads(unquote(res.headers.get("X-TTS-Metadata", "{}")))
        return res.content, meta

    @staticmethod
    def _files(**paths: Optional[Path]) -> Optional[dict]:
        files = {name: (Path(p).name, Path(p).read_bytes(), "application/octet-stream") for name, p in paths.items() if p}
        return files or None

    def _post_form(self, path, data: dict, **files: Optional[Path]) -> Result:
        data = {k: (json.dumps(v) if isinstance(v, dict) else v) for k, v in data.items() if v is not None}
        return self._audio(self.http.post(path, data=data, files=self._files(**files)))

    def original(self, text, ref_audio: Optional[Path] = None, voice_id=None, generation=None,
                 preset=None, translate_from=None, iterations=1) -> Result:
        return self._post_form("/tts/original", dict(text=text, voice_id=voice_id, generation=generation,
                                                          preset=preset, translate_from=translate_from,
                                                          iterations=_iterations(iterations)), ref_audio=ref_audio)

    def turbo(self, text, ref_audio: Optional[Path] = None, voice_id=None, generation=None, nano=False,
              preset=None, translate_from=None, iterations=1) -> Result:
        return self._post_form("/tts/nano" if nano else "/tts/turbo",
                               dict(text=text, voice_id=voice_id, generation=generation, preset=preset,
                                    translate_from=translate_from, iterations=_iterations(iterations)),
                               ref_audio=ref_audio)

    def multilingual(self, text, language, ref_audio: Optional[Path] = None, voice_id=None, version=None,
                     generation=None, preset=None, translate_from=None, iterations=1) -> Result:
        return self._post_form("/tts/multilingual", dict(text=text, language=language, voice_id=voice_id,
                                                              version=version, generation=generation, preset=preset,
                                                              translate_from=translate_from,
                                                              iterations=_iterations(iterations)), ref_audio=ref_audio)

    def translate(self, text, source, target) -> dict:
        return self._check(self.http.post("/translate", data=dict(text=text, source=source, target=target))).json()

    def translate_speech(self, source_audio: Path, language, source_language=None, ref_audio: Optional[Path] = None,
                         voice_id=None, keep_voice=False, version=None, generation=None, preset=None) -> Result:
        return self._post_form("/translate/speech",
                               dict(language=language, source_language=source_language, voice_id=voice_id,
                                    keep_voice="true" if keep_voice else None, version=version, generation=generation,
                                    preset=preset), source_audio=source_audio, ref_audio=ref_audio)

    def convert(self, source_audio: Path, target_audio: Optional[Path] = None, target_voice_id=None) -> Result:
        return self._post_form("/vc", dict(target_voice_id=target_voice_id),
                               source_audio=source_audio, target_audio=target_audio)

    def convert_clip(self, audio, target_audio: Optional[Path] = None, target_voice_id=None):
        """Voice-convert an in-memory clip on the server; returns ``(wav, sample_rate)``."""
        from .audio import to_wav_bytes

        files = {"source_audio": ("phrase.wav", to_wav_bytes(*audio), "audio/wav")}
        if target_audio:
            files["target_audio"] = (Path(target_audio).name, Path(target_audio).read_bytes(), "application/octet-stream")
        data = {"target_voice_id": target_voice_id} if target_voice_id else None
        content, _ = self._audio(self.http.post("/vc", data=data, files=files))
        return load_audio(content)

    def voices(self) -> list[dict]:
        return self._check(self.http.get("/voices")).json()

    def save_voice(self, name, ref_audio: Path, language=None, description=None, denoise=False) -> dict:
        data = {k: v for k, v in dict(name=name, language=language, description=description,
                                      denoise="true" if denoise else None).items() if v is not None}
        return self._check(self.http.post("/voices", data=data, files=self._files(ref_audio=ref_audio))).json()

    def denoise(self, audio: Path) -> Result:
        return self._audio(self.http.post("/denoise", files=self._files(audio=audio)))

    def isolate_vocals(self, audio: Path) -> Result:
        return self._audio(self.http.post("/vocals", files=self._files(audio=audio)))

    def remove_voice(self, voice_id) -> None:
        self._check(self.http.delete(f"/voices/{voice_id}"))

    def prompts(self) -> list[dict]:
        return self._check(self.http.get("/prompts")).json()

    def prompt(self, prompt_id) -> dict:
        return self._check(self.http.get(f"/prompts/{prompt_id}")).json()

    def save_prompt(self, name, text, mode=None, language=None, version=None, voice_id=None, generation=None) -> dict:
        body = {k: v for k, v in dict(name=name, text=text, mode=mode, language=language, version=version,
                                      voice_id=voice_id, generation=generation).items() if v is not None}
        return self._check(self.http.post("/prompts", json=body)).json()

    def remove_prompt(self, prompt_id) -> None:
        self._check(self.http.delete(f"/prompts/{prompt_id}"))

    def watermark(self, audio: Path) -> dict:
        return self._check(self.http.post("/watermark", files=self._files(audio=audio))).json()

    def transcribe(self, audio: Path, language=None) -> dict:
        data = {"language": language} if language else None
        return self._check(self.http.post("/transcribe", data=data, files=self._files(audio=audio))).json()

    def presets(self) -> list[dict]:
        return self._check(self.http.get("/presets")).json()

    def info(self) -> dict:
        return self._check(self.http.get("/info")).json()

    def unload(self, wait=False) -> dict:
        return self._check(self.http.post("/unload", params={"wait": wait})).json()
