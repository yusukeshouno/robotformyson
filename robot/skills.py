"""できること：イモが会話の中から、自分で機能を選んで使うしくみ。

選び方は2つ。
1. 決まった言い方（「3分たったら おしえて」など）は、AI を待たずにすぐ使う（Skill.direct）。
   Mac につながらないときも動く。
2. それ以外は AI が選ぶ。返事の先頭の気持ちタグ [joy] の代わりに [timer:3分] のように書いてもらう。
   返事と同じ1回の問い合わせで決まるので、ふつうの会話はおそくならない。

新しい機能の足し方: Skill を継承して name・hint・run() を書き、main.py の start_skills で足すだけ。
"""
import re


class Skill:
    name = ""        # タグに書く名前（英小文字）
    hint = ""        # AI への説明。いつ使うか・[name:…] の … に何を書くか

    def direct(self, text):
        """AI に聞かなくても、これを使うと分かる言い方なら、渡す言葉（空でもよい）。ちがえば None。"""
        return None

    def run(self, arg, text, conv):
        """機能を使う。conv._answer(感情, 文) で話す。話した内容を返すと、会話の履歴に残る。

        返事のスレッドで動くので、長くかかることは別のスレッドで。"""
        raise NotImplementedError


class Skills:
    HEAD = ("- あなたには、おしゃべりのほかに「できること」があります。子どもがそれを頼んだときだけ、"
            "気持ちのタグの代わりに次のタグを1つだけ書いて、そこで終わってください（返事の文は書かない）。"
            "頼まれていないとき、話に出てきただけのとき、もう終わったことの話のときは、ふつうに返事をしてください。"
            "ここにないこと（音楽をかける・電気をつける・電話するなど）は、できるふりをせず、できないと言ってください。")

    def __init__(self, skills=()):
        self.items = {s.name: s for s in skills}

    def __bool__(self):
        return bool(self.items)

    def get(self, name):
        return self.items.get(name)

    def prompt(self):
        """AI への指示に足す文。会話のたびに変えない（変わると、読みこみずみの指示が使えなくなる）。"""
        if not self.items:
            return ""
        return "\n".join([self.HEAD] + [f"  - {s.hint}" for s in self.items.values()])

    def _re(self, closed):
        names = "|".join(map(re.escape, self.items))
        end = r"[\]］】]" if closed else r"[^\]］】]*$"
        return re.compile(rf"[\[［【]\s*({names})\s*(?:[:：]\s*([^\]］】]*))?" + end, re.I)

    def find(self, raw):
        """AI の返事の中のタグ → (名前, 渡す言葉, タグの始まり)。なければ None。"""
        m = self._re(True).search(raw) if self.items else None
        return (m.group(1).lower(), (m.group(2) or "").strip(), m.start()) if m else None

    def partial(self, raw):
        """タグを書いている途中なら、その始まりの場所。ちがえば None。"""
        m = self._re(False).search(raw) if self.items else None
        return m.start() if m else None

    def direct(self, text):
        for s in self.items.values():
            arg = s.direct(text)
            if arg is not None:
                return s.name, arg
        return None


class DrawSkill(Skill):
    """お絵かき（drawing.py）。「ねこ かいて」は合言葉でも動く。ここは、それ以外の頼み方のため。"""

    name = "draw"
    hint = ("[draw:描くもの] 絵を描いて見せる。「ねこの絵が見たい」→[draw:ねこ]。"
            "話している子の似顔絵なら [draw:似顔絵]。")

    def run(self, arg, text, conv):
        if any(w in arg for w in ("似顔絵", "にがおえ", "顔", "かお")):
            conv.start_drawing("portrait", None)
        else:
            conv.start_drawing("picture", f"{arg}（{text}）" if arg else text)
        return f"{arg or 'え'}を かくね。"
