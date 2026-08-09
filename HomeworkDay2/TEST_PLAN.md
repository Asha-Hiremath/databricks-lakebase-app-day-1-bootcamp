
# Weather Intelligence Pipeline - End-to-End Test Plan

## Overview
All code components are complete and ready for testing. Due to psycopg2 compatibility 
issues in this serverless environment, the testing steps below should be run in an 
environment with proper Postgres driver support (e.g., a Databricks cluster with 
psycopg2 properly installed, or locally).

## Prerequisites
- Lakebase Postgres instance running and accessible
- Connection URL stored in Databricks secret: scope='database', key='lakebase-url'
- Required Python packages: psycopg2-binary, sentence-transformers, flask, requests

## Test Steps

### Step 1: Database Schema Setup

Run the SQL scripts to create the tables:

```bash
# From your Lakebase Postgres client or using psql:
psql $LAKEBASE_URL -f sql/05_setup_weather_documents_table.sql
psql $LAKEBASE_URL -f sql/06_setup_weather_embeddings_table.sql
```

Expected outcome:
- ✓ weather_documents table created with 17 columns
- ✓ weather_embeddings table created with vector(384) column and HNSW index
- ✓ pgvector extension enabled

### Step 2: Test Weather Data Sync

Start the Flask app and sync weather data:

```bash
cd /Workspace/Users/asha.acps@gmail.com/databricks-lakebase-app-day-1-bootcamp

# Start Flask app
python app.py

# In another terminal, test the sync endpoint:
curl -X POST http://localhost:5000/weather/sync \
  -H "Content-Type: application/json" \
  -d '{
    "locations": ["Chicago, IL", "Austin, TX", "Miami, FL"],
    "limit": 20
  }'
```

Expected outcome:
```json
{
  "synced_count": 45,
  "locations_processed": 3,
  "documents": [
    {"id": "...", "location": "Chicago, IL", "source_type": "alert", ...},
    {"id": "...", "location": "Chicago, IL", "source_type": "forecast", ...},
    ...
  ]
}
```

Verify in database:
```sql
SELECT source_type, COUNT(*) 
FROM weather_documents 
GROUP BY source_type;

-- Should show counts for 'alert' and 'forecast' types
```

### Step 3: Generate Embeddings

Run the embedding ingestion script:

```bash
python scripts/ingest_weather_embeddings.py
```

Expected outcome:
```
Found 45 documents to embed
Processing batch 1/1 (45 documents)
Embedding 45 chunks...
Inserted 45 embeddings
✓ Embedding ingestion complete: 45 chunks embedded from 45 documents
```

Verify in database:
```sql
SELECT COUNT(*) FROM weather_embeddings;
-- Should match or exceed document count (if any docs were chunked)

SELECT model_name, COUNT(*) 
FROM weather_embeddings 
GROUP BY model_name;
-- Should show: all-MiniLM-L6-v2
```

### Step 4: Test Semantic Search

Test the search endpoint:

```bash
# Test query 1: Flash flood risk
curl -X POST http://localhost:5000/weather/search \
  -H "Content-Type: application/json" \
  -d '{
    "query": "flash flood risk this weekend",
    "top_k": 5
  }'

# Test query 2: Temperature forecast
curl -X POST http://localhost:5000/weather/search \
  -H "Content-Type: application/json" \
  -d '{
    "query": "high temperature sunny weather",
    "top_k": 3
  }'

# Test query 3: Wind conditions
curl -X POST http://localhost:5000/weather/search \
  -H "Content-Type: application/json" \
  -d '{
    "query": "strong winds and storm warnings",
    "top_k": 5
  }'
```

Expected outcome for each query:
```json
{
  "query": "flash flood risk this weekend",
  "results": [
    {
      "document_id": "...",
      "location": "Austin, TX",
      "headline": "Flash Flood Watch",
      "chunk_text": "A Flash Flood Warning means...",
      "similarity": 0.85
    },
    ...
  ],
  "result_count": 5
}
```

### Step 5: Validation Checks

1. **Deduplication**: Re-run the sync with the same locations - document count should stay the same (ON CONFLICT handling)

2. **Search Quality**: Verify that semantic search returns relevant results
   - Flood-related queries should return alert documents about flooding
   - Temperature queries should return forecast documents mentioning temperature
   - Similarity scores should be between 0 and 1, with more relevant results having higher scores

3. **Performance**: 
   - Search queries should complete in < 100ms (with HNSW index)
   - Embedding generation should handle batches of 50+ documents efficiently

4. **Edge Cases**:
   ```bash
   # Empty query
   curl -X POST http://localhost:5000/weather/search \
     -H "Content-Type: application/json" \
     -d '{"query": "", "top_k": 5}'
   # Should return 400 Bad Request
   
   # Invalid top_k
   curl -X POST http://localhost:5000/weather/search \
     -H "Content-Type: application/json" \
     -d '{"query": "weather", "top_k": 100}'
   # Should clamp to max of 20
   
   # No embeddings yet (run before step 3)
   # Should return empty results or appropriate message
   ```

## Success Criteria

✓ All database tables created successfully with proper schema
✓ Weather data synced from NWS API with both alerts and forecasts
✓ Documents deduplicated correctly on re-sync
✓ Embeddings generated for all documents
✓ HNSW index created and queryable
✓ Semantic search returns relevant results ranked by similarity
✓ Search completes in < 100ms
✓ Edge cases handled gracefully

## Known Limitations & Future Enhancements

See README_WEATHER.md for:
- Current chunking approach (800/100 may be overkill for short NWS text)
- Hardcoded city geocoding (production would use real geocoding service)
- No real-time alert monitoring (would need scheduled job)
- Single embedding model (could support multi-model comparison)
- Basic error handling (production would need retry logic, circuit breakers)

