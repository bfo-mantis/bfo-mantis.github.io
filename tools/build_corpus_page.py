#!/usr/bin/env python3
"""Generate the unlinked, noindex bfo.mantis authorized corpus dump under /corpus/.

Source of truth: the Corpus Catalog Bot's export (/workspace/corpus-dump/authorized_corpus_export.json),
produced by build_corpus_export.py. This script never reads lyrics from site pages.

Writes (deterministically):
  corpus/index.html              full corpus: header note, search box, table of contents, every release and track
  corpus/<release-slug>/index.html   the same content for one release (for reading in parts)
  corpus/corpus.txt              plain-text copy of the full corpus
  corpus/corpus.json             machine-readable copy built from the same export
  corpus/build-info.json         export sha256, registry_sha256, counts, output hashes

Refuses to run if any track has lyrics_withheld set, empty lyrics, or a lyrics sha256 that does not
match its lyrics_sha256. Lyric text is written exactly as supplied (HTML-escaped only).

Run AFTER tools/build_data.py and tools/build_pages.py. See tools/CORPUS_PAGE.md.
"""
import argparse, hashlib, html, json, re, shutil, sys, unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_EXPORT = Path("/workspace/corpus-dump/authorized_corpus_export.json")
SITE = "https://bfo-mantis.github.io/"
HEADER_NOTE = ("This page is the authorized bfo.mantis lyrical corpus dump for analysis. "
               "The bfo.mantis corpus catalog remains the source of truth.")
ROBOTS = '<meta name="robots" content="noindex, nofollow">'
EIGHT = ["sovereign-tongue", "pure-fury", "one-man-the-ghost", "ruby-ridge",
         "road-to-hell", "solution-or-problem", "qualified-impunity", "hero-or-zero"]

CSS = """body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;max-width:60rem;margin:1.5rem auto;padding:0 1rem;line-height:1.45;color:#111;background:#fff}
pre.lyrics{white-space:pre-wrap;overflow-wrap:anywhere;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:.95rem;background:#f6f6f6;border:1px solid #ddd;padding:.75rem;margin:.5rem 0 1.5rem}
article.track{border-top:1px solid #ccc;padding-top:.5rem}section.release{margin-top:2rem}
p.meta{color:#444;font-size:.9rem;margin:.2rem 0}nav.toc ol{margin:.2rem 0 .8rem}nav.toc>ol>li{margin-bottom:.4rem}
.note{border-left:4px solid #888;padding:.25rem .75rem;background:#fafafa}#corpus-search{font-size:1rem;padding:.3rem;width:min(28rem,100%)}
[hidden]{display:none!important}"""

JS = """(function(){var q=document.getElementById('corpus-search');if(!q)return;var st=document.getElementById('search-status');
var tracks=[].slice.call(document.querySelectorAll('article.track'));var rels=[].slice.call(document.querySelectorAll('section.release'));
var toc=[].slice.call(document.querySelectorAll('nav.toc li[data-track]'));var tocRel=[].slice.call(document.querySelectorAll('nav.toc li[data-release]'));
var idx=tracks.map(function(a){return a.textContent.toLowerCase();});
function run(){var s=q.value.trim().toLowerCase();var n=0;var vis={};
tracks.forEach(function(a,i){var ok=!s||idx[i].indexOf(s)!==-1;a.hidden=!ok;if(ok){n++;vis[a.id]=1;}});
toc.forEach(function(li){li.hidden=!!s&&!vis[li.getAttribute('data-track')];});
rels.forEach(function(r){var any=[].slice.call(r.querySelectorAll('article.track')).some(function(a){return !a.hidden;});r.hidden=!!s&&!any;});
tocRel.forEach(function(li){var any=[].slice.call(li.querySelectorAll('li[data-track]')).some(function(x){return !x.hidden;});li.hidden=!!s&&!any;});
st.textContent=s?(n+' of '+tracks.length+' tracks match'):'';}
q.addEventListener('input',run);})();"""


