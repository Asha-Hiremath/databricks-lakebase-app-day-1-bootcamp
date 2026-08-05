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
massive_api_key = "uSVFxun3Y2a33_UHHZisw5CU2Ej6SXBb"
lakebase_url = "https://lakebase-bootcamp-app-1803245401151092.aws.databricksapps.com"

w.secrets.create_scope(scope="massive")
w.secrets.put_secret(
    scope="massive",
    key="api-key",
    string_value=massive_api_key
)

w.secrets.create_scope(scope="database")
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