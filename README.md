# Multi-agent data analysis

## Setup
1. Download the Olist "Brazilian E-Commerce" dataset from Kaggle and unzip the CSV files into `data/`.
2. `docker compose up -d`
3. `python -m venv .venv`, then activate it (Windows: `.venv\Scripts\activate`, macOS/Linux: `source .venv/bin/activate`)
4. `pip install -r requirements.txt`
5. `python scripts/load_data.py`

## Run the agent
Put GROQ_API_KEY in a .env file, then run:

    python agent.py "your question"
