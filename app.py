import streamlit as st
from databricks import sql
import os

# App title
st.title("Customer Service Analytics Dashboard")
st.write("Welcome to your Databricks App!")

# Sidebar
st.sidebar.header("Configuration")
st.sidebar.write("Connected to: customer_service catalog")

# Main content
st.header("📊 Overview")

col1, col2, col3 = st.columns(3)

with col1:
    st.metric(label="Total Interactions", value="1,023")

with col2:
    st.metric(label="Products", value="553")

with col3:
    st.metric(label="Policies", value="6")

# Data section
st.header("📈 Customer Service Data")

st.info("This is a starter template. Connect to your Unity Catalog tables to display real data.")

# Sample section
with st.expander("💡 How to connect to your data"):
    st.code("""
# Example: Query Unity Catalog tables
from databricks import sql
import os

with sql.connect(
    server_hostname=os.getenv("DATABRICKS_SERVER_HOSTNAME"),
    http_path=os.getenv("DATABRICKS_HTTP_PATH"),
    access_token=os.getenv("DATABRICKS_TOKEN")
) as connection:
    with connection.cursor() as cursor:
        cursor.execute("SELECT * FROM customer_service.agentic_schema.cust_service_data LIMIT 10")
        result = cursor.fetchall()
        st.dataframe(result)
    """, language="python")

# Footer
st.divider()
st.caption("Built with Databricks Apps 🚀")
