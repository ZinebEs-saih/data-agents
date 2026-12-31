"""Streamlit interface: question -> plan -> analyses -> charts -> report."""
import re

import pandas as pd
import plotly.express as px
import psycopg
import streamlit as st

from agent import DB_URL, agent, read_schema
from planner import make_plan, unknown_numbers, verify, ask
from report_pdf import to_pdf
from upload import UPLOAD_RULES, load_files

EXAMPLES = [
    "Pourquoi certaines commandes sont-elles mal notées ?",
    "Comment les ventes évoluent-elles par mois ?",
    "Quels États subissent le plus de retards de livraison ?",
]

st.set_page_config(page_title="Pilotage e-commerce", page_icon="📊", layout="wide")
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Manrope:wght@500;700;800&display=swap');
html, body, [data-testid="stMarkdownContainer"], input, button p, h1, h2, h3 {font-family: 'Manrope', sans-serif !important;}
[data-testid="stMetric"] {background: #fff; border: 1px solid #E3E6EF; border-top: 4px solid #4F46E5;
                          border-radius: 10px; padding: 1rem 1.2rem;}
[data-testid="stSidebar"] button[kind="primary"] {width: 100%;}
</style>
""", unsafe_allow_html=True)

DELIVERED = "order_status = 'delivered'"
SALES = f"""SELECT to_char(o.order_purchase_timestamp, 'YYYY-MM') AS month, SUM(i.price + i.freight_value) AS sales
            FROM orders o JOIN order_items i USING (order_id)
            WHERE {DELIVERED} AND o.order_purchase_timestamp >= '2017-01-01'
              AND o.order_purchase_timestamp < '2018-09-01' GROUP BY 1 ORDER BY 1"""


@st.cache_data(ttl=600)
def query(sql: str) -> pd.DataFrame:
    with psycopg.connect(DB_URL) as conn:
        cursor = conn.execute(sql)
        table = pd.DataFrame(cursor.fetchall(), columns=[c.name for c in cursor.description])
    for column in table.columns:
        if column != "month":
            table[column] = pd.to_numeric(table[column])
    return table


def overview() -> None:
    """Key figures computed directly in SQL: no model call."""
    orders = query(f"SELECT COUNT(*) AS n FROM orders WHERE {DELIVERED}")["n"].iloc[0]
    sales = query(f"SELECT SUM(i.price + i.freight_value) AS s FROM orders o JOIN order_items i USING (order_id) WHERE {DELIVERED}")["s"].iloc[0]
    score = query(f"SELECT AVG(r.review_score) AS s FROM orders o JOIN order_reviews r USING (order_id) WHERE {DELIVERED}")["s"].iloc[0]
    late = query(f"""SELECT 100.0 * AVG((order_delivered_customer_date::date > order_estimated_delivery_date::date)::int) AS p
                     FROM orders WHERE {DELIVERED} AND order_delivered_customer_date IS NOT NULL""")["p"].iloc[0]
    cards = st.columns(4)
    cards[0].metric("Commandes livrées", f"{orders:,.0f}".replace(",", " "))
    cards[1].metric("Ventes (R$)", f"{sales / 1e6:.2f} M")
    cards[2].metric("Note moyenne", f"{score:.2f} / 5")
    cards[3].metric("Livraisons en retard", f"{late:.1f} %")


def home_charts() -> None:
    left, right = st.columns([2, 1])
    with left.container(border=True):
        st.markdown("**Ventes mensuelles, janvier 2017 à août 2018**")
        figure = px.area(query(SALES), x="month", y="sales", color_discrete_sequence=["#4F46E5"])
        figure.update_layout(height=320, margin=dict(l=0, r=0, t=10, b=0), xaxis_title=None, yaxis_title="R$")
        st.plotly_chart(figure, key="home_sales")
    with right.container(border=True):
        st.markdown("**Répartition des notes**")
        scores = query(f"SELECT r.review_score AS note, COUNT(*) AS avis FROM orders o JOIN order_reviews r USING (order_id) WHERE {DELIVERED} GROUP BY 1 ORDER BY 1")
        figure = px.bar(scores, x="note", y="avis", color_discrete_sequence=["#14B8A6"])
        figure.update_layout(height=320, margin=dict(l=0, r=0, t=10, b=0), yaxis_title=None)
        st.plotly_chart(figure, key="home_scores")


def to_table(rows: str) -> pd.DataFrame:
    header, *lines = rows.split("\n")
    table = pd.DataFrame([line.split(" | ") for line in lines], columns=header.split(" | "))
    for column in table.columns:
        try:
            table[column] = pd.to_numeric(table[column])
        except (ValueError, TypeError):
            pass
    return table


def draw(table: pd.DataFrame, key_id: str) -> None:
    numbers = list(table.select_dtypes("number").columns)
    labels = [c for c in table.columns if c not in numbers]
    if len(table) == 1:
        for box, column in zip(st.columns(max(len(numbers), 1)), numbers):
            box.metric(column.replace("_", " "), f"{table[column].iloc[0]:,.2f}".replace(",", " "))
        return
    if not numbers or not labels:
        st.dataframe(table, hide_index=True)
        return
    key = re.compile("pct|percent|rate|share|avg|moy|taux|propor|amount|revenue|sales|montant|chiffre", re.I)
    value = next((c for c in numbers if key.search(c)), numbers[-1])
    if re.search("month|mois|date|year|annee", labels[0], re.I):  # time series: a line, in order
        figure = px.line(table.sort_values(labels[0]), x=labels[0], y=value, markers=True,
                         hover_data=numbers, color_discrete_sequence=["#4F46E5"])
        figure.update_layout(margin=dict(l=0, r=0, t=10, b=0), yaxis_title=value.replace("_", " "),
                             xaxis_title=None, paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)")
        st.plotly_chart(figure, key=key_id)
        return
    figure = px.bar(table, x=value, y=labels[0], orientation="h", text_auto=".3s",
                    hover_data=numbers, color_discrete_sequence=["#4F46E5"])
    figure.update_layout(height=max(220, 34 * len(table) + 90), margin=dict(l=0, r=0, t=10, b=0),
                         yaxis=dict(autorange="reversed", type="category", title=None),
                         xaxis_title=value.replace("_", " "),
                         paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)")
    st.plotly_chart(figure, key=key_id)


def run_analysis(question: str, plan: list[str], schema: str, rules: str | None) -> dict:
    steps = []
    with st.status("Les agents travaillent…", expanded=True) as status:
        for number, step in enumerate(plan, 1):
            st.write(f"Étape {number} sur {len(plan)} : {step}")
            result = agent.invoke({"question": step, "schema": schema, "sql": "", "error": "",
                                   "attempts": 0, "rows": "", "report": "", "rules": rules or ""})
            steps.append({"title": step, "sql": result["sql"], "rows": result["rows"], "error": result["error"]})
        evidence = "\n\n".join(
            f"Sous-question : {s['title']}\nRésultat :\n{s['error'] or s['rows']}" for s in steps)
        st.write("Rédaction et vérification de la conclusion")
        draft = ask(
            "Tu es consultant. Rédige en français un rapport pour un directeur qui ne connaît pas la technique : "
            "phrases courtes, mots simples, aucun SQL, aucun nom de table ou de colonne, pas de tableau. "
            "Utilise exactement ces titres : '## Résumé pour la direction' (3 phrases), '## Ce que montrent les chiffres', "
            "'## Recommandations' (3 actions au maximum, chacune avec : pourquoi, comment mesurer le résultat ; "
            "présente-les comme des actions à tester), '## Points de prudence'. "
            "Utilise uniquement ces résultats et dis simplement si une analyse manque.\n\n"
            f"Question : {question}\n\n{evidence}")
        note = ("Garde les mêmes titres et un langage simple. Les recommandations prudentes liées aux résultats "
                "sont permises. " + ("N'invente aucune devise." if rules else "Les montants sont en réais brésiliens (R$)."))
        summary = verify(draft, evidence, note)
        status.update(label="Analyse terminée", state="complete", expanded=False)
    report = f"# {question}\n\n{summary}\n\n# Preuves\n\n" + "\n".join(
        f"## {s['title']}\n\n```sql\n{s['sql']}\n```\n\n```text\n{s['error'] or s['rows']}\n```\n" for s in steps)
    return {"question": question, "steps": steps, "summary": summary, "report": report,
            "missing": unknown_numbers(summary, evidence)}


state = st.session_state
with st.sidebar:
    st.title("Pilotage e-commerce")
    st.caption("Analyse multi-agents des données Olist")
    source = st.radio("Données", ["Olist (démo)", "Mes fichiers"])
    own = source == "Mes fichiers"
    if state.get("source") != source:  # changing data: forget the previous analysis
        for key in ("plan", "results"):
            state.pop(key, None)
        state.source = source
    if own:
        files = st.file_uploader("CSV ou Excel", type=["csv", "xlsx"], accept_multiple_files=True)
        st.caption("Les noms de colonnes et les résultats sont envoyés à Groq : n'utilisez aucune donnée confidentielle ou personnelle.")
        if files and st.button("Charger les fichiers"):
            try:
                state.schema, state.previews = load_files([(f.name, f.getvalue()) for f in files])
                state.pop("plan", None)
                state.pop("results", None)
            except Exception as error:
                st.error(f"Fichier illisible ou base fermée : {error}")
        question = st.text_area("Votre question", placeholder="Ex. : quel produit se vend le plus ?")
    else:
        example = st.selectbox("Un exemple pour commencer", EXAMPLES)
        question = st.text_area("Votre question", value=example)
    ask_plan = st.button("Proposer un plan", type="primary")

try:
    if not own:
        overview()
    ready = not own or "schema" in state
    if ask_plan and not ready:
        st.info("Chargez d'abord vos fichiers.")
    if ask_plan and ready and question.strip():
        state.pop("results", None)
        with st.spinner("Le planificateur réfléchit…"):
            schema = state.schema if own else read_schema()
            state.plan = make_plan(question, schema, UPLOAD_RULES) if own else make_plan(question, schema)
            state.question = question

    if "plan" not in state:
        if not own:
            home_charts()
        elif "previews" in state:
            for name, preview in state.previews.items():
                st.markdown(f"**{name}** (aperçu)")
                st.dataframe(preview, hide_index=True)
        else:
            st.info("Ajoutez un fichier CSV ou Excel dans la barre de gauche, puis cliquez sur « Charger les fichiers ».")
    else:
        st.subheader(state.question)
        with st.expander("Plan d'analyse", expanded="results" not in state):
            st.markdown("\n".join(f"{n}. {step}" for n, step in enumerate(state.plan, 1)))
            if st.button("Valider et lancer l'analyse", type="primary"):
                state.results = run_analysis(state.question, state.plan,
                                             state.schema if own else read_schema(), UPLOAD_RULES if own else None)
except (Exception, SystemExit) as error:
    st.error(f"L'action a échoué. Vérifiez que Docker est ouvert et votre limite Groq. Détail : {error}")

if "results" in state:
    results = state.results
    names = ["Conclusion"] + [f"Étape {n}" for n in range(1, len(results["steps"]) + 1)]
    summary_tab, *step_tabs = st.tabs(names)
    with summary_tab:
        with st.container(border=True):
            st.markdown(results["summary"].replace("$", "\\$"))  # R$ is not a formula
        if results["missing"]:
            st.warning("Chiffres à vérifier à la main : " + ", ".join(results["missing"]))
        st.download_button("Télécharger le rapport PDF", to_pdf(results["question"], results["summary"],
                           [(s["title"], to_table(s["rows"])) for s in results["steps"] if not s["error"]]), "rapport.pdf",
                           "application/pdf", type="primary")
    for number, (tab, step) in enumerate(zip(step_tabs, results["steps"]), 1):
        with tab:
            st.markdown(f"**{step['title']}**")
            if step["error"]:
                st.error(f"Cette étape a échoué : {step['error']}")
                continue
            table = to_table(step["rows"])
            if len(table):
                with st.container(border=True):
                    draw(table, f"chart_{number}")
            else:
                st.info("Aucune ligne trouvée.")
            with st.expander("Détails techniques (tableau et requête SQL)"):
                st.dataframe(table, hide_index=True)
                st.code(step["sql"], language="sql")
