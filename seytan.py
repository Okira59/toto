"""Şeytanın Avukatı — 4.860 TL Garanti Odaklı Spor Toto Analiz ve Kupon Botu.

toto.py'nin çektiği haftalık 15 maçlık Spor Toto verisini (Bet365 + William Hill + iddaa oranları,
sakat/cezalı kadro istatistikleri, form/H2H, halk tercihleri) ve Okira59/gol deposundaki geçmiş
oran arşivini (matches.json) birleştirerek her maça Şeytanın Avukatı risk/tuzak denetimi uygular.

Hedef:
- Kupon bütçesi kesinlikle 4.860 TL'yi (486 kolon x 10 TL) geçmez; 10 TL'den 4.860 TL'ye kadar kademeli bütçeler üretilir.
- 15/15 tam bilme olasılığını (eşitlikte 14+ ve 13+) maksimize eder.
- İki strateji üretir:
  1) Kademeli Garanti Kuponları: 10 TL – 4.860 TL arası tek kuponlarda P(15/15) maksimizasyonu + Şeytan önceliği.
  2) Şeytan Paketi (3'lü Sürpriz Kalkanı): 3 x 162 kolon = 486 kolon (4.860 TL), birbirini
     tamamlayan 3 senaryo kuponu ile birleşik tam P(en az bir kuponda 15/15) maksimizasyonu.

Çıktı: docs/seytan/data/seytan.json, docs/seytan/data/gecmis.json
"""
import json
import math
import os
import time

import numpy as np
import requests

BASE = os.path.dirname(os.path.abspath(__file__))
TOTO_CUR = os.path.join(BASE, "docs", "data", "toto.json")
TOTO_HIST = os.path.join(BASE, "docs", "data", "gecmis.json")
OUT_DIR = os.path.join(BASE, "docs", "seytan", "data")
OUT_CUR = os.path.join(OUT_DIR, "seytan.json")
OUT_HIST = os.path.join(OUT_DIR, "gecmis.json")
MATCHES_URL = "https://okira59.github.io/gol/data/matches.json"
MATCHES_CACHE = os.path.join(BASE, "data", "matches_cache.json")
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36"}

OUTC = ["1", "0", "2"]
COLUMN_PRICE = 10
MAX_BUDGET_TL = 4860
MAX_COLS = MAX_BUDGET_TL // COLUMN_PRICE  # 486
BUDGETS = [1, 16, 48, 96, 162, 243, 384, 486]


