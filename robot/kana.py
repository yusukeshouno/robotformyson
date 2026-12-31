"""漢字まじりの返事を、字幕用に ひらがな（分かち書き）へ直す。

AI には漢字まじりで書いてもらう（ひらがなだけだと、小さなモデルは「歯」と「葉っぱ」を取りちがえるなど、
意味の通らない文を作りやすい）。声は VOICEVOX が漢字のまま読み、字幕だけ、まだ漢字を読めない子の
ために ひらがなにする。読み方は、Pi に入っている Open JTalk の辞書で調べる（ネット不要）。
"""
import os
import re
import subprocess
import tempfile

KANJI = re.compile(r"[一-龥々〆ヶ]")
_ATTACH = ("助詞", "助動詞", "記号")       # 前の言葉にくっつける
_ATTACH_SUB = ("接尾", "非自立")


# VOICEVOX と辞書が読みまちがえた言葉（2026-12-30 に確認）
_READINGS = (
    (re.compile(r"(?<![一-龥])角(?![一-龥])"), "つの"),   # トリケラトプスの角。「四角」「角度」はそのまま
    (re.compile(r"お家"), "おうち"),
    (re.compile(r"何の"), "なんの"),
    (re.compile(r"何色"), "なにいろ"),
    (re.compile(r"お腹(が|は|も)?[空す](?=[いかきくけっ])"), r"お腹\1す"),
    (re.compile(r"(?<![一-龥])描(?=[かきくけこい])"), "か"),
)


def fix_reading(text):
    """読みまちがえやすい漢字を、ひらがなにしておく（声と字幕の両方に使う）。"""
    for pat, kana in _READINGS:
        text = pat.sub(kana, text)
    return text


def to_hira(kata):
    return "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in kata)


def join(trace):
    """Open JTalk の解析結果（-ot の出力）→ ひらがなの分かち書き。読めなければ ""。"""
    out, glue, was_num = "", True, False
    for line in trace.split("[Text analysis result]", 1)[-1].lstrip("\n").splitlines():
        if not line.strip() or line.startswith("["):
            break
        f = line.split(",")
        if len(f) < 10:
            continue
        surface, pos, sub, read = f[0], f[1], f[2], f[8]
        word = to_hira(read) if (KANJI.search(surface) and read != "*") or pos == "名詞" and sub == "数" else surface
        attach = pos in _ATTACH or sub in _ATTACH_SUB or glue or (sub == "数" and was_num)
        out += word if attach else " " + word
        glue, was_num = pos == "接頭詞", sub == "数"
    out = re.sub(r"\s+", " ", out).strip()
    return out.replace("な にいろ", "なにいろ").replace("え えっ", "ええっ")   # 辞書が変なところで切る言葉


def hiragana(text, jtalk, timeout=3):
    """jtalk: conversation.Voice（bin・dic・voice の場所を持つ）。だめなら元の文を返す。"""
    if not jtalk or not KANJI.search(text):
        return text
    try:
        with tempfile.TemporaryDirectory() as d:
            trace = os.path.join(d, "t.txt")
            subprocess.run([jtalk.bin, "-x", jtalk.dic, "-m", jtalk.voice, "-r", "3",
                            "-ot", trace, "-ow", os.devnull],
                           input=text.encode("utf-8"), check=True, capture_output=True, timeout=timeout)
            with open(trace, encoding="utf-8") as f:
                return join(f.read()) or text
    except (OSError, subprocess.SubprocessError, ValueError):
        return text
