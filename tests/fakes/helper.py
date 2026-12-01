import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path


def run(engine):
    d = Path(os.environ['FAKE_DIR'])
    args = sys.argv[1:]
    prompt = (Path(args[args.index('--prompt-file') + 1]).read_text(encoding='utf-8') if '--prompt-file' in args
              else args[args.index('-p') + 1] if '-p' in args else args[-1])
    null = os.fstat(0).st_rdev == os.stat('/dev/null').st_rdev
    row = {
        'argv': args,
        'cwd': os.getcwd(),
        'pid': os.getpid(),
        'pgid': os.getpgid(0),
        'stdin_devnull': null,
        'thinking': os.environ.get('KIMI_MODEL_THINKING_EFFORT'),
        'memory': os.environ.get('GROK_MEMORY'),
        'dsh_home': os.environ.get('DSH_HOME'),
        'dsh_mode': os.environ.get('DSH_PERMISSION_MODE'),
    }
    with (d / (engine + '-calls.jsonl')).open('a', encoding='utf-8') as f:
        f.write(json.dumps(row, ensure_ascii=False) + '\n')
    (d / (engine + '-prompt.txt')).write_text(prompt, encoding='utf-8')

    def read(name, default=None):
        p = d / name
        return p.read_text(encoding='utf-8') if p.exists() else default

    if (d / 'helper_grandchild').exists():
        child = subprocess.Popen([sys.executable, '-c',
                                  'import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)'],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        (d / (engine + '-grandchild.pid')).write_text(str(child.pid), encoding='utf-8')
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    sleep = read(engine + '_sleep', read('helper_sleep'))
    if sleep:
        time.sleep(float(sleep))
    sys.stdout.write(read(engine + '_stdout', read('helper_stdout', engine + ' stdout\n' + ('x' * 320 if engine == 'grok' else ''))))
    sys.stdout.flush()
    sys.stderr.write(read(engine + '_stderr', read('helper_stderr', engine + ' stderr\n')))
    sys.stderr.flush()
    return int(read(engine + '_rc', read('helper_rc', '0')).strip())
