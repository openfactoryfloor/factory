#!/usr/bin/env python3
"""Build the two sites of Open Factory Floor. See docs/SITES.md.

    python3 site/build.py [--out site/out]

writes `site/out/org/` (openfactoryfloor.org: what it is, how to start, every guide, how to contribute) and
`site/out/com/` (openfactoryfloor.com: hosted floors are coming, and a form to say you are interested).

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
BRANCH = "main"
MAKERS = "https://theaiengineers.co.uk"
CREDIT = (f'{NAME} is an open-source project created by <a href="{MAKERS}" rel="noopener">The AI Engineers</a> for the community.')
LEFT_OUT = {"EARLY_REVIEW_HISTORY.md"}                   # kept in the repository as a record; not a guide

# How the guides are grouped on the index, in order. A guide in docs/ that is named nowhere here is still built,
# and listed under "More": a new guide is never left off the site.
GROUPS = [
    ("Start here", ["overview", "readiness", "your-own-parts", "setup", "setup-release"]),
    ("On the line", ["review-standard", "automatic-reviewer", "judge", "release-gate", "release", "batching", "watch", "unattended"]),
    ("Before the line", ["hoppers", "hopper-review", "builder"]),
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


def guide_slug(source: str) -> str:
    return "overview" if source == "README.md" else pathlib.PurePosixPath(source).stem.lower().replace("_", "-")


def guide_sources() -> list[str]:
    found = ["README.md"] + sorted(f"docs/{p.name}" for p in (ROOT / "docs").glob("*.md") if p.name not in LEFT_OUT)
    return [s for s in found if (ROOT / s).is_file()]


def fingerprint(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:10]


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
        self.pages = {}
        for source in self.sources:
            link = self.linker(source)
            self.pages[source] = markup.Page(self.texts[source], link)

    def linker(self, source: str):
        def link(url: str) -> str:
            return self.rewrite(source, url)
        link.home = ORG
        return link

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

def head(site: str, path: str, title: str, description: str, css: str, index: bool = True) -> str:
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


def top(site: str, path: str) -> str:
    if site == "org":
        ways = [("/get-started/", "Get started"), ("/guides/", "Guides"), ("/contribute/", "Contribute")]
        aside = f'<li><a href="{COM}/">Hosted floors</a></li><li><a class="button small" href="{REPO}" rel="noopener">GitHub</a></li>'
        tag = ""
    else:
        ways = []
        aside = f'<li><a href="{ORG}/">The open-source project</a></li><li><a class="button primary small" href="/#register">Register interest</a></li>'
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
                 (f"{REPO}/blob/{BRANCH}/LICENSE", "Apache 2.0 licence")]
    else:
        links = [(ORG + "/", "It is open source: run it yourself for free at openfactoryfloor.org"), (REPO, "Source on GitHub"), ("/privacy/", "Privacy")]
    items = "".join(f'<li><a href="{href}"{" rel=" + chr(34) + "noopener" + chr(34) if href.startswith(REPO) else ""}>{words}</a></li>' for href, words in links)
    tail = f'\n<script src="/{script}" defer></script>' if script else ""
    return (f'<footer class="bottom"><div class="wrap"><p class="credit">{CREDIT}</p><ul class="bottom-links">{items}</ul>'
            f'<p class="label quiet-note">No cookies, no trackers, nothing from anybody else\'s servers.</p></div></footer>{tail}\n</body>\n</html>\n')


def page(site: str, path: str, title: str, description: str, body: str, css: str, index: bool = True, script: str | None = None) -> str:
    return (head(site, path, title, description, css, index) + "\n<body>\n" + top(site, path)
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


class Filler:
    """Fills the {{…}} places in a page's words: the station pictures, the pictures of the floor, links to guides and
    files (checked as they are written), the guides' list and the form."""

    def __init__(self, guides: Guides, art: dict | None = None, pictures: dict | None = None):
        self.guides = guides
        self.art = art_files() if art is None else art
        self.pictures = picture_files() if pictures is None else pictures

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
            if what == "guides":
                return self.listing()
            if what == "form":
                return self.form()
            raise Broken(f"site/src/{name}: {{{{{what}}}}} is not something the builder fills.")
        return PLACE.sub(fill, body)

    def listing(self) -> str:
        out = []
        for heading, sources in self.guides.grouped():
            out.append(f'<section class="guide-group" aria-labelledby="{markup.slug(heading)}">'
                       f'<h2 id="{markup.slug(heading)}" class="label">{html.escape(heading)}</h2>\n<ul class="guides-list">')
            for s in sources:
                out.append(f'<li><a href="/guides/{self.guides.slugs[s]}/"><strong>{html.escape(self.guides.title(s))}</strong>'
                           f'<span>{html.escape(self.guides.describe(s))}</span></a></li>')
            out.append("</ul></section>")
        return "\n".join(out)

    def form(self) -> str:
        return """<form id="interest" class="interest" method="post" novalidate aria-describedby="form-note">
<p id="form-note" class="form-note">Every field but your project or organisation is needed. <a href="/privacy/">What happens to what you type</a>.</p>
<div class="field"><label for="f-name">Your name</label><input id="f-name" name="name" type="text" autocomplete="name" required maxlength="120"></div>
<div class="field"><label for="f-email">Your email address</label><input id="f-email" name="email" type="email" autocomplete="email" required maxlength="200" inputmode="email"></div>
<div class="field"><label for="f-org">Project or organisation <span class="hint">(if you like)</span></label><input id="f-org" name="organisation" type="text" autocomplete="organization" maxlength="200"></div>
<div class="field"><label for="f-message">What would you use a hosted floor for?</label><textarea id="f-message" name="message" required maxlength="5000" rows="5"></textarea></div>
<div class="trap" aria-hidden="true"><label for="f-website">Leave this empty</label><input id="f-website" name="website" type="text" tabindex="-1" autocomplete="off"></div>
<p id="needs-script" class="needs-script">This form needs JavaScript to send. Nothing you type is sent anywhere until you press the button.</p>
<div class="form-end"><button type="submit" disabled>Register my interest</button></div>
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
    if path.endswith(".html") or path.endswith(".txt") or path.endswith(".xml") or path.endswith(".svg"):
        return path.lstrip("/")
    if not path.endswith("/"):
        raise Broken(f"The page {path} has no trailing slash.")
    return (path.lstrip("/") + "index.html")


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
    sites: dict[str, dict[str, bytes]] = {"org": {}, "com": {}}
    listed: dict[str, list[str]] = {"org": [], "com": []}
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
                if drawn.group(1) in ("picture", "full"):
                    file, data, _, _ = filler.pictures[drawn.group(2)]
                    files[file] = data
            index = meta.get("index", "yes") != "no"
            script = js if "{{form}}" in body else None
            if script:
                files[js] = js_bytes
            files[file_for(meta["path"])] = page(site, meta["path"], meta["title"], meta["description"], filled, css, index, script).encode()
            if index:
                listed[site].append(meta["path"])
    for source in guides.sources:
        path, main = guide_page(guides, source)
        files = sites["org"]
        files[file_for(path)] = page("org", path, guides.title(source), guides.describe(source), main, css).encode()
        listed["org"].append(path)
    for site, base in (("org", ORG), ("com", COM)):
        files = sites[site]
        urls = "".join(f"  <url><loc>{base}{p}</loc></url>\n" for p in sorted(listed[site]))
        files["sitemap.xml"] = f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{urls}</urlset>\n'.encode()
        files["robots.txt"] = f"User-agent: *\nAllow: /\n\nSitemap: {base}/sitemap.xml\n".encode()
    check_links(sites)
    for site, files in sites.items():
        where = out / site
        if where.exists():
            shutil.rmtree(where)
        for name in sorted(files):
            target = where / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(files[name])
    return sites


HREF = re.compile(r'(?:href|src)="([^"]*)"')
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
