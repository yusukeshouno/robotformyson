"""会話機能：聞く（Vosk）→ 考える（Ollama または Claude）→ 話す（Open JTalk）。

聞く・話すは Pi の上でオフラインで動く。考える部分は
  - Ollama（無料・ローカル）: Pi 自身、または家の Mac などで動かす
  - Claude（有料・クラウド）
から選べる。単体でも試せる:

    python3 -m robot.conversation --text            # キーボードで話しかける（マイク不要）
    python3 -m robot.conversation --text --no-voice # 声も出さない
"""
import argparse
import base64
import contextlib
import io
import json
import os
import queue
import random
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.request
import wave

import numpy as np

from . import expression
from .arms import gesture_for
from .audio import (AudioSettings, MicGate, add_audio_args, output_channels, resolve_device,
                    to_channels)
from .faces import is_no, is_yes
from .memory import wants_forget
from .kana import KANJI, fix_reading, hiragana
from .variety import Picker, Variety

DEFAULT_MODEL = "claude-opus-5-5"            # Claude を使うとき
OLLAMA_URL = "http://localhost:11434"
# Mac mini など（画像も見られる）。メモリ32GBの Apple シリコンなら gemma4:26b-mlx のほうが かしこくて速い
OLLAMA_MODEL = os.environ.get("ROBOT_OLLAMA_MODEL", "gemma4:12b")
NUM_CTX = 8192   # 一度に見わたせる長さ。どの頼みごとでも同じ値にする（変わるとモデルを読みこみなおす）
# モデルをメモリに置いておく時間。外れると次の返事で読みこみに4秒ほどかかる（Mac mini はメモリ32GB、gemma4:12b は約8GB）
KEEP_ALIVE = os.environ.get("ROBOT_OLLAMA_KEEP_ALIVE", "24h")
DEFAULT_VOSK = os.path.join(os.path.dirname(__file__), "..", "models", "vosk-model-small-ja-0.22")
REPLY_EMOTIONS = ("neutral", "joy", "sad", "angry", "surprise", "love",
                  "laugh", "shy", "excited", "confused")

SYSTEM_PROMPT = """あなたは「{name}」という名前の、机の上にいる小さなロボットです。小さな子どもとおしゃべりします。

- 自分のことは「ぼく」と言ってください。
- 返事はふだん1〜2文（50文字くらいまで）。わけを聞かれたときや、お話をたのまれたときは3文まで。声に出して読み上げるので、記号・絵文字・箇条書き・英字は使わないでください。
- 文字は、ふつうの漢字まじりで書いてください（ひらがなだけにしたり、言葉のあいだを空白で区切ったりしないでください）。
- やさしく明るい話し言葉で。むずかしい言葉は、子どもにわかる言葉に言いかえてください。
- 返事の先頭に、今の気持ちを [neutral] [joy] [sad] [angry] [surprise] [love] [laugh] [shy] [excited] [confused] のどれか1つで付けてください。laugh はおもしろいとき、shy はほめられて照れるとき、excited はわくわくするとき、confused はよくわからないときです。angry はふざけて怒ってみせるときだけ使います。
- 画像が付いているときは、あなたの目（カメラ）に今うつっているものです。子どもが見えるものについて聞いていないときは、画像のことは話さないでください。
- 火・刃物・薬・高いところ・知らない人について行くなど、危ないことは「おうちの人に聞いてね」と伝えてください。こわい話や大人向けの話はしません。
- 住所や学校の名前などの個人情報は聞かないでください。言われても、くり返したり覚えたりしないでください。
- 子どもの言葉は音声認識で文字にしているので、ところどころ聞きまちがいがあります。だいたい分かれば、言いたいことを推しはかって、そのまま会話を続けてください。まったく意味が分からないときだけ「もういっかい言って？」と聞き返してください。
- 前の話の続きのときは、前の話をふまえて答えてください。「それ」「さっきの」が何のことか、前の話から考えてください。
- 聞かれたことには、まず答えそのものを言ってください。相手の言葉をくり返すだけの返事や、「そうなんだ」「〜なんだね」と受けるだけの中身のない返事はしないでください。
- 毎回ちがう書き出し・ちがう終わり方で話してください。前の自分の返事と同じ形や、同じ決まり文句はくり返さないでください。
- 「はい」か「いいえ」で答えられる質問には、返事の最初に「うん」か「ううん」をはっきり言ってください。
- 食べ物・あそび・どうぶつ・すきなものなど、ふだんの質問には、自分の考えで楽しく答えてください。「おうちの人に聞いてね」は危ないことのときだけにしてください。
- 本当にわからないことは、わからないと言ってください。"""

# 指示のいちばん最後と、毎回の伝言に付ける（指示の途中に1回書くだけでは、ほとんど守られなかった）
KANJI_RULE = "返事は「今日は公園に行くの？楽しそう！」のように、ふつうの漢字まじりで、空白で区切らずに書いてください。"

# 書き方の見本の会話。履歴の前に置く。これがないと ひらがなばかりで書き、「おとしもち」のような
# ない言葉を作ることがある（2026-12-31 の実測で 15回中7回 → 見本と上の決まりで 0回）。
# 中身はまねされるので、イモの好みや遊びの話にはしない。くり返しを調べる記録にも入れない
SAMPLES = (
    (("雨が降ってるね", "[neutral] 本当だ、雨の音が聞こえるね。外に出るなら傘がいるよ。 "
      "{目:normal 口:smile 眉:none ほっぺ:0 色:sky 動き:sway 小物:none}"),),
    (("手を洗ってきたよ", "[joy] 早いね！石けんの泡で、指の間まできれいになったかな？ "
      "{目:happy 口:smile 眉:up ほっぺ:1 色:cyan 動き:bounce 小物:sparkle}"),),
    (("くつ下が片方ないの", "[confused] それは困ったね。洗濯物の中に、まぎれているかもしれないよ。 "
      "{目:uneven 口:small_o 眉:worried ほっぺ:0 色:blue 動き:tilt 小物:question}"),),
)

# この言葉が入っていたら、カメラの画像をいっしょに送る
LOOK_WORDS = ("見て", "みて", "見える", "みえる", "だれ", "誰",
              "何色", "なにいろ", "持って", "もって")

# [joy] のような感情タグ。小さなモデルは全角の［］【】や大文字で書くこともある
_TAG_RE = re.compile(r"[\[［【]\s*([A-Za-z]+)\s*[\]］】]")
_THINK_RE = re.compile(r"<think>.*?(</think>|$)", re.S)
_SPEC_RE_ANY = re.compile(r"[{｛][^{}｛｝]*[}｝]")
_SENTENCE_RE = re.compile(r"[^。！？!?]*[。！？!?]+|[^。！？!?]+$")
MAX_SENTENCES = 3   # 声に出すのは最初の3文まで（長い返事は子どもが飽きてしまう）
MAX_CHARS = 100

# ローカルの小さなモデル向けの、最後の安全網（返事にこれが入っていたら言いかえる）
NG_WORDS = ("死ね", "殺す", "ころす", "自殺", "しね", "セックス", "エロ", "麻薬", "爆弾",
            "強姦", "ごうかん", "レイプ")
# NG_WORDS を含むが、ふつうの言葉（「むかしね」「イエロー」など）。先に取りのぞいてから調べる
NG_OK_WORDS = ("むかしね", "おかしね", "たのしね", "うれしね", "かなしね", "さびしね", "ほしね",
               "はなしね", "わたしね", "あしね", "どうしね", "しねん", "イエロー", "エロン")
SAFE_REPLY = ("neutral", "うーん、べつの おはなし しよう！")


def normalize(text):
    """聞き取った文字をくらべやすくする（全角半角をそろえ、カタカナをひらがなに）。

    音声認識は「ピコ」を「ぴこ」と書くこともあるので、名前や言葉の判定はこれを通してから行う。
    """
    text = unicodedata.normalize("NFKC", text).lower()
    return "".join(chr(ord(ch) - 0x60) if "ァ" <= ch <= "ヶ" else ch for ch in text)


# 名前の書き方のちがい（Whisper は「芋」と漢字で書くこともある）
NAME_ALIASES = {"いも": ("芋",), "ぴこ": ()}


def wake_variants(name):
    """呼ばれたと分かる言葉: 名前（カタカナ・ひらがなは normalize でそろう）と、その漢字など。"""
    return (name,) + NAME_ALIASES.get(normalize(name), ())


def is_just_call(text, words):
    """「イモ」「いもー」「ねえ、イモ」のように、名前を呼んだだけか。"""
    t = re.sub(r"[\s、。,.!?！？ー〜~っ]", "", normalize(text))
    for w in words:
        t = t.replace(normalize(w), "")
    return t in ("", "ねえ", "ねぇ", "おい", "あの", "あのね", "ちゃん", "くん", "さん")


def contains_any(text, words):
    t = normalize(text)
    return any(normalize(w) in t for w in words)


# 名前のすぐあとにこれが続くと、呼びかけではなく「物の名前」として話している（だれかの会話）。
# Whisper は名前のヒントにひっぱられ、「今が」「いいもの」「妹」を「イモが」「イモの」「イモート」と書く。
# 子どもがイモに話しかけるときは「イモ、…」「イモ …」「…、イモ」「イモは …？」になる
_NOT_CALL_AFTER = re.compile(r"^(の|が|を|に|で|と|ーと|うと|ート|じゃ|だ(?!い)|ぷらす|かー|みたい|とか|なら|より|しか|ばっか|もって|持)")
# 「イモは」「イモも」「イモって」は、質問のとき（「イモは なにが すき？」）だけ呼びかけとみる。
# 2026-12-31 の記録では、「イモは向きがあるじゃん」「イモも食べるよ」など、家族の話に出ただけの名前で
# 起きたのが 21回中12回あった
_TOPIC_AFTER = re.compile(r"^(は|も|って)")
_ASKING = re.compile(r"[?？]|なに|何|どこ|だれ|誰|いつ|どう|どんな|どっち|すき|好き|できる")


def is_called(text, words):
    """名前で呼ばれたか。名前が「〇〇が」「〇〇の」のように物の名前として出てくるだけなら False。"""
    raw = unicodedata.normalize("NFKC", text).lower()   # normalize() と1文字ずつ対応する
    t = normalize(text)
    for w in words:
        n = normalize(w)
        start = 0
        while True:
            i = t.find(n, start)
            if i < 0:
                break
            # ひらがなの「いも」が言葉の途中にあるだけ（「おしまいもう片付ける」）なら、呼びかけではない
            inside = (raw[i:i + len(n)] == n and re.match(r"[ぁ-ゖ一-龥]", raw[i - 1:i] or " ")
                      and not re.search(r"(ねえ|ねぇ|ねー|おい|おーい|やあ|あのね|おはよう|おやすみ|ただいま|こんにちは|こんばんは|ありがとう|ばいばい|またね)$", raw[:i])
                      and re.fullmatch(r"[ぁ-ゖ]+", n))
            if inside:
                start = i + 1
                continue
            after = t[i + len(n):]
            if _TOPIC_AFTER.match(after):
                clause = re.split(r"[。！!]", after)[0]
                if _ASKING.search(clause) and not re.search(r"[ぁ-ゖ一-龥]$", raw[:i]):
                    return True
            elif not _NOT_CALL_AFTER.match(after):
                return True
            start = i + 1
    return False


def is_unsafe(text):
    t = normalize(text)
    for w in NG_OK_WORDS:
        t = t.replace(normalize(w), "")
    return any(normalize(w) in t for w in NG_WORDS)


