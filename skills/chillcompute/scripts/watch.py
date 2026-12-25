"""Read HWiNFO sensor logs locally. No process control."""
import argparse
import csv
import datetime as dt
import json
import os
from pathlib import Path
from contextlib import contextmanager
import re
import time
import unicodedata
from collections import deque
from statistics import mean


def key(s):
    return ''.join(c for c in unicodedata.normalize('NFKD', s.lower().replace('œ', 'oe'))
                   if not unicodedata.combining(c)).strip()


def schema(header):
    names = list(map(key, header))
    def find(pattern, unit):
        return [i for i, n in enumerate(names) if re.search(pattern, n) and unit in n]
    cpu = find(r'^(cpu entier|cpu package|core max|coeur max|temperatures a coeur|core temperatures) ', '[°c]')
    if not any(names[i].startswith(('cpu entier ', 'cpu package ')) for i in cpu):
        raise ValueError('CPU package missing')
    throttle = find('thermal throttling|limitation thermique|etranglement thermique', '[yes/no]')
    critical = find('temperature critique|critical temperature', '[yes/no]')
    gpu = find(r'^(temperature gpu|gpu temperature) \[°c\]$', '[°c]')
    disks = find(r'^(temperature du disque|drive temperature) \[°c\]$', '[°c]')
    alarms = find('defaillance du disque|avertissement de disque|drive failure|drive warning', '[yes/no]')
    groups = dict(cpu=cpu, throttle=throttle, critical=critical, gpu=gpu, disks=disks, alarms=alarms)
    if not all(groups.values()) or len(alarms) != 2 * len(disks):
        raise ValueError(f'Incomplete sensor map {groups}')
    for i, stop in zip(disks, disks[1:] + [len(names)]):
        labels = [names[j] for j in alarms if i < j < stop]
        if len(labels) != 2 or sum(bool(re.search('failure|defaillance', n)) for n in labels) != 1:
            raise ValueError('Check SMART failure and warning for each drive')
    return groups


def sample(row, groups, live=True):
    day, month, year = map(int, re.split(r'[./-]', row[0]))
    if day > 1900:
        day, year = year, day
    if year < 1000:
        raise ValueError('Use four-digit years')
    clock = row[1].strip().replace(',', '.')
    stamp = dt.datetime.strptime(f'{year}-{month}-{day} {clock}',
                                 '%Y-%m-%d %H:%M:%S' + ('.%f' if '.' in clock else '')).timestamp()
    def temperature(i):
        v = float(row[i].replace(',', '.'))
        if i in groups["gpu"] and v == 0:
            return 0
        if not 0 < v < 130:
            raise ValueError(f'unavailable temperature {i}')
        return v
    def flag(i):
        v = key(row[i])
        if v not in ('oui', 'yes', 'non', 'no', '0', '1'):
            raise ValueError(f'unknown flag {i}')
        return v in ('oui', 'yes', '1')
    data = {k: [(temperature if k in ('cpu','gpu','disks') else flag)(i) for i in indices]
            for k, indices in groups.items()}
    gpu = max(data['gpu'])
    if live and gpu < 82 and not all(data['gpu']):
        gpu = 0
    return (stamp, max(data['cpu']), gpu, max(data['disks']),
            any(data['throttle']), any(data['critical']), any(data['alarms']))


