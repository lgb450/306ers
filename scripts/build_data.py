"""Step 2: turn the analysis into the single JSON blob the page reads.

Reads  build/analysis.json, data/goalies.txt, data/arenas.json, data/recaps.json
Writes build/site-data.json
"""
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA, BUILD = ROOT / "data", ROOT / "build"

a = json.loads((BUILD / "analysis.json").read_text())
roster, sched, goals, pens = a["roster"], a["sched"], a["goals"], a["pens"]
ARENAS = json.loads((DATA / "arenas.json").read_text())
RECAPS = json.loads((DATA / "recaps.json").read_text(encoding="utf-8"))

done_games = [s for s in sched if s["gid"] and s["res"]]
done_ns = [s["n"] for s in done_games]

# goalies (only those who have played)
goalies = []
for line in (DATA / "goalies.txt").read_text().splitlines():
    if not line.strip():
        continue
    n, name, gp, w, l, t, ga, gaa, so = line.split("|")
    if int(gp) > 0:
        goalies.append(dict(name=name, num=int(n), gp=int(gp), w=int(w), l=int(l), t=int(t), ga=int(ga), gaa=float(gaa), so=int(so)))

# ---- players
A1, A2, UG = Counter(), Counter(), Counter()
for g in goals:
    if g["side"] != "T":
        continue
    if not g["a"]:
        UG[g["scorer"]] += 1
    for i, nm in enumerate(g["a"]):
        (A1 if i == 0 else A2)[nm] += 1

players = []
for nm, r in roster.items():
    if r["gp"] == 0 and r["pts"] == 0:
        continue
    v, gs = a["ppg"][nm], a["gsc"][nm]
    streak = 0
    for x in reversed(v):
        if x > 0:
            streak += 1
        else:
            break
    since = 0
    for x in reversed(gs):
        if x == 0:
            since += 1
        else:
            break
    players.append(dict(name=nm, num=r["num"], gp=r["gp"], g=r["g"], a=r["a"], pts=r["pts"], pp=r["pp"], sh=r["sh"], pim=r["pim"],
                        a1=A1[nm], a2=A2[nm], ug=UG[nm], by=v, gby=gs, streak=streak, since=(since if r["g"] else None), last5=sum(v[-5:]), last6=sum(v[-6:])))

# ---- assist matrix: passer>scorer -> [primary, secondary]
inv = Counter()
for g in goals:
    if g["side"] != "T":
        continue
    inv[g["scorer"]] += 2
    for x in g["a"]:
        inv[x] += 1
order = [n for n, _ in sorted(inv.items(), key=lambda kv: (-roster[kv[0]]["pts"], kv[0]))]
cells = {}
for g in goals:
    if g["side"] != "T":
        continue
    for i, p in enumerate(g["a"]):
        c = cells.setdefault(p + ">" + g["scorer"], [0, 0])
        c[0 if i == 0 else 1] += 1

trios = Counter()
trio_scorers = {}
duo_together = Counter()
duo_dir = Counter()          # (assister, scorer) -> goals
for g in goals:
    if g["side"] != "T":
        continue
    members = [g["scorer"]] + list(g["a"])
    for i in range(len(members)):
        for j in range(i + 1, len(members)):
            duo_together[tuple(sorted([members[i], members[j]]))] += 1
    for x in g["a"]:
        duo_dir[(x, g["scorer"])] += 1
    if len(g["a"]) == 2:
        key = tuple(sorted(members))
        trios[key] += 1
        trio_scorers.setdefault(key, Counter())[g["scorer"]] += 1

duos = []
for (x, y), n in duo_together.items():
    duos.append(dict(p=[x, y], n=n, ab=duo_dir[(x, y)], ba=duo_dir[(y, x)]))
duos.sort(key=lambda d: (-d["n"], -(d["ab"] + d["ba"]), d["p"]))
trio_list = [dict(p=list(k), n=v, sc=dict(trio_scorers[k])) for k, v in
             sorted(trios.items(), key=lambda kv: (-kv[1], kv[0]))]

# ---- hat tricks, period splits, special teams
hat = {"T": [], "O": []}
for s in done_games:
    c = Counter((g["side"], g["scorer"]) for g in goals if g["gid"] == s["gid"])
    for (side, nm), k in c.items():
        if k >= 3:
            hat[side].append(dict(n=s["n"], name=nm, goals=k, opp=s["opp"]))
per = {"T": Counter(), "O": Counter()}
for g in goals:
    per[g["side"]][g["per"]] += 1
spec = dict(
    ppF=sum(1 for g in goals if g["side"] == "T" and g["tag"] == "PPG"), ppA=sum(1 for g in goals if g["side"] == "O" and g["tag"] == "PPG"),
    shF=sum(1 for g in goals if g["side"] == "T" and g["tag"] == "SHG"), shA=sum(1 for g in goals if g["side"] == "O" and g["tag"] == "SHG"),
    penF=sum(1 for p in pens if p["side"] == "T"), penA=sum(1 for p in pens if p["side"] == "O"))


def _elapsed(per, clock):
    """Seconds into the game for a period label ('1st') and a countdown clock ('13:30')."""
    m, sec = clock.split(":")
    return {"1st": 0, "2nd": 1, "3rd": 2}[per] * 1200 + 1200 - (int(m) * 60 + int(sec))


