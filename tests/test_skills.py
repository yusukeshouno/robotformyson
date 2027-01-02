"""できること（タイマー・天気・絵つきのお話）と、AI がそれを選ぶしくみのテスト。"""
import json
import time

import pytest

from robot import conversation as cv
from robot import drawing as dr
from robot import hero
from robot.skills import DrawSkill, Skills
from robot.story import Story
from robot.timer import Timer, chime, durations, spoken
from robot.weather import Weather, find_pref, parse_area, report, which_day
from tests.test_conversation import ollama  # noqa: F401
from tests.test_drawing import FakeArtist


class Talk:
    """conv の代わり。話したことを集める。"""

    def __init__(self):
        self.said = []

    def _answer(self, emotion, text):
        self.said.append(text)


def everything():
    return Skills([Timer(), Weather("東京"), DrawSkill(), Story(FakeArtist([]))])


# ---------------------------------------------------------------- AI が選ぶ
def feed(raw, size=3, face_parts=False):
    s = cv.SentenceStream(face_parts=face_parts, skills=everything())
    out = []
    for i in range(0, len(raw), size):
        out += s.feed(raw[i:i + size])
    return s, out + s.finish()


@pytest.mark.parametrize("size", [1, 3, 50])
@pytest.mark.parametrize("raw, skill, said", [
    ("[timer:3分]", ("timer", "3分"), []),
    ("[timer：3分] 3分はかるね！", ("timer", "3分"), []),
    ("[joy] [story:くま]", ("story", "くま"), []),
    ("[weather]", ("weather", ""), []),
    ("[joy] タイマーはね、時間をはかるものだよ。", None, ["タイマーはね、時間をはかるものだよ。"]),
    ("[joy] いいよ。[timer:3", None, ["いいよ。"]),       # 閉じなかったタグは読み上げない
])
def test_stream_finds_skill(raw, skill, said, size):
    s, out = feed(raw, size)
    assert s.skill == skill
    if skill is None or said:
        assert out == said
    assert not any("[" in x for x in out)


def test_brain_picks_skill_and_remembers_tag(ollama):  # noqa: F811
    brain = cv.make_brain("ollama", "m", "イモ", ollama.url)
    conv = cv.Conversation(brain)
    conv.skills = brain.skills = everything()
    ollama.reply = "[timer:5分]"
    conv.handle("ごはんまで ちょっとまってて、ごふんくらい")
    assert conv.skills.get("timer").active
    assert conv.skills.get("timer").length == 300
    assert brain.history[-1]["content"].startswith("[timer:5分] 5分はかるね")
    assert "[timer:長さ]" in ollama.requests[-1][1]["messages"][0]["content"]
    ollama.reply = "[joy] たのしいね！"      # つぎは、ふつうの返事
    assert conv.handle("たのしいね") == ("joy", "たのしいね！")


def test_skill_error_is_told():
    conv = cv.Conversation(None)
    conv.skills = everything()
    conv.skills.get("timer").run = lambda *a: 1 / 0
    conv._use_skill("timer", "", "タイマー")
    assert any("うまく できなかった" in str(e[1]) for e in conv.poll())


@pytest.mark.parametrize("text", [
    "きょうは いい天気だね", "きょうは いい天気", "3分で食べたよ", "お話しよう", "雨ふってたよ", "カップラーメンは3分はかるんだよ",
    "先生がお話を聞かせてくれたよ", "もうすぐ7時だよ", "おもしろい話して"])
def test_chat_is_not_taken_as_skill(text):
    assert everything().direct(text) is None


@pytest.mark.parametrize("text, name", [
    ("3分たったら教えて", "timer"), ("5分後に呼んで", "timer"), ("タイマー10分", "timer"),
    ("さんぷん はかって", "timer"), ("あしたの天気は？", "weather"), ("きょうの天気おしえて", "weather"),
    ("あした雨ふる？", "weather"), ("かさいる？", "weather"), ("くまのお話聞かせて", "story"), ("えほん よんで", "story"),
    ("ねる前に なんかお話して", "story"), ("外さむい？", "weather")])
def test_direct(text, name):
    assert everything().direct(text)[0] == name


