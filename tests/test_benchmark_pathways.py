import contextlib
import importlib.util
import io
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('pathway_benchmark', Path(__file__).with_name('benchmark_pathways.py'))
benchmark = importlib.util.module_from_spec(spec)
spec.loader.exec_module(benchmark)


class PathwayReportTests(unittest.TestCase):
    def test_summary_uses_observed_results_and_handles_failed_requests(self):
        results = [
            {'path': 'fixture search', 'status': 'PASS', 'avg_ms': 123.4, 'items': 7},
            {'path': 'unavailable fixture', 'status': 'FAIL', 'avg_ms': 0, 'items': 0},
        ]
        output = io.StringIO()
        with patch.object(benchmark, 'BENCHMARK_RESULTS', results), contextlib.redirect_stdout(output):
            benchmark.print_optimal_topology_analysis()
        self.assertIn('fixture search: 123.4ms; 7 items', output.getvalue())
        self.assertIn('unavailable fixture: failed', output.getvalue())
        self.assertNotIn('~90ms', output.getvalue())

    def test_empty_availability_response_is_not_reported_as_one_result(self):
        with patch.object(benchmark, 'BENCHMARK_RESULTS', []), \
             patch.object(benchmark, 'http_get', return_value=(200, b'[]', 1, 2)), \
             contextlib.redirect_stdout(io.StringIO()):
            benchmark.benchmark_zilean_pathways()
            probe = benchmark.BENCHMARK_RESULTS[-1]
            self.assertEqual(probe['items'], 0)
            self.assertEqual(probe['target'], 'Availability')


if __name__ == '__main__':
    unittest.main()
