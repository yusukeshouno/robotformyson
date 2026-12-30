"""イモの耳を正確にする書き起こしサーバー（Mac mini などで動かす）。

Pi は Vosk で「話しはじめ・話し終わり」を見つけ、その間の音（WAV）をここに送る。
ここで Whisper が日本語の文字にして返す。家の中だけで動き、音は外に出ない。

    # Apple シリコンの Mac（いちばん速い）
    python3 -m venv ~/whisper-venv && ~/whisper-venv/bin/pip install mlx-whisper numpy
    ~/whisper-venv/bin/python tools/whisper_server.py

    # ほかのパソコン（Linux / Windows / Intel Mac）
    pip install faster-whisper numpy && python3 tools/whisper_server.py --engine faster

    curl http://localhost:8765/health   # {"ok": true, ...} なら動いている

Pi 側は イモの起動に --whisper-url http://Mac-mini.local:8765 を付ける（または ROBOT_WHISPER_URL）。
"""
import argparse
import io
import json
import os
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

RATE = 16000
# 音がほとんど無いときに Whisper がでっちあげやすい文（動画の字幕で覚えたもの）
HALLUCINATIONS = ("ご視聴ありがとうございました", "ご視聴ありがとうございます", "チャンネル登録",
                  "おやすみなさい。おやすみなさい", "字幕", "ありがとうございました。ありがとうございました",
                  "次回予告", "お疲れ様でした。お疲れ様でした")
PROMPT = "イモ"   # 名前だけ渡す（長い文を渡すと、聞こえないときにその文を写してしまう）
MIN_VOICE = 0.15  # 声らしい音がこの秒数より短ければ、書き起こさない
VOICE_LEVEL = 0.012  # 声とみなす音の大きさ（RMS）の上限。部屋の雑音はおよそ 0.008
VOICE_LEVEL_MIN = 0.004  # マイクの感度を下げたときの下限


