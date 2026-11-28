"""Recovery uses the declared batch size without losing durable raw history."""
import sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tests')]
from common_durable_log_v3 import CommonDurableLogV3
from method_adapters_v3 import B0V3,B1V3,CDeltaV3
from test_method_adapters_v3 import UNIVERSE,QUERIES,EVENTS
from test_feldera_batch_adapter_v3 import FakeTransport,obs,claim
from feldera_batch_adapter_v3 import FelderaBatchAdapterV3,BatchUncertain

class RecoveryTests(unittest.TestCase):
    def test_three_methods_reopen_same_history_at_three_batch_sizes(self):
        expected={'q_all':(2,6,2,4,.5),'q_left':(2,6,2,2,1.0),'q_empty':(0,0,0,0,None)}
        with tempfile.TemporaryDirectory() as td:
            for method in (B0V3,B1V3,CDeltaV3):
                for batch in (1,3,256):
                    with self.subTest(method=method.name,batch=batch):
                        path=Path(td)/(method.name+str(batch)+'.sqlite')
                        log=CommonDurableLogV3(path,UNIVERSE,QUERIES)
                        for i,e in enumerate(EVENTS): log.append(e,batch_id='seed',arrival_index=i+1)
                        log.close()
                        adapter=method(CommonDurableLogV3(path,UNIVERSE,QUERIES,expected_existing=True),recovery_batch_size=batch)
                        try:
                            self.assertEqual(adapter.recover(),expected)
                            self.assertEqual(adapter.log.count(),len(EVENTS))
                            self.assertEqual(adapter.log.commit_count,0)
                        finally: adapter.close()

    def test_b2_recovery_waits_all_tokens_and_preserves_sequences(self):
        with tempfile.TemporaryDirectory() as td:
            log=CommonDurableLogV3(Path(td)/'db.sqlite',[(0,0),(1,0)],{'q_all':[(0,0),(1,0)]})
            events=[obs('a','a',0),claim('c',0),obs('b','b',1),claim('d',1)]
            for i,e in enumerate(events): log.append(e,batch_id='seed',arrival_index=i+1)
            transport=FakeTransport()
            adapter=FelderaBatchAdapterV3(log,transport,recovery_batch_size=3,poll_seconds=.0001)
            try:
                adapter.recover()
                self.assertEqual([len(rows) for _,rows in transport.submissions],[2,1,1])
                self.assertEqual(sorted(r['seq'] for _,rows in transport.submissions for r in rows),[1,2,3,4])
                self.assertEqual(set(transport.completion_calls),set(transport.tokens))
                transport.missing_token_table='claim_events'
                with self.assertRaises(BatchUncertain): adapter.recover()
                with self.assertRaises(BatchUncertain): adapter.read()
            finally: adapter.close()

if __name__=='__main__': unittest.main(verbosity=2)
