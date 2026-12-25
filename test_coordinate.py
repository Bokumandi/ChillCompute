import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent/'skills/chillcompute/scripts'))
import coordinate as c


class Coordination(unittest.TestCase):
    @unittest.skipUnless(os.name == 'nt', 'Windows sharing violation')
    def test_windows_reader_contention(self):
        import threading
        with tempfile.TemporaryDirectory() as tmp, patch.object(c,'ROOT',Path(tmp)):
            sample = (time.time(),65,None,44,False,False,False)
            c.publish('GO',sample)
            with (c.ROOT/'status.json').open('rb') as f:
                release = threading.Timer(.08,f.close)
                release.start()
                try:
                    c.publish('HOLD cooling',sample)
                finally:
                    release.join()
            self.assertEqual(c.decision(),'HOLD cooling')

    def test_probe_release_and_cooldown(self):
        import contextlib
        @contextlib.contextmanager
        def fake_probe():
            with c.slot() as available:
                self.assertFalse(available)
            yield lambda deadline: 82
        with tempfile.TemporaryDirectory() as tmp, patch.object(c,'ROOT',Path(tmp)), \
                patch.object(c.gpu_wake,'telemetry',fake_probe), \
                patch.object(c.subprocess,'Popen',side_effect=AssertionError):
            c.publish('GO',(time.time(),65,None,44,False,False,False))
            self.assertEqual(c.run_unit(['gpu'],True,1),75)
            self.assertEqual(c.decision(),'HOLD NVIDIA cooling')
            with c.slot() as available:
                self.assertTrue(available)
            with patch('time.time',return_value=time.time()+301):
                self.assertEqual(c.decision(),'HOLD stale')
                c.publish('GO',(time.time(),65,None,44,False,False,False))
                self.assertEqual(c.decision(),'GO')

    def test_publication(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(c,'ROOT',Path(tmp)):
            sample = (time.time(),65,None,44,False,False,False)
            c.publish('GO',sample)
            real = Path.replace
            calls = []
            def busy(src,dst):
                calls.append(src)
                if len(calls)<3:
                    self.assertNotEqual(c.decision(),'GO')
                    raise PermissionError()
                return real(src,dst)
            with patch.object(Path,'replace',busy):
                c.publish('HOLD cooling',sample)
            self.assertEqual(len(calls),3)
            self.assertEqual(c.decision(),'HOLD cooling')
            c.publish('GO',sample)
            with patch.object(Path,'replace',side_effect=PermissionError), patch('time.sleep'):
                with self.assertRaises(PermissionError):
                    c.publish('HOLD cooling',sample)
            self.assertNotEqual(c.decision(),'GO')

    def test_qualification(self):
        initial = dict(sample=98,pid=1,adapter='D3')
        def sense(t,state='GO',**kw):
            return (dict(dict(initial,sample=t,cpu=60,disk=41,adapter='measured',
                              gpu=52,throttle=False),**kw),state)
        cold = sense(102,'HOLD GPU unavailable',until=132,zero_until=132,adapter='unknown',gpu=0)
        warming = sense(104,'HOLD cooling',until=132,zero_until=132)
        good = [sense(132,'HOLD confirmation'),sense(134,'HOLD confirmation'),sense(136)]
        def simulate(seq):
            with patch.object(c,'snapshot',side_effect=seq), patch('time.sleep'), patch('time.time',return_value=100):
                return c.qualify(lambda _:52,time.monotonic()+1,initial)
        self.assertEqual(simulate([cold,warming,*good,good[-1]]),'GO')
        for stop in ['HOLD manual pause','HOLD peak or alarm','HOLD stale','HOLD scheduled',
                     'HOLD cooling','HOLD critical or SMART alarm requires review']:
            self.assertEqual(simulate([*good[:2],good[1],sense(136,stop,until=436)]),stop)
        self.assertEqual(simulate([*good,({},'HOLD manual pause'),({},'HOLD manual pause')]),'HOLD manual pause')
        self.assertFalse(c.transition(dict(until=140,zero_until=140),'HOLD cooling',100))

    def test_no_probe(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(c,'ROOT',Path(tmp)), \
                patch.object(c.gpu_wake,'telemetry',side_effect=AssertionError), \
                patch.object(c.subprocess,'call',return_value=17):
            c.publish('GO',(time.time(),65,None,44,False,False,False))
            self.assertNotEqual(c.decision(True),'GO')
            self.assertEqual(c.run_unit(['cpu'],False,0),17)
            with c.slot():
                self.assertEqual(c.run_unit(['gpu'],True,0),75)
            (c.ROOT/'pause').touch()
            self.assertEqual(c.run_unit(['gpu'],True,0),75)

    def test_device(self):
        h = ['temp', "GPU Consommation d'energie [W]", "Horloge GPU [MHz]",
             "Charge du coeur du GPU [%]", 'GPU Core Temperature [C]', "Horloge GPU [MHz]"]
        r = ['0', '0.000', '0.0', '0.0', '60', '111']
        def asleep():
            return c.sleeping(r, h, dict(gpu=[0]), 'card')
        with patch.object(c, 'power_state', return_value=4) as power:
            self.assertTrue(asleep())
            for state in (1, None):
                power.return_value = state
                self.assertFalse(asleep())
            power.return_value = 4
            r[1] = '1'
            self.assertFalse(asleep())

    def test_wake(self):
        gate = c.watch.Gate()
        states = [gate.update((i*2, 70, g, 45, False, False, False))
                  for i, g in enumerate([None]*3+[55]*3+[0])]
        self.assertEqual([x == 'GO' for x in states], [False,False,True,False,False,True,False])

    @unittest.skipUnless(os.name == 'nt', 'Windows interprocess lock')
    def test_admission(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(c, 'ROOT', Path(tmp)/'ChillCompute'):
            c.ROOT.mkdir()
            def attempt(*options):
                return subprocess.run([sys.executable,'-B',c.__file__,'run','--timeout','0',
                                       *options,'--',sys.executable,'-B','-c','exit(17)'],
                                      env=dict(os.environ, LOCALAPPDATA=tmp)).returncode
            self.assertNotEqual(c.decision(), 'GO')
            c.publish('GO', (time.time()-30,70,None,43,False,False,False))
            self.assertEqual(c.decision(), 'HOLD stale')
            c.publish('GO', (time.time(),70,None,43,False,False,False))
            self.assertEqual(attempt('--gpu'),75)
            with c.slot() as acquired:
                self.assertTrue(acquired)
                self.assertEqual(attempt(),75)
            (c.ROOT/'pause').touch()
            self.assertEqual(attempt(),75)
            (c.ROOT/'pause').unlink()
            c.publish('GO', (time.time(),70,None,43,False,False,False))
            self.assertEqual(attempt(),17)
