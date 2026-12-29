#!/usr/bin/env python3
"""Generate the static HTML pages, share images, icons, sitemap and robots.txt from
assets/data/releases.json (which tools/build_data.py writes from the catalog).

Run automatically at the end of tools/build_data.py, or on its own:
    python3 tools/build_pages.py [--site-url https://bfo-mantis.github.io/]

Outputs (all GENERATED, all links relative so the site also works from a sub-path):
  index.html                     home (pre-rendered: hero, Songs and Instrumentals, each with albums + singles, optional About)
  release/<slug>/index.html      one static page per release (title, meta, Open Graph, JSON-LD)
  release.html                   tiny redirect so old release.html?r=<slug> links keep working
  404.html                       self-contained "not found" page
  sitemap.xml, robots.txt, site.webmanifest, favicon.svg/.ico, apple-touch-icon.png, assets/img/icon-*.png
  assets/img/hero-*.{webp,jpg}   pre-blurred cover collage for the hero (one image instead of 24)
  assets/img/og/*.jpg            1200x630 share images (home + one per release)
Unapproved lyrics are never written into HTML, JSON-LD or the sitemap; those release pages fetch them on demand. Approved official lyrics (the 32 song pages) are server-rendered into the page for no-JS readers and search engines.
"""
import argparse, hashlib, html, json, math, os, re, unicodedata
from datetime import date, datetime
from zoneinfo import ZoneInfo
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FONTS = ROOT / "tools" / "fonts"
ARTIST = "bfo.mantis"
LABEL_NAME = "bfo.mantis Records"
COPY_YEAR = 2026   # site-wide footer notice (user-approved wording)
INSTAGRAM = "https://www.instagram.com/bfo.mantis/"   # official Instagram (link supplied by ProMo bot, user-approved request)
TIKTOK = "https://www.tiktok.com/@bfo.mantis"   # official TikTok (uniqueId bfo.mantis verified 2026-11-20; user-approved request)
YT_CHANNEL = "https://www.youtube.com/@bfo.mantis"   # user's own channel (UCrdG9YmCFzrp1DKxmSd3z8Q): visualizers, official videos
YTM_ARTIST = "https://music.youtube.com/channel/UCAr9yfuSAyMs5B2Iycvr7-Q"
BG, ACCENT, TEXT, MUTED = (11, 11, 15), (200, 255, 77), (236, 235, 242), (163, 162, 179)

SITE_TZ = ZoneInfo("America/Phoenix")   # the artist's time zone (MST all year): a release "goes live" at midnight here

def site_today():
    """Today's date in America/Phoenix, so a build run at 07:00 UTC (the release-day GitHub Action) flips to release mode
    for that day. RELEASE_DATE_OVERRIDE=YYYY-MM-DD pretends it's that date (dry runs only; never commit such a build)."""
    o = (os.environ.get("RELEASE_DATE_OVERRIDE") or "").strip()
    return date.fromisoformat(o) if o else datetime.now(SITE_TZ).date()

e = lambda s: html.escape(str(s if s is not None else ""), quote=True)

# "Coming soon" placeholders (release-page Download, merch "Shop" buttons and teasers, email sign-up, press photos,
# listener comments, the empty Supporters list). False = hidden until the real thing exists; the features and their
# data stay in place, so setting this to True (or filling the matching URL in content/site_config.json) brings them back.
SHOW_SOON = False
META_DESC_MAX = 155   # meta/og descriptions are trimmed to whole sentences (or words + "…") within this length

def trim_desc(s, limit=META_DESC_MAX):
    s = re.sub(r"\s+", " ", (s or "")).strip()
    if len(s) <= limit: return s
    sents = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'“‘])", s)
    out = ""
    for x in sents:
        if len(out) + (1 if out else 0) + len(x) > limit: break
        out = (out + " " + x) if out else x
    if len(out) >= 100: return out
    cut = s[:limit - 1].rsplit(" ", 1)[0].rstrip(",;:—–- ")   # whole words, then "…"
    return cut + "…"

def short_date(iso):
    d = date.fromisoformat(iso)
    return d.strftime("%b ") + str(d.day) + d.strftime(", %Y")

def asset_hash(*paths):
    h = hashlib.sha1()
    for p in paths:
        h.update((ROOT / p).read_bytes())
    return h.hexdigest()[:8]

# ---------------------------------------------------------------- images
def _font(name, size, weight):
    from PIL import ImageFont
    f = ImageFont.truetype(str(FONTS / name), size)
    try:
        f.set_variation_by_axes([weight] if name.startswith("Syne") else [min(32, max(14, size)), weight])
    except Exception:
        pass
    return f

CJK = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"

def _draw_text(d, xy, text, font, fill, cjk_size=None):
    """Draw text; characters outside Latin ranges fall back to a CJK font if one is installed."""
    from PIL import ImageFont
    x, y = xy
    fb = None
    for ch in text:
        f = font
        if ord(ch) > 0x2E7F:
            if fb is None:
                try: fb = ImageFont.truetype(CJK, cjk_size or font.size, index=2)
                except Exception: fb = font
            f = fb
        d.text((x, y), ch, font=f, fill=fill)
        x += f.getlength(ch)
    return x

def _text_w(text, font, cjk_size=None):
    from PIL import ImageFont
    w = 0
    for ch in text:
        if ord(ch) > 0x2E7F:
            try: w += ImageFont.truetype(CJK, cjk_size or font.size, index=2).getlength(ch)
            except Exception: w += font.getlength(ch)
        else:
            w += font.getlength(ch)
    return w

def _wrap(text, font, maxw):
    words, lines, cur = text.split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if _text_w(t, font) <= maxw or not cur:
            cur = t
        else:
            lines.append(cur); cur = w
    if cur: lines.append(cur)
    return lines

def _cover(r, size="jpg"):
    from PIL import Image
    p = ROOT / r["cover"][size] if r.get("cover") else None
    return Image.open(p).convert("RGB") if p and p.exists() else None

def collage(releases, W, H, cols, tile_px=400):
    """Rotated grid of cover art, softly blurred and darkened (baked in, so the browser loads one image)."""
    from PIL import Image, ImageFilter, ImageEnhance
    imgs = [c for c in (_cover(r, "jpg_small") for r in releases) if c is not None]
    if not imgs:
        return Image.new("RGB", (W, H), BG)
    tile = math.ceil(W * 1.25 / cols)
    rows = math.ceil(H * 1.35 / tile) + 1
    big = Image.new("RGB", (tile * cols, tile * rows), BG)
    for i in range(cols * rows):
        big.paste(imgs[i % len(imgs)].resize((tile, tile), Image.LANCZOS), ((i % cols) * tile, (i // cols) * tile))
    big = big.rotate(4, resample=Image.BICUBIC, expand=False, fillcolor=BG)
    l, t = (big.width - W) // 2, (big.height - H) // 2
    out = big.crop((l, t, l + W, t + H)).filter(ImageFilter.GaussianBlur(max(1.5, W / 800)))
    out = ImageEnhance.Color(out).enhance(.9)
    return ImageEnhance.Brightness(out).enhance(.42)

def _gradient_overlay(im, strength=.92):
    """Darken bottom-left like the site hero so text stays readable."""
    from PIL import Image
    W, H = im.size
    mask = Image.new("L", (W, H))
    px = mask.load()
    for y in range(0, H):
        for x in range(0, W, 4):
            dx, dy = x / W, 1 - y / H
            v = int(255 * strength * max(0, 1 - math.hypot(dx * .85, dy * 1.1)))
            for k in range(4):
                if x + k < W: px[x + k, y] = v
    return Image.composite(Image.new("RGB", (W, H), BG), im, mask)

def build_images(releases, stats):
    from PIL import Image, ImageDraw, ImageFilter, ImageEnhance
    img = ROOT / "assets" / "img"; (img / "og").mkdir(parents=True, exist_ok=True)
    for f in (img / "og").glob("*.jpg"):
        f.unlink()
    released = [r for r in releases if r.get("cover")]
    # hero (desktop + mobile)
    for name, W, H, cols in (("hero-1600", 1600, 900, 6), ("hero-800", 800, 1000, 3)):
        h = collage(released, W, H, cols)
        h.save(img / f"{name}.webp", "WEBP", quality=62, method=6)
        h.save(img / f"{name}.jpg", "JPEG", quality=70, optimize=True, progressive=True)
    # default share image
    W, H = 1200, 630
    og = _gradient_overlay(collage(released, W, H, 6))
    d = ImageDraw.Draw(og)
    size = 150
    while _font("Syne.ttf", size, 800).getlength("bfo.mantis") > W - 150:
        size -= 2
    f = _font("Syne.ttf", size, 800); ty = 500 - int(size * 1.15)
    x = _draw_text(d, (70, ty), "bfo", f, TEXT)
    x = _draw_text(d, (x, ty), ".", f, ACCENT)
    _draw_text(d, (x, ty), "mantis", f, TEXT)
    _draw_text(d, (76, 520), stats, _font("Inter.ttf", 34, 500), MUTED)
    og.save(img / "og" / "home.jpg", "JPEG", quality=84, optimize=True, progressive=True)
    # one share image per release
    for r in releases:
        c = _cover(r)
        if c is None:
            continue
        bg = c.resize((W, W), Image.LANCZOS).crop((0, (W - H) // 2, W, (W - H) // 2 + H))
        bg = ImageEnhance.Brightness(bg.filter(ImageFilter.GaussianBlur(48))).enhance(.33)
        cs = 470
        sh = Image.new("RGBA", (cs + 80, cs + 80), (0, 0, 0, 0)); ImageDraw.Draw(sh).rounded_rectangle((40, 50, cs + 40, cs + 50), 26, fill=(0, 0, 0, 190))
        bg.paste(sh.filter(ImageFilter.GaussianBlur(22)), (40, 40), sh.filter(ImageFilter.GaussianBlur(22)))
        m = Image.new("L", (cs, cs)); ImageDraw.Draw(m).rounded_rectangle((0, 0, cs, cs), 22, fill=255)
        bg.paste(c.resize((cs, cs), Image.LANCZOS), (80, 80), m)
        d = ImageDraw.Draw(bg)
        x0, maxw = 610, W - 610 - 60
        _draw_text(d, (x0, 112), ("ALBUM" if r["type"] == "album" else "SINGLE"), _font("Inter.ttf", 26, 700), ACCENT)
        size = 76
        while True:
            tf = _font("Syne.ttf", size, 800)
            lines = _wrap(r["title"], tf, maxw)
            if (len(lines) <= 3 and all(_text_w(l, tf) <= maxw for l in lines)) or size <= 40:
                break
            size -= 4
        y = 160
        for l in lines:
            _draw_text(d, (x0, y), l, tf, TEXT); y += int(size * 1.08)
        y += 22
        _draw_text(d, (x0, y), ARTIST, _font("Inter.ttf", 34, 600), TEXT)
        meta = " · ".join(x for x in [r["release_date_display"], r.get("genre")] if x)
        _draw_text(d, (x0, y + 50), meta, _font("Inter.ttf", 28, 500), MUTED)
        n = len(r["tracks"])
        if r["type"] == "album":
            _draw_text(d, (x0, y + 90), f"{n} track{'s' if n != 1 else ''}", _font("Inter.ttf", 28, 500), MUTED)
        bg.save(img / "og" / f"{r['slug']}.jpg", "JPEG", quality=84, optimize=True, progressive=True)
    # one share image per genre: collage of that genre's covers + the genre name
    for g, rs in genre_groups(releases):
        og = _gradient_overlay(collage([r for r in rs if r.get("cover")], W, H, 6))
        d = ImageDraw.Draw(og)
        _draw_text(d, (74, 300), "GENRE", _font("Inter.ttf", 28, 700), ACCENT)
        size = 120
        while _text_w(g, _font("Syne.ttf", size, 800)) > W - 150 and size > 50:
            size -= 4
        _draw_text(d, (70, 342), g, _font("Syne.ttf", size, 800), TEXT)
        nt = sum(len(r["tracks"]) for r in rs)
        _draw_text(d, (76, 520), f"{ARTIST} · {len(rs)} release{'s' if len(rs) != 1 else ''} · {nt} tracks", _font("Inter.ttf", 34, 500), MUTED)
        og.save(img / "og" / f"genre-{genre_slug(g)}.jpg", "JPEG", quality=84, optimize=True, progressive=True)
    # icons: favicon = the accent dot from the wordmark; app icons = the full "bfo.mantis" wordmark
    def wordmark_icon(S):
        im = Image.new("RGB", (S, S), BG); d = ImageDraw.Draw(im)
        size = int(S * .2)
        f = _font("Syne.ttf", size, 800)
        w = f.getlength("bfo.mantis")
        while w > S * .84:
            size -= 1; f = _font("Syne.ttf", size, 800); w = f.getlength("bfo.mantis")
        x = (S - w) / 2; y = S / 2 - size * .62
        x = _draw_text(d, (x, y), "bfo", f, TEXT); x = _draw_text(d, (x, y), ".", f, ACCENT); _draw_text(d, (x, y), "mantis", f, TEXT)
        return im
    for S, path in ((180, ROOT / "apple-touch-icon.png"), (192, img / "icon-192.png"), (512, img / "icon-512.png")):
        wordmark_icon(S).save(path, "PNG", optimize=True)
    def dot_icon(S):
        im = Image.new("RGBA", (S * 4, S * 4), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
        d.rounded_rectangle((0, 0, S * 4 - 1, S * 4 - 1), int(S * 4 * .22), fill=BG + (255,))
        r = S * 4 * .2; cx, cy = S * 2, S * 2
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=ACCENT + (255,))
        return im.resize((S, S), Image.LANCZOS)
    dot_icon(48).save(ROOT / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)])
    (ROOT / "favicon.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="#0b0b0f"/>'
        '<circle cx="32" cy="32" r="12.8" fill="#c8ff4d"/></svg>\n')

# ---------------------------------------------------------------- html pieces
def word_fit(title):
    """Width (in em) of the longest word in Syne 800 incl. the h1's -0.035em tracking, so CSS can shrink the
    title until that word fits on one line instead of breaking mid-word (used as --fit on the release h1)."""
    try:
        f = _font("Syne.ttf", 100, 800)
        w = max((f.getlength(x) / 100 - .035 * len(x)) for x in title.split()) if title.split() else 1
        return round(w * 1.04, 3)
    except Exception:
        return 0

def picture(root, r, sizes, eager=False, alt=None, big=False):
    c = r.get("cover")
    if not c:
        return '<div class="noart" aria-hidden="true"></div>'
    alt = f"Cover art for {r['title']} by {ARTIST}" if alt is None else alt
    load = ' fetchpriority="high"' if eager else ' loading="lazy" decoding="async"'
    w = 800 if big else 400
    return (f'<picture><source type="image/webp" srcset="{root}{c["webp_small"]} 400w, {root}{c["webp"]} 800w" sizes="{sizes}">'
            f'<img src="{root}{c["jpg" if big else "jpg_small"]}" srcset="{root}{c["jpg_small"]} 400w, {root}{c["jpg"]} 800w" sizes="{sizes}" '
            f'width="{w}" height="{w}" alt="{e(alt)}"{load}></picture>')

def updown(r, today):
    up = date.fromisoformat(r["release_date"]) > today
    return up, ("" if up else " hidden"), (" hidden" if up else "")

def upcoming_span(up, content, css="js-upcoming"):
    """Only future releases carry upcoming markup; released pages keep just the visible released text."""
    return f'<span class="{css}">{content}</span>' if up else ""

def genre_slug(g):
    """'Hip Hop/Rap' -> 'hip-hop-rap', 'Christian/Gospel' -> 'christian-gospel'."""
    return re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", g).encode("ascii", "ignore").decode().lower()).strip("-") or "other"

def genre_groups(releases):
    """[(genre, releases newest first)], most releases first, then by name. Releases without a genre are skipped."""
    groups = {}
    for r in releases:
        if r.get("genre"): groups.setdefault(r["genre"], []).append(r)
    return sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0].lower()))

def genre_href(root, g):
    return f"{root}genre/{genre_slug(g)}/"

def genre_link(root, g, cls="glink"):
    return f'<a class="{cls}" href="{genre_href(root, g)}">{e(g)}</a>'

def card(root, r, sizes, today, eager=False):
    # The genre is its own link, so it sits outside the card link (no nested <a>).
    n = len(r["tracks"])
    sub = (f"{n} track{'s' if n != 1 else ''} · " if r["type"] == "album" else "") + short_date(r["release_date"]) + (f" · {genre_link(root, r['genre'])}" if r.get("genre") else "")
    up, hid_up, _ = updown(r, today)
    badge = upcoming_span(up, "Out " + short_date(r["release_date"]).rsplit(",", 1)[0], "badge js-upcoming")
    return (f'<li class="card" data-date="{r["release_date"]}"><a class="card-link" href="{root}release/{r["slug"]}/">'
            f'<div class="art">{picture(root, r, sizes, eager, alt="")}{badge}</div>'
            f'<div class="info"><h3 class="title">{e(r["title"])}</h3></div></a><p class="sub">{sub}</p></li>')

CATS = (("vocal", "songs", "Songs"), ("instrumental", "instrumentals", "Instrumentals"))
def cat_anchor(r):
    return "songs" if r.get("category", "vocal") == "vocal" else "instrumentals"

def track_counts(releases):
    """Tracks with lyrics count as songs; instrumental-marked tracks and tracks on instrumental releases as instrumentals."""
    songs = sum(1 for r in releases for t in r["tracks"] if t["lyrics"] in ("lyrics", "pending"))
    return songs, sum(len(r["tracks"]) for r in releases) - songs

def cat_sections_html(root, releases, today, eager_albums=4):
    """Songs / Instrumentals sections, each with Albums and Singles sub-grids (empty groups hidden), newest first."""
    eager_left = [eager_albums]
    def sub_grid(anchor, rs, kind):
        if not rs: return ""
        plural = f"{kind.lower()}s"
        if kind == "Album":
            items = "".join(card(root, r, ALBUM_SIZES, today, eager_left[0] > i) for i, r in enumerate(rs))
            eager_left[0] = 0
        else:
            items = "".join(card(root, r, SINGLE_SIZES, today) for r in rs)
        return f'''
    <section class="subsection" id="{anchor}-{plural}" aria-labelledby="{anchor}-{plural}-title">
      <div class="sub-head"><h3 id="{anchor}-{plural}-title">{kind}s</h3><p class="count">{len(rs)} {plural if len(rs) != 1 else kind.lower()}</p></div>
      <ul class="grid grid-{plural}">
        {items}
      </ul>
    </section>'''
    out = ""
    for cat, anchor, label in CATS:
        rs = [r for r in releases if r.get("category", "vocal") == cat]
        if not rs: continue
        ns, ni = track_counts(rs)
        nt = ns if cat == "vocal" else ni
        out += f'''
  <section id="{anchor}" class="section cat-section" aria-labelledby="{anchor}-title">
    <div class="section-head">
      <h2 id="{anchor}-title">{label}</h2>
      <p class="count">{len(rs)} release{"s" if len(rs) != 1 else ""} · {nt} track{"s" if nt != 1 else ""}</p>
    </div>{sub_grid(anchor, [r for r in rs if r["type"] == "album"], "Album")}{sub_grid(anchor, [r for r in rs if r["type"] == "single"], "Single")}
  </section>
'''
    return out

ALBUM_SIZES = "(max-width: 520px) 46vw, (max-width: 1240px) 24vw, 280px"
SINGLE_SIZES = "(max-width: 520px) 46vw, (max-width: 1240px) 16vw, 190px"

GOATCOUNTER = None   # set by main() from content/site_config.json (goatcounter_code); None = no analytics at all

def goatcounter_tag():
    if not GOATCOUNTER: return ""
    return f'\n<script data-goatcounter="https://{GOATCOUNTER}.goatcounter.com/count" async src="https://gc.zgo.at/count.js"></script>'

