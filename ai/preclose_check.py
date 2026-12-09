"""
締切前オッズの総合検証（2026-12-09 の自動検証で作成）。

  python -m ai.preclose_check DATA_DIR

A. ペーパートレード（paper/）の「最初の判定＝締切3分前ごろ＝買える時点」の賭式別成績。ブートストラップの95%区間（レース単位・日単位）、前半/後半、場別、オッズ帯別、日別
B. 締切前オッズ（odds_ts/）から 4〜8・2〜4・1〜2・0〜1分前 に選び直した場合の実際の回収率と、
   「確定時の期待値 → 実際の回収率」の過去の対応表（2022〜2024年）で見積もった回収率（実際の的中はノイズが大きいので両方見る）
C/E. ルール（期待値の閾値・オッズ帯）を 〜11/30 で選び 12/1〜 で確かめる
D. 1点の金額で確定オッズがどれだけ下がるか（確定時の票数とオッズから）
"""
import collections, gzip, json, random, sys, glob
from itertools import combinations
from pathlib import Path
from tools.health import race_hits
from collector.odds_watch import POOL_RULES

D = Path(sys.argv[1] if len(sys.argv) > 1 else "data")
POOLS = ["単勝", "ワイド", "2連単", "2連複", "3連複"]
RULES = dict(POOL_RULES, 単勝=(0, 1e9))
random.seed(1)


def srt(*v):
    return "-".join(sorted(v, key=int))


def implied(t3):
    q = {k: 1 / v for k, v in t3.items() if v}
    s = sum(q.values())
    out = {p: collections.Counter() for p in POOLS}
    if not s:
        return out
    for k, x in q.items():
        a, b, c = k.split("-")
        pr = x / s
        out["単勝"][a] += pr
        out["2連単"][f"{a}-{b}"] += pr
        out["2連複"][srt(a, b)] += pr
        out["3連複"][srt(a, b, c)] += pr
        for k2 in {srt(a, b), srt(a, c), srt(b, c)}:
            out["ワイド"][k2] += pr
    return out


def ov(v):
    return v[0] if isinstance(v, list) else v


def picks(odds, th=1.2, rules=RULES):
    imp = implied(odds.get("3連単") or {})
    out = {}
    for pool in POOLS:
        lo, hi = rules[pool]
        out[pool] = []
        for k, pr in imp[pool].items():
            o = ov((odds.get(pool) or {}).get(k))
            if o and lo <= o < hi and pr * o >= th:
                out[pool].append((k, o, pr * o))
    return out


# ---------- 結果 ----------
races = {}
for fp in sorted((D / "races").glob("*/*.jsonl.gz")):
    if fp.name < "2022":
        continue
    for line in gzip.open(fp, "rt", encoding="utf-8"):
        r = json.loads(line)
        if r.get("finished") and r["odds"].get("3連単") and (r.get("odds_meta") or {}).get("final"):
            races[r["race_id"]] = r
print("2022〜のレース", len(races))

# ---------- 過去の対応表: 確定時の期待値 → 実際の回収率（2022〜2024で作る） ----------
EVB = [0, 0.6, 0.8, 0.9, 1.0, 1.1, 1.2, 1.35, 1.5, 2.0, 3.0, 1e9]
tab = collections.defaultdict(lambda: [0, 0.0])
for rid, r in races.items():
    if r["date"] >= "2025-01-01":
        continue
    h = race_hits(r)
    if not h:
        continue
    imp = implied(r["odds"]["3連単"])
    for pool in POOLS:
        lo, hi = RULES[pool]
        for k, pr in imp[pool].items():
            o = ov((r["odds"].get(pool) or {}).get(k))
            if not o or not (lo <= o < hi):
                continue
            ev = pr * o
            b = next(i for i in range(len(EVB) - 1) if EVB[i] <= ev < EVB[i + 1])
            t = tab[(pool, b)]
            t[0] += 1
            t[1] += h[pool].get(k) or 0
ROI_TAB = {k: v[1] / v[0] for k, v in tab.items() if v[0] >= 50}


def est(pool, ev):
    b = next(i for i in range(len(EVB) - 1) if EVB[i] <= ev < EVB[i + 1])
    return ROI_TAB.get((pool, b), ev * 0.8)


