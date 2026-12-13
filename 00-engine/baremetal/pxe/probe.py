"""Build or run an isolated OVMF diagnostic probe. Never publish this as PXE media."""
import argparse
import json
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile
import time


def build(case, out):
    root = Path(__file__).resolve().parents[1]
    loader = (root/'loader.asm').read_text()
    # Exercise the installed IDT, real exception stack, console and M1 poller.
    # No GGUF, network, GPU or physical MMIO in this VM-only fixture.
    injection = '    ud2' if case == 'fault' else '''
    lea rdi,[gsp_mq_buf+0x1000]
    call queue_init
    lea rdi,[gsp_mq_buf+0x41000]
    call queue_init
    xor r14d,r14d
    jmp ga102_run_fwsec_frts.statq_ready'''
    for anchor, replacement in [('    call load_qwen35_payloads', ''),
                                ('    call gpu_probe', injection)]:
        assert loader.count(anchor) == 1, anchor
        loader = loader.replace(anchor, replacement)
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp)
        (p/'probe.asm').write_text(loader)
        (p/'pxe_manifest.inc').write_text('pxe_length: dq 0\npxe_offset: dq 0\npxe_sha: times 32 db 0\n')
        help_text = subprocess.check_output(['nasm', '-h'], text=True)
        flags = ['-w-' + w for w in ('reloc-abs-dword', 'reloc-abs-qword') if w in help_text]
        subprocess.run(['nasm', '-Wall', '-Werror', *flags, '-DQWEN35_ENGINE',
                        '-DGPU_TARGET_GA10X', '-DPXE_3060', '-DPXE_DIAG', '-I', str(p)+'/',
                        '-f', 'bin', p/'probe.asm', '-o', p/'probe.efi'], cwd=root, check=True)
        with out.open('xb') as f:
            f.write((p/'probe.efi').read_bytes())


def run(case, efi, code, variables, out):
    out.mkdir(mode=0o700)
    fat = out/'fat'
    boot = fat/'EFI'/'BOOT'
    boot.mkdir(parents=True)
    shutil.copyfile(efi, boot/'BOOTX64.EFI')
    shutil.copyfile(variables, out/'vars.fd')
    serial = out/'serial.txt'
    monitor = out/'monitor.sock'
    cmd = ['qemu-system-x86_64', '-machine', 'q35,accel=kvm', '-cpu', 'host', '-m', '1024',
           '-display', 'none', '-nic', 'none', '-no-reboot', '-serial', 'file:'+str(serial),
           '-qmp', 'unix:'+str(monitor)+',server=on,wait=off',
           '-drive', 'if=pflash,format=raw,readonly=on,file='+str(code),
           '-drive', 'if=pflash,format=raw,file='+str(out/'vars.fd'),
           '-drive', 'if=virtio,format=raw,readonly=on,file=fat:ro:'+str(fat)]
    want = (['[D01]', 'CPU FAULT', 'vector=0000000000000006', 'RIP=', 'RVA=', 'CR2=']
            if case == 'fault' else ['[D01]', '[D06]', 'SQ wr=', 'CQ wr=', 'WAIT', 'TIMEOUT', 'GSP_INIT_DONE'])
    with subprocess.Popen(cmd, stdin=subprocess.DEVNULL) as vm:
        try:
            limit = time.monotonic() + 35
            while vm.poll() is None and time.monotonic() < limit:
                text = serial.read_text(errors='replace') if serial.exists() else ''
                if ('DIAG STOP' in text or 'CPU FAULT' in text or
                        ('exception vector=' in text and ' error=' in text)):
                    break
                time.sleep(.15)
            if vm.poll() is not None:
                raise RuntimeError('VM exited early')
            time.sleep(.4)  # finish painting the serial line before screendump
            with socket.socket(socket.AF_UNIX) as s:
                s.settimeout(5)
                s.connect(str(monitor))
                f = s.makefile('rwb', buffering=0)
                assert 'QMP' in json.loads(f.readline())
                for op in [{'execute': 'qmp_capabilities'}, {'execute': 'screendump',
                           'arguments': {'filename': str(out/'frame.ppm')}}]:
                    f.write(json.dumps(op).encode() + b'\n')
                    while True:
                        reply = json.loads(f.readline())
                        if 'error' in reply:
                            raise RuntimeError(reply['error'])
                        if 'return' in reply:
                            break
            assert (out/'frame.ppm').stat().st_size > 10000
            text = re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', serial.read_text(errors='replace'))
            print(text[-950:])
            missing = [k for k in want if k not in text]
            assert not missing, missing
            # Require visible output too, not only the independent UART copy.
            ppm = (out/'frame.ppm').read_bytes().split(b'\n', 3)
            assert ppm[0] == b'P6' and ppm[2] == b'255'
            width, height = map(int, ppm[1].split())
            assert len(ppm[3]) == width*height*3
            rows = [ppm[3][y*width*3:(y+1)*width*3] for y in range(height)]
            assert sum(b'\xff\xff\xff' in row for row in rows) >= 24, 'missing GOP output'
            if case == 'timeout':
                assert 'exception vector=' not in text and 'CPU FAULT' not in text
                counts = [int(i, 16) for i in re.findall(r'polls=([0-9A-Fa-f]+)', text)]
                assert len(counts) > 1 and counts[-1] > counts[0]
                assert 'DIAG STOP | last step: [D06]' in text
            else:
                assert 'Last step: [D01]' in text
                rva = int(re.search(r' RVA=([0-9A-Fa-f]+)', text)[1], 16)
                assert efi.read_bytes()[rva:rva+2] == b'\x0f\x0b', 'RVA does not point to UD2'
        finally:
            if vm.poll() is None:
                vm.terminate()
                try:
                    vm.wait(4)
                except subprocess.TimeoutExpired:
                    vm.kill()


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('case', choices=['fault', 'timeout'])
    p.add_argument('efi', type=Path)
    p.add_argument('--run', nargs=3, type=Path, metavar=('CODE', 'VARS', 'NEW_DIR'))
    args = p.parse_args()
    if args.run:
        run(args.case, args.efi.resolve(), *[a.resolve() for a in args.run])
    else:
        build(args.case, args.efi)
