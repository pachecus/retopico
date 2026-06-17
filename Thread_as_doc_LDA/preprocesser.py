import sys
import os

# Add Stop Words directory to path despite the space in the folder name
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'Stop Words')))
from normalizer import normalize
from stop_words import StopWordsFilter

def preprocess_documents(documents):
    """
    Applies normalization, stop words removal, and tokenization.
    documents: list of dicts with 'id' and 'text'
    Returns: list of dicts with 'id' and a 'tokens' list
    """
    stopwords_filter = StopWordsFilter()
    processed_docs = []
    
    for doc in documents:
        # 1. Normalize
        text = normalize(doc['text'])
        
        # 2. Filter stop words & Slang
        tokens = stopwords_filter.filter(text)
        
        processed_docs.append({
            'document_id': doc['id'],
            'tokens': tokens
        })
        
    return processed_docs