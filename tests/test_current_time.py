import os
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, patch

from catalog import Catalog
from model import ModelError, validate_document


class CurrentTimeTest(unittest.TestCase):
    def test_clock_answer_uses_actual_utc_instead_of_model_output(self):
        from model import current_time_document
        now = datetime(2026, 12, 17, 10, 31, 42, tzinfo=timezone.utc)
        result = current_time_document("What is the time right now?", now=now)
        self.assertEqual(result["paragraphs"][0], "2026-12-17 10:31:42 UTC")
        self.assertEqual(validate_document(result), result)

    def test_common_current_time_phrasings(self):
        from model import is_current_time_question
        for text in ["what is the time right now", "What time is it?",
                     "What's the time now?", "Current time", "Time now please",
                     "Tell me the current time in UTC.", "What’s the time in GMT?",
                     "Please tell me what time it is right now.",
                     "Can you tell me the time?", "Could you tell me what time it is?",
                     "What time is it now, please?", "What is the current time?"]:
            with self.subTest(text=text):
                self.assertTrue(is_current_time_question(text))
        for text in ["What is time?", "Explain time zones.",
                     "What time does the train leave?", "What time was it yesterday?",
                     "What is the time complexity of sorting?", None]:
            with self.subTest(text=text):
                self.assertFalse(is_current_time_question(text))

    def test_all_chat_models_use_clock_without_inference_or_speed_sample(self):
        from model import current_time_document
        expected = current_time_document("What is the time right now?")
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"EDGE_STATE_DIR": folder}):
            for label in ["B", "D", "E"]:
                with self.subTest(model=label):
                    model = Catalog("/missing", "/missing")
                    model.select(label)
                    model.state = "loaded"
                    model.speeds = Mock()
                    with patch("model.current_time_document", return_value=expected), patch.object(model, "request") as inference:
                        result = model.reply([{"role": "user", "content": "What is the time right now?"}])
                    self.assertEqual(result, expected)
                    inference.assert_not_called()
                    model.speeds.record.assert_not_called()

    def test_unloaded_and_busy_models_keep_existing_guards(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"EDGE_STATE_DIR": folder}):
            model = Catalog("/missing", "/missing")
            model.select("D")
            with patch.object(model, "load") as load:
                with self.assertRaises(ModelError) as raised:
                    model.reply([{"role": "user", "content": "What time is it?"}])
                self.assertEqual(raised.exception.status, 503)
                load.assert_not_called()
            model.state = "loaded"
            model.generation.acquire()
            try:
                with self.assertRaises(ModelError) as raised:
                    model.reply([{"role": "user", "content": "What time is it?"}])
                self.assertEqual(raised.exception.status, 429)
            finally:
                model.generation.release()

    def test_encoder_and_masked_word_models_are_not_replaced_by_clock_answers(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"EDGE_STATE_DIR": folder}):
            model = Catalog("/missing", "/missing")
            model.select("C")
            model.state = "loaded"
            with self.assertRaises(ModelError) as raised:
                model.reply([{"role": "user", "content": "What time is it?"}])
            self.assertEqual(raised.exception.status, 400)

            model.state = "unloaded"
            model.select("A")
            model.state = "loaded"
            model.speeds = Mock()
            encoded = {"paragraphs": ["Encoded input."], "encoding": [0.0]}
            with patch.object(model, "request", return_value=encoded) as encode:
                result = model.reply([{"role": "user", "content": "What time is it?"}])
            self.assertEqual(result, encoded)
            encode.assert_called_once_with("/encode", {"text": "What time is it?"}, timeout=60)

    def test_local_clock_function_returns_structured_fresh_utc(self):
        from model import get_current_time
        first = datetime(2026, 12, 17, 11, 0, 0, tzinfo=timezone.utc)
        second = datetime(2026, 12, 17, 11, 0, 7, tzinfo=timezone.utc)
        with patch("model.datetime") as clock:
            clock.now.side_effect = [first, second]
            self.assertEqual(get_current_time(), {
                "timestamp": "2026-12-17T11:00:00+00:00",
                "timezone": "UTC", "source": "server_clock",
            })
            self.assertEqual(get_current_time()["timestamp"], second.isoformat())
        self.assertEqual(clock.now.call_args_list, [
            unittest.mock.call(timezone.utc), unittest.mock.call(timezone.utc),
        ])

    def test_http_followup_reads_clock_again_for_each_chat_model(self):
        from pathlib import Path
        from app import create_app
        from starlette.testclient import TestClient
        first = datetime(2026, 12, 17, 11, 0, 0, tzinfo=timezone.utc)
        second = datetime(2026, 12, 17, 11, 0, 7, tzinfo=timezone.utc)
        origin = "https://edge.ai.msheriff.com"
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"EDGE_STATE_DIR": folder}):
            for label in ["B", "D", "E"]:
                with self.subTest(model=label):
                    model = Catalog("/missing", "/missing")
                    model.select(label)
                    model.state = "loaded"
                    app = create_app({
                        "TESTING": True,
                        "EDGE_AUTH_SECRET": "local-clock-test-secret" * 3,
                        "AUTH_DB": str(Path(folder) / "auth.sqlite"),
                    }, controller=model)
                    messages = [{"role": "user", "content": "What time is it?"}]
                    with TestClient(app, base_url=origin) as client, patch("model.datetime") as clock, patch.object(model, "request") as inference:
                        clock.now.side_effect = [first, second]
                        for expected in [first, second]:
                            response = client.post("/api/chat", json={"messages": messages}, headers={"Origin": origin})
                            self.assertEqual(response.status_code, 200)
                            answer = response.json()
                            self.assertEqual(answer["paragraphs"][0], expected.strftime("%Y-%m-%d %H:%M:%S UTC"))
                            self.assertEqual(response.headers["Cache-Control"], "no-store")
                            messages += [
                                {"role": "assistant", "content": answer["paragraphs"][0]},
                                {"role": "user", "content": "Please tell me what time it is right now."},
                            ]
                        inference.assert_not_called()
                        self.assertEqual(clock.now.call_count, 2)
                    self.assertFalse((Path(folder) / "model-speeds.sqlite").exists())
