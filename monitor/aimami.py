import http.client,json,socket,time
from pathlib import Path

class TransportError(RuntimeError):pass

class Aimami:
    def __init__(self,home=None):self.home=Path(home) if home else Path.home()/'.codex'

    def _state(self):
        try:
            data=json.loads((self.home/'codexmate/relay/state.json').read_text('utf-8-sig'))
            if not isinstance(data,dict):raise ValueError()
            return data
        except (OSError,ValueError) as exc:raise TransportError('无法读取本机 Aimami 线路配置，请先启动并配置 Aimami') from exc

    def catalog(self):
        try:state=self._state()
        except TransportError as exc:return {'providers':[],'router_ready':False,'error':str(exc)}
        active=state.get('activeByIde',{}).get('codex',[]);providers=[]
        ready=bool(state.get('codexRouterEnabled') and state.get('proxy',{}).get('running'))
        if ready:
            port=state.get('proxy',{}).get('port')
            try:
                if type(port) is not int or not 1<=port<=65535:raise OSError()
                with socket.create_connection(('127.0.0.1',port),timeout=.3):pass
            except OSError:ready=False
        for p in state.get('providers',[]):
            models=[]
            for m in p.get('models',[]) or [{'model':p.get('model','')}]:
                model=m if isinstance(m,str) else m.get('model','')
                if model:models.append({'model':model,'family':'gpt' if model.lower().startswith('gpt') else 'claude' if 'claude' in model.lower() else 'other'})
            providers.append({'id':p['id'],'name':p.get('name',p['id']),'active':p['id'] in active and ready,'models':models})
        return {'providers':providers,'router_ready':ready,'error':None if ready else 'Aimami 智能路由尚未运行'}

    def request(self,target,prompt):
        state=self._state();catalog=self.catalog()
        provider=next((p for p in catalog['providers'] if p['id']==target['provider_id']),None)
        if not provider or not provider['active']:raise TransportError('所选 Aimami 线路未启用，未切换到其他线路')
        if target['model'] not in [m['model'] for m in provider['models']]:raise TransportError('所选模型已不在 Aimami 卡片中，请刷新目标目录')
        port=state.get('proxy',{}).get('port')
        if type(port) is not int or not 1<=port<=65535:raise TransportError('Aimami 本地代理端口无效')
        body={'model':target['provider_id']+'::'+target['model'],'input':[{'role':'user','content':prompt}],
            'stream':True,'reasoning':{'effort':target.get('effort','xhigh')},'max_output_tokens':8192}
        conn=http.client.HTTPConnection('127.0.0.1',port,timeout=240);start=time.monotonic()
        try:
            conn.request('POST','/codex/router/v1/responses',body=json.dumps(body),headers={
                'Authorization':'Bearer local-modeltrace-monitor','Content-Type':'application/json','Accept':'text/event-stream',
                'User-Agent':'Codex Desktop/0.164.0-alpha.11.1 (Windows 10.0.26300; x86_64) unknown (Codex Desktop; 26.1021.31345)'})
            response=conn.getresponse()
            if response.status!=200:raise TransportError('Aimami 请求失败：HTTP '+str(response.status))
            chunks=[];completed=False;usage={};reported=None
            for raw in response:
                if time.monotonic()-start>240:raise TransportError('探针超过四分钟，已停止等待')
                line=raw.decode('utf-8','replace').strip()
                if not line.startswith('data:'):continue
                payload=line[5:].strip()
                if payload=='[DONE]':break
                try:d=json.loads(payload)
                except ValueError:continue
                kind=d.get('type');result=d.get('response') or {}
                reported=result.get('model') or reported
                if kind=='response.output_text.delta':chunks.append(d.get('delta',''))
                if kind in ['response.incomplete','response.failed','error']:raise TransportError('上游未完整生成探针：'+kind)
                if kind=='response.completed':
                    completed=True;usage=result.get('usage') or {}
                    final=''.join(c.get('text','') for x in result.get('output',[]) if x.get('type')=='message' for c in x.get('content',[]) if c.get('type')=='output_text')
                    if final:chunks=[final]
                    break
            if not completed:raise TransportError('流式连接结束但探针未完成')
            return {'text':''.join(chunks),'usage':usage,'reported_model':reported,'elapsed':time.monotonic()-start}
        except (OSError,http.client.HTTPException) as exc:raise TransportError('无法完成 Aimami 请求，请检查代理、VPN 或上游可用性') from exc
        finally:conn.close()
