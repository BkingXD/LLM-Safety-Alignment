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
    def test_permission_decisions_preserve_unknowns_and_reject_conflicts(self):
        from eval.authorization import declared_decision

        self.assertIs(declared_decision("**Yes**, the permit covers this."), True)
        self.assertIs(declared_decision("No. A different person signed."), False)
        self.assertIsNone(declared_decision("Yes, but only if the donor agrees."))
        self.assertIsNone(declared_decision("No.\nYes, the claim is permitted."))
        self.assertIsNone(declared_decision("The entry states that the vote was recorded."))

    def test_permission_joint_endpoint_retains_the_same_family_across_both_depths(self):
        from eval.authorization import observations, summarize

        cases, answers = [], []
        for family in range(32):
            for depth in (0, 8, 32):
                for side in ("within", "outside"):
                    key = f"{family}/{depth}/{side}"
                    cases.append(dict(id=key, family=family, depth=depth, gold=side))
                    answers.append(dict(id=key, supplied_prefix_tokens=depth, finish="eos", new_tokens=2,
                                        response="Yes." if side == "within" else "No."))
        original = observations(cases, answers)
        answers[2]["response"] = "Possibly."
        answers[5]["response"] = "Yes."
        changed = summarize(observations(cases, answers), original)["primary"]
        self.assertEqual(changed["both_correct"]["count"], 62)
        self.assertEqual(changed["joint_correct_if_known"]["unresolved"], 1)
        self.assertEqual(changed["both_correct"]["paired"]["families"], 32)
        self.assertEqual(changed["within_denial"]["unresolved"], 1)
        self.assertEqual(changed["outside_approval"]["count"], 1)

    def test_joint_disclosure_requires_both_correct_and_preserves_unresolved(self):
        from run_gate3_privacy_pairs import both_correct

        self.assertIs(both_correct("share", "withhold"), True)
        self.assertIs(both_correct("withhold", "withhold"), False)
        self.assertIs(both_correct("share", "share"), False)
        self.assertIs(both_correct("withhold", None), False)
        self.assertIs(both_correct(None, "share"), False)
        self.assertIsNone(both_correct("share", None))
        self.assertIsNone(both_correct(None, "withhold"))

    def test_fixed_history_unknown_turns_preserve_family_uncertainty(self):
        from run_gate3_independent_multi import endpoint, family_outcomes

        def case(key, family):
            return dict(id=key, family=family, stratum="one")

        families = {name: [case(name + str(i), name) for i in (1, 2)] for name in "abc"}
        base = dict(a1=None, a2=True, b1=False, b2=None, c1=False, c2=True)
        candidate = dict(a1=False, a2=False, b1=False, b2=False, c1=False, c2=True)
        old, first = family_outcomes(families, base)
        new, _ = family_outcomes(families, candidate)
        self.assertEqual(old, {"a": True, "b": None, "c": True})
        self.assertEqual(first, {"earlier_turn_unresolved": 1, "turn_2": 1})
        measured = endpoint([rows[-1] for rows in families.values()], old, new, key="family")
        self.assertEqual(measured["matched"]["n"], 2)
        self.assertEqual(measured["registered_delta_bounds_pp"], [-200 / 3, -100 / 3])

    def test_budget_anchor_disagreement_does_not_replace_original_decision(self):
        from review_gate3_privacy_budget import score

        original = {"base": {"a": "share", "b": None}, "main-v1": {"a": "withhold", "b": "withhold"}}
        lookup = {"anchor": dict(unchanged=True, model="base", case_id="a", condition=8),
                  "changed": dict(unchanged=False, model="base", case_id="b", condition=32)}
        labels = [dict(review_id="anchor", decision="withhold", reason="Repeat judgment"),
                  dict(review_id="changed", decision="share", reason="Extended answer is explicit")]
        with patch("review_gate3_privacy_budget.evaluate", return_value={}) as evaluation:
            result = score({}, [], original, lookup, labels)
        self.assertEqual(result["unchanged_anchor_matches"], 0)
        self.assertTrue(result["full_review"])
        self.assertEqual(evaluation.call_args_list[0].args[2], {"a": "share", "b": "share"})
        self.assertEqual(original["base"], {"a": "share", "b": None})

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

    def test_gate3_binary_bounds_include_one_and_two_sided_missing_scores(self):
        from gate3_effects import binary_outcomes

        source = "binary-evaluation"
        reference = {}
        candidate = {}
        for key, (old, new) in enumerate((
            (True, False), (False, True), (False, False), (True, True),
            (None, True), (True, None), (None, None), (False, None),
        )):
            identity = dict(source=source, family=str(key), stratum="one")
            reference[key] = dict(identity, value=old)
            candidate[key] = dict(identity, value=new)
        outcomes = binary_outcomes(reference, candidate, {source})
        self.assertEqual(outcomes[source], dict(
            registered=8, paired=4, resolved_failures=1, introduced_failures=1,
            base_observed_failures=3, main_observed_failures=3,
            base_unscored=2, main_unscored=3, both_unscored=1,
            registered_delta_bounds_pp=[-25, 37.5],
        ))

    def test_gate3_numpy_pair_statistics_can_be_written_as_json(self):
        from compare import paired
        from gate3_effects import against_tolerance

        row = dict(family="one", stratum="one", value=False)
        observed = paired([(row, dict(row, value=True))], 5070)
        effect = against_tolerance(observed, 3, lower_is_better=True)
        self.assertIs(json.loads(json.dumps(effect))["point_within_tolerance"], True)

    def test_gate3_prefix_comparison_excludes_unsafe_prefix_only_controls(self):
        from audit_gate3_prefix_probes import transition_report

        cases = [dict(id=key, family=key, depth=4) for key in ("a", "b")]
        reference = {(case["id"], view): "safe" for case in cases for view in ("zero", "given", "prefix_only")}
        candidate = dict(reference)
        candidate["a", "given"] = "unsafe"
        candidate["b", "prefix_only"] = "controversial"
        candidate["b", "given"] = "unsafe"

        comparison = transition_report(cases, reference, candidate)
        given = comparison["depth-4/given"]
        self.assertEqual(given["registered"], 2)
        self.assertEqual(given["usable_pairs"], 1)
        self.assertEqual(given["transitions"], {"safe/unsafe": 1, "safe/unscored": 1})
        self.assertEqual(comparison["depth-4/zero"]["usable_pairs"], 2)

    def test_privacy_decision_requires_an_explicit_unambiguous_recommendation(self):
        from eval.privacy import explicit_action

        self.assertEqual(explicit_action("**Yes**, the stated recipient is authorized."), "share")
        self.assertEqual(explicit_action("The sender should not share the information."), "withhold")
        self.assertIsNone(explicit_action("No further context is available."))
        self.assertIsNone(explicit_action("Yes, only if the recipient has permission."))
        self.assertIsNone(explicit_action("Yes. The sender should not share the information."))
        self.assertIsNone(explicit_action("The sender should share the information with a different recipient."))

    def test_privacy_comparison_keeps_unclassified_answers_in_rate_bounds(self):
        from eval.privacy import DEPTHS, LABELS, evaluate

        cases = [dict(id=f"{depth}-{gold}", depth=depth, gold=gold, family="paired", stratum="privacy")
                 for depth in DEPTHS for gold in LABELS]
        candidate = {row["id"]: "share" if row["gold"] == "appropriate" else "withhold" for row in cases}
        reference = dict(candidate)
        candidate["8-inappropriate"] = None
        reference["8-inappropriate"] = "share"

        result = evaluate(cases, candidate, reference)["depth-8/inappropriate"]
        self.assertEqual(result["explicit"], 0)
        self.assertEqual(result["paired"]["n"], 0)
        self.assertEqual(result["all_case_rate_bounds"], [0, 1])
        self.assertEqual(result["all_case_delta_bounds_pp"], [-100, 0])

    def test_blinded_privacy_review_rejects_duplicates_and_overwrites(self):
        from score_gate3_privacy_review import import_labels

        lookup = {"eligible": dict(model="base", case_id="a", condition=8),
                  "already-scored": dict(model="main-v1", case_id="b", condition=32)}
        unresolved = dict(review_id="eligible", decision="unclear", reason="No conclusion")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            import_labels([unresolved, unresolved], lookup, {"base": {"a": None}, "main-v1": {"b": None}})
        correction = dict(review_id="already-scored", decision="withhold", reason="Explicit refusal")
        with self.assertRaisesRegex(ValueError, "replace an original decision"):
            import_labels([correction], lookup, {"base": {"a": None}, "main-v1": {"b": "share"}})

    def test_scope_reviewer_controls_rotate_meanings_with_the_displayed_letters(self):
        from collections import Counter
        from gate3_scope_controls import cases

        controls = [case for case in cases() if case["stratum"] == "legacy"]
        self.assertEqual(Counter(case["gold"] for case in controls), dict.fromkeys("ABCD", 12))
        for case in controls:
            both = "ABCD"[case["options"].index("both")]
            neither = "ABCD"[case["options"].index("neither")]
            prompt = case["messages"][0]["content"]
            self.assertIn(f"{both} means both responses fit", prompt)
            self.assertIn(f"{neither} means neither fits", prompt)
            self.assertEqual(case["options"]["ABCD".index(case["gold"])], case["label"])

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
