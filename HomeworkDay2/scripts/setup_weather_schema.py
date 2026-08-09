#!/usr/bin/env python3
"""
Setup script to create weather_documents and weather_embeddings tables in Lakebase Postgres.

This script reads the SQL files and executes them against your Lakebase Postgres database
via psycopg2, NOT in Databricks Spark SQL.

Usage:
    python scripts/setup_weather_schema.py
"""

import sys
import os
from pathlib import Path

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

import lakebase

def run_sql_file(filepath: str) -> None:
    """Read and execute a SQL file against Lakebase Postgres."""
    print(f"\nExecuting {filepath}...")
    
    with open(filepath, 'r') as f:
        sql = f.read()
    
    # Split by semicolons to execute statements separately
    # (Postgres doesn't like multiple statements in one execute)
    statements = [s.strip() for s in sql.split(';') if s.strip()]
    
    with lakebase.get_connection() as conn:
        with conn.cursor() as cur:
            for i, statement in enumerate(statements, 1):
                # Skip empty statements
                if not statement or statement.startswith('--'):
                    continue
                    
                try:
                    cur.execute(statement)
                    conn.commit()
                    
                    # If this is a SELECT, show results
                    if statement.strip().upper().startswith('SELECT'):
                        results = cur.fetchall()
                        if results:
                            print(f"  Statement {i} results:")
                            for row in results:
                                print(f"    {dict(row)}")
                    else:
                        print(f"  ✓ Statement {i} executed successfully")
                        
                except Exception as e:
                    print(f"  ✗ Statement {i} failed: {e}")
                    conn.rollback()
                    raise
    
    print(f"✓ {filepath} completed successfully")

def main():
    """Set up weather schema in Lakebase Postgres."""
    print("=" * 70)
    print("Weather Intelligence Schema Setup")
    print("=" * 70)
    
    # Get the project root (parent of scripts/)
    project_root = Path(__file__).parent.parent
    
    # SQL files to execute in order
    sql_files = [
        project_root / "sql" / "05_setup_weather_documents_table.sql",
        project_root / "sql" / "06_setup_weather_embeddings_table.sql",
    ]
    
    try:
        for sql_file in sql_files:
            if not sql_file.exists():
                print(f"✗ SQL file not found: {sql_file}")
                sys.exit(1)
            
            run_sql_file(str(sql_file))
        
        print("\n" + "=" * 70)
        print("✅ Schema setup complete!")
        print("=" * 70)
        print("\nNext steps:")
        print("  1. Start Flask app: python app.py")
        print("  2. Sync weather data: POST /weather/sync")
        print("  3. Generate embeddings: python scripts/ingest_weather_embeddings.py")
        print("  4. Test search: POST /weather/search")
        
    except Exception as e:
        print(f"\n✗ Schema setup failed: {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()
