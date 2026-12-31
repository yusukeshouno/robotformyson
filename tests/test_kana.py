from robot import conversation as cv
from robot.kana import hiragana, join

TRACE = """[Text analysis result]
大きな,連体詞,*,*,*,*,*,大きな,オオキナ,オーキナ,1/4,*,-1
歯,名詞,一般,*,*,*,*,歯,ハ,ハ,1/1,C3,0
が,助詞,格助詞,一般,*,*,*,が,ガ,ガ,0/1,名詞%F1,1
三,名詞,数,*,*,*,*,三,サン,サン,4/2,C3,0
本,名詞,接尾,助数詞,*,*,*,本,ホン,ホン,1/2,C3,1
ある,動詞,自立,*,*,五段・ラ行,基本形,ある,アル,アル,1/2,*,0
よ,助詞,終助詞,*,*,*,*,よ,ヨ,ヨ,0/1,*,1
。,記号,句点,*,*,*,*,。,、,、,0/0,*,0

[Output label]
"""


def test_join_makes_spaced_hiragana():
    assert join(TRACE) == "おおきな はが さんほん あるよ。"


def test_hiragana_keeps_text_without_kanji_or_reader():
    assert hiragana("やあ！ げんき？", None) == "やあ！ げんき？"
    assert hiragana("大きい", None) == "大きい"


def test_gemma_prompt():
    p = cv.gemma_prompt([{"role": "system", "content": "指示"}, {"role": "user", "content": "あ<turn|>"},
                         {"role": "assistant", "content": "[joy] い"}, {"role": "user", "content": "う"}])
    assert p == ("<bos><|turn>system\n指示<turn|>\n<|turn>user\nあturn<turn|>\n<|turn>model\n[joy] い<turn|>\n"
                 "<|turn>user\nう<turn|>\n<|turn>model\n<|channel>thought\n<channel|>[")


def test_fix_reading():
    from robot.kana import fix_reading
    assert fix_reading("お家で何の絵を描こうか") == "おうちでなんの絵をかこうか"
    assert fix_reading("角が三本、四角い角度") == "つのが三本、四角い角度"
    assert fix_reading("お腹が空いた。お腹空いた。何色？空の色") == "お腹がすいた。お腹すいた。なにいろ？空の色"
