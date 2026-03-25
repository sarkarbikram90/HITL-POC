"""
AI-L1 Auto-Remediation — Operator Console (Streamlit)
======================================================
Human-in-the-Loop approval interface for the remediation system.
"""
import json
import time
import requests
import streamlit as st
from datetime import datetime

# ── Config ────────────────────────────────────────────────────────────────────
API_BASE = "http://localhost:8008"
SAMPLE_TICKETS_PATH = "../data/sample_tickets.json"

# ── Page setup ────────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="AI-L1 Remediation Console",
    page_icon="🛡️",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── Custom CSS ────────────────────────────────────────────────────────────────
st.markdown("""
<style>
  @import url('https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;600&family=Inter:wght@400;500;600;700&display=swap');

  html, body, [class*="css"] { font-family: 'Inter', sans-serif; }
  code, pre, .stCode { font-family: 'JetBrains Mono', monospace !important; }

  /* Dark terminal card */
  .terminal-card {
    background: #0d1117;
    border: 1px solid #30363d;
    border-radius: 8px;
    padding: 1rem 1.25rem;
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.82rem;
    color: #e6edf3;
    white-space: pre-wrap;
    max-height: 340px;
    overflow-y: auto;
    line-height: 1.6;
  }

  .cmd-line::before { content: "$ "; color: #3fb950; font-weight: 600; }
  .cmd-line         { color: #79c0ff; margin: 0.15rem 0; }

  /* Severity badges */
  .badge-critical { background:#ff4444;  color:#fff; padding:2px 8px; border-radius:4px; font-size:0.75rem; font-weight:700; }
  .badge-high     { background:#ff8800;  color:#fff; padding:2px 8px; border-radius:4px; font-size:0.75rem; font-weight:700; }
  .badge-medium   { background:#f0ad00;  color:#000; padding:2px 8px; border-radius:4px; font-size:0.75rem; font-weight:700; }
  .badge-low      { background:#26a641;  color:#fff; padding:2px 8px; border-radius:4px; font-size:0.75rem; font-weight:700; }

  /* Section header */
  .section-header {
    font-size: 0.7rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.12em;
    color: #8b949e;
    margin-bottom: 0.35rem;
    margin-top: 1rem;
  }

  /* Confidence bar */
  .conf-bar-wrap { background: #21262d; border-radius: 4px; height: 8px; margin: 4px 0 10px; }
  .conf-bar      { height: 8px; border-radius: 4px; transition: width 0.4s ease; }

  /* Status pill */
  .status-pending  { color: #f0ad00; font-weight:600; }
  .status-approved { color: #3fb950; font-weight:600; }
  .status-rejected { color: #f85149; font-weight:600; }
  .status-executed { color: #79c0ff; font-weight:600; }

  /* Top bar */
  .topbar {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 10px 0 18px;
    border-bottom: 1px solid #21262d;
    margin-bottom: 20px;
  }
  .topbar h1 { font-size: 1.3rem; font-weight: 700; margin: 0; }
  .topbar .subtitle { font-size: 0.82rem; color: #8b949e; }

  /* Table tweaks */
  [data-testid="stDataFrame"] { border: 1px solid #30363d !important; border-radius: 6px !important; }

  /* Button overrides */
  .stButton > button[kind="primary"]    { background: #238636; border-color: #2ea043; }
  .stButton > button[kind="secondary"]  { background: #21262d; color: #e6edf3; border-color: #30363d; }
  .stButton > button:hover              { opacity: 0.88; }
</style>
""", unsafe_allow_html=True)


# ── Helpers ───────────────────────────────────────────────────────────────────
def api(method: str, path: str, **kwargs):
    try:
        resp = getattr(requests, method)(f"{API_BASE}{path}", timeout=30, **kwargs)
        resp.raise_for_status()
        return resp.json(), None
    except requests.exceptions.ConnectionError:
        return None, "❌ Cannot connect to API. Is the backend running? (`uvicorn main:app`)"
    except requests.exceptions.HTTPError as e:
        try:
            detail = e.response.json().get("detail", str(e))
        except Exception:
            detail = str(e)
        return None, f"API error: {detail}"
    except Exception as e:
        return None, str(e)


def conf_color(c: float) -> str:
    if c >= 0.85:  return "#3fb950"
    if c >= 0.65:  return "#f0ad00"
    return "#f85149"


def severity_badge(sev: str) -> str:
    cls = f"badge-{sev.lower()}"
    return f'<span class="{cls}">{sev.upper()}</span>'


