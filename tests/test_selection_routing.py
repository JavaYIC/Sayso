"""The shared translation key must decide its route before contacting an API."""

import sys
import unittest
from pathlib import Path
from threading import BoundedSemaphore, Event, RLock, Thread
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "sayso"))
from selection_translation import SelectionTranslation
from server import RouteError


class SelectionRoutingTests(unittest.TestCase):
    def engine(self, capture):
        engine = SelectionTranslation.__new__(SelectionTranslation)
        engine._capture = capture
        engine._empty = ()
        engine._lock = RLock()
        engine._slots = BoundedSemaphore(2)
        engine._revision = 0
        engine._active = None
        engine._closed = False
        engine._overlay = Mock()
        engine._server = Mock()
        engine._server.selection_translation_settings.return_value = {"target": "English"}
        return engine

    def route(self, engine, token=None):
        if token is None:
            token = engine.begin(112)
        return engine.route(token, 112, "en", False, 10, 20)

    def test_only_a_stable_empty_selection_falls_back_to_voice(self):
        for result, expected in (
            (SimpleNamespace(Text="", TooLong=False), "voice"),
            (None, "ignored"),
        ):
            with self.subTest(expected=expected):
                capture = Mock(return_value=result)
                engine = self.engine(capture)
                self.assertEqual(self.route(engine), expected)
                capture.assert_called_once_with(112, 10, 20)
                engine._overlay.Show.assert_not_called()
                engine._server.translate_selection.assert_not_called()

    def test_failed_focus_probe_never_starts_the_microphone(self):
        engine = self.engine(Mock(side_effect=OSError("window closed")))
        self.assertEqual(self.route(engine), "ignored")
        engine._overlay.Show.assert_not_called()
        engine._server.translate_selection.assert_not_called()

    def test_a_selection_is_consumed_while_api_work_is_pending(self):
        capture = Mock(return_value=SimpleNamespace(Text="selected words", TooLong=False, Bounds=(1, 2)))
        engine = self.engine(capture)
        entered, release, failed = Event(), Event(), Event()

        def translate(_, *, expected_settings):
            self.assertEqual(expected_settings, {"target": "English"})
            entered.set()
            release.wait(2)
            raise RouteError("temporary failure")

        engine._server.translate_selection.side_effect = translate
        engine._overlay.Fail.side_effect = lambda *_: failed.set()
        try:
            self.assertEqual(self.route(engine), "selection")
            self.assertTrue(entered.wait(2))
            self.assertFalse(failed.is_set())
            capture.assert_called_once_with(112, 10, 20)
            engine._overlay.Show.assert_called_once_with(1, True, False, "selected words", "English", (1, 2), 10, 20)
        finally:
            release.set()
            failed.wait(2)
        engine._overlay.Fail.assert_called_once()
        engine._server.translate_selection.assert_called_once_with("selected words", expected_settings={"target": "English"})

    def test_oversized_selection_shows_its_error_without_recording(self):
        engine = self.engine(Mock(return_value=SimpleNamespace(Text="", TooLong=True)))
        self.assertEqual(self.route(engine), "selection")
        engine._overlay.Show.assert_called_once()
        engine._overlay.Fail.assert_called_once()
        engine._server.translate_selection.assert_not_called()

    def test_escape_invalidates_a_pending_capture(self):
        for text in ("", "selected words"):
            with self.subTest(text=text):
                self.check_cancelled_capture(text)

    def check_cancelled_capture(self, text):
        entered, release = Event(), Event()
        routed = []

        def capture(*_):
            entered.set()
            release.wait(2)
            return SimpleNamespace(Text=text, TooLong=False, Bounds=(1, 2))

        engine = self.engine(capture)
        token = engine.begin(112)
        worker = Thread(target=lambda: routed.append(self.route(engine, token)))
        worker.start()
        try:
            self.assertTrue(entered.wait(2))
            self.assertTrue(engine.hide())
        finally:
            release.set()
            worker.join(2)
        self.assertEqual(routed, ["ignored"])
        engine._overlay.Show.assert_not_called()
        engine._server.translate_selection.assert_not_called()


if __name__ == "__main__":
    unittest.main()
