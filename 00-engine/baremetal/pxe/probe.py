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


TIMED = {'reset-ok': 20, 'reset-error': 40, 'reset-timeout': 60}


M2 = {'m2-ok': 30, 'm2-gsp': 50, 'm2-timeout': 50, 'm2-setup': 70,
      'm2-bind': 90, 'm2-compute': 110, 'm2-copy': 110, 'm2-mismatch': 110}
TIMED.update(M2)


QWEN = {'qwen-limit': 16, 'qwen-eos': 1, 'qwen-empty': 0, 'qwen-invalid': 0, 'qwen-stale': 0,
        'qwen-short-bench': 16}


def qwen_fixture(case):
    # VM only. No GPU or weights. Drive the real decoder loop and GOP with
    # deliberately synthetic callbacks. No test hooks in the live loader.
    first = {'qwen-invalid': 100, 'qwen-empty': 99}.get(case, 42)
    next_id = 99 if case == 'qwen-eos' else 42
    # In the second measured trial only, force EOS after the first ID.
    short = '''cmp r12d,2
    jne .normal_step
    mov eax,99
    ret
.normal_step:''' if case == 'qwen-short-bench' else ''
    advance = 'nop' if case == 'qwen-stale' else 'inc qword [llm_info_cur+16]'
    callbacks = ['noop', 'encode', 'piece', 'prefill', 'first', 'step', 'noop', 'info']
    setup = ''.join(f'    lea rax,[qtest_{fn}]\n    mov [llm_ops_table+{i*8}],rax\n'
                    for i, fn in enumerate(callbacks))
    return setup + f"""
    call clear_screen
    mov byte [font_scale],2
    pxe_step 20, "VM FIXTURE | synthetic tokens, no GPU"
    jmp pxe_complete
qtest_info:
    mov qword [rdi+104],100
    mov qword [rdi+24],2048
    mov dword [rdi+52],99
    ret
qtest_noop:
    mov qword [llm_info_cur+16],0
    ret
qtest_encode:
    cmp ecx,256
    jne .smoke
    mov eax,128
    ret
.smoke:
    mov eax,5
    ret
qtest_piece:
    cmp edi,42
    jne qtest_trap
    lea rax,[qtest_text]
    mov edx,1
    ret
qtest_prefill:
    mov [llm_info_cur+16],rsi
    ret
qtest_first:
    mov eax,{first}
    ret
qtest_step:
    cmp edi,42
    jne qtest_trap
    {advance}
    {short}
    mov eax,{next_id}
    ret
qtest_trap:
    ud2
qtest_text: db 'x'
qtest_unreachable:
"""


def m2_fixture(case, root, tmp, source):
    # VM ONLY: keep the real M1 and M2 call/return frames. Skip GPU MMIO,
    # enter the actual post-HS poll, exercise real error exits or the entire
    # readback comparator. No fixture inputs exist in a deployable build.
    name = 'drivers/nvidia_ga10x/'
    entry = (root/(name+'ga10x_probe.inc')).read_text()
    anchor = '    call ga102_run_fwsec_frts\n'
    assert entry.count(anchor) == 1
    (tmp/'probe_entry.inc').write_text(entry.replace(anchor, '.test_m1:\n'+anchor))
    m1 = (tmp/'probe_m1.inc').read_text()
    anchor = '    ; === M1a: Compute WPR2/FRTS'
    assert m1.count(anchor) == 1
    (tmp/'probe_m1.inc').write_text(m1.replace(anchor, '    jmp .test_after_hs\n'+anchor))
    m2 = (root/(name+'ga10x_m2.inc')).read_text()
    anchor = '    say k_m2_start\n'
    assert m2.count(anchor) == 1
    target = {'m2-setup': 19, 'm2-bind': 20, 'm2-copy': 23}
    if case in target:
        injection = f'    jmp .err{target[case]}\n'
    elif case == 'm2-compute':
        # A larger stale semaphore would satisfy the general >= wait. The
        # sequential probe must instead time out and take the real err22.
        injection = """
    lea rdi,[m2_qmd_buf+0x2000]
    mov rsi,0xcafebabe12345678
    mov qword [rdi],-1
    call m2_wait_u64
    test eax,eax
    jz .err22
    ud2
"""
    elif case in ('m2-ok', 'm2-mismatch'):
        values = [4096+3*i for i in range(256)]
        if case == 'm2-mismatch':
            values[-1] ^= 1  # a bad last word must never produce a pass
        injection = '    jmp .copy_test\n.test_vector: dd '+','.join(map(str, values))+"""
.copy_test:
    lea rdi,[m2_qmd_buf+0x2000]
    mov rsi,0xcafebabe12345678
    mov [rdi],rsi
    call m2_wait_u64
    test eax,eax
    jz halt
    lea rsi,[.test_vector]
    lea rdi,[m2_qmd_buf+0x3000]
    mov ecx,256
    rep movsd
    lea r8,[m2_qmd_buf+0x3000]
    xor ecx,ecx
    jmp .v_lp
"""
    else:
        injection = '    ud2\n'  # GSP error or timeout must not reach M2
    (tmp/'probe_m2.inc').write_text(m2.replace(anchor, injection))
    for old, new in [('ga10x_probe.inc', 'probe_entry.inc'), ('ga10x_m2.inc', 'probe_m2.inc')]:
        assert source.count(name+old) == 1
        source = source.replace(name+old, new)
    return source


