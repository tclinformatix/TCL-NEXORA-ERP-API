"""Compare a test run with the tests already known to fail.

    python manage.py test $(python tests/run_labels.py) --noinput 2>&1 | tee test.log
    python tests/check_baseline.py test.log            # exit 1 on a failure not in the list
    python tests/check_baseline.py test.log --update   # rewrite the list

tests/baseline_failures.txt should only ever get shorter.
"""
import pathlib
import re
import sys

BASELINE = pathlib.Path(__file__).with_name('baseline_failures.txt')

log = pathlib.Path(sys.argv[1]).read_text(errors='replace')
ran = re.search(r'^Ran (\d+) tests?', log, re.M)
if not ran:
    sys.exit('The test run did not finish: no "Ran N tests" line.')
# "FAIL: test_x (pkg.module.Class.test_x) [subtest]" -> pkg.module.Class.test_x
failed = set(re.findall(r'^(?:FAIL|ERROR): \S+ \(([^)]+)\)', log, re.M))

if '--update' in sys.argv:
    BASELINE.write_text(''.join(f'{t}\n' for t in sorted(failed)))
    print(f'{len(failed)} known failures written.')
    sys.exit()

known = set(BASELINE.read_text().split())
new = sorted(failed - known)
fixed = sorted(known - failed)
print(f'{ran.group(1)} tests, {len(failed)} failed, {len(known)} known to fail.')
if fixed:
    print(f'\n{len(fixed)} known failures did not fail. If they pass now, take them off the list:')
    print('\n'.join(f'  {t}' for t in fixed))
if new:
    print(f'\n{len(new)} NEW failures:')
    print('\n'.join(f'  {t}' for t in new))
    sys.exit(1)
