"""Read HWiNFO sensor logs locally. No process control."""
import argparse
import csv
import datetime as dt
import json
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
    gpu = find('^(temperature gpu|gpu temperature) ', '[°c]')
    disks = find('^(temperature du disque|drive temperature) ', '[°c]')
    alarms = find('defaillance du disque|avertissement de disque|drive failure|drive warning', '[yes/no]')
    groups = dict(cpu=cpu, throttle=throttle, critical=critical, gpu=gpu, disks=disks, alarms=alarms)
    if not all(groups.values()) or len(alarms) < 2 * len(disks):
        raise ValueError(f'Incomplete sensor map {groups}')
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
    if live and not all(data['gpu']):
        gpu = 0
    return (stamp, max(data['cpu']), gpu, max(data['disks']),
            any(data['throttle']), any(data['critical']), any(data['alarms']))


class Gate:
    def __init__(self, adaptive=False):
        self.adaptive = adaptive
        self.limit = 900
        self.last = self.start = None
        self.until = self.clear = 0
        self.window = deque(maxlen=2000)

    def hold(self, reason, until=0):
        if reason != "scheduled":
            self.limit = 900
        self.until = max(self.until, until)
        self.start = self.last = None
        self.clear = 0
        self.window.clear()
        return 'HOLD ' + reason

    def update(self, s):
        t,c,g,d,w,critical,alarm = s
        if self.last is not None and not 0 < t-self.last <= 9:
            return self.hold('clock or gap', t+300 if critical or alarm or g >= 82 or d >= 72 or c >= 94 else 0)
        self.last = t
        if critical or alarm or g >= 82 or d >= 72 or c >= 94:
            return self.hold('peak or alarm', t+300)
        if not g:
            return self.hold('GPU unavailable', t+30)
        if t < self.until:
            return 'HOLD cooling'
        if self.start is None:
            self.clear = self.clear+1 if not w and c < 86 and g < 76 and d < 64 else 0
            if self.clear < 3:
                return 'HOLD confirmation'
            self.start = t
        self.window.append(s)
        recent = list(self.window)[-30:]
        if len(recent) >= 28 and (mean(x[1] for x in recent) >= 88 or
                                  min(x[2] for x in recent) >= 76 or min(x[3] for x in recent) >= 66):
            return self.hold('sustained heat', t+300)
        long = list(self.window)[-150:]
        if len(long) == 150 and t-self.start >= 300 and (
                mean(x[1] for x in long) >= 82 or mean(x[4] for x in long) >= .35):
            return self.hold('pressure', t+300)
        if self.limit and t-self.start >= self.limit:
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
        return 'GO'


def run(path, live=False, encoding='utf-8-sig', adaptive=False, start=None, end=None):
    gate = Gate(adaptive)
    rows = []
    sensors = {}
    with open(path, 'rb') as f:
        header = f.readline().decode(encoding)
        sep = ';' if header.count(';') > header.count(',') else ','
        def parse(line):
            return next(csv.reader([line], delimiter=sep, strict=True))
        h = parse(header)
        groups = schema(h)
        print(json.dumps(groups), flush=True)
        if live:
            f.seek(0, 2)
            print('HOLD waiting for new samples', flush=True)
        while True:
            pos = f.tell()
            raw = f.readline()
            if live and not raw.endswith(b'\n'):
                f.seek(pos)
                if gate.last is None or not -2 <= time.time()-gate.last <= 9:
                    print(gate.hold('no fresh data'), flush=True)
                time.sleep(1)
                continue
            if not raw:
                break
            r = parse(raw.decode(encoding))
            if r == h:
                if live:
                    raise ValueError('logging stopped')
                continue
            if not live and r[:2] == ['', '']:
                continue
            if len(r) != len(h):
                raise ValueError('column count changed')
            s = sample(r, groups, live)
            if live:
                state = gate.update(s) if -2 <= time.time()-s[0] <= 9 else gate.hold('stale')
                print(state, gate.limit, *s, flush=True)
            elif (start is None or s[0] >= start) and (end is None or s[0] < end):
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
    p.add_argument('--adaptive', action='store_true')
    p.add_argument('--start', type=dt.datetime.fromisoformat)
    p.add_argument('--end', type=dt.datetime.fromisoformat)
    p.add_argument('--encoding', default='utf-8-sig')
    a = p.parse_args()
    if a.live and (a.start or a.end):
        p.error('Time filters require offline analysis')
    try:
        run(a.path, a.live, a.encoding, a.adaptive,
            a.start and a.start.timestamp(), a.end and a.end.timestamp())
    except (OSError, ValueError, csv.Error, IndexError, OverflowError) as exc:
        raise SystemExit(f'HOLD {exc}')