def voiced_seconds(audio, frame=0.03):
    """声らしい（ある大きさより大きい）音の長さ（秒）。

    「声」の目安は、この音の中の静かな所（下から1割）の2.5倍。ただし VOICE_LEVEL より上にはしない
    （音のほとんどが声のときに本物の声まで捨てないため）。マイクの感度を下げると声も小さくなるので、
    決まった大きさだけで見ると、名前のような短い言葉を「声がない」として捨ててしまう。
    """
    n = int(RATE * frame)
    if len(audio) < n:
        return 0.0
    e = np.sqrt((audio[:len(audio) // n * n].reshape(-1, n) ** 2).mean(axis=1))
    level = min(VOICE_LEVEL, max(VOICE_LEVEL_MIN, 2.5 * float(np.percentile(e, 10))))
    return float((e > level).sum() * frame)


def loudest(audio, frame=0.03):
    n = int(RATE * frame)
    if len(audio) < n:
        return 0.0
    return float(np.sqrt((audio[:len(audio) // n * n].reshape(-1, n) ** 2).mean(axis=1)).max())


def repetitive(text):
    """同じ言葉を何度もくり返す（Whisper のくせ）なら True。"""
    t = text.replace("、", "").replace("。", "").replace(" ", "")
    if len(t) < 8:
        return False
    for size in range(1, len(t) // 3 + 1):
        unit = t[:size]
        if t.count(unit) * size >= len(t) * 0.8 and t.count(unit) >= 3:
            return True
    return False


def read_wav(data):
    """WAV を 16kHz・モノラル・float32 にする。"""
    with wave.open(io.BytesIO(data)) as w:
        rate, ch, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        pcm = w.readframes(w.getnframes())
    if width != 2:
        raise ValueError("16bit の WAV だけ受けつけます")
    x = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768.0
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    if rate != RATE and len(x):
        n = int(len(x) * RATE / rate)
        x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)
    return x


def is_just_name(text):
    return text.strip().strip("。、!?！？ ー〜") in (PROMPT, "いも", "芋")


def clean(text, sure_name=False):
    """sure_name: 名前だけ（「イモ！」）でも、自信があって声も長めなら残す（呼ばれただけのとき）。"""
    t = text.strip()
    if is_just_name(t):
        return PROMPT if sure_name else ""   # ふつうは、名前だけはヒントの写しとみなして捨てる
    if repetitive(t):
        return ""
    for h in HALLUCINATIONS:
        if h in t:
            return ""
    return t


def keep_segment(s):
    """自信のない区切り（音がない・同じことのくり返し）を捨てる。"""
    return (s.get("no_speech_prob", 0) < 0.5 and s.get("avg_logprob", 0) > -1.0
            and s.get("compression_ratio", 0) < 2.4)


def name_is_sure(kept, voiced):
    """名前だけ聞こえたとき、本当に呼ばれたと言えるか（ヒントの写しではなく）。"""
    return (voiced >= MIN_VOICE and len(kept) == 1 and kept[0].get("no_speech_prob", 1) < 0.3
            and kept[0].get("avg_logprob", -9) > -0.6)


class Engine:
    def __init__(self, kind, model):
        self.kind = kind
        self.lock = threading.Lock()
        if kind == "mlx":
            import mlx_whisper
            self.mlx = mlx_whisper
            self.model = model or "mlx-community/whisper-large-v3-turbo"
            self.transcribe(np.zeros(RATE, np.float32))  # 最初の1回でモデルをダウンロード・読みこみ
        else:
            from faster_whisper import WhisperModel
            self.model = model or "large-v3-turbo"
            self.fw = WhisperModel(self.model, compute_type="int8")

    def transcribe(self, audio, segments=False, prompt=None):
        """(文字, 自信がいちばんある区切りの情報) を返す。segments=True なら (文字, (残した区切り, 全部の区切り))。"""
        prompt = PROMPT if prompt is None else prompt
        with self.lock:
            if self.kind == "mlx":
                r = self.mlx.transcribe(audio, path_or_hf_repo=self.model, language="ja",
                                        temperature=0.0, condition_on_previous_text=False,
                                        initial_prompt=prompt or None, verbose=None)
                segs = [dict(s) for s in r.get("segments", [])]
            else:
                out, _ = self.fw.transcribe(audio, language="ja", beam_size=1, temperature=0.0,
                                            condition_on_previous_text=False, initial_prompt=prompt or None,
                                            vad_filter=False)
                segs = [{"text": s.text, "no_speech_prob": s.no_speech_prob,
                         "avg_logprob": s.avg_logprob, "compression_ratio": s.compression_ratio}
                        for s in out]
        kept = [s for s in segs if keep_segment(s)]
        self.last_segs = segs   # 空になったわけをログに出すため
        text = "".join(s["text"] for s in kept)
        return (text, (kept, segs)) if segments else (text, kept)


class Saver:
    """聞き取りの精度を調べるため、届いた音と結果を Mac の中に残す（--save-dir を付けたときだけ）。

    新しいものから keep 件だけ残し、古いものは消す。家の外には出さない。
    残した音は tools/whisper_eval.py で、設定を変えて書き起こしなおせる。
    """

    def __init__(self, folder, keep=100):
        import os
        self.os, self.folder, self.keep = os, os.path.expanduser(folder), keep
        os.makedirs(self.folder, exist_ok=True)
        self.lock = threading.Lock()

    def save(self, wav_bytes, info):
        name = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
        with self.lock:
            with open(self.os.path.join(self.folder, name + ".wav"), "wb") as f:
                f.write(wav_bytes)
            with open(self.os.path.join(self.folder, name + ".json"), "w", encoding="utf-8") as f:
                json.dump(info, f, ensure_ascii=False, indent=1, default=float)
            files = sorted(x for x in self.os.listdir(self.folder) if x.endswith(".wav"))
            for old in files[:-self.keep] if len(files) > self.keep else []:
                for ext in (".wav", ".json"):
                    try:
                        self.os.remove(self.os.path.join(self.folder, old[:-4] + ext))
                    except OSError:
                        pass


# 空になった音を残すフォルダ。家の中の声が残るので、ふだんは残さない（調べるときだけ IMO_SAVE_EMPTY=~/imo-clips）
SAVE_DIR = os.path.expanduser(os.environ.get("IMO_SAVE_EMPTY", ""))
SAVE_KEEP = 40   # 空になった音を、新しいほうからこの数だけ残す（何が届いているかを聞いて確かめる用）


def save_clip(audio, why=""):
    """空になった音を WAV で残す。SAVE_DIR を "" にすると残さない。"""
    if not SAVE_DIR:
        return
    try:
        os.makedirs(SAVE_DIR, exist_ok=True)
        name = os.path.join(SAVE_DIR, time.strftime("empty-%Y%m%d-%H%M%S.wav"))
        with wave.open(name, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
        with open(name[:-4] + ".txt", "w") as f:
            f.write(why)
        old = sorted(n for n in os.listdir(SAVE_DIR) if n.startswith("empty-"))
        for n in old[:-SAVE_KEEP * 2]:
            os.remove(os.path.join(SAVE_DIR, n))
    except OSError as e:
        print(f"    音を残せませんでした（{e}）", flush=True)


def make_handler(engine, saver=None):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code, obj):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path.startswith("/health"):
                self._send(200, {"ok": True, "engine": engine.kind, "model": engine.model})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            if not self.path.startswith("/transcribe"):
                return self._send(404, {"error": "not found"})
            n = int(self.headers.get("Content-Length", 0))
            if n <= 0 or n > 20_000_000:
                return self._send(400, {"error": "音がありません"})
            data = self.rfile.read(n)
            try:
                audio = read_wav(data)
            except (ValueError, wave.Error, EOFError) as e:
                return self._send(400, {"error": str(e)})
            t0 = time.monotonic()
            voiced = voiced_seconds(audio)
            if voiced < MIN_VOICE:
                print(f"[{len(audio) / RATE:4.1f}秒] 声がないので書き起こさない"
                      f"（いちばん大きい所 {loudest(audio):.4f}）", flush=True)
                if saver:
                    saver.save(data, {"skipped": "声がない", "voiced": voiced, "loudest": loudest(audio)})
                return self._send(200, {"text": ""})
            raw, kept = engine.transcribe(audio, segments=True) if saver else engine.transcribe(audio)
            if saver:
                kept, segs = kept
            text = clean(raw, sure_name=name_is_sure(kept, voiced))
            print(f"[{len(audio) / RATE:4.1f}秒 → {time.monotonic() - t0:4.2f}秒] {text}", flush=True)
            if saver:
                saver.save(data, {"text": text, "raw": raw, "voiced": voiced, "loudest": loudest(audio),
                                  "seconds": len(audio) / RATE,
                                  "segments": [{k: v for k, v in sg.items()
                                                if k in ("text", "no_speech_prob", "avg_logprob",
                                                         "compression_ratio", "start", "end")}
                                               for sg in segs]})
            if not text:
                why = " / ".join(
                    f"「{s.get('text', '').strip()}」 無音{s.get('no_speech_prob', 0):.2f}"
                    f" 自信{s.get('avg_logprob', 0):.2f} 圧縮{s.get('compression_ratio', 0):.1f}"
                    for s in getattr(engine, "last_segs", [])) or "区切りなし"
                print(f"    空のわけ: {why}", flush=True)
                save_clip(audio, why)
            self._send(200, {"text": text})

        def log_message(self, *args):
            pass

    return Handler


def main():
    ap = argparse.ArgumentParser(description="イモの耳（Whisper 書き起こしサーバー）")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--engine", choices=["mlx", "faster"], default="mlx",
                    help="mlx = Apple シリコンの Mac / faster = ほかのパソコン")
    ap.add_argument("--model", default=None, help="モデル名（ふつうは large-v3-turbo）")
    ap.add_argument("--save-dir", default=None,
                    help="届いた音と結果を残すフォルダ（聞き取りの精度を調べるとき。例 ~/imo-heard）")
    ap.add_argument("--save-keep", type=int, default=100, help="残す件数（古いものから消す）")
    args = ap.parse_args()
    print("モデルを読みこんでいます（初回はダウンロードで数分かかります）…", flush=True)
    engine = Engine(args.engine, args.model)
    print(f"イモの耳: http://{args.host}:{args.port}  ({engine.kind}, {engine.model})", flush=True)
    saver = Saver(args.save_dir, args.save_keep) if args.save_dir else None
    if saver:
        print(f"届いた音を {saver.folder} に {saver.keep} 件まで残します", flush=True)
    ThreadingHTTPServer((args.host, args.port), make_handler(engine, saver)).serve_forever()


if __name__ == "__main__":
    main()
