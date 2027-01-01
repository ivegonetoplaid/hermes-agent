# Reads the same files through Hermes's real read_file on whichever backend TERMINAL_ENV selects.
#   probe.py make <dir>                 write the test files
#   probe.py read <dir as backend sees it> <out.json>
#   probe.py compare <main.json> <patched.json>
import json, os, sys
OSC = b'\x1b]8;;http://e.x\x1b\\'; BOM = b'\xef\xbb\xbf'
# name: (bytes, {line: expected length or None}, read arguments)
CASES = {
    'at-cap': (b'x' * 2000 + b'\nend\n', {}, {}),
    'over-cap': (b'x' * 2001 + b'\nend\n', {1: 2001}, {}),
    'three-long': (b'a\n' + b'x' * 2945 + b'\nb\n' + b'y' * 3647 + b'\nc\n' + b'z' * 5639 + b'\n', {2: 2945, 4: 3647, 6: 5639}, {}),
    'no-final-newline': (b'a\n' + b'x' * 2500, {2: 2500}, {}),
    'bom': (BOM + b'x' * 2001 + b'\nend\n', {1: 2001}, {}),
    'multibyte': ('é'.encode() * 2001 + b'\nend\n', {1: 2001}, {}),
    'longest-known': (b'x' * 16189 + b'\nend\n', {1: 16189}, {}),
    'huge': (b'a\n' + b'x' * 300000 + b'\nend\n', {2: None}, {}),
    'huge-emoji': ('😀'.encode() * 6000 + b'\nend\n', {1: None}, {}),
    'huge-link': (b'a\n' + OSC + b'x' * 300000 + b'\nend\n', {2: None}, {}),
    'huge-bells': (b'a\n' + b'\x07' * 10 + b'x' * 300000 + b'\nend\n', {2: None}, {}),
    'second-bom': (BOM + b's\n' + BOM + b'x' * 20000 + b'\nend\n', {2: None}, {}),
    'later-page': (b's\n' * 500 + b'x' * 3000 + b'\nend\n', {501: 3000}, {'offset': 499, 'limit': 10}),
    'off-page': (b's\n' * 20 + b'x' * 3000 + b'\nend\n', {}, {'offset': 1, 'limit': 10}),
    'tail': (b's\n' * 50 + b'x' * 3000 + b'\nend\n', {51: 3000}, {'offset': -3}),
    'crlf': (b'a\r\n' + b'x' * 2500 + b'\r\nend\r\n', 'print', {}),  # \r counts on main's readers; reported, not asserted
}
mode = sys.argv[1]
if mode == 'make':
    os.makedirs(sys.argv[2], exist_ok=True)
    for n, (data, _, _) in CASES.items(): open(os.path.join(sys.argv[2], n + '.txt'), 'wb').write(data)
elif mode == 'read':
    from tools.builtin.files.tool import read_file_tool
    import tools.builtin.files.operations as ops
    out = {}; kinds = set(); native = set()
    real = ops.ShellFileOperations._native_read_enabled
    def spy(self):
        r = real(self); kinds.add(type(getattr(self.shell, 'env', self.shell)).__name__); native.add(r); return r
    ops.ShellFileOperations._native_read_enabled = spy
    for n, (_, _, args) in CASES.items():
        out[n] = json.loads(read_file_tool(sys.argv[2].rstrip('/') + f'/{n}.txt', task_id='clipcheck', **args))
    json.dump(out, open(sys.argv[3], 'w'))
    print('read', len(out), 'files; backend class', sorted(kinds), 'native reader', sorted(native), 'platform', sys.platform)
    from terminal_backends.lifecycle import cleanup_all_environments
    cleanup_all_environments()
else:
    base, new = (json.load(open(p)) for p in sys.argv[2:4]); bad = 0
    for n, (_, want, _) in CASES.items():
        b, r = base[n], dict(new[n]); got = r.pop('clipped_lines', None); why = []
        if 'content' not in b: why.append('main did not read it: ' + str(b)[:200])
        if r != b: why.append('other fields changed: ' + str([k for k in set(r) | set(b) if r.get(k) != b.get(k)]))
        if want == 'print': print('   info', n, got)
        elif got != ({str(k): {'shown': 2000, 'length': v} for k, v in want.items()} or None): why.append(f'want {want} got {got}')
        bad += bool(why)
        if why: print('   FAIL', n, why)
    print(f'{len(CASES) - bad} of {len(CASES)} files as expected')
