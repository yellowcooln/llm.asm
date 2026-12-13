"""Execute the production NASM port gate with a deterministic register trace.
Only PORTSC and the delay clock are simulated. No real device or I/O privileges.
"""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def section(text, start, stop):
    assert text.count(start) == text.count(stop) == 1, (start, stop)
    return text[text.index(start):text.index(stop, text.index(start))]


class TestPort(unittest.TestCase):
    def exercise(self, mode, initial, speed):
        src = (ROOT/'drivers/usb_xhci/xhci_kbd.inc').read_text()
        masks = section(src, '%define XK_PORTSC_KEEP', '; Calibrated against UEFI')
        delays = section(src, 'xk_mdelay:', '; xk_ring_enq(')
        entry = section(src, '    mov eax,[rbx]\n    test eax,1', '    push rcx                            ; save speed')
        stages = '\n'.join('xphase_'+x+': db 0' for x in sorted({
            l.split()[1] for l in entry.splitlines() if l.strip().startswith('usb_stage ')}))
        code = f'''bits 64
default rel
{masks}
{section(src, '%macro usb_stage 1', 'xhci_kbd_init:')}
section .text
global _start
{delays}
; Advance time in microseconds. Acknowledge a new PR write, synthesize the
; controller's PRC then reconnect/enable/speed changes at distinct times.
xk_udelay:
    push rdx
    add [elapsed],ecx
    test dword [rbx],16
    jz .advance
    cmp byte [busy],1
    je .advance
    mov byte [busy],1
    inc dword [tries]
    mov dword [phase],0
.advance:
    cmp dword [tries],0
    je .out
    add [phase],ecx
    cmp dword [phase],50000
    jb .out
%if {mode} = 3
    jmp .out                          ; PR never completes
%endif
    mov byte [busy],0
    mov eax,0x200201                  ; connected, PRC, not enabled
%if {mode} = 2
    cmp dword [tries],2               ; only second reset succeeds
    jb .store
%elif {mode} = 4
    mov eax,0x200200                  ; disconnected
    jmp .store
%elif {mode} = 5
    mov eax,0x200203                  ; enabled but no speed
    jmp .store
%elif {mode} = 6
    mov eax,0x200e0b                  ; high speed, over-current
    jmp .store
%elif {mode} = 1
    mov eax,0x200200                  ; reconnect takes longer than PR
    cmp dword [phase],140000
    jb .store
%endif
    mov eax,0x200e03
.store:
    mov [rbx],eax
.out:
    pop rdx
    ret
_start:
    lea rbx,[portsc]
    mov r12d,16
{entry}
    jmp .check
.port_next:
    xor ecx,ecx
.check:
    mov edi,1
    cmp ecx,{speed}
    jne .exit
    inc edi
    cmp dword [tries],2
    ja .exit
    inc edi
    cmp dword [elapsed],2500000
    ja .exit
    xor edi,edi
.exit:
    mov eax,60
    syscall
section .data
portsc: dd {initial}
{stages}
section .bss
xhci_phase: resq 1
xhci_port: resd 1
xhci_pr_in: resd 1
xhci_pr_out: resd 1
xhci_pr_tries: resd 1
xhci_cc: resd 1
elapsed: resd 1
tries: resd 1
phase: resd 1
busy: resb 1
'''
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/'port'
            p.with_suffix('.asm').write_text(code)
            subprocess.run(['nasm', '-Werror', '-felf64', p.with_suffix('.asm'),
                            '-o', p.with_suffix('.o')], check=True)
            subprocess.run(['ld', '-z', 'noexecstack', '-o', p, p.with_suffix('.o')], check=True)
            result = subprocess.run([p], timeout=2)
            self.assertEqual(result.returncode, 0, '1=wrong admission, 2=retry budget, 3=time budget')

    def test_slow_reconnect(self):
        self.exercise(1, 0x201, 3)

    def test_second_reset(self):
        self.exercise(2, 0x201, 3)

    def test_normal_and_unusable_ports(self):
        for mode, initial, speed in [(0, 0x201, 3), (0, 0xe03, 3), (0, 0x200, 0),
                                     (3, 0x201, 0), (4, 0x201, 0), (5, 0x201, 0),
                                     (6, 0x201, 0)]:
            with self.subTest(mode=mode, initial=initial):
                self.exercise(mode, initial, speed)
