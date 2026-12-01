"""Programmatic Alembic migrations (used on app start and by `python -m app.migrate`)."""

from __future__ import annotations

import sys

from alembic import command
from alembic.config import Config

from app.core.config import BACKEND_DIR, DatabaseSettings


def alembic_config(database_url: str) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))  # configparser escaping
    cfg.attributes["configure_logger"] = False
    return cfg


def upgrade_to_head(database_url: str) -> None:
    command.upgrade(alembic_config(database_url), "head")


if __name__ == "__main__":
    url = sys.argv[1] if len(sys.argv) > 1 else DatabaseSettings().database_url
    upgrade_to_head(url)
    print("database is up to date")
