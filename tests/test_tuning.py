"""Voice tune-up maths, with a stand-in for the app (no model, no microphone)."""
import types
import unittest

import tune_ui


class Tuning(unittest.TestCase):
    def tuner(self):
        return tune_ui.Tuner(types.SimpleNamespace(cfg={}, terms=[]))

    def test_paragraphs_mark_terms(self):
        toks = tune_ui.parse_paragraph("I pushed it to {GitHub}, today.")
        self.assertIn(("GitHub", True, ","), toks)
        self.assertEqual(toks[-1], ("today", False, "."))

    def test_your_own_words_get_a_paragraph(self):
        paras = tune_ui.build_paragraphs(["GitHub", "Zephyrine"])
        self.assertEqual(len(paras), len(tune_ui.PARAGRAPHS) + 1)
        self.assertIn("{Zephyrine}", paras[-1])

    def test_pauses_need_enough_evidence(self):
        self.assertIsNone(self.tuner().pause_profile())

    def test_pause_profile_is_ordered_and_bounded(self):
        t = self.tuner()
        t.gaps = {"none": [0.05] * 20, "comma": [0.6] * 5, "sentence": [9.0] * 5}
        p = t.pause_profile()
        self.assertLess(p["none"], p["comma"])
        self.assertLess(p["comma"], p["sentence"])
        self.assertLessEqual(p["sentence"], 1.36)  # never more than 1.6x the default

    def test_soft_voice_makes_the_detector_more_sensitive_but_not_deaf_to_noise(self):
        t = self.tuner()
        t.speech_probs = [0.3] * 300
        self.assertEqual(t.vad_threshold(0.35), 0.27)
        t.noise_probs = [0.3] * 100
        self.assertEqual(t.vad_threshold(0.35), 0.4)


if __name__ == "__main__":
    unittest.main()
