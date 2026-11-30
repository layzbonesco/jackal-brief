import json, sys, csv
d25 = json.load(open(sys.argv[1])); d26 = json.load(open(sys.argv[2]))
def fp(s):
    g = lambda k: s.get(k, 0) or 0
    return (0.5*g('pts')+g('reb')+g('ast')+2*g('stl')+2*g('blk')-g('to')+0.5*g('tpm')
            +g('dd')+2*g('td')+2*g('bonus_pt_40p')+2*g('bonus_pt_50p')-2*(g('tf')+g('ff')))
def index(d):
    out = {}
    for r in d:
        s = r.get('stats') or {}
        gp = s.get('gp', 0) or 0
        out[r['player_id']] = dict(gp=gp, fp=fp(s)/gp if gp else None, min=(s.get('sp',0) or 0)/60/gp if gp else 0, p=r.get('player') or {}, team=r.get('team'))
    return out
A, B = index(d25), index(d26)
W, BASE = 5, 15.0   # last season counts as 5 games (brief.py prior_weight_games); no prior -> 15 FP/g baseline
rows = []
for pid in set(A) | set(B):
    a, b = A.get(pid), B.get(pid)
    p = (b or a)['p']
    if not p.get('last_name') or (p.get('position')=='TEAM') or 'TEAM' in (p.get('fantasy_positions') or []): continue
    if not ((b or a)['team'] or p.get('team')): continue
    prior = a['fp'] if a and a['gp'] >= 10 else None
    n = b['gp'] if b else 0
    cur = b['fp'] if b and n else None
    if prior is None and cur is None: continue
    pm = prior if prior is not None else BASE
    blend = (pm*W + (cur or 0)*n)/(W+n)
    rows.append(dict(pid=pid, name=f"{p.get('first_name','')} {p.get('last_name','')}".strip(), team=(b or a)['team'] or p.get('team'),
        pos='/'.join(p.get('fantasy_positions') or []), blend=round(blend,1), fp25=round(a['fp'],1) if a and a['fp'] else None,
        gp25=int(a['gp']) if a else 0, fp26=round(cur,1) if cur else None, gp26=int(n), min26=round(b['min'],1) if b and n else None,
        inj=(p.get('injury_status') or '')+(' 0gp-this-season' if n==0 else ''), note=(p.get('injury_body_part') or '')+(' '+p['injury_notes'] if p.get('injury_notes') else '')))
rows.sort(key=lambda r: -r['blend'])
repl = rows[143]['blend']   # 16 teams x 9 starters
for i, r in enumerate(rows, 1):
    r['rank'] = i; r['vor'] = round(r['blend']-repl, 1)
with open(sys.argv[3], 'w', newline='') as f:
    w = csv.DictWriter(f, fieldnames=['rank','name','team','pos','blend','vor','fp26','gp26','min26','fp25','gp25','inj','note','pid']); w.writeheader()
    for r in rows: w.writerow({k: r[k] for k in w.fieldnames})
print('replacement (144th):', repl)
for r in rows[:240]:
    print(f"{r['rank']:>3} {r['name'][:22]:22} {str(r['team']):4} {r['pos'][:9]:9} {r['blend']:5} vor{r['vor']:+5} | 26:{r['fp26']} x{r['gp26']} {r['min26']}m | 25:{r['fp25']} x{r['gp25']} | {r['inj']} {r['note'][:25]}")
