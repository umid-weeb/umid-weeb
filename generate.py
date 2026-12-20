#!/usr/bin/env python3
"""Generate the neofetch-style GitHub profile (SVG x2 + README.md).

Needs: Python 3, Pillow. Optional env: GITHUB_TOKEN / GH_TOKEN (for GraphQL).
Deterministic: no timestamps; output only changes when stats or inputs change.
"""
import io
import json
import os
import sys
import urllib.request
from pathlib import Path
from xml.sax.saxutils import escape

from PIL import Image, ImageDraw, ImageFilter, ImageOps

USER = "umid-weeb"
ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "assets"
AVATAR_URL = f"https://github.com/{USER}.png?size=460"
STATS_FILE = ROOT / "stats.json"
DEFAULT_STATS = {"repos": 0, "followers": 0, "contributions": 0}

# ---------- layout ----------
COLS, ROWS = 50, 26
CROP = (65, 0, 415, 400)  # (l, t, r, b) on the 460px avatar: head and neck
FONT_SIZE = 13
CW = 7.8            # advance per character (px)
LH = 17             # line height (px)
PAD = 28
GAP = 30
WRAP = 58           # wrap long info values at this many chars
FONT_STACK = "ui-monospace, SFMono-Regular, Menlo, Consolas, 'Liberation Mono', monospace"
MASK_BLUR = 18      # softness of the oval that fades the background out
RAMP = " .:-=+*#%@"

THEMES = {
    "dark": {
        "bg": "#0d1117", "text": "#e6edf3", "muted": "#7d8590",
        "accent": "#2dd4bf", "tiers": ("#5eead4", "#2aa89a", "#1b6b63"),
        "flip": False,
    },
    "light": {
        "bg": "#ffffff", "text": "#1f2328", "muted": "#656d76",
        "accent": "#0f766e", "tiers": ("#115e59", "#2a9d8f", "#8fd1c8"),
        "flip": True,
    },
}


# ---------- network ----------
def http_get(url, headers=None, data=None):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    req.add_header("User-Agent", f"{USER}-profile-generator")
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def load_avatar():
    cache = ASSETS / "avatar.png"
    try:
        raw = http_get(AVATAR_URL)
        img = Image.open(io.BytesIO(raw))
        img.load()
        ASSETS.mkdir(exist_ok=True)
        cache.write_bytes(raw)
        return img
    except Exception as exc:  # noqa: BLE001
        print(f"avatar download failed ({exc}); using cache", file=sys.stderr)
        return Image.open(cache)


def fetch_stats():
    prev = dict(DEFAULT_STATS)
    if STATS_FILE.exists():
        try:
            prev.update(json.loads(STATS_FILE.read_text()))
        except (ValueError, OSError):
            pass
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    stats = dict(prev)
    try:
        u = json.loads(http_get(f"https://api.github.com/users/{USER}", headers))
        stats["repos"] = int(u["public_repos"])
        stats["followers"] = int(u["followers"])
    except Exception as exc:  # noqa: BLE001
        print(f"REST stats failed ({exc}); keeping previous", file=sys.stderr)
    if token:
        query = ('query($l:String!){user(login:$l){contributionsCollection{'
                 'contributionCalendar{totalContributions}}}}')
        try:
            body = json.dumps({"query": query, "variables": {"l": USER}}).encode()
            res = json.loads(http_get("https://api.github.com/graphql",
                                      {**headers, "Content-Type": "application/json"}, body))
            stats["contributions"] = int(
                res["data"]["user"]["contributionsCollection"]
                ["contributionCalendar"]["totalContributions"])
        except Exception as exc:  # noqa: BLE001
            print(f"GraphQL stats failed ({exc}); keeping previous", file=sys.stderr)
    else:
        print("no GITHUB_TOKEN/GH_TOKEN; keeping previous contributions", file=sys.stderr)
    if stats != prev or not STATS_FILE.exists():
        STATS_FILE.write_text(json.dumps(stats, indent=2) + "\n")
    return stats


# ---------- ascii art ----------
def make_gray(img, background):
    """Grayscale portrait, faded to `background` (0 or 255) outside a head-shaped oval.

    Fading to the page colour keeps the busy ceiling and wall out of the art in
    both themes: black under the dark theme, white under the light one.
    """
    g = ImageOps.grayscale(img.convert("RGB")).crop(CROP)
    g = ImageOps.autocontrast(g, cutoff=2).filter(ImageFilter.UnsharpMask(2, 160, 2))
    w, h = g.size
    mask = Image.new("L", g.size, 0)
    ImageDraw.Draw(mask).ellipse((w * 0.08, -h * 0.02, w * 0.92, h * 0.98), fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(MASK_BLUR))
    g = Image.composite(g, Image.new("L", g.size, background), mask)
    return g.resize((COLS, ROWS), Image.LANCZOS)


