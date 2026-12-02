"""Tests for guard-prover itself. Run: python3 -m unittest discover -s tests -v

Needs: .venv with pytest (python3 -m venv .venv && .venv/bin/pip install pytest),
node on PATH, and fixtures/vitest/node_modules (npm install in fixtures/vitest).
"""
import hashlib, json, os, shutil, signal, subprocess, sys, tempfile, time, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import guard_prover as gp  # noqa: E402

PYTEST = os.path.join(ROOT, '.venv', 'bin', 'pytest')
NODE = shutil.which('node')
VITEST = os.path.join(ROOT, 'fixtures', 'vitest', 'node_modules', '.bin', 'vitest')


def sha(path):
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


class Base(unittest.TestCase):
    fixture = None

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='gp-test-')
        src = os.path.join(ROOT, 'fixtures', self.fixture)
        self.dir = os.path.join(self.tmp, self.fixture)
        shutil.copytree(src, self.dir, symlinks=True, ignore=shutil.ignore_patterns('__pycache__'))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def probe(self, **kw):
        p = dict(cwd=self.dir, timeout_s=120, **kw)
        p.setdefault('test_cmd', self.cmd)
        return p

    def check(self, probe, expected):
        path = os.path.join(self.dir, probe['file'])
        before = sha(path)
        mode_before = os.stat(path).st_mode
        res = gp.prove(probe, self.dir)
        self.assertEqual(res['result'], expected, res)
        self.assertEqual(sha(path), before, 'file not restored byte-identical')
        self.assertEqual(os.stat(path).st_mode, mode_before)
        self.assertFalse([f for f in os.listdir(self.dir) if 'guard-prover-backup' in f], 'backup left behind')
        return res