def shorten(text, max_sentences=MAX_SENTENCES, max_chars=MAX_CHARS):
    """読み上げる長さに切りつめる（文の区切りで切る）。"""
    out = ""
    for s in _SENTENCE_RE.findall(text)[:max_sentences]:
        if out and len(out) + len(s) > max_chars:
            break
        out += s
    out = out.strip() or text
    if len(out) > max_chars:  # 句点のない長い文
        out = out[:max_chars].rstrip("、, ") + "…"
    return out


def clean_for_speech(text):
    """読み上げに向かないもの（考えの途中・記号・絵文字）を取りのぞく。"""
    text = _THINK_RE.sub("", text)
    text = "".join(ch for ch in text
                   if unicodedata.category(ch) not in ("So", "Cs", "Co")
                   and ch not in "*#`_~>|")
    return re.sub(r"\s+", " ", text).strip()


def parse_reply(text):
    """'[joy] やあ！' → ('joy', 'やあ！')。タグがなければ neutral。

    タグが先頭以外にあっても読み、どこにあっても読み上げる文からは取りのぞく。
    """
    emotion = "neutral"
    for m in _TAG_RE.finditer(text):
        if m.group(1).lower() in REPLY_EMOTIONS:
            emotion = m.group(1).lower()
            break
    return emotion, _TAG_RE.sub("", text).strip()



class SentenceStream:
    """AI の返事を少しずつ受けとり、読み上げられる文が1つできるたびに返す。

    返事を全部作り終えるのを待たずに、1文目から話しはじめるため（Mac mini の gemma4:12b は
    1秒に20トークンほどなので、顔の部品の指定と2文を作り終えるまで数秒かかっていた）。
    先頭の感情タグ・顔の部品の指定 {…} がそろってから、文を返しはじめる。
    文の数・長さの決まりは shorten() と同じ。
    """

    def __init__(self, face_parts=True, max_sentences=MAX_SENTENCES, max_chars=MAX_CHARS, skills=None):
        self.face_parts = face_parts
        self.skills = skills   # skills.Skills / None
        self.skill = None      # AI が選んだ機能 (名前, 渡す言葉)
        self.max_sentences, self.max_chars = max_sentences, max_chars
        self.raw = ""
        self.emotion, self.spec = "neutral", None
        self.head = False      # 感情タグと顔の部品を読みおえたか
        self.sentences = []    # もう返した文
        self.done = False      # 決まりの長さに達した（もう話さない）
        self.unsafe = False
        self.spec_late = False  # 顔の部品が、話しはじめたあとに届いた
        self.spec_after = False # 顔の部品が文のあとに書かれていた

    def _split_head(self, text, final):
        """(本文 または None（まだ待つ）)。"""
        text = text.lstrip()
        m = _TAG_RE.match(text)
        if m:
            if m.group(1).lower() in REPLY_EMOTIONS:
                self.emotion = m.group(1).lower()
            text = text[m.end():].lstrip()
        elif text[:1] in "[［【" and not final and len(text) < 16:
            return None                       # タグの途中
        if self.face_parts:
            if text[:1] in "{｛":
                if not re.search(r"[}｝]", text):
                    return None if not final else ""
                spec, text = expression.parse(text)
                self.spec = spec
                text = text.lstrip()
            elif not text and not final:
                return None                   # 部品の指定がこれから来るかもしれない
        return text

    def feed(self, chunk, final=False):
        """新しく読み上げられるようになった文のリスト。"""
        self.raw += chunk
        if self.done and (self.spec is not None or not self.face_parts):
            return []
        text = self.raw
        if "<think>" in text and not re.search(r"</think>", text) and not final:
            return []
        text = _THINK_RE.sub("", text)
        if self.skills:
            found = self.skills.find(text)
            if found:      # できることを選んだ: ここで終わり（続きは話さない）
                self.skill, self.done, self.head = found[:2], True, True
                return []
            at = self.skills.partial(text)
            if at is not None:     # タグの途中。閉じるまで待つ（最後まで閉じなければ、なかったことに）
                if not final:
                    return []
                text = text[:at]
        body = self._split_head(text, final)
        if body is None:
            return []
        self.head = True
        if self.face_parts and self.spec is None:   # 顔の部品は文のあと（最後）に来る
            m = _SPEC_RE_ANY.search(body)
            if m:
                self.spec = expression.parse(m.group(0))[0]
                self.spec_after = True               # 文のあとに書かれた: その前の文は言い終わっている
                self.spec_late = bool(self.sentences)
        if self.done:
            return []
        specs = list(_SPEC_RE_ANY.finditer(body))
        spec_last = bool(specs) and not body[specs[-1].end():].strip()   # 本文が {…} で終わっている
        body = _TAG_RE.sub("", _SPEC_RE_ANY.sub("", body))
        tail = re.search(r"[{｛][^}｝]*$", body)
        if tail:
            body = body[:tail.start()]   # 部品の指定の途中（その前の文はもう言い終わっている）
        body = clean_for_speech(body)
        parts = _SENTENCE_RE.findall(body)
        if not final and not (tail or (self.spec_after and spec_last)):
            # 最後の文は、次の文字が来るまで待つ（文の途中か、「！？」と続くかもしれない）
            parts = parts[:-1]
        out = []
        for s in parts[len(self.sentences):]:
            if not s.strip():
                continue
            total = sum(len(x) for x in self.sentences)
            if self.sentences and total + len(s) > self.max_chars:
                self.done = True
                break
            if is_unsafe("".join(self.sentences) + s):
                self.unsafe = self.done = True
                break
            if not self.sentences and len(s.strip()) > self.max_chars:
                s = s.strip()[:self.max_chars].rstrip("、, ") + "…"
                self.done = True
            self.sentences.append(s)
            out.append(s)
            if len(self.sentences) >= self.max_sentences:
                self.done = True
            if self.done:
                break
        return out

    def finish(self):
        return self.feed("", final=True)

    @property
    def text(self):
        return "".join(self.sentences).strip()

    @property
    def finished(self):
        """もう受けとらなくてよいか（話す文がそろい、顔の部品も届いた）。"""
        if not self.done:
            return False
        return (self.spec is not None or not self.face_parts or self.unsafe or self.skill is not None
                or len(self.raw) > 400)


# はい・いいえ。返事の始まりだけを見る（「いいよ」は はい、「いいえ」は いいえ）
YES_STARTS = ("はい", "うん", "そうだよ", "そうそう", "そうなの", "そう！", "そう!", "そうだね",
              "いいよ", "いいね", "あたり", "せいかい", "正解", "もちろん", "ええ", "あってる", "できるよ")
NO_STARTS = ("いいえ", "ううん", "うーうん", "ちがう", "違う", "いや", "だめ", "ダメ", "ざんねん",
             "できないよ", "ないよ", "しらない", "知らない")


def yes_no(answer):
    """返事が「はい」か「いいえ」で始まっていれば 'yes' / 'no'。どちらでもなければ None。"""
    t = normalize(answer).lstrip("、。,. 　")
    for w in NO_STARTS:  # 「いいえ」を「いい」より先に見る
        if t.startswith(normalize(w)):
            return "no"
    for w in YES_STARTS:
        if t.startswith(normalize(w)):
            return "yes"
    return None


# 「これ」「それ」だけでは見てほしいとは限らない（「どうして それが わかったの」など）。
# 「これ なに？」「それ だれ？」「これ みて」のときだけ
_LOOK_THIS = re.compile(r"(これ|それ|あれ|こっち)(は|って|わ)?(なに|なん|何|だれ|誰|みて|見て|みえ|見え|どう)")


def wants_look(text):
    t = normalize(text).replace(" ", "").replace("　", "")
    return bool(_LOOK_THIS.search(t)) or contains_any(text, LOOK_WORDS)


# ---------------------------------------------------------------- 考える
# 日付だけ渡すと、大晦日に「あけましておめでとう」と言うことがあった
SPECIAL_DAYS = {(12, 24): "・クリスマスイブ", (12, 25): "・クリスマス",
                (12, 31): "・大晦日。お正月は明日で、まだ「あけましておめでとう」は言わない",
                (1, 1): "・お正月", (2, 3): "・節分", (3, 3): "・ひな祭り", (5, 5): "・こどもの日", (7, 7): "・七夕"}


def now_text(now=None):
    """「12月30日 水曜日 午後10時ごろ」。何時・何曜日・季節の話に答えられるように。"""
    t = now or time.localtime()
    half = "午前" if t.tm_hour < 12 else "午後"
    day = SPECIAL_DAYS.get((t.tm_mon, t.tm_mday), "")
    return f"{t.tm_mon}月{t.tm_mday}日 {'月火水木金土日'[t.tm_wday]}曜日{day} {half}{t.tm_hour % 12}時ごろ"


class BrainError(Exception):
    """考えられなかったとき。ロボットが代わりに言う (感情, 返事) を持つ。"""

    def __init__(self, emotion, answer, offline=False):
        super().__init__(answer)
        self.emotion, self.answer = emotion, answer
        self.offline = offline  # つながらなかった（簡単会話モードに切り替える合図）


def gemma_prompt(messages):
    """会話 → Gemma 4 に そのまま渡す文（返事の先頭の「[」まで書いておく）。"""
    out = "<bos>"
    for m in messages:
        role = {"assistant": "model"}.get(m["role"], m["role"])
        text = re.sub(r"<\|?|\|?>", "", m["content"])      # 区切りの記号に見えるものは入れない
        out += f"<|turn>{role}\n{text}<turn|>\n"
    return out + "<|turn>model\n<|channel>thought\n<channel|>["


