#!/usr/bin/env python3
"""Build the two sites of Open Factory Floor. See docs/SITES.md.

    python3 site/build.py [--out site/out] [--contact-endpoint https://….lambda-url.REGION.on.aws/]

writes `site/out/org/` (openfactoryfloor.org: what it is, how to start, every guide, how to contribute) and
`site/out/com/` (openfactoryfloor.com: hosted floors are coming, and a form to say you are interested).

The guides are made from docs/*.md and README.md in this repository at the time of the build, so there is one copy of
each to keep right. A link between guides becomes a link between the site's pages; a link to any other file of the
repository becomes a link to it on GitHub. A link that leads nowhere, to a page or to a place on a page, stops the
build, and so does one the builder does not know how to write.

The same files in give the same bytes out: nothing depends on the time, the machine or the order a directory is
listed in. It uses Python's standard library only.

`--contact-endpoint` is the address of the form's backend (hosting/contact/, made by `hosting/aws_site.py contact`).
Without it the form says it is not open yet, in place of its button, so the site can be published first.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import pathlib
import re
import shutil
import sys
import urllib.parse

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import drawings  # noqa: E402
import markup  # noqa: E402

ROOT = HERE.parent
SRC = HERE / "src"
NAME = "Open Factory Floor"
ORG, COM = "https://openfactoryfloor.org", "https://openfactoryfloor.com"
REPO = "https://github.com/theaiengineers/factory"
BRANCH = "main"
MAKERS = "https://theaiengineers.co.uk"
CREDIT = (f'{NAME} is an open-source project created by <a href="{MAKERS}" rel="noopener">The AI Engineers</a> for the community.')
LEFT_OUT = {"EARLY_REVIEW_HISTORY.md"}                   # kept in the repository as a record; not a guide
ENDPOINT = re.compile(r"https://[a-z0-9][a-z0-9.-]{1,250}[a-z0-9](?::\d{2,5})?/?")

# How the guides are grouped on the index, in order. A guide in docs/ that is named nowhere here is still built,
# and listed under "More": a new guide is never left off the site.
GROUPS = [
    ("Start here", ["overview", "readiness", "your-own-parts", "setup", "setup-release"]),
    ("On the line", ["review-standard", "automatic-reviewer", "judge", "release-gate", "release", "watch"]),
    ("Before the line", ["hoppers", "hopper-review", "builder"]),
    ("Seeing how it is going", ["app", "status", "record-page", "events", "cost", "connector", "api"]),
    ("Hosting", ["hosting", "serverless", "sites"]),
]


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
        '<meta name="color-scheme" content="light dark">',
        '<meta name="theme-color" content="#fffdf8" media="(prefers-color-scheme: light)">',
        '<meta name="theme-color" content="#1f2127" media="(prefers-color-scheme: dark)">',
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
        ways = [("/get-started/", "Get started"), ("/guides/", "Guides"), ("/contribute/", "Contribute"), (REPO, "GitHub"), (COM + "/", "Hosted")]
        home, sub = "/", "open source"
    else:
        ways = [("/", "Hosted floors"), (ORG + "/", "Open source"), (REPO, "GitHub")]
        home, sub = "/", "hosted"
    items = []
    for href, words in ways:
        here = href != "/" and path.startswith(href) or (href == "/" and path == "/" and site == "com")
        cls = ' class="other"' if href.startswith((ORG, COM)) else ""
        items.append(f'<li><a href="{href}"{cls}{" aria-current=" + chr(34) + "page" + chr(34) if here else ""}>{words}</a></li>')
    return (f'<a class="skip-link" href="#main">Skip to the content</a>\n<header class="top"><div class="wrap">'
            f'<a class="brand" href="{home}">{drawings.mark()}<span>{NAME}<small>{sub}</small></span></a>'
            f'<nav class="ways" aria-label="Site"><ul>{"".join(items)}</ul></nav></div></header>\n<div class="belt-rule" aria-hidden="true"></div>')


def bottom(site: str, script: str | None = None) -> str:
    if site == "org":
        links = [(COM + "/", "Rather have it hosted? openfactoryfloor.com"), (REPO, "Source on GitHub"), ("/guides/", "All the guides"),
                 (f"{REPO}/blob/{BRANCH}/LICENSE", "Apache 2.0 licence")]
    else:
        links = [(ORG + "/", "It is open source: run it yourself for free at openfactoryfloor.org"), (REPO, "Source on GitHub"), ("/privacy/", "Privacy")]
    items = "".join(f'<li><a href="{href}"{" rel=" + chr(34) + "noopener" + chr(34) if href.startswith(REPO) else ""}>{words}</a></li>' for href, words in links)
    tail = f'\n<script src="/{script}" defer></script>' if script else ""
    return (f'<footer class="bottom"><div class="wrap"><p class="credit">{CREDIT}</p><ul>{items}</ul>'
            f'<p class="quiet">No cookies, no trackers, nothing from anybody else\'s servers.</p></div></footer>{tail}\n</body>\n</html>\n')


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


class Filler:
    """Fills the {{…}} places in a page's words: drawings, links to guides and files (checked as they are
    written), the guides' list and the form."""

    def __init__(self, guides: Guides, endpoint: str | None):
        self.guides, self.endpoint = guides, endpoint

    def __call__(self, name: str, body: str) -> str:
        def fill(m):
            what, arg = m.group(1), m.group(2)
            if what == "floor":
                return drawings.floor()
            if what == "mini":
                return drawings.mini(arg)
            if what in ("hosted", "lost"):
                return getattr(drawings, what)()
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
            out.append(f'<h2 id="{markup.slug(heading)}">{html.escape(heading)}</h2>\n<ul class="guides-list">')
            for s in sources:
                out.append(f'<li><a href="/guides/{self.guides.slugs[s]}/"><strong>{html.escape(self.guides.title(s))}</strong>'
                           f'<span>{html.escape(self.guides.describe(s))}</span></a></li>')
            out.append("</ul>")
        return "\n".join(out)

    def form(self) -> str:
        endpoint = f' data-endpoint="{html.escape(self.endpoint, quote=True)}"' if self.endpoint else ""
        if self.endpoint:
            send = ('<p id="needs-script" class="needs-script">This form needs JavaScript to send. Nothing you type is sent anywhere until you press the button.</p>\n'
                    '<button type="submit" disabled>Register my interest</button>')
        else:
            send = ('<p class="closed" role="note"><strong>The form is not open yet.</strong> Nothing typed here can be sent, and nothing is kept. '
                    f'Until it opens, you can follow the project <a href="{REPO}" rel="noopener">on GitHub</a>.</p>')
        return f"""<form id="interest" class="interest" method="post" novalidate{endpoint} aria-describedby="form-note">
<p id="form-note" class="quiet">Every field but your organisation is needed. <a href="/privacy/">What happens to what you type</a>.</p>
<div><label for="f-name">Your name</label><input id="f-name" name="name" type="text" autocomplete="name" required maxlength="100"></div>
<div><label for="f-email">Your email address</label><input id="f-email" name="email" type="email" autocomplete="email" required maxlength="200" inputmode="email"></div>
<div><label for="f-org">Project or organisation <span class="hint">(if you like)</span></label><input id="f-org" name="organisation" type="text" autocomplete="organization" maxlength="150"></div>
<div><label for="f-message">What would you use a hosted floor for?</label><textarea id="f-message" name="message" required maxlength="2000" rows="5"></textarea></div>
<div class="trap" aria-hidden="true"><label for="f-website">Leave this empty</label><input id="f-website" name="website" type="text" tabindex="-1" autocomplete="off"></div>
{send}
<p id="said" class="said" role="status" aria-live="polite" tabindex="-1"></p>
</form>"""