def breadcrumb_list(crumbs):
    """crumbs: list of (name, absolute url)."""
    return {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": i + 1, "name": name, "item": url} for i, (name, url) in enumerate(crumbs)]}


def record_org(site):
    """bfo.mantis Records as an Organization; same official profiles as the MusicGroup (no invented URLs)."""
    return {"@context": "https://schema.org", "@type": "Organization", "@id": site.rstrip("/") + "/#label",
            "name": LABEL_NAME, "url": site, "sameAs": music_group(site)["sameAs"]}


def head(root, *, title, desc, url, og_image, og_alt, og_type="website", extra="", noindex=False, css_v="", jsonld=None, crumbs=None):
    desc = trim_desc(desc)
    blocks = []
    if jsonld:
        blocks.extend(jsonld if isinstance(jsonld, list) else [jsonld])
    if crumbs:
        blocks.append(breadcrumb_list(crumbs))
    j = "".join(f'\n<script type="application/ld+json">{json.dumps(b, ensure_ascii=False, separators=(",", ":"))}</script>' for b in blocks if b)
    return f'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<script>document.documentElement.classList.add("js")</script>
<title>{e(title)}</title>
<meta name="description" content="{e(desc)}">
{'<meta name="robots" content="noindex">' if noindex else f'<link rel="canonical" href="{e(url)}">'}
<meta name="theme-color" content="#0b0b0f">
<meta name="color-scheme" content="dark">
<meta property="og:site_name" content="{ARTIST}">
<meta property="og:type" content="{og_type}">
<meta property="og:title" content="{e(title)}">
<meta property="og:description" content="{e(desc)}">
<meta property="og:url" content="{e(url)}">
<meta property="og:image" content="{e(og_image)}">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="{e(og_alt)}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{e(title)}">
<meta name="twitter:description" content="{e(desc)}">
<meta name="twitter:image" content="{e(og_image)}">
<meta name="twitter:image:alt" content="{e(og_alt)}">{extra}
<link rel="icon" href="{root}favicon.ico" sizes="48x48">
<link rel="icon" href="{root}favicon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="{root}apple-touch-icon.png">
<link rel="manifest" href="{root}site.webmanifest">
<link rel="alternate" type="application/rss+xml" title="{ARTIST} releases" href="{root}feed.xml">
<link rel="preload" href="{root}assets/fonts/syne-latin.woff2" as="font" type="font/woff2" crossorigin>
<link rel="preload" href="{root}assets/fonts/inter-latin.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="{root}css/style.css?v={css_v}">{j}{goatcounter_tag()}
</head>'''

SEARCH_V = "0"   # content hash of assets/data/search.json, set by main() before any page is written
SEARCH_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="6.5" fill="none" stroke="currentColor" stroke-width="2.2"/><path d="M16 16l4.5 4.5" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/></svg>'

def topbar(root, has_about, home=False, current=None):
    p = "" if home else root
    cur = lambda k: ' aria-current="page"' if current == k else ""
    about = f'<a href="{root}about/"{cur("about")}>About</a>' if has_about else ""
    return f'''<a class="skip" href="#main">Skip to content</a>
<header class="topbar" id="top">
  <a class="brand" href="{root or './'}" aria-label="{ARTIST} home">bfo<span>.</span>mantis</a>
  <button type="button" class="nav-toggle" aria-expanded="false" aria-controls="site-nav"><span class="bars" aria-hidden="true"></span>Menu</button>
  <nav id="site-nav" aria-label="Primary">
    <a href="{root}start/"{cur("start")}>Start here</a>
    <a href="{root}release/#songs">Songs</a>
    <a href="{root}release/#instrumentals">Instrumentals</a>
    <a href="{root}genres/"{cur("genres")}>Genres</a>
    {about}
    <a href="{root}press/"{cur("press")}>Press kit</a>
    <div class="nav-group">
      <button type="button" class="nav-sub-btn" aria-expanded="false" aria-controls="nav-support"{' aria-current="page"' if current in ("help", "merch") else ""}>Support<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9l6 6 6-6" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg></button>
      <div class="nav-sub" id="nav-support">
        <a href="{p}#support"><span class="lbl-wide">Donate</span><span class="lbl-narrow">Support</span></a>
        <a href="{root}help/"{cur("help")}>Other ways to help</a>
        <a href="{root}merch/"{cur("merch")}>Merch</a>
      </div>
    </div>
    <a href="{root}community/"{cur("community")}>Community</a>
    <a href="{root}library/"{cur("library")}>Library</a>
    <a href="{root}lounge/"{cur("lounge")}>Lounge</a>
  </nav>
  <button type="button" class="search-btn" data-idx="{root}assets/data/search.json?v={SEARCH_V}" aria-haspopup="dialog" aria-keyshortcuts="/ Control+K Meta+K" aria-label="Search the site" title="Search (/ or Ctrl+K)">{SEARCH_ICON}<span class="search-lbl">Search</span></button>
</header>'''

MEMBERS = None   # content/site_config.json members_url (Patreon join/tiers page); None = previous "Coming soon" Lounge state
PATREON = None   # content/site_config.json donate_url (Patreon page); footer / Links "Patreon" entries
DISCORD = None   # content/site_config.json discord_url (validated in build_data.py); None = previous "Coming soon" state
DISCORD_ICON = ('<svg class="dc-ico" viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" fill-rule="evenodd" d="'
                'M7.2 5.6c1.5-.6 3.1-.9 4.8-.9s3.3.3 4.8.9c1.8 2.6 2.8 5.5 2.7 9.2-1.6 1.3-3.3 2.1-5 2.6l-1.1-1.8'
                'c-.9.2-1.6.2-2.4.2s-1.5 0-2.4-.2l-1.1 1.8c-1.7-.5-3.4-1.3-5-2.6-.1-3.7.9-6.6 2.7-9.2z'
                'M7.9 12.2a1.5 1.7 0 1 0 3 0a1.5 1.7 0 1 0-3 0zM13.1 12.2a1.5 1.7 0 1 0 3 0a1.5 1.7 0 1 0-3 0z"/></svg>')
DISCORD_NOTE = "Everyone meets in #general."

def discord_btn(label="Join the Discord", cls="btn", event="event/discord"):
    return (f'<a class="{cls} dc-btn" href="{e(DISCORD)}" target="_blank" rel="noopener" data-gc="{e(event)}">'
            f'{DISCORD_ICON}<span>{e(label)}</span>{NT}</a>')

def _artist_profile(name):
    return next((x["url"] for x in artist_links() if x["name"] == name), None)


def footer(root, js_v):
    year = site_today().year
    dc_foot = (f'<a class="footer-link" href="{e(DISCORD)}" target="_blank" rel="noopener" data-gc="event/discord/footer">Discord{NT}</a>' if DISCORD else "")
    dc_foot += (f'<a class="footer-link" href="{e(PATREON)}" target="_blank" rel="noopener" data-gc="event/patreon/footer">Patreon{NT}</a>' if PATREON else "")
    dc_foot += f'<a class="footer-link" href="{e(YT_CHANNEL)}" target="_blank" rel="noopener" data-gc="event/youtube/footer">YouTube{NT}</a>'
    dc_foot += f'<a class="footer-link" href="{e(INSTAGRAM)}" target="_blank" rel="noopener" data-gc="event/instagram/footer">Instagram{NT}</a>'
    dc_foot += f'<a class="footer-link" href="{e(TIKTOK)}" target="_blank" rel="noopener" data-gc="event/tiktok/footer">TikTok{NT}</a>'
    sp, am = _artist_profile("Spotify"), _artist_profile("Apple Music")
    dc_foot += (f'<a class="footer-link" href="{e(sp)}" target="_blank" rel="noopener" data-gc="event/spotify/footer">Spotify{NT}</a>' if sp else "")
    dc_foot += (f'<a class="footer-link" href="{e(am)}" target="_blank" rel="noopener" data-gc="event/apple-music/footer">Apple Music{NT}</a>' if am else "")
    return f'''<footer class="footer">
  <p>Music, lyrics, artwork and audio previews &copy; {COPY_YEAR} {LABEL_NAME}. All rights reserved.</p>
  <nav class="footer-nav" aria-label="Footer"><a class="footer-link" href="{root}help/">Ways to help</a><a class="footer-link" href="{root}community/">Community</a><a class="footer-link" href="{root}library/">Library</a><a class="footer-link" href="{root}lounge/">Lounge</a><a class="footer-link" href="{root}start/">Start here</a><a class="footer-link" href="{root}genres/">Genres</a>{dc_foot}<a class="footer-link" href="{root}merch/">Merch</a><a class="footer-link" href="{root}links/">Links</a><a class="footer-link" href="{root}press/">Press kit</a><a class="footer-link" href="{root}contact/">Contact</a><a class="footer-link" href="{root}rights/">Rights</a></nav>
  <a class="footer-top" href="#top">Back to top <span aria-hidden="true">↑</span></a>
</footer>
<a class="to-top" href="#top" aria-label="Back to top"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5l-7 7m7-7l7 7M12 5v14" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg></a>
<script src="{root}js/app.js?v={js_v}" defer></script>
</body>
</html>
'''

PLAY_ICON = '<svg class="i-play" viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5.5v13l10.5-6.5z" fill="currentColor"/></svg>'
PAUSE_ICON = '<svg class="i-pause" viewBox="0 0 24 24" aria-hidden="true"><path d="M7 5h3.5v14H7zM13.5 5H17v14h-3.5z" fill="currentColor"/></svg>'
YT_ICON = ('<svg class="fl-ico" viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M23.5 6.2a3 3 0 0 0-2.1-2.1C19.5 3.6 12 3.6 12 3.6s-7.5 0-9.4.5A3 3 0 0 0 .5 6.2 31 31 0 0 0 0 12a31 31 0 0 0 .5 5.8 3 3 0 0 0 2.1 2.1c1.9.5 9.4.5 9.4.5s7.5 0 9.4-.5a3 3 0 0 0 2.1-2.1A31 31 0 0 0 24 12a31 31 0 0 0-.5-5.8zM9.6 15.6V8.4l6.3 3.6-6.3 3.6z"/></svg>')
IG_ICON = ('<svg class="fl-ico" viewBox="0 0 24 24" aria-hidden="true"><rect x="2.5" y="2.5" width="19" height="19" rx="5.5" fill="none" stroke="currentColor" stroke-width="2"/><circle cx="12" cy="12" r="4.3" fill="none" stroke="currentColor" stroke-width="2"/><circle cx="17.6" cy="6.4" r="1.3" fill="currentColor"/></svg>')
TT_ICON = ('<svg class="fl-ico" viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M12.525.02c1.31-.02 2.61-.01 3.91-.02.08 1.53.63 3.09 1.75 4.17 1.12 1.11 2.7 1.62 4.24 1.79v4.03c-1.44-.05-2.89-.35-4.2-.97-.57-.26-1.1-.59-1.62-.93-.01 2.92.01 5.84-.02 8.75-.08 1.4-.54 2.79-1.35 3.94-1.31 1.92-3.58 3.17-5.91 3.21-1.43.08-2.86-.31-4.08-1.03-2.02-1.19-3.44-3.37-3.65-5.71-.02-.5-.03-1-.01-1.49.18-1.9 1.12-3.72 2.58-4.96 1.66-1.44 3.98-2.13 6.15-1.72.02 1.48-.04 2.96-.04 4.44-.99-.32-2.15-.23-3.02.37-.63.41-1.11 1.04-1.36 1.75-.21.51-.15 1.07-.14 1.61.24 1.64 1.82 3.02 3.5 2.87 1.12-.01 2.19-.66 2.77-1.61.19-.33.4-.67.41-1.06.1-1.79.06-3.57.07-5.36.01-4.03-.01-8.05.02-12.07z"/></svg>')
# Follow subline. Neutral/factual: releases hit all stores at once and visualizers follow later.
# User-approved wording (Oct 29, 2026).
FOLLOW_SUB = "New songs land on YouTube first. Behind the scenes and lyrics on Instagram."
def follow_block(where):
    return (f'<div class="follow" aria-labelledby="follow-title-{where}"><h3 id="follow-title-{where}" class="follow-h">Follow bfo.mantis</h3>'
            f'<p class="follow-sub">{FOLLOW_SUB}</p><p class="follow-acts">'
            f'<a class="btn-alt" href="{e(YT_CHANNEL)}" target="_blank" rel="noopener" data-gc="event/youtube/{where}">{YT_ICON}YouTube{NT}</a>'
            f'<a class="btn-alt" href="{e(INSTAGRAM)}" target="_blank" rel="noopener" data-gc="event/instagram/{where}">{IG_ICON}Instagram{NT}</a>'
            f'<a class="btn-alt" href="{e(TIKTOK)}" target="_blank" rel="noopener" data-gc="event/tiktok/{where}">{TT_ICON}TikTok{NT}</a></p></div>')

NT = '<span class="sr-only"> (opens in a new tab)</span>'
EXT = '<svg class="ext" viewBox="0 0 24 24" aria-hidden="true"><path d="M7 17L17 7M9 7h8v8" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>'

def buy_html(url, label, tag_id, event=None):
    """Future direct download / donation. A real link only when content/site_config.json supplies an https URL
    (validated in build_data.py); otherwise a disabled, non-clickable placeholder with a "Coming soon" tag."""
    if url:
        gc = f' data-gc="{e(event)}"' if event else ""
        return f'<div class="buy"><a class="btn-alt" href="{e(url)}" target="_blank" rel="noopener"{gc}>{label}{NT}</a></div>'
    if not SHOW_SOON: return ""
    return (f'<div class="buy"><button type="button" class="btn-alt" disabled aria-disabled="true" aria-describedby="{tag_id}">{label}</button>'
            f'<span class="soon-tag" id="{tag_id}">Coming soon</span></div>')

LOUNGE_CTA_SOON = "Members will get full downloads, demos and early access, coming soon."   # user-approved wording (pre-Patreon)
LOUNGE_CTA_LIVE = "The Lounge is open on Patreon: song stories, lyric notes, early previews and demos. Tiers start at $1 a month."
LOUNGE_CTA = LOUNGE_CTA_SOON   # set in main(): LIVE when members_url is set

def lounge_cta(root, idp="cta"):
    """'Join the Lounge' call-out (home). Live: Join on Patreon + link to the Lounge page; otherwise the 'Coming soon' version."""
    if MEMBERS:
        return (f'<aside class="cta lounge-cta" aria-labelledby="{idp}-lounge-t">'
                f'<p class="cta-k">Members Lounge <span class="live-tag">Open now</span></p>'
                f'<h3 id="{idp}-lounge-t">Join the Lounge</h3><p class="cta-p">{e(LOUNGE_CTA)}</p>'
                f'<p class="cta-acts"><a class="btn-alt" href="{e(MEMBERS)}" target="_blank" rel="noopener" data-gc="event/join/{idp}">Join on Patreon{NT}</a>'
                f'<a class="cta-more" href="{root}lounge/">See the tiers<span aria-hidden="true"> →</span></a></p></aside>')
    return (f'<aside class="cta lounge-cta" aria-labelledby="{idp}-lounge-t">'
            f'<p class="cta-k">Members Lounge <span class="soon-tag">Coming soon</span></p>'
            f'<h3 id="{idp}-lounge-t">Join the Lounge</h3><p class="cta-p">{e(LOUNGE_CTA)}</p>'
            f'<a class="btn-alt" href="{root}lounge/">Join the Lounge<span aria-hidden="true"> →</span></a></aside>')

SIGNUP_LINE = "A free email sign-up for news and early access."   # from the approved Lounge list

def signup_html(url, idp):
    """Email sign-up. Live only when content/site_config.json sets email_signup_url (https, validated in build_data.py):
    a plain POST of an 'email' field to that endpoint, opened in a new tab. Otherwise a disabled 'Coming soon' form."""
    fields = (f'<label class="su-label" for="{idp}-email">Email address</label>'
              f'<div class="su-row"><input class="su-input" id="{idp}-email" name="email" type="email" autocomplete="email" '
              f'placeholder="you@example.com" required{"" if url else f' aria-describedby="{idp}-soon"'}>'
              f'<button class="btn-alt su-btn" type="submit">Sign up</button></div>')
    head_ = (f'<p class="cta-k">Email {"" if url else f'<span class="soon-tag" id="{idp}-soon">Coming soon</span>'}</p>'
             f'<h3 id="{idp}-t">Get news by email</h3><p class="cta-p">{e(SIGNUP_LINE)}</p>')
    if not url and not SHOW_SOON: return ""
    if url:
        return (f'<div class="cta signup" aria-labelledby="{idp}-t">{head_}<form class="su-form" action="{e(url)}" method="post" '
                f'target="_blank" data-gc="event/signup">{fields}</form></div>')
    return (f'<div class="cta signup is-soon" aria-labelledby="{idp}-t">{head_}<form class="su-form" action="#" method="post" '
            f'aria-disabled="true"><fieldset disabled>{fields}</fieldset></form></div>')

def pv_button(root, r, t):
    """Preview button. data-art / data-rel feed the mini-player (cover thumb, release title)."""
    if not t.get("preview"):
        return '<span class="pv-gap" aria-hidden="true"></span>'
    art = f' data-art="{root}{r["cover"]["jpg_small"]}"' if r.get("cover") else ""
    return (f'<button type="button" class="pv" data-src="{root}{t["preview"]}" data-title="{e(t["title"])}" data-rel="{e(r["title"])}" '
            f'data-href="{root}release/{r["slug"]}/"{art} aria-label="Play 30-second preview of {e(t["title"])}">{PLAY_ICON}{PAUSE_ICON}</button>')

def preview_main(root, r, fab="Play preview"):
    first = next((t for t in r["tracks"] if t.get("preview")), None)
    if not first: return "", None
    return (f'<div class="pv-main" data-fab="{e(fab)}"><button type="button" class="pv-top" data-first="{root}{first["preview"]}" '
            f'aria-label="Play 30-second preview of {e(first["title"])}">{PLAY_ICON}{PAUSE_ICON}'
            f'<span class="pv-top-label">Play preview</span></button>'
            f'<span class="pv-status"><span class="pv-now">{e(first["title"])}</span>'
            f'<span class="pv-time" aria-hidden="true">0:00 / 0:30</span></span>'
            f'<span class="pv-note">30s previews</span></div>'), first

SERIES = ("Spellbound", "Savage Serenade", "One Man", "Rebel Anthem", "Tinmouth")
def series_of(r):
    t = r["title"].lower()
    return next((x for x in SERIES if t.startswith(x.lower())), None)

def related(releases, r, n=6):
    """'You might also like': same series (+4), same genre (+3), same Songs/Instrumentals category (+2), and release-date
    proximity (up to +2, fading over ~4 months). Ties keep the catalog's newest-first order."""
    d0 = date.fromisoformat(r["release_date"]); ser = series_of(r)
    def score(x):
        s = 0.0
        if ser and series_of(x) == ser: s += 4
        if r.get("genre") and x.get("genre") == r.get("genre"): s += 3
        if x.get("category", "vocal") == r.get("category", "vocal"): s += 2
        s += 2 * max(0.0, 1 - abs((date.fromisoformat(x["release_date"]) - d0).days) / 120)
        return s
    return sorted((x for x in releases if x["slug"] != r["slug"]), key=lambda x: -score(x))[:n]

def about_html():
    p = ROOT / "content" / "about.html"
    if not p.exists():
        return ""
    body = re.sub(r"<!--.*?-->", "", p.read_text(), flags=re.S).strip()
    return body

PATREON_PROFILE = "https://www.patreon.com/c/bfo_mantis"   # official Patreon page (site_config donate_url)

def music_group(site):
    # sameAs: every verified official profile (content/artist_links.json: Spotify, Apple Music, YouTube Music, YouTube,
    # Deezer, iHeartRadio) plus Instagram, TikTok and Patreon. The Discord invite is a server invite, not a profile, so it's left out.
    same = list(dict.fromkeys([x["url"] for x in artist_links()] + [INSTAGRAM, TIKTOK, PATREON_PROFILE]))
    return {"@type": "MusicGroup", "name": ARTIST, "url": site, "sameAs": same}

def site_verification_tags():
    """Search-engine ownership tags for the home page, from content/site_config.json (empty = none):
    google_site_verification -> google-site-verification, bing_site_verification -> msvalidate.01."""
    fp = ROOT / "content" / "site_config.json"
    cfg = json.loads(fp.read_text()) if fp.exists() else {}
    out = ""
    for key, name in (("google_site_verification", "google-site-verification"), ("bing_site_verification", "msvalidate.01")):
        tok = (cfg.get(key) or "").strip()
        if tok and re.fullmatch(r"[A-Za-z0-9_\-]{8,100}", tok):
            out += f'\n<meta name="{name}" content="{e(tok)}">'
        elif tok:
            print(f"site_config: {key} ignored (expected just the token, letters/digits/-/_)")
    return out

# Google image metadata (Search Console "Image metadata"): every image in JSON-LD is an ImageObject that says who made it,
# where its license/rights terms are (/rights/) and where to ask about licensing (/contact/).
def image_object(url, site, **extra):
    d = {"@type": "ImageObject", "contentUrl": url, "url": url, **extra}
    d.update({"creator": {"@type": "Organization", "name": ARTIST, "url": site},
              "license": site + "rights/", "acquireLicensePage": site + "contact/",
              "copyrightNotice": f"© {ARTIST}. All rights reserved.", "creditText": ARTIST})
    return d


def release_jsonld(r, site):
    url = f"{site}release/{r['slug']}/"
    d = {"@context": "https://schema.org", "@type": "MusicAlbum", "@id": url + "#release", "name": r["title"], "url": url,
         "byArtist": music_group(site), "datePublished": r["release_date"],
         "albumReleaseType": "https://schema.org/" + ("AlbumRelease" if r["type"] == "album" else "SingleRelease"),
         "albumProductionType": "https://schema.org/StudioAlbum",
         "numTracks": len(r["tracks"]),
         "track": {"@type": "ItemList", "numberOfItems": len(r["tracks"]), "itemListElement": [
             {"@type": "ListItem", "position": t["n"], "item": {"@type": "MusicRecording", "name": t["title"],
              **({"isrcCode": pub_isrc(t["isrc"])} if pub_isrc(t.get("isrc")) else {}), "byArtist": {"@type": "MusicGroup", "name": ARTIST}}}
             for t in r["tracks"]]}}
    if r.get("genre"): d["genre"] = r["genre"]
    if r.get("cover"):
        d["image"] = image_object(site + r["cover"]["jpg"], site,
                      width=r["cover"].get("width", 800), height=r["cover"].get("height", 800),
                      caption=f"Cover art for {r['title']} by {ARTIST}",
                      copyrightHolder={"@type": "Organization", "name": LABEL_NAME},
                      copyrightYear=int(r["release_date"][:4]))
    d["recordLabel"] = {"@type": "Organization", "name": r.get("label") or LABEL_NAME, "url": site, "@id": site.rstrip("/") + "/#label"}
    if r.get("blurb"): d["description"] = r["blurb"]
    d["copyrightHolder"] = {"@type": "Organization", "name": LABEL_NAME, "url": site, "@id": site.rstrip("/") + "/#label"}
    d["copyrightYear"] = int(r["release_date"][:4])
    # sameAs: one canonical URL per store (iTunes is the same Apple page as Apple Music; affiliate/tracking params
    # dropped where the URL works without them). The visible buttons keep the links exactly as listed.
    def canon(u):
        return u.split("?")[0].rstrip("/") if re.match(r"https://(music\.apple\.com|www\.amazon\.com)/", u) else u
    same = list(dict.fromkeys(canon(s["url"]) for s in r.get("store_links") or [] if s["name"] != "iTunes"))
    if same: d["sameAs"] = same
    return d

def article(phrase):
    """'a' or 'an' by sound: vowels, and numbers read with a leading vowel sound (8, 11, 18, 80-89, 800-899, 8000...)."""
    w = phrase.strip().split(" ")[0].split("-")[0]
    if w[:1].isdigit():
        d = "".join(ch for ch in w if ch.isdigit())
        n = int(d)
        lead = n
        while lead >= 1000: lead //= 1000          # 18,000 -> 18; 8,500,000 -> 8
        an = str(lead)[0] == "8" or lead in (11, 18)
    else:
        lw = w.lower()
        an = lw[:1] in "aeiou" and not lw.startswith(("uni", "use", "usu", "eu", "one"))
    return "an" if an else "a"

def short_blurb(b, limit=230):
    """Meta description from a blurb: whole sentences up to ~limit chars (always at least the first sentence)."""
    sents = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'])", b.strip())
    out = sents[0]
    for x in sents[1:]:
        if len(out) + 1 + len(x) > limit: break
        out += " " + x
    return out

def describe(r):
    if r.get("blurb"):
        return trim_desc(r["blurb"])
    n = len(r["tracks"])
    g = (r['genre'] + ' ' if r.get('genre') else '') + ('instrumental ' if r.get("category") == "instrumental" else '')
    body = f"{n}-track {g}album" if r["type"] == "album" else f"{g}single"
    kind = f"{article(body)} {body}"
    s = f"{r['title']}, {kind} by {ARTIST}, released {r['release_date_display']}" + (f" on {r['label']}" if r.get("label") else "") + "."
    stores = [x["name"] for x in r.get("store_links") or []]
    if stores:
        s += " Listen on " + ", ".join(stores[:3]) + (" and more." if len(stores) > 3 else ".")
    elif r.get("listen_url"):
        s += " Listen now."
    return s

# ---------------------------------------------------------------- pages
def build_home(releases, site, today, v, has_about, about, donate_url=None, signup_url=None):
    root = ""
    albums = [r for r in releases if r["type"] == "album"]
    singles = [r for r in releases if r["type"] == "single"]
    ntr = sum(len(r["tracks"]) for r in releases)
    n_songs, n_instr = track_counts(releases)
    genres = []
    for r in releases:
        if r.get("genre") and r["genre"] not in genres: genres.append(r["genre"])
    desc = (f"Songs and instrumentals by {ARTIST}: {len(albums)} albums and {len(singles)} singles"
            f" ({', '.join(genres[:5])}{' and more' if len(genres) > 5 else ''}), released on bfo.mantis Records.")
    latest = releases[0]
    up, hid_up, hid_rel = updown(latest, today)
    latest_out_label = upcoming_span(up, "Out " + short_date(latest["release_date"]))
    ld = {"@context": "https://schema.org", **music_group(site),
          "album": [{"@type": "MusicAlbum", "name": r["title"], "url": f"{site}release/{r['slug']}/", "datePublished": r["release_date"]} for r in releases]}
    hd = head(root, title=f"{ARTIST} — Songs & Instrumentals", desc=desc, url=site, og_image=site + "assets/img/og/home.jpg",
              og_alt=f"{ARTIST} wordmark over a collage of cover art", og_type="music.musician" if False else "website",
              css_v=v["css"], jsonld=[ld, record_org(site)], crumbs=[("Home", site)],
              extra=site_verification_tags() + f'\n<link rel="preload" as="image" href="assets/img/hero-1600.webp" media="(min-width: 601px)" fetchpriority="high">'
                    f'\n<link rel="preload" as="image" href="assets/img/hero-800.webp" media="(max-width: 600px)" fetchpriority="high">')
    cat_sections = cat_sections_html(root, releases, today)
    # "Play this now": the newest release that is already out and has previews (else the newest with previews)
    with_pv = [r for r in releases if any(t.get("preview") for t in r["tracks"])]
    out_now = [r for r in with_pv if date.fromisoformat(r["release_date"]) <= today]
    feat = max(out_now or with_pv, key=lambda r: r["release_date"]) if with_pv else None
    featured = ""
    if feat:
        # "Latest release" only when the featured release really is the newest one out; otherwise "Featured"
        newest_out = max((r for r in releases if date.fromisoformat(r["release_date"]) <= today), key=lambda r: r["release_date"], default=None)
        flabel = "Latest release" if newest_out is None or newest_out["slug"] == feat["slug"] else "Featured"
        # The hero card shows releases[0] and app.js flips it from "Out <date>" to "Latest release" on its release day.
        # If that newer release isn't the featured one, this label must flip to "Featured" on the same day, so the
        # homepage never calls two different songs "Latest release" (e.g. a page built before the date and viewed after).
        swap_on = latest["release_date"] if (up and latest["slug"] != feat["slug"] and flabel == "Latest release") else None
        if swap_on:
            flabel_html = (f'<span class="js-upcoming"{hid_up}>Latest release</span><span class="js-released"{hid_rel}>Featured</span>')
        else:
            flabel_html = flabel
        pm, _ = preview_main(root, feat, "Play latest" if flabel == "Latest release" and not swap_on else "Play preview")
        shown = [t for t in feat["tracks"] if t.get("preview")][:5]
        ftracks = "".join(f'<li>{pv_button(root, feat, t)}<span class="n">{t["n"]}</span><span class="pv-bar" aria-hidden="true"><span></span></span>'
                          f'<span class="tt">{e(t["title"])}</span></li>' for t in shown)
        nmore = len(feat["tracks"]) - len(shown)
        fkind = "Album" if feat["type"] == "album" else "Single"
        featured = f'''
  <section id="featured" class="section featured" aria-labelledby="featured-title">
    <div class="section-head"><h2 id="featured-title">Play this now</h2><a class="count" href="release/{feat["slug"]}/">Open release</a></div>
    <div class="feat" data-slug="{feat["slug"]}">
      <a class="feat-art" href="release/{feat["slug"]}/" tabindex="-1" aria-hidden="true">{picture(root, feat, "(max-width: 600px) 38vw, 260px", alt="")}</a>
      <div class="feat-body">
        <p class="eyebrow"{f' data-date="{swap_on}"' if swap_on else ""}>{flabel_html} · {fkind}{(" · " + e(feat["genre"])) if feat.get("genre") else ""}</p>
        <h3 class="feat-title"><a href="release/{feat["slug"]}/">{e(feat["title"])}</a></h3>
        {f'<p class="feat-blurb">{e(short_blurb(feat["blurb"]))}</p>' if feat.get("blurb") else ""}
        {pm}
        <ol class="tracks feat-tracks">{ftracks}</ol>
        {f'<p class="feat-more"><a href="release/{feat["slug"]}/">All {len(feat["tracks"])} tracks<span aria-hidden="true"> →</span></a></p>' if nmore > 0 else ""}
      </div>
    </div>
  </section>'''
    tms = testimonials(releases)[:3]
    listeners_strip = (f'''
  <section class="section listeners listeners-home" aria-labelledby="tmh-title">
    <div class="section-head"><h2 id="tmh-title">Listeners say</h2><a class="count" href="community/#listeners">More from listeners</a></div>
    <ul class="tm-list">{"".join(testimonial_card(root, t) for t in tms)}</ul>
  </section>''' if tms else "")
    about_sec = (f'''
  <section id="about" class="section about" aria-labelledby="about-title">
    <div class="section-head"><h2 id="about-title">About</h2></div>
    <div class="about-body">{about}</div>
  </section>''' if has_about else "")
    page = f'''{hd}
<body class="home">
{topbar(root, has_about, home=True)}

<main id="main">
  <section class="hero" aria-labelledby="hero-title">
    <picture class="hero-bg" aria-hidden="true">
      <source media="(max-width: 600px)" type="image/webp" srcset="assets/img/hero-800.webp">
      <source media="(max-width: 600px)" srcset="assets/img/hero-800.jpg">
      <source type="image/webp" srcset="assets/img/hero-1600.webp">
      <img src="assets/img/hero-1600.jpg" alt="" width="1600" height="900" fetchpriority="high" decoding="async">
    </picture>
    <div class="hero-inner">
      <p class="eyebrow">Artist · bfo.mantis Records</p>
      <h1 id="hero-title">bfo<span>.</span>mantis</h1>
      <p class="hero-meta"><span>{n_songs} songs · {n_instr} instrumentals · {len(releases)} releases</span>
        <a class="artist-link" href="{YTM_ARTIST}" target="_blank" rel="noopener">YouTube Music{EXT}{NT}</a>
        <a class="artist-link" href="{YT_CHANNEL}" target="_blank" rel="noopener">YouTube (videos){EXT}{NT}</a></p>
      <a class="hero-latest" href="release/{latest['slug']}/" data-date="{latest['release_date']}">
        {picture(root, latest, "84px", eager=True, alt="")}
        <span class="hl-text"><span class="k"><span class="js-released"{hid_rel}>Latest release</span>{latest_out_label}</span>
        <span class="t">{e(latest['title'])}</span>
        <span class="s">{'Album' if latest['type'] == 'album' else 'Single'}{(' · ' + e(latest['genre'])) if latest.get('genre') else ''}</span></span>
        <svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 6l6 6-6 6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>
      </a>
    </div>
  </section>
  {milestones_html(root, releases, "home")}
  <div class="start-row"><p class="start-cta"><a href="start/" data-gc="event/start/home"><span class="k">New here?</span> <strong>Start here</strong> with ten tracks that make the case<span aria-hidden="true"> →</span></a></p>{queue_button("", releases, "home", "q-home")}</div>
{featured}{listeners_strip}
{cat_sections}{about_sec}

  <section id="support" class="section support" aria-labelledby="support-title">
    <div class="section-head"><h2 id="support-title">Support bfo.mantis</h2></div>
    <p class="support-line">{"bfo.mantis is a small independent artist. Support the next release directly on Patreon." if donate_url else "bfo.mantis is a small independent artist. Direct support is coming soon."}</p>
    {buy_html(donate_url, "Support on Patreon" if donate_url else "Support the next release", "donate-soon", "event/donate")}
    {help_link(root)}
    {f'<p class="dc-cta"><a href="{e(DISCORD)}" target="_blank" rel="noopener" data-gc="event/discord/home">{DISCORD_ICON}<span><strong>Join the Discord</strong> <span class="k">Talk with other fans of bfo.mantis</span></span><span aria-hidden="true" class="arr">→</span>{NT}</a></p>' if DISCORD else ""}
    {follow_block("home")}
    <div class="cta-grid">{lounge_cta(root, "home")}{signup_html(signup_url, "home-su")}</div>
  </section>
</main>

{footer(root, v["js"])}'''
    (ROOT / "index.html").write_text(page)

def merch_teaser(root, slug):
    c = next((c for c in load_merch_collections() if c.get("release") == slug), None)
    if not c: return ""
    if not SHOW_SOON and not any(it.get("buy_url") for it in c.get("items") or []): return ""
    n = len(c.get("items") or [])
    return (f'<p class="merch-teaser"><span class="soon-tag">Merch: coming soon</span> '
            f'<a href="{root}merch/#{e(c["id"])}">See the {e(c["title"])} ({n} items)<span aria-hidden="true"> →</span></a></p>')



_LYRICS_CACHE = {}


def approved_lyrics_html(isrc, lyrics_file):
    """Server-render lyrics only for the 32 Zach-approved song pages. Uses the published, already-redacted
    lyrics JSON (same source as the JS path). Redaction tokens become empty .rbar spans, with no hidden text.
    Unapproved tracks return None and stay on the existing JS fetch."""
    if not isrc or not lyrics_file or isrc not in (SONGS or {}):
        return None
    if lyrics_file not in _LYRICS_CACHE:
        fp = ROOT / lyrics_file
        _LYRICS_CACHE[lyrics_file] = json.loads(fp.read_text()) if fp.exists() else {}
    v = _LYRICS_CACHE[lyrics_file].get(isrc)
    if v is None:
        return None
    if isinstance(v, str):
        return e(v)
    parts = []
    for i, line in enumerate(v):
        if i:
            parts.append("\n")
        if isinstance(line, str):
            parts.append(e(line))
            continue
        whole = len(line) == 1 and isinstance(line[0], dict)
        for part in line:
            if isinstance(part, str):
                parts.append(e(part))
            else:
                n = part.get("r") if isinstance(part, dict) else 8
                try:
                    n = int(n)
                except (TypeError, ValueError):
                    n = 8
                n = max(1, min(64, n))
                cls = "rbar rbar-line" if whole else "rbar"
                parts.append(f'<span class="{cls}" role="img" aria-label="redacted" style="--n:{n}"></span>')
    return "".join(parts)


def track_about_block(t, release_blurb=None):
    """Uniform expanded-track about block: green 'More about this track' heading, then the
    italic short blurb (and, if present, the approved in-depth paragraph). Empty if the
    track has no approved blurb or in-depth text — never an empty heading."""
    blurb = t.get("blurb") or release_blurb
    depth = t.get("blurb_in_depth")
    if depth and blurb and depth == blurb:
        depth = None
    if not blurb and not depth:
        return ""
    body = (f"<p>{e(blurb)}</p>" if blurb else "") + (f"<p>{e(depth)}</p>" if depth else "")
    return f'<div class="tdepth"><p class="tdepth-k">More about this track</p>{body}</div>'


def build_release(releases, i, site, today, v, has_about):
    r = releases[i]
    root = "../../"
    url = f"{site}release/{r['slug']}/"
    up, hid_up, hid_rel = updown(r, today)
    desc = describe(r)
    kind = "Album" if r["type"] == "album" else "Single"
    og_img = site + f"assets/img/og/{r['slug']}.jpg" if r.get("cover") else site + "assets/img/og/home.jpg"
    extra = f'\n<meta property="music:release_date" content="{r["release_date"]}">'
    hd = head(root, title=f"{r['title']} — {ARTIST}", desc=desc, url=url, og_image=og_img,
              og_alt=f"Cover art for {r['title']} by {ARTIST}", og_type="music.album" if r["type"] == "album" else "music.song",
              extra=extra, css_v=v["css"], jsonld=[release_jsonld(r, site), record_org(site)], crumbs=[("Home", site), ("Releases", site + "release/"), (r["title"], url)])
    # Direct store buttons (content/store_links.json). The first PRIMARY ones are always shown; if 2+ more remain they sit
    # behind a "More" toggle (shown by default without JS). HyperFollow only appears as a fallback for a release that has
    # no direct links yet.
    listen = ""
    stores = r.get("store_links") or []
    if stores:
        PRIMARY = ("Spotify", "Apple Music", "YouTube Music", "Amazon Music")
        extra = [x for x in stores if x["name"] not in PRIMARY]
        if len(extra) < 2 or len(extra) == len(stores): extra = []   # a single extra (or nothing primary) is shown inline
        main_ = [x for x in stores if x not in extra]
        li = lambda s_, cls="": (f'<li{cls}><a class="store" href="{e(s_["url"])}" target="_blank" rel="noopener">'
                                 f'{e(s_["name"])}{EXT}{NT}</a></li>')
        more_btn = (f'<li class="more-li"><button type="button" class="store store-more" aria-expanded="false" aria-controls="stores-{r["slug"]}">'
                    f'More<span class="more-n"> ({len(extra)})</span></button></li>') if extra else ""
        listen = (f'<div class="stores"><p class="stores-label" id="stores-label">Listen on</p>'
                  f'<ul class="store-row" id="stores-{r["slug"]}" aria-labelledby="stores-label"{" data-collapsed" if extra else ""}>'
                  + "".join(li(x) for x in main_) + "".join(li(x, ' class="store-extra"') for x in extra) + more_btn + "</ul></div>")
    elif r.get("listen_url"):
        listen = (f'<a class="btn" href="{e(r["listen_url"])}" target="_blank" rel="noopener" data-gc="{presave_event(r, up)}">'
                  f'<svg viewBox="0 0 24 24" aria-hidden="true" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>'
                  # "Listen" once the release date has passed; "Pre-save / listen" only while it's upcoming (app.js flips these on the day)
                  f'<span class="js-released"{hid_rel}>Listen</span>{upcoming_span(up, 'Pre-save / listen')}{NT}</a>')
    else:
        listen = soon_label(r, up, hid_up)
    tracks = []
    pv_btn = lambda t: pv_button(root, r, t)
    def tyt(t):
        a = [(t[k], lab, aria) for k, lab, aria in (("youtube_music_url", "YT Music", "YouTube Music"), ("youtube_url", "YouTube", "YouTube"), ("visualizer_url", "Official visualizer", "YouTube (official visualizer)")) if t.get(k)]
        return ("" if not a else '<span class="tyt">' + "".join(
            f'<a href="{e(u)}" target="_blank" rel="noopener" aria-label="{e(t["title"])} on {aria} (opens in a new tab)">{lab}</a>' for u, lab, aria in a) + "</span>")
    for t in r["tracks"]:
        bar = '<span class="pv-bar" aria-hidden="true"><span></span></span>' if t.get("preview") else ""
        if t["lyrics"] == "lyrics" and r.get("lyrics_file"):
            tracks.append(f'<li class="has-lyrics" id="t{t["n"]}">{pv_btn(t)}<span class="n">{t["n"]}</span>{bar}<details{(" data-isrc=\"" + e(t["isrc"]) + "\"") if pub_isrc(t.get("isrc")) else ""}>'
                          f'<summary><span class="tt">{e(t["title"])}</span><span class="ltag" aria-hidden="true">Lyrics</span>'
                          f'<span class="sr-only"> — show lyrics</span></summary>'
                          + track_about_block(t)
                          + f'<div class="lyrics" aria-live="polite">{approved_lyrics_html(t.get("isrc"), r.get("lyrics_file")) or "Loading lyrics…"}</div>'
                          f'<p class="lcopy">&copy; {r["release_date"][:4]} {LABEL_NAME}. All rights reserved.</p></details>'
                          # links sit outside <summary> (no interactive content inside the disclosure's toggle)
                          + (f'<span class="tlinks">{song_link(root, t["isrc"], t["title"])}{tyt(t)}</span>' if (tyt(t) or SONGS.get(t["isrc"])) else "") + '</li>')
        else:
            tag = (' <span class="itag">Instrumental</span>' if t["lyrics"] == "instrumental"
                   else ' <span class="itag itag-pending">Lyrics coming soon</span>' if t["lyrics"] == "pending" else "")
            about = track_about_block(t)
            if about:
                # Instrumental / no-lyrics track: same heading + italic blurb as vocal expanders (no lyrics block).
                tracks.append(f'<li class="has-blurb" id="t{t["n"]}">{pv_btn(t)}<span class="n">{t["n"]}</span>{bar}<div class="tcol">'
                              f'<span class="tt">{e(t["title"])}{tag}{tyt(t)}</span>{about}</div></li>')
            else:
                tracks.append(f'<li id="t{t["n"]}">{pv_btn(t)}<span class="n">{t["n"]}</span>{bar}<span class="tt">{e(t["title"])}{tag}{tyt(t)}</span></li>')
    preview_bar, first = preview_main(root, r)
    n = len(r["tracks"])
    facts = (f'<li><span><span class="js-released"{hid_rel}>Released</span>{upcoming_span(up, 'Release date:')}</span> <time datetime="{r["release_date"]}">{e(r["release_date_display"])}</time></li>'
             + (f'<li><span>Genre</span> {genre_link(root, r["genre"])}</li>' if r.get("genre") else "")
             + f'<li>{n} track{"s" if n != 1 else ""}</li>'
             + ('<li class="fact-instr">Instrumental</li>' if r.get("category") == "instrumental" else "")
             + (f'<li><span>Label</span> {e(r["label"])}</li>' if r.get("label") else ""))
    # previous = older release, next = newer release (list is newest first)
    def pager_link(x, rel, label):
        if not x: return '<span class="pager-gap" aria-hidden="true"></span>'
        return (f'<a class="pager-link pager-{rel}" href="{root}release/{x["slug"]}/" rel="{rel}">'
                f'{picture(root, x, "64px", alt="")}<span class="pl-text"><span class="pl-k">{label}</span>'
                f'<span class="pl-t">{e(x["title"])}</span><span class="pl-s">{"Album" if x["type"] == "album" else "Single"} · {short_date(x["release_date"])}</span></span></a>')
    older = releases[i + 1] if i + 1 < len(releases) else None
    newer = releases[i - 1] if i > 0 else None
    # "You might also like": scored by series, genre, category and date proximity (see related())
    cat = r.get("category", "vocal"); anchor = cat_anchor(r)
    more = related(releases, r)
    more_label = "songs" if cat == "vocal" else "instrumentals"
    more_html = (f'''
  <section class="section more" aria-labelledby="more-title">
    <div class="section-head"><h2 id="more-title">You might also like</h2>
      <a class="count" href="{root}#{anchor}">See all</a></div>
    <ul class="grid grid-singles">{"".join(card(root, x, SINGLE_SIZES, today) for x in more)}</ul>
  </section>''' if more else "")
    bg = f' style="background-image:url(\'{root}{r["cover"]["jpg_small"]}\')"' if r.get("cover") else ""
    # Cover lightbox: the cover links to the 800px JPG (works without JS); app.js opens it in a modal <dialog> instead.
    cover_pic = picture(root, r, "(max-width: 820px) 92vw, 560px", eager=True, big=True)
    lightbox = ""
    if r.get("cover"):
        alt = f"Cover art for {r['title']} by {ARTIST}"
        cover_html = (f'<a class="cover-zoom" href="{root}{r["cover"]["jpg"]}" data-lightbox="lightbox" aria-haspopup="dialog">{cover_pic}'
                      f'<span class="zoom-hint" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg></span>'
                      f'<span class="sr-only"> (view full size)</span></a>')
        lightbox = (f'<dialog class="lightbox" id="lightbox" aria-labelledby="lb-title">'
                    f'<figure><img data-src="{root}{r["cover"]["jpg"]}" alt="{e(alt)}" width="800" height="800">'
                    f'<figcaption><span class="lb-t" id="lb-title">{e(r["title"])}</span>'
                    f'<span class="lb-d">{"Release date" } <time datetime="{r["release_date"]}">{e(r["release_date_display"])}</time></span>'
                    f'<span class="lb-c">Artwork &copy; {r["release_date"][:4]} {LABEL_NAME}. All rights reserved.</span></figcaption></figure>'
                    f'<button type="button" class="lb-close" aria-label="Close full-size cover"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/></svg></button>'
                    f'</dialog>')
    else:
        cover_html = cover_pic
    lyr = f' data-lyrics="{root}{r["lyrics_file"]}"' if r.get("lyrics_file") else ""
    page = f'''{hd}
<body class="release-page">
{topbar(root, has_about)}
<main id="main">
  <div class="release-bg"{bg} aria-hidden="true"></div>
  <article class="release" data-slug="{r["slug"]}" data-date="{r["release_date"]}"{lyr}>
    <div class="cover-col"><div class="cover">{cover_html}</div>
      <p class="art-copy">Artwork &copy; {r["release_date"][:4]} {LABEL_NAME}. All rights reserved.</p></div>
    <div class="release-body">
      <a class="back" href="{root}#{anchor}"><span aria-hidden="true">←</span> All {more_label}</a>
      <p class="eyebrow">{kind}{upcoming_span(up, ' · Upcoming')}</p>
      <h1 style="--fit:{word_fit(r["title"]) or 1}">{e(r["title"])}</h1>
      <p class="by">{ARTIST}</p>{f'{chr(10)}      <p class="blurb">{e(r["blurb"])}</p>' if r.get("blurb") else ""}
      {diss_link_html(r["slug"], r["title"])}<ul class="facts">{facts}</ul>
      {preview_bar}
      <div class="listen">{listen}{buy_html(r.get("download_url"), "Download", "dl-soon", f"event/download/{r['slug']}")}
        {merch_teaser(root, r["slug"])}
        {f'<p class="lounge-note">{e(LOUNGE_CTA)} <a href="{e(MEMBERS)}" target="_blank" rel="noopener" data-gc="event/join/release">Join on Patreon<span aria-hidden="true"> →</span>{NT}</a> <a class="ln-more" href="{root}lounge/">About the Lounge</a></p>' if MEMBERS else f'<p class="lounge-note">{e(LOUNGE_CTA)} <a href="{root}lounge/">Join the Lounge<span aria-hidden="true"> →</span></a></p>'}
        {share_html(url, f"{r['title']} by {ARTIST}", r["slug"], "Share", "share-sm")}<a class="press-mini" href="{root}press/{r["slug"]}/">Press info</a></div>
      <h2 class="tracks-title">Tracklist</h2>
      <ol class="tracks">{"".join(tracks)}</ol>
    </div>
  </article>
  <nav class="pager" aria-label="Previous and next release">
    {pager_link(older, "prev", "Previous release")}
    {pager_link(newer, "next", "Next release")}
  </nav>{more_html}
</main>
{lightbox}

{footer(root, v["js"])}'''
    d = ROOT / "release" / r["slug"]; d.mkdir(parents=True, exist_ok=True)
    (d / "index.html").write_text(page)

def _counts_line(rs):
    nt = sum(len(r["tracks"]) for r in rs); ns, ni = track_counts(rs)
    parts = [f"{len(rs)} release{'s' if len(rs) != 1 else ''}", f"{nt} track{'s' if nt != 1 else ''}"]
    return parts, ns, ni

def build_genres(releases, site, today, v, has_about):
    groups = genre_groups(releases)
    gdir = ROOT / "genre"
    keep = {genre_slug(g) for g, _ in groups}
    if gdir.exists():   # drop pages for genres that no longer exist
        for d in gdir.iterdir():
            if d.is_dir() and d.name not in keep:
                for f in d.iterdir(): f.unlink()
                d.rmdir()
    # ---- one page per genre
    for g, rs in groups:
        root = "../../"; slug = genre_slug(g); url = f"{site}genre/{slug}/"
        parts, ns, ni = _counts_line(rs)
        mix = " · ".join(x for x in [f"{ns} song{'s' if ns != 1 else ''}" if ns else "", f"{ni} instrumental{'s' if ni != 1 else ''}" if ni else ""] if x)
        desc = (f"{g} music by {ARTIST}: {parts[0]} and {parts[1]} ({mix}), released on {LABEL_NAME}.")
        og = site + f"assets/img/og/genre-{slug}.jpg"
        ld = {"@context": "https://schema.org", "@type": "CollectionPage", "@id": url + "#page", "name": f"{g} — {ARTIST}", "url": url,
              "description": desc, "inLanguage": "en", "isPartOf": {"@type": "WebSite", "name": ARTIST, "url": site},
              "about": {"@type": "Thing", "name": g}, "genre": g,
              "breadcrumb": {"@type": "BreadcrumbList", "itemListElement": [
                  {"@type": "ListItem", "position": 1, "name": ARTIST, "item": site},
                  {"@type": "ListItem", "position": 2, "name": "Genres", "item": site + "genres/"},
                  {"@type": "ListItem", "position": 3, "name": g, "item": url}]},
              "mainEntity": {"@type": "ItemList", "numberOfItems": len(rs), "itemListElement": [
                  {"@type": "ListItem", "position": k + 1, "url": f"{site}release/{r['slug']}/",
                   "item": {"@type": "MusicAlbum", "name": r["title"], "url": f"{site}release/{r['slug']}/", "datePublished": r["release_date"],
                            "genre": g, "byArtist": {"@type": "MusicGroup", "name": ARTIST}}} for k, r in enumerate(rs)]}}
        hd = head(root, title=f"{g} — {ARTIST}", desc=desc, url=url, og_image=og,
                  og_alt=f"{g}: collage of {ARTIST} cover art", css_v=v["css"], jsonld=ld, crumbs=[("Home", site), ("Genres", site + "genres/"), (g, url)])
        page = f'''{hd}
<body class="genre-page">
{topbar(root, has_about, current="genres")}
<main id="main">
  <header class="section genre-head">
    <a class="back" href="{root}genres/"><span aria-hidden="true">←</span> All genres</a>
    <p class="eyebrow">Genre</p>
    <h1>{e(g)}</h1>
    <p class="genre-stats">{" · ".join(parts)}<span class="sep" aria-hidden="true"> · </span><span class="mix">{mix}</span></p>
  </header>{cat_sections_html(root, rs, today)}
</main>

{footer(root, v["js"])}'''
        d = gdir / slug; d.mkdir(parents=True, exist_ok=True)
        (d / "index.html").write_text(page)
    # ---- genres index
    root = "../"; url = site + "genres/"
    tiles = []
    for g, rs in groups:
        parts, ns, ni = _counts_line(rs)
        covers = [r for r in rs if r.get("cover")][:4]
        if len(covers) == 2: covers = [covers[0], covers[1], covers[1], covers[0]]   # checkerboard, always a full 2x2
        elif covers and len(covers) < 4: covers = (covers * 4)[:4]
        mosaic = "".join(f'<img src="{root}{r["cover"]["webp_small"]}" width="400" height="400" alt="" loading="lazy" decoding="async">' for r in covers)
        mix = " · ".join(x for x in [f"{ns} song{'s' if ns != 1 else ''}" if ns else "", f"{ni} instrumental{'s' if ni != 1 else ''}" if ni else ""] if x)
        tiles.append(f'''<li class="gcard"><a class="gcard-link" href="{genre_href(root, g)}">
        <div class="mosaic" aria-hidden="true">{mosaic}</div>
        <div class="ginfo"><h2 class="gname">{e(g).replace("/", "/<wbr>")}</h2><p class="sub">{" · ".join(parts)}</p><p class="sub mix">{mix}</p></div></a></li>''')
    nrel = sum(len(rs) for _, rs in groups); ntr = sum(len(r["tracks"]) for _, rs in groups for r in rs)
    desc = f"Browse {ARTIST} by genre: {', '.join(g for g, _ in groups)} — {nrel} releases and {ntr} tracks."
    ld = {"@context": "https://schema.org", "@type": "CollectionPage", "@id": url + "#page", "name": f"Genres — {ARTIST}", "url": url,
          "description": desc, "inLanguage": "en", "isPartOf": {"@type": "WebSite", "name": ARTIST, "url": site},
          "mainEntity": {"@type": "ItemList", "numberOfItems": len(groups), "itemListElement": [
              {"@type": "ListItem", "position": k + 1, "name": g, "url": f"{site}genre/{genre_slug(g)}/"} for k, (g, _) in enumerate(groups)]}}
    hd = head(root, title=f"Genres — {ARTIST}", desc=desc, url=url, og_image=site + "assets/img/og/home.jpg",
              og_alt=f"{ARTIST} wordmark over a collage of cover art", css_v=v["css"], jsonld=ld, crumbs=[("Home", site), ("Genres", url)])
    page = f'''{hd}
<body class="genres-page">
{topbar(root, has_about, current="genres")}
<main id="main">
  <header class="section genre-head">
    <a class="back" href="{root}"><span aria-hidden="true">←</span> Home</a>
    <p class="eyebrow">Browse</p>
    <h1>Genres</h1>
    <p class="genre-stats">{len(groups)} genres · {nrel} releases · {ntr} tracks</p>
  </header>
  <section class="section genres-sec" aria-label="All genres">
    <ul class="ggrid">
      {"".join(tiles)}
    </ul>
  </section>
</main>

{footer(root, v["js"])}'''
    (ROOT / "genres").mkdir(exist_ok=True)
    (ROOT / "genres" / "index.html").write_text(page)
    return groups

LOUNGE_INTRO = "A home for the people who stand with bfo.mantis."
LOUNGE_ITEMS = [   # user-approved wording; no prices, tiers, perks beyond these, or member counts
    "Exclusive music: demos, unreleased tracks, and full downloads",
    "Behind-the-scenes posts, song stories, and early announcements",
    "A community space to talk with other fans and with bfo.mantis",
    "A free email sign-up for news and early access",
]

LOUNGE_INTRO_LIVE = ("A home for the people who stand with bfo.mantis. The Lounge is open now on Patreon: "
                     "the stories behind the songs, the history that feeds them, and a first listen at what\u2019s still in the forge.")
LOUNGE_TIERS = [   # mirrors the Patreon tiers; keep in step with patreon.com/c/bfo_mantis/membership
    ("Listener", "$1", "Release news and early announcements, straight from bfo.mantis. The first word when something new is coming."),
    ("Lounge Member", "$5", "The Lounge itself: song stories and the history behind them, lyric notes, early previews, "
                            "and the Lounge Member role in the Discord."),
    ("Inner Circle", "$15", "Everything in Lounge Member, plus demos and works in progress, a vote on what gets made next, "
                            "and your name in the supporters credits."),
]
LOUNGE_FOOT = "Billed monthly through Patreon. Cancel anytime."
CREDITS_PHRASE = "supporters credits"

HAS_SUPPORTERS = False   # set in main(): True once content/supporters.json has names

def tier_desc(root, d):
    """Tier description, with 'supporters credits' linked to the Supporters page (once it has names)."""
    if not (HAS_SUPPORTERS or SHOW_SOON): return e(d)
    a, sep, b = d.partition(CREDITS_PHRASE)
    return e(a) + (f'<a href="{root}supporters/">{e(sep)}</a>' + e(b) if sep else "")

def build_lounge(site, v, has_about, members_url=None, signup_url=None):
    if members_url: return build_lounge_live(site, v, has_about, members_url, signup_url)
    root = "../"; url = site + "lounge/"
    desc = f"Members Lounge (coming soon): {LOUNGE_INTRO} Exclusive music, behind-the-scenes posts, a fan community and a free email sign-up."
    ld = {"@context": "https://schema.org", "@type": "WebPage", "@id": url + "#page", "name": f"Members Lounge — {ARTIST}", "url": url,
          "description": desc, "inLanguage": "en", "isPartOf": {"@type": "WebSite", "name": ARTIST, "url": site},
          "about": music_group(site)}
    hd = head(root, title=f"Members Lounge — {ARTIST}", desc=desc, url=url, og_image=site + "assets/img/og/home.jpg",
              og_alt=f"{ARTIST} wordmark over a collage of cover art", css_v=v["css"], jsonld=ld)
    items = "".join(f'<li>{e(t)}</li>' for t in LOUNGE_ITEMS)
    page = f'''{hd}
<body class="lounge-page">
{topbar(root, has_about, current="lounge")}
<main id="main">
  <section class="section lounge" aria-labelledby="lounge-title">
    <a class="back" href="{root}"><span aria-hidden="true">←</span> Home</a>
    <p class="eyebrow">bfo.mantis</p>
    <div class="lounge-title"><h1 id="lounge-title">Members Lounge</h1><span class="soon-tag">Coming soon</span></div>
    <p class="lounge-intro">{e(LOUNGE_INTRO)}</p>
    <h2 class="lounge-sub">What members will get</h2>
    <ul class="perks">{items}</ul>
    {f'<p class="dc-note">{DISCORD_ICON}<span>The community space is open now on Discord.</span> <a href="{e(DISCORD)}" target="_blank" rel="noopener" data-gc="event/discord/lounge">Join the Discord<span aria-hidden="true"> →</span>{NT}</a></p>' if DISCORD else ""}
    {buy_html(members_url, "Join", "join-soon", "event/join")}
    {help_link(root)}
    {f'<div class="cta-grid lounge-signup">{signup_html(signup_url, "lounge-su")}</div>' if signup_html(signup_url, "lounge-su") else ""}
  </section>
</main>

{footer(root, v["js"])}'''
    (ROOT / "lounge").mkdir(exist_ok=True)
    (ROOT / "lounge" / "index.html").write_text(page)

def build_lounge_live(site, v, has_about, members_url, signup_url=None):
    root = "../"; url = site + "lounge/"
    desc = ("Members Lounge on Patreon: song stories, lyric notes, early previews and demos from bfo.mantis. "
            "Three tiers: Listener $1, Lounge Member $5 and Inner Circle $15 a month.")
    ld = {"@context": "https://schema.org", "@type": "WebPage", "@id": url + "#page", "name": f"Members Lounge — {ARTIST}", "url": url,
          "description": desc, "inLanguage": "en", "isPartOf": {"@type": "WebSite", "name": ARTIST, "url": site},
          "about": music_group(site)}
    hd = head(root, title=f"Members Lounge — {ARTIST}", desc=desc, url=url, og_image=site + "assets/img/og/home.jpg",
              og_alt=f"{ARTIST} wordmark over a collage of cover art", css_v=v["css"], jsonld=ld)
    tiers = "".join(
        f'<li class="tier{" tier-main" if i == 1 else ""}"><h3 class="tier-n">{e(n)}</h3>'
        f'<p class="tier-p"><strong>{e(pr)}</strong> <span>/ month</span></p><p class="tier-d">{tier_desc(root, d)}</p>'
        f'<a class="{"btn" if i == 1 else "btn-alt"} tier-btn" href="{e(members_url)}" target="_blank" rel="noopener" data-gc="event/join/lounge/{slug_(n)}">'
        f'Join<span class="sr-only"> as {e(n)}</span>{NT}</a></li>'
        for i, (n, pr, d) in enumerate(LOUNGE_TIERS))
    page = f'''{hd}
<body class="lounge-page">
{topbar(root, has_about, current="lounge")}
<main id="main">
  <section class="section lounge" aria-labelledby="lounge-title">
    <a class="back" href="{root}"><span aria-hidden="true">←</span> Home</a>
    <p class="eyebrow">bfo.mantis</p>
    <div class="lounge-title"><h1 id="lounge-title">Members Lounge</h1><span class="live-tag">Open now on Patreon</span></div>
    <p class="lounge-intro">{e(LOUNGE_INTRO_LIVE)}</p>
    <h2 class="lounge-sub">Choose your tier</h2>
    <ul class="tiers">{tiers}</ul>
    <p class="tier-foot">{e(LOUNGE_FOOT)} <a href="{e(members_url)}" target="_blank" rel="noopener" data-gc="event/join/lounge">See the Lounge on Patreon<span aria-hidden="true"> →</span>{NT}</a></p>
    <p class="lounge-sample-cta"><a class="btn-alt" href="{root}lounge/sample/" data-gc="event/lounge/sample">See a sample<span aria-hidden="true"> →</span></a> <span>A look inside: the opening of a members-only piece and what else is coming.</span></p>
    {f'<p class="tier-foot tier-credits"><a href="{root}supporters/">Meet the Inner Circle in the supporters credits<span aria-hidden="true"> →</span></a></p>' if (HAS_SUPPORTERS or SHOW_SOON) else ""}
    {f'<p class="dc-note">{DISCORD_ICON}<span>The community space is open to everyone on Discord.</span> <a href="{e(DISCORD)}" target="_blank" rel="noopener" data-gc="event/discord/lounge">Join the Discord<span aria-hidden="true"> →</span>{NT}</a></p>' if DISCORD else ""}
    {help_link(root)}
    {f'<div class="cta-grid lounge-signup">{signup_html(signup_url, "lounge-su")}</div>' if signup_html(signup_url, "lounge-su") else ""}
  </section>
</main>

{footer(root, v["js"])}'''
    (ROOT / "lounge").mkdir(exist_ok=True)
    (ROOT / "lounge" / "index.html").write_text(page)

SAMPLE_TITLE = "Inside the Lounge"
SAMPLE_INTRO = ("A look at what members get. Below is the opening of a members-only piece; the rest lives in the Lounge on Patreon, "
                "along with the other kinds of posts on the way.")
SAMPLE_EXAMPLES = [   # descriptions of content types only: no invented quotes, titles or facts
    ("Lyric notes", "Lounge Member and up", "Notes on the lyrics of a song: the references, the word choices and what sits underneath the lines."),
    ("Early previews", "Lounge Member and up", "A first listen at new music before it reaches the stores."),
    ("Demos and works in progress", "Inner Circle", "Rough demos and songs still in the forge, before they\u2019re finished, plus a vote on what gets made next."),
]
DISS_LINE = "Full texts are for Lounge Member and Inner Circle members on Patreon."

def load_dissertations():
    """content/dissertations.json -> [(title, description, tier, live_url_or_None)]. Titles and descriptions only."""
    fp = ROOT / "content" / "dissertations.json"
    out = []
    for x in (json.loads(fp.read_text()).get("dissertations") or []) if fp.exists() else []:
        t, dsc = (x.get("title") or "").strip(), (x.get("description") or "").strip()
        if not t: continue
        u = x.get("patreon_url")
        ok = isinstance(u, str) and re.match(r"^https://(www\.)?patreon\.com/", u)
        if u and not ok: print(f"dissertations.json: patreon_url for {t!r} ignored (must be an https://www.patreon.com/ link)")
        out.append((t, dsc, (x.get("tier") or "Lounge Member and up").strip(), u if (ok and x.get("status") == "live") else None))
    return out

DISS_LINK_LABEL = "Read the dissertation (members only)"   # user-approved wording (Oct 24, 2026)

def dissertation_links(release_slugs=None, song_slugs=None):
    """content/dissertations.json -> ({release slug: (title, patreon_url)}, {song slug: (title, patreon_url)})
    for entries that are status 'live' with a valid patreon_url. "releases" lists release pages; optional "songs"
    lists song pages (song/<slug>/). A song-page link is used on that song page only and does not replace a
    release-page link. Links only, never text."""
    fp = ROOT / "content" / "dissertations.json"
    out, songs_out = {}, {}
    for x in (json.loads(fp.read_text()).get("dissertations") or []) if fp.exists() else []:
        u = x.get("patreon_url")
        if x.get("status") != "live" or not (isinstance(u, str) and re.match(r"^https://(www\.)?patreon\.com/", u)): continue
        title = (x.get("title") or "").strip()
        for s in x.get("releases") or []:
            if release_slugs is not None and s not in release_slugs:
                print(f"dissertations.json: release {s!r} for {title!r} not found; no link added"); continue
            if s in out: print(f"dissertations.json: {s!r} already has a dissertation link; keeping the first"); continue
            out[s] = (title, u)
        for s in x.get("songs") or []:
            if not (isinstance(s, str) and re.match(r"^[a-z0-9-]+$", s)):
                print(f"dissertations.json: song {s!r} for {title!r} ignored (bad slug)"); continue
            if song_slugs is not None and s not in song_slugs:
                print(f"dissertations.json: song {s!r} for {title!r} not found; no link added"); continue
            if s in songs_out: print(f"dissertations.json: song {s!r} already has a dissertation link; keeping the first"); continue
            songs_out[s] = (title, u)
    return out, songs_out

def lib_link_a(slug, *, kind="release"):
    pub = (SONG_LIB_LINKS if kind == "song" else LIB_LINKS).get(slug)
    if not pub: return ""
    return (f'<a class="btn-alt" href="../../library/{e(pub[0])}/" '
            f'aria-label="{e(f"{pub[2]}: {pub[1]}")}" data-gc="event/library/{kind}/{e(slug)}">{e(pub[2])}</a>')

def diss_link_html(slug, title, *, song_slug=None, song_title=None):
    """Release-page links use the release slug. Song pages may override with a song-specific
    dissertation and/or thesis; otherwise they inherit the release links."""
    if song_slug and (song_slug in SONG_DISS_LINKS or song_slug in SONG_LIB_LINKS):
        hit = SONG_DISS_LINKS.get(song_slug)
        pub = lib_link_a(song_slug, kind="song")
        use_slug, use_title, kind = song_slug, (song_title or title), "song"
    else:
        hit = DISS_LINKS.get(slug)
        pub = lib_link_a(slug)
        use_slug, use_title, kind = slug, title, "release"
    if not hit:
        return f'<p class="diss-link">{pub}</p>' if pub else ""
    if pub: pub = " " + pub   # public thesis/essay link sits right after the members-only link
    return (f'<p class="diss-link"><a class="btn-alt" href="{e(hit[1])}" target="_blank" rel="noopener" '
            f'aria-label="{e(f"{DISS_LINK_LABEL}: {use_title}, on Patreon (opens in a new tab)")}" '
            f'data-gc="event/dissertation/{kind}/{e(use_slug)}">{DISS_LINK_LABEL}{NT}</a>{pub}</p>')

DISS_LINKS = {}   # set in main()
SONG_DISS_LINKS = {}   # song slug -> (title, patreon_url); set in main()

# ---- Public library: essays approved for free, full-text publication on the site (content/library.json) ----
LIB_LINKS = {}   # release slug -> (essay slug, title, label); set in main()
SONG_LIB_LINKS = {}   # song slug -> (essay slug, title, label); set in main()

def load_library():
    fp = ROOT / "content" / "library.json"
    out = []
    for x in (json.loads(fp.read_text()).get("essays") or []) if fp.exists() else []:
        sl, t, f = (x.get("slug") or "").strip(), (x.get("title") or "").strip(), (x.get("file") or "").strip()
        if not (sl and t and f and re.match(r"^[a-z0-9-]+$", sl)): continue
        song = (x.get("song") or "").strip() or None
        if song and not re.match(r"^[a-z0-9-]+$", song):
            print(f"library.json: song {song!r} for {sl!r} ignored (bad slug)"); song = None
        out.append({"slug": sl, "title": t, "description": (x.get("description") or "").strip(),
                    "file": ROOT / "content" / f, "release": x.get("release"),
                    "song": song,
                    "release_label": (x.get("release_label") or "Read the dissertation").strip(), "omit": list(x.get("omit") or []),
                    "short_title": (x.get("short_title") or "").strip() or None,
                    "members_link": x.get("members_link") if isinstance((x.get("members_link") or {}).get("url"), str)
                                    and re.match(r"^https://(www\.)?patreon\.com/", x["members_link"]["url"]) else None})
    return out

def _md_inline(t):
    t = e(t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"(?<![*\w])\*(?!\s)(.+?)(?<!\s)\*(?![*\w])", r"<em>\1</em>", t)
    return t

def md_to_html(src):
    """Minimal, faithful markdown: # / ### headings, paragraphs, - bullet lists, **bold**, *italic*. No wording changes."""
    out, para, items = [], [], []
    def flush():
        if para: out.append(f"<p>{_md_inline(' '.join(para))}</p>"); para.clear()
        if items: out.append("<ul>" + "".join(f"<li>{_md_inline(i)}</li>" for i in items) + "</ul>"); items.clear()
    h1 = None
    for line in src.splitlines():
        ln = line.strip()
        if not ln: flush(); continue
        m = re.match(r"^(#{1,6})\s+(.*)$", ln)
        if m:
            flush(); lvl = len(m.group(1))
            if lvl == 1 and h1 is None: h1 = m.group(2); continue
            out.append(f"<h{max(lvl, 2)}>{_md_inline(m.group(2))}</h{max(lvl, 2)}>"); continue
        if ln.startswith("- "):
            if para: flush()
            items.append(ln[2:]); continue
        if items: flush()
        para.append(ln)
    flush()
    return h1, "\n      ".join(out)

LIB_CSS = ('\n<style>.library .lib-list{list-style:none;padding:0;margin:0;display:grid;gap:18px;max-width:72ch}'
           '.library .lib-item{border:1px solid rgba(255,255,255,.1);border-radius:14px;padding:18px 20px}'
           '.library .lib-item h2{margin:0 0 6px;font-size:clamp(1.05rem,2vw,1.3rem);line-height:1.3}'
           '.library .lib-item h2 a{color:var(--text);text-decoration:none}.library .lib-item h2 a:hover{color:var(--accent)}'
           '.library .lib-item p{margin:0;color:#d4d3de}.library .lib-members{margin-top:clamp(30px,5vw,48px)}'
           '.essay h1{font-size:clamp(1.6rem,4vw,2.6rem);line-height:1.15;max-width:30ch;margin:0 0 14px}'
           '.essay .essay-rel{margin:0 0 clamp(24px,4vw,38px);color:var(--muted)}.essay .essay-rel a{color:var(--accent)}'
           '.essay-body{max-width:68ch;color:#d4d3de;line-height:1.7;font-size:1.04rem}'
           '.essay-body p{margin:0 0 1.1em}.essay-body h2,.essay-body h3{color:var(--text);font-size:clamp(1.1rem,2.2vw,1.35rem);line-height:1.3;margin:1.8em 0 .6em}'
           '.library .lib-read-first .lib-read-first-label{margin:0 0 6px;color:var(--accent)}'
           '.essay-body ul{margin:0 0 1.2em;padding-left:1.2em}.essay-body li{margin:0 0 .7em}.essay-body strong,.essay-body em{color:var(--text)}</style>')

LIB_TITLE = "Library"
LIB_LINE = "Essays and dissertations on bfo.mantis songs, free to read."
# Cross-links between the free Library and the members-only dissertations (Lounge sample page)
LIB_TO_LOUNGE = "See the members-only dissertations in the Lounge"
LIB_TO_LOUNGE_LINE = "More dissertations are members-only. " + "Full texts are for Lounge Member and Inner Circle members on Patreon."
LIB_FROM_LOUNGE = "Read the free essays and theses in the Library"

def _shift_headings(body):
    """Essay bodies sit under the page h1: lift the top heading level used in the text to h2 (### -> h2, #### -> h3...)."""
    lv = [int(x) for x in re.findall(r"<h([2-6])>", body)]
    if not lv or min(lv) == 2: return body
    d = min(lv) - 2
    return re.sub(r"<(/?)h([2-6])>", lambda m: f"<{m.group(1)}h{int(m.group(2)) - d}>", body)

# ---- bfo.mantis Manifesto: public, at the top of the Library as "Read First" (Zach, Dec 25, 2026) ----
# Source: content/library/manifesto.txt, rendered verbatim. Blank lines separate paragraphs; a single
# newline inside a paragraph (Markdown hard line break, two trailing spaces) becomes a visible <br>.
MANIFESTO_FILE = ROOT / "content" / "library" / "manifesto.txt"
MANIFESTO_SLUG = "manifesto"
MANIFESTO_LABEL = "Read First"

def load_manifesto():
    if not MANIFESTO_FILE.exists(): return None
    src = MANIFESTO_FILE.read_text(encoding="utf-8").replace("\r\n", "\n").strip("\n")
    blocks = [b for b in re.split(r"\n[ \t]*\n", src) if b.strip()]
    if not blocks: return None
    title = blocks[0].strip()
    out = []
    for b in blocks[1:]:
        lines = [ln.rstrip() for ln in b.split("\n")]
        inner = "<br>\n      ".join(e(ln) for ln in lines)
        if len(lines) == 1 and re.match(r"^[IVXLC]+\.\s", lines[0].strip()):
            out.append(f"<h2>{inner}</h2>")
        else:
            out.append(f"<p>{inner}</p>")
    return {"title": title, "body": "\n      ".join(out)}

def build_library(releases, site, v, has_about):
    lib = load_library()
    if not lib: return []
    by_slug = {r["slug"]: r for r in releases}
    ogi = site + "assets/img/og/home.jpg"; oga = f"{ARTIST} wordmark over a collage of cover art"
    # index
    root = "../"; url = site + "library/"
    ld = {"@context": "https://schema.org", "@type": "CollectionPage", "@id": url + "#page", "name": f"{LIB_TITLE} — {ARTIST}", "url": url,
          "description": LIB_LINE, "inLanguage": "en", "isPartOf": {"@type": "WebSite", "name": ARTIST, "url": site}, "about": music_group(site)}
    hd = head(root, title=f"{LIB_TITLE} — {ARTIST}", desc=LIB_LINE, url=url, og_image=ogi, og_alt=oga, css_v=v["css"], jsonld=ld, extra=LIB_CSS, crumbs=[("Home", site), (LIB_TITLE, url)])
    li = "".join(f'<li class="lib-item"><h2><a href="{x["slug"]}/">{e(x["title"])}</a></h2>'
                 + (f'<p>{e(x["description"])}</p>' if x["description"] else "") + "</li>" for x in lib)
    mani = load_manifesto()
    if mani:   # "Read First" entry goes first, before the existing Library entries
        li = (f'<li class="lib-item lib-read-first"><p class="eyebrow lib-read-first-label">{MANIFESTO_LABEL}</p>'
              f'<h2><a href="{MANIFESTO_SLUG}/">{e(mani["title"])}</a></h2></li>') + li
    page = f'''{hd}
<body class="library-page">
{topbar(root, has_about, current="library")}
<main id="main">
  <section class="section library" aria-labelledby="lib-title">
    <a class="back" href="{root}"><span aria-hidden="true">←</span> Home</a>
    <p class="eyebrow">Free to read</p>
    <h1 id="lib-title">{LIB_TITLE}</h1>
    <p class="lounge-intro">{e(LIB_LINE)}</p>
    <ul class="lib-list">{li}</ul>
    {f'''<section class="lib-members" aria-labelledby="lib-members-t"><h2 class="lounge-sub" id="lib-members-t">Members-only dissertations</h2>
      <p class="ds-line">{e(LIB_TO_LOUNGE_LINE)}</p>
      <p class="tier-foot"><a href="{root}lounge/sample/#dissertations" data-gc="event/lounge/library">{e(LIB_TO_LOUNGE)}<span aria-hidden="true"> →</span></a></p></section>''' if load_dissertations() else ""}
  </section>
</main>

{footer(root, v["js"])}'''
    (ROOT / "library").mkdir(exist_ok=True)
    (ROOT / "library" / "index.html").write_text(page)
    urls = [url]
    for x in lib:
        src = x["file"].read_text()
        for o in x["omit"]:
            if o not in src: raise SystemExit(f"library.json: omit text for {x['slug']!r} not found in {x['file'].name}")
            src = src.replace(o, "")
        h1, body = md_to_html(src)
        body = _shift_headings(body)
        ml = x["members_link"]
        ml_html = (f'\n    <p class="essay-more" style="margin:clamp(24px,4vw,36px) 0 0"><a class="btn-alt" href="{e(ml["url"])}" target="_blank" rel="noopener" '
                   f'data-gc="event/dissertation/library/{e(x["slug"])}">{e(ml.get("label") or DISS_LINK_LABEL)}{NT}</a></p>') if ml else ""
        root = "../../"; u = f"{site}library/{x['slug']}/"
        rel = by_slug.get(x["release"])
        desc = x["description"] or x["title"]
        ld = {"@context": "https://schema.org", "@type": "Article", "@id": u + "#article", "headline": x["title"], "url": u,
              "description": desc, "inLanguage": "en", "isAccessibleForFree": True, "author": music_group(site),
              "isPartOf": {"@type": "WebSite", "name": ARTIST, "url": site}}
        short = x.get("short_title") or x["title"]
        r_og = (site + f"assets/img/og/{rel['slug']}.jpg", f"Cover art for {rel['title']} by {ARTIST}") if rel and rel.get("cover") else (ogi, oga)
        if rel and rel.get("cover"): ld["image"] = image_object(r_og[0], site)
        hd = head(root, title=f"{short} — {LIB_TITLE} — {ARTIST}", desc=desc, url=u, og_image=r_og[0], og_alt=r_og[1], og_type="article",
                  css_v=v["css"], jsonld=ld, extra=LIB_CSS, crumbs=[("Home", site), (LIB_TITLE, site + "library/"), (short, u)])
        song_html = ""
        if x.get("song"):
            stitle = next((t["title"] for r0 in releases for t in r0.get("tracks") or [] if SONGS.get(t.get("isrc")) == x["song"]), None)
            if stitle:
                song_html = f'<p class="essay-rel">On <a href="{root}song/{x["song"]}/">{e(stitle)}</a> by {ARTIST}</p>'
            elif rel:
                print(f"library.json: song {x['song']!r} for {x['slug']!r} has no song page; linking the release")
        rel_html = song_html or (f'<p class="essay-rel">On <a href="{root}release/{rel["slug"]}/">{e(rel["title"])}</a> by {ARTIST}</p>' if rel else "")
        page = f'''{hd}
<body class="library-page essay-page">
{topbar(root, has_about, current="library")}
<main id="main">
  <article class="section essay" aria-labelledby="essay-title">
    <a class="back" href="{root}library/"><span aria-hidden="true">←</span> Library</a>
    <p class="eyebrow">Library · Dissertation</p>
    <h1 id="essay-title">{e(x["title"])}</h1>
    {rel_html}
    <div class="essay-body">
      {body}
    </div>{ml_html}
  </article>
</main>

{footer(root, v["js"])}'''
        (ROOT / "library" / x["slug"]).mkdir(parents=True, exist_ok=True)
        (ROOT / "library" / x["slug"] / "index.html").write_text(page)
        urls.append(u)
    if mani:
        root = "../../"; u = f"{site}library/{MANIFESTO_SLUG}/"
        desc = f"{MANIFESTO_LABEL}: {mani['title']}"
        ld = {"@context": "https://schema.org", "@type": "Article", "@id": u + "#article", "headline": mani["title"], "url": u,
              "description": desc, "inLanguage": "en", "isAccessibleForFree": True, "author": music_group(site),
              "isPartOf": {"@type": "WebSite", "name": ARTIST, "url": site}}
        hd = head(root, title=f"{mani['title']} — {LIB_TITLE} — {ARTIST}", desc=desc, url=u, og_image=ogi, og_alt=oga, og_type="article",
                  css_v=v["css"], jsonld=ld, extra=LIB_CSS, crumbs=[("Home", site), (LIB_TITLE, site + "library/"), (MANIFESTO_LABEL, u)])
        page = f'''{hd}
<body class="library-page essay-page manifesto-page">
{topbar(root, has_about, current="library")}
<main id="main">
  <article class="section essay" aria-labelledby="essay-title">
    <a class="back" href="{root}library/"><span aria-hidden="true">←</span> Library</a>
    <p class="eyebrow">{LIB_TITLE} · {MANIFESTO_LABEL}</p>
    <h1 id="essay-title">{e(mani["title"])}</h1>
    <div class="essay-body manifesto-body">
      {mani["body"]}
    </div>
  </article>
</main>

{footer(root, v["js"])}'''
        (ROOT / "library" / MANIFESTO_SLUG).mkdir(parents=True, exist_ok=True)
        (ROOT / "library" / MANIFESTO_SLUG / "index.html").write_text(page)
        urls.append(u)
    return urls

def dissertations_html(root="../../"):
    ds = load_dissertations()
    if not ds: return ""
    li = "".join(
        f'<li class="ds-item"><p class="sx-k"><span class="sx-tier">{e(tier)}</span></p><h3 class="ds-t">{e(t)}</h3><p class="ds-d">{e(d)}</p>'
        + (f'<a class="btn-alt ds-btn" href="{e(u)}" target="_blank" rel="noopener" data-gc="event/dissertation/{i + 1}">Read on Patreon (members only){NT}</a>'
           if u else '<span class="soon-tag ds-soon">Coming soon to the Lounge</span>') + '</li>'
        for i, (t, d, tier, u) in enumerate(ds))
    lib = (f'<p class="tier-foot ds-lib"><a href="{root}library/" data-gc="event/library/lounge">{e(LIB_FROM_LOUNGE)}<span aria-hidden="true"> →</span></a></p>'
           if load_library() else "")
    return (f'<section class="ds" id="dissertations" aria-labelledby="ds-title"><h2 class="lounge-sub" id="ds-title">The dissertations</h2>'
            f'<p class="ds-line">{e(DISS_LINE)}</p><ol class="ds-list">{li}</ol>{lib}</section>')

SAMPLE_EXCERPT_MAX_WORDS = 200   # teaser only; the build refuses a longer excerpt

def build_lounge_sample(releases, site, v, has_about):
    fp = ROOT / "content" / "lounge_sample.json"
    if not fp.exists(): return
    f = json.loads(fp.read_text())["feature"]
    nw = sum(len(x.split()) for x in f["excerpt"])
    if nw > SAMPLE_EXCERPT_MAX_WORDS:
        raise SystemExit(f"lounge_sample.json: excerpt is {nw} words (max {SAMPLE_EXCERPT_MAX_WORDS}); teaser only, the full piece stays on Patreon")
    root = "../../"; url = site + "lounge/sample/"
    rel = next((r for r in releases if r["slug"] == f.get("release")), None)
    desc = "Inside the Lounge: a sample of what bfo.mantis members get on Patreon, from song stories and lyric notes to early previews and demos."
    ld = {"@context": "https://schema.org", "@type": "WebPage", "@id": url + "#page", "name": f"{SAMPLE_TITLE} — {ARTIST}", "url": url,
          "description": desc, "inLanguage": "en", "isPartOf": {"@type": "WebSite", "name": ARTIST, "url": site}, "about": music_group(site)}
    hd = head(root, title=f"{SAMPLE_TITLE} — {ARTIST}", desc=desc, url=url, og_image=site + "assets/img/og/home.jpg",
              og_alt=f"{ARTIST} wordmark over a collage of cover art", css_v=v["css"], jsonld=ld)
    join = MEMBERS or "https://www.patreon.com/c/bfo_mantis/membership"
    art = (f'<a class="fs-art" href="{root}release/{rel["slug"]}/">{picture(root, rel, "120px", alt=f"{rel["title"]} cover art")}</a>' if rel and rel.get("cover") else "")
    paras = "".join(f'<p>{e(x)}</p>' for x in f["excerpt"])
    secs = "".join(f'<li>{e(x)}</li>' for x in f["sections"])
    exs = "".join(f'<li class="sx-card"><p class="sx-k"><span class="sx-ex">Example of what\u2019s coming</span><span class="sx-tier">{e(tier)}</span></p>'
                  f'<h3 class="sx-h">{e(h)}</h3><p class="sx-d">{e(d)}</p></li>' for h, tier, d in SAMPLE_EXAMPLES)
    page = f'''{hd}
<body class="lounge-page sample-page">
{topbar(root, has_about, current="lounge")}
<main id="main">
  <section class="section lounge sample" aria-labelledby="sample-title">
    <a class="back" href="{root}lounge/"><span aria-hidden="true">←</span> Members Lounge</a>
    <p class="eyebrow">Members Lounge · Sample</p>
    <div class="lounge-title"><h1 id="sample-title">{SAMPLE_TITLE}</h1></div>
    <p class="lounge-intro">{e(SAMPLE_INTRO)}</p>
    <article class="fs-card" aria-labelledby="fs-title">
      <div class="fs-head">{art}<div><p class="sx-k"><span class="sx-ex">{e(f["kind"])} · Excerpt</span><span class="sx-tier">{e(f["tier"])}</span></p>
        <h2 id="fs-title" class="fs-title">{e(f["title"])}</h2></div></div>
      <div class="fs-excerpt">{paras}</div>
      <h3 class="fs-sub">In the full piece</h3>
      <ol class="fs-secs">{secs}</ol>
      <div class="fs-more"><a class="btn" href="{e(join)}" target="_blank" rel="noopener" data-gc="event/join/sample">Read the rest in the Lounge on Patreon{NT}</a>
        <span class="fs-note">For Lounge Member and up</span></div>
    </article>
    {dissertations_html()}
    <h2 class="lounge-sub sx-title">More of what members get</h2>
    <ul class="sx-list">{exs}</ul>
    <p class="tier-foot"><a href="{root}lounge/">Compare the tiers<span aria-hidden="true"> →</span></a></p>
  </section>
</main>

{footer(root, v["js"])}'''
    (ROOT / "lounge" / "sample").mkdir(parents=True, exist_ok=True)
    (ROOT / "lounge" / "sample" / "index.html").write_text(page)

SUPPORTERS_TITLE = "Supporters"
SUPPORTERS_INTRO = ("These are the people in the Inner Circle, the ones who carry bfo.mantis from one release to the next. "
                    "Every name here is a voice that refused to stay quiet. Thank you.")
SUPPORTERS_EMPTY = "The first names go here. Join the Inner Circle to be one of them."

def load_supporters():
    fp = ROOT / "content" / "supporters.json"
    raw = (json.loads(fp.read_text()).get("supporters") or []) if fp.exists() else []
    out = []
    for x in raw:
        if isinstance(x, str): x = {"name": x}
        n = (x.get("name") or "").strip() if isinstance(x, dict) else ""
        if not n: continue
        since = str(x.get("since") or "").strip()
        lbl = ""
        if re.fullmatch(r"\d{4}-\d{2}", since):
            lbl = "since " + date(int(since[:4]), int(since[5:]), 1).strftime("%b %Y")
        out.append((n, lbl))
    return out

def build_supporters(site, v, has_about):
    root = "../"; url = site + "supporters/"
    names = load_supporters()
    desc = "Supporters credits: thank you to the Inner Circle members who keep bfo.mantis going."
    ld = {"@context": "https://schema.org", "@type": "WebPage", "@id": url + "#page", "name": f"{SUPPORTERS_TITLE} — {ARTIST}", "url": url,
          "description": desc, "inLanguage": "en", "isPartOf": {"@type": "WebSite", "name": ARTIST, "url": site}, "about": music_group(site)}
    hd = head(root, title=f"{SUPPORTERS_TITLE} — {ARTIST}", desc=desc, url=url, og_image=site + "assets/img/og/home.jpg",
              og_alt=f"{ARTIST} wordmark over a collage of cover art", css_v=v["css"], jsonld=ld,
              noindex=not (names or SHOW_SOON))   # empty list: kept reachable by URL, but unlinked and out of search
    if names:
        body = ('<ul class="sp-list">' + "".join(f'<li><span class="sp-n">{e(n)}</span>{f"<span class=\"sp-s\">{e(l)}</span>" if l else ""}</li>'
                                                 for n, l in names) + "</ul>")
    else:
        body = (f'<p class="sp-empty">{e(SUPPORTERS_EMPTY)} '
                f'<a href="{root}lounge/">Visit the Lounge<span aria-hidden="true"> →</span></a></p>')
    join = (f'<p class="sp-join">Want your name here? <a href="{e(MEMBERS)}" target="_blank" rel="noopener" data-gc="event/join/supporters">'
            f'Join the Inner Circle on Patreon<span aria-hidden="true"> →</span>{NT}</a></p>') if (MEMBERS and names) else ""
    page = f'''{hd}
<body class="supporters-page">
{topbar(root, has_about)}
<main id="main">
  <section class="section lounge supporters" aria-labelledby="sp-title">
    <a class="back" href="{root}lounge/"><span aria-hidden="true">←</span> Members Lounge</a>
    <p class="eyebrow">Inner Circle</p>
    <div class="lounge-title"><h1 id="sp-title">{SUPPORTERS_TITLE}</h1></div>
    <p class="lounge-intro">{e(SUPPORTERS_INTRO)}</p>
    <h2 class="lounge-sub">The Inner Circle</h2>
    {body}
    {join}
    {help_link(root)}
  </section>
</main>

{footer(root, v["js"])}'''
    (ROOT / "supporters").mkdir(exist_ok=True)
    (ROOT / "supporters" / "index.html").write_text(page)
    return len(names)

MERCH_LINE = "Shirts, posters and more featuring bfo.mantis artwork are on the way."

def load_merch_collections():
    """content/merch.json -> list of collections (data-driven; empty buy_url = 'Coming soon')."""
    f = ROOT / "content" / "merch.json"
    if not f.exists(): return []
    cols = json.loads(f.read_text()).get("collections") or []
    for c in cols:
        for it in c.get("items") or []:
            u = (it.get("buy_url") or "").strip()
            it["buy_url"] = u if u.startswith("https://") else ""
    return cols

def merch_collection_html(root, c, bys):
    r = bys.get(c.get("release"))
    cards = []
    for i, it in enumerate(c.get("items") or []):
        im, nm = it["image"], e(it["name"])
        tid = f'mcs-{e(it["id"])}'
        if it["buy_url"]:
            btn = (f'<a class="btn-alt mc-btn" href="{e(it["buy_url"])}" target="_blank" rel="noopener" data-gc="event/merch/{e(it["id"])}">'
                   f'Shop{NT}<span class="sr-only"> {nm}</span></a>'); tag = ""
        elif SHOW_SOON:
            btn = (f'<button type="button" class="btn-alt mc-btn" disabled aria-disabled="true" aria-describedby="{tid}">'
                   f'Shop<span class="sr-only"> {nm}</span></button>'); tag = f'<span class="soon-tag" id="{tid}">Coming soon</span>'
        else:
            btn = tag = ""
        alt = f'{it["name"]} mockup'
        cards.append(f'''<li class="mc mc-photo">
      <a class="mc-art mc-mock" href="{root}assets/merch/{im}-1200.jpg" data-zoom aria-label="Enlarge {nm}"><picture><source type="image/webp" srcset="{root}assets/merch/{im}-600.webp 600w, {root}assets/merch/{im}-1200.webp 1200w" sizes="(max-width: 600px) 90vw, 300px"><img src="{root}assets/merch/{im}-600.jpg" srcset="{root}assets/merch/{im}-600.jpg 600w, {root}assets/merch/{im}-1200.jpg 1200w" sizes="(max-width: 600px) 90vw, 300px" width="600" height="600" alt="{e(alt)}" loading="lazy" decoding="async"></picture></a>
      <div class="mc-body"><p class="mc-k">{e(it.get("kind") or "")}</p><h3 class="mc-t">{nm}</h3>
        <p class="mc-d">{e(it.get("desc") or "")}</p>
        {f'<div class="buy">{btn}{tag}</div>' if btn else ""}</div>
    </li>''')
    rel = f' <a href="{root}release/{r["slug"]}/">Hear {e(r["title"])}<span aria-hidden="true"> →</span></a>' if r else ""
    return f'''<section class="section merch-col" id="{e(c["id"])}" aria-labelledby="mcol-{e(c["id"])}">
    <div class="lounge-title"><h2 id="mcol-{e(c["id"])}" class="mcol-t">{e(c["title"])}</h2>{'<span class="soon-tag">Coming soon</span>' if SHOW_SOON and not any(it["buy_url"] for it in c.get("items") or []) else ""}</div>
    <p class="mcol-intro">{e(c.get("intro") or "")}{rel}</p>
    <ul class="mgrid">{"".join(cards)}</ul>
  </section>'''

ZOOM_JS = '''<dialog class="mzoom" id="mzoom" aria-label="Enlarged merch image"><button type="button" class="mzoom-x" aria-label="Close">×</button><img alt=""></dialog>
<script>(function(){var d=document.getElementById("mzoom");if(!d||!d.showModal)return;var im=d.querySelector("img");
document.querySelectorAll("a[data-zoom]").forEach(function(a){a.addEventListener("click",function(ev){ev.preventDefault();im.src=a.href;im.alt=a.querySelector("img").alt;d.showModal();});});
d.addEventListener("click",function(ev){if(ev.target===d||ev.target.classList.contains("mzoom-x"))d.close();});})();</script>'''

def build_merch(releases, site, v, has_about, merch_url=None, items=None):
    """merch/: 'Coming soon' until content/site_config.json sets merch_url (https, validated in build_data.py).
    Product cards (merch_items) use real cover art; no prices. An item's own url makes only that button live."""
    root = "../"; url = site + "merch/"
    bys = {r["slug"]: r for r in releases}
    live = bool(merch_url)
    desc = MERCH_LINE + ("" if live else " Coming soon.")
    ld = {"@context": "https://schema.org", "@type": "WebPage", "@id": url + "#page", "name": f"Merch — {ARTIST}", "url": url,
          "description": desc, "inLanguage": "en", "isPartOf": {"@type": "WebSite", "name": ARTIST, "url": site}, "about": music_group(site)}
    hd = head(root, title=f"Merch — {ARTIST}", desc=desc, url=url, og_image=site + "assets/img/og/home.jpg",
              og_alt=f"{ARTIST} wordmark over a collage of cover art", css_v=v["css"], jsonld=ld)
    cards = []
    for i, it in enumerate(items or []):
        r = bys.get(it["release"])
        if not r: continue
        href = it.get("url") or merch_url
        if href:
            btn = (f'<a class="btn-alt mc-btn" href="{e(href)}" target="_blank" rel="noopener" data-gc="event/merch/{e(it["release"])}">'
                   f'Shop{NT}<span class="sr-only"> {e(it["name"])}</span></a>')
            tag = ""
        elif SHOW_SOON:
            btn = (f'<button type="button" class="btn-alt mc-btn" disabled aria-disabled="true" aria-describedby="mc-soon-{i}">'
                   f'Shop<span class="sr-only"> {e(it["name"])}</span></button>')
            tag = f'<span class="soon-tag" id="mc-soon-{i}">Coming soon</span>'
        else:
            btn = tag = ""
        cards.append(f'''<li class="mc">
      <div class="mc-art mc-{slug_(it.get("kind") or "item")}">{picture(root, r, "(max-width: 600px) 90vw, 280px", alt=f"{r['title']} cover art")}</div>
      <div class="mc-body"><p class="mc-k">{e(it.get("kind") or "")}</p><h2 class="mc-t">{e(it["name"])}</h2>
        <p class="mc-from">Artwork from <a href="{root}release/{r["slug"]}/">{e(r["title"])}</a></p>
        {f'<div class="buy">{btn}{tag}</div>' if btn else ""}</div>
    </li>''')
    title_tag = "" if live else '<span class="soon-tag">Coming soon</span>'
    store = (f'<div class="buy"><a class="btn" href="{e(merch_url)}" target="_blank" rel="noopener" data-gc="event/merch">Visit the store{NT}</a></div>'
             if live else f'<p class="merch-follow">Want to know when it opens? <a href="{root}help/">Follow bfo.mantis</a> where you listen.</p>')
    note = "" if live else '<p class="art-copy merch-note">Product ideas shown with album artwork. Final items may differ.</p>'
    show_ideas = live or SHOW_SOON
    cols = load_merch_collections() if show_ideas else []
    cols_html = "\n  ".join(merch_collection_html(root, c, bys) for c in cols)
    grid = ""
    if show_ideas:
        grid = f'''  <section class="section merch-grid-sec" aria-label="More merch ideas">
    {'<h2 class="mcol-t">More from the catalog</h2>' if cols else ''}
    <ul class="mgrid">{"".join(cards)}</ul>
    {note}
  </section>'''
    page = f'''{hd}
<body class="merch-page">
{topbar(root, has_about, current="merch")}
<main id="main">
  <section class="section merch" aria-labelledby="merch-title">
    <a class="back" href="{root}"><span aria-hidden="true">←</span> Home</a>
    <p class="eyebrow">bfo.mantis</p>
    <div class="lounge-title"><h1 id="merch-title">Merch</h1>{title_tag}</div>
    <p class="lounge-intro">{e(MERCH_LINE)}</p>
    {store}
  </section>
  {cols_html}
{grid}
</main>
{ZOOM_JS if cols else ""}

{footer(root, v["js"])}'''
    (ROOT / "merch").mkdir(exist_ok=True)
    (ROOT / "merch" / "index.html").write_text(page)
    return (len(cards) + sum(len(c.get("items") or []) for c in cols)) if show_ideas else 0

def build_covers_zip(releases):
    """assets/press/bfo-mantis-cover-art.zip: every 800px cover JPG + a notice. Deterministic (fixed timestamps), so an
    unchanged set of covers gives a byte-identical zip and no git churn."""
    import zipfile
    out = ROOT / "assets" / "press"; out.mkdir(parents=True, exist_ok=True)
    z = out / "bfo-mantis-cover-art.zip"
    notice = (f"Cover art for releases by {ARTIST}.\nArtwork (c) {COPY_YEAR} {LABEL_NAME}. All rights reserved.\n"
              f"Provided for press and editorial use in connection with {ARTIST} releases.\n")
    with zipfile.ZipFile(z, "w", zipfile.ZIP_STORED) as zf:   # JPGs don't compress further
        def add(name, data):
            zi = zipfile.ZipInfo(name, date_time=(2026, 7, 4, 0, 0, 0)); zi.external_attr = 0o644 << 16
            zf.writestr(zi, data)
        add("README.txt", notice.encode())
        for r in sorted(releases, key=lambda x: x["release_date"]):
            if r.get("cover"):
                add(f"{r['release_date']}_{r['slug']}.jpg", (ROOT / r["cover"]["jpg"]).read_bytes())
    return "assets/press/" + z.name, z.stat().st_size

def build_press(releases, site, v, has_about, about, tagline, press_contact):
    root = "../"; url = site + "press/"
    zip_path, zip_size = build_covers_zip(releases)
    logo_zip, logo_size, logo_files = build_logo_pack()
    sheet_path, sheet_size = build_one_sheet(releases, site, about, tagline)
    albums = sum(r["type"] == "album" for r in releases); singles = len(releases) - albums
    ntr = sum(len(r["tracks"]) for r in releases)
    genres = [g for g, _ in genre_groups(releases)]
    first = min(releases, key=lambda r: r["release_date"])
    since = date.fromisoformat(first["release_date"]); since_s = since.strftime("%B ") + str(since.day) + since.strftime(", %Y")
    desc = (f"Press kit for {ARTIST}: bio, catalog facts, release list and downloadable cover art. "
            f"{len(releases)} releases on {LABEL_NAME} since {since_s}.")
    ld = {"@context": "https://schema.org", "@type": "AboutPage", "@id": url + "#page", "name": f"Press kit — {ARTIST}", "url": url,
          "description": desc, "inLanguage": "en", "isPartOf": {"@type": "WebSite", "name": ARTIST, "url": site},
          "about": {**music_group(site), "foundingDate": first["release_date"], "genre": genres,
                    "recordLabel": {"@type": "Organization", "name": LABEL_NAME}}}
    hd = head(root, title=f"Press kit — {ARTIST}", desc=desc, url=url, og_image=site + "assets/img/og/home.jpg",
              og_alt=f"{ARTIST} wordmark over a collage of cover art", css_v=v["css"], jsonld=ld, crumbs=[("Home", site), ("Press kit", url)])
    rows = "".join(
        f'<tr><td class="pk-cover">{picture(root, r, "56px", alt="")}</td>'
        f'<th scope="row"><a href="{root}release/{r["slug"]}/">{e(r["title"])}</a></th>'
        f'<td>{"Album" if r["type"] == "album" else "Single"}{f" · {len(r["tracks"])} tracks" if r["type"] == "album" else ""}</td>'
        f'<td><time datetime="{r["release_date"]}">{e(r["release_date_display"])}</time></td>'
        f'<td>{genre_link(root, r["genre"]) if r.get("genre") else ""}</td>'
        f'<td>' + (f'<a class="pk-dl" href="{root}{r["cover"]["jpg"]}" download="{r["slug"]}-cover-800.jpg">JPG 800px<span class="sr-only"> cover art for {e(r["title"])}</span></a>' if r.get("cover") else "") + '</td>' + f'<td><a class="pk-press" href="{root}press/{r["slug"]}/">Press info<span class="sr-only"> for {e(r["title"])}</span></a></td></tr>'
        for r in releases)
    contact = contact_html(root, press_contact, "press")
    bio = f'<div class="about-body">{about}</div>' if about else ""
    lab = {"for-dark-backgrounds": "For dark backgrounds", "for-light-backgrounds": "For light backgrounds"}
    logos = "".join(
        f'<li class="pk-logo pk-logo-{n}"><div class="pk-logo-art"><img src="{root}assets/press/logo/bfo-mantis-wordmark-{n}.svg" alt="{ARTIST} wordmark, {lab[n].lower()}" width="600" height="160" loading="lazy"></div>'
        f'<p>{lab[n]} · <a href="{root}assets/press/logo/bfo-mantis-wordmark-{n}.svg" download>SVG</a> · '
        f'<a href="{root}assets/press/logo/bfo-mantis-wordmark-{n}.png" download>PNG 2400px</a></p></li>' for n, _, _ in WORDMARK_VARIANTS)
    artist_li = "".join(f'<li><a class="store" href="{e(x["url"])}" target="_blank" rel="noopener">{e(x["name"])}{NT}</a></li>' for x in artist_links())
    listen_rows = "".join(f'<li><a class="pk-lt" href="{root}release/{r["slug"]}/">{e(r["title"])}</a>{store_list_html(root, r)}</li>' for r in releases)
    page = f'''{hd}
<body class="press-page">
{topbar(root, has_about, current="press")}
<main id="main">
  <section class="section press" aria-labelledby="press-title">
    <a class="back" href="{root}"><span aria-hidden="true">←</span> Home</a>
    <p class="eyebrow">Press kit</p>
    <h1 id="press-title">bfo<span>.</span>mantis</h1>
    {f'<p class="pk-tagline">{e(tagline)}</p>' if tagline else ""}
    <div class="pk-downloads">
      {f'<a class="btn-alt" href="{root}{sheet_path}" download>One-sheet (PDF, {sheet_size / 1e3:.0f} KB)</a>' if sheet_path else ""}
      <a class="btn-alt" href="{root}{logo_zip}" download>Logo pack (ZIP, {logo_size / 1e3:.0f} KB)</a>
      <a class="btn-alt" href="{root}{zip_path}" download>Cover art (ZIP, {zip_size / 1e6:.1f} MB)</a>
    </div>
  </section>

  <div class="section">{milestones_html(root, releases, "press")}</div>

  <section class="section" aria-labelledby="pk-bio">
    <div class="section-head"><h2 id="pk-bio">Bio</h2></div>
    {bio}
  </section>

  <section class="section" aria-labelledby="pk-facts">
    <div class="section-head"><h2 id="pk-facts">Catalog facts</h2></div>
    <dl class="pk-facts">
      <div><dt>Releases</dt><dd>{len(releases)} ({albums} albums, {singles} singles)</dd></div>
      <div><dt>Tracks</dt><dd>{ntr}</dd></div>
      <div><dt>Genres</dt><dd>{", ".join(genre_link(root, g) for g in genres)}</dd></div>
      <div><dt>Active since</dt><dd><time datetime="{first["release_date"]}">{since_s}</time></dd></div>
      <div><dt>Label</dt><dd>{LABEL_NAME}</dd></div>
    </dl>
  </section>

  <section class="section" aria-labelledby="pk-releases">
    <div class="section-head"><h2 id="pk-releases">Releases &amp; cover art</h2>
      <a class="btn-alt pk-zip" href="{root}{zip_path}" download>Download all covers (ZIP, {zip_size / 1e6:.1f} MB)</a></div>
    <div class="pk-table-wrap"><table class="pk-table">
      <thead><tr><th scope="col"><span class="sr-only">Cover</span></th><th scope="col">Title</th><th scope="col">Type</th><th scope="col">Release date</th><th scope="col">Genre</th><th scope="col">Cover art</th><th scope="col">Press page</th></tr></thead>
      <tbody>{rows}</tbody>
    </table></div>
    <p class="art-copy">Artwork &copy; {COPY_YEAR} {LABEL_NAME}. All rights reserved.</p>
  </section>

  <section class="section" aria-labelledby="pk-logo">
    <div class="section-head"><h2 id="pk-logo">Logo</h2>
      <a class="btn-alt pk-zip" href="{root}{logo_zip}" download>Download logo pack (ZIP)</a></div>
    <ul class="pk-logos">{logos}</ul>
    <p class="art-copy">Wordmark set in Syne ExtraBold (SIL Open Font License). &copy; {COPY_YEAR} {LABEL_NAME}.</p>
  </section>

  <section class="section" aria-labelledby="pk-listen">
    <div class="section-head"><h2 id="pk-listen">Listen</h2></div>
    <h3 class="pk-sub">Artist profiles</h3>
    <ul class="pk-stores pk-artist">{artist_li}</ul>
    <h3 class="pk-sub">Releases</h3>
    <ul class="pk-listen">{listen_rows}</ul>
  </section>

{"""  <section class="section" aria-labelledby="pk-photos">
    <div class="section-head"><h2 id="pk-photos">Press photos</h2></div>
    <p class="pk-soon"><span class="soon-tag">Coming soon</span></p>
  </section>
""" if SHOW_SOON else ""}
  <section class="section" aria-labelledby="pk-contact">
    <div class="section-head"><h2 id="pk-contact">Contact</h2></div>
    {contact}
  </section>
</main>

{footer(root, v["js"])}'''
    (ROOT / "press").mkdir(exist_ok=True)
    (ROOT / "press" / "index.html").write_text(page)
    return zip_size

# ---------------------------------------------------------------- artist links, logo pack, one-sheet, links page
def artist_links():
    """content/artist_links.json: artist-profile links verified by hand (see its _note). YouTube Music is always present."""
    p = ROOT / "content" / "artist_links.json"
    out = []
    if p.exists():
        for x in json.loads(p.read_text()).get("links", []):
            if isinstance(x.get("url"), str) and x["url"].startswith("https://") and x.get("name"):
                out.append({"name": x["name"], "url": x["url"]})
    if not any(x["url"] == YTM_ARTIST for x in out):
        out.append({"name": "YouTube Music", "url": YTM_ARTIST})
    return out

WORDMARK_VARIANTS = (("for-dark-backgrounds", "#ecebf2", "#c8ff4d"), ("for-light-backgrounds", "#0b0b0f", "#0b0b0f"))

def wordmark_svg(ink, dot, px=200):
    """'bfo.mantis' in Syne ExtraBold (wght 800, the site's display font) as outlined SVG paths (no font needed to view it).
    Letter-spacing -0.015em as in the site header. Transparent background."""
    from fontTools.ttLib import TTFont
    from fontTools.varLib.instancer import instantiateVariableFont
    from fontTools.pens.svgPathPen import SVGPathPen
    from fontTools.pens.transformPen import TransformPen
    from fontTools.pens.boundsPen import BoundsPen
    f = instantiateVariableFont(TTFont(str(FONTS / "Syne.ttf")), {"wght": 800})
    upm = f["head"].unitsPerEm; cmap = f.getBestCmap(); gs = f.getGlyphSet(); hmtx = f["hmtx"]
    sc = px / upm; track = -0.015 * upm
    x = 0; paths = []; bp = BoundsPen(gs); xs = []
    for ch in ARTIST:
        g = cmap[ord(ch)]
        pen = SVGPathPen(gs, ntos=lambda n: ("%.2f" % n).rstrip("0").rstrip(".") or "0")
        gs[g].draw(TransformPen(pen, (sc, 0, 0, -sc, x * sc, 0)))
        gs[g].draw(TransformPen(bp, (1, 0, 0, 1, x, 0)))
        paths.append((ch, pen.getCommands()))
        x += hmtx[g][0] + track
    xmin, ymin, xmax, ymax = bp.bounds
    pad = 0.12 * px
    w = (xmax - xmin) * sc + 2 * pad; h = (ymax - ymin) * sc + 2 * pad
    tx = pad - xmin * sc; ty = pad + ymax * sc
    body = "".join(f'<path fill="{dot if ch == "." else ink}" d="{d}"/>' for ch, d in paths if d)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.1f} {h:.1f}" width="{w:.0f}" height="{h:.0f}" role="img" aria-label="{ARTIST}">'
            f'<title>{ARTIST}</title><g transform="translate({tx:.2f} {ty:.2f})">{body}</g></svg>\n')

def build_logo_pack():
    """assets/press/logo/: the wordmark as SVG (outlined) and 2400px transparent PNG, for dark and light backgrounds,
    plus a deterministic zip. PNGs are rasterised from the same SVGs by headless Chrome."""
    import zipfile, re as _re
    from PIL import Image, ImageDraw
    out = ROOT / "assets" / "press" / "logo"; out.mkdir(parents=True, exist_ok=True)
    files = []
    for name, ink, dot in WORDMARK_VARIANTS:
        svg = wordmark_svg(ink, dot)
        (out / f"bfo-mantis-wordmark-{name}.svg").write_text(svg)
        png = out / f"bfo-mantis-wordmark-{name}.png"
        if _svg_to_png(svg, png, 2400) is False and not png.exists():
            print("logo pack: no Chrome found; PNG not built"); continue
        files += [f"bfo-mantis-wordmark-{name}.svg", f"bfo-mantis-wordmark-{name}.png"]
    readme = (f"{ARTIST} wordmark\n\nSet in Syne ExtraBold (SIL Open Font License), outlined, so no font is needed.\n"
              "for-dark-backgrounds: light lettering with the lime dot.\nfor-light-backgrounds: dark lettering.\n"
              "PNG files are 2400px wide with a transparent background.\n\n"
              f"(c) {COPY_YEAR} {LABEL_NAME}. Provided for press and editorial use in connection with {ARTIST}.\n")
    z = ROOT / "assets" / "press" / "bfo-mantis-logo-pack.zip"
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        def add(n, data):
            zi = zipfile.ZipInfo(n, date_time=(2026, 7, 4, 0, 0, 0)); zi.external_attr = 0o644 << 16; zi.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(zi, data)
        add("README.txt", readme.encode())
        for n in files: add(n, (out / n).read_bytes())
    return "assets/press/" + z.name, z.stat().st_size, files

def _chrome():
    import shutil
    return shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")

def _svg_to_png(svg, png, width):
    """Rasterise an SVG to a transparent PNG with headless Chrome (correct nonzero fill for overlapping glyph contours).
    Skipped when the PNG already matches this SVG (hash stamp in tools/.cache), so rebuilds don't churn binaries."""
    import hashlib, subprocess, re as _re
    cache = ROOT / "tools" / ".cache"; cache.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256(svg.encode() + str(width).encode()).hexdigest()
    stamp = cache / (png.name + ".sha256")
    if png.exists() and stamp.exists() and stamp.read_text().strip() == h:
        return True
    ch = _chrome()
    if not ch: return False
    m = _re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', svg); vw, vh = float(m.group(1)), float(m.group(2))
    H = round(width * vh / vw)
    src = cache / (png.stem + ".html")
    src.write_text(f'<!doctype html><html><head><style>html,body{{margin:0;background:transparent}}svg{{display:block;width:{width}px;height:{H}px}}</style></head><body>{svg}</body></html>')
    subprocess.run([ch, "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=1",
                    "--default-background-color=00000000", f"--window-size={width},{H}", f"--screenshot={png}", src.as_uri()],
                   check=True, capture_output=True, timeout=120)
    from PIL import Image
    im = Image.open(png); im.load()
    if im.size != (width, H): im = im.crop((0, 0, width, H))
    im.save(png, optimize=True)
    stamp.write_text(h + "\n")
    return True

def store_list_html(root, r, cls="pk-stores"):
    st = r.get("store_links") or []
    if not st and r.get("listen_url"):
        out = date.fromisoformat(r["release_date"]) <= site_today()
        st = [{"name": "Listen" if out else "Pre-save / listen", "url": r["listen_url"]}]
    return (f'<ul class="{cls}">' + "".join(f'<li><a class="store" href="{e(x["url"])}" target="_blank" rel="noopener">{e(x["name"])}{NT}</a></li>' for x in st)
            + "</ul>") if st else ""

def build_one_sheet(releases, site, about, tagline):
    """assets/press/bfo-mantis-one-sheet.pdf: a two-page print of approved content only (bio, tagline, catalog facts,
    artist links, cover grid, release list with store links), printed by headless Chrome from a print-styled HTML file
    in tools/.cache. Re-printed only when that HTML changes (Chrome stamps a creation date, so this avoids git churn)."""
    import hashlib, shutil, subprocess
    cache = ROOT / "tools" / ".cache"; cache.mkdir(parents=True, exist_ok=True)
    pdf = ROOT / "assets" / "press" / "bfo-mantis-one-sheet.pdf"; stamp = ROOT / "tools" / "one-sheet.sha256"
    albums = sum(r["type"] == "album" for r in releases); ntr = sum(len(r["tracks"]) for r in releases)
    ns, ni = track_counts(releases)
    genres = [g for g, _ in genre_groups(releases)]
    first = min(releases, key=lambda r: r["release_date"]); since = date.fromisoformat(first["release_date"])
    since_s = since.strftime("%B ") + str(since.day) + since.strftime(", %Y")
    wm = wordmark_svg("#0b0b0f", "#0b0b0f", 120)
    fonts = (ROOT / "assets" / "fonts").as_uri()
    cov = lambda r: (ROOT / r["cover"]["jpg_small"]).as_uri() if r.get("cover") else ""
    grid = "".join(f'<figure><img src="{cov(r)}" alt=""><figcaption>{e(r["title"])}</figcaption></figure>' for r in releases if r.get("cover"))
    short = {"Apple Music": "Apple Music", "YouTube Music": "YouTube Music", "Amazon Music": "Amazon", "Spotify": "Spotify"}
    rows = "".join(f'<tr><td class="t">{e(r["title"])}</td><td>{"Album (" + str(len(r["tracks"])) + ")" if r["type"] == "album" else "Single"}</td>'
                   f'<td>{short_date(r["release_date"])}</td><td>{e(r.get("genre") or "")}</td>'
                   f'<td class="l">' + " · ".join(f'<a href="{e(x["url"])}">{short[x["name"]]}</a>' for x in (r.get("store_links") or [])
                                               if x["name"] in ("Spotify", "Apple Music", "YouTube Music", "Amazon Music"))
                   + f' · <a href="{site}release/{r["slug"]}/">Web</a></td></tr>' for r in releases)
    links = " · ".join(f'<a href="{e(x["url"])}">{e(x["name"])}</a>' for x in artist_links())
    html_ = f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{ARTIST} one-sheet</title><style>
@font-face{{font-family:Syne;font-weight:700 800;src:url({fonts}/syne-latin.woff2) format("woff2")}}
@font-face{{font-family:Inter;font-weight:400 700;src:url({fonts}/inter-latin.woff2) format("woff2")}}
@page{{size:Letter;margin:14mm 14mm 14mm}}
*{{box-sizing:border-box}}body{{margin:0;font:10pt/1.45 Inter,sans-serif;color:#15151c}}
header{{display:flex;align-items:flex-end;justify-content:space-between;border-bottom:2.5pt solid #0b0b0f;padding-bottom:8pt;margin-bottom:12pt}}
header svg{{height:34pt;width:auto;flex:none}}.tag{{font:700 12pt/1.25 Syne,sans-serif;margin:0 0 2pt;text-align:right;white-space:nowrap}}.url{{margin:0;text-align:right;color:#55556a}}
h2{{font:800 10pt/1 Syne,sans-serif;text-transform:uppercase;letter-spacing:.14em;margin:14pt 0 6pt;color:#0b0b0f}}
.bio p{{margin:0 0 6pt}}.cols{{display:grid;grid-template-columns:1.25fr 1fr;gap:18pt}}
dl{{margin:0;display:grid;grid-template-columns:auto 1fr;gap:3pt 10pt}}dt{{color:#55556a}}dd{{margin:0;font-weight:600}}
.grid{{display:grid;grid-template-columns:repeat(10,minmax(0,1fr));gap:6pt 5pt}}figure{{margin:0;min-width:0}}figure img{{width:100%;aspect-ratio:1;object-fit:cover;border-radius:3pt;display:block}}
figcaption{{font-size:5.4pt;line-height:1.25;margin-top:2pt;color:#33334a;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}}
.p2{{break-before:page}}table{{width:100%;border-collapse:collapse;font-size:8pt}}td,th{{white-space:nowrap}}td.l{{white-space:normal}}th{{text-align:left;font-weight:700;border-bottom:1.2pt solid #0b0b0f;padding:3pt 4pt}}
td{{border-bottom:.5pt solid #d6d6e0;padding:3.6pt 4pt;vertical-align:top}}td.t{{font-weight:700}}td.l{{font-size:7.6pt}}a{{color:#15151c;text-decoration:none;border-bottom:.5pt solid #9a9ab0}}
footer{{margin-top:10pt;font-size:7.5pt;color:#55556a}}
</style></head><body>
<header>{wm}<div><p class="tag">{e(tagline or "")}</p><p class="url">{site.replace("https://", "").rstrip("/")}</p></div></header>
<div class="cols"><section class="bio"><h2>Bio</h2>{about}</section>
<section><h2>Catalog</h2><dl><dt>Releases</dt><dd>{len(releases)} ({albums} albums, {len(releases) - albums} singles)</dd>
<dt>Tracks</dt><dd>{ntr} ({ns} songs, {ni} instrumentals)</dd><dt>Genres</dt><dd>{", ".join(e(g) for g in genres)}</dd>
<dt>Active since</dt><dd>{since_s}</dd><dt>Label</dt><dd>{LABEL_NAME}</dd></dl>
<h2>Listen</h2><p>{links}</p><h2>Web</h2><p><a href="{site}">{site.replace("https://", "")}</a> · <a href="{site}press/">Press kit</a></p></section></div>
<h2>Releases</h2><div class="grid">{grid}</div>
<footer>Music, lyrics and artwork &copy; {COPY_YEAR} {LABEL_NAME}. All rights reserved.</footer>
<section class="p2"><h2>Release list</h2><table><thead><tr><th>Title</th><th>Type (tracks)</th><th>Release date</th><th>Genre</th><th>Listen</th></tr></thead><tbody>{rows}</tbody></table>
<footer>{ARTIST} · {site} · &copy; {COPY_YEAR} {LABEL_NAME}</footer></section>
</body></html>'''
    src = cache / "one-sheet.html"; src.write_text(html_)
    # hash with the checkout path masked (the HTML holds file:// font URLs), so a CI checkout elsewhere doesn't re-print it
    h = hashlib.sha256(html_.replace(ROOT.as_uri(), "file:///SITE").encode() + b"".join((ROOT / r["cover"]["jpg_small"]).read_bytes()[:4096] for r in releases if r.get("cover"))).hexdigest()
    if pdf.exists() and stamp.exists() and stamp.read_text().strip() == h:
        return "assets/press/" + pdf.name, pdf.stat().st_size
    chrome = _chrome()
    if not chrome:
        print("one-sheet: no Chrome found; PDF not rebuilt")
        return ("assets/press/" + pdf.name, pdf.stat().st_size) if pdf.exists() else (None, 0)
    subprocess.run([chrome, "--headless=new", "--no-sandbox", "--disable-gpu", "--no-pdf-header-footer", "--allow-file-access-from-files",
                    f"--print-to-pdf={pdf}", src.as_uri()], check=True, capture_output=True, timeout=120)
    stamp.write_text(h + "\n")
    return "assets/press/" + pdf.name, pdf.stat().st_size

def build_links(releases, site, today, v, has_about, tagline):
    root = "../"; url = site + "links/"
    latest = releases[0]
    up, hid_up, hid_rel = updown(latest, today)
    latest_out_label = upcoming_span(up, "Out " + short_date(latest["release_date"]))
    desc = f"Everything {ARTIST} in one place: the latest release, where to listen, the Members Lounge, the press kit and how to support."
    al = artist_links()
    ld = {"@context": "https://schema.org", "@type": "ProfilePage", "@id": url + "#page", "name": f"Links — {ARTIST}", "url": url,
          "description": desc, "inLanguage": "en", "isPartOf": {"@type": "WebSite", "name": ARTIST, "url": site},
          "mainEntity": music_group(site)}
    hd = head(root, title=f"Links — {ARTIST}", desc=desc, url=url, og_image=site + "assets/img/og/home.jpg",
              og_alt=f"{ARTIST} wordmark over a collage of cover art", css_v=v["css"], jsonld=ld)
    pm, _ = preview_main(root, latest, "Play latest")
    listen = "".join(f'<li><a class="lk lk-ext" href="{e(x["url"])}" target="_blank" rel="noopener" data-gc="event/artist/{slug_(x["name"])}">'
                     f'<span>{e(x["name"])}</span>{EXT}{NT}</a></li>' for x in al)
    page = f'''{hd}
<body class="links-page">
{topbar(root, has_about)}
<main id="main">
  <section class="section links" aria-labelledby="links-title">
    <p class="eyebrow">Links</p>
    <h1 id="links-title">bfo<span>.</span>mantis</h1>
    {f'<p class="links-tag">{e(tagline)}</p>' if tagline else ""}
    <div class="lk-latest" data-date="{latest["release_date"]}">
      <a class="lk-card" href="{root}release/{latest["slug"]}/">{picture(root, latest, "96px", alt="")}
        <span class="lk-txt"><span class="k"><span class="js-released"{hid_rel}>Latest release</span>{latest_out_label}</span>
        <span class="t">{e(latest["title"])}</span><span class="s">{"Album" if latest["type"] == "album" else "Single"}{(" · " + e(latest["genre"])) if latest.get("genre") else ""}</span></span></a>
      {pm}
      <ol class="tracks lk-tracks" hidden>{"".join(f'<li>{pv_button(root, latest, t)}<span class="n">{t["n"]}</span><span class="pv-bar" aria-hidden="true"><span></span></span><span class="tt">{e(t["title"])}</span></li>' for t in latest["tracks"] if t.get("preview"))}</ol>
    </div>
    <h2 class="lk-h">Listen on</h2>
    <ul class="lk-list">{listen}</ul>
    <h2 class="lk-h">Follow</h2>
    <ul class="lk-list">
      <li><a class="lk lk-ext" href="{e(YT_CHANNEL)}" target="_blank" rel="noopener" data-gc="event/youtube/links"><span>YouTube</span>{EXT}{NT}</a></li>
      <li><a class="lk lk-ext" href="{e(INSTAGRAM)}" target="_blank" rel="noopener" data-gc="event/instagram/links"><span>Instagram</span>{EXT}{NT}</a></li>
      <li><a class="lk lk-ext" href="{e(TIKTOK)}" target="_blank" rel="noopener" data-gc="event/tiktok/links"><span>TikTok</span>{EXT}{NT}</a></li>
    </ul>
    <h2 class="lk-h">bfo.mantis</h2>
    <ul class="lk-list">
      <li><a class="lk" href="{root}lounge/"><span>Members Lounge</span>{"" if MEMBERS else '<span class="soon-tag">Coming soon</span>'}</a></li>{f'<li><a class="lk" href="{e(PATREON)}" target="_blank" rel="noopener" data-gc="event/patreon/links"><span>Patreon</span>{NT}</a></li>' if PATREON else ""}
      <li><a class="lk" href="{root}community/"><span>Community</span></a></li>{f'<li><a class="lk" href="{e(DISCORD)}" target="_blank" rel="noopener" data-gc="event/discord/links"><span>Discord</span>{NT}</a></li>' if DISCORD else ""}
      <li><a class="lk" href="{root}#support"><span>Support</span></a></li>
      {f'<li><a class="lk" href="{root}supporters/"><span>Supporters</span></a></li>' if (HAS_SUPPORTERS or SHOW_SOON) else ""}
      <li><a class="lk" href="{root}help/"><span>Other ways to help</span></a></li>
      <li><a class="lk" href="{root}press/"><span>Press kit</span></a></li>
      <li><a class="lk" href="{root}"><span>All music</span></a></li>
    </ul>
  </section>
</main>

{footer(root, v["js"])}'''
    (ROOT / "links").mkdir(exist_ok=True)
    (ROOT / "links" / "index.html").write_text(page)

def slug_(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")

COMMUNITY_INTRO = "Find fans of bfo.mantis in your country and talk about your favorite songs."   # user-approved wording

def flag(cc):
    return "".join(chr(0x1F1E6 + ord(c) - 65) for c in cc.upper()) if len(cc) == 2 and cc.isalpha() else ""

def testimonials(releases):
    """Approved listener comments from content/testimonials.json, newest first. Quotes are rendered verbatim (HTML-escaped)."""
    p = ROOT / "content" / "testimonials.json"
    if not p.exists():
        return []
    bys = {r["slug"]: r for r in releases}
    out = []
    for t in json.loads(p.read_text()).get("items", []):
        if t.get("approved") is not True or not (t.get("quote") or "").strip() or not (t.get("handle") or "").strip():
            continue
        if not str(t.get("url") or "").startswith("https://"):
            print(f"testimonials: skipped (needs an https url): {t.get('handle')}"); continue
        r = bys.get(t.get("release")); tr = None
        if r and t.get("track"):
            tr = next((x for x in r["tracks"] if x["n"] == t["track"]), None)
        out.append({**t, "_rel": r, "_trk": tr})
    return sorted(out, key=lambda t: t.get("date") or "", reverse=True)

def testimonial_card(root, t):
    r, tr = t["_rel"], t["_trk"]
    about = ""
    if r:
        name = tr["title"] if tr else r["title"]
        about = f' <span class="tm-on">on <a href="{root}release/{r["slug"]}/">{e(name)}</a></span>'
    when = ""
    if t.get("date"):
        try:
            d = date.fromisoformat(t["date"]); when = f' <time class="tm-date" datetime="{d.isoformat()}">{d.strftime("%b")} {d.day}, {d.year}</time>'
        except ValueError:
            pass
    src = e(t.get("source") or "the original comment")
    return (f'<li class="tm"><figure><blockquote cite="{e(t["url"])}"><p>{e(t["quote"].strip())}</p></blockquote>'
            f'<figcaption><a class="tm-who" href="{e(t["url"])}" target="_blank" rel="noopener nofollow ugc" data-gc="event/testimonial">'
            f'{e(t["handle"].strip())}<span class="tm-src"> on {src}</span>{NT}</a>{about}{when}</figcaption></figure></li>')

def _lyric_text(v):
    """Plain lyric text from the published (already redacted) lyrics JSON. Redactions ({"r": n} parts) are never
    expanded: they become an ellipsis, so the index can only contain text that is already public on the site."""
    if isinstance(v, str):
        lines = v.split("\n")
    else:
        lines = []
        for ln in v or []:
            if isinstance(ln, str): lines.append(ln)
            else: lines.append(" ".join(x if isinstance(x, str) else "…" for x in ln))
    seen, out = set(), []
    for ln in lines:   # drop repeated lines (choruses) to keep the index small
        ln = re.sub(r"\s+", " ", ln).strip(); k = re.sub(r"[^\w]+", "", ln.lower())
        if ln and k not in seen:
            seen.add(k); out.append(ln)
    return "\n".join(out)

def build_search_index(releases, has_about, about):
    """assets/data/search.json: compact client-side search index (lazy-loaded by js/app.js on first open).
    r: [slug, title, type(a/s), genre, year, cover thumb, blurb, instrumental(0/1)]
    t: [release index, track n, title, kind(l=lyrics, i=instrumental, ""), blurb, lyrics]
    p: [title, path, description]. Kept out of search engines by robots.txt."""
    rs, ts = [], []
    lyr_cache = {}
    for ri, r in enumerate(releases):
        thumb = (r.get("cover") or {}).get("jpg_small") or ""
        rs.append([r["slug"], r["title"], "a" if r["type"] == "album" else "s", r.get("genre") or "", r["release_date"][:4], thumb,
                   r.get("blurb") or "", 1 if r.get("category") == "instrumental" else 0])
        lf = r.get("lyrics_file")
        if lf and lf not in lyr_cache:
            fp = ROOT / lf
            lyr_cache[lf] = json.loads(fp.read_text()) if fp.exists() else {}
        L = lyr_cache.get(lf) or {}
        for t in r["tracks"]:
            kind = "l" if t["lyrics"] == "lyrics" else ("i" if t["lyrics"] in ("instrumental", "no_lyrics") else "")
            bl = " ".join(x for x in (t.get("blurb"), t.get("blurb_in_depth")) if x)
            ts.append([ri, t["n"], t["title"], kind, bl, _lyric_text(L.get(t["isrc"])) if kind == "l" else ""])
    strip = lambda h: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h or "")).strip()
    pages = [["Start here", "start/", "My ten tracks, ranked by intensity and impact: the ten that make the case for liberty as God-given free will."],
             ["Community", "community/", COMMUNITY_INTRO + " What listeners are saying."]] + ([
             ["Discord", "community/#discord", "Join the bfo.mantis Discord server and talk about the songs with other fans."]] if DISCORD else []) + [
             ["Members Lounge", "lounge/", "The bfo.mantis members lounge on Patreon: Listener, Lounge Member and Inner Circle tiers, song stories, lyric notes, early previews and demos." if MEMBERS else "The bfo.mantis members lounge."],
             ["Inside the Lounge", "lounge/sample/", "Inside the Lounge: a sample of what members get, including the opening of the Freeborn history dissertation, song stories, lyric notes, early previews and demos. The dissertations: " + "; ".join(t for t, *_ in load_dissertations()) + "."],
             *([["Supporters", "supporters/", "Supporters credits: thank you to the Inner Circle members who keep bfo.mantis going."]] if HAS_SUPPORTERS else []),
             ["Press kit", "press/", "Press kit: bio, photos, cover art and the one-sheet."],
             ["Other ways to help", "help/", "Support bfo.mantis: follow, share, subscribe, donate."],
             ["Merch", "merch/", "Shirts, posters and more featuring bfo.mantis artwork."],
             ["Links", "links/", "Every bfo.mantis link: streaming services, socials and releases."],
             ["Genres", "genres/", "Browse the catalog by genre."]]
    pages.append(["Releases", "release/", "The full discography: every album and single, songs and instrumentals."])
    pages.append(["Contact", "contact/", "Contact bfo.mantis: press, booking, licensing and general messages."])
    pages.append(["Library", "library/", "Essays and dissertations on bfo.mantis songs, free to read."])
    if has_about:
        pages.append(["About", "about/", strip(about)[:280]])
    for g, grs in genre_groups(releases):
        n = sum(len(x["tracks"]) for x in grs)
        pages.append([f"{g}", f"genre/{genre_slug(g)}/", f"Genre · {len(grs)} release{'s' if len(grs) != 1 else ''} · {n} tracks"])
    data = {"r": rs, "t": ts, "p": pages}
    out = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    (ROOT / "assets" / "data" / "search.json").write_text(out)
    return len(out.encode())