# ---------------------------------------------------------------- タイマー
@pytest.mark.parametrize("text, sec", [
    ("3分", [180]), ("３分", [180]), ("十五分", [900]), ("二十秒", [20]), ("1時間半", [5400]), ("1分半", [90]),
    ("1分30秒", [90]), ("さんぷん", [180]), ("さんじゅっぷん", [1800]), ("7時", []), ("3分じゃなくて5分", [180, 300])])
def test_durations(text, sec):
    assert durations(text) == sec


def test_spoken():
    assert [spoken(s) for s in (180, 90, 5400, 45)] == ["3分", "1分30秒", "1時間30分", "45秒"]


def test_timer_rings_until_heard():
    t = [0.0]
    timer, talk = Timer(clock=lambda: t[0]), Talk()
    timer.run("3分", "3分たったら教えて", talk)
    assert timer.poll() is None
    t[0] = 60
    assert timer.direct("あと何分？") == "のこり"
    timer.run("のこり", "あと何分？", talk)
    assert talk.said[-1] == "あと 2分だよ。"
    t[0] = 181
    assert timer.poll() == "3分 たったよ！"
    assert timer.poll() is None and not timer.active
    t[0] = 192
    assert timer.poll() == "3分 たったよ！"
    timer.heard()
    t[0] = 300
    assert timer.poll() is None


def test_timer_asks_length_then_accepts_only_length():
    t = [0.0]
    timer, talk = Timer(clock=lambda: t[0]), Talk()
    timer.run("?", "タイマーかけて", talk)
    assert "なんぷん" in talk.said[-1] and not timer.active
    assert timer.direct("5分") == "5分"
    t[0] = 60
    assert timer.direct("5分") is None        # 時間がたったら、ただの会話


def test_timer_correction_cancel_and_limit():
    timer, talk = Timer(), Talk()
    timer.run("5分", "3分じゃなくて5分", talk)
    assert timer.length == 300
    timer.run("10分", "7分はかって", talk)     # AI の写しまちがいより、子どもの言葉
    assert timer.length == 420
    timer.run(timer.direct("タイマーとめて"), "タイマーとめて", talk)
    assert not timer.active
    timer.run("5時間", "5時間はかって", talk)
    assert not timer.active


def test_chime():
    data, rate = chime()
    assert data.dtype.name == "int16" and 0.5 < len(data) / rate < 2


# ---------------------------------------------------------------- 天気
def test_area_and_day():
    assert parse_area("東京都") == (35.7, 139.7) and parse_area("京都") == (35.0, 135.8)
    assert parse_area("35.6812,139.7671") == (35.7, 139.8)      # くわしい場所は外に出さない
    assert parse_area("") is None and parse_area("どこか") is None
    assert find_pref("東京都の天気") == "東京"
    assert which_day("あさっての天気", 3) == (2, "あさって")
    assert which_day("土曜日は晴れる？", 3) == (2, "土曜日")
    assert which_day("来週の月曜日", 3) == (4, "来週の 月曜日")
    assert which_day("昨日の天気", 3)[0] is None
    assert which_day("3日後の天気", 3)[0] == 3


def make_weather(area="東京"):
    w = Weather(area)
    w.queries = []

    def get(query):
        w.queries.append(query)
        return {"daily": {"time": [time.strftime("%Y-%m-%d")] + ["x"] * 13,
                          "weather_code": [0, 61] + [3] * 11 + [None],
                          "temperature_2m_max": [12.4, 9.6] + [20.0] * 12,
                          "temperature_2m_min": [3.0, 4.0] + [10.0] * 12,
                          "precipitation_probability_max": [0, 80] + [50] * 12}}
    w._get = get
    return w


def test_weather_answers():
    w = make_weather()
    assert w.answer("", "きょうの天気は？")[1] == \
        "きょうの てんきは、はれみたい。 いちばん あったかくて 12度だよ。 さむいから、あったかくしてね。"
    assert "かさ" in w.answer("", "あした雨ふる？")[1]
    assert "あした" in w.answer("あした", "じゃあ その次の日は？")[1]
    assert len(w.queries) == 1                                   # 30分は同じ結果を使う
    assert "大阪の" in w.answer("", "大阪の天気は？")[1] and "latitude=34.7" in w.queries[1]
    assert "わからない" in w.answer("", "30日後の天気は？")[1]
    assert "わからない" in w.answer("", "きのうの天気は？")[1]


