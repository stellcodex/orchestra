import unittest
from hybrid_compute.registry import Registry
from hybrid_compute.admission import select_worker

class RegistryTests(unittest.TestCase):
    def test_admission(self):
        r=Registry({"pc1":["python"],"pc2":["python"]})
        with self.assertRaises(PermissionError):
            r.report("unknown",8192,0,False,100)
        r.report("pc1",4096,20,False,100)
        r.report("pc2",8192,60,False,100)
        self.assertEqual(select_worker(r.available(110),"python",2048).worker_id,"pc1")
        self.assertIsNone(select_worker(r.available(131),"python",2048))
        with self.assertRaises(ValueError):
            r.report("pc1",4096,20,False,99)
        with self.assertRaises(ValueError):
            r.report("pc1",4096,float("nan"),False,102)
        r.report("pc1",4096,20,True,102)
        self.assertIsNone(select_worker(r.available(103),"python",2048))