def art_cells(gray, flip):
    """Return rows of (char, tier) with tier 0 = densest/strongest."""
    rows = []
    for y in range(ROWS):
        row = []
        for x in range(COLS):
            v = gray.getpixel((x, y))
            if flip:
                v = 255 - v
            idx = min(int(v / 256 * len(RAMP)), len(RAMP) - 1)
            ch = RAMP[idx]
            tier = 0 if idx >= 7 else 1 if idx >= 4 else 2
            row.append((ch, tier))
        rows.append(row)
    return rows


# ---------- info block ----------
def wrap_value(key, value):
    first_w = WRAP - len(key) - 2
    words, lines, cur = value.split(" "), [], ""
    for w in words:
        limit = first_w if not lines else WRAP - 2
        if cur and len(cur) + 1 + len(w) > limit:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    lines.append(cur)
    return lines


def info_lines(stats):
    """List of segments-lists: [(text, role)] where role in key/val/title/rule/plain."""
    kv = [
        ("OS", "macOS, Linux"),
        ("Location", "Tashkent, Uzbekistan"),
        ("Kernel", "Backend & AI Engineer \u00b7 DevOps"),
        None,
        ("Languages.Backend", "Python, FastAPI"),
        ("Languages.Core", "C++, Algorithms"),
        ("Databases", "PostgreSQL, Redis"),
        ("DevOps", "Linux, systemd, GitHub Actions CI, AWS EC2, Cloudflare"),
        ("AI/ML", "faster-whisper, CosyVoice2, LLMs (gpt-oss-20b), RAG, Silero VAD, CUDA"),
        None,
        ("Now", "DOWO \u2014 fine-tuning the Uzbek TTS model, data prep & labeling"),
        ("Projects.DOWO", "Uzbek voice AI call-center (team), in progress"),
        ("Projects.OsonSlayd", "AI presentations, multi-LLM + RAG"),
        ("Projects.V2V", "AI video dubbing (STT \u2192 MT \u2192 TTS), next on DOWO's TTS"),
        ("Projects.SlaydTop", "Telegram bot, 75K users (freelance)"),
        ("Mentor", "PDP Academy \u2014 C++ & algorithms, 35 students, 27 won grants"),
        ("Study", "PDP University \u2014 Software Engineering (AI/ML), 100% grant"),
        None,
        ("Contact.Telegram", "@pymuhandis"),
        ("Contact.Website", "ibroximjon.uz"),
        ("Contact.LinkedIn", "ibroximjon-isroilov"),
        None,
    ]
    title = f"{USER}@github"
    lines = [[(title, "title")], [("-" * len(title), "rule")]]
    for item in kv:
        if item is None:
            lines.append([])
            continue
        key, value = item
        parts = wrap_value(key, value)
        lines.append([(key + ":", "key"), (" " + parts[0], "val")])
        indent = " " * (len(key) + 2)
        for extra in parts[1:]:
            lines.append([(indent + extra, "val")])
    lines.append([("GitHub Stats:", "title")])
    lines.append([
        ("Repos:", "key"), (f" {stats['repos']:,} | ", "val"),
        ("Followers:", "key"), (f" {stats['followers']:,} | ", "val"),
        ("Contributions (1y):", "key"), (f" {stats['contributions']:,}", "val"),
    ])
    return lines


# ---------- svg ----------
def fmt(n):
    return f"{n:.1f}".rstrip("0").rstrip(".")


