import os, re, sys
root = sys.argv[1] if len(sys.argv)>1 else r"E:\vibedollar"
key = sys.argv[2] if len(sys.argv)>2 else "VIBEDOLLAR_PG_DSN"
skip = {'.git','node_modules','__pycache__','.pytest_cache','.gitnexus'}
runs = re.compile(r'[A-Za-z0-9]{6,}')
hits = []
for dp, dns, fns in os.walk(root):
    dns[:] = [d for d in dns if d not in skip]
    for fn in fns:
        p = os.path.join(dp, fn)
        try:
            if os.path.getsize(p) > 60*1024*1024: continue
            data = open(p,'rb').read()
        except Exception: continue
        if key.encode() not in data: continue
        try: text = data.decode('utf-8','replace')
        except Exception: continue
        n = 0
        for i, line in enumerate(text.splitlines(), 1):
            if key in line:
                n += 1
                if n <= 3:
                    hits.append("%s:%d: %s" % (os.path.relpath(p, root), i, runs.sub(lambda m: '****(%d)'%len(m.group(0)), line)[:200]))
        hits.append("  >> %s total_matching_lines=%d" % (os.path.relpath(p, root), n))
print("FILES_WITH_KEY=%d" % len([h for h in hits if not h.startswith('  >>')]))
for h in hits[:150]: print(h)
