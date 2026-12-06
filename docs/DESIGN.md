# The look of the sites

How openfactoryfloor.org and openfactoryfloor.com look, and the rules for changing them. The look is called Control Room: the sites should feel like the control room of a modern plant, calm, exact and dark, with colour used only to say what state something is in.

Everything here is in one stylesheet, [`site/src/style.css`](../site/src/style.css), the six station icons in [`site/src/art/`](../site/src/art), the pictures of the floor in [`site/src/pictures/`](../site/src/pictures), and the clip of it in [`site/src/clips/`](../site/src/clips). [The two sites](SITES.md) says how they are built and published.

## Four principles

1. **Show the real thing.** Pictures are the product: the line, a change, a record. Nothing is drawn only to decorate.
2. **Colour is a signal.** Amber, green and red each mean one state, everywhere. If nothing needs saying, there is no colour.
3. **Lines, not boxes.** Structure comes from hairlines and space. Panels are kept for things that are instruments: the floor, a terminal, a form.
4. **Plain words.** Short sentences, honest about what is early. The mono face is for labels and facts, never for effect.

## Colours

Dark only. There is one look, and the pages say `color-scheme: dark`. Each colour is a custom property on `:root`, named for what it does, so a change of value is made in one place.

| Token | Value | What it is for |
|---|---|---|
| `--floor` | `#0A0C0F` | The page |
| `--panel` | `#0E1216` | Instruments: the line, terminals, the form |
| `--rule-faint` | `#1E242C` | Between rows; under the header; between sections |
| `--rule` | `#2A323C` | Round a panel |
| `--rule-strong` | `#343D49` | Over a ruled entry; round a quiet button |
| `--text` | `#E8ECF1` | Headings, names, what matters |
| `--soft` | `#B6C0CB` | Body text beside a heading |
| `--quiet` | `#A3AEBA` | Small print, the way round, captions |
| `--dim` | `#7D8996` | Labels. Only on the floor or a panel: on anything lighter it is too faint to read |
| `--work` | `#FFB224` | Amber: in work, waiting, needs attention. Also the one primary button |
| `--pass` | `#3DD68C` | Green: passed, open, well |
| `--back` | `#FF8A90` | Red: sent back, refused, failed |
| `--brass` | `#C8A15A` | Pictures only: the station icons, baked into their files |
| `--steel` | `#5A6673` | The edge of a form field, and the underline of a link |

A few more tones are named in the stylesheet for one job each (the ground behind code in a sentence, the ground and edge of a note, the dot grid). Every text colour is at least 4.5 to 1 against the ground it sits on; the dim label colour passes on the floor and on a panel, and nowhere lighter.

Colour is only ever a state, the primary button, or what you are acting on: a link turns amber while the pointer is on it, and whatever has the keyboard's focus shows an amber outline. The station icons are brass, the one colour kept for pictures. A heading, a link or a border that wants to stand out at rest does so by weight, size or space, never by colour. There are no gradients, with one exception: the faint dot grid behind a page's opening.

## Type