print("\n■ 過去の対応表（2022〜2024、確定時の期待値→実際の回収率。各賭式のオッズ帯ルール内）")
for pool in POOLS:
    print(" ", pool, " ".join(f"{EVB[b]}〜:{ROI_TAB[(pool, b)] * 100:.0f}%" for b in range(len(EVB) - 1) if (pool, b) in ROI_TAB))


def boot(items, key, n=2000):
    """items: [(group, bet, ret)] をグループ（レース/日）単位で再標本 → 回収率の95%区間"""
    g = collections.defaultdict(lambda: [0, 0.0])
    for k, b, rt in items:
        g[k][0] += b
        g[k][1] += rt
    gs = list(g.values())
    if not gs:
        return (0, 0)
    vals = []
    for _ in range(n):
        s = [random.choice(gs) for _ in gs]
        bb = sum(x[0] for x in s)
        vals.append(sum(x[1] for x in s) / bb if bb else 0)
    vals.sort()
    return vals[int(n * .025)], vals[int(n * .975)]


# ---------- A. paper の最初の判定（買える時点） ----------
print("\n■ A. ペーパートレード 最初の判定（締切3分前ごろ）")
rows = []   # (date, place, rid, pool, key, odds_at, ev_at, pay, m_left, fin_ev)
for pf in sorted(glob.glob(str(D / "paper" / "*.jsonl"))):
    first = {}
    for line in open(pf):
        x = json.loads(line)
        if x["race_id"] not in first or x["m_left"] > first[x["race_id"]]["m_left"]:
            first[x["race_id"]] = x
    for rid, x in first.items():
        r = races.get(rid)
        if not r:
            continue
        h = race_hits(r)
        if not h:
            continue
        fimp = implied(r["odds"]["3連単"])
        pk = {"単勝": [{"key": p["car"], "odds": p["odds"], "ev": p["ev"]} for p in x["picks"]]}
        pk.update(x.get("pool_picks") or {})
        for pool, lst in pk.items():
            for p in lst:
                fo = ov((r["odds"].get(pool) or {}).get(p["key"])) or 0
                rows.append(dict(date=rid[:10], place=rid.split("_")[1], rid=rid, pool=pool, key=p["key"], o=p["odds"],
                                 ev=p["ev"], pay=h[pool].get(p["key"]) or 0, m=x["m_left"], fo=fo,
                                 fev=fimp[pool].get(p["key"], 0) * fo, bf=bool(x.get("pool_picks_backfilled"))))
