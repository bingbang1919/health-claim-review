# Health-Claim Review Pipeline

CS 452 final project. Finds public social media accounts through health-related
hashtags, collects a sample of their posts, and (in later milestones) produces one
report per account for medical professionals to review. Reports point to the exact
sentences and reference passages behind every observation; professionals make the
final judgments.

**Status:** Milestone 1 of 6: database, configuration, synthetic demo data, and
demo discovery + collection.

## Requirements

- Python 3.10 or newer
- Docker Desktop (runs the PostgreSQL database)

## Setup

```bash
cp .env.example .env                 # settings; demo mode needs no API keys
docker compose up -d                 # start PostgreSQL + pgvector on port 5433
python3 -m venv .venv                # create an isolated Python environment
source .venv/bin/activate            # use it in this terminal
pip install -e ".[dev]"              # install this project and its dependencies
```

## Run the demo

```bash
misinfo demo
```

This creates the tables, loads the synthetic claim catalog and references, runs
discovery and collection against `fixtures/demo_posts.json`, and prints statistics.
**Everything in demo mode is synthetic. No real accounts, no network calls, no money.**
Dollar amounts shown in demo mode are simulated using X's real prices, so the budget
logic is exercised exactly as it will be in live mode.

## Commands

| Command | What it does |
|---|---|
| `misinfo demo` | Set up and run the synthetic demo end to end |
| `misinfo init-db` | Create any missing tables (safe to repeat) |
| `misinfo reset-db --yes` | **Delete all data** and recreate empty tables |
| `misinfo load-references` | Load the claim catalog and reference passages |
| `misinfo run --config FILE` | Start a new run from a config file |
| `misinfo resume RUN_ID [--budget-cap N]` | Continue a stopped run or retry failed accounts |
| `misinfo stats RUN_ID` | Print statistics for a run |
| `pytest` | Run the tests (no database needed) |

## Look at the data directly

```bash
docker compose exec db psql -U misinfo -d misinfo
```

Then try `\dt` (list tables), `\d posts` (describe a table), or any SQL query.
See [docs/learning-guide.md](docs/learning-guide.md) for queries worth running.

## Documentation

- [docs/learning-guide.md](docs/learning-guide.md): what each file does and the concepts behind it
- [db/schema.sql](db/schema.sql): the data model, with comments
- [LOG.md](LOG.md): progress and time log
