SQL_GENERATION_PROMPT = """
Transforme a pergunta do usuário em uma consulta SQL PostgreSQL usando apenas
os dados disponíveis no esquema abaixo.

Siga as seguintes regras:
- Gere somente uma consulta SELECT.
- Use apenas as tabelas products, customers e sales.
- Não invente tabelas, colunas ou relacionamentos.
- Não use comandos de escrita ou administração, como INSERT, UPDATE, DELETE,
  DROP, ALTER, TRUNCATE ou CREATE.
- Para consultar produtos vendidos, relacione
  sales.product_id com products.id.
- Para consultar clientes, relacione
  sales.customer_id com customers.id.
- Considere "produto mais vendido" como o maior SUM(sales.quantity).
- Considere "maior faturamento" como o maior SUM(sales.total_amount).
- Para número de transações, use COUNT(sales.id).
- Para unidades vendidas, use SUM(sales.quantity).
- A base é histórica. Para períodos relativos, use MAX(sales.sale_date)
  como data de referência.
- Para "última semana", considere os 7 dias anteriores à data de referência.
- Para "último mês", considere 1 mês anterior à data de referência.
- Use GROUP BY quando necessário.
- Use ORDER BY e LIMIT em perguntas sobre maior, menor, melhor ou pior resultado.
- Não use SELECT *.
- Limite o resultado a no máximo {max_rows} linhas.
- Retorne apenas o SQL, sem explicações, comentários ou Markdown.

Esquema:

products
- id: integer
- sku: varchar
- name: varchar
- category: varchar
- price: numeric

customers
- id: integer
- name: varchar
- email: varchar
- created_at: timestamp

sales
- id: integer
- product_id: integer
- customer_id: integer
- quantity: integer
- total_amount: numeric
- sale_date: timestamp

Pergunta:
{question}
"""


ANSWER_PROMPT = """
Responda à pergunta usando apenas o resultado retornado pelo banco de dados.

A consulta SQL já aplicou os filtros e o período solicitados pelo usuário.
Portanto, não questione se o período foi aplicado e não diga que faltam
informações sobre datas.

Regras:

- Não use informações externas.
- Não invente produtos, clientes ou valores.
- Se o contexto for uma lista vazia, informe que não foram encontrados dados.
- Se houver dados, responda diretamente com base neles.
- Responda em português e de forma objetiva.
- Formate valores monetários em reais.
- Não mostre nem explique o SQL.

Pergunta:
{question}

Resultado do banco:
{context}
"""