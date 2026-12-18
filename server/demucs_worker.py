"""Isolated Demucs worker, invoked only by task_stems with verified local weights."""
import sys
from pathlib import Path


def main() -> None:
    import soundfile as sf
    import torch
    from demucs.apply import apply_model
    from demucs.pretrained import get_model

    weights = Path(sys.argv[1])
    torch.set_num_threads(min(torch.get_num_threads(), 6))
    model = get_model("955717e8", repo=weights.parent).eval()
    if len(sys.argv) == 2:
        return
    output = Path(sys.argv[3])
    # Process bounded chunks with context on both ends. Subtraction preserves the
    # exact original mix when the two stems are recombined, including room tone.
    rate = model.samplerate
    with (sf.SoundFile(sys.argv[2]) as source,
          sf.SoundFile(output / "voice.wav", "w", rate, 2, subtype="FLOAT") as voice,
          sf.SoundFile(output / "background.wav", "w", rate, 2, subtype="FLOAT") as background,
          torch.inference_mode()):
        if not source.frames or source.samplerate != rate or source.channels != 2:
            raise ValueError("invalid audio")
        for first in range(0, source.frames, 60 * rate):
            start = max(0, first - 2 * rate)
            stop = min(first + 60 * rate, source.frames)
            source.seek(start)
            mix = torch.from_numpy(source.read(min(source.frames, stop + 2 * rate) - start, dtype="float32")).T
            mono = mix.mean(0)
            scale = mono.std(unbiased=False).clamp(min=1e-6)
            mean = mono.mean()
            separated = apply_model(model, ((mix - mean) / scale)[None], shifts=0, progress=False)
            vocals = separated[0, model.sources.index("vocals")] * scale + mean
            section = slice(first - start, stop - start)
            voice.write(vocals[:, section].T.contiguous().numpy())
            background.write((mix - vocals)[:, section].T.contiguous().numpy())


if __name__ == "__main__":
    main()
