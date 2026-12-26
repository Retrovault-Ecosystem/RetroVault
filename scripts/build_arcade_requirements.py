"""Rebuild factual file associations from MAME and FinalBurn Neo metadata.

Offline maintainer tool. Give it MAME's ZIP, the arcade DAT, the matching
LaunchBox Metadata.zip and a fresh output path. Never include cover images.
The application does not run MAME or download metadata, games or system files.
"""
import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile


# https://github.com/mamedev/mame/releases/download/mame0289/mame0289lx.zip
DRIVER_LIST = 'd5d8f40223aef8afddbb846c003402d4e348d07d3a867e6686267895ddbd2817'
# FinalBurn Neo v1.0.0.03, FinalBurn Neo (ClrMame Pro XML, Arcade only).dat
FBNEO_DAT = '5d79f7612ba7c36e625213b6afca1f27353afcdd8a923fc287739d0381f8713d'
# gamesdb.launchbox-app.com/Metadata.zip, same snapshot as the game directory.
ARCADE_NAMES = '21d7667c17fb12158c098d05e5f4f3bb6a12d882eb6337c9ddd9f66866ee6fbf'
_SET = re.compile('[a-z0-9_]+')
_DISC = re.compile(r"[-a-zA-Z0-9_+., ()']+")


def driver_index(stream):
    """Only reference sets with real shared data. Do not distribute ROM records."""
    machines = {}
    clones = set()
    events = ET.iterparse(stream, events=('start', 'end'))
    _, root = next(events)
    for action, node in events:
        if action != 'end' or node.tag != 'machine':
            continue
        name = node.get('name')
        if _SET.fullmatch(name):
            if node.get('cloneof'):
                clones.add(name)
            kind = ('bios' if node.get('isbios') == 'yes' else
                    'device' if node.get('isdevice') == 'yes' else 'game')
            needed = [item for item in node if item.tag in ('rom', 'disk')
                      and item.get('optional') != 'yes' and item.get('status') != 'nodump']
            machines[name] = (kind, node.get('romof'), bool(needed),
                              any(item.get('merge') for item in needed),
                              [item.get('name') for item in node.findall('device_ref')],
                              sorted({item.get('name') for item in needed if item.tag == 'disk'
                                      and _DISC.fullmatch(item.get('name', ''))}))
        root.clear()

    result = {}
    for name, (kind, parent, _, merged, devices, disks) in machines.items():
        if kind != 'game':
            continue
        fields, seen = {}, {name}
        # A clone may inherit the BIOS reference through its parent.
        while parent in machines and parent not in seen:
            seen.add(parent)
            category, ancestor, uses_data, _, _, _ = machines[parent]
            if category == 'bios' and uses_data:
                fields['bios'] = parent
            elif category == 'game' and merged and uses_data and 'parent' not in fields:
                fields['parent'] = parent
            parent = ancestor
        shared = sorted({key for key in devices if key in machines
                         and machines[key][0] == 'device' and machines[key][2]})
        if shared:
            fields['devices'] = shared
        if disks:
            fields['discs'] = disks
        if fields:
            result[name] = fields
    return result, clones


def arcade_titles(path, clones):
    """Bind an arcade ZIP identifier to a title, never to a URL or executable."""
    with path.open('rb') as source:
        if sha256(source.read((224 << 20) + 1)).hexdigest() != ARCADE_NAMES or source.read(1):
            raise ValueError('Expected the pinned arcade title list.')
    titles = {}
    with ZipFile(path) as archive, archive.open('Mame.xml') as stream:
        events = ET.iterparse(stream, events=('start', 'end'))
        _, root = next(events)
        for action, entry in events:
            if action != 'end' or entry.tag != 'MameFile':
                continue
            key = entry.findtext('FileName', '')
            name = ' '.join(entry.findtext('Name', '').split())
            if (_SET.fullmatch(key) and 0 < len(name) <= 300 and name.isprintable()
                    and entry.findtext('IsNonArcade') == 'false'):
                flag = next((kind for field, kind in [('IsBootleg', 'bootleg'), ('IsHack', 'hack'),
                                                       ('IsPrototype', 'prototype')]
                             if entry.findtext(field) == 'true'), 'clone' if key in clones else '')
                if key in titles:
                    raise ValueError('Duplicate arcade identifier.')
                titles[key] = [name, flag]
            root.clear()
    return titles


