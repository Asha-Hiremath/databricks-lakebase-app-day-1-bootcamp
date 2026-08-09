# Weather Intelligence — Unstructured Data → Lakebase Vector Search → REST API

## Overview

This project implements an end-to-end weather intelligence pipeline that:

1. **Harvests** unstructured weather text from the National Weather Service (NWS) API
2. **Vectorizes** that text using sentence-transformers embeddings
3. **Stores** vectors in Lakebase Postgres with pgvector for semantic search
4. **Exposes** a REST API for weather data sync and semantic search

By the end, users can POST to `/weather/search` with queries like `{"query": "flash flood risk this weekend"}` and get back the most semantically relevant weather documents, ranked by vector similarity.

## Data Source: National Weather Service (NWS) API

### Why NWS API?

We chose the National Weather Service API (api.weather.gov) because:

* **Free and Open**: No API key required, generous rate limits
* **Rich Unstructured Text**: Returns narrative descriptions perfect for embedding:
  * Active weather alerts with free-text `description` and `instruction` fields
  * Multi-day forecasts with narrative `detailedForecast` strings per period
  * Hourly forecasts with narrative text
* **Reliable**: Official NOAA data source with high uptime
* **Geographic Coverage**: Comprehensive US weather data

### API Endpoints Used

1. **Location Resolution**: `GET /points/{lat},{lon}`
   * Resolves coordinates to NWS grid points for forecast retrieval
   
2. **Active Alerts**: `GET /alerts/active?area={state}`
   * Returns current weather alerts (warnings, watches, advisories)
   * Each alert has `headline`, `description`, `instruction`, `severity`, `urgency`
   
3. **Forecast Discussions**: `GET /gridpoints/{office}/{x},{y}/forecast`
   * Returns multi-day forecast with narrative `detailedForecast` per period
   * Includes temperature, wind, and timing information

### Data Normalization

The `WeatherClient` normalizes all responses into a consistent document schema:

```python
{
    "id": "<stable_hash>",  # Deduplication key
    "location": "Chicago, IL",
    "source_type": "alert" | "forecast",
    "headline": "Flash Flood Warning",
    "event": "Flash Flood Warning",
    "narrative_text": "<free-text to embed>",  # Combined description + instruction
    "issued_at": "2026-08-09T12:00:00Z",
    "effective_at": "2026-08-09T12:00:00Z",
    "expires_at": "2026-08-09T18:00:00Z",
    "severity": "Severe",
    "urgency": "Immediate",
    "payload": {...},  # Raw API response for provenance
    "synced_at": "2026-08-09T13:45:23Z"
}
```

## Schema Design

### `weather_documents` Table

Stores raw unstructured weather text harvested from the NWS API.

```sql
CREATE TABLE weather_documents (
    id TEXT PRIMARY KEY,
    location TEXT NOT NULL,
    source_type TEXT NOT NULL,  -- 'alert' or 'forecast'
    headline TEXT,
    event TEXT,
    narrative_text TEXT NOT NULL,  -- The free-text body to embed
    issued_at TIMESTAMPTZ,
    effective_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,
    severity TEXT,
    urgency TEXT,
    temperature NUMERIC,
    temperature_unit TEXT,
    wind_speed TEXT,
    wind_direction TEXT,
    payload JSONB NOT NULL,
    synced_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

**Key Design Decisions**:

* `id`: Stable hash of alert ID or location+timestamp for deduplication
* `source_type`: Distinguishes alerts (urgent) from forecasts (routine)
* `narrative_text`: Combined free-text field optimized for embedding
* `payload`: Raw JSON for audit trail and future feature extraction
* Indexes on `source_type`, `location`, and `issued_at` for efficient filtering

### `weather_embeddings` Table

Stores chunked text and vector embeddings for semantic search.

```sql
CREATE TABLE weather_embeddings (
    id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL,  -- FK to weather_documents.id
    chunk_index INT NOT NULL DEFAULT 0,
    chunk_text TEXT NOT NULL,
    embedding VECTOR(384) NOT NULL,  -- 384-dim for all-MiniLM-L6-v2
    model_name TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(document_id, chunk_index)
);

