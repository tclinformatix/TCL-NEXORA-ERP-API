import threading
from unittest import mock

import httpx

from requisition_management.requisition_summary.models import (
    DailyRequisitionSummaryHeader, RequisitionSummaryHeader, SummaryStatus,
)
from requisition_management.requisition_summary.summarizer.client import OllamaClient, SummarizerUnavailable
from requisition_management.requisition_summary.summarizer.engine import SummaryEngine
from requisition_management.requisition_summary.summarizer.hardware import _classify, detect_placement

from .base import SHEET_DATE, SummaryFixture

CONFIG = {
    "OLLAMA_BASE_URL": "http://ollama.test", "MODEL": "llama3.2:3b", "TIMEOUT": 5,
    "MAX_CONCURRENCY": "auto", "KEEP_ALIVE": "1m", "CHUNK_SIZE": 2, "DEVICE": "auto",
}


class FakeClient:
    """Stands in for OllamaClient; `writer(fact_dict)` decides each phrase."""

    model = CONFIG["MODEL"]

    def __init__(self, writer, placement_models=None, unavailable=False):
        self.writer = writer
        self.calls = []
        self.lock = threading.Lock()
        self.placement_models = placement_models if placement_models is not None else [
            {"name": self.model, "size": 100, "size_vram": 100},
        ]
        self.unavailable = unavailable

    def ensure_loaded(self):
        if self.unavailable:
            raise SummarizerUnavailable("down")

    def running_models(self):
        return self.placement_models

    def phrase_items(self, messages, n_items, retry=False):
        import json
        items = json.loads(messages[-1]["content"])["items"]
        with self.lock:
            self.calls.append(items)
        return {item["id"]: self.writer(item) for item in items}

    def close(self):
        pass


def faithful(item):
    qty = f"{item['qty']} {item.get('unit', '')} @ {item.get('rate', '')} = " if item.get("qty") else ""
    purpose = f" {item['purpose']}" if item.get("purpose") else ""
    return f"{item['item']} {qty}({item['amount']}){purpose}"


