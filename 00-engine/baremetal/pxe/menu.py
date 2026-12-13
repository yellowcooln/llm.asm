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


def render(text, url, macs):
    if not re.fullmatch(r'https?://[a-zA-Z0-9.-]+(:[0-9]+)?/[a-zA-Z0-9_./-]+\.img', url):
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
    items = ''.join(match + 'iseq ${netX/mac} ' + m +
                    ' && item llm3060 ${space} llm.asm - RTX 3060 (UEFI, experimental) ||\n'
                    for m in clients)
    text = text.replace(item, item + BEGIN + items + END)
    action = (':llm3060\n' + match + 'goto llm3060check || goto main_menu\n:llm3060check\n' +
              ''.join('iseq ${netX/mac} ' + m + ' && goto llm3060boot ||\n'
                      for m in clients) +
              'goto main_menu\n:llm3060boot\n'
              'echo Starting llm.asm on the GA104 RTX 3060. Local console; network load may take minutes.\n'
              'sanboot --no-describe --drive 0x81 ' + url + ' || goto error\n'
              'goto main_menu\n')
    return text.replace('\n:windows\n', '\n' + BEGIN + action + END + ':windows\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    parser.add_argument('--image', required=True)
    parser.add_argument('--mac', action='append', required=True)
    args = parser.parse_args()
    sys.stdout.write(render(args.base.read_bytes().decode(), args.image, args.mac))
