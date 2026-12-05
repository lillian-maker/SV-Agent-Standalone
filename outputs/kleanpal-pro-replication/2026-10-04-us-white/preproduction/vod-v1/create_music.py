import hashlib
import json
import pathlib
import wave

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent
RATE = 48000
DURATION = 30
rng = np.random.default_rng(10406)
audio = np.zeros(RATE * DURATION, dtype=np.float64)
score = []
chords = [(48, 55, 60, 64, 67), (45, 52, 57, 60, 64), (41, 48, 53, 57, 60), (43, 50, 55, 59, 62)]


def note(midi, start, length, velocity):
    frequency = 440 * 2 ** ((midi - 69) / 12)
    size = int(RATE * length)
    t = np.arange(size) / RATE
    envelope = (1 - np.exp(-t / 0.018)) * np.exp(-t / (1.15 + (72 - midi) * 0.012))
    envelope *= np.minimum(1, (length - t) / 0.32)
    sound = np.zeros(size)
    for harmonic, amplitude in ((1, 1), (2, 0.18), (3, 0.065), (4, 0.025)):
        sound += amplitude * np.sin(2 * np.pi * frequency * harmonic * t) * np.exp(-t * (harmonic - 1) * 0.7)
    sound *= envelope * velocity
    offset = int(start * RATE)
    count = min(size, len(audio) - offset)
    if count > 0:
        audio[offset:offset + count] += sound[:count]
    score.append({"midi": midi, "start_s": round(start, 4), "duration_s": length, "velocity": velocity})


def main():
    target = ROOT / "original-evening-bed.wav"
    if target.exists():
        raise ValueError("existing_audio_preserved")
    for bar in range(8):
        chord = chords[bar % len(chords)]
        origin = 0.25 + bar * 3.4
        note(chord[0], origin, 4.0, 0.16)
        for step, index in enumerate((2, 3, 4, 3)):
            note(chord[index], origin + 0.18 + step * 0.77 + rng.uniform(-0.018, 0.018), 2.7, 0.12)
    dry = audio.copy()
    for delay, gain in ((0.091, 0.1), (0.173, 0.065), (0.311, 0.04)):
        n = int(delay * RATE)
        audio[n:] += dry[:-n] * gain
    envelope = np.ones(len(audio))
    envelope[:RATE] = np.linspace(0, 1, RATE)
    envelope[-3 * RATE:] = np.linspace(1, 0, 3 * RATE)
    audio[:] *= envelope
    peak = np.max(np.abs(audio))
    if not np.isfinite(peak) or peak <= 0:
        raise ValueError("invalid_audio")
    audio[:] *= 0.35 / peak
    samples = np.round(audio * 32767).astype("<i2")
    with wave.open(str(target), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(RATE)
        output.writeframes(samples.tobytes())
    record = {"origin": "local_procedural_synthesis", "external_audio_samples": 0,
              "existing_melody_copied": False, "sound": "soft_plucked_keyboard_like_original_instrumental",
              "speech": "none_by_construction", "duration_seconds": DURATION,
              "file": target.name, "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
              "script_sha256": hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest(),
              "sample_rate": RATE, "channels": 1, "peak_dbfs": round(20 * np.log10(0.35), 2),
              "rms_dbfs": round(20 * np.log10(np.sqrt(np.mean(audio ** 2))), 2), "score": score,
              "scope": "original_preview_music_not_legal_or_commercial_clearance", "review_state": "not_listened_to_by_human"}
    with (ROOT / "original-evening-bed-receipt.json").open("x") as output:
        json.dump(record, output, indent=2)
    print(json.dumps({k:v for k,v in record.items() if k != "score"}, indent=2))


if __name__ == "__main__":
    main()
