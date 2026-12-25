"""Manage this local service without third-party packages."""
import argparse,hashlib,http.client,json,os,shutil,subprocess,sys,time
from pathlib import Path
from monitor.process_identity import identity,terminate_verified

ROOT=Path(__file__).resolve().parent
PROJECT_ID=hashlib.sha256(str(ROOT).encode()).hexdigest()[:16]

def health(port):
    conn=http.client.HTTPConnection('127.0.0.1',port,timeout=1)
    try:
        conn.request('GET','/health')
        response=conn.getresponse()
        if response.status!=200:return False
        data=json.loads(response.read(4096))
        if not isinstance(data,dict) or data.get('service')!='modeltrace-local' or data.get('project_id')!=PROJECT_ID:
            raise RuntimeError('Port belongs to another application or project')
        return True
    except (OSError,ValueError,http.client.HTTPException):return False
    finally:conn.close()

def running_port():
    """Use the server's published port only after verifying this project's instance."""
    try:
        runtime=json.loads((ROOT/'data/runtime.json').read_text('utf-8'))
        if not isinstance(runtime,dict) or runtime.get('project_id')!=PROJECT_ID:return None
        if Path(runtime['entrypoint']).resolve()!=ROOT/'run.py':return None
        port=runtime['port']
        if type(port) is not int or not 1<=port<=65535:return None
        if os.name=='nt' and (not runtime.get('process_identity') or identity(runtime['pid'])!=runtime['process_identity']):return None
        return port if health(port) else None
    except (OSError,KeyError,TypeError,ValueError,RuntimeError):return None

def start(port=None):
    if sys.version_info<(3,11):raise RuntimeError('Python 3.11+ is required')
    if port is not None and not 1<=port<=65535:raise ValueError('Invalid port')
    actual=running_port()
    if actual is None:
        if not shutil.which('node'):raise RuntimeError('Node.js 20+ must be installed and on PATH')
        data=ROOT/'data';data.mkdir(exist_ok=True)
        command=[sys.executable,'-X','utf8',str(ROOT/'run.py')]
        if port is not None:command.extend(['--port',str(port)])
        with (data/'server.log').open('a',encoding='utf-8') as stdout,(data/'server-error.log').open('a',encoding='utf-8') as stderr:
            process=subprocess.Popen(command,cwd=ROOT,stdout=stdout,stderr=stderr,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        # The two local scorer self-checks have separate 30s and 45s timeouts.
        for _ in range(360):
            actual=running_port()
            if actual is not None:break
            if process.poll() is not None:raise RuntimeError('Dashboard could not start; see data/server-error.log')
            time.sleep(.25)
        else:raise RuntimeError('Dashboard process is still starting and may begin monitoring. Retry Start to reconnect or use Stop to cancel; see data/server-error.log')
    if port is not None and port!=actual:raise RuntimeError(f'Dashboard is already running on port {actual}; stop it before changing ports.')
    print('http://127.0.0.1:'+str(actual))

def stop():
    file=ROOT/'data/runtime.json'
    if not file.exists():print('Dashboard is not running.');return
    runtime=json.loads(file.read_text('utf-8'))
    if runtime.get('project_id')!=PROJECT_ID or Path(runtime.get('entrypoint','')).resolve()!=ROOT/'run.py':raise RuntimeError('Runtime file belongs to another project')
    if os.name!='nt':raise RuntimeError('Use Ctrl+C to stop the service on this platform')
    if not runtime.get('process_identity'):raise RuntimeError('Missing process identity; refusing to stop another process')
    terminated=terminate_verified(runtime['pid'],runtime['process_identity'])
    print('ModelTrace Local stopped; upstream router was not stopped.' if terminated else 'Dashboard process has already stopped.')

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('action',choices=['start','stop']);parser.add_argument('--port',type=int);args=parser.parse_args()
    try:start(args.port) if args.action=='start' else stop()
    except (RuntimeError,OSError,ValueError,KeyError) as exc:print(str(exc),file=sys.stderr);raise SystemExit(1)
