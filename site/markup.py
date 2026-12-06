"""The small part of Markdown the guides in docs/ are written in, turned into HTML; and, for the Markdown versions
of the pages, a guide's own text with its links written for the site, and a hand-written page's HTML as Markdown.
site/build.py uses it.

Only what the guides use is understood: headings (each given the id GitHub gives it, so a link to
`HOSTING.md#signing-in-with-one-click` finds the same place here), paragraphs, fenced code, tables, lists (with
paragraphs and code inside an item), block quotes, rules, and inside a line code, links, <https://…> links, bold
and italics. Raw HTML is never passed through: it is shown as the text it is.

Every link is handed to `link(url)`, which answers the address to write instead (or raises, which stops the
build). Nothing here reads a file or knows where the page will be.
"""
from __future__ import annotations

import html
from html.parser import HTMLParser
import re

FENCE = re.compile(r"^(\s*)(`{3,}|~{3,})\s*([\w+-]*)\s*$")
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
RULE = re.compile(r"^\s{0,3}([-*_])(\s*\1){2,}\s*$")
BULLET = re.compile(r"^(\s{0,3})([-*+])(\s+)(.*)$")
NUMBER = re.compile(r"^(\s{0,3})(\d{1,9})([.)])(\s+)(.*)$")
TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def slug(words: str) -> str:
    """The id GitHub gives a heading: its text in lower case, without punctuation, spaces made dashes."""
    text = re.sub(r"<[^>]+>", "", words)
    text = html.unescape(text).strip().lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def plain(markdown: str) -> str:
    """A line of Markdown as plain words: for a heading's id and a page's description."""
    text = re.sub(r"`([^`]*)`", r"\1", markdown)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"(\*\*|__)(.+?)\1", r"\2", text)
    text = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"\1", text)
    return re.sub(r"\s+", " ", text).strip()


