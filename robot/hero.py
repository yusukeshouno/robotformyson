"""お話の主人公を、決まった描き方で描く（似顔絵と同じ考え方）。

AI に場面ごとに動物を描いてもらうと、毎回ちがう顔になり、何の動物か分からないことが多かった。
AI には「どの動物・何色・どんな気持ち・どこにいる」だけを決めてもらい、体はここで描く。
"""
ANIMALS = ("bear", "rabbit", "cat", "dog", "mouse", "pig", "frog", "penguin", "chick", "lion",
           "elephant", "dinosaur", "child")
MOODS = ("happy", "sad", "surprised", "sleepy", "thinking")
SIDES = {"left": 10, "center": 20, "right": 29}
# 動物の、ふつうの色と おなか・口もとの色
_COLORS = {"bear": ("brown", "beige"), "rabbit": ("white", "pink"), "cat": ("orange", "beige"),
           "dog": ("beige", "white"), "mouse": ("gray", "pink"), "pig": ("pink", "white"),
           "frog": ("green", "lightgreen"), "penguin": ("navy", "white"), "chick": ("yellow", "orange"),
           "lion": ("gold", "beige"), "elephant": ("gray", "pink"), "dinosaur": ("green", "yellow"),
           "child": ("skin", "blue")}


def hero_shapes(kind, color=None, hat=None, mood="happy", side="center"):
    """主人公の図形（40×40、足もとが下から4つめ）。知らない種類なら空。"""
    if kind not in _COLORS:
        return []
    base, light = _COLORS[kind]
    c = color if color and kind != "child" else base
    if light == c:
        light = "white" if c != "white" else "pink"
    x = SIDES.get(side, 20)
    S = []

    def add(t, col, **kw):
        S.append(dict(type=t, color=col, **kw))

    hy = 17                                           # 頭の中心
    # --- 頭と体のうしろ（耳・たてがみ・しっぽ）
    if kind in ("bear", "mouse", "lion"):
        r = 4 if kind == "mouse" else 3
        if kind == "lion":
            add("circle", "brown", x=x, y=hy, r=10.5)
        for s in (-1, 1):
            add("circle", c, x=x + s * 6.5, y=hy - 7, r=r)
            add("circle", light, x=x + s * 6.5, y=hy - 7, r=r - 2)
    elif kind == "rabbit":
        for s in (-1, 1):
            add("ellipse", c, x=x + s * 4, y=hy - 11, rx=2, ry=6)
            add("line", light, x=x + s * 4, y=hy - 14, x2=x + s * 4, y2=hy - 8)
    elif kind in ("cat", "pig"):
        for s in (-1, 1):
            add("triangle", c, x=x + s * 8, y=hy - 3, x2=x + s * 7, y2=hy - 11, x3=x + s * 1, y3=hy - 6)
    elif kind == "elephant":
        for s in (-1, 1):
            add("ellipse", c, x=x + s * 9, y=hy, rx=3.5, ry=5)
            add("ellipse", light, x=x + s * 9.5, y=hy, rx=1.5, ry=3)
    elif kind == "frog":
        for s in (-1, 1):
            add("circle", c, x=x + s * 5, y=hy - 7, r=3)
    elif kind == "dinosaur":
        for i, (dx, dy) in enumerate(((-3, -9), (-8, -4), (-9, 3), (-8, 11))):
            add("circle", light, x=x + dx, y=hy + dy, r=1.8)
        add("triangle", c, x=x - 4, y=30, x2=x - 12, y2=35, x3=x - 2, y3=35)
    if kind == "cat":
        add("line", c, x=x + 5, y=33, x2=x + 10, y2=26, width=2)
    # --- 体・手足
    body = light if kind == "child" else c
    for s in (-1, 1):
        add("ellipse", "navy" if kind == "child" else "orange" if kind in ("penguin", "chick") else c,
            x=x + s * 3.5, y=35, rx=2.5, ry=1.5)
        up = mood in ("happy", "surprised")           # うれしい・びっくりは手をあげる
        add("line", body, x=x + s * 5, y=28, x2=x + s * 9, y2=24 if up else 32, width=3)
    add("ellipse", body, x=x, y=30, rx=6, ry=5.5)
    if kind != "child":
        add("ellipse", light, x=x, y=31, rx=3.5, ry=3.5)
    # --- 頭
    add("ellipse", c, x=x, y=hy, rx=9, ry=8)
    if kind == "child":
        add("ellipse", "black", x=x, y=hy - 5, rx=8.5, ry=3.5)
    if kind == "dog":                                  # たれ耳
        for s in (-1, 1):
            add("ellipse", "brown", x=x + s * 8.5, y=hy, rx=2, ry=5)
    if kind == "penguin":
        for s in (-1, 1):
            add("ellipse", light, x=x + s * 3, y=hy + 1.5, rx=4, ry=5)
    # --- 目
    dark = "white" if c in ("black", "navy") and kind != "penguin" else "black"
    for s in (-1, 1):
        ex, ey = x + s * 4, hy - 7 if kind == "frog" else hy - 1
        if mood == "sleepy":
            add("line", dark, x=ex - 1, y=ey + 1, x2=ex + 1, y2=ey + 1)
        else:
            if kind == "frog":
                add("circle", "white", x=ex + s, y=ey, r=1.8)
                ex += s
            add("rect", dark, x=round(ex - .5), y=ey - 1, w=2, h=4 if mood == "surprised" else 3)
            add("dot", "white" if dark == "black" else "black", x=round(ex - .5), y=ey - 1)
        if mood == "sad":
            add("line", "skyblue" if c != "skyblue" else "blue", x=ex, y=ey + 3, x2=ex, y2=ey + 5)
        else:
            add("circle", "pink" if c != "pink" else "red", x=x + s * 6.5, y=hy + 3, r=1)
    # --- 鼻と口
    if kind == "elephant":
        add("line", "navy" if c == "gray" else "gray", x=x, y=hy + 2, x2=x, y2=hy + 10, width=5)
        add("line", c, x=x, y=hy + 2, x2=x, y2=hy + 10, width=3)
        return S + _hat(hat, x, hy)
    if kind in ("chick", "penguin"):
        add("triangle", "orange", x=x - 2, y=hy + 2, x2=x + 2, y2=hy + 2, x3=x, y3=hy + 5)
        return S + _hat(hat, x, hy)
    if kind in ("bear", "dog", "lion"):
        add("ellipse", light, x=x, y=hy + 4, rx=3.5, ry=2.5)
        add("rect", "black", x=x - 1, y=hy + 2, w=3, h=1)
    elif kind == "pig":
        add("ellipse", "red" if c == "pink" else "pink", x=x, y=hy + 2, rx=2.5, ry=1.5)
    elif kind in ("rabbit", "cat", "mouse"):
        add("dot", "red" if light == "pink" or c == "pink" else "pink", x=x, y=hy + 2)
    mouth = "black" if c != "black" else "white"
    if mood == "surprised":
        add("circle", mouth, x=x, y=hy + 5, r=1)
    elif mood == "sad":
        for dx, dy in ((-1, 6), (0, 5), (1, 6)):
            add("dot", mouth, x=x + dx, y=hy + dy)
    elif mood in ("sleepy", "thinking"):
        add("line", mouth, x=x - 1, y=hy + 5, x2=x + 1, y2=hy + 5)
    else:
        for dx, dy in ((-2, 4), (-1, 5), (0, 5), (1, 5), (2, 4)):
            add("dot", mouth, x=x + dx, y=hy + dy)
    return S + _hat(hat, x, hy)