The sites are set in [Geist and Geist Mono](https://github.com/vercel/geist-font), by the Geist Project Authors, used under the SIL Open Font License 1.1. Each is one variable font file (weights 100 to 900) kept in [`site/src/fonts/`](../site/src/fonts) with the licence beside it, and served by each site itself, with the licence published beside them as `/fonts/OFL.txt`. Nothing is fetched from another site (below).

They are set once as two custom properties: `--font-sans` (Geist, then the reader's system faces) for reading, and `--font-mono` (Geist Mono, then the system's monospace faces) for labels, code, numbers and commit ids. The stylesheet's `@font-face` rules say `font-display: swap`, so words show at once in a system face and change to Geist when it has loaded; a browser that cannot load it keeps the system face. The build writes the fonts' published names, which carry a fingerprint, into the stylesheet, and a test pins each file's SHA-256, so neither can change without anybody noticing. To change a font, replace its file, update its fingerprint in `tests/test_site.py`, and keep its licence beside it.

- **Display** (the home pages' opening heading): 40 to 88 px, semibold, tight tracking, sentence case with a full stop.
- **Section headings**: 28 to 44 px, semibold, also with a full stop on the home pages. A guide's headings have none, because they are the guide's own.
- **Body**: 16 to 20 px, line height about 1.55 (1.65 in a guide), at most about 34 em wide.
- **Labels**: the mono face, 12 to 13 px, in capitals, tracked. A label names a thing; it never carries a sentence.

## Space and layout

- The page is at most 1240 px wide, with a gutter of 32 px on a wide screen and 16 px on a narrow one.
- Sections are separated by a hairline and generous space (64 to 112 px), not by boxes or backgrounds. A section that is itself an instrument (the floor, the form) may sit on the panel colour.
- A guide is three columns on a wide screen: the menu of guides, the article (at most 720 px), and "on this page". Narrower, "on this page" folds into the top of the article; narrower still, the menu folds too, above the article.
- Nothing makes the page scroll sideways, down to 360 px. A wide table or a long line of code scrolls inside its own box.
- Every link, button and field can be reached by keyboard and shows an amber outline when it is. Every button, form field, link in the header and footer, and link in a guide's menu or contents is at least 44 px tall; a link inside a sentence is as tall as its line. The one thing that moves is the clip of the floor at the top of the .org home; whoever asks for less motion ("reduce motion") is shown its still instead, and the stylesheet switches any animation off when it is asked.

## Components

- **Buttons.** The primary action is amber with dark words. A page has one primary action, though it may be offered twice when both lead to the same place (the .com has it in the header and in the opening). Every other button is quiet: an outline and the text colour.
- **A ruled entry.** A hairline above, then a label, a title and a few words. Used for lists of things: what you need, ways to help, what you would get, the guides.
- **A panel.** The panel ground, a thin edge and small rounded corners. Kept for instruments: the floor (the clip and the pictures, each in a frame with its name above), terminals, the form.
- **A terminal.** A panel with the name "Terminal" in a label and commands in the mono face, each prompt in amber. Code from a guide is a plain panel, since it is not always a command.
- **A note.** A dark amber ground and edge with a small amber square: something to notice before going on. In a guide, a quoted block (`>`) is drawn as a note.
- **A table.** No outer box: labels in mono capitals over a strong rule, rows divided by faint ones, the first column in the text colour. It scrolls in its own box when it is too wide.
- **The form.** A panel on the floor colour, each label above its field, fields on the panel colour with a steel edge that turns amber when focused. The answer after sending says what happened in words, with a green square and edge when the message was sent and a red outline when it was not.
- **The change marker.** A small square, the same four ways everywhere:
  - waiting: an outline in the quiet colour;
  - in work: filled amber;
  - passed: filled green;
  - sent back: a red outline.

  A round lamp is used for something live (the hosted floor example's address).

## Pictures

### The stations

Each of the six stations a change passes or can pass (hoppers, your tests, the independent review, the release gate, the watch and the record) is shown by one icon, all from one set: [Phosphor](https://phosphoricons.com), thin weight, used under the MIT licence. Its notice is kept beside them as [`site/src/art/LICENSE-phosphor.txt`](../site/src/art/LICENSE-phosphor.txt), as that licence asks; it is not published on the sites.

| Station | Icon |
|---|---|
| Hoppers | Funnel |
| Your tests | Test tube |
| Independent review | Magnifying glass |
| Release gate | Traffic signal |
| The watch | Pulse |
| The record | Scroll |

On the .org home each icon is about 88 px square, in brass, left-aligned above its label, title and words, with a hairline above the entry and nothing behind it. Three sit side by side on a wide screen, and they stack on a narrow one.

### Replacing a station icon

Each icon is one file in [`site/src/art/`](../site/src/art): `hopper`, `tests`, `review`, `gate`, `watch` and `record`. To replace one, replace its file and build.

- Take the replacement from the same set and weight, so the six still look like one family. Phosphor's files say `fill="currentColor"`; the pages show each file through `<img>`, where that colour cannot reach it, so write the brass in: `fill="#C8A15A"`. Leave the drawing itself as it is.
- The file may be an SVG or a PNG (`gate.svg` or `gate.png`, never both). Changing the kind is changing the file and nothing else; another kind would need its type added to `hosting/aws_site.py` first. A square picture fits best.
- An SVG must be a plain picture. The builder refuses one with a script, a style, any `href` (however it is prefixed), an event handler, an animation (`<set>`, `<animate>` and the rest), `<use>`, `<foreignObject>`, an embedded image or other content, a document type or entity, or anything fetched from a web address. It checks the site's icon, `site/src/favicon.svg`, the same way. It should say its `width` and `height`, or at least its `viewBox`.
- The words that say what each icon shows, for whoever cannot see it, are in `ART` in [`site/build.py`](../site/build.py). Keep them short and honest ("A funnel."), and change them if the new picture shows something else.
- If an icon comes from another set, keep that set's licence notice beside it too, name it in `ART_NOTICES` in `site/build.py` so the builder lets it stay without publishing it, and credit the set here.

Each icon is published with a fingerprint in its name, so a new one is seen at once and an old one can be cached for a year.

### The floor at the top of the .org

The .org home opens with the real thing: the factory app's floor, recorded running (the clip, below), as wide as the page and under the opening words, so that whoever arrives sees the product working before reading further. It replaced a line drawn for the site. The sites draw no pictures of the product of their own now: what they show of the floor is the app's own drawing, of a made-up project, and says so. Should a drawing ever be needed again:

- **Draw** flat and front-on, like a schematic, with one line weight, square corners on work, and round shapes only for lamps.
- **Never** draw crates with planks, chimneys, robots, hard hats, hazard stripes or faces, use colour without a state or gradients, or show anything not true of the product.
- **Never** say anything by colour alone: every state shown in colour is in words too.

## The app's Control room theme

The factory app's floor has a theme called Control room, in these colours, for whoever runs a floor or chooses it for themselves. The app keeps its own rules for themes, and its own list of colours, in [Themes](THEMES.md): a theme changes how the floor looks, never what it means.

The app also has a theme of its own, Transit, light and dark following the device, which draws the floor as a transit map and is set in Inter and IBM Plex Mono. Those two fonts are the app's own files, served by the app itself, never fetched from elsewhere, as the sites' Geist is; [Themes](THEMES.md#fonts) says where they came from and how they are pinned. The sites keep the Control Room look and their station icons. They also carry pictures of the floor in its Transit look, light and dark: real screenshots of the app drawing a made-up project, made by [`site/pictures.py`](../site/pictures.py) ([how](SITES.md#the-pictures-of-the-floor)). On the .org the light one is also its poster, at the top of the home page: whoever has not asked for less motion sees, in its place, a short, silent, looping recording of the app replaying that project's morning, made by [`site/clip.py`](../site/clip.py) ([how](SITES.md#the-clip-of-the-floor)). Whoever has asked for less motion sees the still, and the clip is never fetched for them. It is the one moving thing on the sites; it has no controls, and starts again by itself every fifteen seconds or so.

## Nothing from elsewhere

The sites load nothing from any other site: no fonts, scripts, images or stylesheets. Their Content-Security-Policy (`hosting/aws_site.py`) lets a page load only its own stylesheet, its own script, its own images and its own fonts (`font-src 'self'`), and refuses any style or script written into the page. So:

- every style lives in `site/src/style.css`, as a class; a page never carries a `style` attribute or a `<style>` block;
- a picture written into a page (the brand mark) uses only SVG attributes such as `fill` and `stroke`, never `style`;
- the fonts are the sites' own files, named in the stylesheet's `@font-face` rules, never a link to a font service.

This keeps the pages fast, keeps them working when another site is down, and means nobody else learns who reads them.