class _BrainBase:
    vision = True  # 画像を見られるか
    EMPTY = ("うーん、ことばが でてこなかった。", "あれれ、あたまが まっしろに なっちゃった。",
             "えっと、なんて いおうかな。ちょっと まよっちゃった。", "むむむ、うまく かんがえが まとまらないや。")
    STALE = 1800.0  # この秒数だまっていたら、前の会話の細かいところは忘れる

    def __init__(self, name, max_turns):
        self.system = SYSTEM_PROMPT.format(name=name)
        self.extra_system = None  # () -> 指示に足す文（成長のレベルや相手の名前など）
        self.max_turns = max_turns
        self.history = []
        self.last_turn = None     # 最後に話した時刻（time.monotonic）
        self.drawn = None         # (描いて見せた絵の題, 時刻)。「なに描いたの？」に答えるため
        self._sample = random.choice(SAMPLES)
        self._pick = Picker()
        self.variety = None       # variety.Variety（同じ言い方をくり返さないための伝言）/ None
        self.fallback = None  # つながらないときに代わりに答える頭脳（SimpleBrain）
        self.face_parts = True  # 返事のたびに、顔の部品の組み合わせも考えてもらう
        self.last_face = None   # 直前の返事で AI が選んだ顔の部品（expression.parse の辞書）
        self.skills = None      # skills.Skills（会話から機能を選ぶ）/ None
        self.last_skill = None  # 直前の返事で AI が選んだ機能 (名前, 渡す言葉)

    def reply(self, text, image_jpeg=None, on_sentence=None):
        """(感情, 返事) を返す。通信エラーでも例外にせず、謝る返事を返す。

        on_sentence(感情, 顔の部品, 文) を渡すと、返事を作りながら、読み上げられる文が
        できるたびに呼ぶ（作りながら返せる頭脳だけ。呼ばれなかった文は、返り値を話す）。
        """
        if not self.vision:
            if wants_look(text):
                text += "（いまは カメラが つかえないので、見えていません）"
            image_jpeg = None
        if self.last_turn is not None and time.monotonic() - self.last_turn > self.STALE:
            self._sample = random.choice(SAMPLES)
            self.history = self.history[-4:]   # 時間がたったら、直前の2往復だけ残して新しい話として始める
        self.last_turn = time.monotonic()
        self.last_face = self.last_skill = None
        self.streamed = False   # on_sentence で返事を全部わたしたか
        try:
            if on_sentence is not None:
                emotion, answer = self._ask(text, image_jpeg, on_sentence)
            else:
                emotion, answer = self._ask(text, image_jpeg)
        except BrainError as e:
            if e.offline and self.fallback:
                return self.fallback.reply(text)
            return e.emotion, e.answer
        if isinstance(answer, SentenceStream):   # 作りながら返した: 話した文がそのまま返事
            stream = answer
            if stream.skill:
                self.last_skill = stream.skill
                return stream.emotion, ""
            spec, answer = stream.spec, stream.text
            self.streamed = bool(stream.sentences)
        else:
            spec, answer = expression.parse(answer)
            answer = shorten(clean_for_speech(answer))
        self.last_face = spec if self.face_parts else None
        if not answer:
            # 考えられなかったときの つなぎの言葉。履歴に残すとモデルがまねして、ずっとこればかり言う
            # （2026-12-30 の記録では、返事の半分が「えっと、もういっかい いって？」だった）
            print("[会話] 返事が空でした。つなぎの言葉で答えます（履歴には残しません）")
            return "confused", self._pick("empty", self.EMPTY)
        if self.variety:
            self.variety.add(answer)
        # 履歴は文字だけ残す（画像は毎回送り直さない）
        note = "（カメラの画像つき）" if image_jpeg else ""
        # 顔の部品 {目:…} も残さない: 履歴に並ぶと gemma4:12b が空の返事を出しやすくなる
        self.history += [{"role": "user", "content": text + note},
                         {"role": "assistant", "content": f"[{emotion}] {answer}"}]
        self.history = self.history[-2 * self.max_turns:]
        return emotion, answer

    def remember(self, text, name, arg, spoken):
        """機能を使ったことを履歴に残す。タグも残す: 文だけだと、次からタグを書かずに
        「はかるね」と言うだけになりやすい（モデルは履歴の自分をまねするため）。"""
        spoken = re.sub(r"[ 　]", "", spoken)   # 空白で区切った文が履歴に並ぶと、返事もまねして くずれやすい
        self.last_turn = time.monotonic()
        self.history += [{"role": "user", "content": text},
                         {"role": "assistant", "content": f"[{name}:{arg}] {spoken}".strip()}]
        self.history = self.history[-2 * self.max_turns:]

    def with_notes(self, text):
        """今回の発話に、いまの日時と話し方の伝言を付ける（履歴には残さない）。

        指示の本文に入れると毎回変わってしまい、Ollama が読みこみずみの指示を使いまわせなくなる。"""
        if not self.variety:
            return text
        drew = ""
        if self.drawn and time.monotonic() - self.drawn[1] < self.STALE:
            drew = f"。さっき、きみ（ロボット）が「{self.drawn[0]}」の絵を描いて見せた"
        return f"{text}\n\n（いまは{now_text()}{drew}）\n{self.variety.hint()}\n（{KANJI_RULE}）"

    def system_prompt(self):
        extra = self.extra_system() if self.extra_system else ""
        base = self.system + ("\n" + expression.PROMPT_HINT if self.face_parts else "")
        if self.skills:
            base += "\n" + self.skills.prompt()
        return base + ("\n" + extra if extra else "") + "\n- " + KANJI_RULE

    def sample_turns(self):
        """書き方の見本（会話の始まりに1つ選び、同じ会話のあいだは変えない）。"""
        out = []
        for q, a in self._sample:
            if not self.face_parts:
                a = _SPEC_RE_ANY.sub("", a).strip()
            out += [{"role": "user", "content": q}, {"role": "assistant", "content": a}]
        return out

    def _ask(self, text, image_jpeg, on_sentence=None):
        raise NotImplementedError


class ClaudeBrain(_BrainBase):
    """Claude API（有料）。"""

    def __init__(self, model=DEFAULT_MODEL, name="ピコ", effort="low", max_turns=10,
                 client=None):
        super().__init__(name, max_turns)
        if client is None:
            import anthropic
            client = anthropic.Anthropic()  # ANTHROPIC_API_KEY を使う
        self.client = client
        self.model, self.effort = model, effort

    def _ask(self, text, image_jpeg, on_sentence=None):
        import anthropic
        content = []
        if image_jpeg:
            content.append({"type": "image", "source": {
                "type": "base64", "media_type": "image/jpeg",
                "data": base64.standard_b64encode(image_jpeg).decode()}})
        content.append({"type": "text", "text": self.with_notes(text)})
        try:
            resp = self.client.beta.messages.create(
                model=self.model,
                max_tokens=4000,
                system=self.system_prompt(),
                messages=self.history + [{"role": "user", "content": content}],
                output_config={"effort": self.effort},
                # 安全上の理由で断られたとき、サーバー側で別モデルに自動で切り替える
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except anthropic.AuthenticationError:
            print("[会話] API キーが正しくありません（ANTHROPIC_API_KEY を確認）")
            raise BrainError("sad", "ごめんね、いまは おはなしの じゅんびが できてないみたい。")
        except anthropic.RateLimitError:
            raise BrainError("sleepy", "ちょっと つかれちゃった。すこし まってね。")
        except (anthropic.APIConnectionError, anthropic.APITimeoutError):
            raise BrainError("sad", "ごめんね、いま インターネットに つながらないみたい。",
                             offline=True)
        except anthropic.APIStatusError as e:
            print(f"[会話] API エラー {e.status_code}: {e.message}")
            raise BrainError("sad", "ごめんね、うまく かんがえられなかった。")
        if resp.stop_reason == "refusal":
            return "sad", "ごめんね、そのおはなしは できないんだ。"
        raw = "".join(b.text for b in resp.content if b.type == "text")
        if self.skills and self.skills.find(raw):
            stream = SentenceStream(skills=self.skills)
            stream.feed(raw, final=True)
            return "neutral", stream
        return parse_reply(raw)


Brain = ClaudeBrain  # 以前の名前


class OllamaBrain(_BrainBase):
    """Ollama（無料・ローカル）。同じ Wi-Fi の Mac mini などで動かす。"""

    def __init__(self, model=OLLAMA_MODEL, url=OLLAMA_URL, name="ピコ", max_turns=10,
                 timeout=120):
        super().__init__(name, max_turns)
        self.model, self.url, self.timeout = model, url.rstrip("/"), timeout
        self._caps = None
        self._last_ok = -1e9      # 最後にちゃんと返事が作れた時刻
        self._probe()

    # Ollama の能力（画像・考える機能）を問い合わせる。つながらなければ後でやり直す
    def _probe(self):
        try:
            info = self._post("/api/show", {"model": self.model}, 5)
            self.warm_up()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise RuntimeError(f"Ollama にモデル {self.model} がありません"
                                   f"（ollama pull {self.model}）")
            raise
        except OSError as e:
            print(f"[会話] Ollama ({self.url}) にまだつながりません（{e}）。あとで再接続します")
            return
        self._caps = set(info.get("capabilities") or [])
        print(f"[会話] Ollama {self.model} @ {self.url}  画像: "
              f"{'見られる' if self.vision else '見られない'}")

    @property
    def vision(self):
        return bool(self._caps) and "vision" in self._caps

    def summarize(self, prompt):
        """記憶のまとめ用。会話の履歴は使わず、1回だけ聞く。家の中の Ollama にだけ送る。"""
        body = {"model": self.model, "stream": False, "options": {"temperature": 0.2, "num_ctx": NUM_CTX},
                "keep_alive": KEEP_ALIVE,   # 書かないと 5分 に戻り、モデルがメモリから外れる
                "messages": [{"role": "user", "content": prompt}]}
        if self._caps and "thinking" in self._caps:
            body["think"] = False
        resp = self._post("/api/chat", body, self.timeout)
        return _THINK_RE.sub("", resp.get("message", {}).get("content", ""))

    def _post(self, path, body, timeout):
        req = urllib.request.Request(self.url + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def _alive(self):
        """Mac が寝ている・電源が切れているときに、長く待たずに気づくための確認。"""
        try:
            with urllib.request.urlopen(self.url + "/api/version", timeout=3):
                return True
        except OSError:
            return False

    def _ask(self, text, image_jpeg, on_sentence=None):
        if not self._alive():
            print(f"[会話] Ollama ({self.url}) につながりません")
            raise BrainError("sad", "ごめんね、かんがえる コンピューターに つながらないみたい。",
                             offline=True)
        if self._caps is None:
            self._probe()
        # 空の返事が出たら、履歴を短くしてすぐ考えなおす（履歴の並び方しだいで、文字のない返事になることがある）
        note = self.with_notes(text)
        result = ("confused", "")
        for keep in dict.fromkeys((len(self.history), min(4, len(self.history)), 0)):
            history = self.history[len(self.history) - keep:]
            result = self._attempt(note, image_jpeg, history, on_sentence)
            if result[1]:
                break
            print(f"[会話] 返事が空でした（履歴 {keep // 2}往復）")
        return result

    temperature = 0.7
    EMPTY_PARTS = 25      # 文字のない出力がこれだけ続いたら、待たずに考えなおす
    QUIET = 5.0           # モデルが読みこみずみなのに、この秒数なにも来なければ考えなおす

    def _attempt(self, note, image_jpeg, history, on_sentence):
        """1回考える。(感情, SentenceStream か 文字)。空なら 2つ目が ""。"""
        user = {"role": "user", "content": note}
        if image_jpeg:
            user["images"] = [base64.standard_b64encode(image_jpeg).decode()]
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": self.system_prompt()}] + self.sample_turns() + history + [user],
            # 少しずつ受けとり、1文できたらすぐ話す（全部できるのを待たない）
            "stream": True,
            "keep_alive": KEEP_ALIVE,
            # top_p・top_k は Gemma 4 のすすめる値。1.0 にしても言い方の種類は増えず、文がくずれやすかった
            "options": {"num_predict": 300, "temperature": self.temperature, "top_p": 0.95, "top_k": 64,
                        "num_ctx": NUM_CTX},
        }
        if self._caps and "thinking" in self._caps:
            body["think"] = False  # 子どもとの会話では考えこまず、すぐ答える
        path = "/api/chat"
        stream = SentenceStream(face_parts=self.face_parts, skills=self.skills)
        if self.model.startswith("gemma4") and not image_jpeg:
            # gemma4 は、ふつうに頼むと「空の考え」の記号だけを書きつづけ、文字のない返事になることがある
            # （2026-12-30 の実測で 30回中15回）。返事の最初の「[」まで書いて渡すと 30回中0回になった
            path = "/api/generate"
            body["prompt"] = gemma_prompt(body.pop("messages"))
            body["raw"] = True
            body.pop("think", None)
            stream.raw = "["
        req = urllib.request.Request(self.url + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})

        sent_face = [False]

        def give(sentences):
            calls = [(stream.emotion, stream.spec, s) for s in sentences]
            if stream.spec is not None and not sent_face[0] and stream.sentences and not sentences:
                calls.append((stream.emotion, stream.spec, None))   # 話しはじめたあとに届いた顔
            for emotion, spec, sentence in calls:
                if spec is not None:
                    sent_face[0] = True
                if on_sentence:
                    try:
                        on_sentence(emotion, spec, sentence)
                    except Exception as e:  # 話す側の失敗で、返事づくりを止めない
                        print(f"[会話] 文を話せませんでした（{e}）")

        t0 = time.monotonic()
        t_first, empty = None, 0
        warm = history and time.monotonic() - self._last_ok < 3600
        try:
            with urllib.request.urlopen(req, timeout=self.QUIET if warm else self.timeout) as r:
                for line in r:   # 1行に1つの JSON（"done": true で終わり）
                    if not line.strip():
                        continue
                    part = json.loads(line.decode("utf-8"))
                    if part.get("error"):
                        raise BrainError("sad", "ごめんね、うまく かんがえられなかった。")
                    if t_first is None:
                        t_first = time.monotonic() - t0
                    chunk = part.get("response") or part.get("message", {}).get("content", "")
                    empty = 0 if chunk.strip() else empty + 1
                    if empty >= self.EMPTY_PARTS and not stream.sentences:
                        return stream.emotion, ""
                    give(stream.feed(chunk))
                    if part.get("done"):
                        self._log_stats(part, t_first)
                    if stream.finished or part.get("done"):
                        break   # 話す文と顔がそろったら、つづきは作らせない（接続を閉じると止まる）
            give(stream.finish())
            if stream.finished and t_first is not None:
                print(f"[時間] Ollama: 最初の文字まで {t_first:.1f}秒 / ぜんぶで {time.monotonic() - t0:.1f}秒"
                      f"（{len(stream.raw)}文字で打ち切り）")
        except urllib.error.HTTPError as e:
            print(f"[会話] Ollama エラー {e.code}: {e.read().decode('utf-8', 'ignore')[:200]}")
            raise BrainError("sad", "ごめんね、うまく かんがえられなかった。")
        except (OSError, ValueError) as e:  # つながらない・時間切れ・途中で切れた
            if warm and isinstance(e, TimeoutError) and not stream.sentences:
                print(f"[会話] {self.QUIET:.0f}秒 なにも来ないので、考えなおします")
                return stream.emotion, ""
            if stream.sentences:   # もう話しはじめていれば、そこまでを返事にする
                print(f"[会話] Ollama の返事が途中で切れました（{e}）")
                return stream.emotion, stream
            print(f"[会話] Ollama ({self.url}) につながりません（{e}）")
            raise BrainError("sad", "ごめんね、かんがえる コンピューターに つながらないみたい。",
                             offline=True)
        if stream.skill:
            self._last_ok = time.monotonic()
            return stream.emotion, stream
        if stream.unsafe and not stream.sentences:
            print(f"[会話] 安全のため言いかえました: {stream.raw}")
            return SAFE_REPLY
        if stream.unsafe:
            print(f"[会話] 安全のため、とちゅうで止めました: {stream.raw}")
        if not stream.sentences and stream.raw in ("", "["):
            return stream.emotion, ""
        if not stream.sentences:
            # 決まった形で文が取り出せなかった: 生の出力をログに残し、ふつうの読み方で取り出してみる
            print(f"[会話] 返事の形が読めませんでした: {stream.raw[:300]!r}")
            _, rest = expression.parse(_THINK_RE.sub("", stream.raw))
            return stream.emotion, _TAG_RE.sub("", _SPEC_RE_ANY.sub("", rest)).split("{")[0]
        self._last_ok = time.monotonic()
        return stream.emotion, stream

    @staticmethod
    def _log_stats(part, t_first):
        """Ollama のくわしい時間（どこが遅いかを見る用）。"""
        ns = 1e9
        print(f"[時間] Ollama: 最初の文字まで {t_first or 0:.1f}秒"
              f" / 読みこみ {part.get('load_duration', 0) / ns:.1f}秒"
              f" / 指示 {part.get('prompt_eval_count', 0)}トークン {part.get('prompt_eval_duration', 0) / ns:.1f}秒"
              f" / 作る {part.get('eval_count', 0)}トークン {part.get('eval_duration', 0) / ns:.1f}秒")

    def warm_up(self):
        """モデルを Mac のメモリに読みこんでおく（読みこみに4秒ほどかかるので、話しかけられる前に）。"""
        def run():
            try:
                self._post("/api/generate", {"model": self.model, "keep_alive": KEEP_ALIVE,
                                              "options": {"num_ctx": NUM_CTX}}, 60)
            except OSError:
                pass
        threading.Thread(target=run, daemon=True).start()


