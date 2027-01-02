"""site/build.py: the two sites, openfactoryfloor.org and openfactoryfloor.com, built from site/src and docs/.
Nothing here reaches the network: the sites are built into a temporary directory and read back."""
import hashlib
import html
import importlib.util
import json
import pathlib
import re
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("site_build", ROOT / "site" / "build.py")
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)
markup = sys.modules["markup"]

LEGAL = ("privacy/index.html", "terms/index.html")      # the .com's pages that say who provides the hosted service
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_built = {}


def built():
    """Both sites, built once and kept: {"org": {file: bytes}, "com": {...}}."""
    if not _built:
        with tempfile.TemporaryDirectory() as out:
            _built["sites"] = build.build(pathlib.Path(out))
    return _built["sites"]


def pages(sites):
    for site, files in sites.items():
        for name, data in sorted(files.items()):
            if name.endswith(".html"):
                yield site, name, data.decode()


class Built(unittest.TestCase):
    def test_the_same_input_gives_the_same_bytes(self):
        with tempfile.TemporaryDirectory() as one, tempfile.TemporaryDirectory() as two:
            first, second = build.build(pathlib.Path(one)), build.build(pathlib.Path(two))
            self.assertEqual(first, second)
            for site in ("org", "com"):
                on_disk = {p.relative_to(pathlib.Path(one) / site).as_posix(): p.read_bytes() for p in (pathlib.Path(one) / site).rglob("*") if p.is_file()}
                self.assertEqual(on_disk, first[site])

    def test_every_guide_is_a_page(self):
        org = built()["org"]
        docs = sorted(p.name for p in (ROOT / "docs").glob("*.md"))
        self.assertIn("EARLY_REVIEW_HISTORY.md", docs)
        for name in docs:
            slug = pathlib.Path(name).stem.lower().replace("_", "-")
            if name == "EARLY_REVIEW_HISTORY.md":
                self.assertNotIn(f"guides/{slug}/index.html", org)
                continue
            self.assertIn(f"guides/{slug}/index.html", org, name)
            self.assertIn(f'href="/guides/{slug}/"', org["guides/index.html"].decode(), f"{name} is not on the guides index")
        self.assertIn("guides/overview/index.html", org)

    def test_the_pages_each_site_has(self):
        org, com = built()["org"], built()["com"]
        for name in ("index.html", "get-started/index.html", "guides/index.html", "contribute/index.html", "404.html", "robots.txt", "sitemap.xml", "favicon.svg"):
            self.assertIn(name, org)
        for name in ("index.html", "privacy/index.html", "terms/index.html", "404.html", "robots.txt", "sitemap.xml", "favicon.svg"):
            self.assertIn(name, com)
        self.assertNotIn("guides/index.html", com)

    def test_every_internal_link_leads_somewhere(self):
        sites = built()
        bases = {"org": build.ORG, "com": build.COM}
        checked = 0
        for site, name, text in pages(sites):
            ids = set(re.findall(r'\sid="([^"]+)"', text))
            for href in (html.unescape(h) for h in re.findall(r'(?:href|src)="([^"]*)"', text)):
                target, path = site, None
                for other, base in bases.items():
                    if href == base or href.startswith(base + "/"):
                        target, path = other, href[len(base):] or "/"
                if path is None and href.startswith("#"):
                    self.assertIn(href[1:], ids, f"{site}/{name}: {href}")
                    checked += 1
                    continue
                if path is None and href.startswith("/"):
                    path = href
                if path is None:
                    self.assertTrue(href.startswith("https://"), f"{site}/{name}: {href} is neither internal nor https")
                    continue
                page, _, anchor = path.partition("#")
                file = page.lstrip("/") + ("index.html" if page.endswith("/") else "")
                self.assertIn(file, sites[target], f"{site}/{name}: {href}")
                if anchor:
                    self.assertIn(f'id="{anchor}"', sites[target][file].decode(), f"{site}/{name}: {href}")
                checked += 1
        self.assertGreater(checked, 500)

    def test_links_between_guides_are_the_sites_own(self):
        setup = built()["org"]["guides/setup/index.html"].decode()
        self.assertIn('href="/guides/readiness/"', setup)
        self.assertNotIn('href="READINESS.md"', setup)
        self.assertIn(f'href="{build.REPO}/blob/main/spec/factory-file.md"', setup)
        for _, name, text in pages(built()):
            self.assertNotRegex(text, r'<a [^>]*href="(?!https://github\.com/)[^"]*\.md(#[^"]*)?"', name)     # a page's Markdown version is named only in its <head>

    def test_no_email_address_anywhere(self):
        for site, files in built().items():
            for name, data in files.items():
                self.assertIsNone(EMAIL.search(data.decode("utf-8", "replace")), f"{site}/{name}")
        for name, data in built()["com"].items():
            self.assertIsNone(EMAIL.search(data.decode("utf-8", "replace")), name)

    def test_never_the_word_foundation(self):
        for sites in (built(),):
            for site, files in sites.items():
                for name, data in files.items():
                    self.assertNotIn("foundation", data.decode("utf-8", "replace").lower(), f"{site}/{name}")

    def test_nothing_is_loaded_from_elsewhere_and_nothing_inline(self):
        for site, name, text in pages(built()):
            for src in re.findall(r'<script[^>]*\ssrc="([^"]*)"', text):
                self.assertTrue(src.startswith("/") and not src.startswith("//"), f"{site}/{name}: {src}")
            self.assertNotRegex(text, r"<script(?![^>]*\ssrc=)[^>]*>", f"{site}/{name}: a script written into the page")
            self.assertNotRegex(text, r"\sstyle=", f"{site}/{name}: a style written into the page")
            self.assertNotRegex(text, r"<style", f"{site}/{name}")
            self.assertNotRegex(text, r"\son[a-z]+=", f"{site}/{name}: a handler written into the page")
            for tag in re.findall(r"<link[^>]*>", text):
                if 'rel="stylesheet"' in tag or 'rel="icon"' in tag or "preload" in tag:
                    self.assertRegex(tag, r'href="/[^/]', f"{site}/{name}: {tag}")
            self.assertNotRegex(text.lower(), r"fonts\.(googleapis|gstatic)|cdn\.|unpkg|jsdelivr|googletagmanager|google-analytics|plausible\.io|segment\.(io|com)", f"{site}/{name}")
        for site, files in built().items():
            css = [n for n in files if n.endswith(".css")]
            self.assertEqual(len(css), 1, "one stylesheet")
            text = files[css[0]].decode()
            self.assertNotIn("@import", text)
            self.assertNotRegex(text, r"url\(\s*['\"]?(https?:)?//", "nothing fetched by the stylesheet")
            for url in re.findall(r"url\(\s*['\"]?([^'\")]+)", text):          # every url() is one of the site's own files
                self.assertTrue(url.startswith("/") and not url.startswith("//"), url)
                self.assertIn(url.lstrip("/"), files, url)
            faces = re.findall(r"@font-face\s*\{[^}]*\}", text)
            self.assertEqual(len(faces), 2)
            for face in faces:
                self.assertIn("font-display: swap", face)
                self.assertRegex(face, r'src: url\("/fonts/[A-Za-z-]+\.[0-9a-f]{10}\.woff2"\) format\("woff2"\)')

    def test_the_fonts_are_the_sites_own_and_cannot_change_silently(self):
        pinned = {"Geist-Variable.woff2": "2ffebe993e969069a9789d15164b7715d42491b5835516c5e3b935d5f81b05f1",
                  "GeistMono-Variable.woff2": "afaacc4c5fbba89d2ebf7a02dc4070208540874592a5504d57175782fe893101"}
        fonts = ROOT / "site" / "src" / "fonts"
        self.assertEqual(set(build.FONTS), set(pinned))
        for name, digest in pinned.items():
            data = (fonts / name).read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), digest, f"{name} changed")
            self.assertEqual(data[:4], b"wOF2")
            for site in built().values():
                published = f"fonts/{name[:-6]}.{digest[:10]}.woff2"
                self.assertEqual(site[published], data, published)
        licence = (fonts / "OFL.txt").read_text()
        self.assertIn("SIL OPEN FONT LICENSE VERSION 1.1", licence.upper())
        self.assertIn("Geist", licence)
        for site in built().values():                                 # the licence travels with the fonts
            self.assertEqual(site["fonts/OFL.txt"].decode(), licence)
        css = (ROOT / "site" / "src" / "style.css").read_text()
        self.assertRegex(css, r'--font-sans:\s*"Geist", ui-sans-serif,')
        self.assertRegex(css, r'--font-mono:\s*"Geist Mono", ui-monospace,')
        with self.assertRaises(build.Broken), tempfile.TemporaryDirectory() as out, \
                mock.patch.object(build, "FONTS", ("Geist-Variable.woff2",)):       # the stylesheet names a font the build does not have
            build.build(pathlib.Path(out))

    def test_the_credit_and_the_way_to_the_other_site_are_on_every_page(self):
        for site, name, text in pages(built()):
            self.assertIn("is an open-source project created by", text, f"{site}/{name}")
            self.assertIn('href="https://theaiengineers.co.uk"', text, f"{site}/{name}")
            self.assertIn("for the community", text, f"{site}/{name}")
            other = build.COM if site == "org" else build.ORG
            self.assertIn(f'href="{other}/"', text, f"{site}/{name}")
            self.assertIn(f'href="{build.REPO}"', text, f"{site}/{name}")

    def test_each_page_says_what_it_is(self):
        for site, name, text in pages(built()):
            self.assertRegex(text, r"<title>[^<]{3,}</title>", name)
            self.assertRegex(text, r'<meta name="description" content="[^"]{20,}">', name)
            self.assertIn('property="og:title"', text, name)
            self.assertIn('<html lang="en-GB">', text, name)
            self.assertEqual(text.count("<h1"), 1, f"{site}/{name}: one main heading")
            if name == "404.html" or (site == "com" and name in LEGAL and build.legal_is_draft()):
                self.assertIn('content="noindex"', text)
                self.assertNotIn('rel="canonical"', text)
                if name in LEGAL:
                    self.assertNotIn(f"<loc>{build.COM}/{name[: -len('index.html')]}</loc>", built()[site]["sitemap.xml"].decode(), name)
            else:
                base = build.ORG if site == "org" else build.COM
                path = "/" + name[: -len("index.html")]
                self.assertIn(f'<link rel="canonical" href="{base}{path}">', text, name)
                self.assertIn(f"<loc>{base}{path}</loc>", built()[site]["sitemap.xml"].decode(), name)

    def test_every_drawing_says_what_it_shows(self):
        for site, name, text in pages(built()):
            for svg in re.findall(r"<svg[^>]*>", text):
                if 'aria-hidden="true"' in svg:
                    continue
                self.assertIn('role="img"', svg, f"{site}/{name}")
                self.assertIn("aria-labelledby=", svg, f"{site}/{name}")
            for ident in re.findall(r'<svg[^>]*aria-labelledby="([^"]+)"', text):
                for one in ident.split():
                    self.assertRegex(text, rf'<(title|desc) id="{one}">[^<]+<', f"{site}/{name}")
            for img in re.findall(r"<img[^>]*>", text):
                self.assertRegex(img, r'\salt="[^"]{5,}"', f"{site}/{name}: {img}")
                self.assertRegex(img, r'\swidth="\d+" height="\d+"', f"{site}/{name}: {img}")
        home = built()["org"]["index.html"].decode()
        for kind, words in build.ART.items():
            found = re.search(rf'<img class="art" src="/(art/{kind}\.[0-9a-f]{{10}}\.(svg|png))" alt="([^"]+)"', home)
            self.assertIsNotNone(found, kind)
            self.assertIn(found.group(1), built()["org"], kind)
            self.assertEqual(html.unescape(found.group(3)), words)
        self.assertFalse(any(n.startswith("art/") for n in built()["com"]), "the .com shows no station drawing, so carries none")

    def test_each_station_drawing_is_one_file_of_its_own(self):
        art = ROOT / "site" / "src" / "art"
        pictures = [p for p in art.iterdir() if p.name not in build.ART_NOTICES]
        self.assertEqual(sorted(p.stem for p in pictures), sorted(build.ART))
        for file in pictures:
            self.assertIn(file.suffix, build.ART_KINDS)
            self.assertIn('fill="#C8A15A"', file.read_text(), "brass is baked in: the pages show each through <img>")
            self.assertNotIn("currentColor", file.read_text())
        notice = (art / "LICENSE-phosphor.txt").read_text()            # the MIT notice travels with the icons
        self.assertIn("MIT License", notice)
        self.assertIn("Phosphor Icons", notice)
        for site in built().values():
            self.assertFalse(any("LICENSE" in n for n in site), "the notice is kept in the repository, not published as art")
        self.assertIn("phosphoricons.com", (ROOT / "docs" / "DESIGN.md").read_text())
        self.assertFalse((ROOT / "site" / "drawings.py").exists(), "the old drawings are gone")

    def test_a_drawing_that_could_carry_a_style_or_a_script_stops_the_build(self):
        good = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 160"><rect width="10" height="10" fill="#C8A15A"/></svg>'
        self.assertEqual(build.picture_size("x.svg", good.encode()), (240, 160))
        for bad in ('<svg viewBox="0 0 1 1" style="fill:red"></svg>', '<svg viewBox="0 0 1 1"><style>*{}</style></svg>',
                    '<svg viewBox="0 0 1 1"><script>x()</script></svg>', '<svg viewBox="0 0 1 1"><a href="https://x.example/">x</a></svg>',
                    '<svg viewBox="0 0 1 1"><a xlink:href="https://x.example/">x</a></svg>',
                    '<svg viewBox="0 0 1 1"><rect xlink:href="#a"/></svg>', '<svg viewBox="0 0 1 1"><rect href = "#a"/></svg>',
                    '<svg viewBox="0 0 1 1" onload="x()"></svg>', '<svg viewBox="0 0 1 1"><rect ev:onclick="x()"/></svg>',
                    '<svg viewBox="0 0 1 1"><image href="a.png"/></svg>', '<svg viewBox="0 0 1 1"><use xlink:href="#a"/></svg>',
                    '<svg viewBox="0 0 1 1"><use/></svg>', '<svg viewBox="0 0 1 1"><set attributeName="x" to="1"/></svg>',
                    '<svg viewBox="0 0 1 1"><animate attributeName="x" to="1"/></svg>',
                    '<svg viewBox="0 0 1 1"><animateTransform attributeName="transform"/></svg>',
                    '<svg viewBox="0 0 1 1"><animateMotion path="M0 0"/></svg>', '<svg viewBox="0 0 1 1"><foreignObject/></svg>',
                    '<svg viewBox="0 0 1 1"><svg:script>x()</svg:script></svg>', '<svg viewBox="0 0 1 1"><svg:use/></svg>',
                    '<svg viewBox="0 0 1 1"><svg:set attributeName="fill" to="red"/></svg>', '<svg viewBox="0 0 1 1"><x:animate/></svg>',
                    '<svg viewBox="0 0 1 1"><svg:style>*{}</svg:style></svg>', '<svg viewBox="0 0 1 1"><svg:foreignObject/></svg>',
                    '<svg viewBox="0 0 1 1"><svg:image/></svg>', '<svg viewBox="0 0 1 1"><svg:a>x</svg:a></svg>',
                    '<svg viewBox="0 0 1 1"><my-ns.v2:script/></svg>',
                    '<svg viewBox="0 0 1 1"><rect fill="url(https://x.example/a.svg#p)"/></svg>',
                    '<!DOCTYPE svg [<!ENTITY a "b">]><svg viewBox="0 0 1 1"></svg>',
                    "<p>no svg</p>"):
            with self.assertRaises(build.Broken, msg=bad):
                build.picture_size("x.svg", bad.encode())
        self.assertEqual(build.picture_size("x.svg", b'<svg viewBox="0 0 8 8"><rect fill="url(#p)"/></svg>'), (8, 8))   # a pattern of its own is fine
        with self.assertRaises(build.Broken) as said:
            build.picture_size("x.svg", b'<svg viewBox="0 0 1 1" style="fill:red"></svg>')
        self.assertEqual(str(said.exception), "site/src/art/x.svg has a style, which a picture on the sites may not have.")
        build.check_plain_svg("site/src/favicon.svg", (ROOT / "site" / "src" / "favicon.svg").read_text())
        for kind in build.ART:
            build.picture_size(f"{kind}.svg", (ROOT / "site" / "src" / "art" / f"{kind}.svg").read_bytes())
        png = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (480).to_bytes(4, "big") + (320).to_bytes(4, "big") + b"\x08\x06\x00\x00\x00"
        self.assertEqual(build.picture_size("x.png", png), (480, 320))
        with self.assertRaises(build.Broken):
            build.picture_size("x.png", b"GIF89a" + bytes(30))
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(build, "SRC", pathlib.Path(folder)):
            (pathlib.Path(folder) / "art").mkdir()
            for kind in build.ART:
                (pathlib.Path(folder) / "art" / f"{kind}.svg").write_text(good)
            self.assertEqual(set(build.art_files()), set(build.ART))
            (pathlib.Path(folder) / "art" / "gate.png").write_bytes(png)
            with self.assertRaises(build.Broken):                 # two drawings for one station
                build.art_files()
            (pathlib.Path(folder) / "art" / "gate.svg").unlink()
            self.assertTrue(build.art_files()["gate"][0].endswith(".png"))      # a raster stands in by being the file
            (pathlib.Path(folder) / "art" / "hopper.svg").unlink()
            with self.assertRaises(build.Broken):                 # one missing
                build.art_files()

    def test_dark_only_and_the_colours_are_named_once(self):
        for site, name, text in pages(built()):
            self.assertIn('<meta name="color-scheme" content="dark">', text, f"{site}/{name}")
            self.assertNotIn("prefers-color-scheme", text, f"{site}/{name}")
        css = (ROOT / "site" / "src" / "style.css").read_text()
        self.assertIn("color-scheme: dark", css)
        self.assertNotIn("prefers-color-scheme", css)
        self.assertNotRegex(css, r"linear-gradient|conic-gradient", "no gradients but the dot grid")
        self.assertIn("prefers-reduced-motion", css)
        for token, value in (("--floor", "#0A0C0F"), ("--panel", "#0E1216"), ("--text", "#E8ECF1"), ("--work", "#FFB224"),
                             ("--pass", "#3DD68C"), ("--back", "#FF8A90"), ("--dim", "#7D8996")):
            self.assertRegex(css, rf"{token}:\s*{value};", token)
        for font in ("--font-sans:", "--font-mono:"):
            self.assertIn(font, css)

    def test_mono_text_has_no_ligatures(self):
        # Geist Mono's ligatures swallow the space before "--" (a command's "app --repo" showed as "app--repo").
        css = (ROOT / "site" / "src" / "style.css").read_text()
        rules = [(m.start(), m.group(1).split("*/")[-1].strip(), m.group(2)) for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css)]
        plain = [r for r in rules if "font-variant-ligatures: none" in r[2]]
        self.assertEqual(len(plain), 1)
        at, named, _ = plain[0]
        named = {s.strip() for s in named.split(",")}
        mono = [r for r in rules if "var(--font-mono)" in r[2]]
        self.assertGreater(len(mono), 5)
        for start, selectors, _ in mono:
            self.assertLess(start, at, f"{selectors}: set before the rule that turns ligatures off")
            for one in selectors.split(","):
                self.assertIn(one.strip(), named, f"{one.strip()} sets the mono font but keeps its ligatures")
        self.assertNotIn("font-variant", "".join(r[2] for r in rules if r[0] > at))

    def test_every_form_field_has_a_label(self):
        com = built()["com"]["index.html"].decode()
        for ident in re.findall(r'<(?:input|textarea)[^>]*\sid="([^"]+)"', com):
            self.assertIn(f'<label for="{ident}">', com)

    def test_robots_and_sitemap(self):
        for site, base in (("org", build.ORG), ("com", build.COM)):
            files = built()[site]
            agents = f"\n# For AI agents: {base}/llms.txt\n" if site == "org" else ""
            self.assertEqual(files["robots.txt"].decode(), f"User-agent: *\nAllow: /\n\nSitemap: {base}/sitemap.xml\n" + agents)
            self.assertNotIn("404", files["sitemap.xml"].decode())


