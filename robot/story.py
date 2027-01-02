"""絵つきのお話：お話を1つ考えて、場面ごとに絵を描きながら読み聞かせる。

お話を考えるのは Mac の Ollama。主人公と背景は決まった描き方（hero.py）で、出てくる物だけ、決まった描き方がなければ AI が描く。
物の絵に数秒かかるので、
1枚めを見せて読んでいるあいだに次の絵を考えておき、待ち時間をかくす。
絵が間に合わない・描けないときは、前の絵のまま先を読む（お話は止めない）。
読んでいるあいだの「わあ」「なにこれ」には返事をせず、「やめて」か名前を呼ばれたら終わる。
"""
import queue
import re
import threading
import time

from .conversation import _SENTENCE_RE, clean_for_speech, contains_any, is_called, is_unsafe
from .drawing import Drawing, DrawingShow
from .hero import ANIMALS, MOODS, PLACES, THINGS, known_thing
from .hero import scene as compose
from .skills import Skill

SCENES = 4
COLORS = ("red", "orange", "yellow", "green", "blue", "purple", "pink", "brown", "white", "gray", "black")
SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "hero": {"type": "object", "properties": {
            "kind": {"type": "string", "enum": list(ANIMALS) + ["other"]},
            "look": {"type": "string"},
            "color": {"type": "string", "enum": list(COLORS) + ["normal"]},
            "hat": {"type": "string", "enum": list(COLORS) + ["none"]}},
            "required": ["kind", "look", "color", "hat"]},
        "scenes": {"type": "array", "items": {
            "type": "object",
            "properties": {"text": {"type": "string"},
                           "mood": {"type": "string", "enum": list(MOODS)},
                           "place": {"type": "string", "enum": list(PLACES)},
                           "thing": {"type": "string"}},
            "required": ["text", "mood", "place", "thing"]}},
    },
    "required": ["title", "hero", "scenes"],
}
PROMPT = """小さな子どもに読み聞かせる、短くて楽しいお話を1つ作ってください。

お話のたねになる、子どもの言葉: 「{theme}」（とくに題材がなければ、動物などから自由に）
{before}
- 場面はちょうど {n} つ。はじまり → こまったこと・ふしぎなこと → くふうする → うれしいおわり、の順。
- text は読み上げる文。1場面に2文、1文は25文字くらいまで。やさしい言葉で。ひらがなだけにしたり、言葉のあいだを空白で区切ったりせず、ふつうの漢字まじりで書く（例「くまくんは、森で大きなりんごを見つけました。」）。
- 前の場面とすじが通るように。できごとは1つだけにして、おわりで、こまったことが解決する。書いたら、日本語としておかしくないか見なおす。
- こわい話・けが・死・だれかを仲間はずれにする話にはしない。
- 子どもがまねすると危ないこと（火・刃物・高い所や積んだ物にのぼる・水に入る・ひとりで遠くへ行く・知らない人について行くなど）は出さない。
- 本当にいる人の名前は使わない。
- hero は主人公。kind は動物の種類（乗りものなど、ほかのものなら other）、look は見た目を日本語で短く、color はからだの色（ふつうの色なら normal）、hat はぼうしの色（なければ none）。
- mood はその場面の主人公の気持ち、place は場所（雨がふる場面は rain、にじが出る場面は rainbow）。
- thing はその場面に出てくる、絵にすると分かりやすい物1つの名前を日本語で。できるだけ次から選ぶ: {things}。主人公は書かない。なければ空の文字。
- title は短く。"""
NOTE = ("\n\n答えは次の JSON スキーマに合う JSON だけを書いてください。説明や ``` は書かないでください。\n")

_ASK = re.compile(r"(おはなし|お話)して(よ|ね|ほしい|くれる|ください)?[!?！？]*$|(おはなし|お話|絵本|えほん|ものがたり|物語|昔話|むかしばなし)(を|して|の)?.{0,6}"
                  r"(きかせて|聞かせて|よんで|読んで|つくって|作って)(よ|ね|ほしい|くれる|ください)?[!?！？]*$")
STOP = ("やめて", "やめる", "おしまい", "もういい", "ストップ", "とめて", "おわりにして", "きかない", "聞かない")