def build_community(releases, site, v, has_about, community_url=None):
    """community/: country picker (all ISO 3166-1 countries) + a per-country card whose 'Join your country's room' button
    is live only when content/site_config.json sets community_url (https). No listener numbers anywhere: DistroKid gives
    no per-country data, and none are invented."""
    root = "../"; url = site + "community/"
    cs = json.loads((ROOT / "content" / "countries.json").read_text())["countries"]
    desc = f"{COMMUNITY_INTRO} Pick your country and share the {ARTIST} songs you love."
    # Where the music is heard: rank order only (content/community_countries.json holds no view counts)
    cp = ROOT / "content" / "community_countries.json"
    cdata = json.loads(cp.read_text()) if cp.exists() else {"countries": []}
    bys = {r["slug"]: r for r in releases}
    heard = [c for c in cdata.get("countries", []) if c.get("top_release_slug") in bys]
    heard_by = {c["iso2"]: c for c in heard}
    if heard: desc = f"{COMMUNITY_INTRO} Listened to in {len(heard)} countries. Find yours and share the {ARTIST} songs you love."
    ld = {"@context": "https://schema.org", "@type": "WebPage", "@id": url + "#page", "name": f"Community — {ARTIST}", "url": url,
          "description": desc, "inLanguage": "en", "isPartOf": {"@type": "WebSite", "name": ARTIST, "url": site}, "about": music_group(site)}
    hd = head(root, title=f"Community — {ARTIST}", desc=desc, url=url, og_image=site + "assets/img/og/home.jpg",
              og_alt=f"{ARTIST} wordmark over a collage of cover art", css_v=v["css"], jsonld=ld)
    def cc_item(c):
        h = heard_by.get(c["code"])
        extra = (f' data-top="{e(bys[h["top_release_slug"]]["title"])}" data-top-href="{root}release/{h["top_release_slug"]}/"' if h else "")
        return (f'<li><button type="button" class="cc{" cc-heard" if h else ""}" data-cc="{c["code"]}" data-name="{e(c["name"])}"{extra} aria-pressed="false">'
                f'<span class="cc-flag" aria-hidden="true">{flag(c["code"])}</span><span class="cc-name">{e(c["name"])}</span>'
                + ('<span class="cc-dot" aria-hidden="true"></span><span class="sr-only"> (listeners here)</span>' if h else "") + '</button></li>')
    items = "".join(cc_item(c) for c in cs)
    world = "".join(
        f'<li><span class="w-rank">#{c["rank"]}</span><span class="w-flag" aria-hidden="true">{flag(c["iso2"])}</span>'
        f'<span class="w-c">{e(c["country"])}</span><span class="w-top"><span class="w-k">Most played</span> '
        f'<a href="{root}release/{c["top_release_slug"]}/">{e(bys[c["top_release_slug"]]["title"])}</a></span></li>' for c in heard)
    heard_sec = (f'''
  <section class="section" aria-labelledby="world-title">
    <div class="section-head"><h2 id="world-title">Where bfo.mantis is heard</h2><p class="count">Ranked by listening</p></div>
    <ol class="world">{world}</ol>
    <p class="art-copy">{e(cdata.get("source_line") or "")}</p>
  </section>''' if heard else "")
    if DISCORD:
        join = discord_btn("Talk in Discord", "btn cc-join", "event/discord/community")
    elif community_url:
        join = (f'<a class="btn cc-join" href="{e(community_url)}" target="_blank" rel="noopener" data-gc="event/community">'
                f'Join your country\u2019s room{NT}</a>')
    else:
        join = ('<div class="buy"><button type="button" class="btn-alt cc-join" disabled aria-disabled="true" aria-describedby="cc-soon">'
                'Join your country\u2019s room</button><span class="soon-tag" id="cc-soon">Coming soon</span></div>')
    starters = "".join(
        f'<li><a class="fs" href="{root}release/{r["slug"]}/">{picture(root, r, "56px", alt="")}'
        f'<span class="fs-t">{e(r["title"])}</span><span class="fs-s">{"Album" if r["type"] == "album" else "Single"}'
        f'{(" · " + e(r["genre"])) if r.get("genre") else ""}{" · Instrumental" if r.get("category") == "instrumental" else ""}</span></a></li>'
        for r in releases)
    tms = testimonials(releases)
    if tms:
        tm_body = f'<ul class="tm-list">{"".join(testimonial_card(root, t) for t in tms)}</ul>'
    else:
        tm_body = ('<p class="pk-soon tm-soon"><span class="soon-tag">Coming soon</span> '
                   'Favorite comments from listeners will appear here.</p>')
    listeners_sec = "" if not (tms or SHOW_SOON) else f'''
  <section class="section listeners" id="listeners" aria-labelledby="tm-title">
    <div class="section-head"><h2 id="tm-title">What listeners are saying</h2>{f'<p class="count">{len(tms)} comment{"s" if len(tms) != 1 else ""}</p>' if tms else ""}</div>
    {tm_body}
  </section>
'''
    page = f'''{hd}
<body class="community-page">
{topbar(root, has_about, current="community")}
<main id="main">
  <section class="section community" aria-labelledby="community-title">
    <a class="back" href="{root}"><span aria-hidden="true">←</span> Home</a>
    <p class="eyebrow">bfo.mantis</p>
    <h1 id="community-title">Community</h1>
    <p class="lounge-intro">{e(COMMUNITY_INTRO)}</p>
    {f'''<div class="dc-hero" id="discord"><div class="dc-hero-t">{DISCORD_ICON}<div><h2 class="dc-h">Join the bfo.mantis Discord</h2>
      <p class="cta-p">Come talk about the songs with fans from everywhere. {e(DISCORD_NOTE)}</p></div></div>
      {discord_btn("Join the Discord", "btn", "event/discord/community-hero")}</div>''' if DISCORD else ""}
    {f'<p class="cc-stat"><strong>Listened to in {len(heard)} countries</strong><span>{e(cdata.get("source_line") or "")}</span></p>' if heard else '<p class="pk-soon cc-note"><span class="soon-tag">Coming soon</span> Country listener highlights.</p>'}
  </section>
{listeners_sec}
  <section class="section" aria-labelledby="cc-title">
    <div class="section-head"><h2 id="cc-title">Find your country</h2><p class="count" id="cc-count" aria-live="polite">{len(cs)} countries</p></div>
    {'<p class="cc-legend"><span class="cc-dot" aria-hidden="true"></span> Countries where bfo.mantis has listeners</p>' if heard else ""}
    <div class="cc-wrap">
      <div class="cc-pick">
        <label class="su-label" for="cc-q">Search countries</label>
        <input class="su-input cc-q" id="cc-q" type="search" placeholder="Type a country name" autocomplete="off" aria-controls="cc-list">
        <ul class="cc-list" id="cc-list" aria-label="Countries">{items}</ul>
        <p class="cc-none" id="cc-none" hidden>No country matches that search.</p>
      </div>
      <div class="cc-card" id="cc-card" aria-live="polite"{' data-room="discord"' if DISCORD else ""}>
        <p class="cc-flagbig" aria-hidden="true" id="cc-flag">🌍</p>
        <h3 class="cc-h" id="cc-h">Choose your country</h3>
        <p class="cta-p" id="cc-p">Pick a country from the list to see what it plays.</p>
        {f'<p class="cc-dc-note">{e(DISCORD_NOTE)}</p>' if DISCORD else ""}
        {join}
      </div>
    </div>
  </section>

{heard_sec}

  <section class="section" aria-labelledby="fav-title">
    <div class="section-head"><h2 id="fav-title">Favorite song</h2></div>
    <p class="support-line fav-q">Which {ARTIST} song is your favorite, and why? Start the conversation with any of these.</p>
    <ul class="fs-list">{starters}</ul>
  </section>
</main>

{footer(root, v["js"])}'''
    (ROOT / "community").mkdir(exist_ok=True)
    (ROOT / "community" / "index.html").write_text(page)
    return len(cs)

