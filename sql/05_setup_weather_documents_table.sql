-- Setup script for weather_documents table
-- Run this manually in your Lakebase Postgres database before syncing weather data
-- This stores the raw unstructured weather text harvested from the NWS API

CREATE TABLE IF NOT EXISTS weather_documents (
    id TEXT PRIMARY KEY,
    location TEXT NOT NULL,
    source_type TEXT NOT NULL,  -- 'alert' or 'forecast'
    headline TEXT,
    event TEXT,  -- e.g., 'Flash Flood Warning', 'Forecast'
    narrative_text TEXT NOT NULL,  -- The free-text body to embed
    issued_at TIMESTAMPTZ,
    effective_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,
    -- Additional alert-specific fields
    severity TEXT,
    urgency TEXT,
    -- Additional forecast-specific fields
    temperature NUMERIC,
    temperature_unit TEXT,
    wind_speed TEXT,
    wind_direction TEXT,
    -- Raw payload and sync metadata
    payload JSONB NOT NULL,
    synced_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Index for filtering by source type
CREATE INDEX IF NOT EXISTS idx_weather_documents_source_type
ON weather_documents(source_type);

-- Index for filtering by location
CREATE INDEX IF NOT EXISTS idx_weather_documents_location
ON weather_documents(location);

-- Index for time-based queries
CREATE INDEX IF NOT EXISTS idx_weather_documents_issued_at
ON weather_documents(issued_at DESC);

-- Verify the table was created
SELECT 
    table_name,
    column_name,
    data_type,
    udt_name
FROM information_schema.columns
WHERE table_name = 'weather_documents'
ORDER BY ordinal_position;
