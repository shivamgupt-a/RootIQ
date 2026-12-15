"""Summarize recurring RE2 log messages without carrying text into evidence."""

import hashlib
import re

import pandas as pd
from pandas.api.types import is_integer_dtype

LOG_COLUMNS = ["timestamp", "container_name", "message"]
VARIABLE = re.compile(
    r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b"
    r"|\b(?:\d{1,3}\.){3}\d{1,3}\b"
    r"|\b(?:0x[0-9a-f]+|[0-9a-f]{16,})\b"
    r"|(?<!\w)[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?(?!\w)",
    re.IGNORECASE,
)


def log_template_id(message: str) -> str:
    normal = " ".join(VARIABLE.sub("<value>", message).split())
    return hashlib.sha256(normal.encode("utf-8")).hexdigest()


def normalize_logs(frame: pd.DataFrame) -> pd.DataFrame:
    """Project epoch seconds, service and template fingerprints from a known schema."""
    logs = frame[LOG_COLUMNS]
    if logs.isna().any().any() or not is_integer_dtype(logs.timestamp):
        raise ValueError("RE2 logs require observed service, text and integer epoch seconds.")
    if logs.container_name.str.strip().eq("").any():
        raise ValueError("Log service names must be nonempty.")
    templates = {value: log_template_id(value) for value in logs.message.unique()}
    return pd.DataFrame(
        {
            "time": pd.to_datetime(logs.timestamp, unit="s", utc=True),
            "service": logs.container_name,
            "template_id": logs.message.map(templates),
        }
    )