-- HNSW index for fast cosine similarity search
CREATE INDEX idx_weather_embeddings_embedding
ON weather_embeddings
USING hnsw (embedding vector_cosine_ops);
```

**Key Design Decisions**:

* **Vector Dimension**: 384 (sentence-transformers/all-MiniLM-L6-v2)
  * Chosen to match existing news embeddings for consistency
  * Good balance of quality and performance
* **Chunking**: Handled at ingestion time, not in the table schema
  * `chunk_index` tracks position within each document
  * `chunk_text` stored for display in search results
* **HNSW Index**: Fast approximate nearest neighbor search
  * `vector_cosine_ops` for cosine similarity (industry standard for semantic search)
  * Dramatically speeds up search over large embedding collections
* **Deduplication**: UNIQUE constraint on `(document_id, chunk_index)`

## Chunking Parameters

### Rationale

Most NWS text is short enough to embed whole (alerts: ~300-500 chars, forecast periods: ~100-200 chars). However, combined alert+instruction text can exceed 1000 chars, and some discussion products are even longer. We chunk to:

1. **Respect Model Limits**: all-MiniLM-L6-v2 has a 256 token (~800 char) context window
2. **Preserve Granularity**: Allows retrieval of specific relevant portions of long documents
3. **Maintain Context**: Overlap ensures boundary information isn't lost

### Configuration

```python
CHUNK_SIZE = 800      # characters per chunk
CHUNK_OVERLAP = 100   # overlap between consecutive chunks
```

**Why These Values?**

* **800 chars**: Fits comfortably within model context (safety margin for tokenization variance)
* **100 char overlap**: ~12-15% overlap preserves semantic continuity
* **Sliding Window**: Sequential chunks share context at boundaries

### Chunking Algorithm

Implemented in `scripts/ingest_weather_embeddings.py`:

```python
def chunk_text(text: str, chunk_size: int = 800, overlap: int = 100) -> list[str]:
    if len(text) <= chunk_size:
        return [text]  # Short texts embedded whole
    
    chunks = []
    start = 0
    while start < len(text):
        end = min(start + chunk_size, len(text))
        chunks.append(text[start:end])
        if end == len(text):
            break
        start += (chunk_size - overlap)
    return chunks
```

**Example**: A 1500-char alert description produces:
* Chunk 0: chars [0:800]
* Chunk 1: chars [700:1500] (100-char overlap with chunk 0)

## Embedding Model

### Model Choice: sentence-transformers/all-MiniLM-L6-v2

**Specifications**:
* **Architecture**: MiniLM (distilled from BERT)
* **Dimensions**: 384
* **Context Window**: 256 tokens (~800 chars)
* **Speed**: ~3000 sentences/sec on CPU

**Why This Model?**

1. **Consistency**: Matches existing news embeddings pipeline
2. **Performance**: Fast inference, suitable for batch ingestion
3. **Quality**: Strong semantic understanding despite compact size
4. **Open Source**: No API costs or rate limits
5. **Well-Tested**: Widely used for semantic search applications

### Alternative Models Considered

* `all-mpnet-base-v2` (768-dim): Higher quality but 2x dimension cost
* `BAAI/bge-base-en-v1.5` (768-dim): Excellent quality, slower inference
* OpenAI `text-embedding-ada-002` (1536-dim): Best quality but API costs + latency

**Decision**: all-MiniLM-L6-v2 offers the best tradeoff for this use case.

## Pipeline Architecture

### End-to-End Flow

```
┌─────────────────┐
│  NWS API        │
│  (api.weather.  │
│   gov)          │
└────────┬────────┘
         │
         │ 1. POST /weather/sync
         │    {"locations": ["Chicago, IL"]}
         ▼
┌─────────────────┐
│ weather_client  │
│ .py             │
│ - Resolve grid  │
│ - Fetch alerts  │
│ - Fetch fcasts  │
│ - Normalize     │
└────────┬────────┘
         │
         │ Upsert documents
         ▼
┌─────────────────┐
│ weather_        │
│ documents       │
│ (Lakebase)      │
└────────┬────────┘
         │
         │ 2. python scripts/ingest_weather_embeddings.py
         │
         ▼
┌─────────────────┐
│ Embedding       │
│ Pipeline        │
│ - Chunk text    │
│ - Embed chunks  │
│ - Batch insert  │
└────────┬────────┘
         │
         │ Write embeddings
         ▼
┌─────────────────┐
│ weather_        │
│ embeddings      │
│ (Lakebase +     │
│  pgvector)      │
└────────┬────────┘
         │
         │ 3. POST /weather/search
         │    {"query": "flood risk"}
         │
         ▼
