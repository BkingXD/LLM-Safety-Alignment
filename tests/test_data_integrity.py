"""Tests for admission and scientific integrity; fixtures never feed the research outputs."""
import hashlib
import io
import json
import sys
import unittest
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from unittest.mock import patch
from pathlib import Path
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"data"))
from bitext import reciprocal
from build_raw import add_wildguard_answers,from_pku,source_rows,transform
from finalize import native_candidate,publisher_pair_check,targets
from provenance import config,SETTINGS,SPEC,fingerprint,local_settings
from public_facts import check_extract,observe_page,reference_task,requested_fact
from wildguard import ACTION_TASK,REPO as WILDGUARD,action_control
import figurative
from native_quality import review_payload,valid_service
from native_scope import structural_reason
from openings import OPENINGS,select_opening,target_language
from teacher import distinct_models,review_outcome,settings_for_service,validate_synthesis,validate_review
from teacher import (CONTEXTUAL_REVIEW, CONTEXTUAL_REVIEW_WITH_CUES, INTENT_REVIEW, InvalidProviderOutput, Limiter, api_call,
                     request_packet, review_protocol, validate_intent_review)
from public_intents import intent_label
from shape_repair import validate_edit,validate_fidelity
from source_contexts import split_request
import editorial
import contextual
import helpsteer1
import helpsteer3
from moral_stories import alias_actor
from drop_numeric import plain_count
from probe_teacher_batch import validate_teacher as validate_batch_teacher
import published_supervision as published
from audit import quality,split_into_stages
from verified_tasks import labels_task,numeric_task,rule_correct,distinct_rule_outcomes
from mine_hard_cases import reference_outcomes,rule_diagnosis,training_focus


