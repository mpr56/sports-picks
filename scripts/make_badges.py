"""Draw a badge per team and upload them as application emoji.

Each badge is a 128x128 circle in the team's colour (core/teams.py COLORS)
with the abbreviation on it. They're uploaded to the bot's own application,
so they work in DMs without any server. The emoji ids are written to
src/messaging/discord/badges.json, which ships with the Lambda: commit it and
redeploy.

Safe to re-run: an emoji that already exists (same name) is reused. Use
--replace after changing colours to re-upload everything.

Reads DISCORD_BOT_TOKEN and DISCORD_APP_ID from env vars, falling back to SSM.
Needs Pillow (requirements-dev.txt).

    python scripts/make_badges.py --preview build/badges   # just write PNGs
    python scripts/make_badges.py                          # upload + write badges.json
    python scripts/make_badges.py --replace                # re-upload everything
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from core.models import League  # noqa: E402
from core.teams import COLORS  # noqa: E402
from messaging.discord.badges import BADGES_FILE, emoji_name  # noqa: E402

SIZE = 128
SCALE = 4  # draw big, then downsample, for smooth edges
FONT_CANDIDATES = (
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/Library/Fonts/Arial Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)
FONT_SIZE = {1: 64, 2: 60, 3: 48, 4: 37}  # by abbreviation length, at 128px


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in FONT_CANDIDATES:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size=size)


def text_color(hex_color: str) -> str:
    """White on dark colours, near-black on light ones (PIT gold, NO gold)."""
    r, g, b = (int(hex_color[i : i + 2], 16) for i in (1, 3, 5))
    luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return "#111111" if luminance > 160 else "#FFFFFF"


def draw_badge(abbr: str, color: str) -> bytes:
    big = SIZE * SCALE
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((0, 0, big - 1, big - 1), fill=color)
    font = _font(FONT_SIZE.get(len(abbr), 34) * SCALE)
    d.text((big / 2, big / 2), abbr, font=font, fill=text_color(color), anchor="mm")
    out = io.BytesIO()
    img.resize((SIZE, SIZE), Image.LANCZOS).save(out, format="PNG")
    return out.getvalue()


def all_badges() -> list[tuple[League, str, bytes]]:
    return [(lg, abbr, draw_badge(abbr, color)) for lg, teams in COLORS.items() for abbr, color in sorted(teams.items())]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--preview", metavar="DIR", help="only write the PNGs to DIR, don't upload")
    ap.add_argument("--replace", action="store_true", help="delete and re-upload emoji that already exist")
    args = ap.parse_args()

    badges = all_badges()
    if args.preview:
        out = Path(args.preview)
        out.mkdir(parents=True, exist_ok=True)
        for lg, abbr, png in badges:
            (out / f"{emoji_name(lg, abbr)}.png").write_bytes(png)
        print(f"wrote {len(badges)} badges to {out}")
        return

    from core.config import Config, load_secrets
    from messaging.discord.client import DiscordClient, DiscordError

    secrets = load_secrets(Config.from_env())
    client = DiscordClient(secrets.bot_token)
    existing = {e["name"]: e["id"] for e in client.list_app_emojis(secrets.app_id)}

    ids: dict[str, dict[str, str]] = {}
    failed: list[str] = []
    for lg, abbr, png in badges:
        name = emoji_name(lg, abbr)
        try:
            if name in existing and args.replace:
                client.delete_app_emoji(secrets.app_id, existing.pop(name))
            if name not in existing:
                uri = "data:image/png;base64," + base64.b64encode(png).decode()
                existing[name] = client.create_app_emoji(secrets.app_id, name, uri)["id"]
                print(f"uploaded {name}")
            ids.setdefault(str(lg), {})[abbr] = existing[name]
        except DiscordError as exc:
            failed.append(name)
            print(f"failed {name}: {exc}", file=sys.stderr)

    BADGES_FILE.write_text(json.dumps(ids, indent=2, sort_keys=True) + "\n")
    print(f"wrote {sum(len(v) for v in ids.values())} badge ids to {BADGES_FILE}")
    if failed:
        sys.exit(f"missing badges (they'll show as plain text): {', '.join(failed)}")


if __name__ == "__main__":
    main()
