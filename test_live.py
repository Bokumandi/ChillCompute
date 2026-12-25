import contextlib
import datetime as dt
import io

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent/'skills/chillcompute/scripts'))
import watch

HEADER = ('Date,Time,CPU Package [°C],Thermal Throttling [Yes/No],Critical Temperature [Yes/No],'
          'GPU Temperature [°C],Drive Temperature [°C],Drive Failure [Yes/No],Drive Warning [Yes/No]\n')


class Done(Exception):
    pass


class Live(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root/'log.csv'
        self.path.write_text(HEADER, encoding='utf8')
        self.now = dt.datetime(2025, 1, 1, 23, 59, 55).timestamp()

    def row(self, offset=0, cpu=65, critical='No'):
        stamp = dt.datetime.fromtimestamp(self.now+offset)
        return stamp.strftime('%d.%m.%Y,%H:%M:%S')+f',{cpu},No,{critical},50,40,No,No\n'

    def append(self, text):
        with self.path.open('a', encoding='utf8') as f:
            f.write(text)
        os.utime(self.path, (1_700_000_000, 1_700_000_000))

    def simulate(self, ticks, action=None, ack=False):
        output = io.StringIO()
        count = 0

        def step(seconds):
            nonlocal count
            if count == ticks:
                raise Done
            count += 1
            self.now += seconds
            if action:
                action(count)
            elif count % 2 == 0:
                self.append(self.row())

        with patch.dict(os.environ, LOCALAPPDATA=str(self.root)), patch.object(
                watch.time, 'time', lambda: self.now), patch.object(
                watch.time, 'monotonic', lambda: self.now), patch.object(
                watch.time, 'sleep', step), contextlib.redirect_stdout(output):
            with contextlib.suppress(Done):
                watch.run(self.path, live=True, adaptive=True, acknowledge=ack)
        return output.getvalue()

    def test_shared_live_peak_and_smart_latch(self):
        def feed(i):
            if i % 2 == 0:
                self.append(self.row(cpu=95 if i == 2 else 65))
        with patch.object(watch,'Gate',return_value=watch.Gate(coordinated=True)):
            output = self.simulate(36,feed)
            self.assertIn('HOLD CPU peak',output)
            self.assertEqual(output.count('GO '),1)
        with patch.object(watch,'Gate',return_value=watch.Gate(coordinated=True)):
            with self.assertRaisesRegex(ValueError,'SMART'):
                self.simulate(2,lambda i:self.append(self.row().replace(',40,No,No',',40,Yes,No')))
            with self.assertRaisesRegex(ValueError,'SMART'):
                self.simulate(2)

    def test_eof_and_silence(self):
        def feed(i):
            if i <= 910 and i % 2 == 0:
                self.append(self.row())
        log = self.simulate(920, feed).split('HOLD scheduled 1800 ')[1]
        self.assertIn('HOLD cooling 1800', log)
        self.assertLess(log.index('HOLD cooling'), log.index('HOLD no fresh data'))
        self.assertNotIn('GO ', self.simulate(6))

    def test_restart(self):
        self.append(self.row(-192,95))
        self.assertNotIn('GO ', self.simulate(104))
        self.assertNotIn('GO ', self.simulate(6))
        self.assertIn('GO 900', self.simulate(6))

    def test_alarm_across_rotation(self):
        self.append(self.row(-12,critical='Yes'))
        with self.assertRaisesRegex(ValueError,'requires review'):
            self.simulate(1)
        self.path.write_text(HEADER, encoding='utf8')
        with self.assertRaisesRegex(ValueError,'requires review'):
            self.simulate(1)
        self.assertNotIn('GO ', self.simulate(6,ack=True))

    def test_partial(self):
        self.append(self.row()[:-1])
        def feed(i):
            self.append('\n' if i == 1 else self.row())
        self.assertNotIn('GO ',self.simulate(3,feed))

    def test_truncated(self):
        with self.assertRaisesRegex(ValueError,'truncated'):
            self.simulate(2,lambda i:self.path.write_bytes(b''))

    def test_missing(self):
        self.path.unlink()
        with patch.dict(os.environ, LOCALAPPDATA=str(self.root)):
            with self.assertRaises(FileNotFoundError):
                watch.run(self.path,live=True)

    def test_multigpu(self):
        groups = watch.schema((HEADER.strip()+',GPU Temperature [°C]').split(','))
        row = (self.row().strip()+',0').split(',')
        row[5] = '90'
        gate = watch.Gate()
        self.assertIn('peak',gate.update(watch.sample(row,groups)))
        self.assertEqual(gate.until, self.now+300)

    def test_width_change(self):
        self.path.write_text(HEADER.strip()+',extra'*472+'\n', encoding='utf8')
        with self.assertRaisesRegex(ValueError,'column count'):
            self.simulate(1,lambda i:self.append(self.row().strip()+',1'*473+'\n'))

    def test_short_interruptions(self):
        g = watch.Gate()
        for i in range(0, 920, 2):
            if i == 450:
                g.hold('no fresh data')
            status = g.update((i,60,50,40,False,False,False))
            if 'scheduled' in status:
                break
        self.assertEqual(status,'HOLD scheduled')

    def test_replacement(self):
        actual = os.path.samestat
        results = iter([True, False])
        with patch.object(os.path, 'samestat', side_effect=lambda a,b: actual(a,b) and next(results)):
            with self.assertRaisesRegex(ValueError, 'replaced'):
                self.simulate(3)

    def test_restart_scheduled(self):
        self.assertIn('HOLD scheduled 1800', self.simulate(906))
        self.assertNotIn('GO ', self.simulate(178))
        self.assertIn('GO 900', self.simulate(6))

    def test_missing_gpu_and_recovery(self):
        def feed(i):
            self.append(self.row().replace(',50,',',0,') if i == 1 else self.row())
        self.assertNotIn('GO ',self.simulate(32,feed))
        self.assertIn('GO ',self.simulate(6))

    def test_two_warnings(self):
        with self.assertRaisesRegex(ValueError, 'SMART'):
            watch.schema(HEADER.replace('Drive Failure','Drive Warning').strip().split(','))
