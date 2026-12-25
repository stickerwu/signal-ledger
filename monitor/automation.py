"""Validate an explicit replacement of automatic monitoring selections before writing."""
import time
from .targets import initial_options
from .domain import MAX_PARALLEL_TARGETS

class ScheduleConflict(Exception):
    """An older client cannot change an active policy it did not display."""

def validate_schedules(schedules):
    if not isinstance(schedules,dict) or len(schedules)>200:raise ValueError()
    for config in schedules.values():
        if not isinstance(config,dict) or set(config)-{'auto_enabled','interval_minutes','adaptive'}:raise ValueError()
        if 'auto_enabled' in config and type(config['auto_enabled']) is not bool:raise ValueError()
        minutes=config.get('interval_minutes')
        if minutes is not None and (type(minutes) is not int or not 5<=minutes<=1440):raise ValueError()
        policy=config.get('adaptive')
        if policy is None:continue
        if minutes is None or not isinstance(policy,dict) or set(policy)!={'alert_minutes','recovery_count'}:raise ValueError()
        alert=policy['alert_minutes'];recovery=policy['recovery_count']
        if type(alert) is not int or not 5<=alert<minutes:raise ValueError()
        if type(recovery) is not int or not 1<=recovery<=20:raise ValueError()

def merge_schedules(schedules,known,saved):
    """Patch under the engine lock. Only explicit adaptive=null turns a policy off."""
    validate_schedules(schedules)
    merged=dict(saved)
    for provider,config in schedules.items():
        if provider not in known and provider not in saved:raise ValueError()
        old=saved.get(provider,{})
        if (old.get('adaptive') and 'adaptive' not in config and
                config.get('interval_minutes',old['interval_minutes'])!=old['interval_minutes']):
            raise ScheduleConflict()
        merged[provider]={**old,**config}
    if len(merged)>200:raise ValueError()
    return merged

def save_plan(engine,body):
    ids=body.get('target_ids')
    if not isinstance(ids,list) or len(ids)>2000 or any(not isinstance(i,str) for i in ids) or len(set(ids))!=len(ids):raise ValueError()
    catalog=engine.adapter.catalog()['providers']
    available={engine.store.target_id(p['id'],m['model']):(p,m) for p in catalog if p['active'] for m in p['models']}
    if set(ids)-available.keys():raise ValueError('选择包含当前不可用的线路')
    current={t['id']:t for t in engine.store.targets()}
    new=[]
    for key in ids:
        if key not in current:
            p,m=available[key]
            new.append({'id':key,'provider_id':p['id'],'provider_name':p['name'],'model':m['model'],
                'created_at':time.time(),**initial_options(m,engine.scorers)})
    values={}
    if 'interval_minutes' in body:
        v=body['interval_minutes']
        if type(v) is not int or not 5<=v<=1440:raise ValueError()
        values['interval_minutes']=v
    if 'parallel_targets' in body:
        v=body['parallel_targets']
        if type(v) is not int or not 1<=v<=MAX_PARALLEL_TARGETS:raise ValueError()
        values['parallel_targets']=v
    if 'provider_schedules' in body:
        known={p['id'] for p in catalog}|{t['provider_id'] for t in current.values()}
        values['provider_schedules']=merge_schedules(body['provider_schedules'],known,engine.store.settings()['provider_schedules'])
    # Caller holds the engine lock so the scheduler cannot admit an intermediate selection.
    return engine.store.save_automation(ids,new,values)