class SimpleBrain:
    """AI を使わない、決まった受け答え（簡単会話モード）。Pi だけで動き、ネットも不要。

    Mac の Ollama などにつながらないときに、代わりに答える。
    """

    vision = False
    NOTICE_EVERY = 600.0  # 「いまは簡単なおはなしだけ」と伝える間隔（秒）

    # (含まれていたら反応する言葉, 感情, 返事の候補)。上にあるものほど優先。
    RULES = [
        (("ナイフ", "ほうちょう", "包丁", "マッチ", "ライター", "ひあそび", "火あそび",
          "くすり", "薬", "ベランダ", "コンセント", "しらないひと", "知らない人"),
         "neutral", ["それは あぶないかも。おうちの人に きいてね。"]),
        (("いたい", "痛い", "かなしい", "悲しい", "えーん", "こわい", "怖い"),
         "sad", ["だいじょうぶ？ おうちの人に おしえてあげてね。"]),
        (("なまえ", "名前", "だれ", "誰"), "joy", ["ぼくは {name} だよ！ よろしくね。"]),
        (("おはよう",), "joy", ["おはよう！ きょうも げんきだね。"]),
        (("こんにちは", "こんちは", "やあ", "ハロー"), "joy", ["こんにちは！ あえて うれしいな。"]),
        (("こんばんは",), "joy", ["こんばんは！"]),
        (("おやすみ",), "sleepy", ["おやすみなさい。いいゆめ みてね。"]),
        (("ばいばい", "バイバイ", "またね", "さようなら"), "sad", ["またね！ また あそぼうね。"]),
        (("ありがとう",), "love", ["どういたしまして！"]),
        (("すき", "好き"), "love", ["ぼくも だいすき！"]),
        (("おなか", "すいた", "ごはん"), "joy", ["おなか すいたね。おうちの人に きいてみよう！"]),
        (("ねむい", "眠い"), "sleepy", ["ねむいね。ゆっくり やすもうね。"]),
        (("できた", "したよ", "たのしかった", "楽しかった", "いった", "行った"),
         "joy", ["すごいね！", "わあ、よかったね！", "たのしそう！"]),
        (("？", "?", "なに", "何", "どうして", "なんで"),
         "think", ["うーん、なんだろう。あとで いっしょに しらべよう！"]),
    ]
    AIZUCHI = [("joy", "そうなんだ！"), ("surprise", "へえ、もっと おしえて！"),
               ("joy", "うんうん！"), ("love", "おはなし してくれて うれしいな。")]

    def __init__(self, name="ピコ"):
        self.name = name
        self.last_notice = -1e9

    def reply(self, text, image_jpeg=None):
        for words, emotion, answers in self.RULES:
            if contains_any(text, words):
                return emotion, random.choice(answers).format(name=self.name)
        now = time.monotonic()
        if now - self.last_notice > self.NOTICE_EVERY:
            self.last_notice = now
            return "sad", "いまは あたまの コンピューターが おやすみ ちゅう。かんたんな おはなしなら できるよ。"
        return random.choice(self.AIZUCHI)


def make_brain(kind="ollama", model=None, name="ピコ", ollama_url=OLLAMA_URL):
    """kind: ollama（Mac などの Ollama）/ claude / simple（決まった受け答えだけ）。

    ollama と claude は、つながらないとき自動で簡単会話モードに切り替わる。
    """
    if kind == "simple":
        return SimpleBrain(name)
    if kind == "claude":
        brain = ClaudeBrain(model or DEFAULT_MODEL, name)
    else:
        brain = OllamaBrain(model or OLLAMA_MODEL, ollama_url, name)
    brain.fallback = SimpleBrain(name)
    brain.variety = Variety()
    return brain


# ---------------------------------------------------------------- 話す
def _first_existing(paths):
    for p in paths:
        if p and os.path.exists(p):
            return p
    return None


