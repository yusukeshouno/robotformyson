"""残した音（whisper_server.py --save-dir）を、設定を変えて書き起こしなおし、くらべる。

    ~/whisper-venv/bin/python tools/whisper_eval.py ~/imo-heard
    ~/whisper-venv/bin/python tools/whisper_eval.py ~/imo-heard --model mlx-community/whisper-large-v3-mlx \\
        --prompt "イモ、おはよう。あそぼう。"

1行に1つ: ファイル名 / 今の結果 / 新しい設定の結果（生の文字）
"""
import argparse
import glob
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import whisper_server as ws  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--engine", choices=["mlx", "faster"], default="mlx")
    ap.add_argument("--model", default=None)
    ap.add_argument("--prompt", default=None, help="initial_prompt（空文字でなし）")
    ap.add_argument("--limit", type=int, default=100)
    args = ap.parse_args()
    eng = ws.Engine(args.engine, args.model)
    files = sorted(glob.glob(os.path.join(os.path.expanduser(args.folder), "*.wav")))[-args.limit:]
    total = 0.0
    for path in files:
        info = {}
        try:
            with open(path[:-4] + ".json", encoding="utf-8") as f:
                info = json.load(f)
        except (OSError, ValueError):
            pass
        with open(path, "rb") as f:
            audio = ws.read_wav(f.read())
        t = time.monotonic()
        raw, (kept, segs) = eng.transcribe(audio, segments=True, prompt=args.prompt)
        total += time.monotonic() - t
        allraw = "".join(s["text"] for s in segs)
        print(f"{os.path.basename(path)}\t{len(audio) / ws.RATE:.1f}秒\t今: {info.get('text', info.get('skipped', '?'))}"
              f"\t新: {ws.clean(raw)}\t（区切り全部: {allraw}）", flush=True)
    if files:
        print(f"# {len(files)}件、平均 {total / len(files):.2f}秒（{eng.model}、prompt={args.prompt!r}）")


if __name__ == "__main__":
    main()
