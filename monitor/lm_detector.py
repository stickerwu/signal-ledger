"""Pinned LM Detector inference, with data-only updates from its public repository."""
import base64,concurrent.futures,copy,hashlib,json,os,subprocess,threading
from pathlib import Path

from .domain import calibrated_probability
from .scoring import ROOT,node_executable
from .updates import BankUpdater,github_main,github_read

SEED=ROOT/'vendor/lm-detector'
REPOSITORY='Ikaleio/lm-detector'
MAX_BINARY=16_000_000
MODEL_FIELDS=('id','display_name','family','family_name','response_count')
NEARBY_PAIR_CORE='f7b198f040f598a7f95ac245fd3b004ebe3dd3150200f6e4e822bfcc665a0ccc'
# Reviewed against Ikaleio/dubias 567fb2b. All runtime imports are local, including
# the numeric kernel. Later data-only releases must still match the entire set.
SHORTLIST_CORE={
    'shared/challenge-browser.js':'9abc720ff3f93294e54a466c25472cbc9ca1d3b7e0b23d806e92b81339377e80',
    'shared/fingerprint-core.js':'8ae793cc6b566169393b15c9ba092238c8405b39f797a1e553c2cb08cdc614a9',
    'shared/shared-detector.ts':'87660d4e33da017e0dbdf51274ef86128885ab672819542b684cc720d6a0ed98',
    'shared/rerank.ts':'bd3285af02a6697f8b963a2b97f77106b6f9f65e937fbd289b5cab433e52dbee',
    'shared/rerank-wasm.ts':'502c1fc127da068330b809bf1080483a8899ff691d0390a842b630b272bf9841',
}

def gpt_group_aliases(labels):
    # The pinned upstream data changelog documents this merged classifier.
    astra=labels.get('gpt-6-astra')
    if astra is None:return {}
    name=''.join(c for c in astra.casefold() if not c.isspace() and c!='-')
    merged=name in ('gpt6astra/6.1sol','gpt6astra/gpt6.1sol')
    separate='gpt-6.1-sol' in labels
    if merged and not separate:return {'gpt-6.1-sol':'gpt-6-astra'}
    if separate and not merged:return {}
    raise ValueError('LM Detector 的 Astra / Sol 分组定义已变化，需升级看板后再同步')


def compact_bank(bank):
    keys=('schema','built_at','reference_sha256','recommended_queries','minimum_valid_numbers')
    if bank['schema']!='robust-number-fingerprint-bank' or bank['recommended_queries']!=3 or bank['minimum_valid_numbers']!=80:
        raise ValueError('LM Detector 探针格式不兼容')
    models=[{k:m[k] for k in MODEL_FIELDS} for m in bank['models']]
    if not 1<=len(models)<=512 or any(
        any(not isinstance(m[k],str) or not 1<=len(m[k])<=200 for k in MODEL_FIELDS[:-1])
        or type(m['response_count']) is not int or m['response_count']<1 for m in models
    ) or len({m['id'] for m in models})!=len(models):
        raise ValueError('LM Detector 模型列表无效')
    gpt_group_aliases({m['id']:m['display_name'] for m in models})
    return {**{k:bank[k] for k in keys},'models':models}


def bundle(metadata,binary):
    if not 8<=len(binary)<=MAX_BINARY:raise ValueError('LM Detector 参数文件大小无效')
    return {'metadata':compact_bank(metadata),'detector':base64.b64encode(binary).decode('ascii')}


def code_digest(data):return hashlib.sha256(data.replace(b'\r\n',b'\n')).hexdigest()


