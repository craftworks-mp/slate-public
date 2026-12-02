"""2-Minute Drill video maker (owner OK 11/22 18:5x).

    python tiktok/video/make.py RUN_DIR INPUT.json LAST.json|- [--audio episode.wav] [--music MUSIC.json]
                                [--out episode.mp4] [--stills 1,15.5,...] [--fake]

RUN_DIR holds the run's cues.json (tiktok/drill/render.py). Frames come from one HTML page drawn at every 1/30 s (the
Board's method, slate-data scripts/social/board.py), then H.264 with the episode audio and an optional music bed per
part (CC0 tracks, owner 11/22). Everything on screen comes from the episode input and cues.json, so it matches the
voice: names show on screen only with letter badges (A/B, then A-D on the final) that pop as the voice says each letter
(owner 11/27: the voice never says a player's name), averages show as whole numbers, and nothing on screen is bet talk or a disclaimer (TikTok shorts rule:
the caption carries the disclaimer). Phrase captions follow each line; sentence times come from the exact-zero pauses
tiktok/voice.py puts between sentences, or from character share when no audio is given (stills).
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import date

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
TIKTOK = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(TIKTOK, "drill"))
sys.path.insert(0, TIKTOK)
import episode as E  # noqa: E402

W, H, FPS = 1080, 1920, 30
MIN_S = 61  # Creator Rewards counts 1 min+ (owner 11/21)
LUFS = -14  # final loudness of the mix
END_LINE = "Check out our next video for the answer!"  # owner 11/22 20:06
TAG = "Last Drill's answer at the end"  # on screen from the first second while a recap is coming (owner 12/02)
SENT = re.compile(r"(?<=[.?!])\s+")
BG, INK, DIM, MUTED, DARK = "#09090A", "#F3F5F9", "#82828C", "#A1A1AA", "#0E0E11"
BLUE, GREEN = "#5B7CFF", "#2FD67B"  # the mark's colors
DY = 0.022  # digit nudge (share of font size) so the count sits on the timer's true center


# ---------- timing ----------
def sentences(text):
    return [s for s in SENT.split(text.strip()) if s]


def zero_runs(seg, sr, min_s=0.3):
    """(start, end) sample spans of exact digital silence at least min_s long: voice.py's sentence pauses."""
    z = np.concatenate([[False], np.abs(seg) < 1e-7, [False]])
    d = np.flatnonzero(np.diff(z.astype(np.int8)))
    runs = list(zip(d[::2], d[1::2]))
    return [(a, b) for a, b in runs if b - a >= min_s * sr]


def spans(cue, audio=None, sr=None):
    """Each sentence's (start, end) in seconds inside a say cue."""
    ss, t0, t1 = sentences(cue["text"]), cue["start"], cue["end"]
    if audio is not None and len(ss) > 1:
        a, b = int(round(t0 * sr)), int(round(t1 * sr))
        runs = zero_runs(audio[a:b], sr)
        if len(runs) == len(ss) - 1:
            edges = [0] + [x for r in runs for x in r] + [b - a]
            return [(round(t0 + edges[2 * i] / sr, 3), round(t0 + edges[2 * i + 1] / sr, 3)) for i in range(len(ss))]
    pauses = [0.5 if s.endswith("?") else 0.35 for s in ss[:-1]]
    speak = max(0.1, (t1 - t0) - sum(pauses))
    n = sum(len(s) for s in ss)
    out, at = [], t0
    for i, s in enumerate(ss):
        d = speak * len(s) / n
        out.append((round(at, 3), round(at + d, 3)))
        at += d + (pauses[i] if i < len(pauses) else 0)
    return out


def at_char(sentence, span, needle):
    """When a word inside a sentence starts, by its character share (good to a few tenths of a second)."""
    i = sentence.find(needle)
    assert i >= 0, f"{needle!r} not in {sentence!r}"
    return round(span[0] + (span[1] - span[0]) * i / max(1, len(sentence)), 3)


def chunks(sentence, span, most=5):
    """Phrase captions: up to `most` words, broken after commas, timed by character share."""
    ws, out, cur = sentence.split(), [], []
    for w in ws:
        cur.append(w)
        if len(cur) >= most or (w.endswith(",") and len(cur) >= 2):
            out.append(cur)
            cur = []
    if cur:
        if out and len(cur) == 1 and len(out[-1]) < most + 1:
            out[-1] += cur
        else:
            out.append(cur)
    total, at, res = len(sentence), 0, []
    for c in out:
        text = " ".join(c)
        a = span[0] + (span[1] - span[0]) * at / total
        at += len(text) + 1
        b = span[0] + (span[1] - span[0]) * min(at, total) / total
        res.append({"t0": round(a, 3), "t1": round(b, 3), "text": text})
    return res


# ---------- what the screen shows ----------
def on(color):
    c = color.lstrip("#")
    r, g, b = (int(c[i:i + 2], 16) / 255 for i in (0, 2, 4))
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return DARK if lum > 0.5 else INK


