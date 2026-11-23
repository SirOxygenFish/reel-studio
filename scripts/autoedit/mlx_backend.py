"""faster-whisper's WhisperModel interface on top of MLX Whisper (the Apple GPU on Apple Silicon), so the rest of the
pipeline does not care which backend runs:

    m = MLXWhisperModel("large-v3")                        # -> mlx-community/whisper-large-v3-mlx (common.mlx_repo)
    segments, info = m.transcribe(audio16k, language="en", word_timestamps=True, ...
    lang, prob, probs = m.detect_language(audio16k)

Segments and words carry the same fields as faster-whisper's (start, end, text, avg_logprob, no_speech_prob, words with
start/end/word/probability). Differences: MLX decodes greedily (beam_size is ignored, the temperature fallback stays),
and vad_filter is ignored (the pipeline cuts windows from its own audio measurements anyway).
Chosen by common.whisper_backend(): config whisper_backend auto (Apple Silicon) | mlx | faster.
"""
from __future__ import annotations

import os
from types import SimpleNamespace as NS

import numpy as np

import common as C

SR = 16000


class MLXWhisperModel:
    def __init__(self, model: str = "large-v3", **_):
        os.environ["PATH"] = os.path.dirname(C.FF) + os.pathsep + os.environ.get("PATH", "")   # mlx decodes files with ffmpeg
        import mlx.core as mx                                   # noqa: F401 - fail early when MLX is missing
        import mlx_whisper                                      # noqa: F401
        self.repo = C.mlx_repo(model)
        from huggingface_hub import snapshot_download          # the weights live in the data dir (HF_HOME), fetched once
        self.path = snapshot_download(self.repo)
        self._model = None

    def _get(self):
        if self._model is None:
            import mlx.core as mx
            from mlx_whisper.transcribe import ModelHolder
            self._model = ModelHolder.get_model(self.path, mx.float16)
        return self._model

    def transcribe(self, audio, language=None, beam_size=None, word_timestamps=False, vad_filter=False,
                   condition_on_previous_text=True, initial_prompt=None, hallucination_silence_threshold=None,
                   clip_timestamps=None, temperature=None, **_):
        import mlx_whisper
        if not isinstance(audio, str):
            audio = np.ascontiguousarray(np.asarray(audio, dtype=np.float32).ravel())
        kw = dict(path_or_hf_repo=self.path, language=language, verbose=None, word_timestamps=word_timestamps,
                  condition_on_previous_text=condition_on_previous_text, initial_prompt=initial_prompt or None)
        if temperature is not None:
            kw["temperature"] = temperature
        if hallucination_silence_threshold is not None and word_timestamps:
            kw["hallucination_silence_threshold"] = hallucination_silence_threshold
        if clip_timestamps:
            kw["clip_timestamps"] = clip_timestamps if isinstance(clip_timestamps, str) else ",".join(str(x) for x in clip_timestamps)
        r = mlx_whisper.transcribe(audio, **kw)
        segs = []
        for s in r.get("segments", []):
            ws = [NS(start=float(w["start"]), end=float(w["end"]), word=w["word"], probability=float(w.get("probability", 1.0)))
                  for w in s.get("words", [])] if word_timestamps else None
            segs.append(NS(start=float(s["start"]), end=float(s["end"]), text=s["text"], words=ws,
                           avg_logprob=float(s.get("avg_logprob", 0.0)), no_speech_prob=float(s.get("no_speech_prob", 0.0))))
        dur = None if isinstance(audio, str) else len(audio) / SR
        return iter(segs), NS(language=r.get("language", language), language_probability=1.0, duration=dur)

    def detect_language(self, audio, vad_filter=False, **_):
        """(code, probability, [(code, p), ...]) from the first 30 s, like faster-whisper"""
        from mlx_whisper.audio import N_FRAMES, log_mel_spectrogram, pad_or_trim
        m = self._get()
        a = np.ascontiguousarray(np.asarray(audio, dtype=np.float32).ravel())
        mel = pad_or_trim(log_mel_spectrogram(a, n_mels=m.dims.n_mels), N_FRAMES, axis=-2)
        import mlx.core as mx
        _, probs = m.detect_language(mel.astype(mx.float16))
        if isinstance(probs, list):
            probs = probs[0]
        ranked = sorted(((k, float(v)) for k, v in probs.items()), key=lambda kv: -kv[1])
        return ranked[0][0], ranked[0][1], ranked
