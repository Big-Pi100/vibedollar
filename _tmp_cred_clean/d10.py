import os,re,sys,hashlib
sys.stdout.reconfigure(encoding='utf-8',errors='replace')
TARGET=sys.argv[1]
pat=re.compile(rb'([A-Za-z0-9_\-+%=]{4,64})@(?:127\.0\.0\.1|localhost)')
for root in sys.argv[2:]:
    for dp,dns,fns in os.walk(root):
        for fn in fns:
            p=os.path.join(dp,fn)
            try:
                if os.path.getsize(p)>60*1024*1024: continue
                data=open(p,'rb').read()
            except Exception: continue
            for m in pat.finditer(data):
                if hashlib.sha256(m.group(1)).hexdigest()[:8]==TARGET:
                    print(p, os.stat(p).st_mode & 0o777); break
