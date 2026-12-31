"""天気：「あした あめ ふる？」に答える。

天気は Open-Meteo（https://open-meteo.com/ 、無料・登録なし・非商用、データは CC BY 4.0）に聞く。
外に送るのは、都道府県の県庁所在地のおおよその緯度・経度（0.1度＝約10km きざみ）だけ。
名前・声・会話の中身は送らない。聞かれたときだけ問い合わせ、30分は同じ結果を使う。

地域は ROBOT_WEATHER_AREA=東京 のように都道府県名で入れる。"35.7,139.7" のようにも書ける。
"""
import json
import re
import time
import unicodedata
import urllib.parse
import urllib.request

from .skills import Skill

URL = "https://api.open-meteo.com/v1/forecast"
# 都道府県 → 県庁所在地のおおよその場所
PREFS = {
    "北海道": (43.1, 141.4), "青森": (40.8, 140.7), "岩手": (39.7, 141.2), "宮城": (38.3, 140.9),
    "秋田": (39.7, 140.1), "山形": (38.2, 140.4), "福島": (37.8, 140.5), "茨城": (36.3, 140.4),
    "栃木": (36.6, 139.9), "群馬": (36.4, 139.1), "埼玉": (35.9, 139.6), "千葉": (35.6, 140.1),
    "東京": (35.7, 139.7), "神奈川": (35.4, 139.6), "新潟": (37.9, 139.0), "富山": (36.7, 137.2),
    "石川": (36.6, 136.6), "福井": (36.1, 136.2), "山梨": (35.7, 138.6), "長野": (36.7, 138.2),
    "岐阜": (35.4, 136.7), "静岡": (35.0, 138.4), "愛知": (35.2, 136.9), "三重": (34.7, 136.5),
    "滋賀": (35.0, 135.9), "京都": (35.0, 135.8), "大阪": (34.7, 135.5), "兵庫": (34.7, 135.2),
    "奈良": (34.7, 135.8), "和歌山": (34.2, 135.2), "鳥取": (35.5, 134.2), "島根": (35.5, 133.1),
    "岡山": (34.7, 133.9), "広島": (34.4, 132.5), "山口": (34.2, 131.5), "徳島": (34.1, 134.6),
    "香川": (34.3, 134.0), "愛媛": (33.8, 132.8), "高知": (33.6, 133.5), "福岡": (33.6, 130.4),
    "佐賀": (33.2, 130.3), "長崎": (32.7, 129.9), "熊本": (32.8, 130.7), "大分": (33.2, 131.6),
    "宮崎": (31.9, 131.4), "鹿児島": (31.6, 130.6), "沖縄": (26.2, 127.7),
}
_ASK = re.compile(r"(天気|てんき|気温|きおん)(は|って|を)?(どう|なに|何|おしえて|教えて|[?？])|(天気|てんき)(は|って)$"
                  r"|(外|そと)(は|って)?(さむい|寒い|あつい|暑い)(か|かな|の)?[?？]"
                  r"|(雨|あめ|雪|ゆき)(は|が|って)?(ふる|降る|ふります|降ります)(か|かな|の)?[?？]"
                  r"|(傘|かさ)(は|って)?(いる|いります|ひつよう|必要)(か|かな|の)?[?？]")
_DAYS = "月火水木金土日"
# 天気に答えたすぐあとの「じゃあ あさっては？」
_NEXT = re.compile(rf"(じゃあ|じゃ|では|なら)?(今日|きょう|明日|あした|明後日|あさって|しあさって|週末|来週|(来週の)?[{_DAYS}]曜日?)(は|って)?[?？]?")


def find_pref(text):
    """文の中の都道府県。「東京都」を京都とまちがえないよう、いちばん前にあるものを選ぶ。"""
    hits = [(text.find(p), p) for p in PREFS if p in text]
    return min(hits)[1] if hits else None


def parse_area(area):
    """設定の文字 → (緯度, 経度)。空・読めないときは None。"""
    area = unicodedata.normalize("NFKC", area or "").strip()
    m = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)", area)
    if m:
        lat, lon = float(m.group(1)), float(m.group(2))
        return (round(lat, 1), round(lon, 1)) if abs(lat) <= 90 and abs(lon) <= 180 else None
    pref = find_pref(area)
    return PREFS[pref] if pref else None


def which_day(text, weekday):
    """何日あとの天気か。(日数, 呼び方)。過ぎた日なら (None, 呼び方)。weekday は今日の曜日（月=0）。"""
    t = unicodedata.normalize("NFKC", text or "")
    for words, n, name in ((("おととい", "一昨日"), None, "おととい"), (("昨日", "きのう"), None, "きのう"),
                           (("しあさって", "明々後日"), 3, "しあさって"), (("あさって", "明後日"), 2, "あさって"),
                           (("あした", "明日", "あす"), 1, "あした"),
                           (("今日", "きょう", "いま", "今"), 0, "きょう")):
        if any(w in t.replace("今度", "") for w in words):
            return n, name
    m = re.search(r"(\d+)日後", t)
    if m:
        return int(m.group(1)), f"{m.group(1)}日後"
    if "週末" in t or "しゅうまつ" in t:
        t += "土曜"
    m = re.search(rf"([{_DAYS}])曜", t)
    if m:
        wd = _DAYS.index(m.group(1))
        if "来週" in t or "らいしゅう" in t:
            return 7 - weekday + wd, f"来週の {m.group(1)}曜日"
        return (wd - weekday) % 7, f"{m.group(1)}曜日"
    return 0, "きょう"


