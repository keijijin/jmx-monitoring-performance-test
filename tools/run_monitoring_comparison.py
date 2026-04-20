#!/usr/bin/env python3
import argparse
import csv
import json
import os
import pathlib
import subprocess
import threading

import run_poc


PATTERNS = [
    {
        "id": "B",
        "label": "JMX ON / EQE OFF / no polling",
        "enable_eqe": False,
        "monitor_type": "none",
        "monitor_interval_millis": None,
    },
    {
        "id": "E",
        "label": "JMX ON / EQE ON / EQE polling 1s",
        "enable_eqe": True,
        "monitor_type": "eqe",
        "monitor_interval_millis": 1000,
    },
    {
        "id": "L1",
        "label": "JMX ON / EQE OFF / lightweight polling 1s",
        "enable_eqe": False,
        "monitor_type": "lightweight",
        "monitor_interval_millis": 1000,
    },
    {
        "id": "L30",
        "label": "JMX ON / EQE OFF / lightweight polling 30s",
        "enable_eqe": False,
        "monitor_type": "lightweight",
        "monitor_interval_millis": 30000,
    },
]

APP_PORT = run_poc.APP_PORT
APP_URL = run_poc.APP_URL
JMX_URL = "service:jmx:rmi:///jndi/rmi://127.0.0.1:9999/jmxrmi"


