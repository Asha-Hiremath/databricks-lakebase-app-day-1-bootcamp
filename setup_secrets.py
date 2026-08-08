"""
One-time setup script: creates the Databricks secret scope and stores the
Massive API key. Run this locally (with the Databricks CLI configured) or
from a notebook - never commit the resulting secret value anywhere.

Usage:
    python setup_secrets.py
"""
from databricks.sdk import WorkspaceClient
from databricks.sdk.service import workspace
import getpass

w = WorkspaceClient()

# TODO: Fill in your values below
massive_api_key = "zS0NPjicQLW2Au4qA7UTpB1jq89D1Csb"
lakebase_url = "postgresql://BootCamp_user:npg_lEp3LzgXZ0Bh@ep-steep-poetry-d8o7xyj7.database.us-east-2.cloud.databricks.com/databricks_postgres?sslmode=require"

try:
    w.secrets.create_scope(scope="massive")
except Exception:
    pass  # Scope already exists
w.secrets.put_secret(
    scope="massive",
    key="api-key",
    string_value=massive_api_key
)

try:
    w.secrets.create_scope(scope="database")
except Exception:
    pass  # Scope already exists
w.secrets.put_secret(
    scope="database",
    key="lakebase-url",
    string_value=lakebase_url
)


w.secrets.put_acl(
    scope="database",
    principal="users",
    permission=workspace.AclPermission.READ,
)

w.secrets.put_acl(
    scope="massive",
    principal="users",
    permission=workspace.AclPermission.READ,
)