# Themes

How the factory app's floor can look different without meaning anything different, and how to add a theme. [The app](APP.md#themes) says how a floor's own theme is set and how each person chooses theirs.

## The rule

**A theme changes how the floor looks, never what it means.** A theme is colours and fonts, and nothing else:

- The states keep their roles in every theme. Green (`go`) is passed, open, may start by itself. Amber (`wait`) is waiting for a person. Red (`stop`) is sent back, failing, not done. `idle` is a lamp with nothing to say. A theme gives its own shade of each, but never swaps two, never gives two the same shade, and never uses a state's colour for anything that is not that state.
- Colour is one way the floor signals a state, never the only one: since 0.84.2 every green lamp or crate also carries a tick, every red one a cross, and every amber one a hold. Those shapes are drawn by the page in every theme; a theme cannot remove or change them. The state colours are still kept apart from the colours of words. Words written in a state's colour (a bay's label, “Not done”) use that state's **ink** (`go-ink`, `wait-ink`, `stop-ink`): the same colour family, moved only as far as it must be to be read on its ground. Making words readable never moves the signal, and the signal never has to give way for the words.
- Every word, every number on a crate, every shape and what can be clicked are the app's, the same in every theme.
- A theme carries no code: named colours written `#rrggbb`, and font names. Nothing in a theme is ever read from a web address, a setting or a browser's storage. A floor's setting and a person's choice name a theme the app ships, and a name the app does not ship is refused (at start for the floor's setting; silently ignored, leaving the floor's own, for what a browser holds).
- The page loads nothing from anywhere else, so a theme names fonts the reader's own machine has, ending with a generic family (`monospace`, `sans-serif`) so there is always one.

## Where themes live

All of them are in one file, [`factory/themes.json`](../factory/themes.json). Each theme has:

| Field | What it is |
|---|---|
| `name` | Lower-case letters, digits and dashes. What `--theme` and `FACTORY_THEME` take. Never changed once released. |
| `label` | The words a person sees in the page's "Theme" list. |
| `since` | The version of the app it first came with. The hosting tools refuse to set a theme on a floor whose version does not have it. |
| `fonts` | `sans` (reading) and `mono` (labels and facts), each a list of font names, most wanted first. |
| `light`, `dark` | A colour for every token below. With both, the theme follows the device. With one, that one is used on every device, and it says which it is (`"scheme": "dark"`). |

The first theme is `classic`, with both: it is what a floor is when nobody chose another, and it is the look the floor had before there were themes. Since 0.84.1 its words in a state's colour have inks of their own (below) and its quiet words are a shade stronger, so that every word can be read; its states (lamps, crates, bays, marks, the key) are exactly as they always were.

The page carries every theme, written into it from `themes.json`:

```
.venv/bin/python -m factory.themes            # writes them into factory/app_page.html
.venv/bin/python -m factory.themes --check    # says whether the page is up to date
```

So the page is the same file whatever theme a floor uses. Classic is the page's own colours; another theme is put on by the `data-theme` attribute on the page's root. The server changes only the one place that names the floor's own theme, and only when it is not classic. A person's choice is put on by a few lines in the head of the page, before anything is drawn, from the browser's own storage (`factory.theme`).

## The tokens

