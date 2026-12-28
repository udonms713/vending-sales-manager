"""Canonical storage text for timezone-aware confirmation timestamps."""
from datetime import datetime, timezone


SALES_DATE_LABELS = {
    "previous": "前回売上確認日時",
    "current": "今回売上確認日時",
    "generic": "売上確認日時",
}


def utc_text(value: datetime, *, naive_error=ValueError,
             naive_message=f"{SALES_DATE_LABELS['generic']}にはタイムゾーンを指定してください。") -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise naive_error(naive_message)
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")
