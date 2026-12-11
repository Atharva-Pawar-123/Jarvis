import hashlib
import json
import logging
import threading
import datetime
import uuid
import os
import queue
import chromadb
from rank_bm25 import BM25Okapi

import config

class HybridRAGMemory:
    """
    Hybrid RAG System combining BM25 keyword search and ChromaDB semantic search,
    with Reciprocal Rank Fusion (RRF) for optimal context retrieval.
    """
    def __init__(self, llm_engine):
        self.llm = llm_engine
        
        # Initialize ChromaDB
        self.chroma_client = chromadb.PersistentClient(path=str(config.CHROMA_DIR))
        self.facts_col = self.chroma_client.get_or_create_collection("jarvis_facts")
        self.convs_col = self.chroma_client.get_or_create_collection("jarvis_conversations")
        self.docs_col = self.chroma_client.get_or_create_collection("jarvis_documents")
        
        # Initialize BM25
        self.bm25_corpus = []
        self.bm25_metadata = [] # stores dicts: {"text": str, "source": str, "metadata": dict}
        self.bm25_index = None
        self._load_bm25()

        # Durable SQLite-backed Background Memory Task Queue
        self._write_lock = threading.RLock()
        self.db_path = config.DATA_DIR / "memory_queue.sqlite"
        self._init_memory_db()
        self.memory_generation_id = self._get_persisted_generation_id()
        self._task_queue = queue.Queue()
        self._recover_pending_tasks()
        self._worker_thread = threading.Thread(target=self._process_memory_queue, daemon=True)
        self._worker_thread.start()
        self.last_extraction_status = {"status": "idle", "timestamp": None, "extracted_count": 0}
        
        logging.info(f"HybridRAGMemory initialized successfully with durable SQLite task worker (generation_id={self.memory_generation_id}).")

    def _init_memory_db(self):
        import sqlite3
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS memory_tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_key TEXT UNIQUE,
                    generation_id INTEGER NOT NULL DEFAULT 0,
                    user_text TEXT NOT NULL,
                    assistant_response TEXT NOT NULL,
                    status TEXT DEFAULT 'pending',
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    extracted_count INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    completed_at TIMESTAMP
                )
            """)
            # Migrate existing memory_tasks tables missing new columns
            existing_cols = {
                row[1] for row in conn.execute("PRAGMA table_info(memory_tasks)").fetchall()
            }
            migrations = [
                ("task_key", "ALTER TABLE memory_tasks ADD COLUMN task_key TEXT"),
                ("generation_id", "ALTER TABLE memory_tasks ADD COLUMN generation_id INTEGER NOT NULL DEFAULT 0"),
                ("retry_count", "ALTER TABLE memory_tasks ADD COLUMN retry_count INTEGER NOT NULL DEFAULT 0"),
                ("extracted_count", "ALTER TABLE memory_tasks ADD COLUMN extracted_count INTEGER NOT NULL DEFAULT 0"),
                ("last_error", "ALTER TABLE memory_tasks ADD COLUMN last_error TEXT"),
            ]
            for col_name, ddl in migrations:
                if col_name not in existing_cols:
                    conn.execute(ddl)
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_memory_tasks_task_key ON memory_tasks(task_key)")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS memory_metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
            """)

    def _get_persisted_generation_id(self) -> int:
        import sqlite3
        try:
            with sqlite3.connect(str(self.db_path)) as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT value FROM memory_metadata WHERE key = 'memory_generation_id'")
                row = cursor.fetchone()
                if row:
                    return int(row[0])
                cursor.execute("INSERT INTO memory_metadata (key, value) VALUES ('memory_generation_id', '0')")
                return 0
        except Exception as e:
            logging.warning(f"Failed to read memory_generation_id from db: {e}")
            return 0

    def _increment_persisted_generation_id(self) -> int:
        import sqlite3
        try:
            with sqlite3.connect(str(self.db_path)) as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT value FROM memory_metadata WHERE key = 'memory_generation_id'")
                row = cursor.fetchone()
                current_id = int(row[0]) if row else 0
                new_id = current_id + 1
                cursor.execute("INSERT OR REPLACE INTO memory_metadata (key, value) VALUES ('memory_generation_id', ?)", (str(new_id),))
                return new_id
        except Exception as e:
            logging.warning(f"Failed to persist incremented memory_generation_id: {e}")
            return getattr(self, "memory_generation_id", 0) + 1

    def _recover_pending_tasks(self):
        """Pushes any unfinished (pending or processing) tasks from previous sessions back into the active worker queue."""
        import sqlite3
        try:
            with sqlite3.connect(str(self.db_path)) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE memory_tasks SET status = 'discarded' WHERE status IN ('pending', 'processing') AND generation_id != ?",
                    (self.memory_generation_id,),
                )
                cursor.execute("""
                    SELECT id, user_text, assistant_response, generation_id
                    FROM memory_tasks
                    WHERE status IN ('pending', 'processing') AND generation_id = ?
                """, (self.memory_generation_id,))
                rows = cursor.fetchall()
                for task_id, u_text, a_text, gen_id in rows:
                    self._task_queue.put((task_id, u_text, a_text, gen_id))
                if rows:
                    logging.info(f"Recovered {len(rows)} unfinished durable memory extraction jobs.")
        except Exception as e:
            logging.error(f"Failed to recover pending memory tasks: {e}")

    def _load_bm25(self):
        if config.BM25_CORPUS.exists():
            try:
                with open(config.BM25_CORPUS, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    if data and isinstance(data[0], str):
                        self.bm25_corpus = data
                        self.bm25_metadata = [{"text": d, "source": "legacy", "metadata": {}, "id": ""} for d in data]
                    else:
                        self.bm25_corpus = [d['text'] for d in data]
                        self.bm25_metadata = data
                self._rebuild_bm25()
            except Exception as e:
                logging.error(f"Failed to load BM25 corpus: {e}")
        else:
            self._rebuild_bm25()

    def _save_bm25(self):
        try:
            with open(config.BM25_CORPUS, 'w', encoding='utf-8') as f:
                json.dump(self.bm25_metadata, f, indent=2)
        except Exception as e:
            logging.error(f"Failed to save BM25 corpus: {e}")

    def _rebuild_bm25(self):
        if self.bm25_corpus:
            tokenized = [doc.lower().split() for doc in self.bm25_corpus]
            self.bm25_index = BM25Okapi(tokenized)
        else:
            self.bm25_index = None

    def add_fact(self, fact: str, metadata: dict = None, doc_id: str = None):
        """Store a fact via semantic and keyword memory under the shared write lock."""
        with self._write_lock:
            metadata = metadata or {"source": "fact"}
            doc_id = doc_id or str(uuid.uuid4())

            # 1. Semantic (ChromaDB) - use upsert when available for idempotency
            emb = self.llm.embed(fact)
            if hasattr(self.facts_col, "upsert"):
                self.facts_col.upsert(
                    ids=[doc_id],
                    embeddings=[emb],
                    documents=[fact],
                    metadatas=[metadata],
                )
            else:
                self.facts_col.add(
                    ids=[doc_id],
                    embeddings=[emb],
                    documents=[fact],
                    metadatas=[metadata],
                )

            # 2. Keyword (BM25) - avoid duplicate entries for identical doc_id
            existing_idx = next(
                (i for i, item in enumerate(self.bm25_metadata) if item.get("id") == doc_id),
                None,
            )
            entry = {"text": fact, "source": "fact", "metadata": metadata, "id": doc_id}
            if existing_idx is not None:
                self.bm25_corpus[existing_idx] = fact
                self.bm25_metadata[existing_idx] = entry
            else:
                self.bm25_corpus.append(fact)
                self.bm25_metadata.append(entry)
            self._rebuild_bm25()
            self._save_bm25()

            logging.info(f"Learned new fact: {fact}")

    def add_conversation_summary(self, summary: str, timestamp: str):
        doc_id = str(uuid.uuid4())
        metadata = {"timestamp": timestamp}
        
        emb = self.llm.embed(summary)
        self.convs_col.add(
            ids=[doc_id],
            embeddings=[emb],
            documents=[summary],
            metadatas=[metadata]
        )
        
        self.bm25_corpus.append(summary)
        self.bm25_metadata.append({"text": summary, "source": "conversation", "metadata": metadata, "id": doc_id})
        self._rebuild_bm25()
        self._save_bm25()

    def ingest_document(self, file_path: str) -> str:
        """Reads a file, chunks it, and embeds it into knowledge base."""
        if not os.path.exists(file_path):
            return f"Error: File {file_path} not found."
            
        ext = os.path.splitext(file_path)[1].lower()
        text = ""
        
        try:
            if ext == '.pdf':
                import pymupdf  # PyMuPDF (replaces deprecated 'fitz' import)
                with pymupdf.open(file_path) as doc:
                    for page in doc:
                        text += page.get_text() + "\n"
            elif ext == '.docx':
                import docx
                doc = docx.Document(file_path)
                text = "\n".join([p.text for p in doc.paragraphs])
            else:
                with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                    text = f.read()
        except Exception as e:
            return f"Failed to read file {file_path}. {str(e)}"
            
        if not text.strip():
            return "File appears to be empty."
            
        # Chunking (500 words, 50 word overlap)
        words = text.split()
        chunk_size = 500
        overlap = 50
        chunks = []
        for i in range(0, len(words), chunk_size - overlap):
            chunk = " ".join(words[i:i + chunk_size])
            chunks.append(chunk)
            
        # Embed and Store
        base_name = os.path.basename(file_path)
        timestamp = datetime.datetime.now().isoformat()
        
        # Embed batch
        embeddings = self.llm.embed_batch(chunks)
        
        for idx, (chunk_text, emb) in enumerate(zip(chunks, embeddings)):
            doc_id = f"{base_name}_{uuid.uuid4().hex[:8]}"
            metadata = {"source_file": base_name, "chunk": idx, "total": len(chunks), "date": timestamp}
            
            self.docs_col.add(
                ids=[doc_id],
                embeddings=[emb],
                documents=[chunk_text],
                metadatas=[metadata]
            )
            
            self.bm25_corpus.append(chunk_text)
            self.bm25_metadata.append({"text": chunk_text, "source": "document", "metadata": metadata, "id": doc_id})
            
        self._rebuild_bm25()
        self._save_bm25()
        
        return f"Ingested {len(chunks)} chunks from {base_name}, sir."

    def search(self, query: str, n_results: int = 5, collection: str = "all") -> list:
        """Hybrid Search combining Semantic + BM25 using RRF."""
        semantic_results = []
        try:
            emb = self.llm.embed(query)
            
            cols_to_search = []
            if collection == "all":
                cols_to_search = [self.facts_col, self.convs_col, self.docs_col]
            elif collection == "facts":
                cols_to_search = [self.facts_col]
            elif collection == "documents":
                cols_to_search = [self.docs_col]
                
            for col in cols_to_search:
                # Get more than n_results to allow good re-ranking fusion
                res = col.query(query_embeddings=[emb], n_results=n_results * 2)
                for i in range(len(res['documents'][0])):
                    doc = res['documents'][0][i]
                    dist = res['distances'][0][i]
                    meta = res['metadatas'][0][i] if res['metadatas'][0] else {}
                    # Convert distance to a similarity score (lower dist = higher sim)
                    score = max(0, 1.0 - (dist / 2.0))
                    semantic_results.append({"text": doc, "score": score, "metadata": meta})
                    
            # Sort semantic results
            semantic_results.sort(key=lambda x: x["score"], reverse=True)
            semantic_results = semantic_results[:n_results * 2]
        except Exception as e:
            logging.error(f"Semantic search failed: {e}")

        # BM25 Keyword Search
        bm25_results = []
        if self.bm25_index:
            try:
                tokenized_query = query.lower().split()
                scores = self.bm25_index.get_scores(tokenized_query)
                # Get top indices
                top_indices = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)[:n_results * 2]
                
                max_score = max(scores) if scores.size > 0 and max(scores) > 0 else 1.0
                
                for idx in top_indices:
                    if scores[idx] > 0:
                        bm25_results.append({
                            "text": self.bm25_metadata[idx]["text"],
                            "score": scores[idx] / max_score, # Normalize
                            "metadata": self.bm25_metadata[idx]["metadata"]
                        })
            except Exception as e:
                logging.error(f"BM25 search failed: {e}")

        # Reciprocal Rank Fusion (RRF)
        fused = {}
        k = 60 # RRF constant
        
        for rank, item in enumerate(semantic_results):
            text = item["text"]
            fused[text] = {"text": text, "metadata": item["metadata"], "rrf_score": 1.0 / (rank + 1 + k)}
            
        for rank, item in enumerate(bm25_results):
            text = item["text"]
            if text in fused:
                fused[text]["rrf_score"] += 1.0 / (rank + 1 + k)
            else:
                fused[text] = {"text": text, "metadata": item["metadata"], "rrf_score": 1.0 / (rank + 1 + k)}
                
        # Sort by RRF score
        final_list = list(fused.values())
        final_list.sort(key=lambda x: x["rrf_score"], reverse=True)
        
        return final_list[:n_results]

    def get_relevant_context(self, query: str) -> str:
        results = self.search(query, n_results=3)
        if not results:
            return ""
            
        context_str = "RELEVANT MEMORY (Use this if helpful, ignore if irrelevant):\n"
        for r in results:
            context_str += f"- {r['text']}\n"
        return context_str.strip()

    def _process_memory_queue(self):
        """Worker that sequentially extracts and indexes memory tasks safely with SQLite tracking."""
        import sqlite3
        while True:
            try:
                task = self._task_queue.get()
                if task is None:
                    break
                if len(task) == 4:
                    task_id, user_text, assistant_response, gen_id = task
                else:
                    task_id, user_text, assistant_response = task
                    gen_id = self.memory_generation_id
                
                # Generation ID check under shared write lock
                with self._write_lock:
                    if gen_id != self.memory_generation_id:
                        logging.info(f"Discarding memory task {task_id} due to generation mismatch ({gen_id} vs {self.memory_generation_id}).")
                        if task_id > 0:
                            try:
                                with sqlite3.connect(str(self.db_path)) as conn:
                                    conn.execute("UPDATE memory_tasks SET status = 'discarded' WHERE id = ?", (task_id,))
                            except Exception:
                                pass
                        self._task_queue.task_done()
                        continue

                # Mark as processing in DB
                if task_id > 0:
                    try:
                        with sqlite3.connect(str(self.db_path)) as conn:
                            conn.execute(
                                "UPDATE memory_tasks SET status = 'processing' WHERE id = ?",
                                (task_id,)
                            )
                    except Exception:
                        pass

                success, extracted_facts, err_msg = self._run_extraction(user_text, assistant_response)

                # Atomically check generation ID and commit extracted facts under shared write lock
                requeue_for_retry = False
                with self._write_lock:
                    if gen_id != self.memory_generation_id:
                        logging.info(f"Memory cleared during extraction of task {task_id}; skipping commit.")
                        if task_id > 0:
                            try:
                                with sqlite3.connect(str(self.db_path)) as conn:
                                    conn.execute("UPDATE memory_tasks SET status = 'discarded' WHERE id = ?", (task_id,))
                            except Exception:
                                pass
                        self._task_queue.task_done()
                        continue

                    if success:
                        if extracted_facts:
                            for idx, fact in enumerate(extracted_facts):
                                deterministic_id = f"task_{task_id}_fact_{idx}" if task_id > 0 else None
                                self.add_fact(fact, doc_id=deterministic_id)
                        if task_id > 0:
                            try:
                                with sqlite3.connect(str(self.db_path)) as conn:
                                    conn.execute(
                                        "UPDATE memory_tasks SET status = 'completed', extracted_count = ?, last_error = NULL, completed_at = CURRENT_TIMESTAMP WHERE id = ?",
                                        (len(extracted_facts), task_id),
                                    )
                            except Exception:
                                pass
                    else:
                        if task_id > 0:
                            try:
                                with sqlite3.connect(str(self.db_path)) as conn:
                                    row = conn.execute("SELECT retry_count FROM memory_tasks WHERE id = ?", (task_id,)).fetchone()
                                    retries = (row[0] if row else 0) + 1
                                    if retries <= 2:
                                        conn.execute(
                                            "UPDATE memory_tasks SET status = 'pending', retry_count = ?, last_error = ? WHERE id = ?",
                                            (retries, err_msg, task_id),
                                        )
                                        requeue_for_retry = True
                                    else:
                                        conn.execute(
                                            "UPDATE memory_tasks SET status = 'failed', retry_count = ?, last_error = ?, completed_at = CURRENT_TIMESTAMP WHERE id = ?",
                                            (retries, err_msg, task_id),
                                        )
                            except Exception:
                                pass

                if requeue_for_retry:
                    self._task_queue.put((task_id, user_text, assistant_response, gen_id))
                self._task_queue.task_done()
            except Exception as e:
                logging.error(f"Error in memory queue worker: {e}")

    def _run_extraction(self, user_text: str, assistant_response: str) -> tuple[bool, int, str]:
        prompt = [
            {"role": "system", "content": (
                "Extract any learnable facts, preferences, or important information from this exchange. "
                "Return a JSON array of fact strings. Max 3 facts. "
                "Return [] if nothing worth storing. Return ONLY the JSON array. No markdown."
            )},
            {"role": "user", "content": f"User: {user_text}\nJARVIS: {assistant_response}"}
        ]
        try:
            self.last_extraction_status = {"status": "processing", "timestamp": datetime.datetime.now().isoformat(), "extracted_count": 0}
            res = self.llm._generate_blocking(prompt, self.llm.FAST_MODEL)
            import json, re
            
            res = res.strip()
            if res.startswith("```json"): res = res[7:]
            if res.startswith("```"): res = res[3:]
            if res.endswith("```"): res = res[:-3]
            
            try:
                facts = json.loads(res.strip())
            except json.JSONDecodeError:
                match = re.search(r'\[.*\]', res, re.DOTALL)
                if match:
                    facts = json.loads(match.group(0))
                else:
                    facts = []
                    
            valid_facts = []
            if isinstance(facts, list):
                for fact in facts:
                    if isinstance(fact, str) and len(fact) > 5:
                        valid_facts.append(fact)
            self.last_extraction_status = {"status": "completed", "timestamp": datetime.datetime.now().isoformat(), "extracted_count": len(valid_facts)}
            return True, valid_facts, ""
        except Exception as e:
            self.last_extraction_status = {"status": "failed", "error": str(e), "timestamp": datetime.datetime.now().isoformat(), "extracted_count": 0}
            logging.warning(f"Fact extraction failed: {e}")
            return False, [], str(e)

    def extract_and_store_facts(self, user_text: str, assistant_response: str, task_key: str = None):
        """Persists an idempotent memory task to SQLite and queues it for sequential worker extraction."""
        import sqlite3
        gen_id = self.memory_generation_id
        if not task_key:
            raw = f"{gen_id}:{user_text}:{assistant_response}".encode("utf-8")
            task_key = hashlib.sha256(raw).hexdigest()

        task_id = 0
        try:
            with sqlite3.connect(str(self.db_path)) as conn:
                existing = conn.execute(
                    "SELECT id, status FROM memory_tasks WHERE task_key = ?",
                    (task_key,),
                ).fetchone()
                if existing:
                    if existing[1] == "completed":
                        return
                    task_id = existing[0]
                else:
                    cursor = conn.cursor()
                    cursor.execute(
                        "INSERT INTO memory_tasks (task_key, generation_id, user_text, assistant_response, status, retry_count) VALUES (?, ?, ?, ?, 'pending', 0)",
                        (task_key, gen_id, user_text, assistant_response),
                    )
                    task_id = cursor.lastrowid
        except Exception as e:
            logging.error(f"Failed to persist memory task: {e}")

        self._task_queue.put((task_id, user_text, assistant_response, gen_id))

    def delete_fact(self, fact_id: str) -> bool:
        """Deletes a fact atomically from ChromaDB and BM25 index."""
        with self._write_lock:
            deleted = False
            try:
                self.facts_col.delete(ids=[fact_id])
                deleted = True
            except Exception as e:
                logging.warning(f"Could not delete fact {fact_id} from Chroma: {e}")

            # Synchronously remove from BM25 corpus & metadata
            self.bm25_metadata = [item for item in self.bm25_metadata if item.get("id") != fact_id]
            self.bm25_corpus = [item["text"] for item in self.bm25_metadata]
            self._rebuild_bm25()
            self._save_bm25()
            return deleted

    def clear_all(self):
        with self._write_lock:
            # Invalidate existing tasks by incrementing persisted memory_generation_id
            self.memory_generation_id = self._increment_persisted_generation_id()
            # Drain in-memory task queue immediately
            try:
                while not self._task_queue.empty():
                    try:
                        self._task_queue.get_nowait()
                        self._task_queue.task_done()
                    except Exception:
                        break
            except Exception:
                pass

            # We delete by recreating the DB or wiping data
            try:
                self.chroma_client.delete_collection("jarvis_facts")
                self.chroma_client.delete_collection("jarvis_conversations")
                self.chroma_client.delete_collection("jarvis_documents")
                self.facts_col = self.chroma_client.create_collection("jarvis_facts")
                self.convs_col = self.chroma_client.create_collection("jarvis_conversations")
                self.docs_col = self.chroma_client.create_collection("jarvis_documents")

                self.bm25_corpus = []
                self.bm25_metadata = []
                self.bm25_index = None
                self._save_bm25()

                # Clear durable memory queue as well
                import sqlite3
                try:
                    with sqlite3.connect(str(self.db_path)) as conn:
                        conn.execute("DELETE FROM memory_tasks")
                except Exception:
                    pass

                logging.info(f"Memory cleared completely across ChromaDB, BM25, and tasks queue (generation: {self.memory_generation_id}), sir.")
            except Exception as e:
                logging.error(f"Error clearing memory: {e}")
