"""Publish aggregate independent-test results without exposing image paths or names."""
import json
import math
from datetime import datetime
from pathlib import Path

from . import config


def evaluation_summary():
    path = Path(config.REPORTS_DIR) / 'evaluation.json'
    unavailable = dict(status='unavailable', accuracy=None,
                       message='Run the labelled-image evaluation to measure accuracy.')
    if not path.is_file():
        return unavailable
    try:
        if path.stat().st_size > 10 * 1024 * 1024:
            raise ValueError('Evaluation report exceeds 10 MB.')
        report = json.loads(path.read_text(encoding='utf-8'))
        if report.get('schema_version') != 2 or report.get('mode') != 'labelled_images':
            raise ValueError('An independent labelled-image report is required, not a camera timing report.')
        rows = report['predictions']
        if not isinstance(rows, list) or not rows:
            raise ValueError('The report has no labelled test captures.')
        checked = []
        for row in rows:
            expected, predicted, valid = row['expected'], row['predicted'], row['valid_capture']
            if not isinstance(expected, str) or not expected or type(valid) is not bool:
                raise ValueError('Invalid test labels or capture validity.')
            if valid and (not isinstance(predicted, str) or not predicted):
                raise ValueError('Valid captures must have a predicted identity.')
            checked.append(dict(expected=expected, predicted=predicted, valid_capture=valid,
                                correct=valid and expected == predicted))
        known = {r['expected'] for r in checked if r['expected'] != 'Unknown'}
        if not known or not any(r['expected'] == 'Unknown' for r in checked):
            raise ValueError('Include both known-person and Unknown test captures.')
        threshold = report['environment']['threshold']
        if type(threshold) not in (int, float) or not math.isfinite(threshold) or not 0 <= threshold <= 2:
            raise ValueError('Invalid evaluation matching threshold.')
        generated = report['generated_at_utc']
        if datetime.fromisoformat(generated.replace('Z', '+00:00')).tzinfo is None:
            raise ValueError('The evaluation date must include a timezone.')
        from .benchmark import summarize_predictions
        result = summarize_predictions(checked, len(known))
        result.update(status='success', scope='Independent labelled images; separate test gallery, not live accuracy.',
                      generated_at_utc=generated, threshold=threshold,
                      threshold_matches=math.isclose(threshold, config.RECOGNITION_THRESHOLD),
                      correct_captures=sum(r['correct'] for r in checked))
        return result
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return dict(unavailable, message='Evaluation report is invalid or incomplete. Run the image evaluation again.')
