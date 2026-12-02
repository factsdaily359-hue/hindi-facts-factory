import json
import os
import subprocess
import sys
from pathlib import Path

import torch
from diffusers import StableDiffusionPipeline, DPMSolverMultistepScheduler
from PIL import Image

MODEL_ID = os.getenv("SD_MODEL_ID", "stable-diffusion-v1-5/stable-diffusion-v1-5")
STYLE = (
    "cinematic 2D hand-painted anime documentary illustration, premium animated film background, "
    "beautiful detailed environment, dramatic natural lighting, rich painterly textures, "
    "layered foreground midground background, atmospheric depth, widescreen composition, "
    "professional visual storytelling, no typography, no words, no subtitles, no watermark"
)
NEGATIVE = (
    "text, letters, captions, subtitles, watermark, logo, UI, frame, border, low quality, "
    "blurry, flat vector icon, clipart, infographic, diagram, collage, repeated subject, "
    "extra limbs, malformed anatomy, distorted face, oversaturated"
)

def probe_duration(path):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True, check=True
    )
    return float(r.stdout.strip())

def load_pipeline():
    if not torch.cuda.is_available():
        raise RuntimeError("AI_SCENE_RENDER_NEEDS_CUDA: NVIDIA CUDA GPU was not detected.")
    print("AI_SCENE_RENDER: loading Stable Diffusion 1.5 on local NVIDIA GPU.")
    pipe = StableDiffusionPipeline.from_pretrained(
        MODEL_ID,
        torch_dtype=torch.float16,
        safety_checker=None,
        requires_safety_checker=False,
    )
    pipe.scheduler = DPMSolverMultistepScheduler.from_config(pipe.scheduler.config)
    pipe.enable_attention_slicing("max")
    pipe.enable_vae_slicing()
    pipe.enable_model_cpu_offload()
    return pipe

def make_prompt(scene, idx, total):
    scene = str(scene).strip()
    if not scene:
        raise ValueError(f"Scene {idx+1} has an empty visual description.")
    return (
        f"{STYLE}. Depict this exact story moment: {scene}. "
        f"Scene {idx+1} of {total}; create a visually distinct composition that advances the narration. "
        "Specific real-world objects and actions, coherent geography, cinematic camera angle."
    )

def main():
    meta_path, out_dir, mode = sys.argv[sys.argv.index("--") + 1:][:3]
    out = Path(out_dir)
    data = json.loads(Path(meta_path).read_text(encoding="utf-8"))
    is_long = mode == "long"
    gen_width, gen_height = (768, 512) if is_long else (512, 896)
    width, height = (1920, 1080) if is_long else (1080, 1920)
    labels = data.get("visual_scenes", []) if not is_long else data.get("scenes", [])
    expected = 8 if is_long else 5
    if not isinstance(labels, list) or len(labels) < expected:
        raise ValueError(f"Expected at least {expected} scene descriptions; got {len(labels) if isinstance(labels, list) else 'invalid'}.")
    labels = [str(x).strip() for x in labels[:expected]]
    audio = out / ("long_narration.mp3" if is_long else "narration.mp3")
    if not audio.exists():
        raise FileNotFoundError(f"Missing narration audio: {audio}")
    total = probe_duration(audio)
    pipe = load_pipeline()
    image_dir = out / "ai_scene_images"
    image_dir.mkdir(parents=True, exist_ok=True)
    images = []
    for i, label in enumerate(labels):
        target = image_dir / f"{mode}_scene_{i+1:02d}.png"
        if target.exists() and os.getenv("REGENERATE_SCENES", "false").lower() != "true":
            print(f"AI_SCENE_CACHE_HIT={target}")
        else:
            print(f"AI_SCENE_GENERATING={i+1}/{expected}: {label[:180]}")
            generator = torch.Generator(device="cuda").manual_seed(3500 + i * 137 + (1 if is_long else 0))
            result = pipe(
                prompt=make_prompt(label, i, expected),
                negative_prompt=NEGATIVE,
                width=gen_width,
                height=gen_height,
                num_inference_steps=22,
                guidance_scale=7.0,
                generator=generator,
            )
            result.images[0].save(target)
            del result
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        images.append(target)
    del pipe
    if torch.cuda.is_available():
        torch.cuda.empty_cache()

    # xfade overlaps adjacent scenes by 0.65s. Add that overlap time
    # across the scene segments so the final visual track still matches audio.
    segment_duration = (total + 0.65 * (expected - 1)) / expected
    durations = [segment_duration] * expected
    clips = []
    for i, image_path in enumerate(images):
        clip = out / f"ai_scene_{i+1:02d}.mp4"
        frames = max(48, round(durations[i] * 24))
        vf = (
            f"scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},"
            f"zoompan=z='min(zoom+0.00018,1.10)':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={frames}:s={width}x{height}:fps=24,"
            "format=yuv420p"
        )
        subprocess.run(
            ["ffmpeg", "-y", "-loop", "1", "-i", str(image_path), "-vf", vf,
             "-frames:v", str(frames), "-r", "24", "-c:v", "libx264",
             "-preset", "veryfast", "-crf", "20", str(clip)],
            check=True
        )
        clips.append(clip)

    # Smooth cross-fades between story beats instead of abrupt slideshow cuts.
    cmd = ["ffmpeg", "-y"]
    for clip in clips:
        cmd += ["-i", str(clip)]
    chain = "[0:v]"
    elapsed = durations[0]
    for i in range(1, expected):
        offset = max(0.0, elapsed - 0.65)
        out_label = f"[v{i}]"
        cmd_filter = f"{chain}[{i}:v]xfade=transition=fade:duration=0.65:offset={offset:.3f}{out_label}"
        if i == 1:
            filters = cmd_filter
        else:
            filters += ";" + cmd_filter
        chain = out_label
        elapsed += durations[i] - 0.65
    visual = out / ("ai_long_visuals.mp4" if is_long else "ai_short_visuals.mp4")
    cmd += ["-filter_complex", filters, "-map", chain, "-an",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-pix_fmt", "yuv420p", str(visual)]
    subprocess.run(cmd, check=True)

    final = out / ("hindi_facts_long.mp4" if is_long else "hindi_fact_short.mp4")
    subprocess.run(
        ["ffmpeg", "-y", "-i", str(visual), "-i", str(audio),
         "-map", "0:v:0", "-map", "1:a:0",
         "-vf", f"scale={width}:{height}:flags=lanczos,fps=24,format=yuv420p",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
         "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart",
         str(final)],
        check=True
    )
    print("AI_SCENE_RENDER_COMPLETE=" + str(final))

if __name__ == "__main__":
    main()
