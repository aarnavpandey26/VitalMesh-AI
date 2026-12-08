"""CLI helper to initialize and deterministically seed the VitalMesh SQLite database."""

import argparse

from app.core.database import Base, SessionLocal, engine
import app.models  # noqa: F401
from app.services.seed import seed_database


def main() -> None:
    parser = argparse.ArgumentParser(description="Initialize and seed VitalMesh AI database.")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Drop & recreate tables and re-seed deterministically from scratch.",
    )
    args = parser.parse_args()

    if args.force:
        Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        summary = seed_database(db, force=args.force)
    print("VitalMesh AI database seed complete:", summary)


if __name__ == "__main__":
    main()
