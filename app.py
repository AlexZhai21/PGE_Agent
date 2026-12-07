"""Local engineer workflow and read-only archive of earlier assessments."""

import streamlit as st
import streamlit.components.v1 as components

from pge_agent.models import ProjectRecord
from pge_agent.orchestration.ui import forecast_session
from pge_agent.reporting import render_report
from pge_agent.storage import RunStore


st.set_page_config(page_title="Transmission-line forecast", layout="wide")
st.title("Transmission-line forecast")
store = RunStore()
forecast, archive = st.tabs(["Forecast session", "Earlier reports"])
with forecast:
    forecast_session(store, ProjectRecord(), (), (), False)

with archive:
    saved = store.list()
    if saved:
        selected = st.selectbox("Earlier report", saved, format_func=lambda row: f"{row[2]} | {row[1]}")
        run = store.get(selected[0])
        html = render_report(run)
        st.download_button("Download archived HTML", html, f"{run.run_id}.html", "text/html")
        st.download_button("Download archived JSON", run.model_dump_json(indent=2), f"{run.run_id}.json", "application/json")
        components.html(html, height=760, scrolling=True)
    else:
        st.info("No earlier reports in this local archive.")
