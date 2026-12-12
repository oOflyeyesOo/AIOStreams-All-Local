"""Regression checks verifying unused Postgres superuser credentials are removed."""
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class PostgresAuthTests(unittest.TestCase):
    def test_unused_aio_superuser_is_absent_from_init_and_compose(self):
        for rel_path in (
            'init/postgres/01-init-dbs.sql',
            'init/postgres/init-databases.sh',
            'docker-compose.yml',
            'compose.manager.yml',
        ):
            content = (ROOT / rel_path).read_text(encoding='utf-8')
            self.assertNotIn('aio_local_secret', content, rel_path)
            self.assertNotIn('CREATE USER aio', content, rel_path)


if __name__ == '__main__':
    unittest.main()
