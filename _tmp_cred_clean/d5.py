import os,re,sys,hashlib
sys.stdout.reconfigure(encoding='utf-8',errors='replace')
roots=sys.argv[1:]
pat=re.compile(rb'([A-Za-z0-9_\-+%=]{4,64})@(?:127\.0\.0\.1|localhost)')
agg={}
skip={'.git','node_modules','__pycache__','.pytest_cache','.gitnexus'}
for root in roots:
    for dp,dns,fns in os.walk(root):
        dns[:]=[d for d in dns if d not in skip]
        for fn in fns:
            p=os.path.join(dp,fn)
            try:
                if os.path.getsize(p)>60*1024*1024: continue
                data=open(p,'rb').read()
            except Exception: continue
            for m in pat.finditer(data):
                t=m.group(1)
                agg.setdefault(t,set()).add(p)
for t,files in sorted(agg.items(), key=lambda kv:-len(kv[1])):
    print("len=%2d sha8=%s files=%d  sample=%s" % (len(t), hashlib.sha256(t).hexdigest()[:8], len(files), sorted(files)[0]))
print("TOTAL_DISTINCT=%d" % len(agg))
