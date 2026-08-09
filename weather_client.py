"""
Client for the National Weather Service (NWS) API.

The NWS API (api.weather.gov) is free, requires no API key, and returns
rich unstructured narrative text perfect for embedding:
- Active weather alerts with free-text descriptions and instructions
- Multi-day forecasts with narrative detailedForecast strings
- Hourly forecasts with narrative text

This client:
1. Resolves locations (city/state or lat/lon) to NWS grid points
2. Fetches active alerts and forecast discussions
3. Normalizes each into a document record for Lakebase ingestion
"""

import hashlib
import re
from datetime import datetime
from typing import Any

import requests


_BASE_URL = "https://api.weather.gov"
_DEFAULT_TIMEOUT = 30
_USER_AGENT = "Databricks-Weather-Intelligence/1.0"  # NWS requires a User-Agent


class WeatherClient:
    """Client for the National Weather Service API with location resolution and data normalization."""

    def __init__(self, base_url: str | None = None, timeout: int = _DEFAULT_TIMEOUT):
        self.base_url = (base_url or _BASE_URL).rstrip("/")
        self.timeout = timeout
        self._session = requests.Session()
        self._session.headers.update(
            {
                "User-Agent": _USER_AGENT,
                "Accept": "application/geo+json",
            }
        )

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """GET request with error handling."""
        resp = self._session.get(f"{self.base_url}{path}", params=params, timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()

    def resolve_location(self, location: str) -> dict | None:
        """
        Resolve a location string ("City, ST" or "lat,lon") to a NWS grid point.
        Returns {"lat": float, "lon": float, "office": str, "gridX": int, "gridY": int, "location": str}
        or None if resolution fails.
        """
        # Try parsing as lat,lon first
        latlon_match = re.match(r"^([\-\d\.]+)\s*,\s*([\-\d\.]+)$", location.strip())
        if latlon_match:
            lat, lon = float(latlon_match.group(1)), float(latlon_match.group(2))
        else:
            # Fallback: geocode the city/state string via a simple geocoding service
            # For this homework, we'll use a hardcoded mapping of common cities
            # In production, you'd use a proper geocoding API
            lat, lon = self._geocode_city(location)
            if lat is None or lon is None:
                return None

        try:
            # GET /points/{lat},{lon} to resolve to a grid point
            data = self.get(f"/points/{lat},{lon}")
            props = data.get("properties", {})
            
            return {
                "lat": lat,
                "lon": lon,
                "office": props.get("gridId"),
                "gridX": props.get("gridX"),
                "gridY": props.get("gridY"),
                "location": location,
                "forecast_url": props.get("forecast"),
                "forecast_hourly_url": props.get("forecastHourly"),
            }
        except requests.HTTPError:
            return None

    def _geocode_city(self, city_state: str) -> tuple[float | None, float | None]:
        """
        Simple hardcoded geocoding for common US cities.
        In production, use a proper geocoding service.
        """
        cities = {
            "chicago, il": (41.8781, -87.6298),
            "austin, tx": (30.2672, -97.7431),
            "new york, ny": (40.7128, -74.0060),
            "los angeles, ca": (34.0522, -118.2437),
            "seattle, wa": (47.6062, -122.3321),
            "miami, fl": (25.7617, -80.1918),
            "denver, co": (39.7392, -104.9903),
            "boston, ma": (42.3601, -71.0589),
            "san francisco, ca": (37.7749, -122.4194),
            "portland, or": (45.5152, -122.6784),
        }
        normalized = city_state.strip().lower()
        return cities.get(normalized, (None, None))

    def get_active_alerts(self, state: str | None = None, limit: int = 50) -> list[dict]:
        """
        Fetch active weather alerts, optionally filtered by state (2-letter code).
        Returns a list of normalized document records.
        """
        params = {"status": "actual", "limit": limit}
        if state:
            params["area"] = state.upper()

        try:
            data = self.get("/alerts/active", params=params)
            features = data.get("features", [])
            
            documents = []
            for feature in features:
                props = feature.get("properties", {})
                
                # Build narrative text from description + instruction
                narrative_parts = []
                if props.get("description"):
                    narrative_parts.append(props["description"])
                if props.get("instruction"):
                    narrative_parts.append(props["instruction"])
                narrative_text = "\n\n".join(narrative_parts)
                
                # Extract location from areaDesc
                location = props.get("areaDesc", "Unknown")
                
                # Use the alert ID as the stable dedup key
                alert_id = props.get("id") or self._generate_id(f"alert_{props.get('event')}_{props.get('effective')}")
                
                documents.append({
                    "id": alert_id,
                    "location": location,
                    "source_type": "alert",
                    "headline": props.get("headline") or props.get("event"),
                    "event": props.get("event"),
                    "narrative_text": narrative_text,
                    "issued_at": props.get("sent") or props.get("effective"),
                    "effective_at": props.get("effective"),
                    "expires_at": props.get("expires"),
                    "severity": props.get("severity"),
                    "urgency": props.get("urgency"),
                    "payload": props,
                    "synced_at": datetime.utcnow().isoformat(),
                })
            
            return documents
        except requests.HTTPError:
            return []

    def get_forecast(self, grid_info: dict) -> list[dict]:
        """
        Fetch forecast discussions for a resolved grid point.
        Returns a list of normalized document records (one per forecast period).
        """
        if not grid_info or not grid_info.get("forecast_url"):
            return []

        try:
            data = self.get(grid_info["forecast_url"].replace(self.base_url, ""))
            periods = data.get("properties", {}).get("periods", [])
            
            documents = []
            for period in periods:
                # Use location + period name + start time as stable ID
                period_id = self._generate_id(
                    f"forecast_{grid_info['location']}_{period.get('name')}_{period.get('startTime')}"
                )
                
                documents.append({
                    "id": period_id,
                    "location": grid_info["location"],
                    "source_type": "forecast",
                    "headline": period.get("name"),
                    "event": "Forecast",
                    "narrative_text": period.get("detailedForecast", ""),
                    "issued_at": period.get("startTime"),
                    "effective_at": period.get("startTime"),
                    "expires_at": period.get("endTime"),
                    "temperature": period.get("temperature"),
                    "temperature_unit": period.get("temperatureUnit"),
                    "wind_speed": period.get("windSpeed"),
                    "wind_direction": period.get("windDirection"),
                    "payload": period,
                    "synced_at": datetime.utcnow().isoformat(),
                })
            
            return documents
        except requests.HTTPError:
            return []

    def fetch_weather_documents(self, locations: list[str], limit: int = 50) -> list[dict]:
        """
        Given a list of locations (city/state or lat,lon), fetch both alerts and forecasts.
        Returns a combined list of normalized document records.
        """
        all_documents = []
        
        # Fetch active alerts for all locations (state-level filtering)
        # Extract unique states from locations
        states = set()
        for loc in locations:
            if "," in loc and len(loc.split(",")[-1].strip()) == 2:
                state = loc.split(",")[-1].strip()
                states.add(state)
        
        # Fetch alerts for each state
        for state in states:
            alerts = self.get_active_alerts(state=state, limit=limit)
            all_documents.extend(alerts)
        
        # Fetch forecasts for each specific location
        for location in locations:
            grid_info = self.resolve_location(location)
            if grid_info:
                forecasts = self.get_forecast(grid_info)
                all_documents.extend(forecasts)
        
        return all_documents

    def _generate_id(self, text: str) -> str:
        """Generate a stable hash ID from a text string."""
        return hashlib.sha256(text.encode()).hexdigest()[:32]
