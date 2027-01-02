"""タイマー：「3分たったら おしえて」。時間になったら、音と声と顔で知らせる。

数えるのは Pi の時計だけなので軽く、Mac につながらなくても動く。電源を切ると消える。
"""
import re
import threading
import time
import unicodedata

import numpy as np

from .skills import Skill

MAX_SECONDS = 3 * 3600
_KANJI = {c: i for i, c in enumerate("〇一二三四五六七八九")}
# ひらがなで聞き取られたとき。長いものから
_KANA = (("じゅうごふん", "15分"), ("じゅうごびょう", "15秒"), ("さんじゅっぷん", "30分"),
         ("さんじゅうびょう", "30秒"), ("にじゅっぷん", "20分"), ("にじゅうびょう", "20秒"),
         ("じゅっぷん", "10分"), ("じっぷん", "10分"), ("じゅうびょう", "10秒"),
         ("いっぷん", "1分"), ("にふん", "2分"), ("さんぷん", "3分"), ("よんぷん", "4分"),
         ("ごふん", "5分"), ("ろっぷん", "6分"), ("ななふん", "7分"), ("はっぷん", "8分"),
         ("はちふん", "8分"), ("きゅうふん", "9分"), ("いちじかん", "1時間"), ("にじかん", "2時間"),
         ("さんじかん", "3時間"))
_NUM = r"(\d+|[〇一二三四五六七八九十]+)"
_DUR = re.compile(rf"(?:{_NUM}時間(半)?)?(?:{_NUM}分(半)?)?(?:{_NUM}秒)?")

_TELL = r"(おしえ|教え|よんで|呼んで|しらせ|知らせ|いって|言って|おこして|起こして|ならして|鳴らして)"
_START = re.compile(rf"タイマー|(はか|計|測)(って|りたい)|(たったら|経ったら|あとに?|後に?|したら){'.{0,4}'}{_TELL}")
_CANCEL = re.compile(r"(とめ|止め|やめ|けし|消し|キャンセル|ストップ|おわり|いらない|なし)")
_LEFT = re.compile(r"(あと|のこり|残り).{0,3}(なんぷん|何分|なんびょう|何秒|どのくらい|どれくらい|どれぐらい|いくつ)|のこり|残り")


def _tidy(text):
    t = re.sub(r"[\s、。]", "", unicodedata.normalize("NFKC", text or ""))
    for kana, num in _KANA:
        t = t.replace(kana, num)
    return re.sub(r"(?<=\d)(ふん|ぷん)", "分", re.sub(r"(?<=\d)びょう", "秒", re.sub(r"(?<=\d)じかん", "時間", t)))


def _number(s):
    if s is None:
        return 0
    if s.isdigit():
        return int(s)
    if "十" in s:
        a, _, b = s.partition("十")
        return (_KANJI.get(a, 1) if a else 1) * 10 + (_KANJI.get(b, 0) if b else 0)
    return int("".join(str(_KANJI[c]) for c in s))


def durations(text):
    """文の中の長さ（秒）を、出てきた順に。「1分半」は 90、「7時」は長さではないので数えない。"""
    out = []
    for m in _DUR.finditer(_tidy(text)):
        if m.group(0):
            h, hh, mi, mh, s = m.groups()
            sec = _number(h) * 3600 + bool(hh) * 1800 + _number(mi) * 60 + bool(mh) * 30 + _number(s)
            if sec > 0:
                out.append(sec)
    return out


def spoken(seconds):
    """90 → 「1分30秒」。"""
    s = int(round(seconds))
    h, m, s = s // 3600, s % 3600 // 60, s % 60
    return "".join(f"{n}{u}" for n, u in ((h, "時間"), (m, "分"), (s, "秒")) if n) or "0秒"


def chime(rate=24000):
    """ピピピッ、ピピピッ（int16 の音, サンプリング周波数）。"""
    def tone(freq, sec):
        t = np.arange(int(rate * sec)) / rate
        edge = np.minimum(1, np.minimum(t, sec - t) / 0.01)   # 端をなめらかに（プツッと鳴らないように）
        return np.sin(2 * np.pi * freq * t) * edge
    rest = np.zeros(int(rate * 0.07))
    pips = np.concatenate([tone(1319, 0.09), rest] * 3 + [np.zeros(int(rate * 0.2))])
    return (np.concatenate([pips, pips]) * 0.35 * 32767).astype(np.int16), rate


