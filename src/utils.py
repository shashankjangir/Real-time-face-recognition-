"""
Utilities Module for Real-Time Facial Recognition & Access System
CSV access history.
"""

import csv
import io
from datetime import datetime, timedelta
import logging

from . import config
from .database import get_db_manager, DatabaseManager

logger = logging.getLogger(__name__)


def csv_text(value) -> str:
    """Stop a spreadsheet from running stored text as a formula."""
    value = '' if value is None else str(value)
    return "'" + value if value.lstrip()[:1] in ('=', '+', '-', '@') or value[:1] in ('\t', '\r') else value


class ReportGenerator:
    """
    Dynamic CSV report generator for audit trails, compliance, and attendance logging.
    """

    def __init__(self, db_manager: DatabaseManager = None):
        self.db_manager = db_manager or get_db_manager()

    def generate_access_log_csv(self, start_date: str = None, end_date: str = None,
                                person_name: str = None, status: str = None,
                                min_confidence: float = 0.0) -> str:
        """Return a CSV report filtered by date range and identity; nothing is saved to disk."""
        if not start_date:
            start_date = (datetime.now() - timedelta(days=7)).isoformat()
        if not end_date:
            end_date = datetime.now().isoformat()

        logs = self.db_manager.get_logs_by_date_range(
            start_date=start_date,
            end_date=end_date,
            name=person_name,
            status=status,
            min_confidence=min_confidence
        )

        buffer = io.StringIO()
        writer = csv.writer(buffer, delimiter=config.CSV_DELIMITER)

        # Header metadata block
        writer.writerow(["# REAL-TIME FACIAL RECOGNITION ACCESS SYSTEM - TRANSACTION AUDIT REPORT"])
        writer.writerow(["# Generated At", datetime.now().strftime(config.CSV_DATE_FORMAT)])
        writer.writerow(["# Date Filter", f"{start_date} to {end_date}"])
        writer.writerow(["# Person Filter", csv_text(person_name) or "ALL"])
        writer.writerow(["# Records Found", len(logs)])
        writer.writerow([])  # blank line separator

        # Column headers
        writer.writerow(["Timestamp", "Person Name", "Status", "Confidence", "Match Distance", "Identity ID", "Detection Model", "Decision", "Reason", "Action Outcome", "Action Detail", "Roll Number"])

        # Data rows
        for item in logs:
            writer.writerow([
                item.get('timestamp', ''),
                csv_text(item.get('name', 'Unknown')),
                item.get('status', 'unknown'),
                f"{float(item.get('confidence') or 0.0):.3f}",
                f"{float(item.get('match_distance') or 0.0):.3f}",
                item.get('identity_id', '') or '',
                item.get('detection_model', ''),
                item.get('decision', ''), item.get('reason', ''),
                item.get('action_outcome', ''), csv_text(item.get('action_detail')),
                item.get('roll_number') or ''
            ])

        logger.info("Generated CSV report with %d records.", len(logs))
        return buffer.getvalue()
