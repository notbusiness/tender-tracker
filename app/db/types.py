"""Переносимые типы колонок.

Единственная нетривиальная задача здесь — деньги. Хранить сумму контракта во float
нельзя: 0.1 + 0.2 != 0.3, и на суммах тендеров это выливается в реальные расхождения
в отчётности. В PostgreSQL для этого есть NUMERIC(18, 2), но SQLite не имеет
десятичного типа вообще и молча приводит NUMERIC к float.

Решение — variant-тип: на PostgreSQL используется нативный NUMERIC, на SQLite
Decimal сериализуется в строку фиксированной ширины с ведущими нулями. Фиксированная
ширина принципиальна: она делает лексикографический порядок строк совпадающим
с числовым, поэтому ``ORDER BY initial_price`` работает корректно на обоих движках.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import BigInteger, Integer, Numeric, String
from sqlalchemy.types import TypeDecorator

#: Разрядность денежных сумм: до 16 знаков до запятой и ровно 2 после.
MONEY_PRECISION = 18
MONEY_SCALE = 2

#: Ширина строкового представления на SQLite: 16 цифр + точка + 2 знака = 19,
#: округляем вверх до 22 с запасом на ведущие нули.
_SQLITE_MONEY_WIDTH = 22
_QUANT = Decimal("0.01")


class _SqliteMoney(TypeDecorator[Decimal]):
    """Decimal поверх строки фиксированной ширины — для SQLite."""

    impl = String(_SQLITE_MONEY_WIDTH)
    cache_ok = True

    def process_bind_param(
        self, value: Decimal | int | float | None, dialect
    ) -> str | None:  # noqa: ANN001
        if value is None:
            return None
        # Приводим через str(), чтобы случайно переданный float не потерял точность
        # ещё до квантования.
        quantized = Decimal(str(value)).quantize(_QUANT)
        return f"{quantized:0{_SQLITE_MONEY_WIDTH}.{MONEY_SCALE}f}"

    def process_result_value(self, value: str | None, dialect) -> Decimal | None:  # noqa: ANN001
        if value is None:
            return None
        return Decimal(value)


#: Тип для денежных сумм. NUMERIC на PostgreSQL, строка фиксированной ширины на SQLite.
Money = Numeric(MONEY_PRECISION, MONEY_SCALE, asdecimal=True).with_variant(_SqliteMoney(), "sqlite")

#: 64-битный автоинкрементный ключ. SQLite умеет автоинкремент только для INTEGER
#: PRIMARY KEY, поэтому там подменяем тип — на разрядность это не влияет, INTEGER
#: в SQLite и так динамический до 8 байт.
AutoIncrementBigInt = BigInteger().with_variant(Integer(), "sqlite")
