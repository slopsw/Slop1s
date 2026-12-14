"""Slop1s: KartRider object-stream extraction, editing and lossless packaging."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
import hashlib
import json
import os
from pathlib import Path
import struct
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import scene


def _init_audit_worker(slop1s_dir):
    if slop1s_dir not in sys.path:
        sys.path.insert(0, slop1s_dir)


def _audit_payload(data):
    try:
        return scene.audit_bytes(data)
    except (ValueError, KeyError, struct.error, RecursionError) as error:
        return dict(ok=False, error=str(error))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def safe(root, name):
    p = (root / name).resolve()
    if not p.is_relative_to(root.resolve()):
        raise ValueError('Workspace path escapes directory')
    return p


def strings(data):
    """Find candidate uint32-length-prefixed UTF-16LE strings, not a scene parser."""
    i = 0
    while i + 6 <= len(data):
        n = struct.unpack_from('<I', data, i)[0]
        end = i + 4 + n * 2
        if 2 <= n <= 512 and end <= len(data):
            try:
                value = data[i+4:end].decode('utf-16-le')
                if all(c.isprintable() for c in value) and any(c.isalpha() for c in value):
                    yield i, end, value
                    i = end
                    continue
            except UnicodeError:
                pass
        i += 1


def extract(source, destination, raw=False, layout='auto'):
    if source.suffix.lower() != '.1s':
        raise ValueError('Input must have .1s extension')
    data = source.read_bytes()
    if not data:
        raise scene.FormatError('Empty input')
    if not raw:
        document = scene.parse(data,layout)
        if scene.encode(document) != data:
            raise ValueError('Internal roundtrip mismatch')
        destination.mkdir(parents=True, exist_ok=False)
        (destination / 'scene.json').write_text(json.dumps(document, ensure_ascii=True, indent=2, allow_nan=False), encoding='utf-8')
        (destination / 'manifest.json').write_text(json.dumps(dict(format='Slop1s-2', scene='scene.json', source=source.name, sha256=digest(data)), indent=2), encoding='utf-8')
        print(f'Extracted {len(document["nodes"])} objects, {len(document["segments"])} fields')
        return
    destination.mkdir(parents=True, exist_ok=False)
    parts = []
    cursor = 0
    def binary(start, end):
        if start == end:
            return
        name = f'parts/{len(parts):05d}.bin'
        safe(destination, name).write_bytes(data[start:end])
        parts.append(dict(kind='binary', offset=start, size=end-start, file=name))
    (destination / 'parts').mkdir()
    for start, end, value in strings(data):
        binary(cursor, start)
        parts.append(dict(kind='string', offset=start, size=end-start, value=value,
                          note='Heuristic candidate; edit only after checking its meaning.'))
        cursor = end
    binary(cursor, len(data))
    manifest = dict(format='Slop1s-1', source=source.name, size=len(data),
                    sha256=digest(data), parts=parts)
    (destination / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'Extracted {len(parts)} parts; {sum(p["kind"]=="string" for p in parts)} candidate strings')


def pack(source, output):
    manifest = json.loads((source / 'manifest.json').read_text(encoding='utf-8'))
    if output.suffix.lower() != '.1s':
        raise ValueError('Output must have .1s extension')
    if output.resolve().is_relative_to(source.resolve()):
        raise ValueError('Output must be outside workspace')
    if manifest['format'] == 'Slop1s-2':
        document = json.loads(safe(source, manifest['scene']).read_text(encoding='utf-8'))
        data = scene.encode(document)
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open('xb') as stream:
            stream.write(data)
        print(f'Packed {len(data)} bytes; original identical: {digest(data)==manifest["sha256"]}')
        return
    if manifest['format'] != 'Slop1s-1':
        raise ValueError('Unsupported workspace format')
    data = bytearray()
    for part in manifest['parts']:
        if part['offset'] != len(data):
            raise ValueError('Noncontiguous part offset')
        if part['kind'] == 'binary':
            raw = safe(source, part['file']).read_bytes()
        elif part['kind'] == 'string':
            raw = part['value'].encode('utf-16-le')
            raw = struct.pack('<I', len(raw)//2) + raw
        else:
            raise ValueError('Unknown part kind')
        if len(raw) != part['size']:
            raise ValueError('Part size changed: only equal-byte-length edits are supported')
        data.extend(raw)
    if len(data) != manifest['size']:
        raise ValueError('Total size mismatch')
    output.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation prevents accidental overwrite.
    with output.open('xb') as stream:
        stream.write(data)
    print(f'Packed {len(data)} bytes; original identical: {digest(data)==manifest["sha256"]}')


def audit_directory(source, report_path):
    entries = []
    unique = {}
    for path in sorted(source.rglob('*.1s')):
        if not path.is_file():
            continue
        data = path.read_bytes()
        sha = digest(data)
        entries.append((str(path.relative_to(source)), sha, len(data)))
        if sha not in unique:
            unique[sha] = data
    results = {}
    main_file = getattr(sys.modules.get('__main__'), '__file__', None)
    if len(unique) >= 16 and main_file and os.path.isfile(main_file):
        workers = min(os.cpu_count() or 4, 8)
        try:
            with ProcessPoolExecutor(max_workers=workers, initializer=_init_audit_worker, initargs=(str(Path(__file__).resolve().parent),)) as pool:
                shas = list(unique.keys())
                for sha, outcome in zip(shas, pool.map(_audit_payload, (unique[s] for s in shas), chunksize=8)):
                    results[sha] = outcome
        except (OSError, PermissionError, BrokenProcessPool, RuntimeError):
            results.clear()
    if len(results) != len(unique):
        for sha, data in unique.items():
            if sha not in results:
                results[sha] = _audit_payload(data)
    rows = [dict(path=rel, sha256=sha, size=size, **results[sha]) for rel, sha, size in entries]
    passed = sum(r['ok'] for r in rows)
    report = dict(total=len(rows), passed=passed, failed=len(rows)-passed,
                  unique_files=len(unique), files=rows)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with report_path.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=True, indent=2)
    return report, bool(rows and passed == len(rows))


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')
    argv=list(sys.argv[1:] if argv is None else argv)
    if argv==['--version']:
        import agent_cli
        print(agent_cli.VERSION)
        return 0
    if '--json' in argv or (argv and argv[0] in ('schema','format-schema','classes','sample')):
        import agent_cli
        return agent_cli.main(argv)
    parser = argparse.ArgumentParser(description=__doc__,epilog='Automation: schema --json discovers the versioned interface. Use --json for structured results/errors and --dry-run; fields and patch are available in JSON mode.')
    sub = parser.add_subparsers(dest='command', required=True)
    for command in ('extract', 'pack'):
        p = sub.add_parser(command)
        p.add_argument('source', type=Path)
        p.add_argument('output', type=Path)
        if command == 'extract':
            p.add_argument('--raw', action='store_true', help='Legacy heuristic binary workspace; no structural compatibility checks')
            p.add_argument('--layout', choices=['auto','modern','legacy-v1'], default='auto')
    p = sub.add_parser('info')
    p.add_argument('source', type=Path)
    p.add_argument('--layout', choices=['auto','modern','legacy-v1'], default='auto')
    p = sub.add_parser('verify')
    p.add_argument('source', type=Path)
    p.add_argument('--layout', choices=['auto','modern','legacy-v1'], default='auto')
    p = sub.add_parser('audit')
    p.add_argument('source', type=Path)
    p.add_argument('report', type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == 'extract':
            extract(args.source, args.output, raw=args.raw,layout=args.layout)
        elif args.command == 'pack':
            pack(args.source, args.output)
        elif args.command == 'audit':
            report, ok = audit_directory(args.source, args.report)
            print(f'{report["passed"]}/{report["total"]} structural + byte-identical roundtrips; {report["failed"]} unsupported/invalid')
            return 0 if ok else 1
        else:
            data = args.source.read_bytes()
            document = scene.parse(data,args.layout)
            if args.command == 'verify' and scene.encode(document) != data:
                raise ValueError('Roundtrip mismatch')
            print(json.dumps(dict(size=len(data), sha256=digest(data),
                                  root=document['nodes'][0]['cls'], objects=len(document['nodes']),
                                  layout=document['layout'],
                                  classes=sorted({n['cls'] for n in document['nodes']}),
                                  kr_envelope='envelope' in document, verified=args.command=='verify'), indent=2))
        return 0
    except (OSError, ValueError, KeyError, TypeError, struct.error, OverflowError, RecursionError) as error:
        print(f'Slop1s: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
