"""ORM-модели.

Импорт обеих моделей здесь обязателен: Alembic и ``Base.metadata.create_all`` видят
только те таблицы, чьи классы были загружены интерпретатором.
"""

from app.models.status_history import TenderStatusHistory
from app.models.tender import Tender

__all__ = ["Tender", "TenderStatusHistory"]
