import collections,json,math,sqlite3,threading,time,uuid
from pathlib import Path
from statistics import median
from .domain import classify,reliable_prediction

DEFAULTS={'auto_enabled':True,'interval_minutes':30,'provider_schedules':{},'parallel_targets':2,'bank_auto':{},'sound_enabled':True}

def performance_values(value):
    """Keep only measured, JSON-safe fields. Missing metrics are not zeroes."""
    if not isinstance(value,dict):return None
    def metric(key):
        v=value.get(key)
        if type(v) in (int,float) and 0<=v<math.inf:return v
    ttft=metric('ttft_ms');speed=metric('tokens_per_second')
    if ttft is None and speed is None:return None
    return {'ttft_ms':ttft,'tokens_per_second':speed,'estimated':value.get('estimated') is True}


def round_performance(samples):
    if not samples:return None
    def middle(key):
        values=[s[key] for s in samples if s[key] is not None]
        return median(values) if values else None
    return {'ttft_ms':middle('ttft_ms'),'tokens_per_second':middle('tokens_per_second'),
            'estimated':any(s['estimated'] and s['tokens_per_second'] is not None for s in samples),
            'samples':len(samples)}


class Store:
    def __init__(self,path,candidates=None):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
        self.candidates=set(candidates or []);self.lock=threading.RLock();self.version=0
        self.db=sqlite3.connect(self.path,check_same_thread=False)
        self.db.row_factory=sqlite3.Row
        self.db.executescript('''
        PRAGMA journal_mode=WAL;
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS targets(
          id TEXT PRIMARY KEY,provider_id TEXT NOT NULL,provider_name TEXT NOT NULL,
          model TEXT NOT NULL,expected_model TEXT NOT NULL,enabled INTEGER NOT NULL,
          effort TEXT NOT NULL,created_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS runs(
          id TEXT PRIMARY KEY,target_id TEXT NOT NULL REFERENCES targets(id),source TEXT NOT NULL,
          state TEXT NOT NULL,signal TEXT,started_at REAL NOT NULL,finished_at REAL,
          elapsed REAL,progress INTEGER NOT NULL DEFAULT 0,score_json TEXT,error TEXT,
          import_key TEXT UNIQUE);
        CREATE UNIQUE INDEX IF NOT EXISTS one_active_target ON runs(target_id)
          WHERE state IN ('running','queued');
        CREATE INDEX IF NOT EXISTS run_history ON runs(target_id,finished_at DESC);
        CREATE INDEX IF NOT EXISTS automatic_history ON runs(target_id,started_at DESC) WHERE source='automatic';
        CREATE INDEX IF NOT EXISTS temporary_history ON runs(started_at DESC,id DESC) WHERE source='temporary';
        CREATE TABLE IF NOT EXISTS adaptive_state(
          target_id TEXT PRIMARY KEY REFERENCES targets(id),bank_commit TEXT,
          probe_context_json TEXT,streak INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS probes(
          id INTEGER PRIMARY KEY,run_id TEXT NOT NULL REFERENCES runs(id),ordinal INTEGER NOT NULL,
          expected_count INTEGER,prompt TEXT,text TEXT,parsed_count INTEGER,valid INTEGER,
          elapsed REAL,error TEXT,usage_json TEXT,UNIQUE(run_id,ordinal));
        CREATE TABLE IF NOT EXISTS events(
          id INTEGER PRIMARY KEY,target_id TEXT NOT NULL REFERENCES targets(id),run_id TEXT,
          kind TEXT NOT NULL,created_at REAL NOT NULL,message TEXT NOT NULL);
        ''')
        # Migrate existing local history without replacing it.
        for table,columns in {
            'targets':{'config_revision':'INTEGER NOT NULL DEFAULT 1','fingerprint_source':"TEXT NOT NULL DEFAULT 'modeltrace'",'auto_enabled':'INTEGER NOT NULL DEFAULT 1'},
            'runs':{'expected_model':'TEXT','effort':'TEXT','config_revision':'INTEGER NOT NULL DEFAULT 1','recovered_at':'REAL','fingerprint_source':"TEXT NOT NULL DEFAULT 'modeltrace'",'probe_context_json':'TEXT','never_started':'INTEGER NOT NULL DEFAULT 0','performance_json':'TEXT'},
            'probes':{'performance_json':'TEXT'},
            'events':{'config_revision':'INTEGER NOT NULL DEFAULT 1'},
        }.items():
            existing={r['name'] for r in self.db.execute('PRAGMA table_info('+table+')')}
            for name,kind in columns.items():
                if name not in existing:self.db.execute('ALTER TABLE '+table+' ADD COLUMN '+name+' '+kind)
        self.db.execute('''UPDATE runs SET expected_model=(SELECT expected_model FROM targets WHERE targets.id=runs.target_id),
            effort=(SELECT effort FROM targets WHERE targets.id=runs.target_id) WHERE expected_model IS NULL''')
        self.db.execute("UPDATE runs SET never_started=1 WHERE source='automatic' AND state='queued'")
        self.db.execute("""UPDATE adaptive_state SET streak=0 WHERE target_id IN
            (SELECT target_id FROM runs WHERE source='automatic' AND state='running')""")
        self.db.execute("UPDATE runs SET state='interrupted',signal='interrupted',recovered_at=?,error='本机服务已重启，上次检测未完成' WHERE state IN ('running','queued')",(time.time(),))
        self.db.commit()

    def close(self):
        with self.lock:self.db.close()

    def settings(self):
        with self.lock:
            return {**DEFAULTS,**{r['key']:json.loads(r['value']) for r in self.db.execute('SELECT * FROM settings')}}

    def _write_settings(self,values):
        for key,value in values.items():
            self.db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',(key,json.dumps(value)))
        if 'provider_schedules' in values:
            rows=self.db.execute('SELECT a.target_id,t.provider_id,a.streak FROM adaptive_state a JOIN targets t ON t.id=a.target_id').fetchall()
            for row in rows:
                policy=values['provider_schedules'].get(row['provider_id'],{}).get('adaptive')
                if not policy or row['streak']>=policy['recovery_count']:
                    self.db.execute('DELETE FROM adaptive_state WHERE target_id=?',(row['target_id'],))

    def set_settings(self,values):
        with self.lock,self.db:
            self._write_settings(values)
            self.version+=1
        return self.settings()

    @staticmethod
    def target_id(provider_id,model):return provider_id+'::'+model

    def upsert_target(self,item):
        target_id=item.get('id') or self.target_id(item['provider_id'],item['model'])
        with self.lock,self.db:
            old=self.db.execute('SELECT * FROM targets WHERE id=?',(target_id,)).fetchone()
            data={**(dict(old) if old else {}),**item,'id':target_id}
            data.setdefault('expected_model',data['model']);data.setdefault('enabled',True);data.setdefault('effort','xhigh');data.setdefault('created_at',time.time())
            data.setdefault('fingerprint_source','modeltrace');data.setdefault('auto_enabled',True)
            data['config_revision']=(old['config_revision']+int(any(data[k]!=old[k] for k in ['expected_model','effort','fingerprint_source']))) if old else 1
            if old and data['config_revision']!=old['config_revision']:
                self.db.execute('DELETE FROM adaptive_state WHERE target_id=?',(target_id,))
            self.db.execute('''INSERT INTO targets(id,provider_id,provider_name,model,expected_model,enabled,effort,created_at,config_revision,fingerprint_source,auto_enabled)
            VALUES (:id,:provider_id,:provider_name,:model,:expected_model,:enabled,:effort,:created_at,:config_revision,:fingerprint_source,:auto_enabled)
            ON CONFLICT(id) DO UPDATE SET expected_model=excluded.expected_model,enabled=excluded.enabled,effort=excluded.effort,provider_name=excluded.provider_name,config_revision=excluded.config_revision,fingerprint_source=excluded.fingerprint_source,auto_enabled=excluded.auto_enabled''',data)
            self.version+=1
            data['enabled']=bool(data['enabled']);data['auto_enabled']=bool(data['auto_enabled'])
            return data

    def get_target(self,target_id):
        with self.lock:
            row=self.db.execute('SELECT * FROM targets WHERE id=?',(target_id,)).fetchone()
            if row is None:raise KeyError('监控目标不存在')
            out=dict(row);out['enabled']=bool(out['enabled']);out['auto_enabled']=bool(out['auto_enabled']);return out

    def save_automation(self,selected,new_targets,settings):
        """One transaction, including new catalog routes, flags and schedule settings."""
        with self.lock,self.db:
            for t in new_targets:
                self.db.execute('''INSERT INTO targets(id,provider_id,provider_name,model,expected_model,
                    enabled,effort,created_at,config_revision,fingerprint_source,auto_enabled)
                    VALUES (:id,:provider_id,:provider_name,:model,:expected_model,1,:effort,:created_at,1,:fingerprint_source,0)''',t)
            self.db.execute('UPDATE targets SET auto_enabled=0')
            self.db.executemany('UPDATE targets SET auto_enabled=1,enabled=1 WHERE id=?',[(key,) for key in selected])
            # A saved selection (even empty) supersedes first-launch defaults.
            self._write_settings({**settings,'magpie_migrated':True})
            self.version+=1
        return self.settings()

    def begin_run(self,target_id,source,started_at=None,probe_context=None):
        with self.lock,self.db:
            target=self.get_target(target_id)
            run_id=uuid.uuid4().hex;stamp=time.time() if started_at is None else started_at
            try:self.db.execute("INSERT INTO runs(id,target_id,source,state,started_at,expected_model,effort,config_revision,fingerprint_source,probe_context_json) VALUES (?,?,?,'queued',?,?,?,?,?,?)",(run_id,target_id,source,stamp,target['expected_model'],target['effort'],target['config_revision'],target['fingerprint_source'],json.dumps(probe_context) if probe_context is not None else None))
            except sqlite3.IntegrityError as exc:raise ValueError('此模型已有正在进行的检测') from exc
            self.version+=1
            return self.run_detail(run_id)

    def mark_running(self,run_id):
        with self.lock,self.db:
            self.db.execute("UPDATE runs SET state='running' WHERE id=? AND state='queued'",(run_id,));self.version+=1

    def add_probe(self,run_id,probe):
        with self.lock,self.db:
            data={'run_id':run_id,'expected_count':0,'prompt':'','text':'','parsed_count':0,'valid':False,'elapsed':0,'error':None,**probe}
            data['usage_json']=json.dumps(data.get('usage') or {})
            performance=performance_values(data.get('performance'))
            data['performance_json']=json.dumps(performance) if performance else None
            self.db.execute('''INSERT OR REPLACE INTO probes(run_id,ordinal,expected_count,prompt,text,parsed_count,valid,elapsed,error,usage_json,performance_json)
            VALUES (:run_id,:ordinal,:expected_count,:prompt,:text,:parsed_count,:valid,:elapsed,:error,:usage_json,:performance_json)''',data)
            # Recompute over at most three saved probes once per completed sample.
            # A repeated ordinal must replace its prior contribution, not count twice.
            rows=self.db.execute('SELECT performance_json FROM probes WHERE run_id=?',(run_id,)).fetchall()
            summary=round_performance([json.loads(r[0]) for r in rows if r[0]])
            self.db.execute('UPDATE runs SET progress=?,performance_json=? WHERE id=?',
                            (len(rows),json.dumps(summary) if summary else None,run_id))
            self.version+=1

    def finish_run(self,run_id,state,result=None,error=None,finished_at=None):
        with self.lock,self.db:
            row=self.db.execute('SELECT * FROM runs WHERE id=?',(run_id,)).fetchone()
            if row is None:raise KeyError('检测记录不存在')
            target=self.get_target(row['target_id']);stamp=time.time() if finished_at is None else finished_at
            if state=='interrupted' and row['source']=='automatic' and row['state']=='queued':
                # Preserve the job receipt without counting an unsent job as an observation.
                self.db.execute("UPDATE runs SET state='interrupted',signal='interrupted',never_started=1,finished_at=?,error=? WHERE id=?",(stamp,error,run_id))
                self.version+=1
                return
            signal=classify(result,row['expected_model'],set(result.get('bank_models',self.candidates))) if state=='complete' else state
            self.db.execute('UPDATE runs SET state=?,signal=?,finished_at=?,elapsed=?,score_json=?,error=? WHERE id=?',
                (state,signal,stamp,max(0,stamp-row['started_at']),json.dumps(result) if result else None,error,run_id))
            policy=self.settings()['provider_schedules'].get(target['provider_id'],{}).get('adaptive')
            if policy and row['source']=='automatic' and row['config_revision']==target['config_revision']:
                accelerated=self._advance_policy(row,signal,result,policy)
                if state=='complete' and not (accelerated and signal=='consistent'):
                    self._record_signal_event(target,run_id,signal,stamp,row['config_revision'],automatic=True)
            elif not policy and state=='complete':
                self._record_signal_event(target,run_id,signal,stamp,row['config_revision'])
            self.version+=1

    def _streak(self,key,commit,context):
        # A row, including a zero streak, means this route is being rechecked.
        row=self.db.execute('SELECT * FROM adaptive_state WHERE target_id=?',(key,)).fetchone()
        if row is None:return None
        if commit and row['bank_commit'] and row['bank_commit']!=commit:return None
        if context is not None and json.loads(row['probe_context_json'] or 'null')!=context:return None
        return row['streak']

    def last_attempt(self,key):
        with self.lock:
            return self._run(self.db.execute('''SELECT * FROM runs WHERE target_id=? AND never_started=0
                AND state NOT IN ('running','queued') ORDER BY started_at DESC LIMIT 1''',(key,)).fetchone())

    def adaptive_timer(self,key,commit,context):
        with self.lock:
            latest=self.db.execute('''SELECT COALESCE(finished_at,recovered_at,started_at) FROM runs
                WHERE target_id=? AND source='automatic' AND never_started=0 AND state NOT IN ('running','queued')
                ORDER BY started_at DESC LIMIT 1''',(key,)).fetchone()
            return self._streak(key,commit,context),latest[0] if latest else None

    def _advance_policy(self,run,signal,result,policy):
        key=run['target_id']
        commit=((result or {}).get('bank_version') or {}).get('commit')
        if signal=='mismatch':
            self.db.execute('INSERT OR REPLACE INTO adaptive_state(target_id,bank_commit,probe_context_json,streak) VALUES (?,?,?,0)',
                (key,commit,run['probe_context_json']))
            return True
        streak=self._streak(key,commit,json.loads(run['probe_context_json'] or 'null'))
        if streak is not None:
            streak=streak+1 if signal=='consistent' else 0
            if streak<policy['recovery_count']:
                self.db.execute('UPDATE adaptive_state SET streak=? WHERE target_id=?',(streak,key))
                return True
        self.db.execute('DELETE FROM adaptive_state WHERE target_id=?',(key,))
        return False

    def _record_signal_event(self,target,run_id,signal,stamp,revision,automatic=False):
        current=self.comparison_key(self.run_detail(run_id))
        latest=self.db.execute('SELECT e.kind,r.score_json,r.fingerprint_source,r.probe_context_json FROM events e LEFT JOIN runs r ON r.id=e.run_id WHERE e.target_id=? AND e.config_revision=? ORDER BY e.id DESC LIMIT 1',(target['id'],revision)).fetchone()
        event_bank=self.comparison_key(self._run(latest)) if latest else None
        active=latest and latest['kind']=='mismatch' and event_bank==current
        if signal=='mismatch' and not active:
            recent=self.db.execute("SELECT * FROM runs WHERE target_id=? AND config_revision=? AND state='complete' AND (?=0 OR source='automatic') ORDER BY finished_at DESC,id DESC LIMIT 2",(target['id'],revision,automatic)).fetchall()
            if len(recent)==2 and all(r['signal']=='mismatch' and self.comparison_key(self._run(r))==current for r in recent):
                self.db.execute('INSERT INTO events(target_id,run_id,kind,created_at,message,config_revision) VALUES (?,?,?,?,?,?)',(target['id'],run_id,'mismatch',stamp,target['model']+' 连续两轮指纹疑似不一致',revision))
        elif signal=='consistent' and active:
            self.db.execute('INSERT INTO events(target_id,run_id,kind,created_at,message,config_revision) VALUES (?,?,?,?,?,?)',(target['id'],run_id,'recovery',stamp,target['model']+' 指纹已恢复与预期一致',revision))

    @staticmethod
    def _run(row):
        if row is None:return None
        data=dict(row);data['result']=json.loads(data.pop('score_json') or 'null')
        data['probe_context']=json.loads(data.pop('probe_context_json',None) or 'null')
        performance=data.pop('performance_json',None)
        if performance:data['performance']=json.loads(performance)
        return data

    def history(self,target_id,limit=100,offset=0,days=None):
        with self.lock:
            since=time.time()-float(days)*86400 if days is not None else 0
            rows=self.db.execute('SELECT * FROM runs WHERE target_id=? AND never_started=0 AND started_at>=? ORDER BY started_at DESC,id DESC LIMIT ? OFFSET ?',
                (target_id,since,max(1,min(1000,int(limit))),max(0,int(offset)))).fetchall()
            return [self._run(r) for r in rows]

    def temporary_history(self,limit=100,offset=0):
        limit=max(1,min(1000,int(limit)));offset=max(0,int(offset))
        with self.lock:
            total=self.db.execute("SELECT COUNT(*) FROM runs WHERE source='temporary'").fetchone()[0]
            if offset>=total:return {'total':total,'items':[]}
            rows=self.db.execute('''SELECT r.id,r.target_id,t.provider_name,t.provider_id,t.model,
                r.state,r.signal,r.started_at,r.finished_at,r.progress,r.error,r.score_json,r.fingerprint_source,r.performance_json
                FROM runs r JOIN targets t ON t.id=r.target_id WHERE r.source='temporary'
                ORDER BY r.started_at DESC,r.id DESC LIMIT ? OFFSET ?''',(limit,offset)).fetchall()
        items=[]
        for row in rows:
            observation=self.observation(self._run(row))
            item={key:row[key] for key in ('id','target_id','provider_name','provider_id','model',
                'state','signal','started_at','finished_at','progress','error')}
            item.update(candidate=observation['candidate'],candidate_label=observation['candidate_label'] or observation['candidate'],
                        probability=observation['probability'],bank_source=observation['bank_source'])
            if 'performance' in observation:item['performance']=observation['performance']
            items.append(item)
        return {'total':total,'items':items}

    def history_summary(self,target_id,days=None):
        with self.lock:
            since=time.time()-float(days)*86400 if days is not None else 0
            row=self.db.execute("SELECT COUNT(*) AS total,COALESCE(SUM(state='complete'),0) AS complete,AVG(CASE WHEN state='complete' THEN elapsed END) AS average_elapsed FROM runs WHERE target_id=? AND never_started=0 AND started_at>=?",(target_id,since)).fetchone()
            return dict(row)

    @staticmethod
    def bank_key(run):
        bank=(run.get('result') or {}).get('bank_version') or {}
        source=bank.get('source') or run.get('fingerprint_source','modeltrace')
        return source,bank.get('commit') or ('6cd4a8ff0f3f4e49d6d6969dd2fbadfa1569fde2' if source=='modeltrace' else None)

    @staticmethod
    def comparison_key(run):
        return (*Store.bank_key(run),json.dumps(run.get('probe_context'),sort_keys=True))

    @staticmethod
    def observation(run):
        result=run.get('result') or {}
        source,commit=Store.bank_key(run)
        probability=result.get('probability')
        return {**{k:run.get(k) for k in ['id','state','signal','started_at','finished_at','config_revision']},
            **({'performance':run['performance']} if 'performance' in run else {}),
            'candidate':result.get('prediction'),'probability':probability,'bank_source':source,'probe_context':run.get('probe_context'),
            'candidate_label':result.get('prediction_name') if source=='lm-detector' and result.get('prediction') else result.get('prediction'),
            'bank_commit':commit if run['state']=='complete' else None,
            'reliable':run['state']=='complete' and reliable_prediction(result)}

    def timeline(self,target_id,days=7):
        with self.lock:
            days=max(1,min(30,float(days or 7)));since=time.time()-days*86400
            rows=self.db.execute('SELECT * FROM runs WHERE target_id=? AND never_started=0 AND started_at>=? ORDER BY started_at,id',(target_id,since)).fetchall()
            observations=[self.observation(self._run(r)) for r in rows]
            changes=[];previous=None;gaps=0
            for obs in observations:
                if previous and (obs['config_revision']!=previous['config_revision'] or obs['probe_context']!=previous['probe_context'] or obs['bank_source']!=previous['bank_source'] or (obs['bank_commit'] and obs['bank_commit']!=previous['bank_commit'])):previous=None;gaps=0
                if not obs['reliable']:
                    gaps+=1;continue
                if previous and previous['candidate']!=obs['candidate']:
                    changes.append({'run_id':obs['id'],'previous_run_id':previous['id'],'from_model':previous['candidate_label'] or previous['candidate'],
                        'to_model':obs['candidate_label'] or obs['candidate'],'at':obs['finished_at'],'previous_at':previous['finished_at'],
                        'probability':obs['probability'],'gap_count':gaps})
                previous=obs;gaps=0
            return {'observations':observations,'changes':list(reversed(changes)),
                'summary':{'changes':len(changes),'failed':sum(o['state'] in ['failed','interrupted','insufficient'] for o in observations),
                    'uncertain':sum(o['state']=='complete' and not o['reliable'] for o in observations)}}

    def run_detail(self,run_id):
        with self.lock:
            row=self.db.execute('SELECT * FROM runs WHERE id=?',(run_id,)).fetchone()
            if row is None:raise KeyError('检测记录不存在')
            data=self._run(row);data['probes']=[]
            for p in self.db.execute('SELECT * FROM probes WHERE run_id=? ORDER BY ordinal',(run_id,)):
                item=dict(p);item['usage']=json.loads(item.pop('usage_json') or '{}');item['valid']=bool(item['valid'])
                performance=item.pop('performance_json')
                if performance:item['performance']=json.loads(performance)
                data['probes'].append(item)
            return data

    def targets(self):
        with self.lock:
            out=[]
            for row in self.db.execute('SELECT * FROM targets ORDER BY created_at,id').fetchall():
                target=dict(row);target['enabled']=bool(target['enabled']);target['auto_enabled']=bool(target['auto_enabled']);history=self.history(target['id'],100)
                final=[r for r in history if r['state'] not in ['running','queued']]
                successful=[r for r in final if r['state']=='complete' and r['result']]
                recent=final[:20];counts=collections.Counter(r['result']['prediction'] for r in successful[:10])
                target.update({'latest':final[0] if final else None,'last_success':successful[0] if successful else None,
                    'recent_observations':[self.observation(r) for r in reversed(history[:24])],
                    'active_run':next((r for r in history if r['state'] in ['running','queued']),None),
                    'recent_mode':max(counts,key=counts.get) if counts else None,
                    'failure_rate':sum(r['state']!='complete' for r in recent)/len(recent) if recent else None,
                    'attempt_count':self.db.execute('SELECT COUNT(*) FROM runs WHERE target_id=? AND never_started=0',(target['id'],)).fetchone()[0]})
                out.append(target)
            return out

    def events(self):
        with self.lock:return [dict(r) for r in self.db.execute('SELECT * FROM events ORDER BY id DESC LIMIT 100')]

    def import_run(self,target_id,key,started_at,finished_at,result,probes):
        with self.lock,self.db:
            if self.db.execute('SELECT 1 FROM runs WHERE import_key=?',(key,)).fetchone():return False
            run=self.begin_run(target_id,'import',started_at)
            target=self.get_target(target_id)
            self.db.execute("UPDATE runs SET import_key=?,fingerprint_source='modeltrace',config_revision=1,expected_model=? WHERE id=?",(key,target['model'],run['id']))
            for probe in probes:self.add_probe(run['id'],probe)
            self.finish_run(run['id'],'complete',result,finished_at=finished_at)
            return True

    def export(self,target_id=None):
        with self.lock:
            targets=self.targets()
            if target_id:targets=[t for t in targets if t['id']==target_id]
            ids=[r['id'] for t in targets for r in self.db.execute('SELECT id FROM runs WHERE target_id=? ORDER BY started_at DESC,id DESC',(t['id'],))]
            return {'exported_at':time.time(),'targets':targets,'runs':[self.run_detail(run_id) for run_id in ids]}
