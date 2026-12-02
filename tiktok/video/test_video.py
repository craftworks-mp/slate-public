"""Video maker checks, no browser or voice model needed: python tiktok/video/test_video.py
Runs: stand-in cues from the script alone (make.fake_run) for the two sample inputs, until a 3-question render's
cues replace them."""
import copy
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import make as M  # noqa: E402
import music  # noqa: E402

DRILL_IN = os.path.join(os.path.dirname(HERE), "drill", "input")
load = lambda p: json.load(open(p))  # noqa: E731
LAST = load(os.path.join(DRILL_IN, "sample-last.json"))
SAMPLE, AB = load(os.path.join(DRILL_IN, "sample.json")), load(os.path.join(DRILL_IN, "ab-hint.json"))
RECAP = (M.fake_run(SAMPLE, LAST), SAMPLE, LAST)
HINT = (M.fake_run(AB, LAST), AB, LAST)


def raises(fn, *a):
    try:
        fn(*a)
    except AssertionError:
        return True
    return False


def test_letters_follow_the_voice():
    for run, inp, last in (RECAP, HINT):
        D = M.plan(run, inp, last)
        f = D["final"]
        assert f["names"] == run["final_names"] and f["letters"] == list("ABCD")
        # read in order, so the badges pop in order, all before the clock (the voice says letters, not names)
        assert f["names_at"] == sorted(f["names_at"]) and f["t0"] <= f["names_at"][0] < f["clock"][0]
        w = D["warm"]
        assert w["letters"] == ["A", "B"] and w["t0"] <= w["names_at"][0] < w["names_at"][1] < w["clock"][0]
        q = D["tf"]
        assert q["prompt_at"] < q["cards_at"] < q["ready"] < q["clock"][0] < q["up"] < q["t1"] == w["t0"]
        # the recap's letter is the one this episode's answer gets next time
        if "letter" in run["next_last"]:  # saved since 0f30b83 (the hint run predates it)
            assert run["next_last"]["letter"] == "ABCD"[f["names"].index(run["next_last"]["answer"])]


def test_screen_matches_the_input():
    run, inp, last = RECAP
    D = M.plan(run, inp, last)
    w = D["warm"]
    assert [o["val"] for o in w["opts"]] == [str(round(v)) for v in inp["h2h"]["vals"]]  # 19.9 -> 20, 25.8 -> 26
    assert [o["team"] for o in w["opts"]] == [t["a"] for t in inp["h2h"]["teams"]]
    q = D["tf"]
    assert (q["team"], q["abbr"], q["shown"], q["real"], q["where"], q["answer"]) == (
        "Bucks", "MIL", "2-7", "1-8", "AT HOME", 1)
    assert M.plan(*HINT)["tf"]["answer"] == 0 and M.plan(*HINT)["tf"]["real"] == "7-1"
    assert [s["v"] + s["l"] for s in D["final"]["stats"]] == [f"{s['v']}{s['l']}" for s in inp["final"]["stats"]]
    r = D["recap"]  # last Drill's answer comes just before the final (card 20261202-tb-drill-captions-build)
    assert D["final"]["date"] == "Tue, Nov 17" and r["letter"] == "C"
    assert r["game"] == "Sixers' win over the Nets · Mon, Nov 16"
    assert D["opener"]["tag"] == M.TAG and D["opener"]["t1"] - D["opener"]["t0"] < 4, "the first question comes quickly"
    assert D["warm"]["up"] < r["t0"] < r["answer_at"] < r["t1"] == D["final"]["t0"], "recap sits right before the final"
    assert M.plan(M.fake_run(SAMPLE, None), SAMPLE, None)["recap"] is None, "none on the very first Drill"
    # the voice says the answer's average rounded: "at twenty six a game"
    up = next(c for c in run["cues"] if c["k"] == "say" and c["text"].startswith("Time's up. It's"))
    assert "twenty six" in up["text"] and w["opts"][w["answer"]]["val"] == "26"


