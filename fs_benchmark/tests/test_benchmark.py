import unittest,tempfile
from pathlib import Path
from benchmark import run,OPERATIONS
class BenchmarkTest(unittest.TestCase):
    def test_all(self):
        with tempfile.TemporaryDirectory() as d:
            for layout in ('flat','tree'):
                rows=run([3,5],16,3,list(OPERATIONS),layout,d)
                self.assertEqual(len(rows),18)
                self.assertTrue(all(len(r['samples'])==15 and r['mean']>=0 for r in rows))
                self.assertTrue(all(r['ratio']==1 for r in rows if r['count']==3))
                self.assertEqual(list(Path(d).iterdir()),[])
    def test_invalid(self):
        with self.assertRaises(ValueError): run([0],16,3,['read'])
if __name__=='__main__': unittest.main()