SHARE_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v12M7.5 7.5L12 3l4.5 4.5M5 12v7a2 2 0 002 2h10a2 2 0 002-2v-7" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>'

def share_html(url, title, slug, label="Share", cls=""):
    """Share button: Web Share API where available, otherwise copies the link (app.js). Counted as event/share/<slug>.
    Hidden without JS (it can't do anything then)."""
    return (f'<span class="share{(" " + cls) if cls else ""}"><button type="button" class="btn-alt share-btn" data-share-url="{e(url)}" '
            f'data-share-title="{e(title)}" data-share-slug="{e(slug)}">{SHARE_ICON}<span class="share-l">{e(label)}</span></button>'
            f'<span class="share-status" role="status" aria-live="polite"></span></span>')

HELP_LINK_TEXT = "Can\u2019t give right now? Here are other ways to help"

def help_link(root, cls="help-link"):
    return f'<p class="{cls}"><a href="{root}help/">{HELP_LINK_TEXT}<span aria-hidden="true"> →</span></a></p>'

def build_help(site, v, has_about):
    root = "../"; url = site + "help/"
    title = "Other ways to help"
    lead = ("Every movement starts with one person who refuses to stay quiet. One share, one follow, one friend told about a song: "
            "that\u2019s how a single voice becomes a crowd. You don\u2019t need a stage or a fortune to stand with bfo.mantis. "
            "You just need to carry the signal one step further than it was.")   # user-approved wording
    intro = "Not every kind of support costs money. Here\u2019s how to help get the word out and grow the community."
    desc = "Every movement starts with one person who refuses to stay quiet."   # first sentence of the approved lead
    ld = {"@context": "https://schema.org", "@type": "WebPage", "@id": url + "#page", "name": f"{title} — {ARTIST}", "url": url,
          "description": desc, "inLanguage": "en", "isPartOf": {"@type": "WebSite", "name": ARTIST, "url": site}, "about": music_group(site)}
    hd = head(root, title=f"{title} — {ARTIST}", desc=desc, url=url, og_image=site + "assets/img/og/home.jpg",
              og_alt=f"{ARTIST} wordmark over a collage of cover art", css_v=v["css"], jsonld=ld)
    al = artist_links()
    ext = lambda x, ev: (f'<a class="store" href="{e(x["url"])}" target="_blank" rel="noopener" data-gc="event/{ev}/{slug_(x["name"])}">'
                         f'{e(x["name"])}{EXT}{NT}</a>')
    follow = "".join(f'<li>{ext(x, "follow")}</li>' for x in al)
    ytm = next((x for x in al if x["name"] == "YouTube Music"), {"name": "YouTube Music", "url": YTM_ARTIST})
    card = lambda n, h, body: (f'<li class="help-card"><span class="help-n" aria-hidden="true">{n:02d}</span>'
                               f'<h2 class="help-h">{h}</h2>{body}</li>')
    cards = [
        card(1, "Follow", f'<p>Follow {ARTIST} where you listen, so new releases show up for you.</p><ul class="store-row">{follow}</ul>'),
        card(2, "Save and add to playlists", f'<p>Saving songs and adding them to your playlists helps the most on streaming services.</p>'
                                              f'<p class="help-more"><a href="{root}#songs">Find a song to start with<span aria-hidden="true"> →</span></a></p>'),
        card(3, "Subscribe", f'<p>Subscribe to the {ARTIST} artist page on YouTube Music.</p><ul class="store-row"><li>{ext(ytm, "subscribe")}</li></ul>'),
        card(4, "Comment and like", "<p>Leave a comment on YouTube and a like on the releases you enjoy. It means a lot.</p>"),
        card(5, "Share", f'<p>Send the site to someone, or post it wherever you talk about music.</p>'
                         f'{share_html(site, ARTIST, "site", "Share bfo.mantis")}<noscript><p class="help-url">{e(site)}</p></noscript>'),
        card(6, "Tell a friend", "<p>Know someone who would like these songs? Play them one next time you\u2019re together.</p>"),
        (card(7, "Join the community", f'<p>Join the community on Discord: talk about the songs with other fans of {ARTIST}.</p>'
                                       f'{discord_btn("Join the community on Discord", "btn-alt", "event/discord/help")}'
                                       f'<ul class="help-links"><li><a href="{root}community/">Community</a></li>'
                                       f'<li><a href="{root}lounge/">Members Lounge</a> {"<span class=\"help-k\">on Patreon</span>" if MEMBERS else "<span class=\"soon-tag\">Coming soon</span>"}</li></ul>') if DISCORD else
         card(7, "Join the community", f'<ul class="help-links"><li><a href="{root}community/">Community</a> <span class="soon-tag">Coming soon</span></li>'
                                      f'<li><a href="{root}lounge/">Members Lounge</a> <span class="soon-tag">Coming soon</span></li></ul>')),
    ]
    page = f'''{hd}
<body class="help-page">
{topbar(root, has_about, current="help")}
<main id="main">
  <section class="section help" aria-labelledby="help-title">
    <a class="back" href="{root}#support"><span aria-hidden="true">←</span> Support</a>
    <p class="eyebrow">Support bfo.mantis</p>
    <h1 id="help-title">{title}</h1>
    <p class="help-lead">{e(lead)}</p>
    <p class="help-intro">{e(intro)}</p>
    <ul class="help-grid">{"".join(cards)}</ul>
  </section>
</main>

{footer(root, v["js"])}'''
    (ROOT / "help").mkdir(exist_ok=True)
    (ROOT / "help" / "index.html").write_text(page)

