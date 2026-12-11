#!/usr/bin/env python3
"""Install a verified local Rust probe into the source package for testing.

Not a wheel builder. Install a cp310-abi3 development binary.
"""
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import platform

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from timerit._sampling import _supports_native, _NATIVE_ABI, _NATIVE_LIMITED_API


def main():
    if not _supports_native():
        raise SystemExit('Native sampling currently supports GIL-enabled Linux x86_64 CPython only')
    manifest = json.loads((HERE / 'build/rust.json').read_text())
    if (manifest.get('abi') != 'cp310-abi3' or
            manifest.get('platform') != sys.platform or
            manifest.get('machine') != platform.machine()):
        raise SystemExit('Rebuild the cp310-abi3 binary for this platform and architecture')
    suffix = '.abi3.so'
    stale = list((ROOT / 'timerit').glob('_timerit_probe_rust.cpython-*.so'))
    if stale:
        raise SystemExit('Archive stale full-API binaries outside timerit/: ' + ', '.join(map(str, stale)))
    source = HERE / 'build' / ('_timerit_probe_rust' + suffix)
    if hashlib.sha256(source.read_bytes()).hexdigest() != manifest['backends']['rust']['sha256']:
        raise SystemExit('Native binary hash mismatch; rebuild first')
    spec = importlib.util.spec_from_file_location('_timerit_probe_rust', source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if (getattr(module, 'SAMPLING_ABI', None) != _NATIVE_ABI or
            getattr(module, 'LIMITED_API', None) != _NATIVE_LIMITED_API):
        raise SystemExit('Rebuild with the current module.c sampling ABI marker')
    if not callable(getattr(getattr(module, 'InlineSampler', None), 'close', None)):
        raise SystemExit('Rebuild with the current inline sampler implementation')
    dest = ROOT / 'timerit' / source.name
    # Copy then replace: do not truncate an existing loaded shared object.
    temp = dest.with_suffix(dest.suffix + '.tmp')
    shutil.copy2(source, temp)
    temp.replace(dest)
    print('Installed:', dest)
    print('Use a fresh interpreter to load the extension.')


if __name__ == '__main__':
    main()
