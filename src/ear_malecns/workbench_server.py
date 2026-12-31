"""Local-only experiment UI. Serialized Brian2 jobs; all persistent files on H."""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import threading
import uuid
from urllib.parse import parse_qs, urlsplit

from .paths import configure_storage
from .signal_workbench import Engine, parameters
from .provenance import write_json, verify_manifest, write_pointer
from .mechanical_bridge import import_time_series, import_transfer
from .mechanism_study import read_latest_study, study_directory, read_replay
from .view_templates import workbench_html, research_html, study_html


def main(argv=None):
    root=configure_storage()
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port',type=int,default=8765)
    parser.add_argument('--prepare',action='store_true',help='Run reference cases without starting the HTTP service')
    args=parser.parse_args(argv)
    engine=Engine(root)
    template=workbench_html()
    cache_file=engine.directory/'case_library.json'
    if args.prepare:
        cases=[]
        for label,params in [('250 Hz tone',{}),('150 Hz tone',{'frequency_hz':150}),
                             ('Pulse IPI 15 ms',{'kind':'pulse','ipi_ms':15}),
                             ('Pulse IPI 36 ms',{'kind':'pulse','ipi_ms':36}),
                             ('Pulse IPI 72 ms',{'kind':'pulse','ipi_ms':72}),
                             ('Silence + 5 Hz spontaneous sensory drive',{'amplitude_pa':0})]:
            print('Running:',label,flush=True)
            data=engine.run(params)
            cases.append(dict(id=data['id'],label=label,parameters=data['parameters'],spikes=data['network_spikes'],hops=data['hops']))
            print(f'Completed {label}: {data["network_spikes"]} spikes',flush=True)
        write_json(cache_file,{'cases':cases})
        return 0
    # Brian2 installs its SIGINT handler during first import, which must be on the main thread.
    import brian2
    token=secrets.token_urlsafe(32)
    jobs={}
    lock=threading.Lock()
    worker=ThreadPoolExecutor(max_workers=1) # Brian2 global clocks/scopes cannot run concurrently.
    def experiment(identifier):
        if not identifier or any(c not in '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_-' for c in identifier):
            raise ValueError('Invalid experiment ID')
        folder=engine.directory/'experiments'/identifier
        verify_manifest(folder)
        return json.loads((folder/'experiment.json').read_text(encoding='utf-8'))
    def execute(identifier,params,*,replay=False):
        with lock:jobs[identifier]={'state':'running'}
        try:
            if replay:
                folder=study_directory(engine.root,params["run_id"])
                data=engine.replay_study(read_replay(folder,params["trial_id"],engine))
            else:
                data=engine.run(params)
            with lock:jobs[identifier]={'state':'complete','experiment':data['id']}
        except Exception as error:
            with lock:jobs[identifier]={'state':'failed','message':str(error)}
            print('Experiment failed:',error,flush=True)
    class Handler(BaseHTTPRequestHandler):
        def send(self,payload,kind='application/json; charset=utf-8',status=200,filename=None):
            if not isinstance(payload,bytes):
                payload=json.dumps(payload,ensure_ascii=False,allow_nan=False).encode('utf-8') if kind.startswith('application/json') else payload.encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type',kind)
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            if filename:self.send_header('Content-Disposition',f'attachment; filename="{filename}"')
            if len(payload)>4096 and 'gzip' in self.headers.get('Accept-Encoding',''):
                payload=gzip.compress(payload,compresslevel=3)
                self.send_header('Content-Encoding','gzip')
            self.send_header('Content-Length',str(len(payload)))
            self.end_headers();self.wfile.write(payload)
        def valid_host(self):
            return self.headers.get('Host')==f'127.0.0.1:{args.port}'
        def do_GET(self):
            if not self.valid_host():return self.send({'error':'Use the 127.0.0.1 URL'},status=403)
            try:
                path=self.path.split('?',1)[0]
                if path=='/':return self.send(template,'text/html; charset=utf-8')
                if path=='/api/health':
                    return self.send({'dataset':'male-cns:v1.0','capabilities':['study','transfer','replay'],
                                      'storage':str(engine.root),'source':str(Path(__file__).resolve())})
                if path=='/api/session':
                    return self.send({'token':token})
                if path=='/study':
                    try:
                        run_id=parse_qs(urlsplit(self.path).query).get('run',[None])[0]
                        folder=study_directory(engine.root,run_id) if run_id else read_latest_study(engine.root)
                    except FileNotFoundError:
                        return self.send('Run scripts/27_run_mechanism_study.py to publish a completed batch.',
                                         'text/plain; charset=utf-8',status=404)
                    data=json.loads((folder/'results.json').read_text(encoding='utf-8'))
                    return self.send(study_html(data,online=True),'text/html; charset=utf-8')
                if path.startswith('/api/study-export/'):
                    folder=study_directory(engine.root,path.rsplit('/',1)[-1])
                    return self.send((folder/'index.html').read_bytes(),'text/html; charset=utf-8',
                                     filename='mechanism_study.html')
                if path=='/research':
                    latest=engine.root/'outputs/research/latest.json'
                    if not latest.exists():return self.send('Run scripts/23_run_research.py first','text/plain; charset=utf-8',status=404)
                    info=json.loads(latest.read_text(encoding='utf-8'))
                    report=Path(info['report']).resolve()
                    if not report.is_relative_to((engine.root/'outputs/research').resolve()):raise ValueError('Invalid research report path')
                    verify_manifest(report.parent)
                    data=json.loads((report.parent/'results.json').read_text(encoding='utf-8'))
                    return self.send(research_html(data,(report.parent/'research_summary.png').read_bytes()),'text/html; charset=utf-8')
                if path=='/api/bootstrap':
                    cases=json.loads(cache_file.read_text(encoding='utf-8'))['cases'] if cache_file.exists() else []
                    return self.send({**engine.assets,'token':token,'cases':cases})
                if path.startswith('/api/job/'):
                    with lock:copy_state=jobs.get(path.rsplit('/',1)[-1],{'state':'unknown'})
                    return self.send(copy_state)
                if path.startswith('/api/experiment/'):
                    return self.send(experiment(path.rsplit('/',1)[-1]))
                if path.startswith('/api/export/'):
                    data=experiment(path.rsplit('/',1)[-1])
                    exported=template.replace('<!--OFFLINE_DATA-->',
                        '<script>window.WORKBENCH_OFFLINE='+json.dumps({'bootstrap':engine.assets,'experiment':data},ensure_ascii=False).replace('<','\\u003c')+';</script>')
                    folder=engine.directory/'experiments'/data['id']
                    (folder/'visual_report.html').write_text(exported,encoding='utf-8')
                    return self.send(exported,'text/html; charset=utf-8',filename='signal_visual_report.html')
                return self.send({'error':'Not found'},status=404)
            except (ValueError,OSError,KeyError,TypeError) as error:return self.send({'error':str(error)},status=400)
        def do_POST(self):
            origin=self.headers.get('Origin')
            if not self.valid_host() or self.headers.get('X-Workbench-Token')!=token or origin not in [None,f'http://127.0.0.1:{args.port}']:
                return self.send({'error':'Local workbench token/origin required'},status=403)
            try:
                length=int(self.headers.get('Content-Length','0'))
                if not 0<length<=30*1024*1024:raise ValueError('Request must be at most 30 MB')
                payload=json.loads(self.rfile.read(length))
                if not isinstance(payload,dict):
                    raise ValueError('Request body must be a JSON object')
                if self.path in ('/api/run','/api/replay-study'):
                    replay=self.path=='/api/replay-study'
                    if replay:
                        if (set(payload)!={'run_id','trial_id'} or
                                not all(isinstance(v,str) and 0<len(v)<=110 for v in payload.values())):
                            raise ValueError('Replay requires a study run id and a trial id')
                        values=payload
                    else:
                        values=parameters(payload)
                    with lock:
                        if any(j['state'] in ['queued','running'] for j in jobs.values()):
                            return self.send({'error':'A simulation is already running; wait for completion'},status=409)
                        if len(jobs)>=128:
                            del jobs[next(iter(jobs))]
                        identifier=uuid.uuid4().hex;jobs[identifier]={'state':'queued'}
                    worker.submit(execute,identifier,values,replay=replay)
                    return self.send({'job':identifier},status=202)
                if self.path=='/api/import-fem':
                    binary=base64.b64decode(payload['hdf5'],validate=True)
                    return self.send(import_time_series(engine.directory/'imports',binary,payload['calibration']))
                if self.path=='/api/import-transfer':
                    return self.send(import_transfer(engine.directory/'imports',payload['csv'],
                                                     payload['source'],payload['calibration']))
                return self.send({'error':'Not found'},status=404)
            except (ValueError,TypeError,KeyError,OSError,OverflowError,RecursionError) as error:
                return self.send({'error':str(error)},status=400)
        def log_message(self,fmt,*values):
            if not self.path.startswith('/api/job/'):
                print(fmt % values,flush=True)
    server=ThreadingHTTPServer(('127.0.0.1',args.port),Handler)
    state_name='server.json' if args.port==8765 else f'server-{args.port}.json'
    write_pointer(engine.directory/state_name,{'url':f'http://127.0.0.1:{args.port}',
                  'storage':str(engine.directory),'pid':os.getpid(),'source':str(Path(__file__).resolve())})
    print(f'Workbench ready: http://127.0.0.1:{args.port}',flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close();worker.shutdown(wait=True)
    return 0
