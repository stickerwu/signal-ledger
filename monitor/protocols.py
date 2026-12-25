"""Bounded SSE framing and text-only completion checks for Magpie protocols."""
import json,time
from .aimami import TransportError
from .stream_metrics import StreamMetrics

ENDPOINTS={'responses':'/v1/responses','messages':'/v1/messages','chat':'/v1/chat/completions'}
EFFORTS=['low','medium','high','xhigh','max','ultra']


def supported_effort(requested,levels):
    available=[v for v in EFFORTS if v in levels]
    if not available:return None
    rank=EFFORTS.index(requested) if requested in EFFORTS else 3
    return next((v for v in reversed(available) if EFFORTS.index(v)<=rank),available[0])


def request_body(model,prompt,requested='xhigh'):
    protocol=model['protocol'];effort=supported_effort(requested,model.get('efforts',[]))
    body={'model':model['route'],'stream':True}
    if protocol=='responses':
        body.update(input=[{'role':'user','content':prompt}],max_output_tokens=8192,store=False)
        if effort:body['reasoning']={'effort':effort}
    else:
        body['messages']=[{'role':'user','content':prompt}]
        if protocol=='messages':
            body['max_tokens']=8192
            if effort:body['thinking']={'type':'enabled','budget_tokens':{
                'low':1024,'medium':2048,'high':4096,'xhigh':6144,'max':6144,'ultra':6144}[effort]}
        else:
            body['max_completion_tokens' if model['model'].lower().startswith('gpt-') else 'max_tokens']=8192
            body['stream_options']={'include_usage':True}
            if effort:body['reasoning_effort']=effort
    return body


def sse_events(response,start):
    lines=[];total=0
    while True:
        raw=response.readline(1_000_001)
        if not raw:
            if lines:yield '\n'.join(lines)
            return
        total+=len(raw)
        if len(raw)>1_000_000 or total>32_000_000:raise TransportError('上游事件流超出大小限制')
        if time.monotonic()-start>240:raise TransportError('探针超过四分钟，已停止等待')
        try:line=raw.decode('utf-8').rstrip('\r\n')
        except UnicodeDecodeError as exc:raise TransportError('上游事件编码无效') from exc
        if not line:
            if lines:yield '\n'.join(lines);lines=[]
        elif line.startswith('data:'):lines.append(line[5:].removeprefix(' '))


def read_stream(response,protocol,start=None,on_performance=None):
    start=time.monotonic() if start is None else start
    metrics=StreamMetrics(start,on_performance)
    chunks=[];usage={};reported=None;completed=False;stop_reason=None
    message_usage={}
    def append(text,received):
        if not isinstance(text,str):raise TransportError('上游文本格式无效')
        chunks.append(text)
        metrics.observe(chunks,received)

    for payload in sse_events(response,start):
        received=time.monotonic()
        if payload=='[DONE]':break
        try:data=json.loads(payload)
        except ValueError as exc:raise TransportError('上游返回无效事件，探针未完成') from exc
        if not isinstance(data,dict):raise TransportError('上游事件格式无效')
        kind=data.get('type')
        if data.get('error') or kind=='error':raise TransportError('上游返回错误事件，探针未完成')
        if protocol=='responses':
            result=data.get('response') or {};reported=result.get('model') or reported
            if kind in ('response.incomplete','response.failed','response.refusal.delta','response.refusal.done'):
                raise TransportError('上游未完整生成探针：'+kind)
            item=data.get('item')
            if (isinstance(kind,str) and kind.startswith('response.reasoning')) or (isinstance(item,dict) and item.get('type')=='reasoning'):
                metrics.thinking=True
            if kind=='response.output_text.delta':append(data.get('delta',''),received)
            if kind=='response.completed':
                if result.get('status') in ('incomplete','failed','cancelled') or result.get('incomplete_details'):
                    raise TransportError('上游 Responses 结果未完成')
                final=[]
                for item in result.get('output',[]):
                    if item.get('type')=='reasoning':metrics.thinking=True
                    if item.get('type')!='message':continue
                    for content in item.get('content',[]):
                        if content.get('type')=='refusal':raise TransportError('上游拒绝生成探针')
                        if content.get('type')=='output_text':
                            text=content.get('text','')
                            if not isinstance(text,str):raise TransportError('上游文本格式无效')
                            final.append(text)
                if final:
                    # A completion snapshot normally repeats the streamed body.
                    # Count its arrival only if it supplies additional text.
                    if ''.join(final).strip() != ''.join(chunks).strip():
                        if metrics.first is None:metrics.first=received
                        metrics.last=received
                    chunks=final
                if isinstance(result.get('usage'),dict):usage=result['usage']
                completed=True;break
        elif protocol=='messages':
            if kind=='message_start':
                message=data.get('message') or {};reported=message.get('model') or reported
                if isinstance(message.get('usage'),dict):usage.update(message['usage'])
            if kind=='content_block_start':
                block=data.get('content_block') or {}
                if block.get('type') in ('thinking','redacted_thinking'):metrics.thinking=True
                if block.get('type')=='text':append(block.get('text',''),received)
            if kind=='content_block_delta' and (data.get('delta') or {}).get('type')=='thinking_delta':
                metrics.thinking=True
            if kind=='content_block_delta' and (data.get('delta') or {}).get('type')=='text_delta':
                append(data['delta'].get('text',''),received)
            if kind=='message_delta':
                stop_reason=(data.get('delta') or {}).get('stop_reason') or stop_reason
                # message_start often only reports one initial output token.
                if isinstance(data.get('usage'),dict):
                    message_usage.update(data['usage'])
                    usage.update(data['usage'])
            if kind=='message_stop':
                completed=stop_reason in ('end_turn','stop_sequence');break
        elif protocol=='chat':
            reported=data.get('model') or reported
            if isinstance(data.get('usage'),dict) and data['usage']:usage=data['usage']
            for choice in data.get('choices',[]):
                if choice.get('index',0)!=0:continue
                delta=choice.get('delta') or {}
                if delta.get('reasoning_content') or delta.get('reasoning') or delta.get('thinking'):metrics.thinking=True
                if delta.get('refusal') or delta.get('tool_calls') or delta.get('function_call'):
                    raise TransportError('上游未生成纯文本探针')
                text=delta.get('content')
                if isinstance(text,str):append(text,received)
                if choice.get('finish_reason'):
                    stop_reason=choice['finish_reason']
                    if stop_reason!='stop':raise TransportError('上游输出被截断或未正常完成：'+str(stop_reason))
                    completed=True
        else:raise TransportError('不支持的探针协议')
    if not completed or not ''.join(chunks).strip():raise TransportError('流式连接结束但文本探针未完整完成')
    performance=metrics.measure(chunks,message_usage if protocol=='messages' else usage)
    if on_performance:on_performance(performance.copy())
    return {'text':''.join(chunks),'usage':usage,'reported_model':reported,'elapsed':time.monotonic()-start,
            'performance':performance}
