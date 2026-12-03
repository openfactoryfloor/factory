"""The sites' drawings, drawn as the factory app draws its floor (factory/app_page.html): the same belts, rollers,
stations with a window and a name plate, crates, funnels, barrier gates and the bin, in the same colours.

Every drawing is plain SVG coloured only by class names, which the sites' one stylesheet gives the app's colours
in light and in dark. No drawing carries a style of its own (the sites' Content-Security-Policy would refuse it),
a script, or anything from elsewhere. Each says what it shows, for whoever cannot see it (`role="img"`, a title
and a description).
"""
from __future__ import annotations

import html

BT = 22                                                  # how thick a belt is, as in the app


class Svg:
    def __init__(self, width: int, height: int, title: str, desc: str, ident: str, cls: str = "drawing"):
        self.width, self.height, self.title, self.desc, self.ident, self.cls, self.parts = width, height, title, desc, ident, cls, []

    def add(self, *parts: str) -> "Svg":
        self.parts.extend(p for p in parts if p)
        return self

    def __str__(self) -> str:
        t, d = f"{self.ident}-title", f"{self.ident}-desc"
        return (f'<svg class="{self.cls}" viewBox="0 0 {self.width} {self.height}" role="img" aria-labelledby="{t} {d}" xmlns="http://www.w3.org/2000/svg">'
                f'<title id="{t}">{html.escape(self.title)}</title><desc id="{d}">{html.escape(self.desc)}</desc>'
                + "".join(self.parts) + "</svg>")


def n(v: float) -> str:
    return f"{v:.1f}".rstrip("0").rstrip(".")


def rect(cls: str, x, y, w, h, rx=0) -> str:
    return f'<rect class="{cls}" x="{n(x)}" y="{n(y)}" width="{n(w)}" height="{n(h)}"' + (f' rx="{n(rx)}"' if rx else "") + "/>"


def line(cls: str, x1, y1, x2, y2) -> str:
    return f'<line class="{cls}" x1="{n(x1)}" y1="{n(y1)}" x2="{n(x2)}" y2="{n(y2)}"/>'


def text(cls: str, x, y, words: str, anchor: str = "middle") -> str:
    return f'<text class="{cls}" x="{n(x)}" y="{n(y)}" text-anchor="{anchor}">{html.escape(words)}</text>'


def poly(cls: str, points) -> str:
    return f'<polygon class="{cls}" points="{" ".join(f"{n(x)},{n(y)}" for x, y in points)}"/>'


def path(cls: str, d: str) -> str:
    return f'<path class="{cls}" d="{d}"/>'


def circle(cls: str, cx, cy, r) -> str:
    return f'<circle class="{cls}" cx="{n(cx)}" cy="{n(cy)}" r="{n(r)}"/>'


def plate(x, y, words: str, size: float = 11) -> str:
    """A name plate: dark, with the name in capitals, as over every station in the app."""
    w = max(48, len(words) * size * 0.69 + 16)
    h = size + 8
    return rect("plate", x - w / 2, y, w, h, 3) + text("plate-text" + (" big" if size > 11 else ""), x, y + h - 5.5, words.upper())


def belt(x1, y1, x2, y2, cls: str = "") -> str:
    """A conveyor, level or upright, with its dashed centre line moving the way the work goes."""
    level = abs(y2 - y1) < 1
    x, y = min(x1, x2), min(y1, y2)
    body = rect("belt" + (" " + cls if cls else ""), x if level else x1, y1 if level else y, abs(x2 - x1) if level else BT, BT if level else abs(y2 - y1), 6)
    if level:
        step = 8 if x2 > x1 else -8
        run = line("run", x1 + step, y1 + BT / 2, x2 - step, y1 + BT / 2)
    else:
        step = 8 if y2 > y1 else -8
        run = line("run", x1 + BT / 2, y1 + step, x1 + BT / 2, y2 - step)
    return body + run


def rollers(x1, x2, y) -> str:
    """The rollers under a belt, and its legs to the floor."""
    out = []
    for x in range(int(x1) + 14, int(x2) - 6, 46):
        out.append(circle("roller", x, y + BT + 5, 4))
    return "".join(out)


