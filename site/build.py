#!/usr/bin/env python3
"""Build the two sites of Open Factory Floor. See docs/SITES.md.

    python3 site/build.py [--out site/out]

writes `site/out/org/` (openfactoryfloor.org: what it is, how to start, every guide, how to contribute) and
`site/out/com/` (openfactoryfloor.com: the hosted service, the way to its account pages, a form to write to us, and its terms of use and
privacy notice).

The guides are made from docs/*.md and README.md in this repository at the time of the build, so there is one copy of
each to keep right. A link between guides becomes a link between the site's pages; a link to any other file of the
repository becomes a link to it on GitHub. A link that leads nowhere, to a page or to a place on a page, stops the
build, and so does one the builder does not know how to write.

The same files in give the same bytes out: nothing depends on the time, the machine or the order a directory is
listed in. It uses Python's standard library only.

The .com's form posts to its own site, `/api/contact`, which CloudFront passes to the form's backend
(hosting/contact/, made by `hosting/aws_site.py contact`). Nothing about the backend is written into the pages.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import pathlib
import re
import shutil
import sys
import struct
import urllib.parse

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import markup  # noqa: E402

ROOT = HERE.parent
SRC = HERE / "src"
NAME = "Open Factory Floor"
ORG, COM = "https://openfactoryfloor.org", "https://openfactoryfloor.com"
REPO = "https://github.com/openfactoryfloor/factory"
ACCOUNT = "https://account.openfactoryfloor.com"           # the hosted service's account pages: sign in with GitHub, add projects
BRANCH = "main"
MAKERS = "https://theaiengineers.co.uk"
CREDIT = (f'{NAME} is an open-source project created by <a href="{MAKERS}" rel="noopener">The AI Engineers</a> for the community.')
LEFT_OUT = {"EARLY_REVIEW_HISTORY.md"}                   # kept in the repository as a record; not a guide

# Who provides the hosted service, said on the .com's terms of use and privacy notice (the pages whose first lines say
# `legal: yes`), each where a page says {{provider:KEY}}. THIS IS THE ONE PLACE THEY ARE WRITTEN. While every value
# still begins with PLACEHOLDER, those pages are built as a DRAFT: a notice saying so at the top, not indexed, and
# left out of the sitemap, and the build says so when it ends. Fill in every value (and take PLACEHOLDER off each)
# to make them final. A block filled in part stops the build.
PLACEHOLDER = "TO BE FILLED"
PROVIDER = {
    "name": "Compton Media Limited",
    "address": "52A St John Street, Ashbourne, Derbyshire, DE6 1GH, United Kingdom",
    "number": "05149929",
    "registered": "England and Wales",
    "dated": "12 January 2027",
}
# Where the hosted service's parts keep what they keep, and who receives the form's email: facts a deployment
# setting decides, not the code, so each is written here as read from the live deployment, where a page says
# {{where:KEY}}. While any value still begins with PLACEHOLDER, the same two pages are drafts, as above.
HOSTED_AT = {
    "sites": "Amazon's London region (United Kingdom)",
    "form": "Amazon's London region (United Kingdom)",
    "floor": "Amazon's London region (United Kingdom)",
    "floor_log": "14 days",
    "mailbox": "Google",
}
DRAFT_NOTICE = ('<div class="wrap"><aside class="note" id="draft" aria-labelledby="draft-title"><span class="mk work" aria-hidden="true"></span>'
                '<div><h2 id="draft-title">DRAFT: not yet in force</h2><p>This page is a draft. Some of its facts (who provides the service, '
                'or where things are held) are still to be filled in, and until they are, nothing on this page applies.</p></div>'
                '</aside></div>\n')

# How the guides are grouped on the index, in order. A guide in docs/ that is named nowhere here is still built,
# and listed under "More": a new guide is never left off the site.
GROUPS = [
    ("Start here", ["overview", "readiness", "your-own-parts", "setup", "setup-release", "documents", "t3-code"]),
    ("On the line", ["review-standard", "automatic-reviewer", "judge", "merging", "release-gate", "release", "batching", "watch", "unattended"]),
    ("Before the line", ["hoppers", "feeding-a-hopper", "requests", "hopper-review", "builder", "learning-from-send-backs"]),
    ("Seeing how it is going", ["app", "themes", "status", "record-page", "events", "cost", "connector", "api"]),
    ("Hosting", ["hosting", "serverless", "sites", "design"]),
]

# The station pictures: each is one file in site/src/art/, named here, with the words that say what it shows for
# whoever cannot see it. They are icons from the Phosphor set (thin weight, MIT licence: its notice is kept beside
# them as LICENSE-phosphor.txt), coloured brass. To replace one, replace its file (docs/DESIGN.md). An SVG or a PNG
# may stand in a name's place (`hopper.svg` or `hopper.png`), so a raster image is a file swapped and nothing more.
# Change the words here if the new picture shows something else.
ART = {
    "hopper": "A funnel.",
    "tests": "A test tube.",
    "review": "A magnifying glass.",
    "gate": "A traffic signal.",
    "watch": "A pulse line, as on a heart monitor.",
    "record": "A scroll.",
}
ART_NOTICES = {"LICENSE-phosphor.txt"}

# The pictures of the floor: real screenshots of the factory app, in its Transit theme, drawing a made-up factory. Each
# is one PNG in site/src/pictures/, named here with the words that say what it shows. They are made at twice the size
# they are shown, for sharp screens, by site/pictures.py (docs/SITES.md says how to make them again), and a page shows
# one with {{picture:NAME}}.
PICTURES = {
    "transit-light": ("The factory app's floor for a made-up project, drawn as a transit map in light colours. Three funnels hold what "
                      "comes in: ideas, which need a go-ahead, bugs and pull requests. The main line runs from Built here through the "
                      "tests and the review, where one change waits for a person, to the merge; one change is going round the dashed "
                      "rework loop and one has dropped into the bin. Three release lines leave the merge: docs, api, whose gate holds a "
                      "release for a person, and website. Under the map, the bar for replaying the morning's steps."),
    "transit-dark": ("The factory app's floor for a made-up project, drawn as a transit map in dark colours. Funnels of incoming work "
                     "feed the main line, which runs through the tests and the review, with one change on the dashed rework loop and "
                     "one in the bin, to the merge. Three release lines leave it: docs, api, whose gate holds a release for a person, "
                     "and website. Under the map, the bar for replaying the morning's steps."),
}
PICTURE_SCALE = 2                                        # each is drawn at twice the size the page shows it

# The clips of the floor: short, silent, looping recordings of the factory app replaying the made-up factory's
# history, made by site/clip.py. Each is named here with the words that say what it shows, and is shown in place of
# the picture of the same name, which is its poster and what is shown instead to whoever asks for less motion. Each is
# an MP4 (H.264, which every browser plays) in site/src/clips/, and may have a WebM (AV1 or VP9) beside it, offered
# first because it is smaller. A page shows one with {{clip:NAME}}.
CLIPS = {
    "transit-light": ("A recording of the factory app's floor for a made-up project, drawn as a transit map in light colours, replaying "
                      "the project's morning at speed. Changes ride along the main line through the tests and the review; one is sent "
                      "back and goes round the dashed rework loop; one is held at the website line's gate for a person and then let "
                      "through; releases ride out to Live on the docs and website lines. The replay ends on the floor as it is now."),
}
CLIP_KINDS = {".webm": "video/webm", ".mp4": "video/mp4"}     # in the order a page offers them; what hosting/aws_site.py knows how to serve
MOTION = "(prefers-reduced-motion: no-preference)"         # who is shown a clip: whoever has not asked for less motion
CLIP_MOST = 1_000_000                                    # bytes: a clip bigger than this is not one a page should make every visitor fetch

# The typefaces, Geist and Geist Mono (github.com/vercel/geist-font), served from each site itself. Their licence, the
# SIL Open Font License, travels with them: it is kept beside them in site/src/fonts/ and published beside them on
# both sites as /fonts/OFL.txt. The stylesheet names each font as url("fonts/NAME.woff2"); the build writes in the
# fingerprinted name it is published under.
FONTS = ("Geist-Variable.woff2", "GeistMono-Variable.woff2")
FONT_LICENCE = "OFL.txt"
FONT_URL = re.compile(r"""url\(\s*(["']?)fonts/([^"')\s]+)\1\s*\)""")                  # kept beside the pictures, never published
ART_KINDS = (".svg", ".png")                             # what hosting/aws_site.py knows how to serve

# The small mark beside the name: a station's housing over the belt, with one change in it.
MARK = ('<svg class="mark" width="26" height="26" viewBox="0 0 26 26" fill="none" aria-hidden="true" focusable="false" xmlns="http://www.w3.org/2000/svg">'
        '<path d="M1 8V4a3 3 0 0 1 3-3h18a3 3 0 0 1 3 3v4M1 18v4a3 3 0 0 0 3 3h18a3 3 0 0 0 3-3v-4" stroke="#E8ECF1" stroke-width="1.5"/>'
        '<path d="M0 13h8M18 13h8" stroke="#E8ECF1" stroke-width="1.5"/><rect x="10" y="10" width="6" height="6" fill="#FFB224"/></svg>')


class Broken(Exception):
    """The build cannot go on: a link leads nowhere, or cannot be written for the site."""


def provider_is_draft(provider: dict | None = None) -> bool:
    """True while every value of PROVIDER is still a placeholder; False once every one is filled in. Anything between
    stops the build: half a provider is never published as if it were final."""
    provider = PROVIDER if provider is None else provider
    unfilled = [key for key, value in provider.items() if not str(value).strip() or str(value).strip().startswith(PLACEHOLDER)]
    if unfilled and len(unfilled) < len(provider):
        raise Broken(f"PROVIDER in site/build.py is filled in only in part: {', '.join(sorted(unfilled))} still to be filled in.")
    return bool(unfilled)


def unfilled(values: dict) -> bool:
    return any(not str(value).strip() or str(value).strip().startswith(PLACEHOLDER) for value in values.values())


def legal_is_draft() -> bool:
    """True while PROVIDER or HOSTED_AT holds a placeholder: the terms and the privacy notice are then drafts."""
    return provider_is_draft() or unfilled(HOSTED_AT)


def guide_slug(source: str) -> str:
    return "overview" if source == "README.md" else pathlib.PurePosixPath(source).stem.lower().replace("_", "-")


def guide_sources() -> list[str]:
    found = ["README.md"] + sorted(f"docs/{p.name}" for p in (ROOT / "docs").glob("*.md") if p.name not in LEFT_OUT)
    return [s for s in found if (ROOT / s).is_file()]


def fingerprint(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:10]


def md_address(path: str) -> str:
    """Where a page's Markdown version is: the page's address without its last slash, and .md (/guides/setup/ is
    /guides/setup.md); the home page's is /index.md."""
    if not path.endswith("/"):
        raise Broken(f"The page {path} has no trailing slash, so it has no Markdown version.")
    return "/index.md" if path == "/" else path.rstrip("/") + ".md"


def short(words: str, most: int = 158) -> str:
    if len(words) <= most:
        return words
    cut = words[:most].rsplit(" ", 1)[0].rstrip(",;:.")
    return cut + "…"


class Guides:
    """Every guide, read and made into HTML, with each link written for the site."""

    def __init__(self):
        self.sources = guide_sources()
        self.slugs = {s: guide_slug(s) for s in self.sources}
        self.texts = {s: (ROOT / s).read_text(encoding="utf-8") for s in self.sources}
        # First reading: the ids of every heading of every guide, so a link to a place on another page is checked.
        self.ids = {s: markup.Page(t, lambda url: url).ids for s, t in self.texts.items()}
        self.pages, self.asked = {}, {}
        for source in self.sources:
            link = self.linker(source)
            self.pages[source] = markup.Page(self.texts[source], link)

    def linker(self, source: str):
        asked = self.asked.setdefault(source, [])

        def link(url: str) -> str:
            asked.append(url)
            return self.rewrite(source, url)
        link.home = ORG
        return link

    def markdown(self, source: str) -> str:
        """The guide's own text, every character as it is in the repository but the address of each link, which is
        written as for its page (and checked the same way), only to the Markdown versions: a guide's to
        ORG/guides/NAME.md, a place on a page to that file with the place's id, any other file to it on GitHub. Each
        address is whole, so the text still works copied anywhere (as into llms-full.txt)."""
        own = md_address(f"/guides/{self.slugs[source]}/")

        def link(url: str) -> str:
            to = self.rewrite(source, url)
            if to.startswith("#"):
                return ORG + own + to
            if to.startswith("/guides/"):
                path, _, anchor = to.partition("#")
                return ORG + md_address(path) + (f"#{anchor}" if anchor else "")
            return to
        text, found = markup.relink(self.texts[source], link)
        if found != self.asked[source]:
            raise Broken(f"{source}: its Markdown version found the links {found!r}, not the ones its page has {self.asked[source]!r}.")
        return text

    def rewrite(self, source: str, url: str) -> str:
        where = f"{source}: the link to {url!r}"
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme in ("http", "https"):
            return url
        if parsed.scheme or url.startswith("//"):
            raise Broken(f"{where} is of a kind the builder does not write ({parsed.scheme or 'no scheme'}).")
        target, _, anchor = url.partition("#")
        if not target:
            if anchor not in self.ids[source]:
                raise Broken(f"{where} leads to no heading on that page.")
            return "#" + anchor
        joined = (pathlib.PurePosixPath(source).parent / urllib.parse.unquote(target)).as_posix()
        parts = []
        for part in joined.split("/"):
            if part in ("", "."):
                continue
            if part == "..":
                if not parts:
                    raise Broken(f"{where} leads outside the repository.")
                parts.pop()
            else:
                parts.append(part)
        path = "/".join(parts)
        if path in self.slugs:
            if anchor and anchor not in self.ids[path]:
                raise Broken(f"{where} leads to no heading called #{anchor} in {path}.")
            return f"/guides/{self.slugs[path]}/" + (f"#{anchor}" if anchor else "")
        full = ROOT / path if path else ROOT
        if full.is_dir():
            return f"{REPO}/tree/{BRANCH}/{path}".rstrip("/") + (f"#{anchor}" if anchor else "")
        if full.is_file():
            return f"{REPO}/blob/{BRANCH}/{path}" + (f"#{anchor}" if anchor else "")
        raise Broken(f"{where} leads to {path}, which is not in the repository.")

    def title(self, source: str) -> str:
        page = self.pages[source]
        if source == "README.md":
            return "Overview"
        return page.title or self.slugs[source]

    def describe(self, source: str) -> str:
        lines, para = self.texts[source].split("\n"), []
        started = False
        for line in lines:
            if line.startswith("# "):
                started = True
                continue
            if not started:
                continue
            if not line.strip():
                if para:
                    break
                continue
            if line.startswith(("#", "```", "|", ">", "- ", "* ")) or re.match(r"\d+\. ", line):
                if para:
                    break
                continue
            para.append(line.strip())
        return short(markup.plain(" ".join(para))) if para else f"The {self.title(source)} guide."

    def grouped(self) -> list[tuple[str, list[str]]]:
        by_slug = {slug: src for src, slug in self.slugs.items()}
        out, named = [], set()
        for heading, slugs in GROUPS:
            here = [by_slug[s] for s in slugs if s in by_slug]
            named.update(here)
            if here:
                out.append((heading, here))
        rest = [s for s in self.sources if s not in named]
        if rest:
            out.append(("More", rest))
        return out


# The pages around the words.

def head(site: str, path: str, title: str, description: str, css: str, index: bool = True, markdown: str | None = None) -> str:
    base = ORG if site == "org" else COM
    full = title if title == NAME else f"{title} · {NAME}"
    url = base + path
    tags = [
        '<!doctype html>', '<html lang="en-GB">', '<head>', '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{html.escape(full)}</title>",
        f'<meta name="description" content="{html.escape(description, quote=True)}">',
        '<meta name="color-scheme" content="dark">',
        '<meta name="theme-color" content="#0A0C0F">',
        '<meta name="referrer" content="strict-origin-when-cross-origin">',
    ]
    if index:
        tags += [f'<link rel="canonical" href="{url}">']
    else:
        tags += ['<meta name="robots" content="noindex">']
    if markdown:
        tags += [f'<link rel="alternate" type="text/markdown" href="{base}{markdown}">']
    tags += [
        '<meta property="og:type" content="website">', f'<meta property="og:site_name" content="{NAME}">',
        f'<meta property="og:title" content="{html.escape(full, quote=True)}">',
        f'<meta property="og:description" content="{html.escape(description, quote=True)}">',
        f'<meta property="og:url" content="{url}">', '<meta property="og:locale" content="en_GB">',
        '<meta name="twitter:card" content="summary">',
        '<link rel="icon" href="/favicon.svg" type="image/svg+xml">',
        f'<link rel="stylesheet" href="/{css}">',
        "</head>",
    ]
    return "\n".join(tags)


LEGAL_PATHS = ("/privacy/", "/terms/")                  # the .com's terms of use and privacy notice: no ask for a star there
STAR = "Star on GitHub"                                  # the ask for a star: a plain link to the repository, nothing fetched


def top(site: str, path: str) -> str:
    if site == "org":
        ways = [("/get-started/", "Get started"), ("/guides/", "Guides"), ("/contribute/", "Contribute")]
        aside = f'<li><a href="{COM}/">Hosted floors</a></li><li><a class="button small" href="{REPO}" rel="noopener">{STAR}</a></li>'
        tag = ""
    else:
        ways = []
        star = "" if path in LEGAL_PATHS else f'<li><a href="{REPO}" rel="noopener">{STAR}</a></li>'
        aside = (f'<li><a href="{ORG}/">The open-source project</a></li>{star}<li><a href="/#register">Write to us</a></li>'
                 f'<li><a class="button primary small" href="{ACCOUNT}">Sign in with GitHub</a></li>')
        tag = '<span class="tag">Hosted</span>'
    items = []
    for href, words in ways:
        here = path.startswith(href)
        items.append(f'<li><a href="{href}"{" aria-current=" + chr(34) + "page" + chr(34) if here else ""}>{words}</a></li>')
    ways_html = f'<ul class="ways">{"".join(items)}</ul>' if items else ""
    return (f'<a class="skip-link" href="#main">Skip to the content</a>\n<header class="site-top"><div class="wrap top-row">'
            f'<a class="brand" href="/">{MARK}<span>{NAME}{tag}</span></a>'
            f'<nav class="top-nav" aria-label="Site">{ways_html}<ul class="ways aside">{aside}</ul></nav></div></header>')


def bottom(site: str, script: str | None = None) -> str:
    if site == "org":
        links = [(COM + "/", "Rather have it hosted? openfactoryfloor.com"), (REPO, "Source on GitHub"), ("/guides/", "All the guides"),
                 (f"{REPO}/blob/{BRANCH}/LICENSE", "Apache 2.0 licence"), ("/llms.txt", "For AI agents: llms.txt"),
                 (COM + "/privacy/", "Privacy notice"), (COM + "/terms/", "Terms of use")]   # the one privacy notice covers both sites, the .org's logs among them
    else:
        links = [(ORG + "/", "It is open source: run it yourself for free at openfactoryfloor.org"), (REPO, "Source on GitHub"),
                 ("/privacy/", "Privacy notice"), ("/terms/", "Terms of use")]
    items = "".join(f'<li><a href="{href}"{" rel=" + chr(34) + "noopener" + chr(34) if href.startswith(REPO) else ""}>{words}</a></li>' for href, words in links)
    tail = f'\n<script src="/{script}" defer></script>' if script else ""
    return (f'<footer class="bottom"><div class="wrap"><p class="credit">{CREDIT}</p><ul class="bottom-links">{items}</ul>'
            f'<p class="label quiet-note">No cookies, no trackers, nothing from anybody else\'s servers.</p></div></footer>{tail}\n</body>\n</html>\n')


def page(site: str, path: str, title: str, description: str, body: str, css: str, index: bool = True, script: str | None = None,
         markdown: str | None = None) -> str:
    return (head(site, path, title, description, css, index, markdown) + "\n<body>\n" + top(site, path)
            + f'\n<main id="main" tabindex="-1">\n{body}\n</main>\n' + bottom(site, script))


# The words of each page, from site/src/: a few lines saying what the page is, then its HTML.

PLACE = re.compile(r"\{\{\s*([a-z]+)(?::([^}\s]+))?\s*\}\}")


def source_page(name: str) -> tuple[dict, str]:
    text = (SRC / name).read_text(encoding="utf-8")
    meta_text, _, body = text.partition("\n---\n")
    meta = {}
    for line in meta_text.strip().splitlines():
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip()
    for key in ("path", "title", "description"):
        if key not in meta:
            raise Broken(f"site/src/{name} does not say its {key}.")
    return meta, body


# What a picture on the sites never needs, each with the words that say so. A picture is shown through <img>, where
# a browser runs none of these anyway; refusing them keeps every picture plain enough to be read and trusted at a glance.
NEVER_IN_A_PICTURE = (                                  # P: any namespace prefix on an element's name (<svg:script>)
    (r"<P(script)\b", "a script"),
    (r"<P(style)\b|[\s:]style\s*=", "a style"),
    (r"href\s*=", "a link (an href, however it is prefixed)"),
    (r"[\s:]on[a-z]+\s*=", "an event handler"),
    (r"<P(set|animate|animateMotion|animateTransform|animateColor|mpath|discard)\b", "an animation"),
    (r"<P(use)\b", "a <use> of another part"),
    (r"<P(foreignObject)\b", "a <foreignObject>"),
    (r"<P(image|feImage|iframe|embed|object|audio|video|canvas)\b", "an embedded image or other content"),
    (r"<P(a)\b", "a link"),
    (r"<!(DOCTYPE|ENTITY)", "a document type or entity"),
    (r"<\?xml-stylesheet", "a stylesheet"),
    (r"@import|url\(\s*(?!['\"]?#)", "something fetched from a web address"),
    (r"javascript:|data:", "a script or data address"),
)


def check_plain_svg(where: str, text: str) -> None:
    """Stop the build if an SVG carries anything a plain picture never needs."""
    for pattern, words in NEVER_IN_A_PICTURE:
        if re.search(pattern.replace("<P", r"<\s*(?:[\w.-]+:)?"), text, flags=re.I):
            raise Broken(f"{where} has {words}, which a picture on the sites may not have.")


def picture_size(name: str, data: bytes) -> tuple[int, int]:
    """A picture's own width and height, so the page keeps its place before it loads; and a check that it is a plain
    picture: an SVG with nothing in NEVER_IN_A_PICTURE; a PNG that is a PNG."""
    if name.endswith(".png"):
        if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
            raise Broken(f"site/src/art/{name} is not a PNG.")
        return struct.unpack(">II", data[16:24])
    text = data.decode("utf-8")
    check_plain_svg(f"site/src/art/{name}", text)
    root = re.search(r"<svg\b[^>]*>", text)
    if not root:
        raise Broken(f"site/src/art/{name} is not an SVG.")
    width, height = (re.search(rf'\s{k}="([\d.]+)"', root.group(0)) for k in ("width", "height"))
    if width and height:
        return round(float(width.group(1))), round(float(height.group(1)))
    box = re.search(r'\sviewBox="[\d.\s-]+?\s([\d.]+)\s+([\d.]+)"', root.group(0))
    if not box:
        raise Broken(f"site/src/art/{name} says neither its size nor its viewBox.")
    return round(float(box.group(1))), round(float(box.group(2)))


def art_files() -> dict[str, tuple[str, bytes, int, int]]:
    """{name: (its file on the site, its bytes, width, height)} for each station picture in site/src/art/."""
    folder, found = SRC / "art", {}
    for file in sorted(folder.iterdir()) if folder.is_dir() else []:
        if file.name.startswith(".") or file.name in ART_NOTICES:
            continue
        if file.stem not in ART or file.suffix not in ART_KINDS:
            raise Broken(f"site/src/art/{file.name} is not a station picture the builder knows: each is named in ART in site/build.py, as .svg or .png, and a licence notice beside them in ART_NOTICES.")
        if file.stem in found:
            raise Broken(f"site/src/art/ has two pictures called {file.stem}: keep one.")
        data = file.read_bytes()
        width, height = picture_size(file.name, data)
        found[file.stem] = (f"art/{file.stem}.{fingerprint(data)}{file.suffix}", data, width, height)
    missing = sorted(set(ART) - set(found))
    if missing:
        raise Broken(f"site/src/art/ has no picture for {', '.join(missing)}.")
    return found


PNG_PLAIN = {"IHDR", "PLTE", "IDAT", "IEND", "tRNS", "sRGB", "gAMA", "cHRM", "pHYs"}     # a PNG's parts that are only the picture


def png_chunks(data: bytes) -> list[str]:
    """The kinds of the parts a PNG is made of, in order (its own words, dates or other data are parts too)."""
    kinds, at = [], 8
    while at + 8 <= len(data):
        size = struct.unpack(">I", data[at:at + 4])[0]
        kinds.append(data[at + 4:at + 8].decode("latin-1"))
        at += 12 + size
    return kinds


def picture_files() -> dict[str, tuple[str, bytes, int, int]]:
    """{name: (its file on the site, its bytes, width and height on the page)} for each picture of the floor in
    site/src/pictures/."""
    folder, found = SRC / "pictures", {}
    for file in sorted(folder.iterdir()) if folder.is_dir() else []:
        if file.name.startswith("."):
            continue
        if file.stem not in PICTURES or file.suffix != ".png":
            raise Broken(f"site/src/pictures/{file.name} is not a picture the builder knows: each is a PNG named in PICTURES in site/build.py.")
        data = file.read_bytes()
        if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
            raise Broken(f"site/src/pictures/{file.name} is not a PNG.")
        width, height = struct.unpack(">II", data[16:24])
        carried = set(png_chunks(data)) - PNG_PLAIN
        if carried:
            raise Broken(f"site/src/pictures/{file.name} carries {', '.join(sorted(carried))}, which a picture on the sites may not: "
                         "only the picture itself, never words, places or other data beside it.")
        if width % PICTURE_SCALE or height % PICTURE_SCALE:
            raise Broken(f"site/src/pictures/{file.name} is {width} by {height}: it is shown at half that, so each must be even.")
        found[file.stem] = (f"pictures/{file.stem}.{fingerprint(data)}.png", data, width // PICTURE_SCALE, height // PICTURE_SCALE)
    missing = sorted(set(PICTURES) - set(found))
    if missing:
        raise Broken(f"site/src/pictures/ has no picture called {', '.join(missing)}.")
    return found


def mp4_boxes(data: bytes, start: int = 0, end: int | None = None) -> list[tuple[str, int, int]]:
    """The boxes an MP4 is made of, between `start` and `end`: [(kind, where its body starts, where it ends)]."""
    end, out, at = len(data) if end is None else end, [], start
    while at < end:
        if at + 8 > end:
            raise ValueError("a box is cut short")
        size, kind, body = struct.unpack(">I", data[at:at + 4])[0], data[at + 4:at + 8].decode("latin-1"), at + 8
        if size == 1:
            if at + 16 > end:
                raise ValueError("a box is cut short")
            size, body = struct.unpack(">Q", data[at + 8:at + 16])[0], at + 16
        elif size == 0:
            size = end - at
        if size < body - at or at + size > end:
            raise ValueError(f"the box {kind!r} says a size it does not have")
        out.append((kind, body, at + size))
        at += size
    return out


MP4_INSIDE = {"moov", "trak", "mdia", "minf", "stbl", "dinf", "edts", "udta", "meta", "ilst"}      # boxes that are made of boxes


def mp4_facts(data: bytes) -> dict:
    """What an MP4 is, read from its boxes: its width and height, its codec, and every reason it is not a plain clip
    for the sites ("why"): not an MP4, its index after its pictures, a track that is not a picture (sound), words or
    dates about how it was made. Raises ValueError if it cannot be read as an MP4 at all."""
    if data[4:8] != b"ftyp":
        raise ValueError("it does not start as an MP4 does (an ftyp box)")
    top, why, facts = mp4_boxes(data), [], {"tracks": [], "width": None, "height": None, "codec": None, "codecs": None}
    kinds = [k for k, _, _ in top]
    for kind in kinds:
        if kind not in ("ftyp", "moov", "mdat", "free", "skip"):
            why.append(f"a {kind!r} box (only ftyp, moov and mdat belong)")
    if kinds.count("moov") != 1 or "mdat" not in kinds:
        raise ValueError("it has no single index (moov) and pictures (mdat)")
    if kinds.index("moov") > kinds.index("mdat"):
        why.append("its index after its pictures (make it with -movflags +faststart, so it can start before it has all arrived)")

    def walk(start, end, path):
        for kind, body, stop in mp4_boxes(data, start, end):
            here = path + [kind]
            if kind in ("udta", "meta"):
                why.append(f"a {kind!r} box in {'/'.join(path)} (words about the file: tags, names, the tool that made it)")
                continue
            if kind in ("mvhd", "tkhd", "mdhd"):
                v = data[body]
                made, changed = struct.unpack(">QQ" if v == 1 else ">II", data[body + 4:body + (20 if v == 1 else 12)])
                if made or changed:
                    why.append(f"a date in its {kind!r} box (when it was made)")
            if kind == "trak":
                facts["tracks"].append(None)
            if kind == "hdlr" and path[-1] == "mdia":
                facts["tracks"][-1] = data[body + 8:body + 12].decode("latin-1")
            if kind == "stsd" and path[-1] == "stbl" and facts["codec"] is None:
                entry = body + 8
                facts["codec"] = data[entry + 4:entry + 8].decode("latin-1")
                facts["width"], facts["height"] = struct.unpack(">HH", data[entry + 32:entry + 36])
                entry_end = entry + struct.unpack(">I", data[entry:entry + 4])[0]
                for inner, ibody, _ in mp4_boxes(data, entry + 86, entry_end) if facts["codec"] == "avc1" else ():
                    if inner == "avcC":                        # its profile, what it keeps to, and its level: what a browser asks before it fetches
                        facts["codecs"] = "avc1." + data[ibody + 1:ibody + 4].hex()
            if kind in MP4_INSIDE:
                walk(body + (4 if kind == "meta" else 0), stop, here)
    moov = next((b, s) for k, b, s in top if k == "moov")
    walk(moov[0], moov[1], ["moov"])
    sounds = [t for t in facts["tracks"] if t != "vide"]
    if sounds:
        why.append(f"a track that is not pictures ({', '.join(repr(t) for t in sounds)}): a clip has no sound")
    if len(facts["tracks"]) != 1:
        why.append(f"{len(facts['tracks'])} tracks (a clip has one)")
    if facts["codec"] != "avc1":
        why.append(f"pictures in {facts['codec']!r}, not H.264 (avc1), which every browser plays")
    if b"x264 - core" in data:
        why.append("x264's own message of its version and settings (remove it with -bsf:v filter_units=remove_types=6)")
    facts["why"] = why
    return facts


def ebml(data: bytes, at: int) -> tuple[int, int, int]:
    """One element of a WebM (Matroska's EBML): (its id, where its body starts, where it ends)."""
    def number(at, keep_marker):
        first = data[at]
        length = next((i + 1 for i in range(8) if first & (0x80 >> i)), None)
        if length is None or at + length > len(data):
            raise ValueError("an element is cut short")
        value = first if keep_marker else first & (0xFF >> length)
        for b in data[at + 1:at + length]:
            value = (value << 8) | b
        return value, at + length, length
    ident, at, _ = number(at, True)
    size, body, length = number(at, False)
    if size == (1 << (7 * length)) - 1:
        raise ValueError("an element of unknown size (a live stream, not a file)")
    if body + size > len(data):
        raise ValueError("an element says a size it does not have")
    return ident, body, body + size


def ebml_children(data: bytes, start: int, end: int):
    at = start
    while at < end:
        ident, body, stop = ebml(data, at)
        yield ident, body, stop
        at = stop


WEBM_CODECS = {"V_AV1", "V_VP9"}


def webm_facts(data: bytes) -> dict:
    """What a WebM is, read from its elements: as mp4_facts, for a WebM (Matroska) file."""
    if data[:4] != b"\x1a\x45\xdf\xa3":
        raise ValueError("it does not start as a WebM does (an EBML header)")
    ident, body, stop = ebml(data, 0)
    doctype = next((data[b:s] for i, b, s in ebml_children(data, body, stop) if i == 0x4282), b"")
    if doctype != b"webm":
        raise ValueError(f"it is a {doctype.decode('latin-1') or 'nameless'} file, not a WebM")
    ident, seg, seg_end = ebml(data, stop)
    if ident != 0x18538067:
        raise ValueError("it has no segment")
    why, facts = [], {"tracks": [], "width": None, "height": None, "codec": None, "codecs": None}
    for ident, body, end in ebml_children(data, seg, seg_end):
        if ident == 0x1549A966:                                     # Info
            for i, b, s in ebml_children(data, body, end):
                if i == 0x4461:
                    why.append("a date in its Info (when it was made)")
                if i == 0x7BA9:
                    why.append("a title in its Info")
        elif ident == 0x1654AE6B:                                   # Tracks
            for i, b, s in ebml_children(data, body, end):
                if i != 0xAE:
                    continue
                track = {c: (b2, s2) for c, b2, s2 in ebml_children(data, b, s)}
                kind = int.from_bytes(data[slice(*track[0x83])], "big") if 0x83 in track else None
                facts["tracks"].append("vide" if kind == 1 else f"type {kind}")
                if 0x86 in track and facts["codec"] is None:
                    facts["codec"] = data[slice(*track[0x86])].decode("latin-1")
                    private = data[slice(*track[0x63A2])] if 0x63A2 in track else b""
                    if facts["codec"] == "V_AV1" and len(private) >= 3:     # av1C: profile, level, tier and depth
                        profile, level, tier = private[1] >> 5, private[1] & 31, "H" if private[2] & 0x80 else "M"
                        depth = 12 if private[2] & 0x20 else 10 if private[2] & 0x40 else 8
                        facts["codecs"] = f"av01.{profile}.{level:02d}{tier}.{depth:02d}"
                    elif facts["codec"] == "V_VP9":
                        facts["codecs"] = "vp9"
                if 0x536E in track:
                    why.append("a name on its track")
                if 0xE0 in track:
                    video = {c: data[b2:s2] for c, b2, s2 in ebml_children(data, *track[0xE0])}
                    facts["width"], facts["height"] = (int.from_bytes(video.get(k, b""), "big") or None for k in (0xB0, 0xBA))
        elif ident == 0x1254C367:                                   # Tags: only how long it lasts, which ffmpeg always writes
            names = set()
            for i, b, s in ebml_children(data, body, end):
                for i2, b2, s2 in ebml_children(data, b, s) if i == 0x7373 else ():
                    for i3, b3, s3 in ebml_children(data, b2, s2) if i2 == 0x67C8 else ():
                        if i3 == 0x45A3:
                            names.add(data[b3:s3].decode("latin-1"))
                        elif i3 == 0x67C8:
                            names.add("a nested tag")
            others = sorted(names - {"DURATION"})
            if others:
                why.append(f"tags ({', '.join(others)}): words about the file")
        elif ident in (0x1043A770, 0x1941A469):
            why.append("chapters or attachments")
    sounds = [t for t in facts["tracks"] if t != "vide"]
    if sounds:
        why.append(f"a track that is not pictures ({', '.join(sounds)}): a clip has no sound")
    if len(facts["tracks"]) != 1:
        why.append(f"{len(facts['tracks'])} tracks (a clip has one)")
    if facts["codec"] not in WEBM_CODECS:
        why.append(f"pictures in {facts['codec']!r}, not AV1 or VP9")
    facts["why"] = why
    return facts


def clip_files(pictures: dict | None = None) -> dict[str, list[tuple[str, bytes, str]]]:
    """{name: [(its file on the site, its bytes, its type with its codecs), …]} for each clip in site/src/clips/, in the order a page
    offers them. Each is checked to be what its name says and nothing more, and the same shape as its poster."""
    folder, found = SRC / "clips", {}
    pictures = picture_files() if pictures is None else pictures
    for file in sorted(folder.iterdir()) if folder.is_dir() else []:
        if file.name.startswith("."):
            continue
        where = f"site/src/clips/{file.name}"
        if file.stem not in CLIPS or file.suffix not in CLIP_KINDS:
            raise Broken(f"{where} is not a clip the builder knows: each is named in CLIPS in site/build.py, as .mp4 (and, if you like, .webm).")
        data = file.read_bytes()
        if len(data) > CLIP_MOST:
            raise Broken(f"{where} is {len(data):,} bytes: a clip may be at most {CLIP_MOST:,}. Make it smaller (site/clip.py says how it is made).")
        try:
            facts = (mp4_facts if file.suffix == ".mp4" else webm_facts)(data)
        except ValueError as e:
            raise Broken(f"{where} is not a{'n MP4' if file.suffix == '.mp4' else ' WebM'}: {e}.")
        if facts["why"]:
            raise Broken(f"{where} has {'; '.join(facts['why'])}. A clip on the sites is pictures only.")
        if file.stem not in pictures:
            raise Broken(f"{where} has no picture of the same name in site/src/pictures/ to be its poster.")
        _, _, width, height = pictures[file.stem]
        if not facts["width"] or facts["width"] * height != facts["height"] * width:
            raise Broken(f"{where} is {facts['width']} by {facts['height']}, not the shape of its poster ({width} by {height}): the page would jump.")
        if not facts["codecs"]:
            raise Broken(f"{where} does not say its codec's profile and level, which a browser asks before it fetches a clip.")
        kind = f'{CLIP_KINDS[file.suffix]}; codecs="{facts["codecs"]}"'
        found.setdefault(file.stem, {})[file.suffix] = (f"clips/{file.stem}.{fingerprint(data)}{file.suffix}", data, kind)
    for name in CLIPS:
        if ".mp4" not in found.get(name, {}):
            raise Broken(f"site/src/clips/ has no {name}.mp4: every clip has an MP4, which every browser plays.")
    return {name: [kinds[k] for k in CLIP_KINDS if k in kinds] for name, kinds in found.items()}


class Filler:
    """Fills the {{…}} places in a page's words: the station pictures, the pictures of the floor and their clips, links
    to guides and files (checked as they are written), the guides' list and the form."""

    def __init__(self, guides: Guides, art: dict | None = None, pictures: dict | None = None, clips: dict | None = None):
        self.guides = guides
        self.art = art_files() if art is None else art
        self.pictures = picture_files() if pictures is None else pictures
        self.clips = clip_files(self.pictures) if clips is None else clips

    def __call__(self, name: str, body: str) -> str:
        def fill(m):
            what, arg = m.group(1), m.group(2)
            if what == "art":
                if arg not in self.art:
                    raise Broken(f"site/src/{name}: there is no station picture called {arg}.")
                file, _, width, height = self.art[arg]
                return (f'<img class="art" src="/{file}" alt="{html.escape(ART[arg], quote=True)}" width="{width}" height="{height}" '
                        'loading="lazy" decoding="async">')
            if what in ("picture", "full"):                      # a picture of the floor; or its address, to see it full size
                if arg not in self.pictures:
                    raise Broken(f"site/src/{name}: there is no picture of the floor called {arg}.")
                file, _, width, height = self.pictures[arg]
                if what == "full":
                    return "/" + file
                return (f'<img class="picture" src="/{file}" alt="{html.escape(PICTURES[arg], quote=True)}" width="{width}" height="{height}" '
                        'loading="lazy" decoding="async">')
            if what == "clip":                                 # a clip of the floor, and its picture for whoever asks for less motion
                if arg not in self.clips or arg not in self.pictures:
                    raise Broken(f"site/src/{name}: there is no clip of the floor called {arg}.")
                return self.clip(arg)
            if what == "guide":
                slug, _, anchor = arg.partition("#")
                source = next((s for s, g in self.guides.slugs.items() if g == slug), None)
                if source is None:
                    raise Broken(f"site/src/{name}: there is no guide called {slug}.")
                if anchor and anchor not in self.guides.ids[source]:
                    raise Broken(f"site/src/{name}: the guide {slug} has no heading #{anchor}.")
                return f"/guides/{slug}/" + (f"#{anchor}" if anchor else "")
            if what == "repo":
                if not arg:
                    return REPO
                full = ROOT / arg
                if not full.exists():
                    raise Broken(f"site/src/{name}: {arg} is not in the repository.")
                return f"{REPO}/{'tree' if full.is_dir() else 'blob'}/{BRANCH}/{arg}"
            if what in ("org", "com"):
                return (ORG if what == "org" else COM) + "/" + (arg or "").lstrip("/")
            if what == "provider":                             # who provides the hosted service (PROVIDER, above)
                if arg not in PROVIDER:
                    raise Broken(f"site/src/{name}: PROVIDER in site/build.py has no {arg}.")
                return html.escape(PROVIDER[arg])
            if what == "where":                                # where a part of the hosted service keeps things (HOSTED_AT, above)
                if arg not in HOSTED_AT:
                    raise Broken(f"site/src/{name}: HOSTED_AT in site/build.py has no {arg}.")
                return html.escape(HOSTED_AT[arg])
            if what == "guides":
                return self.listing()
            if what == "form":
                return self.form()
            raise Broken(f"site/src/{name}: {{{{{what}}}}} is not something the builder fills.")
        return PLACE.sub(fill, body)

    def clip(self, arg: str) -> str:
        """The clip, playing by itself, silent and round and round, with its picture as its poster; and the picture
        alone after it. The stylesheet shows the clip only to whoever has not asked for less motion, and the picture
        to everybody else. Each source is only for them too (`media`), so where the clip is not shown it is never
        fetched; `preload="none"` says the same to a browser that does not know `media` on a source. No script. The
        still is not left to load lazily: a clip opens a page, and the still is the same file as the poster."""
        poster, _, width, height = self.pictures[arg]
        sources = "".join(f'<source src="/{file}" type="{html.escape(kind, quote=True)}" media="{MOTION}">' for file, _, kind in self.clips[arg])
        return (f'<video class="picture clip" width="{width}" height="{height}" poster="/{poster}" autoplay muted loop playsinline preload="none" '
                f'disablepictureinpicture disableremoteplayback aria-label="{html.escape(CLIPS[arg], quote=True)}">{sources}</video>\n'
                + self("x", f"{{{{picture:{arg}}}}}").replace('class="picture"', 'class="picture still"', 1).replace(' loading="lazy"', "", 1))

    def listing(self) -> str:
        out = []
        for heading, sources in self.guides.grouped():
            out.append(f'<section class="guide-group" aria-labelledby="{markup.slug(heading)}">'
                       f'<h2 id="{markup.slug(heading)}" class="label">{html.escape(heading)}</h2>\n<ul class="guides-list">')
            for s in sources:
                out.append(f'<li><a href="/guides/{self.guides.slugs[s]}/"><strong>{html.escape(self.guides.title(s))}</strong> '
                           f'<span>{html.escape(self.guides.describe(s))}</span></a></li>')
            out.append("</ul></section>")
        return "\n".join(out)

    def form(self) -> str:
        return """<form id="interest" class="interest" method="post" novalidate aria-describedby="form-note">
<p id="form-note" class="form-note">Every field but your project or organisation is needed. <a href="/privacy/">What happens to what you type</a>.</p>
<div class="field"><label for="f-name">Your name</label><input id="f-name" name="name" type="text" autocomplete="name" required maxlength="120"></div>
<div class="field"><label for="f-email">Your email address</label><input id="f-email" name="email" type="email" autocomplete="email" required maxlength="200" inputmode="email"></div>
<div class="field"><label for="f-org">Project or organisation <span class="hint">(if you like)</span></label><input id="f-org" name="organisation" type="text" autocomplete="organization" maxlength="200"></div>
<div class="field"><label for="f-message">Your message</label><textarea id="f-message" name="message" required maxlength="5000" rows="5"></textarea></div>
<div class="trap" aria-hidden="true"><label for="f-website">Leave this empty</label><input id="f-website" name="website" type="text" tabindex="-1" autocomplete="off"></div>
<p id="needs-script" class="needs-script">This form needs JavaScript to send. Nothing you type is sent anywhere until you press the button.</p>
<div class="form-end"><button type="submit" disabled>Send my message</button></div>
<p id="said" class="said" role="status" aria-live="polite" tabindex="-1"></p>
</form>"""


def guide_page(guides: Guides, source: str) -> tuple[str, str]:
    """(the guide's path on the site, the HTML of its main part): the guides' menu, the guide, and what is on it."""
    slug, gp = guides.slugs[source], guides.pages[source]
    sections = [(i, t) for level, i, t in gp.headings if level == 2]
    grouped = guides.grouped()
    group_of = {s: heading for heading, group in grouped for s in group}

    def menu(ident: str) -> str:
        out = []
        for heading, sources in grouped:
            out.append(f'<p class="label" id="{ident}-{markup.slug(heading)}">{html.escape(heading)}</p><ul aria-labelledby="{ident}-{markup.slug(heading)}">')
            for s in sources:
                current = ' aria-current="page"' if s == source else ""
                out.append(f'<li><a href="/guides/{guides.slugs[s]}/"{current}>{html.escape(guides.title(s))}</a></li>')
            out.append("</ul>")
        return "".join(out)

    on_page = "".join(f'<li><a href="#{i}">{html.escape(t)}</a></li>' for i, t in sections)
    side = f'<nav class="guide-menu wide-only" aria-label="Guides">{menu("menu")}</nav>'
    narrow = (f'<details class="fold narrow-only"><summary>All the guides</summary><nav aria-label="Guides">{menu("fold")}</nav></details>')
    toc_side = (f'<nav class="on-page" aria-labelledby="on-page-title"><p class="label" id="on-page-title">On this page</p><ul>{on_page}</ul></nav>'
                if sections else '<div class="on-page" aria-hidden="true"></div>')
    order = [s for _, group in grouped for s in group]
    at = order.index(source)
    before = order[at - 1] if at > 0 else None
    after = order[at + 1] if at + 1 < len(order) else None
    body = gp.html
    first_h1 = re.search(r"<h1 [^>]*>.*?</h1>", body, flags=re.S)
    if source == "README.md" and first_h1:                 # the README's own name for the project stays in the repository; here it is the overview
        body = body.replace(first_h1.group(0), '<h1 id="overview">Overview</h1>', 1)
    elif not first_h1:
        body = f'<h1 id="top">{html.escape(guides.title(source))}</h1>\n' + body
    if sections:
        folded = (f'<details class="fold toc"><summary>On this page</summary><ul>{on_page}</ul></details>')
        h1_end = body.find("</h1>") + len("</h1>")
        body = body[:h1_end] + "\n" + folded + body[h1_end:]
    pager = []
    if before:
        pager.append(f'<a class="prev" href="/guides/{guides.slugs[before]}/"><span class="label">Previous</span>{html.escape(guides.title(before))}</a>')
    if after:
        pager.append(f'<a class="next" href="/guides/{guides.slugs[after]}/"><span class="label">Next</span>{html.escape(guides.title(after))}</a>')
    source_link = f"{REPO}/blob/{BRANCH}/{source}"
    tail = ((f'<nav class="pager" aria-label="Previous and next guides">{"".join(pager)}</nav>' if pager else "")
            + f'<p class="source">This guide is <a href="{source_link}" rel="noopener">{source}</a> in the repository, and this page is made from it. '
            f'Something wrong or unclear? <a href="{REPO}/issues" rel="noopener">Open an issue</a> or send a pull request.</p>')
    crumbs = f'<p class="label crumbs"><a href="/guides/">Guides</a> / {html.escape(group_of[source])}</p>'
    main = (f'<div class="wrap guide">{side}<div class="guide-main">{narrow}<article class="prose">\n{crumbs}\n{body}\n{tail}\n</article></div>{toc_side}</div>')
    return f"/guides/{slug}/", main


def file_for(path: str) -> str:
    if path.endswith((".html", ".txt", ".xml", ".svg", ".md")):
        return path.lstrip("/")
    if not path.endswith("/"):
        raise Broken(f"The page {path} has no trailing slash.")
    return (path.lstrip("/") + "index.html")


# For AI agents: the Markdown versions of the .org's pages, llms.txt and llms-full.txt (llmstxt.org), and a short
# llms.txt on the .com. Every guide and its one-line description come from the same place as the guides index
# (Guides.grouped and Guides.describe); each hand-written page's from its own words and its description.

PAGE_ORDER = ["/", "/get-started/", "/guides/", "/contribute/"]          # the .org's hand-written pages in llms.txt; any other after them

SUMMARY = (f"{NAME} is a free, open-source software factory for GitHub repositories. Every change, written by a person or an AI agent, "
           "goes down one line: the project's own tests and, where the rules in its factory.yml ask for one, an independent review before "
           "it merges. An optional release half adds a release gate, which decides whether a release may go out without a person, and a "
           "watch afterwards that can undo a bad release. Every step is recorded.")


def page_markdown(name: str, path: str, body: str, with_md: set[str]) -> str:
    """A hand-written page as Markdown, made from its own words as the site serves them (markup.Text). Its links are
    whole addresses, to a page's Markdown version where it has one."""
    def link(href: str) -> str:
        if href.startswith("#"):
            return ORG + md_address(path) + href
        if href == ORG or href.startswith(ORG + "/"):
            href = href[len(ORG):] or "/"
        elif not href.startswith("/") or href.startswith("//"):
            return href
        target, _, anchor = href.partition("#")
        return ORG + (md_address(target) if target in with_md else target) + (f"#{anchor}" if anchor else "")
    try:
        return markup.Text(body, link).markdown
    except markup.Unwritable as e:
        raise Broken(f"site/src/{name}: its Markdown version cannot be made: {e}.")


def llms_txt(guides: Guides, metas: list[dict]) -> str:
    """The .org's /llms.txt: what this is and how to start, then every guide (grouped as on the guides index) and every
    page, each a link to its Markdown version with one line saying what it is."""
    def md(path: str) -> str:
        return ORG + md_address(path)
    guide = {g: md(f"/guides/{g}/") for g in ("readiness", "setup", "setup-release", "your-own-parts")}
    out = [f"# {NAME}", "", f"> {SUMMARY}", "",
           f"It runs in your own repository on GitHub Actions, and works with GitHub only, for now. It is free and open source under the "
           f"Apache 2.0 licence, and its source is at {REPO}. It is early, and usable: every station it provides runs today, and its "
           "specifications are still drafts.", "",
           "What it needs: a repository on GitHub that you own or can administer, with GitHub Actions switched on; tests that run on every "
           "pull request; Python 3.13, 3.14 or 3.15 and the `gh` command line, signed in, on your own machine; and someone to review (a "
           "person, an agent started by hand, or the optional automatic reviewer, which uses the project's own Claude subscription or API key).", "",
           f"How to start: work through the [readiness check]({guide['readiness']}). It reads the repository, changes nothing, and ends in "
           "a report saying which stage the repository can reach today and what to fix first. Then the "
           f"[setup guide]({guide['setup']}) adds stage 1, all by pull request. Each guide marks the decisions that belong to the "
           f"repository's owner, and says to stop and ask at each one. [The parts that are yours]({guide['your-own-parts']}) says what the "
           f"project itself provides, and [the release half]({guide['setup-release']}) comes later, if you want it.", "",
           "Every page of this site has a Markdown version at its address without the last slash, and `.md`: "
           f"{ORG}/guides/setup/ is {md('/guides/setup/')}, and the home page is {md('/')}. Links in them lead to the "
           "Markdown versions. The guides are the repository's own files (`docs/`, and `README.md` as the Overview), as they are on "
           f"`{BRANCH}`. [llms-full.txt]({ORG}/llms-full.txt) is every guide below, in this order, in one file.", ""]
    for heading, sources in guides.grouped():
        out += [f"## {heading}", ""]
        out += [f"- [{guides.title(s)}]({md('/guides/' + guides.slugs[s] + '/')}): {guides.describe(s)}" for s in sources]
        out.append("")
    ordered = sorted(metas, key=lambda m: (PAGE_ORDER.index(m["path"]) if m["path"] in PAGE_ORDER else len(PAGE_ORDER), m["path"]))
    out += ["## Pages", ""]
    out += [f"- [{'Home' if m['path'] == '/' else m['title']}]({md(m['path'])}): {m['description']}" for m in ordered]
    out += ["", "## Optional", "",
            f"- [Every guide in one file]({ORG}/llms-full.txt): the Markdown of every guide above, in the same order, each under its own address.",
            f"- [Hosted floors]({COM}/llms.txt): the hosted service at openfactoryfloor.com, for whoever would rather not run it themselves: sign in with GitHub and add a project, free for now.", ""]
    return "\n".join(out)


def llms_full(guides: Guides) -> str:
    """The .org's /llms-full.txt: every guide's Markdown version, joined, in the order of llms.txt, each after a short
    block naming the guide, its group and its addresses."""
    order = [(heading, s) for heading, sources in guides.grouped() for s in sources]
    out = [f"# {NAME}: every guide", "",
           f"> Every guide to {NAME}, in one file, in the order of {ORG}/llms.txt. Each is the same text as its Markdown version, "
           f"and each starts after a line of dashes with its name and addresses. They are the repository's own files ({REPO}), as "
           f"they are on `{BRANCH}`.", "", f"{SUMMARY}", ""]
    for n, (heading, source) in enumerate(order, 1):
        slug = guides.slugs[source]
        out += ["-" * 72, "", f"Guide {n} of {len(order)}: {guides.title(source)} ({heading})", f"Page: {ORG}/guides/{slug}/",
                f"Markdown: {ORG}{md_address(f'/guides/{slug}/')}", f"In the repository: {source}", "", guides.markdown(source).rstrip("\n"), ""]
    return "\n".join(out)


def com_llms_txt(metas: list[dict]) -> str:
    """The .com's /llms.txt: what this site is, in a few lines, and the way to the .org's."""
    pages = sorted(metas, key=lambda m: m["path"])
    out = [f"# {NAME}: hosted floors", "",
           f"> openfactoryfloor.com is {NAME}'s hosted service: sign in with GitHub at {ACCOUNT}, add a project to your factory, "
           "and see your project's factory floor, with nothing to run yourself. It is free for now. This site has a form to write to us, "
           "the terms of use of the hosted service, and a privacy notice saying what is kept and why.", "",
           f"{NAME} itself is free and open source, and runs in your own GitHub repository on GitHub Actions. What it is, how to set "
           "it up, and every guide are on the open-source site. The form is for a person to send.", "",
           "## The open-source project", "",
           f"- [{NAME} for AI agents]({ORG}/llms.txt): what it is, how to start, and every guide, in Markdown.", "",
           "## This site", ""]
    out += [f"- [{'Hosted floors' if m['path'] == '/' else m['title']}]({COM}{m['path']}): {m['description']}" for m in pages]
    return "\n".join(out) + "\n"


MD_LINK = re.compile(r"\]\((https?://[^()\s]+)\)|<(https?://[^\s<>]+)>")


def check_markdown(sites: dict[str, dict[str, bytes]], guides: Guides) -> None:
    """Every link to the sites in every Markdown version and llms file leads to a file of the site, and to a place on
    it when it names one: a guide's heading, or an id on the page a Markdown version stands for."""
    bases = {"org": ORG, "com": COM}
    ids = {md_address(f"/guides/{slug}/").lstrip("/"): guides.ids[source] for source, slug in guides.slugs.items()}
    for site, files in sites.items():
        for name, data in sorted(files.items()):
            if not (name.endswith(".md") or name in ("llms.txt", "llms-full.txt")):
                continue
            for m in MD_LINK.finditer(data.decode()):
                href = m.group(1) or m.group(2)
                target = next((other for other, base in bases.items() if href == base or href.startswith(base + "/")), None)
                if target is None:
                    continue
                path, _, anchor = (href[len(bases[target]):] or "/").partition("#")
                found = resolve(sites[target], path)
                if found is None:
                    raise Broken(f"{site}/{name}: the link {href!r} leads to no file.")
                if anchor:
                    if found in ids:
                        known = ids[found]
                    else:
                        page_of = found[:-len(".md")] + "/index.html" if found.endswith(".md") and found != "index.md" else "index.html" if found == "index.md" else found
                        known = set(IDS.findall(sites[target].get(page_of, b"").decode()))
                    if anchor not in known:
                        raise Broken(f"{site}/{name}: the link {href!r} leads to no place called #{anchor}.")


def build(out: pathlib.Path) -> dict[str, dict[str, bytes]]:
    """Make both sites. -> {"org": {file: bytes}, "com": {…}}, also written under `out`."""
    fonts = {name: (f"fonts/{name[:-len('.woff2')]}.{fingerprint(data)}.woff2", data)
             for name, data in ((n, (SRC / "fonts" / n).read_bytes()) for n in FONTS)}

    def font_url(m):
        if m.group(2) not in fonts:
            raise Broken(f"site/src/style.css names the font {m.group(2)}, which is not one of FONTS in site/build.py.")
        return f'url("/{fonts[m.group(2)][0]}")'
    css_bytes = FONT_URL.sub(font_url, (SRC / "style.css").read_text(encoding="utf-8")).encode()
    css = f"style.{fingerprint(css_bytes)}.css"
    licence = (SRC / "fonts" / FONT_LICENCE).read_bytes()
    js_bytes = (SRC / "form.js").read_bytes()
    js = f"form.{fingerprint(js_bytes)}.js"
    guides = Guides()
    filler = Filler(guides)
    draft = legal_is_draft()
    sites: dict[str, dict[str, bytes]] = {"org": {}, "com": {}}
    listed: dict[str, list[str]] = {"org": [], "com": []}
    hand: dict[str, list[tuple[str, dict, str]]] = {"org": [], "com": []}      # each indexed hand-written page: (its file in site/src, its meta, its HTML)
    for site in ("org", "com"):
        files = sites[site]
        files[css] = css_bytes
        for file, data in fonts.values():
            files[file] = data
        files["fonts/OFL.txt"] = licence
        icon = (SRC / "favicon.svg").read_bytes()
        check_plain_svg("site/src/favicon.svg", icon.decode("utf-8"))
        files["favicon.svg"] = icon
        for name in sorted(p.name for p in SRC.glob(f"{site}-*.html")):
            meta, body = source_page(name)
            filled = filler(name, body)
            for drawn in PLACE.finditer(body):
                if drawn.group(1) == "art":
                    file, data, _, _ = filler.art[drawn.group(2)]
                    files[file] = data
                if drawn.group(1) in ("picture", "full", "clip"):
                    file, data, _, _ = filler.pictures[drawn.group(2)]
                    files[file] = data
                if drawn.group(1) == "clip":
                    for file, data, _ in filler.clips[drawn.group(2)]:
                        files[file] = data
            index = meta.get("index", "yes") != "no"
            legal = meta.get("legal", "no") == "yes"
            if legal and site != "com":
                raise Broken(f"site/src/{name}: only the .com's pages say who provides the hosted service.")
            if legal and draft:                                # PROVIDER not yet filled in: a draft, said at the top, and kept out of search
                filled = DRAFT_NOTICE + filled
            script = js if "{{form}}" in body else None
            if script:
                files[js] = js_bytes
            markdown = md_address(meta["path"]) if index and site == "org" else None
            searched = index and not (legal and draft)
            files[file_for(meta["path"])] = page(site, meta["path"], meta["title"], meta["description"], filled, css, searched, script, markdown).encode()
            if searched:
                listed[site].append(meta["path"])
            if index:
                hand[site].append((name, meta, filled))
    for source in guides.sources:
        path, main = guide_page(guides, source)
        files = sites["org"]
        files[file_for(path)] = page("org", path, guides.title(source), guides.describe(source), main, css, markdown=md_address(path)).encode()
        listed["org"].append(path)
    # The Markdown versions of the .org's pages, and the files that tell an agent where they are (docs/SITES.md).
    org = sites["org"]
    with_md = set(listed["org"])
    for name, meta, filled in hand["org"]:
        org[file_for(md_address(meta["path"]))] = page_markdown(name, meta["path"], filled, with_md).encode()
    for source in guides.sources:
        org[file_for(md_address(f"/guides/{guides.slugs[source]}/"))] = guides.markdown(source).encode()
    org["llms.txt"] = llms_txt(guides, [meta for _, meta, _ in hand["org"]]).encode()
    org["llms-full.txt"] = llms_full(guides).encode()
    sites["com"]["llms.txt"] = com_llms_txt([meta for _, meta, _ in hand["com"]]).encode()
    for site, base in (("org", ORG), ("com", COM)):
        files = sites[site]
        urls = "".join(f"  <url><loc>{base}{p}</loc></url>\n" for p in sorted(listed[site]))
        files["sitemap.xml"] = f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{urls}</urlset>\n'.encode()
        files["robots.txt"] = f"User-agent: *\nAllow: /\n\nSitemap: {base}/sitemap.xml\n".encode()
    sites["org"]["robots.txt"] += f"\n# For AI agents: {ORG}/llms.txt\n".encode()
    check_links(sites)
    check_markdown(sites, guides)
    for site, files in sites.items():
        where = out / site
        if where.exists():
            shutil.rmtree(where)
        for name in sorted(files):
            target = where / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(files[name])
    return sites


HREF = re.compile(r'(?:href|src|poster)="([^"]*)"')
IDS = re.compile(r'\sid="([^"]+)"')


def resolve(files: dict[str, bytes], path: str) -> str | None:
    """Which file of a site answers this path, as CloudFront will serve it: /x/ is /x/index.html."""
    name = path.lstrip("/")
    if name == "" or name.endswith("/"):
        name += "index.html"
    return name if name in files else None


def check_links(sites: dict[str, dict[str, bytes]]) -> None:
    """Every link on every page of both sites leads somewhere: to a file of the site, and to a place on that page
    when it names one. Links to the other site are checked against it."""
    bases = {"org": ORG, "com": COM}
    for site, files in sites.items():
        for name, data in sorted(files.items()):
            if not name.endswith(".html"):
                continue
            text = data.decode()
            for href in HREF.findall(text):
                href = html.unescape(href)
                target_site, path = site, None
                for other, base in bases.items():
                    if href == base or href.startswith(base + "/"):
                        target_site, path = other, href[len(base):] or "/"
                if path is None:
                    if href.startswith(("https://", "http://")):
                        continue
                    if href.startswith("#"):
                        path = "/" + name + href
                    elif href.startswith("/"):
                        path = href
                    else:
                        raise Broken(f"{site}/{name}: the link {href!r} is neither to a page of the sites nor to another web address.")
                page_path, _, anchor = path.partition("#")
                found = resolve(sites[target_site], page_path) if not href.startswith("#") else name
                if found is None:
                    raise Broken(f"{site}/{name}: the link {href!r} leads to no page.")
                if anchor:
                    ids = set(IDS.findall(sites[target_site][found].decode()))
                    if anchor not in ids:
                        raise Broken(f"{site}/{name}: the link {href!r} leads to no place called #{anchor}.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build openfactoryfloor.org and openfactoryfloor.com from site/src and the guides in docs/.")
    parser.add_argument("--out", default=str(HERE / "out"), help="where to write org/ and com/ (default site/out)")
    args = parser.parse_args(argv)
    try:
        sites = build(pathlib.Path(args.out))
    except Broken as e:
        print(f"The sites were not built. {e}", file=sys.stderr)
        return 2
    for site, files in sites.items():
        pages = sum(1 for n in files if n.endswith(".html"))
        print(f"{site}: {pages} pages, {len(files)} files, in {pathlib.Path(args.out) / site}")
    if legal_is_draft():
        print("DRAFT: the .com's terms of use and privacy notice were built as drafts, because PROVIDER or HOSTED_AT in site/build.py is not yet "
              "filled in. They say DRAFT at their top and are kept out of search until it is.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