def guide_page(guides: Guides, source: str) -> tuple[str, str]:
    """(the guide's path on the site, the HTML of its main part)."""
    slug, gp = guides.slugs[source], guides.pages[source]
    sections = [(i, t) for level, i, t in gp.headings if level == 2]
    toc = "".join(f'<li class="sub"><a href="#{i}">{html.escape(t)}</a></li>' for i, t in sections)
    side = ['<nav class="side" aria-label="Guides">']
    for heading, sources in guides.grouped():
        side.append(f'<p class="group">{html.escape(heading)}</p><ul>')
        for s in sources:
            current = ' aria-current="page"' if s == source else ""
            side.append(f'<li><a href="/guides/{guides.slugs[s]}/"{current}>{html.escape(guides.title(s))}</a></li>')
            if s == source and toc:
                side.append(toc)
        side.append("</ul>")
    side.append("</nav>")
    order = [s for _, group in guides.grouped() for s in group]
    after = order[order.index(source) + 1] if order.index(source) + 1 < len(order) else None
    body = gp.html
    first_h1 = re.search(r"<h1 [^>]*>.*?</h1>", body, flags=re.S)
    if source == "README.md" and first_h1:                 # the README's own name for the project stays in the repository; here it is the overview
        body = body.replace(first_h1.group(0), '<h1 id="overview">Overview</h1>', 1)
    elif not first_h1:
        body = f'<h1 id="top">{html.escape(guides.title(source))}</h1>\n' + body
    if sections:
        mobile = (f'<details class="toc"><summary>On this page</summary><ul>'
                  + "".join(f'<li><a href="#{i}">{html.escape(t)}</a></li>' for i, t in sections) + "</ul></details>")
        h1_end = body.find("</h1>") + len("</h1>")
        body = body[:h1_end] + "\n" + mobile + body[h1_end:]
    source_link = f"{REPO}/blob/{BRANCH}/{source}"
    tail = (f'<p class="source">This guide is <a href="{source_link}" rel="noopener">{source}</a> in the repository, and this page is made from it. '
            f'Something wrong or unclear? <a href="{REPO}/issues" rel="noopener">Open an issue</a> or send a pull request.'
            + (f' Next: <a href="/guides/{guides.slugs[after]}/">{html.escape(guides.title(after))}</a>.' if after else "") + "</p>")
    main = (f'<div class="wrap"><p class="eyebrow crumbs"><a href="/guides/">Guides</a></p><div class="guide">{"".join(side)}'
            f'<article>\n{body}\n{tail}\n</article></div></div>')
    return f"/guides/{slug}/", main