class Page:
    """One Markdown text made into HTML. `.html`, `.title` (the first heading), `.headings` [(level, id, text)]
    and `.ids` (every id on the page, for checking links to a place on it)."""

    def __init__(self, text: str, link):
        self.link, self.ids, self.headings, self.title = link, set(), [], None
        self.html = "\n".join(self.blocks(text.replace("\r\n", "\n").replace("\t", "    ").split("\n")))

    # Blocks.
    def blocks(self, lines: list[str], tight: bool = False) -> list[str]:
        out, i = [], 0
        while i < len(lines):
            line = lines[i]
            if not line.strip():
                i += 1
                continue
            fence = FENCE.match(line)
            if fence:
                indent, mark, lang = fence.groups()
                body, i = [], i + 1
                while i < len(lines) and not (lines[i].strip().startswith(mark[0] * len(mark)) and not lines[i].strip().strip(mark[0])):
                    body.append(lines[i][len(indent):] if lines[i].startswith(indent) else lines[i].lstrip())
                    i += 1
                i += 1
                kind = f' class="language-{html.escape(lang)}"' if lang else ""
                out.append(f'<pre tabindex="0"><code{kind}>{html.escape(chr(10).join(body))}</code></pre>')
                continue
            heading = HEADING.match(line)
            if heading:
                level, words = len(heading.group(1)), heading.group(2)
                ident = self.unique(slug(plain(words)))
                if level == 1 and self.title is None:
                    self.title = plain(words)
                self.headings.append((level, ident, plain(words)))
                inner = self.inline(words)
                out.append(f'<h{level} id="{ident}">{inner}</h{level}>' if level == 1 else
                           f'<h{level} id="{ident}"><a class="here" href="#{ident}" aria-label="Link to this section">#</a>{inner}</h{level}>')
                i += 1
                continue
            if RULE.match(line):
                out.append("<hr>")
                i += 1
                continue
            if line.lstrip().startswith("|") and i + 1 < len(lines) and TABLE_RULE.match(lines[i + 1]):
                i = self.table(lines, i, out)
                continue
            if line.lstrip().startswith(">"):
                quoted = []
                while i < len(lines) and lines[i].lstrip().startswith(">"):
                    quoted.append(re.sub(r"^\s*> ?", "", lines[i]))
                    i += 1
                out.append("<blockquote>\n" + "\n".join(self.blocks(quoted)) + "\n</blockquote>")
                continue
            if BULLET.match(line) or NUMBER.match(line):
                i = self.listing(lines, i, out)
                continue
            para = [line.strip()]
            i += 1
            while i < len(lines) and lines[i].strip() and not self.starts_block(lines[i]):
                para.append(lines[i].strip())
                i += 1
            text = self.inline("\n".join(para))
            out.append(text if tight else f"<p>{text}</p>")
        return out

    @staticmethod
    def starts_block(line: str) -> bool:
        return bool(FENCE.match(line) or HEADING.match(line) or line.lstrip().startswith(">") or BULLET.match(line) or RULE.match(line)
                    or (NUMBER.match(line) and NUMBER.match(line).group(2) == "1"))

    def unique(self, ident: str) -> str:
        base, n = ident or "section", 0
        while ident in self.ids or not ident:
            n += 1
            ident = f"{base}-{n}"
        self.ids.add(ident)
        return ident

    def table(self, lines: list[str], i: int, out: list[str]) -> int:
        head = self.cells(lines[i])
        aligns = []
        for cell in self.cells(lines[i + 1]):
            cell = cell.strip()
            aligns.append("center" if cell.startswith(":") and cell.endswith(":") else "right" if cell.endswith(":") else None)
        i += 2
        rows = []
        while i < len(lines) and lines[i].lstrip().startswith("|"):
            rows.append(self.cells(lines[i]))
            i += 1

        def row(cells, tag):
            made = []
            for n, cell in enumerate(cells):
                align = aligns[n] if n < len(aligns) else None
                made.append(f"<{tag}{f' class={chr(34)}{align}{chr(34)}' if align else ''}>{self.inline(cell.strip())}</{tag}>")
            return "<tr>" + "".join(made) + "</tr>"
        body = "\n".join(row(r + [""] * (len(head) - len(r)), "td") for r in rows)
        out.append(f'<div class="table" tabindex="0"><table>\n<thead>{row(head, "th")}</thead>\n<tbody>\n{body}\n</tbody>\n</table></div>')
        return i

    @staticmethod
    def cells(line: str) -> list[str]:
        """A table row split at its bars: not at a bar inside `code`, nor at one written \\|."""
        text = line.strip()
        if text.startswith("|"):
            text = text[1:]
        if text.endswith("|") and not text.endswith("\\|"):
            text = text[:-1]
        cells, now, code, at = [], "", 0, 0
        while at < len(text):
            ch = text[at]
            if ch == "\\" and at + 1 < len(text) and text[at + 1] == "|":
                now += "|" if code else "\\|"
                at += 2
                continue
            if ch == "`":
                run = len(text[at:]) - len(text[at:].lstrip("`"))
                code = 0 if code == run else (run if not code else code)
                now += "`" * run
                at += run
                continue
            if ch == "|" and not code:
                cells.append(now)
                now = ""
            else:
                now += ch
            at += 1
        cells.append(now)
        return cells

    def listing(self, lines: list[str], i: int, out: list[str]) -> int:
        first = BULLET.match(lines[i]) or NUMBER.match(lines[i])
        ordered = bool(NUMBER.match(lines[i]))
        start = int(first.group(2)) if ordered else 1
        items, loose = [], False
        while i < len(lines):
            found = (NUMBER.match(lines[i]) if ordered else BULLET.match(lines[i]))
            if not found:
                break
            groups = found.groups()
            indent, gap, rest = (groups[0], groups[3], groups[4]) if ordered else (groups[0], groups[2], groups[3])
            width = len(indent) + len(groups[1]) + (len(groups[2]) if ordered else 0) + len(gap)
            if len(gap) > 4:
                width -= len(gap) - 1
            item, i = [rest], i + 1
            while i < len(lines):
                line = lines[i]
                if not line.strip():
                    nxt = next((k for k in range(i + 1, len(lines)) if lines[k].strip()), None)
                    if nxt is not None and len(lines[nxt]) - len(lines[nxt].lstrip()) >= width:
                        item.append("")
                        i += 1
                        continue
                    break
                if len(line) - len(line.lstrip()) >= width:
                    item.append(line[width:])
                elif (BULLET.match(line) or NUMBER.match(line) or FENCE.match(line) or HEADING.match(line) or line.lstrip().startswith(("|", ">"))):
                    break
                elif item[-1].strip() and not FENCE.match(item[-1]):
                    item.append(line.strip())                      # a paragraph carried on without its indent
                else:
                    break
                i += 1
            if "" in item:
                loose = True
            items.append(item)
            gap_end = i
            while gap_end < len(lines) and not lines[gap_end].strip():
                gap_end += 1
            if gap_end < len(lines) and gap_end > i and (NUMBER.match(lines[gap_end]) if ordered else BULLET.match(lines[gap_end])):
                loose, i = True, gap_end
        tag = "ol" if ordered else "ul"
        begin = f' start="{start}"' if ordered and start != 1 else ""
        made = []
        for item in items:
            made.append("<li>" + "\n".join(self.blocks(item, tight=not loose)) + "</li>")
        out.append(f"<{tag}{begin}>\n" + "\n".join(made) + f"\n</{tag}>")
        return i

    # Inside a line.
    def inline(self, text: str) -> str:
        held: list[str] = []

        def keep(made: str) -> str:
            held.append(made)
            return f"\x00{len(held) - 1}\x00"

        # Code first: nothing inside it is anything but text.
        out, at = "", 0
        while at < len(text):
            if text[at] == "\\" and at + 1 < len(text) and text[at + 1] in "\\`*_[]()#+-.!|<>{}":
                out += keep(html.escape(text[at + 1]))
                at += 2
                continue
            if text[at] == "`":
                run = len(text[at:]) - len(text[at:].lstrip("`"))
                close = text.find("`" * run, at + run)
                while close != -1 and close + run < len(text) and text[close + run] == "`":
                    close = text.find("`" * run, close + run + 1)
                if close != -1:
                    body = text[at + run:close].replace("\n", " ")
                    if body.startswith(" ") and body.endswith(" ") and body.strip():
                        body = body[1:-1]
                    out += keep(f"<code>{html.escape(body)}</code>")
                    at = close + run
                    continue
                out += "`" * run
                at += run
                continue
            out += text[at]
            at += 1
        out = html.escape(out, quote=False)
        out = re.sub(r"&lt;(https?://[^\s&]+)&gt;", lambda m: keep(self.anchor(m.group(1), html.escape(m.group(1)))), out)

        def linked(m):
            words, url = m.group(1), html.unescape(m.group(2))
            return keep(self.anchor(url, self.emphasis(words)))
        out = re.sub(r"\[((?:[^\[\]]|\[[^\[\]]*\])+)\]\(([^()\s]+)(?:\s+&quot;[^&]*&quot;|\s+\"[^\"]*\")?\)", linked, out)
        out = self.emphasis(out)
        out = out.replace("\n", "\n")
        while "\x00" in out:
            out = re.sub(r"\x00(\d+)\x00", lambda m: held[int(m.group(1))], out)
        return out

    @staticmethod
    def emphasis(text: str) -> str:
        text = re.sub(r"\*\*(?!\s)(.+?)(?<!\s)\*\*", r"<strong>\1</strong>", text, flags=re.S)
        text = re.sub(r"(?<![\w*])\*(?![\s*])(.+?)(?<![\s*])\*(?![\w*])", r"<em>\1</em>", text, flags=re.S)
        text = re.sub(r"(?<![\w_])_(?![\s_])(.+?)(?<![\s_])_(?![\w_])", r"<em>\1</em>", text, flags=re.S)
        return text

    def anchor(self, url: str, inner: str) -> str:
        to = self.link(url)
        outside = to.startswith(("http://", "https://")) and not to.startswith(getattr(self.link, "home", "\x00"))
        extra = ' rel="noopener"' if outside else ""
        return f'<a href="{html.escape(to, quote=True)}"{extra}>{inner}</a>'