def status_span(status: str) -> str:
    return f'<span class="status-{status}">{status.replace("_"," ").title()}</span>'


def fmt_commands_terminal(commands: list[str]) -> str:
    lines = []
    for cmd in commands:
        lines.append(f'<span class="cmd-line">{cmd}</span>')
    return "\n".join(lines)


def load_sample_tickets():
    try:
        with open(SAMPLE_TICKETS_PATH) as f:
            return json.load(f)
    except Exception:
        return []


# ── Sidebar ───────────────────────────────────────────────────────────────────
with st.sidebar:
    st.markdown("## 🛡️ AI-L1 Console")
    st.caption("Auto-Remediation · HITL Approval")
    st.divider()

    page = st.radio(
        "Navigation",
        ["📥 Submit Ticket", "🔍 Review Incidents", "📊 Feedback Stats"],
        label_visibility="collapsed",
    )
    st.divider()

    # API health
    health, err = api("get", "/health")
    if health:
        st.success("API Online", icon="✅")
    else:
        st.error("API Offline", icon="🔴")

    st.caption(f"API: `{API_BASE}`")
    st.caption("Set `LLM_PROVIDER=anthropic` in `.env` for live LLM calls.")


# ══════════════════════════════════════════════════════════════════════════════
# PAGE: Submit Ticket
# ══════════════════════════════════════════════════════════════════════════════
if page == "📥 Submit Ticket":
    st.markdown("""
    <div class="topbar">
      <div>
        <h1>📥 Submit Incident Ticket</h1>
        <div class="subtitle">Ingest a ticket and receive LLM-powered remediation analysis</div>
      </div>
    </div>
    """, unsafe_allow_html=True)

    col_form, col_result = st.columns([1, 1], gap="large")

    with col_form:
        st.markdown('<div class="section-header">Ticket Input</div>', unsafe_allow_html=True)

        # Pre-fill from sample
        samples = load_sample_tickets()
        sample_labels = ["— custom —"] + [f"{t['ticket_id']} — {t['short_description'][:50]}" for t in samples]
        chosen_idx = st.selectbox("Load sample ticket", range(len(sample_labels)), format_func=lambda i: sample_labels[i])

        if chosen_idx > 0:
            sel = samples[chosen_idx - 1]
        else:
            sel = {}

        with st.form("ticket_form"):
            ticket_id         = st.text_input("Ticket ID *",           value=sel.get("ticket_id", "INC0099999"))
            short_description = st.text_input("Short Description *",   value=sel.get("short_description", ""))
            description       = st.text_area( "Full Description *",    value=sel.get("description", ""), height=130)

            c1, c2 = st.columns(2)
            with c1:
                priority  = st.selectbox("Priority", ["P1","P2","P3","P4"], index=["P1","P2","P3","P4"].index(sel.get("priority","P2")))
            with c2:
                service   = st.text_input("Service",        value=sel.get("service", ""))

            affected_host = st.text_input("Affected Host",  value=sel.get("affected_host", ""))
            submitted     = st.form_submit_button("🚀 Analyze Ticket", use_container_width=True, type="primary")

        if submitted:
            if not ticket_id or not short_description or not description:
                st.error("Ticket ID, Short Description, and Description are required.")
            else:
                payload = {
                    "ticket_id": ticket_id,
                    "short_description": short_description,
                    "description": description,
                    "priority": priority,
                    "service": service,
                    "affected_host": affected_host,
                }
                with st.spinner("🤖 Running LLM analysis…"):
                    result, err = api("post", "/ticket", json=payload)

                if err:
                    st.error(err)
                elif result:
                    st.session_state["last_analysis"] = result
                    st.success(f"✅ Ticket `{ticket_id}` analyzed successfully!")

    # ── Results panel ──────────────────────────────────────────────────────────
    with col_result:
        analysis = st.session_state.get("last_analysis")

        if not analysis:
            st.info("Submit a ticket on the left to see the LLM analysis here.")
        else:
            plan = analysis["remediation_plan"]
            llm  = plan["llm_analysis"]
            tick = plan["ticket"]
            conf = llm["confidence"]

            st.markdown('<div class="section-header">LLM Analysis Result</div>', unsafe_allow_html=True)

            # Header info
            c1, c2, c3 = st.columns(3)
            with c1:
                st.markdown(f"**Ticket**  \n`{analysis['ticket_id']}`")
            with c2:
                st.markdown(f"**Issue Type**  \n`{tick['issue_type']}`")
            with c3:
                st.markdown(f"**Severity**  \n{severity_badge(tick['severity'])}", unsafe_allow_html=True)

            # Confidence
            st.markdown(f"**Confidence:** {conf*100:.0f}%")
            bar_color = conf_color(conf)
            st.markdown(
                f'<div class="conf-bar-wrap"><div class="conf-bar" style="width:{conf*100:.0f}%;background:{bar_color}"></div></div>',
                unsafe_allow_html=True
            )

            # LLM finding
            st.markdown('<div class="section-header">Finding</div>', unsafe_allow_html=True)
            st.markdown(f"> **{llm['issue']}**")

            # Reasoning
            if llm.get("reasoning"):
                with st.expander("📖 LLM Reasoning"):
                    st.write(llm["reasoning"])

            # Recommended action
            st.markdown('<div class="section-header">Recommended Action</div>', unsafe_allow_html=True)
            st.info(llm["recommended_action"])

            # Playbook
            st.markdown(
                f'<div class="section-header">Playbook: {plan.get("playbook_name","—")}</div>',
                unsafe_allow_html=True
            )

            # Commands
            final_cmds = plan["final_commands"]
            st.markdown(
                f'<div class="terminal-card">{fmt_commands_terminal(final_cmds)}</div>',
                unsafe_allow_html=True
            )

            # Validation warnings
            if plan.get("validation_warnings"):
                st.warning("⚠️ Some commands were blocked by the validator:\n" +
                           "\n".join(f"• {w}" for w in plan["validation_warnings"]))

            # Decision buttons
            st.markdown('<div class="section-header">Human Approval</div>', unsafe_allow_html=True)
            ca, cr, cn = st.columns([1, 1, 1])

            with ca:
                if st.button("✅ Approve", use_container_width=True, type="primary"):
                    res, err = api("post", f"/decide/{analysis['ticket_id']}",
                                   json={"decision": "approved"})
                    if err:
                        st.error(err)
                    else:
                        st.success("Approved! Running commands…")
                        with st.spinner("⚙️ Executing commands…"):
                            exec_res, err2 = api("post", f"/execute/{analysis['ticket_id']}")
                        if err2:
                            st.error(f"Execution error: {err2}")
                        else:
                            st.session_state["exec_result"] = exec_res
                            st.rerun()

            with cr:
                if st.button("❌ Reject", use_container_width=True):
                    res, err = api("post", f"/decide/{analysis['ticket_id']}",
                                   json={"decision": "rejected"})
                    if err:
                        st.error(err)
                    else:
                        st.warning("Incident rejected. No commands executed.")
                        st.session_state.pop("last_analysis", None)
                        st.session_state.pop("exec_result", None)
                        time.sleep(1)
                        st.rerun()

            with cn:
                if st.button("🔄 Reset", use_container_width=True):
                    st.session_state.pop("last_analysis", None)
                    st.session_state.pop("exec_result", None)
                    st.rerun()

            # ── Execution output ───────────────────────────────────────────────
            exec_result = st.session_state.get("exec_result")
            if exec_result:
                st.divider()
                st.markdown('<div class="section-header">Execution Output</div>', unsafe_allow_html=True)
                status_icon = "✅" if exec_result.get("success") else "❌"
                st.markdown(f"**Status:** {status_icon} {'Success' if exec_result.get('success') else 'Failed'}")
                st.markdown(
                    f'<div class="terminal-card">{exec_result.get("output","")}</div>',
                    unsafe_allow_html=True
                )
                if exec_result.get("error"):
                    st.error(f"Error: {exec_result['error']}")


