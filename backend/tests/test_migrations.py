from alembic import command

from tests.conftest import alembic_config


def test_migrations_downgrade_and_upgrade_cleanly(engine):
    """Every migration can be rolled back and re-applied (leaves schema at head)."""
    with engine.begin() as conn:
        command.downgrade(alembic_config(conn), "base")
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "head")