# ---------------------------------------------------------------- contact, about, releases index, /genre/ index
# Contact: content/site_config.json press_contact (an email address or https URL) when set. Until then the page and the
# press kit point to the two public channels bfo.mantis already runs (the Discord server and Patreon messages).
CONTACT_LINE = "For press, booking, licensing or anything else, reach bfo.mantis here."
CONTACT_INTERIM = "For press, booking, licensing or anything else, reach bfo.mantis through the Discord server or send a message on Patreon."

def contact_html(root, press_contact, where="contact"):
    acts = []
    if press_contact:
        href = press_contact if press_contact.startswith("https://") else f"mailto:{press_contact}"
        ext = href.startswith("https://")
        acts.append(f'<a class="btn" href="{e(href)}"{" target=\"_blank\" rel=\"noopener\"" if ext else ""} data-gc="event/contact/{where}">'
                    f'{e(press_contact)}{NT if ext else ""}</a>')
    if DISCORD:
        acts.append(discord_btn("Message on Discord", "btn-alt" if press_contact else "btn", f"event/discord/contact-{where}"))
    if PATREON:
        acts.append(f'<a class="btn-alt" href="{e(PATREON)}" target="_blank" rel="noopener" data-gc="event/patreon/contact-{where}">Message on Patreon{NT}</a>')
    line = CONTACT_LINE if press_contact else CONTACT_INTERIM
    return f'<p class="support-line contact-line">{e(line)}</p><p class="cta-acts contact-acts">{"".join(acts)}</p>'

