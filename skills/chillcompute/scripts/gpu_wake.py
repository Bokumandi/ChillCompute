"""Short-lived MX550 telemetry. No clock, power or persistence settings."""
import ctypes as c
import multiprocessing as mp
import time
from contextlib import contextmanager
from pathlib import Path
import os

LIMIT = 55


def checked(code):
    if code:
        raise OSError(f'NVML error {code}')


@contextmanager
def idle_context():
    cuda = c.WinDLL(str(Path(os.environ['SystemRoot'])/'System32/nvcuda.dll'))
    def check(code):
        if code:
            raise OSError(f'CUDA driver error {code}')
    check(cuda.cuInit(0))
    count = c.c_int()
    check(cuda.cuDeviceGetCount(c.byref(count)))
    if count.value != 1:
        raise OSError('ambiguous CUDA adapter')
    device = c.c_int()
    check(cuda.cuDeviceGet(c.byref(device),0))
    name = c.create_string_buffer(128)
    check(cuda.cuDeviceGetName(name,len(name),device))
    if name.value.split()[-1:] != [b'MX550']:
        raise OSError('unexpected CUDA adapter')
    ctx = c.c_void_p()
    check(cuda.cuDevicePrimaryCtxRetain(c.byref(ctx),device))
    try:
        check(cuda.cuCtxSetCurrent(ctx))
        stamp = c.c_void_p()
        check(cuda.cuEventCreate(c.byref(stamp), 1))  # CU_EVENT_BLOCKING_SYNC
        try:
            def timestamp():
                check(cuda.cuEventRecord(stamp,None))
                check(cuda.cuEventSynchronize(stamp))
            yield timestamp
        finally:
            cuda.cuEventDestroy_v2(stamp)
    finally:
        cuda.cuCtxSetCurrent(None)
        cuda.cuDevicePrimaryCtxRelease_v2(device)


def worker(pipe):
    # The parent owns the lot lock. A lost pipe or timeout ends telemetry.
    end = time.monotonic() + LIMIT
    api = c.CDLL(str(Path(os.environ['SystemRoot'])/'System32/nvml.dll'))
    checked(api.nvmlInit_v2())
    try:
        count = c.c_uint()
        checked(api.nvmlDeviceGetCount_v2(c.byref(count)))
        if count.value != 1:
            raise OSError('ambiguous NVIDIA adapter')
        gpu = c.c_void_p()
        checked(api.nvmlDeviceGetHandleByIndex_v2(0, c.byref(gpu)))
        name = c.create_string_buffer(128)
        checked(api.nvmlDeviceGetName(gpu, name, len(name)))
        if name.value.split()[-1:] != [b'MX550']:
            raise OSError('unexpected NVIDIA adapter')
        with idle_context() as timestamp:
            while time.monotonic() < end and pipe.poll(2):
                if not pipe.recv():
                    break
                timestamp()
                temp = c.c_uint()
                checked(api.nvmlDeviceGetTemperature(gpu, 0, c.byref(temp)))
                if not 0 < temp.value < 130:
                    raise OSError('invalid NVML temperature')
                pipe.send(temp.value)
    finally:
        api.nvmlShutdown()
        pipe.close()


@contextmanager
def telemetry():
    ctx = mp.get_context('spawn')
    parent, child = ctx.Pipe()
    proc = ctx.Process(target=worker, args=(child,), daemon=True)
    proc.start()
    child.close()
    try:
        def read(deadline):
            parent.send(True)
            if not parent.poll(max(0, min(4, deadline-time.monotonic()))):
                raise TimeoutError('NVML timeout')
            return parent.recv()
        yield read
    finally:
        try:
            parent.send(False)
        except OSError:
            pass
        parent.close()
        proc.join(0.6)
        if proc.is_alive():
            proc.terminate()  # only this disposable telemetry helper
            proc.join(0.5)
