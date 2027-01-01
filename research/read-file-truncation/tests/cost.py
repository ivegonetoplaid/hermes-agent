"""Compare first follow-up time and peak memory on synthetic prose."""
import os, tempfile
work = tempfile.TemporaryDirectory()
os.environ['HERMES_HOME'] = work.name + '/state'
os.environ['HOME'] = work.name
from tools.builtin.files import tool as t
from agent.redaction.exact_stream import ExactValueStreamScrubber
from agent.redaction.cut import seal, CONTEXT_CHARS
from pathlib import Path
import sys, time, json, resource, hashlib, codecs
case, mode = sys.argv[1:3]
p = Path(work.name + '/story.txt')
unit = 'Turn the fan on only after the damper proves open. '
if case == 'mixed':
    unit += '🌱 中文 é '

def prose(n):
    return (unit * (n // len(unit) + 1))[:n]
size = {'talk': 2957, 'mixed': 95000, 'one': 2 ** 20, 'large': 16 * 2 ** 20, 'many': 5000}[case]
with p.open('w') as f:
    for i in range(0, size, 65536):
        f.write(prose(min(65536, size - i)))
    if case == 'many':
        for _ in range(256):
            f.write('\n' + prose(1023) + '\n' + (prose(1023) + '\n') * 63)
ver = hashlib.file_digest(p.open('rb'), 'sha256').digest()

def hide(s):
    return t.redact_sensitive_text(s, file_read=True)

def read(v):
    h = hashlib.sha256()
    start = time.perf_counter()
    n = 0
    with p.open('rb') as f:
        if mode == 'whole':
            raw = f.read()
            h.update(raw)
            n = len(raw)
            text = raw.decode()
            mid = time.perf_counter()
            view = hide(text)
            out = view[:4000].split('\n')[0]
        else:
            scrub = ExactValueStreamScrubber()
            dec = codecs.getincrementaldecoder('utf8')()
            view = ''
            need = 4000 + CONTEXT_CHARS
            while (b := f.read(65536)):
                h.update(b)
                if len(view) < need:
                    n += len(b)
                    view += scrub.feed(dec.decode(b))
            if len(view) < need:
                view += scrub.feed(dec.decode(b'', True)) + scrub.flush()
            mid = time.perf_counter()
            out = ''.join((hide(seal(view[:i], view[i:i + 2000], view[i + 2000:], hide)) for i in (0, 2000))).split('\n')[0]
    if h.digest() != v:
        return None
    if not out.startswith(prefix):
        return None
    return (out[len(prefix):], n, round(1000 * (mid - start), 3))
a = time.perf_counter()
page = json.loads(t.read_file_tool(str(p), 1, 1))
prefix = page['content'].split('|', 1)[1].removesuffix(t.CUT_LINE_MARK)
assert len(prefix) == 2000
b = time.perf_counter()
result = read(ver)
assert result is not None
piece, n, pre = result
c = time.perf_counter()
rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
assert prefix + piece == p.open().read(min(size, 4000))
with p.open('r+b') as f:
    f.seek(-1, 2)
    f.write(b'!')
assert read(ver) is None
print(json.dumps(dict(case=case, mode=mode, bytes=p.stat().st_size, decoded=n, preview=round(1000 * (b - a), 3), follow=round(1000 * (c - b), 3), before_patterns=pre, peak=rss, piece=piece, changed_refused=True)))
