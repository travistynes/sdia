# Data Ingestion

Scripts for building and validating the SQLite market database (`stocks.sqlite`).

When run from the project root or `ingestion/`, path resolution relative to the script (`Path(__file__).resolve().parent`) keeps test builds isolated in `ingestion/stocks.sqlite` until you promote them to `../stocks.sqlite`.

## 1. Create and Activate the Virtual Environment

Run these commands from the project root (`sdia/`):

```bash
python3 -m venv .venv
source .venv/bin/activate
```

## 2. Install Dependencies

```bash
python -m pip install --upgrade pip
python -m pip install -r ingestion/requirements.txt
```

## 3. Build the Database

Run `build_db.py`

```bash
python ingestion/build_db.py
```

## 4. Validate the Database

Run `validate_db.py` after building to check row counts, schema integrity, duplicates, and date gaps:

```bash
python ingestion/validate_db.py
```

## 5. Promote `stocks.sqlite` to the Project Root (Optional)

Once `ingestion/stocks.sqlite` passes validation and you want to replace the database at the project root:

```bash
# Optional: back up the current root database first
cp stocks.sqlite stocks.sqlite.bak

# Move the validated database to the project root
mv ingestion/stocks.sqlite stocks.sqlite
```