MD_LINK = re.compile(r"\]\(([^()\s]+)\)")


class ForAgents(unittest.TestCase):
    """llms.txt, llms-full.txt and a Markdown version of every .org page (docs/SITES.md, "For AI agents")."""

    def setUp(self):
        self.org, self.com = built()["org"], built()["com"]
        self.guides = build.Guides()
        self.order = [s for _, group in self.guides.grouped() for s in group]

    def md_of(self, source):
        return f"guides/{self.guides.slugs[source]}.md"

    def test_llms_txt_says_what_it_is_and_how_to_start(self):
        text = self.org["llms.txt"].decode()
        lines = text.split("\n")
        self.assertEqual(lines[0], "# Open Factory Floor")
        self.assertTrue(lines[2].startswith("> Open Factory Floor is a free, open-source software factory for GitHub"))
        top = text.split("\n## ")[0]
        for words in ("GitHub Actions", build.REPO, f"({build.ORG}/guides/readiness.md)", f"({build.ORG}/guides/setup.md)",
                      "changes nothing", "stop and ask", f"{build.ORG}/guides/setup.md", f"{build.ORG}/index.md", f"({build.ORG}/llms-full.txt)"):
            self.assertIn(words, top)
        self.assertEqual(text.count("\n# "), 0, "one H1")
        self.assertNotRegex(text.lower(), r"guarantee|always safe|cannot fail|verif(y|ies) that the reviewer")

    def test_llms_txt_lists_every_guide_once_grouped_as_the_index_with_its_own_description(self):
        text = self.org["llms.txt"].decode()
        listed = re.findall(r"^- \[([^\]]+)\]\(" + re.escape(build.ORG) + r"/guides/([a-z0-9-]+)\.md\): (.*)$", text, flags=re.M)
        self.assertEqual([slug for _, slug, _ in listed], [self.guides.slugs[s] for s in self.order])
        for (title, slug, words), source in zip(listed, self.order):
            self.assertEqual(title, self.guides.title(source))
            self.assertEqual(words, self.guides.describe(source))
            self.assertIn(html.escape(words), self.org["guides/index.html"].decode())         # the same words as the guides index
        headings = re.findall(r"^## (.+)$", text, flags=re.M)
        self.assertEqual(headings, [h for h, _ in self.guides.grouped()] + ["Pages", "Optional"])
        pages = re.findall(r"^- \[[^\]]+\]\(" + re.escape(build.ORG) + r"/([a-z-]+)\.md\)", text, flags=re.M)
        self.assertEqual(pages, ["index", "get-started", "guides", "contribute"])

    def test_a_new_guide_is_listed_by_itself(self):
        with mock.patch.object(build, "GROUPS", [g for g in build.GROUPS if g[0] != "Hosting"]):
            guides = build.Guides()
            text = build.llms_txt(guides, [])
        self.assertIn("\n## More\n", text)
        self.assertIn(f"]({build.ORG}/guides/sites.md): ", text)

    def test_every_link_in_the_llms_files_and_markdown_leads_to_a_published_file(self):
        checked = 0
        for site, files in built().items():
            for name, data in files.items():
                if not (name.endswith(".md") or name.startswith("llms")):
                    continue
                for href in MD_LINK.findall(data.decode()):
                    for other, base in (("org", build.ORG), ("com", build.COM)):
                        if href == base or href.startswith(base + "/"):
                            path = (href[len(base):] or "/").partition("#")[0]
                            self.assertIsNotNone(build.resolve(built()[other], path), f"{site}/{name}: {href}")
                            checked += 1
                    self.assertFalse(href.startswith(("/", "#", ".")) or href.endswith(".md") and "://" not in href, f"{site}/{name}: {href} is not a whole address")
        self.assertGreater(checked, 500)

    def test_a_markdown_link_that_leads_nowhere_stops_the_build(self):
        guides = self.guides
        for bad in (f"[x]({build.ORG}/guides/nowhere.md)", f"[x]({build.ORG}/guides/setup.md#no-such-step)", f"[x]({build.COM}/gone/)",
                    f"<{build.ORG}/nothing.txt>"):
            sites = {"org": {"llms.txt": bad.encode(), "guides/setup.md": b"", "index.html": b""}, "com": {"index.html": b""}}
            with self.assertRaises(build.Broken, msg=bad):
                build.check_markdown(sites, guides)
        build.check_markdown({"org": {"llms.txt": f"[x]({build.ORG}/guides/setup.md#step-1-check-readiness)".encode(), "guides/setup.md": b""}, "com": {}}, guides)

    def test_each_guides_markdown_is_its_own_text_with_only_the_link_addresses_changed(self):
        for source in self.guides.sources:
            published = self.org[self.md_of(source)].decode()
            own = (ROOT / source).read_text(encoding="utf-8")
            self.assertEqual(MD_LINK.sub("](…)", published), MD_LINK.sub("](…)", own), source)
            same, found = markup.relink(own, lambda url: url)
            self.assertEqual(same, own, source)
            self.assertEqual(found, self.guides.asked[source], source)
        setup = self.org["guides/setup.md"].decode()
        self.assertIn(f"]({build.ORG}/guides/readiness.md)", setup)
        self.assertIn(f"]({build.REPO}/blob/main/spec/factory-file.md)", setup)
        self.assertNotIn("](READINESS.md)", setup)

    def test_a_guide_whose_markdown_finds_other_links_than_its_page_stops_the_build(self):
        with mock.patch.object(markup, "relink", lambda text, link: (text, [])):
            with self.assertRaises(build.Broken):
                self.guides.markdown("docs/SETUP.md")

    def test_links_in_code_are_left_as_they_are(self):
        text = "See [one](A.md) and `[not](B.md)`.\n\n```\n[not](C.md)\n```\n\n  ~~~\n  [not](D.md)\n  ~~~\n\nAnd \\[not](E.md) <https://x.example/a>"
        out, found = markup.relink(text, lambda url: "X" + url)
        self.assertEqual(found, ["A.md", "https://x.example/a"])
        self.assertEqual(out, text.replace("(A.md)", "(XA.md)"))

    def test_llms_full_is_every_guide_in_order_under_its_address(self):
        full = self.org["llms-full.txt"].decode()
        at = 0
        for n, source in enumerate(self.order, 1):
            slug = self.guides.slugs[source]
            head = f"Guide {n} of {len(self.order)}: {self.guides.title(source)} ("
            where = full.index(head, at)
            block = full[where:]
            self.assertIn(f"Page: {build.ORG}/guides/{slug}/\nMarkdown: {build.ORG}/guides/{slug}.md\nIn the repository: {source}\n\n", block)
            body = self.org[self.md_of(source)].decode().rstrip("\n")
            self.assertEqual(full.index(body, where), full.index("\n\n", full.index("In the repository:", where)) + 2)
            at = where + len(body)
        self.assertLess(len(self.org["llms-full.txt"]), 1_500_000, "llms-full.txt has grown past 1.5 MB: split it (docs/SITES.md)")

    def test_every_page_names_its_markdown_version_and_it_is_there(self):
        for site, name, text in pages(built()):
            alternates = re.findall(r'<link rel="alternate" type="text/markdown" href="([^"]+)">', text)
            if site == "com" or name == "404.html":
                self.assertEqual(alternates, [], f"{site}/{name}")
                continue
            path = "/" + name[: -len("index.html")]
            self.assertEqual(alternates, [build.ORG + build.md_address(path)], name)
            self.assertIn(alternates[0][len(build.ORG) + 1:], self.org, name)
        mds = sorted(n for n in self.org if n.endswith(".md"))
        self.assertEqual(len(mds), len(self.guides.sources) + 4)
        self.assertFalse(any(n.endswith(".md") for n in self.com))

    def test_the_markdown_scheme(self):
        self.assertEqual(build.md_address("/"), "/index.md")
        self.assertEqual(build.md_address("/guides/"), "/guides.md")
        self.assertEqual(build.md_address("/guides/setup/"), "/guides/setup.md")
        with self.assertRaises(build.Broken):
            build.md_address("/404.html")

    def test_each_hand_written_pages_markdown_says_what_the_page_says(self):
        for name, md in (("index.html", "index.md"), ("get-started/index.html", "get-started.md"), ("guides/index.html", "guides.md"),
                         ("contribute/index.html", "contribute.md")):
            page, text = self.org[name].decode(), self.org[md].decode()
            main = page[page.index('<main id="main"'):page.index("</main>")]
            h1 = markup.Text(re.search(r"<h1[^>]*>.*?</h1>", main, flags=re.S).group(0), lambda u: u).markdown.strip()
            self.assertEqual(re.findall(r"^# .*$", re.sub(r"```.*?```", "", text, flags=re.S), flags=re.M), [h1], md)
            for heading in re.findall(r"<h2[^>]*>(.*?)</h2>", main, flags=re.S):
                self.assertIn("## " + re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html.unescape(heading))).strip(), text, md)
            for attrs, para in re.findall(r"<p((?: [^>]*)?)>(.*?)</p>", main, flags=re.S):
                if 'aria-hidden="true"' in attrs:                      # for the eye only, as the Markdown version says
                    continue
                words = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html.unescape(para))).strip()
                plain = re.sub(r"\s+", " ", markup.plain(text))
                if words:
                    self.assertIn(words.split(". ")[0][:60], plain, f"{md}: {words[:60]}")
            self.assertNotIn("<", re.sub(r"```.*?```|`[^`]*`|<https?://[^>]+>", "", text, flags=re.S), md)
        self.assertRegex(self.org["guides.md"].decode(), r"\n- \[\*\*Setup guide: stage 1\*\* [^\n]+\]\(" + re.escape(build.ORG) + r"/guides/setup\.md\)\n")

    def test_a_page_with_something_its_markdown_cannot_say_stops_the_build(self):
        for body in ("<table><tr><td>x</td></tr></table>", "<p>open", "<div><p>x</div></p>"):
            with self.assertRaises(build.Broken, msg=body):
                build.page_markdown("org-x.html", "/x/", body, set())
        self.assertEqual(markup.Text('<p>a <span aria-hidden="true">eye only</span><strong>b</strong></p><video></video>', str).markdown, "a **b**\n")

    def test_the_footer_points_agents_at_llms_txt_on_the_org_only(self):
        for site, name, text in pages(built()):
            footer = text[text.index('<footer class="bottom">'):]
            if site == "org":
                self.assertIn('<a href="/llms.txt">For AI agents: llms.txt</a>', footer, name)
            else:
                self.assertNotIn("llms", footer, name)

    def test_the_com_has_a_short_llms_txt_pointing_at_the_org(self):
        text = self.com["llms.txt"].decode()
        self.assertTrue(text.startswith("# Open Factory Floor: hosted floors\n\n> "))
        self.assertIn(f"]({build.ORG}/llms.txt)", text)
        self.assertLess(len(text), 2000)
        self.assertNotRegex(text, r"[£$€]|\d+\s*(a|per) (month|year)|pric", "no prices on the .com")
        self.assertNotIn("llms-full.txt", self.com)

    def test_the_sitemap_lists_pages_only(self):
        for files in built().values():
            sitemap = files["sitemap.xml"].decode()
            self.assertNotIn(".md<", sitemap)
            self.assertNotIn("llms", sitemap)

    def test_the_readme_points_agents_at_llms_txt(self):
        top = (ROOT / "README.md").read_text().split("\n## ")[0]
        self.assertIn(f"{build.ORG}/llms.txt", top)


