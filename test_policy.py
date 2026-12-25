"""Regression tests for the shared Windows policy. No real workload or sensors."""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent/'skills/chillcompute/scripts'))
import coordinate as c


def point(t, cpu=65, gpu=None, disk=42, throttle=False, critical=False, smart=False):
    return t, cpu, gpu, disk, throttle, critical, smart


class Policy(unittest.TestCase):
    def test_idle_and_legacy(self):
        for coordinated in (True, False):
            gate = c.watch.Gate(coordinated=coordinated)
            states = [gate.update(point(i)) for i in range(0, 3600, 2)]
            self.assertEqual('HOLD scheduled' in states, not coordinated)

    def test_peak_requires_clean_readings(self):
        g = c.watch.Gate(coordinated=True)
        self.assertEqual(g.update(point(0,96,throttle=True)), 'HOLD CPU peak')
        for t in range(2, 38, 2):
            self.assertNotEqual(g.update(point(t, throttle=t==32)), 'GO')
        self.assertEqual(g.update(point(38)), 'GO')
        self.assertEqual(g.update(point(42,94)), 'HOLD peak or alarm')
        self.assertEqual(g.until,342)

    def test_hot_recovery(self):
        for hot in (dict(cpu=89),dict(throttle=True)):
            g = c.watch.Gate(coordinated=True)
            g.update(point(0,94))
            for t in range(2,12,2):
                g.update(point(t,**hot))
            self.assertEqual(g.until,310)

    def test_protections(self):
        for hazard in [dict(cpu=97),dict(cpu=95,gpu=82),dict(disk=72),
                       dict(critical=True),dict(smart=True),dict(cpu=94,gpu=0)]:
            g = c.watch.Gate(coordinated=True)
            g.update(point(10,**hazard))
            self.assertEqual(g.until,310)
        g = c.watch.Gate(coordinated=True)
        for t in range(0,64,2):
            g.update(point(t,65 if t<6 else 89))
        self.assertEqual(g.until,358)  # 28 samples from t=4 through t=58

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = patch.object(c,'ROOT',Path(tmp.name))
        root.start()
        self.addCleanup(root.stop)
        c.publish('GO',point(time.time()))

    def test_budget(self):
        for duration in (850,50):
            with patch('time.monotonic',side_effect=[0,duration]):
                with c.meter():
                    self.assertNotEqual(c.decision(),'GO')
        self.assertEqual(c.decision(),'HOLD scheduled')
        with patch('time.time',return_value=time.time()+181):
            self.assertEqual(c.budget(),(0,0))
            self.assertEqual(c.decision(),'HOLD stale')

    def test_invalid_budget(self):
        for data in ('{', '{"running":true}', '{"running":false,"seconds":-1,"end":10}'):
            (c.ROOT/'work.json').write_text(data)
            self.assertNotEqual(c.decision(),'GO')

    def test_light(self):
        src = c.ROOT/'input.mov'
        src.touch()
        copy = ['ffmpeg','-i',str(src),'-c','copy','out.mp4']
        probe = ['ffprobe.exe','-show_format',str(src)]
        for heavy in [copy[:-2]+['libx264','out.mp4'], ['blender','-b'],
                      ['ffprobe','-count_frames',str(src)]]:
            self.assertFalse(c.light_edit(heavy))
        with patch.object(c.subprocess,'call',return_value=0) as call:
            for cmd in (probe,copy):
                self.assertEqual(c.run_unit(cmd,False,0),0)
            self.assertFalse((c.ROOT/'work.json').exists())
            (c.ROOT/'pause').touch()
            self.assertEqual(c.run_unit(copy,False,0),75)
            self.assertEqual(call.call_count,2)

    def test_gpu_meter_excludes_qualification(self):
        from contextlib import nullcontext
        def qualified(*args):
            self.assertFalse((c.ROOT/'work.json').exists())
            return 'GO'
        with patch.object(c.gpu_wake,'telemetry',return_value=nullcontext()), \
                patch.object(c,'qualify',side_effect=qualified), patch.object(c.subprocess,'Popen') as launch:
            launch.return_value.wait.return_value = 19
            self.assertEqual(c.run_unit(['render'],True,5),19)
            self.assertFalse(json.loads((c.ROOT/'work.json').read_text())['running'])