# Back the other way, for the Markdown versions of the pages (site/build.py).

def relink(text: str, link) -> tuple[str, list[str]]:
    """The same Markdown text with the address of each link it has replaced by `link(url)`, every other character as
    it was. The links are found as Page finds them: never in fenced code or `code`, nor at a bracket written \\[, and
    looked for within a run of lines with no empty line between, as a paragraph, item or table is. -> (the text, the
    addresses as written, in order), so the caller can check it found exactly the links Page did."""
    lines, out, found, run = text.replace("\r\n", "\n").split("\n"), [], [], []

    def flush():
        if run:
            out.append(_relink_run("\n".join(run), link, found))
            run.clear()
    i = 0
    while i < len(lines):
        line = lines[i]
        fence = FENCE.match(line.replace("\t", "    "))
        if fence:
            flush()
            mark = fence.group(2)
            out.append(line)
            i += 1
            while i < len(lines) and not (lines[i].strip().startswith(mark[0] * len(mark)) and not lines[i].strip().strip(mark[0])):
                out.append(lines[i])
                i += 1
            if i < len(lines):
                out.append(lines[i])
            i += 1
            continue
        if not line.strip():
            flush()
            out.append(line)
        else:
            run.append(line)
        i += 1
    flush()
    return "\n".join(out), found