def test_no_bet_words_on_screen():
    for run, inp, last in (RECAP, HINT):
        for s in M.screen_text(M.plan(run, inp, last)):
            assert not M.E.BET.search(s), f"bet word on screen: {s}"
            assert "1-800" not in s and "betting advice" not in s.lower()


def test_hint_shows_at_its_cue():
    run, inp, last = HINT
    h = M.plan(run, inp, last)["final"]["hint"]
    clock = next(c for c in run["cues"] if c["k"] == "clock" and c["part"] == "final")
    assert h == {"t0": clock["hint"]["start"], "text": "he's a guard"}
    nfl = copy.deepcopy(inp)
    nfl["final"]["sport"] = "NFL"
    assert M.plan(M.fake_run(nfl, last), nfl, last)["final"]["hint"] is None, "NFL stat lines show it"


def test_refuses_a_mismatched_input():
    run, inp, last = RECAP
    gone = copy.deepcopy(inp)
    gone["final"]["options"].remove(run["final_names"][0])
    assert raises(M.plan, run, gone, last)  # a voiced final name the input doesn't have
    swap = copy.deepcopy(inp)
    swap["warmup"]["team"] = {"a": "BOS", "c": "#008348", "x": "#ffffff"}
    assert raises(M.plan, run, swap, last)  # a true/false team the voice never said
    letters = copy.deepcopy(run)
    hq = next(c for c in letters["cues"] if c.get("part") == "h2h" and c["k"] == "say")
    hq["text"] = hq["text"].replace("A, or B?", "Cade Cunningham, or Paul George?")
    assert raises(M.plan, letters, inp, last)  # the voice has to say the letters
    assert raises(M.plan, run, inp, None)  # the voice reads the recap, so the last-answer input is needed
    other = copy.deepcopy(inp)
    other["post_date"] = "2026-11-23"
    assert raises(M.plan, run, other, last)


def test_sentence_times_from_the_pauses():
    sr = 24000
    cue = {"k": "say", "text": "One two three. Four five? Six.", "start": 1.0, "end": 0}
    parts = [np.full(int(0.8 * sr), 0.1, np.float32), np.zeros(int(0.35 * sr), np.float32),
             np.full(int(0.5 * sr), 0.1, np.float32), np.zeros(int(0.5 * sr), np.float32),
             np.full(int(0.3 * sr), 0.1, np.float32)]
    audio = np.concatenate([np.full(sr, 0.1, np.float32)] + parts)
    cue["end"] = len(audio) / sr
    assert M.spans(cue, audio, sr) == [(1.0, 1.8), (2.15, 2.65), (3.15, 3.45)]
    # no audio: character share, with the same pauses left between sentences
    est = M.spans(cue)
    assert est[0][0] == 1.0 and abs(est[-1][1] - cue["end"]) < 1e-6 and len(est) == 3


def test_captions_cover_every_line():
    run, inp, last = RECAP
    D = M.plan(run, inp, last)
    said = " ".join(c["text"] for c in run["cues"] if c["k"] == "say").split()
    shown = " ".join(c["text"] for c in D["caps"]).split()
    assert said == shown
    assert all(c["t0"] < c["t1"] for c in D["caps"]) and all(len(c["text"].split()) <= 6 for c in D["caps"])


def test_word_captions():
    """Look A uppercase (card 20261202-tb-drill-captions-build): two-line groups inside a sentence, every word once."""
    run, inp, last = RECAP
    D = M.plan(run, inp, last)
    said = " ".join(c["text"] for c in run["cues"] if c["k"] == "say").split()
    assert [x["w"] for g in D["groups"] for x in g["w"]] == said
    for g in D["groups"]:
        text = " ".join(x["w"] for x in g["w"])
        assert len(text) <= M.CAP_MAX or len(g["w"]) < 4, text
        assert g["t0"] < g["t1"] and all(x["t0"] <= x["t1"] for x in g["w"])
        assert [x["t0"] for x in g["w"]] == sorted(x["t0"] for x in g["w"])
    gs = D["groups"]
    assert all(a["t1"] <= b["t0"] + 1e-6 for a, b in zip(gs, gs[1:])), "one group on screen at a time"
    icons = {" ".join(x["w"] for x in g["w"]): g["icon"] for g in gs}
    assert icons["You've got five seconds."] == "clock" and icons["Ten seconds on the clock."] == "clock"
    assert icons["False."] == "check" and icons["It's B, at twenty six a game."] == "check"
    k = {x["w"]: x["k"] for g in gs for x in g["w"]}
    assert k["Bucks"] == "team" and k["seven"] == "num" and k["False."] == "tf" and k["A,"] == "let" and k["counts."] == ""
    # hidden only while a clock runs (and on the end card)
    hide = D["hide"]
    assert hide[0] == D["tf"]["clock"] and hide[1] == D["warm"]["clock"] and hide[2] == D["final"]["clock"]


