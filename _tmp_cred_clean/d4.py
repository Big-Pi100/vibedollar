import os, re, sys, hashlib
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
roots = sys.argv[1:]
mask = re.compile(r'[A-Za-z0-9_\-+/=]{8,}')
ctx  = re.compile(r'vibedollar:|PGPASSWORD|password|passwd|:.*@|DSN')
for root in roots:
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in {'.git','node_modules','__pycache__','.pytest_cache','.gitnexus'}]
        for fn in fns:
            p = os.path.join(dp, fn)
            try:
                if os.path.getsize(p) > 60*1024*1024: continue
                data = open(p,'rb').read()
            except Exception: continue
            try: text = data.decode('utf-8')
            except Exception: continue
            lines = text.splitlines()
            sel = [(i,l) for i,l in enumerate(lines,1) if ctx.search(l)]
            if not sel: continue
            print("### %s (size=%d, ctx_lines=%d)" % (p, len(data), len(sel)))
            for i,l in sel[:6]:
                print("   %d: %s" % (i, mask.sub(lambda m:'*'*(0)+'****(%d)'%len(m.group(0)), l)[:220]))
