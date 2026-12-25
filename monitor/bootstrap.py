import json
from pathlib import Path

def bootstrap(store,adapter,history_path=None):
    providers=adapter.catalog()['providers']
    provider=next((p for p in providers if p['name'].replace(' ','').casefold()=='oneapi百度'),None)
    if not provider:return 0
    existing={t['id'] for t in store.targets()}
    for model in provider['models']:
        if model['model'] not in ['gpt-6-astra','gpt-6.1-sol']:continue
        key=store.target_id(provider['id'],model['model'])
        if key not in existing:store.upsert_target({'provider_id':provider['id'],'provider_name':provider['name'],'model':model['model'],'enabled':True})
    path=Path(history_path) if history_path else Path(__file__).resolve().parents[1]/'seed/history.json'
    if not path.exists():return 0
    seed=json.loads(path.read_text('utf-8'))
    if seed.get('provider_id')!=provider['id']:return 0
    targets={t['model']:t for t in store.targets() if t['provider_id']==provider['id']};count=0
    for run in seed.get('runs',[]):
        if run['model'] not in targets:continue
        count+=store.import_run(targets[run['model']]['id'],run['key'],run['started_at'],run['finished_at'],run['result'],run['probes'])
    return count
