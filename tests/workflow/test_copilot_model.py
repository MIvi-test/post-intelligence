import json
from decimal import Decimal
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from demo.copilot import _mentioned_office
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
            self.assertNotIn("21.5", str(body))
            return {"choices": [{"message": {"content": json.dumps({"summary": summary, "evidence": ["F1"]})}}]}

        with patch.object(model, "_json", side_effect=invoke):
            summary = "Расход подтверждён."
            generated, reason = model.summarize(answer)
            self.assertEqual(generated, (summary, ["consumption"]))
            self.assertIsNone(reason)
            summary = "Расход составил 500 кВт·ч."
            self.assertEqual(model.summarize(answer), (None, "invalid_response"))
