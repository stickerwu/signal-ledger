"""Explicit user-defined endpoints alongside Magpie's local catalog."""
import base64
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import ssl
import tempfile
import threading
import time
from urllib.parse import unquote, urlsplit
import uuid

from .aimami import TransportError
from .magpie import _ProbeSocket
from .protocols import ENDPOINTS, read_stream, request_body


class _TLSProbeSocket(_ProbeSocket, ssl.SSLSocket):
    """SSLContext creates this socket in place. The cancellable recv_into
    uses super() to read through TLS without detaching the encrypted socket.
    """


class ProviderError(Exception):
    """Only static, user-facing messages cross the local API boundary."""
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _base_url(raw):
    if not isinstance(raw, str) or not 1 <= len(raw) <= 1024:
        raise ProviderError('请填写供应商的 API 地址')
    raw = raw.strip()
    if any(c in raw for c in ('?', '#', '@', '\\')) or not re.fullmatch('[!-~]+', raw):
        raise ProviderError('地址不能包含账号、参数、片段或空白字符')
    try:
        parts = urlsplit(raw)
        host, port = parts.hostname, parts.port
        if not host or port == 0 or parts.netloc.endswith(':'):
            raise ValueError()
        try:
            addr = ipaddress.ip_address(host)
            local = addr.is_loopback
            if addr.version == 6:
                host = '[' + host + ']'
        except ValueError:
            if not re.fullmatch('[a-z0-9.-]+',host):
                raise ValueError() from None
            local = host == 'localhost'
        path = parts.path.rstrip('/')
        if '%' in parts.netloc or any(segment in ('.','..') for segment in unquote(path).split('/')):
            raise ValueError()
    except ValueError:
        raise ProviderError('API 地址无效，请检查主机名、端口和路径') from None
    if parts.scheme != 'https' and not (parts.scheme == 'http' and local):
        raise ProviderError('远程供应商须使用 HTTPS。仅本机回环地址允许 HTTP')
    if path.endswith(('/responses','/messages','/chat/completions')):
        raise ProviderError('请填写接口基础地址，去掉具体请求方法，例如 /responses')
    if not path.endswith('/v1'):
        path += '/v1'
    return f'{parts.scheme}://{host}' + (f':{port}' if port else '') + path


def _clean(body):
    name, protocol, models = (body.get(field) for field in ('name','protocol','models'))
    if not isinstance(name,str) or not name.isprintable() or not 1 <= len(name.strip()) <= 80:
        raise ProviderError('请填写 1 至 80 个字符的供应商名称')
    if not isinstance(protocol,str) or protocol not in ENDPOINTS:
        raise ProviderError('请选择 Responses、Chat Completions 或 Messages')
    if not isinstance(models,list) or not 1 <= len(models) <= 100:
        raise ProviderError('请填写 1 至 100 个模型 ID')
    if any(not isinstance(m,str) or not 1 <= len(m.strip()) <= 200 or not m.isprintable()
           or '::' in m or any(c.isspace() for c in m.strip()) for m in models):
        raise ProviderError('模型 ID 应为 1 至 200 个字符，不能包含空白或双冒号')
    return {'name':name.strip(),'base_url':_base_url(body.get('base_url')),'protocol':protocol,
            'models':list(dict.fromkeys(m.strip() for m in models))}


def _windows_key(value, decrypt=False):
    """Use the signed-in Windows user's DPAPI scope, independent of file inheritance."""
    import ctypes as ct
    from ctypes import wintypes as wt

    class Blob(ct.Structure):
        _fields_ = [('size', wt.DWORD), ('data', ct.c_void_p)]

    data = base64.b64decode(value, validate=True) if decrypt else value.encode('ascii')
    buffer = ct.create_string_buffer(data)
    inp, out = Blob(len(data),ct.addressof(buffer)), Blob()
    crypto = ct.WinDLL('crypt32',use_last_error=True)
    transform = crypto.CryptUnprotectData if decrypt else crypto.CryptProtectData
    transform.restype = wt.BOOL
    transform.argtypes = [ct.POINTER(Blob),ct.c_void_p,ct.c_void_p,ct.c_void_p,ct.c_void_p,wt.DWORD,ct.POINTER(Blob)]
    if not transform(ct.byref(inp),None,None,None,None,1,ct.byref(out)):
        raise OSError('Windows 用户密钥存储不可用')
    try:
        raw = ct.string_at(out.data,out.size)
        return (raw if decrypt else base64.b64encode(raw)).decode('ascii')
    finally:
        ct.windll.kernel32.LocalFree(ct.c_void_p(out.data))


