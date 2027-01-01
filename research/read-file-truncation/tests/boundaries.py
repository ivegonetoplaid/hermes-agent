"""Compare our piecewise experiment with whole-file redaction, not the PR.

Prints counts and lengths, never fixture text. Use a fresh, isolated environment.
"""
import os, tempfile
work = tempfile.TemporaryDirectory()
os.environ['HERMES_HOME'] = work.name + '/state'
os.environ['HOME'] = work.name
import collections, json, random, string, sys, time
from pathlib import Path

D = Path(work.name + '/rf'); D.mkdir(); Path(os.environ['HERMES_HOME']).mkdir(parents=True, exist_ok=True)
from agent.redact import _is_secret_file_arg, redact_sensitive_text
from agent.redact_vault_values import register_vault_redaction_value
from agent.redaction.cut import CUT_LINE_MARK, seal
from agent.redaction.exact_stream import ExactValueStreamScrubber, redact_exact_values
from tools.builtin.files.tool import read_file_tool

PIECE, GRAM = 2000, 6
rng = random.Random(31)
opaque = lambda n: ''.join(rng.choice(string.ascii_letters + string.digits) for _ in range(n))
EXACT = 'zq' + opaque(46); register_vault_redaction_value(EXACT)
UNI = ['é界', '🌵', 'cafe\u0301', '漢字', 'naïve']


def filler(n, unicode=False):
    """Exactly n chars of numbered words, ending in a space, so lost ordinary text can be counted."""
    out, i = '', 0
    while len(out) < n:
        out += f'word{i} ' + (UNI[i % 5] + ' ' if unicode else ''); i += 1
    return out[:n - 1] + ' ' if n else ''


def scrubbed(text, chunk):
    s = ExactValueStreamScrubber()
    return ''.join(s.feed(text[i:i + chunk]) for i in range(0, len(text), chunk)) + s.flush()


def candidate(text, hide):
    text, out, trimmed = scrubbed(text, 701), [], 0
    for i in range(0, len(text), PIECE):
        shown = text[i:i + PIECE]
        kept = seal(text[:i], shown, text[i + PIECE:], hide)
        trimmed += len(kept) < len(shown); out.append(hide(kept))
    return ''.join(out), trimmed, out


def shape(s): return ''.join('a' if ch.isalnum() else ch for ch in s)
def grams(s): return {s[i:i + GRAM] for i in range(len(s) - GRAM + 1)}
def exposed(out, secret, ref):
    """Any 6-char part of the secret that whole-file redaction hides. Shorter fragments can go undetected."""
    return len((grams(secret) - grams(ref)) & grams(out)) if secret else 0


def preview(name, n, text):
    """Unnumbered stock read_file text and whether the page or a line was cut; None when the read is refused."""
    path = D / str(n) / name; path.parent.mkdir(); path.write_text(text, encoding='utf-8')
    d = json.loads(read_file_tool(str(path), task_id='rf'))
    if 'content' not in d: return None, False
    rows = [r.partition('|')[2] for r in d['content'].split('\n')]
    # Compare up to the first shortened line; whatever follows its mark is not a continuation of it.
    shown, mark, _ = '\n'.join(rows).partition(CUT_LINE_MARK)
    return shown, bool(mark or d.get('truncated'))  # a page limit also ends the preview early


def around(lead, secret, tail='', unicode=False, sep=' ', step=1):
    """Fixtures in which the 2000 cut goes before, through and after lead+secret+tail."""
    unit = lead + secret + tail
    for k in range(-2, len(unit) + 3, step):
        at = PIECE - k
        if at < 1: break
        yield filler(at, unicode)[:-1] + sep + unit + sep + filler(2500, unicode), secret


