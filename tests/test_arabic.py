from tarjuman.arabic import arabic_ratio, normalize, words


def test_normalize_folds_letters_and_diacritics():
    assert normalize("إِنَّ الْحَمْدَ لِلَّهِ") == normalize("ان الحمد لله")
    assert normalize("رحمة") == normalize("رحمه")
    assert normalize("على") == normalize("علي")


def test_ligature_expands():
    assert "صلي الله عليه وسلم" in normalize("محمد ﷺ")


def test_words_and_ratio():
    assert words("قال: رسول، الله!") == ["قال", "رسول", "الله"]
    assert arabic_ratio("hello") == 0
    assert arabic_ratio("السلام عليكم") > 0.9
