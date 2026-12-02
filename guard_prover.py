#!/usr/bin/env python3
"""guard-prover: prove a test actually guards something.

For each probe: run the tests unmodified (must pass), check the anchor occurs
exactly once, save the file's exact bytes, mode and mtime, apply the change,
run the tests again, classify the result, then restore the saved bytes and
check the file is byte-identical to before. It never calls git: git checkout,
restore and stash throw away uncommitted fixes.

    guard-prover run probes.json [--json]

Exit 0 only if every probe is RED.
"""
import argparse, atexit, hashlib, json, os, re, shutil, signal, subprocess, sys, tempfile, time
import xml.etree.ElementTree as ET

RED, DECORATIVE, CRASHED, TIMED_OUT = 'RED', 'GREEN - DECORATIVE', 'CRASHED', 'TIMED OUT'
BASELINE_BROKEN = 'BASELINE BROKEN'
ANSI = re.compile(r'\x1b\[[0-9;?]*[ -/]*[@-~]')
CRASH_MARKERS = ('NameError', 'SyntaxError', 'ImportError', 'ModuleNotFoundError', 'IndentationError',
                 'ReferenceError', 'is not defined', 'Cannot find module', 'ERR_MODULE_NOT_FOUND')
COMMENT = {'.py': '# ', '.sh': '# ', '.rb': '# ', '.js': '// ', '.mjs': '// ', '.cjs': '// ', '.ts': '// ',
           '.tsx': '// ', '.mts': '// ', '.go': '// ', '.rs': '// ', '.java': '// ', '.cs': '// ', '.c': '// '}


class RestoreError(Exception):
    pass


def strip_ansi(s):
    return ANSI.sub('', s or '')


# ---------------------------------------------------------------- file safety

class SavedFile:
    """Exact bytes, mode and mtime, in memory and in a backup file next to the original."""

    def __init__(self, path):
        self.path = path
        with open(path, 'rb') as f:
            self.data = f.read()
        st = os.stat(path)
        self.mode = st.st_mode & 0o7777
        self.times = (st.st_atime_ns, st.st_mtime_ns)
        self.sha = hashlib.sha256(self.data).hexdigest()
        self.backup = '%s.guard-prover-backup-%d' % (path, os.getpid())
        with open(self.backup, 'wb') as f:
            f.write(self.data)
        self.restored = False

    def write_back(self):
        with open(self.path, 'wb') as f:
            f.write(self.data)

    def restore(self):
        self.write_back()
        os.chmod(self.path, self.mode)
        os.utime(self.path, ns=self.times)
        with open(self.path, 'rb') as f:
            now = hashlib.sha256(f.read()).hexdigest()
        if now != self.sha:
            raise RestoreError('RESTORE FAILED: %s is not byte-identical to the original (sha256 %s, expected %s). '
                               'The original is in %s' % (self.path, now, self.sha, self.backup))
        self.restored = True
        os.remove(self.backup)


_active = []
_children = []


def _emergency_restore(signum=None, frame=None):
    for proc in list(_children):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    for saved in list(_active):
        if not saved.restored:
            try:
                saved.restore()
                print('guard-prover: interrupted; restored %s' % saved.path, file=sys.stderr)
            except Exception as e:
                print('guard-prover: %s' % e, file=sys.stderr)
    if signum is not None:
        sys.exit(128 + signum)


def install_handlers():
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, _emergency_restore)
    atexit.register(_emergency_restore)


# ---------------------------------------------------------------- probe edits

def apply_change(text, probe, path):
    anchor = probe['anchor']
    action = probe.get('action')
    if 'replacement' in probe:
        return text.replace(anchor, probe['replacement'], 1)
    lines = text.split('\n')
    idx = next(i for i, l in enumerate(lines) if anchor in l)
    if action == 'delete-line':
        del lines[idx]
    elif action == 'comment-out':
        ext = os.path.splitext(path)[1]
        if ext not in COMMENT:
            raise ValueError('comment-out: no comment syntax known for %s files' % ext)
        indent = re.match(r'\s*', lines[idx]).group(0)
        lines[idx] = indent + COMMENT[ext] + lines[idx][len(indent):]
    elif action in ('force-true', 'force-false'):
        ext = os.path.splitext(path)[1]
        word = {'force-true': 'True', 'force-false': 'False'}[action] if ext == '.py' else action.split('-')[1]
        return text.replace(anchor, word, 1)
    else:
        raise ValueError('probe needs "replacement" or action delete-line/comment-out/force-true/force-false')
    return '\n'.join(lines)


# ---------------------------------------------------------------- running tests

def runner_of(argv):
    joined = ' '.join(argv)
    if 'pytest' in joined:
        return 'pytest'
    if 'vitest' in joined:
        return 'vitest'
    if '--test' in argv:
        return 'node'
    return 'exit-code'


def with_junit(argv, runner, junit_path):
    if runner == 'pytest':
        return argv + ['--junitxml=' + junit_path, '-p', 'no:cacheprovider']
    if runner == 'vitest':
        return argv + ['--reporter=junit', '--outputFile=' + junit_path]
    if runner == 'node':
        i = argv.index('--test')
        return argv[:i + 1] + ['--test-reporter=junit', '--test-reporter-destination=' + junit_path] + argv[i + 1:]
    return argv


def clear_pycache(path):
    d = os.path.join(os.path.dirname(os.path.abspath(path)), '__pycache__')
    stem = os.path.splitext(os.path.basename(path))[0]
    if os.path.isdir(d):
        for f in os.listdir(d):
            if f.startswith(stem + '.') and f.endswith('.pyc'):
                os.remove(os.path.join(d, f))