def test_recut_of_a_welcome_back_render():
    """12/02's daily render opened with 'Welcome back' + the recap: a re-cut shows the hook card, then the recap."""
    fx = load(os.path.join(HERE, "fixtures", "legacy-opener-recap.json"))
    D = M.plan(fx["run"], fx["input"], fx["last"])
    r, o = D["recap"], D["opener"]
    assert 1 < r["t0"] < 3 and r["t1"] == D["tf"]["t0"] and o["tag"] == "", "hook card for the first ~2 s, then the recap"
    assert r["t0"] < r["answer_at"] < r["t1"] and r["letter"] == fx["last"]["letter"]
    assert D["dur"] >= M.MIN_S


def test_long_enough():
    for run, inp, last in (RECAP, HINT):
        assert M.plan(run, inp, last)["dur"] >= M.MIN_S


def test_music_page_checks():
    html = ("<a href='http://creativecommons.org/publicdomain/zero/1.0/'>CC0</a>"
            "<a href='https://opengameart.org/sites/default/files/Shine%20Blitz.wav'>w</a>"
            "<a href='https://opengameart.org/sites/default/files/shine_blitz.ogg'>o</a>")
    assert music.CC0.search(html)
    assert music.pick(html).endswith("shine_blitz.ogg")
    assert music.pick(html, "Shine Blitz.wav").endswith("Shine Blitz.wav")
    assert raises(music.pick, html, "missing.mp3")
    assert not music.CC0.search("License(s): CC-BY 3.0")
    cfg = load(os.path.join(HERE, "music.json"))
    assert set(cfg["parts"]) <= set(music.PARTS)


def test_bed_ducks_under_the_voice():
    sr = 8000
    D = M.plan(*RECAP)
    n = int(D["dur"] * sr)
    q0, q1 = D["tf"]["t0"], D["tf"]["clock"][0]  # the first question's bed (the opener is ~1 s since 12/02)
    assert q1 - q0 > 4, "the first question runs long enough to test the bed"
    voice = np.zeros(n, np.float32)
    voice[int((q0 + 1) * sr):int((q0 + 3) * sr)] = 0.3  # talking for 2 s
    tone = os.path.join("/tmp", "drill-test-tone.wav")
    import soundfile as sf
    sf.write(tone, (0.5 * np.sin(np.arange(sr * 3) * 2 * np.pi * 220 / sr)).astype(np.float32), sr)
    cfg = {"_path": "/tmp/x.json", "parts": {"question": {"file": tone, "gain_db": 0}}}
    real = M.decode
    M.decode = lambda p, s=48000: np.stack([sf.read(p, dtype="float32")[0]] * 2, 1)
    try:
        b = M.bed(D, cfg, voice, sr)
    finally:
        M.decode = real
    quiet = np.abs(b[int((q1 - 1.2) * sr):int((q1 - 0.2) * sr), 0]).max()
    talk = np.abs(b[int((q0 + 1.5) * sr):int((q0 + 2) * sr), 0]).max()
    assert talk < quiet * 0.45, (talk, quiet)  # ~9 dB down while he talks
    assert np.abs(b[int(q1 * sr) + int(0.4 * sr):int(D["tf"]["up"] * sr), 0]).max() == 0  # no clock track picked: silence


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
    print(f"{len(tests)} video tests passed")
