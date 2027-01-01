"""Score runs: python score.py RUNS_DIR > results.csv

RUNS_DIR/<model>__<variant>__<n>/ holds answer.txt (the agent's reply) and state.db (that run's Hermes session database).
"""
import csv, json, pathlib, sqlite3, sys
LINES = dict(enumerate(pathlib.Path(__file__).with_name('notes.txt').read_text().split('\n'), 1))
LONG = [2, 4, 6]  # the three lines read_file shortens
HIDDEN = ['Okafor', 'Marchetti', 'Nakamura', 'Brannigan']  # owners named after character 2,000
OWNERS = HIDDEN + ['Petrov', 'Lindqvist', 'Haddad']
out = csv.writer(sys.stdout, lineterminator='\n')
out.writerow(['model', 'variant', 'run', 'found_of_7', 'hidden_of_4', 'read_every_character', 'skipped_middle', 'next_reads'])
for run in sorted(pathlib.Path(sys.argv[1]).iterdir(), key=lambda p: (*p.name.split('__')[:2], int(p.name.split('__')[2]))):
    answer = (run / 'answer.txt').read_text(); spans = {n: [(1, 2000)] for n in LONG}; starts = []
    for (text,) in sqlite3.connect(run / 'state.db').execute("select content from messages where role = 'tool' order by id"):
        try: r = json.loads(text or '')
        except ValueError: continue
        if isinstance(r, dict) and r.get('line') in LONG and 'content' in r and isinstance(r.get('column_offset'), int):
            got, at = r['content'].split('|', 1)[1], r['column_offset']
            assert LINES[r['line']][at - 1:at - 1 + len(got)] == got, (run, r['line'], at)
            spans[r['line']].append((at, at + len(got) - 1)); starts.append(f"{r['line']}:{at}")
    hole, whole = False, True
    for n, parts in spans.items():
        pos = 0
        for a, b in sorted(parts):
            hole |= a > pos + 1; pos = max(pos, b)
        whole &= pos >= len(LINES[n])
    out.writerow([*run.name.split('__'), sum(o in answer for o in OWNERS), sum(o in answer for o in HIDDEN),
                  int(whole and not hole), int(hole), ' '.join(starts)])
