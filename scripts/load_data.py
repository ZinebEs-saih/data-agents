"""Load the Olist CSV files from data/ into PostgreSQL."""
import re
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DB_URL = "postgresql+psycopg://admin:admin_dev@127.0.0.1:15432/olist"


def table_name(path: Path) -> str:
    # olist_order_items_dataset.csv -> order_items
    return path.stem.removeprefix("olist_").removesuffix("_dataset")


def main() -> None:
    files = sorted(DATA_DIR.glob("*.csv"))
    if not files:
        raise SystemExit(f"No CSV files found in {DATA_DIR}")

    engine = create_engine(DB_URL)
    for path in files:
        header = pd.read_csv(path, nrows=0, encoding="utf-8-sig").columns
        # Zip codes stay as text so leading zeros are not lost
        text_cols = {c: str for c in header if "zip_code" in c}
        date_cols = [c for c in header if re.search(r"date|timestamp|_at$", c)]
        df = pd.read_csv(path, dtype=text_cols, parse_dates=date_cols, encoding="utf-8-sig")
        name = table_name(path)
        df.to_sql(name, engine, if_exists="replace", index=False, chunksize=10_000)
        print(f"{name:35s} {len(df):>9,} rows")


if __name__ == "__main__":
    main()

