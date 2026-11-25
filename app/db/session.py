import os

from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker

# Read from .env / environment (as the .env comment promises), falling back
# to the previous hardcoded default so nothing changes if it isn't set.
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql+asyncpg://localhost/uwsd")

engine = create_async_engine(DATABASE_URL, echo=False, pool_pre_ping=True)

AsyncSessionLocal = sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False
)

async def get_db():
    async with AsyncSessionLocal() as session:
        yield session