def power_play(short_side):
    """Power plays for the team that is NOT short_side, from the penalties short_side took.

    Every penalty in the data is a 2:00 minor. A penalty taken at the same moment as one by the other team is
    offsetting and creates no power play. A power-play goal (tagged PPG) ends the earliest open penalty it falls in.
    Time shorthanded is the union of the windows, so overlapping penalties are not double counted.
    """
    scorer = "O" if short_side == "T" else "T"
    chances = goals_against = secs = 0
    for s in done_games:
        mine = [_elapsed(p["per"], p["time"]) for p in pens if p["gid"] == s["gid"] and p["side"] == short_side]
        theirs = {_elapsed(p["per"], p["time"]) for p in pens if p["gid"] == s["gid"] and p["side"] != short_side}
        starts = sorted(t for t in mine if t not in theirs)
        ppgs = sorted(_elapsed(g["per"], g["time"]) for g in goals
                      if g["gid"] == s["gid"] and g["side"] == scorer and g["tag"] == "PPG")
        used, windows = set(), []
        for t in starts:
            end = min(t + 120, 3600)
            hit = next((i for i, gt in enumerate(ppgs) if i not in used and t <= gt <= end), None)
            if hit is not None:
                used.add(hit)
                end = ppgs[hit]
            windows.append((t, end))
        chances += len(starts)
        goals_against += len(used)
        cur = 0
        for lo, hi in sorted(windows):
            lo = max(lo, cur)
            if hi > lo:
                secs += hi - lo
                cur = hi
    return chances, goals_against, secs


_pk_n, _pk_ga, _pk_s = power_play("T")      # our penalty kill
_pp_n, _pp_g, _pp_s = power_play("O")       # our power play
spec.update(pkN=_pk_n, pkGA=_pk_ga, pkSec=_pk_s, ppN=_pp_n, ppG=_pp_g, ppSec=_pp_s)

# ---- clutch goals, comebacks and penalty types (games with a summary only)
import re
clutch = {p["name"]: dict(gwg=0, goa=0, tie=0) for p in players}
story = dict(trail1=dict(w=0, l=0), trail2=dict(w=0, l=0), trailAny=dict(w=0, l=0),
             first=dict(w=0, l=0), oppFirst=dict(w=0, l=0), comeback=None, blown=None)
for s_ in done_games:
    won = s_["res"] == "W"
    t = o = 0
    after1 = after2 = None
    max_def = max_lead = 0
    first_side = None
    for g in [x for x in goals if x["gid"] == s_["gid"]]:
        bt, bo = t, o
        if g["side"] == "T":
            t += 1
        else:
            o += 1
        if first_side is None:
            first_side = g["side"]
        max_def, max_lead = max(max_def, o - t), max(max_lead, t - o)
        if g["side"] == "T" and g["scorer"] in clutch:
            c = clutch[g["scorer"]]
            if t == o:
                c["tie"] += 1
            elif bt <= bo and t > o:
                c["goa"] += 1
            if won and t == s_["ga"] + 1:
                c["gwg"] += 1
    def score_after(period_order):
        tt = oo = 0
        for g in [x for x in goals if x["gid"] == s_["gid"]]:
            if {"1st": 1, "2nd": 2, "3rd": 3}[g["per"]] <= period_order:
                tt += g["side"] == "T"
                oo += g["side"] == "O"
        return tt, oo
    key = "w" if won else "l"
    a1, a2 = score_after(1), score_after(2)
    if a1[0] < a1[1]:
        story["trail1"][key] += 1
    if a2[0] < a2[1]:
        story["trail2"][key] += 1
    if max_def > 0:
        story["trailAny"][key] += 1
    if first_side == "T":
        story["first"][key] += 1
    elif first_side == "O":
        story["oppFirst"][key] += 1
    if won and max_def > 0 and (story["comeback"] is None or max_def > story["comeback"]["by"]):
        story["comeback"] = dict(by=max_def, n=s_["n"], opp=s_["opp"], gf=s_["gf"], ga=s_["ga"])
    if (not won) and max_lead > 0 and (story["blown"] is None or max_lead > story["blown"]["by"]):
        story["blown"] = dict(by=max_lead, n=s_["n"], opp=s_["opp"], gf=s_["gf"], ga=s_["ga"])
for p_ in players:
    p_.update(clutch[p_["name"]])

pen_types = {}
for p_ in pens:
    name = re.sub(r"\s*\(.*?\)", "", p_["inf"]).strip()
    d_ = pen_types.setdefault(name, dict(inf=name, T=0, O=0))
    d_[p_["side"]] += 1
pen_types = sorted(pen_types.values(), key=lambda d: (-(d["T"] + d["O"]), d["inf"]))

# ---- games with recaps (missing recap -> plain placeholder so a new game never breaks the build)
games, missing = [], []
for s in done_games:
    gl = [dict(side=g["side"], per=g["per"], time=g["time"], scorer=g["scorer"], a=g["a"], tag=g["tag"]) for g in goals if g["gid"] == s["gid"]]
    pl = [dict(side=p["side"], per=p["per"], time=p["time"], name=p["name"], inf=p["inf"]) for p in pens if p["gid"] == s["gid"]]
    r = RECAPS.get(str(s["n"]))
    if r is None:
        missing.append(s["n"])
        word = "Won" if s["res"] == "W" else "Lost"
        r = dict(head=f"{word} {s['gf']}-{s['ga']} against {s['opp']}", body="Recap not written yet. Add one to data/recaps.json.")
    games.append(dict(n=s["n"], gid=s["gid"], head=r["head"], body=r["body"], goals=gl, pens=pl))

out = dict(sched=sched, arenas=ARENAS, players=players, goalies=goalies, order=order, cells=cells,
           trios=trio_list[:10], duos=duos[:10], story=story, penTypes=pen_types, hat=hat,
           per={k: dict(v) for k, v in per.items()}, spec=spec, games=games, doneNs=done_ns)
(BUILD / "site-data.json").write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
print(f"site data: {len(players)} players, {len(games)} games with summaries")
if missing:
    print("  recaps missing for games:", ", ".join(map(str, missing)))
