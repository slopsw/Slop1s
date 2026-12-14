"""Offline native-class evidence; registration and parser support are distinct."""
from functools import lru_cache
import json
from pathlib import Path


@lru_cache(maxsize=1)
def inventory():
    return json.loads(Path(__file__).with_name('native-classes.json').read_text(encoding='utf-8'))


@lru_cache(maxsize=1)
def coverage():
    return json.loads(Path(__file__).with_name('class-coverage.json').read_text(encoding='utf-8'))


def names(stamp):
    return [r['name'] for r in inventory()['classes'] if int(r['stamp'],16)==stamp]


def entries():
    import scene
    observed=coverage()['nodes_in_unique_files']
    result={r['name']:dict(r,registration_found=True,supported=r['name'] in scene.CLASSES.values(),
               parser_evidence='native-decoder-and-synthetic-fixtures' if r['name'] in scene.NATIVE_EXTENSION_CLASSES else
                               'existing-parser' if r['name'] in scene.CLASSES.values() else None,
               corpus_nodes=observed.get(r['name'],0),layouts=['modern'] if r['name'] in scene.NATIVE_EXTENSION_CLASSES else
                       ['modern','legacy-v1'] if r['name'] in scene.CLASSES.values() else [])
            for r in inventory()['classes']}
    for stamp,name in scene.CLASSES.items():
        if name not in result:
            result[name]=dict(name=name,stamp=f'0x{stamp:08X}',registration_found=False,supported=True,
                             decoder=None,base_classes=[],asset_lineage=None,layouts=['modern','legacy-v1'],
                             corpus_nodes=observed.get(name,0),parser_evidence='existing-parser')
    return sorted(result.values(),key=lambda r:r['name'])