def timed_fixture(case, root, tmp, source):
    # Enter at the real return site, not through the GPU handler. The test
    # mutates only a private copy; there is no runtime override in loader.asm.
    rel = 'drivers/nvidia_ga10x/ga10x_m1.inc'
    m1 = (root/rel).read_text()
    anchor = '    call m1_handle_load_exec_hs\n'
    assert m1.count(anchor) == source.count(rel) == 1
    (tmp/'probe_m1.inc').write_text(m1.replace(anchor, anchor+'.test_after_hs:\n'))
    seed = ''
    if case not in ('reset-timeout', 'm2-timeout'):
        # Synthetic R610 completion. Update the checksum for the result field
        # changed from the request placeholder (-1). Exercise queue_push/pop.
        value = int(case in ('reset-error', 'm2-gsp'))
        seed = f"""
    lea rdi,[gsp_tx_wire]
    lea rsi,[gsp_tx_wire+48]
    xor edx,edx
    mov ecx,0x1001
    xor r8d,r8d
    xor r9d,r9d
    call rpc_wire
    mov dword [gsp_tx_wire+32],{value}
    xor dword [gsp_tx_wire+8],{value ^ 0xffffffff}
    mov rcx,rax
    lea rdi,[gsp_mq_buf+0x41000]
    lea rsi,[gsp_mq_buf+0x1000]
    lea rdx,[gsp_tx_wire]
    call queue_push
    test eax,eax
    jz halt
"""
    code = """
    lea rdi,[gsp_mq_buf+0x1000]
    call queue_init
    lea rdi,[gsp_mq_buf+0x41000]
    call queue_init
""" + seed + """
    rdtsc
    shl rdx,32
    or rax,rdx
    mov r15,rax
    jmp ga102_run_fwsec_frts.test_after_hs
"""
    if case in M2:
        source = m2_fixture(case, root, tmp, source)
        code = code.replace('jmp ga102_run_fwsec_frts.test_after_hs', 'jmp gpu_probe.test_m1')
    return source.replace(rel, 'probe_m1.inc'), code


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
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp)
        if case in TIMED:
            loader, injection = timed_fixture(case, root, p, loader)
        if case in QWEN:
            injection = qwen_fixture(case)
        for anchor, replacement in [('    call load_qwen35_payloads', ''),
                                    ('    call gpu_probe', injection)]:
            assert loader.count(anchor) == 1, anchor
            loader = loader.replace(anchor, replacement)
        (p/'probe.asm').write_text(loader)
        (p/'pxe_manifest.inc').write_text('pxe_length: dq 0\npxe_offset: dq 0\npxe_sha: times 32 db 0\n')
        help_text = subprocess.check_output(['nasm', '-h'], text=True)
        flags = ['-w-' + w for w in ('reloc-abs-dword', 'reloc-abs-qword') if w in help_text]
        if case in TIMED:
            flags.append('-DPXE_TIMED')
        if case in M2:
            flags.append('-DPXE_M2_TIMED')
        if case in QWEN:
            flags.append('-DPXE_QWEN_RUN')
        subprocess.run(['nasm', '-Wall', '-Werror', *flags, '-DQWEN35_ENGINE',
                        '-DGPU_TARGET_GA10X', '-DPXE_3060', '-DPXE_DIAG', '-I', str(p)+'/',
                        '-f', 'bin', p/'probe.asm', '-o', p/'probe.efi'], cwd=root, check=True)
        with out.open('xb') as f:
            f.write((p/'probe.efi').read_bytes())


