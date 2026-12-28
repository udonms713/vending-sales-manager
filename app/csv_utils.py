import csv
from io import StringIO
from typing import Any


PRODUCT_MASTER_CSV_COLUMNS: tuple[str, ...] = (
    "product_id",
    "code",
    "name",
    "category",
    "price",
    "cost",
    "is_active",
)


def write_csv(columns: tuple[str, ...], rows: list[dict[str, Any]]) -> str:
    output = StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({column: "" if row.get(column) is None else row.get(column) for column in columns})
    return output.getvalue()


