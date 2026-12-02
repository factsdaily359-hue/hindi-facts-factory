import argparse
import re
from pathlib import Path

import torch
import torchaudio
from chatterbox.mtl_tts import ChatterboxMultilingualTTS


def split_text(text, max_chars=260):
    sentences = [s.strip() for s in re.split(r"(?<=[।!?])\s+", text.strip()) if s.strip()]
    chunks = []
    current = ""
    for sentence in sentences:
        while len(sentence) > max_chars:
            cut = sentence.rfind(" ", 0, max_chars)
            if cut < 80:
                cut = max_chars
            piece, sentence = sentence[:cut].strip(), sentence[cut:].strip()
            if current:
                chunks.append(current)
                current = ""
            chunks.append(piece)
        candidate = (current + " " + sentence).strip()
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                chunks.append(current)
            current = sentence
    if current:
        chunks.append(current)
    return chunks


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--text", required=True)
    parser.add_argument("--reference", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    if not Path(args.reference).is_file():
        raise FileNotFoundError("Reference voice file not found: " + args.reference)

    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"CHATTERBOX_DEVICE={device}", flush=True)
    torch.set_num_threads(4)
    model = ChatterboxMultilingualTTS.from_pretrained(device=device)

    pieces = split_text(args.text)
    print(f"CHATTERBOX_TEXT_CHUNKS={len(pieces)}", flush=True)
    audio_parts = []
    for index, piece in enumerate(pieces, start=1):
        print(f"CHATTERBOX_RENDERING_CHUNK={index}/{len(pieces)}", flush=True)
        generated = model.generate(
            piece, language_id="hi", audio_prompt_path=args.reference,
            exaggeration=0.35, cfg_weight=0.20, temperature=0.75,
        )
        generated = generated.detach().cpu()
        if generated.ndim == 1:
            generated = generated.unsqueeze(0)
        audio_parts.append(generated)
        if index < len(pieces):
            silence = torch.zeros((generated.shape[0], int(model.sr * 0.22)))
            audio_parts.append(silence)

    combined = torch.cat(audio_parts, dim=-1)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    torchaudio.save(str(output), combined, model.sr)
    print(f"CHATTERBOX_WAV_READY={output}", flush=True)


if __name__ == "__main__":
    main()