class Timer(Skill):
    name = "timer"
    hint = ("[timer:長さ] 時間をはかって、たったら知らせる。「3分たったら教えて」→[timer:3分]。"
            "「歯みがきの時間はかって」のように長さがなければ [timer:?]。"
            "止めてと言われたら [timer:やめる]、あと何分か聞かれたら [timer:のこり]。")

    RINGS = 3            # 知らせる回数（だれかが話したら、そこで終わり）
    RING_EVERY = 10.0
    ASK_WAIT = 30.0      # 「なんぷん？」と聞いたあと、長さだけの答えを待つ秒数

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.end = None          # 時間になる時刻
        self.length = 0
        self.ask_until = -1e9
        self.rings, self.next_ring = 0, 0.0

    @property
    def active(self):
        return self.end is not None

    def left(self):
        end = self.end
        return max(0.0, end - self.clock()) if end is not None else 0.0

    def direct(self, text):
        t = _tidy(text)
        if self.active and "タイマー" in t and _CANCEL.search(t):
            return "やめる"
        if self.active and _LEFT.search(t) and len(t) < 20:
            return "のこり"
        found = durations(text)
        if len(found) == 1 and (self.clock() < self.ask_until and len(t) < 15 or _START.search(t)):
            return spoken(found[0])
        return None

    def run(self, arg, text, conv):
        self.ask_until = -1e9
        if _CANCEL.search(arg):
            on, self.end = self.active, None
            return self._say(conv, "neutral", "タイマーを とめたよ。" if on else "いまは タイマーを つかってないよ。")
        if "のこり" in arg or "残り" in arg:
            if not self.active:
                return self._say(conv, "neutral", "いまは タイマーを つかってないよ。")
            sec = self.left()
            sec = sec if sec < 60 else round(sec / 10) * 10   # こまかすぎると聞きとりにくい
            return self._say(conv, "joy", f"あと {spoken(max(1, sec))}だよ。")
        # 長さは、子どもが言った数を信じる（AI の写しまちがいを防ぐ）。言いなおしなどで2つ以上なら AI の答え
        said, asked = durations(text), durations(arg)
        sec = said[0] if len(said) == 1 else (asked or said or [None])[-1]
        if sec is None:
            self.ask_until = self.clock() + self.ASK_WAIT
            return self._say(conv, "joy", "いいよ！ なんぷん はかる？")
        if sec > MAX_SECONDS:
            return self._say(conv, "confused", "そんなに ながくは はかれないんだ。3時間までだよ。")
        again = self.active
        with self.lock:
            self.length, self.rings = sec, 0
            self.end = self.clock() + sec
        out = self._say(conv, "joy", f"{'じゃあ ' if again else ''}{spoken(sec)} はかるね。よーい、スタート！")
        with self.lock:   # 話しおわった「スタート！」から数える
            if self.end is not None:
                self.end = self.clock() + sec
        return out

    @staticmethod
    def _say(conv, emotion, text):
        conv._answer(emotion, text)
        return text

    def heard(self):
        """だれかが話しかけた: もう気づいたので、くり返し知らせるのをやめる。"""
        self.rings = 0

    def poll(self):
        """毎コマ呼ぶ。知らせるときだけ、言う言葉を返す。"""
        now = self.clock()
        with self.lock:
            if self.end is not None and now >= self.end:
                self.end = None
                self.rings, self.next_ring = self.RINGS, now
            if self.rings <= 0 or now < self.next_ring:
                return None
            self.rings -= 1
            self.next_ring = now + self.RING_EVERY
            return f"{spoken(self.length)} たったよ！"


class TimerBadge:
    """画面の右下に、のこり時間を 2:59 のように出す。1秒に1回だけ描きなおす。"""

    def __init__(self, width):
        import pygame
        from .caption import PIXEL_SIZE, find_font
        pygame.font.init()
        self.scale = max(2, width // 180)
        path = find_font()
        self.font = pygame.font.Font(path, PIXEL_SIZE) if path else None
        self._text, self._img = None, None

    def draw(self, canvas, seconds):
        if not self.font:
            return
        import pygame
        s = int(np.ceil(seconds))
        text = f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"
        if text != self._text:
            img = self.font.render(text, False, (255, 220, 60), (17, 20, 33))
            self._img = pygame.transform.scale(img, (img.get_width() * self.scale, img.get_height() * self.scale))
            self._text = text
        k = self.scale * 3
        canvas.blit(self._img, (canvas.get_width() - self._img.get_width() - k,
                                canvas.get_height() - self._img.get_height() - k))
