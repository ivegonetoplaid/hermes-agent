"""Cloud STT inputs over the provider's upload cap are fitted, not rejected (real ffmpeg, real files)."""

from __future__ import annotations

import array
import math
import shutil
import struct
import subprocess
import wave
from pathlib import Path
from unittest.mock import patch

import pytest

import tools.transcription_chunking as chunking
import tools.transcription_tools as tt
from tools.transcription_audio import _probe_audio_duration

_HAS_FFMPEG = bool(shutil.which("ffmpeg")) and bool(shutil.which("ffprobe"))
pytestmark = pytest.mark.skipif(not _HAS_FFMPEG, reason="ffmpeg/ffprobe not installed")


def _tone_with_pauses(path: Path, seconds: int, rate: int = 16000) -> None:
    """Alternating 1 s tone / 1 s silence, so silencedetect finds a pause every 2 s."""
    frames = bytearray()
    for second in range(seconds):
        amplitude = 6000 if second % 2 == 0 else 0
        frames += struct.pack(f"<{rate}h", *([amplitude, -amplitude] * (rate // 2)))
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(bytes(frames))


def _run(
    path: Path,
    provider: str,
    *,
    model: str | None = None,
    provider_config: dict | None = None,
    cloud_trim_silence: bool | None = False,
    measure_edges: bool = False,
):
    """Run the real transcribe_audio with only the provider's network call replaced."""
    uploads: list = []

    def handler(file_path, model_name, **_kw):
        upload = {"suffix": Path(file_path).suffix, "bytes": Path(file_path).stat().st_size,
                  "seconds": _probe_audio_duration(file_path), "model": model_name}
        if measure_edges:
            decoded = subprocess.run(
                [
                    "ffmpeg", "-v", "error", "-i", file_path, "-f", "s16le",
                    "-ac", "1", "-ar", "16000", "-",
                ],
                capture_output=True,
                check=True,
            ).stdout
            samples = array.array("h", decoded)
            window = 1600
            upload["start_db"] = _peak_db(samples[:window])
            upload["end_db"] = _peak_db(samples[-window:])
        uploads.append(upload)
        return {"success": True, "transcript": f"part{len(uploads)}", "provider": provider}

    stt_config = {"provider": provider}
    if cloud_trim_silence is not None:
        stt_config["cloud_trim_silence"] = cloud_trim_silence
    if provider_config is not None:
        stt_config[provider] = provider_config

    with patch.object(tt, "_load_stt_config", return_value=stt_config), \
         patch.object(tt, "_get_provider", return_value=provider), \
         patch.object(tt, f"_transcribe_{provider}", side_effect=handler):
        return tt.transcribe_audio(str(path), model=model), uploads


def _peak_db(samples) -> float:
    peak = max((abs(sample) for sample in samples), default=0)
    return 20 * math.log10(peak / 32768) if peak else -math.inf


def test_oversized_wav_is_reencoded_into_one_upload(tmp_path, monkeypatch):
    """A WAV over the byte cap that compresses under it goes up once, as m4a, with no seams."""
    monkeypatch.setitem(chunking._PROVIDER_MAX_BYTES, "groq", 400_000)
    wav = tmp_path / "note.wav"
    _tone_with_pauses(wav, 20)  # 640 KB of PCM, ~80 KB as 32 kbps AAC
    result, uploads = _run(wav, "groq")
    assert result == {"success": True, "transcript": "part1", "provider": "groq"}
    assert len(uploads) == 1 and uploads[0]["suffix"] == ".m4a" and uploads[0]["bytes"] < 400_000


def test_over_duration_cap_splits_in_order_under_the_cap(tmp_path, monkeypatch):
    """A model duration cap forces segments: each fits the cap, transcripts join in order, all audio is kept."""
    monkeypatch.setitem(chunking._OPENAI_MODEL_MAX_SECONDS, "gpt-4o-transcribe", 10.0)
    wav = tmp_path / "meeting.wav"
    _tone_with_pauses(wav, 30)
    result, uploads = _run(wav, "openai", model="gpt-4o-transcribe")
    assert result["success"] is True
    assert result["segments"] == len(uploads) >= 3
    assert result["transcript"] == " ".join(f"part{i}" for i in range(1, len(uploads) + 1))
    assert all(u["model"] == "gpt-4o-transcribe" and u["seconds"] <= 10.0 for u in uploads)
    assert sum(u["seconds"] for u in uploads) == pytest.approx(30.0, abs=0.5)


def test_provider_max_seconds_splits_long_audio_and_leaves_short_audio_single(tmp_path):
    """A provider override caps long uploads and does not split a recording that already fits."""
    long_wav = tmp_path / "long.wav"
    short_wav = tmp_path / "short.wav"
    _tone_with_pauses(long_wav, 30)
    _tone_with_pauses(short_wav, 8)

    long_result, long_uploads = _run(
        long_wav,
        "openai",
        model="custom-whisper",
        provider_config={"max_seconds": 10},
    )
    short_result, short_uploads = _run(
        short_wav,
        "openai",
        model="custom-whisper",
        provider_config={"max_seconds": 10},
    )

    assert long_result["success"] is True
    assert long_result["segments"] == len(long_uploads) >= 3
    assert long_result["transcript"] == " ".join(
        f"part{i}" for i in range(1, len(long_uploads) + 1)
    )
    assert all(upload["seconds"] <= 10 for upload in long_uploads)
    assert sum(upload["seconds"] for upload in long_uploads) == pytest.approx(30.0, abs=0.5)
    assert short_result == {"success": True, "transcript": "part1", "provider": "openai"}
    assert len(short_uploads) == 1


def test_provider_max_seconds_cuts_trimmed_audio_at_pauses_without_a_tiny_tail(tmp_path):
    """Default cloud trimming leaves detectable pauses and produces balanced, quiet seams."""
    wav = tmp_path / "long-with-pauses.wav"
    _tone_with_pauses(wav, 30)

    result, uploads = _run(
        wav,
        "openai",
        model="custom-whisper",
        provider_config={"max_seconds": 10},
        cloud_trim_silence=None,
        measure_edges=True,
    )

    durations = [upload["seconds"] for upload in uploads]
    assert result["success"] is True
    assert result["segments"] == len(uploads) >= 2
    assert all(duration <= 10 for duration in durations)
    assert min(durations) >= max(durations) * 0.75
    assert all(upload["end_db"] < -60 for upload in uploads[:-1])
    assert all(upload["start_db"] < -60 for upload in uploads[1:])


def test_unset_provider_max_seconds_keeps_builtin_limits():
    """An absent override preserves each provider's existing byte and duration limits."""
    assert chunking.upload_limit("openai", "whisper-1") == (25 * 1024 * 1024, 600.0)
    assert chunking.upload_limit("groq", "whisper-large-v3-turbo") == (25 * 1024 * 1024, None)
    assert chunking.upload_limit("mistral", "voxtral-mini-latest") == (500 * 1024 * 1024, 3600.0)


def test_invalid_provider_max_seconds_is_ignored_with_warnings(tmp_path, caplog):
    """Non-numeric and boolean overrides warn and preserve the built-in limit."""
    wav = tmp_path / "note.wav"
    _tone_with_pauses(wav, 8)

    for value in (0, -1, "not-a-number", True, False):
        result, uploads = _run(
            wav,
            "openai",
            model="custom-whisper",
            provider_config={"max_seconds": value},
        )
        assert result["success"] is True
        assert len(uploads) == 1

    warnings = [record for record in caplog.records if record.levelno == chunking.logging.WARNING]
    assert len(warnings) == 3
    assert all("stt.openai.max_seconds" in warning.message for warning in warnings)


def test_unknown_duration_with_configured_cap_uploads_whole_with_warning(tmp_path, caplog):
    """An unreadable duration does not reject a file that remains under the byte limit."""
    wav = tmp_path / "note.wav"
    _tone_with_pauses(wav, 8)

    with patch.object(chunking, "_probe_audio_duration", return_value=None):
        result, uploads = _run(
            wav,
            "openai",
            model="custom-whisper",
            provider_config={"max_seconds": 10},
        )

    assert result == {"success": True, "transcript": "part1", "provider": "openai"}
    assert len(uploads) == 1
    assert "Could not check the configured duration cap" in caplog.text


def test_provider_duration_cap_returns_clear_errors_when_split_tools_fail(tmp_path):
    """A configured cap never uploads the original after its splitter cannot enforce the cap."""
    wav = tmp_path / "note.wav"
    _tone_with_pauses(wav, 30)
    config = {"max_seconds": 10}

    with patch.object(chunking, "_probe_audio_duration", return_value=30.0), \
         patch.object(chunking, "_find_ffmpeg_binary", return_value=None):
        no_ffmpeg, uploads = _run(wav, "openai", model="custom-whisper", provider_config=config)
    assert no_ffmpeg["success"] is False
    assert "ffmpeg was not found" in no_ffmpeg["error"]
    assert uploads == []

    with patch.object(chunking, "_probe_audio_duration", return_value=30.0), \
         patch.object(chunking, "_find_ffmpeg_binary", return_value="ffmpeg"), \
         patch.object(chunking, "_transcode_audio_for_stt", return_value=(str(wav), None)), \
         patch.object(chunking, "_silence_midpoints", return_value=[]), \
         patch.object(
             chunking,
             "_split",
             side_effect=subprocess.CalledProcessError(1, ["ffmpeg"]),
         ):
        split_failed, uploads = _run(wav, "openai", model="custom-whisper", provider_config=config)
    assert split_failed["success"] is False
    assert "could not be split" in split_failed["error"]
    assert uploads == []