def _relink_run(text: str, link, found: list[str]) -> str:
    held: list[str] = []

    def keep(raw: str) -> str:
        held.append(raw)
        return f"\x00{len(held) - 1}\x00"
    masked, at = "", 0
    while at < len(text):                                # as Page.inline: escapes, then code, are only text
        if text[at] == "\\" and at + 1 < len(text) and text[at + 1] in "\\`*_[]()#+-.!|<>{}":
            masked += keep(text[at:at + 2])
            at += 2
            continue
        if text[at] == "`":
            run = len(text[at:]) - len(text[at:].lstrip("`"))
            close = text.find("`" * run, at + run)
            while close != -1 and close + run < len(text) and text[close + run] == "`":
                close = text.find("`" * run, close + run + 1)
            if close != -1:
                masked += keep(text[at:close + run])
                at = close + run
                continue
            masked += "`" * run
            at += run
            continue
        masked += text[at]
        at += 1

    def auto(m):
        found.append(m.group(1))
        return keep(m.group(0))
    masked = re.sub(r"<(https?://[^\s&<>]+)>", auto, masked)

    def linked(m):
        found.append(m.group(2))
        return keep(m.group(1) + link(m.group(2)) + m.group(3))
    masked = re.sub(r"(\[(?:[^\[\]]|\[[^\[\]]*\])+\]\()([^()\s]+)((?:\s+\"[^\"]*\")?\))", linked, masked)
    while "\x00" in masked:
        masked = re.sub(r"\x00(\d+)\x00", lambda m: held[int(m.group(1))], masked)
    return masked


class Unwritable(Exception):
    """A page has something the Markdown version cannot say."""


class _Node:
    def __init__(self, tag: str, attrs: dict):
        self.tag, self.attrs, self.children = tag, attrs, []


