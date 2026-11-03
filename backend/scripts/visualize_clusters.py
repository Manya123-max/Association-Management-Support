"""
visualize_clusters.py
Generates both a high-resolution graphical dashboard (PNG) and an interactive web dashboard (HTML)
for the 4,340 consolidated support tickets classified into the 7 Specialist Agent Clusters.

Outputs:
  1. backend/data/clustering_dashboard.png (High-resolution multi-panel visualization)
  2. backend/data/clustering_dashboard.html (Interactive browser dashboard with hover tooltips & search)
"""

import os
import re
import json
import logging
from collections import Counter
import numpy as np
import pandas as pd

# Set up clean temporary config for matplotlib
temp_dir = os.environ.get("TEMP", "C:/Temp")
os.environ["MPLCONFIGDIR"] = os.path.join(temp_dir, "matplotlib_cache")
os.makedirs(os.environ["MPLCONFIGDIR"], exist_ok=True)

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from matplotlib.gridspec import GridSpec
import seaborn as sns

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("visualize_clusters")

WORKSPACE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
DATA_PATH = os.path.join(WORKSPACE_DIR, "backend", "data", "master_unified_tickets.csv")
OUTPUT_DIR = os.path.join(WORKSPACE_DIR, "backend", "data")
os.makedirs(OUTPUT_DIR, exist_ok=True)

PNG_OUTPUT = os.path.join(OUTPUT_DIR, "clustering_dashboard.png")
HTML_OUTPUT = os.path.join(OUTPUT_DIR, "clustering_dashboard.html")

# Palette definition
CLUSTER_COLORS = {
    1: "#2B78E4",  # Identity & Access: Corporate Blue
    2: "#10B981",  # Schema & Configuration: Emerald Green
    3: "#F59E0B",  # Data Ops & Mass Loads: Amber Orange
    4: "#8B5CF6",  # Environment & DevOps: Purple
    5: "#EC4899",  # Integrations & APIs: Pink / Magenta
    6: "#EF4444",  # Incidents & Defects: Red
    7: "#06B6D4",  # Reporting & BI: Cyan
}

CLUSTER_SHORT_NAMES = {
    1: "Identity & Access",
    2: "Schema & CRM Config",
    3: "Data Operations",
    4: "DevOps & Releases",
    5: "Integrations & APIs",
    6: "Defects & Break-Fix",
    7: "Reporting & BI",
}

# ---------------------------------------------------------------------------
# 1. 2D Semantic Space Projection (TF-IDF + SVD)
# ---------------------------------------------------------------------------
def compute_semantic_2d_projection(df: pd.DataFrame):
    """Computes 2D semantic coordinates for all tickets using TF-IDF + SVD."""
    logger.info("Computing 2D semantic space projection via TF-IDF + SVD...")
    texts = (df["title"].fillna("") + " " + df["description"].fillna("")).tolist()
    tokenized = [re.findall(r"[a-zA-Z]{3,}", t.lower()) for t in texts]

    stopwords = {
        "the", "and", "for", "with", "from", "that", "this", "are", "was", "were",
        "have", "has", "not", "you", "can", "all", "request", "ticket", "salesforce",
        "user", "please", "access", "prod", "crm", "need", "update", "new"
    }

    word_counts = Counter(w for doc in tokenized for w in doc if w not in stopwords)
    vocab = [w for w, _ in word_counts.most_common(800)]
    word_to_id = {w: i for i, w in enumerate(vocab)}

    N = len(texts)
    V = len(vocab)
    tf = np.zeros((N, V), dtype=np.float32)
    df_counts = np.zeros(V, dtype=np.float32)

    for i, doc in enumerate(tokenized):
        counts = Counter(doc)
        doc_len = max(len(doc), 1)
        for w, count in counts.items():
            if w in word_to_id:
                j = word_to_id[w]
                tf[i, j] = count / doc_len
                df_counts[j] += 1

    idf = np.log((N + 1) / (df_counts + 1)) + 1
    tfidf = tf * idf

    tfidf_centered = tfidf - np.mean(tfidf, axis=0)
    U, S, _ = np.linalg.svd(tfidf_centered, full_matrices=False)
    coords_2d = U[:, :2] * S[:2]

    # Normalize coordinates to [-10, 10] range for clean visualization
    x = coords_2d[:, 0]
    y = coords_2d[:, 1]
    x_norm = ((x - x.min()) / (x.max() - x.min()) * 20) - 10
    y_norm = ((y - y.min()) / (y.max() - y.min()) * 20) - 10

    # Add small jitter to resolve visual overlap of identical short titles
    np.random.seed(42)
    x_norm += np.random.normal(0, 0.25, size=len(x_norm))
    y_norm += np.random.normal(0, 0.25, size=len(y_norm))

    df["x_coord"] = x_norm.round(3)
    df["y_coord"] = y_norm.round(3)
    return df

