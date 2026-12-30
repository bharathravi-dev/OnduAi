import os

from alembic import context
from sqlalchemy import create_engine

from app.models.tables import Base

URL = os.environ["MIGRATION_DATABASE_URL"]


def run() -> None:
    engine = create_engine(URL)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


run()
