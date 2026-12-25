import io,json,unittest

from monitor.aimami import TransportError


def stream(*events):
    return io.BytesIO(''.join('data: '+(json.dumps(x) if isinstance(x,dict) else x)+'\r\n\r\n' for x in events).encode())


class ProtocolTests(unittest.TestCase):
    def read(self,protocol,*events):
        from monitor.protocols import read_stream
        return read_stream(stream(*events),protocol)

    def test_messages_only_collects_text_and_preserves_usage(self):
        r=self.read('messages',
            {'type':'message_start','message':{'model':'reported','usage':{'input_tokens':10}}},
            {'type':'content_block_delta','index':0,'delta':{'type':'thinking_delta','thinking':'SECRET-REASONING'}},
            {'type':'content_block_start','index':1,'content_block':{'type':'text','text':'4,'}},
            {'type':'content_block_delta','index':1,'delta':{'type':'text_delta','text':'8,15'}},
            {'type':'message_delta','delta':{'stop_reason':'end_turn'},'usage':{'output_tokens':5}},
            {'type':'message_stop'})
        self.assertEqual(r['text'],'4,8,15')
        self.assertEqual(r['usage'],{'input_tokens':10,'output_tokens':5})
        self.assertEqual(r['reported_model'],'reported')

    def test_chat_reads_final_usage_and_ignores_reasoning_and_other_choices(self):
        r=self.read('chat',
            {'model':'reported','choices':[{'index':1,'delta':{'content':'WRONG'}},{'index':0,'delta':{'reasoning_content':'PRIVATE'}}]},
            {'choices':[{'index':0,'delta':{'content':'4,8,15'},'finish_reason':None}]},
            {'choices':[{'index':0,'delta':{},'finish_reason':'stop'}]},
            {'choices':[],'usage':{'completion_tokens':5}},'[DONE]')
        self.assertEqual(r['text'],'4,8,15');self.assertEqual(r['usage'],{'completion_tokens':5})

    def test_truncation_and_disconnect_are_failures_even_with_text(self):
        for reason in ['length','content_filter','tool_calls']:
            with self.subTest(reason=reason),self.assertRaises(TransportError):
                self.read('chat',{'choices':[{'index':0,'delta':{'content':'4,8'},'finish_reason':reason}]},'[DONE]')
        for reason in ['max_tokens','tool_use','refusal']:
            with self.subTest(reason=reason),self.assertRaises(TransportError):
                self.read('messages',{'type':'content_block_delta','delta':{'type':'text_delta','text':'4,8'}},
                    {'type':'message_delta','delta':{'stop_reason':reason}},{'type':'message_stop'})
        with self.assertRaises(TransportError):
            self.read('messages',{'type':'content_block_delta','delta':{'type':'text_delta','text':'4,8'}})
        with self.assertRaises(TransportError):self.read('chat','[DONE]')

    def test_responses_completion_and_error_semantics_are_preserved(self):
        self.assertEqual(self.read('responses',{'type':'response.completed','response':{'output':[{'type':'message','content':[{'type':'output_text','text':'4,8,15'}]}]}})['text'],'4,8,15')
        for event in [{'type':'error','error':{'message':'private upstream detail'}},{'type':'response.incomplete'}]:
            with self.assertRaises(TransportError):self.read('responses',event)

    def test_multiline_sse_and_malformed_events(self):
        from monitor.protocols import read_stream
        raw=b': ping\r\n\r\ndata: {"choices":\r\ndata: [{"index":0,"delta":{"content":"4"},"finish_reason":"stop"}]}\r\n\r\ndata: [DONE]\r\n\r\n'
        self.assertEqual(read_stream(io.BytesIO(raw),'chat')['text'],'4')
        with self.assertRaises(TransportError):
            read_stream(io.BytesIO(b'data: {bad json}\n\ndata: [DONE]\n\n'),'chat')