def build_contact(site, v, has_about, press_contact):
    root = "../"; url = site + "contact/"
    desc = f"How to contact {ARTIST}: press, booking, licensing and general messages."
    ld = {"@context": "https://schema.org", "@type": "ContactPage", "@id": url + "#page", "name": f"Contact — {ARTIST}", "url": url,
          "description": desc, "inLanguage": "en", "isPartOf": {"@type": "WebSite", "name": ARTIST, "url": site}, "about": music_group(site)}
    hd = head(root, title=f"Contact — {ARTIST}", desc=desc, url=url, og_image=site + "assets/img/og/home.jpg",
              og_alt=f"{ARTIST} wordmark over a collage of cover art", css_v=v["css"], jsonld=ld, crumbs=[("Home", site), ("Contact", url)])
    page = f'''{hd}
<body class="contact-page">
{topbar(root, has_about, current="contact")}
<main id="main">
  <section class="section lounge contact" aria-labelledby="contact-title">
    <a class="back" href="{root}"><span aria-hidden="true">←</span> Home</a>
    <p class="eyebrow">bfo.mantis</p>
    <div class="lounge-title"><h1 id="contact-title">Contact</h1></div>
    {contact_html(root, press_contact, "page")}
    <p class="tier-foot"><a href="{root}press/">Press kit: bio, logo, cover art and the one-sheet<span aria-hidden="true"> →</span></a></p>
  </section>
</main>

{footer(root, v["js"])}'''
    (ROOT / "contact").mkdir(exist_ok=True)
    (ROOT / "contact" / "index.html").write_text(page)
    return url

