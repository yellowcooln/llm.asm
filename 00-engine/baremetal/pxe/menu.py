"""Render a local netboot.xyz menu copy. Do not edit the input or change DHCP."""
import argparse
from pathlib import Path
import re
import sys

BEGIN = '# BEGIN llm.asm RTX3060\n'
END = '# END llm.asm RTX3060\n'


def remove(text):
    count = text.count(BEGIN)
    if count not in (0, 2) or text.count(END) != count:
        raise ValueError('incomplete managed menu blocks')
    clean, n = re.subn(re.escape(BEGIN) + r'.*?' + re.escape(END), '', text, flags=re.S)
    if n != count or 'llm3060' in clean or BEGIN in clean:
        raise ValueError('ambiguous menu or label collision')
    return clean


def render(text, url, macs, diagnostic=None, timed=None, m2_timed=None, qwen_only=False):
    if qwen_only and any(v is not None for v in (diagnostic, timed, m2_timed)):
        raise ValueError('Qwen-only menu cannot include diagnostics')
    profiles = [('llm3060q', 'Qwen3.5 - GPU inference', url)] if qwen_only else [
        ('llm3060', 'UEFI, experimental', url)]
    if diagnostic is not None:
        if diagnostic == url:
            raise ValueError('diagnostics require a separate image')
        profiles.append(('llm3060diag', 'DIAGNOSTIC', diagnostic))
    if timed is not None:
        if any(timed == image for _, _, image in profiles):
            raise ValueError('timed reset requires a separate image')
        profiles.append(('llm3060timed', 'TIMED RESET', timed))
    if m2_timed is not None:
        if any(m2_timed == image for _, _, image in profiles):
            raise ValueError('M2 timed reset requires a separate image')
        profiles.append(('llm3060m2', 'M2 TIMED RESET', m2_timed))
    for _, _, image in profiles:
        if not re.fullmatch(r'https?://[a-zA-Z0-9.-]+(:[0-9]+)?/[a-zA-Z0-9_./-]+\.img', image):
            raise ValueError('use a plain HTTP(S) image URL without credentials or iPXE commands')
    if not macs or not all(re.fullmatch(r'([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}', m) for m in macs):
        raise ValueError('expected at least one colon-separated MAC')
    text = remove(text)
    for anchor in ('item --gap Tools:\n', ':windows\n', ':main_menu\n', ':error\n', 'goto ${menu} ||\n'):
        if text.splitlines(keepends=True).count(anchor) != 1:
            raise ValueError('unexpected base menu: ' + anchor.strip())
    item = 'item --gap Tools:\n'
    clients = sorted({m.lower() for m in macs})
    match = 'iseq ${platform} efi && iseq ${buildarch} x86_64 && '
    items = action = ''
    for label, title, image in profiles:
        items += ''.join(match + 'iseq ${netX/mac} ' + m +
                         ' && item ' + label + ' ${space} llm.asm - RTX 3060 (' + title + ') ||\n'
                         for m in clients)
        if label == 'llm3060q':
            notice = 'echo Qwen3.5 GPU inference: after decode, B benchmark, R reboot, S shutdown. Auto-bench if no USB. Port recovery v2.'
        elif label == 'llm3060m2':
            notice = 'echo M2 TIMED RESET: one automatic reboot 30/50/70/90/110 seconds after D16. No inference.'
        elif label == 'llm3060timed':
            notice = 'echo TIMED RESET: one automatic reboot 20/40/60 seconds after D16. No inference.'
        else:
            notice = 'echo Starting llm.asm on the GA104 RTX 3060. Local console; network load may take minutes.'
        action += (f':{label}\n' + match + f'goto {label}check || goto main_menu\n:{label}check\n' +
                   ''.join('iseq ${netX/mac} ' + m + f' && goto {label}boot ||\n' for m in clients) +
                   f'goto main_menu\n:{label}boot\n'
                   f'{notice}\n'
                   'sanboot --no-describe --drive 0x81 ' + image + ' || goto error\n'
                   'goto main_menu\n')
    text = text.replace(item, item + BEGIN + items + END)
    return text.replace('\n:windows\n', '\n' + BEGIN + action + END + ':windows\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    parser.add_argument('--image', required=True)
    parser.add_argument('--qwen-only', action='store_true', help='replace managed entries with one inference image')
    parser.add_argument('--diagnostic', help='add a second gated entry using this image URL')
    parser.add_argument('--timed', help='add the opt-in, auto-rebooting D16 probe URL')
    parser.add_argument('--m2-timed', help='optional auto-rebooting compute/VRAM test URL')
    parser.add_argument('--mac', action='append', required=True)
    args = parser.parse_args()
    try:
        sys.stdout.write(render(args.base.read_bytes().decode(), args.image, args.mac,
                                args.diagnostic, args.timed, args.m2_timed, args.qwen_only))
    except ValueError as exc:
        parser.error(str(exc))