class EngineTests(SummaryFixture):

    def setUp(self):
        super().setUp()
        # The second cement line sits in another category, so the three stay three phrases
        # (merging only happens within a category; MergedItemEngineTests covers it).
        for project in (self.project_a, self.project_b):
            for item, qty, rate, category in (
                (self.cement, "10", "500", RequisitionSummaryHeader.BOQ_ITEM),
                (self.diesel, "40", "110", RequisitionSummaryHeader.BOQ_ITEM),
                (self.cement, "3", "520", RequisitionSummaryHeader.OVERHEAD),
            ):
                self.stage(project, self.make_line(project, item, qty, rate, remarks="for slab work"), header_type=category)

    def run_engine(self, client, **kwargs):
        return SummaryEngine(client=client, config=CONFIG).run(SHEET_DATE, **kwargs)

    def test_valid_output_is_saved_with_category_prefix(self):
        client = FakeClient(faithful)
        report = self.run_engine(client)
        self.assertEqual((report.done, report.fallback, report.failed), (2, 0, 0))
        header = DailyRequisitionSummaryHeader.objects.get(project=self.project_a)
        self.assertEqual(header.summary_status, SummaryStatus.SUCCESS)
        self.assertTrue(header.particulars.startswith("BOQ Item: Portland Cement 10 bag"))
        self.assertIn("(5,000)", header.particulars)
        self.assertTrue(header.is_summarized)
        self.assertIsNotNone(header.summary_fingerprint)
        # 3 items per project in chunks of 2 -> 2 calls per project
        self.assertEqual(len(client.calls), 4)

    def test_bad_phrases_are_retried_once_then_replaced_by_the_template(self):
        client = FakeClient(lambda item: "Some cement was bought")
        report = self.run_engine(client)
        self.assertEqual(report.fallback, 2)
        header = DailyRequisitionSummaryHeader.objects.get(project=self.project_a)
        self.assertEqual(header.summary_status, SummaryStatus.FALLBACK)
        self.assertIn("Portland Cement 10 bag @ 500/bag = (5,000) for slab work", header.particulars)
        self.assertNotIn("for for", header.particulars)
        # first attempt + one retry per chunk
        self.assertEqual(len(client.calls), 8)
        self.assertTrue(all("fix" in item for item in client.calls[-1]))

    def test_unchanged_headers_are_skipped_on_the_next_run(self):
        self.run_engine(FakeClient(faithful))
        second = FakeClient(faithful)
        report = self.run_engine(second)
        self.assertEqual(report.skipped, 2)
        self.assertEqual(second.calls, [])

    def test_force_regenerates_everything(self):
        self.run_engine(FakeClient(faithful))
        second = FakeClient(faithful)
        report = self.run_engine(second, force=True)
        self.assertEqual(report.done, 2)
        self.assertTrue(second.calls)

    def test_one_failing_project_does_not_stop_the_others(self):
        client = FakeClient(faithful)
        original = SummaryEngine._phrase_chunk
        failures = {"left": 1}

        def flaky(engine, facts):
            if any(f.item == "Portland Cement" and f.amount == "5,000" for f in facts) and failures["left"]:
                failures["left"] -= 1
                raise RuntimeError("worker crashed")
            return original(engine, facts)

        with mock.patch.object(SummaryEngine, "_phrase_chunk", flaky):
            report = self.run_engine(client)
        self.assertEqual(report.failed, 1)
        self.assertEqual(report.done, 1)
        statuses = sorted(DailyRequisitionSummaryHeader.objects.values_list("summary_status", flat=True))
        self.assertEqual(statuses, [SummaryStatus.FAILED, SummaryStatus.SUCCESS])
        self.assertTrue(all(DailyRequisitionSummaryHeader.objects.values_list("is_summarized", flat=True)))

    def test_ollama_down_writes_accurate_template_summaries(self):
        client = FakeClient(faithful, unavailable=True)
        report = self.run_engine(client)
        self.assertFalse(report.llm_available)
        self.assertEqual(report.fallback, 2)
        self.assertEqual(client.calls, [])
        header = DailyRequisitionSummaryHeader.objects.get(project=self.project_b)
        self.assertIn("Diesel 40 ltr @ 110/ltr = (4,400)", header.particulars)

    def test_progress_is_reported_until_every_header_completes(self):
        seen = []
        self.run_engine(FakeClient(faithful), on_progress=lambda r: seen.append(r.as_dict()))
        completed = [len(p["completed_ids"]) for p in seen]
        self.assertEqual(completed[-1], 2)
        self.assertEqual(completed, sorted(completed))
        final = seen[-1]
        self.assertEqual(final["items_done"], final["items_pending"])
        self.assertEqual({p["state"] for p in final["projects"]}, {"done"})
        self.assertEqual(final["current"], [])

    def test_reused_projects_are_marked_in_the_lane(self):
        self.run_engine(FakeClient(faithful))
        report = self.run_engine(FakeClient(faithful))
        self.assertEqual({p["state"] for p in report.as_dict()["projects"]}, {"reused"})

    def test_only_requested_headers_are_touched(self):
        header_b = DailyRequisitionSummaryHeader.objects.get(project=self.project_b)
        report = self.run_engine(FakeClient(faithful), header_ids=[header_b.pk])
        self.assertEqual(report.total, 1)
        self.assertFalse(DailyRequisitionSummaryHeader.objects.get(project=self.project_a).is_summarized)

    def test_header_left_empty_is_cleared_not_summarized_blank(self):
        header = DailyRequisitionSummaryHeader.objects.get(project=self.project_b)
        header.summary_header.all().delete()
        report = self.run_engine(FakeClient(faithful))
        self.assertFalse(DailyRequisitionSummaryHeader.objects.filter(pk=header.pk).exists())
        self.assertEqual(report.total, 1)
        self.assertNotIn(header.pk, {p["id"] for p in report.as_dict()["projects"]})


class ManualEditTests(SummaryFixture):

    def setUp(self):
        super().setUp()
        for project in (self.project_a, self.project_b):
            self.stage(project, self.make_line(project, self.cement, "10", "500", remarks="slab work"))
        self.run_engine(FakeClient(faithful))
        self.edited = DailyRequisitionSummaryHeader.objects.get(project=self.project_a)
        self.edited.particulars = "Cement for the slab, written by hand"
        self.edited.summary_status = SummaryStatus.MANUAL
        self.edited.save()

    def run_engine(self, client, **kwargs):
        return SummaryEngine(client=client, config=CONFIG).run(SHEET_DATE, **kwargs)

    def test_date_wide_runs_keep_the_hand_written_summary(self):
        for force in (False, True):
            report = self.run_engine(FakeClient(faithful), force=force)
            self.edited.refresh_from_db()
            self.assertEqual(self.edited.particulars, "Cement for the slab, written by hand")
            self.assertEqual(self.edited.summary_status, SummaryStatus.MANUAL)
            self.assertEqual(report.kept, 1)
            states = {p["id"]: p["state"] for p in report.as_dict()["projects"]}
            self.assertEqual(states[self.edited.pk], "kept")

    def test_regenerating_the_row_itself_replaces_it(self):
        report = self.run_engine(FakeClient(faithful), force=True, header_ids=[self.edited.pk])
        self.edited.refresh_from_db()
        self.assertEqual((report.done, report.kept), (1, 0))
        self.assertEqual(self.edited.summary_status, SummaryStatus.SUCCESS)
        self.assertIn("(5,000)", self.edited.particulars)


