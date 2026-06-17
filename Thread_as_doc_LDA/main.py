import argparse
import datetime
from db_controller import DBController
from preprocesser import preprocess_documents
from topic_generator import TopicGenerator

def main():
    parser = argparse.ArgumentParser(description="Run LDA Topic Modeling on Social Data.")
    parser.add_argument("--start_date", type=str, required=True, help="Start date (YYYY-MM-DD)")
    parser.add_argument("--end_date", type=str, required=True, help="End date (YYYY-MM-DD)")
    parser.add_argument("--num_topics", type=str, default="10", help="Number of topics (int or 'auto')")
    
    args = parser.parse_args()
    
    num_topics = args.num_topics
    if num_topics != 'auto':
        num_topics = int(num_topics)
        
    db = DBController()
        
    print(f"1. Fetching documents from {args.start_date} to {args.end_date}...")
    documents = db.get_documents(args.start_date, args.end_date)
    print(f"   -> Retrieved {len(documents)} documents.")
    
    print("2. Preprocessing documents...")
    processed_docs = preprocess_documents(documents)
    print(f"   -> Preprocessed {len(processed_docs)} documents.")
    
    print(f"3. Generating Topics (num_topics={num_topics})...")
    tg = TopicGenerator(num_topics=num_topics)
    topics, doc_topic_mappings = tg.generate_topics(processed_docs)
    
    print("4. Saving results to database...")
    run_desc = f"LDA Model from {args.start_date} to {args.end_date}"
    run_id = db.new_run(run_desc, num_topics)
    
    if run_id:
        db.save_topics(run_id, topics, doc_topic_mappings)
    else:
        print("Error: Could not create a run ID, skipping DB save.")
    
    print("\n--- Topics Discovered ---")
    for t in topics:
        print(f"Topic {t['topic_id']}: {', '.join(t['top_words'])}")

if __name__ == '__main__':
    main()