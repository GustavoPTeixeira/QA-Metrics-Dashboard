import argparse
import os
from datetime import datetime, timezone
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
import app.db.models  # Garante que os modelos estão registrados
from app.db.migrate import upgrade_database
from app.db.models import Issue
from app.seeds.generator import seed_database
from app.seeds.golden_dataset import (
    GOLDEN_EXPECTATIONS_DEFECTS,
    GOLDEN_EXPECTATIONS_TESTS,
)
def run_cli():
    parser = argparse.ArgumentParser(description="Seed QA Metrics Database with Golden Dataset")
    default_url = os.getenv("DATABASE_URL", "sqlite:///qa_metrics.db")
    parser.add_argument(
        "--db-url",
        default=default_url,
        help=f"Database URL (default: DATABASE_URL or {default_url})",
    )
    parser.add_argument("--seed", type=int, default=42, help="Random seed (default: 42)")
    parser.add_argument(
        "--if-empty",
        action="store_true",
        help="Only seed when the database has no tickets (safe to run on every start)",
    )
    args = parser.parse_args()
    print(f"Connecting to database: {args.db_url}")
    # Schema sempre via migrations, para bancos existentes receberem as colunas novas
    upgrade_database(args.db_url)
    engine = create_engine(args.db_url)
    with Session(engine) as session:
        if args.if_empty and session.query(Issue).first() is not None:
            print("Database already has tickets; skipping demo seed.")
            return
        print(f"Seeding database with deterministic seed={args.seed}...")
        # Ancora o dataset no "agora" para a janela padrão de 60 dias do dashboard ter dados
        seed_database(session, seed=args.seed, base_date=datetime.now(timezone.utc))
        print("Done! Database successfully populated.")
        print(f"- Total Issues: {GOLDEN_EXPECTATIONS_DEFECTS.total_issues}")
        print(f"- Total Test Runs: {GOLDEN_EXPECTATIONS_TESTS.total_runs}")
        print(f"- Total Test Cases: {GOLDEN_EXPECTATIONS_TESTS.total_executed_tests}")
if __name__ == "__main__":
    run_cli()
