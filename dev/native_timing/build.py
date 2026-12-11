#!/usr/bin/env python3
"""Build local CPython 3.10 Stable ABI extensions; no pip/Cargo dependencies."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shlex
import shutil
import subprocess
import sys
import sysconfig

HERE = Path(__file__).resolve().parent
BUILD = HERE / 'build'


def run(cmd, **kwargs):
    print(shlex.join(map(str, cmd)), flush=True)
    return subprocess.run(list(map(str, cmd)), check=True, **kwargs)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--backend', choices=['all', 'c', 'cfast', 'rust'], default='all')
    p.add_argument('--opt', choices=['3', 's', 'z'], default='3')
    p.add_argument('--strip', action='store_true', help='Strip debug and local symbols')
    args = p.parse_args()
    if not (sys.platform == 'linux' and platform.python_implementation() == 'CPython'
            and sys.maxsize > 2**32 and not sysconfig.get_config_var('Py_GIL_DISABLED')):
        p.error('initial experiment requires 64-bit Linux, GIL-enabled CPython')
    if platform.machine() not in {'x86_64', 'aarch64'}:
        p.error('initial experiment supports x86_64 and aarch64')
    cc = shlex.split(os.environ.get('CC', 'cc'))
    rustc = os.environ.get('RUSTC', 'rustc')
    if args.backend in {'all', 'rust'} and not shutil.which(rustc):
        p.error('rustc unavailable; use --backend c for C-only experiment')
    BUILD.mkdir(exist_ok=True)
    includes = list(dict.fromkeys([sysconfig.get_path('include'), sysconfig.get_path('platinclude')]))
    inc = ['-I' + x for x in includes]
    suffix = '.abi3.so'
    # CPython prefers version-specific suffixes to abi3. Never benchmark
    # or install a stale full-API extension by accident.
    selected = ('c', 'cfast', 'rust') if args.backend == 'all' else (args.backend,)
    for backend in selected:
        stale = list(BUILD.glob('_timerit_probe_' + backend + '.cpython-*.so'))
        if stale:
            p.error('archive stale full-API binaries outside build/: ' + ', '.join(map(str, stale)))
    common = ['-std=c11', '-DPy_LIMITED_API=0x030A0000', '-Werror=implicit-function-declaration', '-Werror=incompatible-pointer-types', '-fPIC', '-ffunction-sections', '-fdata-sections', '-fvisibility=hidden', '-Wall', '-Wextra', '-DNDEBUG', '-O' + args.opt, *inc]
    manifest = {'python': sys.version, 'platform': sys.platform, 'machine': platform.machine(), 'limited_api': '0x030A0000', 'abi': 'cp310-abi3', 'cc': run([*cc, '--version'], capture_output=True, text=True).stdout, 'opt': args.opt, 'stripped': args.strip, 'common_c_flags': common, 'backends': {}}
    if args.backend in {'all', 'rust'}:
        manifest['rustc'] = run([rustc, '-Vv'], capture_output=True, text=True).stdout
    for backend in selected:
        name = '_timerit_probe_' + backend
        module_obj = BUILD / (backend + '_module.o')
        kernel_obj = BUILD / (backend + '_kernel.o')
        out = BUILD / (name + suffix)
        run([*cc, *common, '-DPROBE_NAME=' + name, '-c', HERE / 'module.c', '-o', module_obj])
        if backend in {'c', 'cfast'}:
            extra = ['-DPROBE_FAST_REFS'] if backend == 'cfast' else []
            run([*cc, *common, *extra, '-c', HERE / 'kernel.c', '-o', kernel_obj])
        else:
            layout_exe = BUILD / 'layout'
            layout_rs = BUILD / 'layout.rs'
            run([*cc, *common, HERE / 'layout.c', '-o', layout_exe])
            layout_rs.write_text(run([layout_exe], capture_output=True, text=True).stdout)
            run([rustc, '--edition=2021', '--crate-type=lib', '--emit=obj',
                 '-C', 'panic=abort', '-C', 'relocation-model=pic', '-C', 'codegen-units=1',
                 '-C', 'opt-level=' + args.opt, HERE / 'kernel.rs', '-o', kernel_obj],
                env={**os.environ, 'TIMERIT_LAYOUT_RS': str(layout_rs)})
        # Export only PyInit; native kernel symbols should be internal to each DSO.
        version_script = BUILD / (backend + '.map')
        version_script.write_text('{ global: PyInit_' + name + '; local: *; };\n')
        run([*cc, '-shared', '-Wl,--gc-sections', '-Wl,--version-script=' + str(version_script),
             '-Wl,-z,relro,-z,now', module_obj, kernel_obj, '-o', out])
        if args.strip:
            run(['strip', '--strip-unneeded', out])
        details = {'path': str(out), 'bytes': out.stat().st_size, 'kernel_object_bytes': kernel_obj.stat().st_size, 'sha256': hashlib.sha256(out.read_bytes()).hexdigest()}
        for tool, argv in [('size', ['size', '-A', out]), ('dependencies', ['readelf', '-d', out]), ('undefined', ['nm', '-D', '--undefined-only', out])]:
            if shutil.which(argv[0]):
                details[tool] = run(argv, capture_output=True, text=True).stdout
        manifest['backends'][backend] = details
        # Keep per-backend build information (including when built separately).
        (BUILD / (backend + '.json')).write_text(json.dumps({**manifest, 'backends': {backend: details}}, indent=2) + '\n')
    (BUILD / 'build.json').write_text(json.dumps(manifest, indent=2) + '\n')


if __name__ == '__main__':
    main()