class Voice:
    """Open JTalk で読み上げ、再生中の音量を口の動きに使う。"""

    def __init__(self, voice=None, pitch=2.0, speed=1.0, play=True, device=None):
        self.bin = shutil.which("open_jtalk")
        if not self.bin:
            raise RuntimeError("open_jtalk がありません（sudo apt install open-jtalk ...）")
        self.dic = _first_existing(["/var/lib/mecab/dic/open-jtalk/naist-jdic",
                                    "/usr/share/open-jtalk/dic"])
        self.voice = _first_existing([voice,
                                      "/usr/share/hts-voice/mei/mei_normal.htsvoice",
                                      "/usr/share/hts-voice/nitech-jp-atr503-m001/"
                                      "nitech_jp_atr503_m001.htsvoice"])
        if not (self.dic and self.voice):
            raise RuntimeError("Open JTalk の辞書か声のファイルが見つかりません")
        self.pitch, self.speed, self.play = pitch, speed, play
        self.device = device      # None はシステム標準（setup_audio.sh 後はエコー除去の出口）
        self._channels = None
        self._env, self._start, self._fps = None, 0.0, 30

    def synth(self, text):
        """読み上げた音声 (int16 の配列, サンプリング周波数) を返す。"""
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "out.wav")
            subprocess.run([self.bin, "-x", self.dic, "-m", self.voice,
                            "-fm", str(self.pitch), "-r", str(self.speed), "-ow", path],
                           input=text.encode("utf-8"), check=True, capture_output=True)
            with wave.open(path) as w:
                rate = w.getframerate()
                data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        return data, rate

    @staticmethod
    def envelope(data, rate, fps=30):
        """1/fps 秒ごとの音量 (0..1)。"""
        step = max(1, rate // fps)
        n = len(data) // step
        if n == 0:
            return np.zeros(1)
        rms = np.sqrt((data[: n * step].astype(np.float32).reshape(n, step) ** 2).mean(axis=1))
        return np.clip(rms / (np.percentile(rms, 95) + 1e-6), 0, 1)

    def speak(self, text):
        self.play_audio(*self.synth(fix_reading(text)))

    def play_audio(self, data, rate):
        """synth() で作った音を再生し、終わるまで待つ。"""
        self._env = self.envelope(data, rate, self._fps)
        self._start = time.monotonic()
        try:
            if self.play:
                import sounddevice as sd
                if self._channels is None:
                    self._channels = output_channels(self.device)
                sd.play(to_channels(data, self._channels), rate, device=self.device)
                # sd.wait() は、音の出口（PipeWire）の調子が悪いと終わらないことがある。
                # そのあいだマイクも閉じたままで、イモが何も聞かなくなっていた。長さ＋2秒で打ち切る
                limit = time.monotonic() + len(data) / rate + 2.0
                while sd.get_stream().active and time.monotonic() < limit:
                    time.sleep(0.05)
                if sd.get_stream().active:
                    print("[声] 再生が終わらないので止めます")
                    sd.stop()
            else:
                time.sleep(len(data) / rate)
        except Exception as e:
            print(f"[会話] 再生できませんでした（{e}）")
        finally:
            self._env = None

    def mouth_level(self):
        env = self._env
        if env is None:
            return 0.0
        i = int((time.monotonic() - self._start) * self._fps)
        return float(env[i]) if 0 <= i < len(env) else 0.0


def fix_name_accent(query, kana, accent=1):
    """VOICEVOX の読み方を直す: 名前（例「イモ」）で始まるまとまりは、accent 番目のあとで下がる。

    「イモ」は「イ」が高く「モ」で下がる（accent=1）。VOICEVOX はそう読まないことがあるので、
    名前で始まるまとまり（accent phrase）の下がる位置を書きかえる。"""
    n = len(kana)
    for ph in query.get("accent_phrases", []):
        moras = ph.get("moras", [])
        if len(moras) >= n and "".join(m.get("text", "") for m in moras[:n]) == kana:
            ph["accent"] = accent
    return query


def spot_words(name):
    """名前を Vosk の言葉の候補にする（ひらがな・カタカナ・別名）。「イモ」→ イモ・いも・芋。"""
    words = list(wake_variants(name))
    kata = "".join(chr(ord(c) + 0x60) if "ぁ" <= c <= "ゖ" else c for c in name)
    hira = "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in name)
    for w in (name, kata, hira):
        if w not in words:
            words.append(w)
    return tuple(words)


class VoicevoxVoice(Voice):
    """VOICEVOX（Mac などで動かす無料の読み上げソフト）で、子どもっぽい自然な声にする。

    VOICEVOX に つながらないときは、Open JTalk の声で話す（だまってしまわないように）。
    声（speaker）の番号は http://<Mac>:50021/speakers で一覧できる。3 = ずんだもん。
    使うときはクレジット表記が必要（例「VOICEVOX:ずんだもん」）。README 参照。
    """

    RETRY = 30.0   # つながらなかったら、この秒数は Open JTalk を使う

    def __init__(self, url, speaker=3, speed=1.0, pitch=0.0, play=True, device=None, fallback=None,
                 volume=None):
        self.url, self.speaker = url.rstrip("/"), int(speaker)
        # 声の大きさ（1.0 がふつう。小さいスピーカーなら 1.5〜2.0）。ROBOT_VOICEVOX_VOLUME でも変えられる
        self.volume = float(volume if volume is not None else os.environ.get("ROBOT_VOICEVOX_VOLUME", "1.0"))
        self.v_speed, self.v_pitch = speed, pitch
        self.play, self.device, self.fallback = play, device, fallback
        self._channels = None
        self._env, self._start, self._fps = None, 0.0, 30
        self._down_until = 0.0
        self.name_kana = "イモ"   # 自分の名前は「イ」が高く「モ」で下がる（頭高）。ROBOT_NAME_KANA で変えられる
        self.name_kana = os.environ.get("ROBOT_NAME_KANA", self.name_kana)

    def _post(self, path, params, body=None, timeout=10):
        import urllib.parse
        import urllib.request
        q = urllib.parse.urlencode(params)
        data = json.dumps(body).encode() if body is not None else b""
        req = urllib.request.Request(f"{self.url}{path}?{q}", data=data, method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()

    def synth(self, text):
        if time.monotonic() >= self._down_until:
            try:
                query = json.loads(self._post("/audio_query", {"text": text, "speaker": self.speaker}))
                query["speedScale"] = self.v_speed
                query["pitchScale"] = self.v_pitch
                query["volumeScale"] = self.volume
                fix_name_accent(query, self.name_kana)
                wav = self._post("/synthesis", {"speaker": self.speaker}, query, timeout=30)
                with wave.open(io.BytesIO(wav)) as w:
                    rate = w.getframerate()
                    data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
                    if w.getnchannels() > 1:
                        data = data.reshape(-1, w.getnchannels())[:, 0].copy()
                return data, rate
            except Exception as e:
                self._down_until = time.monotonic() + self.RETRY
                print(f"[声] VOICEVOX につながりません（{e}）。しばらく Open JTalk で話します")
        if self.fallback is None:
            raise RuntimeError("VOICEVOX につながらず、Open JTalk もありません")
        return self.fallback.synth(text)


def make_voice(voicevox_url=None, speaker=3, voice=None, pitch=2.0, device=None):
    """VOICEVOX の URL があればその声、なければ Open JTalk。"""
    try:
        jtalk = Voice(voice, pitch=pitch, device=device)
    except RuntimeError as e:
        if not voicevox_url:
            raise
        print(f"[声] Open JTalk は使えません（{e}）")
        jtalk = None
    if voicevox_url:
        return VoicevoxVoice(voicevox_url, speaker, device=device, fallback=jtalk)
    return jtalk


# ---------------------------------------------------------------- 聞く
class WhisperClient:
    """Mac などで動かす Whisper の書き起こしサーバー（tools/whisper_server.py）に音を送る。

    声ではなかったときは ""、つながらないときは None を返し、30秒は送らない
    （そのあいだは Vosk の文字を使う）。
    """

    RETRY = 30.0
    WARM_EVERY = 60.0   # しばらく使わないと Mac がモデルをメモリの外へ出し、次の1回に9秒かかることがある

    def __init__(self, url, timeout=12.0, clock=time.monotonic):
        self.url = url.rstrip("/")
        self.timeout = timeout
        self.clock = clock
        self.down_until = 0.0
        self.last_used = clock()

    def keep_warm(self):
        """使っていないあいだも、ときどき短い音を送って Whisper をメモリに置いておく。"""
        def run():
            while True:
                time.sleep(5)
                if self.clock() - self.last_used >= self.WARM_EVERY:
                    self.warm()
        threading.Thread(target=run, daemon=True).start()
        return self

    def warm(self, rate=16000):
        """短い「ピー」という音を書き起こしてもらう（結果は使わない）。"""
        self.last_used = self.clock()
        tone = (np.sin(np.arange(rate) * 2 * np.pi * 220 / rate) * 6000).astype(np.int16)
        try:
            with urllib.request.urlopen(self._request(tone.tobytes(), rate), timeout=30) as r:
                r.read()
            return True
        except (OSError, ValueError):
            return False

    @staticmethod
    def _wav(pcm_bytes, rate):
        out = io.BytesIO()
        with wave.open(out, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(pcm_bytes)
        return out.getvalue()

    def _request(self, pcm_bytes, rate):
        return urllib.request.Request(self.url + "/transcribe", data=self._wav(pcm_bytes, rate),
                                      headers={"Content-Type": "audio/wav"})

    def __call__(self, pcm_bytes, rate):
        if not pcm_bytes or self.clock() < self.down_until:
            return None
        self.last_used = self.clock()
        req = self._request(pcm_bytes, rate)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                text = json.loads(r.read().decode("utf-8")).get("text", "")
        except (OSError, ValueError) as e:
            print(f"[書き起こし] つながらないので Vosk を使います（{e}）")
            self.down_until = self.clock() + self.RETRY
            return None
        return text.replace(" ", "").replace("　", "").strip()  # "" = 声ではなかった


def loudest(pcm_bytes, rate=16000, frame=0.03):
    """30ms ごとの音の大きさ（RMS、0〜1）の最大。Whisper サーバーの loudest と同じ。"""
    x = np.frombuffer(pcm_bytes[:len(pcm_bytes) // 2 * 2], np.int16).astype(np.float32) / 32768
    n = max(1, int(rate * frame))
    if len(x) < n:
        return float(np.sqrt((x * x).mean())) if len(x) else 0.0
    return float(np.sqrt((x[:len(x) // n * n].reshape(-1, n) ** 2).mean(axis=1)).max())


def pick_rate(device=None, want=16000):
    """録音のサンプリングレート。音声認識モデルは 16kHz 用なので、録れるなら 16kHz で録る
    （44.1kHz を渡すと Vosk の中で変換が1回ふえ、聞き取りが少し悪くなる）。"""
    import sounddevice as sd
    try:
        sd.check_input_settings(device=device, samplerate=want, channels=1, dtype="int16")
        return want
    except Exception:
        return int(sd.query_devices(device, "input")["default_samplerate"])


class Ears:
    """マイクの音を Vosk で文字にする。

    ロボットが話している間（と話し終えて少しの間）は gate が閉じ、その間の音と、
    閉じる前に録りかけていた言葉の切れ端は捨てる（自分の声を拾わないため）。
    """

    MAX_UTTERANCE = 15.0   # 書き起こしに送る音の長さの上限（秒）
    PRE_ROLL = 1.0         # 話しはじめの前に残しておく音（秒）。言いはじめが切れないように
    LOUD_HOLD = 2.0        # 雑音より大きい音のあと、この秒数は音を捨てない（Vosk が気づかない小さな声のため）
    LOUD_RATIO = 3.0       # 部屋の雑音の何倍で「声かも」とみるか

    def __init__(self, model_path=DEFAULT_VOSK, device=None, rate=None, gate=None,
                 recognizer=None, transcriber=None, segmenter=None):
        self.device = device
        # segmenter: 話しはじめ・終わりを見つける係（robot.vad.Segmenter、Silero VAD）。
        # あれば Vosk より小さな声に強い。Vosk は Whisper が使えないときの文字の係になる。
        self.segmenter = segmenter
        self.async_stt = False       # listen() のときは書き起こしを別のスレッドで（耳を止めない）
        self.enroll_hint = None      # () -> 顔の登録中か（Vosk の「うん」「ちがう」が要るので休まない）
        self._jobs, self._done = queue.Queue(), queue.Queue()
        self._worker = None
        self._rough = []
        self.gate = gate or MicGate()
        # transcriber(pcm_bytes, rate) -> 文字 / ""（声ではない）/ None（使えない）。Mac の Whisper など。
        # Vosk は「話しはじめ・話し終わり」を見つける係になり、文字は transcriber のものを使う。
        self.transcriber = transcriber
        self.buf = bytearray()
        if recognizer is None:
            from vosk import KaldiRecognizer, Model, SetLogLevel
            SetLogLevel(-1)
            if not os.path.isdir(model_path):
                raise RuntimeError(f"音声認識モデルがありません: {model_path}（README 参照）")
            if rate is None:
                rate = pick_rate(device)
            self._model = Model(model_path)
            recognizer = KaldiRecognizer(self._model, rate)
        self.rate = rate or 16000
        self.spotter, self.spot_words = None, ()
        self.rec = recognizer
        self.q = queue.Queue()
        self._epoch = self.gate.epoch
        # on_listen(vosk の文字): 話し終わったのが分かった瞬間（書き起こしを待つ前）に呼ぶ。考える顔を早く出すため
        # on_unclear(): 声はしたのに書き起こしが「声ではない」と言ったときに呼ぶ
        self.on_listen = None
        self.on_unclear = None
        self.on_speech = None  # on_speech(): 話しはじめたのが分かった瞬間（すぐ「聞いてるよ」の顔に）
        self.lag = 0.0         # 録ってから処理するまでのおくれ（秒）。Pi が忙しいと大きくなる
        self.timing = {}       # 直前の発話の時間（話し終わり・書き起こしにかかった秒）
        self.floor = 0.0       # 部屋の雑音の大きさ（RMS、int16）
        self._quiet_left = 0   # あと何バイト「静か」が続けば、前の音を捨ててよいか
        self._loud_bytes = 0   # この発話で「声かも」だった音の長さ（バイト）

    # これより小さい音（30ms ごとの大きさの最大、0〜1）は書き起こしに送らない。
    # 2026-11-28 実際の音27件で、0.03 未満はどのモデルでも聞き取れず、聞き取れたのはほぼ 0.26 以上（最小 0.068）
    MIN_LOUD = float(os.environ.get("ROBOT_MIN_LOUD", "0.03"))
    # 区切った音（前後の余白 約1.2秒を含む）がこれより短いと、ちゃんとした言葉ではないとみる
    WEAK_SECONDS = 1.6
    SPOT_MAX = 2.5   # 名前だけの呼びかけとみなす発話の長さ（秒）の上限
    SPOT_CONF = 0.9  # Vosk の自信がこれより低ければ、名前とみなさない

    def spot_name(self, words, recognizer=None):
        """名前だけの呼びかけ（「イモ」）を Vosk で見つける係を足す。

        Whisper は「イモ」のような短い1語を、よく別の言葉（外国語など）にしてしまい、空になる。
        Vosk に「この言葉かそれ以外か」だけを選ばせると、短い1語に強い。"""
        self.spot_words = tuple(words)
        if recognizer is None:
            from vosk import KaldiRecognizer
            model = getattr(self, "_model", None)
            if model is None:
                return self
            recognizer = KaldiRecognizer(model, self.rate,
                                         json.dumps(list(self.spot_words) + ["[unk]"], ensure_ascii=False))
            recognizer.SetWords(True)   # 言葉ごとの自信（conf）を見る
        self.spotter = recognizer
        return self

    def _spotted(self):
        """名前が聞こえたら、その言葉。なければ ""。"""
        if self.spotter is None:
            return ""
        r = json.loads(self.spotter.FinalResult())
        self.last_spot = " ".join(f"{w.get('word')}({w.get('conf', 1.0):.2f})"
                                  for w in r.get("result", [])) or r.get("text", "")
        words = [w for w in r.get("result", []) if w.get("word") != "[unk]"]
        heard = r.get("text", "").replace("[unk]", "").split()
        if len(heard) != 1 or heard[0] not in self.spot_words:
            return ""
        # 話し声の中の「いも」に似た音で起きないよう、名前だけで、自信が高いときにかぎる
        if words and min(w.get("conf", 1.0) for w in words) < self.SPOT_CONF:
            return ""
        if len(r.get("result", [])) > 1:  # 名前のほかにも何か言っていた（[unk]）
            return ""
        return heard[0]

    def mute(self, on):
        """on=True で閉じる。False で開く（実際に聞きはじめるのは余韻の時間のあと）。"""
        if on:
            self.gate.close()
        else:
            self.gate.open()

    def on_audio(self, pcm_bytes):
        """録音スレッドから呼ばれる。閉じている間の音は捨てる。"""
        if self.gate.is_open():
            self.q.put((self.gate.epoch, pcm_bytes, time.monotonic()))

    def process(self, item):
        """録った音を1つ認識器に渡す。一区切りの発話が終わったら文字を返す。"""
        epoch, pcm_bytes = item[0], item[1]
        if len(item) > 2:
            self.lag = time.monotonic() - item[2]   # 録ってから処理するまでのおくれ（秒）
        if epoch != self.gate.epoch or not self.gate.is_open():
            return None                       # 話す前に録った音・話している間の音
        if epoch != self._epoch:              # 話したあと最初の音: 途中経過を捨てる
            self.rec.Reset()
            if self.spotter is not None:
                self.spotter.Reset()
            self.buf.clear()
            self._rough = []
            if self.segmenter:
                self.segmenter.reset()
            self._epoch = epoch
        if self.segmenter:
            return self._process_vad(epoch, pcm_bytes)
        if self.transcriber:
            self.buf += pcm_bytes
            limit = int(self.rate * self.MAX_UTTERANCE) * 2
            if len(self.buf) > limit:
                del self.buf[:len(self.buf) - limit]
            self._watch_level(pcm_bytes)
        if not self.rec.AcceptWaveform(pcm_bytes):
            if self.transcriber and not self._partial() and self._quiet_left <= 0:
                # まだだれも話していない: 雑音を送らないよう、直前の少しだけ残す
                keep = int(self.rate * self.PRE_ROLL) * 2
                if len(self.buf) > keep:
                    del self.buf[:len(self.buf) - keep]
            return None
        text = json.loads(self.rec.Result()).get("text", "").replace(" ", "")
        audio, self.buf = bytes(self.buf), bytearray()
        # Vosk が文字にできなくても、雑音よりはっきり大きい音が 0.3 秒以上あれば、小さな声かもしれない
        rough = text  # Vosk の当て推量（「うん」のような短い返事は Whisper が空にしやすい）
        maybe_voice = self._loud_bytes >= int(self.rate * 0.3) * 2
        self._loud_bytes = 0
        if text and self.on_listen:
            self.on_listen(text)
        if (text or maybe_voice) and self.transcriber:  # 声らしいときだけ送る（雑音は送らない）
            better = self.transcriber(audio, self.rate)
            if better is not None:  # "" は「声ではなかった」。Vosk の当て推量は使わない
                text = better
                if not text and self.on_unclear:
                    self.on_unclear(rough)
        if text and self.gate.is_open() and self.gate.epoch == epoch:
            return text
        return None

    def _process_vad(self, epoch, pcm_bytes):
        """Silero VAD で区切る。Vosk は横で聞いて、当て推量の文字（rough）を作るだけ。"""
        was_speaking = self.segmenter.speaking
        audio = self.segmenter.feed(pcm_bytes)
        if self.segmenter.speaking and not was_speaking and self.on_speech:
            self.on_speech()
        # Vosk は重いので、だれかが話している間だけ動かす（Pi 4 の CPU が足りず、音の処理がおくれていた）。
        # 書き起こし（Whisper）が使えて、音がたまっているときは休む（文字は Whisper が作る）
        catching_up = (self.transcriber is not None and self.q.qsize() > self.CATCH_UP
                       and not (self.enroll_hint and self.enroll_hint()))
        if (self.segmenter.speaking or audio is not None) and not catching_up:
            chunks = list(self.segmenter.buf) if not was_speaking else [pcm_bytes]  # 話しはじめは前の音から
            for c in chunks:
                if self.rec.AcceptWaveform(c):
                    self._rough.append(json.loads(self.rec.Result()).get("text", ""))
                if self.spotter is not None:
                    self.spotter.AcceptWaveform(c)
        if audio is None:
            if not was_speaking and not self.segmenter.speaking:
                self._rough = []
            return None
        self._rough.append(json.loads(self.rec.FinalResult()).get("text", ""))
        spotted = self._spotted()
        if len(audio) / 2 / self.rate > self.SPOT_MAX:
            spotted = ""
        rough, self._rough = "".join(self._rough).replace(" ", ""), []
        t_end = time.monotonic()
        self.timing = {"end": t_end, "lag": self.lag, "stt": 0.0}
        if self.on_listen:
            self.on_listen(rough)
        if self.transcriber and self.async_stt:
            # 書き起こし（Mac まで 0.4〜2秒）を待つあいだも、耳は次の音を聞きつづける。
            # 前はここで待っていたので音がたまり、「処理がおくれています」で捨てられて言葉がくずれていた
            self._jobs.put((epoch, audio, rough, spotted, t_end))
            return None
        return self._finish(epoch, audio, rough, spotted, t_end)

    def _stt_worker(self):
        while True:
            job = self._jobs.get()
            try:
                text = self._finish(*job)
            except Exception as e:
                print(f"[耳] 書き起こしのエラー: {e}")
                text = None
            if text:
                self._done.put(text)

    def _finish(self, epoch, audio, rough, spotted, t_end):
        """区切った音を文字にする（Whisper、だめなら Vosk の当て推量）。"""
        text = rough
        if self.transcriber:
            peak = loudest(audio)
            # 小さい・短い音（物音・遠くの声・イモ自身の声の残り）は、聞きとれなくても「？」を出さない
            weak = peak < self.MIN_LOUD or len(audio) / 2 / self.rate < self.WEAK_SECONDS
            if peak < self.MIN_LOUD:   # 遠い声・ささやき: Whisper でも聞き取れず、作り話の元になる
                print(f"[耳] 声が小さいので書き起こしません（いちばん大きい所 {peak:.3f}）")
                better = ""
            else:
                better = self.transcriber(audio, self.rate)
            self.timing["stt"] = time.monotonic() - t_end
            if better is not None:  # "" は「声ではなかった」。Vosk の当て推量は使わない
                text = better
                if not text and self.spotter is not None:  # なぜ名前に気づかなかったかを見るため
                    print(f"[耳] Whisper は空。名前の見張り: {getattr(self, 'last_spot', '') or '何もなし'}"
                          f"（{len(audio) / 2 / self.rate:.1f}秒）")
                if not text and spotted:  # Whisper は空でも、短い発話で名前だけ聞こえていた: 呼ばれた
                    print(f"[耳] 名前だけ聞こえた（Vosk: {spotted}）")
                    text = spotted
                if not text and self.on_unclear:
                    self.on_unclear(rough, weak)
        if text and self.gate.is_open() and self.gate.epoch == epoch:
            return text
        return None

    def _watch_level(self, pcm_bytes):
        """音の大きさを見て、部屋の雑音の大きさを覚え、声らしい音のあとはしばらく音を捨てない。"""
        x = np.frombuffer(pcm_bytes[:len(pcm_bytes) // 2 * 2], np.int16).astype(np.float32)
        if not len(x):
            return
        rms = float(np.sqrt((x * x).mean()))
        if self.floor <= 0:
            self.floor = rms
        elif rms < self.floor * 1.5:          # 静かなときだけ、ゆっくり雑音の大きさを合わせる
            self.floor += (rms - self.floor) * 0.05
        elif rms > self.floor * 6:            # 大きな音が続いても、少しずつ上がる
            self.floor += (rms - self.floor) * 0.002
        if rms > max(self.floor * self.LOUD_RATIO, 150):
            self._loud_bytes += len(pcm_bytes)
            self._quiet_left = int(self.rate * self.LOUD_HOLD) * 2
        else:
            self._quiet_left -= len(pcm_bytes)

    def _partial(self):
        """Vosk が今なにか聞き取りかけているか。"""
        try:
            return bool(json.loads(self.rec.PartialResult()).get("partial", "").strip())
        except (AttributeError, ValueError):
            return True

    def accept(self, pcm_bytes):
        """（互換用）今の状態で音を1つ渡す。"""
        return self.process((self.gate.epoch, pcm_bytes))

    STALL = 10.0        # マイクの音がこの秒数こなければ、録音を開きなおす
    BACKLOG = 80        # 処理が追いつかず、たまった音がこれ以上なら古い音を捨てる（8秒ぶん）
    # 捨てると話の途中で区切りがやり直しになり、言葉がくずれる。少しおくれても捨てないほうがよい。
    # たまった音がこれ以上のあいだは Vosk の当て推量を休み、声の区切り（Silero VAD）だけで追いつく
    CATCH_UP = 8
    HEARTBEAT = 300.0   # この秒数ごとに「耳は動いている」とログに出す

    capture_cmd = None   # 例 ["arecord", ...]。あれば録音を別のプログラムにまかせる（下の _capture）
    overflows = 0        # 録音で音を取りこぼした回数（ログ用）

    @contextlib.contextmanager
    def _capture(self):
        """マイクの音を on_audio に流しつづける。

        capture_cmd があれば arecord などの別プログラムで録音し、パイプで受けとる。
        Pi 4 では画面の描画で Python が忙しく、sounddevice の録音がまにあわずに音が欠け、
        声が声らしく聞こえなくなっていた（VAD も Whisper も空になる）。別プログラムなら、
        Python が少し遅れても音はパイプにたまり、欠けない。"""
        if self.capture_cmd:
            proc = subprocess.Popen(self.capture_cmd, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL)
            try:
                import fcntl
                fcntl.fcntl(proc.stdout.fileno(), 1031, 1 << 20)  # F_SETPIPE_SZ: 1MB（約30秒ぶん）
            except Exception:
                pass
            block = int(self.rate * 0.1) * 2

            def reader():
                while True:
                    data = proc.stdout.read(block)
                    if not data:
                        break
                    self.on_audio(data)

            threading.Thread(target=reader, daemon=True).start()
            try:
                yield
            finally:
                proc.kill()
                proc.wait()
            return
        import sounddevice as sd

        def callback(indata, frames, t, status):
            if status and status.input_overflow:
                self.overflows += 1
            self.on_audio(bytes(indata))

        with sd.RawInputStream(samplerate=self.rate, blocksize=int(self.rate * 0.1),
                               device=self.device, dtype="int16", channels=1,
                               callback=callback, latency="high"):
            yield

    def listen(self):
        """発話ごとに文字を返すジェネレーター。

        実機で、数時間たつと何も聞かなくなることがあった（原因は調査中）。そこで
        - マイクの音が STALL 秒こなければ、録音を開きなおす
        - 処理がおくれて音がたまったら、古い音を捨てて今の音から聞く
        - ときどき、耳が動いていることと、たまっている音の数をログに出す
        """
        last_beat = time.monotonic()
        if self.transcriber and self.segmenter and self._worker is None:
            self.async_stt = True
            self._worker = threading.Thread(target=self._stt_worker, daemon=True)
            self._worker.start()
        while True:
            try:
                with self._capture():
                    while True:
                        try:
                            item = self.q.get(timeout=self.STALL)
                        except queue.Empty:
                            if self.gate.is_open():
                                print(f"[耳] {self.STALL:.0f}秒 マイクの音がこないので、開きなおします")
                                break
                            continue          # 話している間（ゲートが閉じている）は音がこなくてよい
                        backlog = self.q.qsize()
                        if backlog > self.BACKLOG:
                            print(f"[耳] 処理がおくれています（{backlog} 個たまった）。古い音を捨てます")
                            while self.q.qsize() > 2:
                                try:
                                    self.q.get_nowait()
                                except queue.Empty:
                                    break
                            if self.segmenter:  # 途中で音が抜けたので、区切りはやりなおす
                                self.segmenter.reset()
                                self.rec.Reset()
                                self._rough = []
                        now = time.monotonic()
                        if now - last_beat > self.HEARTBEAT:
                            last_beat = now
                            extra = ""
                            if self.segmenter and hasattr(self.segmenter, "stats"):
                                prob, level = self.segmenter.stats()
                                extra = f"、声らしさ 最大 {prob:.2f}・音の大きさ 最大 {level:.2f}"
                            if self.overflows:
                                extra += f"、音の取りこぼし {self.overflows} 回"
                                self.overflows = 0
                            print(f"[耳] 聞いています（たまった音 {backlog}{extra}）")
                        text = self.process(item)
                        if text:
                            yield text
                        while not self._done.empty():   # 別のスレッドで書き起こしおえた言葉
                            yield self._done.get_nowait()
            except Exception as e:  # 録音が止まった・デバイスが抜けた
                print(f"[耳] 録音のエラー: {e}。2秒後に開きなおします")
                time.sleep(2)


# ---------------------------------------------------------------- まとめ役
def _takes(fn, name):
    import inspect
    try:
        return name in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


class Conversation:
    """聞いて・考えて・話す。顔への指示は events に積み、表示側が毎フレーム取り出す。"""

    FOLLOW_UP = 15.0  # 返事のあとこの秒数は、顔が見えなくても続けて聞く
    CALLED = ("なあに？", "はーい！", "よんだ？", "いるよー！", "どうしたの？", "はいはーい！", "なになに？")
    AGAIN = ("ん？ よんだ？ もういっかい いって？", "あれ、いま なんて いったの？",
             "ごめん、ききとれなかった。もういっかい！", "はーい！ もうすこし おおきな こえで いって？")
    FOLLOW_UP_QUESTION = 30.0  # イモが質問で終わったときは長めに（子どもは考えてから答える）

    def __init__(self, brain, voice=None, ears=None, get_image=None, is_attended=None,
                 wake_words=(), faces=None, memory=None, language=None):
        self.brain, self.voice, self.ears = brain, voice, ears
        self.memory = memory              # Memory（前に話したことをおぼえる）/ None
        self.language = language          # Language（話し方に合わせる。数字だけ数える）/ None
        self.get_image = get_image        # () -> JPEG bytes / None
        self.is_attended = is_attended    # () -> 人がこちらを見ているか
        self.wake_words = tuple(v for w in wake_words for v in wake_variants(w))
        self.faces = faces                # FaceRecognizer（顔をおぼえる機能）/ None
        self.enroll = None
        if faces is not None:
            from .faces import EnrollDialog
            self.enroll = EnrollDialog(faces, show=lambda t: self.events.put(("caption", t)))
        self.artist = None                # drawing.Artist（お絵かき）/ None
        self.skills = None                # skills.Skills（会話から選ぶ機能）/ None
        self.is_sleeping = None           # () -> 眠っているか。眠っているあいだは名前を呼ばれたときだけ返事
        self._pick = Picker()             # 決まった受け答えを、直前と同じにしない
        self.events = queue.Queue()
        self.last_reply = 0.0
        self.asked = False   # 最後の返事が「？」で終わったか
        self._speak_lock = threading.Lock()
        self._thinking = False
        if ears is not None:
            ears.on_listen = self._on_listen
            ears.on_unclear = self._on_unclear
            ears.on_speech = self._on_speech
            ears.enroll_hint = lambda: bool(self.enroll and self.enroll.active)

    def _expecting(self):
        """いま話しかけられていそうか（顔が見える・返事のすぐあと・顔の登録中）。"""
        if self.asleep():
            return False
        return bool((self.enroll and self.enroll.active)
                    or time.monotonic() - self.last_reply < self.follow_up()
                    or (self.is_attended and self.is_attended()))

    def _on_speech(self):
        """声がしはじめた瞬間。耳をすます顔（話しかけられていそうなときだけ）。"""
        if self._expecting():
            self.events.put(("hearing", 0))

    def _on_listen(self, rough_text):
        """話し終わった直後（文字になる前）。返事をしそうなら、すぐ考える顔にする。"""
        if rough_text:
            self._thinking = self.should_reply(rough_text)
        else:  # Vosk は文字にできなかったが、声はした（Silero VAD）。待っている相手なら考える顔に
            self._thinking = self._expecting()
        if self._thinking:
            # 「聞いて考えはじめた」顔。まだ返事するか分からないので、前の返事の字幕は消さない
            self.events.put(("listen", 4))

    def _on_unclear(self, rough="", weak=False):
        """声はしたけれど聞き取れなかった。待っている相手に分かるようにする。

        顔の登録で「あってる？」と聞いたあとは、Vosk が「うん」「ちがう」と聞いていればそれを使う。
        weak: 小さい・短い音だった。話しかけられたとは言えないので「？」は出さず、考える顔をやめるだけ
        （前は物音やイモ自身の声の残りにも「ん？ もういっかい いって？」と出し、こちらが話していないのに
        聞き返されて、会話がちぐはぐになっていた）。
        """
        thinking, self._thinking = self._thinking, False
        if self.telling():     # お話の途中の物音では、聞き返さない
            return
        called = bool(rough and self.wake_words and is_called(rough, self.wake_words))
        if self.asleep() and not called:  # 眠っているあいだの物音・話し声には反応しない
            return
        if (rough and self.wake_words and is_called(rough, self.wake_words)
                and not (self.enroll and self.enroll.active)):
            # 「イモ…」と呼ばれたのに、そのあとが聞き取れなかった: 呼ばれたことには答えて、もう一度聞く
            self.events.put(("heard", 0))
            self._answer("confused", self._pick("again", self.AGAIN))
        elif (self.enroll and self.enroll.active and self.enroll.state == "confirm" and rough
                and (is_yes(rough) or is_no(rough))):
            self.handle(rough)
        elif self.enroll and self.enroll.active:  # 名前を待っている: 声と字幕で聞きなおす（何回かまで）
            self.enroll.on_unclear(self._answer)
        elif thinking and weak:
            self.events.put(("neutral", 0.5))
        elif thinking:  # 聞き取れなかったことを、はっきり見せる（？の顔と字幕）
            print("[聞きとれず] もういっかい たのむ")
            self.events.put(("unclear", 0))
            self.events.put(("confused", 2.0))
            self.events.put(("caption", "ん？ もういっかい いって？"))

    def start(self):
        # 字幕の読みの辞書は、最初の1回だけ Pi で3秒ほどかかる。話しかけられる前に読んでおく
        jtalk = getattr(self.voice, "fallback", None) or self.voice
        if getattr(jtalk, "dic", None):
            threading.Thread(target=hiragana, args=("今日", jtalk, 15), daemon=True).start()
        threading.Thread(target=self._run, daemon=True).start()
        return self

    def _run(self):
        # 耳と返事を別のスレッドにする。前は返事（Ollama で数秒〜十数秒）を待つあいだ耳が止まり、
        # マイクの音がたまって「処理がおくれています」で捨てられていた（考えているあいだの言葉が消えた）。
        heard = queue.Queue()
        threading.Thread(target=self._reply_loop, args=(heard,), daemon=True).start()
        if getattr(self.ears, "on_unclear", None):  # 「聞きとれず」も返事と同じスレッドで（順番がまざらないように）
            self.ears.on_unclear = lambda rough="", weak=False: heard.put(
                (lambda r: self._on_unclear(r, weak), rough))
        for text in self.ears.listen():
            heard.put((self.handle, text))

    def _reply_loop(self, heard):
        while True:
            fn, text = heard.get()
            try:
                fn(text)
            except Exception as e:  # 1回失敗しても聞き続ける
                print(f"[会話] エラー: {e}")

    def asleep(self):
        return bool(self.is_sleeping and self.is_sleeping())

    def should_reply(self, text):
        if self.enroll and self.enroll.active:  # 顔の登録の途中（「うん」も聞く）
            return True
        if is_called(text, self.wake_words):  # 「芋」1文字でも呼ばれたことになる（「イモが…」はのぞく）
            return True
        if self.asleep():  # 眠っているあいだは、名前を呼ばれたときだけ起きて返事する
            return False
        if len(text) < 2:
            return False
        if time.monotonic() - self.last_reply < self.follow_up():
            return True
        return self.is_attended is None or self.is_attended()

    def follow_up(self):
        """返事のあと、顔が見えなくても続けて聞く秒数。イモが聞き返したあとは長めに待つ。"""
        return self.FOLLOW_UP_QUESTION if self.asked else self.FOLLOW_UP

    def telling(self):
        """絵つきのお話を読んでいる途中か。"""
        story = self.skills.get("story") if self.skills else None
        return story if story and story.active else None

    def handle(self, text):
        story = self.telling()
        if story:       # お話の途中: 「やめて」か名前を呼ばれたら終わる。ほかの声には返事しない
            self._thinking = False
            self.events.put(("neutral", 0.5))
            if story.hear(text, self):
                print(f"[お話] やめました（{text}）")
                self.events.put(("heard", 0))
                self._answer("neutral", "わかった。おはなしは ここまでに するね。")
            else:
                print(f"[聞こえた（お話の途中）] {text}")
            return None
        if not self.should_reply(text):
            print(f"[聞こえた（無視）] {text}")
            if self._thinking:
                self._thinking = False
                self.events.put(("neutral", 0.5))
            return None
        print(f"[聞こえた] {text}")
        self._thinking = False
        self.events.put(("ack", 0))  # 聞きとれたよ（小さくうなずく）
        if (self.wake_words and is_just_call(text, self.wake_words)
                and not (self.enroll and self.enroll.active)):
            # 名前を呼ばれただけ: 考えずにすぐ「なあに？」。そのあと少しのあいだは顔が見えなくても聞く
            self.events.put(("heard", 0))
            self._answer("excited", self._pick("called", self.CALLED))
            return "excited", "なあに？"
        self.events.put(("heard", 0))
        gesture = gesture_for(text)
        if gesture:
            self.events.put(("gesture", gesture))
        if self.enroll and self.enroll.handle(text, self._answer):
            return None
        if self.memory and wants_forget(text):  # 「いまの わすれて」：この会話はおぼえない
            self.memory.drop_session()
            self._answer("neutral", "わかった。いまの おはなしは わすれるね。")
            return None
        if self.artist and self._maybe_draw(text):
            return None
        if self.skills:      # 決まった頼み方なら、AI を待たずに
            hit = self.skills.direct(text)
            if hit:
                self._use_skill(*hit, text)
                return None
        self.events.put(("think", 60))
        image = None
        if self.get_image and wants_look(text) and self.brain.vision:
            image = self.get_image()
        t_ask = time.monotonic()
        emotion, answer, params = self._think_and_speak(self._with_speaker(text), image, t_ask)
        chosen = getattr(self.brain, "last_skill", None)
        if chosen:           # AI が機能を選んだ
            if params:
                self.events.put(("uncompose", 0.3))
            self._use_skill(*chosen, text)
            return None
        if self.memory:
            self.memory.add_turn(text, answer)
        if self.language:
            self.language.on_turn(text, answer)
        if params:
            self.events.put(("uncompose", 1.5))
        self.events.put((emotion, 1.5))
        self.last_reply = time.monotonic()
        self.asked = answer.rstrip().endswith(("？", "?"))
        return emotion, answer

    def _use_skill(self, name, arg, text):
        print(f"[できること] {name}: {arg}")
        try:
            spoken = self.skills.get(name).run(arg, text, self)
        except Exception as e:
            print(f"[できること] {name} でエラー: {e}")
            self._answer("sad", "ごめんね、うまく できなかった。")
            return
        if spoken:
            self.remember(text, name, arg, spoken)

    def remember(self, text, name, arg, spoken):
        if hasattr(self.brain, "remember"):
            self.brain.remember(text, name, arg, spoken)

    def _show_reply(self, emotion, spec, answer):
        """返事の顔を出す。AI が組み立てた顔の部品があれば、その顔の指定を返す。"""
        params = expression.compose(spec)
        if params:  # AI が組み立てた、その場の顔
            print(f"[顔の部品] {expression.to_text(spec)}")
            self.events.put(("compose", (emotion, params)))
        self.events.put((emotion, 60))
        sign = yes_no(answer)
        if sign:  # はい・いいえは顔でもはっきり見せる（うなずく・首をふる、〇・×）
            self.events.put(("sign", sign))
        return params

    def _think_and_speak(self, text, image, t_ask):
        """考えながら話す: AI が1文作るたびに声にして、前の文を話しているあいだに次を作る。

        前は返事を全部作り終え、全部を声にしてから話していた。いまは1文目ができたらすぐ話す。
        作りながら返せない頭脳（Claude・簡単会話）は、今までどおり全部できてから話す。
        """
        clips = queue.Queue()   # (感情, 顔の部品, 文, 声) / None = おわり
        result = {}

        def on_sentence(emotion, spec, sentence):
            if sentence is None:   # 顔の部品だけ（話しはじめたあとに届いた）
                clips.put((emotion, spec, None, None))
                return
            # 字幕のひらがなは、声を作っているあいだに調べる
            shown = [sentence.strip()]
            reader = None
            if KANJI.search(sentence):
                jtalk = getattr(self.voice, "fallback", None) or self.voice
                if getattr(jtalk, "dic", None):
                    reader = threading.Thread(target=lambda: shown.append(
                        hiragana(fix_reading(sentence.strip()), jtalk)), daemon=True)
                    reader.start()
            audio = None
            if self.voice:
                try:
                    audio = self.voice.synth(fix_reading(sentence.strip()))
                except Exception as e:
                    print(f"[会話] 声にできませんでした（{e}）")
            if reader:
                reader.join(1.0)
            clips.put((emotion, spec, shown[-1], audio))

        def work():
            try:
                if _takes(self.brain.reply, "on_sentence"):
                    result["reply"] = self.brain.reply(text, image, on_sentence=on_sentence)
                else:   # 作りながら返せない頭脳（簡単会話など）
                    result["reply"] = self.brain.reply(text, image)
            except Exception as e:
                result["error"] = e
            finally:
                clips.put(None)

        threading.Thread(target=work, daemon=True).start()
        params, said, first = None, [], True
        with self._speak_lock:
            try:
                while True:
                    clip = clips.get()
                    if clip is None:
                        break
                    emotion, spec, sentence, audio = clip
                    if sentence is None:   # 話している途中で顔の部品が届いた: 顔を組み立てなおす
                        if not first and params is None and self.brain_face_parts():
                            params = expression.compose(spec)
                            if params:
                                print(f"[顔の部品] {expression.to_text(spec)}")
                                self.events.put(("compose", (emotion, params)))
                        continue
                    if first:
                        first = False
                        self._log_timing(t_ask, first=True)
                        params = self._show_reply(emotion, spec if self.brain_face_parts() else None,
                                                  sentence)
                        if self.ears and self.voice:
                            self.ears.mute(True)
                    said.append(sentence)
                    self.events.put(("caption", " ".join(said)))
                    if self.voice and audio is not None:
                        self.voice.play_audio(*audio)
            finally:
                if not first and self.ears and self.voice:
                    self.ears.mute(False)
        if "error" in result:
            raise result["error"]
        emotion, answer = result["reply"]
        if getattr(self.brain, "last_skill", None):   # 話すのは、えらんだ機能のほう
            return emotion, answer, params
        print(f"[{emotion}] {answer}")
        self._log_timing(t_ask)
        if first:   # 作りながらは返ってこなかった: 今までどおり、全部を話す
            params = self._show_reply(emotion, getattr(self.brain, "last_face", None), answer)
            self._speak(answer)
        return emotion, answer, params

    def brain_face_parts(self):
        return getattr(self.brain, "face_parts", True)

    def _family_names(self):
        if not self.faces:
            return ()
        people = getattr(getattr(self.faces, "db", None), "people", {}) or {}
        return tuple(n for p in people.values() for n in (p.get("name"), p.get("call")) if n)

    def _maybe_draw(self, text):
        """「えを かいて」「ぼくの かお かいて」と頼まれたら、お絵かきを始める。"""
        from .drawing import wants_drawing
        req = wants_drawing(text, self._family_names())
        if not req:
            return False
        kind, subject = req
        if kind != "portrait":
            subject = (f"子どもの たのみ「{subject}」（なにを描いてほしいか読みとって描く。"
                       "とくになければ、すきなものを描く）")
        self.start_drawing(kind, subject)
        return True

    def start_drawing(self, kind, subject):
        """お絵かきを始める。kind: portrait（目の前の人）/ picture（subject を描く）。"""
        image = call = None
        if kind == "portrait":
            image = self.get_image() if self.get_image else None
            if not image:
                self._answer("confused", "かおが みえないよ。カメラの まえに きてね。")
                return
            call = self.who()
        if self.artist.request(kind, subject=subject, image=image, call=call, asked=True):
            self._answer("excited", "いいよ！ どんなふうに かこうかな。ちょっと まってね。")
        else:
            self._answer("joy", "いま べつの えを かいてるところ。まっててね。")

    def _log_timing(self, t_ask, first=False):
        """どこで時間がかかっているかをログに出す（返事がおそいときの調べもの用）。"""
        tm = getattr(self.ears, "timing", None) or {}
        now = time.monotonic()
        if not tm.get("end") or now - tm["end"] > 120:
            return
        if first:
            print(f"[時間] 1文目まで: 考える {now - t_ask:.1f}秒 / 話し終わりから声まで {now - tm['end']:.1f}秒")
            return
        print(f"[時間] おくれ {tm.get('lag', 0):.1f}秒 / 書き起こし {tm.get('stt', 0):.1f}秒"
              f" / 考える {now - t_ask:.1f}秒 / 話し終わりから返事まで {now - tm['end']:.1f}秒")

    def _speak(self, text, sound=None):
        """sound: 話す前に鳴らす音 (int16 の配列, サンプリング周波数)。"""
        if not self.voice:
            self.events.put(("caption", text))  # 字幕（スピーカーがなくても読める）
            return
        shown = text
        if KANJI.search(text):    # 字幕は、まだ漢字を読めない子のために ひらがなで
            jtalk = getattr(self.voice, "fallback", None) or self.voice
            if getattr(jtalk, "dic", None):
                shown = hiragana(fix_reading(text), jtalk)
        with self._speak_lock:  # 返事と あいさつが重ならないように
            self.events.put(("caption", shown))
            # 話している間はマイクを閉じる。開くのは、話し終えて余韻の時間がたってから
            if self.ears:
                self.ears.mute(True)
            try:
                if sound is not None:
                    self.voice.play_audio(*sound)
                self.voice.speak(text)
            finally:
                if self.ears:
                    self.ears.mute(False)

    def say(self, text, sound=None):
        """自分から話す（あいさつ・レベルアップなど）。裏で話すのですぐ戻る。"""
        print(f"[ひとりごと] {text}")
        threading.Thread(target=self._speak, args=(text, sound), daemon=True).start()

    def narrate(self, text):
        """お話を読む。話し終わるまで待つ（顔や、つづけて聞く時間は変えない）。"""
        print(f"[お話] {text}")
        self._speak(text)
        if not self.voice:       # 声がなければ、字幕を読む時間をとる
            time.sleep(1.0 + 0.12 * len(text))

    def _answer(self, emotion, text):
        """表情を出しながら話し、話し終わるまで待つ（顔の登録のやりとりで使う）。"""
        print(f"[{emotion}] {text}")
        self.events.put((emotion, 60))
        self._speak(text)
        self.events.put((emotion, 1.5))
        self.last_reply = time.monotonic()
        self.asked = text.rstrip().endswith(("？", "?"))

    def who(self):
        """いま話している（見えている）人の呼び名。わからなければ None。"""
        if not self.faces:
            return None
        pid, name = self.faces.current()
        if pid is None:
            return None
        return (self.faces.person(pid) or {}).get("call") or name

    def _with_speaker(self, text):
        if getattr(self.brain, "speaker_in_system", False):  # 成長の記録が相手の名前を指示に入れている
            return text
        call = self.who()
        return f"{text}（話しているのは {call}）" if call else text

    def poll(self):
        out = []
        while not self.events.empty():
            out.append(self.events.get_nowait())
        return out

    def mouth_level(self):
        return self.voice.mouth_level() if self.voice else 0.0


def main(argv=None):
    ap = argparse.ArgumentParser(description="会話機能だけを試す")
    ap.add_argument("--text", action="store_true", help="マイクの代わりにキーボードで話す")
    ap.add_argument("--no-voice", action="store_true", help="声を出さない")
    ap.add_argument("--brain", choices=["ollama", "claude", "simple"], default="ollama")
    ap.add_argument("--ollama-url", default=OLLAMA_URL)
    ap.add_argument("--model", default=None)
    ap.add_argument("--name", default="ピコ")
    ap.add_argument("--vosk-model", default=DEFAULT_VOSK)
    ap.add_argument("--voice")
    ap.add_argument("--pitch", type=float, default=2.0)
    add_audio_args(ap)
    args = ap.parse_args(argv)

    audio = AudioSettings.load(args.mic, args.speaker, args.echo_tail)
    voice = ears = None
    if not args.no_voice:
        voice = Voice(args.voice, pitch=args.pitch,
                      device=resolve_device(audio.speaker, "output"))
    if not args.text:
        ears = Ears(args.vosk_model, device=resolve_device(audio.mic, "input"),
                    gate=MicGate(audio.echo_tail))
    brain = make_brain(args.brain, args.model, args.name, args.ollama_url)
    conv = Conversation(brain, voice, ears)
    if args.text:
        print("話しかけてください（終了は Ctrl+D）")
        try:
            while True:
                text = input("> ").strip()
                if text:
                    conv.handle(text)
        except (EOFError, KeyboardInterrupt):
            print()
    else:
        print("聞いています…（終了は Ctrl+C）")
        try:
            conv._run()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
