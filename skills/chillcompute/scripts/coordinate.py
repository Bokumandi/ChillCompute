"""Per-user thermal monitor and cooperative admission for bounded jobs."""
import argparse
import contextlib
import csv
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time

import watch
import gpu_wake

VERSION = '1.2.0'

ROOT = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ChillCompute"
REDIRECTED = ROOT.parent.name.lower().startswith('#!sandbox.')
if REDIRECTED:
    # Diagnostic only. Never take a second lock or launch in a virtual profile.
    ROOT = Path(os.environ['USERPROFILE']) / 'AppData/Local/ChillCompute'


def power_state(device):
    import ctypes as c
    api = c.WinDLL("cfgmgr32")
    node = c.c_uint32()
    if api.CM_Locate_DevNodeW(c.byref(node), c.c_wchar_p(device), 0):
        return None
    data = (c.c_uint32 * 14)()
    size = c.c_uint32(c.sizeof(data))
    kind = c.c_uint32()
    # CM_DRP_DEVICE_POWER_DATA, CM_POWER_DATA.PD_MostRecentPowerState
    if api.CM_Get_DevNode_Registry_PropertyW(node, 31, c.byref(kind), data, c.byref(size), 0):
        return None
    if kind.value == 3 and size.value == data[0] == c.sizeof(data):
        return data[1]


def sleeping(row, header, groups, device):
    if len(groups['gpu']) != 1 or not device:
        return False
    names = [watch.key(x) for x in header]
    start = groups['gpu'][0] + 1
    end = next((i for i in range(start, len(names))
                if names[i].startswith('gpu core temperature ')), len(names))
    block = names[start:end]
    for label in ("gpu consommation d'energie [w]", "horloge gpu [mhz]",
                  "charge du coeur du gpu [%]"):
        if block.count(label) != 1:
            return False
        index = start + block.index(label)
        if row[index].replace(',', '.') not in ('0', '0.0', '0.00', '0.000'):
            return False
    return power_state(device) == 4


def latest(folder):
    logs = (p for p in folder.glob("HWiNFO-live*.csv")
            if re.fullmatch(r'HWiNFO-live(?:-\d+)?\.csv', p.name, re.I) and p.is_file())
    return max(logs, key=lambda p: p.stat().st_mtime_ns, default=None)


def replace_retry(tmp, target):
    for delay in (0.01, 0.03, 0.08, 0.16, 0.32, None):
        try:
            tmp.replace(target)
            return
        except PermissionError:
            if delay is None:
                raise
            time.sleep(delay)


def publish(state, sample=None, until=0, zero_until=0):
    data = dict(state=state, pid=os.getpid(), written=time.time(), until=until,
                version=VERSION, zero_until=zero_until)
    if sample:
        stamp, cpu, gpu, disk, throttle, _, _ = sample
        data.update(sample=stamp, cpu=cpu, gpu=gpu, disk=disk, throttle=throttle,
                    adapter='D3' if gpu is None else 'measured' if gpu else 'unknown')
    tmp = ROOT / 'status.tmp'
    tmp.write_text(json.dumps(data, allow_nan=False), encoding='ascii')
    replace_retry(tmp, ROOT / 'status.json')


def monitor_file(path, device, store):
    with path.open('rb') as f:
        header_line = f.readline().decode('utf-8-sig')
        if not header_line.endswith('\n'):
            raise ValueError('incomplete header')
        sep = ';' if header_line.count(';') > header_line.count(',') else ','
        header = next(csv.reader([header_line], delimiter=sep, strict=True))
        groups = watch.schema(header)
        boundary = os.fstat(f.fileno()).st_size

        def decode(raw):
            row = next(csv.reader([raw.decode('utf-8-sig')], delimiter=sep, strict=True))
            if len(row) != len(header):
                raise ValueError('column count changed')
            point = watch.sample(row, groups)
            if point[2] == 0 and f.tell() > boundary and sleeping(row, header, groups, device):
                return (*point[:2], None, *point[3:])
            return point

        gate = watch.Gate(coordinated=True)

        def check_source():
            if latest(path.parent) != path:
                raise ValueError('source changed')
            # The client also checks the ledger immediately between two jobs.
            # Keep sampling during a job, even while the ledger is being replaced.
            with contextlib.suppress(OSError, KeyError, TypeError, ValueError, OverflowError):
                _, until = budget()
                if until > gate.until:
                    gate.hold('scheduled', until)

        zero_until = 0

        def report(state, point, until):
            nonlocal zero_until
            if state == 'HOLD GPU unavailable' and point and until == point[0]+30:
                zero_until = until
            publish(state, point, until, zero_until)

        watch.follow(path, f, decode, gate, store, report=report,
                     check_source=check_source)


