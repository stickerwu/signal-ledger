import argparse,hashlib,json,mimetypes,secrets,time,urllib.parse,threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from socketserver import TCPServer
from pathlib import Path
from .domain import BANK_NAMES,MAX_PARALLEL_TARGETS
from .targets import initial_options
from .protocols import EFFORTS
from .providers import ProviderError, ProviderRouter
from .automation import ScheduleConflict,merge_schedules,save_plan,validate_schedules

ROOT=Path(__file__).resolve().parents[1]
TEMPORARY_MAX_TARGETS=100

def settings_values(body):
    values={}
    if 'parallel_targets' in body:
        limit=body['parallel_targets']
        if type(limit) is not int or not 1<=limit<=MAX_PARALLEL_TARGETS:raise ValueError()
        values['parallel_targets']=limit
    if 'bank_auto' in body:
        flags=body['bank_auto']
        if not isinstance(flags,dict) or set(flags)-BANK_NAMES.keys() or any(type(v) is not bool for v in flags.values()):raise ValueError()
        values['bank_auto']=flags
    for key in ('auto_enabled','sound_enabled'):
        if key in body:
            if type(body[key]) is not bool:raise ValueError()
            values[key]=body[key]
    if 'interval_minutes' in body:
        if type(body['interval_minutes']) is not int or not 5<=body['interval_minutes']<=1440:raise ValueError()
        values['interval_minutes']=body['interval_minutes']
    return values

def plan_unchanged(engine,body):
    # Callers keep the scheduler lock from these comparisons through the write.
    settings=engine.store.settings()
    if 'expected_settings' in body:
        expected=body['expected_settings']
        if not isinstance(expected,dict) or settings_values(expected)!=expected:raise ValueError()
        for key,value in expected.items():
            if key=='bank_auto':
                if any(settings[key].get(bank,True)!=flag for bank,flag in value.items()):return False
            elif settings[key]!=value:return False
    if 'expected_schedules' in body:
        validate_schedules(body['expected_schedules'])
        if body['expected_schedules']!=settings['provider_schedules']:return False
    if 'expected_plan' not in body:return True
    ids=body['expected_plan']
    if not isinstance(ids,list) or any(not isinstance(i,str) for i in ids) or len(set(ids))!=len(ids):raise ValueError()
    settings={**settings,'auto_enabled':True}
    return set(ids)=={t['id'] for t in engine.store.targets() if engine.schedule(t,settings)[1]}

def target_unchanged(target,expected):
    if not isinstance(expected,dict) or set(expected)-{'enabled','effort','expected_model','fingerprint_source'}:raise ValueError()
    if 'enabled' in expected and type(expected['enabled']) is not bool:raise ValueError()
    if 'effort' in expected and expected['effort'] not in EFFORTS:raise ValueError()
    if 'expected_model' in expected and not isinstance(expected['expected_model'],str):raise ValueError()
    if 'fingerprint_source' in expected and expected['fingerprint_source'] not in BANK_NAMES:raise ValueError()
    return all(target[key]==value for key,value in expected.items())

class MonitorServer(ThreadingHTTPServer):
    daemon_threads=True
    allow_reuse_address=True
    def __init__(self,address,engine):
        if address[0]!='127.0.0.1':raise ValueError('This application only binds to 127.0.0.1')
        self.engine=engine;self.token=secrets.token_urlsafe(32)
        super().__init__(address,Handler)

    def server_bind(self):
        # The dashboard only accepts the numeric loopback address. HTTPServer's
        # reverse DNS lookup can block readiness when the computer is offline.
        TCPServer.server_bind(self)
        self.server_name,self.server_port=self.server_address

