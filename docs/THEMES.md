# Themes

How the factory app's floor can look different without meaning anything different, and how to add a theme. [The app](APP.md#themes) says how a floor's own theme is set and how each person chooses theirs.

Since 0.92.0 a theme may also name a **drawing**: one of the drawings of the whole floor that the app itself carries. There are two: the factory (hoppers, belts, stations, crates), which every theme has unless it names another, and the transit map, which the Transit theme names. [Drawings](#drawings) says what a drawing may and may not do.

## The rule

**A theme changes how the floor looks, never what it means.** A theme is colours and fonts, and nothing else:

- The states keep their roles in every theme. Green (`go`) is passed, open, may start by itself. Amber (`wait`) is waiting for a person. Red (`stop`) is sent back, failing, not done. `idle` is a lamp with nothing to say. A theme gives its own shade of each, but never swaps two, never gives two the same shade, and never uses a state's colour for anything that is not that state.
- Colour is one way the floor signals a state, never the only one: since 0.84.2 every green lamp or crate also carries a tick, every red one a cross, and every amber one a hold. Those shapes are drawn by the page in every theme; a theme cannot remove or change them. The state colours are still kept apart from the colours of words. Words written in a state's colour (a bay's label, “Not done”) use that state's **ink** (`go-ink`, `wait-ink`, `stop-ink`): the same colour family, moved only as far as it must be to be read on its ground. Making words readable never moves the signal, and the signal never has to give way for the words.
- Every word, every number on a crate, every shape and what can be clicked are the app's, the same in every theme.
- A theme carries no code: named colours written `#rrggbb`, font names, and at most the name of a drawing the app carries. Nothing in a theme is ever read from a web address, a setting or a browser's storage. A floor's setting and a person's choice name a theme the app ships, and a name the app does not ship is refused (at start for the floor's setting; silently ignored, leaving the floor's own, for what a browser holds).
- The page loads nothing from anywhere else, so a theme names fonts the reader's own machine has, or [the fonts the app ships](#fonts), ending with a generic family (`monospace`, `sans-serif`) so there is always one.

## Where themes live

All of them are in one file, [`factory/themes.json`](../factory/themes.json). Each theme has:

| Field | What it is |
|---|---|
| `name` | Lower-case letters, digits and dashes. What `--theme` and `FACTORY_THEME` take. Never changed once released. |
| `label` | The words a person sees in the page's "Theme" list. |
| `since` | The version of the app it first came with. The hosting tools refuse to set a theme on a floor whose version does not have it. |
| `drawing` | Optional: the drawing the theme puts on, by its name in `drawings` (`transit`). A theme without it has the factory. A name the page does not carry is refused. |
| `fonts` | `sans` (reading) and `mono` (labels and facts), each a list of font names, most wanted first. |
| `light`, `dark` | A colour for every token below, and for every token of its drawing (`drawings`, below). With both, the theme follows the device. With one, that one is used on every device, and it says which it is (`"scheme": "dark"`). |

The first theme is `classic`, with both: it is the page's own colours, that every other theme is put on over, and the look the floor had before there were themes. It was what a floor is when nobody chose another until 0.103.1; since then that is `transit` (`DEFAULT` in `factory/themes.py`). Since 0.84.1 its words in a state's colour have inks of their own (below) and its quiet words are a shade stronger, so that every word can be read; its states (lamps, crates, bays, marks, the key) are exactly as they always were.

The page carries every theme, written into it from `themes.json`:

```
.venv/bin/python -m factory.themes            # writes them into factory/app_page.html
.venv/bin/python -m factory.themes --check    # says whether the page is up to date
```

So the page is the same file whatever theme a floor uses. Classic is the page's own colours; another theme is put on by the `data-theme` attribute on the page's root, which names Transit in the page as it ships. The server changes only the one place that names the floor's own theme, and only when it is not Transit. A person's choice is put on by a few lines in the head of the page, before anything is drawn, from the browser's own storage (`factory.theme`).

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

## Drawings

A drawing is how the whole floor is drawn: where each thing stands on the page and what it looks like. It is code, so it is the app's own: each one is written in the page (`factory/app_page.html`) and released with the app, like everything else the page does. `themes.json` lists them under `drawings`, each with what it is and the tokens it adds; a theme only names one.