| Token | What it is for |
|---|---|
| `floor` | The page's ground, and what the drawing stands on. |
| `card` | Windows, panels, the history bar, buttons and the inside of an empty crate. |
| `ink` | Words and numbers that matter: titles, counts, the words in a window. |
| `soft` | Quieter words: labels, times, the key, small print on the drawing. |
| `rule` | Thin lines round panels and between rows. |
| `steel` | The machines' bodies: stations, hopper necks, the bin's rim. |
| `steel-dark` | The machines' edges: outlines, legs, lamp rims, the bin itself. |
| `steel-light` | Rollers, hoppers' funnels, and the strip under a station that says what it does. |
| `belt` | The conveyor belts. |
| `belt-mark` | The moving centre line on a belt. |
| `on-steel` | Words on `steel-light`: what a station does. |
| `crate` | A change on its way: a plain crate. Never the colour of a state. |
| `crate-edge` | A plain crate's edge. |
| `crate-ink` | The number on a plain crate, and on one that needs a person. |
| `crate-state-ink` | The number on a crate that passed or was sent back. |
| `go` | Green: passed, open, may start by itself. |
| `wait` | Amber: needs a person, waiting. |
| `stop` | Red: sent back, failing, not done. |
| `go-ink` | Words written in the green of `go`: a passing bay's label. Green, and readable on its ground. |
| `wait-ink` | Words written in the amber of `wait`: a waiting bay's label. Amber, and readable on its ground. |
| `stop-ink` | Words written in the red of `stop`: a sent-back bay's label, the rework loop's words, “undone: needs a person”, “Not done”, the unattended band's label. Red, and readable on its ground. |
| `idle` | A lamp with nothing to say. No colour of a state. |
| `mark-ink` | The tick, cross or hold drawn on a small go, stop or wait disc: the verdict over a crate, and every lamp. (The mark a resting crate carries where its "#" would be is drawn in its number's colour.) |
| `plate` | Name plates: the name on a hopper, a station, a line. |
| `plate-ink` | The words on a name plate. |
| `accent` | Links, keyboard focus, the row chosen in the history, station windows' tint and the cost chart. Never a state. |

The page mixes some of these where it needs a tone between two (a crate that needs a person is `wait` mixed into `card`; a waiting bay's label is `wait-ink` mixed into `ink`), the same way in every theme. The dark shade behind open windows and their shadow are plain black, see-through, in every theme.

## Adding a theme

1. Add it to `themes.json`, after the others: a new `name`, a `label`, `since` set to the version it will be released in, both font stacks, and a colour for every token in `light`, `dark` or both. Every token, and nothing else: a token left out or one the app does not have is refused.
2. Run `.venv/bin/python -m factory.themes` from the top of your clone, with the environment made as [the README](../README.md) says for running the tests.
3. Run the tests. `tests/test_themes.py` holds every theme to these rules:
   - **Words can be read.** Every place the page puts words on a ground (words on the page and in windows, quiet words, a station's words on steel, each kind of crate's number, name plates, links, the main button, bay labels, notices, the chosen row of the history) is at least 4.5 to 1, in every theme and in each of its light and dark sets. Classic too, since 0.84.1: before that it had three places just under, which its inks and a stronger `soft` mended without changing a state's colour.
   - **States keep their meaning.** `go` is a green, `wait` an amber and `stop` a red, each clearly coloured, and each one's ink is in the same family; `idle` has almost no colour; no two of them are near the same colour; and a plain crate never looks like a crate in a state.
   - **States stay apart for colour-blind sight.** Seen as with protanopia and deuteranopia (simulated with the full-severity matrices of Machado, Oliveira and Fernandes, 2009, on linear sRGB), the states of each theme are at least as far apart as they are now (for classic, as they were in 0.84.0), so no change can quietly bring them closer. Control-room's `go` and `stop` are already close for deuteranopia; that is held where it is, not made worse, and is worth improving.
   - **Words in a state's colour use its ink.** No text on the page is set in `go`, `wait` or `stop` themselves.
   - **Nothing but colours and fonts.** A colour is `#rrggbb` in lower case; a font is a name of letters, digits, spaces and dashes; a theme has no other fields.
   - **Classic is the look the floor always had**, but for its inks and its quiet words, and the page holds what `themes.json` says.
4. Look at it: on a wide window and a narrow one, with a floor that has work on it, and with a window open. Check that crates, belts, plates, lamps, bays and every label read well, and that outlines do not disappear against the floor.

A new theme needs a new version of the app. A floor on an older version does not have it, and the hosting tools say so rather than set it.

## What comes later

Themes are the first of three steps. The next two, not built yet, are expected to be:

- **Skins**: a theme that may also replace the drawings of hoppers, belts and stations, as plain pictures in the same strict way the sites' station icons are checked (no script, nothing fetched). A skin would be a theme with more fields, so `themes.json` keeps each theme a plain object with a name, a label and named tokens, ready to be extended.
- **Skins from the community**: shared, checked, and chosen the same way, still by a name the app knows and never by code from elsewhere.

Whatever they add, the rule above stays: a skin changes how the floor looks, never what it means.