def whole(v):
    return str(int(round(v)))


def find(cues, part, k, pred=lambda c: True, nth=0):
    hits = [c for c in cues if c.get("part") == part and c["k"] == k and pred(c)]
    assert len(hits) > nth, f"no {k} cue #{nth} in part {part}"
    return hits[nth]


def fake_run(inp, last, wpm=144):
    """A stand-in cues.json from the script alone, no voice: ~144 words a minute (the clone's pace, 11/22) plus
    voice.py's sentence pauses. For look rounds (`--fake --stills`) and tests before a render exists."""
    ep = E.check(E.build(inp, last))
    cues, at = [], 0.0
    for st in ep["steps"]:
        if st["k"] == "say":
            ss = sentences(st["text"])
            d = len(st["text"].split()) * 60 / wpm + sum(0.5 if x.endswith("?") else 0.35 for x in ss[:-1])
        else:
            d = st["s"]
        c = {**st, "start": round(at, 2), "end": round(at + d, 2)}
        if st.get("hint"):
            h0 = at + st["hint"]["at"] + 0.06
            c["hint"] = {**st["hint"], "start": round(h0, 2), "end": round(h0 + 1.5, 2)}
        cues.append(c)
        at += d
    return {"post_date": ep["post_date"], "length_s": round(at, 1), "final_names": ep["final_names"],
            "final_pos": ep["final_pos"], "trial_names": [], "next_last": ep["next_last"], "cues": cues, "fake": True}


def plan(run, inp, last, audio=None, sr=None):
    """Everything the page draws, with its times. Refuses an input that doesn't match the run's voice."""
    cues = run["cues"]
    post = date.fromisoformat(inp["post_date"])
    assert run["post_date"] == inp["post_date"], "cues.json and the input are for different episodes"
    t, w, f = inp["warmup"], inp["h2h"], inp["final"]
    names = run["final_names"]
    assert len(names) == 4 and all(n in f["options"] for n in names), "final names don't match the input"

    op = find(cues, "opener", "say")
    ten = lambda c: " seconds" in c["text"].lower() and "Time's up" not in c["text"] and not c["text"].startswith("Last time")  # noqa: E731
    up = lambda c: c["text"].startswith("Time's up")  # noqa: E731
    tq, tc, tr, tu = (find(cues, "warmup", "say"), find(cues, "warmup", "clock"), find(cues, "warmup", "say", ten),
                      find(cues, "warmup", "say", up))
    hq, hc, hr, hu = (find(cues, "h2h", "say"), find(cues, "h2h", "clock"), find(cues, "h2h", "say", ten),
                      find(cues, "h2h", "say", up))
    fq, fc, fr, fu = (find(cues, "final", "say"), find(cues, "final", "clock"), find(cues, "final", "say", ten),
                      find(cues, "final", "say", up))
    # owner 12/02: last Drill's answer plays at the very end (a "Last time, we asked" line, then the closing line)
    rc = [c for c in cues if c.get("part") == "final" and c["k"] == "say" and c["text"].startswith("Last time")]
    assert bool(last) == bool(rc), "the voice's end recap and the last-answer input disagree"
    # the voice says letters, never names (owner 11/27): each name pops in as its letter is said
    assert sentences(hq["text"])[-1] == "A, or B?", "the head-to-head question has to end on its letters"
    assert sentences(fq["text"])[-1] == "A, B, C, or D?", "the final question has to end on its letters"
    team = E.TEAMS[t["sport"]][t["team"]["a"]]
    assert f"the {team} are" in tq["text"], "the true/false team isn't the one the voice reads"

    caps = []
    say = [c for c in cues if c["k"] == "say"]
    sp = {}
    for c in say:
        sp[id(c)] = spans(c, audio, sr)
        for s, span in zip(sentences(c["text"]), sp[id(c)]):
            caps += chunks(s, span)

    opener = {"mode": "back" if last else "first", "t0": op["start"], "t1": tq["start"], "tag": TAG if last else ""}
    recap = None
    if last:
        g = last.get("game")
        teams = E.TEAMS.get(g["sport"], {}) if g else {}
        line = ""
        if g and g["team"] in teams and g["opp"] in teams:
            res = ("overtime " if g["ot"] else "") + ("win over" if g["won"] else "loss to")
            day = date.fromisoformat(g["day"])
            line = f"{E.possessive(teams[g['team']])} {res} the {teams[g['opp']]} · {day.strftime('%a, %b')} {day.day}"
        r_ss, r_sp = sentences(rc[0]["text"]), sp[id(rc[0])]
        ans = next((i for i, s in enumerate(r_ss) if s.startswith(("The answer", "It was", "Here's who"))), len(r_ss) - 1)
        outro = find(cues, "final", "say", lambda c: c["text"].startswith("Check out"))
        recap = {"t0": rc[0]["start"], "ask_at": rc[0]["start"], "answer_at": r_sp[ans][0], "outro_at": outro["start"],
                 "question": last["text"], "letter": last.get("letter", ""), "answer": last["answer"], "game": line}

    tss, tsp = sentences(tq["text"]), sp[id(tq)]
    tf_i = next(i for i, s in enumerate(tss) if s.startswith("True or false"))
    truth = E.tf_truth(t)
    tf = {"t0": tq["start"], "prompt_at": tsp[tf_i][0], "cards_at": tsp[tf_i][1], "clock": [tc["start"], tc["end"]],
          "ready": tr["start"], "up": tu["start"], "t1": hq["start"], "abbr": t["team"]["a"], "team": team,
          "color": t["team"]["c"], "ink": on(t["team"]["c"]), "shown": f"{t['ws']}-{t['ls']}",
          "real": f"{t['real'][0]}-{t['real'][1]}", "where": E.WHERE[t["side"]].upper(), "answer": 0 if truth else 1}

    hss, hsp = sentences(hq["text"]), sp[id(hq)]
    h2h = {"t0": hq["start"], "prompt_at": hsp[1][0] if len(hsp) > 1 else hsp[0][0],
           "names_at": [at_char(hss[-1], hsp[-1], x) for x in "AB"], "letters": ["A", "B"],
           "clock": [hc["start"], hc["end"]], "ready": hr["start"], "up": hu["start"], "t1": fq["start"],
           "prompt": w["prompt"], "unit": f"{w['unit']} / GAME", "answer": w["answer"],
           "opts": [{"name": n, "team": tm["a"], "color": tm["c"], "ink": on(tm["c"]), "val": whole(v)}
                    for n, tm, v in zip(w["options"], w["teams"], w["vals"])]}

    fss, fsp = sentences(fq["text"]), sp[id(fq)]
    assert len(fss) >= 3, "the final question needs its ask, stat line and letters as separate sentences"
    ask_i, stat_i, name_i = len(fss) - 3, len(fss) - 2, len(fss) - 1
    day = E.game_day(f, post)
    hint = fc.get("hint")
    final = {"t0": fq["start"], "ask_at": fsp[ask_i][0], "stat_at": fsp[stat_i][0],
             "names_at": [at_char(fss[name_i], fsp[name_i], x) for x in "ABCD"],
             "clock": [fc["start"], fc["end"]], "ready": fr["start"], "up": fu["start"], "t1": fu["end"],
             "recap": recap, "stats": [{"v": whole(s["v"]), "l": s["l"]} for s in f["stats"]],
             "date": f"{day.strftime('%a, %b')} {day.day}", "names": names, "letters": list("ABCD"),
             "hint": ({"t0": hint.get("start", fc["start"] + hint["at"]), "text": hint["text"].replace("Hint: ", "")
                       .rstrip(".")} if hint else None)}
    dur = round(cues[-1]["end"], 2)
    return {"dur": dur, "fps": FPS, "caps": caps, "opener": opener, "tf": tf, "warm": h2h, "final": final,
            # captions step aside while a timer is up (its "ten seconds" line to Time's up) and on the end card,
            # which says the closing line on screen
            "clocks": [[tr["start"], tc["end"]], [hr["start"], hc["end"]], [fr["start"], fc["end"]], [fu["start"], dur + 1]]}