def test_weather_follow_up():
    w = make_weather()
    assert w.direct("じゃあ あさっては？") is None      # 天気の話をしていなければ、ただの会話
    w.run("", "あしたの天気は？", Talk())
    assert w.direct("じゃあ あさっては？") == "" and w.direct("土曜日は？") == ""
    assert w.direct("あさっては遠足だよ") is None


def test_weather_without_area_or_net():
    assert "おしえてもらってない" in make_weather(None).answer("", "天気は？")[1]
    w = Weather("東京")
    w._get = lambda q: (_ for _ in ()).throw(OSError("no net"))
    assert "しらべられなかった" in w.answer("", "天気は？")[1]


def test_report_missing_numbers():
    assert report("きょう", 3, None, None, None)[1] == "きょうの てんきは、くもりみたい。"


# ---------------------------------------------------------------- お話
STORY = {"title": "くまのふうせん", "hero": {"kind": "bear", "look": "茶色いくま", "color": "normal", "hat": "red"}, "scenes": [
    {"text": f"くまが{i}歩あるいたよ。風船があったよ。", "mood": "happy",
     "place": "room", "thing": f"ふしぎな箱{i}"} for i in range(4)]}


def tell(answers, text="くまのお話聞かせて", during=None):
    class B:
        history = []

        def remember(self, *a):
            self.history = [a]

    conv = cv.Conversation(B(), wake_words=("イモ",))
    said = []
    conv.narrate = said.append
    story = Story(FakeArtist(answers))
    now = [0.0]

    def sleep(s):
        now[0] += s
        time.sleep(0.001)
    story.clock, story.sleep = (lambda: now[0]), sleep
    conv.skills = Skills([story])
    conv.handle(text)
    if during:
        during(conv, story)
    for _ in range(500):
        if not story.active and story.pages.qsize() and story.pages.queue[-1] is None:
            break
        time.sleep(0.01)
    time.sleep(0.05)
    return conv, story, said, list(story.pages.queue)


def test_story_reads_scenes_with_pictures():
    conv, story, said, pages = tell([STORY] + [dr.EXAMPLE] * 4)
    assert not story.active
    assert len(said) == 1 + 8 and "くまのふうせん" in said[0]
    assert len(pages) == 5 and pages[-1] is None
    assert "くまのふうせん" in conv.brain.history[0][3]
    assert conv.asked


def test_story_goes_on_without_pictures():
    _, _, said, pages = tell([STORY])        # 物の絵は全部失敗: 主人公だけの絵になる
    assert len(said) == 9 and len(pages) == 5
    rocket = dict(STORY, hero={"kind": "other", "look": "ロケット"})
    _, _, said, pages = tell([rocket])       # 動物でないときは絵なしで読む
    assert len(said) == 9 and pages == [None]


def test_known_things():
    assert hero.known_thing("赤い風船") == "風船" and hero.known_thing("おはな") == "花"
    assert hero.known_thing("電車") is None and hero.known_thing("") is None
    for shapes in hero.THINGS.values():
        d = dr.Drawing({"background": "skyblue", "shapes": shapes})
        assert len(d.strokes) == len(shapes)


def test_every_hero_and_place_can_be_drawn():
    for kind in hero.ANIMALS:
        for mood, place in zip(hero.MOODS * 2, hero.PLACES):
            d = dr.Drawing(hero.scene({"kind": kind, "hat": "red"}, mood, place, dr.EXAMPLE["shapes"]))
            assert d.ok and len(d.strokes) > 8


def test_story_failure_and_unsafe():
    bad = json.loads(json.dumps(STORY))
    bad["scenes"][0]["text"] = "ころすぞ。"
    conv, _, said, pages = tell([bad, bad])
    assert said == [] and pages == [None]
    assert any("おもいつかなかった" in str(e[1]) for e in conv.poll())


def test_story_ignores_chatter_and_stops():
    def during(conv, story):
        assert conv.telling() is story
        assert conv.handle("わあ すごい") is None and story.active
        conv.handle("もう やめて")
        assert not story.active
    conv, _, said, pages = tell([STORY] + [dr.EXAMPLE] * 4, during=during)
    assert len(said) < 9 and conv.brain.history == []


def test_artist_stops_when_cancelled(ollama):  # noqa: F811
    a = dr.Artist(ollama.url, "m")
    ollama.reply = json.dumps(dr.EXAMPLE)
    assert a.picture("いえ").ok
    a.cancelled = lambda: True
    with pytest.raises(ValueError):
        a.picture("いえ")
