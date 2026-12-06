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
        for name in ("index.html", "privacy/index.html", "404.html", "robots.txt", "sitemap.xml", "favicon.svg"):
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
            self.assertNotRegex(text, r'href="(?!https://github\.com/)[^"]*\.md(#[^"]*)?"', name)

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
            if name == "404.html":
                self.assertIn('content="noindex"', text)
                self.assertNotIn('rel="canonical"', text)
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
            self.assertEqual(files["robots.txt"].decode(), f"User-agent: *\nAllow: /\n\nSitemap: {base}/sitemap.xml\n")
            self.assertNotIn("404", files["sitemap.xml"].decode())


class Pictures(unittest.TestCase):
    """The pictures of the floor: real screenshots of the app's Transit floor, of a made-up factory (site/pictures.py)."""

    def png(self, width, height, *kinds):
        chunk = lambda kind, body=b"": len(body).to_bytes(4, "big") + kind + body + bytes(4)      # noqa: E731
        return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", width.to_bytes(4, "big") + height.to_bytes(4, "big") + b"\x08\x06\x00\x00\x00")
                + b"".join(chunk(k, b"x") for k in kinds) + chunk(b"IDAT", b"x") + chunk(b"IEND"))

    def test_each_home_shows_one_at_half_its_size_saying_what_it_shows_and_links_it_full_size(self):
        for site, name in (("org", "transit-light"), ("com", "transit-dark")):
            home = built()[site]["index.html"].decode()
            found = re.findall(r'<img class="picture" src="/(pictures/[a-z-]+\.[0-9a-f]{10}\.png)" alt="([^"]+)" width="(\d+)" height="(\d+)"', home)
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
        filler = build.Filler(guides, art={}, pictures={"transit-light": ("pictures/transit-light.0123456789.png", b"", 10, 5)})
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