class Documents(unittest.TestCase):
    """The guide to running documents down the line (docs/DOCUMENTS.md), and the .org home's section that points to it."""

    def setUp(self):
        self.org, self.com = built()["org"], built()["com"]

    def test_the_guide_is_a_page_listed_under_start_here_with_a_markdown_version(self):
        self.assertIn("guides/documents/index.html", self.org)
        self.assertIn("guides/documents.md", self.org)
        self.assertEqual(self.org["guides/documents.md"].decode().split("\n")[0], "# Documents: policies, articles and other work that is not code")
        self.assertIn("documents", dict(build.GROUPS)["Start here"])
        llms = self.org["llms.txt"].decode()
        start = llms.split("\n## Start here\n")[1].split("\n## ")[0]
        self.assertIn(f"]({build.ORG}/guides/documents.md): ", start)
        full = self.org["llms-full.txt"].decode()
        self.assertIn(f"Markdown: {build.ORG}/guides/documents.md\nIn the repository: docs/DOCUMENTS.md\n", full)

    def test_the_guide_says_the_setting_that_matters_most_and_what_was_not_tried(self):
        text = (ROOT / "docs" / "DOCUMENTS.md").read_text()
        self.assertIn("never_skip", text)
        self.assertIn('skip_when_only: ["**/*.md"]', text)
        for words in ("The automatic reviewer was not tried", "Undoing a bad document release was not tried", "not been tried",
                      "It does not check your documents"):
            self.assertIn(words, text)
        self.assertIn("(DOCUMENTS.md)", (ROOT / "docs" / "SETUP.md").read_text(), "the setup guide warns where it introduces the skip list")
        self.assertNotIn("made the same way", text)
        self.assertIn("only a partial case", text)

    def test_this_repository_reviews_its_own_guides_as_the_guide_says(self):
        """The guide says a change only to a guide's text is reviewed here; that is true only while this repository's
        own factory.yml keeps Markdown out of the skip list."""
        from factory import config, risk
        text = (ROOT / "docs" / "DOCUMENTS.md").read_text()
        self.assertIn("this repository's own `skip_when_only` names no Markdown", text)
        cfg = config.parse((ROOT / "factory.yml").read_text())
        for path in ("docs/SETUP.md", "docs/DOCUMENTS.md", "README.md", "spec/factory-file.md", "starter/AGENTS.md", "examples/README.md", "examples/factory.yml"):
            self.assertNotEqual(risk.classify([{"filename": path}], cfg)["review"], risk.NONE, f"a change to {path} is reviewed")
        self.assertEqual(risk.classify([{"filename": "LICENSE"}], cfg)["review"], risk.NONE, "what the list still names is still skipped")

    def test_the_starter_reviews_every_change_and_shows_how_to_skip_markdown(self):
        from factory import config, risk
        text = (ROOT / "starter" / "factory.yml").read_text()
        level = lambda rules, path: risk.classify([{"filename": path}], config.parse(rules))["review"]
        for path in ("README.md", "AGENTS.md", ".claude/commands/ship.md", "docs/guide.md"):
            self.assertEqual(level(text, path), risk.CODE, path)
        lines = ('    # skip_when_only: ["**/*.md"]\n', '    # never_skip: ["**/AGENTS.md", "**/CLAUDE.md"]\n')
        skipping = text
        for line in lines:                               # uncommented, as its comment says: they work as they are
            self.assertEqual(text.count(line), 1)
            skipping = skipping.replace(line, line.replace("# ", "", 1))
        self.assertEqual([level(skipping, path) for path in ("README.md", "AGENTS.md", "app/CLAUDE.md", "app.py")], [risk.NONE, risk.CODE, risk.CODE, risk.CODE])
        setup = (ROOT / "docs" / "SETUP.md").read_text()
        self.assertIn("The starter names none, so every change is reviewed, Markdown too.", setup)
        self.assertNotIn("skips review for a change", (ROOT / "docs" / "DOCUMENTS.md").read_text())

    def test_the_skip_list_the_guide_quotes_is_the_starters(self):
        """The line the guide quotes, as an older starter's live line, is the one this starter keeps commented out."""
        quoted = re.findall(r"^ *skip_when_only: .*$", (ROOT / "docs" / "DOCUMENTS.md").read_text(), flags=re.M)
        starter = re.findall(r"^ *# (skip_when_only: .*)$", (ROOT / "starter" / "factory.yml").read_text(), flags=re.M)
        self.assertEqual(len(starter), 1)
        self.assertTrue(quoted)
        for line in quoted:
            self.assertEqual(line.strip(), starter[0].strip(), "the guide quotes the starter's line as it is")
        self.assertIn(f"(`{starter[0].strip()}`)", (ROOT / "docs" / "DOCUMENTS.md").read_text())

    def test_the_org_home_has_a_section_on_documents_that_links_to_the_guide(self):
        home = self.org["index.html"].decode()
        section = re.search(r'<section class="ruled-section" id="documents".*?</section>', home, flags=re.S).group(0)
        self.assertIn('href="/guides/documents/"', section)
        self.assertIn("keep Markdown reviewed, as the starter rules do", section)
        self.assertEqual(len(re.findall(r'<li class="entry">', section)), 2, "the two kinds run down a full line: policies and articles")
        self.assertIn('class="entries cols pair"', section)
        self.assertIn("Not yet tried", section)
        for gone in ("made this way", "Your website and guides"):
            self.assertNotIn(gone, home, "this project's own sites are a partial case, said in the guide, not shown as proof")
        hero = re.search(r'<section class="hero home".*?</section>', home, flags=re.S).group(0)
        self.assertNotIn("documents", hero.lower(), "the opening stays as it is")
        self.assertLess(home.index('id="how"'), home.index('id="documents"'))
        self.assertLess(home.index('id="documents"'), home.index('id="floor"'))
        self.assertIn(f"]({build.ORG}/guides/documents.md)", self.org["index.md"].decode())
        self.assertNotIn("documents", self.com["index.html"].decode().lower(), "the .com is unchanged")


