from pydantic import BaseModel


class PaymentResponse(BaseModel):
    price: int
    invoice_deadline: str
    created_at: str


class PaymentsResponse(BaseModel):
    payments: list[PaymentResponse]
    count: int