def station(x, y, w, name: str, under: str = "", lamp: str = "go", top: int = 92, size: float = 11) -> str:
    """A station the belt runs through: its name at the top, a window where the work is looked at, a lamp, and
    under the belt what it does."""
    return (rect("steel", x - w / 2, y - top, w, top, 6) + rect("glass", x - w / 2 + 6, y - 36, w - 12, 30, 4)
            + rect("steel-light", x - w / 2, y + BT, w, 28 if under else 10, 5)
            + (plate(x, y - top + 7, name, size) if name else "")
            + (text("small on-steel", x, y + BT + 18, under) if under else "")
            + (f'<circle class="lamp {lamp}" cx="{n(x + w / 2 - 12)}" cy="{n(y - top + 40)}" r="6"/>' if lamp else ""))


def crate(x, y, label: str = "", tone: str = "", w: float = 34, h: float = 26) -> str:
    """A change: a crate with its number stencilled on. `tone`: go (passed), wait, stop (sent back)."""
    cls = "crate" + (f" c-{tone}" if tone else "")
    slats = line("slat", x - w / 2 + 3, y - h + 8, x + w / 2 - 3, y - h + 8)
    return f'<g class="{cls}">' + rect("", x - w / 2, y - h, w, h, 2) + slats + (text("", x, y - 5, label) if label else "") + "</g>"


def funnel(x, top, w, neck, name: str, lamp: str = "wait", size: float = 11) -> str:
    """A hopper: a funnel on legs, where requests wait before work starts, with a valve that lets them down."""
    return (line("outline", x - w / 2 + 8, top + 30, x - w / 2 + 8, neck + 30) + line("outline", x + w / 2 - 8, top + 30, x + w / 2 - 8, neck + 30)
            + poly("funnel", [(x - w / 2, top), (x + w / 2, top), (x + 14, neck), (x - 14, neck)])
            + rect("steel-dark", x - w / 2 - 4, top - 7, w + 8, 9, 3) + rect("steel", x - 11, neck, 22, 18)
            + rect(f"lamp {lamp}", x - 17, neck + 12, 34, 8, 3) + plate(x, top - 30, name, size))


def gate(x, y, name: str, up: bool = True, size: float = 11, reach: float = 64) -> str:
    """A barrier gate over a belt: its post, and the arm, up (green, the way is open) or down (red, held)."""
    arm = rect("arm-up" if up else "arm-down", x + 4, (y - 70) if up else (y - 18), 10 if up else reach, reach if up else 10, 3)
    if up:
        arm = rect("arm-up", x + 2, y - 18 - reach, 10, reach, 3)
    return (rect("steel-dark", x - 8, y - 34, 14, 34 + BT + 8, 3) + arm + circle("lamp go" if up else "lamp stop", x - 18, y - 26, 6)
            + plate(x, y - 34 - reach - 4, name, size))


def skip(x, y, w, name: str, size: float = 11) -> str:
    """The bin: a skip on the floor where work lands that the line could not sort."""
    return (poly("skip", [(x - w / 2, y), (x + w / 2, y), (x + w / 2 - 12, y + 48), (x - w / 2 + 12, y + 48)])
            + rect("steel", x - w / 2 - 5, y - 6, w + 10, 8, 3) + plate(x, y + 56, name, size))


def live(x, y, w, h, name: str, size: float = 11) -> str:
    """Where released work arrives: the live system, watched."""
    return rect("livebox", x, y, w, h, 8) + plate(x + w / 2, y - 26, name, size)


def turntable(x, y, r=20) -> str:
    """The sorter: where a merged change is turned onto each release line it feeds."""
    return (f'<g class="turntable">' + circle("", x, y, r) + circle("hub", x, y, 5)
            + path("", f"M{n(x - r + 7)},{n(y)} A{n(r - 7)},{n(r - 7)} 0 0 1 {n(x)},{n(y - r + 7)}") + "</g>")


# The drawings themselves.

FLOOR_TITLE = "A factory floor: how a change travels"
FLOOR_DESC = ("Requests wait in a hopper and drop onto a belt as crates, one crate for each change. The belt carries them through "
              "two stations, the project's own tests and then an independent review. A change sent back rides a red rework belt "
              "round to the start. Accepted changes are merged at the sorter, wait at the release gate, whose barrier lifts when "
              "they may go out without a person, and arrive at the live system, which is watched. Work the line cannot sort "
              "drops into the bin.")


