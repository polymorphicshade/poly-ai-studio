"""High-level synthesis engine. Implements the core features on top of a :class:`Backend`.

The web API and the CLI both call into this module, so behaviour is identical everywhere.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Optional

import numpy as np

from . import audio as A
from .activity import Activity, uses_models
from .audio import Audio
from .backends import (GENERATION_OPTIONS, MULTILINGUAL, MULTILINGUAL_VERSIONS, NANO, ORIGINAL, TTS_MODELS, TURBO, Backend,
                       BackendError, GenerationParams, create_backend)
from .config import Settings, get_settings
from .languages import LANGUAGES, SAMPLES, normalize_language
from .library import DEFAULT_VOICE, Voice, VoiceLibrary
from .presets import apply_preset
from .progress import part
from .prompts import Prompt, PromptStore
from .text import parse_markup, translate_markup

MODEL_LABELS = {ORIGINAL: "Chatterbox", TURBO: "Chatterbox-Turbo", NANO: "Chatterbox-Nano", MULTILINGUAL: "Chatterbox Multilingual"}
MAX_ITERATIONS = 10  # re-clone passes per request
MAX_TAKES = 20  # generations per batch request


@dataclass
class SynthesisResult:
    audio: np.ndarray
    sample_rate: int
    mode: str
    language: Optional[str] = None
    voice: Optional[str] = None  # library voice id, "upload" or "default"
    segments: int = 1
    elapsed: float = 0.0
    warnings: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)  # mode-specific metadata

    @property
    def duration(self) -> float:
        return len(self.audio) / float(self.sample_rate)

    def wav_bytes(self) -> bytes:
        return A.to_wav_bytes(self.audio, self.sample_rate)

    def metadata(self) -> dict[str, Any]:
        return {
            "mode": self.mode, "language": self.language, "voice": self.voice, "sample_rate": self.sample_rate,
            "duration": round(self.duration, 3), "segments": self.segments, "elapsed": round(self.elapsed, 3),
            "warnings": self.warnings, **self.details,
        }


class Engine:
    def __init__(self, settings: Optional[Settings] = None, backend: Optional[Backend] = None):
        self.settings = settings or get_settings()
        self.backend = backend or create_backend(self.settings)
        self.library = VoiceLibrary(self.settings.voices_dir)
        self.prompts = PromptStore(self.settings.prompts_dir)
        self._sample_lock = threading.Lock()
        self.activity = Activity()

    # ================================================================ core features

    @uses_models
    def original(self, text: str, ref_audio: Optional[Audio] = None, voice_id: Optional[str] = None,
                 params: Optional[GenerationParams] = None, preset: Optional[str] = None,
                 translate_from: Optional[str] = None, iterations: int = 1) -> SynthesisResult:
        """Chatterbox (English, 500M): zero-shot cloning with exaggeration and CFG/pace control.

        ``iterations``: re-clone passes. Each pass after the first uses the previous pass's output as its reference clip.
        """
        return self._tts(ORIGINAL, text, ref_audio, voice_id, params or GenerationParams(), preset=preset,
                         translate_from=translate_from, iterations=iterations)

    @uses_models
    def turbo(self, text: str, ref_audio: Optional[Audio] = None, voice_id: Optional[str] = None,
              params: Optional[GenerationParams] = None, nano: bool = False, preset: Optional[str] = None,
              translate_from: Optional[str] = None, iterations: int = 1) -> SynthesisResult:
        """Chatterbox-Turbo (350M) or -Nano (110M): fast English TTS with paralinguistic tags like [laugh]."""
        return self._tts(NANO if nano else TURBO, text, ref_audio, voice_id, params or GenerationParams(), preset=preset,
                         translate_from=translate_from, iterations=iterations)

    @uses_models
    def multilingual(self, text: str, language: str, ref_audio: Optional[Audio] = None,
                     voice_id: Optional[str] = None, version: Optional[str] = None,
                     params: Optional[GenerationParams] = None, preset: Optional[str] = None,
                     translate_from: Optional[str] = None, iterations: int = 1) -> SynthesisResult:
        """Chatterbox Multilingual (23 languages). Without a voice, the language's sample speaker is used.

        ``translate_from``: the language the text is written in; it is translated into ``language`` first.
        """
        lang = normalize_language(language)
        version = (version or self.settings.multilingual_version).strip().lower()
        if version not in MULTILINGUAL_VERSIONS:
            raise ValueError(f"Unknown multilingual version {version!r}: use {' or '.join(MULTILINGUAL_VERSIONS)}.")
        if ref_audio is None and not voice_id and lang in SAMPLES:
            voice_id = f"sample_{lang}"
        p = params or GenerationParams()
        return self._tts(MULTILINGUAL, text, ref_audio, voice_id, p, language=lang, version=version, preset=preset,
                         translate_from=translate_from, iterations=iterations)

    @uses_models
    def convert(self, source: Audio, target_audio: Optional[Audio] = None,
                target_voice_id: Optional[str] = None) -> SynthesisResult:
        """Voice conversion: re-voice existing speech with a target voice's timbre."""
        if target_audio is not None and target_voice_id:
            raise ValueError("Give at most one of target_audio or target_voice_id.")
        wav, sr = source
        if not wav.size or float(np.max(np.abs(wav))) < 1e-3:
            raise ValueError("The source audio is silent: there is no speech to convert.")
        warnings: list[str] = []
        target, label = self._voice(target_audio, target_voice_id, warnings)
        t0 = time.perf_counter()
        out, out_sr = self.backend.convert(source, target)
        return SynthesisResult(audio=out, sample_rate=out_sr, mode="vc", voice=label, elapsed=time.perf_counter() - t0,
                               warnings=warnings, details={"model": "Chatterbox VC", "source_duration": round(len(wav) / sr, 3)})

    @uses_models
    def takes(self, count: int, synthesize: Callable[[GenerationParams], SynthesisResult],
              params: Optional[GenerationParams] = None) -> list[SynthesisResult]:
        """Generate ``count`` takes one after another with ``synthesize(params)``, e.g. ``lambda p: engine.turbo(text, params=p)``.

        With a seed, take ``i`` (from 0) uses ``seed + i``, so the takes differ but the batch is reproducible.
        """
        if not 1 <= count <= MAX_TAKES:
            raise ValueError(f"count must be between 1 and {MAX_TAKES}.")
        params = params or GenerationParams()
        results = []
        for i in range(count):
            p = params if params.seed is None else replace(params, seed=params.seed + i)
            with part(i, count, f"Take {i + 1} of {count}" if count > 1 else ""):
                result = synthesize(p)
            if count > 1:
                result.details["take"] = i + 1
                if p.seed is not None:
                    result.details["seed"] = p.seed
            results.append(result)
        return results

    # ================================================================ library and tools

    @uses_models
    def translate(self, text: str, source: str, target: str) -> dict[str, Any]:
        """Translate dialog between two of the 23 supported languages. ``[tags]`` and markup are kept as they are."""
        if not text or not text.strip():
            raise ValueError("Text is required.")
        src, tgt = normalize_language(source), normalize_language(target)
        t0 = time.perf_counter()
        out = text if src == tgt else translate_markup(
            text, lambda sentences: self.backend.translate(sentences, src, tgt), self.settings.max_chunk_chars)
        return {"text": out, "source": src, "target": tgt, "elapsed": round(time.perf_counter() - t0, 3)}

    @uses_models
    def denoise(self, audio: Audio) -> SynthesisResult:
        """Remove background noise from a recording (e.g. a reference clip made in a noisy room), keeping the voice.

        The model works at 16 kHz, so that is the result's sample rate; its loudness matches the input's.
        """
        wav, sr = audio
        if not wav.size or float(np.max(np.abs(wav))) < 1e-3:
            raise ValueError("The audio is silent: there is nothing to clean.")
        t0 = time.perf_counter()
        out, out_sr = self.backend.denoise(audio)
        peak_in, peak_out = float(np.max(np.abs(wav))), float(np.max(np.abs(out))) if out.size else 0.0
        if peak_out > 1e-6:
            out = (out * min(peak_in / peak_out, 8.0)).astype(np.float32)  # back to the input level
        return SynthesisResult(audio=out, sample_rate=out_sr, mode="denoise", elapsed=time.perf_counter() - t0,
                               details={"model": self.settings.denoise_model, "source_duration": round(len(wav) / sr, 3)})

    @uses_models
    def isolate_vocals(self, audio: Audio) -> SynthesisResult:
        """Extract the vocals (singing or speech) from a music track, leaving out the instruments and drums.

        The model works at 44.1 kHz, so that is the result's sample rate; its loudness matches the input's.
        """
        wav, sr = audio
        if not wav.size or float(np.max(np.abs(wav))) < 1e-3:
            raise ValueError("The audio is silent: there are no vocals to extract.")
        t0 = time.perf_counter()
        out, out_sr = self.backend.isolate_vocals(audio)
        peak_in, peak_out = float(np.max(np.abs(wav))), float(np.max(np.abs(out))) if out.size else 0.0
        if peak_out > 1e-6:
            out = (out * min(peak_in / peak_out, 8.0)).astype(np.float32)  # back to the input level
        return SynthesisResult(audio=out, sample_rate=out_sr, mode="vocals", elapsed=time.perf_counter() - t0,
                               details={"model": "Hybrid Demucs", "source_duration": round(len(wav) / sr, 3)})

    @uses_models
    def save_voice(self, name: str, ref_audio: Audio, language: Optional[str] = None,
                   description: Optional[str] = None, denoise: bool = False) -> Voice:
        """Save a cloned voice. ``denoise``: remove background noise from the clip first."""
        lang = normalize_language(language, default="") if language and language.lower() != "auto" else ""
        if denoise:
            cleaned = self.denoise(ref_audio)
            ref_audio = (cleaned.audio, cleaned.sample_rate)
        return self.library.add(name, self._prepare_reference(ref_audio, []), lang, description)

    def remove_voice(self, voice_id: str) -> None:
        self.library.remove(voice_id)

    def save_prompt(self, name: str, text: str, mode: Optional[str] = None, language: Optional[str] = None,
                    version: Optional[str] = None, voice_id: Optional[str] = None,
                    generation: Optional[dict[str, Any]] = None) -> tuple[Prompt, bool]:
        """Save a prompt for reuse (replacing one with the same name). Returns it and whether it replaced one."""
        if not name or not name.strip():
            raise ValueError("Prompt name is required.")
        if not text or not text.strip():
            raise ValueError("Prompt text is required.")
        if mode and mode not in TTS_MODELS:
            raise ValueError(f"Unknown mode {mode!r}: use {', '.join(TTS_MODELS)}.")
        if version and version not in MULTILINGUAL_VERSIONS:
            raise ValueError(f"Unknown multilingual version {version!r}: use {' or '.join(MULTILINGUAL_VERSIONS)}.")
        if unknown := [k for k in (generation or {}) if k not in GENERATION_OPTIONS]:
            raise ValueError(f"Unknown generation option(s): {', '.join(unknown)}.")
        if voice_id:
            voice_id = self.library.get(voice_id).id  # must exist
        return self.prompts.save(Prompt(
            id="", name=name.strip(), text=text, mode=mode or None,
            language=normalize_language(language) if language else None, version=version or None,
            voice_id=voice_id or None, generation={k: v for k, v in (generation or {}).items() if v is not None}))

    @uses_models
    def transcribe(self, audio: Audio, language: Optional[str] = None) -> dict[str, Any]:
        """Whisper speech-to-text. ``language`` is a code or name; unset or "auto" detects it."""
        wav, sr = audio
        if not wav.size or float(np.max(np.abs(wav))) < 1e-3:
            raise ValueError("The audio is silent: there is nothing to transcribe.")
        language = (language or "").strip()
        if language.lower() in ("", "auto"):
            language = None
        elif language.lower() in LANGUAGES or language.lower() in {n.lower() for n in LANGUAGES.values()}:
            language = normalize_language(language)  # Whisper takes the same ISO codes
        t0 = time.perf_counter()
        out = self.backend.transcribe(audio, language)
        return {**out, "language": language or out.get("language"), "duration": round(len(wav) / sr, 3),
                "elapsed": round(time.perf_counter() - t0, 3)}

    @uses_models
    def translate_speech(self, source: Audio, language: str, source_language: Optional[str] = None,
                         ref_audio: Optional[Audio] = None, voice_id: Optional[str] = None, keep_voice: bool = False,
                         version: Optional[str] = None, params: Optional[GenerationParams] = None,
                         preset: Optional[str] = None) -> SynthesisResult:
        """Translate a recording: transcribe it, translate the words and speak them in ``language``.

        The voice is a reference clip, a library voice, or with ``keep_voice`` the speaker of the recording
        itself; with none of these the language's sample speaker talks. ``source_language`` is detected when unset.
        """
        if sum([ref_audio is not None, bool(voice_id), keep_voice]) > 1:
            raise ValueError("Give at most one of ref_audio, voice_id or keep_voice.")
        target = normalize_language(language)
        t0 = time.perf_counter()
        heard = self.transcribe(source, source_language)
        text = heard["text"].strip()
        if not text:
            raise ValueError("No speech was found in the recording.")
        spoken_from = heard["language"]
        if not spoken_from:
            raise ValueError("Could not tell which language the recording is in: set source_language.")
        translated = self.translate(text, spoken_from, target)["text"]
        result = self.multilingual(translated, target, source if keep_voice else ref_audio, voice_id, version, params, preset)
        result.mode = "translate_speech"
        result.elapsed = time.perf_counter() - t0
        if keep_voice:
            result.voice = "source"
        clip = lambda s: s if len(s) <= 400 else s[:399] + "…"  # the metadata travels in an HTTP header
        result.details.update({"source_language": spoken_from, "transcript": clip(text), "translation": clip(translated),
                               "source_duration": heard["duration"]})
        return result

    @uses_models
    def detect_watermark(self, audio: Audio) -> dict[str, Any]:
        """Look for the Perth watermark that Chatterbox embeds in everything it generates."""
        score = self.backend.detect_watermark(audio)
        return {"score": round(score, 3), "watermarked": score >= 0.5}

    def info(self) -> dict[str, Any]:
        return self.backend.status()

    def unload(self, wait: bool = False) -> dict[str, Any]:
        """Free every loaded model and its VRAM, e.g. for another app on the same GPU.

        While requests are running: ``wait`` for them, or raise ``BusyError``.
        """
        with self.activity.idle(wait):
            return {"unloaded": self.backend.unload(), "vram": self.backend.vram()}

    # ================================================================ internals

    def _tts(self, model: str, text: str, ref_audio: Optional[Audio], voice_id: Optional[str],
             params: GenerationParams, language: Optional[str] = None, version: Optional[str] = None,
             preset: Optional[str] = None, translate_from: Optional[str] = None, iterations: int = 1) -> SynthesisResult:
        if not text or not text.strip():
            raise ValueError("Text is required.")
        if ref_audio is not None and voice_id:
            raise ValueError("Give at most one of ref_audio or voice_id.")
        if not 1 <= iterations <= MAX_ITERATIONS:
            raise ValueError(f"iterations must be between 1 and {MAX_ITERATIONS}.")
        translated_from = None
        if translate_from and translate_from.strip().lower() not in ("", "none"):
            # The English models speak English; Multilingual speaks the requested language.
            translated_from = normalize_language(translate_from)
            if translated_from != (language or "en"):
                text = self.translate(text, translated_from, language or "en")["text"]
            else:
                translated_from = None
        params = apply_preset(preset, params, model)  # explicit options win over the preset's
        if iterations > 1 and any(s.voice for s in parse_markup(text, self.settings.max_chunk_chars, model)):
            raise ValueError("Re-cloning (iterations > 1) can't be combined with [voice] spans: the other voices would "
                             "leak into the reference that is fed back.")

        t0 = time.perf_counter()
        with part(0, iterations, f"Pass 1 of {iterations}" if iterations > 1 else ""):
            result = self._synthesize(model, text, ref_audio, voice_id, params, language, version)
        passes = [round(result.duration, 3)]
        for n in range(2, iterations + 1):
            # Re-clone: the previous take becomes the reference clip of the next one.
            spoken = len(A.trim_silence(result.audio, result.sample_rate)) / result.sample_rate
            if spoken < self.settings.min_ref_seconds:
                raise ValueError(
                    f"Pass {n - 1} produced only {spoken:.1f}s of speech, but feeding it back as the reference needs at "
                    f"least {self.settings.min_ref_seconds:g}s: use a longer text.")
            with part(n - 1, iterations, f"Pass {n} of {iterations}"):
                again = self._synthesize(model, text, (result.audio, result.sample_rate), None, params, language, version)
            again.voice = result.voice  # still the voice the request started from
            again.warnings = list(dict.fromkeys(result.warnings + again.warnings))
            result = again
            passes.append(round(result.duration, 3))
        result.elapsed = time.perf_counter() - t0
        if iterations > 1:
            result.details.update({"iterations": iterations, "pass_durations": passes})
        if preset:
            result.details["preset"] = preset.strip().lower()
        if translated_from:
            result.details["translated_from"] = translated_from
        return result

    def _synthesize(self, model: str, text: str, ref_audio: Optional[Audio], voice_id: Optional[str],
                    params: GenerationParams, language: Optional[str], version: Optional[str]) -> SynthesisResult:
        """One take of the (already translated) text, with the preset already applied to ``params``."""
        segments = parse_markup(text, self.settings.max_chunk_chars, model)
        warnings: list[str] = []
        voice, label = self._voice(ref_audio, voice_id, warnings)

        # [settings] and [voice] spans split the text into runs that share a voice and options. Resolve
        # everything up front so a bad voice id fails before any audio is generated.
        runs: dict[tuple, list[int]] = {}
        for i, seg in enumerate(segments):
            if seg.text:
                runs.setdefault((seg.voice, seg.settings), []).append(i)
        voices: dict[Optional[str], tuple[Optional[Audio], str]] = {None: (voice, label)}
        ignored: dict[str, None] = {}
        accent_checked: set[Optional[str]] = set()
        run_params: dict[tuple, GenerationParams] = {}
        for key in runs:
            span_voice, overrides = key
            if span_voice not in voices:
                voices[span_voice] = self._voice(None, span_voice, warnings)
            run_params[key] = replace(params, **dict(overrides))
            ignored.update(dict.fromkeys(run_params[key].unsupported(model)))
            if language and (span_voice or voice_id) not in accent_checked:
                accent_checked.add(span_voice or voice_id)
                self._warn_accent(span_voice or voice_id, language, run_params[key], warnings)
        if ignored:
            warnings.insert(0, f"{MODEL_LABELS[model]} ignores {', '.join(ignored)}.")

        t0 = time.perf_counter()
        wavs: dict[int, np.ndarray] = {}
        sr = 0
        for n, (key, indices) in enumerate(runs.items()):
            with part(n, len(runs)):
                out, sr = self.backend.synthesize(model, [segments[i].text for i in indices], voices[key[0]][0],
                                                  run_params[key], language, version)
            wavs.update(zip(indices, out))
        pieces = [A.silence(s.pause, sr) if s.is_pause else wavs[i] for i, s in enumerate(segments)]
        details: dict[str, Any] = {"model": MODEL_LABELS[model] + (f" {version}" if version else "")}
        used = list(dict.fromkeys(voices[k[0]][1] for k in runs))
        if len(used) > 1:
            details["voices"] = used
        return SynthesisResult(audio=A.concat(pieces, sr), sample_rate=sr, mode=model, language=language, voice=label,
                               segments=sum(1 for s in segments if s.text), elapsed=time.perf_counter() - t0,
                               warnings=warnings, details=details)

    def _warn_accent(self, voice_id: Optional[str], language: str, params: GenerationParams, warnings: list[str]) -> None:
        """Warn when a voice speaks another language than the text: with CFG on, it lends its accent."""
        if not voice_id or voice_id.lower() == DEFAULT_VOICE:
            return
        voice = self.library.get(voice_id)
        cfg = params.cfg_weight if params.cfg_weight is not None else 0.5
        if voice.language and voice.language != language and cfg > 0:
            warnings.append(
                f"The reference speaks {LANGUAGES.get(voice.language, voice.language)} but the text is "
                f"{LANGUAGES[language]}, so the output may carry its accent. Set CFG / pace to 0 to avoid that.")

    def _voice(self, ref_audio: Optional[Audio], voice_id: Optional[str], warnings: list[str]) -> tuple[Optional[Audio], str]:
        """Reference clip for a request (None: the model's built-in voice) and a label for the metadata."""
        if ref_audio is not None:
            return self._prepare_reference(ref_audio, warnings), "upload"
        if not voice_id or voice_id.lower() == DEFAULT_VOICE:
            return None, DEFAULT_VOICE
        voice = self.library.get(voice_id)
        if voice.kind == "sample":
            return self._sample_reference(voice), voice.id
        return self.library.reference(voice.id), voice.id

    def _prepare_reference(self, ref_audio: Audio, warnings: list[str]) -> Audio:
        wav, sr = ref_audio
        wav = A.trim_silence(wav, sr)
        seconds = len(wav) / sr
        if seconds < self.settings.min_ref_seconds:
            raise ValueError(
                f"Reference audio has {seconds:.1f}s of speech; at least {self.settings.min_ref_seconds:g}s is required "
                "(about 10 s of clean speech works best)."
            )
        if seconds > self.settings.max_ref_seconds:
            wav = wav[: int(self.settings.max_ref_seconds * sr)]
            warnings.append(f"Reference audio was trimmed to {self.settings.max_ref_seconds:g}s.")
        return A.peak_normalize(wav), sr

    def _sample_reference(self, voice: Voice) -> Audio:
        """A demo voice's reference clip, downloaded once and cached in the samples folder."""
        if self.backend.name == "mock":  # no network in mock mode: a distinct placeholder clip per voice
            from .backends.mock import SAMPLE_RATE, _tone

            return _tone(8.0, voice.id, None), SAMPLE_RATE
        path = self.settings.samples_dir / (voice.id + "." + voice.url.rsplit(".", 1)[-1])
        with self._sample_lock:
            if not path.is_file():
                import httpx

                try:
                    res = httpx.get(voice.url, timeout=60.0, follow_redirects=True)
                    res.raise_for_status()
                except httpx.HTTPError as e:
                    raise BackendError(f"Could not download the {voice.name} voice from {voice.url}: {e}") from e
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(res.content)
        return A.load_audio(path)


_engine: Optional[Engine] = None
_engine_lock = threading.Lock()


def get_engine() -> Engine:
    global _engine
    with _engine_lock:
        if _engine is None:
            _engine = Engine()
        return _engine


def set_engine(engine: Optional[Engine]) -> None:
    global _engine
    with _engine_lock:
        _engine = engine
