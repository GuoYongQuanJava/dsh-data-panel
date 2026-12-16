"""Local extension points for the Dash UI. See AGENT_INTEGRATION.md."""

APP_NAME = "实验数据辅助分析"


def welcome_content():
    """Components below the file picker on the empty page."""
    return []


def report_content():
    """Components between the summary cards and the report charts."""
    return []


def register(app, current):
    """Register callbacks or local routes once, before the first request.

    current(session) returns a shared report or None. Treat reports as read-only.
    """