def floor_wide() -> str:
    s = Svg(1000, 344, FLOOR_TITLE, FLOOR_DESC, "floor-wide", "drawing wide")
    y = 190
    s.add(text("zone", 30, 22, "shared belt", "start"), text("zone", 680, 22, "release line", "start"))
    s.add(funnel(86, 72, 104, 150, "hopper"))
    s.add(belt(30, y, 640, y), rollers(30, 640, y))
    s.add(belt(494, y + BT, 494, 290 + BT, "rework"), belt(494 + BT, 290, 110, 290, "rework"), belt(110, 290 + BT, 110, y + BT, "rework"))
    s.add(text("zone", 300, 334, "rework: sent back with reasons", "middle"))
    s.add(station(250, y, 132, "tests", "your own tests"), station(420, y, 132, "review", "independent", lamp="wait"))
    s.add(turntable(600, y + BT / 2), text("small", 600, y - 30, "merge"))
    s.add(belt(640, y, 868, y), rollers(640, 868, y))
    s.add(gate(760, y, "release gate"))
    s.add(live(868, y - 56, 112, 104, "live"), text("small", 924, y + 66, "watched after"))
    s.add(f'<circle class="lamp go" cx="{n(960)}" cy="{n(y - 40)}" r="6"/>')
    s.add(skip(650, 250, 70, "bin"))
    s.add(crate(160, y, "#14"), crate(250, y - 7, "#13", "go"), crate(420, y - 7, "#12", "wait"), crate(530, y, "#11", "go"),
          crate(300, 290 + 2 + BT - 2, "#9", "stop"), crate(712, y, "#10", "go"), crate(912, y + 30, "#8", "go"), crate(650, 284, "?", "", 26, 20))
    return str(s)


def floor_narrow() -> str:
    s = Svg(400, 560, FLOOR_TITLE, FLOOR_DESC, "floor-narrow", "drawing narrow")
    y1, y2 = 168, 420
    s.add(funnel(58, 52, 80, 124, "hopper"))
    s.add(belt(20, y1, 380, y1), rollers(20, 370, y1))
    s.add(station(168, y1, 104, "tests", "your own tests"), station(300, y1, 104, "review", "independent", lamp="wait"))
    s.add(belt(380 - BT, y1, 380 - BT, y2 + BT))
    s.add(belt(256, y1 + BT + 28, 256, 262, "rework"), belt(256 + BT, 262, 70, 262, "rework"), belt(48, 262 + BT, 48, y1 + BT, "rework"))
    s.add(text("zone", 160, 304, "rework", "middle"))
    s.add(belt(380, y2, 132, y2), rollers(140, 370, y2))
    s.add(turntable(328, y2 + BT / 2), text("small", 328, y2 - 28, "merge"))
    s.add(gate(222, y2, "release gate", reach=58))
    s.add(live(20, y2 - 50, 112, 96, "live"), text("small", 76, y2 + 66, "watched after"))
    s.add(f'<circle class="lamp go" cx="{n(116)}" cy="{n(y2 - 34)}" r="6"/>')
    s.add(skip(320, 480, 64, "bin"))
    s.add(crate(110, y1, "#14"), crate(168, y1 - 7, "#13", "go"), crate(300, y1 - 7, "#12", "wait"),
          crate(160, 262 + BT - 2, "#9", "stop"), crate(270, y2, "#10", "go"), crate(76, y2 + 30, "#8", "go"))
    return str(s)


def floor() -> str:
    return floor_wide() + floor_narrow()


