from sqlalchemy import text
from app.database.db import engine

# Plain ASCII output: Windows consoles (cp1252) can't print emoji, which
# previously made this script report a failure even when the DB was fine.
try:
    with engine.connect() as connection:
        version = connection.execute(text("SELECT version();")).scalar()
except Exception as e:
    print("[FAIL] Database connection failed:")
    print(e)
else:
    print("[OK] Database connected successfully!")
    print(version)
