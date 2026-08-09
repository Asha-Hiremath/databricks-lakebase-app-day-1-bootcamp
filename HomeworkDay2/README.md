# Weather Intelligence Homework - Day 2

**Unstructured Data → Lakebase Vector Search → REST API**

This folder contains all deliverables for the Weather Intelligence homework assignment, which builds an end-to-end pipeline for harvesting unstructured weather data from the National Weather Service API, vectorizing it with sentence-transformers, storing it in Lakebase Postgres with pgvector, and exposing semantic search via Flask REST endpoints.

---

## 📦 Deliverables

### 1️⃣ NWS API Client
**File:** `weather_client.py` (9.3 KB)

- Fetches unstructured weather text from the National Weather Service API (api.weather.gov)
- Resolves locations (city/state or lat/lon) to NWS grid points
- Fetches active alerts (Flash Flood Warnings, etc.) and multi-day forecasts
- Normalizes each into a document record with stable IDs
- Combines description + instruction fields for richer context
- **Key features:**
  - No API key required
  - Hardcoded geocoding for common US cities (production would use real service)
  - Handles HTTP errors gracefully
  - Generates stable dedup IDs (alert ID or location+timestamp hash)

### 2️⃣ Flask REST API
**File:** `app.py` (22.1 KB)

Updated Flask application with two new weather endpoints:

**POST /weather/sync**
- Accepts locations list and limit
- Fetches weather data via WeatherClient
- Upserts into `weather_documents` table
- ON CONFLICT DO NOTHING for deduplication
- Returns sync count and documents

**POST /weather/search**
- Accepts query string and top_k
- Embeds query using sentence-transformers
- Runs cosine similarity search via pgvector <=> operator
- Returns top_k matches with similarity scores
- Handles edge cases (empty query, invalid top_k, no embeddings)

### 3️⃣ Database Schema (DDL/Migration)
**Files:** 
- `sql/05_setup_weather_documents_table.sql` (1.5 KB)
- `sql/06_setup_weather_embeddings_table.sql` (1.5 KB)
- `lakebase.py` (1.9 KB) - Connection helper

**weather_documents table (17 columns):**
- `id` (TEXT PRIMARY KEY) - Stable dedup key
- `location` (TEXT) - City/state or lat/lon
- `source_type` (TEXT) - 'alert' or 'forecast'
- `headline`, `event` - Title/type
- `narrative_text` (TEXT) - Free-text body to embed
- `issued_at`, `effective_at`, `expires_at` (TIMESTAMPTZ)
- `severity`, `urgency` - Alert metadata
- `temperature`, `wind_speed` - Forecast metadata
- `payload` (JSONB) - Raw NWS response
- `synced_at` (TIMESTAMPTZ)
- **Indices:** source_type, location, issued_at

**weather_embeddings table:**
- `id` (SERIAL PRIMARY KEY)
- `document_id` (TEXT FK) - References weather_documents.id
- `chunk_index` (INTEGER) - 0-based chunk position
- `chunk_text` (TEXT) - The actual text chunk
- `embedding` (vector(384)) - 384-dim embedding from all-MiniLM-L6-v2
- `model_name` (TEXT) - 'all-MiniLM-L6-v2'
- `created_at` (TIMESTAMPTZ)
- **HNSW index** on embedding for fast cosine similarity search
- **Unique constraint** on (document_id, chunk_index)

### 4️⃣ Embedding Ingestion Script
**File:** `scripts/ingest_weather_embeddings.py` (8.9 KB)

psycopg2-based batch job that:
1. Reads unembedded documents from `weather_documents`
2. Chunks long text (CHUNK_SIZE=800, CHUNK_OVERLAP=100)
3. Embeds each chunk using sentence-transformers/all-MiniLM-L6-v2 (384-dim)
4. Batch inserts into `weather_embeddings` via `execute_values`
5. Array-to-vector casting for pgvector compatibility

**Key features:**
- Batch processing for efficiency
- Progress reporting
- Error handling and rollback
- No Spark JDBC (uses pure psycopg2)

### 5️⃣ Documentation
**Files:**
- `README_WEATHER.md` (17.2 KB) - Complete design documentation
- `TEST_PLAN.md` (5.5 KB) - End-to-end testing guide

**README_WEATHER.md covers:**
- Data source choice and rationale (why NWS API)
- Schema design decisions
- Chunking parameters (800/100) and reasoning
- Embedding model choice (all-MiniLM-L6-v2, 384-dim, matches news pipeline)
- End-to-end pipeline instructions
- Performance considerations (HNSW index, batch processing)
- Known limitations and future improvements