def screen_text(D):
    """Every string the page can draw, for the tests (bet words, names, numbers)."""
    out = ["2-Minute Drill", "Three questions", "Beat the clock", "Warm-up", "Head to head", "Your call", "Seconds left",
           "True or false", "True", "False", "Whose line is it?", "Last time", "The answer", "Time's up",
           "Comment A, B, C or D", END_LINE, "@TrendBettorsHQ", "Hint", TAG]
    o, t, w, f = D["opener"], D["tf"], D["warm"], D["final"]
    out += [c["text"] for c in D["caps"]]
    r = f.get("recap") or {}
    out += [r.get("question", ""), r.get("answer", ""), r.get("game", ""), w["prompt"], w["unit"]]
    out += [t["abbr"], t["team"], t["shown"], t["real"], t["where"]]
    out += [x["name"] for x in w["opts"]] + [x["val"] for x in w["opts"]] + [x["team"] for x in w["opts"]]
    out += f["names"] + [s["v"] + " " + s["l"] for s in f["stats"]] + [f["date"]] + ([f["hint"]["text"]] if f["hint"] else [])
    return [s for s in out if s]


# ---------- the page ----------
def css():
    fonts = os.path.join(HERE, "fonts")
    u = lambda n: "file://" + os.path.join(fonts, n)  # noqa: E731
    return f"""@font-face{{font-family:Barlow;src:url('{u("BarlowCondensed-Black.ttf")}');font-weight:900}}
@font-face{{font-family:Barlow;src:url('{u("BarlowCondensed-BlackItalic.ttf")}');font-weight:900;font-style:italic}}
@font-face{{font-family:Barlow;src:url('{u("BarlowCondensed-SemiBold.ttf")}');font-weight:600}}
@font-face{{font-family:Shoulders;src:url('{u("BigShouldersDisplay[wght].ttf")}');font-weight:100 900}}
*{{box-sizing:border-box;margin:0;padding:0}}
body{{width:{W}px;height:{H}px;background:{BG};color:{INK};overflow:hidden;font-family:Barlow;position:relative}}
.a{{position:absolute}} .L{{left:64px;right:150px}}
.hd{{top:72px;height:64px;display:flex;align-items:center;gap:20px}}
.hd img{{height:60px}} .hd .t{{font-family:Shoulders;font-weight:900;font-size:58px;letter-spacing:1px;text-transform:uppercase}}
.pill{{margin-left:auto;height:46px;display:flex;align-items:center;padding:0 20px;font-weight:900;font-style:italic;font-size:28px;
  color:{DARK};background:{INK};clip-path:polygon(0 0,100% 0,calc(100% - 14px) 100%,0 100%);text-transform:uppercase;white-space:nowrap}}
.chip{{display:inline-flex;align-items:center;height:56px;padding:0 26px;font-weight:900;font-style:italic;font-size:34px;
  text-transform:uppercase;clip-path:polygon(0 0,100% 0,calc(100% - 18px) 100%,0 100%);white-space:nowrap}}
.big{{font-family:Shoulders;font-weight:900;text-transform:uppercase;line-height:.9}}
.q{{font-weight:900;font-style:italic;font-size:74px;line-height:1.02}}
.mut{{color:{MUTED};font-weight:600}}
.card{{position:absolute;top:0;width:420px;height:400px;border-radius:6px;overflow:hidden;background:#17171B}}
.card .band{{height:76px;display:flex;align-items:center;padding:0 26px;font-family:Shoulders;font-weight:900;font-size:50px;letter-spacing:3px}}
.card .nm{{padding:22px 26px 0;font-family:Shoulders;font-weight:900;font-size:76px;line-height:.92;text-transform:uppercase}}
.card .v{{position:absolute;left:26px;bottom:22px;font-family:Shoulders;font-weight:900;font-size:120px;line-height:.8}}
.card .u{{position:absolute;right:22px;bottom:26px;font-weight:600;font-size:28px;color:{MUTED}}}
.card .lt{{display:inline-flex;align-items:center;justify-content:center;width:56px;height:56px;margin-right:20px;font-size:48px;letter-spacing:0;clip-path:polygon(0 0,100% 0,calc(100% - 10px) 100%,0 100%)}}
.tcard{{height:300px;border-radius:6px;overflow:hidden;background:#17171B}}
.tcard .band{{height:76px;display:flex;align-items:center;padding:0 26px;font-family:Shoulders;font-weight:900;font-size:50px;letter-spacing:3px}}
.tcard .nm{{font-family:Shoulders;font-weight:900;line-height:.9;text-transform:uppercase}}
.tfc{{position:absolute;top:0;width:420px;height:200px;border-radius:6px;background:#17171B;display:flex;align-items:center;justify-content:center;font-family:Shoulders;font-weight:900;font-size:120px;text-transform:uppercase}}
.or{{position:absolute;left:398px;width:70px;height:70px;top:165px;z-index:2;border-radius:50%;background:{BG};display:flex;align-items:center;justify-content:center;font-weight:900;font-style:italic;font-size:34px;color:{MUTED}}}
.tile{{flex:1;height:200px;background:#17171B;border-radius:6px;display:flex;flex-direction:column;justify-content:center;align-items:center}}
.tile .v{{font-family:Shoulders;font-weight:900;font-size:128px;line-height:.85}} .tile .l{{font-weight:900;font-size:32px;letter-spacing:3px;color:{MUTED}}}
.nm4{{position:absolute;width:425px;height:132px;display:flex;align-items:center;gap:20px;background:#17171B;border-radius:6px;padding:0 20px}}
.nm4 .b{{flex:none;width:86px;height:86px;display:flex;align-items:center;justify-content:center;font-family:Shoulders;font-weight:900;
  font-size:76px;color:{DARK};background:{INK};clip-path:polygon(0 0,100% 0,calc(100% - 12px) 100%,0 100%)}}
.nm4 .n{{font-family:Shoulders;font-weight:900;font-size:50px;line-height:.92;text-transform:uppercase}}
.cap{{top:1432px;min-height:130px;font-weight:900;font-style:italic;font-size:56px;line-height:1.08}}
.cta{{font-family:Shoulders;font-weight:900;font-size:92px;line-height:.92;text-transform:uppercase}}
"""


