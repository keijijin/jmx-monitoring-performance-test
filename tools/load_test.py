#!/usr/bin/env python3
import argparse
import collections
import http.client
import json
import threading
import time
import urllib.parse


def percentile_from_histogram(histogram, total_count, percentile):
    if total_count == 0:
        return 0.0
    threshold = total_count * percentile
    cumulative = 0
    for bucket in sorted(histogram):
        cumulative += histogram[bucket]
        if cumulative >= threshold:
            return float(bucket)
    return float(max(histogram))


def worker(worker_id, parsed_url, deadline, timeout, results, start_barrier):
    local_histogram = collections.Counter()
    local_seconds = collections.Counter()
    total_latency_ms = 0.0
    success_count = 0
    error_count = 0
    non_200_count = 0

    path = parsed_url.path or "/"
    if parsed_url.query:
        path = f"{path}?{parsed_url.query}"

    connection = None
    start_barrier.wait()

    while time.perf_counter() < deadline:
        request_start = time.perf_counter()
        try:
            if connection is None:
                connection = http.client.HTTPConnection(parsed_url.hostname, parsed_url.port, timeout=timeout)
            connection.request("GET", path, headers={"Connection": "keep-alive"})
            response = connection.getresponse()
            response.read()

            latency_ms = (time.perf_counter() - request_start) * 1000.0
            bucket = max(1, int(round(latency_ms)))
            local_histogram[bucket] += 1
            elapsed_second = int(request_start - results["start_time"])
            local_seconds[elapsed_second] += 1
            total_latency_ms += latency_ms
            if response.status == 200:
                success_count += 1
            else:
                non_200_count += 1
        except Exception:
            error_count += 1
            if connection is not None:
                try:
                    connection.close()
                except Exception:
                    pass
            connection = None

    if connection is not None:
        try:
            connection.close()
        except Exception:
            pass

    with results["lock"]:
        results["histogram"].update(local_histogram)
        results["per_second"].update(local_seconds)
        results["total_latency_ms"] += total_latency_ms
        results["success_count"] += success_count
        results["error_count"] += error_count
        results["non_200_count"] += non_200_count


def main():
    parser = argparse.ArgumentParser(description="Simple HTTP load generator for local PoC runs.")
    parser.add_argument("--url", required=True)
    parser.add_argument("--concurrency", type=int, default=200)
    parser.add_argument("--duration-seconds", type=int, default=300)
    parser.add_argument("--timeout-seconds", type=float, default=5.0)
    parser.add_argument("--output-json", required=True)
    parser.add_argument("--output-csv", required=True)
    args = parser.parse_args()

    parsed_url = urllib.parse.urlparse(args.url)
    if parsed_url.scheme != "http":
        raise ValueError("Only http:// URLs are supported.")
    if parsed_url.hostname is None or parsed_url.port is None:
        raise ValueError("URL must include host and port.")

    start_time = time.perf_counter()
    deadline = start_time + args.duration_seconds
    results = {
        "lock": threading.Lock(),
        "start_time": start_time,
        "histogram": collections.Counter(),
        "per_second": collections.Counter(),
        "total_latency_ms": 0.0,
        "success_count": 0,
        "error_count": 0,
        "non_200_count": 0,
    }

    start_barrier = threading.Barrier(args.concurrency + 1)
    threads = []
    for worker_id in range(args.concurrency):
        thread = threading.Thread(
            target=worker,
            args=(worker_id, parsed_url, deadline, args.timeout_seconds, results, start_barrier),
            daemon=True,
        )
        thread.start()
        threads.append(thread)

    start_barrier.wait()
    wall_start = time.perf_counter()
    for thread in threads:
        thread.join()
    wall_elapsed = time.perf_counter() - wall_start

    total_requests = results["success_count"] + results["non_200_count"]
    avg_latency_ms = 0.0 if total_requests == 0 else results["total_latency_ms"] / total_requests
    p95_latency_ms = percentile_from_histogram(results["histogram"], total_requests, 0.95)
    p99_latency_ms = percentile_from_histogram(results["histogram"], total_requests, 0.99)
    rps = 0.0 if wall_elapsed == 0 else total_requests / wall_elapsed

    with open(args.output_csv, "w", encoding="utf-8") as csv_file:
        csv_file.write("second,rps\n")
        for second in range(args.duration_seconds):
            csv_file.write(f"{second},{results['per_second'].get(second, 0)}\n")

    payload = {
        "url": args.url,
        "concurrency": args.concurrency,
        "duration_seconds": args.duration_seconds,
        "successful_requests": results["success_count"],
        "non_200_responses": results["non_200_count"],
        "errors": results["error_count"],
        "total_requests": total_requests,
        "elapsed_seconds": wall_elapsed,
        "requests_per_second": rps,
        "avg_latency_ms": avg_latency_ms,
        "p95_latency_ms": p95_latency_ms,
        "p99_latency_ms": p99_latency_ms,
    }
    with open(args.output_json, "w", encoding="utf-8") as json_file:
        json.dump(payload, json_file, indent=2)


if __name__ == "__main__":
    main()
