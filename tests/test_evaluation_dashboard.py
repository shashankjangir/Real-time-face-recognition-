"""Independent accuracy is recomputed from labels and exposed without personal data."""
import importlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from src import config
from src.evaluation import evaluation_summary


class EvaluationDashboardTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(config, 'REPORTS_DIR', Path(directory)))
        self.path = Path(directory) / 'evaluation.json'
        self.report = dict(schema_version=2, mode='labelled_images',
            generated_at_utc='2026-10-24T00:00:00+00:00',
            environment={'threshold': config.RECOGNITION_THRESHOLD},
            accuracy=1.0, predictions=[
                dict(expected='Alice', predicted='Alice', valid_capture=True, image='/private/alice.jpg'),
                dict(expected='Alice', predicted='Unknown', valid_capture=True),
                dict(expected='Unknown', predicted='Alice', valid_capture=True),
                dict(expected='Unknown', predicted=None, valid_capture=False)])

    def write_report(self):
        self.path.write_text(json.dumps(self.report), encoding='utf-8')

    def test_rates_recomputed_not_trusted(self):
        self.write_report()
        result = evaluation_summary()
        self.assertEqual(result['accuracy'], .25)
        self.assertEqual(result['known_identity_accuracy'], .5)
        self.assertEqual(result['false_acceptance_rate'], .5)
        self.assertEqual(result['false_rejection_rate'], .5)
        self.assertEqual(result['invalid_captures'], 1)

    def test_public_endpoint_no_camera_or_identity_leak(self):
        self.write_report()
        web = importlib.import_module('src.app')
        with patch.object(web, 'initialize_pipeline') as initialize:
            response = web.app.test_client().get('/api/evaluation')
        self.assertEqual(response.status_code, 200)
        initialize.assert_not_called()
        self.assertNotIn('Alice', response.get_data(as_text=True))
        self.assertNotIn('/private', response.get_data(as_text=True))

    def test_missing_invalid_and_camera_reports_are_unavailable(self):
        self.assertIsNone(evaluation_summary()['accuracy'])
        self.path.write_text('{broken', encoding='utf-8')
        self.assertEqual(evaluation_summary()['status'], 'unavailable')
        self.report['mode'] = 'pi'
        self.write_report()
        self.assertIsNone(evaluation_summary()['accuracy'])

    def test_changed_threshold_is_reported(self):
        self.write_report()
        with patch.object(config, 'RECOGNITION_THRESHOLD', .5):
            self.assertFalse(evaluation_summary()['threshold_matches'])

    def test_report_refresh_and_bad_labels(self):
        self.write_report()
        self.assertEqual(evaluation_summary()['accuracy'], .25)
        self.report['predictions'][1]['predicted'] = 'Alice'
        self.write_report()
        self.assertEqual(evaluation_summary()['accuracy'], .5)
        self.report['predictions'][0]['valid_capture'] = 'true'
        self.write_report()
        self.assertIsNone(evaluation_summary()['accuracy'])
