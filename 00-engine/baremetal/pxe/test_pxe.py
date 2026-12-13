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