def mini(kind: str) -> str:
    """A small drawing of one station, for the list of what the factory does."""
    words = {"tests": ("A test station", "A station with a green lamp: the project's own tests passed."),
             "review": ("A review station", "A station with a crate in its window being looked at, its lamp amber while it waits for a review."),
             "gate": ("A release gate", "A barrier gate over a belt, its arm raised and its lamp green: the way out is open."),
             "watch": ("The live system, watched", "A crate arrived at the live system, with a green lamp that says it is well."),
             "hopper": ("A hopper", "A funnel where requests wait, with an amber valve: each waits for a person's go-ahead."),
             "record": ("The record", "A strip of marks, one for each step a change took: opened, tested, reviewed, merged, released."),
             "app": ("The factory app", "A screen showing a belt with crates on it.")}[kind]
    s = Svg(140, 84, *words, "mini-" + kind, "mini")
    y = 54
    if kind == "tests":
        s.add(belt(4, y, 136, y), station(70, y, 70, "", lamp="go", top=50), crate(70, y - 6, "✓", "go", 24, 20))
    elif kind == "review":
        s.add(belt(4, y, 136, y), station(70, y, 70, "", lamp="wait", top=50), crate(70, y - 6, "#7", "wait", 28, 20))
    elif kind == "gate":
        s.add(belt(4, y, 136, y), rect("steel-dark", 64, y - 30, 12, 30 + BT + 6, 3), rect("arm-up", 66, y - 62, 9, 34, 3), circle("lamp go", 92, y - 38, 6), crate(30, y, "#5", "go", 28, 20))
    elif kind == "watch":
        s.add(belt(4, y, 70, y), rect("livebox", 68, 10, 66, 70, 8), crate(100, y + 2, "#5", "go", 28, 20), circle("lamp go", 120, 24, 6))
    elif kind == "hopper":
        s.add(poly("funnel", [(36, 12), (104, 12), (78, 52), (62, 52)]), rect("steel-dark", 32, 6, 76, 8, 3), rect("steel", 61, 52, 18, 12, 0), rect("lamp wait", 56, 62, 28, 7, 3), belt(4, 70, 136, 70))
    elif kind == "record":
        s.add(line("mark-rule", 12, 42, 128, 42))
        for i, tone in enumerate(("idle", "go", "stop", "go", "go", "go")):
            s.add(circle(f"lamp {tone}", 16 + i * 21.6, 42, 7))
    elif kind == "app":
        s.add(rect("screen", 8, 6, 124, 72, 6), belt(16, 48, 124, 48), crate(40, 48, "", "go", 20, 16), crate(70, 48, "", "wait", 20, 16), crate(100, 48, "", "", 20, 16))
    return str(s)


def hosted() -> str:
    """The .com's drawing: a floor in a building of its own, kept for you, at your own address."""
    s = Svg(440, 260, "A floor of your own, kept for you",
            "A building with a sign over the door that says your floor. Inside it a belt carries crates through a station; "
            "people come in through the door by signing in with GitHub.", "hosted", "drawing hosted")
    s.add(poly("shed", [(30, 96), (220, 30), (410, 96), (410, 236), (30, 236)]), rect("shed-floor", 30, 230, 380, 6, 2))
    s.add(plate(220, 66, "your floor", 12))
    y = 176
    s.add(belt(54, y, 386, y), rollers(54, 386, y), station(190, y, 96, "review", "", lamp="go", top=70), gate(318, y, "gate", reach=40))
    s.add(crate(96, y, "#21"), crate(190, y - 7, "#20", "go"), crate(360, y, "#19", "go"))
    return str(s)


def lost() -> str:
    """For the page that is not there: a crate that came off the end of the belt into the bin."""
    s = Svg(360, 190, "A crate that fell off the belt", "A belt ends, and a crate marked with a question mark has fallen off it into the bin.", "lost", "drawing lost")
    s.add(belt(10, 80, 210, 80), rollers(10, 210, 80), crate(90, 80, "#2", "go"), skip(270, 118, 90, "bin"))
    s.add('<g class="tumble">' + crate(258, 70, "?", "wait") + "</g>")
    return str(s)


def mark() -> str:
    """The small mark beside the name: a crate on a stretch of belt."""
    return ('<svg class="mark" viewBox="0 0 32 32" aria-hidden="true" focusable="false" xmlns="http://www.w3.org/2000/svg">'
            + rect("belt", 1, 21, 30, 8, 3) + line("run", 5, 25, 27, 25) + '<g class="crate">' + rect("", 8, 6, 16, 14, 1.5) + line("slat", 10, 10, 22, 10) + "</g></svg>")


FAVICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
           '<rect x="1" y="21" width="30" height="8" rx="3" fill="#3b3f47"/>'
           '<line x1="5" y1="25" x2="27" y2="25" stroke="#9aa1b0" stroke-width="1.5" stroke-dasharray="4 3"/>'
           '<rect x="8" y="5" width="16" height="15" rx="1.5" fill="#ead9b8" stroke="#9a7b45" stroke-width="1.8"/>'
           '<line x1="10" y1="9.5" x2="22" y2="9.5" stroke="#9a7b45" stroke-width="1.5"/></svg>\n')