def check_reset(vm, monitor, serial, out, expected):
    # -no-reboot makes a reset terminate *only* the disposable VM. Require
    # the QMP reset reason, not just an exit or a message from the guest.
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and vm.poll() is None:
        if serial.exists() and b'[D16]' in serial.read_bytes():
            break
        time.sleep(.02)
    start = time.monotonic()
    marker = b'[D16] START TIMER NOW'
    time.sleep(.25)
    text = serial.read_bytes()
    assert marker in text, text[-350:]
    if expected in M2.values():
        assert b'M2 TIMED RESET' in text and b'30s PASS' in text, text[-350:]
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(6)
        s.connect(str(monitor))
        f = s.makefile('rwb', buffering=0)
        assert 'QMP' in json.loads(f.readline())

        def request(name, **kwargs):
            f.write(json.dumps(dict(execute=name, arguments=kwargs)).encode() + b'\n')
            while True:
                msg = json.loads(f.readline())
                if 'error' in msg:
                    raise RuntimeError(msg['error'])
                if 'return' in msg:
                    return

        request('qmp_capabilities')
        request('screendump', filename=str(out/'start.ppm'))
        time.sleep(12)
        request('screendump', filename=str(out/'quiet.ppm'))
        assert (out/'start.ppm').read_bytes() == (out/'quiet.ppm').read_bytes()
        while True:
            remaining = start + expected + 4 - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('no reset')
            s.settimeout(remaining)
            event = json.loads(f.readline())
            if event.get('event') == 'SHUTDOWN':
                break
        elapsed = time.monotonic() - start
        print(f'{expected}s probe: {elapsed:.3f}s from D16; {event}', flush=True)
        assert event['data']['reason'] == 'guest-reset'
        assert abs(elapsed - expected) < 2
        assert serial.read_bytes() == text
        assert vm.wait(timeout=4) == 0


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
    if case in QWEN:
        count = QWEN[case]
        want = ['VM FIXTURE', '[D21]', '[D22]', '[D23]']
        if count:
            want += ['Model: ' + 'x'*count, 'Generated IDs:' + ' 42'*count,
                     'New tokens: ' + str(count), '[D24] DECODE COMPLETE']
        else:
            want += ['DIAG STOP | last step: [D23]']
    with subprocess.Popen(cmd, stdin=subprocess.DEVNULL) as vm:
        try:
            if case in TIMED:
                return check_reset(vm, monitor, serial, out, TIMED[case])
            limit = time.monotonic() + 35
            while vm.poll() is None and time.monotonic() < limit:
                text = serial.read_text(errors='replace') if serial.exists() else ''
                if ('DIAG STOP' in text or 'CPU FAULT' in text or '[D24] DECODE COMPLETE' in text or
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
            if case in QWEN:
                assert 'CPU FAULT' not in text and 'exception vector=' not in text
                assert ('[D24]' in text) == bool(count)
                assert ('DIAG STOP' in text) == (not count)
                assert 'START TIMER NOW' not in text
            elif case == 'timeout':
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
    p.add_argument('case', choices=['fault', 'timeout', *TIMED, *QWEN])
    p.add_argument('efi', type=Path)
    p.add_argument('--run', nargs=3, type=Path, metavar=('CODE', 'VARS', 'NEW_DIR'))
    args = p.parse_args()
    if args.run:
        run(args.case, args.efi.resolve(), *[a.resolve() for a in args.run])
    else:
        build(args.case, args.efi)
