"""頭脳（モデルと話し方）をくらべる: 決まった会話をして、返事・くり返しの多さ・速さを出す。

    python3 tools/brain_eval.py --model gemma4:12b --plain   # 伝言なし・temperature 0.7（前のやり方に近い）
    python3 tools/brain_eval.py --model gemma4:26b-a4b

Mac など、Ollama に届くところで動かす。ロボット本体には何もしない。
"""
import argparse
import collections
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from robot import conversation as cv  # noqa: E402
from robot import personality, variety  # noqa: E402

TALK = """イモ、おはよう
なにしてるの？
きょうは ようちえん おやすみなんだ
恐竜でいちばん強いのはなに？
なんで強いの？
それって ぞうより大きい？
ぼくはトリケラトプスがすき
なにしてあそぶ？
しりとりしよう。りんご
なんで空は青いの？
イモはなにがすき？
なんでそれがすきなの？
きょうカレー食べたよ
豆腐は醤油？めんつゆ？
おもしろい話して
もういっこ
3たす4は？
じゃあそれに2たしたら？
さっき ぼくが食べたって言ったもの なんだっけ？
なにしてるの？
つまんない
ねえねえ
いま何時？
もうねるね""".splitlines()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=cv.OLLAMA_MODEL)
    ap.add_argument("--url", default=cv.OLLAMA_URL)
    ap.add_argument("--temperature", type=float, default=None)
    ap.add_argument("--plain", action="store_true", help="同じ言い方をさける伝言を付けない")
    args = ap.parse_args()
    brain = cv.OllamaBrain(args.model, args.url, "イモ")
    brain.variety = None if args.plain else variety.Variety()
    brain.extra_system = lambda: personality.hint("curious")
    brain._log_stats = lambda *a: None
    empties = [0]
    if hasattr(brain, "_attempt"):
        attempt = brain._attempt

        def counted(*a):
            out = attempt(*a)
            empties[0] += not out[1]
            return out
        brain._attempt = counted
    faces = 0
    brain.reply("こんにちは")      # 読みこみの時間を数えない
    brain.history.clear()
    if args.temperature:
        brain.temperature = args.temperature
    answers, firsts, totals = [], [], []
    for q in TALK:
        t0, first = time.monotonic(), []

        def on_sentence(e, spec, s):
            if s and not first:
                first.append(time.monotonic() - t0)
        emotion, a = brain.reply(q, on_sentence=on_sentence)
        totals.append(time.monotonic() - t0)
        firsts += first
        answers.append(a)
        faces += bool(brain.last_face)
        print(f"Q {q}\nA [{emotion}] {a}")
    heads, tails = collections.Counter(), collections.Counter()
    for a in answers:
        h, t, _ = variety.phrases(a)
        heads.update(h)
        tails.update(set(t))
    n = len(answers)
    print(f"== {args.model} {'plain' if args.plain else 'variety'}")
    print(f"書き出しの種類 {len(heads)}/{n}  多い: {heads.most_common(4)}")
    print(f"終わり方の種類 {len(tails)}/{sum(tails.values())}  多い: {tails.most_common(4)}")
    print(f"？で終わる返事 {sum(a.rstrip().endswith(('？', '?')) for a in answers)}/{n}"
          f"  平均 {sum(map(len, answers)) / n:.0f}文字")
    print(f"空だった回数 {empties[0]} / 顔の部品つき {faces}/{n}")
    firsts.sort()
    print(f"1文目まで 中央 {firsts[len(firsts) // 2]:.1f}秒 最大 {firsts[-1]:.1f}秒 / 全部 平均 {sum(totals) / n:.1f}秒")


if __name__ == "__main__":
    main()