# 場面の背景。(空の色, 図形)
PLACES = {
    "meadow": ("skyblue", [dict(type="circle", color="yellow", x=34, y=5, r=4),
                           dict(type="rect", color="lightgreen", x=0, y=31, w=40, h=9)]),
    "forest": ("lightgreen", [dict(type="rect", color="brown", x=3, y=18, w=3, h=14),
                              dict(type="circle", color="green", x=4, y=12, r=7),
                              dict(type="rect", color="brown", x=34, y=18, w=3, h=14),
                              dict(type="circle", color="green", x=35, y=12, r=7),
                              dict(type="rect", color="green", x=0, y=31, w=40, h=9)]),
    "sea": ("skyblue", [dict(type="circle", color="orange", x=6, y=6, r=4),
                        dict(type="rect", color="blue", x=0, y=20, w=40, h=11),
                        dict(type="rect", color="beige", x=0, y=30, w=40, h=10)]),
    "snow": ("skyblue", [dict(type="rect", color="white", x=0, y=30, w=40, h=10)]
             + [dict(type="dot", color="white", x=x, y=y)
                for x, y in ((3, 4), (9, 12), (15, 3), (22, 8), (28, 2), (35, 10), (38, 20), (2, 22))]),
    "room": ("beige", [dict(type="rect", color="skyblue", x=3, y=4, w=9, h=9),
                       dict(type="rect", color="white", x=7, y=4, w=1, h=9),
                       dict(type="rect", color="white", x=3, y=8, w=9, h=1),
                       dict(type="rect", color="purple", x=0, y=31, w=40, h=9)]),
    "night": ("navy", [dict(type="circle", color="yellow", x=33, y=6, r=4)]
              + [dict(type="dot", color="white", x=x, y=y)
                 for x, y in ((3, 4), (10, 9), (17, 3), (24, 7), (38, 15), (2, 17))]
              + [dict(type="rect", color="green", x=0, y=31, w=40, h=9)]),
    "sky": ("skyblue", [dict(type="ellipse", color="white", x=8, y=7, rx=6, ry=3),
                        dict(type="ellipse", color="white", x=32, y=11, rx=6, ry=3),
                        dict(type="ellipse", color="white", x=20, y=37, rx=22, ry=5)]),
    "town": ("skyblue", [dict(type="rect", color="orange", x=1, y=14, w=10, h=18),
                         dict(type="rect", color="yellow", x=4, y=18, w=3, h=3),
                         dict(type="rect", color="purple", x=29, y=9, w=10, h=23),
                         dict(type="rect", color="yellow", x=32, y=13, w=3, h=3),
                         dict(type="rect", color="gray", x=0, y=31, w=40, h=9)]),
}


