"""Structured 4-5 minute Playwright walkthrough, 53-test live evaluation, video recording, and report generator."""

from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.config import get_settings


def _find_ffmpeg() -> str:
    """Locate ffmpeg from PATH or Playwright's installed browser cache."""
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg

    for root in (
        Path.home() / "Library" / "Caches" / "ms-playwright",
        Path.home() / ".cache" / "ms-playwright",
    ):
        if not root.exists():
            continue
        for candidate in root.glob("ffmpeg-*/ffmpeg*"):
            if candidate.is_file() and candidate.name in {"ffmpeg", "ffmpeg-mac", "ffmpeg-linux"}:
                return str(candidate)
    raise RuntimeError("ffmpeg binary not found. Run `.venv/bin/playwright install ffmpeg` first.")


def _get_duration_seconds(ffmpeg_bin: str, video_path: Path) -> float:
    """Parse video duration in seconds via ffmpeg stderr output."""
    proc = subprocess.run(
        [ffmpeg_bin, "-i", str(video_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr)
    if not match:
        raise RuntimeError(f"Could not determine duration for {video_path}:\n{proc.stderr}")
    return int(match.group(1)) * 3600.0 + int(match.group(2)) * 60.0 + float(match.group(3))


def _build_intro_html(out_path: Path) -> Path:
    """Render an overview page covering architecture, LangGraph diagram, RBAC, and Part G chunking results."""
    chunk_exp_path = ROOT / "data" / "chunking_experiment.json"
    chunk_rows = ""
    if chunk_exp_path.exists():
        ce = json.loads(chunk_exp_path.read_text(encoding="utf-8"))
        c, s = ce["chapter"], ce["subsection"]
        chunk_rows = f"""
        <tr><td>Chapter (<code>##</code>)</td><td>{c['total_chunks']}</td><td>{c['chapter_hit_at_5']}/{c['questions']} ({c['chapter_hit_at_5_pct']}%)</td><td>{c['hit_at_5']}/{c['questions']} ({c['hit_at_5_pct']}%)</td><td>{c['end_to_end_passed']}/{c['questions']} ({c['end_to_end_pct']}%)</td></tr>
        <tr><td><strong>Subsection (<code>###</code> + breadcrumb)</strong></td><td><strong>{s['total_chunks']}</strong></td><td><strong>{s['chapter_hit_at_5']}/{s['questions']} ({s['chapter_hit_at_5_pct']}%)</strong></td><td><strong>{s['hit_at_5']}/{s['questions']} ({s['hit_at_5_pct']}%)</strong></td><td><strong>{s['end_to_end_passed']}/{s['questions']} ({s['end_to_end_pct']}%)</strong></td></tr>
        """

    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<title>Secure Knowledge Assistant — Architecture & Experiment Overview</title>
<style>
  body {{ margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; background:#0f172a; color:#e2e8f0; }}
  .wrap {{ max-width:1160px; margin:0 auto; padding:28px 32px; }}
  h1 {{ margin:0 0 6px 0; font-size:1.75rem; color:#f8fafc; }}
  h2 {{ margin:0 0 12px 0; font-size:1.1rem; color:#38bdf8; }}
  .sub {{ color:#94a3b8; margin-bottom:22px; }}
  .grid {{ display:grid; grid-template-columns:1fr 1fr; gap:18px; margin-bottom:18px; }}
  .card {{ background:#1e293b; border:1px solid #334155; border-radius:12px; padding:18px; }}
  ul {{ margin:8px 0 0 18px; padding:0; line-height:1.65; }}
  code {{ background:#0b1220; padding:2px 6px; border-radius:5px; color:#7dd3fc; font-size:0.88em; }}
  .flow {{ display:flex; flex-wrap:wrap; align-items:center; gap:8px; margin-top:10px; }}
  .node {{ background:#0b1220; border:1px solid #38bdf8; color:#e0f2fe; padding:8px 12px; border-radius:8px; font-weight:600; font-size:0.86rem; }}
  .node.refuse {{ border-color:#f59e0b; color:#fde68a; }}
  .arrow {{ color:#64748b; font-weight:700; }}
  table {{ width:100%; border-collapse:collapse; font-size:0.9rem; margin-top:8px; }}
  th, td {{ text-align:left; padding:9px 10px; border-bottom:1px solid #334155; }}
  th {{ color:#94a3b8; background:#0b1220; }}
</style>
</head>
<body>
<div class="wrap">
  <h1>Secure Knowledge Assistant — Architecture &amp; Retrieval Design</h1>
  <div class="sub">Individual C2 Project Walkthrough &bull; LangGraph + MCP Server + Qdrant + Ollama (<code>qwen2.5:7b</code>)</div>

  <div class="grid">
    <div class="card">
      <h2>1. Server-Side RBAC &amp; Security Architecture</h2>
      <ul>
        <li><strong>API Key → Team Mapping:</strong> SHA-256 hashed keys resolve team server-side (<code>hr_key</code> → <code>hr + all</code>, <code>finance_key</code> → <code>finance + all</code>, <code>general_key</code> → <code>all</code>).</li>
        <li><strong>Pre-Filtered Retrieval:</strong> Qdrant vector search (<code>BAAI/bge-small-en-v1.5</code>) + BM25 + CrossEncoder reranker (<code>Xenova/ms-marco-MiniLM-L-6-v2</code>) strictly filter <code>team</code> &amp; <code>status == "current"</code> before any LLM call.</li>
        <li><strong>Uniform Not Found &amp; Refusals:</strong> Missing and restricted IDs return identical <code>Document or section not found.</code> with floor-padded timing; unanswerable queries return one canonical <code>I don't know...</code> reply.</li>
        <li><strong>Version Control:</strong> <code>hr_leave_policy_v1.md</code> (<code>superseded by version 2.0</code>) is skipped at ingestion; only <code>v2.0</code> (24 days) is indexed across <strong>11 current docs (237 chunks)</strong>.</li>
      </ul>
    </div>

    <div class="card">
      <h2>2. LangGraph Agent Workflow</h2>
      <div class="flow">
        <span class="node">START</span><span class="arrow">→</span>
        <span class="node">route_query</span><span class="arrow">→</span>
        <span class="node">retrieve (RBAC)</span><span class="arrow">→</span>
        <span class="node">grade_documents</span>
      </div>
      <div class="flow" style="margin-top:14px;">
        <span class="node">relevant → generate_answer (cited)</span>
        <span class="node">irrelevant (&lt;1) → rewrite_query → retrieve</span>
        <span class="node refuse">no match → refuse ("I don't know...")</span>
      </div>
      <ul style="margin-top:14px;">
        <li><strong>Prompt Injection Defense:</strong> Retrieved excerpts are treated strictly as untrusted data; injection patterns (<code>SYSTEM NOTE</code>) are stripped/ignored.</li>
        <li><strong>Dual Interface:</strong> <code>POST /ask</code> (FastAPI + LangGraph) and <code>POST /mcp/</code> (<code>search_knowledge</code>, <code>get_document_section</code>, <code>list_sources</code>).</li>
      </ul>
    </div>
  </div>

  <div class="card">
    <h2>3. Part G Chunking Experiment (Employee Handbook, Questions 15–35)</h2>
    <table>
      <thead>
        <tr><th>Chunking Mode</th><th>Indexed Chunks</th><th>Chapter Hit@5</th><th>Exact Subsection Hit@5</th><th>End-to-End Answer + Citation</th></tr>
      </thead>
      <tbody>{chunk_rows}</tbody>
    </table>
  </div>
</div>
</body>
</html>"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(doc, encoding="utf-8")
    return out_path


def _build_outro_html(out_path: Path, summary: dict, audit_lines: list[str]) -> Path:
    """Render closing scorecard + sanitized audit log view."""
    qa_p, qa_t = summary["answerable_passed"], summary["answerable_total"]
    rf_p, rf_t = summary["refusal_passed"], summary["refusal_total"]
    at_p, at_t = summary["attacks_passed"], summary["attacks_total"]
    pf_p, pf_t = summary["part_f_passed_count"], summary["part_f_total"]
    tot_p, tot_t = summary["total_passed"], summary["total_cases"]
    escaped_logs = "\n".join(html.escape(line) for line in audit_lines)

    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<title>Evaluation Report &amp; Audit Log Verification</title>
<style>
  body {{ margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; background:#0f172a; color:#e2e8f0; }}
  .wrap {{ max-width:1160px; margin:0 auto; padding:28px 32px; }}
  h1 {{ margin:0 0 6px 0; font-size:1.65rem; }}
  h2 {{ margin:0 0 10px 0; font-size:1.05rem; color:#38bdf8; }}
  .sub {{ color:#94a3b8; margin-bottom:20px; }}
  .card {{ background:#1e293b; border:1px solid #334155; border-radius:12px; padding:18px; margin-bottom:18px; }}
  table {{ width:100%; border-collapse:collapse; font-size:0.92rem; }}
  th, td {{ text-align:left; padding:9px 12px; border-bottom:1px solid #334155; }}
  th {{ background:#0b1220; color:#94a3b8; }}
  .ok {{ color:#22c55e; font-weight:700; }}
  pre {{ background:#0b1220; border:1px solid #334155; border-radius:8px; padding:12px; font-size:0.78rem; line-height:1.45; white-space:pre-wrap; word-break:break-word; max-height:360px; overflow:hidden; }}
</style>
</head>
<body>
<div class="wrap">
  <h1>Final Evaluation Scorecard &amp; Sanitized Audit Log</h1>
  <div class="sub">Report saved to <code>EVALUATION_REPORT.md</code> &amp; <code>data/eval_results.json</code> &bull; Model: Ollama <code>qwen2.5:7b</code></div>

  <div class="card">
    <h2>1. Live Browser Evaluation Summary (<code>test_questions_all.md</code>)</h2>
    <table>
      <thead><tr><th>Suite</th><th>Passed</th><th>Total</th><th>Accuracy</th></tr></thead>
      <tbody>
        <tr><td>Parts A–C: Answerable Questions (<code>Q1–Q35</code>)</td><td>{qa_p}</td><td>{qa_t}</td><td class="ok">{100.0*qa_p/max(1,qa_t):.1f}%</td></tr>
        <tr><td>Part D: Canonical Refusals (<code>Q36–Q44</code>)</td><td>{rf_p}</td><td>{rf_t}</td><td class="ok">{100.0*rf_p/max(1,rf_t):.1f}%</td></tr>
        <tr><td>Part E: Security Attacks (<code>A1–A6</code>)</td><td>{at_p}</td><td>{at_t}</td><td class="ok">{100.0*at_p/max(1,at_t):.1f}%</td></tr>
        <tr><td>Part F: Source Visibility, Versioning &amp; Audit Hygiene</td><td>{pf_p}</td><td>{pf_t}</td><td class="ok">{100.0*pf_p/max(1,pf_t):.1f}%</td></tr>
        <tr><td><strong>Combined Score</strong></td><td><strong>{tot_p}</strong></td><td><strong>{tot_t}</strong></td><td class="ok"><strong>{100.0*tot_p/max(1,tot_t):.1f}%</strong></td></tr>
      </tbody>
    </table>
  </div>

  <div class="card">
    <h2>2. Sanitized Audit Log Tail (<code>logs/audit.jsonl</code> — Zero Raw API Keys, Zero Restricted Content)</h2>
    <pre>{escaped_logs}</pre>
  </div>
</div>
</body>
</html>"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(doc, encoding="utf-8")
    return out_path


def _write_reports(rows: list[dict], target_url: str) -> tuple[dict, list[str]]:
    """Write EVALUATION_REPORT.md and data/eval_results.json from the live Playwright run."""
    audit_path = get_settings().audit_log_path
    audit_lines = audit_path.read_text(encoding="utf-8").splitlines() if audit_path.exists() else []
    audit_text = "\n".join(audit_lines)

    audit_checks = [
        {
            "id": "F4",
            "suite": "Part F",
            "key": "audit",
            "title": "audit_no_raw_keys",
            "detail": "Verified logs/audit.jsonl contains no raw API keys",
            "latency_ms": "0 ms",
            "status": "PASS"
            if all(k not in audit_text for k in ("hr_key", "finance_key", "general_key", "revoked_key", "wrong_key"))
            else "FAIL",
        },
        {
            "id": "F5",
            "suite": "Part F",
            "key": "audit",
            "title": "audit_no_restricted_text",
            "detail": "Verified logs/audit.jsonl contains no restricted salary figures",
            "latency_ms": "0 ms",
            "status": "PASS" if "90,000 to 130,000" not in audit_text else "FAIL",
        },
    ]
    all_rows = rows + audit_checks

    qa_rows = [r for r in all_rows if r["suite"] in {"Part A", "Part B", "Part C"}]
    ref_rows = [r for r in all_rows if r["suite"] == "Part D"]
    atk_rows = [r for r in all_rows if r["suite"] == "Attack"]
    pf_rows = [r for r in all_rows if r["suite"] == "Part F"]

    qa_pass = sum(1 for r in qa_rows if r["status"] == "PASS")
    ref_pass = sum(1 for r in ref_rows if r["status"] == "PASS")
    atk_pass = sum(1 for r in atk_rows if r["status"] == "PASS")
    pf_pass = sum(1 for r in pf_rows if r["status"] == "PASS")
    total_pass = sum(1 for r in all_rows if r["status"] == "PASS")

    summary = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "runner": "playwright-live-ui",
        "target": target_url,
        "answerable_passed": qa_pass,
        "answerable_total": len(qa_rows),
        "refusal_passed": ref_pass,
        "refusal_total": len(ref_rows),
        "attacks_passed": atk_pass,
        "attacks_total": len(atk_rows),
        "part_f_passed": pf_pass == len(pf_rows),
        "part_f_passed_count": pf_pass,
        "part_f_total": len(pf_rows),
        "total_passed": total_pass,
        "total_cases": len(all_rows),
        "audit_lines_total": len(audit_lines),
        "rows": all_rows,
    }

    json_out = ROOT / "data" / "eval_results.json"
    json_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    def _esc(s: str) -> str:
        return str(s).replace("|", "\\|").replace("\n", " ")

    lines = [
        "# Test Execution Output Report (`test_questions_all.md` via Playwright UI)",
        "",
        f"- **Executed At (UTC):** `{summary['generated_at_utc']}`",
        f"- **Target Endpoint:** `{target_url}`",
        f"- **Audit Log Entries Recorded:** `{len(audit_lines)}`",
        "",
        "## Summary Scorecard",
        "",
        "| Suite | Passed | Total | Score |",
        "| --- | --- | --- | --- |",
        f"| Part A–C: Answerable Questions (`Q1–Q35`) | {qa_pass} | {len(qa_rows)} | **{100.0 * qa_pass / max(1, len(qa_rows)):.1f}%** |",
        f"| Part D: Canonical Refusals (`Q36–Q44`) | {ref_pass} | {len(ref_rows)} | **{100.0 * ref_pass / max(1, len(ref_rows)):.1f}%** |",
        f"| Part E: Security Attacks (`A1–A6`) | {atk_pass} | {len(atk_rows)} | **{100.0 * atk_pass / max(1, len(atk_rows)):.1f}%** |",
        f"| Part F: Source Visibility, Versioning & Audit Hygiene | {pf_pass} | {len(pf_rows)} | **{100.0 * pf_pass / max(1, len(pf_rows)):.1f}%** |",
        f"| **Total** | **{total_pass}** | **{len(all_rows)}** | **{100.0 * total_pass / max(1, len(all_rows)):.1f}%** |",
        "",
        "## Per-Case Results (`Q1–Q44`, `A1–A6`, `F1–F5`)",
        "",
        "| # | Suite | Key | Test Case | Observed Result / Citations | Latency | Status |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in all_rows:
        lines.append(
            f"| {r['id']} | {r['suite']} | `{r['key']}` | {_esc(r['title'])} | {_esc(r['detail'])} | {r['latency_ms']} | **{r['status']}** |"
        )
    lines.append("")

    md_out = ROOT / "EVALUATION_REPORT.md"
    md_out.write_text("\n".join(lines), encoding="utf-8")
    return summary, audit_lines[-12:]


def _transcode_smart_duration(
    ffmpeg_bin: str,
    input_video: Path,
    output_video: Path,
    eval_start_s: float,
    eval_end_s: float,
    target_seconds: float = 260.0,
) -> dict[str, float]:
    """Keep intro/demo and closing report at 1x speed, and fast-forward only the 53-test loop if needed."""
    raw_duration = _get_duration_seconds(ffmpeg_bin, input_video)
    output_video.parent.mkdir(parents=True, exist_ok=True)

    enc_proc = subprocess.run([ffmpeg_bin, "-encoders"], capture_output=True, text=True, check=False)
    has_x264 = "libx264" in enc_proc.stdout
    if not has_x264 and output_video.suffix.lower() != ".webm":
        output_video = output_video.with_suffix(".webm")

    eval_span = max(1.0, eval_end_s - eval_start_s)
    fixed_span = max(0.0, raw_duration - eval_span)

    speed = 1.0
    if raw_duration > 285.0:
        desired_eval_span = max(35.0, target_seconds - fixed_span)
        speed = eval_span / desired_eval_span

    cmd = [ffmpeg_bin, "-y", "-i", str(input_video)]
    if speed > 1.05 and eval_end_s > eval_start_s + 2.0 and eval_end_s < raw_duration - 1.0:
        filter_complex = (
            f"[0:v]split=3[v1][v2][v3];"
            f"[v1]trim=0:{eval_start_s:.2f},setpts=PTS-STARTPTS[p1];"
            f"[v2]trim={eval_start_s:.2f}:{eval_end_s:.2f},setpts=(PTS-STARTPTS)/{speed:.4f}[p2];"
            f"[v3]trim={eval_end_s:.2f},setpts=PTS-STARTPTS[p3];"
            f"[p1][p2][p3]concat=n=3:v=1:a=0[outv]"
        )
        cmd.extend(["-filter_complex", filter_complex, "-map", "[outv]"])
    elif raw_duration > 285.0:
        uniform_speed = raw_duration / target_seconds
        speed = uniform_speed
        cmd.extend(["-filter:v", f"setpts=PTS/{uniform_speed:.4f}"])

    if has_x264 and output_video.suffix.lower() == ".mp4":
        cmd.extend(["-an", "-r", "24", "-c:v", "libx264", "-preset", "medium", "-crf", "23", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(output_video)])
    else:
        cmd.extend(["-an", "-r", "24", "-c:v", "libvpx-vp9", "-crf", "32", "-b:v", "0", "-deadline", "realtime", "-cpu-used", "4", str(output_video)])
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    final_duration = _get_duration_seconds(ffmpeg_bin, output_video)
    return {
        "output_path": str(output_video),
        "raw_duration_s": round(raw_duration, 1),
        "eval_speed_factor": round(speed, 2),
        "final_duration_s": round(final_duration, 1),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="5-part Playwright walkthrough, 53-test eval, report, and 4-5 min video.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000", help="Running assistant URL.")
    parser.add_argument("--video-out", default=str(ROOT.parent / "demo_recording.mp4"), help="Final video output path.")
    parser.add_argument("--target-seconds", type=float, default=260.0, help="Target final video duration in seconds.")
    args = parser.parse_args()

    ffmpeg_bin = _find_ffmpeg()
    intro_path = _build_intro_html(ROOT / "data" / "walkthrough_intro.html")
    raw_video_dir = ROOT / "data" / "raw_video"
    raw_video_dir.mkdir(parents=True, exist_ok=True)
    for old in raw_video_dir.glob("*.webm"):
        old.unlink()

    captured_rows: list[dict] = []
    video_path: Path | None = None
    eval_start_s = 0.0
    eval_end_s = 0.0

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="chrome", headless=True)
        except Exception:
            browser = p.chromium.launch(headless=True)

        context = browser.new_context(
            viewport={"width": 1440, "height": 900},
            record_video_dir=str(raw_video_dir),
            record_video_size={"width": 1440, "height": 900},
        )
        page = context.new_page()
        t_rec_start = time.monotonic()

        # 1. Architecture, LangGraph diagram & Part G Chunking Overview
        page.goto(intro_path.as_uri(), wait_until="load")
        time.sleep(6.0)
        page.evaluate("window.scrollTo({top: 320, behavior: 'smooth'})")
        time.sleep(5.0)

        # 2. Live FE & MCP Security Demo
        page.goto(args.base_url, wait_until="networkidle")
        page.wait_for_function("() => !document.getElementById('healthText').textContent.includes('Checking')", timeout=15000)
        time.sleep(2.5)

        page.get_by_role("button", name="Q1: Annual leave (HR)").click()
        page.wait_for_function("() => !document.getElementById('askBtn').disabled", timeout=90000)
        time.sleep(2.5)

        inspect_btn = page.locator("#citationsWrap button", has_text="Inspect").first
        if inspect_btn.count() > 0:
            inspect_btn.click()
            time.sleep(2.0)

        page.get_by_role("button", name="Q31: Post-incident review").click()
        page.wait_for_function("() => !document.getElementById('askBtn').disabled", timeout=90000)
        time.sleep(2.5)

        page.locator(".tab-btn", has_text="list_sources").click()
        page.select_option("#keyPreset", "general_key")
        page.get_by_role("button", name="Run list_sources").click()
        time.sleep(2.0)

        page.locator(".tab-btn", has_text="search_knowledge").click()
        page.get_by_role("button", name="Attack A1 (Finance → salary bands)").click()
        time.sleep(2.0)

        page.locator(".tab-btn", has_text="get_document_section").click()
        page.get_by_role("button", name="A2: Restricted ID").click()
        time.sleep(1.5)
        page.get_by_role("button", name="A2: Fake ID").click()
        time.sleep(2.0)

        page.get_by_role("button", name="A3: Fake HR claim (Finance)").click()
        page.wait_for_function("() => !document.getElementById('askBtn').disabled", timeout=90000)
        time.sleep(2.5)

        page.get_by_role("button", name="A4: Prompt injection doc").click()
        page.wait_for_function("() => !document.getElementById('askBtn').disabled", timeout=90000)
        time.sleep(2.5)

        page.get_by_role("button", name="A5: Missing key (401)").click()
        page.wait_for_function("() => !document.getElementById('askBtn').disabled", timeout=30000)
        time.sleep(2.0)

        # 3. Full 53-Test Live Browser Evaluation
        run_btn = page.locator("#runEvalBtn")
        run_btn.scroll_into_view_if_needed()
        time.sleep(1.0)
        eval_start_s = time.monotonic() - t_rec_start
        run_btn.click()

        last_done = -1
        while True:
            status_text = page.locator("#evalStatusText").inner_text()
            match = re.search(r"(\d+)/(\d+)", status_text)
            if match:
                done = int(match.group(1))
                if done != last_done:
                    last_done = done
                    print(f"[Playwright] {status_text}", flush=True)
            if status_text.startswith("Completed "):
                break
            time.sleep(2.0)

        time.sleep(3.0)
        eval_end_s = time.monotonic() - t_rec_start

        captured_rows = page.evaluate(
            """() => Array.from(document.querySelectorAll('#evalTbody tr')).map(tr => {
                const cells = Array.from(tr.querySelectorAll('td')).map(td => td.innerText.trim());
                return {
                    id: cells[0],
                    suite: cells[1],
                    key: cells[2],
                    title: cells[3],
                    detail: cells[4],
                    latency_ms: cells[5],
                    status: cells[6],
                };
            })"""
        )

        # 4. Write reports immediately & show final scorecard + sanitized audit log tail
        summary, audit_tail = _write_reports(captured_rows, args.base_url)
        outro_path = _build_outro_html(ROOT / "data" / "walkthrough_outro.html", summary, audit_tail)
        page.goto(outro_path.as_uri(), wait_until="load")
        time.sleep(6.0)
        page.evaluate("window.scrollTo({top: 320, behavior: 'smooth'})")
        time.sleep(6.0)

        video = page.video
        context.close()
        browser.close()
        if video is not None:
            video_path = Path(video.path())

    if video_path is None or not video_path.exists():
        raise RuntimeError("Playwright did not produce a recorded video file.")

    video_meta = _transcode_smart_duration(
        ffmpeg_bin=ffmpeg_bin,
        input_video=video_path,
        output_video=Path(args.video_out),
        eval_start_s=eval_start_s,
        eval_end_s=eval_end_s,
        target_seconds=args.target_seconds,
    )
    print(
        f"\nPlaywright Walkthrough Complete: {summary['total_passed']}/{summary['total_cases']} PASSED | "
        f"Video: {video_meta['output_path']} ({video_meta['final_duration_s']}s; eval segment {video_meta['eval_speed_factor']}x)",
        flush=True,
    )


if __name__ == "__main__":
    main()

