"""Loudness and MP3 without ffmpeg: only numpy, soundfile and lameenc (a tiny wrapper around the LAME codec).

Loudness is measured with the same standard ffmpeg uses (EBU R128 / ITU-R BS.1770: K-weighting,
400 ms blocks with 75% overlap, an absolute gate of −70 LUFS and a relative gate of −10 LU),
and one shared gain is applied to the whole chapter, so all chapters sound equally loud.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

TARGET_LUFS = -16.0  # speech loudness for mono, the same in every chapter
PEAK_LIMIT = 10 ** (-1.0 / 20)  # peaks no louder than −1 dB, so nothing distorts
BITRATE_KBPS = 64
SUB_BLOCK_SEC = 0.1  # 4 of these sub-blocks = a 400 ms block with a 100 ms step


def _biquad(b, a, w: np.ndarray) -> np.ndarray:
    z = np.exp(-1j * w)
    return (b[0] + b[1] * z + b[2] * z * z) / (a[0] + a[1] * z + a[2] * z * z)


def k_weighting(sample_rate: int, n: int) -> np.ndarray:
    """|H(f)|² of the BS.1770 K-weighting filter for an rfft of length n (coefficients as in libebur128)."""
    f0, gain_db, q = 1681.974450955533, 3.999843853973347, 0.7071752369554196
    k = np.tan(np.pi * f0 / sample_rate)
    vh = 10 ** (gain_db / 20)
    vb = vh ** 0.4996667741545416
    a0 = 1 + k / q + k * k
    shelf_b = [(vh + vb * k / q + k * k) / a0, 2 * (k * k - vh) / a0, (vh - vb * k / q + k * k) / a0]
    shelf_a = [1.0, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0]
    f0, q = 38.13547087602444, 0.5003270373238773
    k = np.tan(np.pi * f0 / sample_rate)
    d = 1 + k / q + k * k
    hp_b = [1.0, -2.0, 1.0]
    hp_a = [1.0, 2 * (k * k - 1) / d, (1 - k / q + k * k) / d]
    w = 2 * np.pi * np.fft.rfftfreq(n)
    return np.abs(_biquad(shelf_b, shelf_a, w) * _biquad(hp_b, hp_a, w)) ** 2


def measure(wav_path: Path) -> tuple[float, float]:
    """(loudness in LUFS, peak level 0..1) for a mono WAV, read in chunks so memory does not grow."""
    import soundfile as sf

    with sf.SoundFile(str(wav_path)) as f:
        sr = f.samplerate
        n = int(sr * SUB_BLOCK_SEC)
        weight = k_weighting(sr, n)
        weight[1:-1] *= 2  # rfft keeps half the spectrum: count the other frequencies twice (Parseval)
        powers: list[float] = []
        peak = 0.0
        for block in f.blocks(blocksize=n, dtype="float32", always_2d=False, fill_value=0.0):
            if block.ndim > 1:
                block = block.mean(axis=1)
            peak = max(peak, float(np.max(np.abs(block))) if block.size else 0.0)
            spec = np.fft.rfft(block, n=n)
            powers.append(float(np.sum(np.abs(spec) ** 2 * weight)) / (n * n))
    if len(powers) < 4:
        return -70.0, peak
    p = np.array(powers)
    blocks = (p[:-3] + p[1:-2] + p[2:-1] + p[3:]) / 4  # 400 ms blocks with a 100 ms step
    loud = -0.691 + 10 * np.log10(np.maximum(blocks, 1e-12))
    gated = blocks[loud > -70.0]
    if gated.size == 0:
        return -70.0, peak
    relative = -0.691 + 10 * np.log10(gated.mean()) - 10.0
    final = blocks[loud > max(-70.0, relative)]
    return float(-0.691 + 10 * np.log10(final.mean())), peak


MAX_LIMIT_DB = 8.0  # the limiter turns individual peaks down by at most 8 dB (as much as ffmpeg did on Russian chapters)
LIMITER_SEC = 0.02  # limiter window: a smooth volume "dip" around a peak, ~20 ms


def _sliding_min(x: np.ndarray, w: int) -> np.ndarray:
    """Minimum over a window w (odd, centred) for every sample, in linear time (van Herk algorithm)."""
    n, pad = len(x), w // 2
    xp = np.pad(x, (pad, pad), constant_values=1.0)
    blocks = -(-len(xp) // w)
    xp = np.pad(xp, (0, blocks * w - len(xp)), constant_values=1.0).reshape(blocks, w)
    prefix = np.minimum.accumulate(xp, axis=1).ravel()
    suffix = np.minimum.accumulate(xp[:, ::-1], axis=1)[:, ::-1].ravel()
    i = np.arange(n)
    return np.minimum(suffix[i], prefix[i + w - 1])


def _box(x: np.ndarray, w: int) -> np.ndarray:
    """Moving average over a window w (centred)."""
    pad = w // 2
    c = np.cumsum(np.concatenate([[0.0], np.pad(x, (pad, pad), mode="edge")]))
    return (c[w:] - c[:-w]) / w


def _limiter_gain(x: np.ndarray, w: int) -> np.ndarray:
    """A smooth gain curve ≤ 1 under which no sample is louder than PEAK_LIMIT.
    Window minimum, then a mean over the same window: the result is never above what is needed at any point."""
    need = np.minimum(1.0, PEAK_LIMIT / np.maximum(np.abs(x), 1e-9))
    if need.min() >= 1.0:
        return np.ones_like(x)
    return _box(_sliding_min(need, w), w)


def encode_mp3(wav_path: Path, mp3_path: Path) -> None:
    """Even out the loudness (one gain for the whole chapter; the limiter gently tames rare peaks)
    and encode to MP3, mono, 24 kHz, 64 kbps."""
    import lameenc
    import soundfile as sf

    loudness, peak = measure(wav_path)
    gain = 10 ** ((TARGET_LUFS - loudness) / 20) if loudness > -70 else 1.0
    if peak > 0:  # keep the limiter from working harder than MAX_LIMIT_DB
        gain = min(gain, PEAK_LIMIT / peak * 10 ** (MAX_LIMIT_DB / 20))

    with sf.SoundFile(str(wav_path)) as f, Path(mp3_path).open("wb") as out:
        sr, total = f.samplerate, f.frames
        w = 2 * int(LIMITER_SEC * sr / 2) + 1
        step = sr * 10  # 10 seconds at a time, with margins on both sides so the limiter sees neighbouring peaks
        enc = lameenc.Encoder()
        enc.set_bit_rate(BITRATE_KBPS)
        enc.set_in_sample_rate(sr)
        enc.set_channels(1)
        enc.set_quality(2)  # high encoding quality
        for start in range(0, total, step):
            left = min(start, w)
            f.seek(start - left)
            chunk = f.read(min(step, total - start) + left + w, dtype="float32", always_2d=False)
            if chunk.ndim > 1:
                chunk = chunk.mean(axis=1)
            chunk = chunk * gain
            chunk = chunk * _limiter_gain(chunk, w)
            pcm = np.clip(chunk[left : left + min(step, total - start)], -1.0, 1.0)
            out.write(enc.encode((pcm * 32767).astype("<i2").tobytes()))
        out.write(enc.flush())
