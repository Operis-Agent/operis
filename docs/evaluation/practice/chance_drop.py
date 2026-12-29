"""0단계: AI 없이, '줄었다'가 우연히 얼마나 나오고 진짜 감소를 얼마나 잡는지 잰다.

python chance_drop.py [DB 이름] [섞는 횟수] [심는 횟수]     예: python chance_drop.py posong_demo_growth 4000 400
psql과 numpy가 필요하다. 접속 정보는 PGHOST, PGPORT, PGUSER로 준다. DB는 읽기만 하고 고객별 값은 저장하지 않는다.
"""
import json, subprocess, sys
import numpy as np

DB, P, W = (sys.argv[1:] + ["posong_demo_growth", "4000", "400"][len(sys.argv) - 1:])[:3]
P, W, DAYS, START = int(P), int(W), 14, "2027-01-21"
RULE = {"95%": 1.96, "8개 기준": 2.734, "174개 기준": 3.63}   # 상품 하나씩 볼 때의 z 기준
rng = np.random.default_rng(20261229)


def query(sql):
    r = subprocess.run(["psql", "-X", "-q", "-At", "-F", ",", "-d", DB, "-c", "set timezone='Asia/Seoul'", "-c", sql],
                       capture_output=True, text=True, encoding="utf-8", check=True)
    return [line.split(",") for line in r.stdout.split()]


def z(sa, sa2, sb, sb2, na, nb):
    """A−B 평균 차이를 표준오차로 나눈 값. −1.96보다 작으면 95% 구간이 모두 0보다 작다."""
    ma, mb = sa / na, sb / nb
    var = (sa2 - na * ma**2) / (na - 1) / na + (sb2 - nb * mb**2) / (nb - 1) / nb
    return (ma - mb) / np.sqrt(np.maximum(var, 1e-18))


who = query(f"select customer_id, arm_code, assigned_at::date - date '{START}' from experiment.assignments order by 1")
seen = query(f"""select e.customer_id, p.product_code, e.occurred_at::date - date '{START}', count(*)
  from experiment.customer_events e join experiment.assignments a using (customer_id)
  join catalog.products p on p.product_id = e.product_id
  where e.event_type = 'product_view' and e.entry_path = 'home_banner' and e.occurred_at >= a.assigned_at
    and e.occurred_at < date '{START}' + {DAYS}
    and e.product_id not in (select product_id from experiment.experiment_products where role = 'promo')
  group by 1, 2, 3 order by 1, 2, 3""")

joined = np.array([int(w[2]) for w in who])                 # 배정된 날
real = np.array([w[1] == "A" for w in who])
row = {w[0]: i for i, w in enumerate(who)}
codes = sorted({s[1] for s in seen})
K = len(codes)
viewers, vi = np.unique([row[s[0]] for s in seen], return_inverse=True)
vp, vd = np.array([codes.index(s[1]) for s in seen]), np.array([int(s[2]) for s in seen])
vn = np.array([int(s[3]) for s in seen])
nA = np.array([(real & (joined <= d)).sum() for d in range(DAYS)])
nB = np.array([(joined <= d).sum() for d in range(DAYS)]) - nA


def shuffle(times):
    """날마다 A와 B의 인원은 그대로 두고 그룹만 섞는다. 그러면 두 그룹의 진짜 차이는 0이다."""
    m = np.zeros((times, len(who)), bool)
    for d in range(DAYS):
        i = np.flatnonzero(joined == d)
        k = int(real[i].sum())
        m[np.arange(times)[:, None], i[np.argsort(rng.random((times, len(i))), 1)[:, :k]]] = True
    return m[:, viewers]


def cumulative(views):
    """고객 × (상품 K개 + 합친 값) × 날. 시작일부터 그날까지 쌓은 조회 수."""
    t = np.zeros((len(viewers), K + 1, DAYS), np.float32)
    np.add.at(t, (vi, vp, vd), views)
    t[:, K] = t[:, :K].sum(1)
    return t.cumsum(2)


