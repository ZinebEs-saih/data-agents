"""Step 3: a first SQL agent. Question in French -> SQL -> check -> run."""
import os
import re
import sys
from typing import TypedDict

import psycopg
import sqlglot
from dotenv import load_dotenv
from langgraph.graph import END, START, StateGraph
from openai import OpenAI
from sqlglot import exp

load_dotenv()
DB_URL = "postgresql://reader:reader_dev@127.0.0.1:15432/olist"
MODEL = "openai/gpt-oss-120b"
llm = OpenAI(base_url="https://api.groq.com/openai/v1", api_key=os.environ["GROQ_API_KEY"])

# Business definitions: the model must not guess them
RULES = (
    "- An order is late only if order_delivered_customer_date::date > "
    "order_estimated_delivery_date::date (compare dates, not times).\n"
    "- When comparing groups, always include the count of rows in each group.\n"
    "- Amounts are in Brazilian reais (R$), never euros.\n"
    "- When analysing review scores, keep only orders with order_status = 'delivered', "
    "and count distinct orders.\n"
    "- When ranking groups, keep only groups with at least 100 orders and show the count.\n"
    "- Return shares as percentages (0 to 100), rounded to 2 decimals.\n"
    "- PostgreSQL: cast to numeric before rounding, e.g. ROUND((expression)::numeric, 2).\n"
    "- Monthly trends: use delivered orders only, by order_purchase_timestamp, from 2017-01-01 "
    "to 2018-08-31 (other months are incomplete). The data contains nothing after 2018.\n"
    "- Sales (chiffre d'affaires) = SUM(order_items.price + order_items.freight_value), delivery fees included."
)


class State(TypedDict):
    question: str
    schema: str
    sql: str
    error: str
    attempts: int
    rows: str
    report: str


def read_schema() -> str:
    query = """SELECT table_name, string_agg(column_name || ' ' || data_type, ', ' ORDER BY ordinal_position)
               FROM information_schema.columns WHERE table_schema = 'public' GROUP BY table_name"""
    with psycopg.connect(DB_URL) as conn:
        return "\n".join(f"{t}({cols})" for t, cols in conn.execute(query))


def write_sql(state: State):
    prompt = (
        "You write PostgreSQL. Reply with ONE SELECT query only, no explanation.\n"
        f"Tables:\n{state['schema']}\n\nBusiness rules:\n{RULES}\n\nQuestion: {state['question']}"
    )
    if state["error"]:
        prompt += f"\n\nYour previous query:\n{state['sql']}\nfailed with: {state['error']}\nFix it."
    answer = llm.chat.completions.create(model=MODEL, messages=[{"role": "user", "content": prompt}])
    text = answer.choices[0].message.content or ""
    sql = re.sub(r"^```(?:sql)?|```$", "", text.strip()).strip()
    return {"sql": sql, "attempts": state["attempts"] + 1}


def run_sql(state: State):
    """Check that the query only reads, then execute it."""
    try:
        statements = sqlglot.parse(state["sql"], read="postgres")
        if len(statements) != 1 or not isinstance(statements[0], exp.Query):
            return {"error": "Only one SELECT query is allowed"}
        with psycopg.connect(DB_URL) as conn:
            cur = conn.execute(state["sql"])
            lines = [" | ".join(col.name for col in cur.description)]
            lines += [" | ".join(str(v) for v in row) for row in cur.fetchmany(100)]
        return {"rows": "\n".join(lines), "error": ""}
    except (sqlglot.errors.SqlglotError, psycopg.Error) as e:
        return {"error": str(e)}


def write_answer(state: State):
    """Explain the result in French, using only the query and its rows."""
    prompt = (
        "Tu es analyste data. Réponds en français, en 3 phrases maximum.\n"
        "Utilise uniquement le résultat ci-dessous, sans inventer de chiffres. "
        "Une corrélation ne prouve pas une cause : signale-le. Indique une limite.\n\n"
        f"Question : {state['question']}\nSQL :\n{state['sql']}\nRésultat :\n{state['rows']}"
    )
    answer = llm.chat.completions.create(model=MODEL, messages=[{"role": "user", "content": prompt}])
    return {"report": answer.choices[0].message.content or ""}


def route(state: State):
    if not state["error"]:
        return "write_answer"
    return "write_sql" if state["attempts"] < 3 else END


graph = StateGraph(State)
graph.add_node("write_sql", write_sql)
graph.add_node("run_sql", run_sql)
graph.add_node("write_answer", write_answer)
graph.add_edge(START, "write_sql")
graph.add_edge("write_sql", "run_sql")
graph.add_conditional_edges("run_sql", route)
graph.add_edge("write_answer", END)
agent = graph.compile()

if __name__ == "__main__":
    question = " ".join(sys.argv[1:]) or "Combien de commandes y a-t-il par statut ?"
    result = agent.invoke(
        {"question": question, "schema": read_schema(), "sql": "", "error": "", "attempts": 0, "rows": "", "report": ""}
    )
    print(f"\n--- SQL (attempts: {result['attempts']}) ---\n{result['sql']}")
    print(f"\n--- {'ERROR' if result['error'] else 'RESULT'} ---\n{result['error'] or result['rows']}")
    if result["report"]:
        print(f"\n--- REPONSE ---\n{result['report']}")