def file_for(path: str) -> str:
    if path.endswith(".html") or path.endswith(".txt") or path.endswith(".xml") or path.endswith(".svg"):
        return path.lstrip("/")
    if not path.endswith("/"):
        raise Broken(f"The page {path} has no trailing slash.")
    return (path.lstrip("/") + "index.html")


def build(out: pathlib.Path, endpoint: str | None = None) -> dict[str, dict[str, bytes]]:
    """Make both sites. -> {"org": {file: bytes}, "com": {…}}, also written under `out`."""
    if endpoint is not None and not ENDPOINT.fullmatch(endpoint):
        raise Broken("--contact-endpoint is an https address with nothing after the name but an optional /, such as https://ID.lambda-url.REGION.on.aws/")
    css_bytes = (SRC / "style.css").read_bytes()
    css = f"style.{fingerprint(css_bytes)}.css"
    js_bytes = (SRC / "form.js").read_bytes()
    js = f"form.{fingerprint(js_bytes)}.js"
    guides = Guides()
    filler = Filler(guides, endpoint)
    sites: dict[str, dict[str, bytes]] = {"org": {}, "com": {}}
    listed: dict[str, list[str]] = {"org": [], "com": []}
    for site in ("org", "com"):
        files = sites[site]
        files[css] = css_bytes
        files["favicon.svg"] = drawings.FAVICON.encode()
        for name in sorted(p.name for p in SRC.glob(f"{site}-*.html")):
            meta, body = source_page(name)
            filled = filler(name, body)
            index = meta.get("index", "yes") != "no"
            script = js if "{{form}}" in body and endpoint else None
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
    parser.add_argument("--contact-endpoint", default=None, help="the address of the interest form's backend; without it the form says it is not open yet")
    args = parser.parse_args(argv)
    try:
        sites = build(pathlib.Path(args.out), args.contact_endpoint or None)
    except Broken as e:
        print(f"The sites were not built. {e}", file=sys.stderr)
        return 2
    for site, files in sites.items():
        pages = sum(1 for n in files if n.endswith(".html"))
        print(f"{site}: {pages} pages, {len(files)} files, in {pathlib.Path(args.out) / site}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
