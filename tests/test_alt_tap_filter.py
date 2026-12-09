"""Check that a solo Alt gesture keeps the foreground input undisturbed."""

from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "sayso"))
from windows_settings import AltShortcutFilter, ShortcutMatcher


class ShortcutFocusTests(unittest.TestCase):
    def setUp(self):
        self.filter = AltShortcutFilter()
        self.matcher = ShortcutMatcher({
            "dictate": [["AltRight"]],
            "translate": [["AltRight", "ControlLeft"]],
        }, allow_hold=True)
        self.replay = Mock(return_value=True)

    def press(self, code, down, *, external=True, now=0, windows_down=None):
        new_press = down and code not in self.matcher.pressed
        if new_press and windows_down is not None:
            self.matcher.discard_released_modifiers(code, lambda key: (
                key not in windows_down and key not in self.filter.deferred and key not in self.filter.swallow_release
            ))
        mode = self.matcher.transition(code, down, now)
        matched = self.matcher.pending is not None and code in self.matcher.pending
        defer_alt = new_press and matched and code in ("AltLeft", "AltRight") and external
        suppressed = self.filter.suppress(
            code, down, (code, down), defer_alt=defer_alt, matched=matched, replay=self.replay,
        )
        return suppressed, mode

    def test_bare_alt_toggle_never_reaches_foreground(self):
        self.assertEqual(self.press("AltRight", True), (True, None))
        self.assertEqual(self.press("AltRight", True), (True, None))
        self.assertEqual(self.press("AltRight", False, now=.1), (True, "dictate"))
        self.replay.assert_not_called()

    def test_alt_hold_opens_picker_without_forwarding_alt(self):
        self.assertEqual(self.press("AltRight", True), (True, None))
        self.assertEqual(self.matcher.held_mode(.5), "reply-modes")
        self.assertEqual(self.press("AltRight", False, now=.6), (True, "reply-modes-release"))
        self.replay.assert_not_called()

    def test_release_before_delayed_hold_callback_toggles_dictation(self):
        self.assertEqual(self.press("AltRight", True), (True, None))
        self.assertEqual(self.press("AltRight", False, now=.46), (True, "dictate"))
        self.assertIsNone(self.matcher.held_mode(.5))
        self.replay.assert_not_called()

    def test_unbound_alt_chord_replays_ordered_downs_and_forwards_ups(self):
        self.press("AltRight", True)
        self.assertEqual(self.press("Tab", True), (True, None))
        self.replay.assert_called_once_with(("AltRight", True), ("Tab", True))
        self.assertEqual(self.press("Tab", False), (False, None))
        self.assertEqual(self.press("AltRight", False), (False, None))

    def test_shared_translation_consumes_its_pair_and_fires_once(self):
        self.press("AltRight", True)
        self.assertEqual(self.press("ControlLeft", True), (True, None))
        self.assertEqual(self.press("AltRight", False), (True, "translate"))
        self.assertEqual(self.press("ControlLeft", False), (True, None))
        self.replay.assert_not_called()

    def test_translation_with_control_first_keeps_the_alt_pair_private(self):
        self.assertEqual(self.press("ControlLeft", True), (False, None))
        self.assertEqual(self.press("AltRight", True, windows_down={"ControlLeft"}), (True, None))
        self.assertEqual(self.press("ControlLeft", False), (False, "translate"))
        self.assertEqual(self.press("AltRight", False), (True, None))
        self.replay.assert_not_called()

    def test_right_alt_recovers_after_a_missed_modifier_release(self):
        for key in ("ShiftLeft", "ControlLeft"):
            with self.subTest(key=key):
                self.assertEqual(self.press(key, True), (False, None))
                self.assertEqual(self.press("AltRight", True, windows_down=set()), (True, None))
                self.assertEqual(self.press("AltRight", False, now=.1), (True, "dictate"))
                self.assertNotIn(key, self.matcher.pressed)

    def test_alt_first_chord_keeps_the_asynchronously_invisible_alt(self):
        self.press("AltRight", True)
        self.assertEqual(self.press("ControlLeft", True, windows_down=set()), (True, None))
        self.assertEqual(self.press("AltRight", False), (True, "translate"))
        self.assertEqual(self.press("ControlLeft", False), (True, None))

    def test_extending_translation_chord_replays_all_keys(self):
        self.press("AltRight", True)
        self.press("ControlLeft", True)
        self.assertEqual(self.press("KeyJ", True), (True, None))
        self.replay.assert_called_once_with(
            ("AltRight", True), ("ControlLeft", True), ("KeyJ", True),
        )

    def test_settings_can_capture_both_edges(self):
        self.assertEqual(self.press("AltRight", True, external=False), (False, None))
        self.assertEqual(self.press("AltRight", True), (False, None))
        self.assertEqual(self.press("AltRight", False), (False, "dictate"))
        self.replay.assert_not_called()


if __name__ == "__main__":
    unittest.main()
