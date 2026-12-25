"""Daily upstream data updates; downloaded code is never executed."""
import hashlib,json,os,re,subprocess,sys,threading,time,urllib.request
from pathlib import Path
from .scoring import ROOT,V6_SCHEMA

def api_revision(repository):
    request=urllib.request.Request('https://api.github.com/repos/'+repository+'/commits/main',
        headers={'Accept':'application/vnd.github.sha','User-Agent':'Signal-Ledger'})
    with urllib.request.urlopen(request,timeout=25) as response:
        commit=response.read(128).strip()
    if not re.fullmatch(b'[a-f0-9]{40}',commit):raise ValueError('GitHub 未返回有效版本，当前指纹库继续可用')
    return commit.decode('ascii')

def github_main(repository):
    # A packaged app must work without Git, including Macs without Xcode tools.
    if getattr(sys,'frozen',False):return api_revision(repository)
    try:return git_revision(repository)
    except FileNotFoundError:return api_revision(repository)

def git_revision(repository):
    env={**os.environ,'GIT_TERMINAL_PROMPT':'0','GCM_INTERACTIVE':'Never'}
    # Advertised refs do not need the v2 POST exchange, which some proxies reject.
    result=subprocess.run(['git','-c','credential.helper=','-c','protocol.version=0','ls-remote',
        'https://github.com/'+repository+'.git','refs/heads/main'],capture_output=True,text=True,
        encoding='utf-8',errors='replace',timeout=25,env=env,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if result.returncode and any(s in result.stderr.lower() for s in ['could not read username','authentication failed']):
        raise ValueError('GitHub 版本检查遇到鉴权错误；当前指纹库继续可用')
    commit=result.stdout.split()[0] if result.returncode==0 and result.stdout.strip() else ''
    if not re.fullmatch('[a-f0-9]{40}',commit):raise ValueError('Git 未能读取 GitHub main 版本；当前指纹库继续可用')
    return commit

def github_read(repository,commit,path,limit=12_000_000):
    req=urllib.request.Request('https://raw.githubusercontent.com/'+repository+'/'+commit+'/'+path,headers={'User-Agent':'ModelTrace-Local/3'})
    with urllib.request.urlopen(req,timeout=25) as response:
        data=response.read(limit+1)
    if len(data)>limit:raise ValueError('上游数据超出大小限制')
    return data

class BankUpdater:
    prefix='bank'
    def __init__(self,scorer,data_dir,automatic=None):
        self.scorer=scorer;self.folder=Path(data_dir);self.folder.mkdir(parents=True,exist_ok=True)
        self.lock=threading.RLock();self.stop=threading.Event();self.thread=None
        self.automatic=automatic or (lambda:True)
        try:self.status=json.loads(self._path('update-status').read_text('utf-8'))
        except (OSError,ValueError):self.status={'state':'idle','last_checked':None}
        try:self.previous=json.loads(self._path('active').read_text('utf-8'))['previous']
        except (OSError,ValueError,KeyError,TypeError):
            # Read the earlier two-file layout until the next successful update.
            try:self.previous=json.loads(self._path('previous').read_text('utf-8'))
            except (OSError,ValueError):self.previous=None
    def _path(self,name):return self.folder/(self.prefix+'-'+name+'.json')
    def _automatic(self):return not self.stop.is_set() and self.automatic()
    def local_core(self,bank=None):
        file='fingerprint-core-v6.mjs' if (bank or self.scorer.bank).get('schema')==V6_SCHEMA else 'fingerprint-core.mjs'
        return (ROOT/'vendor'/file).read_bytes()
    def rollback_core(self,saved):return self.local_core(saved['bank'])
    def _write(self,name,data):
        file=self._path(name);temp=file.with_suffix('.tmp');temp.write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8');os.replace(temp,file)
    def _persist_status(self):
        try:self._write('update-status',self.status)
        except OSError:pass  # A failed write must not terminate future automatic checks.
    def _activate(self,bank,provenance,previous):
        # Commit both references together; a failed replacement cannot consume rollback.
        self._write('active',{'bank':bank,'provenance':provenance,'previous':previous})
        self.scorer.activate(bank,provenance);self.previous=previous
    def snapshot(self):
        # Copy is atomic; state polling must not block behind network checks.
        return {**self.status,'auto_enabled':self._automatic(),'interval_hours':24,'rollback_available':self.previous is not None}
    def fetch(self):
        repository='xqy2006/ModelTrace';commit=github_main(repository)
        core=github_read(repository,commit,'static/fingerprint-core.js')
        raw=github_read(repository,commit,'data/unified_bank.json')
        bank=json.loads(raw)
        if bank.get('schema')==V6_SCHEMA:
            prompts=github_read(repository,commit,'static/challenge-browser.js',100_000)
            local=(ROOT/'vendor/challenges-v6.mjs').read_bytes()
            if prompts.replace(b'\r\n',b'\n')!=local.replace(b'\r\n',b'\n'):
                raise ValueError('ModelTrace 探针协议已变化，需兼容性升级；继续使用当前指纹库')
        return bank,{'commit':commit,'repository':'https://github.com/xqy2006/ModelTrace','bankSha256':hashlib.sha256(raw).hexdigest(),'license':'MIT'},core
    def validate(self,bank,core):
        if core.replace(b'\r\n',b'\n')!=self.local_core(bank).replace(b'\r\n',b'\n'):
            raise ValueError('上游评分算法已变化，需兼容性升级；继续使用当前指纹库')
        self.scorer.verify(bank)
    def is_current(self,bank,provenance):
        return bank==self.scorer.bank
    def check(self):
        if not self.lock.acquire(blocking=False):return self.snapshot()
        try:
            self.status={**self.status,'state':'checking','message':'正在检查 GitHub 指纹库'}
            try:
                bank,provenance,core=self.fetch();self.validate(bank,core);same=self.is_current(bank,provenance)
                if not same:
                    self._activate(bank,provenance,{'bank':self.scorer.bank,'provenance':self.scorer.provenance})
                self.status={'state':'current' if same else 'updated','last_checked':time.time(),'message':'指纹库已是最新' if same else '已校验并启用新指纹库','upstream_commit':provenance['commit']}
            except Exception as exc:
                self.status={'state':'error','last_checked':time.time(),'message':str(exc) if isinstance(exc,ValueError) else 'GitHub 检查失败，当前指纹库继续可用'}
            self._persist_status();return self.snapshot()
        finally:self.lock.release()
    def rollback(self):
        with self.lock:
            saved=self.previous
            if saved is None:raise ValueError('暂无可回退的指纹库版本')
            self.validate(saved['bank'],self.rollback_core(saved))
            self._activate(saved['bank'],saved['provenance'],None)
            self.status={'state':'rolled_back','last_checked':time.time(),'message':'已回退，24 小时后再检查上游'};self._persist_status();return self.snapshot()
    def start(self):
        def loop():
            while not self.stop.is_set():
                if self._automatic() and time.time()-(self.status.get('last_checked') or 0)>=86400:self.check()
                self.stop.wait(30)
        self.thread=threading.Thread(target=loop,daemon=True,name='bank-updates');self.thread.start()
    def close(self):self.stop.set()
