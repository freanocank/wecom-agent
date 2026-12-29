"""Offline-only optional OCR and normalized sentence embeddings."""

import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path


def invoke(args, data):
    try:
        proc = subprocess.run(args, input=data, capture_output=True, timeout=120, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("local_backend_unavailable") from None
    if proc.returncode:
        raise ValueError("local_model_or_decoder_unavailable")
    return proc.stdout.decode("utf-8").strip()


def swift(mode, data):
    return invoke(["swift", str(Path(__file__).with_suffix(".swift")), mode], data)


def ocr(data):
    if not data or len(data) > 10 * 1024 * 1024:
        raise ValueError("empty_or_oversize_image")
    text = (
        swift("ocr", data)
        if sys.platform == "darwin"
        else invoke(["tesseract", "stdin", "stdout", "-l", os.getenv("CHAT_OCR_LANG", "chi_sim+eng")], data)
    )
    return {"media_status": "ok" if text else "no_text", "ocr": text}


def vectors(texts):
    model = os.getenv("CHAT_EMBED_MODEL")
    if model and Path(model).is_dir():
        from sentence_transformers import SentenceTransformer

        encoder = SentenceTransformer(model, local_files_only=True, trust_remote_code=False)
        values = encoder.encode(texts).tolist()
    elif sys.platform == "darwin" and not model:
        lang = "zh" if re.search("[一-鿿]", texts[0]) else "en"
        values = json.loads(swift(lang, json.dumps(texts).encode()))
    else:
        raise ValueError("Set CHAT_EMBED_MODEL to an installed local sentence-transformers model.")
    if len(values) != len(texts) or not values[0]:
        raise ValueError("Embedding unavailable for this language.")
    output = []
    for vector in values:
        norm = math.sqrt(sum(x * x for x in vector)) or 1
        output.append([x / norm for x in vector])
    return output