class Pictures(unittest.TestCase):
    """The pictures of the floor: real screenshots of the app's Transit floor, of a made-up factory (site/pictures.py)."""

    def png(self, width, height, *kinds):
        chunk = lambda kind, body=b"": len(body).to_bytes(4, "big") + kind + body + bytes(4)      # noqa: E731
        return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", width.to_bytes(4, "big") + height.to_bytes(4, "big") + b"\x08\x06\x00\x00\x00")
                + b"".join(chunk(k, b"x") for k in kinds) + chunk(b"IDAT", b"x") + chunk(b"IEND"))

    def test_each_home_shows_one_at_half_its_size_saying_what_it_shows_and_links_it_full_size(self):
        for site, name in (("org", "transit-light"), ("com", "transit-dark")):
            home = built()[site]["index.html"].decode()
            found = re.findall(r'<img class="picture(?: still)?" src="/(pictures/[a-z-]+\.[0-9a-f]{10}\.png)" alt="([^"]+)" width="(\d+)" height="(\d+)"', home)
            self.assertEqual(len(found), 1, site)
            file, alt, width, height = found[0]
            self.assertTrue(file.startswith(f"pictures/{name}."), site)
            data = built()[site][file]
            self.assertEqual(data, (ROOT / "site" / "src" / "pictures" / f"{name}.png").read_bytes())
            self.assertEqual(build.png_chunks(data)[0], "IHDR")
            self.assertEqual((int(width) * 2, int(height) * 2), build.picture_size("x.png", data), "drawn at twice the size it is shown")
            self.assertEqual(html.unescape(alt), build.PICTURES[name])
            self.assertIn(f'<a href="/{file}">See it full size</a>', home)
            caption = re.search(r"<figcaption>(.*?)</figcaption>", home[home.index(file):], flags=re.S).group(1)
            self.assertIn("made-up" if site == "org" else "made up", caption)
            self.assertEqual([n for n in built()[site] if n.startswith("pictures/")], [file], "a site carries only the picture it shows")

    def test_the_pictures_are_plain_small_and_each_is_named(self):
        folder = ROOT / "site" / "src" / "pictures"
        self.assertEqual(sorted(p.stem for p in folder.iterdir()), sorted(build.PICTURES))
        for file in folder.iterdir():
            data = file.read_bytes()
            self.assertEqual(file.suffix, ".png")
            self.assertLess(len(data), 320_000, f"{file.name}: keep each picture small")
            self.assertLessEqual(set(build.png_chunks(data)), build.PNG_PLAIN, file.name)
            self.assertIsNone(EMAIL.search(data.decode("latin-1")), file.name)

    def test_a_picture_that_is_not_plain_or_not_known_stops_the_build(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(build, "SRC", pathlib.Path(folder)):
            pictures = pathlib.Path(folder) / "pictures"
            pictures.mkdir()
            for name in build.PICTURES:
                (pictures / f"{name}.png").write_bytes(self.png(2832, 1438))
            self.assertEqual({k: v[2:] for k, v in build.picture_files().items()}, {k: (1416, 719) for k in build.PICTURES})
            for bad, words in ((self.png(2832, 1438, b"tEXt"), "carries tEXt"), (self.png(2832, 1437), "each must be even"),
                               (b"GIF89a" + bytes(30), "is not a PNG"), (self.png(2832, 1438, b"eXIf", b"iTXt"), "carries eXIf, iTXt")):
                (pictures / "transit-light.png").write_bytes(bad)
                with self.assertRaises(build.Broken) as said:
                    build.picture_files()
                self.assertIn(words, str(said.exception))
            (pictures / "transit-light.png").write_bytes(self.png(2832, 1438))
            (pictures / "elsewhere.png").write_bytes(self.png(2, 2))
            with self.assertRaises(build.Broken):                 # one the builder does not know
                build.picture_files()
            (pictures / "elsewhere.png").unlink()
            (pictures / "transit-dark.png").unlink()
            with self.assertRaises(build.Broken):                 # one missing
                build.picture_files()
        guides = build.Guides()
        filler = build.Filler(guides, art={}, pictures={"transit-light": ("pictures/transit-light.0123456789.png", b"", 10, 5)}, clips={})
        self.assertIn('src="/pictures/transit-light.0123456789.png"', filler("x.html", "{{picture:transit-light}}"))
        self.assertEqual(filler("x.html", "{{full:transit-light}}"), "/pictures/transit-light.0123456789.png")
        for place in ("{{picture:nowhere}}", "{{full:nowhere}}"):
            with self.assertRaises(build.Broken):
                filler("x.html", place)

    def test_the_made_up_factory_names_nobody(self):
        spec = importlib.util.spec_from_file_location("site_pictures", ROOT / "site" / "pictures.py")
        pictures = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pictures)
        answers = pictures.floor()
        self.assertEqual(answers["projects"], {"projects": [{"id": "your-org/web-app"}]})
        shape = answers["projects/your-org/web-app/describe"]
        self.assertEqual([line["id"] for line in shape["lines"]], ["api", "website", "docs"])
        said = json.dumps(answers)
        self.assertIsNone(EMAIL.search(said))
        logins = set(re.findall(r'"(?:login|author|by)": "@?([^"]+)"', said))
        self.assertEqual(logins - {"the automatic reviewer"}, {"your-name"})
        self.assertEqual(set(re.findall(r"github\.com/([^/]+/[^/]+)/", said)), {"your-org/web-app"})
        state = answers["projects/your-org/web-app/state"]
        self.assertEqual({c["stands"] for c in state["open"]}, {"quiet", "waiting", "person", "sent_back", "ready"})
        self.assertEqual([l["now"]["what"] for l in state["lines"] if l["now"]], ["held"])
        self.assertIn(b"color-scheme:dark", pictures.frame("dark"))


def box(kind: bytes, body: bytes = b"") -> bytes:
    return (8 + len(body)).to_bytes(4, "big") + kind + body


def mp4(width=2832, height=1438, handler=b"vide", made=0, faststart=True, extra=b"", codec=b"avc1", tracks=1, pictures=bytes(64)):
    """A small MP4 of the shape ffmpeg makes: an index (moov) of one track, and pictures (mdat)."""
    timed = lambda: b"\0" * 4 + made.to_bytes(4, "big") + made.to_bytes(4, "big") + bytes(80)          # noqa: E731
    entry_body = bytes(8) + bytes(16) + width.to_bytes(2, "big") + height.to_bytes(2, "big") + bytes(50) + box(b"avcC", b"\x01\x64\x00\x33\xff")
    stsd = box(b"stsd", bytes(4) + (1).to_bytes(4, "big") + box(codec, entry_body))
    trak = box(b"trak", box(b"tkhd", timed()) + box(b"mdia", box(b"mdhd", timed()) + box(b"hdlr", bytes(8) + handler + bytes(12) + b"\0")
                                                         + box(b"minf", box(b"stbl", stsd))))
    moov = box(b"moov", box(b"mvhd", timed()) + trak * tracks + extra)
    ftyp, mdat = box(b"ftyp", b"isom" + bytes(4) + b"isomavc1"), box(b"mdat", pictures)
    return ftyp + (moov + mdat if faststart else mdat + moov)