class MergedItemEngineTests(SummaryFixture):

    def test_repeated_item_is_sent_and_saved_as_one_phrase(self):
        for qty, remarks in (("10", "Roof slab casting"), ("6", "Lintel of 2nd floor"), ("4", "roof slab casting")):
            self.stage(self.project_a, self.make_line(self.project_a, self.cement, qty, "500", remarks=remarks))
        client = FakeClient(lambda item: f"Cement {item['qty']} bag @ 500/bag = ({item['amount']}) for roof slab and 2nd floor lintel")
        SummaryEngine(client=client, config=CONFIG).run(SHEET_DATE)
        [sent] = client.calls
        self.assertEqual(len(sent), 1)
        self.assertEqual((sent[0]["qty"], sent[0]["rate"], sent[0]["amount"]), ("20", "500", "10,000"))
        self.assertEqual(sent[0]["purposes"], ["Roof slab casting", "Lintel of 2nd floor"])
        header = DailyRequisitionSummaryHeader.objects.get(project=self.project_a)
        self.assertEqual(header.summary_status, SummaryStatus.SUCCESS)
        self.assertEqual(header.particulars, "BOQ Item: Cement 20 bag @ 500/bag = (10,000) for roof slab and 2nd floor lintel")


class PlacementTests(SummaryFixture):

    def test_classify_reads_vram_share(self):
        self.assertEqual(_classify([{"name": "m", "size": 10, "size_vram": 10}], "m")[0], "gpu")
        self.assertEqual(_classify([{"name": "m", "size": 10, "size_vram": 4}], "m")[0], "hybrid")
        self.assertEqual(_classify([{"name": "m", "size": 10, "size_vram": 0}], "m")[0], "cpu")
        self.assertEqual(_classify([], "m")[0], "cpu")

    def test_gpu_allows_parallel_prompts_and_hybrid_does_not(self):
        gpu = detect_placement(FakeClient(faithful), "auto")
        self.assertEqual((gpu.mode, gpu.concurrency), ("gpu", 3))
        from django.core.cache import cache
        cache.clear()
        hybrid = detect_placement(FakeClient(faithful, placement_models=[{"name": FakeClient.model, "size": 10, "size_vram": 3}]), "auto")
        self.assertEqual((hybrid.mode, hybrid.concurrency), ("hybrid", 1))

    def test_configured_concurrency_wins(self):
        placement = detect_placement(FakeClient(faithful, unavailable=True), "2")
        self.assertEqual((placement.mode, placement.concurrency), ("configured", 2))


class OllamaClientTests(SummaryFixture):

    def test_native_chat_call_carries_schema_and_sized_context(self):
        captured = {}

        def handler(request):
            import json
            captured["body"] = json.loads(request.content)
            content = json.dumps({"lines": [{"id": 7, "text": "hello"}, {"id": "bad"}]})
            return httpx.Response(200, json={"message": {"content": content}})

        client = OllamaClient(CONFIG, transport=httpx.MockTransport(handler))
        result = client.phrase_items([{"role": "user", "content": "x" * 100}], 1)
        self.assertEqual(result, {7: "hello"})
        body = captured["body"]
        # Fixed, so Ollama never reloads the model between chunks of one run.
        self.assertEqual(body["options"]["num_ctx"], 4096)
        self.assertFalse(body["stream"])
        self.assertIn("lines", body["format"]["properties"])

    def test_a_wedged_load_is_cleared_by_unloading_then_retried(self):
        calls = []

        def handler(request):
            import json
            if request.url.path == "/api/tags":
                return httpx.Response(200, json={"models": [{"name": CONFIG["MODEL"]}]})
            body = json.loads(request.content)
            calls.append(body.get("keep_alive"))
            if len(calls) == 1:
                raise httpx.ReadTimeout("stuck", request=request)
            return httpx.Response(200, json={})

        client = OllamaClient(CONFIG, transport=httpx.MockTransport(handler))
        client.ensure_loaded()
        self.assertEqual(calls, ["1m", 0, "1m"])

    def test_every_run_loads_the_model_before_parallel_prompts(self):
        self.stage(self.project_a, self.make_line(self.project_a, self.cement, "10", "500", remarks="slab work"))
        client = FakeClient(faithful)
        client.ensure_loaded = mock.Mock()
        SummaryEngine(client=client, config=CONFIG).run(SHEET_DATE)
        self.assertEqual(client.ensure_loaded.call_count, 2)  # placement lookup + the run itself

    def test_missing_model_is_reported_clearly(self):
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"models": [{"name": "other"}]}))
        client = OllamaClient(CONFIG, transport=transport)
        with self.assertRaisesMessage(SummarizerUnavailable, "ollama pull"):
            client.ensure_loaded()


