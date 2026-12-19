import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent/'skills/chillcompute/scripts'))
from watch import Gate, sample, schema


def point(t, cpu=70, gpu=60, disk=40, throttle=False, critical=False, alarm=False):
    return t,cpu,gpu,disk,throttle,critical,alarm


class Tests(unittest.TestCase):
    def test_cycles(self):
        g = Gate(True)
        t = 0
        for duration, target in [(900,1800),(1800,3600),(3600,0)]:
            for i in range(0,duration+6,2):
                result = g.update(point(t+i))
            self.assertEqual(g.limit,target)
            self.assertEqual(result,'HOLD scheduled' if target else 'GO continuous')
            t += duration+184
        self.assertIn('peak',g.update(point(g.last+2,critical=True)))
        self.assertEqual(g.limit,900)

    def test_loss(self):
        g = Gate()
        self.assertEqual([g.update(point(t)) for t in (0,2,4,14,16,18,20)],
                         ['HOLD confirmation']*2+['GO','HOLD clock or gap']+['HOLD confirmation']*2+['GO'])
        self.assertIn('gap',g.update(point(20)))

    def test_heat(self):
        for kw in [dict(cpu=94),dict(gpu=82),dict(disk=72),dict(alarm=True)]:
            g = Gate()
            self.assertIn('peak',g.update(point(0,**kw)))
            self.assertIn('cooling',g.update(point(298)))
        for kw in [dict(cpu=90),dict(throttle=True)]:
            g = Gate()
            for i in range(3):
                g.update(point(i*2))
            for t in range(6,306,2):
                if g.update(point(t,**kw)).startswith('HOLD'):
                    break
            self.assertEqual(g.until,t+300)

    def test_row(self):
        h = ['Date','Time','CPU Package [°C]','Thermal Throttling [Yes/No]',
             'Critical Temperature [Yes/No]','GPU Temperature [°C]','Drive Temperature [°C]',
             'Drive Failure [Yes/No]','Drive Warning [Yes/No]']
        r = ['18.12.2026','1:2:3.456','72,3','No','Yes','0','42','No','No']
        g = Gate()
        self.assertIn('peak',g.update(sample(r,schema(h))))
        r[4] = 'No'
        s = sample(r,schema(h))
        self.assertIn('GPU unavailable',g.update(s))
        self.assertIn('cooling',g.update(point(s[0]+31)))
        self.assertIn("clock or gap",g.update(point(s[0]+298)))
        self.assertEqual([g.update(point(s[0]+t)) for t in (300,302,304)],
                         ['HOLD confirmation','HOLD confirmation','GO'])
        r[4] = 'Yes'
        self.assertTrue(sample(r,schema(h),False)[5])
        self.assertRaises(ValueError,schema,h[:-1])

    def test_live(self):
        import datetime
        import subprocess
        import tempfile
        import time
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'sensors.csv'
            path.write_text('Date,Time,CPU Package [°C],Thermal Throttling [Yes/No],Critical Temperature [Yes/No],GPU Temperature [°C],Drive Temperature [°C],Drive Failure [Yes/No],Drive Warning [Yes/No]\n',encoding='utf8')
            script = Path(__file__).parent/'skills/chillcompute/scripts/watch.py'
            import os
            with subprocess.Popen([sys.executable,str(script),str(path),'--live'],stdout=subprocess.PIPE,text=True,
                                  env=dict(os.environ, LOCALAPPDATA=folder)) as proc:
                try:
                    time.sleep(1)
                    with path.open('a') as f:
                        for i in range(3):
                            stamp = datetime.datetime.now()-datetime.timedelta(seconds=4-i*2)
                            f.write(stamp.strftime('%d.%m.%Y,%H:%M:%S.%f')+',65,No,No,48,38,No,No\n')
                    time.sleep(2)
                    with path.open('a') as f:
                        f.write('bad,row\n')
                    out,_ = proc.communicate(timeout=5)
                    self.assertIn('GO 900',out)
                    self.assertNotEqual(proc.returncode,0)
                finally:
                    if proc.poll() is None:
                        proc.kill()