def el(ident: int, body: bytes = b"") -> bytes:
    size = len(body)
    sized = bytes([0x80 | size]) if size < 127 else (0x4000 | size).to_bytes(2, "big") if size < 16383 else b"\x01" + size.to_bytes(7, "big")
    return ident.to_bytes((ident.bit_length() + 7) // 8, "big") + sized + body


def webm(kind=1, doctype=b"webm", info=b"", tags=(b"DURATION",), width=2832, height=1438, codec=b"V_AV1"):
    """A small WebM of the shape ffmpeg makes: a header, then a segment of Info, Tracks and Tags (and no pictures)."""
    track = el(0xAE, el(0x83, bytes([kind])) + el(0x86, codec) + el(0x63A2, b"\x81\x0c\x0c\x00")
               + el(0xE0, el(0xB0, width.to_bytes(2, "big")) + el(0xBA, height.to_bytes(2, "big"))))
    tagged = el(0x1254C367, b"".join(el(0x7373, el(0x67C8, el(0x45A3, t) + el(0x4487, b"x"))) for t in tags))
    return el(0x1A45DFA3, el(0x4282, doctype)) + el(0x18538067, el(0x1549A966, el(0x4D80, b"Lavf") + el(0x5741, b"Lavf") + info)
                                                    + el(0x1654AE6B, track) + tagged + el(0x1F43B675, bytes(32)))


class Clips(unittest.TestCase):
    """The clip of the floor on the .org: a recording of the app replaying the made-up factory (site/clip.py), shown
    in place of its still to whoever has not asked for less motion, without a script."""

    def test_the_org_home_plays_the_clip_over_its_still_and_the_com_does_not(self):
        org, home = built()["org"], built()["org"]["index.html"].decode()
        (video,) = re.findall(r"<video[^>]*>.*?</video>", home, flags=re.S)
        tag = re.match(r"<video[^>]*>", video).group(0)
        for word in (" autoplay", " muted", " loop", " playsinline", ' preload="none"', ' class="picture clip"'):
            self.assertIn(word, tag)
        self.assertNotIn("controls", tag)
        poster = re.search(r'poster="/([^"]+)"', tag).group(1)
        self.assertRegex(poster, r"^pictures/transit-light\.[0-9a-f]{10}\.png$")
        self.assertEqual(org[poster], (ROOT / "site" / "src" / "pictures" / "transit-light.png").read_bytes())
        self.assertEqual(html.unescape(re.search(r'aria-label="([^"]+)"', tag).group(1)), build.CLIPS["transit-light"])
        still = re.search(r'<img class="picture still" src="/([^"]+)" alt="[^"]+" width="(\d+)" height="(\d+)"', home[home.index("</video>"):])
        self.assertEqual(still.group(1), poster, "the still is the poster")
        self.assertEqual(re.search(r'width="(\d+)" height="(\d+)"', tag).groups(), still.groups()[1:], "the same size: the page does not jump")
        sources = re.findall(r'<source src="/([^"]+)" type="([^"]+)" media="([^"]+)">', video)
        self.assertEqual([pathlib.PurePosixPath(f).suffix for f, _, _ in sources], [".webm", ".mp4"], "the smaller first, the one every browser plays last")
        for file, kind, media in sources:
            self.assertRegex(file, r"^clips/transit-light\.[0-9a-f]{10}\.(webm|mp4)$")
            self.assertEqual(org[file], (ROOT / "site" / "src" / "clips" / ("transit-light" + pathlib.PurePosixPath(file).suffix)).read_bytes())
            self.assertRegex(html.unescape(kind), r'^video/(webm|mp4); codecs="(av01\.0\.\d\dM\.08|avc1\.[0-9a-f]{6})"$')
            self.assertEqual(media, "(prefers-reduced-motion: no-preference)", "fetched only where it is shown")
        self.assertEqual(sorted(n for n in org if n.startswith("clips/")), sorted(f for f, _, _ in sources), "the .org carries only the clip it shows")
        self.assertIn(f'<a href="/{poster}">See it full size</a>', home)
        caption = re.search(r"<figcaption>(.*?)</figcaption>", home[home.index("</video>"):], flags=re.S).group(1)
        self.assertIn('<span class="for-clip">A recording of the factory app', caption)
        self.assertIn("made-up", re.search(r'<span class="for-clip">(.*?)</span>', caption).group(1))
        self.assertIn("made-up", re.search(r'<span class="for-still">(.*?)</span>', caption).group(1))
        com = built()["com"]
        self.assertNotIn("<video", com["index.html"].decode())
        self.assertEqual([n for n in com if n.startswith("clips/")], [])

    def test_the_org_opens_with_what_it_is_and_the_floor_running(self):
        home = built()["org"]["index.html"].decode()
        hero = re.search(r'<section class="hero home".*?</section>', home, flags=re.S).group(0)
        title = re.search(r'<h1 id="hero-title" class="display">(.*?)</h1>', hero).group(1)
        self.assertIn("software factory", title, "the opening names the thing")
        self.assertIn("GitHub", title)
        self.assertIn("software factory", re.search(r'<meta name="description" content="([^"]+)"', home).group(1))
        self.assertEqual(home.count("<video"), 1, "the floor is shown running once, at the top")
        self.assertIn("<video", hero)
        self.assertIn('class="picture still"', hero)
        self.assertLess(hero.index("</h1>"), hero.index("<video"))
        reasons = re.findall(r"<li>([^<]+)</li>", re.search(r'<ul class="reasons"[^>]*>(.*?)</ul>', hero, flags=re.S).group(1))
        self.assertTrue(3 <= len(reasons) <= 5, "a few reasons, short enough to scan")
        for reason in reasons:
            self.assertLessEqual(len(reason), 60, reason)
        self.assertEqual(len(re.findall(r'class="button[ "]', hero)), 2)
        # The drawn example line is gone, and nothing in the opening says anything by colour alone.
        self.assertNotRegex(home, r'class="(line|line-grid|belt|bay|st-box)"')
        self.assertNotRegex(hero, r'class="(mk|lamp|bar)\b')
        css = (ROOT / "site" / "src" / "style.css").read_text()
        for gone in (".line-grid", ".belt", ".bay", ".st-box", ".loop ", ".caption", "--back-line"):
            self.assertNotIn(gone, css)
        floor = re.search(r'<section[^>]*id="floor".*?</section>', home, flags=re.S).group(0)
        self.assertNotRegex(floor, r"<(video|img)\b", "the floor's section explains it; the opening shows it")
        self.assertIn("factory.app", floor)

    def test_whoever_asks_for_less_motion_gets_the_still_and_nothing_plays(self):
        css = (ROOT / "site" / "src" / "style.css").read_text()
        self.assertIn(".picture.clip, .for-clip { display: none; }", css)                 # by default: the still
        block = re.search(r"@media \(prefers-reduced-motion: no-preference\) \{(.*?)\n\}", css, flags=re.S).group(1)
        self.assertIn(".picture.clip { display: block; }", block)
        self.assertIn(".picture.clip + .picture, .for-still { display: none; }", block)
        self.assertLess(css.index(".picture {"), css.index(".picture.clip, .for-clip"))
        home = built()["org"]["index.html"].decode()
        self.assertNotRegex(home, r"<script(?![^>]*\ssrc=)", "no script decides it")

    def test_hosting_lets_exactly_the_sites_with_clips_load_media(self):
        spec = importlib.util.spec_from_file_location("aws_site_for_clips", ROOT / "hosting" / "aws_site.py")
        aws_site = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(aws_site)
        with_clips = {site for site, files in built().items() if any(n.startswith("clips/") for n in files)}
        self.assertEqual(with_clips, aws_site.PLAYS_CLIPS)
        for kind, served in build.CLIP_KINDS.items():
            self.assertEqual(aws_site.TYPES[kind], served)
        for site, files in built().items():
            for name in files:
                if name.startswith("clips/"):
                    self.assertRegex(name, aws_site.FINGERPRINTED, "a clip is cached for a year, so its name carries its fingerprint")

    def test_the_clips_are_plain_small_and_each_is_named(self):
        folder = ROOT / "site" / "src" / "clips"
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["transit-light.mp4", "transit-light.webm"])
        for file in folder.iterdir():
            data = file.read_bytes()
            self.assertLess(len(data), build.CLIP_MOST, file.name)
            facts = (build.mp4_facts if file.suffix == ".mp4" else build.webm_facts)(data)
            self.assertEqual(facts["why"], [], file.name)
            self.assertEqual((facts["width"], facts["height"]), (2832, 1438), "twice the size it is shown, as the still")
            self.assertEqual(facts["tracks"], ["vide"], "pictures only: no sound")
            self.assertIsNone(EMAIL.search(data.decode("latin-1")), file.name)
            for word in (b"/Users/", b"/home/", b"x264 - core", b"Lavc", b"libx264", b"svt", b"ENCODER"):
                self.assertNotIn(word, data, f"{file.name}: {word!r}")
        self.assertEqual(build.mp4_facts((folder / "transit-light.mp4").read_bytes())["codecs"][:7], "avc1.64", "H.264 High")

    def test_a_clip_that_is_not_plain_or_not_known_stops_the_build(self):
        poster = {"transit-light": ("pictures/transit-light.0123456789.png", b"", 1416, 719)}
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(build, "SRC", pathlib.Path(folder)):
            clips = pathlib.Path(folder) / "clips"
            clips.mkdir()
            (clips / "transit-light.mp4").write_bytes(mp4())
            (clips / "transit-light.webm").write_bytes(webm())
            found = build.clip_files(poster)
            self.assertEqual([(f.split(".")[-1], kind) for f, _, kind in found["transit-light"]],
                             [("webm", 'video/webm; codecs="av01.0.12M.08"'), ("mp4", 'video/mp4; codecs="avc1.640033"')])
            for name, bad, words in (
                    ("transit-light.mp4", b"GIF89a" + bytes(40), "is not an MP4"),
                    ("transit-light.mp4", box(b"free") + mp4()[24:], "is not an MP4"),
                    ("transit-light.mp4", mp4(handler=b"soun"), "a track that is not pictures ('soun')"),
                    ("transit-light.mp4", mp4(tracks=2), "2 tracks"),
                    ("transit-light.mp4", mp4(extra=box(b"udta", box(b"\xa9too", b"Lavf"))), "a 'udta' box"),
                    ("transit-light.mp4", mp4(extra=box(b"meta", bytes(4))), "a 'meta' box"),
                    ("transit-light.mp4", mp4(made=3_850_000_000), "a date in its 'mvhd' box"),
                    ("transit-light.mp4", mp4(faststart=False), "its index after its pictures"),
                    ("transit-light.mp4", mp4(codec=b"hvc1"), "not H.264"),
                    ("transit-light.mp4", mp4(pictures=b"\0\0\0\x01\x06\x05x264 - core 164 - H.264/MPEG-4 AVC codec"), "x264's own message"),
                    ("transit-light.mp4", mp4(width=2832, height=1500), "the page would jump"),
                    ("transit-light.mp4", mp4()[:-10], "is not an MP4"),
                    ("transit-light.webm", mp4(), "is not a WebM"),
                    ("transit-light.webm", webm(doctype=b"matroska"), "not a WebM"),
                    ("transit-light.webm", webm(kind=2), "a track that is not pictures (type 2)"),
                    ("transit-light.webm", webm(info=el(0x4461, bytes(8))), "a date in its Info"),
                    ("transit-light.webm", webm(info=el(0x7BA9, b"a title")), "a title"),
                    ("transit-light.webm", webm(tags=(b"DURATION", b"ENCODER")), "tags (ENCODER)"),
                    ("transit-light.webm", webm(codec=b"V_MPEG4/ISO/AVC"), "not AV1 or VP9"),
                    ("transit-light.webm", webm(height=1500), "the page would jump")):
                good = (clips / name).read_bytes()
                (clips / name).write_bytes(bad)
                with self.assertRaises(build.Broken, msg=words) as said:
                    build.clip_files(poster)
                self.assertIn(words, str(said.exception))
                (clips / name).write_bytes(good)
            with mock.patch.object(build, "CLIP_MOST", 100):
                with self.assertRaises(build.Broken) as said:
                    build.clip_files(poster)
                self.assertIn("a clip may be at most 100", str(said.exception))
            (clips / "elsewhere.mp4").write_bytes(mp4())
            with self.assertRaises(build.Broken):                 # one the builder does not know
                build.clip_files(poster)
            (clips / "elsewhere.mp4").unlink()
            (clips / "transit-light.mov").write_bytes(mp4())
            with self.assertRaises(build.Broken):                 # a kind the builder does not know
                build.clip_files(poster)
            (clips / "transit-light.mov").unlink()
            with self.assertRaises(build.Broken) as said:         # no poster of its name
                build.clip_files({})
            self.assertIn("poster", str(said.exception))
            (clips / "transit-light.mp4").unlink()
            with self.assertRaises(build.Broken) as said:         # a WebM alone: every clip has an MP4
                build.clip_files(poster)
            self.assertIn("has no transit-light.mp4", str(said.exception))
        filler = build.Filler(build.Guides(), art={}, pictures=poster, clips={})
        with self.assertRaises(build.Broken):
            filler("x.html", "{{clip:transit-light}}")
        with self.assertRaises(build.Broken):
            filler("x.html", "{{clip:nowhere}}")

    def test_the_clips_history_names_nobody_and_tells_the_story(self):
        clip = load_clip()
        answers = clip.answers()
        said = json.dumps(answers) + clip.CLOCK + clip.STEADY
        self.assertIsNone(EMAIL.search(said))
        self.assertEqual(set(re.findall(r'"(?:login|author|by)": "@?([^"]+)"', said)) - {"the automatic reviewer"}, {"your-name"})
        self.assertEqual(set(re.findall(r"github\.com/([^/]+/[^/]+)/", said)), {"your-org/web-app"})
        self.assertNotRegex(said, r"/Users/|/home/|https?://(?!github\.com/your-org/web-app/)")
        steps = answers["projects/your-org/web-app/history"]["steps"]
        self.assertEqual(steps, sorted(steps, key=lambda s: s["when"]))
        replayed = [s for s in steps if s["when"] >= clip.at(clip.FROM)]
        kinds = [(s.get("line"), s["step"]) for s in replayed]
        held = next(i for i, k in enumerate(kinds) if k == ("website", "held"))
        self.assertIn(("website", "released"), kinds[held:], "a change held at a gate for a person, then let through")
        self.assertIn((None, "sent_back"), kinds)
        self.assertIn((None, "new_version"), kinds[kinds.index((None, "sent_back")):], "and round the rework loop")
        self.assertIn(("docs", "released"), kinds)
        state = answers["projects/your-org/web-app/state"]
        self.assertEqual(state, load_pictures().floor()["projects/your-org/web-app/state"], "the floor as it is now is the still's")
        titles = answers["projects/your-org/web-app/history"]["changes"]
        for s in replayed:
            for n in [s.get("change")] + s.get("carries", []):
                if n is not None:
                    self.assertNotEqual(titles[str(n)]["title"], f"Change {n}", f"#{n} has a title of its own on the bar")

    def test_the_clip_needs_ffmpeg_and_says_so_and_the_stills_do_not(self):
        clip = load_clip()
        with mock.patch.object(clip, "FFMPEGS", ("/nowhere/ffmpeg",)), mock.patch.object(clip.shutil, "which", return_value=None):
            with self.assertRaises(SystemExit) as said:
                clip.find_ffmpeg(None)
        self.assertIn("needs ffmpeg", str(said.exception))
        self.assertIn("site/pictures.py", str(said.exception))
        self.assertNotIn("ffmpeg", (ROOT / "site" / "pictures.py").read_text())
        self.assertEqual(clip.FLOW * clip.FPS % 1000, 0, "a whole number of frames to each round of the moving dots")
        self.assertIn("-an", clip.PLAIN)
        self.assertIn("+faststart", clip.MAKE[".mp4"])
        self.assertIn("filter_units=remove_types=6", clip.MAKE[".mp4"])


