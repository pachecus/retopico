from gensim.corpora import Dictionary
from gensim.models import LdaModel

class TopicGenerator:
    def __init__(self, num_topics=10, passes=10, random_state=42):
        self.num_topics = num_topics
        self.passes = passes
        self.random_state = random_state
        self.dictionary = None
        self.lda_model = None

    def generate_topics(self, processed_docs):
        """
        Takes tokenized documents and generates LDA topics using Gensim.
        If num_topics is 'auto', it will calculate coherence to find the best K later.
        """
        texts = [doc['tokens'] for doc in processed_docs]
        
        # Create dictionary and corpus
        self.dictionary = Dictionary(texts)
        # self.dictionary.filter_extremes(no_below=5, no_above=0.5) # Optional tuning
        corpus = [self.dictionary.doc2bow(text) for text in texts]
        
        actual_num_topics = self.num_topics
        if actual_num_topics == 'auto':
            # TODO: Implement gensim.models.CoherenceModel loop
            print("Auto topic selection not fully implemented in PoC, defaulting to 10")
            actual_num_topics = 10
            
        print(f"Training LDA with {actual_num_topics} topics...")
        self.lda_model = LdaModel(
            corpus=corpus,
            id2word=self.dictionary,
            num_topics=actual_num_topics,
            random_state=self.random_state,
            passes=self.passes
        )
        
        topics = []
        # format=False gives tuples of (word, probability) instead of strings
        for topic_id, top_words_str in self.lda_model.show_topics(num_topics=actual_num_topics, num_words=10, formatted=False):
            top_words = [word for word, prob in top_words_str]
            topics.append({
                'topic_id': topic_id,
                'top_words': top_words
            })
            
        doc_topic_mappings = []
        for doc in processed_docs:
            bow = self.dictionary.doc2bow(doc['tokens'])
            topic_distribution = self.lda_model.get_document_topics(bow)
            
            if not topic_distribution:
                continue
                
            # Find highest probability topic mapping
            dominant_topic = max(topic_distribution, key=lambda x: x[1])
            
            doc_topic_mappings.append({
                'document_id': doc['document_id'],
                'topic_id': dominant_topic[0],
                'probability': float(dominant_topic[1])
            })
            
        return topics, doc_topic_mappings