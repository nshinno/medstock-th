"""Local Thai/English voice-to-text module powered by Paxa Labs PoopeyASR (50M).

Model: ``https://huggingface.co/paxalabs/paxa-poopeyasr-50m``
Uses lazy loading (``weights="int8"``, ~57 MB) on first voice request so server startup
stays instant, and boosts pharmacy medicine & supplier names for higher accuracy.
"""
from __future__ import annotations

import os
import re
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any

from medstock import catalog
from medstock.config import SUPPLIERS

_MODEL: Any = None
# PoopeyASR's character vocabulary contains Thai/Latin letters and spaces (no digits/punctuation).
_NON_ALPHA_RE = re.compile(r"[^A-Za-z\u0e00-\u0e7f ]+")


def _clean_boost_phrase(text: str) -> str:
    """Strip characters outside PoopeyASR's alphabet to prevent boost vocabulary warnings."""
    return " ".join(_NON_ALPHA_RE.sub(" ", text).split())


@lru_cache(maxsize=1)
def _pharmacy_boost_words() -> list[str]:
    """Build a compact domain boost vocabulary from supplier names and local pharmacy stock."""
    raw_terms: list[str] = list(SUPPLIERS.keys()) + [
        "พาราเซตามอล", "ฟ้าทะลายโจร", "สต็อก", "วันหมดอายุ", "สั่งซื้อ", "ราคา",
    ]
    for name in catalog.load_catalog()[:60]:
        raw_terms.append(name.split()[0])

    words: list[str] = []
    seen: set[str] = set()
    for term in raw_terms:
        cleaned = _clean_boost_phrase(term)
        if len(cleaned) >= 3 and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            words.append(cleaned)
        if len(words) >= 80:
            break
    return words


def _get_model():
    """Lazy-load PoopeyASR int8 weights once per process."""
    global _MODEL
    if _MODEL is not None:
        return _MODEL
    # Disable hf-xet chunked transfer which can stall on some networks; use standard HTTPS.
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    import poopeyasr

    # Prefer lighter int8 weights (~57 MB) with identical accuracy on CPU.
    try:
        _MODEL = poopeyasr.load(weights="int8")
    except TypeError:
        _MODEL = poopeyasr.load()
    return _MODEL


def transcribe_wav_bytes(audio_bytes: bytes, suffix: str = ".wav") -> dict[str, Any]:
    """Transcribe uploaded audio bytes to text using PoopeyASR with pharmacy word boosting."""
    if not audio_bytes:
        return {"ok": False, "text": "", "error": "Empty audio recording."}

    tmp_path: str | None = None
    try:
        model = _get_model()
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as f:
            f.write(audio_bytes)
            tmp_path = f.name
        boost = _pharmacy_boost_words()
        try:
            result = model.transcribe(tmp_path, boost=boost)
        except TypeError:
            result = model.transcribe(tmp_path)
        text = (result.get("text") if isinstance(result, dict) else str(result)).strip()
        return {"ok": True, "text": text, "error": ""}
    except ModuleNotFoundError:
        return {
            "ok": False,
            "text": "",
            "error": "paxa-poopeyasr is not installed. Run: pip install paxa-poopeyasr",
        }
    except Exception as e:
        msg = str(e)
        if "401" in msg or "403" in msg or "gated" in msg.lower() or "token" in msg.lower():
            return {
                "ok": False,
                "text": "",
                "error": (
                    "Accept model terms at huggingface.co/paxalabs/paxa-poopeyasr-50m "
                    "and run `hf auth login` (or set HF_TOKEN in .env)."
                ),
            }
        return {"ok": False, "text": "", "error": f"Voice transcription failed ({type(e).__name__}: {msg[:140]})"}
    finally:
        if tmp_path:
            try:
                Path(tmp_path).unlink(missing_ok=True)
            except Exception:
                pass
