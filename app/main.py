from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, status
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Product, Sale
from app.schemas import (
    HealthResponse,
    SalesInsightResponse,
    TopProductResponse,
)
from app.services.sales_insights import (
    InvalidQuestionError,
    InvalidSQLGenerationError,
    SalesInsightsService,
)


sales_insights_service: SalesInsightsService | None = None


@asynccontextmanager
async def lifespan(_: FastAPI):
    global sales_insights_service

    sales_insights_service = SalesInsightsService()
    yield
    sales_insights_service = None


app = FastAPI(
    title="Sales Insights API",
    description="API para consulta de insights de vendas.",
    version="1.0.0",
    lifespan=lifespan,
)


DatabaseDependency = Annotated[Session, Depends(get_db)]


@app.get(
    "/health",
    response_model=HealthResponse,
    tags=["Health"],
)
def health_check(db: DatabaseDependency) -> HealthResponse:
    try:
        db.execute(text("SELECT 1"))
        return HealthResponse(status="ok")

    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Banco de dados indisponível.",
        ) from exc


@app.get(
    "/sales-insights",
    response_model=SalesInsightResponse,
    tags=["Sales"],
)
def get_sales_insights(
    db: DatabaseDependency,
    question: Annotated[
        str,
        Query(
            min_length=5,
            max_length=500,
            description="Pergunta sobre os dados de vendas.",
            examples=["Qual foi o produto mais vendido na última semana?"],
        ),
    ],
) -> SalesInsightResponse:
    if sales_insights_service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Serviço de IA indisponível.",
        )

    try:
        result = sales_insights_service.answer_question(
            question=question,
            db=db,
        )

        return SalesInsightResponse(**result)

    except InvalidQuestionError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    except InvalidSQLGenerationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


@app.get(
    "/top-products",
    response_model=list[TopProductResponse],
    tags=["Sales"],
)
def get_top_products(
    db: DatabaseDependency,
) -> list[TopProductResponse]:
    reference_date = select(
        func.max(Sale.sale_date)
    ).scalar_subquery()

    start_date = reference_date - text("INTERVAL '1 month'")

    query = (
        select(
            Product.id.label("product_id"),
            Product.sku,
            Product.name.label("product_name"),
            Product.category,
            func.sum(Sale.quantity).label("units_sold"),
            func.sum(Sale.total_amount).label("revenue"),
        )
        .join(Sale, Sale.product_id == Product.id)
        .where(
            Sale.sale_date > start_date,
            Sale.sale_date <= reference_date,
        )
        .group_by(
            Product.id,
            Product.sku,
            Product.name,
            Product.category,
        )
        .order_by(
            func.sum(Sale.quantity).desc(),
            func.sum(Sale.total_amount).desc(),
        )
        .limit(5)
    )

    try:
        result = db.execute(query).mappings().all()

        return [
            TopProductResponse(**dict(row))
            for row in result
        ]

    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Não foi possível consultar os produtos mais vendidos.",
        ) from exc