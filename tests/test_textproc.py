"""The deterministic text pipeline: vocabulary, fillers, voice commands, punctuation and learning."""
import unittest

import textproc as T

TERMS, ALIASES = T.parse_vocab(["kubectl | cube control | cube cuddle", "Kubernetes", "GitHub", "Maya", "Postgres",
                                "Terraform", "Sam"])
RULES = T.compile_rules(ALIASES)
NO_END = {"end_punctuation": False}


def run(raw, **cfg):
    return T.process(raw, dict(NO_END, **cfg), RULES, TERMS)


class Process(unittest.TestCase):
    def test_cases(self):
        cases = [
            ("um so i ran cube control on the cluster", "So I ran kubectl on the cluster"),
            ("we deploy it with kubernetes and terraform.", "We deploy it with Kubernetes and Terraform."),
            ("push it to github", "Push it to GitHub"),
            ("check post gress for the data", "Check Postgres for the data"),
            ("it was the same thing", "It was the same thing"),  # "same" must not become Sam
            ("send it to Dave. Scratch that. Send it to Maya.", "Send it to Maya."),
            ("first line new line second line new paragraph third", "First line\nsecond line\n\nthird"),
            ("I think terra form is good", "I think Terraform is good"),
            ("hmm, okay um let's go", "Okay let's go"),
            ("check the the database", "Check the database"),
        ]
        for raw, want in cases:
            with self.subTest(raw=raw):
                self.assertEqual(run(raw), want)

    def test_end_punctuation(self):
        self.assertEqual(T.process("can you send me the report", {}, [], []), "Can you send me the report?")
        self.assertEqual(T.process("we should ship it today", {}, [], []), "We should ship it today.")
        self.assertEqual(T.process("ok sounds good", {}, [], []), "Ok sounds good")  # under 4 words: untouched

    def test_words_are_kept_by_default(self):
        self.assertEqual(run("send it to dave no wait send it to maya"), "Send it to dave no wait send it to Maya")
        self.assertEqual(T.process("So, like, I think it's fine.", {}, [], []), "So, like, I think it's fine.")

    def test_optional_smoothing(self):
        self.assertEqual(run("send it to dave no wait send it to maya", self_corrections=True), "Send it to Maya")
        self.assertEqual(run("call me at five no wait six thirty", self_corrections=True),
                         "Call me at five no wait six thirty")  # can't be matched safely: left alone
        self.assertEqual(T.process("So, like, I think it's fine.", {"filler_strong": True}, [], []), "I think it's fine.")

    def test_terms_inside_bigger_tokens_are_left_alone(self):
        rules = T.compile_rules([("next", "NEXT")])
        self.assertEqual(T.apply_rules("open next.js and next", rules), "open next.js and NEXT")


class Pauses(unittest.TestCase):
    def test_thinking_pause_is_not_a_full_stop(self):
        words = [("update", 0, .3), ("the.", .35, .5), ("House", 1.6, 1.9)]
        self.assertEqual(T.punctuate_words(words), "update the house")

    def test_wrong_split_is_merged(self):
        self.assertEqual(T.punctuate_words([("today.", 0, .4), ("Or", 1.5, 1.6), ("wait", 1.7, 2)]), "today or wait")

    def test_comma_only_at_a_real_pause(self):
        def said(gap):
            return T.punctuate_words([("Thursday", 0, .5), ("and", .5 + gap, .6 + gap), ("then", .7 + gap, .9 + gap)])
        self.assertEqual(said(0.1), "Thursday and then")
        self.assertEqual(said(0.7), "Thursday, and then")


class Learning(unittest.TestCase):
    def test_learns_a_misheard_term(self):
        rules, vocab, _ = T.learn_from_edit("I use cooper netties daily", "I use Kubernetes daily")
        self.assertEqual((rules, vocab), ([("cooper netties", "Kubernetes")], ["Kubernetes"]))

    def test_never_learns_common_words(self):
        rules, vocab, skipped = T.learn_from_edit("they went to their house", "they went to there house")
        self.assertEqual((rules, vocab, skipped), ([], [], [("their", "there")]))

    def test_alias_must_sound_like_the_word(self):
        self.assertTrue(T.good_alias("chain lid", "Chainlit"))
        self.assertFalse(T.good_alias("banana", "Chainlit"))

    def test_finds_what_was_heard_in_place_of_a_term(self):
        self.assertEqual(T.heard_term("I opened chain lid on my laptop this morning", "I opened",
                                      "on my laptop this morning."), "chain lid")


if __name__ == "__main__":
    unittest.main()
