"""Model requests sent several at a time: all are in flight together, and one that fails stops the run."""

import threading
import time
import unittest

from linkgraph.extract import llm_arm


class AskedTest(unittest.TestCase):
    def test_every_prompt_comes_back_once_with_its_own_answer(self):
        answers = dict(llm_arm.asked(list(range(20)), lambda n: n * n, jobs=4))
        self.assertEqual(answers, {n: n * n for n in range(20)})

    def test_requests_are_in_flight_together(self):
        # Each request waits until all three have started, which only happens if they run side by side.
        together = threading.Barrier(3, timeout=5)
        answers = dict(llm_arm.asked([1, 2, 3], lambda n: (together.wait(), n)[1], jobs=3))
        self.assertEqual(sorted(answers), [1, 2, 3])

    def test_a_failed_request_is_raised_and_the_rest_are_not_sent(self):
        sent = []

        def ask(n):
            sent.append(n)
            if n == 0:
                raise RuntimeError("rejected")
            time.sleep(0.05)
            return n
        with self.assertRaises(RuntimeError):
            list(llm_arm.asked(list(range(50)), ask, jobs=1))
        self.assertLess(len(sent), 50)

    def test_jobs_below_one_is_refused(self):
        with self.assertRaises(ValueError):
            list(llm_arm.asked([1], lambda n: n, jobs=0))


if __name__ == "__main__":
    unittest.main()