def sky(code):
    """WMO の天気の番号 → (言い方, 種類)。"""
    if code <= 1:
        return "はれ", "sun"
    if code == 2:
        return "はれ ときどき くもり", "sun"
    if code == 3:
        return "くもり", "cloud"
    if code in (45, 48):
        return "きり", "cloud"
    if 71 <= code <= 77 or code in (85, 86):
        return "ゆき", "snow"
    if code >= 95:
        return "かみなりと あめ", "storm"
    return "あめ", "rain"


def report(name, code, high, low, pop, place=""):
    """(感情, 話す文)。ひと言目で天気、つぎに気温、さいごに気をつけること。"""
    word, kind = sky(int(code))
    out = [f"{name}の {place + 'の ' if place else ''}てんきは、{word}みたい。"]
    if high is not None:
        out.append(f"いちばん あったかくて {round(high)}度だよ。" if high < 25
                   else f"いちばん あつくて {round(high)}度だよ。")
    if kind in ("rain", "storm"):
        out.append("おでかけには かさを もっていこうね。")
    elif kind == "snow":
        out.append("すべらないように きをつけてね。")
    elif pop is not None and pop >= 40:
        out.append("でも、あめが ふるかもしれないよ。")
    elif high is not None and high >= 30:
        out.append("おみずを いっぱい のもうね。")
    elif low is not None and low <= 5:
        out.append("さむいから、あったかくしてね。")
    emotion = {"sun": "joy", "snow": "excited", "storm": "surprise"}.get(kind, "neutral")
    return emotion, " ".join(out)


class Weather(Skill):
    name = "weather"
    hint = ("[weather:いつ] 天気・気温・雨がふるか・かさがいるかを調べる。「あした雨ふる？」→[weather:あした]、"
            "「外さむい？」→[weather:今日]。"
            "天気は自分で想像して答えないで、かならずこれを使う。"
            "「いい天気だね」のような感想には使わない。")
    CACHE = 1800.0

    def __init__(self, area=None, timeout=6.0, clock=time.monotonic):
        self.where = parse_area(area)
        self.timeout, self.clock = timeout, clock
        self._told = -1e9    # 最後に天気を答えた時刻
        self._cache = {}     # 場所 → (時刻, 結果)

    def direct(self, text):
        t = re.sub(r"[\s、。]", "", text)
        if self.clock() - self._told < 60 and _NEXT.fullmatch(t):
            return ""
        return "" if _ASK.search(t) else None

    def _get(self, query):
        with urllib.request.urlopen(f"{URL}?{query}", timeout=self.timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def fetch(self, where):
        hit = self._cache.get(where)
        if hit and self.clock() - hit[0] < self.CACHE and hit[1]["time"][0] == time.strftime("%Y-%m-%d"):
            return hit[1]
        daily = self._get(urllib.parse.urlencode({
            "latitude": where[0], "longitude": where[1], "timezone": "Asia/Tokyo", "forecast_days": 14,
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"}))["daily"]
        self._cache[where] = (self.clock(), daily)
        return daily

    def run(self, arg, text, conv):
        emotion, answer = self.answer(arg, text)
        conv._answer(emotion, answer)
        self._told = self.clock()
        return answer

    def answer(self, arg, text, weekday=None):
        weekday = time.localtime().tm_wday if weekday is None else weekday
        n, name = which_day(text, weekday)
        if n == 0 and name == "きょう":     # 文に日がなければ、AI が前の話から読みとった日
            n, name = which_day(arg, weekday)
        if n is None:
            return "confused", f"{name}の てんきは わからないんだ。これからの てんきなら わかるよ。"
        pref = find_pref(text)
        where = PREFS[pref] if pref else self.where
        if not where:
            return "confused", "どこの てんきを みればいいか、まだ おしえてもらってないんだ。おうちの人に いってみてね。"
        try:
            d = self.fetch(where)
            code = d["weather_code"][n]
            if code is None:
                raise ValueError("その日の予報がない")
            high, low, pop = (d[k][n] for k in ("temperature_2m_max", "temperature_2m_min",
                                               "precipitation_probability_max"))
        except IndexError:
            return "confused", "そんなに さきの てんきは まだ わからないんだ。"
        except (OSError, ValueError, KeyError, TypeError) as e:
            print(f"[天気] 調べられませんでした（{e}）")
            return "sad", "ごめんね、いま てんきを しらべられなかった。"
        return report(name, code, high, low, pop, pref or "")
