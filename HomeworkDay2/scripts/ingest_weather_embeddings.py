#!/usr/bin/env python3
"""
Weather Document Embedding Ingestion Script

This script:
1. Reads unembedded weather documents from the weather_documents table in Lakebase
2. Chunks narrative_text for documents longer than CHUNK_SIZE (sliding window pattern)
3. Embeds each chunk using sentence-transformers/all-MiniLM-L6-v2 (384-dim)
4. Writes embeddings into the weather_embeddings table using psycopg2

Usage:
    python scripts/ingest_weather_embeddings.py

Requirements:
    - weather_documents table populated via POST /weather/sync
    - weather_embeddings table created via sql/06_setup_weather_embeddings_table.sql
    - sentence-transformers, psycopg2, and databricks-sdk installed
"""

import base64
import os
from datetime import datetime
from urllib.parse import urlparse

import psycopg2
from psycopg2.extras import execute_values
from databricks.sdk import WorkspaceClient
from sentence_transformers import SentenceTransformer

# Configuration
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
EMBEDDING_DIM = 384
CHUNK_SIZE = 800  # characters per chunk
CHUNK_OVERLAP = 100  # overlap between chunks
BATCH_SIZE = 32  # embedding batch size

WEATHER_DOCUMENTS_TABLE = os.environ.get("WEATHER_DOCUMENTS_TABLE", "weather_documents")
WEATHER_EMBEDDINGS_TABLE = os.environ.get("WEATHER_EMBEDDINGS_TABLE", "weather_embeddings")


def get_lakebase_url() -> str:
    """Fetch and decode the Lakebase connection URL from Databricks secrets."""
    w = WorkspaceClient()
    secret = w.secrets.get_secret(scope="database", key="lakebase-url")
    return base64.b64decode(secret.value).decode("utf-8")


def parse_connection_url(url: str) -> dict:
    """Parse a Postgres connection URL into component parts."""
    parsed = urlparse(url)
    return {
        "host": parsed.hostname,
        "port": parsed.port or 5432,
        "dbname": parsed.path.lstrip("/"),
        "user": parsed.username,
        "password": parsed.password,
    }