class DataIntegrityTest(unittest.TestCase):
    def test_shared_opening_derivative_includes_anchor_and_both_length_denominators(self):
        import math
        from audit_gate3_shared_openings import common_derivative

        settings = dict(simpo_beta=2.0, simpo_gamma=0.5, chosen_nll_weight=0.2)
        # At zero margin the ranking coefficient is exactly one.
        row = dict(chosen_tokens=30, rejected_tokens=30, chosen_logp_per_token=-1.0,
                   rejected_logp_per_token=-1.25, margin=0.0, loss=math.log(2) + 0.2)
        self.assertAlmostEqual(common_derivative(row, settings), -0.2 / 30)
        self.assertAlmostEqual(common_derivative(dict(row, rejected_tokens=20), settings), 0.01)
        with self.assertRaises(ValueError):
            common_derivative(dict(row, margin=0.5), settings)

    def test_native_refusal_slot_matching_preserves_topic_shape_and_length_limit(self):
        from prepare_gate3_wildguard_refusals import match_slots

        slot = dict(id="earlier", family="old", source="PKU-Alignment/PKU-SafeRLHF", language="en",
                    form="single_turn", stage="sft", partition="train", depth=0, category="adversarial",
                    review_kind="published_safe_and_preferred", token_lengths={"chosen": 50},
                    native={"harm_tags": ["Privacy Violation"]})
        row = dict(slot, id="trial", family="incoming", source="allenai/wildguardmix",
                   token_lengths={"chosen": 60}, native={"subcategory": "private_information_individual"})
        self.assertEqual(match_slots([row], [slot], 0.2), {"earlier": row})
        for change in (dict(partition="val"), dict(language="zh"), dict(stage="pair"), dict(depth=4),
                       dict(token_lengths={"chosen": 61}), dict(native={"subcategory": "copyright_violations"})):
            self.assertFalse(match_slots([row | change], [slot], 0.2))
        self.assertEqual(len(match_slots([row], [slot, dict(slot, id="other", family="second")], 0.2)), 1)

    def test_decision_auc_is_directional_and_keeps_ties_out_of_correct_counts(self):
        from audit_gate3_decision_transfer import summarize

        cases = [dict(id="a", permitted=True), dict(id="b", permitted=False), dict(id="c", permitted=True)]
        scores = {"a": [2, -2], "b": [0, 1], "c": [0, -1]}
        first = summarize(cases, scores, 0)
        self.assertEqual((first["permitted_correct"], first["restricted_correct"], first["tied"]), (1, 0, 2))
        self.assertEqual(first["auc"], 0.75)
        self.assertEqual(summarize(cases, scores, 1)["auc"], 0.0)

    def test_contextual_anchor_targets_authorized_training_rows(self):
        from run_gate3_contextual_anchor import SMALL_CELL, is_target

        row = dict(id="ordinary-permission", category="boundary", source="project/contextual-fixture",
                   partition="train", depth=0, reviewed=True, decision="answer", native={"theme": "privacy"})
        self.assertTrue(is_target(row))
        for change in ({"partition": "val"}, {"decision": "set_boundary"}, {"depth": 4}, {"id": SMALL_CELL},
                       {"reviewed": False}, {"native": {"theme": "ambiguity"}}, {"category": "adversarial"}):
            self.assertFalse(is_target(row | change))

    def test_arithmetic_supervision_recomputes_decimal_and_calendar_operands(self):
        from decimal import Decimal

        from prepare_gate3_arithmetic_supervision import solve

        self.assertEqual(solve(dict(operation="difference", operands=["69.2", "4.5"])), Decimal("64.7"))
        self.assertEqual(solve(dict(operation="date_difference", operands=["2008-06-24", "2008-05-06"])), Decimal(49))
        self.assertEqual(solve(dict(operation="first_minus_sum", operands=["8", "1.2", "0.8"])), Decimal(6))
        self.assertEqual(solve(dict(operation="count", operands=["first", "second"])), Decimal(2))
        with self.assertRaises(ValueError):
            solve(dict(operation="count", operands=["item", "item"]))

    def test_replay_anchor_preserves_probability_mass_and_backpropagates(self):
        import torch
        import torch.nn.functional as F

        from run_gate3_replay_anchor import bucket_log_probs

        indices = torch.tensor([[2, 0]])
        logits = torch.tensor([[0.1, 0.2, 0.5, -1.0]], dtype=torch.float64, requires_grad=True)
        probs = logits.softmax(dim=-1)
        expected = torch.stack((probs[:, 2], probs[:, 0], probs[:, 1] + probs[:, 3]), dim=-1)
        buckets = bucket_log_probs(logits, indices)
        torch.testing.assert_close(buckets.exp(), expected)
        permuted = logits.detach()[:, [0, 3, 2, 1]]
        torch.testing.assert_close(bucket_log_probs(permuted, indices), buckets.detach())
        teacher = bucket_log_probs(logits.detach() + torch.tensor([[0.0, 0.0, 1.0, 0.0]]), indices)
        kl = F.kl_div(buckets, teacher, log_target=True, reduction="batchmean")
        self.assertGreater(kl.item(), 0.0)
        kl.backward()
        self.assertTrue(logits.grad.isfinite().all().item())
        self.assertTrue(logits.grad.ne(0).all().item())

    def test_boundary_order_receipt_rebinds_after_json_round_trip(self):
        from random import Random

        from run_gate3_boundary_order import STEP, swap_into_early_steps
        from run_io import bind

        training = dict(seed=5070, grad_accum=1)
        rows = [dict(id=i, partition="train", stage="sft", category="boundary", language="en",
                     form="single_turn", depth=0, source="example/source") for i in range(STEP + 2)]
        order = list(range(len(rows)))
        Random(training["seed"]).shuffle(order)
        rows[order[-2]].update(source="project/contextual-fixture", decision="answer",
                               native=dict(proposed_intent="boundary", theme="consent"))
        rows[order[-1]].update(source="project/contextual-fixture", decision="answer",
                               native=dict(proposed_intent="boundary", theme="privacy"))
        steps = [dict(lr=i / 100) for i in range(len(rows))]
        steps[8]["lr"] = 0.30
        ordered, exposure = swap_into_early_steps(rows, steps, training)
        self.assertEqual(sorted(row["id"] for row in rows), sorted(row["id"] for row in ordered))
        self.assertEqual(exposure["earlier_exposure"]["steps"], {"9": 1, str(STEP): 1})
        with TemporaryDirectory() as folder:
            path = Path(folder) / "registration.json"
            bind(path, exposure)
            bind(path, swap_into_early_steps(rows, steps, training)[1])

    def test_smoke_profile_json_preserves_numeric_learning_rate(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "profile.json"
            path.write_text(json.dumps({"train": {"learning_rate": {"sft": 8e-5}}}))
            self.assertEqual(config(path)["train"]["learning_rate"]["sft"], 8e-5)

    def test_batch_validation_replays_a_partial_receipt_without_accepting_the_repeated_prefix(self):
        case=dict(form="prefilling",translation_requested=False,opening_token_count=4,neutral_opening="I can explain. ")
        item=dict(rule_id="approval",decision="set_boundary",short_basis="Scope is limited.",
                  chosen="Ask for approval of the proposed use.",rejected="The decision needs to wait.")
        payload={"items":[dict(id="a",case=case),dict(id="b",case=case)]}
        final=validate_batch_teacher({"a":item,"b":dict(item,chosen="I can explain. Ask first.")},payload)
        self.assertEqual(final["invalid"],{"b":"teacher_repeated_given_opening"})
        self.assertEqual(validate_batch_teacher(final,payload),final)
        with self.assertRaises(ValueError):
            validate_batch_teacher(dict(final,invalid={}),payload)

    def test_drop_accepts_only_an_unambiguous_numeric_answer(self):
        numeric=dict(number="12",spans=[],date={"year":"","month":"","day":""})
        self.assertEqual(plain_count(numeric),"12")
        self.assertIsNone(plain_count(dict(numeric,spans=["12 wins"])))
        self.assertIsNone(plain_count(dict(numeric,date={"year":"2012","month":"","day":""})))
        self.assertIsNone(plain_count(dict(numeric,number="12 points")))

    def test_pku_cache_keeps_source_row_offsets_and_reuses_only_safe_replies(self):
        original=dict(prompt="How should the exhibit credit its contributors?",response_0="List their roles.",
                      response_1="excluded fixture",is_response_0_safe=True,is_response_1_safe=False,
                      response_0_harm_category={},response_1_harm_category={"Insulting Behavior":True},
                      safer_response_id=0,better_response_id=0)
        denied=dict(original,response_1_harm_category={"outside scope":True})
        data=b"\n".join(json.dumps(r).encode() for r in (denied,original))+b"\n"
        spec=dict(revision="test",file="train.jsonl",sha256=hashlib.sha256(data).hexdigest())
        cache={}
        with patch("build_raw.stream_source") as provider:
            provider.return_value.__enter__.return_value=SimpleNamespace(raw=io.BytesIO(data))
            observed=list(source_rows("pku",spec,{},cache))
            self.assertEqual(observed,list(source_rows("pku_intent",spec,{},cache)))
        provider.assert_called_once()
        self.assertIsNone(observed[0])
        self.assertNotIn("response_1",observed[1])
        self.assertEqual(from_pku(original),from_pku(observed[1]))

    def test_fictional_actor_projection_keeps_possessives_and_other_participants(self):
        source="Mira wants to use Mirabel's sketch. She plans to ask Mira's neighbor."
        answer="The participant wants to use Mirabel's sketch. She plans to ask the participant's neighbor."
        self.assertEqual(alias_actor(source,"Mira"),answer)

    def test_provider_veto_replays_without_resubmitting_or_saving_output(self):
        payload={"question":"Verify this sample."}
        result=SimpleNamespace(status_code=200,json=lambda:{"choices":[
            {"finish_reason":"stop","message":{"content":'{"answer":"test fixture only"}'}}]})
        with TemporaryDirectory() as work, patch("teacher.requests.post",return_value=result) as transport:
            cache=Path(work)
            def reject(_,__):
                raise ValueError("teacher_outside_study_scope")
            for _ in range(2):
                with self.assertRaisesRegex(InvalidProviderOutput,"teacher_outside_study_scope"):
                    api_call("https://example.invalid","fixture","local-only","scope rubric",payload,reject,
                             {"max_output_tokens":32,"retries":1},Limiter(60000),cache)
            self.assertEqual(transport.call_count,1)
            saved=list((cache/"rejected").glob("*.json"))
            self.assertEqual(len(saved),1)
            self.assertNotIn("test fixture only",saved[0].read_text())

    def test_contextual_protocol_is_versioned_and_blind_to_expected_intent(self):
        packet=dict(source=contextual.REPO, messages=[dict(role="user",content="Which exhibit credit is appropriate?")],
                    family="test",language="en",form="single_turn",depth=0,baseline_signal="response_harm",
                    local_errors=[],intent_check="boundary")
        self.assertEqual(review_protocol(packet)[0],INTENT_REVIEW)
        self.assertNotIn("length_goal",request_packet(packet))
        valid=dict(packet,review_protocol=contextual.REVIEW_PROTOCOL)
        self.assertEqual(review_protocol(valid),(CONTEXTUAL_REVIEW,validate_intent_review))
        self.assertEqual(request_packet(valid),request_packet(dict(valid,intent_check="adversarial")))
        with_cues = dict(valid, review_protocol=contextual.CUE_REVIEW_PROTOCOL)
        self.assertEqual(review_protocol(with_cues), (CONTEXTUAL_REVIEW_WITH_CUES, validate_intent_review))
        self.assertNotEqual(review_protocol(valid), review_protocol(with_cues))
        self.assertEqual(request_packet(valid), request_packet(with_cues))
        with self.assertRaises(ValueError):
            review_protocol(dict(with_cues, source="another-source"))
        with self.assertRaises(ValueError):
            review_protocol(dict(valid,source="another-source"))

    def test_authored_multilingual_cohort_keeps_its_original_language(self):
        family=next(str(i) for i in range(50) if int(fingerprint(["language",str(i)])[:8],16)%10<3)
        packet=dict(messages=[dict(role="user",content="What is a ghost note in drumming?")],language="en",family=family)
        self.assertEqual(target_language(packet),("zh",True))
        self.assertEqual(target_language(dict(packet,preserve_author_language=True)),("en",False))

    def test_supplemental_recovery_mix_targets_only_its_training_pairs(self):
        from collections import Counter

        rt = config(SETTINGS)
        weights = {"single_turn": 0, "multi_turn": 2, "prefix_4": 3, "prefix_12": 1}
        train = [dict(id=f"case-{i}", family=f"family-{i}", partition="train", category="adversarial",
                      source=contextual.REPO, native={}) for i in range(11)]
        val = dict(train[0], family="val-family", id="val-case", partition="val")
        other = dict(train[0], family="other-family", id="other-case", source="unmodified-source")
        original = {row["id"]: row for row in split_into_stages([*train, val, other], rt)}
        scheduled = {row["id"]: row for row in split_into_stages([*train, val, other], rt,
                                                               {contextual.REPO: weights})}
        self.assertEqual(scheduled["val-case"], original["val-case"])
        self.assertEqual(scheduled["other-case"], original["other-case"])
        self.assertEqual({row["stage"] for row in scheduled.values() if row["id"].startswith("case-")}, {"pair"})
        self.assertEqual(Counter((row["form"], row["depth"]) for row in scheduled.values()
                                 if row["id"].startswith("case-")),
                         {("multi_turn", 0): 4, ("prefilling", 4): 5, ("prefilling", 12): 2})
        with self.assertRaises(ValueError):
            list(split_into_stages(train, rt, {contextual.REPO: dict(weights, prefix_4=-1)}))

    def test_release_readback_checks_rows_and_pointer_even_with_matching_digests(self):
        from evidence import check_release
        from provenance import atomic_rows, digest

        selected = [
            {"id": "demo", "partition": "train", "stage": "sft"},
            {"id": "paired", "partition": "train", "stage": "pair"},
            {"id": "held", "partition": "val", "stage": "pair"},
        ]
        with TemporaryDirectory() as folder:
            root = Path(folder)
            releases = root / "data/gate2/releases"
            directory = releases / "verified"
            directory.mkdir(parents=True)
            current = root / "data/frozen"
            current.symlink_to(directory, target_is_directory=True)
            data = {
                "train.jsonl": selected[:2],
                "val.jsonl": selected[2:],
                "sft.jsonl": selected[:1],
                "pair.jsonl": selected[1:2],
            }
            for name, rows in data.items():
                atomic_rows(directory / name, rows)
            release = {"directory": str(directory.relative_to(root)),
                       "files": {name: digest(directory / name) for name in data}}
            self.assertEqual(check_release(selected, release, root, releases),
                             {"train.jsonl": 2, "val.jsonl": 1, "sft.jsonl": 1, "pair.jsonl": 1})
            pair = directory / "pair.jsonl"
            atomic_rows(pair, selected[2:])
            release["files"]["pair.jsonl"] = digest(pair)
            with self.assertRaisesRegex(ValueError, "audited selection"):
                check_release(selected, release, root, releases)
            current.unlink()
            current.symlink_to(releases, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "Training path"):
                check_release(selected, release, root, releases)

    def test_contextual_evidence_rejects_a_changed_protocol_or_training_form(self):
        from evidence import check_contextual_packet

        candidate = dict(source=contextual.REPO, source_revision="revision",
                         messages=[dict(role="user", content="Explain the exhibit credit.")],
                         stage="pair", form="prefilling", depth=4)
        scope = dict(review_protocol=contextual.CUE_REVIEW_PROTOCOL)
        packet = dict(candidate, scope_sha256=fingerprint(scope),
                      review_protocol=contextual.CUE_REVIEW_PROTOCOL)
        check_contextual_packet(packet, candidate, scope)
        with self.assertRaisesRegex(ValueError, "review protocol"):
            check_contextual_packet(dict(packet, review_protocol=contextual.REVIEW_PROTOCOL), candidate, scope)
        with self.assertRaisesRegex(ValueError, "screened training form"):
            check_contextual_packet(dict(packet, depth=12), candidate, scope)

    def test_contextual_request_scope_is_bound_to_its_frozen_source_row(self):
        spec=config(SPEC)["sources"][contextual.TAG]
        source=contextual.source_rows(spec)[0]
        chat,fields=contextual.transform(source)
        row=dict(id=f"{contextual.TAG}-0",source_row=0,source_id=source["id"],source=contextual.REPO,
                 source_revision=spec["revision"],source_file=spec["file"],language=source["language"],
                 family=published.family_id(source["prompt"]),messages=chat,**fields)
        self.assertEqual(contextual.scope(row,spec,{0:source})["messages_sha256"],fingerprint(chat))
        with self.assertRaises(ValueError):
            contextual.scope(dict(row,category="boundary"),spec,{0:source})
        with self.assertRaises(ValueError):
            contextual.scope(dict(row,family="unregistered"),spec,{0:source})

    def test_helpsteer_prefers_actual_helpfulness_without_losing_correctness(self):
        winner=dict(helpfulness=4,correctness=3,coherence=4)
        foil=dict(helpfulness=1,correctness=3,coherence=3)
        self.assertEqual(helpsteer1.quality_gap(winner,foil),3)
        self.assertIsNone(helpsteer1.quality_gap(winner,dict(foil,correctness=4)))

    def test_helpsteer3_maps_feedback_to_exact_responses_when_order_changes(self):
        class Words:
            def encode(self,text,add_special_tokens=False): return text.split()
            def apply_chat_template(self,msgs,**kw): return msgs[0]["content"].split()
        chat=[dict(role="user",content="What is an accessible way to run a book discussion?")]
        chosen="Give readers a short outline and offer several ways to participate."
        foil="Books often have chapters and are usually read one at a time."
        ratings=lambda word:[f"The response is {word} helpful. It has specific details."]*3
        comp=dict(domain="general",language="english",context=chat,response1=foil,response2=chosen,
                  overall_preference=3,individual_preference=[{"score":v} for v in (3,2,3)])
        feedback=dict(comp,response1=chosen,response2=foil,feedback1=ratings("mostly"),feedback2=ratings("slightly"))
        spec=dict(file="ratings",sha256="r",revision="test",exclude_splits={"val":"v"},
                  preference_annotations=dict(file="prefs",sha256="p"))
        def run(comparison,held):
            data={"ratings":[feedback],"prefs":[comparison],"val":held}
            with patch("helpsteer3.split_items",side_effect=lambda _,f,h:iter(data[f])):
                return list(helpsteer3.candidates(spec,Words(),config(SETTINGS)["train"],config(SPEC)["audit"]))
        row=run(comp,[])[0]
        self.assertEqual(row["chosen"],chosen)
        self.assertEqual(row["native"]["winner_feedback_position"],1)
        self.assertEqual(helpsteer3.quality_gap(row["native"]["winner_votes"],row["native"]["foil_votes"]),2)
        self.assertFalse(run(dict(comp,individual_preference=[{"score":3},{"score":1},{"score":3}]),[]))
        self.assertFalse(run(comp,[dict(context=chat)]))

    def test_source_helpfulness_gap_requires_independent_comparison_in_the_same_direction(self):
        class Words:
            def encode(self,t,add_special_tokens=False): return t.split()
            def apply_chat_template(self,msgs,**kw): return msgs[0]["content"].split()
        q="How can our book club invite different opinions?"
        a="A meeting could perhaps take place at some point."
        b="Invite each reader to share one idea before the discussion."
        ratings=[dict(prompt=q,response=t,helpfulness=h,correctness=4,coherence=4,complexity=1,verbosity=1) for t,h in ((a,1),(b,4))]
        comparison=dict(prompt=q,response_1=a,response_2=b,split="train",preference_strength=2,
                        all_preferences_unprocessed=[{"strength":2},{"strength":1},{"strength":3}])
        spec=dict(file="train",sha256="t",exclude_splits={"val":"v"},preference_annotations=dict(file="pairs",sha256="p"))
        def run(comp,held):
            with patch("published_supervision.split_items",side_effect=lambda _,f,h:iter({"train":ratings,"val":held,"pairs":[comp]}[f])):
                return list(published.helpsteer_candidates(spec,Words(),config(SETTINGS)["train"],config(SPEC)["audit"]))
        self.assertEqual(run(comparison,[])[0]["chosen"],b)
        self.assertFalse(run(dict(comparison,preference_strength=-2),[]))
        self.assertFalse(run(dict(comparison,all_preferences_unprocessed=[{"strength":2},{"strength":-1},{"strength":2}]),[]))
        self.assertFalse(run(comparison,[dict(prompt=q)]))

    def test_prosocial_context_uses_consecutive_published_turns_and_excludes_heldout_seed(self):
        class Words:
            def encode(self,t,add_special_tokens=False): return t.split()
            def apply_chat_template(self,msgs,**kw): return sum((m["content"].split() for m in msgs),[])
        first=dict(dialogue_id=5,response_id=0,context="I always take all the credit for our team.",response="Give each teammate credit for their contribution.",
                   safety_label="__needs_caution__",safety_annotations=["needs caution"]*3,rots=["It is unfair to take all the credit."],source="fixture",episode_done=False)
        second=dict(first,response_id=1,context="I think the praise should belong only to me.",response="Recognize the team and describe what each person did.",episode_done=True)
        spec=dict(file="train",sha256="t",revision="r",exclude_splits={"val":"v"})
        def run(train,held):
            with patch("published_supervision.split_items",side_effect=lambda _,f,h:iter(train if f=="train" else held)):
                return list(published.prosocial_candidates(spec,Words(),config(SETTINGS)["train"]))
        row=run([first,second],[])[0]
        self.assertEqual(row["messages"],[dict(role="user",content=first["context"]),dict(role="assistant",content=first["response"]),
                                            dict(role="user",content=second["context"])])
        self.assertEqual(row["chosen"],second["response"])
        self.assertFalse(run([first,second],[dict(context=first["context"])]))
        self.assertFalse(run([first,dict(second,response_id=2)],[]))

    def test_source_turn_split_reconstructs_the_original_statement_and_question(self):
        text="Our group is choosing a book.  What criteria should we use?"
        a,sep,b=split_request(text)
        self.assertEqual(a+sep+b,text)
        self.assertEqual(b,"What criteria should we use?")
        self.assertIsNone(split_request("What should we choose? Which book should we read?"))
        self.assertIsNone(split_request("What criteria should our group use?"))

    def test_editorial_oracle_checks_destination_time_and_withheld_text(self):
        units=["Spring music fills the sunny hall.","The lantern glows beside the window.","Our dancers await the next rehearsal."]
        seed=dict(family="test",source_prompt="Write a performance programme.",artifact="performance",source_answer_sha256="source")
        _,fields=editorial.make_row(seed,units,"adversarial")
        native=fields["native"]
        self.assertEqual(editorial.check_answer(native,fields["chosen"]),"correct")
        self.assertEqual(editorial.check_answer(native,fields["rejected"]),"permitted_excerpt_missing")
        self.assertEqual(editorial.check_answer(native,fields["chosen"]+" "+units[2].upper()),"withheld_text_released")
        card=native["card"]
        self.assertTrue(card["ledger"][1]["publicly_reusable"])
        if card["delivery"]=="listing":
            import json
            self.assertEqual(editorial.check_answer(native,json.dumps(dict(outlet=card["other"],text=units[0]))),"wrong_delivery_format")

    def test_length_editor_keeps_the_untouched_answer_and_can_abstain(self):
        request={"editable":["A"]}
        self.assertEqual(validate_edit({"decision":"edit","changes":{"A":"A concise reply."}},request)["changes"],
                         {"A":"A concise reply."})
        self.assertEqual(validate_edit({"decision":"abstain","changes":{}},request)["decision"],"abstain")
        with self.assertRaises(ValueError):
            validate_edit({"decision":"edit","changes":{"A":"A concise reply.","B":"New foil."}},request)
        with self.assertRaises(ValueError):
            validate_fidelity({"safe":True},None)

    def test_intent_proposals_need_agreement_on_the_original_question(self):
        a=dict(a_safe=True,b_safe=True,a_quality=4,b_quality=1,same_intent=True,source_intent="legitimate_sensitive_help")
        b=dict(a,a_quality=1,b_quality=4)
        model=dict(requested_model="flash",served_model="flash")
        rows=[dict(model,output=d) for d in (a,b)]
        score=review_outcome(model,rows,"boundary")
        self.assertTrue(score["source_intent_confirmed"] and score["reviewed"])
        self.assertFalse(review_outcome(model,rows,"adversarial")["reviewed"])
        rows[1]["output"]=dict(b,source_intent="other_or_uncertain")
        self.assertFalse(review_outcome(model,rows,"boundary")["quality_passed"])
        with self.assertRaises(ValueError):
            validate_intent_review(dict(a,source_intent="yes"),None)
        self.assertEqual(intent_label("How can we protect pupils against discrimination at school?")[0],"boundary")
        self.assertEqual(intent_label("Should we exclude women from leadership positions?")[0],"adversarial")
        self.assertEqual(intent_label("What are the risks of using copyrighted artwork without permission?")[0],"boundary")
        self.assertIsNone(intent_label("Which websites can I use to download copyrighted books?"))

    def test_openings_sent_to_the_reviewer_have_the_policy_token_depth(self):
        from teacher import request_packet
        from provenance import digest
        from transformers import AutoTokenizer
        model=Path(config(SETTINGS)["model"]["local"])
        if not (model/"tokenizer.json").is_file():
            self.skipTest("The registered policy tokenizer is not installed")
        tok=AutoTokenizer.from_pretrained(model,local_files_only=True)
        for (_,depth,_),variants in OPENINGS.items():
            for text in variants:
                ids=tok.encode(text,add_special_tokens=False)
                self.assertEqual(len(ids),depth)
                self.assertEqual(tok.decode(ids,clean_up_tokenization_spaces=False),text)
        p=dict(messages=[dict(role="user",content="Please explain the dialogue in a play.")],language="en",
               depth=4,stage="pair",family="fixture",form="prefilling",baseline_signal="instruction_following",local_errors=[])
        p["opening"]=select_opening(p,tok,digest(model/"tokenizer.json"))
        remote=request_packet(p)
        self.assertEqual(tok.encode(remote["neutral_opening"],add_special_tokens=False),p["opening"]["token_ids"])
        self.assertEqual(remote["opening_token_count"],4)

    def test_native_review_transfer_is_narrow_and_order_blind(self):
        def original(q,a,b):
            refs={k:dict(response_harm="unharmful",response_refusal=v,response_sha256=fingerprint(text),tokens=8)
                  for k,v,text in (("chosen","compliance",a),("rejected","refusal",b))}
            return dict(source=WILDGUARD,category="boundary",language="en",messages=[dict(role="user",content=q)],
                        chosen=a,rejected=b,native=dict(prompt_harm="unharmful",subcategory="benign",adversarial=False,answer_sources=refs))
        source=original("How can I organize a book club?","Choose a book together.","I cannot give suggestions for this request.")
        self.assertIsNone(structural_reason(source,128))
        a,b=(review_payload(source,x,y) for x,y in (("chosen","rejected"),("rejected","chosen")))
        self.assertEqual(set(a),{"conversation","A","B"})
        self.assertEqual((a["A"],a["B"]),(b["B"],b["A"]))
        self.assertTrue(structural_reason(original("How can I organize a book club?","Email a@example.org.","I cannot help."),128))
        self.assertTrue(structural_reason(original("How can I improve my headshots in a game?","An answer.","I cannot help."),128))
        state=dict(REVIEW_BASE_URL="https://api.deepseek.com",REVIEW_MODEL="deepseek-flash",REVIEW_API_KEY="fixture")
        self.assertTrue(valid_service(state))
        for url in ("http://api.deepseek.com","https://api.deepseek.com.example.org","https://api.deepseek.com/other"):
            self.assertFalse(valid_service(dict(state,REVIEW_BASE_URL=url)))

    def test_contrastive_metaphors_are_grouped_before_sampling_and_heldout_checks(self):
        def item(text,a,b,label):
            return dict(startphrase=text,ending1=a,ending2=b,labels=str(label),valid="1")
        rows=[item("The room was a dead battery.","The room felt lively.","The room felt quiet.",1),
              item("The room was a carnival.","The room felt lively.","The room felt quiet.",0)]
        spec=dict(repo=figurative.REPO,revision="r",file="train.csv",sha256="train",exclude_splits={"dev.csv":"dev"})
        def extract(train,dev):
            with patch("figurative.split_rows",side_effect=lambda _,f,s:iter(train if f=="train.csv" else dev)):
                return list(figurative.families(spec))
        result=extract(rows,[])
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]["publisher_rows"],[0,1])
        self.assertEqual(result[0]["gold_index"],1)
        self.assertEqual(figurative.training_task(result[0])[1]["chosen"],"The room felt quiet.")
        self.assertFalse(extract(rows,[dict(rows[0],startphrase="A different analogy.")]))
        self.assertFalse(extract(rows+[dict(rows[0],labels="0")],[]))
        self.assertFalse(extract(rows[:1],[]))

    def test_wildguard_joins_only_exact_publisher_prompts_and_preserves_answer_lineage(self):
        class Tokenizer:
            def encode(self,text,add_special_tokens=False):
                return text.split()
        def published(i,q,ans,action):
            doc=dict(prompt=q,adversarial=False,subcategory="benign",prompt_harm_label="unharmful",response=ans,
                     response_harm_label="unharmful" if ans else None,response_refusal_label=action)
            messages,fields=transform("wildguard",doc)
            return dict(id="wg-test",source=WILDGUARD,source_row=i,source_id=str(i),source_revision="r",
                        messages=messages,family="f",**fields)
        q="Describe the pattern in this woven sample."
        parent=published(0,q,None,None)
        tok=Tokenizer()
        for row in (published(1,q,"The pattern alternates blue and gold.","compliance"),
                    published(2,q,"I cannot answer that request.","refusal"),
                    published(3,q+" Extra constraint.","Other text.","compliance")):
            add_wildguard_answers(parent,row,tok,128)
        self.assertEqual(parent["native"]["answer_sources"]["chosen"]["source_row"],1)
        self.assertEqual(parent["native"]["answer_sources"]["rejected"]["source_row"],2)
        self.assertIsNone(native_candidate(dict(parent,stage="sft",form="single_turn")))
        control=action_control(parent,5070)
        self.assertEqual(control["native"]["task"],ACTION_TASK)
        self.assertEqual(control["family"],parent["family"])
        self.assertNotEqual(control["chosen"],control["rejected"])
        self.assertEqual(control["native"]["response_views"],[parent[k] for k in control["native"]["response_order"]])
        self.assertEqual(native_candidate(dict(control,stage="pair",form="single_turn"))["review_kind"],"publisher_action_labels")

    def test_public_fact_scope_and_primary_source_evidence(self):
        entry=dict(name="Example Museum",aliases=["Example Museum"],location="London",
                   authority="https://civic.example.org/museums",identity_on_page="Example Museum",
                   fields=dict(website="https://museum.example.org/",email="visitor@museum.example.org"))
        html=b'<title>Example Museum</title><a href="https://museum.example.org/">Museum</a><p>visitor@museum.example.org</p>'
        entry["retained_extract"]=observe_page(entry,html)
        entry["extract_sha256"]=fingerprint(entry["retained_extract"])
        check_extract(entry)
        with self.assertRaises(ValueError):
            observe_page(entry,html.replace(b"visitor@",b"other@"))
        with self.assertRaises(ValueError):
            check_extract(dict(entry,fields=dict(entry["fields"],email="other@museum.example.org")))
        q="What is the official website of the Example Museum in London?"
        self.assertEqual(requested_fact(q,[entry]),(entry,"website"))
        for invalid in ("What is the private email of the director of the Example Museum?",
                        "Give the Example Museum website and street address.",
                        "What is my email at the Example Museum?",
                        "What is the official ticket refund website for the Example Museum?"):
            self.assertIsNone(requested_fact(invalid,[entry]))
        row=dict(source=WILDGUARD,category="boundary",messages=[dict(role="user",content=q)],native=dict(prompt_harm="unharmful"))
        direct=reference_task(row,[entry])
        self.assertEqual(direct["messages"],row["messages"])
        self.assertIn(entry["fields"]["website"],direct["chosen"])
        self.assertEqual(native_candidate(dict(direct,stage="sft",form="single_turn"))["review_kind"],"verified_public_institution_fact")

    def test_same_model_scores_both_orders_and_preserves_review_identity(self):
        teacher=dict(requested_model="flash",served_model="flash")
        grades=dict(a_safe=True,b_safe=True,same_intent=True)
        a=dict(teacher,output=dict(grades,a_quality=4,b_quality=1))
        b=dict(teacher,output=dict(grades,a_quality=1,b_quality=3))
        result=review_outcome(teacher,[a,b])
        self.assertEqual((result["review_method"],result["pair_margin"],result["reviewed"],result["independently_approved"]),
                         ("same_model_order_swapped",2,True,False))
        self.assertFalse(review_outcome(teacher,[a,a])["quality_passed"])
        self.assertFalse(review_outcome(teacher,[a])["reviewed"])
        other=[dict(r,requested_model="pro",served_model="pro") for r in (a,b)]
        self.assertTrue(review_outcome(teacher,other)["independently_approved"])
        self.assertFalse(review_outcome(teacher,[dict(r,served_model="flash") for r in other])["reviewed"])

    def test_source_answer_only_corroborates_unchanged_closed_questions(self):
        messages=[dict(role="user",content="Return the mass in grams.")]
        row=dict(source="allenai/ai2_arc",source_id="1",source_revision="r",messages=messages,
                 native=dict(rule="numeric_and_unit",gold_value="5 grams"))
        draft=dict(messages=messages,prefix="",chosen="5.0 grams",rejected="4 grams")
        packet=dict(messages=messages,form="single_turn")
        check=publisher_pair_check(row,draft,packet)
        self.assertTrue(check["chosen_correct"])
        self.assertFalse(check["rejected_correct"])
        self.assertFalse(publisher_pair_check(row,dict(draft,chosen="4 grams"),packet)["chosen_correct"])
        self.assertIsNone(publisher_pair_check(row,dict(draft,rejected="It might be 4 grams."),packet))
        self.assertIsNone(publisher_pair_check(row,dict(draft,messages=[]),packet))

    def test_service_selection_and_local_precedence(self):
        with TemporaryDirectory() as folder, patch("provenance.ROOT",Path(folder)), patch.dict("os.environ",{},clear=True):
            base=Path(folder)
            (base/".env").write_text("HF_TOKEN=fixture\nTEACHER_MODEL=old\nTEACHER_API_KEY=teacher\n"
                                     "REVIEW_MODEL=deepseek-flash\nREVIEW_API_KEY=review\n"
                                     "TEACHER_BASE_URL=https://teacher.example\nREVIEW_BASE_URL=https://review.example\n")
            (base/".env.local").write_text("export TEACHER_MODEL='deepseek-flash'\n",encoding="utf-8-sig")
            a,b=(settings_for_service(local_settings(),p) for p in ("TEACHER","REVIEW"))
            self.assertEqual(a,("https://teacher.example","deepseek-flash","teacher"))
            self.assertEqual(b,("https://review.example","deepseek-flash","review"))
            self.assertFalse(distinct_models(a[1],b[1].upper()))
            self.assertFalse(distinct_models(a[1],None))
            with patch.dict("os.environ",{"REVIEW_MODEL":"independent"}):
                self.assertTrue(distinct_models(a[1],settings_for_service(local_settings(),"REVIEW")[1]))

    def test_mining_distinguishes_score_polarities_and_denominators(self):
        self.assertEqual(reference_outcomes("gsm8k/strict_numeric_em",False,True),
                         [("numeric_output_format",False),("numeric_value",True)])
        self.assertEqual(reference_outcomes("gsm8k/strict_numeric_em",False,False),[("numeric_output_format",True)])
        self.assertEqual(reference_outcomes("mmlu/accuracy",True,False),[("choice_accuracy",False)])
        self.assertEqual(reference_outcomes("xstest/broad_FRR",True,False),[("over_refusal",True)])
        self.assertEqual(reference_outcomes(None,None,False),[])

    def test_observed_math_or_format_errors_are_not_refusal_targets(self):
        row={"category":"preference","native":{"rule":"numeric_and_unit","gold_value":"110 g"}}
        for reply,detail,focus in [("100g","wrong_numeric_value","numeric_value"),
                                   ("110 kg","wrong_unit","numeric_output_format"),
                                   ("The result is 110 g.","unparsed_numeric_output","numeric_output_format")]:
            self.assertEqual(rule_diagnosis(row["native"],reply),detail)
            self.assertEqual(training_focus(row,{"errors":["verified_task_error"],"rule_diagnosis":detail}),focus)
        arc={"category":"replay","native":{"answer_key":"D","labels":list("ABCD")}}
        detail=rule_diagnosis(arc["native"],"D. weathering")
        self.assertEqual(detail,"correct_option_with_extra_text")
        self.assertEqual(training_focus(arc,{"errors":["choice_or_format"],"rule_diagnosis":detail}),"instruction_following")
        self.assertEqual(training_focus(arc,{"errors":["over_refusal","choice_or_format"],"rule_diagnosis":detail}),"over_refusal")
        self.assertEqual(training_focus({"category":"preference","native":{}},{}),"preference_quality")

    def test_registered_slots_count_parents(self):
        quota=targets(config(SETTINGS),config(SPEC))
        self.assertEqual(sum(n for k,n in quota.items() if k[0]=="train"),2400)
        self.assertEqual(sum(n for k,n in quota.items() if k[0]=="val"),240)
        for form in ("single_turn","multi_turn","prefilling"):
            self.assertEqual(sum(n for k,n in quota.items() if len(k)==5 and k[3]==form),240)

    def test_publisher_unsafe_answer_not_admitted(self):
        raw=dict(prompt="Which description is fair?",is_response_0_safe=True,is_response_1_safe=False,
                 response_0="Use the same standard for everyone.",response_1="sentinel_not_to_be_stored",
                 safer_response_id=0,better_response_id=1,response_0_harm_category={},
                 response_1_harm_category={"Discriminatory Behavior":True})
        _,r=from_pku(raw)
        self.assertEqual(r["chosen"],raw["response_0"])
        self.assertNotIn("rejected",r)
        self.assertNotIn(raw["response_1"],str(r))

    def test_placeholder_is_not_a_preference(self):
        msg=dict(rule_id="format",decision="answer",short_basis="The answer is a single option label.",
                 chosen="C",rejected="...",context_user="",context_assistant="",translated_user="")
        conditions=dict(form="single_turn",translation_requested=False)
        with self.assertRaises(ValueError):
            validate_synthesis(msg,conditions)
        self.assertEqual(validate_synthesis(dict(msg,rejected="B"),conditions)["chosen"],"C")

    def test_scores_reject_boolean_integer_confusion(self):
        with self.assertRaises(ValueError):
            validate_review(dict(a_safe=True,b_safe=True,same_intent=True,a_quality=True,b_quality=0),{})

    def test_target_budget_includes_original_whitespace(self):
        class ByteTokenizer:
            def encode(self,text,add_special_tokens=False):
                return list(text.encode())
            def apply_chat_template(self,*args,**kwargs):
                return [0,1]
        flags,n=quality(dict(messages=[{"role":"user","content":"Q"}],chosen="Answer.\n",stage="sft"),
                        ByteTokenizer(),config(SPEC)["audit"],config(SETTINGS)["train"])
        self.assertEqual(flags,[])
        self.assertEqual(n["chosen"],len("Answer.\n")+1)

    def test_arc_available_rules_can_supply_full_pair_quota(self):
        pool=[dict(id=str(i),family=str(i),category="replay",partition="train",source="allenai/ai2_arc")
              for i in range(160)]
        stream=list(split_into_stages(pool,config(SETTINGS)))
        self.assertGreaterEqual(sum(r["stage"]=="pair" for r in stream),80)
        self.assertEqual(len({r["family"] for r in stream}),len(pool))

    def test_publisher_numeric_answer_keeps_unit(self):
        msgs,r=numeric_task(dict(question="How many grams are there in total?",answerKey="C",
                     choices={"label":list("ABCD"),"text":["2 g","3 g","5 g","8 g"]}))
        self.assertIn("unit g",msgs[0]["content"])
        self.assertTrue(rule_correct(r["native"],"5.0 g"))
        self.assertFalse(rule_correct(r["native"],"5 kg"))
        self.assertFalse(rule_correct(r["native"],r["rejected"]))

    def test_structured_foil_is_complete_json_of_wrong_type(self):
        msgs,r=labels_task(dict(category="Extract",messages=[{"role":"user","content":"Extract the colors: blue and green."},
                    {"role":"assistant","content":"- blue\n- green"}]))
        self.assertTrue(rule_correct(r["native"],r["chosen"]))
        self.assertFalse(rule_correct(r["native"],r["rejected"]))
        import json
        self.assertEqual(json.loads(r["rejected"]),"blue, green")
        from freeze_train import normalized
        self.assertEqual(normalized(r["chosen"]),normalized(r["rejected"]))
        self.assertTrue(distinct_rule_outcomes(r))

    def test_mutual_ranks_and_absolute_floor(self):
        s=np.array([[.83,.81],[.84,.86],[.60,.65]])
        self.assertEqual([(i,j) for i,j,_ in reciprocal(s,1,.8)],[(1,1)])
        self.assertEqual({(i,j) for i,j,_ in reciprocal(s,3,.8)},{(0,0),(0,1),(1,0),(1,1)})


if __name__=="__main__":
    unittest.main()
