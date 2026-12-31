"""会話機能のテスト（マイク・スピーカー・API キー・Ollama がなくても動く）。

    python3 -m pytest tests
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest

from robot import conversation as cv


# ---------------------------------------------------------------- 文字の処理
@pytest.mark.parametrize("raw, expected", [
    ("[joy] やあ！", ("joy", "やあ！")),
    ("［surprise］わあ", ("surprise", "わあ")),
    ("【love】すき", ("love", "すき")),
    ("[Joy] やあ", ("joy", "やあ")),
    ("やあ [sad] ざんねん", ("sad", "やあ  ざんねん")),
    ("[think] うーん", ("neutral", "うーん")),   # 知らないタグは neutral、文からは消す
    ("タグなし", ("neutral", "タグなし")),
])
def test_parse_reply(raw, expected):
    assert cv.parse_reply(raw) == expected


def test_normalize_katakana_and_width():
    assert cv.normalize("ピコ") == cv.normalize("ぴこ") == "ぴこ"
    assert cv.normalize("ＡＢＣ") == "abc"


def test_is_unsafe_has_no_false_positives():
    assert cv.is_unsafe("しね")
    assert cv.is_unsafe("エロい はなし")
    assert not cv.is_unsafe("むかしね、きょうりゅうが いたんだよ")
    assert not cv.is_unsafe("きいろは えいごで イエロー だよ")


def test_shorten_keeps_first_three_sentences():
    assert cv.shorten("いち。に！さん。し。") == "いち。に！さん。"
    long = "あ" * 200
    assert len(cv.shorten(long)) <= cv.MAX_CHARS + 1


def test_clean_for_speech_removes_symbols_and_thinking():
    assert cv.clean_for_speech("<think>考え中</think>**やあ** 😀") == "やあ"


def test_wants_look():
    assert cv.wants_look("これ なに？")
    assert cv.wants_look("ミテ ミテ")
    assert not cv.wants_look("おはよう")


# ---------------------------------------------------------------- 簡単会話モード
def test_simple_brain_rules():
    b = cv.SimpleBrain("ピコ")
    assert b.reply("おなまえは？") == ("joy", "ぼくは ピコ だよ！ よろしくね。")
    assert b.reply("ナイフ つかっていい？")[1].endswith("おうちの人に きいてね。")
    assert b.reply("オハヨウ")[0] == "joy"   # カタカナで聞き取っても反応する


def test_simple_brain_notice_then_aizuchi():
    b = cv.SimpleBrain()
    emotion, answer = b.reply("きょうは こうえん")
    assert "かんたんな おはなし" in answer
    assert b.reply("きょうは こうえん") in b.AIZUCHI


# ---------------------------------------------------------------- Ollama（偽サーバー）
class FakeOllama:
    def __init__(self, reply="[joy] こんにちは！", caps=("completion", "vision")):
        self.reply, self.caps, self.requests = reply, list(caps), []
        self.replies = []   # 順番に返す返事（なくなったら reply）
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, obj):
                data = json.dumps(obj).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._send({"version": "0.0.0"})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append((self.path, body))
                if self.path == "/api/show":
                    self._send({"capabilities": outer.caps})
                elif body.get("stream"):   # 本物と同じく、少しずつ（1行に1つの JSON）返す
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-ndjson")
                    self.end_headers()
                    r = outer.replies.pop(0) if outer.replies else outer.reply
                    for i in range(0, len(r), 3):
                        part = {"message": {"role": "assistant", "content": r[i:i + 3]}, "done": False}
                        self.wfile.write(json.dumps(part).encode() + b"\n")
                    self.wfile.write(json.dumps({"message": {"content": ""}, "done": True}).encode() + b"\n")
                else:
                    self._send({"message": {"role": "assistant", "content": outer.reply}})

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def ollama():
    srv = FakeOllama()
    yield srv
    srv.close()


def test_ollama_reply_and_history(ollama):
    brain = cv.make_brain("ollama", "test-model", "ピコ", ollama.url)
    assert brain.vision
    assert brain.reply("こんにちは") == ("joy", "こんにちは！")
    path, body = ollama.requests[-1]
    assert path == "/api/chat"
    assert body["model"] == "test-model"
    assert body["messages"][0]["role"] == "system" and "ピコ" in body["messages"][0]["content"]
    assert brain.history[-1] == {"role": "assistant", "content": "[joy] こんにちは！"}


def test_ollama_sends_image(ollama):
    brain = cv.make_brain("ollama", "m", ollama_url=ollama.url)
    brain.reply("これ なに？", b"\xff\xd8jpeg")
    user = ollama.requests[-1][1]["messages"][-1]
    assert user["images"]
    assert brain.history[-2]["content"].endswith("（カメラの画像つき）")


def test_ollama_without_vision_does_not_send_image():
    srv = FakeOllama(caps=("completion",))
    try:
        brain = cv.make_brain("ollama", "m", ollama_url=srv.url)
        brain.reply("これ なに？", b"jpeg")
        user = srv.requests[-1][1]["messages"][-1]
        assert "images" not in user and "見えていません" in user["content"]
    finally:
        srv.close()


def test_ollama_unsafe_reply_is_replaced():
    srv = FakeOllama(reply="[angry] しね")
    try:
        brain = cv.make_brain("ollama", "m", ollama_url=srv.url)
        assert brain.reply("ねえ") == cv.SAFE_REPLY
    finally:
        srv.close()


def test_ollama_long_reply_is_shortened():
    srv = FakeOllama(reply="[joy] いち。に。さん。し。")
    try:
        brain = cv.make_brain("ollama", "m", ollama_url=srv.url)
        assert brain.reply("ねえ") == ("joy", "いち。に。さん。")
    finally:
        srv.close()


def test_ollama_offline_falls_back_to_simple_brain():
    brain = cv.make_brain("ollama", "m", "ピコ", "http://127.0.0.1:9")  # だれもいないポート
    assert isinstance(brain.fallback, cv.SimpleBrain)
    assert brain.reply("おなまえは？") == ("joy", "ぼくは ピコ だよ！ よろしくね。")
    assert brain.history == []


# ---------------------------------------------------------------- Claude（偽クライアント）
class FakeMessages:
    def __init__(self, resp=None, exc=None):
        self.resp, self.exc, self.calls = resp, exc, []

    def create(self, **kw):
        self.calls.append(kw)
        if self.exc:
            raise self.exc
        return self.resp


def _resp(text, stop_reason="end_turn"):
    return SimpleNamespace(stop_reason=stop_reason,
                           content=[SimpleNamespace(type="thinking", thinking=""),
                                    SimpleNamespace(type="text", text=text)])


def _claude(messages):
    client = SimpleNamespace(beta=SimpleNamespace(messages=messages))
    brain = cv.ClaudeBrain(client=client)
    brain.fallback = cv.SimpleBrain()
    return brain


def test_claude_reply_with_image():
    msgs = FakeMessages(_resp("[surprise] わあ、りんごだね！"))
    brain = _claude(msgs)
    assert brain.reply("これ なに？", b"jpeg") == ("surprise", "わあ、りんごだね！")
    kw = msgs.calls[0]
    assert kw["model"] == cv.DEFAULT_MODEL
    assert kw["fallbacks"] == "default" and kw["output_config"] == {"effort": "low"}
    content = kw["messages"][-1]["content"]
    assert content[0]["type"] == "image" and content[1]["text"] == "これ なに？"


def test_claude_refusal():
    brain = _claude(FakeMessages(_resp("", stop_reason="refusal")))
    assert brain.reply("ねえ") == ("sad", "ごめんね、そのおはなしは できないんだ。")


def test_claude_offline_falls_back():
    import anthropic
    import httpx2
    err = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://example.invalid"))
    brain = _claude(FakeMessages(exc=err))
    assert brain.reply("ありがとう") == ("love", "どういたしまして！")


# ---------------------------------------------------------------- まとめ役
class FakeVoice:
    def __init__(self):
        self.said = []

    def speak(self, text):
        self.said.append(text)

    def mouth_level(self):
        return 0.0


class FakeEars:
    def __init__(self):
        self.mutes = []

    def mute(self, on):
        self.mutes.append(on)


class FixedBrain:
    vision = True

    def __init__(self):
        self.calls = []

    def reply(self, text, image=None):
        self.calls.append((text, image))
        return "joy", "やあ！"


def test_conversation_flow(monkeypatch):
    monkeypatch.setattr(cv.time, "sleep", lambda s: None)
    voice, ears, brain = FakeVoice(), FakeEars(), FixedBrain()
    conv = cv.Conversation(brain, voice, ears, get_image=lambda: b"jpeg")
    assert conv.handle("これ みて") == ("joy", "やあ！")
    assert brain.calls == [("これ みて", b"jpeg")]
    assert voice.said == ["やあ！"] and ears.mutes == [True, False]
    assert [e for e, _ in conv.poll()] == ["ack", "heard", "think", "joy", "caption", "joy"]


def test_conversation_only_replies_when_attended_or_called():
    brain = FixedBrain()
    attended = [False]
    conv = cv.Conversation(brain, is_attended=lambda: attended[0], wake_words=("ピコ",))
    assert conv.handle("テレビの おと") is None
    assert conv.handle("ぴこ、あそぼう") == ("joy", "やあ！")   # 名前（ひらがな）で呼ぶ
    assert conv.handle("つづきの おはなし") is not None        # 返事のあとは続けて聞く
    conv.last_reply -= cv.Conversation.FOLLOW_UP + 1
    assert conv.handle("ひとりごと") is None
    attended[0] = True
    assert conv.handle("こっちを みてるよ") is not None
    assert conv.handle("あ") is None                            # 短すぎる


def test_text_mode_main(monkeypatch, capsys):
    lines = iter(["", "おはよう"])

    def fake_input(prompt=""):
        try:
            return next(lines)
        except StopIteration:
            raise EOFError

    monkeypatch.setattr("builtins.input", fake_input)
    cv.main(["--text", "--no-voice", "--brain", "simple"])
    out = capsys.readouterr().out
    assert "[joy] おはよう！ きょうも げんきだね。" in out
    assert "無視" not in out   # 空の行は黙って読みとばす


def test_curious_personality_hint():
    import datetime as dt
    from robot import personality
    assert "年下の友達" in personality.hint("curious")
    assert personality.hint("plain") == ""
    even = dt.date(2026, 11, 9)   # ISO 第46週
    odd = dt.date(2026, 11, 16)   # ISO 第47週
    assert personality.is_curious("weekly", even)
    assert not personality.is_curious("weekly", odd)
    # 本当のことは、わざとまちがえない
    assert "わざとまちがえない" in personality.CURIOUS_STYLE


def test_speaker_name_kept_when_only_personality_in_system():
    from robot.conversation import Conversation, SimpleBrain

    class Faces:
        def current(self):
            return "p1", "ゆうと"

        def person(self, pid):
            return {"call": "ゆうくん"}

        def on_change(self, cb):
            pass
    brain = SimpleBrain("ピコ")
    brain.extra_system = lambda: "性格"
    conv = Conversation(brain)
    conv.faces = Faces()
    assert "ゆうくん" in conv._with_speaker("こんにちは")
    brain.speaker_in_system = True
    assert conv._with_speaker("こんにちは") == "こんにちは"


def test_ears_keep_running_while_replying():
    """返事を考えているあいだも耳は止まらない（前は音がたまって捨てられていた）。"""
    import threading
    import time as _t
    from robot.conversation import Conversation
    gate = threading.Event()
    listened = []

    class Ears:
        def listen(self):
            for t in ("イモ ひとつめ", "イモ ふたつめ"):
                listened.append(t)
                yield t
            gate.wait(2)

    c = Conversation(brain=None, ears=Ears())
    handled = []
    c.handle = lambda t: (handled.append(t), _t.sleep(0.5))
    c.start()
    _t.sleep(0.2)
    assert listened == ["イモ ひとつめ", "イモ ふたつめ"]  # 1つめの返事の途中でも2つめを聞けた
    gate.set()


def test_voicevox_voice_and_fallback(monkeypatch):
    import numpy as np
    import io as _io
    import wave as _wave
    buf = _io.BytesIO()
    with _wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000)
        w.writeframes(np.zeros(2400, np.int16).tobytes())
    calls = []

    def post(self, path, params, body=None, timeout=10):
        calls.append((path, params))
        if path == "/audio_query":
            return b'{"speedScale": 1, "pitchScale": 0}'
        return buf.getvalue()

    monkeypatch.setattr(cv.VoicevoxVoice, "_post", post)
    v = cv.VoicevoxVoice("http://mac:50021", speaker=3, play=False)
    data, rate = v.synth("こんにちは")
    assert rate == 24000 and len(data) == 2400
    assert calls[0] == ("/audio_query", {"text": "こんにちは", "speaker": 3})

    class JTalk:
        def synth(self, text):
            return np.ones(10, np.int16), 48000

    def down(self, *a, **k):
        raise OSError("no route")

    monkeypatch.setattr(cv.VoicevoxVoice, "_post", down)
    v = cv.VoicevoxVoice("http://mac:50021", fallback=JTalk(), play=False)
    assert v.synth("やあ")[1] == 48000          # つながらなければ Open JTalk
    assert v.synth("やあ")[1] == 48000          # しばらくは VOICEVOX を試さない


def test_fix_name_accent():
    q = {"accent_phrases": [
        {"moras": [{"text": "イ"}, {"text": "モ"}, {"text": "ダ"}, {"text": "ヨ"}], "accent": 2},
        {"moras": [{"text": "イ"}, {"text": "ヌ"}], "accent": 2}]}
    cv.fix_name_accent(q, "イモ")
    assert q["accent_phrases"][0]["accent"] == 1   # イ↘モだよ
    assert q["accent_phrases"][1]["accent"] == 2   # ほかの言葉はそのまま


def test_name_only_call_spotted_when_whisper_empty():
    """「イモ」だけだと Whisper は空にしがち。Vosk の名前見張りが聞いていれば呼ばれたことにする。"""
    import json as _json
    import numpy as np

    class Rec:
        def __init__(self, text=""):
            self.text = text
        def AcceptWaveform(self, c):
            return False
        def Result(self):
            return '{"text": ""}'
        def FinalResult(self):
            return _json.dumps({"text": self.text}, ensure_ascii=False)
        def Reset(self):
            pass

    class Seg:
        speaking = False
        buf = []
        def __init__(self):
            self.n = 0
        def feed(self, pcm):
            self.n += 1
            if self.n == 1:
                self.speaking = True
                self.buf = [pcm]
                return None
            self.speaking = False
            return b"\0" * 16000 * 2   # 1秒の発話
        def reset(self):
            pass

    ears = cv.Ears(None, recognizer=Rec(), transcriber=lambda a, r: "")
    ears.segmenter = Seg()
    ears.spot_name(cv.spot_words("イモ"), recognizer=Rec("芋"))
    pcm = np.zeros(1600, np.int16).tobytes()
    ep = ears.gate.epoch
    assert ears.process((ep, pcm)) is None
    assert ears.process((ep, pcm)) == "芋"


def test_asleep_only_wakes_on_name():
    c = cv.Conversation(brain=None, wake_words=("イモ",), is_attended=lambda: True)
    c.is_sleeping = lambda: True
    assert not c.should_reply("ボールは3種類")      # 顔が見えていても、眠っていたら返事しない
    assert c.should_reply("芋")                      # 名前を呼ばれたら起きる
    assert not c._expecting()
    c.is_sleeping = lambda: False
    assert c.should_reply("ボールは3種類")


# ---------------------------------------------------------------- 作りながら話す
def _stream_all(text, step=2, **kw):
    st = cv.SentenceStream(**kw)
    got = []
    for i in range(0, len(text), step):
        got += st.feed(text[i:i + step])
    return st, got + st.finish()


def test_sentence_stream_gives_sentences_one_by_one():
    st, got = _stream_all("[excited] {目:star 口:laugh} すごい！ きょうりゅう だいすき！ もっと おしえて。 おわり。")
    assert st.emotion == "excited" and st.spec == {"eyes": "star", "mouth": "laugh"}
    assert [g.strip() for g in got] == ["すごい！", "きょうりゅう だいすき！", "もっと おしえて。"]   # 3文まで
    assert st.done and st.text == "すごい！ きょうりゅう だいすき！ もっと おしえて。"


def test_sentence_stream_waits_for_face_parts_and_next_char():
    st = cv.SentenceStream()
    assert st.feed("[joy] ") == []
    assert st.feed("{目:happy") == []          # 顔の部品の途中
    assert st.feed("} やあ！") == []            # 「！？」と続くかもしれない
    assert st.feed("？ げんき") == ["やあ！？"]
    assert st.finish() == [" げんき"]


def test_sentence_stream_without_tag_or_parts():
    st, got = _stream_all("こんにちは。", face_parts=False)
    assert st.emotion == "neutral" and got == ["こんにちは。"]


def test_sentence_stream_matches_shorten():
    for raw in ["[joy] いち。に。さん。", "[joy] " + "あ" * 100, "[sad] ながい ぶん、" * 6 + "おわり。"]:
        st, _ = _stream_all(raw, step=3)
        assert st.text == cv.shorten(cv.clean_for_speech(cv.parse_reply(raw)[1]))


def test_sentence_stream_stops_unsafe():
    st, got = _stream_all("[joy] こんにちは。しね。")
    assert [g.strip() for g in got] == ["こんにちは。"] and st.unsafe


def test_ollama_streams_sentences():
    srv = FakeOllama(reply="[joy] {目:happy 口:smile} やあ！ あそぼう。 もう一回。 ばいばい。")
    try:
        brain = cv.make_brain("ollama", "m", ollama_url=srv.url)
        got = []
        emotion, answer = brain.reply("ねえ", on_sentence=lambda e, spec, t: got.append((e, t.strip())))
        assert got == [("joy", "やあ！"), ("joy", "あそぼう。"), ("joy", "もう一回。")]
        assert (emotion, answer) == ("joy", "やあ！ あそぼう。 もう一回。") and brain.streamed
        assert brain.last_face == {"eyes": "happy", "mouth": "smile"}
        body = srv.requests[-1][1]
        assert body["stream"] is True and body["keep_alive"] == cv.KEEP_ALIVE
    finally:
        srv.close()


def test_ollama_stream_unsafe_first_sentence_is_replaced():
    srv = FakeOllama(reply="[angry] しね。")
    try:
        brain = cv.make_brain("ollama", "m", ollama_url=srv.url)
        got = []
        assert brain.reply("ねえ", on_sentence=lambda *a: got.append(a)) == cv.SAFE_REPLY
        assert got == []
    finally:
        srv.close()


class ClipVoice(FakeVoice):
    def synth(self, text):
        return text, 16000

    def play_audio(self, data, rate):
        self.said.append(data)


class StreamBrain:
    vision = False
    face_parts = True

    def reply(self, text, image=None, on_sentence=None):
        on_sentence("joy", {"eyes": "star"}, "うん！")
        on_sentence("joy", {"eyes": "star"}, " いいよ。")
        self.last_face = {"eyes": "star"}
        return "joy", "うん！ いいよ。"


def test_conversation_speaks_while_thinking(monkeypatch):
    monkeypatch.setattr(cv.time, "sleep", lambda s: None)
    voice, ears = ClipVoice(), FakeEars()
    conv = cv.Conversation(StreamBrain(), voice, ears)
    assert conv.handle("あそぼう") == ("joy", "うん！ いいよ。")
    assert voice.said == ["うん！", "いいよ。"]
    assert ears.mutes == [True, False]            # 文と文のあいだもマイクは閉じたまま
    events = conv.poll()
    names = [e for e, _ in events]
    assert names[:3] == ["ack", "heard", "think"]
    assert "compose" in names and ("sign", "yes") in events
    assert [v for e, v in events if e == "caption"] == ["うん！", "うん！ いいよ。"]


def test_capture_with_external_recorder():
    """録音を別プログラム（arecord など）にまかせても、音が on_audio に届く。"""
    import sys
    import time as _t
    ears = cv.Ears(None, recognizer=object())
    ears.rate = 16000
    got = []
    ears.on_audio = lambda data: got.append(len(data))
    ears.capture_cmd = [sys.executable, "-c", "import sys; sys.stdout.buffer.write(bytes(32000))"]
    with ears._capture():
        for _ in range(50):
            if sum(got) >= 32000:
                break
            _t.sleep(0.05)
    assert sum(got) == 32000 and max(got) == 3200


def test_sentence_stream_face_parts_after_sentences():
    st = cv.SentenceStream()
    got = []
    for ch in ["[joy] ", "やあ！", " あそぼう。", " いこう。", " {目:happy", " 口:smile}"]:
        got += st.feed(ch)
    assert [g.strip() for g in got] == ["やあ！", "あそぼう。", "いこう。"]
    assert st.done and st.spec == {"eyes": "happy", "mouth": "smile"} and st.spec_late
    assert st.finished


def test_ollama_late_face_parts_reach_conversation(monkeypatch):
    monkeypatch.setattr(cv.time, "sleep", lambda s: None)
    srv = FakeOllama(reply="[joy] うん！ いいよ。 {目:star 口:laugh}")
    try:
        brain = cv.make_brain("ollama", "m", ollama_url=srv.url)
        voice, ears = ClipVoice(), FakeEars()
        conv = cv.Conversation(brain, voice, ears)
        assert conv.handle("あそぼう") == ("joy", "うん！ いいよ。")
        assert voice.said == ["うん！", "いいよ。"]
        assert "compose" in [e for e, _ in conv.poll()]
        assert brain.history[-1]["content"].endswith("[joy] うん！ いいよ。")
    finally:
        srv.close()


def test_name_as_a_thing_is_not_a_call():
    w = cv.wake_variants("イモ")
    for heard in ["イモ、おはよう", "イモオハイオ", "楽しかったイモ", "イモ!", "イモは なにが すき？",
                  "ねえ芋", "イモー！", "イモ何時?"]:
        assert cv.is_called(heard, w), heard
    for heard in ["イモが増えてきまして、NFTが盛り上がっていた時に", "イモの作品次第", "イモが集めたやつかな",
                  "イモートが寝てる", "イモの見つけた", "いもうとが ねてる"]:
        assert not cv.is_called(heard, w), heard
    assert cv.is_called("イモの絵、かいて。イモ、きいてる？", w)   # 2回目は呼びかけ


def test_overheard_name_as_a_thing_is_ignored():
    c = cv.Conversation(FixedBrain(), wake_words=("イモ",), is_attended=lambda: False)
    assert not c.should_reply("イモが増えてきまして")
    assert c.should_reply("イモ、おはよう")


def test_weak_unclear_sound_does_not_ask_again():
    c = cv.Conversation(FixedBrain(), wake_words=("イモ",), is_attended=lambda: True)
    c._thinking = True
    c._on_unclear("", weak=True)
    assert "caption" not in [e for e, _ in c.poll()]
    c._thinking = True
    c._on_unclear("", weak=False)
    assert ("caption", "ん？ もういっかい いって？") in c.poll()


def test_waits_longer_after_asking_a_question(monkeypatch):
    c = cv.Conversation(FixedBrain(), wake_words=("イモ",), is_attended=lambda: False)
    c.last_reply, c.asked = cv.time.monotonic() - 20, True
    assert c.should_reply("あかいの")
    c.asked = False
    assert not c.should_reply("あかいの")


def test_wants_look_needs_this_with_a_question():
    assert cv.wants_look("これ なに？") and cv.wants_look("それ だれ") and cv.wants_look("これみて")
    assert not cv.wants_look("イモは足元からどうしてそれが分かったの")


def test_empty_reply_is_retried_with_shorter_history():
    srv = FakeOllama(reply="[joy] {目:happy 口:smile} きょうは いいてんき！")
    try:
        brain = cv.make_brain("ollama", "m", ollama_url=srv.url)
        for i in range(4):
            brain.reply(f"その{i}")
        srv.requests.clear()
        srv.replies = [" " * 300, "[joy] かんがえなおしたよ。"]
        got = []
        assert brain.reply("ねえ", on_sentence=lambda e, sp, t: got.append(t)) == ("joy", "かんがえなおしたよ。")
        assert [t for t in got if t] == ["かんがえなおしたよ。"]
        sizes = [len(b["messages"]) for p, b in srv.requests if p == "/api/chat"]
        assert sizes == [12, 8]                        # 指示 + 見本 + 履歴 + 今回
        assert not any("{" in m["content"] for m in brain.history)   # 顔の部品は残さない
    finally:
        srv.close()


def test_filler_is_varied_and_never_kept_in_history():
    srv = FakeOllama(reply=" ")
    try:
        brain = cv.make_brain("ollama", "m", ollama_url=srv.url)
        got = [brain.reply("ねえ") for _ in range(6)]
        assert all(e == "confused" and a in brain.EMPTY for e, a in got)
        assert all(a != b for a, b in zip(got, got[1:]))
        assert brain.history == []
    finally:
        srv.close()


def test_gemma4_text_goes_raw_and_images_go_to_chat():
    srv = FakeOllama(reply="joy] 歯が大きいからだよ。")
    try:
        brain = cv.make_brain("ollama", "gemma4:12b", ollama_url=srv.url)
        assert brain.reply("なんで強いの？") == ("joy", "歯が大きいからだよ。")
        path, body = srv.requests[-1]
        assert path == "/api/generate" and body["raw"] and body["prompt"].endswith("<channel|>[")
        assert "messages" not in body
        srv.reply = "[joy] りんごだね。"
        assert brain.reply("これなに？", b"jpeg") == ("joy", "りんごだね。")
        assert srv.requests[-1][0] == "/api/chat" and srv.requests[-1][1]["messages"][-1]["images"]
    finally:
        srv.close()


def test_kanji_sample_is_sent_but_never_kept():
    srv = FakeOllama(reply="[joy] 今日は晴れだね。")
    try:
        brain = cv.make_brain("ollama", "m", ollama_url=srv.url)
        brain.reply("おはよう")
        msgs = srv.requests[-1][1]["messages"]
        assert [m["role"] for m in msgs] == ["system", "user", "assistant", "user"]
        assert msgs[1]["content"] in [q for smp in cv.SAMPLES for q, _ in smp]
        assert cv.KANJI_RULE in msgs[0]["content"] and cv.KANJI_RULE in msgs[-1]["content"]
        assert [m["content"] for m in brain.history] == ["おはよう", "[joy] 今日は晴れだね。"]
        assert list(brain.variety.answers) == ["今日は晴れだね。"]
        brain.face_parts = False
        assert "{" not in brain.sample_turns()[1]["content"]
    finally:
        srv.close()