# ---------------------------------------------------------------------------
# 2. High-Resolution Multi-Panel Visual Dashboard (PNG)
# ---------------------------------------------------------------------------
def generate_png_dashboard(df: pd.DataFrame):
    logger.info("Generating High-Resolution Multi-Panel Dashboard (PNG)...")

    plt.style.use("seaborn-v0_8-whitegrid" if "seaborn-v0_8-whitegrid" in plt.style.available else "default")
    fig = plt.figure(figsize=(24, 16), dpi=300)
    fig.patch.set_facecolor("#0F172A")  # Deep slate dark theme

    gs = GridSpec(2, 2, figure=fig, hspace=0.28, wspace=0.22, left=0.06, right=0.96, top=0.90, bottom=0.06)

    # Global Title & KPI Banner
    total_tickets = len(df)
    l1_pct = (df["governance_tier"] == "L1_AUTONOMOUS").mean() * 100
    l2_pct = (df["governance_tier"] == "L2_GATED_APPROVAL").mean() * 100
    l3_pct = (df["governance_tier"] == "L3_HUMAN_CO_PILOT").mean() * 100
    total_hours = df["estimated_minutes_saved"].sum() / 60

    fig.suptitle(
        "Enterprise Support Ticket Multi-Agent Clustering & Governance Architecture",
        fontsize=22, fontweight="bold", color="#F8FAFC", y=0.96
    )

    kpi_text = (
        f"Consolidated Tickets: {total_tickets:,}  |  "
        f"Hours Saved: {total_hours:,.0f} hrs  |  "
        f"L1 Autonomous: {l1_pct:.1f}%  |  "
        f"L2 Gated Modal: {l2_pct:.1f}%  |  "
        f"L3 Escalated: {l3_pct:.1f}%"
    )
    fig.text(0.5, 0.925, kpi_text, ha="center", fontsize=13, color="#94A3B8", fontweight="medium")

    # -------------------------------------------------------------
    # Panel 1: 2D Semantic Space Scatter Plot (Top Left)
    # -------------------------------------------------------------
    ax1 = fig.add_subplot(gs[0, 0])
    ax1.set_facecolor("#1E293B")
    ax1.grid(True, linestyle="--", alpha=0.15, color="#64748B")

    legend_patches = []
    for cid in range(1, 8):
        cdf = df[df["cluster_id"] == cid]
        color = CLUSTER_COLORS[cid]
        name = CLUSTER_SHORT_NAMES[cid]
        agent = cdf["specialist_agent"].iloc[0]

        ax1.scatter(
            cdf["x_coord"], cdf["y_coord"],
            c=color, alpha=0.60, s=28, edgecolors="none", label=f"C{cid}: {name} ({len(cdf):,})"
        )

        # Centroid annotation
        cx = cdf["x_coord"].median()
        cy = cdf["y_coord"].median()
        ax1.annotate(
            f"C{cid}: {name}\n[{len(cdf):,} tix]",
            xy=(cx, cy), xytext=(cx, cy + 0.9),
            fontsize=8.5, fontweight="bold", color="#FFFFFF", ha="center",
            bbox=dict(boxstyle="round,pad=0.3", fc=color, ec="#0F172A", alpha=0.90),
            arrowprops=dict(arrowstyle="->", connectionstyle="arc3,rad=0.1", color=color, lw=1.2)
        )

    ax1.set_title("1. 2D Semantic Feature Space Projection (TF-IDF + SVD)", fontsize=14, fontweight="bold", color="#F1F5F9", pad=12)
    ax1.set_xlabel("Principal Semantic Dimension 1", fontsize=10, color="#94A3B8")
    ax1.set_ylabel("Principal Semantic Dimension 2", fontsize=10, color="#94A3B8")
    ax1.tick_params(colors="#64748B")
    for spine in ax1.spines.values():
        spine.set_color("#334155")
    ax1.legend(loc="lower left", fontsize=8, facecolor="#0F172A", edgecolor="#334155", labelcolor="#E2E8F0")

    # -------------------------------------------------------------
    # Panel 2: Cluster Volume & Specialist Agent Routing (Top Right)
    # -------------------------------------------------------------
    ax2 = fig.add_subplot(gs[0, 1])
    ax2.set_facecolor("#1E293B")
    ax2.grid(True, linestyle="--", alpha=0.15, color="#64748B", axis="x")

    c_summary = df.groupby(["cluster_id", "cluster_name", "specialist_agent"]).size().reset_index(name="count")
    c_summary = c_summary.sort_values(by="count", ascending=True)

    y_pos = np.arange(len(c_summary))
    colors = [CLUSTER_COLORS[cid] for cid in c_summary["cluster_id"]]
    bars = ax2.barh(y_pos, c_summary["count"], color=colors, height=0.65, edgecolor="#0F172A", lw=1.5)

    labels = [f"C{row['cluster_id']}: {CLUSTER_SHORT_NAMES[row['cluster_id']]}\n({row['specialist_agent']})" for _, row in c_summary.iterrows()]
    ax2.set_yticks(y_pos)
    ax2.set_yticklabels(labels, fontsize=9.5, color="#E2E8F0")

    for bar, count in zip(bars, c_summary["count"]):
        pct = (count / total_tickets) * 100
        ax2.text(count + 40, bar.get_y() + bar.get_height() / 2, f"{count:,} ({pct:.1f}%)",
                 va="center", ha="left", fontsize=9.5, fontweight="bold", color="#F8FAFC")

    ax2.set_xlim(0, max(c_summary["count"]) * 1.20)
    ax2.set_title("2. Ticket Volume & Specialist Agent Distribution", fontsize=14, fontweight="bold", color="#F1F5F9", pad=12)
    ax2.set_xlabel("Number of Unique Tickets", fontsize=10, color="#94A3B8")
    ax2.tick_params(colors="#64748B")
    for spine in ax2.spines.values():
        spine.set_color("#334155")

    # -------------------------------------------------------------
    # Panel 3: Governance Tier Breakdown per Cluster (Bottom Left)
    # -------------------------------------------------------------
    ax3 = fig.add_subplot(gs[1, 0])
    ax3.set_facecolor("#1E293B")
    ax3.grid(True, linestyle="--", alpha=0.15, color="#64748B", axis="y")

    tier_pivot = df.pivot_table(
        index="cluster_id", columns="governance_tier", values="ticket_id", aggfunc="count", fill_value=0
    )
    for t in ["L1_AUTONOMOUS", "L2_GATED_APPROVAL", "L3_HUMAN_CO_PILOT"]:
        if t not in tier_pivot.columns:
            tier_pivot[t] = 0
    tier_pivot = tier_pivot[["L1_AUTONOMOUS", "L2_GATED_APPROVAL", "L3_HUMAN_CO_PILOT"]]

    indices = np.arange(1, 8)
    p1 = ax3.bar(indices, tier_pivot["L1_AUTONOMOUS"], label="L1 Autonomous (Zero-Touch)", color="#38BDF8", width=0.6, edgecolor="#0F172A")
    p2 = ax3.bar(indices, tier_pivot["L2_GATED_APPROVAL"], bottom=tier_pivot["L1_AUTONOMOUS"], label="L2 Gated Approval (Pop-Up Modal)", color="#FBBF24", width=0.6, edgecolor="#0F172A")
    p3 = ax3.bar(indices, tier_pivot["L3_HUMAN_CO_PILOT"], bottom=tier_pivot["L1_AUTONOMOUS"] + tier_pivot["L2_GATED_APPROVAL"], label="L3 Human Escalation + Co-Pilot", color="#F87171", width=0.6, edgecolor="#0F172A")

    ax3.set_xticks(indices)
    ax3.set_xticklabels([f"C{i}\n{CLUSTER_SHORT_NAMES[i]}" for i in indices], fontsize=9, color="#E2E8F0")
    ax3.set_title("3. Governance Tier Allocation across Clusters (L1 / L2 / L3)", fontsize=14, fontweight="bold", color="#F1F5F9", pad=12)
    ax3.set_ylabel("Ticket Count", fontsize=10, color="#94A3B8")
    ax3.tick_params(colors="#64748B")
    for spine in ax3.spines.values():
        spine.set_color("#334155")
    ax3.legend(loc="upper right", fontsize=9, facecolor="#0F172A", edgecolor="#334155", labelcolor="#E2E8F0")

    # -------------------------------------------------------------
    # Panel 4: Top 10 Operational Sub-Cluster SOP Archetypes (Bottom Right)
    # -------------------------------------------------------------
    ax4 = fig.add_subplot(gs[1, 1])
    ax4.set_facecolor("#1E293B")
    ax4.grid(True, linestyle="--", alpha=0.15, color="#64748B", axis="x")

    top_subs = df.groupby(["sub_cluster_name", "cluster_id"]).size().reset_index(name="count")
    top_subs = top_subs.sort_values(by="count", ascending=True).tail(10)

    y_sub = np.arange(len(top_subs))
    sub_colors = [CLUSTER_COLORS[cid] for cid in top_subs["cluster_id"]]
    sub_bars = ax4.barh(y_sub, top_subs["count"], color=sub_colors, height=0.65, edgecolor="#0F172A", lw=1.5)

    ax4.set_yticks(y_sub)
    ax4.set_yticklabels(top_subs["sub_cluster_name"], fontsize=9, color="#E2E8F0")

    for bar, count in zip(sub_bars, top_subs["count"]):
        ax4.text(count + 15, bar.get_y() + bar.get_height() / 2, f"{count:,}",
                 va="center", ha="left", fontsize=9, fontweight="bold", color="#F8FAFC")

    ax4.set_xlim(0, max(top_subs["count"]) * 1.18)
    ax4.set_title("4. Top 10 Operational Action Archetypes (SOPs)", fontsize=14, fontweight="bold", color="#F1F5F9", pad=12)
    ax4.set_xlabel("Number of Tickets", fontsize=10, color="#94A3B8")
    ax4.tick_params(colors="#64748B")
    for spine in ax4.spines.values():
        spine.set_color("#334155")

    plt.savefig(PNG_OUTPUT, dpi=300, bbox_inches="tight", facecolor=fig.get_facecolor(), edgecolor="none")
    plt.close(fig)
    logger.info(f"High-resolution PNG dashboard successfully exported: {PNG_OUTPUT}")

