import collections,concurrent.futures,math,threading,time
from contextlib import nullcontext
from vendor.challenges import generate_challenges,parse_numbers
from .domain import BANK_NAMES,MAX_PARALLEL_TARGETS,SIGNAL_LABELS
from .store import performance_values

class Engine:
    @staticmethod
    def schedule(target,settings):
        channel=settings.get('provider_schedules',{}).get(target['provider_id'],{})
        return (channel.get('interval_minutes') or settings['interval_minutes'],
            bool(settings['auto_enabled'] and target['enabled'] and target.get('auto_enabled',True) and channel.get('auto_enabled',True)))
    def __init__(self,store,adapter,scorer,lm_scorer=None):
        self.store=store;self.adapter=adapter;self.scorer=scorer
        self.scorers={'modeltrace':scorer}
        if lm_scorer:self.scorers['lm-detector']=lm_scorer
        self.updaters={}
        self.pool=concurrent.futures.ThreadPoolExecutor(max_workers=MAX_PARALLEL_TARGETS,thread_name_prefix='probe')
        self.stop_event=threading.Event();self.lock=threading.RLock();self.futures={};self.pending=collections.deque();self.thread=None
        self._streams={};self._stream_lock=threading.Lock()
        self._update_until=0
    def prepare_update(self):
        # Reserve an idle scheduler until the desktop host closes stdin. A lost
        # reply must not leave a running dashboard paused indefinitely.
        with self.lock:
            if self.futures or self.pending or self.stop_event.is_set():return False
            self._update_until=time.monotonic()+10
            return True
    def updating(self):
        return time.monotonic()<self._update_until
    def set_settings(self,values):
        with self.lock:
            if 'bank_auto' in values:values={**values,'bank_auto':{**self.store.settings()['bank_auto'],**values['bank_auto']}}
            settings=self.store.set_settings(values)
            self._dispatch()
            return settings
    def _still_due(self,queued,settings):
        current=self.store.get_target(queued['id'])
        if current['config_revision']!=queued['config_revision'] or not self.schedule(current,settings)[1]:return False
        context=self.adapter.probe_context(current) if hasattr(self.adapter,'probe_context') else None
        current['latest']=self.store.last_attempt(current['id'])
        now=time.time()
        self._timing(current,settings,now,self.scorers[current['fingerprint_source']].provenance,context)
        return current['next_at']<=now

    def _dispatch(self):
        settings=self.store.settings();limit=settings['parallel_targets']
        if self.pending:
            kept=collections.deque()
            for target,run_id,source in self.pending:
                if source=='automatic' and not self._still_due(target,settings):
                    self.store.finish_run(run_id,'interrupted',error='计划已暂停或尚未到期，取消排队')
                else:kept.append((target,run_id,source))
            self.pending=kept
        while self.pending and not self.stop_event.is_set() and len(self.futures)<limit:
            target,run_id,source=self.pending.popleft()
            future=self.pool.submit(self._work,target,run_id,source)
            self.futures[run_id]=future
            future.add_done_callback(lambda f,key=run_id:self._forget(key,f))
    def start(self,target_id,source='manual'):
        with self.lock:
            if self.stop_event.is_set():raise ValueError('本机服务正在停止')
            if self.updating():raise ValueError('正在准备应用更新')
            target=self.store.get_target(target_id)
            if not target['enabled'] and source!='temporary':raise ValueError('此目标已暂停，请先启用')
            if source=='automatic' and not self.schedule(target,self.store.settings())[1]:
                raise ValueError('自动检测已暂停')
            context=self.adapter.probe_context(target) if hasattr(self.adapter,'probe_context') else None
            run=self.store.begin_run(target_id,source,probe_context=context)
            target.update({k:run[k] for k in ['expected_model','effort','config_revision','fingerprint_source']})
            target['_probe_context']=run['probe_context']
            self.pending.append((target,run['id'],source));self._dispatch()
            return run
    def _forget(self,key,future):
        with self.lock:
            if future.cancelled():self.store.finish_run(key,'interrupted',error='服务停止，排队检测已取消')
            self.futures.pop(key,None)
            self._dispatch()
    def _request(self,target,run_id,prompt):
        # Capture a fresh holder per probe so a late callback cannot change the
        # next probe, even within the same run. Live samples never touch SQLite.
        # Mask the saved round median until this request receives its own first text.
        current={'performance':None}
        def progress(value):
            metrics=performance_values(value)
            if metrics and not self.stop_event.is_set():
                with self._stream_lock:current['performance']={**metrics,'live':True}
        with self._stream_lock:self._streams[run_id]=current
        try:
            return self.adapter.request({**target,'_on_performance':progress},prompt)
        finally:
            with self._stream_lock:self._streams.pop(run_id,None)

    def _work(self,target,run_id,source):
        outputs=[];network_errors=[]
        try:
            scorer=self.scorers[target['fingerprint_source']]
            if hasattr(scorer,'for_run'):scorer=scorer.for_run()
            with self.lock:
                current=self.store.get_target(target['id'])
                if self.stop_event.is_set() or (not current['enabled'] and source!='temporary'):
                    self.store.finish_run(run_id,'interrupted',error='服务停止或目标已暂停，检测未开始');return
                if source=='automatic' and not self._still_due(target,self.store.settings()):
                    self.store.finish_run(run_id,'interrupted',error='计划已暂停或尚未到期，取消排队');return
                self.store.mark_running(run_id)
            challenges=scorer.challenges() if hasattr(scorer,'challenges') else generate_challenges(3)
            for ordinal,challenge in enumerate(challenges,1):
                if self.stop_event.is_set():
                    self.store.finish_run(run_id,'interrupted',error='服务停止，检测未完成');return
                start=time.monotonic()
                probe={'ordinal':ordinal,'expected_count':challenge['expected_count'],'prompt':challenge['prompt']}
                try:
                    result=self._request(target,run_id,challenge['prompt']);count=len(parse_numbers(result['text']))
                    valid=count>=max(80,math.ceil(challenge['expected_count']*.55))
                    probe.update(result);probe.update({'parsed_count':count,'valid':valid,'error':None if valid else '完整输出中的有效数字不足'})
                    if valid:outputs.append({'text':result['text'],'expected_count':challenge['expected_count']})
                except Exception as exc:
                    message=str(exc) if exc.__class__.__name__=='TransportError' else '探针请求失败，请检查本地路由和网络状态'
                    network_errors.append(message);probe.update({'error':message,'elapsed':time.monotonic()-start,'valid':False})
                self.store.add_probe(run_id,probe)
                if self.stop_event.is_set():
                    self.store.finish_run(run_id,'interrupted',error='服务停止，检测未完成');return
                if network_errors and not outputs:break
            if len(outputs)!=3:
                state='failed' if not outputs and network_errors else 'insufficient'
                self.store.finish_run(run_id,state,error=network_errors[0] if network_errors else '本轮未取得三份有效回答');return
            result=scorer.score(outputs)
            self.store.finish_run(run_id,'complete',result)
        except Exception:
            self.store.finish_run(run_id,'failed',error='本地评分或记录失败，请检查 Python、Node.js 和数据目录')
    def _timing(self,target,settings,now,bank,context):
        interval,automatic=self.schedule(target,settings)
        policy=settings['provider_schedules'].get(target['provider_id'],{}).get('adaptive')
        latest=target['latest']
        last=(latest['finished_at'] or latest['recovered_at'] or latest['started_at']) if latest else None
        status=None
        if policy:
            streak,last_auto=self.store.adaptive_timer(target['id'],bank.get('commit'),context)
            status={**policy,'normal_minutes':interval,'accelerated':streak is not None,'streak':streak or 0}
            if streak is not None:interval=policy['alert_minutes']
            if last_auto is not None:last=last_auto
        due=last+interval*60 if last is not None else now
        target.update(interval_minutes=interval,auto_scheduled=automatic,adaptive_status=status,
                      next_at=due if automatic else None)

    def tick(self,now=None):
        with self.lock:
            if self.stop_event.is_set() or self.updating():return
            if hasattr(self.adapter,'sync_targets'):self.adapter.sync_targets(self.store)
            settings=self.store.settings()
            if not settings['auto_enabled']:return
            now=time.time() if now is None else now
            for target in self.store.targets():
                if target['active_run'] or not self.schedule(target,settings)[1]:continue
                context=self.adapter.probe_context(target) if hasattr(self.adapter,'probe_context') else None
                self._timing(target,settings,now,self.scorers[target['fingerprint_source']].provenance,context)
                if target['next_at']<=now:
                    try:self.start(target['id'],'automatic')
                    except ValueError:pass
    def start_scheduler(self):
        if self.thread:return
        def loop():
            while not self.stop_event.wait(3):
                try:self.tick()
                except Exception:pass
        self.thread=threading.Thread(target=loop,daemon=True,name='monitor-scheduler');self.thread.start()
    def snapshot(self):
        with self.store.lock:
            settings=self.store.settings();targets=self.store.targets();version=self.store.version
            with self._stream_lock:
                for target in targets:
                    active=target['active_run']
                    if active:active.update(self._streams.get(active['id'],{}))
        counts={};now=time.time()
        catalog=self.adapter.catalog();names={p['id']:p['name'] for p in catalog['providers']}
        banks={}
        for key,scorer in self.scorers.items():
            with getattr(scorer,'lock',nullcontext()):
                banks[key]={'id':key,'name':BANK_NAMES[key],'models':sorted(scorer.candidates),**scorer.provenance,
                    'model_labels':getattr(scorer,'model_labels',{}),'aliases':getattr(scorer,'aliases',{})}
            banks[key]['update']=self.updaters[key].snapshot() if key in self.updaters else {}
        for target in targets:
            target['provider_name']=names.get(target['provider_id'],target['provider_name'])
            latest=target['latest'];success=target['last_success']
            bank=banks[target['fingerprint_source']];expected=target['expected_model']
            signal=latest['signal'] if latest else 'pending'
            if latest and (latest['config_revision']!=target['config_revision'] or latest['fingerprint_source']!=target['fingerprint_source']):signal='pending'
            latest_version=((latest or {}).get('result') or {}).get('bank_version') or {}
            if latest_version.get('commit') and latest_version['commit']!=bank.get('commit'):signal='pending'
            context=self.adapter.probe_context(target) if hasattr(self.adapter,'probe_context') else None
            target['probe_context']=context
            self._timing(target,settings,now,bank,context)
            if latest and context is not None and context!=latest.get('probe_context'):signal='pending'
            if success and now-success['finished_at']>target['interval_minutes']*120 and signal in ['consistent','mismatch','unlisted','uncertain']:
                signal='stale'
            resolved=bank['aliases'].get(expected,expected)
            group=bank['model_labels'].get(resolved) if resolved in bank['aliases'].values() else None
            target['expected_group']=group
            target['signal']=signal;target['signal_label']='与预期分组一致' if signal=='consistent' and group else SIGNAL_LABELS.get(signal,signal)
            target['expected_enrolled']=resolved in bank['models']
            target['manual_expectation']=target['expected_model']!=target['model']
            if target['enabled']:counts[signal]=counts.get(signal,0)+1
        return {'version':version,'now':now,'settings':settings,'targets':targets,'counts':counts,'events':self.store.events(),
            'catalog':catalog,'bank':banks['modeltrace'],'banks':banks,
            'running_count':sum(bool(t['active_run']) for t in targets),
            'executing_count':sum((t['active_run'] or {}).get('state')=='running' for t in targets),
            'queued_count':sum((t['active_run'] or {}).get('state')=='queued' for t in targets),'enabled_count':sum(t['enabled'] for t in targets)}
    def close(self):
        with self.lock:
            self.stop_event.set()
            while self.pending:
                _,run_id,_=self.pending.popleft()
                self.store.finish_run(run_id,'interrupted',error='服务停止，排队检测已取消')
        for updater in self.updaters.values():updater.close()
        if self.thread:self.thread.join(timeout=4)
        self.pool.shutdown(wait=True,cancel_futures=True)