def monitor(folder, device):
    with watch.checkpoint() as store, open(os.devnull, 'w') as sink, contextlib.redirect_stdout(sink):
        while True:
            try:
                publish('HOLD starting')
                path = latest(folder)
                if path is None or time.time()-path.stat().st_mtime > 9:
                    publish('HOLD waiting for HWiNFO')
                else:
                    monitor_file(path, device, store)
            except (OSError, ValueError, IndexError, OverflowError, csv.Error, KeyError) as exc:
                with contextlib.suppress(OSError):
                    publish('HOLD ' + str(exc)[:160])
            time.sleep(4)


def snapshot():
    try:
        if (ROOT / 'pause').exists():
            return {}, 'HOLD manual pause'
        if (ROOT / 'status.tmp').exists():
            return {}, 'HOLD publishing'
        rest = ROOT / 'nvml.until'
        if rest.exists() and not float(rest.read_text('ascii')) <= time.time():
            return {}, 'HOLD NVIDIA cooling'
        data = json.loads((ROOT / 'status.json').read_text(encoding='ascii'))
        now = time.time()
        if not -2 <= now-data['written'] <= 9 or (ROOT / 'status.tmp').exists():
            return {}, 'HOLD stale'
        if 'sample' not in data and data['state'].startswith('HOLD'):
            return {}, data['state']
        if not -2 <= now-data['sample'] <= 9:
            return {}, 'HOLD stale'
        if data['state'] == 'GO' and (data['until'] > now or data['adapter'] not in ('D3','measured')
                or not 0 < data['cpu'] < 94 or not 0 < data['disk'] < 72
                or (data['adapter']=='measured' and not 0 < data['gpu'] < 82)):
            return {}, 'HOLD invalid'
        return data, data['state']
    except (OSError, ValueError, KeyError, TypeError):
        return {}, 'HOLD unavailable'


def budget():
    path = ROOT/'work.json'
    if (ROOT/'work.tmp').exists():
        raise ValueError('incomplete work record')
    try:
        record = json.loads(path.read_text('ascii'))
    except FileNotFoundError:
        return 0, 0
    if record['running'] is not False:
        raise ValueError('unfinished unit')
    elapsed, end = record['seconds'], record['end']
    if not (math.isfinite(elapsed) and elapsed >= 0 and 0 < end <= time.time()+2):
        raise ValueError('invalid work record')
    if time.time()-end >= 180:
        return 0, 0
    return elapsed, end+180 if elapsed >= 900 else 0


@contextlib.contextmanager
def meter():
    # Caller holds lot.lock. A crash leaves a visible interlock for human review.
    elapsed, until = budget()
    if until:
        raise ValueError('scheduled rest')
    def save(running, seconds):
        tmp = ROOT/'work.tmp'
        tmp.write_text(json.dumps(dict(running=running, seconds=seconds,
                                       end=time.time()), allow_nan=False), encoding='ascii')
        replace_retry(tmp, ROOT/'work.json')
    save(True, elapsed)
    start = time.monotonic()
    try:
        yield
    except OSError:
        save(False, elapsed + time.monotonic()-start)
        raise
    else:
        save(False, elapsed + time.monotonic()-start)


def decision(gpu=False, *, light=False):
    data, state = snapshot()
    if state == 'GO' and gpu and data['adapter'] != 'measured':
        return 'HOLD GPU temperature required'
    if state == 'GO' and not light:
        try:
            if budget()[1]:
                return 'HOLD scheduled'
        except (OSError, KeyError, TypeError, ValueError, OverflowError):
            return 'HOLD active or incomplete unit'
    return state


def transition(data, state, started):
    if state in ('GO','HOLD confirmation','HOLD GPU wake confirmation'):
        return True
    return (state in ('HOLD GPU unavailable','HOLD cooling')
            and data.get('until',0) == data.get('zero_until')
            and started-2 <= data['until']-30 <= started+8)