JS = r"""
const D = __DATA__;
const E = x => 1 - Math.pow(1 - Math.min(Math.max(x, 0), 1), 3);
const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;');
const fit = (name, room, most) => Math.min(most, Math.floor(room / (0.47 * Math.max(...name.split(' ').map(x => x.length)))));
const pop = (t, t0, d = 0.35) => { const k = E((t - t0) / d); return `opacity:${k};transform:translateY(${(1 - k) * 36}px)`; };
function bar(t, c, top) {
  const L = Math.round(c[1] - c[0]), left = Math.max(0, Math.min(L, c[1] - t)), on = t >= c[0], n = on ? Math.ceil(left - 1e-6) : L;
  const frac = on ? left / L : 1, hot = on && left <= 3, col = hot ? '#FF5C5C' : '__BLUE__';
  const pulse = hot ? 1 + 0.06 * Math.max(0, 1 - ((c[1] - t) % 1) * 3) : 1;
  return `<div class='a L' style='top:${top}px;height:170px;display:flex;align-items:center;gap:28px'>`
    + `<div style='flex:none;width:150px;height:170px;display:flex;align-items:center;justify-content:center'><span class='big' style='line-height:1;font-size:${170 * pulse}px;transform:translateY(${__DY__ * 170 * pulse}px);color:${hot ? '#FF5C5C' : '__INK__'}'>${n}</span></div>`
    + `<div style='flex:1'><div class='mut' style='font-size:30px;letter-spacing:3px;font-weight:900;margin-bottom:14px'>SECONDS LEFT</div>`
    + `<div style='height:44px;border-radius:22px;background:rgba(255,255,255,.1);overflow:hidden'><div style='height:100%;width:${frac * 100}%;background:${col};border-radius:22px'></div></div></div></div>`;
}
function header(t) {
  return `<div class='a L hd'><img src='__MARK__'><div class='t'>2-Minute Drill</div></div>`;
}
function recapScreen(r, t) {
  let h = `<div class='a L' style='top:250px'><span class='chip' style='background:__BLUE__;color:__INK__'>Last time</span></div>`
     + `<div class='a L q' style='top:350px;font-size:66px;${pop(t, r.ask_at)}'>${esc(r.question)}</div>`;
  if (t >= r.answer_at) {
    h += `<div class='a L' style='top:760px;display:flex;gap:34px;align-items:center;${pop(t, r.answer_at)}'>`
       + `<div class='big' style='flex:none;width:230px;height:230px;display:flex;align-items:center;justify-content:center;font-size:210px;background:__GREEN__;color:__DARK__;clip-path:polygon(0 0,100% 0,calc(100% - 22px) 100%,0 100%)'>${esc(r.letter)}</div>`
       + `<div><div class='mut' style='font-size:34px;letter-spacing:3px;font-weight:900'>THE ANSWER</div><div class='big' style='font-size:104px'>${esc(r.answer)}</div></div></div>`
       + (r.game ? `<div class='a L mut' style='top:1040px;font-size:44px;${pop(t, r.answer_at + .3)}'>${esc(r.game)}</div>` : '');
  }
  return h;
}
function opener(t) {
  const o = D.opener;
  return `<div class='a L big' style='top:420px;font-size:200px;${pop(t, o.t0, .3)}'>2-Minute<br>Drill</div>`
    + (o.mode === 'first' ? `<div class='a L' style='top:820px;font-weight:900;font-style:italic;font-size:64px;${pop(t, o.t0 + .2, .3)}'>Three questions.<br><span style='color:__GREEN__'>Beat the clock.</span></div>` : '');
}
function tf(t) {
  const q = D.tf; let h = `<div class='a L' style='top:236px'><span class='chip' style='background:__BLUE__;color:__INK__'>Warm-up</span></div>`;
  if (t < q.prompt_at) return h;
  const rev = t >= q.up, fs = Math.min(110, Math.floor(440 / (0.47 * q.team.length)));
  const rec = !rev ? `<div class='big' style='font-size:170px'>${esc(q.shown)}</div>`
    : q.answer === 1 ? `<div class='big' style='font-size:64px;color:__MUTED__;text-decoration:line-through'>${esc(q.shown)}</div><div class='big' style='font-size:170px;color:__GREEN__;${pop(t, q.up + .2)}'>${esc(q.real)}</div>`
    : `<div class='big' style='font-size:170px;color:__GREEN__'>${esc(q.real)}</div>`;
  h += `<div class='a L big' style='top:322px;font-size:96px;${pop(t, q.prompt_at)}'>True or false</div>`
     + `<div class='a L tcard' style='top:436px;${pop(t, q.prompt_at + .25)}'><div class='band' style='background:${q.color};color:${q.ink}'>${esc(q.abbr)}</div>`
     + `<div class='a nm' style='left:26px;top:112px;font-size:${fs}px'>${esc(q.team)}</div>`
     + `<div class='a mut' style='left:26px;bottom:26px;font-size:32px;letter-spacing:3px;font-weight:900'>${esc(q.where)}</div>`
     + `<div class='a' style='right:30px;bottom:18px;text-align:right'>${rec}</div></div>`;
  if (t >= q.cards_at) {
    h += `<div class='a L' style='top:770px;height:200px'>`;
    ['True', 'False'].forEach((x, i) => {
      const win = i === q.answer, dim = rev && !win ? 'opacity:.35;' : '';
      h += `<div class='tfc' style='left:${i ? 446 : 0}px;${dim}${rev && win ? 'box-shadow:0 0 0 6px __GREEN__;' : ''}${pop(t, q.cards_at + i * .12, .3)}'>${x}</div>`;
    });
    h += `</div>`;
  }
  if (t >= q.ready && !rev) h += `<div style='${pop(t, q.ready, .3)}'>` + bar(t, q.clock, 1185) + `</div>`;
  if (rev) h += `<div class='a L big' style='top:1185px;text-align:center;font-size:150px;color:__GREEN__;${pop(t, q.up, .3)}'>Time's up</div>`;
  return h;
}
function warm(t) {
  const w = D.warm; let h = `<div class='a L' style='top:236px'><span class='chip' style='background:__BLUE__;color:__INK__'>Head to head</span></div>`;
  if (t >= w.prompt_at) h += `<div class='a L q' style='top:330px;${pop(t, w.prompt_at)}'>${esc(w.prompt)}</div>`;
  const rev = t >= w.up;
  h += `<div class='a L' style='top:610px;height:400px'>`;
  w.opts.forEach((o, i) => {
    if (t < w.names_at[i]) return;
    const win = i === w.answer, dim = rev && !win ? 'opacity:.35;' : '';
    h += `<div class='card' style='left:${i ? 446 : 0}px;${dim}${rev && win ? `box-shadow:0 0 0 6px ${o.color};` : ''}'><div style='${pop(t, w.names_at[i], .3)}'>`
       + `<div class='band' style='background:${o.color};color:${o.ink}'><span class='lt' style='background:${o.ink};color:${o.color}'>${w.letters[i]}</span>${esc(o.team)}</div><div class='nm' style='font-size:${fit(o.name, 368, 76)}px'>${esc(o.name).replace(' ', '<br>')}</div></div>`
       + (rev ? `<div class='v' style='color:${win ? '__INK__' : '__MUTED__'};${pop(t, w.up + (win ? .15 : .45))}'>${esc(o.val)}</div><div class='u' style='${pop(t, w.up + .3)}'>${esc(w.unit)}</div>` : '')
       + `</div>`;
  });
  if (t >= w.names_at[1]) h += `<div class='or'>OR</div>`;
  h += `</div>`;
  if (t >= w.ready && !rev) h += `<div style='${pop(t, w.ready, .3)}'>` + bar(t, w.clock, 1185) + `</div>`;
  if (rev) h += `<div class='a L big' style='top:1185px;text-align:center;font-size:150px;color:__GREEN__;${pop(t, w.up, .3)}'>Time's up</div>`;
  return h;
}
function fin(t) {
  const f = D.final;
  if (f.recap && t >= f.recap.t0 && t < f.recap.outro_at) return recapScreen(f.recap, t);
  let h = `<div class='a L' style='top:236px'><span class='chip' style='background:__GREEN__;color:__DARK__'>Your call</span></div>`;
  if (t >= f.ask_at) h += `<div class='a L big' style='top:322px;font-size:96px;${pop(t, f.ask_at)}'>Whose line is it?</div>`;
  if (t >= f.stat_at) {
    h += `<div class='a L' style='top:436px;display:flex;gap:16px'>`;
    f.stats.forEach((s, i) => { h += `<div class='tile' style='${pop(t, f.stat_at + i * .12)}'><div class='v'>${esc(s.v)}</div><div class='l'>${esc(s.l)}</div></div>`; });
    h += `</div><div class='a L mut' style='top:656px;font-size:38px;letter-spacing:2px;${pop(t, f.stat_at + .4)}'>${esc(f.date.toUpperCase())}</div>`;
  }
  f.names.forEach((n, i) => {
    if (t < f.names_at[i]) return;
    const x = 64 + (i % 2) * 441, y = 730 + Math.floor(i / 2) * 148;
    h += `<div class='nm4' style='left:${x}px;top:${y}px;${pop(t, f.names_at[i], .3)}'><div class='b'>${f.letters[i]}</div><div class='n' style='font-size:${fit(n, 279, 50)}px'>${esc(n).replace(' ', '<br>')}</div></div>`;
  });
  if (t < f.up) {
    if (t >= f.ready) h += `<div style='${pop(t, f.ready, .3)}'>` + bar(t, f.clock, 1185) + `</div>`;
    if (f.hint && t >= f.hint.t0) h += `<div class='a L' style='top:1080px;display:flex;align-items:baseline;gap:18px;${pop(t, f.hint.t0, .3)}'><span class='mut' style='font-size:34px;letter-spacing:3px;font-weight:900'>HINT</span><span class='big' style='font-size:84px;color:__GREEN__'>${esc(f.hint.text)}</span></div>`;
  } else {
    const e = f.recap ? f.recap.outro_at - .2 : f.up;  // the closing line shows when it is spoken
    h += `<div class='a L cta' style='top:1060px;${pop(t, f.up, .35)}'>Comment<br><span style='color:__GREEN__'>A, B, C or D</span></div>`
       + `<div class='a L' style='top:1290px;font-weight:900;font-style:italic;font-size:50px;${pop(t, e + .5)}'>__END__</div>`
       + `<div class='a L mut' style='top:1366px;font-size:36px;${pop(t, e + .7)}'>@TrendBettorsHQ</div>`;
  }
  return h;
}
function caption(t) {
  for (const c of D.clocks) if (t >= c[0] && t < c[1]) return '';
  let c = null; for (const x of D.caps) if (t >= x.t0 - 0.05 && t < x.t1 + 0.25) c = x; if (!c) return '';
  return `<div class='a L cap'>${esc(c.text)}</div>`;
}
function draw(t) {
  let h = header(t);
  if (t < D.tf.t0) h += opener(t); else if (t < D.warm.t0) h += tf(t); else if (t < D.final.t0) h += warm(t); else h += fin(t);
  // content sits 90 px lower than the Board's grid: TikTok's Following / For You tabs cover the top ~150 px
  if (D.opener.tag && t < D.tf.t0 + 5) h += `<div class='a L' style='top:1060px;font-weight:900;font-style:italic;font-size:44px;color:__BLUE__;${pop(t, 0.15, .3)}'>${esc(D.opener.tag)} &#9656;</div>`;
  document.body.innerHTML = `<div class='a' style='left:0;right:0;top:90px'>${h}</div>` + caption(t);
}
"""


