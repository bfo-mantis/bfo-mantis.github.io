# Unlinked authorized corpus dump (/corpus/)

\`https://bfo-mantis.github.io/corpus/\` is the authorized bfo.mantis lyrical corpus dump for analysis
(requested by Zach, Dec 20, 2026). The bfo.mantis corpus catalog remains the source of truth.

**The page is intentionally unlinked and noindex.** Do not link it from navigation, the homepage,
the sitemap, \`assets/data/search.json\`, \`feed.xml\`, or any other page until Zach has reviewed and
approved the URL and content. Every /corpus/ page carries
\`<meta name="robots" content="noindex, nofollow">\`. Do **not** add /corpus/ to robots.txt Disallow:
crawlers must be able to fetch the page to see the noindex tag. Never force-push.

## Contents

- \`corpus/index.html\`: the single URL to hand an outside bot. Header note, search box, table of
  contents (every release and track), then the full text of all tracks.
- \`corpus/<release-slug>/index.html\`: one page per release, for reading in parts.
- \`corpus/corpus.txt\`, \`corpus/corpus.json\`: plain-text and JSON copies from the same export.
- \`corpus/build-info.json\`: \`export_sha256\`, \`registry_sha256\`, counts and output hashes.

Anchors: releases \`#album-<release-slug>\`; tracks \`#isrc-<isrc lowercase>\` (Collision has no ISRC
in the export, so it uses \`#track-collision\`).

Lyric text is written exactly as supplied in the export (HTML-escaped only).

## Regenerate

1. Ask the Corpus Catalog Bot to rerun its \`build_corpus_export.py\` (or rerun it) so
   \`/workspace/corpus-dump/authorized_corpus_export.json\` and \`MANIFEST.json\` are current.
2. In the site repo, run the normal build, then the corpus generator **after** it:
   \`\`\`
   python3 tools/build_data.py --catalog /workspace/bfo_mantis_catalog.json --links /workspace/hyperfollow_links.json
   python3 tools/build_pages.py
   python3 tools/build_corpus_page.py
   \`\`\`
   \`build_pages.py\` does not touch \`corpus/\`, but always run the corpus script last to be safe.
   The normal build rewrites the \`generated\` timestamp in \`assets/data/releases.json\`/\`.js\`;
   revert that timestamp-only change if nothing else changed.
3. To detect catalog changes, compare \`MANIFEST.json\`'s \`registry_sha256\` (or the export's sha256)
   with \`corpus/build-info.json\`. \`--expect-sha256 <hash>\` makes the script refuse a different export.
4. The script refuses to run if any track has \`lyrics_withheld\`, empty lyrics, or a lyrics sha256
   that does not match its \`lyrics_sha256\`.
5. Check that nothing outside \`corpus/\` links to \`/corpus/\`:
   \`rg -l "/corpus/" --glob '!corpus/**' --glob '!tools/**' .\`
6. Commit, merge into main (normal merge), push normally, wait for Pages, and check
   \`https://bfo-mantis.github.io/corpus/\`.
