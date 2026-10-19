import subprocess, re, hashlib, sys
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
repo=r"E:\vibedollar"
def git(*a):
    return subprocess.run(["git","-C",repo]+list(a), capture_output=True, text=True, errors="replace").stdout
commits = git("log","--all","--format=%H","--","scripts/ops/health_check_pg.py").split()
print("commits_touching_health_check_pg:", len(commits))
found={}
for c in commits[:40]:
    blob = git("show", "%s:scripts/ops/health_check_pg.py" % c)
    for m in re.finditer(r'([A-Za-z0-9_\-+%=]{4,64})@127\.0\.0\.1', blob):
        t=m.group(1)
        found.setdefault(hashlib.sha256(t.encode()).hexdigest()[:8], []).append(c[:8])
for k,v in found.items(): print("  token sha8=%s commits=%d first=%s" % (k, len(v), v[0]))
# also check the whole history for tracked DSN
print("--- git grep across all revs (sample) ---")
r = subprocess.run(["git","-C",repo,"rev-list","--all","--max-count=1"], capture_output=True, text=True)
print("HEAD", r.stdout.strip()[:8])
