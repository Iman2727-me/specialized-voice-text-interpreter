"""The guard that decides whether the local language model's answer may replace what you said. No model needed."""
import unittest

import llm

TERMS = {"kubectl", "github"}


class SameWords(unittest.TestCase):
    """Default mode: only punctuation, capitals and your own terms may change."""

    def test_punctuation_is_allowed(self):
        self.assertTrue(llm.same_words("yeah ill look tonight", "Yeah, I'll look tonight.", TERMS))

    def test_misheard_term_is_allowed(self):
        self.assertTrue(llm.same_words("i ran cube control today", "I ran kubectl today.", TERMS))

    def test_changed_dropped_or_added_words_are_rejected(self):
        for out in ("We should launch it.", "Ship it.", "We should really ship it.", ""):
            with self.subTest(out=out):
                self.assertFalse(llm.same_words("we should ship it", out, TERMS))


class Trustworthy(unittest.TestCase):
    """Applies in both modes."""

    def test_rejects_answers_instead_of_cleanup(self):
        self.assertFalse(llm.is_trustworthy("what is the capital of france", "Paris.", TERMS))

    def test_rejects_flipped_meaning(self):
        self.assertFalse(llm.is_trustworthy("we should ship it today", "We should not ship it today.", TERMS))

    def test_accepts_a_spoken_correction(self):
        self.assertTrue(llm.is_trustworthy("send it to sam no wait send it to dave", "Send it to Dave.", TERMS))


class Fallback(unittest.TestCase):
    def test_returns_none_when_not_running(self):
        self.assertIsNone(llm.LocalLLM(".", {}).clean("some text here", [], set()))

    def test_bad_output_is_discarded(self):
        model = llm.LocalLLM(".", {"verbatim": True})
        model.ready = True
        model._chat = lambda *a, **k: "Sure! Paris is the capital of France."
        self.assertIsNone(model.clean("what is the capital of france", [], set()))
        model._chat = lambda *a, **k: "What is the capital of France?"
        self.assertEqual(model.clean("what is the capital of france", [], set()), "What is the capital of France?")


if __name__ == "__main__":
    unittest.main()
