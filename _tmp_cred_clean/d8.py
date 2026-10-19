import os,re,sys,hashlib
sys.stdout.reconfigure(encoding='utf-8',errors='replace')
TARGET='f5e320db'
pat=re.compile(rb'([A-Za-z0-9_\-+%=]{4,64})@(?:127\.0\.0\.1|localhost)')
skip={'.git','node_modules','__pycache__','.pytest_cache','.gitnexus'}
from collections import Counter
top=Counter(); files=[]
for root in sys.argv[1:]:
    for dp,dns,fns in os.walk(root):
        dns[:]=[d for d in dns if d not in skip]
        for fn in fns:
            p=os.path.join(dp,fn)
            try:
                if os.path.getsize(p)>60*1024*1024: continue
                data=open(p,'rb').read()
            except Exception: continue
            for m in pat.finditer(data):
                if hashlib.sha256(m.group(1)).hexdigest()[:8]==TARGET:
                    files.append(p); break
for f in files: print(f)
print("TOTAL", len(files))
