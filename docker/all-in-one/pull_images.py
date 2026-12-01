"""Bounded, serialized appliance pulls; never continue with missing images."""
import os
import subprocess
import sys
import time

TRANSIENT_ERRORS = (
    'toomanyrequests', 'too many requests', '429', 'timeout', 'timed out',
    'connection reset', 'temporary failure', 'service unavailable', 'bad gateway',
)


def pull_images(services, run=None, sleep=None):
    run = run or subprocess.run
    sleep = sleep or time.sleep
    env = dict(os.environ, COMPOSE_PARALLEL_LIMIT='1')
    command = ['docker', 'compose', 'pull', '--ignore-buildable', *services]
    for attempt in range(4):
        try:
            result = run(command, env=env, capture_output=True, text=True, timeout=180)
            output = (result.stdout or '') + (result.stderr or '')
            if result.returncode == 0:
                print('Image downloads complete.', flush=True)
                return True
            transient = any(error in output.lower() for error in TRANSIENT_ERRORS)
            print(output[-4000:], flush=True)
        except subprocess.TimeoutExpired:
            transient = True
            print('Image download attempt timed out.', flush=True)
        if not transient or attempt == 3:
            print('Image downloads failed; service startup has stopped. Retry after resolving registry/network access.', flush=True)
            return False
        delay = 15 * (2 ** attempt)
        print(f'Temporary registry/network failure; retrying in {delay}s ({attempt + 2}/4).', flush=True)
        sleep(delay)
    return False


if __name__ == '__main__':
    raise SystemExit(0 if pull_images(sys.argv[1:]) else 1)
