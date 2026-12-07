"""JSON encoding that never turns money into binary floats (PRD 6.3): Decimals become fixed 2-dp strings."""
from decimal import Decimal
from typing import Any

from fastapi.encoders import jsonable_encoder


def to_json(obj: Any) -> Any:
    return jsonable_encoder(obj, custom_encoder={Decimal: lambda d: f"{d:.2f}"})
