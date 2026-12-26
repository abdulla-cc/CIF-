"""Create or upgrade the database: python -m cif.db"""

from cif.db import connect, migrate

engine = connect()
migrate(engine)
print(f"Database ready: {engine.url.render_as_string()}")