def build_rights(site, v, has_about):
    """rights/: short rights statement; the license URL used by the image structured data."""
    root = "../"; url = site + "rights/"
    desc = f"Rights for {ARTIST}: all music, lyrics, cover art and images on this site are © {ARTIST}, all rights reserved."
    ld = {"@context": "https://schema.org", "@type": "WebPage", "@id": url + "#page", "name": f"Rights — {ARTIST}", "url": url,
          "description": desc, "inLanguage": "en", "isPartOf": {"@type": "WebSite", "name": ARTIST, "url": site}, "about": music_group(site)}
    hd = head(root, title=f"Rights — {ARTIST}", desc=desc, url=url, og_image=site + "assets/img/og/home.jpg",
              og_alt=f"{ARTIST} wordmark over a collage of cover art", css_v=v["css"], jsonld=ld, crumbs=[("Home", site), ("Rights", url)])
    page = f"""{hd}
<body class="contact-page rights-page">
{topbar(root, has_about)}
<main id="main">
  <section class="section lounge contact" aria-labelledby="rights-title">
    <a class="back" href="{root}"><span aria-hidden="true">←</span> Home</a>
    <p class="eyebrow">bfo.mantis</p>
    <div class="lounge-title"><h1 id="rights-title">Rights</h1></div>
    <p class="support-line">All music, lyrics, cover art and images on this site are &copy; {ARTIST}. All rights reserved.</p>
    <p class="support-line">For licensing or usage requests, please get in touch through the <a href="{root}contact/">contact page</a>.</p>
  </section>
</main>

{footer(root, v["js"])}"""
    (ROOT / "rights").mkdir(exist_ok=True)
    (ROOT / "rights" / "index.html").write_text(page)
    return url


def build_about(releases, site, v, has_about, about, tagline):
    """about/: the same approved bio as the homepage About section and the press kit, plus existing links."""
    if not has_about: return None
    root = "../"; url = site + "about/"
    strip = lambda h: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h or "")).strip()
    desc = strip(about)
    ld = {"@context": "https://schema.org", "@type": "AboutPage", "@id": url + "#page", "name": f"About — {ARTIST}", "url": url,
          "description": trim_desc(desc), "inLanguage": "en", "isPartOf": {"@type": "WebSite", "name": ARTIST, "url": site},
          "about": {**music_group(site), "recordLabel": {"@type": "Organization", "name": LABEL_NAME}}}
    hd = head(root, title=f"About — {ARTIST}", desc=desc, url=url, og_image=site + "assets/img/og/home.jpg",
              og_alt=f"{ARTIST} wordmark over a collage of cover art", css_v=v["css"], jsonld=ld, crumbs=[("Home", site), ("About", url)])
    artist_li = "".join(f'<li><a class="store" href="{e(x["url"])}" target="_blank" rel="noopener" data-gc="event/artist/about/{slug_(x["name"])}">{e(x["name"])}{EXT}{NT}</a></li>'
                        for x in artist_links())
    page = f'''{hd}
<body class="about-page">
{topbar(root, has_about, current="about")}
<main id="main">
  <section class="section lounge about" aria-labelledby="about-title">
    <a class="back" href="{root}"><span aria-hidden="true">←</span> Home</a>
    <p class="eyebrow">Artist · {LABEL_NAME}</p>
    <div class="lounge-title"><h1 id="about-title">About</h1></div>
    {f'<p class="pk-tagline">{e(tagline)}</p>' if tagline else ""}
    <div class="about-body">{about}</div>
    <h2 class="lounge-sub" id="about-listen">Listen</h2>
    <ul class="store-row">{artist_li}</ul>
    {follow_block("about")}
    <p class="start-more"><a href="{root}start/">Start here</a> · <a href="{root}release/">Releases</a> · <a href="{root}library/">Library</a> · <a href="{root}press/">Press kit</a> · <a href="{root}contact/">Contact</a></p>
  </section>
</main>

{footer(root, v["js"])}'''
    (ROOT / "about").mkdir(exist_ok=True)
    (ROOT / "about" / "index.html").write_text(page)
    return url

# ---- Song pages (song/<slug>/): only songs whose lyrics Zach approved (content/song_pages.json) ----
SONGS = {}   # ISRC -> song page slug; set in main() from content/song_pages.json

def pub_isrc(x):
    """The ISRC to show publicly, or None. "PENDING-<release>-NN" keys are build-only placeholders for tracks whose
    ISRCs DistroKid hasn't issued yet; they are never rendered (credits, JSON-LD). Swap them for real ISRCs later."""
    return None if (not x or str(x).upper().startswith("PENDING-")) else x

def load_song_pages(releases):
    fp = ROOT / "content" / "song_pages.json"
    if not fp.exists(): return []
    by = {t["isrc"]: (r, t) for r in releases for t in r["tracks"]}
    out = []
    for x in json.loads(fp.read_text()).get("songs") or []:
        hit = by.get(x.get("isrc"))
        if not hit or not re.match(r"^[a-z0-9-]+$", x.get("slug") or ""):
            print(f"song_pages.json: {x.get('slug')!r} ({x.get('isrc')}) skipped (not on the site or bad slug)"); continue
        r, t = hit
        if t.get("lyrics") != "lyrics" or not r.get("lyrics_file"):
            print(f"song_pages.json: {x['slug']} skipped (no published lyrics on its release page)"); continue
        out.append({**x, "r": r, "t": t})
    return out

def yt_id(u):
    m = re.search(r"(?:youtu\.be/|v=|/embed/|/shorts/)([A-Za-z0-9_-]{11})", u or "")
    return m.group(1) if m else None

def song_jsonld(sp, site):
    r, t = sp["r"], sp["t"]; url = f"{site}song/{sp['slug']}/"
    d = {"@context": "https://schema.org", "@type": "MusicRecording", "@id": url + "#recording", "name": t["title"], "url": url,
         "byArtist": music_group(site), "datePublished": r["release_date"],
         "inAlbum": {"@type": "MusicAlbum", "@id": f"{site}release/{r['slug']}/#release", "name": r["title"], "url": f"{site}release/{r['slug']}/",
                     "albumReleaseType": "https://schema.org/" + ("AlbumRelease" if r["type"] == "album" else "SingleRelease")},
         "recordingOf": {"@type": "MusicComposition", "name": t["title"]},
         "copyrightHolder": {"@type": "Organization", "name": LABEL_NAME}, "copyrightYear": int(r["release_date"][:4])}
    if pub_isrc(t.get("isrc")): d["isrcCode"] = t["isrc"]
    if r.get("genre"): d["genre"] = r["genre"]
    if r.get("label"): d["recordLabel"] = {"@type": "Organization", "name": r["label"]}
    if r.get("cover"): d["image"] = image_object(site + r["cover"]["jpg"], site, caption=f"Cover art for {r['title']} by {ARTIST}")
    if t.get("preview"): d["audio"] = {"@type": "AudioObject", "contentUrl": site + t["preview"], "encodingFormat": "audio/mpeg", "description": "30-second preview"}
    vid = yt_id(t.get("visualizer_url"))
    if vid:
        d["subjectOf"] = {"@type": "VideoObject", "name": f"{t['title']} (official visualizer)", "url": t["visualizer_url"], "embedUrl": f"https://www.youtube.com/embed/{vid}",
                          "thumbnailUrl": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg", "uploadDate": r["release_date"],
                          "description": f"Official visualizer for {t['title']} by {ARTIST}."}
    same = [u for u in (t.get("youtube_music_url"), t.get("youtube_url")) if u]
    if same: d["sameAs"] = same
    story = t.get("blurb") or (r.get("blurb") if r["type"] == "single" else None)
    if story: d["description"] = story
    return d

def song_link(root, isrc, title):
    s = SONGS.get(isrc)
    return (f'<a class="songlink" href="{root}song/{s}/" aria-label="{e(title)}: song page with lyrics and credits">Song page</a>') if s else ""

def build_song(sp, songs, site, today, v, has_about):
    r, t = sp["r"], sp["t"]
    root = "../../"; url = f"{site}song/{sp['slug']}/"
    up, hid_up, hid_rel = updown(r, today)
    single = r["type"] == "single"
    where = "single" if single else f"track {t['n']} of {r['title']}"
    story = t.get("blurb") or (r.get("blurb") if single else None)
    desc = story or f"{t['title']}, a song by {ARTIST} ({where}, {r['release_date'][:4]}): lyrics, the story behind it, credits and where to listen."
    og_img = site + f"assets/img/og/{r['slug']}.jpg" if r.get("cover") else site + "assets/img/og/home.jpg"
    hd = head(root, title=f"{t['title']} lyrics — {ARTIST}", desc=desc, url=url, og_image=og_img,
              og_alt=f"Cover art for {r['title']} by {ARTIST}", og_type="music.song", css_v=v["css"], jsonld=song_jsonld(sp, site), crumbs=[("Home", site), ("Releases", site + "release/"), (r["title"], site + "release/" + r["slug"] + "/"), (t["title"], url)])
    # Listen: the release's direct store links, else its HyperFollow link (labelled Pre-save until the release date)
    stores = r.get("store_links") or []
    rel_lbl = "" if single else f' <span class="muted">({e(r["title"])})</span>'
    if stores:
        listen = (f'<div class="stores"><p class="stores-label" id="stores-label">Listen on{rel_lbl}</p><ul class="store-row" aria-labelledby="stores-label">'
                  + "".join(f'<li><a class="store" href="{e(x["url"])}" target="_blank" rel="noopener">{e(x["name"])}{EXT}{NT}</a></li>' for x in stores) + "</ul></div>")
    elif r.get("listen_url"):
        listen = (f'<a class="btn" href="{e(r["listen_url"])}" target="_blank" rel="noopener" data-gc="{presave_event(r, up)}">'
                  f'<svg viewBox="0 0 24 24" aria-hidden="true" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>'
                  f'<span class="js-released"{hid_rel}>Listen</span>{upcoming_span(up, 'Pre-save / listen')}{NT}</a>')
    else:
        listen = soon_label(r, up, hid_up)
    ytl = "".join(f'<a class="btn-alt" href="{e(u)}" target="_blank" rel="noopener" data-gc="event/store/{k}/{r["slug"]}">{lab}{NT}</a>'
                  for k, u, lab in (("youtube-music", t.get("youtube_music_url"), "This song on YouTube Music"), ("youtube", t.get("youtube_url"), "This song on YouTube")) if u)
    vis = ""
    vid = yt_id(t.get("visualizer_url"))
    if vid:
        vis = ('\n      <section class="song-sec song-vis" aria-labelledby="vis-title">\n        <h2 id="vis-title">Official visualizer</h2>\n'
               f'        <a class="vis-link" href="{e(t["visualizer_url"])}" target="_blank" rel="noopener" data-gc="event/visualizer/{sp["slug"]}">'
               f'<img src="https://i.ytimg.com/vi/{vid}/hqdefault.jpg" width="480" height="360" alt="" loading="lazy" decoding="async">'
               f'<span class="vis-play" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="M8 5v14l11-7z" fill="currentColor"/></svg></span>'
               f'<span class="vis-cap">Watch {e(t["title"])} on YouTube{NT}</span></a>\n      </section>')
    about = track_about_block(t, release_blurb=(r.get("blurb") if single else None))
    if about:
        story_html = about
    elif r.get("blurb"):
        # Album context only (not a per-track blurb): do not invent a "More about this track" heading.
        story_html = (f'<p class="blurb">{e(r["blurb"])}</p>' if single else
                      f'<p class="story-k">From the album <a href="{root}release/{r["slug"]}/">{e(r["title"])}</a></p><p class="blurb">{e(r["blurb"])}</p>')
    else:
        story_html = ""
    diss = diss_link_html(r["slug"], r["title"], song_slug=sp["slug"], song_title=t["title"])
    n = len(r["tracks"])
    track_of = "" if single else f" · track {t['n']} of {n}"
    credits = (f'<div><dt>Artist</dt><dd>{ARTIST}</dd></div>'
               f'<div><dt>{"Single" if single else "Album"}</dt><dd><a href="{root}release/{r["slug"]}/">{e(r["title"])}</a>{track_of}</dd></div>'
               f'<div><dt><span class="js-released"{hid_rel}>Released</span>{upcoming_span(up, 'Release date')}</dt><dd><time datetime="{r["release_date"]}">{e(r["release_date_display"])}</time></dd></div>'
               + (f'<div><dt>Genre</dt><dd>{genre_link(root, r["genre"])}</dd></div>' if r.get("genre") else "")
               + (f'<div><dt>Label</dt><dd>{e(r["label"])}</dd></div>' if r.get("label") else "")
               + (f'<div><dt>ISRC</dt><dd><code>{e(t["isrc"])}</code></dd></div>' if pub_isrc(t.get("isrc")) else "")
               + (f'<div><dt>UPC</dt><dd><code>{e(r["upc"])}</code></dd></div>' if r.get("upc") else ""))
    sibs = [x for x in songs if x["r"]["slug"] == r["slug"] and x["slug"] != sp["slug"]]
    sib_items = "".join(f'<li><a href="{root}song/{x["slug"]}/">{e(x["t"]["title"])}</a></li>' for x in sibs)
    sib_html = (f'\n      <section class="song-sec" aria-labelledby="sib-title">\n        <h2 id="sib-title">More song pages from {e(r["title"])}</h2>\n'
                f'        <ul class="song-sibs">{sib_items}</ul>\n      </section>') if sibs else ""
    pv = pv_button(root, r, t) if t.get("preview") else ""
    pv_html = (f'<ol class="tracks song-pv"><li>{pv}<span class="pv-bar" aria-hidden="true"><span></span></span><span class="tt">30-second preview</span></li></ol>') if pv else ""
    bg = f' style="background-image:url(\'{root}{r["cover"]["jpg_small"]}\')"' if r.get("cover") else ""
    eyebrow = "Single" if single else f"Track {t['n']} of {e(r['title'])}"
    kind_l = "single" if single else "album"
    lyr_ssr = approved_lyrics_html(t.get("isrc"), r.get("lyrics_file"))
    page = f'''{hd}
<body class="release-page song-page">
{topbar(root, has_about)}
<main id="main">
  <div class="release-bg"{bg} aria-hidden="true"></div>
  <article class="release song" data-slug="{r["slug"]}" data-date="{r["release_date"]}" data-lyrics="{root}{r["lyrics_file"]}">
    <div class="cover-col"><div class="cover"><a href="{root}release/{r["slug"]}/" tabindex="-1" aria-hidden="true">{picture(root, r, "(max-width: 820px) 92vw, 560px", eager=True, big=True, alt="")}</a></div>
      <p class="art-copy">Artwork &copy; {r["release_date"][:4]} {LABEL_NAME}. All rights reserved.</p></div>
    <div class="release-body">
      <a class="back" href="{root}release/{r["slug"]}/"><span aria-hidden="true">←</span> {e(r["title"])}</a>
      <p class="eyebrow">Song · {eyebrow}{upcoming_span(up, ' · Upcoming')}</p>
      <h1 style="--fit:{word_fit(t["title"]) or 1}">{e(t["title"])}</h1>
      <p class="by">{ARTIST}</p>
      {story_html}
      {diss}{pv_html}
      <div class="listen">{listen}{ytl}</div>
      <section class="song-sec song-lyr" aria-labelledby="lyr-title">
        <h2 id="lyr-title">Lyrics</h2>
        <div class="lyrics song-lyrics"{(" data-isrc=\"" + e(t["isrc"]) + "\"") if pub_isrc(t.get("isrc")) else ""} aria-live="polite">{lyr_ssr or "Loading lyrics…"}</div>
        {"" if lyr_ssr else '<noscript><p class="muted">Turn on JavaScript to see the lyrics.</p></noscript>'}
        <p class="lcopy">Lyrics &copy; {r["release_date"][:4]} {LABEL_NAME}. All rights reserved.</p>
      </section>{vis}
      <section class="song-sec" aria-labelledby="cred-title">
        <h2 id="cred-title">Credits and details</h2>
        <dl class="song-facts">{credits}</dl>
      </section>{sib_html}
      <p class="song-more"><a href="{root}release/{r["slug"]}/">Open the {kind_l}</a> · <a href="{root}song/">All song pages</a></p>
    </div>
  </article>
</main>

{footer(root, v["js"])}'''
    d = ROOT / "song" / sp["slug"]; d.mkdir(parents=True, exist_ok=True)
    (d / "index.html").write_text(page)
    return url

def song_index_html(root, songs):
    """Song pages grouped by release (newest release first)."""
    groups = {}
    for x in songs: groups.setdefault(x["r"]["slug"], []).append(x)
    out = []
    for slug, xs in sorted(groups.items(), key=lambda kv: (kv[1][0]["r"]["release_date"], kv[0]), reverse=True):
        r = xs[0]["r"]
        items = "".join(f'<li><a href="{root}song/{x["slug"]}/">{e(x["t"]["title"])}</a></li>' for x in sorted(xs, key=lambda x: x["t"]["n"]))
        kind = "Single" if r["type"] == "single" else "Album"
        out.append(f'<li><h2 class="si-rel"><a href="{root}release/{r["slug"]}/">{e(r["title"])}</a> <span class="muted">{kind} · {r["release_date"][:4]}</span></h2>'
                   f'<ul class="song-sibs">{items}</ul></li>')
    return f'<ul class="song-index">{"".join(out)}</ul>'

def build_songs(releases, songs, site, today, v, has_about):
    d = ROOT / "song"
    keep = {x["slug"] for x in songs}
    if d.exists():
        for sub in d.iterdir():
            if sub.is_dir() and sub.name not in keep:
                for f in sub.iterdir(): f.unlink()
                sub.rmdir()
    urls = [build_song(x, songs, site, today, v, has_about) for x in songs]
    root = "../"; url = site + "song/"
    desc = f"Lyrics pages for {len(songs)} {ARTIST} songs: the official lyrics, the story behind each song, credits, ISRC and where to listen."
    ld = {"@context": "https://schema.org", "@type": "CollectionPage", "@id": url + "#page", "name": f"Song pages — {ARTIST}", "url": url,
          "description": trim_desc(desc), "inLanguage": "en", "isPartOf": {"@type": "WebSite", "name": ARTIST, "url": site},
          "mainEntity": {"@type": "ItemList", "numberOfItems": len(songs), "itemListElement": [
              {"@type": "ListItem", "position": k + 1, "url": f"{site}song/{x['slug']}/", "name": x["t"]["title"]} for k, x in enumerate(songs)]}}
    hd = head(root, title=f"Song pages and lyrics — {ARTIST}", desc=desc, url=url, og_image=site + "assets/img/og/home.jpg",
              og_alt=f"{ARTIST} wordmark over a collage of cover art", css_v=v["css"], jsonld=ld, crumbs=[("Home", site), ("Song pages", url)])
    page = f'''{hd}
<body class="genre-page songs-index">
{topbar(root, has_about, current="releases")}
<main id="main">
  <header class="section genre-head">
    <a class="back" href="{root}release/"><span aria-hidden="true">←</span> All releases</a>
    <p class="eyebrow">Lyrics</p>
    <h1>Song pages</h1>
    <p class="genre-stats">{len(songs)} songs with official lyrics, the story behind each one, credits and where to listen. More are added as their lyrics are confirmed.</p>
  </header>
  <section class="section" aria-label="Songs by release">{song_index_html(root, songs)}</section>
</main>

{footer(root, v["js"])}'''
    d.mkdir(exist_ok=True); (d / "index.html").write_text(page)
    return [url] + urls

def soon_label(r, up, hid_up, wrap="div"):
    """No store links and no listen link yet: a non-link "Coming <date>" label while the release is upcoming.
    It carries js-upcoming, so app.js hides it on release day; nothing replaces it (no button, no broken link)."""
    if not up: return ""
    lbl = "Coming " + short_date(r["release_date"]).rsplit(",", 1)[0]
    return f'<{wrap} class="buy js-upcoming"{hid_up}><span class="soon-tag">{e(lbl)}</span></{wrap}>'

def presave_event(r, up):
    """GoatCounter event for the HyperFollow button: event/presave/... while upcoming, event/store/hyperfollow/... once out."""
    return f'event/presave/hyperfollow/{r["slug"]}' if up else f'event/store/hyperfollow/{r["slug"]}'

# ---- Release press pages (press/<slug>/) ----
def load_press_notes():
    fp = ROOT / "content" / "press_notes.json"
    return (json.loads(fp.read_text()).get("releases") or {}) if fp.exists() else {}

def first_sentence(s):
    s = re.sub(r"\s+", " ", s or "").strip()
    m = re.match(r"(.+?[.!?])(?=\s+[A-Z0-9\"'“‘]|$)", s)
    return m.group(1) if m else s

def press_pitch(r, notes):
    n = notes.get(r["slug"]) or {}
    if n.get("pitch_line"): return n["pitch_line"], "promo"
    if r.get("blurb"): return first_sentence(r["blurb"]), "blurb"
    return None, None

def build_release_press(r, site, today, v, has_about, press_contact, notes):
    root = "../../"; url = f"{site}press/{r['slug']}/"
    up, hid_up, hid_rel = updown(r, today)
    kind = "Album" if r["type"] == "album" else "Single"
    pitch, _src = press_pitch(r, notes)
    ffo = (notes.get(r["slug"]) or {}).get("for_fans_of")
    desc = f"Press info for {r['title']} by {ARTIST} ({kind.lower()}, {r['release_date_display']}): " + (pitch or "release facts, cover art download, listening link and contact.")
    og_img = site + f"assets/img/og/{r['slug']}.jpg" if r.get("cover") else site + "assets/img/og/home.jpg"
    ld = {"@context": "https://schema.org", "@type": "WebPage", "@id": url + "#page", "name": f"{r['title']}: press info — {ARTIST}", "url": url,
          "description": trim_desc(desc), "inLanguage": "en", "isPartOf": {"@type": "WebSite", "name": ARTIST, "url": site},
          "about": {"@type": "MusicAlbum", "@id": f"{site}release/{r['slug']}/#release", "name": r["title"], "url": f"{site}release/{r['slug']}/",
                    "datePublished": r["release_date"], "byArtist": {"@type": "MusicGroup", "name": ARTIST}}}
    hd = head(root, title=f"{r['title']}: press info — {ARTIST}", desc=desc, url=url, og_image=og_img,
              og_alt=f"Cover art for {r['title']} by {ARTIST}", css_v=v["css"], jsonld=ld, crumbs=[("Home", site), ("Press kit", site + "press/"), (r["title"], url)])
    stores = r.get("store_links") or []
    if stores:
        listen = ('<ul class="pk-stores">' + "".join(f'<li><a class="store" href="{e(x["url"])}" target="_blank" rel="noopener">{e(x["name"])}{NT}</a></li>' for x in stores) + "</ul>")
    elif r.get("listen_url"):
        listen = (f'<p><a class="btn" href="{e(r["listen_url"])}" target="_blank" rel="noopener" data-gc="{presave_event(r, up)}">'
                  f'<span class="js-released"{hid_rel}>Listen</span>{upcoming_span(up, 'Pre-save / listen')}{NT}</a></p>')
    else:
        listen = soon_label(r, up, hid_up, "p")
    cover = (f'<a class="btn-alt" href="{root}{r["cover"]["jpg"]}" download="{r["slug"]}-cover-800.jpg" data-gc="event/press/cover/{r["slug"]}">'
             f'Download cover art (JPG, 800 × 800)</a>') if r.get("cover") else ""
    facts = (f'<div><dt><span class="js-released"{hid_rel}>Released</span>{upcoming_span(up, 'Release date')}</dt><dd><time datetime="{r["release_date"]}">{e(r["release_date_display"])}</time></dd></div>'
             f'<div><dt>Type</dt><dd>{kind}{f" · {len(r["tracks"])} tracks" if r["type"] == "album" else ""}</dd></div>'
             + (f'<div><dt>Genre</dt><dd>{genre_link(root, r["genre"])}</dd></div>' if r.get("genre") else "")
             + (f'<div><dt>Label</dt><dd>{e(r["label"])}</dd></div>' if r.get("label") else "")
             + (f'<div><dt>UPC</dt><dd>{e(r["upc"])}</dd></div>' if r.get("upc") else ""))
    page = f'''{hd}
<body class="press-page release-press">
{topbar(root, has_about, current="press")}
<main id="main">
  <section class="section press" aria-labelledby="rp-title">
    <a class="back" href="{root}press/"><span aria-hidden="true">←</span> Press kit</a>
    <p class="eyebrow">Press info · {kind}{upcoming_span(up, ' · Upcoming')}</p>
    <div class="rp-head">
      <div class="rp-cover">{picture(root, r, "(max-width: 600px) 60vw, 260px", eager=True, alt=f"Cover art for {r['title']} by {ARTIST}")}</div>
      <div class="rp-body">
        <h1 id="rp-title">{e(r["title"])}</h1>
        <p class="by">{ARTIST}</p>
        {f'<p class="pk-tagline rp-pitch">{e(pitch)}</p>' if pitch else ""}
        {f'<p class="rp-ffo"><strong>For fans of:</strong> {e(ffo)}</p>' if ffo else ""}
        <dl class="pk-facts rp-facts">{facts}</dl>
        <div class="pk-downloads">{cover}<a class="btn-alt" href="{root}release/{r["slug"]}/">Release page</a></div>
      </div>
    </div>
    <p class="art-copy">Artwork &copy; {r["release_date"][:4]} {LABEL_NAME}. Provided for press and editorial use.</p>
  </section>
  {f"""<section class="section" aria-labelledby="rp-about">
    <div class="section-head"><h2 id="rp-about">About the release</h2></div>
    <p class="blurb">{e(r["blurb"])}</p>
  </section>""" if r.get("blurb") else ""}
  <section class="section" aria-labelledby="rp-listen">
    <div class="section-head"><h2 id="rp-listen">Listen</h2></div>
    {listen}
  </section>
  <section class="section" aria-labelledby="rp-contact">
    <div class="section-head"><h2 id="rp-contact">Contact</h2></div>
    {contact_html(root, press_contact, "press-" + r["slug"])}
  </section>
</main>

{footer(root, v["js"])}'''
    d = ROOT / "press" / r["slug"]; d.mkdir(parents=True, exist_ok=True)
    (d / "index.html").write_text(page)
    return url

