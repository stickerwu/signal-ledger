import base64,copy,json,math,os,shutil,subprocess,threading
from pathlib import Path
from vendor.challenges import generate_challenges
from .domain import calibrated_probability

ROOT=Path(__file__).resolve().parents[1]

def node_executable():
    """The desktop host supplies its own Node binary, independent of the shell PATH."""
    bundled=os.environ.get('SIGNAL_LEDGER_NODE')
    if bundled is not None:
        path=Path(bundled)
        if not path.is_absolute() or not path.is_file() or not os.access(path,os.X_OK):
            raise RuntimeError('SIGNAL_LEDGER_NODE must point to an executable using an absolute path.')
        return str(path)
    node=shutil.which('node')
    if not node:raise RuntimeError('未找到 Node.js，请安装 Node.js 20 或以上并重启看板')
    return node

LEGACY_SCHEMA='robust-number-fingerprint-bank'
LEGACY_METHOD={
    'name':'Ordered-block + nuisance-Hellinger','range':[1,355],'alpha':0.5,
    'ordered_block_weight':0.25,
    'parser':'longest digit run; alphabetic separators split runs; retain values 1..355',
    'response_score':'shared nuisance-Hellinger and ordered-block environment/nuisance fusion',
    'aggregation':'mean of response-wise fused class z-scores',
    'probability':'uniform-prior softmax with fusion-specific grouped cross-validation temperature scaling',
}
V6_SCHEMA='absolute-dominance-v6-bank'
# xqy2006/ModelTrace 9dfc8ae (Absolute Dominance v6), MIT. The browser core
# and challenge protocol are pinned with SHA-256 provenance; schema/method
# changes still require explicit compatibility review.
V6_METHOD={
    'name':'Absolute-Dominance v6','range':[1,355],'alpha':0.5,
    'parser':'longest digit run; alphabetic separators split runs; retain values 1..355',
    'response_score':'windowed 325-token cdf225/lex1065/PL + AR-Fisher + 5 dual-debiased Cauchy-Woodbury pair views + 6-channel heteroscedastic guard-ring vMF + landmark multimodal KRR + sparse ET/Block-4 sibling experts',
    'aggregation':'K-adaptive log-Bayes-factor + median/variance-discounted pairwise tournament',
    'probability':'joint posterior over [Known_1..M, U] with absolute-probability and dominance selective abstention',
}

def validate_matrices(value):
    # The v6 decoder allocates Float64Arrays from user-supplied dimensions
    # before unpacking the bytes. Reject impossible sizes before entering Node.
    if isinstance(value,list):
        for item in value:validate_matrices(item)
    elif isinstance(value,dict):
        if any(type(value[k]) is not int or not 0<=value[k]<=8192 for k in ('r','rc','n_lm') if k in value):
            raise ValueError('ModelTrace 指纹参数维度无效')
        if 'shape' in value:
            rows,cols=value['shape'];bits=value.get('bits',16)
            if (any(type(n) is not int or not 0<=n<=131072 for n in (rows,cols)) or bits not in (8,16)
                or len(base64.b64decode(value['data'],validate=True))!=rows*cols*bits//8
                or len(base64.b64decode(value['scales'],validate=True))!=rows*4):
                raise ValueError('ModelTrace 指纹参数尺寸无效')
        for item in value.values():validate_matrices(item)

class Scorer:
    def __init__(self,data_dir=None):
        self.lock=threading.RLock()
        self.bank=json.loads((ROOT/'vendor/unified_bank.json').read_text('utf-8'))
        self.methods={LEGACY_SCHEMA:LEGACY_METHOD,V6_SCHEMA:V6_METHOD}
        self.candidates={m['id'] for m in self.bank['models']}
        self.provenance=json.loads((ROOT/'vendor/provenance.json').read_text('utf-8'))
        if data_dir:
            try:
                saved=json.loads((Path(data_dir)/'bank-active.json').read_text('utf-8'))
                self.verify(saved['bank'])
                self.activate(saved['bank'],saved['provenance'])
            except (OSError,ValueError,TypeError,KeyError,RuntimeError,subprocess.TimeoutExpired):pass

    def verify(self,bank):
        if not isinstance(bank,dict):raise ValueError('指纹库格式无效')
        method=self.methods.get(bank.get('schema'))
        if not method or bank.get('method')!=method or bank.get('recommended_queries')!=3 or bank.get('minimum_valid_numbers')!=80:
            raise ValueError('上游指纹格式或探针协议不兼容')
        ids=[m['id'] for m in bank.get('models',[])]
        if not 1<=len(ids)<=512 or any(not isinstance(x,str) or not 1<=len(x)<=200 for x in ids) or len(ids)!=len(set(ids)):
            raise ValueError('上游模型列表无效')
        v6=bank['schema']==V6_SCHEMA
        if v6:
            p=bank.get('v6_portable') or {}
            if not isinstance(p,dict) or p.get('schema')!='absolute_dominance_v6.portable.1' or p.get('M')!=len(ids) or p.get('present_sources')!=ids:
                raise ValueError('ModelTrace 指纹库与评分参数不匹配')
            validate_matrices(p)
        fixture=json.loads((ROOT/'vendor/self-test.json').read_text('utf-8'))
        score=self.score_with(bank,fixture['outputs'])
        results=score.get('results',[])
        unknown=score.get('unknown_probability') if v6 else 0
        if (score.get('used_outputs')!=3 or score.get('prediction') not in ids
            or sorted(r['model'] for r in results)!=sorted(ids)
            or not calibrated_probability(score.get('probability')) or not calibrated_probability(unknown)
            or any(not calibrated_probability(r.get('probability')) for r in results)
            or not math.isclose(sum(r['probability'] for r in results)+unknown,1.0)):
            raise ValueError('指纹库评分自检失败')

    def for_run(self):
        # Activation swaps entire objects; one round must use the same challenge
        # protocol and scorer even if a daily update or rollback intervenes.
        with self.lock:return copy.copy(self)

    def challenges(self):
        if self.bank['schema']==V6_SCHEMA:return self._node('challenges-v6')
        return generate_challenges(3)

    def activate(self,bank,provenance):
        with self.lock:self.bank=bank;self.provenance=provenance;self.candidates={m['id'] for m in bank['models']}
    def score(self,outputs):
        with self.lock:bank=self.bank;provenance={**self.provenance,'source':'modeltrace'}
        result=self.score_with(bank,outputs)
        result['bank_version']=provenance;result['bank_models']=[m['id'] for m in bank['models']]
        return result
    def score_with(self,bank,outputs):
        return self._node('score',{'outputs':outputs,'bank':bank})

    def _node(self,mode,payload=None):
        node=node_executable()
        result=subprocess.run([node,str(ROOT/'scripts/score.mjs'),mode],input=json.dumps(payload,allow_nan=False),encoding='utf-8',capture_output=True,timeout=30,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if result.returncode:raise RuntimeError('ModelTrace 评分失败，请核对有效输出和本地 Node.js 运行环境')
        return json.loads(result.stdout)