def page(D, folder):
    mark = "file://" + os.path.join(HERE, "mark.svg")
    js = (JS.replace("__DATA__", json.dumps(D)).replace("__MARK__", mark).replace("__BLUE__", BLUE)
          .replace("__GREEN__", GREEN).replace("__INK__", INK).replace("__DARK__", DARK).replace("__MUTED__", MUTED)
          .replace("__END__", END_LINE).replace("__DY__", str(DY)))
    p = os.path.join(folder, "drill.html")
    open(p, "w").write(f"<!doctype html><html><head><meta charset='utf-8'><style>{css()}</style></head>"
                       f"<body></body><script>{js}</script></html>")
    return p


def frames(D, folder, times, sink, fmt="jpeg"):
    """Draw each time and hand the JPEG (video) or PNG (stills) bytes to sink(i, bytes)."""
    from playwright.sync_api import sync_playwright
    p = page(D, folder)
    with sync_playwright() as pw:
        br = pw.chromium.launch(args=["--allow-file-access-from-files"])
        pg = br.new_page(viewport={"width": W, "height": H})
        pg.goto("file://" + p)
        pg.evaluate("draw(0)")
        pg.evaluate("document.fonts.ready")
        pg.wait_for_timeout(500)
        for i, t in enumerate(times):
            pg.evaluate(f"draw({t:.4f})")
            sink(i, pg.screenshot(type="jpeg", quality=90) if fmt == "jpeg" else pg.screenshot(type="png"))
        br.close()


