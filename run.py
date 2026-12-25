"""Run the local dashboard. No installation or external Python packages required."""
import argparse,errno,hashlib,json,os,socket,sys,threading,time
from contextlib import ExitStack
from pathlib import Path
from monitor.aimami import Aimami
from monitor.bootstrap import bootstrap
from monitor.engine import Engine
from monitor.scoring import Scorer,node_executable
from monitor.server import MonitorServer
from monitor.store import Store
from monitor.process_identity import identity
from monitor.instance import InstanceLease
from monitor.magpie import Magpie,bootstrap_magpie
from monitor.providers import ProviderRouter
from monitor.updates import BankUpdater
from monitor.lm_detector import LMScorer,LMUpdater

ROOT=Path(__file__).resolve().parent
DEFAULT_PORTS=(7861,8861)

class DashboardServer(MonitorServer):
    # Windows SO_REUSEADDR can take over a port served by a different program.
    allow_reuse_address=os.name!='nt'

    def server_bind(self):
        if os.name=='nt':self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        super().server_bind()

def bind_dashboard(engine,port):
    adapter=getattr(engine,'adapter',None)
    reserved={8761,getattr(getattr(adapter,'magpie',adapter),'port',None)}
    if port is None:
        for preferred in DEFAULT_PORTS:
            if preferred in reserved:continue
            try:return DashboardServer(('127.0.0.1',preferred),engine)
            except OSError as exc:
                if exc.errno not in (errno.EACCES,errno.EADDRINUSE) and getattr(exc,'winerror',None) not in (10013,10048):raise
        port=0  # Reserve a free loopback port directly, without a test-and-close race.
    if port:return DashboardServer(('127.0.0.1',port),engine)
    # Some Windows dynamic ranges include Magpie's gateway and plugin ports.
    with ExitStack() as skipped:
        while True:
            server=DashboardServer(('127.0.0.1',0),engine)
            if server.server_port not in reserved:return server
            skipped.callback(server.server_close)

def main():
    if getattr(sys,'frozen',False) and 'SSL_CERT_FILE' not in os.environ:
        # A bundled interpreter cannot rely on build-machine paths for root certificates.
        import ssl,certifi
        if not ssl.get_default_verify_paths().cafile:
            os.environ['SSL_CERT_FILE']=certifi.where()
    parser=argparse.ArgumentParser(description='Local ModelTrace dashboard')
    parser.add_argument('--desktop',action='store_true',help='Use the desktop host readiness and shutdown pipes')
    parser.add_argument('--port',type=int,help='Require this port; otherwise try 7861, 8861, then a free port')
    parser.add_argument('--data-dir',type=Path)
    parser.add_argument('--aimami-home',type=Path,default=Path.home()/'.codex')
    parser.add_argument('--magpie-port',type=int,default=os.environ.get('MAGPIE_PORT','3425'))
    parser.add_argument('--adapter',choices=['magpie','aimami'],default='magpie')
    args=parser.parse_args()
    if args.desktop:
        if args.data_dir is None:parser.error('--desktop requires --data-dir')
        if args.port is None:args.port=0
        if sys.stdin is None or sys.stdout is None:parser.error('--desktop requires stdin and stdout pipes')
    elif args.data_dir is None:args.data_dir=ROOT/'data'
    if not 1<=args.magpie_port<=65535:parser.error('--magpie-port must be in 1..65535')
    if args.port is not None and not 0<=args.port<=65535:parser.error('--port must be in 0..65535')
    try:
        if args.desktop:node_executable()
        args.data_dir.mkdir(parents=True,exist_ok=True)
        with InstanceLease(args.data_dir):return serve(args)
    except RuntimeError as exc:
        print(str(exc),file=sys.stderr);return 1

def serve_desktop(server):
    # Keep stdin on the main thread. A closed pipe also handles a crashed host.
    worker=threading.Thread(target=server.serve_forever,kwargs={'poll_interval':.1},name='desktop-http')
    worker.start()
    try:
        print('SIGNAL_LEDGER_READY='+str(server.server_port),flush=True)
        while line:=sys.stdin.buffer.readline(4096):
            command,_,request_id=line.strip().partition(b' ')
            if command!=b'PREPARE_UPDATE':break
            if not request_id.isdigit() or len(request_id)>20:continue
            state='READY' if server.engine.prepare_update() else 'BUSY'
            print('SIGNAL_LEDGER_UPDATE='+request_id.decode('ascii')+':'+state,flush=True)
    finally:
        server.engine.stop_event.set()
        server.shutdown()
        worker.join()

def serve(args):
    scorer=Scorer(args.data_dir);store=Store(args.data_dir/'monitor.sqlite',scorer.candidates)
    adapter=ProviderRouter(Magpie(args.magpie_port),args.data_dir) if args.adapter=='magpie' else Aimami(args.aimami_home)
    # A new profile must never infer a paid plan from the available models.
    # Set the migration marker before the scheduler can discover a late gateway.
    if not store.settings().get('magpie_migrated'):
        if not store.targets():store.set_settings({'auto_enabled':False,'magpie_migrated':True})
        elif args.adapter=='magpie':bootstrap_magpie(store,adapter.magpie)
        elif not args.desktop:bootstrap(store,adapter)
    lm_scorer=LMScorer(args.data_dir)
    engine=Engine(store,adapter,scorer,lm_scorer)
    engine.updaters={
        'modeltrace':BankUpdater(scorer,args.data_dir,lambda:store.settings()['bank_auto'].get('modeltrace',True)),
        'lm-detector':LMUpdater(lm_scorer,args.data_dir,lambda:store.settings()['bank_auto'].get('lm-detector',True)),
    }
    try:server=bind_dashboard(engine,args.port)
    except OSError as exc:
        engine.close();store.close();print('Local server could not bind (error '+str(getattr(exc,'winerror',None) or exc.errno)+'); choose --port or check an existing listener.',file=sys.stderr);return 1
    runtime={'pid':os.getpid(),'port':server.server_port,'started_at':time.time(),'python_exe':sys.executable,'entrypoint':str(Path(__file__).resolve()),'project_id':hashlib.sha256(str(ROOT).encode()).hexdigest()[:16]}
    if os.name=='nt':runtime['process_identity']=identity(os.getpid())
    runtime_file=args.data_dir/'runtime.json';runtime_file.write_text(json.dumps(runtime,indent=2),encoding='utf-8')
    try:
        engine.start_scheduler()
        for updater in engine.updaters.values():updater.start()
        if args.desktop:serve_desktop(server)
        else:
            print('ModelTrace Local ready: http://127.0.0.1:'+str(server.server_port),flush=True)
            server.serve_forever(poll_interval=.3)
    except KeyboardInterrupt:pass
    finally:
        engine.stop_event.set()
        if isinstance(adapter,ProviderRouter):adapter.close()
        server.server_close();engine.close();store.close()
        try:
            if json.loads(runtime_file.read_text('utf-8'))['pid']==os.getpid():runtime_file.unlink()
        except (OSError,ValueError,KeyError):pass
    return 0

if __name__=='__main__':raise SystemExit(main())