def _key(value):
    if not isinstance(value,str) or not re.fullmatch('[!-~]{0,4096}',value):
        raise ProviderError('密钥不能包含空格、换行或非 ASCII 字符')
    return value


def _contains_key(key, value):
    # Avoid mistaking one-character local placeholders for normal text.
    return bool(key) and (key == value or (len(key) >= 6 and key in value))


def _model(row, name):
    protocol = row['protocol']
    return {'model':name, 'route':name,'protocol':protocol,'efforts':[],
            'endpoint':ENDPOINTS[protocol], 'family':'gpt' if name.startswith('gpt') else 'other'}


def _context(row, target):
    return {'protocol':row['protocol'],'requested_effort':target.get('effort','xhigh'),
            'effective_effort':None,'connection_revision':row['revision']}


class ProviderRouter:
    def __init__(self, magpie, data_dir):
        self.magpie = magpie
        self.port = magpie.port
        self.path = Path(data_dir) / 'providers.local.json'
        self.lock = threading.RLock()
        self.closed = threading.Event()
        self.load_failed = False
        self.rows = {}
        try:
            if self.path.exists():
                self.rows = self._load()
        except (ProviderError, OSError, ValueError, TypeError, KeyError):
            # Preserve the original file if unreadable and keep Magpie available.
            self.load_failed = True

    def _load(self):
        rows = {}
        data = json.loads(self.path.read_text(encoding='utf-8'))
        if not isinstance(data,list):
            raise ValueError()
        for entry in data:
            if not isinstance(entry,dict) or not re.fullmatch('custom:[a-f0-9]{32}',entry['id']):
                raise ValueError()
            if entry['id'] in rows or not re.fullmatch('[a-f0-9]{32}',entry['revision']):
                raise ValueError()
            key = entry.get('api_key', '')
            if entry.get('dpapi'):
                if os.name != 'nt':
                    raise ValueError()
                key = _windows_key(entry['dpapi'],decrypt=True)
            rows[entry['id']] = {**_clean(entry),'id':entry['id'],'revision':entry['revision'],'api_key':_key(key)}
        return rows

    def _save(self, rows):
        tmp = None
        try:
            self.path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            entries = []
            for row in rows.values():
                entry = row.copy()
                if os.name == 'nt' and entry['api_key']:
                    entry['dpapi'] = _windows_key(entry.pop('api_key'))
                entries.append(entry)
            # NamedTemporaryFile uses O_EXCL and 0600. Keep the replacement on the same filesystem.
            with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=self.path.parent,
                                            prefix='.providers-',suffix='.local.json',delete=False) as handle:
                tmp = Path(handle.name)
                json.dump(entries,handle,ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp,self.path)
            self.rows = rows
        except (OSError,ValueError):
            raise ProviderError('供应商保存失败，请检查当前用户的数据目录和写入权限',500) from None
        finally:
            if tmp:
                tmp.unlink(missing_ok=True)

    def _check_store(self):
        if self.load_failed:
            raise ProviderError('无法读取当前用户的供应商配置，原文件已保留。请检查配置文件后重启看板',500)

    def list_providers(self):
        catalog = self.magpie.catalog()
        with self.lock:
            self._check_store()
            providers = [{**{k:r[k] for k in ('id','name','base_url','protocol','models')},
                          'has_key':bool(r['api_key'])} for r in self.rows.values()]
        return {'providers':providers,'magpie_ready':catalog['router_ready'],'magpie_port':self.magpie.port}

    def update_provider(self, store, body, delete=False):
        """Called under the engine's admission lock to serialize against paid work."""
        fields = {'id'} if delete else {'id','name','base_url','protocol','models','api_key'}
        if body.keys()-fields or (delete and 'id' not in body):
            raise ProviderError('供应商参数无效')
        provider_id = body.get('id', 'custom:'+uuid.uuid4().hex)
        if not isinstance(provider_id,str):
            raise ProviderError('供应商标识无效')
        with self.lock:
            self._check_store()
            old = self.rows.get(provider_id)
            if 'id' in body and not old:
                raise ProviderError('供应商已不存在，请刷新后重试',404)
            rows = self.rows.copy()
            if not delete:
                info = _clean(body)
                key = _key(body.get('api_key',''))
                if not key and old and old['api_key']:
                    if info['base_url'] != old['base_url']:
                        raise ProviderError('更换接口地址时请重新输入密钥，旧密钥不会发送至新地址')
                    key = old['api_key']
                if any(_contains_key(key,s) for s in [info['name'],info['base_url'],*info['models']]):
                    raise ProviderError('请将密钥只填在密钥栏')
                changed = not old or (key!=old['api_key'] or any(old[k]!=info[k] for k in ('base_url','protocol')))
                rows[provider_id] = {**info,'id':provider_id,'api_key':key,
                                     'revision':uuid.uuid4().hex if changed else old['revision']}
            else:
                del rows[provider_id]
            if old and (delete or changed or not set(old['models']).issubset(info['models'])):
                for target in store.targets():
                    if target['provider_id'] != provider_id:
                        continue
                    if target['active_run']:
                        raise ProviderError('该供应商有检测正在运行或排队，请在结束后再操作',409)
                    if target['enabled'] and target['auto_enabled']:
                        raise ProviderError('请先在自动检测中取消选择该供应商的模型并保存计划',409)
            self._save(rows)
        return {'ok':True}

    def sync_targets(self, store):
        self.magpie.sync_targets(store)

    def catalog(self):
        source = self.magpie.catalog()
        with self.lock:
            custom = [{'id':r['id'],'name':r['name'],'active':True,'dynamic':False,
                       'models':[_model(r,m) for m in r['models']]} for r in self.rows.values()]
        return {**source,'providers':[*source['providers'],*custom],
                'magpie_ready':source['router_ready'],'router_ready':source['router_ready'] or bool(custom),
                'error':None if custom else source.get('error')}

    def probe_context(self, target):
        if not target['provider_id'].startswith('custom:'):
            return self.magpie.probe_context(target)
        with self.lock:
            row = self.rows.get(target['provider_id'])
            if row and target['model'] in row['models']:
                return _context(row,target)
            return None

    def close(self):
        self.closed.set()
        self.magpie.close()

    def request(self, target, prompt):
        if not target['provider_id'].startswith('custom:'):
            return self.magpie.request(target,prompt)
        with self.lock:
            row = self.rows.get(target['provider_id'])
            if not row or target['model'] not in row['models']:
                raise TransportError('该供应商或模型已移除，未发送请求')
            context = _context(row,target)
            if target.get('_probe_context') is not None and context != target['_probe_context']:
                raise TransportError('供应商配置已变化，请重新检测')
        model = _model(row,target['model'])
        protocol, key = row['protocol'], row['api_key']
        headers = {'Content-Type':'application/json','Accept':'text/event-stream','User-Agent':'Signal-Ledger/1'}
        if protocol == 'messages':
            headers['anthropic-version'] = '2023-06-01'
            if key:
                headers['x-api-key'] = key
        elif key:
            headers['Authorization'] = 'Bearer ' + key
        body = request_body(model,prompt,target.get('effort','xhigh'))
        parts = urlsplit(row['base_url'])
        endpoint = parts.path + model['endpoint'].removeprefix('/v1')
        if self.closed.is_set():
            raise TransportError('服务已关闭，探针未发送')
        if parts.scheme == 'https':
            tls = ssl.create_default_context()
            tls.set_alpn_protocols(['http/1.1'])
            tls.sslsocket_class = _TLSProbeSocket
            conn = http.client.HTTPSConnection(parts.hostname,parts.port,timeout=10,context=tls)
        else:
            conn = http.client.HTTPConnection(parts.hostname,parts.port,timeout=10)
        start = time.monotonic()
        try:
            conn.connect()
            if parts.scheme == 'https':
                conn.sock.stop = self.closed
            else:
                conn.sock = _ProbeSocket(conn.sock,self.closed)
            if self.closed.is_set():
                raise TransportError('服务已关闭，探针未发送')
            conn.request('POST',endpoint,body=json.dumps(body),headers=headers)
            with conn.getresponse() as response:
                if response.status != 200:
                    raise TransportError('供应商请求失败，HTTP '+str(response.status))
                try:
                    result = read_stream(response,protocol,start,target.get('_on_performance'))
                except TransportError:
                    raise TransportError('供应商未返回完整文本，请确认协议与流式输出支持') from None
                if _contains_key(key,result['text']) or _contains_key(key,json.dumps(result,ensure_ascii=False)):
                    raise TransportError('供应商响应包含敏感内容，已丢弃')
                return {**result,'request_context':context}
        except (OSError,http.client.HTTPException):
            if self.closed.is_set():
                raise TransportError('服务已关闭，探针被中断') from None
            raise TransportError('无法完成供应商请求，请检查接口地址、连接和证书') from None
        finally:
            conn.close()
