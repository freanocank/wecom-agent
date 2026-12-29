"""Isolated local audio worker. The WeChat skill's installed decoder is optional."""

import contextlib
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def transcribe(blob):
    os.environ["HF_HUB_OFFLINE"] = "1"
    model = os.getenv("WECOM_VOICE_MODEL")
    wx = Path(os.environ.get("WECHAT_SKILL_DIR", Path.home() / ".codex/skills/wechat-data-export"))
    if wx.is_dir():
        sys.path[:0] = [str(wx), str(wx / "scripts/common")]
    if not model and wx.is_dir():
        import mcp_media

        model, _ = mcp_media._voice_ready()
    if not model or not Path(model).is_absolute() or not Path(model).is_dir():
        raise ValueError("local_model_required")
    with TemporaryDirectory() as tmp:
        wav = str(Path(tmp) / "audio.wav")
        if blob.lstrip(b"\x02").startswith((b"#!SILK_V3", b"#!OPUS_RAW")):
            import voice_decode

            voice_decode.decode_voice_blob(blob, wav)
        else:
            codec = next(
                (
                    v
                    for m, v in [
                        (b"RIFF", "wav"),
                        (b"OggS", "ogg"),
                        (b"#!AMR", "amr"),
                        (b"ID3", "mp3"),
                        (b"fLaC", "flac"),
                    ]
                    if blob.startswith(m)
                ),
                None,
            )
            if not codec:
                raise ValueError("unknown_voice_format")
            subprocess.run(
                [
                    "ffmpeg",
                    "-loglevel",
                    "error",
                    "-protocol_whitelist",
                    "pipe",
                    "-f",
                    codec,
                    "-i",
                    "pipe:0",
                    "-t",
                    "180",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    wav,
                ],
                input=blob,
                timeout=30,
                check=True,
            )
        if sys.platform == "darwin":
            import mlx_whisper

            return mlx_whisper.transcribe(wav, path_or_hf_repo=model, language="zh")["text"].strip()
        from faster_whisper import WhisperModel

        decoder = WhisperModel(model, device="cpu", compute_type="int8", local_files_only=True)
        segments, _ = decoder.transcribe(wav, language="zh")
        return "".join(s.text for s in segments).strip()


if __name__ == "__main__":
    with contextlib.redirect_stdout(sys.stderr):
        text = transcribe(sys.stdin.buffer.read())
    print(json.dumps({"media_status": "ok" if text else "empty_transcript", "transcript": text}))
