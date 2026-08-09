"""
Databricks App boilerplate:
- Serves a small Flask API
- Reads/writes to Lakebase (Databricks-managed Postgres) via lakebase.py
- Pulls data from the Massive API via massive_client.py and syncs it into Lakebase

Run locally:
    python app.py
Deploy as a Databricks App using app.yaml.
"""

import logging
import os
import re

import requests
from databricks.sdk import WorkspaceClient
from flask import Flask, jsonify, render_template, request

import lakebase
from massive_client import MassiveClient
from weather_client import WeatherClient

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("massive-app")

app = Flask(__name__)
_w = WorkspaceClient()

TABLE_NAME = os.environ.get("MASSIVE_TABLE_NAME", "massive_records")
WATCHLIST_TABLE_NAME = os.environ.get("WATCHLIST_TABLE_NAME", "watchlist")
NEWS_TABLE_NAME = os.environ.get("NEWS_TABLE_NAME", "ticker_news")
WEATHER_DOCUMENTS_TABLE = os.environ.get("WEATHER_DOCUMENTS_TABLE", "weather_documents")
WEATHER_EMBEDDINGS_TABLE = os.environ.get("WEATHER_EMBEDDINGS_TABLE", "weather_embeddings")

# Initialize embedding model for weather search (loaded once at startup)
_embedding_model = None

def _get_embedding_model():
    """Lazy-load the sentence-transformers model for weather search."""
    global _embedding_model
    if _embedding_model is None:
        from sentence_transformers import SentenceTransformer
        _embedding_model = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2")
    return _embedding_model

# Basic stock ticker shape check: 1-10 uppercase letters, with an optional
# ".X" or ".XX" share-class suffix (e.g. "BRK.B"). This rejects obviously
# malformed input before we even call the Massive API.
_TICKER_RE = re.compile(r"^[A-Z]{1,10}(\.[A-Z]{1,2})?$")


