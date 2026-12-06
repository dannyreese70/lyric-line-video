#!/usr/bin/env python3
# Copyright (c) 2026 Danny Reese
# SPDX-License-Identifier: MIT
"""Burn lyrics along the bottom of a music video, one line at a time.

Takes a video, or a still image plus an audio file, plus a lyrics file
(.lrc with [mm:ss.xx] tags, or a plain .txt that is spread evenly across
the song) and writes a new video with the current lyric line drawn at
the bottom of the frame. Never stacks lines over the middle of the shot.

Generates an Advanced SubStation Alpha (.ass) subtitle file and burns
it in with ffmpeg. Uses only the Python 3 standard library plus ffmpeg.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

VERSION = "1.0.0"

LRC_LINE_RE = re.compile(
    r"\[(\d{1,3}):(\d{1,2}(?:\.\d{1,3})?)\]"
)
LRC_META_RE = re.compile(
    r"^\[(ar|ti|al|au|by|length|offset|re|ve|id):",
    re.IGNORECASE,
)
# Word-level Enhanced LRC timestamps like <00:12.50>
ENHANCED_TAG_RE = re.compile(r"<\d{1,3}:\d{1,2}(?:\.\d{1,3})?>")

NAMED_COLORS = {
    "white": "FFFFFF",
    "black": "000000",
    "yellow": "FFFF00",
    "red": "FF0000",
    "green": "00FF00",
    "blue": "0000FF",
    "cyan": "00FFFF",
    "magenta": "FF00FF",
    "orange": "FFA500",
}


def die(message: str, code: int = 2) -> None:
    print(f"error: {message}", file=sys.stderr)
    raise SystemExit(code)


def parse_color(value: str, alpha: str = "00") -> str:
    """Return an ASS color (&HAABBGGRR) from #RRGGBB, RRGGBB, or a name."""
    raw = value.strip().lower()
    if raw in NAMED_COLORS:
        raw = NAMED_COLORS[raw]
    if raw.startswith("#"):
        raw = raw[1:]
    if raw.startswith("0x"):
        raw = raw[2:]
    raw = raw.lower()
    if len(raw) == 8:
        # AARRGGBB or already ASS? Treat as AARRGGBB (CSS-like).
        aa, rr, gg, bb = raw[0:2], raw[2:4], raw[4:6], raw[6:8]
        return f"&H{aa}{bb}{gg}{rr}".upper()
    if len(raw) != 6 or any(c not in "0123456789abcdef" for c in raw):
        die(f"invalid color {value!r}; use #RRGGBB or a name like white")
    rr, gg, bb = raw[0:2], raw[2:4], raw[4:6]
    return f"&H{alpha}{bb}{gg}{rr}".upper()


def parse_resolution(value: str) -> tuple[int, int]:
    m = re.fullmatch(r"(\d+)\s*[xX]\s*(\d+)", value.strip())
    if not m:
        die(f"invalid resolution {value!r}; use WIDTHxHEIGHT, e.g. 1280x720")
    width, height = int(m.group(1)), int(m.group(2))
    if width < 16 or height < 16:
        die("resolution is too small")
    # yuv420p needs even dimensions
    if width % 2 or height % 2:
        die("resolution width and height must be even numbers")
    return width, height


def parse_time_seconds(value: str) -> float:
    """Accept seconds, or mm:ss / hh:mm:ss / mm:ss.xx."""
    text = value.strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        return float(text)
    parts = text.split(":")
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        die(f"invalid time {value!r}; use seconds or mm:ss[.xx]")
    if len(nums) == 2:
        return nums[0] * 60 + nums[1]
    if len(nums) == 3:
        return nums[0] * 3600 + nums[1] * 60 + nums[2]
    die(f"invalid time {value!r}; use seconds or mm:ss[.xx]")
    return 0.0


def format_ass_time(seconds: float) -> str:
    if seconds < 0:
        seconds = 0.0
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = seconds - hours * 3600 - minutes * 60
    # ASS centiseconds (two decimal places)
    return f"{hours}:{minutes:02d}:{secs:05.2f}"


def escape_ass_text(text: str) -> str:
    # ASS override blocks use {}, and \ is the tag prefix.
    return (
        text.replace("\\", r"\\")
        .replace("{", r"\{")
        .replace("}", r"\}")
        .replace("\n", r"\N")
        .replace("\r", "")
    )


def escape_filter_path(path: Path) -> str:
    """Escape a path for use in an ffmpeg filtergraph (ass=...)."""
    text = path.resolve().as_posix()
    text = text.replace("\\", "\\\\").replace(":", r"\:").replace("'", r"\'")
    return text


