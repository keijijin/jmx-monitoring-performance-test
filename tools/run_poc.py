#!/usr/bin/env python3
import argparse
import csv
import json
import os
import pathlib
import statistics
import subprocess
import threading
import time
import urllib.request


PATTERNS = [
    {
        "id": "A",
        "label": "JMX OFF / EQE OFF",
        "enable_jmx": False,
        "enable_eqe": False,
        "jmx_interval_millis": None,
        "query_names": False,
    },
    {
        "id": "B",
        "label": "JMX ON / EQE OFF",
        "enable_jmx": True,
        "enable_eqe": False,
        "jmx_interval_millis": None,
        "query_names": False,
    },
    {
        "id": "C",
        "label": "JMX ON / EQE ON / low-frequency polling",
        "enable_jmx": True,
        "enable_eqe": True,
        "jmx_interval_millis": 30000,
        "query_names": False,
    },
    {
        "id": "D",
        "label": "JMX ON / EQE ON / high-frequency polling",
        "enable_jmx": True,
        "enable_eqe": True,
        "jmx_interval_millis": 1000,
        "query_names": True,
    },
]

APP_PORT = 18080
APP_URL = f"http://127.0.0.1:{APP_PORT}/test"


def ensure_dir(path):
    pathlib.Path(path).mkdir(parents=True, exist_ok=True)


def run_command(command, cwd):
    completed = subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=True)
    return completed.stdout.strip() or completed.stderr.strip()


def run_command_allow_failure(command, cwd):
    completed = subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=False)
    output = completed.stdout.strip() or completed.stderr.strip()
    if completed.returncode != 0 and not output:
        raise subprocess.CalledProcessError(completed.returncode, command)
    return output


def write_jmx_files(runtime_dir):
    jmx_dir = pathlib.Path(runtime_dir) / "jmx"
    ensure_dir(jmx_dir)
    access_file = jmx_dir / "access.file"
    password_file = jmx_dir / "password.file"
    access_file.write_text("monitorRole readonly\n", encoding="utf-8")
    password_file.write_text("monitorRole monitorSecret\n", encoding="utf-8")
    os.chmod(access_file, 0o600)
    os.chmod(password_file, 0o600)
    return access_file, password_file


def wait_for_http(url, timeout_seconds):
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return
        except Exception:
            time.sleep(1)
    raise TimeoutError(f"Timed out waiting for {url}")


def terminate_process(process, timeout_seconds=10):
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=timeout_seconds)


def cpu_sampler(pid, output_path, stop_event):
    with open(output_path, "w", encoding="utf-8") as handle:
        handle.write("timestamp,cpu_percent\n")
        while not stop_event.is_set():
            completed = subprocess.run(
                ["ps", "-p", str(pid), "-o", "%cpu="],
                capture_output=True,
                text=True,
                check=False,
            )
            value = completed.stdout.strip()
            if not value:
                break
            handle.write(f"{time.time():.3f},{value}\n")
            handle.flush()
            stop_event.wait(1.0)


