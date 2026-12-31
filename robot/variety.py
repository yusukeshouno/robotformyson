"""返事のバリエーション：同じ言い方・同じ形の返事がつづかないようにする。

小さなモデルは、会話の履歴にある自分の返事をまねするので、一度「〜だよ！いっしょにあそぼう」と
言うと、ずっとその形になりやすい。そこで1回の返事ごとに

- 今回の返事の形（自分の好みを言う・豆知識・たとえ・じょうだん など）を1つ選んで伝える
  （直前に使った形は選ばない）
- 直前に使った書き出し・文の終わり方・文を見つけて「今回は使わないで」と伝える

この伝言は今回の発話のあとにだけ付け、履歴には残さない。指示の本文を変えないので、
Ollama が読みこみずみの指示を使いまわせて、返事はおそくならない。
"""
import collections
import random
import re

RECENT = 5        # くり返しを調べる、直前の返事の数
MAX_AVOID = 6     # 「使わないで」と伝える言い方の数

# (形の名前, 伝える文, 出やすさ)
MOVES = (
    ("short", "ひとことだけで短く返す", 6),
    ("plain", "聞かれたことだけに、すなおに答える", 5),
    ("opinion", "自分の好みや考えを、理由といっしょに言い切る", 3),
    ("fact", "本当のことの豆知識を1つ、びっくりした感じで教える（自信がなければ感想だけ言う）", 3),
    ("compare", "身近なものにたとえる", 2),
    ("imagine", "「もし〜だったら」と想像をふくらませる", 2),
    ("joke", "ちょっとふざけて、くすっと笑わせる", 2),
    ("feel", "相手の気持ちや言葉を受けとめて、感じたことを言う", 2),
    ("ask", "相手の言ったことについて、くわしく1つだけ聞く", 2),
    ("self", "机の上のロボットならではの、自分の話をする", 1),
)

# くり返しやすい言い方: (見つけ方, 伝える文)。直前の返事で2回以上使っていたら、今回は止める
HABITS = (
    (re.compile(r"(なん|た|る|い)?ん?だ(よ)?ね[！!。]"), "「〜だね」「〜なんだね」と相手の言葉をくり返して受ける"),
    (re.compile(r"とっても|とても"), "「とっても」"),
    (re.compile(r"かな[？?]"), "「〜かな？」で終わる"),
)

_SENT = re.compile(r"[^。！？!?…]+")
_PUNCT = re.compile(r"[\s　、,「」『』ー〜~]")


def phrases(answer):
    """1つの返事から (書き出し, 文の終わり方, 文そのもの) を取り出す。"""
    sents = [s.strip() for s in _SENT.findall(answer or "") if s.strip()]
    heads, tails = [], []
    for s in sents:
        head = re.split(r"[、,\s　]", s)[0]
        heads.append(head if 2 <= len(head) <= 8 else s[:5])
        flat = _PUNCT.sub("", s)
        if len(flat) >= 6:
            tails.append(flat[-5:])
    return heads[:1], tails, [s for s in sents if len(s) >= 4]


class Variety:
    def __init__(self, rng=None):
        self.rng = rng or random.Random()
        self.answers = collections.deque(maxlen=RECENT)
        self.moves = collections.deque(maxlen=3)

    def add(self, answer):
        if answer:
            self.answers.append(answer)

    def avoid(self):
        """今回は使わないでほしい言い方。直前の書き出しと、2回以上使った終わり方・文。"""
        heads, tails, sents = [], collections.Counter(), collections.Counter()
        for a in self.answers:
            h, t, s = phrases(a)
            heads += h
            tails.update(set(t))
            sents.update(set(s))
        out = []
        for x in ([s for s, n in sents.most_common() if n >= 2]
                  + list(reversed(heads))
                  + ["〜" + t for t, n in tails.most_common() if n >= 2]):
            if x not in out:
                out.append(x)
        return out[:MAX_AVOID]

    def habits(self):
        """直前3つの返事のうち2つ以上に出た、くせのある言い方。"""
        last = list(self.answers)[-3:]
        return [text for pat, text in HABITS if sum(bool(pat.search(a)) for a in last) >= 2]

    def pick_move(self):
        pool = [m for m in MOVES if m[0] not in self.moves]
        if self.answers and self.answers[-1].rstrip().endswith(("？", "?")):
            pool = [m for m in pool if m[0] != "ask"]    # 質問ばかりにしない
        name, text, _ = self.rng.choices(pool, [m[2] for m in pool])[0]
        self.moves.append(name)
        return text

    def hint(self):
        """今回の発話のあとに付ける伝言。"""
        lines = ["まず相手の言葉にちゃんと答える。関係ない話は足さない。話に合えば次の形で: " + self.pick_move()]
        avoid = self.avoid()
        if avoid:
            lines.append("さっき使ったので今回は使わない言い方: " + "、".join(f"「{a}」" for a in avoid))
        habits = self.habits()
        if habits:
            lines.append("つづいているので今回はしない話し方: " + "、".join(habits))
        return "（ロボットへの伝言。声に出さない。" + "。".join(lines) + "）"


class Picker:
    """決まった受け答えを、直前と同じにならないように選ぶ。"""

    def __init__(self, rng=None):
        self.rng = rng or random.Random()
        self.last = {}

    def __call__(self, key, options):
        pool = [o for o in options if o != self.last.get(key)] or list(options)
        self.last[key] = self.rng.choice(pool)
        return self.last[key]