# ══════════════════════════════════════════════════════════════════════════════
# PAGE: Review Incidents
# ══════════════════════════════════════════════════════════════════════════════
elif page == "🔍 Review Incidents":
    st.markdown("""
    <div class="topbar">
      <div>
        <h1>🔍 Incident Review</h1>
        <div class="subtitle">Browse, inspect and approve previously ingested tickets</div>
      </div>
    </div>
    """, unsafe_allow_html=True)

    incidents, err = api("get", "/tickets?limit=30")

    if err:
        st.error(err)
    elif not incidents:
        st.info("No incidents yet. Submit a ticket first!")
    else:
        # Summary table
        import pandas as pd
        df = pd.DataFrame(incidents)
        df["confidence"] = df["confidence"].apply(lambda x: f"{float(x)*100:.0f}%" if x else "—")
        df = df.rename(columns={
            "ticket_id": "Ticket ID",
            "priority": "Priority",
            "service": "Service",
            "short_description": "Description",
            "status": "Status",
            "confidence": "LLM Conf",
            "created_at": "Created",
        })
        df["Created"] = pd.to_datetime(df["Created"]).dt.strftime("%Y-%m-%d %H:%M")
        st.dataframe(
            df[["Ticket ID", "Priority", "Service", "Description", "Status", "LLM Conf", "Created"]],
            use_container_width=True, hide_index=True
        )

        st.divider()

        # Drill into a specific ticket
        st.markdown('<div class="section-header">Inspect Ticket</div>', unsafe_allow_html=True)
        selected_id = st.selectbox("Select ticket", [i["ticket_id"] for i in incidents])

        if selected_id:
            record, err = api("get", f"/ticket/{selected_id}")
            if err:
                st.error(err)
            else:
                tick   = record["normalized_ticket"]
                llm    = record["llm_analysis"]
                plan   = record["remediation_plan"]
                status = record["status"]

                c1, c2, c3, c4 = st.columns(4)
                c1.metric("Priority",   tick["priority"])
                c2.metric("Severity",   tick["severity"].title())
                c3.metric("Issue Type", tick["issue_type"].replace("_"," ").title())
                c4.metric("Confidence", f"{llm['confidence']*100:.0f}%")

                st.markdown(f"**Status:** {status_span(status)}", unsafe_allow_html=True)
                st.markdown(f"**Host:** `{tick['affected_host']}`  |  **Service:** `{tick['service']}`")

                # LLM section
                with st.expander("🤖 LLM Analysis", expanded=True):
                    st.markdown(f"**Finding:** {llm['issue']}")
                    st.markdown(f"**Action:** {llm['recommended_action']}")
                    if llm.get("reasoning"):
                        st.caption(llm["reasoning"])

                # Commands
                with st.expander("🖥️ Commands to Execute", expanded=True):
                    st.markdown(
                        f'<div class="terminal-card">{fmt_commands_terminal(plan["final_commands"])}</div>',
                        unsafe_allow_html=True
                    )

                # Execution result
                if record.get("execution_result"):
                    with st.expander("📤 Execution Result"):
                        er = record["execution_result"]
                        st.success("Executed successfully") if er["success"] else st.error("Execution failed")
                        st.markdown(f'<div class="terminal-card">{er.get("output","")}</div>', unsafe_allow_html=True)

                # HITL buttons for pending tickets
                if status == "pending_approval":
                    st.divider()
                    col_a, col_r = st.columns(2)
                    with col_a:
                        if st.button(f"✅ Approve {selected_id}", type="primary", use_container_width=True):
                            res, err = api("post", f"/decide/{selected_id}", json={"decision": "approved"})
                            if err:
                                st.error(err)
                            else:
                                with st.spinner("Executing…"):
                                    exec_res, err2 = api("post", f"/execute/{selected_id}")
                                st.success("Executed!" if not err2 else f"Error: {err2}")
                                st.rerun()
                    with col_r:
                        if st.button(f"❌ Reject {selected_id}", use_container_width=True):
                            res, err = api("post", f"/decide/{selected_id}", json={"decision": "rejected"})
                            if err:
                                st.error(err)
                            else:
                                st.warning("Rejected.")
                                st.rerun()