def qsound_index(stream, sets):
    """Fingerprint self-contained FinalBurn Neo sets needing MAME's QSound device.

    Keep just one directory digest per set. A split/merged ZIP missing any of
    these members (including inherited chips) cannot take the alternate route.
    """
    index = {}
    for _, game in ET.iterparse(stream, events=('end',)):
        if game.tag != 'game':
            continue
        key = game.get('name', '')
        needs = sets.get(key, {})
        if (needs.get('devices') == ['qsound_hle'] and not needs.get('bios')
                and not needs.get('discs') and game.get('sourcefile') in
                ('capcom/d_cps1.cpp', 'capcom/d_cps2.cpp')):
            entries = [(row.get('name', '').casefold(), int(row.get('size', 0)),
                        int(row.get('crc', '0'), 16)) for row in game.findall('rom')]
            if (0 < len(entries) <= 128 and len({row[0] for row in entries}) == len(entries)
                    and all(name and size > 0 and crc for name, size, crc in entries)):
                payload = json.dumps(sorted(entries), separators=(',', ':')).encode()
                index[key] = sha256(payload).hexdigest()
        game.clear()
    return index


def neo_geo_index(stream, titles):
    """Short set names, including FBNeo-only releases. No ROM data."""
    names = {}
    for _, game in ET.iterparse(stream, events=('end',)):
        if game.tag != 'game':
            continue
        name = game.get('name', '')
        if (game.get('sourcefile') == 'neogeo/d_neogeo.cpp'
                and _SET.fullmatch(name) and name != 'neogeo' and game.find('rom') is not None):
            parent = game.get('cloneof', '')
            names[name] = parent if _SET.fullmatch(parent) else ''
            description = game.findtext('description', '').strip()
            # Keep the filename-specific distinction even if the arcade list
            # supplies the same base title for both a prototype and a release.
            label, flag = titles.get(name, [description, ''])
            for marker, kind in (('bootleg', 'bootleg'), ('hack', 'hack'),
                                 ('location test', 'location test'), ('prototype', 'prototype')):
                if marker in description.casefold():
                    flag = kind
                    break
            if parent and not flag:
                flag = 'clone'
            display = label.split(' / ')[0].split(' (')[0].strip()
            if display and len(display) <= 300 and display.isprintable():
                titles[name] = [display, flag]
        game.clear()
    return names


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('fbneo_dat', type=Path)
    parser.add_argument('metadata', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    with args.archive.open('rb') as raw:
        if sha256(raw.read((24 << 20) + 1)).hexdigest() != DRIVER_LIST or raw.read(1):
            raise ValueError('Expected the official MAME 0.289 driver metadata archive.')
        with ZipFile(raw) as z, z.open('mame0289.xml') as stream:
            index, clones = driver_index(stream)
    titles = arcade_titles(args.metadata, clones)
    assert index['mslug']['bios'] == 'neogeo' and index['kof98h']['parent'] == 'kof98'
    with args.fbneo_dat.open('rb') as raw:
        if sha256(raw.read((20 << 20) + 1)).hexdigest() != FBNEO_DAT or raw.read(1):
            raise ValueError('Expected the pinned FinalBurn Neo arcade metadata.')
        raw.seek(0)
        neo_geo = neo_geo_index(raw, titles)
        raw.seek(0)
        qsound = qsound_index(raw, index)
    assert '1944' in qsound and 'willow' not in qsound
    assert '2020bb' in neo_geo and neo_geo['samsh5fe'] == 'samsh5sp'
    assert titles['mslug'][0].startswith('Metal Slug') and titles['samsh5fe'][1] == 'location test'
    result = {'mame': '0.289', 'metadata_sha256': DRIVER_LIST, 'sets': index,
              'fbneo_metadata_sha256': FBNEO_DAT, 'neo_geo': neo_geo, 'fbneo_qsound': qsound,
              'title_source': ARCADE_NAMES, 'titles': titles}
    data = (json.dumps(result, sort_keys=True, separators=(',', ':')) + '\n').encode()
    with args.output.open('xb') as output, gzip.GzipFile(
            filename='', fileobj=output, mode='wb', compresslevel=9, mtime=0) as compressed:
        compressed.write(data)
    print(len(index), 'sets with dependencies.', len(data), 'bytes.', sha256(data).hexdigest())


if __name__ == '__main__':
    main()