class Handler(BaseHTTPRequestHandler):
    server_version='ModelTraceLocal/1.0'
    def log_message(self,*args):pass
    def _send(self,status,data,content_type='application/json; charset=utf-8',attachment=False):
        if isinstance(data,(dict,list)):data=json.dumps(data,ensure_ascii=False).encode('utf-8')
        elif isinstance(data,str):data=data.encode('utf-8')
        self.send_response(status);self.send_header('Content-Type',content_type);self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'")
        if attachment:self.send_header('Content-Disposition','attachment; filename="modeltrace-history.json"')
        self.end_headers()
        try:self.wfile.write(data)
        except (BrokenPipeError,ConnectionResetError):pass
    def _guard(self,api=False):
        allowed={'127.0.0.1:'+str(self.server.server_port),'localhost:'+str(self.server.server_port)}
        if self.headers.get('Host') not in allowed:
            self._send(403,{'error':'仅允许本机访问'});return False
        if api:
            origins={'http://'+host for host in allowed};origin=self.headers.get('Origin')
            if (origin and origin not in origins) or self.headers.get('Sec-Fetch-Site')=='cross-site' or not secrets.compare_digest(self.headers.get('X-Monitor-Token',''),self.server.token):
                self._send(403,{'error':'请求来源或页面令牌无效，请从本机首页重新打开'});return False
        return True
    def do_GET(self):
        url=urllib.parse.urlsplit(self.path);path=url.path
        if not self._guard(path.startswith('/api/')):return
        engine=self.server.engine;store=engine.store;query=urllib.parse.parse_qs(url.query)
        try:
            if path=='/health':return self._send(200,{'service':'modeltrace-local','project_id':hashlib.sha256(str(ROOT.resolve()).encode()).hexdigest()[:16]})
            if path=='/api/state':return self._send(200,engine.snapshot())
            if path=='/api/catalog':return self._send(200,engine.adapter.catalog())
            if path=='/api/providers':
                if not isinstance(engine.adapter,ProviderRouter):return self._send(409,{'error':'当前运行模式不支持自定义供应商'})
                return self._send(200,engine.adapter.list_providers())
            if path=='/api/temporary/history':
                return self._send(200,store.temporary_history(query.get('limit',[100])[0],query.get('offset',[0])[0]))
            if path=='/api/history':
                target=query.get('target',[''])[0];store.get_target(target)
                days=query.get('days',[None])[0]
                return self._send(200,{'runs':store.history(target,query.get('limit',[100])[0],query.get('offset',[0])[0],days),'summary':store.history_summary(target,days),'timeline':store.timeline(target,days)})
            if path.startswith('/api/runs/'):return self._send(200,store.run_detail(urllib.parse.unquote(path[len('/api/runs/'):])) )
            if path=='/api/export':return self._send(200,store.export(query.get('target',[None])[0]),attachment=True)
            static={'/':'index.html','/app.js':'app.js','/style.css':'style.css','/redesign.css':'redesign.css','/favicon.svg':'favicon.svg'}
            if path.startswith('/assets/') and Path(path).name==path[len('/assets/'):] and Path(path).suffix in ('.js','.css'):
                static[path]='assets/'+Path(path).name
            if path.startswith('/icons/') and path.endswith('.svg') and Path(path).name==path[len('/icons/'):]:
                static[path]='icons/'+Path(path).name
            if path not in static:return self._send(404,{'error':'页面不存在'})
            file=ROOT/'web'/static[path]
            if not file.exists():return self._send(404,{'error':'页面文件尚未就绪'})
            data=file.read_bytes()
            if path=='/':data=data.replace(b'__PAGE_TOKEN__',self.server.token.encode())
            return self._send(200,data,mimetypes.guess_type(file)[0] or 'application/octet-stream')
        except ProviderError as exc:self._send(exc.status,{'error':str(exc)})
        except KeyError as exc:self._send(404,{'error':str(exc).strip("'")})
        except (ValueError,TypeError):self._send(400,{'error':'查询参数无效'})
        except Exception:self._send(500,{'error':'读取本地数据失败'})
    def do_POST(self):
        path=urllib.parse.urlsplit(self.path).path
        if not self._guard(True):return
        if self.headers.get_content_type()!='application/json':return self._send(415,{'error':'请使用 JSON 请求'})
        engine=self.server.engine;store=engine.store
        try:
            length=int(self.headers.get('Content-Length','0'))
            if not 0<length<=65536:return self._send(413,{'error':'请求长度无效'})
            body=json.loads(self.rfile.read(length))
            if not isinstance(body,dict):raise ValueError()
            if path in ('/api/providers','/api/providers/delete'):
                if not isinstance(engine.adapter,ProviderRouter):return self._send(409,{'error':'当前运行模式不支持自定义供应商'})
                with engine.lock:
                    result=engine.adapter.update_provider(store,body,delete=path.endswith('/delete'))
                return self._send(200,result)
            if path=='/api/bank/check':
                source=body.get('source','all')
                if source!='all' and source not in engine.updaters:raise ValueError()
                for key,updater in engine.updaters.items():
                    if source in ('all',key):threading.Thread(target=updater.check,daemon=True).start()
                return self._send(202,{'message':'已开始检查 GitHub 指纹库'})
            if path=='/api/bank/rollback':
                source=body.get('source','modeltrace')
                if source not in engine.updaters:raise ValueError()
                return self._send(200,engine.updaters[source].rollback())
            if path=='/api/run':
                key=body.get('target_id')
                started=[];skipped=[]
                with engine.lock:
                    if engine.updating():return self._send(409,{'error':'正在准备应用更新，请稍后再试'})
                    if key=='temporary':
                        ids=body.get('target_ids')
                        if (not isinstance(ids,list) or not ids or len(ids)>TEMPORARY_MAX_TARGETS or
                            any(not isinstance(i,str) or not i for i in ids) or len(set(ids))!=len(ids)):
                            raise ValueError()
                        catalog=engine.adapter.catalog()
                        available={}
                        if catalog.get('router_ready',True):
                            for provider in catalog.get('providers',[]):
                                if not provider.get('active'):continue
                                for model in provider.get('models',[]):
                                    if isinstance(model,dict) and isinstance(model.get('model'),str):
                                        available[store.target_id(provider['id'],model['model'])]=(provider,model)
                        if set(ids)-set(available):
                            return self._send(409,{'error':'模型目录已变化，请刷新后重新选择临时检测线路'})
                        for target_id in ids:
                            provider,model=available[target_id]
                            target=store.get_target(target_id) if any(t['id']==target_id for t in store.targets()) else None
                            if target is None:
                                target=store.upsert_target({'provider_id':provider['id'],'provider_name':provider.get('name',provider['id']),
                                    'model':model['model'],'enabled':True,'auto_enabled':False,**initial_options(model,engine.scorers)})
                            try:started.append(engine.start(target['id'],'temporary'))
                            except ValueError:skipped.append(target['id'])
                        return self._send(202,{'started':started,'skipped':skipped})
                    if key in ('plan','all'):
                        # A manual round can run while scheduling is paused. Never expand
                        # a stale selection to include new routes or manual-only targets.
                        settings={**store.settings(),'auto_enabled':True}
                        available={store.target_id(p['id'],m['model']) for p in engine.adapter.catalog()['providers'] if p['active'] for m in p['models']}
                        targets=[t for t in store.targets() if t['id'] in available and engine.schedule(t,settings)[1]]
                        if key=='all' and 'target_ids' not in body:
                            return self._send(409,{'error':'请重新打开看板并核对检测范围'})
                        ids=body.get('target_ids')
                        if not isinstance(ids,list) or not ids or any(not isinstance(i,str) for i in ids) or len(set(ids))!=len(ids):raise ValueError()
                        if set(ids)!={t['id'] for t in targets}:
                            return self._send(409,{'error':'计划或可用线路已变更，请刷新后核对检测范围'})
                    else:targets=[store.get_target(key)]
                    for target in targets:
                        if not target['enabled']:continue
                        try:started.append(engine.start(target['id']))
                        except ValueError:skipped.append(target['id'])
                return self._send(202,{'started':started,'skipped':skipped})
            if path=='/api/automation':
                with engine.lock:
                    if not plan_unchanged(engine,body):return self._send(409,{'error':'其他页面已修改检测设置或计划，请撤销草稿后重新核对'})
                    result=save_plan(engine,body);engine._dispatch()
                return self._send(200,result)
            if path=='/api/settings':
                values=settings_values(body)
                with engine.lock:
                    if not plan_unchanged(engine,body):return self._send(409,{'error':'检测设置或计划已变更，请刷新后重新核对'})
                    previous=store.settings()
                    if 'provider_schedules' in body:
                        known={t['provider_id'] for t in store.targets()}
                        values['provider_schedules']=merge_schedules(body['provider_schedules'],known,previous['provider_schedules'])
                    prospective={**previous,**values}
                    if not previous['auto_enabled'] and prospective['auto_enabled'] and not any(
                        t['enabled'] and t.get('auto_enabled',True) and prospective['provider_schedules'].get(t['provider_id'],{}).get('auto_enabled',True)
                        for t in store.targets()):raise ValueError()
                    result=engine.set_settings(values)
                return self._send(200,result)
            if path=='/api/targets':
                providers=engine.adapter.catalog()['providers'];provider=next((p for p in providers if p['id']==body.get('provider_id')),None)
                model=body.get('model')
                if not provider or model not in [m['model'] for m in provider['models']]:raise ValueError()
                with engine.lock:
                    existing={t['id'] for t in store.targets()};key=store.target_id(provider['id'],model)
                    if key in existing:return self._send(409,{'error':'此线路和模型已经在监控列表中'})
                    metadata=next(m for m in provider['models'] if m['model']==model)
                    result=store.upsert_target({'provider_id':provider['id'],'provider_name':provider['name'],
                        'model':model,'enabled':True,'auto_enabled':False,**initial_options(metadata,engine.scorers)})
                return self._send(201,result)
            if path.startswith('/api/targets/'):
                with engine.lock:
                    key=urllib.parse.unquote(path[len('/api/targets/'):]);target=store.get_target(key)
                    if 'expected_target' in body and not target_unchanged(target,body['expected_target']):
                        return self._send(409,{'error':'其他页面已修改线路设置，请刷新后重新核对'})
                    if 'enabled' in body:
                        if type(body['enabled']) is not bool:raise ValueError()
                        if body['enabled'] and not target['enabled'] and not any(p['id']==target['provider_id'] and p['active'] and any(m['model']==target['model'] for m in p['models']) for p in engine.adapter.catalog()['providers']):
                            return self._send(409,{'error':'该线路当前不可用。旧线路记录可继续查看，请从模型目录添加可用目标。'})
                        target['enabled']=body['enabled']
                    if 'effort' in body:
                        if body['effort'] not in EFFORTS:raise ValueError()
                        target['effort']=body['effort']
                    if 'fingerprint_source' in body:
                        if body['fingerprint_source'] not in engine.scorers:raise ValueError()
                        target['fingerprint_source']=body['fingerprint_source']
                    if 'expected_model' in body or 'fingerprint_source' in body:
                        expected=body.get('expected_model',target['expected_model']) or target['model']
                        scorer=engine.scorers[target['fingerprint_source']]
                        if not isinstance(expected,str) or (expected!=target['model'] and getattr(scorer,'aliases',{}).get(expected,expected) not in scorer.candidates):raise ValueError()
                        target['expected_model']=expected
                    result=store.upsert_target(target);engine._dispatch()
                return self._send(200,result)
            self._send(404,{'error':'接口不存在'})
        except ProviderError as exc:self._send(exc.status,{'error':str(exc)})
        except ScheduleConflict:self._send(409,{'error':'该渠道已开启动态检测，请刷新后核对检测策略'})
        except KeyError:self._send(404,{'error':'监控目标不存在'})
        except (ValueError,TypeError,json.JSONDecodeError):self._send(400,{'error':'设置参数无效'})
        except Exception:self._send(500,{'error':'操作未完成，请刷新页面核对当前状态'})