def scene(hero, mood, place, thing=()):
    """場面の絵（drawing.Drawing に渡す辞書）。thing: 出てくるもの1つの図形（40×40 いっぱいに描いたもの）。"""
    bg, back = PLACES.get(place, PLACES["meadow"])
    things = [_shrink(s) for s in thing if isinstance(s, dict) and not _is_ground(s)]
    return {"title": "おはなし", "background": bg, "shapes": back + things + hero_shapes(
        hero.get("kind"), hero.get("color"), hero.get("hat"), mood, "left" if things else "center")}


def _is_ground(s):
    return s.get("type") == "rect" and _f(s, "w") >= 34     # 頼んでいない地面や空


def _f(s, k):
    try:
        return float(s.get(k, 0))
    except (TypeError, ValueError):
        return 0.0


def _shrink(s, k=0.5, x0=20, y0=15):
    out = dict(s)
    for key in ("x", "x2", "x3"):
        if key in s:
            out[key] = x0 + _f(s, key) * k
    for key in ("y", "y2", "y3"):
        if key in s:
            out[key] = y0 + _f(s, key) * k
    for key in ("w", "h", "r", "rx", "ry", "width"):
        if key in s:
            out[key] = max(1 if key in ("w", "h", "width") else 0.5, _f(s, key) * k)
    return out


def _hat(color, x, hy):
    if not color or color == "none":
        return []
    return [dict(type="ellipse", color=color, x=x, y=hy - 7, rx=5, ry=3.5),
            dict(type="rect", color=color, x=x - 7, y=hy - 6, w=15, h=2)]