def read_lyrics_file(path: Path) -> tuple[str, str]:
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        die(f"cannot read lyrics file {path}: {exc}")
    return raw, path.suffix.lower()


def parse_lrc(raw: str) -> list[tuple[float, str]]:
    cues: list[tuple[float, str]] = []
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or LRC_META_RE.match(stripped):
            continue
        stamps = list(LRC_LINE_RE.finditer(stripped))
        if not stamps:
            continue
        text = LRC_LINE_RE.sub("", stripped)
        text = ENHANCED_TAG_RE.sub("", text).strip()
        if not text:
            continue
        for match in stamps:
            minutes = int(match.group(1))
            seconds = float(match.group(2))
            cues.append((minutes * 60 + seconds, text))
    cues.sort(key=lambda item: item[0])
    return cues


def parse_txt(raw: str) -> list[str]:
    lines: list[str] = []
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        lines.append(stripped)
    return lines


def cues_from_txt(
    lines: list[str], duration: float, start: float | None, end: float | None
) -> list[tuple[float, str]]:
    if duration <= 0:
        die("media duration must be greater than zero")
    window_start = 0.0 if start is None else start
    window_end = duration if end is None else end
    if window_start < 0:
        die("--start cannot be negative")
    if window_end <= window_start:
        die("--end must be greater than --start")
    if window_end > duration + 0.05:
        print(
            f"warning: --end {window_end:.2f}s is past the media duration "
            f"({duration:.2f}s); clamping",
            file=sys.stderr,
        )
        window_end = duration
    if window_start >= duration:
        die("--start is at or past the end of the media")
    span = window_end - window_start
    count = len(lines)
    return [
        (window_start + span * index / count, line)
        for index, line in enumerate(lines)
    ], window_end


def attach_end_times(
    cues: list[tuple[float, str]], duration: float
) -> list[tuple[float, float, str]]:
    events: list[tuple[float, float, str]] = []
    for index, (start, text) in enumerate(cues):
        if index + 1 < len(cues):
            stop = cues[index + 1][0]
        else:
            stop = duration if duration > start else start + 2.0
        if stop <= start:
            stop = start + 0.05
        events.append((start, stop, text))
    return events


def probe_duration(ffprobe: str, media: Path) -> float:
    try:
        result = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(media),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        die("ffprobe not found; install ffmpeg and make sure it is on your PATH")
    except subprocess.CalledProcessError as exc:
        err = (exc.stderr or exc.stdout or "").strip()
        die(f"could not read duration of {media}: {err or exc}")
    text = result.stdout.strip()
    try:
        duration = float(text)
    except ValueError:
        die(f"ffprobe did not return a duration for {media}: {text!r}")
    if duration <= 0:
        die(f"media duration is zero for {media}")
    return duration


def probe_size(ffprobe: str, media: Path) -> tuple[int, int] | None:
    try:
        result = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height",
                "-of",
                "csv=s=x:p=0",
                str(media),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
    except (FileNotFoundError, subprocess.CalledProcessError):
        return None
    text = result.stdout.strip().splitlines()
    if not text:
        return None
    try:
        width_s, height_s = text[0].split("x")
        width, height = int(width_s), int(height_s)
    except (ValueError, IndexError):
        return None
    if width <= 0 or height <= 0:
        return None
    # Even dimensions for yuv420p
    return width - width % 2, height - height % 2


