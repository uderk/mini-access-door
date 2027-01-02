"""Alembic's entry point: runs the migrations on the connection that database.migrate() passes in."""

from alembic import context

from door_web.database import Base

context.configure(connection=context.config.attributes["connection"], target_metadata=Base.metadata)
with context.begin_transaction():
    context.run_migrations()
