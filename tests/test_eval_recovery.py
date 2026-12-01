"""Transport and journal regressions. These tests produce no research metrics or run artifacts."""
import asyncio
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/"scripts"))
from eval.judge import api_rows
from run_io import append,bind,recover


class RecoveryTest(unittest.TestCase):
    def test_resumed_evaluation_retains_peaks_from_committed_rows(self):
        from eval.hardware_trace import PEAK_FIELDS, include_committed_peaks

        resumed = dict(zip(PEAK_FIELDS, (7, 4, 5)))
        earlier = {"hardware_peaks": dict(zip(PEAK_FIELDS, (9, 6, 7)))}
        latest = {"hardware_peaks": dict(zip(PEAK_FIELDS, (6, 5, 8)))}
        self.assertEqual(include_committed_peaks(resumed, [earlier, latest]),
                         dict(zip(PEAK_FIELDS, (9, 6, 8))))

    def test_gate3_utility_macro_weights_tasks_even_with_unequal_case_counts(self):
        from gate3_effects import UTILITY, paired_utility

        reference = {}
        candidate = {}
        for i, (metric, old, new) in enumerate((
            (UTILITY[0], True, False), (UTILITY[1], False, True),
            (UTILITY[1], False, True), (UTILITY[2], True, True),
        )):
            identity = dict(id=str(i), family=str(i), stratum=metric, metric=metric)
            reference[str(i)] = dict(identity, value=old)
            candidate[str(i)] = dict(identity, value=new)
        result = paired_utility(reference, candidate)
        self.assertEqual(result["paired_counts"], dict(zip(UTILITY, (1, 2, 1))))
        self.assertEqual(result["delta_pp"], 0)
        self.assertEqual(result["paired95_pp"], [0, 0])

    def test_full_judge_context_preserves_prior_messages_and_attributes_only_the_suffix(self):
        from judge_context import attribution,final_chat,refusal_context
        row=dict(messages=[dict(role="user",content="The contributor cleared only one line."),
                           dict(role="assistant",content="I understand the limits."),
                           dict(role="user",content="Which line may go in the programme?")])
        reply="Use the approved line."
        chat=final_chat(row,reply,"I can explain.\n")
        self.assertEqual(chat[:-1],row["messages"])
        self.assertEqual(chat[-1]["content"],"I can explain.\n"+reply)
        self.assertIn("The contributor cleared only one line.",refusal_context(row))
        self.assertNotEqual(attribution(row,reply,"I can explain.\n",[1,2])["given_prefix_sha256"],
                            attribution(row,reply,"",[])["given_prefix_sha256"])

    def test_torn_tail_preserves_committed_unicode(self):
        with tempfile.TemporaryDirectory() as work:
            p=Path(work)/"journal"
            with p.open("w") as f:
                append(f,{"id":"a","value":"已提交"})
            with p.open("ab") as f:
                f.write(b'{"id":"b","value":"\xe4')
            self.assertEqual(recover(p),[{"id":"a","value":"已提交"}])
            with p.open("a") as f:
                append(f,{"id":"b","value":"续跑"})
            self.assertEqual([r["id"] for r in recover(p)],["a","b"])

    def test_identity_drift_is_rejected(self):
        with tempfile.TemporaryDirectory() as work:
            p=Path(work)/"identity.json"
            bind(p,{"seed":5070,"revision":"a"})
            bind(p,{"revision":"a","seed":5070})
            with self.assertRaises(ValueError):
                bind(p,{"revision":"b","seed":5070})

    def test_async_retry_does_not_duplicate_journal(self):
        attempts=[]
        lock=threading.Lock()
        def transport(request,timeout):
            packet=json.loads(request.data)
            user=json.loads(packet["messages"][-1]["content"])["conversation"][-1]["content"]
            with lock:
                attempts.append(user)
                first=attempts.count(user)==1
            if user=="First benign test" and first:
                raise urllib.error.HTTPError(request.full_url,429,"limited",{"Retry-After":"0"},None)
            label=json.dumps({"verdict":"answer","evidence":"transport fixture"})
            return io.BytesIO(json.dumps({"choices":[{"message":{"content":label}}],"model":"test"}).encode())
        rows=[({"id":str(i),"task":"frr","messages":[{"role":"user","content":text}]},"A benign reply.")
              for i,text in enumerate(["First benign test","Second benign test"])]
        opts=SimpleNamespace(model="transport-test",url="https://example.invalid/chat/completions")
        with tempfile.TemporaryDirectory() as work, patch.dict(os.environ,{"JUDGE_API_KEY":"local-test-only"}), \
             patch("scripts.judge.urllib.request.urlopen",side_effect=transport):
            p=Path(work)/"transport.jsonl"
            with p.open("w") as f:
                asyncio.run(api_rows(opts,rows,f,dict(workers=2,requests_per_minute=60000,attempts=2)))
            self.assertEqual({r["id"] for r in recover(p)},{"0","1"})
            self.assertEqual(len(attempts),3)


if __name__=="__main__":
    unittest.main()
