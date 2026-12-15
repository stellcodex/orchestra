import sqlite3
import unittest
from hybrid_compute.queue import enqueue
from hybrid_compute.leases import claim, complete

class LeaseTests(unittest.TestCase):
    def test_recovery(self):
        db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        enqueue(db,"job","python",{"task":"test"})
        first=claim(db,"job","pc1",100)
        self.assertIsNotNone(first)
        self.assertIsNone(claim(db,"job","pc2",101))
        second=claim(db,"job","pc2",220)
        self.assertIsNotNone(second)
        self.assertNotEqual(first,second)
        self.assertFalse(complete(db,"job","pc1",first,221))
        self.assertTrue(complete(db,"job","pc2",second,221))
        self.assertIsNone(claim(db,"job","pc3",222))
        self.assertFalse(complete(db,"job","pc2",second,222))