def judge(groups, t):
    f = t.reshape(len(viewers), -1)
    m = groups.astype(np.float32)
    sa, s2 = m @ f, m @ f**2
    return z(sa, s2, f.sum(0) - sa, (f**2).sum(0) - s2, np.tile(nA, K + 1), np.tile(nB, K + 1)).reshape(-1, K + 1, DAYS)


full = cumulative(vn)
out = {"db": DB, "섞은 횟수": P, "심은 횟수": W, "고객": len(who), "상품": K}

# 1. 진짜 차이가 없을 때 '줄었다'가 나온 비율
null = np.concatenate([judge(shuffle(min(500, P - i)), full) for i in range(0, P, 500)])
hit = {f"상품 하나씩 {n}": (null[:, :K] < -q).any(1) for n, q in RULE.items()} | {"합친 값 95%": null[:, K] < -1.96}
out["우연히 '줄었다'"] = {n: {"날마다 평균": h.mean(), "14일 중 한 번이라도": h.any(1).mean()} for n, h in hit.items()}

# 2. A그룹의 조회를 상품 k개에서 cut만큼 지웠을 때 잡은 비율
out["심은 감소"] = []
masks = shuffle(W)
for day in (4, 13):
    now = vd <= day
    for k in (1, 2, 3, 8):
        for cut in (.3, .5, .7):
            got = np.zeros(5)
            for a in masks:
                drop = rng.choice(K, min(k, K), False)
                y = vn.copy()
                t = a[vi] & np.isin(vp, drop)
                y[t] = rng.binomial(vn[t], 1 - cut)
                w = np.bincount(vi[now] * K + vp[now], y[now], len(viewers) * K).reshape(-1, K)
                w = np.c_[w, w.sum(1)]
                s = z(w[a].sum(0), (w[a]**2).sum(0), w[~a].sum(0), (w[~a]**2).sum(0), nA[day], nB[day])
                want, pooled = np.isin(np.arange(K), drop), s[K] < -1.96
                got += [(s[:K] < -1.96).any(), (s[:K] < -RULE["8개 기준"]).any(), pooled,
                        pooled and ((s[:K] < -1.96) == want).all(), pooled and ((s[:K] < -RULE["8개 기준"]) == want).all()]
            out["심은 감소"].append(dict(zip(
                ["날", "상품 수", "줄인 비율", "하나씩 95%", "하나씩 8개 기준", "합친 값", "합친 값+상품까지 95%", "합친 값+상품까지 8개 기준"],
                [str(np.datetime64(START) + np.timedelta64(day, "D")), k, cut, *(got / W).round(3)])))

# 3. A그룹의 하루 기록만 빠졌는데 그대로 계산하면. 다음 날 합친 값의 판정
gap = {"빠진 채로 계산": [], "그날을 두 그룹 모두 뺌": []}
for d in range(DAYS - 1):
    for name in gap:
        z_next = []
        for a in masks:
            y = np.where((vd == d) & (a[vi] | (name != "빠진 채로 계산")), 0, vn)
            w = np.bincount(vi[vd <= d + 1], y[vd <= d + 1], len(viewers))
            z_next.append(z(w[a].sum(), (w[a]**2).sum(), w[~a].sum(), (w[~a]**2).sum(), nA[d + 1], nB[d + 1]))
        gap[name].append((np.array(z_next) < -1.96).mean())
out["A그룹 하루 기록이 빠짐: 진짜 차이가 없는데 다음 날 '줄었다'가 나온 비율"] = {n: {"날마다": np.round(v, 3).tolist(), "평균": np.mean(v)} for n, v in gap.items()}

print(json.dumps(out, ensure_ascii=False, indent=1, default=float))
# 합친 값 하나만 보면 이론값은 2.5%다. 크게 벗어나면 섞는 코드나 z가 틀린 것이다.
assert P < 1000 or .015 < out["우연히 '줄었다'"]["합친 값 95%"]["날마다 평균"] < .035
