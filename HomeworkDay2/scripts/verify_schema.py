#!/usr/bin/env python3
"""
Verify weather schema setup in Lakebase Postgres.
Run this after creating tables to confirm everything is correct.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import lakebase

def main():
    print("=" * 70)
    print("VERIFYING WEATHER TABLES IN LAKEBASE POSTGRES")
    print("=" * 70)

    # Check weather_documents table
    print("\n1. Checking weather_documents table...")
    result = lakebase.run_query("""
        SELECT 
            column_name,
            data_type,
            is_nullable
        FROM information_schema.columns
        WHERE table_name = 'weather_documents'
        ORDER BY ordinal_position
    """)

    if result:
        print(f"   ✓ weather_documents table exists with {len(result)} columns:")
        for row in result:
            nullable = "NULL" if row['is_nullable'] == 'YES' else "NOT NULL"
            print(f"     - {row['column_name']:<20} {row['data_type']:<15} {nullable}")
    else:
        print("   ✗ weather_documents table NOT FOUND")
        return False

    # Check weather_embeddings table
    print("\n2. Checking weather_embeddings table...")
    result = lakebase.run_query("""
        SELECT 
            column_name,
            data_type,
            is_nullable
        FROM information_schema.columns
        WHERE table_name = 'weather_embeddings'
        ORDER BY ordinal_position
    """)

    if result:
        print(f"   ✓ weather_embeddings table exists with {len(result)} columns:")
        for row in result:
            nullable = "NULL" if row['is_nullable'] == 'YES' else "NOT NULL"
            print(f"     - {row['column_name']:<20} {row['data_type']:<15} {nullable}")
    else:
        print("   ✗ weather_embeddings table NOT FOUND")
        return False

    # Check for pgvector extension
    print("\n3. Checking pgvector extension...")
    result = lakebase.run_query("""
        SELECT extname, extversion 
        FROM pg_extension 
        WHERE extname = 'vector'
    """)

    if result:
        print(f"   ✓ pgvector extension installed (version {result[0]['extversion']})")
    else:
        print("   ✗ pgvector extension NOT FOUND")
        return False

    # Check indexes
    print("\n4. Checking indexes...")
    result = lakebase.run_query("""
        SELECT 
            tablename,
            indexname,
            indexdef
        FROM pg_indexes
        WHERE tablename IN ('weather_documents', 'weather_embeddings')
        ORDER BY tablename, indexname
    """)

    if result:
        print(f"   ✓ Found {len(result)} indexes:")
        for row in result:
            print(f"     - {row['tablename']}.{row['indexname']}")
            if 'hnsw' in row['indexdef'].lower():
                print(f"       (HNSW vector index for fast similarity search ⚡)")
    else:
        print("   ⚠ No indexes found")

    # Check row counts
    print("\n5. Checking current row counts...")
    docs_count = lakebase.run_query("SELECT COUNT(*) as count FROM weather_documents")
    emb_count = lakebase.run_query("SELECT COUNT(*) as count FROM weather_embeddings")

    print(f"   • weather_documents: {docs_count[0]['count']} rows")
    print(f"   • weather_embeddings: {emb_count[0]['count']} rows")

    print("\n" + "=" * 70)
    print("✅ SCHEMA VERIFICATION COMPLETE")
    print("=" * 70)
    
    if docs_count[0]['count'] == 0:
        print("\n📝 Next: Sync weather data")
        print("   curl -X POST http://localhost:5000/weather/sync \\")
        print("     -H 'Content-Type: application/json' \\")
        print("     -d '{\"locations\": [\"Chicago, IL\", \"Austin, TX\"], \"limit\": 20}'")
    elif emb_count[0]['count'] == 0:
        print("\n📝 Next: Generate embeddings")
        print("   python scripts/ingest_weather_embeddings.py")
    else:
        print("\n📝 Next: Test semantic search")
        print("   curl -X POST http://localhost:5000/weather/search \\")
        print("     -H 'Content-Type: application/json' \\")
        print("     -d '{\"query\": \"flash flood risk\", \"top_k\": 5}'")
    
    return True

if __name__ == "__main__":
    try:
        success = main()
        sys.exit(0 if success else 1)
    except Exception as e:
        print(f"\n✗ Verification failed: {e}")
        sys.exit(1)