def parse_junit(path):
    """Return (testcases, failures) where failures is a list of (id, text)."""
    tree = ET.parse(path)
    cases, failures = [], []
    for tc in tree.iter('testcase'):
        cid = (tc.get('classname') + '::' if tc.get('classname') else '') + (tc.get('name') or '')
        cases.append(cid)
        for tag in ('failure', 'error'):
            for el in tc.findall(tag):
                failures.append((cid, (el.get('message') or '') + '\n' + (el.text or '')))
    # pytest reports collection errors as <error> on a testcase, and as errors="N" on the suite
    for suite in tree.iter('testsuite'):
        if int(suite.get('errors') or 0) and not failures:
            failures.append(('(suite)', 'collection error'))
    return cases, failures


def run_tests(probe, target_file):
    argv = list(probe['test_cmd'])
    runner = probe.get('runner') or runner_of(argv)
    tmpdir = tempfile.mkdtemp(prefix='guard-prover-')
    junit = os.path.join(tmpdir, 'junit.xml')
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', NO_COLOR='1', FORCE_COLOR='0')
    env.update(probe.get('env') or {})
    clear_pycache(target_file)
    started = time.monotonic()
    try:
        proc = subprocess.Popen(with_junit(argv, runner, junit), cwd=probe.get('cwd') or None, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        _children.append(proc)
        try:
            out, _ = proc.communicate(timeout=probe.get('timeout_s', 300))
            timed_out = False
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            out, _ = proc.communicate()
            timed_out = True
        finally:
            if proc in _children:
                _children.remove(proc)
        res = {'exit_code': proc.returncode, 'timed_out': timed_out, 'output': strip_ansi(out.decode('utf-8', 'replace')),
               'duration_s': round(time.monotonic() - started, 2), 'runner': runner, 'cases': None, 'failures': []}
        if os.path.exists(junit) and os.path.getsize(junit):
            try:
                res['cases'], res['failures'] = parse_junit(junit)
            except ET.ParseError:
                pass
        return res
    finally:
        clear_pycache(target_file)
        shutil.rmtree(tmpdir, ignore_errors=True)


def classify(res, expect):
    if res['timed_out']:
        return TIMED_OUT, []
    failing = [cid for cid, _ in res['failures']]
    if res['cases'] is None:
        if res['runner'] != 'exit-code':
            return CRASHED, []  # the runner never wrote its report: it died before running tests
        return (DECORATIVE if res['exit_code'] == 0 else RED), []
    if res['exit_code'] == 0 and not res['failures']:
        return DECORATIVE, []
    if not res['cases'] or not res['failures']:
        return CRASHED, failing
    texts = ' '.join(t for _, t in res['failures'])
    if any(m in texts for m in CRASH_MARKERS):
        return CRASHED, failing
    if expect:
        if not all(any(e == f or f.endswith(e) or e in f for f in failing) for e in expect):
            return CRASHED, failing
    return RED, failing


# ---------------------------------------------------------------- one probe

def prove(probe, base_dir):
    # a relative cwd is relative to the probes file, not to wherever guard-prover was started
    probe = dict(probe, cwd=os.path.normpath(os.path.join(base_dir, probe.get('cwd') or '.')))
    path = probe['file'] if os.path.isabs(probe['file']) else os.path.join(probe['cwd'], probe['file'])
    out = {'probe': probe.get('name', probe['file']), 'file': path, 'result': None, 'failing_tests': [], 'duration_s': 0.0}
    baseline = run_tests(probe, path)
    if baseline['timed_out'] or baseline['exit_code'] != 0 or baseline['failures']:
        out['result'] = BASELINE_BROKEN
        out['detail'] = baseline['output'][-2000:]
        return out
    with open(path, 'rb') as f:
        text = f.read().decode('utf-8')
    n = text.count(probe['anchor'])
    if n != 1:
        out['result'] = 'ANCHOR %d MATCHES' % n
        return out
    saved = SavedFile(path)
    _active.append(saved)
    try:
        changed = apply_change(text, probe, path)
        if changed == text:
            out['result'] = CRASHED
            out['detail'] = 'the change left the file identical'
            return out
        with open(path, 'wb') as f:
            f.write(changed.encode('utf-8'))
        res = run_tests(probe, path)
        out['result'], out['failing_tests'] = classify(res, probe.get('expect_failing_tests'))
        out['duration_s'] = res['duration_s']
        if out['result'] != RED:
            out['detail'] = res['output'][-2000:]
    finally:
        saved.restore()  # raises RestoreError loudly if the bytes don't match
        _active.remove(saved)
    return out


def table(rows):
    lines = ['%-40s %-20s %-8s %s' % ('Probe', 'Result', 'Seconds', 'Failing tests'), '-' * 100]
    for r in rows:
        lines.append('%-40s %-20s %-8s %s' % (r['probe'][:40], r['result'], r['duration_s'], ', '.join(r['failing_tests'])[:200]))
    return '\n'.join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(prog='guard-prover')
    sub = ap.add_subparsers(dest='cmd', required=True)
    r = sub.add_parser('run')
    r.add_argument('probes')
    r.add_argument('--json', action='store_true')
    args = ap.parse_args(argv)
    with open(args.probes, encoding='utf-8') as f:
        spec = json.load(f)
    probes = spec['probes'] if isinstance(spec, dict) else spec
    base_dir = os.path.dirname(os.path.abspath(args.probes))
    install_handlers()
    rows = []
    try:
        for p in probes:
            rows.append(prove(p, base_dir))
    except RestoreError as e:
        print('\n!!! ' + str(e) + '\n!!! STOPPING: nothing else will run.', file=sys.stderr)
        return 3
    print(json.dumps(rows, indent=2) if args.json else table(rows))
    return 0 if rows and all(r['result'] == RED for r in rows) else 1


if __name__ == '__main__':
    sys.exit(main())