def qualify(read, deadline, initial):
    started = time.time()
    last = max(initial['sample'], started)
    count = 0
    previous = None
    while time.monotonic() < deadline:
        data, state = snapshot()
        if state == 'HOLD publishing':
            time.sleep(.04)
            continue
        if data.get('pid') != initial['pid'] or not transition(data,state,started):
            return state if state != 'GO' else 'HOLD monitor changed'
        temp = read(deadline)
        if temp >= 82:
            (ROOT/'nvml.until').write_text(str(time.time()+300), encoding='ascii')
            return 'HOLD NVIDIA cooling'
        if temp >= 76:
            return 'HOLD NVIDIA warm'
        if time.time()-started > 8 and data['adapter'] != 'measured':
            return 'HOLD GPU sensor unavailable'
        if data['sample'] > last:
            clean = (data['adapter']=='measured' and 0 < data['gpu'] < 76
                     and not data['throttle'] and 0 < data['cpu'] < 86 and 0 < data['disk'] < 64
                     and state in ('GO','HOLD confirmation','HOLD GPU wake confirmation'))
            count = (count+1 if data['sample']-last <= 3.5 else 1) if clean else 0
            last = data['sample']
            if count or state != previous:
                print('MX550 NVML',temp,'HWiNFO',data['gpu'],'CPU',data['cpu'],
                      'SSD',data['disk'],state,'confirm',count,flush=True)
            previous = state
            if count >= 3 and state == 'GO' and time.monotonic() < deadline:
                current, check = snapshot()
                if check == 'GO' and current == data:
                    return 'GO'
        time.sleep(.25)
    return 'HOLD GPU wake timeout'


def gpu_unit(command, deadline):
    with contextlib.ExitStack() as stack:
        return launch_gpu(command, deadline, stack)


def launch_gpu(command, deadline, stack):
    initial, state = snapshot()
    if state != 'GO' or time.monotonic() >= deadline:
        print(state if state != 'GO' else 'HOLD GPU wake timeout', flush=True)
        return 75
    print('MX550 qualification from',initial['adapter'],flush=True)
    job = None
    try:
        with gpu_wake.telemetry() as read:
            state = qualify(read, min(deadline,time.monotonic()+gpu_wake.LIMIT),initial)
            if state == 'GO':
                stack.enter_context(meter())
                job = subprocess.Popen(command, shell=False)
            else:
                print(state,flush=True)
    except (OSError, EOFError, ValueError, KeyError, TypeError) as exc:
        print('GPU admission error',repr(exc),flush=True)
    return job.wait() if job is not None else 75


@contextlib.contextmanager
def slot():
    import msvcrt
    with (ROOT / 'lot.lock').open('a+b') as handle:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            yield False
        else:
            yield True


def light_edit(command):
    # Only bounded local metadata reads and simple stream copies. Unknown = heavy.
    exe, *args = command
    exe = Path(exe).name.lower().removesuffix('.exe')
    if exe == 'ffprobe':
        return (len(args) >= 2 and args[-1][:1] != '-' and
                all(a in ('-hide_banner','-show_format','-show_streams','-of','json',
                          '-v','error','-print_format') for a in args[:-1])
                and Path(args[-1]).is_file())
    return (exe == 'ffmpeg' and len(args) == 5 and args[0] == '-i'
            and Path(args[1]).is_file() and args[2] in ('-c','-codec')
            and args[3] == 'copy' and not args[4].startswith('-')
            and Path(args[4]).suffix.lower() in ('.mp4','.mov','.mkv','.m4a'))


def run_unit(command, gpu, timeout):
    light = not gpu and light_edit(command)
    deadline = time.monotonic() + timeout
    last = None
    while True:
        with slot() as acquired:
            state = decision(light=light) if acquired else 'HOLD another lot running'
            if state == 'GO':
                if gpu:
                    return gpu_unit(command, deadline)
                with contextlib.nullcontext() if light else meter():
                    return subprocess.call(command, shell=False)
        if state != last:
            print(state, flush=True)
            last = state
        if time.monotonic() >= deadline:
            return 75
        time.sleep(2)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--version', action='version', version=VERSION)
    parser.add_argument('action', choices=['monitor', 'status', 'run', 'pause', 'resume'])
    parser.add_argument('--folder', type=Path)
    parser.add_argument('--device')
    parser.add_argument('--gpu', action='store_true')
    parser.add_argument('--timeout', type=int, default=900)
    args, command = parser.parse_known_args()
    if REDIRECTED and args.action != 'status':
        print('HOLD redirected LOCALAPPDATA: use normal Windows profile')
        return 75
    if args.action != 'status':
        ROOT.mkdir(exist_ok=True, parents=True)
    if args.action == 'monitor' and args.folder and not command:
        return monitor(args.folder, args.device)
    if args.action == 'run' and command[:1] == ['--'] and len(command) > 1:
        return run_unit(command[1:], args.gpu, args.timeout)
    if command or args.action in ('run', 'monitor'):
        parser.error('check arguments, use run [--gpu] -- executable arguments')
    if args.action == 'pause':
        (ROOT / 'pause').touch()
    if args.action == 'resume':
        (ROOT / 'pause').unlink(missing_ok=True)
    state = decision(args.gpu)
    if REDIRECTED:
        print('Read-only Windows profile status (sandbox)')
    print(state)
    return 0 if state == 'GO' else 75


if __name__ == '__main__':
    sys.exit(main())
