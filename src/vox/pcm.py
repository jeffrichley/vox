"""Audio as bytes (what the Engine passes) and as float arrays (what sherpa-onnx takes).

numpy, not a Python list: converting a 35 s clip as a list cost about 15 ms, and the
voice detector's per-sample loop about 45 ms more, on every Dictation (`just bench`).
"""

import numpy as np
from numpy.typing import NDArray


def to_floats(audio: bytes) -> NDArray[np.float32]:
    """16-bit little-endian mono PCM as floats from -1 to 1; a dangling byte is dropped."""
    samples = np.frombuffer(audio[: len(audio) // 2 * 2], dtype="<i2")
    return samples.astype(np.float32) / np.float32(32768)


def from_floats(samples: NDArray[np.float32]) -> bytes:
    """Floats from -1 to 1 as 16-bit little-endian PCM, clipped at full scale."""
    return np.clip(samples * 32768, -32768, 32767).astype("<i2").tobytes()