HOSTED = {
    "PROVIDER": "openai", "BASE_URL": "https://llm.test/v1", "API_KEY": "k-test",
    "MODEL": "gpt-6-sol", "TIMEOUT": 5, "MAX_CONCURRENCY": "auto", "CHUNK_SIZE": "auto",
    "KEEP_ALIVE": "1m", "DEVICE": "auto", "OLLAMA_BASE_URL": "http://ollama.test",
}


def _reply(lines, finish="stop"):
    import json
    return httpx.Response(200, json={"choices": [{
        "finish_reason": finish, "message": {"content": json.dumps({"lines": lines})},
    }]})


class HostedClientTests(SummaryFixture):
    """The summarizer on a hosted model (gpt-6-sol) rather than local Ollama."""

    def hosted(self, handler, config=HOSTED):
        from requisition_management.requisition_summary.summarizer.client import OpenAIClient
        self.waits = []
        return OpenAIClient(config, transport=httpx.MockTransport(handler), sleep=self.waits.append)

    def test_the_provider_setting_picks_the_client(self):
        from requisition_management.requisition_summary.summarizer.client import OpenAIClient, make_client
        self.assertIsInstance(make_client(HOSTED), OpenAIClient)
        self.assertIsInstance(make_client(CONFIG), OllamaClient)
        self.assertIsInstance(make_client({**HOSTED, "PROVIDER": "ollama"}), OllamaClient)

    def test_one_call_is_strict_json_with_reasoning_off_and_no_temperature(self):
        import json
        seen = {}

        def handler(request):
            seen["path"], seen["auth"] = request.url.path, request.headers["authorization"]
            seen["body"] = json.loads(request.content)
            return _reply([{"id": 7, "text": "hello"}, {"id": "bad"}])

        result = self.hosted(handler).phrase_items([{"role": "user", "content": "x"}], 20)

        self.assertEqual(result, {7: "hello"})
        self.assertEqual(seen["path"], "/v1/chat/completions")
        self.assertEqual(seen["auth"], "Bearer k-test")
        body = seen["body"]
        self.assertEqual(body["model"], "gpt-6-sol")
        self.assertEqual(body["reasoning_effort"], "none")
        self.assertNotIn("temperature", body)
        self.assertNotIn("max_tokens", body)
        self.assertGreaterEqual(body["max_completion_tokens"], 20 * 64)
        schema = body["response_format"]["json_schema"]
        self.assertTrue(schema["strict"])
        self.assertFalse(schema["schema"]["additionalProperties"])

    def test_the_retry_is_sampled_differently(self):
        import json
        seeds = []

        def handler(request):
            seeds.append(json.loads(request.content)["seed"])
            return _reply([])

        client = self.hosted(handler)
        client.phrase_items([], 1)
        client.phrase_items([], 1, retry=True)
        self.assertEqual(len(set(seeds)), 2)

    def test_a_rate_limit_is_waited_out_not_turned_into_template_lines(self):
        replies = [httpx.Response(429, headers={"retry-after": "2"}, json={"error": {}}),
                   httpx.Response(503, json={"error": {}}),
                   _reply([{"id": 1, "text": "ok"}])]

        result = self.hosted(lambda request: replies.pop(0)).phrase_items([], 1)

        self.assertEqual(result, {1: "ok"})
        self.assertEqual(self.waits, [2.0, 3.0])

    def test_a_rate_limit_that_does_not_clear_gives_up(self):
        client = self.hosted(lambda request: httpx.Response(429, json={"error": {}}))
        with self.assertRaises(httpx.HTTPStatusError):
            client.phrase_items([], 1)
        self.assertEqual(len(self.waits), 3)

    def test_an_option_the_endpoint_does_not_know_is_dropped_and_remembered(self):
        import json
        bodies = []

        def handler(request):
            body = json.loads(request.content)
            bodies.append(body)
            if "reasoning_effort" in body:
                return httpx.Response(400, json={"error": {"param": "reasoning_effort", "message": "Unsupported"}})
            return _reply([{"id": 1, "text": "ok"}])

        client = self.hosted(handler)
        self.assertEqual(client.phrase_items([], 1), {1: "ok"})
        client.phrase_items([], 1)
        self.assertEqual(["reasoning_effort" in b for b in bodies], [True, False, False])

    def test_a_reply_cut_off_by_the_token_cap_is_an_error_not_half_a_list(self):
        client = self.hosted(lambda request: _reply([{"id": 1, "text": "ok"}], finish="length"))
        with self.assertRaisesMessage(ValueError, "cut off"):
            client.phrase_items([], 1)

    def test_a_refused_key_is_unavailable(self):
        client = self.hosted(lambda request: httpx.Response(401, json={"error": {}}))
        with self.assertRaisesMessage(SummarizerUnavailable, "refused"):
            client.ensure_loaded()
        with self.assertRaisesMessage(SummarizerUnavailable, "refused"):
            client.phrase_items([], 1)

    def test_no_key_is_unavailable_without_calling_anything(self):
        def handler(request):
            raise AssertionError("no request should be made")

        client = self.hosted(handler, {**HOSTED, "API_KEY": ""})
        with self.assertRaisesMessage(SummarizerUnavailable, "SUMMARIZER_API_KEY"):
            client.ensure_loaded()

    def test_a_model_the_key_cannot_use_is_named(self):
        client = self.hosted(lambda request: httpx.Response(404, json={"error": {}}))
        with self.assertRaisesMessage(SummarizerUnavailable, "gpt-6-sol"):
            client.ensure_loaded()

    def test_hosted_runs_wide_with_large_chunks(self):
        from requisition_management.requisition_summary.summarizer.hardware import chunk_size_for

        client = self.hosted(lambda request: _reply([]))
        placement = detect_placement(client, "auto")
        self.assertEqual((placement.mode, placement.concurrency), ("hosted", 6))
        self.assertEqual(chunk_size_for(placement, "auto"), 20)
        self.assertEqual(chunk_size_for(placement, "8"), 8)
        self.assertEqual(detect_placement(client, "3").concurrency, 3)

    def test_without_a_key_a_run_still_writes_exact_template_lines(self):
        self.stage(self.project_a, self.make_line(self.project_a, self.cement, "10", "500", remarks="slab work"))
        from requisition_management.requisition_summary.summarizer.client import OpenAIClient
        client = OpenAIClient({**HOSTED, "API_KEY": ""}, transport=httpx.MockTransport(
            lambda request: httpx.Response(500)))

        report = SummaryEngine(client=client, config=HOSTED).run(SHEET_DATE)

        self.assertFalse(report.llm_available)
        self.assertEqual((report.mode, report.fallback), ("offline", 1))
        header = DailyRequisitionSummaryHeader.objects.get()
        self.assertEqual(header.summary_status, SummaryStatus.FALLBACK)
        self.assertIn("5,000", header.particulars)

    def test_a_hosted_model_is_told_to_keep_the_requisitions_own_words(self):
        """It otherwise corrects and translates them, and the validator rejects the line."""
        import json
        prompts = []

        def handler(request):
            if request.method == "GET":          # the model check before the run
                return httpx.Response(200, json={"id": "gpt-6-sol"})
            prompts.append(json.loads(request.content)["messages"][0]["content"])
            return _reply([])

        self.stage(self.project_a, self.make_line(self.project_a, self.cement, "10", "500", remarks="slab work"))
        SummaryEngine(client=self.hosted(handler), config=HOSTED).run(SHEET_DATE)

        self.assertTrue(prompts)
        self.assertTrue(all("Use the requisition's own words" in prompt for prompt in prompts))

    def test_the_local_models_prompt_is_unchanged(self):
        from requisition_management.requisition_summary.summarizer.prompt import SYSTEM_PROMPT, build_messages
        self.assertEqual(build_messages([])[0]["content"], SYSTEM_PROMPT)
