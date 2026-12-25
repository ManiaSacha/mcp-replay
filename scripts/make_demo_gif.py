"""Regenerate ``docs/demo.gif``, the animated demo shown in the README.

Runs each demo command for real (record a session with the fake test server,
inspect it, replay it, send an unrecorded request) in a temporary directory,
captures the actual output, and renders it as an animated terminal session.
Nothing in the GIF is typed by hand: every output line comes from those runs.

Requires mcp-replay installed in the current environment and Pillow, which is
not a project dependency:

    pip install -e . pillow
    python scripts/make_demo_gif.py

A monospace TrueType font is needed. JetBrains Mono, DejaVu Sans Mono and
Liberation Mono are found automatically on most Linux systems; pass
``--font /path/to/font.ttf`` to use another.
"""

from __future__ import annotations

import argparse
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "docs" / "demo.gif"

SCENES = [
    ("Record a real session through the transparent proxy",
     "python client.py -- mcp-replay record -o session.jsonl -- python server.py"),
    ("See what was recorded",
     "mcp-replay inspect session.jsonl"),
    ("Replay it: same answers, no real server running",
     "python client.py -- mcp-replay replay session.jsonl --strict"),
    ("A request that was never recorded fails clearly",
     "python client.py --add 2 41 -- mcp-replay replay session.jsonl --strict"),
]

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/jetbrains-mono/JetBrainsMono-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
    "/System/Library/Fonts/Menlo.ttc",
    "C:/Windows/Fonts/consola.ttf",
]

# Canvas and typography
COLUMNS, ROWS = 100, 22
FONT_SIZE = 15
LINE_HEIGHT = 22
PAD_X, PAD_Y = 22, 16
TITLE_BAR = 34

# Timing (milliseconds)
TYPE_CHARS_PER_FRAME = 3
TYPE_FRAME_MS = 30
LINE_FRAME_MS = 70
PAUSE_AFTER_COMMAND_MS = 450
SCENE_HOLD_MS = 3800

# Colors
BACKGROUND = (24, 26, 33)
CHROME = (44, 47, 58)
TITLE = (150, 155, 170)
TEXT = (212, 215, 222)
COMMENT = (110, 118, 135)
PROMPT = (120, 200, 120)
COMMAND = (245, 245, 245)
NOTICE = (230, 190, 100)  # mcp-replay's own messages on stderr
ERROR = (235, 110, 110)
DOTS = [(237, 106, 94), (245, 191, 79), (98, 197, 84)]

NO_LIGATURES = ["-liga", "-calt"]  # show `->` and `--` exactly as the programs print them
Line = list[tuple[str, tuple[int, int, int]]]  # colored segments


