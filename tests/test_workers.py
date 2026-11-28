"""The worker pool: order, a task that fails, a worker that dies, and a task that runs past its limit."""

import unittest

from linkgraph.benchmarks.parsing import workers

from .worker_tasks import double


class Workers(unittest.TestCase):
    def test_outcomes_come_in_the_order_of_the_tasks_whatever_the_number_of_workers(self):
        tasks = [str(n) for n in range(7)]
        inline = workers.run(tasks, 1, double)
        pooled = workers.run(tasks, 3, double)
        self.assertEqual([r["value"] for r in pooled], [r["value"] for r in inline])
        self.assertGreater(len({r["worker"] for r in pooled}), 1)

    def test_a_task_that_raises_fails_alone(self):
        outcomes = workers.run(["a", "raise", "b"], 2, double)
        self.assertEqual([r["outcome"] for r in outcomes], ["done", "failed", "done"])
        self.assertIn("ValueError", outcomes[1]["error"])

    def test_a_worker_that_dies_loses_only_its_task(self):
        outcomes = workers.run(["a", "die", "b", "c"], 2, double)
        self.assertEqual([r["outcome"] for r in outcomes], ["done", "failed", "done", "done"])
        self.assertEqual(outcomes[1]["error"], workers.DIED)

    def test_a_task_past_its_limit_is_stopped_and_the_rest_go_on(self):
        outcomes = workers.run(["a", "sleep", "b"], 2, double, limit=2)
        self.assertEqual([r["outcome"] for r in outcomes], ["done", "failed", "done"])
        self.assertIn("not finished within 2 seconds", outcomes[1]["error"])


if __name__ == "__main__":
    unittest.main()
