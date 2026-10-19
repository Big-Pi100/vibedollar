import os,re,sys,hashlib
out=sys.argv[1]
pat=re.compile(rb'([A-Za-z0-9_\-+%=]{4,64})@(?:127\.0\.0\.1|localhost)')
hits=[]
for root in ['/opt/vibedollar','/tmp','/root','/home','/etc']:
    for dp,dns,fns in os.walk(root):
        for fn in fns:
            p=os.path.join(dp,fn)
            try:
                if os.path.getsize(p)>60*1024*1024: continue
                d=open(p,'rb').read()
            except Exception: continue
            for m in pat.finditer(d):
                if hashlib.sha256(m.group(1)).hexdigest()[:8]=='f5e320db':
                    hits.append(p); break
open(out,'w').write('\n'.join(sorted(set(hits)))+'\n')
print('HITS=%d'%len(set(hits)))