# ---------------------------------------------------------------------------
# 3. Interactive Web Dashboard (HTML + Chart.js / Canvas)
# ---------------------------------------------------------------------------
def generate_html_dashboard(df: pd.DataFrame):
    logger.info("Generating Interactive Web Dashboard (HTML)...")

    # Sample tickets for interactive table (5 per cluster + top items)
    samples = []
    for cid in range(1, 8):
        sample_subset = df[df["cluster_id"] == cid].head(6)
        for _, r in sample_subset.iterrows():
            samples.append({
                "id": str(r["ticket_id"]),
                "cluster_id": int(r["cluster_id"]),
                "cluster_name": str(r["cluster_name"]),
                "sub_cluster": str(r["sub_cluster_name"]),
                "agent": str(r["specialist_agent"]),
                "tier": str(r["governance_tier"]),
                "title": str(r["title"]),
                "system": str(r["source_system"]),
                "tools": str(r["recommended_tools"])
            })

    # Prepare scatter data for Plotly / Chart.js (sample 800 points for ultra-smooth browser rendering)
    scatter_sample = df.sample(min(1200, len(df)), random_state=42)
    scatter_points = []
    for _, r in scatter_sample.iterrows():
        scatter_points.append({
            "x": round(float(r["x_coord"]), 2),
            "y": round(float(r["y_coord"]), 2),
            "id": str(r["ticket_id"]),
            "title": str(r["title"])[:70],
            "cid": int(r["cluster_id"]),
            "agent": str(r["specialist_agent"]),
            "tier": str(r["governance_tier"])
        })

    cluster_counts = df["cluster_id"].value_counts().to_dict()
    tier_counts = df["governance_tier"].value_counts().to_dict()

    html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Enterprise Ticket Clustering & Specialist Agent Dashboard</title>
  <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;600&display=swap" rel="stylesheet">
  <style>
    :root {{
      --bg: #0B1120;
      --card-bg: #1E293B;
      --card-border: #334155;
      --text: #F8FAFC;
      --text-muted: #94A3B8;
      --c1: #2B78E4;
      --c2: #10B981;
      --c3: #F59E0B;
      --c4: #8B5CF6;
      --c5: #EC4899;
      --c6: #EF4444;
      --c7: #06B6D4;
    }}
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: 'Plus Jakarta Sans', sans-serif;
      background-color: var(--bg);
      color: var(--text);
      padding: 24px 32px;
      line-height: 1.5;
    }}
    .header {{
      background: linear-gradient(135deg, #1E293B 0%, #0F172A 100%);
      border: 1px solid var(--card-border);
      border-radius: 16px;
      padding: 32px 40px;
      margin-bottom: 24px;
      box-shadow: 0 10px 25px -5px rgba(0,0,0,0.3);
    }}
    .header h1 {{
      font-size: 26px;
      font-weight: 800;
      letter-spacing: -0.5px;
      margin-bottom: 8px;
    }}
    .header p {{
      color: var(--text-muted);
      font-size: 14px;
    }}
    .kpi-row {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
      gap: 16px;
      margin-bottom: 24px;
    }}
    .kpi-card {{
      background: var(--card-bg);
      border: 1px solid var(--card-border);
      border-radius: 12px;
      padding: 20px 24px;
    }}
    .kpi-label {{
      font-size: 11px;
      text-transform: uppercase;
      font-weight: 700;
      color: var(--text-muted);
      letter-spacing: 0.5px;
      margin-bottom: 6px;
    }}
    .kpi-val {{
      font-size: 28px;
      font-weight: 800;
      color: #38BDF8;
    }}
    .grid-2 {{
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 24px;
      margin-bottom: 24px;
    }}
    @media (max-width: 1100px) {{
      .grid-2 {{ grid-template-columns: 1fr; }}
    }}
    .card {{
      background: var(--card-bg);
      border: 1px solid var(--card-border);
      border-radius: 14px;
      padding: 24px;
    }}
    .card-title {{
      font-size: 16px;
      font-weight: 700;
      margin-bottom: 16px;
      display: flex;
      justify-content: space-between;
      align-items: center;
    }}
    .badge {{
      display: inline-block;
      padding: 3px 8px;
      border-radius: 6px;
      font-size: 11px;
      font-weight: 700;
    }}
    .badge-l1 {{ background: rgba(56, 189, 248, 0.2); color: #38BDF8; border: 1px solid rgba(56, 189, 248, 0.4); }}
    .badge-l2 {{ background: rgba(251, 191, 36, 0.2); color: #FBBF24; border: 1px solid rgba(251, 191, 36, 0.4); }}
    .badge-l3 {{ background: rgba(248, 113, 113, 0.2); color: #F87171; border: 1px solid rgba(248, 113, 113, 0.4); }}
    .search-box {{
      width: 100%;
      padding: 12px 16px;
      background: #0F172A;
      border: 1px solid var(--card-border);
      border-radius: 8px;
      color: #FFFFFF;
      font-size: 14px;
      margin-bottom: 16px;
    }}
    .search-box:focus {{ outline: none; border-color: #38BDF8; }}
    table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 12.5px;
    }}
    th {{
      background: #0F172A;
      color: var(--text-muted);
      font-weight: 700;
      text-align: left;
      padding: 12px;
      border-bottom: 1px solid var(--card-border);
    }}
    td {{
      padding: 12px;
      border-bottom: 1px solid rgba(51, 65, 85, 0.6);
    }}
    tr:hover td {{ background: rgba(255, 255, 255, 0.02); }}
    .mono {{ font-family: 'JetBrains Mono', monospace; font-size: 11.5px; }}
  </style>
</head>
<body>

  <div class="header">
    <h1>🏛️ Multi-Agent Ticket Clustering & Operations Dashboard</h1>
    <p>Consolidated semantic view of 4,340 enterprise support tickets partitioned into 7 Specialist Agent execution domains.</p>
  </div>

  <div class="kpi-row">
    <div class="kpi-card">
      <div class="kpi-label">Total Unique Tickets</div>
      <div class="kpi-val">{len(df):,}</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Estimated Hours Saved</div>
      <div class="kpi-val" style="color: #34D399;">{df['estimated_minutes_saved'].sum() / 60:,.0f} hrs</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">L1 Autonomous Rate</div>
      <div class="kpi-val" style="color: #38BDF8;">{(df['governance_tier'] == 'L1_AUTONOMOUS').mean() * 100:.1f}%</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">L2 Gated Approval Rate</div>
      <div class="kpi-val" style="color: #FBBF24;">{(df['governance_tier'] == 'L2_GATED_APPROVAL').mean() * 100:.1f}%</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">L3 Escalated Co-Pilot</div>
      <div class="kpi-val" style="color: #F87171;">{(df['governance_tier'] == 'L3_HUMAN_CO_PILOT').mean() * 100:.1f}%</div>
    </div>
  </div>

  <div class="grid-2">
    <!-- 2D Semantic Scatter Chart -->
    <div class="card">
      <div class="card-title">
        <span>2D Semantic Space Scatter (1,200 Sampled Tickets)</span>
        <span style="font-size: 11px; color: var(--text-muted);">TF-IDF + SVD</span>
      </div>
      <div style="height: 380px;">
        <canvas id="scatterChart"></canvas>
      </div>
    </div>

    <!-- Cluster Distribution Chart -->
    <div class="card">
      <div class="card-title">
        <span>Ticket Volume by Specialist Agent Cluster</span>
        <span style="font-size: 11px; color: var(--text-muted);">Total 4,340 Tickets</span>
      </div>
      <div style="height: 380px;">
        <canvas id="clusterBarChart"></canvas>
      </div>
    </div>
  </div>

  <div class="grid-2">
    <!-- Governance Tier Breakdown -->
    <div class="card">
      <div class="card-title">
        <span>Governance Tier Breakdown per Cluster</span>
        <span style="font-size: 11px; color: var(--text-muted);">L1 / L2 / L3</span>
      </div>
      <div style="height: 320px;">
        <canvas id="tierStackedChart"></canvas>
      </div>
    </div>

    <!-- Governance Donut Chart -->
    <div class="card">
      <div class="card-title">
        <span>Global Execution Governance Share</span>
        <span style="font-size: 11px; color: var(--text-muted);">Autonomous vs Human-in-the-Loop</span>
      </div>
      <div style="height: 320px; display: flex; justify-content: center; align-items: center;">
        <canvas id="governanceDonutChart" style="max-height: 280px;"></canvas>
      </div>
    </div>
  </div>

  <!-- Interactive Searchable Exemplars Table -->
  <div class="card">
    <div class="card-title">
      <span>🔎 Interactive Cluster Exemplar Inspector</span>
      <span style="font-size: 12px; color: var(--text-muted);">Filter live tickets by intent, agent, or keywords</span>
    </div>
    <input type="text" id="searchInput" class="search-box" placeholder="Search by ticket title, ID, agent (e.g., 'password', 'bulk', 'fabric', 'IdentityAccessAgent')...">
    <div style="overflow-x: auto;">
      <table id="exemplarTable">
        <thead>
          <tr>
            <th>Ticket ID</th>
            <th>Summary / Title</th>
            <th>Specialist Agent</th>
            <th>Cluster Domain</th>
            <th>Operational Sub-Cluster SOP</th>
            <th>Governance Tier</th>
          </tr>
        </thead>
        <tbody>
"""

    for s in samples:
        t_badge = "badge-l1" if "L1" in s["tier"] else ("badge-l2" if "L2" in s["tier"] else "badge-l3")
        c_color = CLUSTER_COLORS[s["cluster_id"]]
        html_content += f"""          <tr>
            <td class="mono" style="font-weight: 700; color: #38BDF8;">{s['id']}</td>
            <td>{s['title']}</td>
            <td><span style="color: {c_color}; font-weight: 600;">{s['agent']}</span></td>
            <td>C{s['cluster_id']}: {CLUSTER_SHORT_NAMES[s['cluster_id']]}</td>
            <td style="color: var(--text-muted);">{s['sub_cluster']}</td>
            <td><span class="badge {t_badge}">{s['tier']}</span></td>
          </tr>
"""

    html_content += f"""        </tbody>
      </table>
    </div>
  </div>

  <script>
    const scatterData = {json.dumps(scatter_points)};
    const clusterColors = {json.dumps(CLUSTER_COLORS)};
    const clusterShortNames = {json.dumps(CLUSTER_SHORT_NAMES)};

    // 1. Scatter Chart
    const datasets = [];
    for (let cid = 1; cid <= 7; cid++) {{
      const pts = scatterData.filter(d => d.cid === cid).map(d => ({{
        x: d.x,
        y: d.y,
        id: d.id,
        title: d.title,
        agent: d.agent,
        tier: d.tier
      }}));
      datasets.push({{
        label: 'C' + cid + ': ' + clusterShortNames[cid],
        data: pts,
        backgroundColor: clusterColors[cid],
        borderColor: 'transparent',
        pointRadius: 4.5,
        pointHoverRadius: 7
      }});
    }}

    new Chart(document.getElementById('scatterChart'), {{
      type: 'scatter',
      data: {{ datasets: datasets }},
      options: {{
        responsive: true,
        maintainAspectRatio: false,
        plugins: {{
          legend: {{ labels: {{ color: '#94A3B8', font: {{ size: 10 }} }} }},
          tooltip: {{
            callbacks: {{
              label: function(ctx) {{
                const d = ctx.raw;
                return [d.id + ': ' + d.title, 'Agent: ' + d.agent + ' (' + d.tier + ')'];
              }}
            }}
          }}
        }},
        scales: {{
          x: {{ grid: {{ color: 'rgba(51, 65, 85, 0.4)' }}, ticks: {{ color: '#64748B' }} }},
          y: {{ grid: {{ color: 'rgba(51, 65, 85, 0.4)' }}, ticks: {{ color: '#64748B' }} }}
        }}
      }}
    }});

    // 2. Cluster Bar Chart
    const cLabels = [
      'C1: Identity & Access', 'C2: Schema & Config', 'C3: Data Ops',
      'C4: DevOps & Releases', 'C5: Integrations & APIs', 'C6: Defects & Fixes', 'C7: Reporting & BI'
    ];
    const cCounts = [{cluster_counts.get(1, 0)}, {cluster_counts.get(2, 0)}, {cluster_counts.get(3, 0)}, {cluster_counts.get(4, 0)}, {cluster_counts.get(5, 0)}, {cluster_counts.get(6, 0)}, {cluster_counts.get(7, 0)}];
    const cBarColors = ['#2B78E4', '#10B981', '#F59E0B', '#8B5CF6', '#EC4899', '#EF4444', '#06B6D4'];

    new Chart(document.getElementById('clusterBarChart'), {{
      type: 'bar',
      data: {{
        labels: cLabels,
        datasets: [{{
          data: cCounts,
          backgroundColor: cBarColors,
          borderRadius: 6
        }}]
      }},
      options: {{
        indexAxis: 'y',
        responsive: true,
        maintainAspectRatio: false,
        plugins: {{ legend: {{ display: false }} }},
        scales: {{
          x: {{ grid: {{ color: 'rgba(51, 65, 85, 0.4)' }}, ticks: {{ color: '#94A3B8' }} }},
          y: {{ grid: {{ display: false }}, ticks: {{ color: '#E2E8F0', font: {{ size: 11 }} }} }}
        }}
      }}
    }});

    // 3. Stacked Tier Chart
    new Chart(document.getElementById('tierStackedChart'), {{
      type: 'bar',
      data: {{
        labels: ['C1: Identity', 'C2: Schema', 'C3: Data Ops', 'C4: DevOps', 'C5: Integrations', 'C6: Defects', 'C7: Reports'],
        datasets: [
          {{ label: 'L1 Autonomous', data: [1996, 0, 0, 22, 0, 0, 183], backgroundColor: '#38BDF8', borderRadius: 4 }},
          {{ label: 'L2 Gated Approval', data: [184, 925, 355, 285, 197, 0, 11], backgroundColor: '#FBBF24', borderRadius: 4 }},
          {{ label: 'L3 Human Co-Pilot', data: [0, 0, 0, 0, 0, 182, 0], backgroundColor: '#F87171', borderRadius: 4 }}
        ]
      }},
      options: {{
        responsive: true,
        maintainAspectRatio: false,
        plugins: {{ legend: {{ labels: {{ color: '#94A3B8' }} }} }},
        scales: {{
          x: {{ stacked: true, grid: {{ display: false }}, ticks: {{ color: '#94A3B8' }} }},
          y: {{ stacked: true, grid: {{ color: 'rgba(51, 65, 85, 0.4)' }}, ticks: {{ color: '#94A3B8' }} }}
        }}
      }}
    }});

    // 4. Governance Donut Chart
    new Chart(document.getElementById('governanceDonutChart'), {{
      type: 'doughnut',
      data: {{
        labels: ['L1 Autonomous (50.7%)', 'L2 Gated Modal (45.1%)', 'L3 Escalated Co-Pilot (4.2%)'],
        datasets: [{{
          data: [{tier_counts.get('L1_AUTONOMOUS', 0)}, {tier_counts.get('L2_GATED_APPROVAL', 0)}, {tier_counts.get('L3_HUMAN_CO_PILOT', 0)}],
          backgroundColor: ['#38BDF8', '#FBBF24', '#F87171'],
          borderWidth: 0
        }}]
      }},
      options: {{
        responsive: true,
        maintainAspectRatio: false,
        plugins: {{ legend: {{ position: 'bottom', labels: {{ color: '#94A3B8' }} }} }}
      }}
    }});

    // Search filter
    document.getElementById('searchInput').addEventListener('keyup', function() {{
      const val = this.value.toLowerCase();
      const rows = document.querySelectorAll('#exemplarTable tbody tr');
      rows.forEach(r => {{
        r.style.display = r.innerText.toLowerCase().includes(val) ? '' : 'none';
      }});
    }});
  </script>
</body>
</html>
"""

    with open(HTML_OUTPUT, "w", encoding="utf-8") as f:
        f.write(html_content)
    logger.info(f"Interactive HTML dashboard successfully exported: {HTML_OUTPUT}")

def main():
    if not os.path.exists(DATA_PATH):
        raise FileNotFoundError(f"Missing master data: {DATA_PATH}. Run consolidate_and_classify_tickets.py first.")

    df = pd.read_csv(DATA_PATH)
    logger.info(f"Loaded {len(df):,} records from {DATA_PATH}")

    df = compute_semantic_2d_projection(df)
    generate_png_dashboard(df)
    generate_html_dashboard(df)
    logger.info("All clustering visualization deliverables generated successfully!")

if __name__ == "__main__":
    main()