def load_pictures():
    spec = importlib.util.spec_from_file_location("site_pictures", ROOT / "site" / "pictures.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_clip():
    sys.path.insert(0, str(ROOT / "site"))
    spec = importlib.util.spec_from_file_location("site_clip", ROOT / "site" / "clip.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

class Form(unittest.TestCase):
    def test_the_form_posts_to_its_own_site(self):
        com = built()["com"]["index.html"].decode()
        self.assertIn('<button type="submit" disabled>', com)
        self.assertRegex(com, r'<script src="/form\.[0-9a-f]{10}\.js" defer></script>')
        self.assertIn('name="website"', com)                    # the trap a person never sees
        self.assertNotIn("action=", com)                        # nothing typed can end up in an address
        self.assertNotIn("data-endpoint", com)
        self.assertNotIn("lambda-url", com)
        js = next(v.decode() for k, v in built()["com"].items() if k.startswith("form.") and k.endswith(".js"))
        self.assertIn('fetch("/api/contact"', js)
        self.assertNotRegex(js, r"https?://")
        self.assertIn("could not be sent", js)
        self.assertIn("elapsed: Date.now() - opened", js)

    def test_only_the_com_has_a_script(self):
        for name, text in ((n, d.decode()) for n, d in built()["org"].items() if n.endswith(".html")):
            self.assertNotIn("<script", text, name)

    def test_the_script_puts_nothing_in_the_address_or_the_browser(self):
        js = (ROOT / "site" / "src" / "form.js").read_text()
        for never in ("localStorage", "sessionStorage", "document.cookie", "location.search", "history.", "innerHTML"):
            self.assertNotIn(never, js)
        self.assertIn('credentials: "omit"', js)

    def test_the_form_limits_are_the_backends(self):
        com = built()["com"]["index.html"].decode()
        spec = importlib.util.spec_from_file_location("contact_handler_limits", ROOT / "hosting" / "contact" / "handler.py")
        handler = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(handler)
        for name, most in handler.MOST.items():
            self.assertRegex(com, rf'name="{name}"[^>]*maxlength="{most}"')

    def test_the_command_says_why_it_stopped(self):
        import contextlib
        import io
        err = io.StringIO()
        def broken(out):
            raise build.Broken("docs/X.md: the link to 'NOWHERE.md' leads to NOWHERE.md, which is not in the repository.")
        with mock.patch.object(build, "build", broken), contextlib.redirect_stderr(err), tempfile.TemporaryDirectory() as out:
            self.assertEqual(build.main(["--out", out]), 2)
        self.assertIn("The sites were not built. docs/X.md", err.getvalue())


class Privacy(unittest.TestCase):
    """The privacy page says what the sites keep: never less than hosting/aws_site.py's `logs` keeps."""

    def tool(self):
        spec = importlib.util.spec_from_file_location("aws_site_for_privacy", ROOT / "hosting" / "aws_site.py")
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        return tool

    def page(self):
        return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", built()["com"]["privacy/index.html"].decode())))

    def sites_part(self):
        """The part of the page about both sites (the hosted service's own days, such as its log's 30, are said apart)."""
        page = self.page()
        return page[page.index("Both sites"):page.index("Why we use it")]

    def test_the_days_the_page_says_are_the_days_the_tool_keeps(self):
        days = self.tool().LOG_DAYS
        self.assertEqual({int(n) for n in re.findall(r"(\d+) days", self.sites_part())}, {days}, "change the page and LOG_DAYS together")
        # S3 removes a log once it is due (from the midnight after the day), and can lag: the page promises no exact day.
        self.assertIn(f"kept for about {days} days: after {days} days it is due to be deleted, which the storage service does by itself, usually within a day or so", self.sites_part())
        description = (ROOT / "site" / "src" / "com-privacy.html").read_text().split("---", 1)[0]
        self.assertIn(f"for about {days} days", description)
        llms = built()["com"]["llms.txt"].decode()
        self.assertIn(f"for about {days} days", llms)
        self.assertNotRegex(self.page() + description + llms, r"(?<!about )\b\d+ days and then|for \d+ days")

    def test_the_page_says_what_is_logged_and_never_that_nothing_is(self):
        page = self.page()
        for words in ("your IP address", "the page asked for", "the page that linked there", "the description your browser or program gives of itself",
                      "Never cookies", "No cookies", "not given to anybody or sold", "never joined with messages sent through the form"):
            self.assertIn(words, page)
        for never in ("keep no record", "not switched on", "No analytics,", "neither site collects"):
            self.assertNotIn(never, page)
        tool = self.tool()
        self.assertNotIn("cs(Cookie)", tool.LOG_FIELDS)

    # Every field `logs` keeps, and the words on the page that say it is kept. A field added to LOG_FIELDS fails here
    # until the page says it (and it is added below).
    SAYS = {
        "date": "the time", "time": "the time",
        "cs-uri-stem": "the page asked for", "cs-uri-query": 'anything after a "?" in its address',
        "cs(Host)": "the site name it was asked of", "x-host-header": "the site name it was asked of",
        "cs-method": "how it was asked (the method and protocol)", "cs-protocol": "how it was asked (the method and protocol)",
        "cs-protocol-version": "how it was asked (the method and protocol)",
        "c-ip": "your IP address", "c-port": "the port your connection came from",
        "x-forwarded-for": "an address passed on by a proxy, if you come through one",
        "x-edge-location": "which of the delivery service's locations served the request (which says roughly what part of the world you are in)",
        "ssl-protocol": "the kind of secure connection used", "ssl-cipher": "the kind of secure connection used",
        "cs(User-Agent)": "the description your browser or program gives of itself",
        "cs(Referer)": "the page that linked there",
        "sc-status": "the result", "x-edge-result-type": "the result", "x-edge-response-result-type": "the result", "x-edge-detailed-result-type": "the result",
        "sc-bytes": "such as its size", "cs-bytes": "such as its size", "sc-content-len": "such as its size",
        "sc-range-start": "such as its size", "sc-range-end": "such as its size",
        "time-taken": "how long it took", "time-to-first-byte": "how long it took",
        "sc-content-type": "technical details of the delivery", "x-edge-request-id": "technical details of the delivery",
        "fle-status": "technical details of the delivery", "fle-encrypted-fields": "technical details of the delivery",
    }

    def test_every_field_kept_is_said_on_the_page(self):
        fields = self.tool().LOG_FIELDS
        page = self.page()
        logged = page[page.index("What is logged:"):page.index("Never cookies")]
        self.assertEqual(sorted(set(fields) - set(self.SAYS)), [], "a field the page does not yet account for: say it on the page, then add it to SAYS")
        for field in fields:
            self.assertIn(self.SAYS[field], logged, field)

    def test_both_sites_link_to_it(self):
        for site, link in (("org", f'href="{build.COM}/privacy/"'), ("com", 'href="/privacy/"')):
            for name, text in ((n, d.decode()) for n, d in built()[site].items() if n.endswith(".html")):
                self.assertIn(link, text, (site, name))


FILLED = {"name": "Example Provider Ltd", "address": "1 Example Street, Exampletown, EX1 1EX", "number": "00000000",
          "registered": "England and Wales", "dated": "1 January 2027"}
UNFILLED = {key: f"{build.PLACEHOLDER}: {key}" for key in FILLED}
WHERE = {"sites": "Example region one", "form": "Example region two", "floor": "Example region three", "floor_log": "21 days",
         "mailbox": "Example Mail Ltd"}
WHERE_UNFILLED = {key: f"{build.PLACEHOLDER}: {key}" for key in WHERE}


class Legal(unittest.TestCase):
    """The terms of use and the privacy notice: who provides the hosted service is written once (build.PROVIDER), and
    while it is not filled in, both pages are drafts that say so and are kept out of search."""

    def text(self, sites, name):
        return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", sites["com"][name].decode())))

    def build_with(self, provider, where=None):
        where = WHERE if where is None else where
        with tempfile.TemporaryDirectory() as out, mock.patch.dict(build.PROVIDER, provider), mock.patch.dict(build.HOSTED_AT, where):
            return build.build(pathlib.Path(out))

    def test_every_page_of_both_sites_links_to_both(self):
        for site, prefix in (("org", build.COM), ("com", "")):
            for name, text in ((n, d.decode()) for n, d in built()[site].items() if n.endswith(".html")):
                footer = text[text.index('<footer class="bottom">'):]
                self.assertIn(f'href="{prefix}/terms/">Terms of use</a>', footer, (site, name))
                self.assertIn(f'href="{prefix}/privacy/">Privacy notice</a>', footer, (site, name))

    def test_the_provider_is_written_in_one_place(self):
        for path in (ROOT / "site" / "src").glob("*.html"):
            self.assertNotIn(build.PLACEHOLDER, path.read_text(), f"{path.name}: say {{{{provider:KEY}}}}, and fill in PROVIDER in site/build.py")
        for name in ("com-terms.html", "com-privacy.html"):
            body = (ROOT / "site" / "src" / name).read_text()
            for key in ("name", "address", "number", "registered", "dated"):
                self.assertIn(f"{{{{provider:{key}}}}}", body, (name, key))

    def test_unfilled_the_pages_say_draft_and_are_kept_out_of_search(self):
        sites = self.build_with(UNFILLED)
        for name in LEGAL:
            page = sites["com"][name].decode()
            self.assertIn('<h2 id="draft-title">DRAFT: not yet in force</h2>', page, name)
            self.assertLess(page.index("DRAFT: not yet in force"), page.index("<h1"), f"{name}: the draft notice comes first")
            self.assertIn('<meta name="robots" content="noindex">', page, name)
            self.assertIn(build.PLACEHOLDER, self.text(sites, name), name)
            self.assertNotIn("/" + name[: -len("index.html")] + "<", sites["com"]["sitemap.xml"].decode(), name)
        self.assertNotIn("DRAFT", sites["com"]["index.html"].decode())

    def test_the_build_says_when_it_made_drafts_and_only_then(self):
        import contextlib
        import io
        for provider, drafts in ((UNFILLED, True), (FILLED, False)):
            said, printed = io.StringIO(), io.StringIO()
            with tempfile.TemporaryDirectory() as out, mock.patch.dict(build.PROVIDER, provider), mock.patch.dict(build.HOSTED_AT, WHERE), contextlib.redirect_stderr(said), contextlib.redirect_stdout(printed):
                self.assertEqual(build.main(["--out", out]), 0)
            self.assertEqual("DRAFT: the .com's terms of use and privacy notice were built as drafts" in said.getvalue(), drafts)

    def test_where_things_are_held_unfilled_keeps_the_pages_drafts(self):
        sites = self.build_with(FILLED, {**WHERE, "floor": WHERE_UNFILLED["floor"]})
        for name in LEGAL:
            self.assertIn("DRAFT: not yet in force", sites["com"][name].decode(), name)
        text = self.text(sites, "privacy/index.html")
        self.assertIn(f"sign-ins, histories and log: {build.PLACEHOLDER}: floor", text)

    def test_where_things_are_held_is_said(self):
        text = self.text(self.build_with(FILLED), "privacy/index.html")
        for words in ("Amazon's London region (United Kingdom)", "sign-ins, histories and log: Example region three",
                      "the sending of its email: Example region two", "pages and their access logs: Example region one",
                      "handled outside the UK", "GitHub is in the United States", "provided by Example Mail Ltd",
                      "Each line is deleted 21 days after it is written", "__Host-factory_session", "__Host-factory_signin"):
            self.assertIn(words, text)
        with self.assertRaisesRegex(build.Broken, "HOSTED_AT in site/build.py has no nowhere"):
            build.Filler(build.Guides(), {}, {}, {})("x.html", "{{where:nowhere}}")

    def test_as_published_the_provider_is_filled_in(self):
        """PROVIDER is filled in (26 December 2026). The pages are final once HOSTED_AT is too."""
        self.assertFalse(build.provider_is_draft())
        for name in LEGAL:
            page = built()["com"][name].decode()
            self.assertEqual("DRAFT" in page, build.legal_is_draft(), name)
            self.assertIn("hosted service is provided by Compton Media Limited, a company registered in England and Wales with company number 05149929",
                          self.text(built(), name), name)

    def test_filled_in_the_pages_are_final_and_say_who_provides_it(self):
        sites = self.build_with(FILLED)
        for name in LEGAL:
            page = sites["com"][name].decode()
            text = self.text(sites, name)
            self.assertNotIn("DRAFT", page, name)
            self.assertNotIn(build.PLACEHOLDER, text, name)
            self.assertNotIn('content="noindex"', page, name)
            self.assertIn(f"<loc>{build.COM}/{name[: -len('index.html')]}</loc>", sites["com"]["sitemap.xml"].decode(), name)
            self.assertIn("provided by Example Provider Ltd, a company registered in England and Wales with company number 00000000, "
                          "whose registered address is 1 Example Street, Exampletown, EX1 1EX", text, name)
            self.assertIn("takes effect on 1 January 2027", text, name)

    def test_a_provider_filled_in_part_stops_the_build(self):
        with self.assertRaisesRegex(build.Broken, r"filled in only in part: address, dated, number, registered"):
            self.build_with({**UNFILLED, "name": "Example Provider Ltd"})
        with self.assertRaisesRegex(build.Broken, r"filled in only in part: number"):
            self.build_with({**FILLED, "number": " "})

    def test_what_is_typed_into_the_provider_is_shown_not_run(self):
        sites = self.build_with({**FILLED, "name": "Example <b>Provider</b> & Co Ltd"})
        self.assertIn("Example &lt;b&gt;Provider&lt;/b&gt; &amp; Co Ltd", sites["com"]["terms/index.html"].decode())

    def test_a_page_naming_a_provider_detail_that_is_not_there_stops_the_build(self):
        with self.assertRaisesRegex(build.Broken, "PROVIDER in site/build.py has no email"):
            build.Filler(build.Guides(), {}, {}, {})("x.html", "{{provider:email}}")

    def test_the_terms_say_what_uk_law_and_the_service_need(self):
        text = self.text(built(), "terms/index.html")
        for words in ("You keep every right in your code", "You can remove our GitHub App at any time",
                      "we remove the setup app again straight after the press", "The AI reviewer is an aid, and can be wrong",
                      "Merging by itself is your choice, at your risk", "We do not promise that it will always be available",
                      "Nothing in these terms limits or excludes our liability for death or personal injury",
                      "governed by the law of England and Wales", "the form on openfactoryfloor.com", "Changes to these terms",
                      # automatic updates are said before they are switched on, true whether or not the choice is offered yet
                      'Where you choose "Keep my factory up to date by itself"', "this one can change your workflow files",
                      "we never review or merge it", "where it offers its deciding buttons", "nobody can bypass it", "it never changes or removes a rule of yours",
                      "we read the checks on your recent pull requests",
                      "never make one public that you chose to keep private",
                      "a private repository has only on a paid GitHub plan", "it is removed by itself within the hour",
                      # 28 December 2026: setup reads the project's AGENTS.md, only to add the note for coding agents
                      "add Open Factory Floor's short note for coding agents to your repository's AGENTS.md (reading that file, if there is "
                      "one, only to add the note without disturbing what is there, and keeping nothing of it; where there is none, setup makes "
                      "it, holding only the note)",
                      # every setup a person presses for writes the note; an update opened by itself never touches the file
                      "to open a pull request adding or updating the factory's files, with Open Factory Floor's note for coding agents in your "
                      "AGENTS.md (as at setup, below)",
                      "(it never reads or changes your AGENTS.md)",
                      "The note goes in through that pull request, where you can read it."):
            self.assertIn(words, text)

    def test_the_privacy_notice_says_what_an_agent_is_given_and_how_long_its_access_is_kept(self):
        from factory import agents
        text = self.text(built(), "privacy/index.html")
        for words in ("what you can see on the factory floor, private projects included", "to whoever makes or runs it",
                      "for up to six months, whether you are signed in or not", "Your agent is never given that access",
                      "It can look. Where the factory floor allows it and you have ticked it, it can also send requests, which go on GitHub under your name, and reply in them for you. It never merges, releases, sends back or bins anything.",
                      'under "Connect your AI assistant (MCP)", press "Turn off"', "Signing out does not end it", "about a month after its last use",
                      "held in memory for ten minutes", "An agent you connect may take what it reads outside the UK"):
            self.assertIn(words, text)
        self.assertIn("they use at most a tenth of what GitHub allows you. GitHub's last answers to those questions are held in memory alone, until that running copy of our service ends", text)
        self.assertEqual((agents.MOST, agents.UNUSED, agents.WRONG_SECONDS, agents.SPEND), (182 * 86400, 30 * 86400, 600, 500), "the notice says these: change it first")

    def test_the_privacy_notice_says_what_uk_gdpr_needs(self):
        text = self.text(built(), "privacy/index.html")
        for words in ("we are the controller", "our lawful bases", "Amazon Web Services", "GitHub", "London region",
                      "until 90 days after it is removed", "Each line is deleted 30 days after it is written", "__Host-signup",
                      "Information Commissioner's Office", "Your rights", "We never ask for it, see it or store it",
                      "Where you choose to keep your factory up to date by itself", "a record of the latest update tried", "That record is deleted 90 days after the update was last tried", "Where our setup app makes a rule on your repository that requires your tests", "Where we count how often GitHub gave us a sign-in for you", "Where you start a new project",
                      "never a sign-in, a cookie or a token",
                      # 28 December 2026: setup reads the project's AGENTS.md, only to add the note for coding agents
                      "At a setup you press for, we also read your repository's AGENTS.md, if it has one, only to add Open Factory Floor's short "
                      "note for coding agents to it without disturbing what is there; the note goes in through the pull request that press "
                      "opens, where you can read it, and we keep nothing of the file.",
                      # 27 December 2026: the ask for a star, and what the factory floor keeps in the browser (factory/app_page.html)
                      "No analytics scripts, trackers or adverts, and no buttons that load anything from another site: the ask for a star on "
                      "GitHub is a plain link.",
                      "Your project's factory floor also keeps a few of your own choices in your browser (how the page looks, what you folded "
                      "open, which project's floor you last opened, whether it reads again by itself, and that you dismissed a request), and, "
                      "only while the tab is open, a note of why it last signed you out or left a project; they never leave it."):
            self.assertIn(words, text)
        self.assertNotIn('"like" buttons', text)
        for never in ("Stripe", "card", "newsletter"):
            self.assertNotIn(never, text)


class Links(unittest.TestCase):
    def setUp(self):
        self.guides = build.Guides()

    def test_a_link_to_a_guide_and_a_place_on_it(self):
        self.assertEqual(self.guides.rewrite("docs/APP.md", "HOSTING.md#signing-in-with-one-click"), "/guides/hosting/#signing-in-with-one-click")
        self.assertEqual(self.guides.rewrite("README.md", "docs/SETUP.md"), "/guides/setup/")
        self.assertEqual(self.guides.rewrite("docs/SETUP.md", "#step-1-check-readiness"), "#step-1-check-readiness")

    def test_a_link_to_a_file_or_folder_goes_to_github(self):
        self.assertEqual(self.guides.rewrite("docs/HOSTING.md", "../hosting/aws_floor.py"), f"{build.REPO}/blob/main/hosting/aws_floor.py")
        self.assertEqual(self.guides.rewrite("README.md", "starter/"), f"{build.REPO}/tree/main/starter")
        self.assertEqual(self.guides.rewrite("docs/SETUP.md", "EARLY_REVIEW_HISTORY.md"), f"{build.REPO}/blob/main/docs/EARLY_REVIEW_HISTORY.md")

    def test_a_link_that_leads_nowhere_stops_the_build(self):
        for source, url in (("docs/APP.md", "NOWHERE.md"), ("docs/APP.md", "HOSTING.md#no-such-heading"), ("docs/APP.md", "#no-such-heading"),
                            ("docs/APP.md", "../../outside.md"), ("docs/APP.md", "mailto:someone"), ("docs/APP.md", "ftp://x"), ("docs/APP.md", "../hosting/missing.py")):
            with self.assertRaises(build.Broken, msg=url):
                self.guides.rewrite(source, url)

    def test_a_page_that_names_a_guide_that_is_not_there_stops_the_build(self):
        filler = build.Filler(self.guides)
        with self.assertRaises(build.Broken):
            filler("x.html", '<a href="{{guide:no-such-guide}}">x</a>')
        with self.assertRaises(build.Broken):
            filler("x.html", '<a href="{{guide:setup#no-such-step}}">x</a>')
        with self.assertRaises(build.Broken):
            filler("x.html", '<a href="{{repo:no/such/file}}">x</a>')
        with self.assertRaises(build.Broken):
            filler("x.html", "{{unknown}}")

    def test_a_link_between_built_pages_is_checked_too(self):
        with self.assertRaises(build.Broken):
            build.check_links({"org": {"index.html": b'<a href="/nowhere/">x</a>'}, "com": {}})
        with self.assertRaises(build.Broken):
            build.check_links({"org": {"index.html": b'<a href="#gone">x</a>'}, "com": {}})
        with self.assertRaises(build.Broken):
            build.check_links({"org": {"index.html": f'<a href="{build.COM}/privacy/">x</a>'.encode()}, "com": {"index.html": b""}})
        build.check_links({"org": {"index.html": b'<p id="here"></p><a href="#here">x</a><a href="/">home</a>'}, "com": {}})


class Markdown(unittest.TestCase):
    def page(self, text):
        return markup.Page(text, lambda url: "/x/" if url == "OTHER.md" else url)

    def test_headings_have_githubs_ids(self):
        p = self.page("# Title\n\n## Each hopper's rule\n\n## Step 1. Check `it`\n\n## Each hopper's rule\n")
        self.assertIn('<h1 id="title">Title</h1>', p.html)
        self.assertIn('id="each-hoppers-rule"', p.html)
        self.assertIn('id="step-1-check-it"', p.html)
        self.assertIn('id="each-hoppers-rule-1"', p.html)
        self.assertEqual(p.title, "Title")

    def test_code_is_text_and_nothing_else(self):
        p = self.page("```yaml\na: <b>&\n```\n\nSay `<script>` and **this**, [a link](OTHER.md).\n")
        self.assertIn('<pre tabindex="0"><code class="language-yaml">a: &lt;b&gt;&amp;</code></pre>', p.html)
        self.assertIn("<code>&lt;script&gt;</code>", p.html)
        self.assertIn("<strong>this</strong>", p.html)
        self.assertIn('<a href="/x/">a link</a>', p.html)

    def test_raw_html_is_shown_not_run(self):
        p = self.page("<script>alert(1)</script>\n\n<!-- a note -->\n")
        self.assertNotIn("<script>", p.html)
        self.assertIn("&lt;script&gt;", p.html)

    def test_tables(self):
        p = self.page("| A | B |\n|---|--:|\n| `x \\| y` | 2 |\n| only |\n")
        self.assertIn("<th>A</th>", p.html)
        self.assertIn('<td class="right">2</td>', p.html)
        self.assertIn("<code>x | y</code>", p.html)
        self.assertIn('<td>only</td><td class="right"></td>', p.html)

    def test_lists_with_code_inside(self):
        p = self.page("1. First\n\n   ```\n   code here\n   ```\n\n   Then more.\n2. Second\n\n- a\n- b\n")
        self.assertIn("<ol>", p.html)
        self.assertIn("<pre tabindex=\"0\"><code>code here</code></pre>", p.html)
        self.assertIn("<p>Then more.</p>", p.html)
        self.assertIn("<li>a</li>", p.html)

    def test_quotes_and_rules(self):
        p = self.page("> **Note** here\n>\n> - one\n\n---\n")
        self.assertIn("<blockquote>", p.html)
        self.assertIn("<li>one</li>", p.html)
        self.assertIn("<hr>", p.html)

    def test_emphasis_leaves_names_with_underscores_alone(self):
        p = self.page("Set my_long_name and *this* and _that_.\n")
        self.assertIn("my_long_name", p.html)
        self.assertIn("<em>this</em>", p.html)
        self.assertIn("<em>that</em>", p.html)


if __name__ == "__main__":
    unittest.main()


class Workflow(unittest.TestCase):
    """.github/workflows/site.yml: builds, checks and publishes the sites; never on a pull request."""

    def setUp(self):
        import yaml
        self.text = (ROOT / ".github" / "workflows" / "site.yml").read_text()
        self.flow = yaml.safe_load(self.text)

    def test_never_on_a_pull_request(self):
        on = self.flow[True] if True in self.flow else self.flow["on"]          # YAML 1.1 reads a bare `on:` as true
        self.assertEqual(set(on), {"push", "workflow_dispatch"})
        self.assertEqual(on["push"]["branches"], ["main"])
        self.assertNotIn("pull_request", self.text)

    def test_least_leave_and_no_secrets(self):
        self.assertEqual(self.flow["permissions"], {"contents": "read"})
        (job,) = self.flow["jobs"].values()
        self.assertEqual(job["permissions"], {"contents": "read", "id-token": "write"})
        self.assertNotIn("secrets.", self.text)
        for step in job["steps"]:
            if "uses" in step:
                self.assertRegex(step["uses"], r"^actions/checkout@[0-9a-f]{40}$")
        self.assertNotIn("${{", "".join(step.get("run", "") for step in job["steps"]), "nothing is written into a command: values come in as environment")

    def test_each_publish_is_skipped_without_its_variables(self):
        (job,) = self.flow["jobs"].values()
        publishing = [s for s in job["steps"] if "aws_site.py publish" in s.get("run", "")]
        self.assertEqual(len(publishing), 2)
        for step, site in zip(publishing, ("ORG", "COM")):
            for var in (f"SITE_{site}_ROLE", f"SITE_{site}_BUCKET", f"SITE_{site}_DISTRIBUTION", "SITE_REGION"):
                self.assertIn(f"vars.{var} != ''", step["if"])


class StarAsk(unittest.TestCase):
    """A request for a star on GitHub (27 December 2026): a plain link to the repository, in each site's header and as one
    quiet line at the foot of each home page, never on the terms of use or the privacy notice. Nothing is fetched for it:
    no widget, no count, no script, no picture."""

    LINE = (f'Enjoying Open Factory Floor? <a href="{build.REPO}" rel="noopener">Give us a star on GitHub</a> to let us know.')

    def test_the_link_goes_to_the_repository_exactly(self):
        self.assertEqual(build.REPO, "https://github.com/openfactoryfloor/factory")

    def test_each_home_page_ends_with_the_one_quiet_line(self):
        for site in ("org", "com"):
            home = built()[site]["index.html"].decode()
            with self.subTest(site=site):
                self.assertEqual(home.count(self.LINE), 1)
                self.assertGreater(home.index(self.LINE), home.rindex("</section>"))       # below the last section, above the foot
                self.assertLess(home.index(self.LINE), home.index('<footer class="bottom">'))

    def test_the_header_carries_the_link_everywhere_but_the_legal_pages(self):
        link = f'<a class="button small" href="{build.REPO}" rel="noopener">Star on GitHub</a>'
        for site, name, text in pages(built()):
            header = text[text.index('<header class="site-top">'):text.index("</header>")]
            with self.subTest(site=site, page=name):
                if site == "org":
                    self.assertIn(link, header)
                elif name in LEGAL:
                    self.assertNotIn("Star on GitHub", text)
                    self.assertNotIn("Give us a star", text)
                else:
                    self.assertIn(f'<a href="{build.REPO}" rel="noopener">Star on GitHub</a>', header)

    def test_nothing_is_fetched_for_it(self):
        for site, name, text in pages(built()):
            with self.subTest(site=site, page=name):
                for never in ("buttons.github.io", "ghbtns", "github-button", "stargazers_count"):       # (a widget, a live count)
                    self.assertNotIn(never, text)
                header = text[text.index('<header class="site-top">'):text.index("</header>")]
                for never in ("<script", "<img", "<iframe"):
                    self.assertNotIn(never, header)
