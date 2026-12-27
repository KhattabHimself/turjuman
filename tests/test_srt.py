from tarjuman.srt import to_srt


def test_basic_cue():
    out = to_srt([(1.0, 3.5, "Hello world")])
    assert out.startswith("1\n00:00:01,000 --> 00:00:03,500\nHello world\n")


def test_long_text_is_split_into_cues_of_two_lines():
    text = " ".join(["word"] * 60)
    out = to_srt([(0.0, 30.0, text)])
    cues = [c for c in out.strip().split("\n\n") if c]
    assert len(cues) > 1
    for c in cues:
        lines = c.split("\n")[2:]
        assert len(lines) <= 2 and all(len(l) <= 42 for l in lines)
    # time spans are contiguous and end at the original end
    assert "00:00:30,000" in cues[-1]


def test_zero_length_gets_a_duration():
    out = to_srt([(5.0, 5.0, "x")])
    assert "00:00:05,000 --> 00:00:06,500" in out