def chunk_text(text: str, chunk_size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """
    Split text into overlapping chunks using a sliding window.
    
    For short texts (< chunk_size), returns the text as a single chunk.
    For long texts, creates overlapping chunks to preserve context at boundaries.
    """
    if len(text) <= chunk_size:
        return [text]
    
    chunks = []
    start = 0
    while start < len(text):
        end = min(start + chunk_size, len(text))
        chunks.append(text[start:end])
        
        # Stop if we've reached the end
        if end == len(text):
            break
        
        # Move forward by (chunk_size - overlap) for next chunk
        start += (chunk_size - overlap)
    
    return chunks


def fetch_unembedded_documents(conn) -> list[dict]:
    """
    Fetch documents from weather_documents that don't yet have embeddings.
    
    Returns a list of dicts with id, narrative_text.
    """
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT d.id, d.narrative_text
            FROM {WEATHER_DOCUMENTS_TABLE} d
            LEFT JOIN {WEATHER_EMBEDDINGS_TABLE} e ON d.id = e.document_id
            WHERE e.id IS NULL
            AND d.narrative_text IS NOT NULL
            AND length(d.narrative_text) > 0
            ORDER BY d.synced_at DESC
            """
        )
        return cur.fetchall()


def embed_chunks(model: SentenceTransformer, chunks: list[str], batch_size: int = BATCH_SIZE) -> list[list[float]]:
    """
    Embed a list of text chunks in batches for memory efficiency.
    
    Returns a list of 384-dim embeddings (one per chunk).
    """
    all_embeddings = []
    for i in range(0, len(chunks), batch_size):
        batch = chunks[i:i+batch_size]
        vectors = model.encode(batch, show_progress_bar=False)
        all_embeddings.extend(vectors.tolist())
    return all_embeddings


def insert_embeddings(conn, document_id: str, chunks: list[str], embeddings: list[list[float]], model_name: str):
    """
    Insert embeddings into weather_embeddings table using execute_values for batch efficiency.
    
    Each embedding gets a unique id = document_id_chunk_index.
    """
    if len(chunks) != len(embeddings):
        raise ValueError(f"Chunk count ({len(chunks)}) != embedding count ({len(embeddings)})")
    
    # Prepare data tuples
    now = datetime.now()
    insert_data = [
        (
            f"{document_id}_{idx}",  # id
            document_id,  # document_id
            idx,  # chunk_index
            chunk_text,  # chunk_text
            '{' + ','.join(str(float(x)) for x in embedding) + '}',  # embedding as array literal
            model_name,  # model_name
            now,  # created_at
        )
        for idx, (chunk_text, embedding) in enumerate(zip(chunks, embeddings))
    ]
    
    with conn.cursor() as cur:
        insert_sql = f"""
            INSERT INTO {WEATHER_EMBEDDINGS_TABLE} (
                id, document_id, chunk_index, chunk_text, embedding, model_name, created_at
            ) VALUES %s
            ON CONFLICT (document_id, chunk_index) DO UPDATE SET
                chunk_text = EXCLUDED.chunk_text,
                embedding = EXCLUDED.embedding,
                model_name = EXCLUDED.model_name,
                created_at = EXCLUDED.created_at
        """
        
        template = "(%s, %s, %s, %s, %s::double precision[], %s, %s)"
        execute_values(cur, insert_sql, insert_data, template=template, page_size=100)
        conn.commit()


def cast_arrays_to_vectors(conn):
    """
    Cast double precision[] arrays to vector type.
    
    This is required because psycopg2 doesn't natively support the pgvector type,
    so we insert as arrays and then cast in-place.
    """
    with conn.cursor() as cur:
        cur.execute(
            f"""
            UPDATE {WEATHER_EMBEDDINGS_TABLE}
            SET embedding = embedding::vector
            WHERE embedding IS NOT NULL
            """
        )
        conn.commit()


def main():
    print("Weather Embedding Ingestion Pipeline")
    print("="*60)
    print(f"Embedding model: {EMBEDDING_MODEL}")
    print(f"Embedding dimensions: {EMBEDDING_DIM}")
    print(f"Chunk size: {CHUNK_SIZE} chars, overlap: {CHUNK_OVERLAP} chars")
    print()
    
    # Connect to Lakebase
    print("Connecting to Lakebase...")
    lakebase_url = get_lakebase_url()
    conn_params = parse_connection_url(lakebase_url)
    conn_params["sslmode"] = "require"
    conn = psycopg2.connect(**conn_params)
    print(f"✓ Connected to {conn_params['host']}:{conn_params['port']}/{conn_params['dbname']}")
    print()
    
    # Load embedding model
    print(f"Loading embedding model: {EMBEDDING_MODEL}...")
    # Set HuggingFace cache to avoid permission issues
    os.environ["HF_HOME"] = "/tmp/.cache/huggingface"
    os.environ["TRANSFORMERS_CACHE"] = "/tmp/.cache/huggingface"
    os.environ["HF_HUB_CACHE"] = "/tmp/.cache/huggingface"
    model = SentenceTransformer(EMBEDDING_MODEL, cache_folder="/tmp/.cache/huggingface")
    print(f"✓ Model loaded (output dimension: {model.get_sentence_embedding_dimension()})")
    print()
    
    # Fetch unembedded documents
    print("Fetching unembedded documents...")
    documents = fetch_unembedded_documents(conn)
    print(f"✓ Found {len(documents)} documents without embeddings")
    
    if len(documents) == 0:
        print("\nNo documents to process. Exiting.")
        conn.close()
        return
    
    print()
    
    # Process each document
    total_chunks = 0
    for i, doc in enumerate(documents, 1):
        doc_id = doc["id"]
        narrative_text = doc["narrative_text"]
        
        print(f"[{i}/{len(documents)}] Processing document {doc_id}...")
        print(f"  Text length: {len(narrative_text)} chars")
        
        # Chunk the text
        chunks = chunk_text(narrative_text)
        print(f"  Chunks: {len(chunks)}")
        
        # Embed the chunks
        embeddings = embed_chunks(model, chunks)
        print(f"  Embedded {len(embeddings)} chunks")
        
        # Insert into database
        insert_embeddings(conn, doc_id, chunks, embeddings, EMBEDDING_MODEL)
        print(f"  ✓ Inserted {len(embeddings)} embeddings")
        
        total_chunks += len(chunks)
    
    print()
    print(f"✓ Processed {len(documents)} documents, {total_chunks} total chunks")
    print()
    
    # Cast arrays to vectors
    print("Casting array columns to vector type...")
    cast_arrays_to_vectors(conn)
    print("✓ Cast complete")
    print()
    
    # Cleanup
    conn.close()
    print("✓ Pipeline complete!")
    print()
    print("Next steps:")
    print("  1. Test semantic search: POST /weather/search {\"query\": \"flood risk\"}")
    print("  2. Verify HNSW index created for fast similarity search")
    print("  3. Monitor query latency and consider index tuning if needed")


if __name__ == "__main__":
    main()