print(" 最初の判定の締切までの時間（中央値）:", sorted(r["m"] for r in rows)[len(rows) // 2] if rows else None)


def summ(rs, label):
    n = len(rs)
    if not n:
        return
    h = sum(1 for r in rs if r["pay"])
    ret = sum(r["pay"] for r in rs)
    lo, hi = boot([(r["rid"], 1, r["pay"]) for r in rs], None)
    lod, hid = boot([(r["date"], 1, r["pay"]) for r in rs], None)
    e = sum(est(r["pool"], r["fev"]) for r in rs) / n
    fev = sum(r["fev"] for r in rs) / n
    print(f"  {label:<14} {n:>4}点 的中{h:>3} 回収率{ret / n * 100:6.1f}%  95%区間(レース単位){lo * 100:4.0f}〜{hi * 100:4.0f}%"
          f" (日単位){lod * 100:4.0f}〜{hid * 100:4.0f}%  確定時の期待値{fev:.2f} 見積もり回収率{e * 100:5.1f}%")
    return n, h, ret / n, e


A = {}
for pool in POOLS:
    A[pool] = summ([r for r in rows if r["pool"] == pool], pool)
print(" （補記分=11/20〜23を除く）")
for pool in POOLS:
    summ([r for r in rows if r["pool"] == pool and r["date"] >= "2026-11-24"], pool + "(11/24〜)")
print(" 期間を前後に分ける（〜11/30 / 12/1〜）")
for pool in POOLS:
    summ([r for r in rows if r["pool"] == pool and r["date"] <= "2026-11-30"], pool + " 前半")
    summ([r for r in rows if r["pool"] == pool and r["date"] >= "2026-12-01"], pool + " 後半")

print("\n ワイド: 場別")
for pl in sorted({r["place"] for r in rows}):
    summ([r for r in rows if r["pool"] == "ワイド" and r["place"] == pl], pl)
print(" ワイド: オッズ帯別（判定時のオッズ下限）")
for lo, hi in [(0, 5), (5, 10), (10, 20), (20, 50), (50, 1e9)]:
    summ([r for r in rows if r["pool"] == "ワイド" and lo <= r["o"] < hi], f"{lo}〜{hi if hi < 1e8 else ''}倍")
print(" ワイド: 判定時の期待値別")
for lo, hi in [(1.2, 1.35), (1.35, 1.6), (1.6, 2.2), (2.2, 1e9)]:
    summ([r for r in rows if r["pool"] == "ワイド" and lo <= r["ev"] < hi], f"EV{lo}〜{hi if hi < 1e8 else ''}")
print(" ワイド: 日別")
for d in sorted({r["date"] for r in rows}):
    rs = [r for r in rows if r["pool"] == "ワイド" and r["date"] == d]
    if rs:
        print(f"   {d} {len(rs):>3}点 的中{sum(1 for r in rs if r['pay']):>2} 回収率{sum(r['pay'] for r in rs) / len(rs) * 100:6.1f}%")
wd = collections.defaultdict(lambda: [0, 0.0])
for r in rows:
    if r["pool"] == "ワイド":
        wd[r["date"]][0] += 1
        wd[r["date"]][1] += r["pay"]
plus = sum(1 for v in wd.values() if v[1] > v[0])
print(f"   プラスの日 {plus}/{len(wd)}")
# 上位の当たりを除いたら
wr = sorted([r for r in rows if r["pool"] == "ワイド"], key=lambda r: -r["pay"])
for k in (1, 3, 5):
    rest = wr[k:]
    print(f"   大きい当たり上位{k}本を除くと 回収率{sum(r['pay'] for r in rest) / len(wr) * 100:.1f}%  （除いた払戻 {[r['pay'] for r in wr[:k]]}）")


# ---------- B. odds_ts の時間帯別に選び直す ----------
print("\n■ B. 締切前オッズで選び直す（各時間帯で締切に一番近い取得）")
BK = [(4, 8), (2, 4), (1, 2), (0, 1)]
B = collections.defaultdict(list)
imp_rows = []   # 金額の影響用
for fp in sorted((D / "odds_ts").glob("*/*/*.jsonl")):
    d = fp.parent.name
    place, rn = fp.stem.rsplit("_", 1)
    rid = f"{d}_{place}_{rn}"
    r = races.get(rid)
    if not r:
        continue
    h = race_hits(r)
    if not h:
        continue
    fimp = implied(r["odds"]["3連単"])
    snaps = [json.loads(x) for x in fp.read_text().splitlines() if x.strip()]
    for b in BK:
        ss = [s for s in snaps if b[0] <= s["m_left"] < b[1] and (s["odds"].get("3連単"))]
        if not ss:
            continue
        s = min(ss, key=lambda x: x["m_left"])
        for pool, lst in picks(s["odds"]).items():
            for k, o, ev in lst:
                fo = ov((r["odds"].get(pool) or {}).get(k)) or 0
                fev = fimp[pool].get(k, 0) * fo
                B[(b, pool)].append(dict(rid=rid, date=d, pool=pool, pay=h[pool].get(k) or 0, fev=fev, o=o, ev=ev, fo=fo,
                                         sales=s.get("sales", {}), fsales=r["odds_meta"].get("sales", {})))
for pool in POOLS:
    print(f" {pool}")
    for b in BK:
        rs = B[(b, pool)]
        if not rs:
            continue
        n = len(rs)
        ret = sum(x["pay"] for x in rs)
        lo, hi = boot([(x["rid"], 1, x["pay"]) for x in rs], None)
        e = sum(est(pool, x["fev"]) for x in rs) / n
        print(f"   {b[0]}〜{b[1]}分前 {n:>4}点 的中{sum(1 for x in rs if x['pay']):>3} 実際{ret / n * 100:6.1f}% ({lo * 100:.0f}〜{hi * 100:.0f}%)"
              f"  確定時の期待値{sum(x['fev'] for x in rs) / n:.2f}  見積もり{e * 100:5.1f}%  オッズ変化(中央値){sorted(x['fo'] / x['o'] - 1 for x in rs)[n // 2]:+.0%}")

# ワイドの閾値・オッズ帯の別ルール（学習 〜11/30 / 検証 12/1〜）
print("\n■ C. ワイドのルール探し（2〜4分前）: 学習 〜11/30 で選び 12/1〜 で確かめる")
grid = []
for th in (1.2, 1.35, 1.5, 2.0):
    for lo, hi in [(0, 1e9), (0, 10), (0, 20), (5, 50), (10, 1e9), (0, 50)]:
        tr, te = [0, 0.0, 0.0], [0, 0.0, 0.0]
        for x in B[((2, 4), "ワイド")]:
            if x["ev"] >= th and lo <= x["o"] < hi:
                t = tr if x["date"] <= "2026-11-30" else te
                t[0] += 1
                t[1] += x["pay"]
                t[2] += est("ワイド", x["fev"])
        grid.append((th, lo, hi, tr, te))
for th, lo, hi, tr, te in grid:
    f = lambda t: f"{t[0]:>4}点 実際{t[1] / t[0] * 100 if t[0] else 0:6.1f}% 見積{t[2] / t[0] * 100 if t[0] else 0:5.1f}%"
    print(f"   EV≥{th:<4} {lo}〜{hi if hi < 1e8 else ''}倍  学習 {f(tr)} | 検証 {f(te)}")

# ---------- D. 金額の影響（ワイド・単勝。確定時の票数で） ----------
print("\n■ D. 1点の金額でオッズがどれだけ下がるか（2〜4分前に選んだ目、確定時の票数で計算）")
# 払戻率を推定: 確定オッズから  sum(1/o)  ※ワイドは3組が的中なので/3
rr = collections.defaultdict(list)
for r in list(races.values())[-3000:]:
    for pool in ("単勝", "2連単", "2連複", "3連複", "ワイド"):
        od = r["odds"].get(pool) or {}
        s = sum(1 / ov(v) for v in od.values() if ov(v))
        if s:
            rr[pool].append(1 / s * (3 if pool == "ワイド" else 1))
RATE = {p: sorted(v)[len(v) // 2] for p, v in rr.items()}
print("  払戻率の目安（オッズから逆算、中央値）", {p: round(v, 3) for p, v in RATE.items()})
for pool in ("ワイド", "単勝", "2連複", "3連複", "2連単"):
    rs = B[((2, 4), pool)]
    if not rs:
        continue
    print(f"  {pool}  （確定時の売上の中央値 {sorted(x['fsales'].get(pool, 0) for x in rs)[len(rs) // 2]}票 / 2〜4分前 {sorted(x['sales'].get(pool, 0) for x in rs)[len(rs) // 2]}票）")
    for yen in (100, 500, 1000, 3000):
        u = yen / 100
        drops = []
        for x in rs:
            S = x["fsales"].get(pool) or 0
            o = x["fo"]
            if not S or not o:
                continue
            k = 3 if pool == "ワイド" else 1
            sk = RATE[pool] * S / (k * o)      # その目の票数
            o2 = RATE[pool] * (S + u) / (k * (sk + u))
            drops.append(o2 / o - 1)
        drops.sort()
        print(f"    {yen:>5}円: 確定オッズの下がり方 中央値{drops[len(drops) // 2]:+.1%} / 下位25%{drops[len(drops) // 4]:+.1%} / 下位10%{drops[len(drops) // 10]:+.1%}")

print("\n■ E. 閾値を上げたら？（学習 〜11/30 / 検証 12/1〜、見積もり回収率=確定時の期待値を過去の対応表で換算）")
for pool in POOLS:
    for b in ((2, 4), (1, 2)):
        line = []
        for th in (1.2, 1.5, 2.0):
            out = []
            for per in ("tr", "te"):
                rs = [x for x in B[(b, pool)] if x["ev"] >= th and ((x["date"] <= "2026-11-30") == (per == "tr"))]
                n = len(rs)
                out.append(f"{n}点 見{sum(est(pool, x['fev']) for x in rs) / n * 100 if n else 0:.0f}% 実{sum(x['pay'] for x in rs) / n * 100 if n else 0:.0f}%")
            line.append(f"EV≥{th}: 学習[{out[0]}] 検証[{out[1]}]")
        print(f"  {pool} {b[0]}〜{b[1]}分前  " + "  ".join(line))
