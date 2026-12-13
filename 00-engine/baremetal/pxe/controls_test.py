"""Exercise actual polled USB input and power events in a disposable OVMF guest.
Use only with synthetic qwen-* fixtures from probe.py, never live media.
"""
import argparse
import json
from pathlib import Path
import shutil
import socket
import subprocess
import time


def run(efi, case, code, variables, out):
    assert b'VM FIXTURE' in efi.read_bytes()
    out.mkdir(mode=0o700)
    boot = out/'fat/EFI/BOOT'
    boot.mkdir(parents=True)
    shutil.copyfile(efi, boot/'BOOTX64.EFI')
    shutil.copyfile(variables, out/'vars.fd')
    serial = out/'serial.txt'
    sock = out/'m.sock'
    cmd = ['qemu-system-x86_64', '-machine', 'q35,accel=kvm', '-cpu', 'host', '-m', '1024',
           '-display', 'none', '-nic', 'none', '-serial', 'file:'+str(serial),
           '-qmp', 'unix:'+str(sock)+',server=on,wait=off',
           '-drive', 'if=pflash,format=raw,readonly=on,file='+str(code),
           '-drive', 'if=pflash,format=raw,file='+str(out/'vars.fd'),
           '-drive', 'if=virtio,format=raw,readonly=on,file=fat:ro:'+str(out/'fat'),
           '-device', 'qemu-xhci,id=x', '-device', 'usb-mouse,bus=x.0,port=1']
    if case not in ('absent', 'short'):
        cmd += ['-device', 'usb-kbd,bus=x.0,port=2,usb_version=2']
    events = []
    with subprocess.Popen(cmd, stdin=subprocess.DEVNULL) as vm:
        try:
            def wait_for(word, seconds=17):
                end = time.monotonic()+seconds
                while time.monotonic() < end and vm.poll() is None:
                    data = serial.read_text(errors='replace') if serial.exists() else ''
                    if word in data:
                        return data
                    time.sleep(.08)
                raise RuntimeError((word, serial.read_text(errors='replace')[-520:]))
            before = wait_for('DIAG STOP' if case == 'error' else '[D24]')
            assert 'VM FIXTURE' in before
            if case == 'short':
                wait_for('No USB keyboard')
                wait_for('Benchmark stopped:')
                result = wait_for('COM1 only')
                assert result.count('PP128') == 1 and 'Benchmark complete' not in result
                assert 'Benchmark stopped: early EOS' in result, result[-440:]
                assert 'Trial: 2  new tokens: 1' in result, result[-440:]
                assert 'COM1 only' in result and 'PORTSC:' in result
                return
            if case == 'absent':
                wait_for('No USB keyboard')
                result = wait_for('Benchmark complete')
                assert result.count('PP128') == 3 and 'USB stage:' in result
                assert 'Rebooting' not in result and 'ACPI S5 shutdown' not in result
                return
            wait_for('USB keyboard ready')
            with socket.socket(socket.AF_UNIX) as s:
                s.settimeout(5)
                s.connect(str(sock))
                f = s.makefile('rwb', buffering=0)
                assert 'QMP' in json.loads(f.readline())

                def recv():
                    msg = json.loads(f.readline())
                    if 'event' in msg:
                        events.append(msg)
                    assert 'error' not in msg, msg
                    return msg

                def send(command, **kw):
                    f.write(json.dumps(dict(execute=command, arguments=kw)).encode()+b'\n')
                    while 'return' not in recv():
                        pass

                def key(k):
                    send('send-key', keys=[dict(type='qcode', data=k)], **{'hold-time':85})
                    time.sleep(.19)

                send('qmp_capabilities')
                key('y')  # confirmation by itself does nothing
                key('s')
                wait_for('Confirm shutdown')
                key('esc')
                wait_for('Cancelled')
                if case == 'bench':
                    key('b')
                    log = wait_for('Benchmark complete')
                    assert log.count('PP128') == 3 and log.count('TG63') == 3
                    assert log.count('IDs: 9314BBC5') == 3
                    assert 'First IDs:' + ' 42'*8 in log
                if case == 'error':
                    key('b')
                    assert 'Benchmark' not in serial.read_text(errors='replace')
                send('screendump', filename=str(out/'screen.ppm'))
                key('s' if case == 'off' else 'r')
                wait_for('Confirm shutdown' if case == 'off' else 'Confirm reboot')
                send('query-status')
                assert not any(e['event'] in ('RESET','SHUTDOWN') for e in events)
                key('y')
                while not any(e['event'] in ('RESET','SHUTDOWN') for e in events):
                    recv()
                evt = next(e for e in events if e['event'] in ('RESET','SHUTDOWN'))
                assert evt['event'] == ('SHUTDOWN' if case == 'off' else 'RESET'), evt
                assert evt['data']['guest'] is True, evt
                print(case, evt)
        finally:
            (out/'events.json').write_text(json.dumps(events, indent=2))
            if vm.poll() is None:
                vm.terminate()
                try:
                    vm.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    vm.kill()


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('case', choices=['reset', 'off', 'absent', 'error', 'bench', 'short'])
    p.add_argument('efi', type=Path)
    p.add_argument('dir', type=Path)
    p.add_argument('--code', type=Path, required=True)
    p.add_argument('--vars', type=Path, required=True)
    a = p.parse_args()
    run(a.efi, a.case, a.code.resolve(), a.vars.resolve(), a.dir.resolve())
