"""できることを正しく選べるかを、本物の Ollama で調べる。ロボット本体には何もしない。

    python3 tools/skills_eval.py --model gemma4:26b-mlx            # 選び方（1分ほど）
    python3 tools/skills_eval.py --model gemma4:26b-mlx --story くま --out /tmp/story   # お話を1つ作る
    python3 tools/skills_eval.py --weather 東京                    # 本物の天気
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from robot import conversation as cv  # noqa: E402
from robot import drawing, personality, skills, story, timer, variety, weather  # noqa: E402

# (子どもの言葉, 選んでほしい機能, 渡す言葉に入っていてほしい文字)。None は、ふつうの返事
CASES = [
    ("おはよう", None, ""), ("3分はかってくれる？", "timer", "3"), ("恐竜でいちばん強いのはなに？", None, ""),
    ("歯みがきするから時間はかって", "timer", ""), ("カップラーメン作るから、できたら教えて。3分だよ", "timer", "3"),
    ("きょうは いい天気だね", None, ""), ("あした公園いけるかな、雨ふらないかな", "weather", "あした"),
    ("外さむい？", "weather", ""), ("じゃあ あさっては？", "weather", "あさって"), ("雨きらい", None, ""),
    ("うさぎが出てくるお話して", "story", "うさぎ"), ("ねる前に なんかお話して", "story", ""),
    ("きょう幼稚園で絵本読んだよ", None, ""), ("ねえ お話しようよ", None, ""), ("おもしろい話して", None, ""),
    ("ロケットの絵が見たいな", "draw", "ロケット"), ("ぼくね、きのう絵をかいたの", None, ""),
    ("タイマーってなに？", None, ""), ("10分たったら お風呂って言って", "timer", "10"), ("3たす4は？", None, ""),
    ("音楽かけて", None, ""), ("電気けして", None, ""), ("しりとりしよう。りんご", None, ""),
    ("にちようび 雪ふるかなあ", "weather", "日"), ("なんで雨はふるの？", None, ""), ("5分って何秒？", None, ""),
    ("いま何時？", None, ""), ("すきなどうぶつは？", None, ""), ("かさ持っていったほうがいい？", "weather", ""),
    ("もう一個 お話読んで", "story", ""),
]


def check(args):
    brain = cv.OllamaBrain(args.model, args.url, "イモ")
    brain.variety = variety.Variety()
    brain.extra_system = lambda: personality.hint("curious")
    brain._log_stats = lambda *a: None
    art = drawing.Artist(args.url, args.model)
    if not args.plain:
        brain.skills = skills.Skills([timer.Timer(), weather.Weather("東京"), skills.DrawSkill(), story.Story(art)])
    brain.reply("こんにちは")
    brain.history.clear()
    good, firsts = 0, []
    for text, want, arg in CASES:
        t0, first = time.monotonic(), []
        _, answer = brain.reply(text, on_sentence=lambda e, s, x: first.append(time.monotonic() - t0) if x else None)
        got = brain.last_skill
        firsts.append(first[0] if first else time.monotonic() - t0)
        ok = (got[0] if got else None) == want and (not got or arg in got[1] or got[0] == "weather" and arg == "日")
        good += ok
        print(f"{'○' if ok else '×'} {text} → {got or answer}")
        if got:
            brain.remember(text, *got, "うん、わかった。")
    firsts.sort()
    print(f"== {args.model}: {good}/{len(CASES)}  決まるまで 中央 {firsts[len(firsts) // 2]:.1f}秒 最大 {firsts[-1]:.1f}秒")


def tell(args):
    import threading
    from PIL import Image
    s = story.Story(drawing.Artist(args.url, args.model))
    s.active = True
    t0 = time.monotonic()
    made = s.make(args.story)
    print(f"お話 {time.monotonic() - t0:.1f}秒", made)
    if not made:
        return
    import queue
    box = [queue.Queue() for _ in made[2]]
    threading.Thread(target=s._draw_all, args=(made[1], made[2], box, lambda: True), daemon=True).start()
    os.makedirs(args.out, exist_ok=True)
    for i, b in enumerate(box):
        d = b.get(timeout=120)
        print(f"絵{i + 1} {time.monotonic() - t0:.1f}秒 {'○' if d else '×'}")
        if d:
            Image.fromarray(d.img).resize((320, 320), 0).save(os.path.join(args.out, f"{i + 1}.png"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=cv.OLLAMA_MODEL)
    ap.add_argument("--url", default=cv.OLLAMA_URL)
    ap.add_argument("--plain", action="store_true", help="できることを教えない（速さをくらべる用）")
    ap.add_argument("--story")
    ap.add_argument("--out", default="/tmp/story")
    ap.add_argument("--weather")
    args = ap.parse_args()
    if args.weather:
        w = weather.Weather(args.weather)
        for q in ("今日の天気は？", "あした雨ふる？", "土曜日の天気は？"):
            print(q, w.answer("", q))
    elif args.story:
        tell(args)
    else:
        check(args)


if __name__ == "__main__":
    main()
