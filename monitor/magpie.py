"""Use Magpie's live catalog and protocol-specific loopback API."""
import http.client,json,socket,threading,time
from .aimami import TransportError
from .protocols import ENDPOINTS,request_body,read_stream,supported_effort


class _ProbeSocket(socket.socket):
    """Check for application exit without timing out a buffered HTTP reader."""
    def __init__(self,sock,stop):
        super().__init__(fileno=sock.detach())
        self.stop=stop
        self.settimeout(3)

    def recv_into(self,*args,**kwargs):
        if self.gettimeout()!=.5:self.settimeout(.5)
        until=time.monotonic()+240
        while not self.stop.is_set():
            try:return super().recv_into(*args,**kwargs)
            except TimeoutError:
                if time.monotonic()>=until:raise
        raise OSError('Monitor closed')

def provider_label(model,slug):
    # Magpie's public catalog labels are "display_name · supplier". Only the
    # display string changes; all requests and stored keys use the route slug.
    label=model.get('magpie_label');name=model.get('display_name')
    if isinstance(label,str) and isinstance(name,str) and name and label.startswith(name+' · '):
        suffix=label[len(name)+3:].strip()
        if 0<len(suffix)<=80 and suffix.isprintable() and all(c.isalnum() or c in ' ._()-（）' for c in suffix):
            return suffix
    return slug

class Magpie:
    def __init__(self,port=3425):
        if type(port) is not int or not 1<=port<=65535:raise ValueError('Magpie 端口无效')
        self.port=port;self.lock=threading.Lock();self.cached=None;self.cached_at=0
        self.closed=threading.Event()

    def close(self):
        self.closed.set()

    def sync_targets(self,store):bootstrap_magpie(store,self)

    def catalog(self):
        with self.lock:
            if self.cached is not None and time.monotonic()-self.cached_at<2:return self.cached
            conn=http.client.HTTPConnection('127.0.0.1',self.port,timeout=3)
            try:
                conn.request('GET','/v1/models',headers={'Accept':'application/json'})
                response=conn.getresponse()
                if response.status!=200:raise ValueError()
                data=json.loads(response.read(2_000_000));providers={}
                for m in data.get('data',[]):
                    route=m.get('id','');provider,sep,model=route.partition('/')
                    if not sep or not provider or not model:continue
                    native=m.get('native_endpoints') or []
                    protocol=next((kind for kind,path in ENDPOINTS.items() if path in native),None)
                    dynamic=provider in ('auto','group') or provider.startswith('group:')
                    if not protocol and provider=='auto':protocol='chat'
                    if not protocol:continue
                    key='magpie:'+provider
                    p=providers.setdefault(key,{'id':key,'name':provider+'（自动路由）' if dynamic else provider,
                        'active':True,'dynamic':dynamic,'models':[]})
                    if not dynamic and p['name']==provider:p['name']=provider_label(m,provider)
                    p['models'].append({'model':model,'route':route,'protocol':protocol,'endpoint':ENDPOINTS[protocol],
                        'efforts':m.get('reasoning_levels',[]),'family':'gpt' if model.startswith('gpt') else 'other'})
                result={'providers':list(providers.values()),'router_ready':True,'error':None,'adapter':'Magpie','endpoint':'127.0.0.1:'+str(self.port)}
            except (OSError,ValueError,TypeError,http.client.HTTPException):
                result={'providers':[],'router_ready':False,'error':'无法读取 Magpie 模型目录，请确认 Magpie 正在运行及本地端口','adapter':'Magpie','endpoint':'127.0.0.1:'+str(self.port)}
            finally:conn.close()
            self.cached=result;self.cached_at=time.monotonic();return result

    def model_info(self,target):
        catalog=self.catalog()
        provider=next((p for p in catalog['providers'] if p['id']==target['provider_id']),None)
        return next((m for m in provider['models'] if m['model']==target['model']),None) if provider else None

    def probe_context(self,target):
        model=self.model_info(target)
        if not model:return None
        return {'protocol':model['protocol'],'requested_effort':target.get('effort','xhigh'),
            'effective_effort':supported_effort(target.get('effort','xhigh'),model.get('efforts',[]))}

    def request(self,target,prompt):
        model=self.model_info(target)
        if not model:raise TransportError('Magpie 未提供所选线路，未发送请求；旧 Aimami 目标仅供查看历史')
        context={'protocol':model['protocol'],'requested_effort':target.get('effort','xhigh'),
            'effective_effort':supported_effort(target.get('effort','xhigh'),model.get('efforts',[]))}
        if target.get('_probe_context') is not None and target['_probe_context']!=context:
            raise TransportError('Magpie 的探针接口或推理档位已变化，本轮停止，请重新检测')
        body=request_body(model,prompt,target.get('effort','xhigh'))
        conn=http.client.HTTPConnection('127.0.0.1',self.port,timeout=3);start=time.monotonic()
        try:
            conn.connect();conn.sock=_ProbeSocket(conn.sock,self.closed)
            if self.closed.is_set():raise TransportError('服务已关闭，探针未发送')
            conn.request('POST',model['endpoint'],body=json.dumps(body),headers={
                'Content-Type':'application/json','Accept':'text/event-stream','User-Agent':'ModelTrace-Local/2.0'})
            response=conn.getresponse()
            if response.status!=200:raise TransportError('Magpie '+model['protocol']+' 请求失败：HTTP '+str(response.status))
            return {**read_stream(response,model['protocol'],start,target.get('_on_performance')),'request_context':context}
        except (OSError,http.client.HTTPException) as exc:raise TransportError('无法完成 Magpie 请求，请检查 Magpie、VPN 或上游可用性') from exc
        finally:conn.close()

def bootstrap_magpie(store,adapter):
    if store.settings().get('magpie_migrated'):return
    # Keep all previous targets and runs as a separate, paused archive.
    for target in store.targets():
        if not target['provider_id'].startswith('magpie:') and target['enabled']:
            store.upsert_target({**target,'enabled':False})
    provider=next((p for p in adapter.catalog()['providers'] if p['id']=='magpie:oneapi-res'),None)
    if not provider:return
    existing={t['id'] for t in store.targets()};added=0
    for m in provider['models']:
        if m['model'] not in ['gpt-6-astra','gpt-6.1-sol']:continue
        if store.target_id(provider['id'],m['model']) not in existing:
            store.upsert_target({'provider_id':provider['id'],'provider_name':provider['name'],'model':m['model']})
        added+=1
    if added==2:store.set_settings({'magpie_migrated':True})
