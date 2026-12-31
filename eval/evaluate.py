"""Score the SQL agent on reference questions. Run again to resume after a rate limit."""
import json
import sys
import time
from datetime import date
from decimal import Decimal
from itertools import permutations
from pathlib import Path

import openai
import psycopg

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import agent  # noqa: E402

RESULTS = HERE / "results.json"
PAUSE = 7  # seconds between questions, to respect the per-minute limit


def normalise(value):
    if isinstance(value, (int, float, Decimal)):
        return round(float(value), 2)
    if isinstance(value, date) and value.day == 1:  # date_trunc('month') means the same as 'YYYY-MM'
        return value.strftime("%Y-%m")
    return str(value)


def fetch(sql: str) -> list[tuple]:
    with psycopg.connect(agent.DB_URL) as conn:
        rows = conn.execute(sql).fetchmany(1000)
    return [tuple(normalise(v) for v in r) for r in rows]


def same(expected: list[tuple], got: list[tuple]) -> bool:
    """Same rows, whatever their order and column names. Extra columns are tolerated."""
    if len(expected) != len(got):
        return False
    if not expected:
        return True
    wanted = sorted(map(str, expected))
    return any(sorted(str(tuple(row[i] for i in columns)) for row in got) == wanted
               for columns in permutations(range(len(got[0])), len(expected[0])))


def answer(question: str, schema: str) -> dict:
    """Same SQL steps as the application, without the writer (saves model calls)."""
    state = {"question": question, "schema": schema, "sql": "", "error": "", "attempts": 0, "rows": "", "rules": ""}
    while True:
        state.update(agent.write_sql(state))
        state.update(agent.run_sql(state))
        if not state["error"] or state["attempts"] >= 3:
            return state


def main() -> None:
    questions = json.loads((HERE / "questions.json").read_text(encoding="utf-8"))
    done = json.loads(RESULTS.read_text(encoding="utf-8")) if RESULTS.exists() else {}
    agent.llm = agent.llm.with_options(max_retries=5)
    schema = agent.read_schema()
    for item in questions:
        key = str(item["id"])
        if key in done:
            continue
        start = time.time()
        try:
            state = answer(item["question"], schema)
        except openai.RateLimitError:
            print("Limite Groq atteinte : relancez plus tard, le script reprendra ici.")
            break
        try:
            ok = not state["error"] and same(fetch(item["sql"]), fetch(state["sql"]))
        except psycopg.Error as error:
            print(f"Requête de référence {key} en erreur : {error}")
            break
        done[key] = {"question": item["question"], "correct": ok, "attempts": state["attempts"],
                     "seconds": round(time.time() - start, 1), "sql": state["sql"], "error": state["error"]}
        RESULTS.write_text(json.dumps(done, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{key:>2}/30  {'OK  ' if ok else 'FAUX'}  {item['question']}")
        time.sleep(PAUSE)
    if done:
        values = done.values()
        right = sum(r["correct"] for r in values)
        print(f"\nExactitude : {right}/{len(done)} ({100 * right / len(done):.0f} %)")
        print(f"Essais moyens : {sum(r['attempts'] for r in values) / len(done):.2f}")
        print(f"Temps moyen : {sum(r['seconds'] for r in values) / len(done):.1f} s")


if __name__ == "__main__":
    main()
