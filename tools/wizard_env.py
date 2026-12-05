"""Apply four wizard answers from stdin without exposing credentials in arguments."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.init_env import WIZARD_KEYS, initialize


def main():
    try:
        answers = sys.stdin.read().splitlines()
        if len(answers) != len(WIZARD_KEYS):
            raise ValueError('Expected four single-line wizard answers')
        initialize(Path.cwd(), dict(zip(WIZARD_KEYS, answers)))
    except (OSError, ValueError) as error:
        print(f'Wizard setup failed: {error}', file=sys.stderr)
        return 1
    print('.env saved; existing settings preserved.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