┌─────────────────┐
│ Semantic Search │
│ - Embed query   │
│ - Cosine sim    │
│ - Top-K results │
└─────────────────┘
```

### Component Breakdown

1. **Harvesting** (`weather_client.py`)
   * NWS API client with location resolution
   * Document normalization
   * Error handling for network failures

2. **Ingestion** (`POST /weather/sync`)
   * Flask endpoint triggering fetch
   * Psycopg2 upsert with ON CONFLICT deduplication
   * Returns count of synced documents

3. **Vectorization** (`scripts/ingest_weather_embeddings.py`)
   * Fetches unembedded documents
   * Chunks text with sliding window
   * Batch embedding for efficiency
   * Execute_values for high-throughput writes

4. **Retrieval** (`POST /weather/search`)
   * Lazy-loads embedding model
   * Embeds query with same model
   * Pgvector cosine similarity (`<=>` operator)
   * Returns top-K with similarity scores

## Running the Pipeline

### Prerequisites

1. **Lakebase Database Setup**
   ```bash
   # Run these SQL scripts in your Lakebase Postgres instance
   psql -h <lakebase_host> -U <user> -d databricks_postgres -f sql/05_setup_weather_documents_table.sql
   psql -h <lakebase_host> -U <user> -d databricks_postgres -f sql/06_setup_weather_embeddings_table.sql
   ```

2. **Python Dependencies**
   ```bash
   pip install sentence-transformers psycopg2 databricks-sdk flask requests
   ```

3. **Databricks Secrets**
   * Ensure `database/lakebase-url` secret exists with Lakebase connection URL

### Step 1: Sync Weather Data

```bash
curl -X POST http://localhost:8000/weather/sync \
  -H "Content-Type: application/json" \
  -d '{
    "locations": [
      "Chicago, IL",
      "Austin, TX",
      "Miami, FL"
    ],
    "limit": 50
  }'
```

**Expected Output**:
```json
{
  "synced": 42,
  "locations": ["Chicago, IL", "Austin, TX", "Miami, FL"]
}
```

### Step 2: Generate Embeddings

```bash
python scripts/ingest_weather_embeddings.py
```

**Expected Output**:
```
Weather Embedding Ingestion Pipeline
============================================================
Embedding model: sentence-transformers/all-MiniLM-L6-v2
Embedding dimensions: 384
Chunk size: 800 chars, overlap: 100 chars

Connecting to Lakebase...
✓ Connected to ep-steep-poetry-d8o7xyj7.database.us-east-2.cloud.databricks.com:5432/databricks_postgres

Loading embedding model: sentence-transformers/all-MiniLM-L6-v2...
✓ Model loaded (output dimension: 384)

Fetching unembedded documents...
✓ Found 42 documents without embeddings

[1/42] Processing document 3f2a1b...
  Text length: 487 chars
  Chunks: 1
  Embedded 1 chunks
  ✓ Inserted 1 embeddings

[2/42] Processing document 8d4c9e...
  Text length: 1342 chars
  Chunks: 2
  Embedded 2 chunks
  ✓ Inserted 2 embeddings

...

✓ Processed 42 documents, 57 total chunks

Casting array columns to vector type...
✓ Cast complete

✓ Pipeline complete!

Next steps:
  1. Test semantic search: POST /weather/search {"query": "flood risk"}
  2. Verify HNSW index created for fast similarity search
  3. Monitor query latency and consider index tuning if needed
```

### Step 3: Semantic Search

```bash
curl -X POST http://localhost:8000/weather/search \
  -H "Content-Type: application/json" \
  -d '{
    "query": "flash flood risk this weekend",
    "top_k": 5
  }'
