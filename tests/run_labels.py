"""Print a test label for every test module git tracks.

Discovery from the top does not work here: an app with both tests.py and tests/ stops it,
and folders without an __init__.py are skipped in silence.
"""
import subprocess

files = subprocess.run(['git', 'ls-files', '-z'], capture_output=True, text=True, check=True).stdout.split('\0')
folders = {f.rsplit('/', 1)[0] for f in files if '/' in f}
for f in files:
    name = f.rsplit('/', 1)[-1]
    if '/' not in f or '/settings/' in f:
        continue
    if name == 'tests.py' and f[:-3] in folders:  # hidden behind the tests/ folder next to it
        continue
    if name == 'tests.py' or (name.startswith('test_') and name.endswith('.py')):
        print(f[:-3].replace('/', '.'))
