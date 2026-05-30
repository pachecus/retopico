import sys
import yaml
import bitermplus as btm
from datetime import date
from pathlib import Path
from dotenv import load_dotenv

from preprocessor import preprocess
from adapters import reddit_adapter, forobolso_adapter, youtube_adapter, gameover_adapter, twitter_adapter, militaria_adapter

BASE_DIR = Path(__file__).parent


def run_source(name, adapter, start_date, end_date, source_config):
    try:
        docs = adapter.fetch(start_date, end_date, source_config)
        print(f"[{name}] {len(docs)} documentos recolectados")
        return docs
    except Exception as e:
        print(f"[{name}] ERROR: {e}")
        return []


def main():
    load_dotenv()
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')

    with open(BASE_DIR / "config.yaml", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    start_date = date.fromisoformat(config["date_range"]["start"])
    end_date   = date.fromisoformat(config["date_range"]["end"])
    print(f"Rango: {start_date} → {end_date}\n")

    all_docs = []
    sources = config["sources"]

    if sources["reddit"]["enabled"]:
        all_docs += run_source("Reddit", reddit_adapter, start_date, end_date, sources["reddit"])

    if sources["forobolso"]["enabled"]:
        all_docs += run_source("Forobolso", forobolso_adapter, start_date, end_date, sources["forobolso"])

    if sources["youtube"]["enabled"]:
        all_docs += run_source("YouTube", youtube_adapter, start_date, end_date, sources["youtube"])

    if sources["gameover"]["enabled"]:
        all_docs += run_source("GameOver", gameover_adapter, start_date, end_date, sources["gameover"])

    if sources["twitter"]["enabled"]:
        all_docs += run_source("Twitter", twitter_adapter, start_date, end_date, sources["twitter"])

    if sources.get("militaria", {}).get("enabled", False):
        all_docs += run_source("Militaria", militaria_adapter, start_date, end_date, sources["militaria"])

    print(f"\nTotal crudo: {len(all_docs)} documentos")

    min_tokens = config["model"].get("min_doc_tokens", 3)
    clean_docs = [preprocess(d) for d in all_docs]
    clean_docs = [d for d in clean_docs if len(d.split()) >= min_tokens]
    print(f"Tras preprocesado: {len(clean_docs)} documentos (mín. {min_tokens} tokens c/u)")

    min_size = config["model"].get("min_corpus_size", 20)
    if len(clean_docs) < min_size:
        print(f"Muy pocos documentos ({len(clean_docs)} < {min_size}). Abortando.")
        sys.exit(1)

    n_topics     = config["model"]["n_topics"]
    random_state = config["model"]["random_state"]

    print(f"\nEntrenando BTM con {n_topics} tópicos...")
    model = btm.BTMClassifier(n_topics=n_topics, random_state=random_state)
    model.fit_transform(clean_docs)

    print("\n=== TÓPICOS ===")
    topic_words = model.get_topic_words(n_words=10)
    for topic_id, words in topic_words.items():
        print(f"Tópico {topic_id + 1}: {', '.join(words)}")


if __name__ == "__main__":
    main()