---

## 🛠️ Setup & Utility Scripts

**scripts/setup_weather_schema.py** (3.3 KB)
- Runs SQL DDL files to create tables
- Executed via psycopg2 against Lakebase Postgres
- Run this first before syncing data

**scripts/verify_schema.py** (4.3 KB)
- Verifies tables exist with correct columns
- Checks pgvector extension installed
- Shows row counts and indexes
- Suggests next steps based on current state

---

## 🏗️ Architecture

```
┌─────────────┐      ┌──────────────┐      ┌─────────────────┐
│ NWS API     │─────▶│ Weather      │─────▶│ Lakebase        │
│ (Public)    │      │ Client       │      │ Postgres        │
└─────────────┘      └──────────────┘      │ • documents     │
                                            │ • embeddings    │
                                            └─────────────────┘
                                                     │
                                                     ▼
┌─────────────┐      ┌──────────────┐      ┌─────────────────┐
│ User Query  │─────▶│ Flask API    │◀─────│ sentence-       │
│ "flood risk"│      │ /search      │      │ transformers    │
└─────────────┘      └──────────────┘      │ (embedding)     │
                            │               └─────────────────┘
                            ▼
                     ┌──────────────┐
                     │ pgvector     │
                     │ <=> search   │
                     │ (HNSW index) │
                     └──────────────┘
```

---

## 🚀 Quick Start

### Prerequisites
- Lakebase Postgres instance running
- Connection URL in Databricks secret: `scope='database', key='lakebase-url'`
- Python packages: `psycopg2-binary`, `sentence-transformers`, `flask`, `requests`

### Step 1: Set Up Schema
```bash
python scripts/setup_weather_schema.py
```

### Step 2: Sync Weather Data
```bash
# Start Flask app
python app.py

# In another terminal:
curl -X POST http://localhost:5000/weather/sync \
  -H "Content-Type: application/json" \
  -d '{
    "locations": ["Chicago, IL", "Austin, TX", "Miami, FL"],
    "limit": 20
  }'
```

### Step 3: Generate Embeddings
```bash
python scripts/ingest_weather_embeddings.py
```

### Step 4: Test Semantic Search
```bash
curl -X POST http://localhost:5000/weather/search \
  -H "Content-Type: application/json" \
  -d '{
    "query": "flash flood risk this weekend",
    "top_k": 5
  }'
```

See **TEST_PLAN.md** for detailed testing instructions, expected outputs, and validation checks.

---

## ✅ Homework Requirements Met

- [x] Harvest unstructured weather text from public API (NWS)
- [x] Vectorize text and load into Lakebase (Postgres + pgvector)
- [x] Add retrieval endpoint for semantic search
- [x] Design schema for documents + embeddings (mirroring ticker_news pattern)
- [x] Chunk long text and embed with matching dimensionality (384-dim)
- [x] Write batch job using psycopg2 (no Spark JDBC)
- [x] Implement cosine-similarity search using pgvector <=> operator
- [x] Document data source choice and design decisions
- [x] Provide end-to-end pipeline instructions

**Bonus Features Implemented:**
- [x] Deduplication via ON CONFLICT on document.id
- [x] HNSW index for fast similarity search
- [x] Comprehensive error handling & edge case management
- [x] Complete test plan with expected outcomes
- [x] Setup and verification utility scripts

---

## 📊 Project Stats

- **Total code:** 73.9 KB
- **Files:** 11 (10 deliverables + this README)
- **Tables:** 2 (weather_documents, weather_embeddings)
- **Endpoints:** 2 (POST /weather/sync, POST /weather/search)
- **Embedding model:** all-MiniLM-L6-v2 (384 dimensions)
- **Vector index:** HNSW (for sub-100ms similarity search)

---

## 📝 Known Limitations & Future Improvements

See **README_WEATHER.md** section "Known Limitations" for details:
- Hardcoded city geocoding (would use real geocoding service in production)
- Chunking may be overkill for short NWS text
- No real-time alert monitoring (would need scheduled job)
- Single embedding model (could support multi-model comparison)
- Basic error handling (production needs retry logic, circuit breakers)

---

## 📚 Additional Documentation

- **README_WEATHER.md** - Complete technical documentation
- **TEST_PLAN.md** - Step-by-step testing guide with curl commands
- See parent directory for reference implementations:
  - `massive_client.py` - Original ticker/news API client pattern
  - `notebooks/ingest_ticker_news_embeddings` - Original embedding pipeline

---

**Assignment completed:** ✅  
**Database tables created:** ✅  
**Ready for testing:** ✅