class PytestRunner(Base):
    fixture = 'py'

    @property
    def cmd(self):
        return [PYTEST, '-q', 'test_mod.py']

    def test_real_guard_is_red(self):
        r = self.check(self.probe(file='mod.py', anchor='    if x < 0:  # guarded by test_clamp_negative\n        return 0\n',
                                  replacement='', expect_failing_tests=['test_clamp_negative']), gp.RED)
        self.assertTrue(any('test_clamp_negative' in t for t in r['failing_tests']))

    def test_decorative_test_is_green(self):
        self.check(self.probe(file='mod.py', anchor='return x * 2', replacement='return x * 3'), gp.DECORATIVE)

    def test_name_error_is_crashed_not_red(self):
        self.check(self.probe(file='mod.py', anchor='        return 0\n', replacement='        return undefined_thing\n'), gp.CRASHED)

    def test_wrong_expected_failure_is_crashed(self):
        self.check(self.probe(file='mod.py', anchor='    if x < 0:  # guarded by test_clamp_negative\n        return 0\n',
                              replacement='', expect_failing_tests=['test_double_runs']), gp.CRASHED)

    def test_anchor_twice_is_refused_and_file_untouched(self):
        self.check(self.probe(file='mod.py', anchor='return', replacement='pass'), 'ANCHOR 4 MATCHES')

    def test_action_force_false(self):
        self.check(self.probe(file='mod.py', anchor='x < 0', action='force-false'), gp.RED)

    def test_action_delete_line_and_comment_out(self):
        self.check(self.probe(file='mod.py', anchor='return 0', action='comment-out'), gp.CRASHED)  # IndentationError
        self.check(self.probe(file='mod.py', anchor='    if x < 0:', action='delete-line'), gp.CRASHED)

    def test_baseline_broken_is_reported(self):
        path = os.path.join(self.dir, 'test_mod.py')
        with open(path, 'a') as f:
            f.write('\ndef test_broken():\n    assert False\n')
        res = gp.prove(self.probe(file='mod.py', anchor='return x * 2', replacement='return x * 3'), self.dir)
        self.assertEqual(res['result'], gp.BASELINE_BROKEN)

    def test_sigterm_mid_run_restores_the_file(self):
        probes = os.path.join(self.tmp, 'probes.json')
        with open(probes, 'w') as f:
            json.dump([self.probe(file='mod.py', anchor='return x * 2', replacement='return x * 3', env={'GP_SLOW': '0'})], f)
        # baseline fast, then a slow probed run: make the edited file sleep instead
        with open(probes) as f:
            p = json.load(f)
        p[0]['replacement'] = 'return x * 3\n\nimport time; time.sleep(30)'
        with open(probes, 'w') as f:
            json.dump(p, f)
        path = os.path.join(self.dir, 'mod.py')
        before = sha(path)
        proc = subprocess.Popen([sys.executable, os.path.join(ROOT, 'guard_prover.py'), 'run', probes],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        deadline = time.time() + 60
        while time.time() < deadline and sha(path) == before:  # wait until the change is applied
            time.sleep(0.2)
        self.assertNotEqual(sha(path), before, 'probe never applied its change')
        time.sleep(1)
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=30)
        self.assertEqual(sha(path), before, 'SIGTERM left the file changed')
        self.assertFalse([f for f in os.listdir(self.dir) if 'guard-prover-backup' in f])

    def test_corrupted_restore_is_caught(self):
        probe = self.probe(file='mod.py', anchor='return x * 2', replacement='return x * 3')
        path = os.path.join(self.dir, 'mod.py')
        bad = lambda self_: open(self_.path, 'wb').write(self_.data + b'# corrupted\n')  # noqa: E731
        with mock.patch.object(gp.SavedFile, 'write_back', bad):
            with self.assertRaises(gp.RestoreError) as cm:
                gp.prove(probe, self.dir)
        self.assertIn('RESTORE FAILED', str(cm.exception))
        backups = [f for f in os.listdir(self.dir) if 'guard-prover-backup' in f]
        self.assertEqual(len(backups), 1, 'the backup must be kept when the restore fails')
        gp._active.clear()

    def test_cli_exit_code(self):
        probes = os.path.join(self.tmp, 'probes.json')
        with open(probes, 'w') as f:
            json.dump([self.probe(file='mod.py', anchor='    if x < 0:  # guarded by test_clamp_negative\n        return 0\n', replacement='')], f)
        r = subprocess.run([sys.executable, os.path.join(ROOT, 'guard_prover.py'), 'run', probes, '--json'], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(r.stdout)[0]['result'], gp.RED)
        with open(probes, 'w') as f:
            json.dump([self.probe(file='mod.py', anchor='return x * 2', replacement='return x * 3')], f)
        r = subprocess.run([sys.executable, os.path.join(ROOT, 'guard_prover.py'), 'run', probes], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)


class NodeTestRunner(Base):
    fixture = 'node'

    @property
    def cmd(self):
        return [NODE, '--test', 'mod.test.mjs']

    def test_red_decorative_crashed_anchor(self):
        self.check(self.probe(file='mod.mjs', anchor='  if (x < 0) return 0; // guarded\n', replacement=''), gp.RED)
        self.check(self.probe(file='mod.mjs', anchor='x * 2', replacement='x * 3'), gp.DECORATIVE)
        self.check(self.probe(file='mod.mjs', anchor='return 0;', replacement='return undefinedThing;'), gp.CRASHED)
        self.check(self.probe(file='mod.mjs', anchor='return', replacement='return'), 'ANCHOR 3 MATCHES')


@unittest.skipUnless(os.path.exists(VITEST), 'run npm install in fixtures/vitest first')
class VitestRunner(Base):
    fixture = 'vitest'

    @property
    def cmd(self):
        return [VITEST, 'run']

    def test_red_decorative_crashed_anchor(self):
        self.check(self.probe(file='mod.js', anchor='  if (x < 0) return 0; // guarded\n', replacement=''), gp.RED)
        self.check(self.probe(file='mod.js', anchor='x * 2', replacement='x * 3'), gp.DECORATIVE)
        self.check(self.probe(file='mod.js', anchor='return 0;', replacement='return undefinedThing;'), gp.CRASHED)
        self.check(self.probe(file='mod.js', anchor='return', replacement='return'), 'ANCHOR 3 MATCHES')


if __name__ == '__main__':
    unittest.main()