# ══════════════════════════════════════════════════════════════════════════════
# PAGE: Feedback Stats
# ══════════════════════════════════════════════════════════════════════════════
elif page == "📊 Feedback Stats":
    st.markdown("""
    <div class="topbar">
      <div>
        <h1>📊 Feedback Loop Statistics</h1>
        <div class="subtitle">Track approval rates and LLM confidence trends for model improvement</div>
      </div>
    </div>
    """, unsafe_allow_html=True)

    stats, err = api("get", "/feedback/stats")

    if err:
        st.error(err)
    elif stats:
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Total Decisions",    stats["total"])
        c2.metric("Approved",           stats["approved"])
        c3.metric("Rejected",           stats["rejected"])
        c4.metric("Approval Rate",      f"{stats['approval_rate']*100:.0f}%")

        st.metric("Avg Confidence (Approved)", f"{stats['avg_confidence_on_approved']*100:.1f}%")

        if stats["by_issue_type"]:
            st.markdown('<div class="section-header">Breakdown by Issue Type</div>', unsafe_allow_html=True)
            import pandas as pd
            df = pd.DataFrame(stats["by_issue_type"])
            df["avg_conf"] = df["avg_conf"].apply(lambda x: f"{float(x)*100:.1f}%" if x else "—")
            df.columns = ["Issue Type", "Count", "Avg Confidence"]
            st.dataframe(df, use_container_width=True, hide_index=True)
    else:
        st.info("No feedback data yet. Approve or reject some tickets first.")
