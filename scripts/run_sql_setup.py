#!/usr/bin/env python3
"""
Run SQL setup scripts for Weather Intelligence Pipeline.

Prerequisites:
  pip install psycopg2-binary

Usage:
  # Option 1: Set environment variable
  export LAKEBASE_URL='postgresql://user:pass@host:5432/database'
  python scripts/run_sql_setup.py
  
  # Option 2: Use Databricks secrets (requires databricks-sdk)
  databricks secrets get --scope database --key lakebase-url
  python scripts/run_sql_setup.py
"""

import os
import sys

try:
    import psycopg2
except ImportError:
    print("Error: psycopg2 not installed")
    print("Please run: pip install psycopg2-binary")
    sys.exit(1)

# Get Lakebase URL from environment or secrets
lakebase_url = os.environ.get('LAKEBASE_URL')

if not lakebase_url:
    print("Attempting to fetch from Databricks secrets...")
    try:
        from databricks.sdk import WorkspaceClient
        import base64
        w = WorkspaceClient()
        secret = w.secrets.get_secret(scope='database', key='lakebase-url')
        lakebase_url = base64.b64decode(secret.value).decode('utf-8')
        print("✓ Retrieved connection URL from secrets")
    except Exception as e:
        print(f"Error: Could not get Lakebase URL from secrets: {e}")
        print("\nPlease set LAKEBASE_URL environment variable:")
        print("  export LAKEBASE_URL='postgresql://user:pass@host:5432/database'")
        sys.exit(1)

# SQL files to execute in order
sql_files = [
    'sql/05_setup_weather_documents_table.sql',
    'sql/06_setup_weather_embeddings_table.sql'
]

print("\n" + "="*70)
print("Weather Intelligence Pipeline - Database Setup")
print("="*70)

try:
    # Connect with autocommit for CREATE EXTENSION
    conn = psycopg2.connect(lakebase_url)
    conn.autocommit = True
    
    for sql_file in sql_files:
        print(f"\n📄 Executing {sql_file}")
        print("-" * 70)
        
        # Read SQL file
        try:
            with open(sql_file, 'r') as f:
                sql_content = f.read()
        except FileNotFoundError:
            print(f"  ✗ File not found: {sql_file}")
            print("  Make sure you're running from the project root directory")
            sys.exit(1)
        
        # Split into statements (simple split on semicolon)
        statements = []
        for stmt in sql_content.split(';'):
            stmt = stmt.strip()
            # Skip empty statements and comment-only blocks
            if stmt and not all(line.strip().startswith('--') or not line.strip() 
                              for line in stmt.split('\n')):
                statements.append(stmt)
        
        # Execute each statement
        with conn.cursor() as cur:
            for i, stmt in enumerate(statements, 1):
                # Get first line for display
                first_line = stmt.split('\n')[0].strip()[:60]
                print(f"  [{i}/{len(statements)}] {first_line}...")
                
                try:
                    cur.execute(stmt)
                    
                    # If statement returns results (e.g., verification query)
                    if cur.description:
                        results = cur.fetchall()
                        col_names = [desc[0] for desc in cur.description]
                        print(f"      ✓ Returned {len(results)} rows")
                        
                        # Display results in a simple table format
                        if results and len(results) <= 20:
                            for row in results:
                                row_dict = dict(zip(col_names, row))
                                print(f"        {row_dict}")
                    else:
                        print(f"      ✓ Success")
                        
                except Exception as e:
                    print(f"      ✗ Error: {e}")
                    conn.close()
                    sys.exit(1)
        
        print(f"  ✓ {sql_file} completed successfully")
    
    conn.close()
    
    print("\n" + "="*70)
    print("✓ Database setup complete!")
    print("="*70)
    print("\nNext steps:")
    print("  1. Start the Flask app: python app.py")
    print("  2. Sync weather data: curl -X POST http://localhost:5000/weather/sync")
    print("  3. Generate embeddings: python scripts/ingest_weather_embeddings.py")
    print("\nSee TEST_PLAN.md for full testing instructions.")
    
except psycopg2.Error as e:
    print(f"\n✗ Database error: {e}")
    sys.exit(1)
except KeyboardInterrupt:
    print("\n\nInterrupted by user")
    if 'conn' in locals():
        conn.close()
    sys.exit(1)