def slugify(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return s


def sha(b):
    return hashlib.sha256(b).hexdigest()


def track_anchor(t):
    return f"isrc-{t['isrc'].lower()}" if t["isrc"] else f"track-{t['slug']}"


def load(export_path):
    raw = export_path.read_bytes()
    d = json.loads(raw)
    tracks = sorted(d["tracks"], key=lambda t: t["order"])
    problems = []
    if d.get("track_count") != len(tracks):
        problems.append(f"track_count {d.get('track_count')} != {len(tracks)} tracks")
    for t in tracks:
        if t.get("lyrics_withheld"):
            problems.append(f"{t['slug']}: lyrics_withheld is set")
        if not (t.get("lyrics") or "").strip():
            problems.append(f"{t['slug']}: empty lyrics")
        elif sha(t["lyrics"].encode("utf-8")) != t.get("lyrics_sha256"):
            problems.append(f"{t['slug']}: lyrics sha256 mismatch")
    ids = [track_anchor(t) for t in tracks]
    if len(set(ids)) != len(ids):
        problems.append("duplicate track anchors")
    if problems:
        sys.exit("REFUSING to build corpus page:\n  " + "\n  ".join(problems))
    return raw, d, tracks


def group(tracks):
    rels = []
    for t in tracks:
        if not rels or rels[-1]["title"] != t["release"]:
            rels.append({"title": t["release"], "type": t["release_type"], "date": t["release_date"],
                         "slug": slugify(t["release"]), "tracks": []})
        rels[-1]["tracks"].append(t)
    slugs = [r["slug"] for r in rels]
    if len(set(slugs)) != len(slugs) or any(not s for s in slugs):
        sys.exit("REFUSING: release slugs not unique/non-empty")
    return rels


def e(s):
    return html.escape(s, quote=True)


def version_label(v):
    return {"single": "official (single version)",
            "FULL-clean-not-explicit": "official full version (clean)",
            "REDACTED": "REDACTED version (explicit track)",
            "FULL-official-unredacted-per-Zach-t588u": "official full version, unredacted (per Zach, Dec 20, 2026)"}.get(v, v)


def track_html(t):
    a = track_anchor(t)
    isrc = t["isrc"] if t["isrc"] else "none recorded"
    return (f'<article class="track" id="{a}" data-slug="{e(t["slug"])}" data-isrc="{e(t["isrc"])}" '
            f'data-order="{t["order"]}" data-version="{e(t["lyric_version_supplied"])}">\n'
            f'<h3>{t["track_number"]}. {e(t["title"])} <small>(ISRC {e(isrc)})</small></h3>\n'
            f'<p class="meta">Release: {e(t["release"])} · Track {t["track_number"]} · ISRC: {e(isrc)} · '
            f'Text: {e(version_label(t["lyric_version_supplied"]))} · Lyrics sha256: {t["lyrics_sha256"]} · '
            f'<a href="#{a}">#{a}</a></p>\n'
            f'<pre class="lyrics">{e(t["lyrics"])}</pre>\n'
            f'</article>\n')


def release_html(r):
    n = len(r["tracks"])
    return (f'<section class="release" id="album-{r["slug"]}" data-release="{r["slug"]}">\n'
            f'<h2>{e(r["title"])}</h2>\n'
            f'<p class="meta">{e(r["type"])} · {e(r["date"])} · {n} track{"s" if n != 1 else ""} · '
            f'<a href="#album-{r["slug"]}">#album-{r["slug"]}</a></p>\n'
            + "".join(track_html(t) for t in r["tracks"]) + "</section>\n")


def toc_html(rels, link_prefix, sub_links):
    out = ['<nav class="toc" aria-label="Table of contents">\n<h2 id="contents">Contents</h2>\n<ol>\n']
    for r in rels:
        sub = f' (<a href="{r["slug"]}/">this release as its own page</a>)' if sub_links else ""
        out.append(f'<li data-release="{r["slug"]}"><a href="{link_prefix}#album-{r["slug"]}">{e(r["title"])}</a> '
                   f'<span class="meta">({e(r["type"])}, {e(r["date"])}, {len(r["tracks"])} track{"s" if len(r["tracks"]) != 1 else ""})</span>{sub}\n<ol>\n')
        for t in r["tracks"]:
            a = track_anchor(t)
            out.append(f'<li data-track="{a}"><a href="{link_prefix}#{a}">{t["track_number"]}. {e(t["title"])}</a></li>\n')
        out.append("</ol>\n</li>\n")
    out.append("</ol>\n</nav>\n")
    return "".join(out)


def page(title, body, info_comment):
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{ROBOTS}
<title>{e(title)}</title>
{info_comment}
<style>
{CSS}
</style>
</head>
<body>
{body}</body>
</html>
"""


def header(d, n_tracks, n_rels, sub=None):
    scope = (f" This page holds one release; the full corpus is at <a href=\"../\">/corpus/</a>." if sub else "")
    return (f'<header>\n<h1>bfo.mantis authorized lyrical corpus{" — " + e(sub) if sub else ""}</h1>\n'
            f'<p class="note">{e(HEADER_NOTE)}</p>\n'
            f'<p class="meta">Export date: {e(d["generated"])} · Tracks: {n_tracks} · Releases: {n_rels}.{scope}</p>\n'
            + ("" if sub else '<p class="meta">Plain-text copy: <a href="corpus.txt">corpus.txt</a> · JSON copy: <a href="corpus.json">corpus.json</a></p>\n')
            + '<form role="search" onsubmit="return false"><label for="corpus-search">Search these lyrics:</label> '
              '<input type="search" id="corpus-search" autocomplete="off"> <span id="search-status" aria-live="polite"></span></form>\n'
              '<noscript><p class="meta">Search needs JavaScript; all lyrics are in this page without it.</p></noscript>\n'
            '</header>\n')


def txt(d, rels):
    out = [HEADER_NOTE, f"Export date: {d['generated']}", f"Tracks: {sum(len(r['tracks']) for r in rels)}",
           f"Releases: {len(rels)}", ""]
    for r in rels:
        out += ["=" * 72, f"RELEASE: {r['title']} ({r['type']}, {r['date']})", "=" * 72, ""]
        for t in r["tracks"]:
            out += ["-" * 72, f"TRACK {t['track_number']}: {t['title']}", f"ISRC: {t['isrc'] or 'none recorded'}",
                    f"TEXT: {t['lyric_version_supplied']}", "-" * 72, t["lyrics"] if t["lyrics"].endswith("\n") else t["lyrics"] + "\n"]
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--export", type=Path, default=DEFAULT_EXPORT)
    ap.add_argument("--expect-sha256", help="if given, refuse unless the export file has this sha256")
    ap.add_argument("--out", type=Path, default=ROOT / "corpus")
    a = ap.parse_args()
    raw, d, tracks = load(a.export)
    export_sha = sha(raw)
    if a.expect_sha256 and a.expect_sha256 != export_sha:
        sys.exit(f"REFUSING: export sha256 {export_sha} != expected {a.expect_sha256}")
    rels = group(tracks)
    n_t, n_r = len(tracks), len(rels)
    info_comment = (f"<!-- corpus-build export_sha256={export_sha} registry_sha256={d['registry_sha256']} "
                    f"export_generated=\"{e(d['generated'])}\" tracks={n_t} releases={n_r} -->")

    files = {}
    body = (header(d, n_t, n_r) + toc_html(rels, "", True) + "<main>\n"
            + "".join(release_html(r) for r in rels) + "</main>\n"
            + f"<script>\n{JS}\n</script>\n")
    files["index.html"] = page("bfo.mantis authorized lyrical corpus", body, info_comment)
    for r in rels:
        nav = ('<p class="meta"><a href="../">Back to the full corpus (/corpus/)</a></p>\n')
        b = (nav + header(d, n_t, n_r, sub=r["title"]) + toc_html([r], "", False) + "<main>\n"
             + release_html(r) + "</main>\n" + nav + f"<script>\n{JS}\n</script>\n")
        files[f"{r['slug']}/index.html"] = page(f"{r['title']} — bfo.mantis authorized lyrical corpus", b, info_comment)
    files["corpus.txt"] = txt(d, rels)
    jd = {"title": d["title"], "note": HEADER_NOTE, "export_generated": d["generated"],
          "export_sha256": export_sha, "registry_sha256": d["registry_sha256"],
          "track_count": n_t, "release_count": n_r,
          "releases": [{"release": r["title"], "release_slug": r["slug"], "release_type": r["type"], "release_date": r["date"],
                        "anchor": f"album-{r['slug']}", "page": f"/corpus/{r['slug']}/",
                        "tracks": [{"order": t["order"], "slug": t["slug"], "title": t["title"], "track_number": t["track_number"],
                                    "isrc": t["isrc"], "anchor": track_anchor(t), "lyric_version_supplied": t["lyric_version_supplied"],
                                    "lyrics_sha256": t["lyrics_sha256"], "lyrics": t["lyrics"]} for t in r["tracks"]]}
                       for r in rels]}
    files["corpus.json"] = json.dumps(jd, ensure_ascii=False, indent=1) + "\n"

    out = a.out
    out.mkdir(parents=True, exist_ok=True)
    keep_dirs = {r["slug"] for r in rels}
    for p in sorted(out.iterdir()):
        if p.is_dir() and p.name not in keep_dirs:
            shutil.rmtree(p)
        elif p.is_file() and p.name not in {"index.html", "corpus.txt", "corpus.json", "build-info.json"}:
            p.unlink()
    enc = {k: v.encode("utf-8") for k, v in files.items()}
    for k, b in enc.items():
        p = out / k
        p.parent.mkdir(parents=True, exist_ok=True)
        if not p.exists() or p.read_bytes() != b:
            p.write_bytes(b)
    info = {"export_file": a.export.name, "export_sha256": export_sha, "registry_sha256": d["registry_sha256"],
            "export_generated": d["generated"], "track_count": n_t, "release_count": n_r,
            "lyric_versions": {v: sum(1 for t in tracks if t["lyric_version_supplied"] == v)
                               for v in sorted({t["lyric_version_supplied"] for t in tracks})},
            "outputs_sha256": {k: sha(b) for k, b in sorted(enc.items())}}
    ib = (json.dumps(info, ensure_ascii=False, indent=1) + "\n").encode()
    if not (out / "build-info.json").exists() or (out / "build-info.json").read_bytes() != ib:
        (out / "build-info.json").write_bytes(ib)
    print(f"corpus: {n_t} tracks, {n_r} releases -> {out} (export {export_sha[:12]}, registry {d['registry_sha256'][:12]})")


if __name__ == "__main__":
    main()