| Drawing | What it is | Its own tokens |
|---|---|---|
| `factory` | The floor as it has always been drawn: hoppers, one wide belt, stations with windows and lamps, holding bays, crates. | None: the tokens above. |
| `transit` | The floor as a transit map: the main line from the hoppers to the merge, an interchange, a line for each release line, stations as rings, gates as bars, each change a dot ([the Transit floor](APP.md#the-transit-floor)). | `tr-…`, below. |

**What a drawing may do.** Lay the floor out its own way, from the factory file's shape alone; draw it in its own marks; give colours its own meanings, said in its key; move things in its own way. Transit's colours say which line is which; amber says a person is needed and nothing else; red is the rework loop and nothing else.

**What it may not do.**

- **Say anything the other drawings do not.** Every drawing reads the floor through the same functions: where each change stands now (`liveLayout`) and at each step of the history (`pastLayout`); how each line and its gate stand (`lineState`, which sets the factory's lamps and gate bars, and `lineKind`, which names what the factory's `lineNow` says); the numbers on the hoppers and the bin, now and then (`hopperCount`); and the rows of each place's window (`WINDOWS`, where only the words about the picture differ). A drawing adds its own marks on top of these, never in place of them. So the facts and the counts are the same in every drawing for the same moment. `tests/test_transit.py` runs the page's own functions and holds the Transit map to the factory drawing: every number against where the factory's layouts put each change, now and at every step; each line's state against the factory's lamp and `lineNow`, case by case (held, undone or failed, with and without the changes named; an alert open or not read; nothing to release; a release under way); and each window's rows.
- **Say anything by colour alone.** A state has a mark or words as well as a colour, in every drawing.
- **Leave out what the floor says.** Every place a person can be needed, and everything the factory drawing shows, is shown somewhere (APP.md says where on the Transit map).
- **Be anything but the page's own.** No drawing is loaded or run from a theme, a setting, a web address or a browser's storage.
- **Change what is not the drawing.** The header and its buttons, signing in, the windows a change, a station or a gate opens and what may be decided there, the cost, the history to read, the notices and the unattended band are the page's own, the same in every drawing. A drawing may restyle them only through its tokens.

The Transit drawing's tokens:

| Token | What it is for |
|---|---|
| `tr-panel` | The key's panel. |
| `tr-line-main` | The main line, from the hoppers to the merge. |
| `tr-line-1` … `tr-line-6` | The release lines, in the order the factory file names them; a seventh line takes `tr-line-1` again. Lines that sit side by side stay apart for red-green colour-blind sight (tested), and each line also carries its name on its tag and its stations' labels. |
| `tr-line-ink` | Words on a line's colour: its tag. |
| `tr-quiet-line` | Lines that carry nothing of their own: "no release", the bin's chute. |
| `tr-flow` | The small dots that run along every line the way work moves. |
| `tr-rework-dot` | A change going round the rework loop. |
| `tr-bin`, `tr-bin-ink` | The bin, and the number on it. |
| `tr-board`, `tr-board-ink`, `tr-board-soft`, `tr-board-person` | The "needs a person" board: its ground, the words that matter, quieter words, and words where a person is needed (amber). |

It also uses `floor`, `card`, `ink`, `soft`, `rule`, `accent`, `plate` and `plate-ink` as the page does, `wait` and `wait-ink` for a person needed, and `stop` and `stop-ink` for the rework loop. Its sizes and timings (line widths and dashes, station rings, the least spacing between stations, label boxes, how long a change takes to move, the dashes' pace) are in one place in the page, `TRANSIT`, and the drawing reads every one of them from there (the lines' widths and dashes are set from it, not written again in the styles).

## Fonts

The page loads nothing from anywhere else, so a font a theme names is one the reader's machine has, or one the app ships. The app ships two, for the Transit theme, in [`factory/fonts/`](../factory/fonts), each beside its licence, and serves them itself at `/fonts/NAME` (those two names and no others; the page's policy allows fonts from the app itself, `font-src 'self'`). The page names them in two `@font-face` rules with `font-display: swap`: words show at once in a system face and change when the font has loaded, and a browser that cannot load it keeps the system faces the theme names after it.

| File | Font | From | Version | SHA-256 |
|---|---|---|---|---|
| `InterVariable.woff2` (352,240 bytes) | Inter, upright, variable (weights 100 to 900) | `web/InterVariable.woff2` in `Inter-4.1.zip`, [rsms/inter release v4.1](https://github.com/rsms/inter/releases/tag/v4.1) | 4.1 | `693b77d4f32ee9b8bfc995589b5fad5e99adf2832738661f5402f9978429a8e3` |
| `IBMPlexMono-Variable.woff2` (83,488 bytes) | IBM Plex Mono, upright, variable (weights 100 to 700) | `fonts/complete/woff2/IBM Plex Mono Var-Roman.woff2` in `plex-mono-variable.zip`, [IBM/plex release @ibm/plex-mono-variable@1.0.0](https://github.com/IBM/plex/releases/tag/%40ibm%2Fplex-mono-variable%401.0.0) | 1.0.0 | `ef55d69e81baa6523a9b6e015d746e707bc7e9579f18703a169cb18c36dd567b` |

Both are under the SIL Open Font License 1.1: Inter by the Inter Project Authors (`OFL-Inter.txt`), IBM Plex by IBM Corp., with the Reserved Font Name "Plex" (`OFL-IBMPlexMono.txt`). They are shipped as their projects published them, unmodified; the Plex file is renamed from the archive's `IBM Plex Mono Var-Roman.woff2` to `IBMPlexMono-Variable.woff2` (a file name, not the font's name, which is unchanged). That the hosted floor serves them (the container and the Lambda function copy the whole `factory` directory) is to be confirmed on a hosted floor after release. Each variable file is smaller than the separate weights the drawing uses would be. `tests/test_transit.py` pins each file's SHA-256, so neither can change without anybody noticing: to change one, replace the file, update its fingerprint there and in this table, and keep its licence beside it.

## Adding a theme

1. Add it to `themes.json`, after the others: a new `name`, a `label`, `since` set to the version it will be released in, both font stacks, and a colour for every token in `light`, `dark` or both. Every token, and nothing else: a token left out or one the app does not have is refused.
2. Run `.venv/bin/python -m factory.themes` from the top of your clone, with the environment made as [the README](../README.md) says for running the tests.
3. Run the tests. `tests/test_themes.py` holds every theme to these rules:
   - **Words can be read.** Every place the page puts words on a ground (words on the page and in windows, quiet words, a station's words on steel, each kind of crate's number, name plates, links, the main button, bay labels, notices, the chosen row of the history) is at least 4.5 to 1, in every theme and in each of its light and dark sets. Classic too, since 0.84.1: before that it had three places just under, which its inks and a stronger `soft` mended without changing a state's colour.
   - **States keep their meaning.** `go` is a green, `wait` an amber and `stop` a red, each clearly coloured, and each one's ink is in the same family; `idle` has almost no colour; no two of them are near the same colour; and a plain crate never looks like a crate in a state.
   - **States stay apart for colour-blind sight.** Seen as with protanopia and deuteranopia (simulated with the full-severity matrices of Machado, Oliveira and Fernandes, 2009, on linear sRGB), the states of each theme are at least as far apart as they are now (for classic, as they were in 0.84.0), so no change can quietly bring them closer. Control-room's `go` and `stop` are already close for deuteranopia; that is held where it is, not made worse, and is worth improving.
   - **Words in a state's colour use its ink.** No text on the page is set in `go`, `wait` or `stop` themselves.
   - **Nothing but colours, fonts and the name of a drawing.** A colour is `#rrggbb` in lower case; a font is a name of letters, digits, spaces and dashes; a drawing is one the page carries; a theme has no other fields.
   - **Classic is the look the floor always had**, but for its inks and its quiet words, and the page holds what `themes.json` says.
4. Look at it: on a wide window and a narrow one, with a floor that has work on it, and with a window open. Check that crates, belts, plates, lamps, bays and every label read well, and that outlines do not disappear against the floor.

A new theme needs a new version of the app. A floor on an older version does not have it, and the hosting tools say so rather than set it.

## What comes later

Themes were the first step; a theme that names a drawing the app carries (Transit, 0.92.0) is the second. Still to come:

- **Skins from the community**: shared, checked, and chosen the same way, still by a name the app knows and never by code from elsewhere. A drawing that came from elsewhere would have to be plain data the page draws (pictures checked as strictly as the sites' station icons), never code.

Whatever they add, the rule above stays: a skin changes how the floor looks, never what it means.
