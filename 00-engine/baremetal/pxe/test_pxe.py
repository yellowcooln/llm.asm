"""Offline checks; no physical GPU or PXE service required."""
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
MAC = '52:54:00:01:23:45'
URL = 'http://192.0.2.10:8080/boot.img'
BASE = '''#!ipxe
:main_menu
item local Boot from local hdd
item --gap Tools:
choose --timeout ${timeout} --default ${menu} menu || goto local
goto ${menu} ||
:windows
chain windows.ipxe || goto error
:verify_sigs
:error
goto main_menu
:local
exit 1
'''


class TestPXE(unittest.TestCase):
    def test_qwen_only_replaces_old_menu(self):
        import menu
        old = menu.render(BASE, URL, [MAC], URL+'-d.img', URL+'-t.img', URL+'-m.img')
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/'input.ipxe'
            path.write_text(old)
            cmd = ['python3', ROOT/'pxe/menu.py', path, '--image', URL, '--mac', MAC, '--qwen-only']
            run = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            text = run.stdout
            self.assertEqual(menu.remove(text), BASE)
            self.assertEqual(text.count('item llm3060'), 1)
            self.assertEqual(text.count('sanboot '), 1)
            self.assertEqual(text.count('iseq ${netX/mac} '+MAC), 2)
            self.assertIn('Qwen3.5 - GPU inference', text)
            self.assertIn('B benchmark, R reboot, S shutdown', text)
            self.assertNotIn('TIMED RESET', text)
            path.write_text(text)
            self.assertEqual(subprocess.check_output(cmd, text=True), text)
            for opt in ('--timed', '--diagnostic', '--m2-timed'):
                self.assertNotEqual(subprocess.run(cmd+[opt, URL+'-other.img'], capture_output=True).returncode, 0)

    def test_inference_profile(self):
        help_text = subprocess.check_output(['python3', ROOT/'pxe/media.py', '--help'], text=True)
        self.assertIn('--qwen-run', help_text)
        res = subprocess.run(['python3', ROOT/'pxe/media.py', '--firmware', 'absent',
                              '--model', 'absent', '--output', 'absent', '--timed', '--qwen-run'],
                             capture_output=True, text=True)
        self.assertEqual(res.returncode, 2)
        self.assertIn('not allowed with argument', res.stderr)

    def test_menu(self):
        import menu
        text = menu.render(BASE, URL, [MAC])
        self.assertIn('iseq ${platform} efi', text)
        self.assertIn('iseq ${buildarch} x86_64', text)
        self.assertIn('iseq ${netX/mac} ' + MAC, text)
        self.assertIn('sanboot --no-describe --drive 0x81 ' + URL, text)
        self.assertEqual(text.count('item llm3060 '), 1)
        self.assertEqual(menu.remove(text), BASE)
        self.assertEqual(menu.render(text, URL, [MAC]), text)
        for bad in ['http://user:pass@host/a.img', URL + ' || shell', 'file:///boot.img', URL+'\nexit']:
            with self.assertRaises(ValueError):
                menu.render(BASE, bad, [MAC])
        for bad in [[], ['bad'], [MAC+'\nexit']]:
            with self.assertRaises(ValueError):
                menu.render(BASE, URL, bad)
        with self.assertRaises(ValueError):
            menu.render('#!ipxe\n', URL, [MAC])
        with self.assertRaises(ValueError):
            menu.render(BASE.replace(':error\n', ''), URL, [MAC])

    def test_diagnostic_pair(self):
        import menu
        diag = URL.replace('boot.img', 'diag.img')
        before = menu.render(BASE, URL, [MAC])
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/'input.ipxe'
            path.write_text(before)
            cmd = ['python3', ROOT/'pxe/menu.py', path, '--image', URL,
                   '--diagnostic', diag, '--mac', MAC, '--mac', MAC.upper()]
            result = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            pair = result.stdout
        self.assertEqual(menu.remove(pair), BASE)
        self.assertEqual(menu.render(pair, URL, [MAC]), before)
        self.assertEqual(menu.render(pair, URL, [MAC], diag), pair)
        for label, image in [('llm3060', URL), ('llm3060diag', diag)]:
            match = 'iseq ${platform} efi && iseq ${buildarch} x86_64 && '
            self.assertEqual(pair.count(match+'iseq ${netX/mac} '+MAC+' && item '+label+' '), 1)
            self.assertIn(':'+label+'\n'+match+'goto '+label+'check || goto main_menu\n', pair)
            self.assertIn(':'+label+'check\niseq ${netX/mac} '+MAC+' && goto '+label+'boot ||\n'
                          'goto main_menu\n:'+label+'boot\n', pair)
            self.assertEqual(pair.count('sanboot --no-describe --drive 0x81 '+image+' || goto error'), 1)
        for bad in [URL, '', diag+' && shell', 'file:///boot.img']:
            with self.assertRaises(ValueError):
                menu.render(BASE, URL, [MAC], bad)

    def test_timed_is_opt_in(self):
        import menu
        diag = URL.replace('boot.img', 'diag.img')
        timed = URL.replace('boot.img', 'timed.img')
        pair = menu.render(BASE, URL, [MAC], diag)
        self.assertNotIn('TIMED RESET', pair)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/'menu.ipxe'
            path.write_text(pair)
            cmd = ['python3', ROOT/'pxe/menu.py', path, '--image', URL,
                   '--diagnostic', diag, '--timed', timed, '--mac', MAC]
            result = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            out = result.stdout
        self.assertEqual(menu.remove(out), BASE)
        self.assertEqual(menu.render(out, URL, [MAC], diag), pair)
        self.assertEqual(menu.render(out, URL, [MAC], diag, timed), out)
        match = 'iseq ${platform} efi && iseq ${buildarch} x86_64 && '
        self.assertIn(match+'iseq ${netX/mac} '+MAC+' && item llm3060timed ', out)
        self.assertIn('TIMED RESET', out)
        self.assertIn(':llm3060timed\n'+match+'goto llm3060timedcheck || goto main_menu\n', out)
        self.assertIn(':llm3060timedcheck\niseq ${netX/mac} '+MAC+' && goto llm3060timedboot ||\n'
                      'goto main_menu\n:llm3060timedboot\n', out)
        self.assertEqual(out.count('sanboot --no-describe --drive 0x81 '+timed+' || goto error'), 1)
        for bad in [URL, diag, '', timed+' && reboot', 'file:///boot.img']:
            with self.assertRaises(ValueError):
                menu.render(BASE, URL, [MAC], diag, bad)

    def test_m2_is_a_separate_opt_in(self):
        import menu
        diag = URL.replace('boot.img', 'diag.img')
        timed = URL.replace('boot.img', 'timed.img')
        m2 = URL.replace('boot.img', 'm2.img')
        prior = menu.render(BASE, URL, [MAC], diag, timed)
        self.assertNotIn('M2 TIMED RESET', prior)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/'menu.ipxe'
            path.write_text(prior)
            cmd = ['python3', ROOT/'pxe/menu.py', path, '--image', URL, '--mac', MAC,
                   '--diagnostic', diag, '--timed', timed, '--m2-timed', m2]
            result = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            out = result.stdout
        self.assertEqual(menu.remove(out), BASE)
        self.assertEqual(menu.render(out, URL, [MAC], diag, timed), prior)
        self.assertEqual(menu.render(out, URL, [MAC], diag, timed, m2), out)
        match = 'iseq ${platform} efi && iseq ${buildarch} x86_64 && '
        self.assertIn(match+'iseq ${netX/mac} '+MAC+' && item llm3060m2 ', out)
        self.assertIn('(M2 TIMED RESET)', out)
        self.assertIn(':llm3060m2\n'+match+'goto llm3060m2check || goto main_menu\n', out)
        self.assertIn(':llm3060m2check\niseq ${netX/mac} '+MAC+' && goto llm3060m2boot ||\n'
                      'goto main_menu\n:llm3060m2boot\n', out)
        self.assertEqual(out.count('sanboot --no-describe --drive 0x81 '+m2+' || goto error'), 1)
        self.assertIn('30/50/70/90/110', out)
        for bad in [URL, diag, timed, '', m2+' && reboot', 'file:///boot.img']:
            with self.assertRaises(ValueError):
                menu.render(BASE, URL, [MAC], diag, timed, bad)

    def test_untrusted_firmware_is_rejected(self):
        import media
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'not-firmware'
            path.write_bytes(b'not firmware')
            with self.assertRaisesRegex(ValueError, 'R610'):
                media.manifest(path, path)

    def test_trailer(self):
        import media
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            src = d/'model.gguf'
            src.write_bytes(b'GGUF\x03\0\0\0' + bytes(range(256))*4)
            digest = hashlib.sha256(src.read_bytes()).hexdigest()
            prefix = d/'boot.img'
            with prefix.open('wb') as f:
                f.truncate(media.OFFSET)
            media.append(prefix, src, digest)
            self.assertEqual(prefix.stat().st_size % 512, 0)
            with prefix.open('rb') as f:
                f.seek(media.OFFSET)
                self.assertEqual(f.read(src.stat().st_size), src.read_bytes())
                self.assertEqual(f.read(), bytes((-src.stat().st_size) % 512))
            prefix.write_bytes(b'')
            with self.assertRaises(ValueError):
                media.append(prefix, src, digest)
            with prefix.open('wb') as f:
                f.truncate(media.OFFSET)
            with self.assertRaises(ValueError):
                media.append(prefix, src, '0'*64)

    def test_target_gate(self):
        # Exercise real PCI dispatch and the table, not a Python copy.
        asm = '''bits 64
default rel
%define PXE_3060 1
global _start
section .text
%include "hal/gpu_ops.inc"
_start:
    mov eax,0x248710de
    call gpu_match_pci_id
    test rax,rax
    jz .bad
    mov eax,0x220410de
    call gpu_match_pci_id
    test rax,rax
    jnz .bad
    mov eax,0x250410de
    call gpu_match_pci_id
    test rax,rax
    jnz .bad
    xor edi,edi
    jmp .exit
.bad:
    mov edi,1
.exit:
    mov eax,60
    syscall
section .rodata
%include "drivers/nvidia_ga10x/pci_ids.inc"
'''
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/'probe'
            p.with_suffix('.asm').write_text(asm)
            subprocess.run(['nasm','-felf64','-o',p.with_suffix('.o'),p.with_suffix('.asm')], cwd=ROOT, check=True)
            subprocess.run(['ld','-z','noexecstack','-o',p,p.with_suffix('.o')], check=True)
            subprocess.run([p], check=True)


if __name__ == '__main__':
    unittest.main()
