import os
import sys
import time
from pathlib import Path

import pytest

PROJECT_DIR = Path(__file__).resolve().parent.parent
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

import UOVidCompiler
import intro_creator
from process_utils import run_hidden


def _make_synthetic_clip(ffmpeg_bin: str, path: Path, duration: float = 4.0, color_freq: int = 440) -> None:
    cmd = [
        ffmpeg_bin,
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size=1920x1080:rate=30:duration={duration}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency={color_freq}:sample_rate=44100:duration={duration}",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        str(path),
    ]
    proc = run_hidden(cmd, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, f"Failed to generate synthetic clip: {proc.stderr}"


def test_resolve_ffmpeg_tools_path_fallback(tmp_path, monkeypatch):
    # Ensure local SCRIPT_DIR/ffmpeg does not have binaries (only README.md in repo)
    ff, fp = UOVidCompiler.resolve_ffmpeg_tools()
    assert ff and os.path.isfile(ff), f"Expected ffmpeg via PATH fallback, got {ff!r}"
    assert fp and os.path.isfile(fp), f"Expected ffprobe via PATH fallback, got {fp!r}"

    # Verify _MEIPASS/ffmpeg takes precedence when frozen
    fake_meipass = tmp_path / "meipass"
    fake_ff_dir = fake_meipass / "ffmpeg"
    fake_ff_dir.mkdir(parents=True)
    exe_ext = ".exe" if os.name == "nt" else ""
    fake_ff = fake_ff_dir / f"ffmpeg{exe_ext}"
    fake_fp = fake_ff_dir / f"ffprobe{exe_ext}"
    fake_ff.write_bytes(b"stub")
    fake_fp.write_bytes(b"stub")
    monkeypatch.setattr(sys, "_MEIPASS", str(fake_meipass), raising=False)
    resolved_ff, resolved_fp = UOVidCompiler.resolve_ffmpeg_tools()
    assert Path(resolved_ff) == fake_ff
    assert Path(resolved_fp) == fake_fp


def test_setup_check_passes_with_path_ffmpeg(tmp_path, monkeypatch):
    ff, fp = UOVidCompiler.resolve_ffmpeg_tools()
    assert ff and fp

    in_dir = tmp_path / "input"
    out_dir = tmp_path / "output"
    in_dir.mkdir()
    clip = in_dir / "clip1.mp4"
    _make_synthetic_clip(ff, clip, duration=1.0)

    orig_config = dict(UOVidCompiler.CONFIG)
    try:
        UOVidCompiler.CONFIG["video_folder"] = str(in_dir)
        UOVidCompiler.CONFIG["output_folder"] = str(out_dir)
        UOVidCompiler.CONFIG["clip_timeframe"] = "all"
        UOVidCompiler.CONFIG["custom_order_file"] = ""
        UOVidCompiler.CONFIG["use_intro"] = False
        assert UOVidCompiler.setup_check() is True
    finally:
        UOVidCompiler.CONFIG.clear()
        UOVidCompiler.CONFIG.update(orig_config)


def test_detect_nvenc_support_and_video_encode_args(monkeypatch):
    UOVidCompiler._NVENC_SUPPORT_CACHE.clear()
    has_nvenc = UOVidCompiler.detect_nvenc_support(force_refresh=True)
    assert isinstance(has_nvenc, bool)

    # CPU forced fallback
    cpu_args = UOVidCompiler.video_encode_args(prefer_gpu=False, crf=23)
    assert cpu_args == ["-c:v", "libx264", "-preset", "fast", "-crf", "23"]

    # Simulated CPU-only machine
    monkeypatch.setattr(UOVidCompiler, "detect_nvenc_support", lambda **kwargs: False)
    fallback_args = UOVidCompiler.video_encode_args(prefer_gpu=True, crf=23)
    assert fallback_args == ["-c:v", "libx264", "-preset", "fast", "-crf", "23"]

    # Simulated GPU-capable machine
    monkeypatch.setattr(UOVidCompiler, "detect_nvenc_support", lambda **kwargs: True)
    gpu_args = UOVidCompiler.video_encode_args(prefer_gpu=True, crf=23)
    assert gpu_args == [
        "-c:v",
        "h264_nvenc",
        "-preset",
        "p5",
        "-tune",
        "hq",
        "-rc",
        "vbr",
        "-cq",
        "23",
        "-b:v",
        "0",
    ]


def test_intro_creator_nvenc_and_cpu_args():
    ff, _ = UOVidCompiler.resolve_ffmpeg_tools()
    cpu_args = intro_creator._intro_video_encode_args(ff, prefer_gpu=False, crf=20)
    assert cpu_args == ["-c:v", "libx264", "-preset", "fast", "-crf", "20"]
    gpu_args = intro_creator._intro_video_encode_args(ff, prefer_gpu=True, crf=20)
    if UOVidCompiler.detect_nvenc_support(ffmpeg_path=ff):
        assert gpu_args[0:2] == ["-c:v", "h264_nvenc"]
        assert "-cq" in gpu_args and "20" in gpu_args
    else:
        assert gpu_args[0:2] == ["-c:v", "libx264"]


def test_single_pass_nvenc_two_clip_smart_compile_and_benchmark(tmp_path):
    ff, fp = UOVidCompiler.resolve_ffmpeg_tools()
    assert ff and fp

    clip1 = tmp_path / "clip1.mp4"
    clip2 = tmp_path / "clip2.mp4"
    _make_synthetic_clip(ff, clip1, duration=4.0, color_freq=440)
    _make_synthetic_clip(ff, clip2, duration=4.0, color_freq=660)

    orig_config = dict(UOVidCompiler.CONFIG)
    try:
        UOVidCompiler.CONFIG["output_resolution"] = "1920x1080"
        UOVidCompiler.CONFIG["output_fps"] = 30
        UOVidCompiler.CONFIG["audio_bitrate"] = "192k"
        UOVidCompiler.CONFIG["prefer_gpu"] = True

        # --- NEW: Single-pass NVENC extract + stream-copy concat ---
        ext1 = tmp_path / "nvenc_ext1.mp4"
        ext2 = tmp_path / "nvenc_ext2.mp4"
        out_nvenc = tmp_path / "compiled_nvenc.mp4"

        t0 = time.perf_counter()
        assert UOVidCompiler.extract_smart_clip(str(clip1), str(ext1), 1.0, 2.5) is True
        assert UOVidCompiler.extract_smart_clip(str(clip2), str(ext2), 1.0, 2.5) is True
        assert UOVidCompiler.concatenate_videos([str(ext1), str(ext2)], str(out_nvenc)) is True
        nvenc_elapsed = time.perf_counter() - t0

        assert out_nvenc.is_file() and out_nvenc.stat().st_size > 10_000
        sig = UOVidCompiler._probe_stream_signature(str(out_nvenc))
        assert sig is not None
        assert sig["v_codec"] == "h264"
        assert sig["width"] == 1920 and sig["height"] == 1080
        assert sig["pix_fmt"] == "yuv420p"
        assert sig["a_codec"] == "aac"
        assert 4.5 <= sig["duration"] <= 5.6

        # --- BEFORE baseline: Old double-pass CPU libx264 (extract -> normalize -> concat) ---
        cpu_ext1 = tmp_path / "cpu_ext1.mp4"
        cpu_ext2 = tmp_path / "cpu_ext2.mp4"
        cpu_norm1 = tmp_path / "cpu_norm1.mp4"
        cpu_norm2 = tmp_path / "cpu_norm2.mp4"
        cpu_list = tmp_path / "cpu_concat.txt"
        out_cpu = tmp_path / "compiled_cpu_double.mp4"

        t1 = time.perf_counter()
        for src, dst in ((clip1, cpu_ext1), (clip2, cpu_ext2)):
            ok, _, err = UOVidCompiler.run_ffmpeg_command(
                [
                    ff, "-y", "-ss", "1.0", "-i", str(src), "-t", "2.5",
                    "-c:v", "libx264", "-preset", "fast", "-crf", "23",
                    "-c:a", "aac", "-b:a", "192k", str(dst),
                ],
                timeout=120,
            )
            assert ok, err
        for src, dst in ((cpu_ext1, cpu_norm1), (cpu_ext2, cpu_norm2)):
            ok, _, err = UOVidCompiler.run_ffmpeg_command(
                [
                    ff, "-y", "-i", str(src),
                    "-vf", "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,fps=30",
                    "-af", "aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo",
                    "-c:v", "libx264", "-preset", "fast", "-b:v", "5000k",
                    "-c:a", "aac", "-b:a", "192k", str(dst),
                ],
                timeout=120,
            )
            assert ok, err
        cpu_list.write_text(f"file '{cpu_norm1}'\nfile '{cpu_norm2}'\n", encoding="utf-8")
        ok, _, err = UOVidCompiler.run_ffmpeg_command(
            [ff, "-y", "-f", "concat", "-safe", "0", "-i", str(cpu_list), "-c", "copy", str(out_cpu)],
            timeout=120,
        )
        assert ok, err
        cpu_double_elapsed = time.perf_counter() - t1

        speedup = cpu_double_elapsed / max(nvenc_elapsed, 0.001)
        print(
            f"\n[BENCHMARK] 2x 1080p clips (5.0s output): "
            f"BEFORE CPU double-pass={cpu_double_elapsed:.2f}s | "
            f"AFTER NVENC single-pass={nvenc_elapsed:.2f}s | "
            f"Speedup={speedup:.2f}x"
        )
        assert out_cpu.is_file() and out_cpu.stat().st_size > 10_000
    finally:
        UOVidCompiler.CONFIG.clear()
        UOVidCompiler.CONFIG.update(orig_config)
