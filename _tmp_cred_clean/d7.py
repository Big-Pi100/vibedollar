import os,re,sys,hashlib
sys.stdout.reconfigure(encoding='utf-8',errors='replace')
TARGET='f5e320db'
pat=re.compile(rb'([A-Za-z0-9_\-+%=]{4,64})@(?:127\.0\.0\.1|localhost)')
root=r"E:\vibedollar"
skip={'.git','node_modules','__pycache__','.pytest_cache','.gitnexus'}
from collections import Counter
top=Counter(); files=[]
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
                rel=os.path.relpath(p,root)
                top[rel.split(os.sep)[0]]+=1
                files.append(rel); break
print("LOCAL_HITS_BY_TOP:")
for k,v in top.most_common(): print("  %-16s %d" % (k,v))
print("TOTAL", len(files))
nonwb=[f for f in files if not f.startswith('.workbuddy') and not f.startswith('backup')]
print("NON_BACKUP_NON_WORKBUDDY (%d):" % len(nonwb))
for f in nonwb[:80]: print("   ",f)
wb=[f for f in files if f.startswith('.workbuddy')]
print("WORKBUDDY sample (%d):" % len(wb))
for f in wb[:25]: print("   ",f)
