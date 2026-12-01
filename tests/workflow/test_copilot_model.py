import json
from io import BytesIO
from decimal import Decimal
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from demo.copilot import _budget, _mentioned_office, research_plan
from demo.copilot_model import CopilotModel


class CopilotProviderTests(TestCase):
    def test_short_office_reference_uses_selected_dataset(self):
        self.assertEqual(_mentioned_office("перерасход в опс 0019", "V2-OPS-"), "V2-OPS-0019")
        self.assertEqual(_mentioned_office("перерасход в demo-ops-0019", "V2-OPS-"), "DEMO-OPS-0019")

    def test_openai_key_is_bound_to_configured_endpoint(self):
        with patch.dict("os.environ", {"PEI_COPILOT_OPENAI_URL": "https://api.example.org/v1",
                                       "PEI_COPILOT_OPENAI_API_KEY": "test-key"}, clear=True):
            model = CopilotModel("https://api.example.org/v1", "model", "openai")
            other = CopilotModel("https://another.example.org/v1", "model", "openai")
        self.assertEqual(model._headers["Authorization"], "Bearer test-key")
        self.assertNotIn("Authorization", other._headers)

    def test_grounded_summary_uses_fact_reference_and_rejects_invented_amount(self):
        model = CopilotModel("https://api.example.org/v1", "model", "openai")
        answer = SimpleNamespace(question="Какой был расход?", focus=None, data={
            "summary": "Показания проверены.",
            "facts": [{"evidence_id": "consumption", "label": "Расход", "value": Decimal("21.5")}],
        })
        def invoke(url, body, **_):
            self.assertTrue(url.endswith("/chat/completions"))
            prompt = json.loads(body["messages"][1]["content"])
            self.assertEqual(prompt["facts"]["F1"]["value"], "21.5")
            self.assertNotIn(answer.question, str(body))
            return {"choices": [{"message": {"content": json.dumps({"summary": summary, "evidence": ["F1"]})}}]}

        with patch.object(model, "_json", side_effect=invoke):
            summary = "Расход составил {{F1}}."
            generated, reason = model.summarize(answer)
            self.assertEqual(generated, ("Расход составил 21,5 [[consumption]].", ["consumption"]))
            self.assertIsNone(reason)
            summary = "Расход составил 500 кВт·ч."
            self.assertEqual(model.summarize(answer), (None, "invalid_response"))


    def test_planner_splits_distinct_tools_and_parses_millions(self):
        plan = research_plan({"question": "Покажи паспорт ОПС 0019, а также рассчитай начисления за воду"})
        self.assertEqual([topic for topic, _ in plan], ["passport", "charges"])
        self.assertEqual(_budget("бюджет 5 млн рублей"), "5000000")

    def test_warmup_and_inference_use_same_configured_context(self):
        model = CopilotModel("http://ollama:11434", "test", "ollama")
        with patch.object(model, "_json", return_value={"message": {"content": '{"value":"ok"}'}}) as provider:
            self.assertIsNone(model.warmup())
            self.assertEqual(model._run("Верни value", {}, {"value": {"type": "string"}}), ({"value": "ok"}, None))
        warm, inference = provider.call_args_list
        self.assertEqual(warm.args[1]["options"]["num_ctx"], inference.args[1]["options"]["num_ctx"])
        self.assertEqual(inference.args[1]["options"]["num_predict"], model.generation_tokens)


    def test_native_stream_emits_only_validated_paragraphs(self):
        model = CopilotModel("http://ollama:11434", "test", "ollama")
        answer = SimpleNamespace(focus=None, data={
            "facts": [{"evidence_id": "consumption", "label": "Расход", "value": Decimal("21.5"),
                       "source": {"period": {"start": "2026-09-01"}}}],
        })
        lines = [
            {"message": {"content": "За 2026-09-01 расход составил 21,5 [F1].\n\n"}},
            {"message": {"content": "Неверное значение 500 [F1].\n\n"}},
            {"done": True, "eval_count": 20},
        ]
        sent = []
        response = BytesIO(b"".join(json.dumps(line).encode() + b"\n" for line in lines))
        with patch.object(model._client, "open", return_value=response):
            generated, reason = model.summarize(answer, lambda text, ids: sent.append((text, ids)))
        self.assertEqual(reason, "validation_partial")
        self.assertEqual(generated, ("За 2026-09-01 расход составил 21,5 [[consumption]].", ["consumption"]))
        self.assertEqual(sent, [generated])

    def test_openai_stream_parses_native_sse(self):
        model = CopilotModel("https://api.example.org/v1", "test", "openai")
        response = BytesIO(b'data: {"choices":[{"delta":{"content":"text"}}]}\n\ndata: [DONE]\n')
        received = []
        with patch.object(model._client, "open", return_value=response):
            result = model._run("task", {}, None, on_text=received.append)
        self.assertEqual(result, ({}, None))
        self.assertEqual(received, ["text"])


    def test_native_tool_planner_accepts_only_registered_tools(self):
        model = CopilotModel("http://ollama:11434", "test", "ollama")
        calls = [{"function": {"name": name, "arguments": {"sql": "ignored"}}}
                 for name in ("passport", "unregistered", "charges", "portfolio")]
        with patch.object(model, "_json", return_value={"message": {"tool_calls": calls}}) as invoke:
            self.assertEqual(model.plan(["начисления"]), ["passport", "charges"])
        body = invoke.call_args.args[1]
        self.assertIn("tools", body)
        self.assertNotIn("sql", json.dumps(body))
