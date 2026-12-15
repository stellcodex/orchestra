import unittest
from hybrid_compute.admission import Worker, select_worker

class WorkerSelectionTests(unittest.TestCase):
    def test_selection(self):
        def worker(name, ram=4096, busy=False, trusted=True, free=True, caps=("python",)):
            return Worker(name,frozenset(caps),ram,busy,trusted,free)
        valid=worker("local")
        workers=[valid,worker("paid",8192,free=False),worker("busy",8192,busy=True),
                 worker("unknown",8192,trusted=False),worker("small",128),
                 worker("cad",8192,caps=("cad",))]
        self.assertEqual(select_worker(workers,"python",1024),valid)
        self.assertIsNone(select_worker(workers,"gpu",1024))
        self.assertIsNone(select_worker(workers,"python",16384))
        with self.assertRaises(ValueError):
            select_worker(workers,"python",-1)