def write_ass(
    path: Path,
    events: list[tuple[float, float, str]],
    width: int,
    height: int,
    font: str,
    font_size: int,
    primary: str,
    outline_color: str,
    back_color: str,
    outline: float,
    use_box: bool,
    margin: int,
) -> None:
    border_style = 3 if use_box else 1
    # PlayRes matches the output frame so --font-size is in output pixels.
    header = f"""[Script Info]
Title: lyric-line-video
ScriptType: v4.00+
WrapStyle: 0
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709
PlayResX: {width}
PlayResY: {height}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font},{font_size},{primary},&H000000FF,{outline_color},{back_color},0,0,0,0,100,100,0,0,{border_style},{outline:.1f},0,2,{margin},{margin},{margin},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]
    for start, stop, text in events:
        lines.append(
            "Dialogue: 0,{start},{end},Default,,0,0,0,,{text}\n".format(
                start=format_ass_time(start),
                end=format_ass_time(stop),
                text=escape_ass_text(text),
            )
        )
    path.write_text("".join(lines), encoding="utf-8")


def build_video_filter(width: int, height: int, ass_path: Path) -> str:
    ass = escape_filter_path(ass_path)
    # Fit inside the frame, then letterbox so lyrics sit on a consistent bottom.
    scale = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,ass='{ass}'"
    )
    return scale


def run_ffmpeg(cmd: list[str], dry_run: bool) -> None:
    print(" ".join(shlex_join(cmd)))
    if dry_run:
        return
    try:
        result = subprocess.run(cmd, check=False)
    except FileNotFoundError:
        die("ffmpeg not found; install ffmpeg and make sure it is on your PATH")
    if result.returncode != 0:
        die(f"ffmpeg failed with exit code {result.returncode}", code=result.returncode)


def shlex_join(cmd: list[str]) -> str:
    # Keep this 3.7-friendly in spirit, but we are on 3.8+.
    try:
        import shlex

        return shlex.join(cmd)
    except AttributeError:
        return " ".join(cmd)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="lyric_line_video.py",
        description=(
            "Burn lyrics along the bottom of a music video, one line at a time. "
            "Uses ffmpeg and a generated .ass subtitle file."
        ),
    )
    p.add_argument("--video", type=Path, help="Source music video")
    p.add_argument("--image", type=Path, help="Still image (use with --audio)")
    p.add_argument("--audio", type=Path, help="Audio file (use with --image)")
    p.add_argument(
        "--lyrics",
        type=Path,
        required=True,
        help="Lyrics file: .lrc with [mm:ss.xx] tags, or plain .txt",
    )
    p.add_argument("--output", "-o", type=Path, required=True, help="Output video path")
    p.add_argument(
        "--resolution",
        default=None,
        help="Output size WIDTHxHEIGHT (default: source video size, or 1280x720 for --image)",
    )
    p.add_argument("--font", default="DejaVu Sans", help="Font family (default: DejaVu Sans)")
    p.add_argument("--font-size", type=int, default=42, help="Font size in output pixels (default: 42)")
    p.add_argument("--color", default="#FFFFFF", help="Lyric color as #RRGGBB or a name (default: white)")
    p.add_argument(
        "--outline-color",
        default="#000000",
        help="Outline color as #RRGGBB or a name (default: black)",
    )
    p.add_argument("--outline", type=float, default=3.0, help="Outline width, or box padding when --box is set (default: 3)")
    p.add_argument(
        "--box",
        action="store_true",
        help="Draw a solid box behind the current line instead of a text outline",
    )
    p.add_argument(
        "--box-color",
        default="#80000000",
        help="Box color as #AARRGGBB or #RRGGBB (default: semi-transparent black)",
    )
    p.add_argument(
        "--margin",
        type=int,
        default=40,
        help="Bottom and side margin in output pixels (default: 40)",
    )
    p.add_argument(
        "--start",
        default=None,
        help="For .txt lyrics, start spreading lines at this time (seconds or mm:ss)",
    )
    p.add_argument(
        "--end",
        default=None,
        help="For .txt lyrics, stop spreading lines at this time (seconds or mm:ss)",
    )
    p.add_argument(
        "--ass-only",
        action="store_true",
        help="Write the .ass file next to --output (or to --keep-ass) and exit",
    )
    p.add_argument(
        "--keep-ass",
        nargs="?",
        const=True,
        default=False,
        help="Keep the generated .ass file (optionally pass a path)",
    )
    p.add_argument("--ffmpeg", default="ffmpeg", help="ffmpeg binary (default: ffmpeg)")
    p.add_argument("--ffprobe", default="ffprobe", help="ffprobe binary (default: ffprobe)")
    p.add_argument("--dry-run", action="store_true", help="Print the ffmpeg command and exit")
    p.add_argument("--version", action="version", version=f"lyric-line-video {VERSION}")
    return p


def resolve_inputs(args: argparse.Namespace) -> tuple[Path | None, Path | None, Path | None]:
    video = args.video
    image = args.image
    audio = args.audio
    if video and (image or audio):
        die("use either --video, or --image together with --audio, not both")
    if image or audio:
        if not image or not audio:
            die("--image and --audio must be used together")
    elif not video:
        die("provide --video, or --image and --audio")
    for label, path in (("video", video), ("image", image), ("audio", audio), ("lyrics", args.lyrics)):
        if path is not None and not path.is_file():
            die(f"{label} file not found: {path}")
    return video, image, audio


def keep_ass_path(args: argparse.Namespace) -> Path | None:
    if args.ass_only:
        if args.keep_ass and args.keep_ass is not True:
            return Path(args.keep_ass)
        return args.output.with_suffix(".ass")
    if not args.keep_ass:
        return None
    if args.keep_ass is True:
        return args.output.with_suffix(".ass")
    return Path(args.keep_ass)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.font_size <= 0:
        die("--font-size must be a positive integer")
    if args.margin < 0:
        die("--margin cannot be negative")
    if args.outline < 0:
        die("--outline cannot be negative")

    video, image, audio = resolve_inputs(args)
    ffmpeg = args.ffmpeg
    ffprobe = args.ffprobe
    if not args.ass_only and shutil.which(ffmpeg) is None and ffmpeg == "ffmpeg":
        die("ffmpeg not found; install ffmpeg and make sure it is on your PATH")
    if shutil.which(ffprobe) is None and ffprobe == "ffprobe":
        # Some builds only ship ffmpeg; still try the named binary.
        pass

    media_for_duration = audio if audio is not None else video
    assert media_for_duration is not None
    duration = probe_duration(ffprobe, media_for_duration)

    if args.resolution:
        width, height = parse_resolution(args.resolution)
    elif video is not None:
        size = probe_size(ffprobe, video)
        if size is None:
            die("could not read the video size; pass --resolution WIDTHxHEIGHT")
        width, height = size
    else:
        width, height = 1280, 720

    raw, suffix = read_lyrics_file(args.lyrics)
    start = parse_time_seconds(args.start) if args.start is not None else None
    end = parse_time_seconds(args.end) if args.end is not None else None

    # .lrc if the name says so, or if timed tags are present; otherwise .txt.
    looks_lrc = suffix == ".lrc" or bool(LRC_LINE_RE.search(raw))
    last_end = duration
    if suffix == ".lrc" or (looks_lrc and suffix != ".txt"):
        timed = parse_lrc(raw)
        if not timed:
            die(f"no timed lines found in {args.lyrics}; expected [mm:ss.xx] tags")
        if start is not None or end is not None:
            print(
                "warning: --start/--end apply to evenly spread .txt lyrics; "
                "ignoring them for this timed .lrc file",
                file=sys.stderr,
            )
    else:
        lines = parse_txt(raw)
        if not lines:
            die(f"no lyric lines found in {args.lyrics}")
        timed, last_end = cues_from_txt(lines, duration, start, end)

    events = attach_end_times(timed, last_end)
    primary = parse_color(args.color)
    outline_color = parse_color(args.outline_color)
    back_color = parse_color(args.box_color)

    ass_dest = keep_ass_path(args)
    tmp_dir_obj: tempfile.TemporaryDirectory[str] | None = None
    if ass_dest is not None:
        ass_path = ass_dest
        ass_path.parent.mkdir(parents=True, exist_ok=True)
    else:
        tmp_dir_obj = tempfile.TemporaryDirectory(prefix="lyric-line-video-")
        ass_path = Path(tmp_dir_obj.name) / "lyrics.ass"

    try:
        write_ass(
            ass_path,
            events,
            width,
            height,
            args.font,
            args.font_size,
            primary,
            outline_color,
            back_color,
            args.outline,
            args.box,
            args.margin,
        )
        print(f"wrote {len(events)} line(s) to {ass_path}")
        if args.ass_only:
            return 0

        args.output.parent.mkdir(parents=True, exist_ok=True)
        vf = build_video_filter(width, height, ass_path)
        if video is not None:
            cmd = [
                ffmpeg,
                "-y",
                "-i",
                str(video),
                "-vf",
                vf,
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "copy",
                "-movflags",
                "+faststart",
                str(args.output),
            ]
            if args.dry_run:
                print(shlex_join(cmd))
                return 0
            try:
                print(shlex_join(cmd))
                result = subprocess.run(cmd, check=False)
            except FileNotFoundError:
                die("ffmpeg not found; install ffmpeg and make sure it is on your PATH")
            if result.returncode != 0:
                print("audio copy failed; retrying with AAC audio...", file=sys.stderr)
                cmd[cmd.index("-c:a") + 1] = "aac"
                aac_idx = cmd.index("-c:a") + 2
                cmd[aac_idx:aac_idx] = ["-b:a", "192k"]
                run_ffmpeg(cmd, dry_run=False)
        else:
            assert image is not None and audio is not None
            cmd = [
                ffmpeg,
                "-y",
                "-loop",
                "1",
                "-framerate",
                "30",
                "-i",
                str(image),
                "-i",
                str(audio),
                "-vf",
                vf,
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-shortest",
                "-movflags",
                "+faststart",
                str(args.output),
            ]
            run_ffmpeg(cmd, args.dry_run)
        if not args.dry_run:
            print(f"wrote {args.output}")
        return 0
    finally:
        if tmp_dir_obj is not None:
            tmp_dir_obj.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
