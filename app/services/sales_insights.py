import json
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import sqlglot
from langchain_core.prompts import ChatPromptTemplate
from langchain_ollama import ChatOllama
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlglot import expressions as exp

from app.database import settings
from app.prompts.sales_prompt import ANSWER_PROMPT, SQL_GENERATION_PROMPT


ALLOWED_TABLES = {"sales", "products", "customers"}

FORBIDDEN_KEYWORDS = {
    "insert",
    "update",
    "delete",
    "drop",
    "alter",
    "truncate",
    "create",
    "grant",
    "revoke",
    "copy",
    "call",
    "execute",
    "merge",
}


class InvalidQuestionError(ValueError):
    pass


class InvalidSQLGenerationError(ValueError):
    pass


class SalesInsightsService:
    def __init__(self) -> None:
        self.llm = ChatOllama(
            model=settings.ollama_model,
            base_url=settings.ollama_base_url,
            temperature=0,
        )

        self.sql_chain = (
            ChatPromptTemplate.from_template(SQL_GENERATION_PROMPT)
            | self.llm
        )

        self.answer_chain = (
            ChatPromptTemplate.from_template(ANSWER_PROMPT)
            | self.llm
        )

    def answer_question(
        self,
        question: str,
        db: Session,
    ) -> dict[str, Any]:
        self._validate_question(question)

        sql_response = self.sql_chain.invoke(
            {
                "question": question,
                "max_rows": settings.max_query_rows,
            }
        )

        generated_sql = self._clean_sql(
            str(sql_response.content)
        )

        try:
            self._validate_sql(generated_sql, question)

        except InvalidSQLGenerationError as exc:
            correction_prompt = f"""
            A consulta SQL abaixo foi rejeitada:

            {generated_sql}

            Motivo da rejeição:
            {exc}

            Corrija a consulta para responder à pergunta:
            {question}

            Regras obrigatórias:

            - Gere somente uma consulta SELECT compatível com PostgreSQL.
            - Use apenas as tabelas sales, products e customers.
            - Não use NOW(), CURRENT_DATE ou CURRENT_TIMESTAMP.
            - Use MAX(sale_date) da tabela sales como data de referência.

            Para "última semana", use obrigatoriamente este filtro:

            s.sale_date > (SELECT MAX(sale_date) FROM sales) - INTERVAL '7 days'
            AND s.sale_date <= (SELECT MAX(sale_date) FROM sales)

            Para "último mês", use obrigatoriamente este filtro:

            s.sale_date > (SELECT MAX(sale_date) FROM sales) - INTERVAL '1 month'
            AND s.sale_date <= (SELECT MAX(sale_date) FROM sales)

            Retorne somente o SQL, sem explicações ou Markdown.
            """

            corrected_response = self.llm.invoke(correction_prompt)

            generated_sql = self._clean_sql(
                str(corrected_response.content)
            )

            self._validate_sql(generated_sql, question)

        rows = self._run_query(db, generated_sql)
        context = self._rows_to_json(rows)

        answer_response = self.answer_chain.invoke(
            {
                "question": question,
                "context": context,
            }
        )

        return {
            "question": question,
            "answer": str(answer_response.content).strip(),
            "generated_sql": generated_sql,
            "rows_found": len(rows),
        }
    
    @staticmethod
    def _validate_question(question: str) -> None:
        question = question.lower().strip()

        if len(question) < 5:
            raise InvalidQuestionError(
                "A pergunta precisa ter pelo menos 5 caracteres."
            )

        sales_terms = {
            "venda",
            "vendas",
            "produto",
            "produtos",
            "cliente",
            "clientes",
            "faturamento",
            "receita",
            "quantidade",
            "categoria",
            "sku",
            "comprou",
            "compras",
            "vendido",
            "vendida",
            "preço",
            "preco",
            "ticket",
        }

        if not any(term in question for term in sales_terms):
            raise InvalidQuestionError(
                "Só posso responder perguntas relacionadas a vendas, "
                "produtos e clientes."
            )

    @staticmethod
    def _clean_sql(raw_sql: str) -> str:
        # O modelo estava devolvendo o SQL dentro de um bloco markdown
        sql = raw_sql.strip()
        sql = re.sub(
            r"^```(?:sql)?\s*",
            "",
            sql,
            flags=re.IGNORECASE,
        )
        sql = re.sub(r"\s*```$", "", sql)

        sql = sql.strip().rstrip(";").strip()

        if not sql:
            raise InvalidSQLGenerationError(
                "O modelo não gerou uma consulta SQL."
            )

        return sql

    @staticmethod
    def _validate_sql(sql: str, question: str) -> None:
        lowered_sql = sql.lower()
        normalized_question = question.lower()

        if "now()" in lowered_sql:
            raise InvalidSQLGenerationError(
                "A consulta não pode utilizar NOW()."
            )

        if "última semana" in normalized_question:
            if "interval '7 days'" not in lowered_sql:
                raise InvalidSQLGenerationError(
                    "A consulta para última semana deve considerar os 7 dias "
                    "anteriores à data máxima de venda."
                )

        if "current_date" in lowered_sql:
            raise InvalidSQLGenerationError(
                "A consulta não pode utilizar CURRENT_DATE."
            )

        if "current_timestamp" in lowered_sql:
            raise InvalidSQLGenerationError(
                "A consulta não pode utilizar CURRENT_TIMESTAMP."
            )

        for keyword in FORBIDDEN_KEYWORDS:
            if re.search(rf"\b{re.escape(keyword)}\b", lowered_sql):
                raise InvalidSQLGenerationError(
                    f"A consulta contém uma operação não permitida: {keyword}."
                )

        try:
            statements = sqlglot.parse(sql, read="postgres")
        except sqlglot.errors.ParseError as exc:
            raise InvalidSQLGenerationError(
                "O modelo gerou uma consulta SQL invalida."
            ) from exc

        if len(statements) != 1:
            raise InvalidSQLGenerationError(
                "A consulta deve conter apenas uma instrução SQL."
            )

        statement = statements[0]

        if not isinstance(statement, (exp.Select, exp.Union)):
            raise InvalidSQLGenerationError(
                "Somente consultas SELECT são permitidas."
            )

        tables = {
            table.name.lower()
            for table in statement.find_all(exp.Table)
        }

        invalid_tables = tables - ALLOWED_TABLES

        if invalid_tables:
            table_names = ", ".join(sorted(invalid_tables))

            raise InvalidSQLGenerationError(
                f"A consulta tentou acessar tabelas não permitidas: "
                f"{table_names}."
            )

        if not tables:
            raise InvalidSQLGenerationError(
                "A consulta precisa buscar informações no banco."
            )

    @staticmethod
    def _run_query(
        db: Session,
        sql: str,
    ) -> list[dict[str, Any]]:
        try:
            # Garantindo que a execução seja somente de leitura
            db.execute(text("SET TRANSACTION READ ONLY"))

            result = db.execute(text(sql))
            rows = [dict(row) for row in result.mappings().all()]

            db.rollback()
            return rows

        except SQLAlchemyError as exc:
            db.rollback()

            raise InvalidSQLGenerationError(
                "Não foi possível executar a consulta gerada."
            ) from exc

    @classmethod
    def _rows_to_json(
        cls,
        rows: list[dict[str, Any]],
    ) -> str:
        serialized_rows = []

        for row in rows:
            serialized_rows.append(
                {
                    key: cls._serialize_value(value)
                    for key, value in row.items()
                }
            )

        return json.dumps(
            serialized_rows,
            ensure_ascii=False,
            indent=2,
        )

    @staticmethod
    def _serialize_value(value: Any) -> Any:
        if isinstance(value, Decimal):
            return float(value)

        if isinstance(value, (datetime, date)):
            return value.isoformat()

        return value