import random

from robot import conversation as cv
from robot.variety import MOVES, Picker, Variety


def test_avoid_lists_recent_opening_and_repeated_ending():
    v = Variety(random.Random(1))
    v.add("そうなんだ！ いっしょに あそぼうね。")
    v.add("そうなんだ！ おにごっこして あそぼうね。")
    got = v.avoid()
    assert "そうなんだ" in got and "〜あそぼうね" in got
    assert "おにごっこして あそぼうね" not in got      # 1回だけの文は止めない


def test_moves_do_not_repeat_and_no_question_after_question():
    v = Variety(random.Random(2))
    v.add("きみは なにが すき？")
    ask = next(m[1] for m in MOVES if m[0] == "ask")
    got = [v.pick_move() for _ in range(40)]
    assert ask not in got
    assert all(a != b for a, b in zip(got, got[1:]))
    assert len(set(got)) == len(MOVES) - 1


def test_picker_never_same_twice():
    p = Picker(random.Random(3))
    got = [p("k", ("a", "b", "c")) for _ in range(30)]
    assert all(a != b for a, b in zip(got, got[1:]))
    assert p("one", ("x",)) == p("one", ("x",)) == "x"


class Echo(cv._BrainBase):
    def _ask(self, text, image, on_sentence=None):
        self.sent = self.with_notes(text)
        return "joy", "やあ！ げんき？"


def test_notes_are_sent_but_not_kept_in_history():
    b = Echo("イモ", 10)
    b.reply("ねえ")
    assert b.sent == "ねえ"                 # variety がなければそのまま
    b.variety = Variety()
    b.reply("いま なんじ？")
    assert b.sent.startswith("いま なんじ？") and "いまは" in b.sent and "伝言" in b.sent
    assert b.history[-2]["content"] == "いま なんじ？"


def test_old_history_is_trimmed_after_a_long_silence():
    b = Echo("イモ", 10)
    for i in range(5):
        b.reply(str(i))
    assert len(b.history) == 10
    b.last_turn -= b.STALE + 1
    b.reply("ひさしぶり")
    assert [m["content"] for m in b.history if m["role"] == "user"] == ["3", "4", "ひさしぶり"]


def test_now_text():
    import time
    assert cv.now_text(time.strptime("2026-12-30 22:10", "%Y-%m-%d %H:%M")) == "12月30日 水曜日 午後10時ごろ"


def test_new_years_eve_is_named():
    import time
    t = cv.now_text(time.strptime("2026-12-31 09:00", "%Y-%m-%d %H:%M"))
    assert "木曜日・大晦日" in t and "明日" in t


def test_name_inside_another_word_is_not_a_call():
    w = cv.wake_variants("イモ")
    for s in ("おしまいもう片付ける", "あまいもの食べたい", "ちいさいも"):
        assert not cv.is_called(s, w), s
    for s in ("イモ、おはよう", "いも、おはよう", "ねえいも", "ねえ、いも", "おはようイモ", "おはよういも", "おやすみいも", "芋"):
        assert cv.is_called(s, w), s


def test_family_talk_about_the_name_is_not_a_call():
    w = cv.wake_variants("イモ")
    for s in ("イモじゃなくて油気を取るやつね", "最近なんだけどイモじゃないけど", "イモは向きがあるじゃん",
              "イモプラス3だというのか", "これは、イモカーちゃんです", "イモも食べるよ", "イモ持っていくの?",
              "イモも軽いのでいいやって"):
        assert not cv.is_called(s, w), s
    for s in ("イモはなにが好き？", "イモってなんさい？", "イモ、ハチメツって何?", "イモすごいね", "イモイモ",
              "イモだいすき", "イモも遊ぶ？", "イモ聞いてる？"):
        assert cv.is_called(s, w), s


def test_habits_are_stopped_after_two_uses():
    v = Variety(random.Random(4))
    v.add("カレーを食べたんだね！")
    assert v.habits() == []
    v.add("公園に行ったんだね！とっても楽しそう。")
    assert len(v.habits()) == 1 and "〜なんだね" in v.hint()


def test_last_drawing_is_told_to_the_brain():
    import time
    b = Echo("イモ", 10)
    b.variety = Variety()
    b.drawn = ("アイスクリーム", time.monotonic())
    b.reply("なに かいたの？")
    assert "アイスクリーム" in b.sent
    b.drawn = ("アイスクリーム", time.monotonic() - b.STALE - 1)
    b.reply("なに かいたの？")
    assert "アイスクリーム" not in b.sent