class Gate:
    def __init__(self, adaptive=False, *, coordinated=False):
        self.adaptive = adaptive
        self.coordinated = coordinated
        self.peak = None
        self.recovery = None
        self.limit = 900
        self.elapsed = 0
        self.last = self.start = None
        self.until = self.clear = 0
        self.window = deque(maxlen=2000)
        self.gpu_ready = 0

    def hold(self, reason, until=0):
        if not self.coordinated and self.start is not None and self.last is not None:
            self.elapsed += max(0, self.last-self.start)
        if reason in ('scheduled', 'peak or alarm', 'pressure', 'sustained heat'):
            self.elapsed = 0
        if reason != "scheduled":
            self.limit = 900
        self.until = max(self.until, until)
        self.start = self.last = None
        self.clear = 0
        self.window.clear()
        self.gpu_ready = 0
        return 'HOLD ' + reason

    def update(self, s):
        t,c,g,d,w,critical,alarm = s
        # None is reserved for an independently confirmed sleeping adapter.
        if g is None and self.adaptive:
            return self.hold('GPU asleep in adaptive mode')
        hot_gpu = g is not None and g >= 82
        if self.last is not None and not 0 < t-self.last <= 9:
            return self.hold('clock or gap', t+300 if critical or alarm or hot_gpu or d >= 72 or c >= 94 else 0)
        self.last = t
        if self.coordinated and c >= 94:
            repeated = self.peak is not None and t-self.peak <= 60
            self.peak = t
            self.recovery = None
            prior = list(self.window)[-29:] + [s]
            hot_run = len(prior) >= 28 and mean(x[1] for x in prior) >= 88
            if (not repeated and not hot_run and c < 97 and not (critical or alarm or hot_gpu or d >= 72)
                    and g != 0 and t >= self.until):
                self.recovery = []
                return self.hold('CPU peak', t+30)
        if critical or alarm or hot_gpu or d >= 72 or c >= 94:
            return self.hold('peak or alarm', t+300)
        if self.recovery is not None and 0 < t-self.peak <= 30:
            self.recovery.append(s)
            if len(self.recovery) >= 5 and (mean(x[1] for x in self.recovery) >= 88 or
                                           mean(x[4] for x in self.recovery) >= .35):
                self.recovery = None
                return self.hold('sustained heat', t+300)
        if g == 0:
            return self.hold('GPU unavailable', t+30)
        if t < self.until:
            return 'HOLD cooling'
        if g is None:
            self.gpu_ready = 0
        elif self.gpu_ready < 3:
            self.gpu_ready = self.gpu_ready+1 if not w and c < 86 and g < 76 and d < 64 else 0
        if self.start is None:
            self.clear = self.clear+1 if not w and c < 86 and (g is None or g < 76) and d < 64 else 0
            if self.clear < 3:
                return 'HOLD confirmation'
            self.start = t
        self.window.append(s)
        recent = list(self.window)[-30:]
        if len(recent) >= 28 and (mean(x[1] for x in recent) >= 88 or
                                  all(x[2] is not None and x[2] >= 76 for x in recent) or min(x[3] for x in recent) >= 66):
            return self.hold('sustained heat', t+300)
        long = list(self.window)[-150:]
        if len(long) == 150 and t-self.start >= 300 and (
                mean(x[1] for x in long) >= 82 or mean(x[4] for x in long) >= .35):
            return self.hold('pressure', t+300)
        if not self.coordinated and self.limit and self.elapsed+t-self.start >= self.limit:
            if self.adaptive:
                r = list(self.window)
                stable = (len(r) >= int(self.limit*.46) and mean(x[1] for x in r) < 78
                          and mean(x[4] for x in r) < .10 and max(x[2] for x in r) < 76
                          and max(x[3] for x in r) < 64 and all(
                              mean(x[i] for x in long) <= mean(x[i] for x in r[150:300])+delta
                              for i,delta in ((1,4),(2,4),(3,5))))
                self.limit = {900:1800,1800:3600,3600:0}[self.limit] if stable else 900
                if not self.limit:
                    return "GO continuous"
            return self.hold('scheduled', t+180)
        if g is not None and self.gpu_ready < 3:
            return 'HOLD GPU wake confirmation'
        return 'GO'


@contextmanager
def checkpoint():
    # One thermal budget per user across log rotations. Never write into sensor logs.
    root = Path(os.getenv('LOCALAPPDATA') or Path.home()) / 'ChillCompute'
    root.mkdir(parents=True, exist_ok=True)
    with (root/'reader.lock').open('a+b') as lock:
        lock.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield root/'rest.json'


def follow(path, f, decode, gate, store, acknowledge=False, *, report=None, check_source=None):
    original = os.fstat(f.fileno())
    wall, mono = time.time(), time.monotonic()
    alarm = reviewed = 0
    if store.exists():
        state = json.loads(store.read_text(encoding='ascii'))
        gate.until, gate.elapsed = state['until'], state['elapsed']
        alarm, reviewed = state['alarm'], state['reviewed']
        if wall < state['saved']-2:
            raise ValueError('system clock moved backwards')
    if acknowledge and alarm:
        reviewed = max(reviewed, alarm)
        alarm = 0

    def save(now):
        work = gate.elapsed
        if gate.start is not None and not gate.coordinated:
            work += max(0, gate.last-gate.start)
        tmp = store.with_suffix('.tmp')
        tmp.write_text(json.dumps(dict(until=gate.until, elapsed=work, alarm=alarm,
                                       reviewed=reviewed, saved=now), allow_nan=False), encoding='ascii')
        tmp.replace(store)

    def hazards(s):
        nonlocal alarm
        t,c,g,d,_,critical,smart = s
        if critical or smart:
            if t > reviewed:
                alarm = max(alarm, t)
        if critical or smart or c >= 94 or (g is not None and g >= 82) or d >= 72:
            gate.until = max(gate.until, t+300)
        elif g == 0:
            gate.until = max(gate.until, t+30)

    # Existing rows may veto a start but never count towards confirmation.
    print('HOLD waiting for new samples', flush=True)
    boundary = original.st_size
    previous = None
    while f.tell() < boundary:
        pos = f.tell()
        line = f.readline(boundary-pos)
        if not line.endswith(b'\n'):
            f.seek(pos)
            break
        s = decode(line)
        if s[0] > wall+2:
            raise ValueError('future history')
        prior = (alarm, gate.until)
        hazards(s)
        if prior != (alarm, gate.until) and (alarm or gate.until > wall):
            save(wall)
        previous = s[0]
    save(wall)
    if alarm:
        raise ValueError('critical or SMART alarm requires review')
    if gate.until > wall:
        print('HOLD prior rest', gate.until, flush=True)
    fresh = received = None
    high_water = boundary
    while True:
        if check_source:
            check_source()
        stat = os.stat(path)
        if not os.path.samestat(original, stat) or stat.st_size < high_water:
            raise ValueError('log replaced or truncated')
        high_water = stat.st_size
        now, tick = time.time(), time.monotonic()
        if abs((now-wall)-(tick-mono)) > 2:
            raise ValueError('clock changed')
        pos = f.tell()
        line = f.readline()
        if not line.endswith(b'\n'):
            f.seek(pos)
            if fresh is None or tick-received > 9 or not -2 <= now-fresh <= 9:
                state = gate.hold('no fresh data')
                if report:
                    report(state, None, gate.until)
                print(state, flush=True)
            time.sleep(1)
            continue
        s = decode(line)
        t = s[0]
        if t > now+2:
            raise ValueError('future sample')
        if (not gate.coordinated or pos < boundary or now-t > 9 or s[5] or s[6]
                or (previous is not None and t <= previous)):
            hazards(s)
        if alarm:
            save(now)
            raise ValueError('critical or SMART alarm requires review')
        if previous is not None and t <= previous:
            save(now)
            raise ValueError('clock regression or duplicate')
        previous = t
        if pos < boundary or now-t > 9:
            state = gate.hold('stale or partial at start')
        else:
            if received is not None and tick-received > 9:
                gate.hold('no fresh data')
            fresh, received = t, tick
            state = gate.update(s)
        save(now)
        # Drain buffered data before announcing readiness.
        if state.startswith('GO') and f.tell() < os.fstat(f.fileno()).st_size:
            continue
        if report:
            report(state, s, gate.until)
        print(state, gate.limit, *s, flush=True)