def load(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def fair3(o):
    if not o or any(not x or x <= 1 for x in o):
        return None
    inv = [1.0 / x for x in o]
    s = sum(inv)
    return [x / s for x in inv]


def fetch_matches():
    """Okira59/gol geçmiş oran veri setini (matches.json) indirir; ağ hatasında yerel önbelleğe düşer."""
    try:
        r = requests.get(MATCHES_URL, headers=UA, timeout=30)
        if r.status_code == 200:
            data = r.json()
            if data.get("cols") and data.get("rows"):
                save(MATCHES_CACHE, data)
                return _parse_matches(data)
    except (requests.RequestException, ValueError):
        pass
    cached = load(MATCHES_CACHE, None)
    return _parse_matches(cached) if cached else []


def _parse_matches(data):
    cols = data.get("cols") or []
    idx = {c: i for i, c in enumerate(cols)}
    out = []
    for row in data.get("rows") or []:
        odds = row[idx["odds"]] if "odds" in idx else None
        if not odds or not all(k in odds for k in ("1", "X", "2")):
            continue
        o1, ox, o2 = odds["1"][0], odds["X"][0], odds["2"][0]
        if not (o1 and ox and o2):
            continue
        fh, fa = row[idx["fh"]], row[idx["fa"]]
        out.append({
            "src": row[idx["src"]],
            "ts": row[idx["ts"]],
            "o1": o1,
            "ox": ox,
            "o2": o2,
            "fh": fh,
            "fa": fa,
            "w": 0 if fh > fa else (1 if fh == fa else 2),
        })
    return out


def pick_odds_for_hist(m):
    oran = m.get("oran") or {}
    for k, src, label in (
        ("iddaa", "iddaa", "iddaa"),
        ("bet365", "fs", "Bet365"),
        ("williamhill", "fs", "William Hill"),
        ("diger", "fs", "Diğer"),
    ):
        v = (oran.get(k) or {}).get("o")
        if v and len(v) == 3 and all(x and x > 1 for x in v):
            return v, src, label
    return None, None, None


def oran_analizi(m, hist_rows, cutoff_ts=None):
    """Maçın 1-0-2 oranlarına benzer geçmiş maçları bulur (lookahead engeli için cutoff_ts destekli)."""
    o, src, label = pick_odds_for_hist(m)
    if not o or not hist_rows:
        return None
    chosen_hits, chosen_tol, chosen_all = [], 0.10, False
    for tol, all_src in ((0.10, False), (0.15, False), (0.15, True), (0.25, True)):
        hits = []
        for r in hist_rows:
            if cutoff_ts is not None and r["ts"] + 7200 > cutoff_ts:
                continue
            if not all_src and r["src"] != src:
                continue
            if abs(r["o1"] - o[0]) <= tol and abs(r["ox"] - o[1]) <= tol and abs(r["o2"] - o[2]) <= tol:
                hits.append(r)
        chosen_hits, chosen_tol, chosen_all = hits, tol, all_src
        if len(hits) >= 25:
            break
    n = len(chosen_hits)
    if n == 0:
        return {"kaynak": label, "oran": o, "n": 0, "tol": chosen_tol, "tum": chosen_all}
    c = [0, 0, 0]
    sk = {}
    o25 = kg = 0
    for r in chosen_hits:
        c[r["w"]] += 1
        s = f"{r['fh']}-{r['fa']}"
        sk[s] = sk.get(s, 0) + 1
        if r["fh"] + r["fa"] > 2.5:
            o25 += 1
        if r["fh"] > 0 and r["fa"] > 0:
            kg += 1
    top_sk = [[k, v] for k, v in sorted(sk.items(), key=lambda kv: -kv[1])[:3]]
    return {
        "kaynak": label,
        "oran": [round(x, 2) for x in o],
        "n": n,
        "tol": chosen_tol,
        "tum": chosen_all,
        "p": [round(x / n, 4) for x in c],
        "o25": round(o25 / n, 3),
        "kg": round(kg / n, 3),
        "skor": top_sk,
    }


def audit_match(m, hist_rows, cutoff_ts=None):
    """Şeytanın Avukatı: 5 kriterle favoriyi sorgular, tuzak skoru ve itirazları üretir."""
    p = m["p"]
    order = sorted(range(3), key=lambda i: -p[i])
    fav, sec = order[0], order[1]
    fav_lbl = OUTC[fav]
    oa = oran_analizi(m, hist_rows, cutoff_ts)

    tuzak = 0
    itiraz = []
    destek = []

    # 1. Oran analizi sapması
    if oa and oa["n"] >= 15 and oa.get("p"):
        hp_fav = oa["p"][fav]
        diff = p[fav] - hp_fav
        if diff >= 0.05:
            tuzak += min(30, int(round(diff * 220)))
            itiraz.append(
                f"Oran analizi uyarısı: benzer {oa['n']} maçta {fav_lbl} sadece %{hp_fav*100:.0f} geldi (model %{p[fav]*100:.0f})"
            )
        elif diff <= -0.06 and oa["n"] >= 20:
            destek.append(
                f"Oran analizi teyidi: benzer {oa['n']} maçta {fav_lbl} %{hp_fav*100:.0f} oranla kazandı"
            )
        if oa["p"][1] >= 0.28 and fav != 1 and oa["p"][1] - p[1] >= 0.04:
            tuzak += 8
            itiraz.append(f"Beraberlik tuzağı: bu oranlarda geçmişte %{oa['p'][1]*100:.0f} beraberlik çıktı")

    # 2. Oran hareketi (açılış -> güncel)
    oran = m.get("oran") or {}
    for bk, nm in (("bet365", "Bet365"), ("williamhill", "William Hill")):
        b = oran.get(bk)
        if b and b.get("open") and all(b["open"]):
            p0, p1 = fair3(b["open"]), fair3(b["o"])
            if p0 and p1:
                delta = p1[fav] - p0[fav]
                if delta <= -0.03:
                    tuzak += min(25, int(round((-delta) * 300)))
                    itiraz.append(
                        f"Oran kayması: {nm} {fav_lbl} ihtimalini %{p0[fav]*100:.0f} → %{p1[fav]*100:.0f} düşürdü"
                    )
                    break
                elif delta >= 0.04:
                    destek.append(
                        f"Akıllı para: {nm} {fav_lbl} lehine kaydı (%{p0[fav]*100:.0f} → %{p1[fav]*100:.0f})"
                    )
                    break

    # 3. Halk tuzağı
    halk = m.get("halk") or []
    if len(halk) == 3 and halk[fav] is not None:
        gap = halk[fav] - p[fav] * 100.0
        if gap >= 10:
            tuzak += min(20, int(round(gap * 1.1)))
            itiraz.append(
                f"Halk tuzağı: halk %{halk[fav]} dedi ama gerçek olasılık %{p[fav]*100:.0f}"
            )

    # 4. Kilit eksik oyuncu denetimi
    eksik = m.get("eksik") or {}
    if fav in (0, 2):
        fside, oside = ("h", "a") if fav == 0 else ("a", "h")
        fkilit = [x["n"] for x in (eksik.get(fside) or []) if x.get("seviye") == "Kilit oyuncu"]
        fonem = [x["n"] for x in (eksik.get(fside) or []) if x.get("seviye") == "Önemli"]
        okilit = [x["n"] for x in (eksik.get(oside) or []) if x.get("seviye") == "Kilit oyuncu"]
        if fkilit and len(fkilit) > len(okilit):
            tuzak += min(20, len(fkilit) * 10 + len(fonem) * 4)
            itiraz.append(f"Favoride kilit eksik ({len(fkilit)}): {', '.join(fkilit[:3])}")

    # 5. Yakın maç / form uyarısı
    if p[fav] < 0.45:
        tuzak += 25
        itiraz.append(f"Ortada maç: en güçlü sonuç bile %{p[fav]*100:.0f} (üçlü adayı)")
    elif p[fav] - p[sec] < 0.16:
        tuzak += 15
        itiraz.append(f"Sürprize açık: 1. ve 2. ihtimal arası sadece %{int(round((p[fav]-p[sec])*100))} puan")

    fm = m.get("form") or {}
    if fav in (0, 2) and fm.get("h") and fm.get("a"):
        fside, oside = ("h", "a") if fav == 0 else ("a", "h")
        fw = sum(1 for x in fm[fside] if x.get("r") == "w")
        ow = sum(1 for x in fm[oside] if x.get("r") == "w")
        if fw <= 1 and ow >= 3:
            tuzak += 12
            itiraz.append(f"Form uyarısı: favorinin son 5 maçta sadece {fw} galibiyeti var (rakip {ow})")

    tuzak = max(0, min(100, tuzak))
    seviye = "Yüksek Tuzak" if tuzak >= 45 else ("Orta Risk" if tuzak >= 22 else "Temiz")

    # Maç bazlı %70+ garanti için gereken minimum seçim
    if p[fav] >= 0.70:
        min70_idx = [fav]
        min70_tip = "Tek"
    elif p[fav] + p[sec] >= 0.70:
        min70_idx = sorted([fav, sec])
        min70_tip = "Çift"
    else:
        min70_idx = [0, 1, 2]
        min70_tip = "Üçlü"
    min70_sec = "".join(OUTC[i] for i in min70_idx)
    min70_p = round(sum(p[i] for i in min70_idx), 4)

    # Koruma önceliği için muhafazakar olasılık (tuzak maçlara öncelik verir; raporlama ham p ile yapılır)
    pen = min(0.035, tuzak * 0.0005)
    p_kor = list(p)
    if pen > 0:
        p_kor[fav] = max(0.05, p[fav] - pen)
        rem = 1.0 - p_kor[fav]
        other_sum = sum(p[i] for i in range(3) if i != fav) or 1e-6
        for i in range(3):
            if i != fav:
                p_kor[i] = rem * (p[i] / other_sum)

    return {
        "no": m["no"],
        "ev": m["ev"],
        "dep": m["dep"],
        "lig": m["lig"],
        "ts": m["ts"],
        "p": p,
        "p_kor": [round(x, 4) for x in p_kor],
        "halk": halk,
        "oran": oran,
        "oran_analiz": oa,
        "tuzak": tuzak,
        "seviye": seviye,
        "itiraz": itiraz,
        "destek": destek,
        "min70": {"sec": min70_sec, "tip": min70_tip, "p": min70_p},
        "sonuc": m.get("sonuc"),
        "kazanan": m.get("kazanan"),
    }


# ---------------------------------------------------------------- optimizasyon (<= 486 kolon = 4.860 TL)
def hit_dist(qs):
    dist = [1.0]
    for q in qs:
        nd = [0.0] * (len(dist) + 1)
        for k, x in enumerate(dist):
            nd[k] += x * (1.0 - q)
            nd[k + 1] += x * q
        dist = nd
    return dist


def eval_sel(P, sel):
    n = len(P)
    qs = [sum(p[i] for i in s) for p, s in zip(P, sel)]
    d = hit_dist(qs)
    cols = 1
    for s in sel:
        cols *= len(s)
    return {
        "kolon": cols,
        "tutar": cols * COLUMN_PRICE,
        "sec": ["".join(OUTC[i] for i in sorted(s)) for s in sel],
        "mac_p": [round(q, 4) for q in qs],
        "ort_mac_p": round(sum(qs) / n, 4),
        "min_mac_p": round(min(qs), 4),
        "mac70": sum(1 for q in qs if q >= 0.70 - 1e-9),
        "cift": sum(1 for s in sel if len(s) == 2),
        "uclu": sum(1 for s in sel if len(s) == 3),
        "p15": round(d[n], 6),
        "p14": round(sum(d[n - 1:]), 6),
        "p13": round(sum(d[n - 2:]), 6),
        "p12": round(sum(d[n - 3:]), 6),
        "beklenen": round(sum(qs), 2),
    }


def optimize_single_p15(P_honest, P_prio, max_cols=MAX_COLS):
    """<= max_cols (486 kolon = 4.860 TL) içinde P(15/15) maksimize eden tek kupon."""
    n = len(P_honest)
    orders = [sorted(range(3), key=lambda i: -p[i]) for p in P_prio]
    q1 = [P_prio[i][orders[i][0]] for i in range(n)]
    q2 = [P_prio[i][orders[i][0]] + P_prio[i][orders[i][1]] for i in range(n)]

    best = None
    for t_cnt in range(n + 1):
        if 3 ** t_cnt > max_cols:
            break
        d_cnt = min(n - t_cnt, int(math.log2(max_cols // (3 ** t_cnt))))
        idx = sorted(range(n), key=lambda i: q1[i])
        typ = [0] * n
        for i in idx[:t_cnt]:
            typ[i] = 2
        for i in idx[t_cnt:t_cnt + d_cnt]:
            typ[i] = 1

        def score(tp):
            qs = [1.0 if tp[i] == 2 else (q2[i] if tp[i] == 1 else q1[i]) for i in range(n)]
            d = hit_dist(qs)
            return (d[n], sum(d[n - 1:]), sum(d[n - 2:]), sum(qs))

        cur = score(typ)
        improved = True
        while improved:
            improved = False
            for i in range(n):
                for j in range(i + 1, n):
                    if typ[i] == typ[j]:
                        continue
                    typ[i], typ[j] = typ[j], typ[i]
                    sc = score(typ)
                    if sc > cur:
                        cur = sc
                        improved = True
                    else:
                        typ[i], typ[j] = typ[j], typ[i]

        sel = [
            orders[i][:1] if typ[i] == 0 else (orders[i][:2] if typ[i] == 1 else [0, 1, 2])
            for i in range(n)
        ]
        # Gerçekçi P(15/15) (eşitlikte 14+, 13+) ile kıyasla
        ev = eval_sel(P_honest, sel)
        key = (ev["p15"], ev["p14"], ev["p13"], ev["beklenen"])
        if best is None or key > best[0]:
            best = (key, ev)

    out = best[1]
    assert out["tutar"] <= MAX_BUDGET_TL
    return out


def _exact_p15_union(masks, P):
    """1..3 kupon maskesi için analitik (tam) P(en az bir kuponda 15/15) — içerme-dışlama."""
    def p_inter(ms):
        inter = ms[0]
        for m in ms[1:]:
            inter = inter & m
        return float(np.prod((P * inter).sum(axis=1)))

    if len(masks) == 1:
        return p_inter(masks)
    if len(masks) == 2:
        return p_inter([masks[0]]) + p_inter([masks[1]]) - p_inter([masks[0], masks[1]])
    a, b, c = masks
    return (
        p_inter([a]) + p_inter([b]) + p_inter([c])
        - p_inter([a, b]) - p_inter([a, c]) - p_inter([b, c])
        + p_inter([a, b, c])
    )


def optimize_seytan_pack(P_honest, P_prio, tuzaklar, seed):
    """3 x 162 kolon = 486 kolon (4.860 TL) — Şeytanın Avukatı 3'lü Sürpriz Kalkanı.

    Birleşik tam P(en az bir kuponda 15/15) olasılığını maksimize eden 3 tamamlayıcı sistem kuponu.
    """
    n = len(P_honest)
    P = np.array(P_honest, dtype=float)
    Pp = np.array(P_prio, dtype=float)
    tz = np.array(tuzaklar, dtype=float)
    rng = np.random.default_rng(seed)

    # 10.000 doğrulama simülasyonu (p14/p13/p12/beklenen için)
    N = 10000
    cdf = np.cumsum(P, axis=1)
    u = rng.random((N, n))
    te = (u > cdf[:, 0]).astype(np.int8) + (u > cdf[:, 1]).astype(np.int8)

    orders = np.argsort(-Pp, axis=1)
    d_cnt, t_cnt = 1, 4  # 2^1 * 3^4 = 162 kolon = 1.620 TL (x3 = 4.860 TL)

    # Aday havuzu: 1) Ana 162-kolon optimal, 2) Sistematik tuzak sürprizleri, 3) Önem-örneklemeli havuz
    pool = []
    seen = set()

    def add_mask(mask):
        key = mask.tobytes()
        if key not in seen:
            seen.add(key)
            pool.append(mask)

    # 1. Ana 162-kolon optimal kupon
    base_ev = optimize_single_p15(P_honest, P_prio, max_cols=162)
    m0 = np.zeros((n, 3), dtype=bool)
    for i, s in enumerate(base_ev["sec"]):
        for ch in s:
            m0[i, OUTC.index(ch)] = True
    add_mask(m0)

    # 2. Tuzaklı tek maçları 2. ihtimale çeviren Şeytan senaryoları
    singles = [i for i in range(n) if m0[i].sum() == 1]
    singles_by_risk = sorted(singles, key=lambda i: -(tz[i] + (1.0 - P[i].max()) * 100))
    for i in singles_by_risk:
        m = m0.copy()
        m[i] = False
        m[i, orders[i, 1]] = True
        add_mask(m)
    for a in range(min(6, len(singles_by_risk))):
        for b in range(a + 1, min(6, len(singles_by_risk))):
            m = m0.copy()
            ia, ib = singles_by_risk[a], singles_by_risk[b]
            m[ia] = False
            m[ia, orders[ia, 1]] = True
            m[ib] = False
            m[ib, orders[ib, 1]] = True
            add_mask(m)

    # 3. Ağırlıklı rastgele 162-kolon adayları (450 adet)
    w = (1.0 - Pp.max(axis=1) + tz / 350.0) ** 2.2 + 0.01
    w /= w.sum()
    for _ in range(450):
        mask = np.zeros((n, 3), dtype=bool)
        chosen = rng.choice(n, size=d_cnt + t_cnt, replace=False, p=w)
        t_idx, d_idx = chosen[:t_cnt], chosen[t_cnt:]
        s_idx = [i for i in range(n) if i not in set(chosen)]
        for i in t_idx:
            mask[i, :] = True
        for i in d_idx:
            if rng.random() < 0.90:
                mask[i, orders[i, :2]] = True
            else:
                mask[i, [orders[i, 0], orders[i, 2]]] = True
        for i in s_idx:
            ps = P[i] ** 2.0
            ps /= ps.sum()
            mask[i, rng.choice(3, p=ps)] = True
        add_mask(mask)

    # Açgözlü seçim: ilk kupon ana senaryo (pool[0]), sonra birleşik tam P(15/15)'i en çok artıran 2 kalkan
    picked_idx = [0]
    for _ in range(2):
        cur_masks = [pool[i] for i in picked_idx]
        best_i, best_val = -1, -1.0
        for idx_c, cand in enumerate(pool):
            if idx_c in picked_idx:
                continue
            val = _exact_p15_union(cur_masks + [cand], P)
            if val > best_val:
                best_val = val
                best_i = idx_c
        picked_idx.append(best_i)

    # Doğrulama seti (te) üzerinde dürüst birleşik istatistik + tam P(15/15)
    idx_n = np.arange(n)
    picked_masks = [pool[i] for i in picked_idx]
    max_hits_te = np.max([m[idx_n, te].sum(axis=1) for m in picked_masks], axis=0)
    p15_exact = _exact_p15_union(picked_masks, P)

    roles = [
        ("1. Kalkan — Ana Senaryo", "En yüksek 15/15 olasılıklı temel sistem"),
        ("2. Kalkan — Favori Sürprizi", "Tuzaklı favorilerin takıldığı 15/15 senaryosunu yakalar"),
        ("3. Kalkan — Alternatif Kırılma", "İlk iki kalkanın açık bıraktığı 15/15 sürprizlerini kapatır"),
    ]
    kuponlar = []
    for (ad, aciklama), mask in zip(roles, picked_masks):
        sel = [list(np.where(mask[i])[0]) for i in range(n)]
        ev = eval_sel(P_honest, sel)
        ev["ad"] = ad
        ev["aciklama"] = aciklama
        kuponlar.append(ev)

    tot_kolon = sum(k["kolon"] for k in kuponlar)
    tot_tutar = sum(k["tutar"] for k in kuponlar)
    assert tot_tutar <= MAX_BUDGET_TL

    return {
        "kolon": tot_kolon,
        "tutar": tot_tutar,
        "p15": round(p15_exact, 6),
        "p14": round(float(np.mean(max_hits_te >= n - 1)), 6),
        "p13": round(float(np.mean(max_hits_te >= n - 2)), 6),
        "p12": round(float(np.mean(max_hits_te >= n - 3)), 6),
        "beklenen": round(float(np.mean(max_hits_te)), 2),
        "kuponlar": kuponlar,
    }


def count_hits(sec, maclar):
    n = done = 0
    for s, r in zip(sec, maclar):
        if r.get("kazanan") in OUTC:
            done += 1
            n += r["kazanan"] in s
    return n, done


def apply_results_from_toto(seytan_week, toto_week):
    by = {m["no"]: m for m in toto_week.get("maclar", [])}
    for r in seytan_week["maclar"]:
        src = by.get(r["no"])
        if src and src.get("kazanan") in OUTC:
            r["sonuc"], r["kazanan"] = src.get("sonuc"), src["kazanan"]
    ana = seytan_week["ana_kupon"]
    ana["dogru"], ana["biten"] = count_hits(ana["sec"], seytan_week["maclar"])
    for k in seytan_week.get("kuponlar") or []:
        k["dogru"], k["biten"] = count_hits(k["sec"], seytan_week["maclar"])
    paket = seytan_week["seytan_paketi"]
    for k in paket["kuponlar"]:
        k["dogru"], k["biten"] = count_hits(k["sec"], seytan_week["maclar"])
    paket["dogru"] = max(k["dogru"] for k in paket["kuponlar"])
    paket["biten"] = paket["kuponlar"][0]["biten"]
    seytan_week["ikramiye"] = toto_week.get("ikramiye")


def build_week(toto_week, hist_rows, cutoff_ts=None):
    rows = [audit_match(m, hist_rows, cutoff_ts) for m in toto_week["maclar"]]
    P_honest = [r["p"] for r in rows]
    P_prio = [r["p_kor"] for r in rows]
    tuzaklar = [r["tuzak"] for r in rows]

    kuponlar = []
    seen_cols = set()
    for b in BUDGETS:
        ev = optimize_single_p15(P_honest, P_prio, b)
        if ev["kolon"] in seen_cols:
            continue
        seen_cols.add(ev["kolon"])
        ev["butce"] = b
        kuponlar.append(ev)
    ana = kuponlar[-1]
    paket = optimize_seytan_pack(P_honest, P_prio, tuzaklar, seed=int(toto_week["hafta"]) * 1009 + 7)

    # Her maça ana kupondaki seçimi ve maç içi tutturma olasılığını ekle
    for r, s, mp in zip(rows, ana["sec"], ana["mac_p"]):
        r["ana_sec"] = s
        r["ana_p"] = mp

    wk = {
        "hafta": toto_week["hafta"],
        "ad": toto_week.get("ad"),
        "baslangic": toto_week.get("baslangic"),
        "bitis": toto_week.get("bitis"),
        "guncelleme": int(time.time()),
        "kilit": bool(toto_week.get("kilit")),
        "kolon_fiyat": COLUMN_PRICE,
        "butce_tavan": MAX_BUDGET_TL,
        "arsiv_mac": len(hist_rows),
        "maclar": rows,
        "ana_kupon": ana,
        "kuponlar": kuponlar,
        "seytan_paketi": paket,
        "ikramiye": toto_week.get("ikramiye"),
    }
    apply_results_from_toto(wk, toto_week)
    return wk


def main():
    toto_cur = load(TOTO_CUR, None)
    if not toto_cur:
        print("docs/data/toto.json bulunamadı; önce toto.py çalıştırılmalı.")
        return
    toto_hist = load(TOTO_HIST, {"haftalar": []})
    hist_rows = fetch_matches()
    print(f"Oran arşivi yüklendi: {len(hist_rows)} geçmiş maç")

    cur = load(OUT_CUR, None)
    shist = load(OUT_HIST, {"haftalar": []})
    existing_by_wk = {h["hafta"]: h for h in shist.get("haftalar", [])}

    # Yeni hafta çıktıysa eski haftayı geçmişe taşı
    if cur and cur["hafta"] != toto_cur["hafta"]:
        existing_by_wk[cur["hafta"]] = cur
        cur = None

    # Geçmiş haftaları (toto gecmis.json) eksiksiz doldur ve sonuçları senkronize et
    for tw in toto_hist.get("haftalar", []):
        wk_no = tw["hafta"]
        if wk_no not in existing_by_wk:
            cutoff = min((m["ts"] for m in tw["maclar"]), default=None)
            cutoff = cutoff - 3600 if cutoff else None
            existing_by_wk[wk_no] = build_week(tw, hist_rows, cutoff_ts=cutoff)
            existing_by_wk[wk_no]["kilit"] = True
        else:
            apply_results_from_toto(existing_by_wk[wk_no], tw)

    shist["haftalar"] = [existing_by_wk[k] for k in sorted(existing_by_wk)][-52:]

    # Mevcut hafta kilitliyse kuponu değiştirme, sadece sonuçları güncelle
    if cur and cur["hafta"] == toto_cur["hafta"] and toto_cur.get("kilit"):
        apply_results_from_toto(cur, toto_cur)
        cur["kilit"] = True
        cur["guncelleme"] = int(time.time())
        if all(r.get("kazanan") in OUTC for r in cur["maclar"]):
            existing_by_wk[cur["hafta"]] = cur
            shist["haftalar"] = [existing_by_wk[k] for k in sorted(existing_by_wk)][-52:]
        save(OUT_CUR, cur)
        save(OUT_HIST, shist)
        print(f"Hafta {cur['hafta']} kilitli; sonuçlar güncellendi.")
        return

    cur = build_week(toto_cur, hist_rows, cutoff_ts=None)
    save(OUT_CUR, cur)
    save(OUT_HIST, shist)

    ana = cur["ana_kupon"]
    pak = cur["seytan_paketi"]
    print(
        f"Hafta {cur['hafta']} ({cur['ad']}): "
        f"Ana Kupon {ana['kolon']} kol ({ana['tutar']} TL) | Ort.Maç=%{ana['ort_mac_p']*100:.1f} | "
        f"P15=%{ana['p15']*100:.2f} P14=%{ana['p14']*100:.1f} P13=%{ana['p13']*100:.1f} | Bek={ana['beklenen']}"
    )
    print(
        f"  Şeytan Paketi (3x162={pak['kolon']} kol, {pak['tutar']} TL): "
        f"P15=%{pak['p15']*100:.2f} P14=%{pak['p14']*100:.1f} P13=%{pak['p13']*100:.1f} | Bek.Enİyi={pak['beklenen']}"
    )
    # Geçmiş özet
    done_wks = [h for h in shist["haftalar"] if h["ana_kupon"]["biten"] == 15]
    if done_wks:
        a15 = sum(1 for h in done_wks if h["ana_kupon"]["dogru"] == 15)
        a14 = sum(1 for h in done_wks if h["ana_kupon"]["dogru"] >= 14)
        a13 = sum(1 for h in done_wks if h["ana_kupon"]["dogru"] >= 13)
        p15 = sum(1 for h in done_wks if h["seytan_paketi"]["dogru"] == 15)
        p13 = sum(1 for h in done_wks if h["seytan_paketi"]["dogru"] >= 13)
        print(
            f"Geçmiş ({len(done_wks)} hafta): "
            f"Ana Kupon 15/15: {a15}, 14+: {a14}, 13+: {a13}/{len(done_wks)} "
            f"(ort {sum(h['ana_kupon']['dogru'] for h in done_wks)/len(done_wks):.2f}) | "
            f"Şeytan Paketi 15/15: {p15}, 13+: {p13}/{len(done_wks)} "
            f"(ort {sum(h['seytan_paketi']['dogru'] for h in done_wks)/len(done_wks):.2f})"
        )


if __name__ == "__main__":
    main()
