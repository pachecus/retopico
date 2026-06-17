import os
from dotenv import load_dotenv, find_dotenv
from sqlalchemy import create_engine, text

load_dotenv(find_dotenv(), override=True)

class DBController:
    def __init__(self):
        # Maneja la conexion a la base de datos
        self.db_user     = os.getenv("DB_USER")
        self.db_password = os.getenv("DB_PASSWORD")
        self.db_host     = os.getenv("DB_HOST", "localhost")
        self.db_port     = os.getenv("DB_PORT", "3306")
        self.db_name     = "social_media_db"


        self.database_url = f"mysql+pymysql://{self.db_user}:{self.db_password}@{self.db_host}:{self.db_port}/{self.db_name}"
        self.engine = create_engine(self.database_url)
        print(f"Connected to DB at {self.db_host}:{self.db_port} as {self.db_user}")

    def get_documents(self, start_date, end_date):
        """
        Fetches documents from the database within the given date range.
        Groups messages by thread (id_t), treating the entire thread as a single document.
        """
        docs_dict = {}
        
        query = text("""
            SELECT id_t, message_m
            FROM messages 
            WHERE date_m BETWEEN :start_date AND :end_date
            ORDER BY date_m ASC
        """)
        
        try:
            with self.engine.connect() as connection:
                result = connection.execute(query, {"start_date": start_date, "end_date": end_date})
                for row in result:
                    t_id = row.id_t
                    msg_text = row.message_m if row.message_m else ""
                    
                    if t_id not in docs_dict:
                        docs_dict[t_id] = []
                    docs_dict[t_id].append(msg_text)
                    
        except Exception as e:
            print(f"DB Query failed: {e}")
            
        # Convert the grouped dictionary back into a list of documents
        docs = []
        for t_id, msg_list in docs_dict.items():
            docs.append({
                "id": t_id,
                "text": "\n".join(msg_list)
            })
            
        return docs

    def new_run(self, desc, topic_qtty):
        """
        Creates a new run record in the database and returns its auto-generated id_r.
        """
        query = text("""
            INSERT INTO run (date_r, desc_r, topic_qtty_r)
            VALUES (CURRENT_TIMESTAMP, :desc_r, :topic_qtty)
        """)
        try:
            with self.engine.begin() as connection:
                result = connection.execute(query, {
                    "desc_r": desc,
                    "topic_qtty": topic_qtty
                })
                return result.lastrowid
        except Exception as e:
            print(f"Failed to create new run: {e}")
            return None

    def save_topics(self, run_id, topics, doc_topic_mappings):
        """
        Saves the generated topics and document mappings back to the database.
        Note: run_id must correspond to an existing id_r (INT) in the run table.
        """
        print(f"Saving run {run_id} to DB...")
        
        try:
            # Using begin() handles the transaction automatically (commit on success, rollback on error)
            with self.engine.begin() as connection:
                gensim_to_db_topic_id = {}
                
                # 1. Insert into dynamic_topics
                topic_query = text("""
                    INSERT INTO dynamic_topics (id_r, name_dt)
                    VALUES (:run_id, :name_dt)
                """)
                
                for t in topics:
                    # Join the top words and truncate to 100 chars to match VARCHAR(100)
                    name_dt = ", ".join(t['top_words'])[:100]
                    result = connection.execute(topic_query, {
                        "run_id": run_id,
                        "name_dt": name_dt
                    })
                    
                    # Store the generated id_dt to map it to the documents later
                    id_dt = result.lastrowid
                    gensim_to_db_topic_id[t['topic_id']] = id_dt
                
                # 2. Insert into thread_dt
                mapping_query = text("""
                    INSERT INTO thread_dt (id_t, id_dt, probability_td)
                    VALUES (:id_t, :id_dt, :probability_td)
                """)
                
                for mapping in doc_topic_mappings:
                    # Get the actual database topic ID
                    db_topic_id = gensim_to_db_topic_id[mapping['topic_id']]
                    
                    connection.execute(mapping_query, {
                        "id_t": mapping['document_id'],
                        "id_dt": db_topic_id,
                        "probability_td": mapping['probability']
                    })
                    
            print(f"   -> Saved {len(topics)} topics to dynamic_topics.")
            print(f"   -> Mapped {len(doc_topic_mappings)} threads in thread_dt.")
            
        except Exception as e:
            print(f"Failed to save Topics to DB: {e}")