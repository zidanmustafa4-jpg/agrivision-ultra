"""
الاتصال بقاعدة البيانات PostgreSQL باستخدام SQLAlchemy.
"""

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

from app.config import settings

# pool_pre_ping=True يتأكد من صلاحية الاتصال قبل كل استعلام (مفيد مع اتصالات قد تنقطع)
engine = create_engine(
    settings.DATABASE_URL,
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=20,
    echo=False,
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def get_db():
    """
    Dependency تُستخدم في كل راوتر للحصول على جلسة قاعدة بيانات،
    وتُغلق الجلسة تلقائياً بعد انتهاء الطلب.
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