def ensure_table():
    """Create the destination table in Lakebase if it doesn't exist yet."""
    lakebase.run_write(
        f"""
        CREATE TABLE IF NOT EXISTS {TABLE_NAME} (
            id TEXT PRIMARY KEY,
            payload JSONB NOT NULL,
            synced_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )


def ensure_watchlist_table():
    """Create the watchlist table in Lakebase if it doesn't exist yet."""
    lakebase.run_write(
        f"""
        CREATE TABLE IF NOT EXISTS {WATCHLIST_TABLE_NAME} (
            symbol TEXT NOT NULL,
            email TEXT NOT NULL,
            latest_price NUMERIC,
            open_price NUMERIC,
            high NUMERIC,
            low NUMERIC,
            volume BIGINT,
            price_change_pct NUMERIC,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (symbol, email)
        )
        """
    )
    # Add new columns to existing table if they don't exist
    lakebase.run_write(
        f"ALTER TABLE {WATCHLIST_TABLE_NAME} ADD COLUMN IF NOT EXISTS open_price NUMERIC"
    )
    lakebase.run_write(
        f"ALTER TABLE {WATCHLIST_TABLE_NAME} ADD COLUMN IF NOT EXISTS high NUMERIC"
    )
    lakebase.run_write(
        f"ALTER TABLE {WATCHLIST_TABLE_NAME} ADD COLUMN IF NOT EXISTS low NUMERIC"
    )
    lakebase.run_write(
        f"ALTER TABLE {WATCHLIST_TABLE_NAME} ADD COLUMN IF NOT EXISTS volume BIGINT"
    )
    lakebase.run_write(
        f"ALTER TABLE {WATCHLIST_TABLE_NAME} ADD COLUMN IF NOT EXISTS price_change_pct NUMERIC"
    )


def ensure_news_table():
    """Create the news table in Lakebase if it doesn't exist yet."""
    lakebase.run_write(
        f"""
        CREATE TABLE IF NOT EXISTS {NEWS_TABLE_NAME} (
            symbol TEXT NOT NULL,
            news_id TEXT NOT NULL,
            title TEXT,
            publisher TEXT,
            article_url TEXT,
            published_utc TIMESTAMPTZ,
            fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (symbol, news_id)
        )
        """
    )


def _current_user_email() -> str:
    """
    Resolve the current user's email so the watchlist can be personalized.

    Databricks Apps inject the logged-in user's identity via the
    X-Forwarded-Email header on every request. Fall back to the Databricks
    SDK's current_user API for local development where that header isn't set.
    """
    header_email = request.headers.get("X-Forwarded-Email")
    if header_email:
        return header_email
    return _w.current_user.me().user_name


def _extract_stock_data(data: dict) -> dict | None:
    """
    Extract stock price data from Massive API (Polygon.io) response.
    The /v2/aggs/ticker/{symbol}/prev endpoint returns:
    {"results": [{"o": open, "c": close, "h": high, "l": low, "v": volume}]}
    """
    if not data or not isinstance(data, dict):
        return None
    
    results = data.get("results", [])
    if not results or not isinstance(results, list) or len(results) == 0:
        return None
    
    result = results[0]
    return {
        "open": result.get("o"),
        "close": result.get("c"),
        "high": result.get("h"),
        "low": result.get("l"),
        "volume": result.get("v")
    }


@app.route("/healthz")
def healthz():
    return jsonify({"status": "ok"})


@app.errorhandler(Exception)
def handle_exception(err):
    """Ensure all unhandled errors return JSON (not an HTML error page),
    so the frontend's resp.json() call never chokes on HTML."""
    logger.exception("Unhandled exception while processing request")
    status_code = getattr(err, "code", 500)
    if not isinstance(status_code, int):
        status_code = 500
    return jsonify({"error": str(err)}), status_code


@app.route("/")
def index():
    """Simple UI to submit a list of stock symbols to sync from Massive."""
    return render_template("index.html")


@app.route("/records")
def list_records():
    """Read records already synced into Lakebase."""
    limit = int(request.args.get("limit", 100))
    rows = lakebase.run_query(
        f"SELECT id, payload, synced_at FROM {TABLE_NAME} ORDER BY synced_at DESC LIMIT %s",
        (limit,),
    )
    return jsonify(rows)


@app.route("/sync", methods=["POST"])
def sync_from_massive():
    """
    Pull data from the Massive API (paginated, potentially huge dataset) and
    upsert it into Lakebase in batches.
    """
    ensure_table()
    client = MassiveClient()

    path = request.json.get("path", "/records") if request.is_json else "/records"
    batch_size = int(request.args.get("batch_size", 500))

    batch = []
    total = 0
    for item in client.paginated_get(path):
        batch.append(item)
        if len(batch) >= batch_size:
            total += _upsert_batch(batch)
            batch = []

    if batch:
        total += _upsert_batch(batch)

    return jsonify({"synced": total})


@app.route("/watchlist", methods=["GET"])
def get_watchlist():
    """Return the current user's watchlist symbols, with their last known price."""
    ensure_watchlist_table()
    email = _current_user_email()
    rows = lakebase.run_query(
        f"SELECT symbol, email, latest_price, open_price, high, low, volume, price_change_pct, updated_at FROM {WATCHLIST_TABLE_NAME} "
        f"WHERE email = %s ORDER BY symbol ASC",
        (email,),
    )
    return jsonify(rows)


@app.route("/watchlist", methods=["POST"])
def add_to_watchlist():
    """
    Fetch the latest price for a single stock symbol from Massive using
    exactly ONE API call (see MassiveClient.get_latest_price), then add/
    update that symbol on the watchlist in Lakebase.
    """
    ensure_watchlist_table()

    if request.is_json:
        symbol = request.json.get("symbol", "")
    else:
        symbol = request.form.get("symbol", "")

    symbol = symbol.strip().upper() if isinstance(symbol, str) else ""

    if not symbol or not _TICKER_RE.match(symbol):
        return jsonify({"error": f"Invalid ticker symbol: {symbol!r}"}), 400

    client = MassiveClient()
    try:
        data = client.get_latest_price(symbol)  # <-- single API call, latest price only
    except requests.HTTPError:
        # Massive returns a 404/4xx for tickers it doesn't recognize.
        return jsonify({"error": f"Unknown ticker symbol: {symbol}"}), 400

    stock_data = _extract_stock_data(data)
    if stock_data is None or stock_data.get('close') is None:
        # No usable price in the response (e.g. delisted/invalid ticker
        # that still 200s with an empty result set) - don't add it.
        return jsonify({"error": f"No price data available for ticker: {symbol}"}), 400

    email = _current_user_email()

    # Calculate price change percentage
    price_change_pct = None
    if stock_data.get('close') and stock_data.get('open'):
        price_change_pct = ((stock_data['close'] - stock_data['open']) / stock_data['open']) * 100

    lakebase.run_write(
        f"""
        INSERT INTO {WATCHLIST_TABLE_NAME} 
        (symbol, email, latest_price, open_price, high, low, volume, price_change_pct, updated_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, now())
        ON CONFLICT (symbol, email) DO UPDATE
            SET latest_price = EXCLUDED.latest_price,
                open_price = EXCLUDED.open_price,
                high = EXCLUDED.high,
                low = EXCLUDED.low,
                volume = EXCLUDED.volume,
                price_change_pct = EXCLUDED.price_change_pct,
                updated_at = EXCLUDED.updated_at
        """,
        (symbol, email, stock_data['close'], stock_data.get('open'), 
         stock_data.get('high'), stock_data.get('low'), stock_data.get('volume'), price_change_pct),
    )

    return jsonify({
        "symbol": symbol, 
        "email": email, 
        "latest_price": stock_data['close'],
        "price_change_pct": price_change_pct,
        "volume": stock_data.get('volume'),
        "high": stock_data.get('high'),
        "low": stock_data.get('low')
    })


@app.route("/watchlist/<symbol>", methods=["DELETE"])
def delete_from_watchlist(symbol):
    """Remove a symbol from the current user's watchlist."""
    ensure_watchlist_table()
    
    symbol = symbol.strip().upper() if isinstance(symbol, str) else ""
    if not symbol:
        return jsonify({"error": "Symbol is required"}), 400
    
    email = _current_user_email()
    
    lakebase.run_write(
        f"DELETE FROM {WATCHLIST_TABLE_NAME} WHERE symbol = %s AND email = %s",
        (symbol, email),
    )
    
    return jsonify({"symbol": symbol, "deleted": True})


@app.route("/news/<symbol>", methods=["GET"])
def get_ticker_news(symbol):
    """Fetch and store news for a ticker symbol."""
    ensure_news_table()
    
    symbol = symbol.strip().upper() if isinstance(symbol, str) else ""
    if not symbol or not _TICKER_RE.match(symbol):
        return jsonify({"error": f"Invalid ticker symbol: {symbol!r}"}), 400
    
    client = MassiveClient()
    try:
        data = client.get_ticker_news(symbol, limit=10)
    except requests.HTTPError as e:
        return jsonify({"error": f"Failed to fetch news: {str(e)}"}), 400
    
    # Extract news articles from API response
    results = data.get("results", [])
    if not results:
        return jsonify({"symbol": symbol, "news": []})
    
    # Store news in database
    for article in results:
        try:
            lakebase.run_write(
                f"""
                INSERT INTO {NEWS_TABLE_NAME} 
                (symbol, news_id, title, publisher, article_url, published_utc, fetched_at)
                VALUES (%s, %s, %s, %s, %s, %s, now())
                ON CONFLICT (symbol, news_id) DO NOTHING
                """,
                (
                    symbol,
                    article.get('id', ''),
                    article.get('title', ''),
                    article.get('publisher', {}).get('name', ''),
                    article.get('article_url', ''),
                    article.get('published_utc', None),
                ),
            )
        except Exception as e:
            logger.warning(f"Failed to store news article: {e}")
    
    # Return latest news from database
    rows = lakebase.run_query(
        f"SELECT title, publisher, article_url, published_utc FROM {NEWS_TABLE_NAME} "
        f"WHERE symbol = %s ORDER BY published_utc DESC LIMIT 10",
        (symbol,),
    )
    
    return jsonify({"symbol": symbol, "news": rows})


def _extract_latest_price(data: dict) -> float | None:
    """Pull the trade price out of the Massive 'previous close' response shape.

    The /v2/aggs/ticker/{symbol}/prev endpoint returns "results" as a LIST
    containing a single aggregate bar (not a dict), e.g.:
        {"status": "OK", "resultsCount": 1, "results": [{"c": 148.845, ...}]}
    Previously this code treated "results" as a dict, so isinstance(results, dict)
    was always False for this endpoint's real shape and the price silently
    resolved to None. Unwrap the list here, and check "status"/"resultsCount"
    so invalid tickers (empty results) are detected instead of "succeeding"
    with a null price.

    Adjust the key lookup here if the real Massive API returns a different
    field name for the traded/close price.
    """
    if not isinstance(data, dict):
        return None
    if data.get("status") not in (None, "OK") or data.get("resultsCount") == 0:
        return None
    results = data.get("results", data)
    if isinstance(results, list):
        results = results[0] if results else None
    if isinstance(results, dict):
        for key in ("c", "p", "price", "last_price", "vw"):
            if key in results:
                return results[key]
    return None


def _upsert_batch(items: list[dict]) -> int:
    """Upsert a batch of Massive API items into Lakebase, one statement per row.

    For very large batches, consider psycopg2.extras.execute_values for
    higher throughput instead of per-row execute calls.
    """
    import json as _json

    count = 0
    with lakebase.get_connection() as conn:
        with conn.cursor() as cur:
            for item in items:
                cur.execute(
                    f"""
                    INSERT INTO {TABLE_NAME} (id, payload, synced_at)
                    VALUES (%s, %s, now())
                    ON CONFLICT (id) DO UPDATE
                        SET payload = EXCLUDED.payload,
                            synced_at = EXCLUDED.synced_at
                    """,
                    (str(item.get("id")), _json.dumps(item)),
                )
                count += 1
            conn.commit()
    return count


# ============================================================================
# Weather Intelligence Endpoints
# ============================================================================

@app.route("/weather/sync", methods=["POST"])
def sync_weather():
    """
    Fetch weather data from the National Weather Service API for given locations,
    normalize into documents, and upsert into the weather_documents table.
    
    Body: {"locations": ["Chicago, IL", "Austin, TX"], "limit": 50}
    """
    if not request.is_json:
        return jsonify({"error": "Request must be JSON"}), 400
    
    locations = request.json.get("locations", [])
    limit = int(request.json.get("limit", 50))
    
    if not locations or not isinstance(locations, list):
        return jsonify({"error": "locations must be a non-empty list"}), 400
    
    try:
        # Fetch weather documents from NWS API
        client = WeatherClient()
        documents = client.fetch_weather_documents(locations, limit=limit)
        
        if not documents:
            return jsonify({"synced": 0, "message": "No weather data found for the given locations"})
        
        # Upsert into weather_documents table
        import json as _json
        count = 0
        with lakebase.get_connection() as conn:
            with conn.cursor() as cur:
                for doc in documents:
                    cur.execute(
                        f"""
                        INSERT INTO {WEATHER_DOCUMENTS_TABLE} (
                            id, location, source_type, headline, event, narrative_text,
                            issued_at, effective_at, expires_at, severity, urgency,
                            temperature, temperature_unit, wind_speed, wind_direction,
                            payload, synced_at
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now()
                        )
                        ON CONFLICT (id) DO UPDATE SET
                            location = EXCLUDED.location,
                            source_type = EXCLUDED.source_type,
                            headline = EXCLUDED.headline,
                            event = EXCLUDED.event,
                            narrative_text = EXCLUDED.narrative_text,
                            issued_at = EXCLUDED.issued_at,
                            effective_at = EXCLUDED.effective_at,
                            expires_at = EXCLUDED.expires_at,
                            severity = EXCLUDED.severity,
                            urgency = EXCLUDED.urgency,
                            temperature = EXCLUDED.temperature,
                            temperature_unit = EXCLUDED.temperature_unit,
                            wind_speed = EXCLUDED.wind_speed,
                            wind_direction = EXCLUDED.wind_direction,
                            payload = EXCLUDED.payload,
                            synced_at = now()
                        """,
                        (
                            doc.get("id"),
                            doc.get("location"),
                            doc.get("source_type"),
                            doc.get("headline"),
                            doc.get("event"),
                            doc.get("narrative_text"),
                            doc.get("issued_at"),
                            doc.get("effective_at"),
                            doc.get("expires_at"),
                            doc.get("severity"),
                            doc.get("urgency"),
                            doc.get("temperature"),
                            doc.get("temperature_unit"),
                            doc.get("wind_speed"),
                            doc.get("wind_direction"),
                            _json.dumps(doc.get("payload", {})),
                        ),
                    )
                    count += 1
                conn.commit()
        
        logger.info(f"Synced {count} weather documents for locations: {locations}")
        return jsonify({"synced": count, "locations": locations})
    
    except Exception as e:
        logger.exception("Error syncing weather data")
        return jsonify({"error": str(e)}), 500


@app.route("/weather/search", methods=["POST"])
def search_weather():
    """
    Semantic search over weather embeddings using pgvector cosine similarity.
    
    Body: {"query": "flash flood risk this weekend", "top_k": 5}
    """
    if not request.is_json:
        return jsonify({"error": "Request must be JSON"}), 400
    
    query = request.json.get("query", "")
    top_k = int(request.json.get("top_k", 5))
    
    if not query or not isinstance(query, str):
        return jsonify({"error": "query must be a non-empty string"}), 400
    
    # Clamp top_k to reasonable bounds
    top_k = max(1, min(top_k, 20))
    
    try:
        # Embed the query
        model = _get_embedding_model()
        query_vector = model.encode([query])[0].tolist()
        
        # Format as PostgreSQL array literal
        vector_str = '{' + ','.join(str(float(x)) for x in query_vector) + '}'
        
        # Run cosine similarity search against weather_embeddings
        with lakebase.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT 
                        d.id,
                        d.location,
                        d.source_type,
                        d.headline,
                        d.event,
                        d.narrative_text,
                        d.issued_at,
                        e.chunk_text,
                        e.chunk_index,
                        1 - (e.embedding <=> %s::vector) AS similarity
                    FROM {WEATHER_EMBEDDINGS_TABLE} e
                    JOIN {WEATHER_DOCUMENTS_TABLE} d ON d.id = e.document_id
                    ORDER BY e.embedding <=> %s::vector
                    LIMIT %s
                    """,
                    (vector_str, vector_str, top_k),
                )
                results = cur.fetchall()
        
        if not results:
            return jsonify({
                "query": query,
                "results": [],
                "message": "No embeddings found. Run the embedding ingestion script first."
            })
        
        # Format results
        formatted_results = [
            {
                "id": row["id"],
                "location": row["location"],
                "source_type": row["source_type"],
                "headline": row["headline"],
                "event": row["event"],
                "narrative_text": row["narrative_text"],
                "issued_at": row["issued_at"].isoformat() if row["issued_at"] else None,
                "chunk_text": row["chunk_text"],
                "chunk_index": row["chunk_index"],
                "similarity": float(row["similarity"]),
            }
            for row in results
        ]
        
        logger.info(f"Weather search for '{query}' returned {len(formatted_results)} results")
        return jsonify({"query": query, "top_k": top_k, "results": formatted_results})
    
    except Exception as e:
        logger.exception("Error searching weather embeddings")
        return jsonify({"error": str(e)}), 500


if __name__ == '__main__':
    host = os.getenv('FLASK_RUN_HOST', '0.0.0.0')
    port = int(os.getenv('FLASK_RUN_PORT', 8000))
    app.run(debug=True, host=host, port=port)
    print(f"Flask app running on http://{host}:{port}")