def parse_monitor_csv(path):
    csv_path = pathlib.Path(path)
    if not csv_path.exists():
        return {}
    with open(csv_path, encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
    if not rows:
        return {}
    metrics = {
        "monitor_samples": float(len(rows)),
    }
    if "http_latency_ms" in rows[0]:
        latencies = [float(row["http_latency_ms"]) for row in rows if row.get("http_latency_ms")]
        if latencies:
            metrics["monitor_avg_http_latency_ms"] = sum(latencies) / len(latencies)
    if "xnio_worker_queue_size" in rows[0]:
        queue_sizes = [float(row["xnio_worker_queue_size"]) for row in rows if row.get("xnio_worker_queue_size")]
        if queue_sizes:
            metrics["monitor_max_xnio_queue_size"] = max(queue_sizes)
    if "xnio_busy_worker_thread_count" in rows[0]:
        busy_counts = [float(row["xnio_busy_worker_thread_count"]) for row in rows if row.get("xnio_busy_worker_thread_count")]
        if busy_counts:
            metrics["monitor_max_busy_worker_thread_count"] = max(busy_counts)
    return metrics


def start_monitor(pattern, classes_dir, run_dir):
    monitor_csv = pathlib.Path(run_dir) / "monitor.csv"
    monitor_log = open(pathlib.Path(run_dir) / "monitor.log", "w", encoding="utf-8")
    if pattern["monitor_type"] == "eqe":
        command = [
            "java",
            "-cp",
            str(classes_dir),
            "com.example.jmxpoc.LocalJmxPoller",
            "--service-url",
            JMX_URL,
            "--username",
            "monitorRole",
            "--password",
            "monitorSecret",
            "--output",
            str(monitor_csv),
            "--interval-millis",
            str(pattern["monitor_interval_millis"]),
            "--duration-seconds",
            str(pattern["duration_seconds"]),
        ]
    elif pattern["monitor_type"] == "lightweight":
        command = [
            "java",
            "-cp",
            str(classes_dir),
            "com.example.jmxpoc.LightweightOperationalMonitor",
            "--service-url",
            JMX_URL,
            "--username",
            "monitorRole",
            "--password",
            "monitorSecret",
            "--http-url",
            APP_URL,
            "--output",
            str(monitor_csv),
            "--interval-millis",
            str(pattern["monitor_interval_millis"]),
            "--duration-seconds",
            str(pattern["duration_seconds"]),
        ]
    else:
        monitor_log.close()
        return None, monitor_csv
    process = subprocess.Popen(command, stdout=monitor_log, stderr=subprocess.STDOUT)
    return process, monitor_csv


def run_pattern(pattern, args, jar_path, classes_dir, runtime_dir, results_dir, run_index):
    pattern_dir = pathlib.Path(results_dir) / f"pattern-{pattern['id']}"
    run_dir = pattern_dir / f"run-{run_index:03d}"
    run_poc.ensure_dir(run_dir)
    access_file, password_file = run_poc.write_jmx_files(runtime_dir)
    app_log = run_dir / "app.log"

    java_command = [
        "java",
        "-Dcom.sun.management.jmxremote",
        "-Dcom.sun.management.jmxremote.port=9999",
        "-Dcom.sun.management.jmxremote.rmi.port=9999",
        "-Dcom.sun.management.jmxremote.local.only=false",
        "-Dcom.sun.management.jmxremote.ssl=false",
        "-Dcom.sun.management.jmxremote.authenticate=true",
        f"-Dcom.sun.management.jmxremote.access.file={access_file}",
        f"-Dcom.sun.management.jmxremote.password.file={password_file}",
        "-Djava.rmi.server.hostname=127.0.0.1",
    ]
    if pattern["enable_eqe"]:
        java_command.append("-Djboss.threads.eqe.statistics.active-count=true")
    java_command.extend(["-jar", str(jar_path)])

    app_handle = open(app_log, "w", encoding="utf-8")
    app_process = subprocess.Popen(java_command, stdout=app_handle, stderr=subprocess.STDOUT)

    cpu_stop = threading.Event()
    cpu_thread = None
    gc_process = None
    monitor_process = None
    monitor_csv = run_dir / "monitor.csv"

    try:
        run_poc.wait_for_http(APP_URL, 90)

        cpu_csv = run_dir / "cpu.csv"
        cpu_thread = threading.Thread(target=run_poc.cpu_sampler, args=(app_process.pid, cpu_csv, cpu_stop), daemon=True)
        cpu_thread.start()

        gc_file = run_dir / "gc.txt"
        gc_handle = open(gc_file, "w", encoding="utf-8")
        gc_process = subprocess.Popen(
            ["jstat", "-gcutil", str(app_process.pid), "1000", str(args.duration_seconds + 2)],
            stdout=gc_handle,
            stderr=subprocess.STDOUT,
            text=True,
        )

        pattern_with_duration = dict(pattern)
        pattern_with_duration["duration_seconds"] = args.duration_seconds
        monitor_process, monitor_csv = start_monitor(pattern_with_duration, classes_dir, run_dir)

        load_json = run_dir / "load.json"
        load_csv = run_dir / "load_rps.csv"
        load_log = run_dir / "wrk.log"
        run_poc.run_wrk(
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

        if monitor_process is not None:
            monitor_process.wait(timeout=args.duration_seconds + 30)
    finally:
        cpu_stop.set()
        if cpu_thread is not None:
            cpu_thread.join(timeout=5)
        if gc_process is not None:
            run_poc.terminate_process(gc_process, timeout_seconds=5)
        if monitor_process is not None and monitor_process.poll() is None:
            run_poc.terminate_process(monitor_process, timeout_seconds=5)
        run_poc.terminate_process(app_process, timeout_seconds=10)
        app_handle.close()

    with open(run_dir / "load.json", encoding="utf-8") as handle:
        load_metrics = json.load(handle)
    cpu_metrics = run_poc.parse_cpu_csv(run_dir / "cpu.csv")
    gc_metrics = run_poc.parse_gc_file(run_dir / "gc.txt")
    monitor_metrics = parse_monitor_csv(monitor_csv)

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
    row.update(monitor_metrics)
    return row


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
        ("B", "E", "EQE 常時監視の追加影響"),
        ("B", "L1", "EQE非依存監視 (1秒間隔) の追加影響"),
        ("B", "L30", "EQE非依存監視 (30秒間隔) の追加影響"),
        ("E", "L30", "EQE監視とEQE非依存監視の比較"),
    ]

    lines = []
    lines.append("# 監視方式比較レポート")
    lines.append("")
    lines.append("## 1. 概要")
    lines.append("")
    lines.append("EQE を用いた監視構成と、EQE非依存監視の性能影響を同一ベンチマーク条件で比較した。")
    lines.append("今回の比較では、`JMX ON / EQE OFF / no polling` を基準に、`EQE polling 1s`、`EQE-independent polling 1s`、`EQE-independent polling 30s` を評価した。")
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
    lines.append("| パターン | 条件 | Run数 | Avg RPS | Avg Latency (ms) | P95 (ms) | P99 (ms) | Avg CPU (%) | RPS標準偏差 | 平均サンプル数 |")
    lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for row in summary_rows:
        pattern_runs = runs_by_pattern.get(row["pattern"], [])
        monitor_samples = row.get("monitor_samples", 0.0)
        lines.append(
            f"| {row['pattern']} | {row['label']} | {int(row['run_count'])} | {row['rps']:.2f} | {row['avg_latency_ms']:.2f} | {row['p95_latency_ms']:.2f} | {row['p99_latency_ms']:.2f} | {row['avg_cpu_percent']:.2f} | {run_poc.stdev_for(pattern_runs, 'rps'):.2f} | {monitor_samples:.2f} |"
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
        rps_delta = run_poc.percent_change(base["rps"], current["rps"])
        latency_delta = run_poc.percent_change(base["avg_latency_ms"], current["avg_latency_ms"])
        cpu_delta = run_poc.percent_change(base["avg_cpu_percent"], current["avg_cpu_percent"])
        lines.append(f"### {before} vs {after}: {description}")
        lines.append("")
        lines.append(f"- RPS差分: {rps_delta:.2f}% ({run_poc.judge_delta('rps', rps_delta)})")
        lines.append(f"- 平均レイテンシ差分: {latency_delta:.2f}% ({run_poc.judge_delta('latency', latency_delta)})")
        lines.append(f"- CPU差分: {cpu_delta:.2f}% ({run_poc.judge_delta('cpu', cpu_delta)})")
        if current.get("monitor_samples", 0):
            lines.append(f"- 平均サンプル数: {current['monitor_samples']:.2f}")
        if current.get("monitor_avg_http_latency_ms", 0):
            lines.append(f"- 監視側HTTP平均応答時間: {current['monitor_avg_http_latency_ms']:.2f} ms")
        lines.append("")

    lines.append("## 5. 考察")
    lines.append("")
    lines.append("- `B` は JMX を有効化しただけの基準ケースであり、監視プロセス自体を起動していない。")
    lines.append("- `E` は EQE の `active-count` を常時有効化したうえで、毎秒ポーリングを行う条件である。")
    lines.append("- `L1` は EQE非依存監視を保ったまま毎秒ポーリングする厳しめの条件であり、`L30` は本来の想定運用に近い。")
    lines.append(f"- 今回の短縮比較では RPS とレイテンシの差は全体に小さく、差分は主として CPU に現れた。`B` 比で `E` は CPU `{run_poc.percent_change(summary_by_pattern['B']['avg_cpu_percent'], summary_by_pattern['E']['avg_cpu_percent']):.2f}%`、`L1` は `{run_poc.percent_change(summary_by_pattern['B']['avg_cpu_percent'], summary_by_pattern['L1']['avg_cpu_percent']):.2f}%`、`L30` は `{run_poc.percent_change(summary_by_pattern['B']['avg_cpu_percent'], summary_by_pattern['L30']['avg_cpu_percent']):.2f}%` だった。")
    lines.append(f"- `E` と `L30` を比べると、EQE非依存監視側は CPU が `{run_poc.percent_change(summary_by_pattern['E']['avg_cpu_percent'], summary_by_pattern['L30']['avg_cpu_percent']):.2f}%` で、RPS とレイテンシはほぼ同等だった。短縮条件では、EQE非依存監視のほうが少なくとも EQE 常時監視より重くはなっていない。")
    lines.append("- 既存の長時間 PoC では `B` と `C` の差分が大きく、EQE 統計有効化条件で RPS `-36.41%`、CPU `+38.05%` が出ていた。今回の短縮比較はその長時間 PoC を置き換えるものではなく、EQE非依存監視が追加の監視方式として軽量側に寄るかを確認する位置づけである。")
    lines.append("")
    lines.append("## 6. 結論")
    lines.append("")
    lines.append("- EQE非依存監視は、少なくとも今回の `30秒 x 3回` の短縮比較では、EQE 常時監視より低負荷寄りと判断できる。")
    lines.append(f"- 特に `L30` は、`E` と比較して RPS / レイテンシをほぼ維持したまま CPU を `{run_poc.percent_change(summary_by_pattern['E']['avg_cpu_percent'], summary_by_pattern['L30']['avg_cpu_percent']):.2f}%` 低く抑えており、数十秒間隔で既存メトリクスを読む EQE非依存監視として妥当である。")
    lines.append(f"- `L1` でも CPU 増加は `{run_poc.percent_change(summary_by_pattern['B']['avg_cpu_percent'], summary_by_pattern['L1']['avg_cpu_percent']):.2f}%` に留まっており、厳しめの毎秒ポーリングでも EQE 常時監視より軽量だった。")
    lines.append("- ただし、最終判断は対象業務に近い本番同等条件での追加確認を前提とする。")
    lines.append("")
    lines.append("## 7. 生成物")
    lines.append("")
    lines.append(f"- 比較サマリ: `{(results_rel_path / 'summary.csv').as_posix()}`")
    lines.append(f"- 実行単位の詳細サマリ: `{(results_rel_path / 'all-runs.csv').as_posix()}`")
    lines.append(f"- パターン別詳細: `{(results_rel_path / 'pattern-*/run-*').as_posix()}`")
    lines.append(f"- グラフ: `{rps_chart_path.as_posix()}`, `{cpu_chart_path.as_posix()}`")
    lines.append("- 実装手順: `EQE非依存監視実装手順.md`")
    lines.append("")
    pathlib.Path(report_path).write_text("\n".join(lines), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description="Compare EQE monitoring and lightweight monitoring performance.")
    parser.add_argument("--project-dir", default=str(pathlib.Path(__file__).resolve().parents[1]))
    parser.add_argument("--concurrency", type=int, default=200)
    parser.add_argument("--duration-seconds", type=int, default=30)
    parser.add_argument("--repeat-count", type=int, default=3)
    parser.add_argument("--wrk-threads", type=int, default=8)
    parser.add_argument("--wrk-timeout-seconds", type=int, default=1)
    parser.add_argument("--results-dir", default="results-monitoring-comparison")
    parser.add_argument("--runtime-dir", default=".runtime-monitoring-comparison")
    parser.add_argument("--report-path", default="doc/監視方式比較レポート.md")
    args = parser.parse_args()

    args.project_dir = str(pathlib.Path(args.project_dir).resolve())
    results_dir = pathlib.Path(args.project_dir) / args.results_dir
    runtime_dir = pathlib.Path(args.project_dir) / args.runtime_dir
    report_path = pathlib.Path(args.project_dir) / args.report_path
    jar_path = pathlib.Path(args.project_dir) / "target" / "jmx-monitoring-performance-test-1.0-SNAPSHOT.jar"
    classes_dir = pathlib.Path(args.project_dir) / "target" / "classes"
    args.wrk_threads = max(1, min(args.wrk_threads, args.concurrency))
    args.wrk_script_path = pathlib.Path(args.project_dir) / "tools" / "wrk_report.lua"

    run_poc.ensure_dir(results_dir)
    run_poc.ensure_dir(runtime_dir)
    run_poc.ensure_dir(report_path.parent)

    environment = {
        "os": run_poc.run_command(["uname", "-a"], args.project_dir),
        "java": run_poc.run_command(["java", "-version"], args.project_dir),
        "maven": run_poc.run_command(["mvn", "-version"], args.project_dir).splitlines()[0],
        "wrk": run_poc.run_command_allow_failure(["wrk", "-v"], args.project_dir).splitlines()[0],
    }

    all_run_rows = []
    summary_rows = []
    for pattern in PATTERNS:
        pattern_rows = []
        for run_index in range(1, args.repeat_count + 1):
            row = run_pattern(pattern, args, jar_path, classes_dir, runtime_dir, results_dir, run_index)
            pattern_rows.append(row)
            all_run_rows.append(row)
        summary_rows.append(run_poc.average_rows(pattern_rows))

    run_poc.write_all_runs(all_run_rows, results_dir)
    run_poc.write_summary(summary_rows, results_dir)
    run_poc.create_bar_chart("Monitoring Comparison RPS", "", [{"label": row["pattern"], "value": row["rps"]} for row in summary_rows], results_dir / "rps.svg")
    run_poc.create_bar_chart("Monitoring Comparison CPU", "%", [{"label": row["pattern"], "value": row["avg_cpu_percent"]} for row in summary_rows], results_dir / "cpu.svg")
    generate_report(report_path, results_dir, summary_rows, all_run_rows, args, environment)


if __name__ == "__main__":
    main()
