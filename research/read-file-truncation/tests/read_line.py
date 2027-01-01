import os, tempfile
work = tempfile.TemporaryDirectory()
os.environ['HERMES_HOME'] = work.name + '/state'
os.environ['HOME'] = work.name
from tools.builtin.files import tool as t
import time, json, pathlib
os.environ['HERMES_NATIVE_FILE_READ'] = '1'
p = pathlib.Path(work.name + '/a.txt')
unit = 'Wait until the damper proves open. '
for n in [250, 2000, 2001, 2957, 95000, 1048576, 1048577]:
    text = (unit * (1 + n // len(unit)))[:n]
    p.write_text(text)
    task = 'case' + str(n)
    a = time.perf_counter()
    raw = t.read_file_tool(str(p), 1, 1, task)
    b = time.perf_counter()
    d = json.loads(raw)
    s = d['content'].split('|', 1)[1].removesuffix(t.CUT_LINE_MARK)
    calls = 1
    extras = []
    times = []
    while 'next_read' in d and calls < 530:
        tic = time.perf_counter()
        more = t.read_file_tool(**d['next_read'], task_id=task)
        times.append(round(1000 * (time.perf_counter() - tic), 3))
        d = json.loads(more)
        s += d['content'].split('|', 1)[1].removesuffix(t.CUT_LINE_MARK)
        calls += 1
        extras.append(more)
    assert text.startswith(s)
    print(json.dumps(dict(n=n, calls=calls, ms=round(1000 * (b - a), 3), times=times, full=s == text, raw=raw, extras=extras[:1])))
