# lyric-line-video

A small, free command-line tool that burns lyrics into a music video **along the bottom of the screen, one line at a time**. The current line is shown, then it changes as the song goes. Lyrics are never stacked over the middle of the shot.

It writes an `.ass` subtitle file and burns it in with [ffmpeg](https://ffmpeg.org/). There are no paid APIs and no Python packages to install — just Python 3 and ffmpeg.

![Demo of one lyric line appearing along the bottom of a color background](demo/lyric-line-video.gif)

<p align="center"><img src="demo/lyric-line-video.png" alt="Still frame: one lyric line at the bottom of the frame" width="640"></p>

## Why I built this

I'm Danny Reese, an independent outlaw country artist who records as DANNYREESE70. I make my own music videos, and I want the words along the bottom of the screen, one line at a time, so people can sing along without the lyrics covering the picture. A lot of tools stack the whole verse in the middle of the frame. I got tired of fighting that, so I built this with help from my Grok Bot assistant, Bo, and I'm putting it out free for anyone who needs the same thing.

## What you need

- [Python 3](https://www.python.org/downloads/) (3.8 or newer)
- [ffmpeg](https://ffmpeg.org/download.html) (this also installs `ffprobe`)

That is all. The script uses only the Python standard library.

On Debian or Ubuntu:

```bash
sudo apt install python3 ffmpeg
```

On macOS with Homebrew:

```bash
brew install python ffmpeg
```

On Windows, install Python from python.org and ffmpeg from [ffmpeg.org](https://ffmpeg.org/download.html), then run the script with `python`.

## Quick start

Clone this repo, then point the script at a video and a lyrics file:

```bash
python3 lyric_line_video.py \
  --video my-song.mp4 \
  --lyrics my-song.lrc \
  --output my-song-lyrics.mp4
```

Or build a lyric video from a still image and an audio file:

```bash
python3 lyric_line_video.py \
  --image cover.jpg \
  --audio my-song.mp3 \
  --lyrics my-song.lrc \
  --output my-song-lyrics.mp4
```

## Lyrics files

### Timed `.lrc` (recommended)

Standard LRC tags, one line per timestamp:

```lrc
[00:00.50]Sunset on a two-lane road
[00:02.50]Coffee in the cup holder
[00:04.50]This old truck still knows the way
```

Each line stays on screen until the next line starts (the last line stays until the end of the song). Metadata tags like `[ar:]` and `[ti:]` are ignored. See [`examples/sunset-two-lane.lrc`](examples/sunset-two-lane.lrc).

### Plain `.txt` fallback

If you do not have timings, use a plain text file with one lyric line per row. Blank lines and lines starting with `#` are skipped. The script spreads the lines evenly across the song.

```bash
python3 lyric_line_video.py \
  --image cover.jpg \
  --audio my-song.mp3 \
  --lyrics my-song.txt \
  --start 8 \
  --end 3:10 \
  --output my-song-lyrics.mp4
```

`--start` and `--end` are optional. They set the window used to spread the lines, so you can leave room for an intro or outro. Times can be seconds (`8` or `8.5`) or `mm:ss` / `mm:ss.xx`. See [`examples/sunset-two-lane.txt`](examples/sunset-two-lane.txt).

## Options

| Option | Default | What it does |
| --- | --- | --- |
| `--video` | | Source music video |
| `--image` + `--audio` | | Still image and audio, instead of a video |
| `--lyrics` | *required* | `.lrc` or `.txt` lyrics file |
| `--output`, `-o` | *required* | Output video path |
| `--resolution` | source size, or `1280x720` for `--image` | Output size, such as `1280x720` or `1920x1080` |
| `--font` | `DejaVu Sans` | Font family (use `Arial` on many Windows setups) |
| `--font-size` | `42` | Font size in output pixels |
| `--color` | `#FFFFFF` | Lyric color (`#RRGGBB` or a name like `yellow`) |
| `--outline-color` | `#000000` | Outline color |
| `--outline` | `3` | Outline width, or box padding when `--box` is set |
| `--box` | off | Draw a solid box behind the current line |
| `--box-color` | `#80000000` | Box color (`#AARRGGBB` or `#RRGGBB`) |
| `--margin` | `40` | Bottom and side margin, in output pixels |
| `--start`, `--end` | full song | Window for spreading plain `.txt` lines |
| `--ass-only` | off | Write the `.ass` file and skip ffmpeg |
| `--keep-ass` | off | Keep the generated `.ass` file (optional path) |
| `--dry-run` | off | Print the ffmpeg command and exit |

## More examples

Yellow text, thicker outline, 1080p:

```bash
python3 lyric_line_video.py \
  --video my-song.mp4 \
  --lyrics my-song.lrc \
  --resolution 1920x1080 \
  --font-size 56 \
  --color yellow \
  --outline 4 \
  --margin 60 \
  --output my-song-lyrics.mp4
```

White text on a dark box:

```bash
python3 lyric_line_video.py \
  --image cover.jpg \
  --audio my-song.mp3 \
  --lyrics my-song.lrc \
  --box \
  --box-color "#CC000000" \
  --color white \
  --output my-song-lyrics.mp4
```

## How it works

1. The script reads your `.lrc` or `.txt` file and the length of the song (via `ffprobe`).
2. It writes an Advanced SubStation Alpha (`.ass`) subtitle file, aligned to the bottom center of the frame (`Alignment=2`), with one dialogue event per lyric line.
3. It calls `ffmpeg` to scale/pad the picture to the output size and burn those subtitles into the video.

You can inspect or edit the subtitle file yourself with `--keep-ass` or `--ass-only`.

## License

[MIT](LICENSE) © 2026 Danny Reese
