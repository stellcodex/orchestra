import sqlite3
import unittest
from hybrid_compute.queue import enqueue
from hybrid_compute.leases import claim, complete
from hybrid_compute.heartbeat import renew

class HeartbeatTests(unittest.TestCase):
    def test_renewal(self):
        with sqlite3.connect(":memory:") as db:
            enqueue(db,"job","cad",{})
            token=claim(db,"job","pc1",100)
            self.assertFalse(renew(db,"job","pc2",token,150))
            self.assertTrue(renew(db,"job","pc1",token,150))
            self.assertIsNone(claim(db,"job","pc2",220))
            self.assertFalse(renew(db,"job","pc1",token,270))
            second=claim(db,"job","pc2",270)
            self.assertIsNotNone(second)
            self.assertFalse(renew(db,"job","pc1",token,271))
            self.assertTrue(complete(db,"job","pc2",second,271))
            self.assertFalse(renew(db,"job","pc2",second,272))