class _Tree(HTMLParser):
    VOID = {"img", "br", "source", "input", "hr", "meta", "link"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("root", {})
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = _Node(tag, {k: v or "" for k, v in attrs})
        self.stack[-1].children.append(node)
        if tag not in self.VOID:
            self.stack.append(node)

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        if self.stack[-1].tag != tag:
            raise Unwritable(f"</{tag}> closes <{self.stack[-1].tag}>")
        self.stack.pop()

    def handle_data(self, data):
        self.stack[-1].children.append(data)


class Text:
    """The words of a hand-written page (its HTML, as the site serves it) as Markdown: headings, paragraphs, lists,
    links, bold, italics, code and pictures. What is only for the eye is left out: anything aria-hidden, the clip
    (its still and caption stay), the station icons. A tag it does not know stops it (Unwritable), so a page can never
    grow something its Markdown version silently drops. `link(url)` answers the address to write for each link."""

    BLOCK = {"p", "h1", "h2", "h3", "h4", "ul", "ol", "li", "pre", "figure", "figcaption", "section", "div", "aside", "nav", "blockquote"}
    INLINE = {"a", "strong", "b", "em", "i", "code", "span", "img", "br", "small"}
    DROPPED = {"video", "svg", "script", "form"}

    def __init__(self, page_html: str, link):
        self.link = link
        tree = _Tree()
        tree.feed(page_html)
        tree.close()
        if len(tree.stack) != 1:
            raise Unwritable(f"<{tree.stack[-1].tag}> is never closed")
        self.markdown = "\n\n".join(b for b in self.blocks(tree.root) if b) + "\n"

    @staticmethod
    def dropped(node) -> bool:
        classes = node.attrs.get("class", "").split()
        return (node.tag in Text.DROPPED or node.attrs.get("aria-hidden") == "true" or "for-clip" in classes
                or (node.tag == "img" and "art" in classes))

    def blocks(self, node) -> list[str]:
        out, words = [], ""
        for child in node.children:
            if isinstance(child, str):
                words += child
            elif self.dropped(child):
                continue
            elif child.tag in self.INLINE:
                words += self.inline(child)
            elif child.tag in self.BLOCK:
                out.append(self.squash(words))
                words = ""
                out += self.block(child)
            else:
                raise Unwritable(f"<{child.tag}> is not something the Markdown version knows how to say")
        out.append(self.squash(words))
        return [b for b in out if b]

    @staticmethod
    def squash(words: str) -> str:
        return re.sub(r"[ \t\r\n]+", " ", words).strip()

    def block(self, node) -> list[str]:
        tag = node.tag
        if tag in ("p", "figcaption"):
            return [self.squash(self.inner(node))]
        if tag in ("h1", "h2", "h3", "h4"):
            return ["#" * int(tag[1]) + " " + self.squash(self.inner(node))]
        if tag == "pre":
            return ["```\n" + self.raw(node).strip("\n") + "\n```"]
        if tag in ("ul", "ol"):
            items = [c for c in node.children if not isinstance(c, str) and not self.dropped(c)]
            if any(c.tag != "li" for c in items):
                raise Unwritable(f"a <{tag}> holds something other than items")
            made, loose = [], False
            for n, item in enumerate(items, 1):
                parts = self.blocks(item)
                loose = loose or len(parts) > 1
                mark = f"{n}. " if tag == "ol" else "- "
                pad = " " * len(mark)
                lines = "\n\n".join(parts).split("\n")
                made.append(mark + "\n".join([lines[0]] + [pad + line if line else "" for line in lines[1:]]))
            return [("\n\n" if loose else "\n").join(made)]
        if tag == "blockquote":
            return ["\n".join("> " + line if line else ">" for line in "\n\n".join(self.blocks(node)).split("\n"))]
        if tag == "div" and "buttons" in node.attrs.get("class", "").split():
            return [" · ".join(self.inline(c) for c in node.children if not isinstance(c, str) and not self.dropped(c))]
        return self.blocks(node)

    def inner(self, node) -> str:
        words = ""
        for child in node.children:
            if isinstance(child, str):
                words += child
            elif self.dropped(child):
                continue
            elif child.tag in self.INLINE:
                words += self.inline(child)
            else:
                raise Unwritable(f"<{child.tag}> inside <{node.tag}>")
        return words

    def inline(self, node) -> str:
        tag = node.tag
        if tag == "a":
            return f"[{self.squash(self.inner(node))}]({self.link(node.attrs.get('href', ''))})"
        if tag in ("strong", "b"):
            return f"**{self.squash(self.inner(node))}**"
        if tag in ("em", "i"):
            return f"*{self.squash(self.inner(node))}*"
        if tag == "code":
            return f"`{self.raw(node)}`"
        if tag == "img":
            return f"![{node.attrs.get('alt', '')}]({self.link(node.attrs.get('src', ''))})"
        if tag == "br":
            return "\n"
        return self.inner(node)

    def raw(self, node) -> str:
        return "".join(c if isinstance(c, str) else self.raw(c) for c in node.children)