def parse_cpu_csv(path):
    values = []
    with open(path, encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            values.append(float(row["cpu_percent"]))
    if not values:
        return {"avg_cpu_percent": 0.0, "max_cpu_percent": 0.0}
    return {
        "avg_cpu_percent": sum(values) / len(values),
        "max_cpu_percent": max(values),
    }


def parse_gc_file(path):
    rows = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            stripped = line.strip()
            if not stripped or stripped.startswith("S0") or stripped.startswith("Timestamp"):
                continue
            rows.append(stripped.split())

    if len(rows) < 2:
        return {"ygc_delta": 0.0, "fgc_delta": 0.0, "fgct_delta": 0.0}

    first = rows[0]
    last = rows[-1]
    return {
        "ygc_delta": float(last[-3]) - float(first[-3]),
        "fgc_delta": float(last[-2]) - float(first[-2]),
        "fgct_delta": float(last[-1]) - float(first[-1]),
    }


def parse_jmx_csv(path):
    if not pathlib.Path(path).exists():
        return {}
    with open(path, encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
    if not rows:
        return {}

    def numeric_values(column):
        values = []
        for row in rows:
            value = row.get(column, "")
            if value != "":
                values.append(float(value))
        return values

    busy = numeric_values("xnio_busy_worker_thread_count")
    queue_size = numeric_values("eqe_queue_size")
    query_counts = numeric_values("query_count")
    return {
        "jmx_samples": len(rows),
        "avg_query_count": sum(query_counts) / len(query_counts) if query_counts else 0.0,
        "max_busy_worker_threads": max(busy) if busy else 0.0,
        "max_eqe_queue_size": max(queue_size) if queue_size else 0.0,
    }


def run_wrk(url, concurrency, duration_seconds, threads, timeout_seconds, script_path, output_json, output_csv, output_log):
    command = [
        "wrk",
        "--latency",
        "-t",
        str(threads),
        "-c",
        str(concurrency),
        "-d",
        f"{duration_seconds}s",
        "--timeout",
        f"{timeout_seconds}s",
        "-s",
        str(script_path),
        url,
    ]
    completed = subprocess.run(command, capture_output=True, text=True, check=True)
    combined_output = (completed.stdout or "") + (completed.stderr or "")
    pathlib.Path(output_log).write_text(combined_output, encoding="utf-8")

    metrics_line = None
    for line in reversed(combined_output.splitlines()):
        if line.startswith("WRK_JSON:"):
            metrics_line = line[len("WRK_JSON:"):]
            break
    if metrics_line is None:
        raise ValueError("wrk output did not contain WRK_JSON metrics.")

    metrics = json.loads(metrics_line)
    pathlib.Path(output_json).write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    pathlib.Path(output_csv).write_text(
        "second,rps\n0,{:.6f}\n".format(metrics["requests_per_second"]),
        encoding="utf-8",
    )
    return metrics


def is_number(value):
    return isinstance(value, (int, float))


def average_rows(rows):
    if not rows:
        return {}

    averaged = {}
    keys = {key for row in rows for key in row.keys()} - {"run_index"}
    for key in keys:
        values = [row[key] for row in rows if key in row and row[key] is not None]
        if not values:
            continue
        first = values[0]
        if is_number(first):
            averaged[key] = sum(values) / len(values)
        else:
            averaged[key] = first
    averaged["run_count"] = len(rows)
    return averaged


def stdev_for(rows, key):
    values = [row[key] for row in rows if key in row and is_number(row[key])]
    if len(values) < 2:
        return 0.0
    return statistics.stdev(values)


def create_bar_chart(title, unit, items, output_path):
    width = 760
    height = 420
    margin_left = 70
    margin_bottom = 80
    chart_width = width - margin_left - 40
    chart_height = height - 50 - margin_bottom
    max_value = max(item["value"] for item in items) if items else 1.0
    max_value = max(max_value, 1.0)
    bar_width = chart_width / max(len(items) * 1.7, 1)
    gap = bar_width * 0.7

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<style>text { font-family: Arial, sans-serif; fill: #222; } .axis { stroke: #555; stroke-width: 1; } .bar { fill: #2f6fed; } .grid { stroke: #ddd; stroke-width: 1; } </style>',
        f'<text x="{width / 2}" y="28" text-anchor="middle" font-size="20">{title}</text>',
        f'<line class="axis" x1="{margin_left}" y1="{height - margin_bottom}" x2="{width - 20}" y2="{height - margin_bottom}" />',
        f'<line class="axis" x1="{margin_left}" y1="50" x2="{margin_left}" y2="{height - margin_bottom}" />',
    ]

    for index in range(5):
        value = max_value * index / 4
        y = height - margin_bottom - (chart_height * index / 4)
        parts.append(f'<line class="grid" x1="{margin_left}" y1="{y}" x2="{width - 20}" y2="{y}" />')
        parts.append(f'<text x="{margin_left - 10}" y="{y + 4}" text-anchor="end" font-size="12">{value:.1f}</text>')

    for index, item in enumerate(items):
        x = margin_left + gap + index * (bar_width + gap)
        bar_height = chart_height * item["value"] / max_value
        y = height - margin_bottom - bar_height
        parts.append(f'<rect class="bar" x="{x}" y="{y}" width="{bar_width}" height="{bar_height}" rx="4" ry="4" />')
        parts.append(f'<text x="{x + bar_width / 2}" y="{y - 8}" text-anchor="middle" font-size="12">{item["value"]:.1f}{unit}</text>')
        parts.append(f'<text x="{x + bar_width / 2}" y="{height - margin_bottom + 20}" text-anchor="middle" font-size="13">{item["label"]}</text>')

    parts.append("</svg>")
    pathlib.Path(output_path).write_text("\n".join(parts), encoding="utf-8")


def percent_change(base, current):
    if base == 0:
        return 0.0
    return ((current - base) / base) * 100.0


def judge_delta(metric_name, delta_percent):
    absolute = abs(delta_percent)
    if metric_name == "rps":
        return "影響軽微" if absolute <= 5.0 else "影響あり"
    if metric_name in {"latency", "cpu"}:
        return "許容範囲" if delta_percent <= 10.0 else "注意"
    return ""


def generate_report(report_path, results_dir, summary_rows, all_run_rows, args, environment):
    summary_by_pattern = {row["pattern"]: row for row in summary_rows}
    runs_by_pattern = {}
    for row in all_run_rows:
        runs_by_pattern.setdefault(row["pattern"], []).append(row)
    report_dir = pathlib.Path(report_path).parent
    results_rel_path = pathlib.Path(os.path.relpath(results_dir, report_dir))
    rps_chart_path = results_rel_path / "rps.svg"
    cpu_chart_path = results_rel_path / "cpu.svg"
    comparisons = [
        ("A", "B", "JMX有効化の影響"),
        ("B", "C", "EQE統計有効化の影響"),
        ("C", "D", "高頻度JMX取得の影響"),
    ]

    lines = []
    lines.append("# 検証レポート")
    lines.append("")
    lines.append("## 1. 概要")
    lines.append("")
    lines.append("`doc/検証プラン.md` と `doc/PoC手順.md` に基づき、Spring Boot + Camel 4 + Undertow の最小アプリを作成し、4パターンの比較検証を実施した。")
    lines.append("")
    lines.append("## 2. 実行環境")
    lines.append("")
    lines.append(f"- OS: {environment['os']}")
    lines.append(f"- Java: {environment['java']}")
    lines.append(f"- Maven: {environment['maven']}")
    lines.append(f"- 負荷ツール: {environment['wrk']}")
    lines.append(f"- 同時接続数: {args.concurrency}")
    lines.append(f"- 試験時間: {args.duration_seconds} 秒")
    lines.append(f"- 繰り返し回数: {args.repeat_count} 回 / パターン")
    lines.append(f"- wrk スレッド数: {args.wrk_threads}")
    lines.append(f"- wrk タイムアウト: {args.wrk_timeout_seconds} 秒")
    lines.append("")
    lines.append("## 3. 比較結果")
    lines.append("")
    lines.append("| パターン | 条件 | Run数 | Avg RPS | Avg Latency (ms) | P95 (ms) | P99 (ms) | Avg CPU (%) | RPS標準偏差 |")
    lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for row in summary_rows:
        pattern_runs = runs_by_pattern.get(row["pattern"], [])
        lines.append(
            f"| {row['pattern']} | {row['label']} | {int(row['run_count'])} | {row['rps']:.2f} | {row['avg_latency_ms']:.2f} | {row['p95_latency_ms']:.2f} | {row['p99_latency_ms']:.2f} | {row['avg_cpu_percent']:.2f} | {stdev_for(pattern_runs, 'rps'):.2f} |"
        )
    lines.append("")
    lines.append(f"![RPS比較]({rps_chart_path.as_posix()})")
    lines.append("")
    lines.append(f"![CPU比較]({cpu_chart_path.as_posix()})")
    lines.append("")
    lines.append("## 4. 評価")
    lines.append("")
    for before, after, description in comparisons:
        base = summary_by_pattern[before]
        current = summary_by_pattern[after]
        rps_delta = percent_change(base["rps"], current["rps"])
        latency_delta = percent_change(base["avg_latency_ms"], current["avg_latency_ms"])
        cpu_delta = percent_change(base["avg_cpu_percent"], current["avg_cpu_percent"])
        lines.append(f"### {before} vs {after}: {description}")
        lines.append("")
        lines.append(f"- RPS差分: {rps_delta:.2f}% ({judge_delta('rps', rps_delta)})")
        lines.append(f"- 平均レイテンシ差分: {latency_delta:.2f}% ({judge_delta('latency', latency_delta)})")
        lines.append(f"- CPU差分: {cpu_delta:.2f}% ({judge_delta('cpu', cpu_delta)})")
        if current.get("jmx_samples", 0):
            lines.append(f"- 平均 JMXサンプル数: {current['jmx_samples']:.2f}、平均 `queryNames` 件数: {current.get('avg_query_count', 0.0):.2f}")
        lines.append("")
    lines.append("## 5. 考察")
    lines.append("")
    lines.append(f"- 各値は単発値ではなく、各パターンを{args.repeat_count}回繰り返した平均値として扱う。これにより実行順やウォームアップのぶれをある程度平準化できる。")
    lines.append("- A→B で差分が小さければ、JMXの有効化自体のオーバーヘッドは限定的と判断できる。")
    lines.append("- B→C で差分が小さければ、EQE統計有効化の影響は通常運用上は軽微と見なせる。")
    lines.append("- C→D の差分が最も大きい場合、真のリスクは JMX 自体ではなく、高頻度ポーリングと `queryNames` を伴う取得方法にあると説明できる。")
    lines.append("- Undertow の監視は `jboss.xnio:type=Xnio,...` の観測を主軸にし、EQE は補助指標として扱うのが妥当である。")
    lines.append("")
    summary_path = results_rel_path / "summary.csv"
    all_runs_path = results_rel_path / "all-runs.csv"
    pattern_path = results_rel_path / "pattern-*/run-*"
    report_rel_path = pathlib.Path(os.path.relpath(report_path, report_dir))
    lines.append("## 6. 生成物")
    lines.append("")
    lines.append(f"- 比較サマリ: `{summary_path.as_posix()}`")
    lines.append(f"- 実行単位の詳細サマリ: `{all_runs_path.as_posix()}`")
    lines.append(f"- パターン別詳細: `{pattern_path.as_posix()}`")
    lines.append(f"- グラフ: `{rps_chart_path.as_posix()}`, `{cpu_chart_path.as_posix()}`")
    lines.append(f"- 本レポート: `{report_rel_path.as_posix()}`")
    lines.append("")
    pathlib.Path(report_path).write_text("\n".join(lines), encoding="utf-8")


def run_pattern(pattern, args, jar_path, classes_dir, runtime_dir, results_dir, run_index):
    pattern_dir = pathlib.Path(results_dir) / f"pattern-{pattern['id']}"
    run_dir = pattern_dir / f"run-{run_index:03d}"
    ensure_dir(run_dir)
    access_file, password_file = write_jmx_files(runtime_dir)
    app_log = run_dir / "app.log"

    java_command = ["java"]
    if pattern["enable_jmx"]:
        java_command.extend([
            "-Dcom.sun.management.jmxremote",
            "-Dcom.sun.management.jmxremote.port=9999",
            "-Dcom.sun.management.jmxremote.rmi.port=9999",
            "-Dcom.sun.management.jmxremote.local.only=false",
            "-Dcom.sun.management.jmxremote.ssl=false",
            "-Dcom.sun.management.jmxremote.authenticate=true",
            f"-Dcom.sun.management.jmxremote.access.file={access_file}",
            f"-Dcom.sun.management.jmxremote.password.file={password_file}",
            "-Djava.rmi.server.hostname=127.0.0.1",
        ])
    if pattern["enable_eqe"]:
        java_command.append("-Djboss.threads.eqe.statistics.active-count=true")
    java_command.extend(["-jar", str(jar_path)])

    app_handle = open(app_log, "w", encoding="utf-8")
    app_process = subprocess.Popen(java_command, stdout=app_handle, stderr=subprocess.STDOUT)

    cpu_stop = threading.Event()
    cpu_thread = None
    gc_process = None
    jmx_process = None

    try:
        wait_for_http(APP_URL, 90)

        cpu_csv = run_dir / "cpu.csv"
        cpu_thread = threading.Thread(target=cpu_sampler, args=(app_process.pid, cpu_csv, cpu_stop), daemon=True)
        cpu_thread.start()

        gc_file = run_dir / "gc.txt"
        gc_handle = open(gc_file, "w", encoding="utf-8")
        gc_process = subprocess.Popen(
            ["jstat", "-gcutil", str(app_process.pid), "1000", str(args.duration_seconds + 2)],
            stdout=gc_handle,
            stderr=subprocess.STDOUT,
            text=True,
        )

        jmx_csv = run_dir / "jmx.csv"
        if pattern["jmx_interval_millis"] is not None:
            jmx_command = [
                "java",
                "-cp",
                str(classes_dir),
                "com.example.jmxpoc.LocalJmxPoller",
                "--service-url",
                "service:jmx:rmi:///jndi/rmi://127.0.0.1:9999/jmxrmi",
                "--username",
                "monitorRole",
                "--password",
                "monitorSecret",
                "--output",
                str(jmx_csv),
                "--interval-millis",
                str(pattern["jmx_interval_millis"]),
                "--duration-seconds",
                str(args.duration_seconds),
            ]
            if pattern["query_names"]:
                jmx_command.append("--query-names")
            jmx_log = open(run_dir / "jmx.log", "w", encoding="utf-8")
            jmx_process = subprocess.Popen(jmx_command, stdout=jmx_log, stderr=subprocess.STDOUT)

        load_json = run_dir / "load.json"
        load_csv = run_dir / "load_rps.csv"
        load_log = run_dir / "wrk.log"
        run_wrk(
            url=APP_URL,
            concurrency=args.concurrency,
            duration_seconds=args.duration_seconds,
            threads=args.wrk_threads,
            timeout_seconds=args.wrk_timeout_seconds,
            script_path=args.wrk_script_path,
            output_json=load_json,
            output_csv=load_csv,
            output_log=load_log,
        )

        if jmx_process is not None:
            jmx_process.wait(timeout=args.duration_seconds + 30)
    finally:
        cpu_stop.set()
        if cpu_thread is not None:
            cpu_thread.join(timeout=5)
        if gc_process is not None:
            terminate_process(gc_process, timeout_seconds=5)
        if jmx_process is not None and jmx_process.poll() is None:
            terminate_process(jmx_process, timeout_seconds=5)
        terminate_process(app_process, timeout_seconds=10)
        app_handle.close()

    with open(run_dir / "load.json", encoding="utf-8") as handle:
        load_metrics = json.load(handle)
    cpu_metrics = parse_cpu_csv(run_dir / "cpu.csv")
    gc_metrics = parse_gc_file(run_dir / "gc.txt")
    jmx_metrics = parse_jmx_csv(run_dir / "jmx.csv")

    row = {
        "pattern": pattern["id"],
        "label": pattern["label"],
        "run_index": run_index,
        "rps": load_metrics["requests_per_second"],
        "avg_latency_ms": load_metrics["avg_latency_ms"],
        "p95_latency_ms": load_metrics["p95_latency_ms"],
        "p99_latency_ms": load_metrics["p99_latency_ms"],
        "avg_cpu_percent": cpu_metrics["avg_cpu_percent"],
        "max_cpu_percent": cpu_metrics["max_cpu_percent"],
        "ygc_delta": gc_metrics["ygc_delta"],
        "fgc_delta": gc_metrics["fgc_delta"],
        "fgct_delta": gc_metrics["fgct_delta"],
        "errors": load_metrics["errors"],
        "non_200_responses": load_metrics["non_200_responses"],
    }
    row.update(jmx_metrics)
    return row


def write_summary(summary_rows, results_dir):
    summary_csv = pathlib.Path(results_dir) / "summary.csv"
    fieldnames = sorted({key for row in summary_rows for key in row.keys()})
    with open(summary_csv, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in summary_rows:
            writer.writerow(row)


def write_all_runs(rows, results_dir):
    all_runs_csv = pathlib.Path(results_dir) / "all-runs.csv"
    fieldnames = sorted({key for row in rows for key in row.keys()})
    with open(all_runs_csv, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def main():
    parser = argparse.ArgumentParser(description="Run the full JMX monitoring PoC and generate the report.")
    parser.add_argument("--project-dir", default=str(pathlib.Path(__file__).resolve().parents[1]))
    parser.add_argument("--concurrency", type=int, default=200)
    parser.add_argument("--duration-seconds", type=int, default=300)
    parser.add_argument("--repeat-count", type=int, default=50)
    parser.add_argument("--wrk-threads", type=int, default=8)
    parser.add_argument("--wrk-timeout-seconds", type=int, default=1)
    parser.add_argument("--results-dir", default="results")
    parser.add_argument("--runtime-dir", default=".runtime")
    parser.add_argument("--report-path", default="doc/検証レポート.md")
    args = parser.parse_args()

    args.project_dir = str(pathlib.Path(args.project_dir).resolve())
    results_dir = pathlib.Path(args.project_dir) / args.results_dir
    runtime_dir = pathlib.Path(args.project_dir) / args.runtime_dir
    report_path = pathlib.Path(args.project_dir) / args.report_path
    jar_path = pathlib.Path(args.project_dir) / "target" / "jmx-monitoring-performance-test-1.0-SNAPSHOT.jar"
    classes_dir = pathlib.Path(args.project_dir) / "target" / "classes"
    args.wrk_threads = max(1, min(args.wrk_threads, args.concurrency))
    args.wrk_script_path = pathlib.Path(args.project_dir) / "tools" / "wrk_report.lua"

    ensure_dir(results_dir)
    ensure_dir(runtime_dir)
    ensure_dir(report_path.parent)

    environment = {
        "os": run_command(["uname", "-a"], args.project_dir),
        "java": run_command(["java", "-version"], args.project_dir),
        "maven": run_command(["mvn", "-version"], args.project_dir).splitlines()[0],
        "wrk": run_command_allow_failure(["wrk", "-v"], args.project_dir).splitlines()[0],
    }

    all_run_rows = []
    summary_rows = []
    for pattern in PATTERNS:
        pattern_rows = []
        for run_index in range(1, args.repeat_count + 1):
            row = run_pattern(pattern, args, jar_path, classes_dir, runtime_dir, results_dir, run_index)
            pattern_rows.append(row)
            all_run_rows.append(row)
        summary_rows.append(average_rows(pattern_rows))

    write_all_runs(all_run_rows, results_dir)
    write_summary(summary_rows, results_dir)
    create_bar_chart("RPS Comparison", "", [{"label": row["pattern"], "value": row["rps"]} for row in summary_rows], results_dir / "rps.svg")
    create_bar_chart("Average CPU Comparison", "%", [{"label": row["pattern"], "value": row["avg_cpu_percent"]} for row in summary_rows], results_dir / "cpu.svg")
    generate_report(report_path, results_dir, summary_rows, all_run_rows, args, environment)


if __name__ == "__main__":
    main()
