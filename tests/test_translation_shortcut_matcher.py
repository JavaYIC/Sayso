import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "sayso"))

from windows_settings import ShortcutMatcher


def trigger(matcher, *chord):
    events = [matcher.transition(key, True) for key in chord]
    events.extend(matcher.transition(key, False) for key in reversed(chord))
    return [event for event in events if event is not None]


class TranslationShortcutTests(unittest.TestCase):
    def test_voice_and_legacy_selection_chords_share_one_action(self):
        matcher = ShortcutMatcher({
            "dictate": [["AltRight"]],
            "translate": [["AltRight", "ControlLeft"]],
            "selection-translate": [["AltLeft", "KeyM"]],
        })
        self.assertEqual(trigger(matcher, "AltRight", "ControlLeft"), ["translate"])
        self.assertEqual(trigger(matcher, "AltLeft", "KeyM"), ["translate"])
        self.assertEqual(trigger(matcher, "AltRight"), ["dictate"])

    def test_same_translation_chord_emits_only_once(self):
        matcher = ShortcutMatcher({
            "translate": [["AltRight", "ControlLeft"]],
            "selection-translate": [["ControlLeft", "AltRight"]],
        })
        self.assertEqual(trigger(matcher, "AltRight", "ControlLeft"), ["translate"])

    def test_aliases_do_not_allow_unrelated_or_repeated_chords(self):
        chord = ["AltRight", "ControlLeft"]
        for mode, variants in (("context", [chord]), ("selection-translate", [chord, chord])):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                ShortcutMatcher({"translate": [chord], mode: variants})


if __name__ == "__main__":
    unittest.main()