def build_release_presses(releases, site, today, v, has_about, press_contact):
    notes = load_press_notes()
    keep = {r["slug"] for r in releases}
    pd = ROOT / "press"
    if pd.exists():
        for sub in pd.iterdir():
            if sub.is_dir() and sub.name not in keep:
                for f in sub.iterdir(): f.unlink()
                sub.rmdir()
    urls = [build_release_press(r, site, today, v, has_about, press_contact, notes) for r in releases]
    missing = [r["slug"] for r in releases if not press_pitch(r, notes)[0]]
    if missing: print("press pages without a pitch line:", ", ".join(missing))
    return urls

def milestones_html(root, releases, where):
    """Small 'visible proof' strip (home + press kit). Only facts the site can verify from its own data:
    release/track counts (the catalog), first release date, and the country count from content/community_countries.json
    (DistroKid YouTube stats). No placements, quotes or playlist adds are shown until one has a source on file."""
    ntr = sum(len(r["tracks"]) for r in releases)
    first = min(releases, key=lambda r: r["release_date"])["release_date"]
    d = date.fromisoformat(first)
    items = [(str(len(releases)), "releases", None), (str(ntr), "tracks", None)]
    cp = ROOT / "content" / "community_countries.json"
    if cp.exists():
        cd = json.loads(cp.read_text()); n = len(cd.get("countries") or [])
        if n:
            rd = cd.get("report_date")
            note = "YouTube listening, last 12 months" + (f" (DistroKid stats, {date.fromisoformat(rd).strftime('%b')} {date.fromisoformat(rd).day}, {rd[:4]})" if rd else "")
            items.append((str(n), "countries listening", note))
    items.append((d.strftime("%b ") + str(d.day) + ", " + str(d.year), "first release", None))
    lis = "".join(f'<li><strong>{e(a)}</strong> <span>{e(b)}</span>{f"<small>{e(n)}</small>" if n else ""}</li>' for a, b, n in items)
    link = f' <a class="ms-more" href="{root}community/">Where people listen</a>' if where == "home" else ""
    return f'<section class="milestones" aria-label="Milestones"><ul class="ms-list">{lis}</ul>{link}</section>'


def release_calendar_html(root, releases):
    """Factual chronological list of existing release titles and dates; no invented posts."""
    rows = sorted(releases, key=lambda r: (r["release_date"], r["title"]))
    items = "".join(
        f'<li><time datetime="{r["release_date"]}">{e(r["release_date_display"])}</time> · '
        f'<a href="{root}release/{r["slug"]}/">{e(r["title"])}</a> · {"Album" if r["type"]=="album" else "Single"}</li>'
        for r in rows)
    return f'''
  <section id="calendar" class="section cal-sec" aria-labelledby="cal-title">
    <div class="section-head"><h2 id="cal-title">Release calendar</h2><p class="count">{len(rows)} releases</p></div>
    <ol class="cal">{items}</ol>
  </section>'''


def build_releases_index(releases, site, today, v, has_about, songs=()):
    """release/: the whole discography on one shareable page (Songs and Instrumentals, albums and singles, newest first)."""
    root = "../"; url = site + "release/"
    albums = sum(r["type"] == "album" for r in releases); singles = len(releases) - albums
    ns, ni = track_counts(releases)
    desc = f"The {ARTIST} discography: {len(releases)} releases ({albums} albums, {singles} singles), {ns} songs and {ni} instrumentals on {LABEL_NAME}."
    ld = {"@context": "https://schema.org", "@type": "CollectionPage", "@id": url + "#page", "name": f"Releases — {ARTIST}", "url": url,
          "description": trim_desc(desc), "inLanguage": "en", "isPartOf": {"@type": "WebSite", "name": ARTIST, "url": site},
          "mainEntity": {"@type": "ItemList", "numberOfItems": len(releases), "itemListElement": [
              {"@type": "ListItem", "position": k + 1, "url": f"{site}release/{r['slug']}/",
               "item": {"@type": "MusicAlbum", "name": r["title"], "url": f"{site}release/{r['slug']}/", "datePublished": r["release_date"],
                        "byArtist": {"@type": "MusicGroup", "name": ARTIST}}} for k, r in enumerate(releases)]}}
    hd = head(root, title=f"Releases — {ARTIST}", desc=desc, url=url, og_image=site + "assets/img/og/home.jpg",
              og_alt=f"{ARTIST} wordmark over a collage of cover art", css_v=v["css"], jsonld=ld, crumbs=[("Home", site), ("Releases", url)])
    page = f'''{hd}
<body class="genre-page releases-page">
{topbar(root, has_about, current="releases")}
<main id="main">
  <header class="section genre-head">
    <a class="back" href="{root}"><span aria-hidden="true">←</span> Home</a>
    <p class="eyebrow">Discography</p>
    <h1>Releases</h1>
    <p class="genre-stats">{len(releases)} releases · {albums} albums · {singles} singles<span class="sep" aria-hidden="true"> · </span><span class="mix">{ns} songs · {ni} instrumentals</span></p>
    <p class="start-more"><a href="#songs">Songs</a> · <a href="#instrumentals">Instrumentals</a> · <a href="#calendar">Release calendar</a> · <a href="{root}genres/">Browse by genre</a>{f' · <a href="#song-pages">Song pages and lyrics</a>' if songs else ""}</p>
  </header>{cat_sections_html(root, releases, today)}{release_calendar_html(root, releases)}{f"""
  <section id="song-pages" class="section song-pages-sec" aria-labelledby="sp-title">
    <div class="section-head"><h2 id="sp-title">Song pages and lyrics</h2><a class="count" href="{root}song/">{len(songs)} songs</a></div>
    {song_index_html(root, songs).replace('<h2 class="si-rel">', '<h3 class="si-rel">').replace('</span></h2>', '</span></h3>')}
  </section>""" if songs else ""}
</main>

{footer(root, v["js"])}'''
    (ROOT / "release").mkdir(exist_ok=True)
    (ROOT / "release" / "index.html").write_text(page)
    return url

def build_genre_index(site):
    """genre/: there is no page here of its own (genre pages live at genre/<slug>/); send visitors to genres/."""
    (ROOT / "genre").mkdir(exist_ok=True)
    (ROOT / "genre" / "index.html").write_text(f'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>Genres — {ARTIST}</title>
<link rel="canonical" href="{site}genres/">
<meta http-equiv="refresh" content="0; url=../genres/">
<script>location.replace("../genres/"+location.hash);</script>
<style>body{{background:#0b0b0f;color:#ecebf2;font:16px/1.6 system-ui,sans-serif;padding:40px}}a{{color:#c8ff4d}}</style>
</head>
<body><p>Redirecting… <a href="../genres/">Browse {ARTIST} by genre</a></p></body>
</html>
''')

def build_feed(releases, site, today):
    """feed.xml: RSS 2.0 of releases that are out as of `today` (newest first). Deterministic: dates come from the
    catalog, so the file only changes when a release goes live (or its data changes), never just because it was rebuilt."""
    from email.utils import format_datetime
    out = sorted((r for r in releases if date.fromisoformat(r["release_date"]) <= today), key=lambda r: (r["release_date"], r["title"]), reverse=True)
    pub = lambda r: format_datetime(datetime.combine(date.fromisoformat(r["release_date"]), datetime.min.time(), SITE_TZ))
    items = []
    for r in out:
        url = f"{site}release/{r['slug']}/"
        kind = "Album" if r["type"] == "album" else "Single"
        desc = r.get("blurb") or describe(r)
        img = f'\n      <enclosure url="{e(site + r["cover"]["jpg"])}" type="image/jpeg" length="{(ROOT / r["cover"]["jpg"]).stat().st_size}"/>' if r.get("cover") and (ROOT / r["cover"]["jpg"]).exists() else ""
        items.append(f"""    <item>
      <title>{e(r["title"])} ({kind.lower()})</title>
      <link>{e(url)}</link>
      <guid isPermaLink="true">{e(url)}</guid>
      <pubDate>{pub(r)}</pubDate>
      <category>{e(r.get("genre") or kind)}</category>
      <description>{e(desc)}</description>{img}
    </item>
""")
    last = pub(out[0]) if out else format_datetime(datetime(2026, 1, 1, tzinfo=SITE_TZ))
    (ROOT / "feed.xml").write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">
  <channel>
    <title>{ARTIST}: new releases</title>
    <link>{e(site)}</link>
    <atom:link href="{e(site)}feed.xml" rel="self" type="application/rss+xml"/>
    <description>New songs and instrumentals from {ARTIST} ({LABEL_NAME}).</description>
    <language>en</language>
    <lastBuildDate>{last}</lastBuildDate>
{"".join(items)}  </channel>
</rss>
""")
    return len(items)

def build_misc(releases, site, v, extra_urls=()):
    # old URL shim: release.html?r=<slug> -> release/<slug>/
    slugs = json.dumps([r["slug"] for r in releases])
    (ROOT / "release.html").write_text(f'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>{ARTIST}</title>
<script>(function(){{var s=(new URLSearchParams(location.search).get("r")||"").trim().toLowerCase().replace(/^\/+|\/+$/g,""),k={slugs};location.replace(s&&k.indexOf(s)>-1?"release/"+encodeURIComponent(s)+"/":"./");}})();</script>
<style>body{{background:#0b0b0f;color:#ecebf2;font:16px/1.6 system-ui,sans-serif;padding:40px}}a{{color:#c8ff4d}}</style>
</head>
<body><p>Redirecting… <a href="./">Go to {ARTIST}</a></p></body>
</html>
''')
    # 404: self-contained (works at any URL depth; links are root-absolute on purpose)
    (ROOT / "404.html").write_text(f'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<meta name="theme-color" content="#0b0b0f">
<title>Page not found — {ARTIST}</title>{goatcounter_tag()}
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<style>
@font-face{{font-family:Syne;font-weight:700 800;font-display:swap;src:url(/assets/fonts/syne-latin.woff2) format("woff2")}}
@font-face{{font-family:Inter;font-weight:400 700;font-display:swap;src:url(/assets/fonts/inter-latin.woff2) format("woff2")}}
*{{box-sizing:border-box}}html,body{{height:100%}}
body{{margin:0;background:#0b0b0f radial-gradient(90% 70% at 20% 100%,rgba(200,255,77,.07),transparent 60%);color:#ecebf2;font:400 16px/1.6 Inter,system-ui,sans-serif;display:flex;flex-direction:column}}
header{{padding:14px clamp(16px,4vw,40px);border-bottom:1px solid #262632}}
.brand{{font:800 1.25rem/1 Syne,system-ui,sans-serif;color:#ecebf2;text-decoration:none}}.brand span,.big span{{color:#c8ff4d}}
main{{flex:1;display:flex;align-items:center;padding:clamp(32px,8vw,96px) clamp(16px,4vw,40px)}}
.wrap{{max-width:1240px;width:100%;margin:0 auto}}
.k{{margin:0 0 8px;text-transform:uppercase;letter-spacing:.2em;font-size:.78rem;color:#c8ff4d;font-weight:600}}
.big{{font:800 clamp(5rem,22vw,14rem)/.85 Syne,system-ui,sans-serif;letter-spacing:-.05em;margin:0}}
h1{{font:700 clamp(1.5rem,3.5vw,2.2rem)/1.15 Syne,system-ui,sans-serif;margin:22px 0 8px;letter-spacing:-.02em}}
p.m{{color:#a3a2b3;margin:0 0 28px;max-width:46ch}}
.row{{display:flex;flex-wrap:wrap;gap:10px}}
.btn{{display:inline-flex;align-items:center;gap:8px;background:#c8ff4d;color:#0b0b0f;font-weight:700;text-decoration:none;padding:13px 22px;border-radius:999px}}
.ghost{{display:inline-flex;align-items:center;border:1px solid #3a3a4a;color:#ecebf2;text-decoration:none;padding:12px 18px;border-radius:999px;font-weight:500}}
.ghost:hover{{border-color:#c8ff4d}}.btn:hover{{box-shadow:0 10px 30px -8px rgba(200,255,77,.5)}}
:focus-visible{{outline:3px solid #c8ff4d;outline-offset:3px;border-radius:8px}}
footer{{padding:22px clamp(16px,4vw,40px);color:#a3a2b3;font-size:.9rem;border-top:1px solid #262632}}
</style>
</head>
<body>
<header><a class="brand" href="/">bfo<span>.</span>mantis</a></header>
<main id="main"><div class="wrap">
  <p class="k">Error 404</p>
  <p class="big" aria-hidden="true">4<span>0</span>4</p>
  <h1>This page doesn’t exist.</h1>
  <p class="m">The link may be old or mistyped. Everything from {ARTIST} is on the home page.</p>
  <div class="row"><a class="btn" href="/">Back to home</a><a class="ghost" href="/release/">Releases</a><a class="ghost" href="/start/">Start here</a><a class="ghost" href="/contact/">Contact</a></div>
</div></main>
<footer>Music, lyrics, artwork and audio previews &copy; {COPY_YEAR} {LABEL_NAME}. All rights reserved.</footer>
</body>
</html>
''')
    newest = max((r["release_date"] for r in releases), default="2026-07-04")
    by_slug = {r["slug"]: r["release_date"] for r in releases}
    lastmod = {site: newest}
    urls = [site]
    for r in releases:
        u = f"{site}release/{r['slug']}/"
        urls.append(u); lastmod[u] = r["release_date"]
    for path in ["genres/", "lounge/", "press/", "links/", "community/", "help/", "start/", "merch/", "lounge/sample/", "rights/"]:
        u = site + path
        urls.append(u); lastmod[u] = newest
    if HAS_SUPPORTERS:
        u = site + "supporters/"; urls.append(u); lastmod[u] = newest
    for g, rs in genre_groups(releases):
        u = f"{site}genre/{genre_slug(g)}/"
        urls.append(u); lastmod[u] = max((x["release_date"] for x in rs), default=newest)
    for u in extra_urls:
        urls.append(u)
        # song/<slug>/, press/<slug>/, library/<slug>/, about/, contact/, release/ index
        parts = u[len(site):].strip("/").split("/")
        if parts and parts[0] in ("song", "press", "library") and len(parts) >= 2:
            # library articles keyed by release when possible; song/press by their slug or parent release
            slug = parts[1]
            lastmod[u] = by_slug.get(slug, next((d for s, d in by_slug.items() if s in slug or slug in s), newest))
            if parts[0] == "library":
                lib_rel = next((x.get("release") for x in load_library() if x["slug"] == slug), None)
                if lib_rel in by_slug:
                    lastmod[u] = by_slug[lib_rel]
        else:
            lastmod[u] = newest
    # stable unique order
    seen = set(); ordered = []
    for u in urls:
        if u not in seen:
            seen.add(u); ordered.append(u)
    def sm_entry(u):
        d = lastmod.get(u) or newest
        return f"  <url><loc>{e(u)}</loc><lastmod>{d}</lastmod></url>\n"
    (ROOT / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' +
                                      "".join(sm_entry(u) for u in ordered) + "</urlset>\n")
    # Approved official lyrics are also server-rendered into song pages and those tracks' release expanders.
    # Unapproved lyrics stay in assets/data/lyrics/*.json only (fetched on demand). robots.txt keeps the JSON out of search.
    # GitHub Pages can't send X-Robots-Tag headers, so robots.txt is the lever.
    (ROOT / "robots.txt").write_text(f"User-agent: *\nAllow: /\nDisallow: /assets/data/lyrics/\nDisallow: /assets/data/search.json\nDisallow: /media/\n\nSitemap: {site}sitemap.xml\n")
    (ROOT / "site.webmanifest").write_text(json.dumps({
        "name": ARTIST, "short_name": ARTIST, "start_url": "./", "display": "standalone",
        "background_color": "#0b0b0f", "theme_color": "#0b0b0f",
        "icons": [{"src": "assets/img/icon-192.png", "sizes": "192x192", "type": "image/png"},
                  {"src": "assets/img/icon-512.png", "sizes": "512x512", "type": "image/png"}]}, indent=1) + "\n")

def start_queue(root, releases):
    """The Start here ten as a play queue for the mini-player (data-queue on a .q-play button); [] when none."""
    p = ROOT / "content" / "start.json"
    if not p.exists():
        return []
    R = {r["slug"]: r for r in releases}; q = []
    for it in json.loads(p.read_text())["items"]:
        r = R.get(it["release"])
        t = next((x for x in (r or {}).get("tracks", []) if x["n"] == it["track"]), None)
        if t and t.get("preview"):
            q.append({"src": root + t["preview"], "title": t["title"], "rel": r["title"], "href": f'{root}release/{r["slug"]}/',
                      "art": root + r["cover"]["jpg_small"] if r.get("cover") else ""})
    return q

def queue_button(root, releases, gc="start", cls=""):
    q = start_queue(root, releases)
    if not q:
        return ""
    data = e(json.dumps(q, ensure_ascii=False, separators=(",", ":")))
    return (f'<button type="button" class="q-play{(" " + cls) if cls else ""}" data-qname="Start here" data-gcq="{gc}" data-queue="{data}">'
            f'{PLAY_ICON}{PAUSE_ICON}<span>Play the Start here ten</span></button>')

def build_start(releases, site, v, has_about):
    """'Start here': ten essential tracks for new listeners, from content/start.json (user-approved picks)."""
    p = ROOT / "content" / "start.json"
    if not p.exists():
        return 0
    cfg = json.loads(p.read_text())
    R = {r["slug"]: r for r in releases}
    root = "../"; url = site + "start/"
    h1 = cfg.get("heading") or "Ten tracks to start with"
    intro = cfg["intro"] if isinstance(cfg["intro"], list) else [cfg["intro"]]
    desc = cfg.get("description") or intro[0]
    items = []
    for i, it in enumerate(cfg["items"], 1):
        r = R.get(it["release"])
        t = next((x for x in (r or {}).get("tracks", []) if x["n"] == it["track"]), None)
        if not t:
            print(f"start: skipped missing {it['release']} #{it['track']}"); continue
        cat = "Instrumental" if r.get("category") == "instrumental" else "Song"
        where = f'track {t["n"]} of {e(r["title"])}' if r["type"] == "album" else "single"
        song = (SONGS or {}).get(t["isrc"])
        href = (f'{root}song/{song}/' if song else
                f'{root}release/{r["slug"]}/' + (f'#t{t["n"]}' if r["type"] == "album" else ""))
        items.append(f'''<li><span class="num">{i}</span><span class="art">{picture(root, r, "72px", alt="")}{pv_button(root, r, t)}</span>
  <div class="ess-body"><h2><a href="{href}">{e(t["title"])}</a></h2><p class="meta">{cat} · {e(r.get("genre") or "")} · {where}</p><p class="why">{e(it["reason"])}</p></div>
  <span class="pv-bar" aria-hidden="true"><span></span></span></li>''')
    ld = {"@context": "https://schema.org", "@type": "WebPage", "@id": url + "#page", "name": f"{cfg['title']} — {ARTIST}", "url": url,
          "description": desc, "inLanguage": "en", "isPartOf": {"@type": "WebSite", "name": ARTIST, "url": site}, "about": music_group(site)}
    hd = head(root, title=f"{cfg['title']}: {h1} — {ARTIST}", desc=desc, url=url, og_image=site + "assets/img/og/home.jpg",
              og_alt=f"{ARTIST} wordmark over a collage of cover art", css_v=v["css"], jsonld=ld, crumbs=[("Home", site), ("Start here", url)])
    page = f'''{hd}
<body class="start-page">
{topbar(root, has_about, current="start")}
<main id="main">
  <section class="section start" aria-labelledby="start-title">
    <p class="eyebrow">{e(cfg["title"])}</p>
    <h1 id="start-title">{h1}</h1>
    {"".join(f'<p class="lead">{e(x)}</p>' for x in intro)}
    <p class="q-row">{queue_button(root, releases, "start")}<span class="q-note">30-second previews, one after another</span></p>
    <ol class="ess tracks">{"".join(items)}</ol>
    {f'<p class="start-closing">{e(cfg["closing"])}</p>' if cfg.get("closing") else ""}
    <p class="start-more"><a href="{root}#songs">Browse all songs</a> · <a href="{root}#instrumentals">Instrumentals</a> · <a href="{root}genres/">Genres</a></p>
  </section>
</main>

{footer(root, v["js"])}'''
    (ROOT / "start").mkdir(exist_ok=True)
    (ROOT / "start" / "index.html").write_text(page)
    return len(items)

def main(site_url="https://bfo-mantis.github.io/", images=True):
    site = site_url.rstrip("/") + "/"
    data = json.loads((ROOT / "assets" / "data" / "releases.json").read_text())
    releases = data["releases"]
    global GOATCOUNTER
    GOATCOUNTER = data.get("goatcounter_code")
    today = site_today()
    about = about_html(); has_about = bool(about)
    albums = sum(r["type"] == "album" for r in releases); singles = len(releases) - albums
    if images:
        ns, ni = track_counts(releases)
        build_images(releases, f"{ns} songs · {ni} instrumentals")
    _LYRICS_CACHE.clear()
    v = {"css": asset_hash("css/style.css"), "js": asset_hash("js/app.js")}
    global SEARCH_V, DISCORD, MEMBERS, PATREON, LOUNGE_CTA, DISS_LINKS, LIB_LINKS, SONG_DISS_LINKS, SONG_LIB_LINKS
    DISS_LINKS, SONG_DISS_LINKS = dissertation_links({r["slug"] for r in releases})
    LIB_LINKS = {x["release"]: (x["slug"], x["title"], x["release_label"]) for x in load_library()
                 if x.get("release") in {r["slug"] for r in releases} and not x.get("song")}
    SONG_LIB_LINKS = {x["song"]: (x["slug"], x["title"], x["release_label"]) for x in load_library() if x.get("song")}
    DISCORD = data.get("discord_url")
    MEMBERS = data.get("members_url"); PATREON = data.get("donate_url")
    global HAS_SUPPORTERS
    HAS_SUPPORTERS = bool(load_supporters())
    LOUNGE_CTA = LOUNGE_CTA_LIVE if MEMBERS else LOUNGE_CTA_SOON
    idx_bytes = build_search_index(releases, has_about, about)
    SEARCH_V = asset_hash("assets/data/search.json")
    global SONGS
    songs = load_song_pages(releases)
    SONGS = {x["isrc"]: x["slug"] for x in songs}
    DISS_LINKS, SONG_DISS_LINKS = dissertation_links({r["slug"] for r in releases}, {x["slug"] for x in songs})
    for sl in list(SONG_LIB_LINKS):
        if sl not in {x["slug"] for x in songs}:
            print(f"library.json: song {sl!r} has no song page; no song-page thesis link")
    build_home(releases, site, today, v, has_about, about, data.get("donate_url"), data.get("email_signup_url"))
    rel = ROOT / "release"
    keep = {r["slug"] for r in releases}
    if rel.exists():
        for d in rel.iterdir():
            if d.is_dir() and d.name not in keep:
                for f in d.iterdir(): f.unlink()
                d.rmdir()
    for i in range(len(releases)):
        build_release(releases, i, site, today, v, has_about)
    groups = build_genres(releases, site, today, v, has_about)
    build_lounge(site, v, has_about, data.get("members_url"), data.get("email_signup_url"))
    bl = ROOT / "content" / "blurbs.json"
    tagline = (json.loads(bl.read_text()).get("artist") or {}).get("tagline") if bl.exists() else None
    zsize = build_press(releases, site, v, has_about, about, tagline, data.get("press_contact"))
    build_links(releases, site, today, v, has_about, tagline)
    build_community(releases, site, v, has_about, data.get("community_url"))
    build_help(site, v, has_about)
    n_sup = build_supporters(site, v, has_about)
    build_lounge_sample(releases, site, v, has_about)
    n_start = build_start(releases, site, v, has_about)
    n_merch = build_merch(releases, site, v, has_about, data.get("merch_url"), data.get("merch_items"))
    song_urls = build_songs(releases, songs, site, today, v, has_about)
    press_urls = build_release_presses(releases, site, today, v, has_about, data.get("press_contact"))
    extra = [build_releases_index(releases, site, today, v, has_about, songs), build_contact(site, v, has_about, data.get("press_contact")),
             build_rights(site, v, has_about),
             build_about(releases, site, v, has_about, about, tagline)]
    build_genre_index(site)
    n_feed = build_feed(releases, site, today)
    build_misc(releases, site, v, [u for u in extra if u] + build_library(releases, site, v, has_about) + song_urls + press_urls)
    print(f"search index: assets/data/search.json {idx_bytes / 1024:.0f} KB")
    print("genres:", ", ".join(f"{g} ({len(rs)} releases, {sum(len(r['tracks']) for r in rs)} tracks)" for g, rs in groups))
    print(f"pages: index + {len(releases)} release pages + genres index + {len(groups)} genre pages + lounge + press + links + community + help + start ({n_start} essentials) + supporters ({n_sup} names) + merch ({n_merch} items, {"live" if data.get("merch_url") else "coming soon"}) (covers zip {zsize / 1e6:.1f} MB) + 404 + release.html shim | sitemap urls: {len(releases) + 11 + len(groups)} | about section: {'shown' if has_about else 'hidden (content/about.html empty)'}")

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--site-url", default="https://bfo-mantis.github.io/")
    ap.add_argument("--skip-images", action="store_true")
    a = ap.parse_args()
    main(a.site_url, not a.skip_images)
