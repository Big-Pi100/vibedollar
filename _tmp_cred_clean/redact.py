import os
pats = [l for l in open('/tmp/.vscan.txt','rb').read().split(b'\n') if l.strip()]
try:
    targets = [l.strip() for l in open('/tmp/.vh.txt').read().splitlines() if l.strip()]
except Exception:
    targets = []
print('patterns=%d targets=%d' % (len(pats), len(targets)))
for t in targets:
    if t.startswith(('/proc','/sys','/dev','/run')): continue
    if t.endswith('.journal'):
        print('SKIP_JOURNAL', t); continue
    if not os.path.isfile(t):
        print('SKIP_NONFILE', t); continue
    try:
        with open(t,'r+b') as f:
            d = f.read(); nd = d
            for p in pats: nd = nd.replace(p, b'*'*len(p))
            if nd != d:
                f.seek(0); f.write(nd); f.flush(); os.fsync(f.fileno())
                print('REDACTED', t, 'delta_len=', len(d)-len(nd))
            else:
                print('NOCHANGE', t)
    except Exception as e:
        print('ERR', t, repr(e))