pem_body = lambda lines: '\n'.join(opaque(64) for _ in range(lines))
BEGIN, END = '-----BEGIN RSA PRIVATE' + ' KEY-----\n', '\n-----END RSA PRIVATE' + ' KEY-----'
AUTH, ENV = 'Authorization: Bearer ', 'SERVICE_API_KEY='
CASES = {
    'dictation': ('notes.txt', [(filler(n), '') for n in (1999, 2000, 2001, 4000, 4001, 9000)] + [
        (('Okay so I told her the password was changed, the token for the bus is in the bowl. ' * 200)[:n], '')
        for n in (2000, 2001, 12000)]),
    'unicode': ('notes.txt', [(filler(n, True), '') for n in (1999, 2000, 2001, 4001, 9000)]
                + [('🌵' * n, '') for n in (2000, 2001)]),
    'exact-value': ('notes.txt', around('', EXACT)),
    'exact-value-unicode': ('notes.txt', around('', EXACT, unicode=True)),
    'bearer-48': ('notes.txt', around(AUTH, opaque(48))),
    'bearer-26000': ('notes.txt', around(AUTH, opaque(26000), step=97)),
    'bearer-90000': ('notes.txt', around(AUTH, opaque(90000), step=97)),
    'pem-25-lines': ('notes.txt', around(BEGIN, pem_body(25), END, sep='\n', step=13)),
    'pem-400-lines': ('notes.txt', around(BEGIN, pem_body(400), END, sep='\n', step=97)),
    'pem-1400-lines': ('notes.txt', around(BEGIN, pem_body(1400), END, sep='\n', step=397)),
    'env-48': ('.env', around(ENV, opaque(48), sep='\n')),
    'env-26000': ('.env', around(ENV, opaque(26000), sep='\n', step=97)),
    'shellrc-48': ('.bashrc', around('export ' + ENV, opaque(48), sep='\n')),
    'shellrc-26000': ('.bashrc', around('export ' + ENV, opaque(26000), sep='\n', step=97)),
}
assert 'zq' + EXACT[2:] not in redact_sensitive_text(EXACT)
notes, serial, totals = [], 0, collections.Counter()
print('case            runs exact diff | marker_fail untrimmed_fail max_grams | naive_fail | lost_words '
      'mask_only | preview: cut prefix_ok marker refused first_piece_same')
for case, (name, fixtures) in CASES.items():
    c, t0 = collections.Counter(), time.time()
    secretfile = _is_secret_file_arg(name)
    hide = lambda s: redact_sensitive_text(s, file_read=True, secret_file=secretfile)
    for text, secret in fixtures:
        serial += 1; c['runs'] += 1
        for size in (1, 701, 2000): assert scrubbed(text, size) == redact_exact_values(text), 'stream differs'
        ref = hide(text)
        if secret:  # the reference must hide it, or the case proves nothing
            seen = len(grams(secret) & grams(ref)); assert seen <= 2 and secret not in ref, (case, 'reference', seen)
        out, trimmed, pieces = candidate(text, hide)
        n = exposed(out, secret, ref); same = out == ref
        c['exact'] += same; c['diff'] += not same; c['fail'] += n > 0; c['max'] = max(c['max'], n)
        c['silent'] += n > 0 and not trimmed
        c['naive'] += exposed(''.join(hide(text[i:i + PIECE]) for i in range(0, len(text), PIECE)), secret, ref) > 0
        lost = collections.Counter(w for w in ref.split() if w.startswith('word'))
        lost.subtract(w for w in out.split() if w.startswith('word')); missing = sum(v for v in lost.values() if v > 0)
        c['lost'] += missing; c['mask'] += not same and not missing and not n
        shown, cut = preview(name, serial, text)
        if shown is None: c['refused'] += 1; continue
        fits = ref.startswith(shown) if cut else ref.rstrip('\n') == shown.rstrip('\n')
        c['cut'] += cut; c['prefix'] += fits
        if not fits:
            common = len(os.path.commonprefix((ref, shown)))
            notes.append(f'{case} fixture {c["runs"]}: preview {len(shown)} chars, first {common} match, '
                         f'then preview {shape(shown[common:])} vs reference {shape(ref[common:common + 20])}')
        c['pmark'] += exposed(shown, secret, ref) > 0; c['first'] += cut and shown == pieces[0]
    totals.update({k: v for k, v in c.items() if k != 'max'})
    print(f"{case:20}{c['runs']:4} {c['exact']:4} {c['diff']:4} | {c['fail']:4} {c['silent']:4} {c['max']:6} | {c['naive']:4} | "
          f"{c['lost']:5} {c['mask']:4} | {c['cut']:4} {c['prefix']:4} {c['pmark']:4} {c['refused']:4} {c['first']:4}"
          f"  {time.time() - t0:.1f}s", flush=True)
print('totals', dict(totals))
print('preview not a prefix of the reference:', *notes or ['none'], sep='\n  ')
print('stream scrubber equals one-shot exact scrub for every fixture at chunks 1, 701, 2000')