# ---------- sound ----------
def ffmpeg():
    return shutil.which("ffmpeg") or "ffmpeg"


def decode(path, sr=48000):
    raw = subprocess.run([ffmpeg(), "-loglevel", "error", "-i", path, "-ac", "2", "-ar", str(sr), "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32).reshape(-1, 2).copy()


def sections(D):
    """(part, start, end, loop) for the music bed: opener, question, clock, reveal (one-shot stings), per round."""
    q, w, f = D["tf"], D["warm"], D["final"]
    return [("opener", 0, q["t0"], True), ("question", q["t0"], q["clock"][0], True),
            ("clock", q["clock"][0], q["clock"][1], True), ("reveal", q["up"], w["t0"], False),
            ("question", w["t0"], w["clock"][0], True),
            ("clock", w["clock"][0], w["clock"][1], True), ("reveal", w["up"], f["t0"], False),
            ("question", f["t0"], f["clock"][0], True), ("clock", f["clock"][0], f["clock"][1], True),
            ("reveal", f["up"], D["dur"], False)]


def bed(D, music, voice, sr=48000):
    """Music under the voice: each part's track from its own start, 0.3 s fades, ducked 9 dB while he talks."""
    base = os.path.dirname(os.path.abspath(music["_path"]))
    n = len(voice)
    out = np.zeros((n, 2), np.float32)
    cache = {}
    for part, t0, t1, loop in sections(D):
        tr = music["parts"].get(part)
        if not tr:
            continue
        if part not in cache:
            cache[part] = decode(os.path.join(base, tr["file"]), sr) * (10 ** (tr.get("gain_db", -18) / 20))
        x = cache[part]
        a, b = int(t0 * sr), min(n, int(t1 * sr))
        need = b - a
        if need <= 0 or len(x) == 0:
            continue
        seg = np.tile(x, (need // len(x) + 1, 1))[:need] if loop else x[:need]
        fade = min(int(0.3 * sr), len(seg) // 2)
        env = np.ones(len(seg), np.float32)
        if fade:
            env[:fade] = np.linspace(0, 1, fade)
            env[-fade:] = np.minimum(env[-fade:], np.linspace(1, 0, fade))
        out[a:a + len(seg)] += seg * env[:, None]
    # duck under speech: a 40 ms level of the voice, eased so it never pumps
    lvl = np.sqrt(np.convolve(voice ** 2, np.ones(int(0.04 * sr)) / (0.04 * sr), "same"))
    talk = (lvl > 10 ** (-40 / 20)).astype(np.float32)
    k = int(0.25 * sr)
    talk = np.convolve(talk, np.ones(k) / k, "same")
    out *= (1 - (1 - 10 ** (-9 / 20)) * np.clip(talk, 0, 1))[:, None]
    return out


def mix(D, audio_path, music_path, out_wav, sr=48000):
    v = decode(audio_path, sr)[:, 0]
    total = np.stack([v, v], 1)
    if music_path:
        m = json.load(open(music_path))
        m["_path"] = music_path
        total = total + bed(D, m, v, sr)
    tmp = out_wav + ".raw.wav"
    import soundfile as sf
    sf.write(tmp, np.clip(total, -1, 1), sr, subtype="PCM_24")
    subprocess.run([ffmpeg(), "-y", "-loglevel", "error", "-i", tmp, "-af", f"loudnorm=I={LUFS}:TP=-1.5:LRA=11",
                    "-ar", str(sr), out_wav], check=True)
    os.remove(tmp)


# ---------- video ----------
def video(D, audio, music, out_mp4):
    work = tempfile.mkdtemp(prefix="drill-video-")
    n = int(round(D["dur"] * FPS))
    cmd = [ffmpeg(), "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(FPS), "-c:v", "mjpeg", "-i", "-"]
    wav = None
    if audio:
        wav = os.path.join(work, "mix.wav")
        mix(D, audio, music, wav)
        cmd += ["-i", wav, "-c:a", "aac", "-b:a", "192k", "-shortest"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-r", str(FPS),
            "-movflags", "+faststart", out_mp4]
    enc = subprocess.Popen(cmd, stdin=subprocess.PIPE)

    def jpg(i, b):
        enc.stdin.write(b)
        if i % 300 == 0:
            print(f"frame {i}/{n}", flush=True)
    frames(D, work, [i / FPS for i in range(n)], jpg)
    enc.stdin.close()
    assert enc.wait() == 0, "ffmpeg failed"
    shutil.rmtree(work, ignore_errors=True)
    return out_mp4


def stills(D, times, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    paths = []

    def png(i, b):
        p = os.path.join(out_dir, f"still-{i:02d}-{times[i]:05.1f}s.png")
        open(p, "wb").write(b)
        paths.append(p)
    frames(D, out_dir, times, png, fmt="png")
    from PIL import Image, ImageDraw
    cols, sw, sh = 4, 270, 480
    rows = (len(paths) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * sw, rows * (sh + 34)), "#222")
    d = ImageDraw.Draw(sheet)
    for i, p in enumerate(paths):
        im = Image.open(p).convert("RGB").resize((sw, sh))
        x, y = (i % cols) * sw, (i // cols) * (sh + 34)
        sheet.paste(im, (x, y + 34))
        d.text((x + 8, y + 8), f"{times[i]:.1f} s", fill="#fff")
    sp = os.path.join(out_dir, "sheet.png")
    sheet.save(sp)
    return sp, paths


def main(argv):
    a = list(argv)
    opt = {}
    for k in ("--audio", "--music", "--out", "--stills"):
        if k in a:
            i = a.index(k)
            opt[k] = a[i + 1]
            del a[i:i + 2]
    fake = "--fake" in a
    if fake:
        a.remove("--fake")
    run_dir, inp_path, last_path = a[:3]
    inp = json.load(open(inp_path))
    last = None if last_path in ("", "-") else json.load(open(last_path))
    if fake:  # no render yet: times from the script alone (look rounds only, never a post)
        os.makedirs(run_dir, exist_ok=True)
        json.dump(fake_run(inp, last), open(os.path.join(run_dir, "cues.json"), "w"), indent=1)
    run = json.load(open(os.path.join(run_dir, "cues.json")))
    audio = sr = None
    if opt.get("--audio"):
        import soundfile as sf
        audio, sr = sf.read(opt["--audio"], dtype="float32")
        if audio.ndim > 1:
            audio = audio[:, 0]
    D = plan(run, inp, last, audio, sr)
    json.dump(D, open(os.path.join(run_dir, "video-plan.json"), "w"), indent=1)
    if opt.get("--stills"):
        ts = [float(x) for x in opt["--stills"].split(",")]
        sheet, _ = stills(D, ts, os.path.join(run_dir, "stills"))
        print("stills:", sheet)
        return
    out = opt.get("--out") or os.path.join(run_dir, "episode.mp4")
    video(D, opt.get("--audio"), opt.get("--music"), out)
    print(f"video {D['dur']}s ({'ok' if D['dur'] >= MIN_S else 'SHORT'} vs the {MIN_S}s floor): {out}")


if __name__ == "__main__":
    main(sys.argv[1:])
