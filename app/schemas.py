from decimal import Decimal

from pydantic import BaseModel, Field


class SalesInsightResponse(BaseModel):
    question: str
    answer: str
    generated_sql: str
    rows_found: int


class TopProductResponse(BaseModel):
    product_id: int
    sku: str
    product_name: str
    category: str | None
    units_sold: int
    revenue: Decimal


class HealthResponse(BaseModel):
    status: str = Field(examples=["ok"])