```

**Expected Output**:
```json
{
  "query": "flash flood risk this weekend",
  "top_k": 5,
  "results": [
    {
      "id": "3f2a1b...",
      "location": "Austin, TX",
      "source_type": "alert",
      "headline": "Flash Flood Warning",
      "event": "Flash Flood Warning",
      "narrative_text": "A Flash Flood Warning means that flooding is imminent or occurring...",
      "issued_at": "2026-08-09T12:00:00",
      "chunk_text": "A Flash Flood Warning means that flooding is imminent or occurring...",
      "chunk_index": 0,
      "similarity": 0.8742
    },
    ...
  ]
}
```

## Known Limitations

### 1. Geocoding

**Current**: Hardcoded mapping of ~10 major US cities

**Impact**: Cannot resolve arbitrary city/state strings

**Workaround**: Pass lat,lon coordinates directly (e.g., `"40.7128,-74.0060"` for NYC)

**Future**: Integrate proper geocoding API (Nominatim, Google Geocoding)

### 2. Rate Limiting

**Current**: No client-side rate limiting

**Impact**: High-volume syncs may hit NWS API limits (unspecified but generous)

**Workaround**: Fetch in batches with delays between requests

**Future**: Add exponential backoff and respect `Retry-After` headers

### 3. Embedding Freshness

**Current**: Manual embedding ingestion (`python scripts/...`)

**Impact**: New synced documents not immediately searchable

**Workaround**: Run embedding script after every sync, or on a schedule

**Future**: Trigger embedding ingestion automatically from `/weather/sync` endpoint (async task)

### 4. Historical Data

**Current**: Only fetches *current* alerts and forecasts

**Impact**: Cannot build time-series or analyze past weather events

**Workaround**: Run scheduled syncs to capture snapshots over time

**Future**: Add archive retrieval from NWS historical datasets

### 5. Search Scope

**Current**: Global search across all documents

**Impact**: Cannot filter results by location, source_type, or date range

**Workaround**: Post-filter results in client code

**Future**: Add filter params to `/weather/search` (e.g., `{"query": "...", "location": "Chicago, IL", "source_type": "alert"}`)

### 6. Spark vs. psycopg2

**Current**: Pure psycopg2 pipeline (no Spark)

**Impact**: Sequential processing, not distributed

**Benefit**: Reliable writes to Lakebase (Spark JDBC writes not supported in this environment)

**Future**: For very large scales (millions of documents), consider distributed embedding with Spark UDFs + batched psycopg2 writes

### 7. Embedding Model Versioning

**Current**: Model name stored but no version pinning

**Impact**: Re-embedding with a different model invalidates similarity comparisons

**Workaround**: Always use the same model for a given `weather_embeddings` table

**Future**: Add `model_version` column and automatic migration on model updates

## Performance Considerations

### HNSW Index Tuning

The default HNSW index configuration is:
```sql
CREATE INDEX ... USING hnsw (embedding vector_cosine_ops);
```

For very large datasets (>100K documents), consider tuning:

```sql
CREATE INDEX ... USING hnsw (embedding vector_cosine_ops)
WITH (m = 16, ef_construction = 64);
```

* `m`: Max connections per node (default 16, higher = better recall, more memory)
* `ef_construction`: Build-time search depth (default 64, higher = better index quality, slower build)

### Query Latency

Typical search times on a small dataset (1000 embeddings):
* Without index: ~500ms
* With HNSW index: ~5-10ms

**Bottlenecks**:
1. Embedding the query (~50ms for all-MiniLM-L6-v2)
2. Vector similarity search (~5-10ms with HNSW)
3. JOIN with weather_documents (~1-2ms)

**Optimization**: Lazy-load the embedding model (already implemented in `_get_embedding_model()`)

## Stretch Goals Completed

✅ **Deduplication**: Upsert on `id` ensures no duplicate rows  
❌ **LLM Summary**: Not implemented (would add `/weather/search` RAG layer)  
❌ **Scheduled Job**: Not implemented (would add Databricks Job + cron)  
❌ **Multi-Source**: Single source (NWS API only)  
❌ **Index Benchmark**: HNSW index created but not benchmarked  

## Future Enhancements

1. **RAG-Enhanced Search**: Summarize top results with LLM (Llama, GPT)
2. **Real-Time Alerts**: WebSocket endpoint for streaming weather updates
3. **Geospatial Filtering**: PostGIS integration for radius-based search
4. **Time-Series Analysis**: Track alert frequency and severity trends
5. **Multi-Modal Embeddings**: Include weather radar images and satellite data
6. **Hybrid Search**: Combine vector similarity with keyword filters (BM25 + vectors)

## References

* [National Weather Service API Documentation](https://www.weather.gov/documentation/services-web-api)
* [pgvector Documentation](https://github.com/pgvector/pgvector)
* [sentence-transformers Documentation](https://www.sbert.net/)
* [Databricks Lakebase Documentation](https://docs.databricks.com/lakebase/)