def render_svg(name, gray, stats):
    th = THEMES[name]
    cells = art_cells(gray, th["flip"])
    info = info_lines(stats)
    info_w = max(sum(len(t) for t, _ in seg) for seg in info) * CW
    art_w = COLS * CW
    n_lines = max(len(info), ROWS)
    width = int(PAD + art_w + GAP + info_w + PAD)
    height = int(PAD + n_lines * LH + PAD * 0.6)
    art_top = PAD + (n_lines - ROWS) * LH / 2
    base = LH * 0.75
    ix = PAD + art_w + GAP

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="neofetch-style profile of Ibroximjon Isroilov (umid-weeb)">',
        f'<rect width="100%" height="100%" rx="10" fill="{th["bg"]}"/>',
        f'<g font-family="{escape(FONT_STACK, {chr(34): "&quot;"})}" font-size="{FONT_SIZE}" '
        f'xml:space="preserve">',
    ]
    # portrait: per-character x positions, grouped by colour tier per row
    for y, row in enumerate(cells):
        py = fmt(art_top + y * LH + base)
        for tier in range(3):
            xs, chars = [], []
            for x, (ch, t) in enumerate(row):
                if ch != " " and t == tier:
                    xs.append(fmt(PAD + x * CW))
                    chars.append(ch)
            if chars:
                out.append(f'<text x="{" ".join(xs)}" y="{py}" fill="{th["tiers"][tier]}" '
                           f'xml:space="preserve">{escape("".join(chars))}</text>')
    # info
    colors = {"title": th["accent"], "key": th["accent"], "val": th["text"],
              "rule": th["muted"]}
    for i, seg in enumerate(info):
        if not seg:
            continue
        total = sum(len(t) for t, _ in seg)
        py = fmt(PAD + i * LH + base)
        spans = "".join(
            f'<tspan fill="{colors[role]}"{" font-weight=\"bold\"" if role in ("title", "key") else ""}>'
            f'{escape(text)}</tspan>' for text, role in seg)
        out.append(f'<text x="{fmt(ix)}" y="{py}" textLength="{fmt(total * CW)}" '
                   f'lengthAdjust="spacing" xml:space="preserve">{spans}</text>')
    out.append("</g></svg>\n")
    return "\n".join(out)


# ---------- readme ----------
README = """<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/neofetch-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/neofetch-light.svg">
  <img src="assets/neofetch-dark.svg" alt="Ibroximjon Isroilov (umid-weeb) - neofetch-style profile" width="900">
</picture>

</div>

---

Backend & AI engineer from Tashkent. Right now most of my time goes to [DOWO](https://dowo.uz), an Uzbek voice AI call-center: we are fine-tuning the Uzbek TTS model and preparing and labeling its data. [V2V](https://v2v.best) will use that model for Uzbek dubbing. As freelance work I also built SlaydTop, a Telegram bot with 75K users that makes presentations and papers for students and teachers.

- Portfolio: [ibroximjon.uz](https://ibroximjon.uz) | Blog: [ibroximjon.uz/blog](https://ibroximjon.uz/blog)
- Telegram: [@pymuhandis](https://t.me/pymuhandis)
- LinkedIn: [ibroximjon-isroilov](https://www.linkedin.com/in/ibroximjon-isroilov-96945536b/)

<p align="center">
  <img src="https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python" />
  <img src="https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white" alt="FastAPI" />
  <img src="https://img.shields.io/badge/PostgreSQL-4169E1?style=for-the-badge&logo=postgresql&logoColor=white" alt="PostgreSQL" />
  <img src="https://img.shields.io/badge/Redis-DC382D?style=for-the-badge&logo=redis&logoColor=white" alt="Redis" />
  <img src="https://img.shields.io/badge/CUDA-76B900?style=for-the-badge&logo=nvidia&logoColor=white" alt="CUDA" />
  <img src="https://img.shields.io/badge/Linux-FCC624?style=for-the-badge&logo=linux&logoColor=black" alt="Linux" />
  <img src="https://img.shields.io/badge/AWS-232F3E?style=for-the-badge&logo=amazonwebservices&logoColor=white" alt="AWS" />
  <img src="https://img.shields.io/badge/Cloudflare-F38020?style=for-the-badge&logo=cloudflare&logoColor=white" alt="Cloudflare" />
  <img src="https://img.shields.io/badge/GitHub_Actions-2088FF?style=for-the-badge&logo=githubactions&logoColor=white" alt="GitHub Actions" />
</p>

<p align="center">
  <img src="https://www.codewars.com/users/umid-weeb/badges/large" alt="Codewars" />
  <img src="https://komarev.com/ghpvc/?username=umid-weeb" alt="Profile views" />
</p>

<p align="center"><sub>Generated with <code>generate.py</code> \u00b7 stats refresh daily via GitHub Actions</sub></p>
"""


def main():
    ASSETS.mkdir(exist_ok=True)
    stats = fetch_stats()
    print(f"Repos: {stats['repos']} | Followers: {stats['followers']} | "
          f"Contributions (1y): {stats['contributions']}")
    avatar = load_avatar()
    for name, theme in THEMES.items():
        gray = make_gray(avatar, 255 if theme["flip"] else 0)
        (ASSETS / f"neofetch-{name}.svg").write_text(
            render_svg(name, gray, stats), encoding="utf-8")
    (ROOT / "README.md").write_text(README, encoding="utf-8")


if __name__ == "__main__":
    main()
