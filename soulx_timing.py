"""Build SoulX note events in integer 20 ms frames."""
from __future__ import annotations

import numpy as np

FPS = 50
REST = "<SP>"


def minimum(phone):
    return 4 + phone.count("-") if phone.startswith("en_") else 3


def pitch(f0):
    voiced = f0[f0 > 0]
    return int(np.clip(round(69 + 12 * np.log2(np.median(voiced) / 440)), 1, 127)) if voiced.size else 0


def boundaries(phones, wave, f0):
    """Find syllable boundaries near onsets, pitch changes and energy dips.

    The duration prior keeps a long sustained vowel from consuming the next
    syllable. This is an acoustic estimate, not a transcript alignment.
    """
    frames = len(f0)
    minima = [minimum(p) for p in phones]
    if sum(minima) > frames:
        raise ValueError("歌词太密，请减少字数或延长这句的时间。")
    blocks = wave.reshape(frames, -1)
    energy = np.sqrt(np.mean(blocks ** 2, axis=1))
    voiced = np.flatnonzero(f0 > 0)
    if not voiced.size:
        raise ValueError("未检测到有效人声音高，请检查原唱片段和参考句。")
    start, end = max(0, voiced[0] - 5), min(frames, voiced[-1] + 7)
    if end - start < sum(minima):
        start, end = 0, frames
    if start < 3:
        start = 0
    if frames - end < 3:
        end = frames
    # Positive spectral flux measures consonant attacks better than RMS alone.
    spectrum = np.abs(np.fft.rfft(blocks * np.hanning(blocks.shape[1])))
    flux = np.maximum(0, np.diff(spectrum, axis=0, prepend=spectrum[:1])).sum(axis=1)
    flux = np.minimum(1, flux / (np.percentile(flux, 95) + 1e-7))
    dip = 1 - np.minimum(1, energy / (np.percentile(energy, 80) + 1e-7))
    jumps = np.minimum(1, np.abs(np.diff(np.log2(np.maximum(f0, 1)), prepend=0)) * 6)
    score = flux + 0.65 * dip + 0.7 * jumps
    spacing = (end - start) / len(phones)
    prev = np.array([start])
    costs = np.array([0.0])
    paths = []
    for i, duration in enumerate(minima[:-1], 1):
        center = start + spacing * i
        left = start + sum(minima[:i])
        right = end - sum(minima[i:])
        lo = min(right, max(left, int(center - spacing)))
        hi = max(lo, min(right, int(center + spacing)))
        # Always include a feasible allocation even for long English tokens.
        anchor = left + round((end - start - sum(minima)) * i / len(phones))
        candidates = np.unique(np.append(np.arange(lo, hi + 1), anchor))
        gaps = candidates[:, None] - prev[None, :]
        distance = costs + 1.8 * (gaps / spacing - 1) ** 2
        distance[gaps < duration] = np.inf
        paths.append((prev, distance.argmin(axis=1)))
        costs = distance.min(axis=1) + ((candidates - center) / spacing) ** 2 - score[candidates]
        prev = candidates
    best = (costs + 1.8 * ((end - prev) / spacing - 1) ** 2).argmin()
    cuts = [end, prev[best]]
    for positions, parent in reversed(paths):
        best = parent[best]
        cuts.append(positions[best])
    return list(reversed(cuts))


def melody(phones, wave, f0):
    cuts = boundaries(phones, wave, f0)
    events = []
    if cuts[0]:
        events.append((REST, cuts[0], 0, 1))
    for phone, a, b in zip(phones, cuts, cuts[1:]):
        # A real breath or instrumental gap should remain silent.
        voiced = np.flatnonzero(f0[a:b] > 0)
        stop = max(a + minimum(phone), a + voiced[-1] + 6) if voiced.size else b
        if b - stop < 10:
            stop = b
        events.append((phone, stop - a, pitch(f0[a:stop]), 2))
        if stop < b:
            events.append((REST, b - stop, 0, 1))
    if cuts[-1] < len(f0):
        events.append((REST, len(f0) - cuts[-1], 0, 1))
    return events


def score(phones, notes, frames):
    """Use one syllable per note, slurs for extra notes and splits for extra text."""
    spans = []
    for start, end, key in sorted(notes, key=lambda n: (n[0], -n[2])):
        a, b = max(0, round(start * FPS)), min(frames, round(end * FPS))
        if spans and a == spans[-1][0]:
            continue
        if spans:
            spans[-1][1] = min(spans[-1][1], a)
        if a < b:
            spans.append([a, b, key])
    spans = [s for s in spans if s[1] - s[0] >= 3]
    if not spans:
        raise ValueError("这句没有可用的 MIDI 音符，请检查音轨和分句时间。")
    counts = [1] * len(spans)
    for _ in range(len(phones) - len(spans)):
        i = max(range(len(spans)), key=lambda j: (spans[j][1] - spans[j][0]) / counts[j])
        counts[i] += 1
    events = []
    cursor = 0
    last = -1
    total = sum(counts)
    position = 0
    for (a, b, key), count in zip(spans, counts):
        if a - cursor >= 3:
            events.append((REST, a - cursor, 0, 1))
        else:
            a = cursor
        for j in range(count):
            index = position * len(phones) // total
            length = (b - a) * (j + 1) // count - (b - a) * j // count
            if length < minimum(phones[index]):
                raise ValueError("MIDI 音符太短，无法容纳对应歌词，请检查音符和字数。")
            events.append((phones[index], length, key, 3 if index == last else 2))
            last = index
            position += 1
        cursor = b
    if frames - cursor >= 3:
        events.append((REST, frames - cursor, 0, 1))
    elif frames > cursor:
        p, n, key, kind = events[-1]
        events[-1] = (p, n + frames - cursor, key, kind)
    return events
