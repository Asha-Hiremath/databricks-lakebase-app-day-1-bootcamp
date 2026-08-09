-- Setup script for weather_embeddings table
-- Run this manually in your Lakebase Postgres database before ingesting embeddings
-- This stores the vector embeddings for semantic search over weather documents

-- Enable pgvector extension
CREATE EXTENSION IF NOT EXISTS vector;

-- Create the embeddings table
-- Using 384 dimensions for sentence-transformers/all-MiniLM-L6-v2
CREATE TABLE IF NOT EXISTS weather_embeddings (
    id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL,  -- FK to weather_documents.id
    chunk_index INT NOT NULL DEFAULT 0,  -- 0 for non-chunked documents
    chunk_text TEXT NOT NULL,  -- The actual text chunk that was embedded
    embedding VECTOR(384) NOT NULL,  -- 384-dim vectors for all-MiniLM-L6-v2
    model_name TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    
    -- Ensure unique embeddings per document chunk
    UNIQUE(document_id, chunk_index)
);

-- Create HNSW index for fast cosine similarity search
-- This dramatically speeds up vector similarity queries
CREATE INDEX IF NOT EXISTS idx_weather_embeddings_embedding
ON weather_embeddings
USING hnsw (embedding vector_cosine_ops);

-- Index for joining back to documents
CREATE INDEX IF NOT EXISTS idx_weather_embeddings_document_id
ON weather_embeddings(document_id);

-- Verify the table was created
SELECT 
    table_name,
    column_name,
    data_type,
    udt_name
FROM information_schema.columns
WHERE table_name = 'weather_embeddings'
ORDER BY ordinal_position;
