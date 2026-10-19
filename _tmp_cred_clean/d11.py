import hashlib, os, sys
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
for p in [r"E:\vibedollar\docs\reports\diag2102.py", r"E:\vibedollar\docs\reports\h2350_follow.py"]:
    if os.path.exists(p):
        d=open(p,'rb').read(); print(os.path.basename(p), len(d), hashlib.sha256(d).hexdigest()[:12])
    else: print(p, "MISSING")
base=r"E:\vibedollar\backup\panorama-p0-20260905"
h={}
for dp,dns,fns in os.walk(base):
    for fn in fns:
        fp=os.path.join(dp,fn)
        try: d=open(fp,'rb').read()
        except Exception: continue
        h.setdefault(hashlib.sha256(d).hexdigest(), []).append(os.path.relpath(fp, base))
for p in [r"E:\vibedollar\docs\reports\diag2102.py", r"E:\vibedollar\docs\reports\h2350_follow.py"]:
    if os.path.exists(p):
        k=hashlib.sha256(open(p,'rb').read()).hexdigest()
        print("DUP?", os.path.basename(p), h.get(k, "NO-DUP"))