class LMScorer:
    def __init__(self,data_dir=None):
        self.lock=threading.RLock()
        self.seed_provenance=json.loads((SEED/'provenance.json').read_text('utf-8'))
        self.fixture=json.loads((SEED/'self-test.json').read_text('utf-8'))['outputs']
        bank=bundle(json.loads((SEED/'bank.json').read_text('utf-8')),(SEED/'shared_detector.bin').read_bytes())
        self.activate(bank,self.seed_provenance)
        if data_dir:
            try:
                saved=json.loads((Path(data_dir)/'lm-bank-active.json').read_text('utf-8'))
                self.verify(saved['bank'],saved['provenance']['code_sha256'])
                self.activate(saved['bank'],saved['provenance'])
            except (OSError,ValueError,KeyError,TypeError,RuntimeError,subprocess.TimeoutExpired):pass

    def activate(self,bank,provenance):
        self.profile(provenance['code_sha256'])
        labels={m['id']:m['display_name'] for m in bank['metadata']['models']}
        aliases=gpt_group_aliases(labels)
        with self.lock:
            self.bank,self.provenance,self.model_labels,self.candidates,self.aliases=bank,provenance,labels,set(labels),aliases

    def profile(self,core):
        baseline=self.seed_provenance['code_sha256']
        if core==baseline:return 'baseline'
        if core=={**baseline,'shared/shared-detector.ts':NEARBY_PAIR_CORE}:return 'nearby'
        if core=={**baseline,**SHORTLIST_CORE}:return 'shortlist'
        raise ValueError('LM Detector 上游评分代码已变化；继续使用当前库，需更新看板后再同步')

    def _node(self,mode,payload=None):
        node=node_executable()
        result=subprocess.run([node,str(ROOT/'scripts/lm-score.mjs'),mode],
            input=json.dumps(payload,ensure_ascii=False,allow_nan=False),encoding='utf-8',capture_output=True,timeout=45,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if result.returncode:raise ValueError('LM Detector 指纹库与评分参数不匹配，或评分自检失败')
        return json.loads(result.stdout)

    def for_run(self):
        # Activation swaps both the prompt protocol and the trained parameters.
        with self.lock:return copy.copy(self)

    def challenges(self):
        with self.lock:profile=self.profile(self.provenance['code_sha256'])
        return self._node('challenges',{'profile':profile})

    def score_with(self,bank,outputs,core):
        result=self._node('score',{**bank,'outputs':outputs,'profile':self.profile(core)})
        result.setdefault('decision','scored')
        return result

    def score(self,outputs):
        with self.lock:bank,version,ids,aliases=self.bank,self.provenance.copy(),sorted(self.candidates),self.aliases.copy()
        result=self.score_with(bank,outputs,version['code_sha256'])
        result.update(bank_version=version,bank_models=ids,bank_aliases=aliases)
        return result

    def verify(self,bank,core):
        if compact_bank(bank['metadata'])!=bank['metadata']:raise ValueError('LM Detector 库格式无效')
        result=self.score_with(bank,self.fixture,core)
        ids=[m['id'] for m in bank['metadata']['models']]
        if (result.get('decision')!='scored' or result.get('used_outputs')!=3 or result.get('prediction') not in ids
            or not calibrated_probability(result.get('probability'))
            or sorted(r['model'] for r in result['results'])!=sorted(ids)):
            raise ValueError('LM Detector 指纹库评分或校准自检失败')


class LMUpdater(BankUpdater):
    prefix='lm-bank'
    def local_core(self):return self.scorer.seed_provenance['code_sha256']
    def rollback_core(self,saved):return saved['provenance'].get('code_sha256')

    def fetch(self):
        commit=github_main(REPOSITORY)
        def read(path,limit):return github_read(REPOSITORY,commit,path,limit)
        with concurrent.futures.ThreadPoolExecutor(max_workers=7,thread_name_prefix='lm-bank-fetch') as pool:
            jobs={p:pool.submit(read,p,1_000_000) for p in {**self.local_core(),**SHORTLIST_CORE}}
            core={p:code_digest(f.result()) for p,f in jobs.items()}
            self.scorer.profile(core)
            bank_file=pool.submit(read,'data/unified_bank.json',32_000_000)
            detector_file=pool.submit(read,'data/shared_detector.bin',MAX_BINARY)
            raw,binary=bank_file.result(),detector_file.result()
        bank=bundle(json.loads(raw),binary)
        version={'source':'lm-detector','commit':commit,'repository':'https://github.com/'+REPOSITORY,
            'license':'MIT','bankSha256':hashlib.sha256(raw).hexdigest(),
            'detectorSha256':hashlib.sha256(binary).hexdigest(),'code_sha256':core}
        return bank,version,core

    def validate(self,bank,core):
        self.scorer.verify(bank,core)

    def is_current(self,bank,provenance):
        return super().is_current(bank,provenance) and provenance['code_sha256']==self.scorer.provenance['code_sha256']