class Story(Skill):
    name = "story"
    hint = ("[story:題材] 絵を見せながら、お話を作って読み聞かせる。「くまのお話して」→[story:くま]、"
            "「絵本よんで」「なにかお話して」「ねる前のお話して」→[story:おまかせ]。"
            "「お話しよう」「おもしろい話して」はおしゃべりのことなので、使わない。")
    PICTURE_WAIT = 30.0     # つぎの絵をこれ以上は待たない（秒）
    AFTER_DRAW = 1.5        # 描きおわった絵を見せておく時間（秒）

    def __init__(self, artist, clock=time.monotonic, sleep=time.sleep):
        """artist: このお話だけで使う drawing.Artist（やめたとき、作りかけの絵も止めるため）。"""
        self.artist = artist
        artist.cancelled = lambda: not self.active
        self.clock, self.sleep = clock, sleep
        self.active = False
        self.pages = queue.Queue()     # 表示側へ: Drawing / None（おわり）
        self.last = None               # 前のお話のあらすじ（「つづき」用）
        self._run_id = 0

    def direct(self, text):
        return "" if _ASK.search(re.sub(r"[\s、。]", "", text)) else None

    def run(self, arg, text, conv):
        if self.active:
            return ""
        self.active = True
        self._run_id += 1
        conv._answer("excited", "いいよ！ どんな おはなしに しようかな。ちょっと まっててね。")
        conv.events.put(("think", 60))
        threading.Thread(target=self._tell, args=(self._run_id, f"{arg} / {text}" if arg else text, conv),
                         daemon=True).start()
        return None    # 履歴には、お話の中身が決まってから残す

    def hear(self, text, conv):
        """お話の途中に聞こえた言葉。終わりにするなら True。"""
        if contains_any(text, STOP) or is_called(text, conv.wake_words):
            self.active = False
            return True
        return False

    # ---- 考える ----
    def make(self, theme):
        """お話を作る。(題, 主人公, [(文, 場面)])。だめなら None。"""
        more = contains_any(theme, ("つづき", "続き"))
        before = f"前のお話のつづきにしてください。前のお話: {self.last}\n" if more and self.last else ""
        for _ in range(2):
            if not self.active:
                return None
            try:
                d = self.artist._chat(PROMPT.format(theme=theme, before=before, n=SCENES, things="・".join(THINGS)), SCHEMA,
                                      num_predict=700, temperature=0.7, note=NOTE)
                scenes = [(clean_for_speech(str(s["text"])), s) for s in d["scenes"]][:SCENES]
                scenes = [s for s in scenes if s[0]]
                title, hero = clean_for_speech(str(d["title"]))[:30], dict(d["hero"])
                if len(scenes) < 2 or not title:
                    raise ValueError("場面が足りない")
                if is_unsafe(title + "".join(t for t, _ in scenes)):
                    raise ValueError("子ども向けでない言葉が入っていた")
                return title, hero, scenes
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
                print(f"[お話] 作りなおします（{e}）")
        return None

    def _picture(self, hero, text, s, seen):
        thing = str(s.get("thing") or "").strip()
        if hero.get("kind") not in ANIMALS:     # 乗りものなど: 場面をまるごと AI に描いてもらう
            return self.artist.picture(f"お話の一場面「{text}」。主人公は {hero.get('look')}。"
                                       f"主人公を大きく、{thing}もいっしょに。背景はかんたんに。", max_shapes=14)
        if known_thing(thing):
            seen[thing] = THINGS[known_thing(thing)]
        if thing and thing not in seen:
            try:
                d = self.artist.picture(f"{thing}（それだけを1つ、まん中に大きく。背景・地面・ほかの物は描かない）",
                                        max_shapes=10)
                seen[thing] = d.data.get("shapes") or []
            except Exception as e:   # 物が描けなくても、主人公は出す
                print(f"[お話] 「{thing}」が描けませんでした（{e}）")
        color = hero.get("color")
        look = {"kind": hero["kind"], "hat": hero.get("hat"), "color": color if color in COLORS else None}
        return Drawing(compose(look, s.get("mood"), s.get("place"), seen.get(thing, ())))

    def _draw_all(self, hero, scenes, out, on):
        seen = {}        # 同じ物は、一度描いた絵を使いまわす
        for i, (text, s) in enumerate(scenes):
            if not on():
                return
            t0, d = self.clock(), None
            try:
                d = self._picture(hero, text, s, seen)
            except Exception as e:   # つながらない・こわれた答え: この場面は絵なし
                print(f"[お話] {i + 1}枚めの絵が描けませんでした（{e}）")
            if d is not None and d.ok:
                print(f"[お話] {i + 1}枚めの絵（{self.clock() - t0:.0f}秒）")
            out[i].put(d if d is not None and d.ok else None)

    # ---- 話す ----
    def _tell(self, run_id, theme, conv):
        def on():
            return self.active and self._run_id == run_id

        told = None
        try:
            t0 = self.clock()
            made = self.make(theme)
            if not on():
                return
            if made is None:
                conv._answer("sad", "ごめんね、おはなしが おもいつかなかった。")
                return
            title, hero, scenes = made
            print(f"[お話] 「{title}」（{self.clock() - t0:.0f}秒で考えた）")
            box = [queue.Queue() for _ in scenes]
            threading.Thread(target=self._draw_all, args=(hero, scenes, box, on), daemon=True).start()
            conv.narrate(f"「{title}」の お話だよ。いま 絵をかくから、まっててね。")
            for i, (text, _) in enumerate(scenes):
                drawing = self._wait(box[i], on)
                if not on():
                    return
                shown = self.clock()
                if drawing is not None:
                    self.pages.put(drawing)
                    self._pause(1.0, on)
                for s in _SENTENCE_RE.findall(text):
                    if not on():
                        return
                    if s.strip():
                        conv.narrate(s.strip())
                        self._pause(0.4, on)
                if drawing is not None:   # 描きおわるまで待つ
                    need = DrawingShow.INTRO + DrawingShow(drawing).draw_time + self.AFTER_DRAW
                    self._pause(need - (self.clock() - shown), on)
            if on():
                told = (title, " ".join(t for t, _ in scenes))
                self.last = f"「{title}」{told[1]}"
                conv._answer("joy", "おしまい！ どうだった？")
        except Exception as e:
            print(f"[お話] とちゅうで止まりました（{e}）")
        finally:
            if self._run_id == run_id:
                self.active = False
                self.pages.put(None)
            if told:   # あとで「さっきの くま」と言われても分かるように
                conv.remember(theme.split(" / ")[-1], self.name, "",
                              f"（「{told[0]}」のお話をした。{told[1]}）どうだった？")

    def _wait(self, box, on):
        end = self.clock() + self.PICTURE_WAIT
        while on() and self.clock() < end:
            try:
                return box.get(timeout=0.2)
            except queue.Empty:
                pass
        return None

    def _pause(self, seconds, on):
        end = self.clock() + seconds
        while on() and self.clock() < end:
            self.sleep(0.1)
