import json
import unittest
from unittest.mock import patch

from monitor.protocols import read_stream


class StreamMetricTests(unittest.TestCase):
    def read(self, protocol, *events):
        # Drive the clock at the SSE boundary independently of timeout checks.
        self.updates = []
        now = 100.0

        def timed_events(response, start):
            nonlocal now
            for offset, data in events:
                now = start + offset
                yield json.dumps(data)

        with patch('monitor.protocols.sse_events', timed_events), patch('time.monotonic', lambda: now):
            return read_stream(None, protocol, now, on_performance=self.updates.append)

    def test_responses_times_visible_output_not_reasoning_or_usage_tail(self):
        r = self.read('responses',
            (.1, {'type':'response.reasoning_summary_text.delta', 'delta':'hidden'}),
            (.2, {'type':'response.output_text.delta', 'delta':' '}),
            (.5, {'type':'response.output_text.delta', 'delta':'4'}),
            (1, {'type':'response.output_text.delta', 'delta':',8'}),
            (1.02, {'type':'response.output_text.delta', 'delta':','}),
            (1.5, {'type':'response.output_text.delta', 'delta':'15'}),
            (2, {'type':'response.output_text.delta', 'delta':'\n'}),
            (3, {'type':'response.completed', 'response':{
                'output':[{'type':'message','content':[{'type':'output_text','text':'4,8,15'}]}],
                'usage':{'output_tokens':15,'output_tokens_details':{'reasoning_tokens':10}}}}))
        self.assertEqual(r['text'], '4,8,15')
        self.assertEqual(r['elapsed'], 3)
        self.assertEqual(r['performance'], {'ttft_ms':500, 'tokens_per_second':4, 'estimated':False})
        self.assertEqual(self.updates[0]['ttft_ms'], 500)
        self.assertIsNone(self.updates[0]['tokens_per_second'])
        self.assertTrue(any(u['estimated'] and u['tokens_per_second'] for u in self.updates))
        self.assertEqual(self.updates[-1], r['performance'])
        self.assertLessEqual(len(self.updates), 4)
        self.assertTrue(all(set(u) == set(r['performance']) for u in self.updates))

    def test_chat_excludes_other_choices_and_hidden_reasoning(self):
        r = self.read('chat',
            (.2, {'choices':[{'index':1, 'delta':{'content':'ignored'}}, {'delta':{'role':'assistant'}}]}),
            (.4, {'choices':[{'delta':{'reasoning_content':'hidden'}}]}),
            (1, {'choices':[{'delta':{'content':'1'}}]}),
            (1.5, {'choices':[{'delta':{'content':',2,3'}, 'finish_reason':'stop'}]}),
            (2, {'usage':{'completion_tokens':25,'completion_tokens_details':{'reasoning_tokens':20}}}))
        self.assertEqual(r['performance'], {'ttft_ms':1000, 'tokens_per_second':8, 'estimated':False})

    def test_messages_with_unreported_thinking_uses_visible_numbers_not_packets(self):
        r = self.read('messages',
            (.1, {'type':'content_block_delta','delta':{'type':'thinking_delta','thinking':'hidden'}}),
            (.5, {'type':'content_block_start','content_block':{'type':'text','text':'1'}}),
            (1, {'type':'content_block_delta','delta':{'type':'text_delta','text':'23,456,78'}}),
            (1.5, {'type':'content_block_delta','delta':{'type':'text_delta','text':'9'}}),
            (2, {'type':'message_delta','delta':{'stop_reason':'end_turn'},'usage':{'output_tokens':100}}),
            (3, {'type':'message_stop'}))
        self.assertEqual(r['text'], '123,456,789')
        self.assertEqual(r['performance'], {'ttft_ms':500, 'tokens_per_second':4, 'estimated':True})

    def test_single_buffered_message_has_ttft_but_no_fake_speed(self):
        r = self.read('responses', (2, {'type':'response.completed','response':{
            'output':[{'type':'message','content':[{'type':'output_text','text':'4,8,15'}]}],
            'usage':{'output_tokens':5}}}))
        self.assertEqual(r['performance'], {'ttft_ms':2000, 'tokens_per_second':None, 'estimated':False})

    def test_large_first_chunk_is_not_work_done_after_first_text(self):
        # 250 numbers and 249 separators were already visible on first paint.
        first = '1,' * 249 + '1'
        for usage in ({'completion_tokens': 500}, {}):
            with self.subTest(usage=usage):
                r = self.read('chat',
                    (.5, {'choices':[{'delta':{'content':first}}]}),
                    (1.5, {'choices':[{'delta':{'content':'.'},'finish_reason':'stop'}]}),
                    (2, {'usage':usage}))
                expected = {'ttft_ms':500, 'tokens_per_second':1, 'estimated':True}
                self.assertEqual(self.updates[1], expected)
                self.assertEqual(r['performance'], expected)

    def test_replaced_first_chunk_cannot_be_used_to_time_a_different_answer(self):
        r = self.read('responses',
            (.5, {'type':'response.output_text.delta','delta':'4,8,15'}),
            (1.5, {'type':'response.completed','response':{
                'output':[{'type':'message','content':[{'type':'output_text','text':'1,2,3'}]}],
                'usage':{'output_tokens':5}}}))
        self.assertEqual(r['text'], '1,2,3')
        self.assertEqual(r['performance'], {'ttft_ms':500, 'tokens_per_second':None, 'estimated':False})

    def test_messages_partial_usage_is_not_a_final_count(self):
        for usage, estimated in ((None,True), ({'output_tokens':5},False)):
            with self.subTest(usage=usage):
                r = self.read('messages',
                    (.2, {'type':'message_start','message':{'usage':{'input_tokens':7, 'output_tokens':1}}}),
                    (.5, {'type':'content_block_start','content_block':{'type':'text','text':'1'}}),
                    (1.5, {'type':'content_block_delta','delta':{'type':'text_delta','text':',2,3'}}),
                    (2, {'type':'message_delta','delta':{'stop_reason':'end_turn'},'usage':usage}),
                    (3, {'type':'message_stop'}))
                self.assertEqual(r['performance'], {'ttft_ms':500, 'tokens_per_second':4, 'estimated':estimated})
                self.assertEqual(r['usage']['input_tokens'],7)

    def test_malformed_or_missing_counts_do_not_break_scoring_or_fabricate_speed(self):
        for usage in ({}, {'completion_tokens': True}, {'completion_tokens': '5'},
                      {'completion_tokens': 9, 'completion_tokens_details':{'reasoning_tokens':12}}):
            with self.subTest(usage=usage):
                r = self.read('chat', (1, {'choices':[{'delta':{'content':'1'}}]}),
                    (2, {'choices':[{'delta':{'content':',2,3'},'finish_reason':'stop'}], 'usage':usage}))
                self.assertEqual(r['performance'], {'ttft_ms':1000, 'tokens_per_second':4, 'estimated':True})
