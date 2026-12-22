from typing import Annotated

from fastapi import APIRouter, Query

from app.api.dependencies import Service
from app.api.types import Identifier, QueryUInt

from .schemas import PaymentsResponse

router = APIRouter(tags=["Payments"])


@router.get("/realty/{id}/payments", response_model=PaymentsResponse)
def get_payments(
    realty_id: Identifier,
    service: Service,
    limit: Annotated[QueryUInt, Query()] = 10,
    offset: Annotated[QueryUInt, Query()] = 0,
) -> PaymentsResponse:
    return PaymentsResponse.model_validate(
        service.get_payments(realty_id, limit, offset)
    )