def run(path, live=False, encoding='utf-8-sig', adaptive=False, start=None, end=None, acknowledge=False):
    gate = Gate(adaptive)
    rows = []
    sensors = {}
    with open(path, 'rb') as f:
        header = f.readline().decode(encoding)
        if live and not header.endswith('\n'):
            raise ValueError('incomplete header')
        sep = ';' if header.count(';') > header.count(',') else ','
        def parse(line):
            return next(csv.reader([line], delimiter=sep, strict=True))
        h = parse(header)
        groups = schema(h)
        print(json.dumps(groups), flush=True)
        if live:
            def decode(raw):
                row = parse(raw.decode(encoding))
                if row == h:
                    raise ValueError('logging stopped')
                if len(row) != len(h):
                    raise ValueError('column count changed')
                return sample(row, groups)
            with checkpoint() as store:
                return follow(path, f, decode, gate, store, acknowledge)
        for raw in f:
            r = parse(raw.decode(encoding))
            if r == h:
                continue
            if not live and r[:2] == ['', '']:
                continue
            if len(r) != len(h):
                raise ValueError('column count changed')
            s = sample(r, groups, live)
            if (start is None or s[0] >= start) and (end is None or s[0] < end):
                rows.append(s)
                for i in groups["cpu"] + groups["disks"]:
                    sensors.setdefault(i, []).append(float(r[i].replace(",", ".")))
    if not rows:
        raise ValueError('empty log')
    gaps = [b[0]-a[0] for a,b in zip(rows, rows[1:])]
    result = dict(samples=len(rows), gaps_over_9s=sum(x > 9 for x in gaps),
                  non_monotonic=sum(x <= 0 for x in gaps), max_gap=max(gaps, default=0))
    result['first'] = dt.datetime.fromtimestamp(rows[0][0]).isoformat()
    result['last'] = dt.datetime.fromtimestamp(rows[-1][0]).isoformat()
    result['throttle_pct'] = round(100*mean(x[4] for x in rows), 3)
    for i,k in enumerate(('cpu','gpu','hottest_disk'), 1):
        values = sorted(x[i] for x in rows if x[i])
        result[k+"_missing"] = len(rows)-len(values)
        if not values:
            continue
        result[k] = dict(mean=round(mean(values),2), peak=max(values), p95=values[(95*len(values)-1)//100])
    for i,k in enumerate(('throttle','critical','disk_alarm'), 4):
        result[k] = sum(x[i] for x in rows)
    result["by_column"] = {i: dict(mean=round(mean(v), 3), peak=max(v)) for i,v in sensors.items()}
    print(json.dumps(result))
    return result


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('path')
    p.add_argument('--live', action='store_true')
    p.add_argument('--acknowledge-alarm', action='store_true')
    p.add_argument('--adaptive', action='store_true')
    p.add_argument('--start', type=dt.datetime.fromisoformat)
    p.add_argument('--end', type=dt.datetime.fromisoformat)
    p.add_argument('--encoding', default='utf-8-sig')
    a = p.parse_args()
    if a.live and (a.start or a.end):
        p.error('Time filters require offline analysis')
    try:
        run(a.path, a.live, a.encoding, a.adaptive,
            a.start and a.start.timestamp(), a.end and a.end.timestamp(), a.acknowledge_alarm)
    except (OSError, ValueError, csv.Error, IndexError, OverflowError) as exc:
        raise SystemExit(f'HOLD {exc}')
