"""Build a FAT32 iPXE SAN disk with a single, sector-aligned GGUF trailer."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import tempfile
import zlib

OFFSET = 104 * 1024 * 1024
GSP_SHA = '00da3fd9b41db8afd661c9dcec2a32a31d3c14b93e6d7112d4fb3f46876525ce'
CHUNK = 4 * 1024 * 1024


def fingerprint(src):
    digest = hashlib.sha256()
    crc = 0
    with src.open('rb') as f:
        while buf := f.read(CHUNK):
            digest.update(buf)
            crc = zlib.crc32(buf, crc)
    return digest.hexdigest(), crc


def append(disk, model, expected):
    if disk.stat().st_size != OFFSET or disk.samefile(model):
        raise ValueError('unexpected FAT size or aliased model')
    check = hashlib.sha256()
    with disk.open('ab') as dst, model.open('rb') as src:
        while buf := src.read(CHUNK):
            check.update(buf)
            dst.write(buf)
        if check.hexdigest() != expected:
            raise ValueError('GGUF changed during build')
        dst.write(bytes((-dst.tell()) % 512))


def manifest(gsp, model):
    sha, crc = fingerprint(gsp)
    if sha != GSP_SHA:
        raise ValueError('expected unmodified R610.43.02 gsp_ga10x.bin')
    with model.open('rb') as f:
        if f.read(8) != b'GGUF\x03\x00\x00\x00' or not 24 <= model.stat().st_size < 12 * 1024**3:
            raise ValueError('expected one GGUF v3 smaller than 12 GiB')
    sha, _ = fingerprint(model)
    encoded = ','.join(str(b) for b in bytes.fromhex(sha))
    return sha, f'''    dd 0x464c457f, 0x{crc:08x}
    dq {gsp.stat().st_size}
    dw __utf16__(`GSP.DAT`),0
    align 8, db 0
pxe_length: dq {model.stat().st_size}
pxe_offset: dq {OFFSET}
pxe_sha: db {encoded}
'''


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--firmware', type=Path, required=True)
    p.add_argument('--model', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--diagnostic', action='store_true', help='enable console/serial diagnostics')
    mode.add_argument('--qwen-run', action='store_true', help='one local GPU completion, then halt')
    mode.add_argument('--timed', action='store_true', help='D16 probe; reboots once instead of inference')
    mode.add_argument('--m2-timed', action='store_true', help='M2 compute and VRAM probe; reboots once')
    args = p.parse_args()
    out = args.output.absolute()
    if out.exists() or out.is_symlink() or out.suffix != '.img':
        p.error('choose a new .img path; existing files and devices are never overwritten')
    digest, data = manifest(args.firmware, args.model)
    print(f'GGUF: {args.model.stat().st_size} bytes SHA256={digest}', flush=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        work = Path(tmp)
        (work/'pxe_manifest.inc').write_text(data)
        efi = work/'BOOTX64.EFI'
        # NASM 2.16 lacks the new flat-PE absolute-relocation warning names.
        help_text = subprocess.check_output(['nasm', '-h'], text=True)
        flags = ['-w-' + w for w in ('reloc-abs-dword', 'reloc-abs-qword') if w in help_text]
        if args.qwen_run:
            flags.append('-DPXE_QWEN_RUN')
        if args.diagnostic or args.timed or args.m2_timed or args.qwen_run:
            flags.append('-DPXE_DIAG')
        if args.timed or args.m2_timed:
            flags.append('-DPXE_TIMED')
        if args.m2_timed:
            flags.append('-DPXE_M2_TIMED')
        subprocess.run(['nasm', '-Wall', '-Werror', *flags,
                        '-DQWEN35_ENGINE', '-DGPU_TARGET_GA10X',
                        '-DPXE_3060', '-I', str(work)+'/', '-f', 'bin',
                        'loader.asm', '-o', efi], check=True)
        disk = work/'rtx3060.img'
        with disk.open('xb') as f:
            f.truncate(OFFSET)
        for cmd in (['mkfs.fat', '-F', '32', '-n', 'LLM3060', disk],
                    ['mmd', '-i', disk, '::/EFI', '::/EFI/BOOT'],
                    ['mcopy', '-i', disk, efi, '::/EFI/BOOT/BOOTX64.EFI'],
                    ['mcopy', '-i', disk, args.firmware, '::/GSP.DAT']):
            subprocess.run(cmd, check=True)
        append(disk, args.model, digest)
        # Atomic publish without replacing any existing image, even on a race.
        out.hardlink_to(disk)
        print(f'{out}: {out.stat().st_size} bytes, GGUF at {OFFSET}')


if __name__ == '__main__':
    main()
