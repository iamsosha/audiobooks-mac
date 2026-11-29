"""Громкость и MP3 без ffmpeg: только numpy, soundfile и lameenc (крошечная обёртка над кодеком LAME).

Громкость меряем по тому же стандарту, что и ffmpeg (EBU R128 / ITU-R BS.1770: K-взвешивание,
блоки 400 мс с перекрытием 75%, абсолютный порог −70 LUFS и относительный −10 LU),
и выставляем всей главе одну общую поправку: так все главы звучат одинаково громко.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

TARGET_LUFS = -16.0  # громкость речи в моно, одинаковая во всех главах
PEAK_LIMIT = 10 ** (-1.0 / 20)  # пики не громче −1 дБ, чтобы ничего не хрипело
BITRATE_KBPS = 64
SUB_BLOCK_SEC = 0.1  # 4 таких кусочка = блок 400 мс со сдвигом 100 мс


def _biquad(b, a, w: np.ndarray) -> np.ndarray:
    z = np.exp(-1j * w)
    return (b[0] + b[1] * z + b[2] * z * z) / (a[0] + a[1] * z + a[2] * z * z)


def k_weighting(sample_rate: int, n: int) -> np.ndarray:
    """|H(f)|² фильтра K-взвешивания BS.1770 для rfft длины n (коэффициенты как в libebur128)."""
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
    """(громкость в LUFS, пиковый уровень 0..1) для моно-WAV, читаем кусками — память не растёт."""
    import soundfile as sf

    with sf.SoundFile(str(wav_path)) as f:
        sr = f.samplerate
        n = int(sr * SUB_BLOCK_SEC)
        weight = k_weighting(sr, n)
        weight[1:-1] *= 2  # rfft хранит половину спектра: остальные частоты учитываем дважды (Парсеваль)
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
    blocks = (p[:-3] + p[1:-2] + p[2:-1] + p[3:]) / 4  # блоки 400 мс со сдвигом 100 мс
    loud = -0.691 + 10 * np.log10(np.maximum(blocks, 1e-12))
    gated = blocks[loud > -70.0]
    if gated.size == 0:
        return -70.0, peak
    relative = -0.691 + 10 * np.log10(gated.mean()) - 10.0
    final = blocks[loud > max(-70.0, relative)]
    return float(-0.691 + 10 * np.log10(final.mean())), peak


MAX_LIMIT_DB = 8.0  # лимитер приглушает отдельные пики не больше чем на 8 дБ (столько же делал ffmpeg на русских главах)
LIMITER_SEC = 0.02  # окно лимитера: плавное «проседание» громкости вокруг пика, ~20 мс


def _sliding_min(x: np.ndarray, w: int) -> np.ndarray:
    """Минимум в окне w (нечётное, по центру) для каждого отсчёта — за линейное время (алгоритм van Herk)."""
    n, pad = len(x), w // 2
    xp = np.pad(x, (pad, pad), constant_values=1.0)
    blocks = -(-len(xp) // w)
    xp = np.pad(xp, (0, blocks * w - len(xp)), constant_values=1.0).reshape(blocks, w)
    prefix = np.minimum.accumulate(xp, axis=1).ravel()
    suffix = np.minimum.accumulate(xp[:, ::-1], axis=1)[:, ::-1].ravel()
    i = np.arange(n)
    return np.minimum(suffix[i], prefix[i + w - 1])


def _box(x: np.ndarray, w: int) -> np.ndarray:
    """Скользящее среднее в окне w (по центру)."""
    pad = w // 2
    c = np.cumsum(np.concatenate([[0.0], np.pad(x, (pad, pad), mode="edge")]))
    return (c[w:] - c[:-w]) / w


def _limiter_gain(x: np.ndarray, w: int) -> np.ndarray:
    """Плавная кривая усиления ≤ 1, при которой ни один отсчёт не громче PEAK_LIMIT.
    Минимум в окне, затем среднее в том же окне: результат всегда не больше нужного в каждой точке."""
    need = np.minimum(1.0, PEAK_LIMIT / np.maximum(np.abs(x), 1e-9))
    if need.min() >= 1.0:
        return np.ones_like(x)
    return _box(_sliding_min(need, w), w)


def encode_mp3(wav_path: Path, mp3_path: Path) -> None:
    """Выравниваем громкость (одна поправка на всю главу, редкие пики мягко приглушает лимитер)
    и кодируем в MP3 моно 24 кГц 64 кбит/с."""
    import lameenc
    import soundfile as sf

    loudness, peak = measure(wav_path)
    gain = 10 ** ((TARGET_LUFS - loudness) / 20) if loudness > -70 else 1.0
    if peak > 0:  # не даём лимитеру работать сильнее MAX_LIMIT_DB
        gain = min(gain, PEAK_LIMIT / peak * 10 ** (MAX_LIMIT_DB / 20))

    with sf.SoundFile(str(wav_path)) as f, Path(mp3_path).open("wb") as out:
        sr, total = f.samplerate, f.frames
        w = 2 * int(LIMITER_SEC * sr / 2) + 1
        step = sr * 10  # по 10 секунд, с запасом по краям, чтобы лимитер видел соседние пики
        enc = lameenc.Encoder()
        enc.set_bit_rate(BITRATE_KBPS)
        enc.set_in_sample_rate(sr)
        enc.set_channels(1)
        enc.set_quality(2)  # высокое качество кодирования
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
