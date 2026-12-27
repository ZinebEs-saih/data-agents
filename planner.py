"""Step 4: plan the analysis, run the SQL agent on each step, write a report."""
import json
import re
import sys
from pathlib import Path

from agent import MODEL, RULES, agent, llm, read_schema


def ask(prompt: str) -> str:
    client = llm.with_options(max_retries=5)  # waits and retries on rate limits
    answer = client.chat.completions.create(model=MODEL, messages=[{"role": "user", "content": prompt}])
    return answer.choices[0].message.content or ""


def make_plan(question: str, schema: str) -> list[str]:
    text = ask(
        "Tu es un planificateur d'analyse de données. Découpe la question en 2 ou 3 "
        "sous-questions simples, chacune résoluble par UNE requête SQL agrégée "
        "(100 lignes au maximum). Réponds uniquement avec une liste JSON de textes.\n\n"
        f"Tables :\n{schema}\n\nRègles métier :\n{RULES}\n\nQuestion : {question}"
    )
    try:
        plan = json.loads(text[text.index("["): text.rindex("]") + 1])
    except ValueError:
        raise SystemExit(f"Plan illisible, relancez la commande. Réponse reçue :\n{text}")
    return [str(step) for step in plan][:3]


def unknown_numbers(text: str, evidence: str) -> list[str]:
    """Numbers in the conclusion that are not found (even rounded) in the results."""
    def numbers(value: str) -> list[str]:
        return re.findall(r"\d+(?:[.,]\d+)?", value)

    known = [float(n.replace(",", ".")) for n in numbers(evidence)]
    missing = []
    text = re.sub(r"(?<=\d)[ \u00a0\u202f](?=\d{3}\b)", "", text)  # 12 350 -> 12350
    for n in numbers(text):
        value = float(n.replace(",", "."))
        decimals = len(re.split(r"[.,]", n)[1]) if re.search(r"[.,]", n) else 0
        if not any(abs(k - value) <= 0.5 * 10 ** -decimals + 1e-9 for k in known):
            missing.append(n)
    return missing


def verify(summary: str, evidence: str) -> str:
    return ask(
        "Tu es le vérificateur. Corrige la conclusion et renvoie uniquement le texte corrigé. "
        "Supprime toute affirmation ou recommandation que les résultats ne justifient pas, "
        "toute idée de cause, et signale si les groupes comparés n'ont pas les mêmes effectifs. "
        "Les montants sont en réais brésiliens (R$).\n\n"
        f"Résultats :\n{evidence}\n\nConclusion :\n{summary}"
    )


def main() -> None:
    question = " ".join(sys.argv[1:]) or "Pourquoi certaines commandes sont-elles mal notées ?"
    schema = read_schema()
    plan = make_plan(question, schema)

    print("\n--- PLAN ---")
    for number, step in enumerate(plan, 1):
        print(f"{number}. {step}")
    if input("\nExécuter ce plan ? (o/n) ").strip().lower() != "o":
        return

    sections, findings = [], []
    for number, step in enumerate(plan, 1):
        print(f"\nÉtape {number}/{len(plan)} : {step}")
        result = agent.invoke(
            {"question": step, "schema": schema, "sql": "", "error": "",
             "attempts": 0, "rows": "", "report": ""}
        )
        outcome = result["rows"] if not result["error"] else f"ÉCHEC : {result['error']}"
        print(outcome)
        findings.append(f"Sous-question : {step}\nRésultat :\n{outcome}")
        sections.append(f"## {number}. {step}\n\n```sql\n{result['sql']}\n```\n\n```text\n{outcome}\n```\n")

    summary = ask(
        "Rédige en français une conclusion courte avec trois parties : Conclusions, Limites, "
        "Recommandations. Utilise uniquement les résultats fournis, n'invente aucun chiffre, "
        "ne présente pas une association comme une cause et signale les étapes en échec.\n\n"
        f"Question : {question}\n\n" + "\n\n".join(findings)
    )
    evidence = "\n\n".join(findings)
    print("\nVérification de la conclusion...")
    summary = verify(summary, evidence)
    missing = unknown_numbers(summary, evidence)
    if missing:
        summary += f"\n\n**Chiffres à vérifier à la main :** {', '.join(missing)}"
    report = f"# {question}\n\n{summary}\n\n# Preuves\n\n" + "\n".join(sections)
    Path("rapport.md").write_text(report, encoding="utf-8")
    print(f"\n{summary}\n\nRapport enregistré dans rapport.md")


if __name__ == "__main__":
    main()