def run_scenes(workdir: Path) -> list[tuple[str, str, list[str]]]:
    """Run every demo command for real and return (comment, command, output lines)."""
    shutil.copy(ROOT / "tests" / "fake_server.py", workdir / "server.py")
    shutil.copy(ROOT / "scripts" / "demo_client.py", workdir / "client.py")
    # A `python` link to this interpreter, first on PATH, keeps commands (and the command
    # stored in the recording, shown by inspect) free of local paths.
    shim = workdir / ".bin"
    shim.mkdir()
    (shim / "python").symlink_to(sys.executable)
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join([str(shim), str(Path(sys.executable).parent), env["PATH"]])
    if not shutil.which("mcp-replay", path=env["PATH"]):
        sys.exit("mcp-replay is not installed in this environment: run `pip install -e .` first")
    results = []
    for comment, command in SCENES:
        argv = shlex.split(command)
        proc = subprocess.run(argv, cwd=workdir, env=env, text=True, timeout=60,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        results.append((comment, command, proc.stdout.rstrip("\n").splitlines()))
    return results


def colorize(lines: list[str]) -> list[Line]:
    """Color output lines: mcp-replay's own reports amber, client errors red."""
    out: list[Line] = []
    in_report = False
    for line in lines:
        if line.startswith("mcp-replay:"):
            in_report = True
        elif not line.startswith(" "):
            in_report = False
        color = NOTICE if in_report else ERROR if "-> error:" in line else TEXT
        for chunk in textwrap.wrap(line, COLUMNS, subsequent_indent="      ",
                                   drop_whitespace=False, break_on_hyphens=False) or [""]:
            out.append([(chunk, color)])
    return out


class Terminal:
    def __init__(self, font: ImageFont.FreeTypeFont) -> None:
        self.font = font
        self.char_w = font.getlength("M")
        self.width = int(PAD_X * 2 + self.char_w * COLUMNS)
        self.height = TITLE_BAR + PAD_Y * 2 + LINE_HEIGHT * ROWS
        self.frames: list[Image.Image] = []
        self.durations: list[int] = []

    def frame(self, lines: list[Line], ms: int, cursor: bool = False) -> None:
        img = Image.new("RGB", (self.width, self.height), BACKGROUND)
        draw = ImageDraw.Draw(img)
        draw.rectangle([0, 0, self.width, TITLE_BAR], fill=CHROME)
        for i, color in enumerate(DOTS):
            x = 18 + i * 22
            draw.ellipse([x, TITLE_BAR // 2 - 6, x + 12, TITLE_BAR // 2 + 6], fill=color)
        title = "mcp-replay demo"
        draw.text(((self.width - self.font.getlength(title)) / 2, 8), title, TITLE, font=self.font)
        visible = lines[-ROWS:]  # scroll like a real terminal
        y = TITLE_BAR + PAD_Y
        for line in visible:
            x = PAD_X
            for text, color in line:
                draw.text((x, y), text, color, font=self.font, features=NO_LIGATURES)
                x += self.char_w * len(text)
            y += LINE_HEIGHT
        if cursor and visible:
            x = PAD_X + self.char_w * sum(len(t) for t, _ in visible[-1])
            y = TITLE_BAR + PAD_Y + LINE_HEIGHT * (len(visible) - 1)
            draw.rectangle([x, y + 2, x + self.char_w - 1, y + LINE_HEIGHT - 3], fill=TEXT)
        self.frames.append(img.convert("P", palette=Image.Palette.ADAPTIVE, colors=128))
        self.durations.append(ms)

    def scene(self, comment: str, command: str, output: list[Line]) -> None:
        screen: list[Line] = [[(f"# {comment}", COMMENT)]]
        for n in range(0, len(command) + 1, TYPE_CHARS_PER_FRAME):
            typed = [("$ ", PROMPT), (command[:n], COMMAND)]
            self.frame(screen + [typed], TYPE_FRAME_MS, cursor=True)
        screen.append([("$ ", PROMPT), (command, COMMAND)])
        self.frame(screen, PAUSE_AFTER_COMMAND_MS)
        for line in output:
            screen.append(line)
            self.frame(screen, LINE_FRAME_MS)
        screen.append([("$ ", PROMPT)])
        self.frame(screen, SCENE_HOLD_MS, cursor=True)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.frames[0].save(path, save_all=True, append_images=self.frames[1:],
                            duration=self.durations, loop=0, optimize=True, disposal=1)


def find_font(explicit: str | None) -> ImageFont.FreeTypeFont:
    for candidate in [explicit] if explicit else FONT_CANDIDATES:
        if candidate and Path(candidate).exists():
            return ImageFont.truetype(candidate, FONT_SIZE)
    sys.exit("no monospace font found: pass --font /path/to/font.ttf")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--font", help="monospace TrueType font to render with")
    parser.add_argument("-o", "--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    term = Terminal(find_font(args.font))
    with tempfile.TemporaryDirectory(prefix="mcp-replay-demo-") as tmp:
        for comment, command, output in run_scenes(Path(tmp)):
            term.scene(comment, command, colorize(output))
    term.save(args.output)
    total = sum(term.durations) / 1000
    size = args.output.stat().st_size / 1024
    print(f"wrote {args.output} ({len(term.frames)} frames, {total:.1f}s, {size:.0f} KiB)")


if __name__ == "__main__":
    main()
