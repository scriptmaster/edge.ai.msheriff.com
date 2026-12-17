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
                     "Tell me the current time in UTC.", "What’s the time in GMT?"]:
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
